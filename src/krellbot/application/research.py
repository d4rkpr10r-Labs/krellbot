"""Research service — the callable boundary for a v1 backtest.

`ResearchService` is the application-layer entry point for research requests.
The CLI `backtest` command delegates to it so the existing stdout sentences,
the `--json` receipt shape, and the exit codes stay byte-identical, and any
future adapter (GUI, versioned API) can call the same boundary.

Strategy compatibility contracts:

  * `home` is explicit. A supplied home always wins over `KRELLBOT_HOME`
    and `Path.home()`. The service never reads the process environment
    to decide where to look.
  * `fetch` is an optional injected callable with signature
    `(venue, pair, tf) -> list[Candle]`. A `None` fetch means offline:
    zero network calls and zero keyring reads.
  * The service never reads the OS keyring and never opens a network
    transport on its own. With `dataset_csv` set, no fetch happens; with
    `fetch=None` set and `dataset_csv` missing, the request refuses.
  * Result is a typed `ResearchResult` with `legacy_receipt` (exactly the
    locked key set) and a separate `detail` object with
    `schema_version: "1"` plus a minimal decision trace. No trace field
    lives inside `legacy_receipt`.
  * The trace explains evaluator output, not venue execution or fill
    certainty. Warmup/unknown is a separate state from false and from
    numeric zero. Values only ever come from bars at or before `bar_ts`.
  * `ResearchResult.fills` holds the backtest's simulated fills keyed by
    the `bar_ts` they filled on, outside `detail` and the receipt. It adds
    the entry leg that `BarRecord.fill` drops when a fresh long is stopped
    on its own entry candle, and every leg is checked against the ledger.
  * A success also carries `costs`: the fee model, the fee and slippage in
    force, the Decimal total of every fill leg's fee and the run's exact
    return. It lives beside `legacy_receipt` and `detail`, never inside
    them. `run` constructs the backtester once; `run_with_cost_reruns` adds
    the return of a zero-cost rerun and of a rerun at twice the fee and
    slippage.
  * On a service built with ``analytics=True`` (the research job runner),
    a success also carries `analytics` (see `research_analytics`): the trade
    list and the risk metrics, from the same records and fill legs as
    `costs`. Its cost reruns, the CLI and the agent tools build none. Like
    `costs` it is never part of `legacy_receipt` or `detail`.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from decimal import Decimal, DecimalException
from pathlib import Path

from krellbot.backtest import engine as backtest_engine
from krellbot.backtest.engine import Backtester, BarRecord
from krellbot.backtest.metrics import longest_drawdown, return_risk, trade_stats
from krellbot.backtest.receipt import build_receipt
from krellbot.backtest.trades import legs_by_bar_ts, record_legs, round_trips, trade_list_to_json
from krellbot.data import TF_MS, GapError, check_gaps
from krellbot.data.cache import _parse_csv, sha256_bytes
from krellbot.domain.trace import shared_decision_trace
from krellbot.pack import lint as kb_pack_lint
from krellbot.pack.model import Candle
from krellbot.research.holdout import HoldoutOverlap, assert_disjoint
from krellbot.strategy_ir.availability import FutureData
from krellbot.strategy_ir.v1 import prepare_v1

SCHEMA_VERSION = "1"

CODE_OK = "ok"
CODE_MISSING_PACK = "missing_pack"
CODE_INVALID_PACK = "invalid_pack"
CODE_LEGACY_PACK_NOT_RUNNABLE = "legacy_pack_not_runnable"
CODE_PACK_HAS_NO_MARKET = "pack_has_no_market"
CODE_UNKNOWN_VENUE = "unknown_venue"
CODE_UNSUPPORTED_TIMEFRAME = "unsupported_timeframe"
CODE_GAPPED_DATA = "gapped_data"
CODE_EMPTY_DATASET = "empty_dataset"
CODE_NO_DATASET_AND_NO_FETCH = "no_dataset_and_no_fetch"
CODE_INVALID_DATASET = "invalid_dataset"
CODE_INVALID_HOLDOUT = "invalid_holdout"
CODE_HOLDOUT_OVERLAP = "holdout_overlap"
CODE_FUTURE_DATA = "future_data"
CODE_INVALID_NODES = "invalid_nodes"
CODE_NUMERIC_OUT_OF_RANGE = "numeric_out_of_range"

NUMERIC_OUT_OF_RANGE_MESSAGE = "backtest equity exceeded the supported numeric range (1e20)"

COSTS_SCHEMA_VERSION = "1"
# The engine charges the same taker fee on every buy and every sell fill.
FEE_MODEL = "taker, per side"
# The stressed rerun multiplies both fee_bps and slippage_bps by this.
COST_STRESS_FACTOR = 2

_ZERO = Decimal(0)
_ONE = Decimal(1)
_HUNDRED = Decimal(100)


FetchFn = Callable[[str, str, str], list[Candle]]


@dataclass(frozen=True)
class ResearchRequest:
    """One v1 research request.

    Either `dataset_csv` is supplied (offline by data) or an injected `fetch`
    is bound on the service and `dataset_csv` is left None.
    """

    pack_path: Path
    venue: str
    pair: str | None = None
    timeframe: str | None = None
    dataset_csv: Path | None = None
    starting_cash: Decimal = Decimal(10000)
    fee_bps: int | None = None
    slippage_bps: int | None = None
    slippage_mult: float | None = None
    from_ms: int | None = None
    to_ms: int | None = None
    holdout_from_ms: int | None = None
    holdout_to_ms: int | None = None
    allow_gaps: bool = False
    nodes: list | None = None


@dataclass(frozen=True)
class ResearchResult:
    """Versioned research result.

    `legacy_receipt` is the byte-compatible CLI receipt shape (or None on a
    refusal). `detail` is the versioned object that carries the refusal code
    or the decision trace; it is always present and starts with
    `schema_version: "1"`.

    `fills` maps each `bar_ts` that filled to its simulated legs, in the
    order they executed (``krellbot.backtest.trades.record_legs``, keyed by
    ``legs_by_bar_ts``). It is None on a refusal, or when the legs could not
    be reconciled with the ledger; never a guess.
    """

    ok: bool
    legacy_receipt: dict | None
    detail: dict = field(default_factory=dict)
    refusal: dict | None = None
    fills: dict[int, list[dict]] | None = None
    # Cost assumptions (see `cost_assumptions`), completed with the reruns by
    # `run_with_cost_reruns`. ``None`` on a refusal. Never part of
    # `legacy_receipt` or `detail`.
    costs: dict | None = None
    # The trade list and risk metrics (see `research_analytics`). ``None``
    # unless asked for, on a refusal, when they leave the numeric range, or
    # for a stand-in backtester without targets. Never part of
    # `legacy_receipt` or `detail`.
    analytics: dict | None = None


class ResearchService:
    """Callable v1 research boundary.

    The service has no internal `time.time()`, no internal keyring call,
    and no internal HTTP call. The only environment reading is the
    supplied `home`; the only external I/O is the optional `fetch`
    callable and the explicit `dataset_csv`.

    `analytics` says whether `run` builds the trade list and risk metrics
    (``ResearchResult.analytics``). Only the research job runner, which
    stores them, turns it on; the CLI and the agent tools leave it off and
    never pay for them.
    """

    def __init__(self, home: Path, *, fetch: FetchFn | None = None, analytics: bool = False) -> None:
        self._home = Path(home)
        self._fetch = fetch
        self._analytics = bool(analytics)

    @property
    def home(self) -> Path:
        return self._home

    # ---- public ----------------------------------------------------------

    def run(self, request: ResearchRequest, *, with_analytics: bool | None = None) -> ResearchResult:
        """Run a research request and return a typed result.

        The return is always a `ResearchResult`; refusals come back with
        `ok=False`, `legacy_receipt=None`, and `detail["refusal"]` set.
        Successes come back with `ok=True`, the locked `legacy_receipt`,
        and `detail["trace"]` populated.

        `analytics` (the trade list and risk metrics) is built only when
        ``with_analytics`` asks for it; ``None`` follows the service's
        ``analytics`` setting. The cost reruns pass ``False``. Everything
        else, the receipt included, is the same either way.
        """
        if with_analytics is None:
            with_analytics = self._analytics
        refusal = self._validate_request(request)
        if refusal is not None:
            return ResearchResult(
                ok=False,
                legacy_receipt=None,
                detail={"schema_version": SCHEMA_VERSION, "refusal": refusal},
                refusal=refusal,
            )

        pack = self._load_pack(request.pack_path)
        if pack is None:
            refusal = {
                "code": CODE_MISSING_PACK,
                "message": f"pack file not found: {request.pack_path}",
            }
            return ResearchResult(
                ok=False,
                legacy_receipt=None,
                detail={"schema_version": SCHEMA_VERSION, "refusal": refusal},
                refusal=refusal,
            )

        if kb_pack_lint.is_legacy(pack):
            refusal = {
                "code": CODE_LEGACY_PACK_NOT_RUNNABLE,
                "message": "legacy packs are not runnable",
            }
            return ResearchResult(
                ok=False,
                legacy_receipt=None,
                detail={"schema_version": SCHEMA_VERSION, "refusal": refusal},
                refusal=refusal,
            )

        errors = kb_pack_lint.check(pack)
        if errors:
            refusal = {
                "code": CODE_INVALID_PACK,
                "message": "pack validation failed",
                "errors": errors,
            }
            return ResearchResult(
                ok=False,
                legacy_receipt=None,
                detail={"schema_version": SCHEMA_VERSION, "refusal": refusal},
                refusal=refusal,
            )

        pair = self._resolve_pair(pack, request.venue, request.pair)
        if pair is None:
            refusal = {
                "code": CODE_PACK_HAS_NO_MARKET,
                "message": (
                    f"pack has no market for {request.venue}"
                    if request.venue
                    else "This strategy names no market to test."
                ),
            }
            return ResearchResult(
                ok=False,
                legacy_receipt=None,
                detail={"schema_version": SCHEMA_VERSION, "refusal": refusal},
                refusal=refusal,
            )

        timeframe = request.timeframe or pack.get("timeframe") or ""
        if timeframe not in TF_MS:
            refusal = {
                "code": CODE_UNSUPPORTED_TIMEFRAME,
                "message": f"unsupported timeframe: {timeframe!r}",
            }
            return ResearchResult(
                ok=False,
                legacy_receipt=None,
                detail={"schema_version": SCHEMA_VERSION, "refusal": refusal},
                refusal=refusal,
            )

        fee_bps = int(request.fee_bps) if request.fee_bps is not None else self._default_fee(request.venue)
        slippage_bps = int(request.slippage_bps) if request.slippage_bps is not None else 5
        slippage_mult = float(request.slippage_mult) if request.slippage_mult is not None else 1.0

        candles, manifest_sha, refusal = self._resolve_candles(request, venue=request.venue, pair=pair, tf=timeframe)
        if refusal is not None:
            return ResearchResult(
                ok=False,
                legacy_receipt=None,
                detail={"schema_version": SCHEMA_VERSION, "refusal": refusal},
                refusal=refusal,
            )
        assert candles is not None and manifest_sha is not None

        if request.from_ms is not None:
            candles = [c for c in candles if c.ts_ms >= int(request.from_ms)]
        if request.to_ms is not None:
            candles = [c for c in candles if c.ts_ms <= int(request.to_ms)]
        if not candles:
            refusal = {
                "code": CODE_EMPTY_DATASET,
                "message": f"no candles after filtering (pair={pair})",
            }
            return ResearchResult(
                ok=False,
                legacy_receipt=None,
                detail={"schema_version": SCHEMA_VERSION, "refusal": refusal},
                refusal=refusal,
            )

        try:
            check_gaps(candles, timeframe, pair=pair, allow_gaps=request.allow_gaps)
        except GapError as exc:
            refusal = {
                "code": CODE_GAPPED_DATA,
                "message": str(exc),
            }
            return ResearchResult(
                ok=False,
                legacy_receipt=None,
                detail={"schema_version": SCHEMA_VERSION, "refusal": refusal},
                refusal=refusal,
            )

        if request.holdout_from_ms is not None or request.holdout_to_ms is not None:
            if (
                request.holdout_from_ms is None
                or request.holdout_to_ms is None
                or type(request.holdout_from_ms) is not int
                or type(request.holdout_to_ms) is not int
            ):
                refusal = {
                    "code": CODE_INVALID_HOLDOUT,
                    "message": "holdout bounds must be a pair of ints",
                }
                return ResearchResult(
                    ok=False,
                    legacy_receipt=None,
                    detail={"schema_version": SCHEMA_VERSION, "refusal": refusal},
                    refusal=refusal,
                )
            scored_from = candles[0].ts_ms
            scored_to = candles[-1].ts_ms
            try:
                assert_disjoint(
                    scored_from,
                    scored_to,
                    int(request.holdout_from_ms),
                    int(request.holdout_to_ms),
                )
            except HoldoutOverlap:
                refusal = {
                    "code": CODE_HOLDOUT_OVERLAP,
                    "message": "scored window overlaps the holdout window",
                }
                return ResearchResult(
                    ok=False,
                    legacy_receipt=None,
                    detail={"schema_version": SCHEMA_VERSION, "refusal": refusal},
                    refusal=refusal,
                )

        nodes = request.nodes if request.nodes is not None else []
        if not isinstance(nodes, list):
            refusal = {
                "code": CODE_INVALID_NODES,
                "message": "nodes must be a list when present",
            }
            return ResearchResult(
                ok=False,
                legacy_receipt=None,
                detail={"schema_version": SCHEMA_VERSION, "refusal": refusal},
                refusal=refusal,
            )
        decision_bar = len(candles) - 1
        evaluated: dict = {}
        runners: list[Backtester] = []

        def _evaluate(stripped: dict) -> list:
            evaluated["pack"] = stripped
            runner = Backtester(
                stripped,
                candles,
                starting_cash=Decimal(request.starting_cash),
                fee_bps=fee_bps,
                slippage_bps=slippage_bps,
                slippage_mult=slippage_mult,
            )
            runners.append(runner)
            return runner.run()

        try:
            records = prepare_v1(pack, nodes, decision_bar, _evaluate)
        except FutureData as exc:
            refusal = {
                "code": CODE_FUTURE_DATA,
                "message": str(exc),
                "node_id": exc.node_id,
                "index": exc.index,
            }
            return ResearchResult(
                ok=False,
                legacy_receipt=None,
                detail={"schema_version": SCHEMA_VERSION, "refusal": refusal},
                refusal=refusal,
            )
        except (DecimalException, OverflowError):
            refusal = {
                "code": CODE_NUMERIC_OUT_OF_RANGE,
                "message": NUMERIC_OUT_OF_RANGE_MESSAGE,
            }
            return ResearchResult(
                ok=False,
                legacy_receipt=None,
                detail={"schema_version": SCHEMA_VERSION, "refusal": refusal},
                refusal=refusal,
            )
        bt = runners[0]
        receipt_pack = evaluated["pack"]
        try:
            receipt = build_receipt(
                pack=receipt_pack,
                records=records,
                trade_count=bt.trade_count,
                data_manifest_sha256=manifest_sha,
                venue=request.venue,
                pair=pair,
                tf=timeframe,
                fee_bps=fee_bps,
                slippage_bps=slippage_bps,
                slippage_mult=slippage_mult,
                starting_cash=Decimal(request.starting_cash),
            )
        except (DecimalException, OverflowError):
            refusal = {
                "code": CODE_NUMERIC_OUT_OF_RANGE,
                "message": NUMERIC_OUT_OF_RANGE_MESSAGE,
            }
            return ResearchResult(
                ok=False,
                legacy_receipt=None,
                detail={"schema_version": SCHEMA_VERSION, "refusal": refusal},
                refusal=refusal,
            )

        if _receipt_has_non_finite(receipt):
            refusal = {
                "code": CODE_NUMERIC_OUT_OF_RANGE,
                "message": NUMERIC_OUT_OF_RANGE_MESSAGE,
            }
            return ResearchResult(
                ok=False,
                legacy_receipt=None,
                detail={"schema_version": SCHEMA_VERSION, "refusal": refusal},
                refusal=refusal,
            )

        trace = self._build_trace(receipt_pack, candles)
        detail = {
            "schema_version": SCHEMA_VERSION,
            "venue": request.venue,
            "pair": pair,
            "tf": timeframe,
            "bar_count": len(candles),
            "trade_count": bt.trade_count,
            "trace": trace,
            # Honesty label for Research UI: CSV pins are backtest/fixture,
            # never live market performance.
            "data_source": "pinned_csv" if request.dataset_csv is not None else "fetch",
        }
        # One leg derivation for the costs block and the trade list, read per
        # record; the fills side-car keys the same legs by bar_ts.
        legs = record_legs(
            records,
            starting_cash=Decimal(request.starting_cash),
            fee_bps=fee_bps,
            slippage_bps=slippage_bps,
            slippage_mult=slippage_mult,
        )
        fills = None if legs is None else legs_by_bar_ts(records, legs)
        costs: dict | None
        try:
            costs = cost_assumptions(
                legs,
                records,
                starting_cash=Decimal(request.starting_cash),
                fee_bps=fee_bps,
                slippage_bps=slippage_bps,
                slippage_mult=slippage_mult,
            )
        except (DecimalException, OverflowError):
            # The receipt already stands; costs are then reported unavailable.
            costs = None
        analytics: dict | None = None
        if with_analytics and _runs_targets(bt):
            try:
                analytics = research_analytics(
                    records,
                    stop_prices=[target.stop_price for target in bt.targets],
                    bar_ms=TF_MS.get(timeframe),
                    timeframe=timeframe,
                    starting_cash=Decimal(request.starting_cash),
                    fee_bps=fee_bps,
                    slippage_bps=slippage_bps,
                    slippage_mult=slippage_mult,
                )
            except ArithmeticError:
                # As for costs: the receipt stands and the analytics read unavailable.
                analytics = None
        return ResearchResult(
            ok=True,
            legacy_receipt=receipt,
            detail=detail,
            refusal=None,
            fills=fills,
            costs=costs,
            analytics=analytics,
        )

    def run_with_cost_reruns(self, request: ResearchRequest) -> ResearchResult:
        """Run ``request``, then rerun it with no costs and with stressed costs.

        The returned result is the nominal run's, with ``costs`` completed by
        ``gross_return_pct`` (0 bps fee, 0 bps slippage) and ``stressed``
        (``COST_STRESS_FACTOR`` times the fee and the slippage, same
        ``slippage_mult``). Each rerun is an ordinary ``run`` of the same
        request over the same scored window, so signals and stop levels are
        unchanged; only prices, fees and quantities differ. A rerun that
        refuses reports its return as ``None``. A nominal refusal is
        returned as is, with no reruns.
        """

        # Only the nominal run builds the trade list and risk metrics (when
        # this service builds them at all); the reruns need only their return.
        result = self.run(request)
        if not result.ok or result.costs is None:
            return result
        fee_bps = int(result.costs["fee_bps"])
        slippage_bps = int(result.costs["slippage_bps"])
        stressed_fee_bps = fee_bps * COST_STRESS_FACTOR
        stressed_slippage_bps = slippage_bps * COST_STRESS_FACTOR
        gross = self.cost_rerun_return_pct(request, fee_bps=0, slippage_bps=0)
        stressed = self.cost_rerun_return_pct(
            request,
            fee_bps=stressed_fee_bps,
            slippage_bps=stressed_slippage_bps,
        )
        costs = {
            **result.costs,
            "gross_return_pct": _decimal_text(gross),
            "stressed": {
                "factor": COST_STRESS_FACTOR,
                "fee_bps": stressed_fee_bps,
                "slippage_bps": stressed_slippage_bps,
                "slippage_mult": result.costs["slippage_mult"],
                "return_pct": _decimal_text(stressed),
            },
        }
        return replace(result, costs=costs)

    def cost_rerun_return_pct(
        self,
        request: ResearchRequest,
        *,
        fee_bps: int,
        slippage_bps: int,
    ) -> Decimal | None:
        """Rerun ``request`` at another fee and slippage; its exact return in percent.

        ``None`` when the rerun refuses (for example it leaves the engine's
        numeric range) or reports no return. The rerun builds no trade list
        or risk metrics: only the nominal run's are reported.
        """

        rerun = self.run(
            replace(request, fee_bps=int(fee_bps), slippage_bps=int(slippage_bps)),
            with_analytics=False,
        )
        if not rerun.ok or rerun.costs is None:
            return None
        net = rerun.costs.get("net_return_pct")
        return Decimal(net) if isinstance(net, str) else None

    # ---- validation ------------------------------------------------------

    def _validate_request(self, request: ResearchRequest) -> dict | None:
        if not isinstance(request.pack_path, Path):
            request = ResearchRequest(**{**request.__dict__, "pack_path": Path(request.pack_path)})
        if request.venue and request.venue not in _paper_taker_bps():
            return {
                "code": CODE_UNKNOWN_VENUE,
                "message": f"unknown venue: {request.venue}",
            }
        if request.dataset_csv is None and self._fetch is None:
            return {
                "code": CODE_NO_DATASET_AND_NO_FETCH,
                "message": "no dataset and no fetch injected",
            }
        return None

    # ---- helpers ---------------------------------------------------------

    def _load_pack(self, path: Path) -> dict | None:
        if not path.exists():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return None
        return data if isinstance(data, dict) else None

    def _resolve_pair(self, pack: dict, venue: str, pair: str | None = None) -> str | None:
        for m in pack.get("markets") or []:
            if m.get("venue") == venue and m.get("pair") and (pair is None or m["pair"] == pair):
                return str(m["pair"])
        return None

    def _default_fee(self, venue: str) -> int:
        return _paper_taker_bps().get(venue, 120)

    def _resolve_candles(
        self,
        request: ResearchRequest,
        *,
        venue: str,
        pair: str,
        tf: str,
    ) -> tuple[list[Candle] | None, str | None, dict | None]:
        """Return (candles, manifest_sha, refusal). Exactly one of candles and refusal is set."""
        if request.dataset_csv is not None:
            csv_path = Path(request.dataset_csv)
            if not csv_path.exists():
                refusal = {
                    "code": CODE_INVALID_DATASET,
                    "message": f"dataset file not found: {csv_path}",
                }
                return None, None, refusal
            try:
                body = csv_path.read_bytes()
                candles = _parse_csv(body)
                digest = sha256_bytes(body)
            except (OSError, ValueError) as exc:
                refusal = {
                    "code": CODE_INVALID_DATASET,
                    "message": f"dataset unreadable: {type(exc).__name__}",
                }
                return None, None, refusal
        else:
            assert self._fetch is not None
            try:
                fetched = self._fetch(venue, pair, tf)
            except (OSError, ValueError, TypeError, RuntimeError, TimeoutError) as exc:
                refusal = {
                    "code": CODE_INVALID_DATASET,
                    "message": f"fetch failed: {type(exc).__name__}",
                }
                return None, None, refusal
            candles = list(fetched or [])
            digest = hashlib.sha256(_candles_to_canonical_bytes(candles)).hexdigest()

        if not candles:
            refusal = {
                "code": CODE_EMPTY_DATASET,
                "message": f"no candles for {venue} {pair} {tf}",
            }
            return None, None, refusal

        try:
            check_gaps(candles, tf, pair=pair, allow_gaps=request.allow_gaps)
        except GapError as exc:
            refusal = {
                "code": CODE_GAPPED_DATA,
                "message": str(exc),
            }
            return None, None, refusal

        return candles, digest, None

    # ---- trace -----------------------------------------------------------

    def _build_trace(self, pack: dict, candles: list[Candle]) -> list[dict]:
        """Replay-mode trace builder. Delegates to the shared builder.

        Replay and paper both call `shared_decision_trace(pack, candles)`
        in `krellbot.domain.trace`; this method is a thin shim that
        keeps the call site readable. The trace explains evaluator
        output, not venue execution or fill certainty.
        """
        return shared_decision_trace(pack, candles)


# ---- venues --------------------------------------------------------------


def _paper_taker_bps() -> dict[str, int]:
    """Taker fee in basis points for every paper venue, the same table paper fills use."""
    from krellbot.application.paper import _PAPER_TAKER_BPS

    return _PAPER_TAKER_BPS


# ---- costs ---------------------------------------------------------------


def cost_assumptions(
    record_fill_legs: list[list[dict]] | None,
    records: list[BarRecord],
    *,
    starting_cash: Decimal,
    fee_bps: int,
    slippage_bps: int,
    slippage_mult: float,
) -> dict:
    """Build the nominal costs block for one completed backtest.

    ``record_fill_legs`` is ``krellbot.backtest.trades.record_legs`` output
    for ``records``: each record's legs, including the entry leg an
    entry-candle stop drops from `BarRecord.fill`, reconciled with the
    ledger. They are read per record, the way the trade list reads them, so
    the two agree even when a dataset repeats a bar timestamp. The block
    names the fee model, the fee and slippage in force, the Decimal total of
    every leg's fee and the run's exact return. When the legs could not be
    reconciled (``record_fill_legs`` is None) the fee total and fill count
    are ``None``, never a guess. Money and returns are plain Decimal text
    (no exponent); counts and basis points are ints.
    `ResearchService.run_with_cost_reruns` adds the zero-cost and stressed
    reruns. These are backtest figures, not live trading costs.
    """

    legs = None if record_fill_legs is None else [leg for bar in record_fill_legs for leg in bar]
    total_fees = None if legs is None else sum((leg["fee"] for leg in legs), _ZERO)
    net = _return_pct(records[-1].equity, starting_cash) if records else None
    return {
        "schema_version": COSTS_SCHEMA_VERSION,
        "basis": "backtest",
        "fee_model": FEE_MODEL,
        "fee_bps": int(fee_bps),
        "slippage_bps": int(slippage_bps),
        "slippage_mult": float(slippage_mult),
        "starting_cash": _decimal_text(starting_cash),
        "fill_count": None if legs is None else len(legs),
        "total_fees": _decimal_text(total_fees),
        "net_return_pct": _decimal_text(net),
    }


def _return_pct(final_equity: Decimal, starting_cash: Decimal) -> Decimal:
    return (final_equity / starting_cash - _ONE) * _HUNDRED


# ---- analytics -----------------------------------------------------------

ANALYTICS_SCHEMA_VERSION = "1"


def _runs_targets(runner: object) -> bool:
    """Whether ``runner`` can name the per-bar targets it ran.

    The engine's ``Backtester`` always can (``Backtester.targets``), so for
    it this is always True: a missing or inconsistent ``targets`` then
    raises in ``round_trips`` instead of reading as unavailable. Only a
    stand-in that is not the engine's class and has no ``targets`` at all
    (the holdout tests' recording spies implement just ``run`` and
    ``trade_count``) gets no analytics, and its run stands.
    """
    return isinstance(runner, backtest_engine.Backtester) or hasattr(runner, "targets")


def research_analytics(
    records: list[BarRecord],
    *,
    stop_prices: list[Decimal | None],
    bar_ms: int | None,
    timeframe: str,
    starting_cash: Decimal,
    fee_bps: int,
    slippage_bps: int,
    slippage_mult: float,
) -> dict:
    """Build the trade list and risk metrics block for one completed backtest.

    The trade list (``krellbot.backtest.trades.round_trips``) comes from the
    records and the same per-record fill legs as the costs block; win rate,
    profit factor and expectancy come from that list, and volatility,
    Sharpe, Sortino and the longest drawdown from the per-bar equity
    (``krellbot.backtest.metrics``). When the legs do not reconcile the
    trade fields are ``None``, never a guess. Money, prices and ratios are
    plain Decimal text; counts, bars and timestamps are ints. Definitions
    are in docs/metrics.md. These are backtest figures, not market
    performance; fee totals and fee impact are the costs block's.
    """

    trade_list = round_trips(
        records,
        stop_prices=stop_prices,
        starting_cash=starting_cash,
        fee_bps=fee_bps,
        slippage_bps=slippage_bps,
        slippage_mult=slippage_mult,
    )
    curve = [(r.ts_ms, r.equity) for r in records]
    returns = return_risk(curve, bar_ms)
    spell = longest_drawdown(curve)
    stats = trade_stats(trade_list.trips) if trade_list is not None else None
    trades = (
        trade_list_to_json(trade_list)
        if trade_list is not None
        else {"trades": None, "open_trade": None, "missed_entries": None}
    )
    return {
        "schema_version": ANALYTICS_SCHEMA_VERSION,
        "basis": "backtest",
        "tf": timeframe,
        "bar_count": len(records),
        **trades,
        "risk": {
            "return_count": returns.return_count,
            "bars_per_year": _decimal_text(returns.bars_per_year),
            "volatility_pct": _decimal_text(returns.volatility_pct),
            "sharpe": _decimal_text(returns.sharpe),
            "sortino": _decimal_text(returns.sortino),
            "longest_drawdown": {
                "bars": spell.bars,
                "start_ts_ms": spell.start_ts_ms,
                "end_ts_ms": spell.end_ts_ms,
                "recovered": spell.recovered,
            },
            "trade_count": None if stats is None else stats.trade_count,
            "wins": None if stats is None else stats.wins,
            "losses": None if stats is None else stats.losses,
            "win_rate_pct": None if stats is None else _decimal_text(stats.win_rate_pct),
            "profit_factor": None if stats is None else _decimal_text(stats.profit_factor),
            "expectancy": None if stats is None else _decimal_text(stats.expectancy),
        },
    }


def _decimal_text(value: Decimal | None) -> str | None:
    """Render a Decimal as plain fixed-point text, or ``None``."""
    if value is None:
        return None
    return format(value, "f")


def _candles_to_canonical_bytes(candles: list[Candle]) -> bytes:
    """Render a candle list into canonical bytes for sha256.

    The same shape `krellbot.data.cache._render_csv` uses, but bypasses
    the on-disk path so the injected-fetch research path has a stable
    digest without writing a temp file.
    """
    parts = ["ts_ms,open,high,low,close,volume"]
    for c in candles:
        parts.append(f"{c.ts_ms},{c.open},{c.high},{c.low},{c.close},{c.volume}")
    return ("\n".join(parts) + "\n").encode("utf-8")


def fills_to_json(fills: dict[int, list[dict]]) -> dict[str, list[dict]]:
    """Render `ResearchResult.fills` for JSON: string `bar_ts` keys, plain decimal strings."""
    return {
        str(bar_ts): [
            {
                "side": leg["side"],
                "price": format(leg["price"], "f"),
                "qty": format(leg["qty"], "f"),
                "fee": format(leg["fee"], "f"),
                "is_stop": bool(leg["is_stop"]),
            }
            for leg in legs
        ]
        for bar_ts, legs in fills.items()
    }


def _receipt_has_non_finite(value: object) -> bool:
    """Return True if ``value`` is or contains a non-finite float.

    Walks dicts, lists, and tuples. Strings, ints, bools, None, and
    Decimals are always finite. The browser cannot parse ``Infinity``
    or ``NaN`` in JSON, so any receipt containing one of these floats
    must be rejected before it is handed back to the caller.
    """
    if isinstance(value, float):
        return not math.isfinite(value)
    if isinstance(value, dict):
        return any(_receipt_has_non_finite(v) for v in value.values())
    if isinstance(value, (list, tuple)):
        return any(_receipt_has_non_finite(v) for v in value)
    return False
