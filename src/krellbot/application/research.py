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
    force, the Decimal total of every fee in `fills` and the run's exact
    return. It lives beside `legacy_receipt` and `detail`, never inside
    them. `run` constructs the backtester once; `run_with_cost_reruns` adds
    the return of a zero-cost rerun and of a rerun at twice the fee and
    slippage.
  * Once the scored window resolves, the result carries `coverage` (see
    `coverage_manifest`), refusals after that point included. It too lives
    beside `legacy_receipt` and `detail`, never inside them.
  * A request's `pin_id` is checked against the persisted window pins
    (`research.window_pins`): a pinned window that resolves to other bytes
    refuses with `window_changed`. The service only reads the pin store;
    the job layer records a pin only for a job that succeeds.
  * Every run of a pack with an `id` is checked against the holdout locked
    for its `(id, venue, pair, timeframe)` (`research.holdout_locks`), where
    the timeframe is the one the pack declares, whatever the request names:
    other declared bounds refuse with `holdout_lock_changed`, and a scored
    window that overlaps the lock refuses with `holdout_overlap` unless the
    request is a confirmation run (`confirmation=True`). Holdout bounds whose
    start is after their end refuse with `invalid_holdout`. The service only
    reads the lock store; a success that declared bounds or confirmed
    carries `holdout_check`, from which the job layer records the lock or
    the reveal with its own clock.
"""

from __future__ import annotations

import hashlib
import json
import math
from bisect import bisect_left, bisect_right
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from decimal import Decimal, DecimalException
from pathlib import Path

from krellbot.backtest.engine import Backtester, BarRecord
from krellbot.backtest.receipt import build_receipt
from krellbot.data import TF_MS, GapError, check_gaps
from krellbot.data.cache import dataset_version_path, parse_csv_with_counts, sha256_bytes
from krellbot.domain.trace import shared_decision_trace
from krellbot.pack import lint as kb_pack_lint
from krellbot.pack.model import Candle
from krellbot.research.datasets import coverage_label, manifest_for_sha256
from krellbot.research.holdout import HoldoutOverlap, assert_disjoint
from krellbot.research.holdout_locks import (
    CODE_HOLDOUT_NOT_LOCKED,
    HOLDOUT_ORDER_MESSAGE,
    HoldoutCheck,
    HoldoutLockKey,
    HoldoutLockRefusal,
    check_holdout_lock,
    refusal_message,
)
from krellbot.research.window_pins import (
    CODE_INVALID_PIN_ID,
    CODE_WINDOW_CHANGED,
    CODE_WINDOW_PINS_UNREADABLE,
    INVALID_PIN_ID_MESSAGE,
    WindowPin,
    WindowPinChanged,
    WindowPinsUnreadable,
    check_window_pin,
    is_valid_pin_id,
)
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

COVERAGE_SCHEMA_VERSION = "1"
# How many missing timestamps a coverage manifest lists.
COVERAGE_MISSING_SAMPLE = 20
# Every candle timestamp is its bar's open (`data.candles.drop_forming`).
TIMESTAMP_SEMANTIC = "bar_open"
# A dataset CSV the run cannot tie to its own venue's content-addressed cache.
SOURCE_KIND_USER_CSV = "user CSV — venue not verified"
# Candles an injected fetch returned; the service cannot verify their source.
SOURCE_KIND_FETCHED = "fetched candles — venue not verified"
# The canonical candle CSV header the window digest starts from.
_CANONICAL_HEADER = b"ts_ms,open,high,low,close,volume\n"
# Rows encoded per hash update when the window digest is streamed.
_HASH_BLOCK_ROWS = 4096

_ZERO = Decimal(0)
_ONE = Decimal(1)
_HUNDRED = Decimal(100)
_TEN_THOUSAND = Decimal(10000)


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
    # Names a persisted window pin (`research.window_pins`); None runs unpinned.
    pin_id: str | None = None
    # Only ``True`` asks to score a locked holdout; the job layer records it as a reveal.
    confirmation: bool = False


@dataclass(frozen=True)
class ResearchResult:
    """Versioned research result.

    `legacy_receipt` is the byte-compatible CLI receipt shape (or None on a
    refusal). `detail` is the versioned object that carries the refusal code
    or the decision trace; it is always present and starts with
    `schema_version: "1"`.

    `fills` maps each `bar_ts` that filled to its simulated legs, in the
    order they executed (see `bar_fills`). It is None on a refusal, or when
    the legs could not be reconciled with the ledger; never a guess.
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
    # The scored window's coverage manifest (see `coverage_manifest`), set
    # once the window resolved, refusals included; ``None`` before that.
    # Never part of `legacy_receipt` or `detail`.
    coverage: dict | None = None
    # On a success that declared holdout bounds or confirmed a locked holdout,
    # what the job layer records (`research.holdout_locks.HoldoutCheck`);
    # ``None`` otherwise. Never part of `legacy_receipt` or `detail`.
    holdout_check: HoldoutCheck | None = None


class ResearchService:
    """Callable v1 research boundary.

    The service has no internal `time.time()`, no internal keyring call,
    and no internal HTTP call. The only environment reading is the
    supplied `home`; the only external I/O is the optional `fetch`
    callable and the explicit `dataset_csv`.
    """

    def __init__(self, home: Path, *, fetch: FetchFn | None = None) -> None:
        self._home = Path(home)
        self._fetch = fetch

    @property
    def home(self) -> Path:
        return self._home

    # ---- public ----------------------------------------------------------

    def run(self, request: ResearchRequest) -> ResearchResult:
        """Run a research request and return a typed result.

        The return is always a `ResearchResult`; refusals come back with
        `ok=False`, `legacy_receipt=None`, and `detail["refusal"]` set.
        Successes come back with `ok=True`, the locked `legacy_receipt`,
        and `detail["trace"]` populated. A result reached after the scored
        window resolved, refusal or success, also carries `coverage`.
        """
        resolved: dict = {}
        result = self._run(request, resolved)
        coverage = resolved.get("coverage")
        return result if coverage is None else replace(result, coverage=coverage)

    def _run(self, request: ResearchRequest, resolved: dict, *, with_coverage: bool = True) -> ResearchResult:
        """`run`'s body; records the window's coverage in `resolved` once known.

        A cost rerun passes ``with_coverage=False``: it scores the nominal
        run's window again, so it neither rebuilds the coverage manifest nor
        checks the window pin (`run_with_cost_reruns` ties it to the nominal
        run's bytes instead).
        """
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

        candles, manifest_sha, dropped_at, refusal = self._resolve_candles(
            request, venue=request.venue, pair=pair, tf=timeframe
        )
        if refusal is not None:
            return ResearchResult(
                ok=False,
                legacy_receipt=None,
                detail={"schema_version": SCHEMA_VERSION, "refusal": refusal},
                refusal=refusal,
            )
        assert candles is not None and manifest_sha is not None

        dataset = candles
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

        if with_coverage:
            coverage = coverage_manifest(
                candles,
                tf=timeframe,
                venue=request.venue,
                pair=pair,
                data_manifest_sha256=manifest_sha,
                source_kind=self._source_kind(request, pair=pair, tf=timeframe, digest=manifest_sha),
                dropped_rows=_window_dropped_rows(dataset, candles, dropped_at),
            )
            resolved["coverage"] = coverage

            if request.pin_id is not None:
                refusal = self._check_window_pin(request.pin_id, coverage)
                if refusal is not None:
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

        declared: tuple[int, int] | None = None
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
            if request.holdout_from_ms > request.holdout_to_ms:
                # Swapped bounds would lock a holdout that guards nothing.
                refusal = {"code": CODE_INVALID_HOLDOUT, "message": HOLDOUT_ORDER_MESSAGE}
                return ResearchResult(
                    ok=False,
                    legacy_receipt=None,
                    detail={"schema_version": SCHEMA_VERSION, "refusal": refusal},
                    refusal=refusal,
                )
            declared = (int(request.holdout_from_ms), int(request.holdout_to_ms))

        scored_from = candles[0].ts_ms
        scored_to = candles[-1].ts_ms
        confirmation = request.confirmation is True
        # The lock is the strategy's: keyed by the timeframe its pack declares,
        # so a request that names another timeframe still meets it.
        pack_timeframe = pack.get("timeframe")
        lock_timeframe = pack_timeframe if isinstance(pack_timeframe, str) and pack_timeframe in TF_MS else timeframe
        holdout_check, refusal = self._check_holdout_lock(
            pack,
            venue=request.venue,
            pair=pair,
            tf=lock_timeframe,
            declared=declared,
            scored_from_ms=scored_from,
            scored_to_ms=scored_to,
            confirmation=confirmation,
        )
        if refusal is not None:
            return ResearchResult(
                ok=False,
                legacy_receipt=None,
                detail={"schema_version": SCHEMA_VERSION, "refusal": refusal},
                refusal=refusal,
            )

        # A confirmation run's declared bounds are the lock it may score; the
        # lock check above has already held its window to them.
        if declared is not None and not confirmation:
            try:
                assert_disjoint(scored_from, scored_to, declared[0], declared[1])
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
        fills = bar_fills(
            records,
            starting_cash=Decimal(request.starting_cash),
            fee_bps=fee_bps,
            slippage_bps=slippage_bps,
            slippage_mult=slippage_mult,
        )
        costs: dict | None
        try:
            costs = cost_assumptions(
                fills,
                records,
                starting_cash=Decimal(request.starting_cash),
                fee_bps=fee_bps,
                slippage_bps=slippage_bps,
                slippage_mult=slippage_mult,
            )
        except (DecimalException, OverflowError):
            # The receipt already stands; costs are then reported unavailable.
            costs = None
        return ResearchResult(
            ok=True,
            legacy_receipt=receipt,
            detail=detail,
            refusal=None,
            fills=fills,
            costs=costs,
            holdout_check=holdout_check,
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

        The reruns reuse the nominal run's coverage rather than rebuild it,
        and each must read the very bytes the nominal receipt names: a rerun
        that finds the dataset changed reports ``None``, never a return over
        other data.
        """

        result = self.run(request)
        if not result.ok or result.costs is None:
            return result
        fee_bps = int(result.costs["fee_bps"])
        slippage_bps = int(result.costs["slippage_bps"])
        stressed_fee_bps = fee_bps * COST_STRESS_FACTOR
        stressed_slippage_bps = slippage_bps * COST_STRESS_FACTOR
        receipt = result.legacy_receipt if isinstance(result.legacy_receipt, dict) else {}
        data_sha = receipt.get("data_manifest_sha256")
        data_sha = data_sha if isinstance(data_sha, str) else None
        gross = self.cost_rerun_return_pct(request, fee_bps=0, slippage_bps=0, data_manifest_sha256=data_sha)
        stressed = self.cost_rerun_return_pct(
            request,
            fee_bps=stressed_fee_bps,
            slippage_bps=stressed_slippage_bps,
            data_manifest_sha256=data_sha,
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
        data_manifest_sha256: str | None = None,
    ) -> Decimal | None:
        """Rerun ``request`` at another fee and slippage; its exact return in percent.

        ``None`` when the rerun refuses (for example it leaves the engine's
        numeric range) or reports no return, and, when
        ``data_manifest_sha256`` is given, when the rerun read other dataset
        bytes than that digest names. The rerun builds no coverage manifest
        and checks no window pin: it scores the window its caller already
        resolved.
        """

        rerun_request = replace(request, fee_bps=int(fee_bps), slippage_bps=int(slippage_bps), pin_id=None)
        rerun = self._run(rerun_request, {}, with_coverage=False)
        if not rerun.ok or rerun.costs is None:
            return None
        if data_manifest_sha256 is not None and (
            not isinstance(rerun.legacy_receipt, dict)
            or rerun.legacy_receipt.get("data_manifest_sha256") != data_manifest_sha256
        ):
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
        if request.pin_id is not None and not is_valid_pin_id(request.pin_id):
            return {"code": CODE_INVALID_PIN_ID, "message": INVALID_PIN_ID_MESSAGE}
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
    ) -> tuple[list[Candle] | None, str | None, tuple[int, ...] | None, dict | None]:
        """Return (candles, manifest_sha, dropped_at, refusal).

        Exactly one of candles and refusal is set. `dropped_at` places each
        dataset CSV row the parser skipped (see `parse_csv_with_counts`); it
        is None for fetched candles, which have no rows to drop.
        """
        dropped_at: tuple[int, ...] | None = None
        if request.dataset_csv is not None:
            csv_path = Path(request.dataset_csv)
            if not csv_path.exists():
                refusal = {
                    "code": CODE_INVALID_DATASET,
                    "message": f"dataset file not found: {csv_path}",
                }
                return None, None, None, refusal
            try:
                body = csv_path.read_bytes()
                parsed = parse_csv_with_counts(body)
                candles = parsed.candles
                dropped_at = parsed.dropped_at
                digest = sha256_bytes(body)
            except (OSError, ValueError) as exc:
                refusal = {
                    "code": CODE_INVALID_DATASET,
                    "message": f"dataset unreadable: {type(exc).__name__}",
                }
                return None, None, None, refusal
        else:
            assert self._fetch is not None
            try:
                fetched = self._fetch(venue, pair, tf)
            except (OSError, ValueError, TypeError, RuntimeError, TimeoutError) as exc:
                refusal = {
                    "code": CODE_INVALID_DATASET,
                    "message": f"fetch failed: {type(exc).__name__}",
                }
                return None, None, None, refusal
            candles = list(fetched or [])
            digest = hashlib.sha256(_candles_to_canonical_bytes(candles)).hexdigest()

        if not candles:
            refusal = {
                "code": CODE_EMPTY_DATASET,
                "message": f"no candles for {venue} {pair} {tf}",
            }
            return None, None, None, refusal

        try:
            check_gaps(candles, tf, pair=pair, allow_gaps=request.allow_gaps)
        except GapError as exc:
            refusal = {
                "code": CODE_GAPPED_DATA,
                "message": str(exc),
            }
            return None, None, None, refusal

        return candles, digest, dropped_at, None

    def _source_kind(self, request: ResearchRequest, *, pair: str, tf: str, digest: str) -> str:
        """Where the run's candles came from, as far as the service can tell.

        A dataset CSV counts as the content-addressed cache only when its path
        is this home's `dataset_version_path` for the run's own venue, pair,
        timeframe and the digest of the bytes just read; any other CSV is a
        user CSV whose venue the service cannot verify.
        """
        if request.dataset_csv is None:
            return SOURCE_KIND_FETCHED
        try:
            version_path = dataset_version_path(self._home, request.venue, pair, tf, digest)
            cached = Path(request.dataset_csv).resolve() == version_path.resolve()
        except (OSError, ValueError):
            cached = False
        if cached:
            return f"content-addressed cache {request.venue}/{pair}/{tf}"
        return SOURCE_KIND_USER_CSV

    def _check_holdout_lock(
        self,
        pack: dict,
        *,
        venue: str,
        pair: str,
        tf: str,
        declared: tuple[int, int] | None,
        scored_from_ms: int,
        scored_to_ms: int,
        confirmation: bool,
    ) -> tuple[HoldoutCheck | None, dict | None]:
        """Check the run against its key's holdout lock; read-only.

        Returns ``(check, refusal)``: ``check`` names what the job layer
        records for a run that declared bounds or confirmed, ``refusal`` the
        refusal of a run the lock does not allow. The lock's key is the
        pack's ``id``, the run's venue and pair, and ``tf``: the timeframe
        the pack declares. A refusal's message is fixed text for its code,
        naming this run's own key (`refusal_message`), never the exception.
        """
        strategy_id = pack.get("id")
        if not isinstance(strategy_id, str) or not strategy_id:
            if confirmation:
                return None, {
                    "code": CODE_HOLDOUT_NOT_LOCKED,
                    "message": refusal_message(CODE_HOLDOUT_NOT_LOCKED, None),
                }
            return None, None
        key = HoldoutLockKey(strategy_id=strategy_id, venue=venue, pair=pair, tf=tf)
        try:
            check_holdout_lock(
                self._home,
                key,
                declared=declared,
                scored_from_ms=scored_from_ms,
                scored_to_ms=scored_to_ms,
                confirmation=confirmation,
            )
        except HoldoutLockRefusal as exc:
            return None, {"code": exc.code, "message": refusal_message(exc.code, key)}
        if declared is None and not confirmation:
            return None, None
        check = HoldoutCheck(
            key=key,
            declared_from_ms=None if declared is None else declared[0],
            declared_to_ms=None if declared is None else declared[1],
            confirmation=confirmation,
            scored_from_ms=scored_from_ms,
            scored_to_ms=scored_to_ms,
        )
        return check, None

    def _check_window_pin(self, pin_id: str, coverage: dict) -> dict | None:
        """Refuse when `pin_id` is pinned to another window; read-only."""
        try:
            check_window_pin(self._home, pin_id, window_pin_for(coverage))
        except WindowPinChanged as exc:
            return {"code": CODE_WINDOW_CHANGED, "message": str(exc)}
        except WindowPinsUnreadable as exc:
            return {"code": CODE_WINDOW_PINS_UNREADABLE, "message": str(exc)}
        return None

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


# ---- coverage ------------------------------------------------------------


def coverage_manifest(
    candles: list[Candle],
    *,
    tf: str,
    venue: str,
    pair: str,
    data_manifest_sha256: str,
    source_kind: str,
    dropped_rows: int | None,
) -> dict:
    """Describe the coverage of one scored window, after window filtering.

    ``candles`` is the window as the backtest scores it, duplicates
    included, in non-decreasing time order (the gap check has already
    refused anything else). The window is recorded through
    `research.datasets.manifest_for_sha256` (`manifest_for` for a digest
    streamed row by row), so ``window_sha256`` hashes exactly the
    window-filtered candles in their canonical CSV form.

    The timeframe grid is the phase most of the window's distinct
    timestamps share (the hour for hourly bars), so one stray bar neither
    shifts the grid nor invents gaps. ``expected_bars`` counts the grid
    slots from the first to the last slot inside the window; for a window
    on its grid that is the gap check's ``(last - first) // tf + 1``.
    `check_gaps` counts rows, so a duplicate timestamp inflates the bar
    count and hides a gap from it; here a missing bar is a grid slot that
    no distinct timestamp fills, and ``missing_first`` lists the first
    `COVERAGE_MISSING_SAMPLE` of them. ``off_grid_count`` counts the
    distinct timestamps off that grid: the backtest scores them, but they
    fill no slot. ``label`` is `coverage_label` of the manifest, and reads
    "incomplete" as well when any bar is off the grid.

    ``duplicate_count`` is the window's candles whose timestamp an earlier
    candle already has. ``dropped_rows`` is the caller's count of the
    dataset rows between the window's first and last bar that did not
    parse (see `_window_dropped_rows`), or None for fetched candles.
    """

    tf_ms = TF_MS[tf]
    first = candles[0].ts_ms
    last = candles[-1].ts_ms
    distinct = {c.ts_ms for c in candles}
    phases = Counter(ts % tf_ms for ts in distinct)
    top = max(phases.values())
    phase = min(p for p, count in phases.items() if count == top)
    first_slot = first + (phase - first) % tf_ms
    last_slot = last - (last - phase) % tf_ms
    expected = (last_slot - first_slot) // tf_ms + 1
    on_grid = phases[phase]
    off_grid = len(distinct) - on_grid
    missing_count = expected - on_grid
    missing_first: list[int] = []
    slot = 0
    # Each step finds a present bar or a missing one, so this stops within
    # (bars present + the sample size) steps on any window.
    while slot < expected and len(missing_first) < min(missing_count, COVERAGE_MISSING_SAMPLE):
        ts = first_slot + slot * tf_ms
        if ts not in distinct:
            missing_first.append(ts)
        slot += 1
    manifest = manifest_for_sha256(
        _window_sha256(candles),
        source=source_kind,
        source_version=data_manifest_sha256,
        venue=venue,
        pair=pair,
        tf=tf,
        window_from_ms=first,
        window_to_ms=last,
        timestamp_semantic=TIMESTAMP_SEMANTIC,
        missing_bars=missing_first,
    )
    label = coverage_label(manifest) if off_grid == 0 else "incomplete"
    return {
        "schema_version": COVERAGE_SCHEMA_VERSION,
        "label": label,
        "source_kind": source_kind,
        "venue": manifest.venue,
        "pair": manifest.pair,
        "tf": manifest.tf,
        "timestamp_semantic": manifest.timestamp_semantic,
        "data_manifest_sha256": data_manifest_sha256,
        "window_sha256": manifest.content_sha256,
        "first_bar_ms": manifest.window_from_ms,
        "last_bar_ms": manifest.window_to_ms,
        "bar_count": len(candles),
        "expected_bars": expected,
        "missing_count": missing_count,
        "missing_first": list(manifest.missing_bars),
        "off_grid_count": off_grid,
        "duplicate_count": len(candles) - len(distinct),
        "dropped_rows": dropped_rows,
    }


def _window_sha256(candles: list[Candle]) -> str:
    """sha256 of `_candles_to_canonical_bytes(candles)`, streamed a block of rows at a time."""

    digest = hashlib.sha256(_CANONICAL_HEADER)
    rows: list[str] = []
    for c in candles:
        rows.append(f"{c.ts_ms},{c.open},{c.high},{c.low},{c.close},{c.volume}\n")
        if len(rows) == _HASH_BLOCK_ROWS:
            digest.update("".join(rows).encode("utf-8"))
            rows.clear()
    if rows:
        digest.update("".join(rows).encode("utf-8"))
    return digest.hexdigest()


def _window_dropped_rows(
    dataset: list[Candle],
    window: list[Candle],
    dropped_at: tuple[int, ...] | None,
) -> int | None:
    """How many dataset rows that did not parse sit between the window's first and last bar.

    ``dropped_at`` places each dropped row by the number of candles parsed
    before it (`parse_csv_with_counts`). The dataset is in non-decreasing
    time order, so the window is the contiguous run of candles from its
    first timestamp to its last; a dropped row counts when a window candle
    comes both before and after it in the file. None for fetched candles.
    """

    if dropped_at is None:
        return None
    stamps = [c.ts_ms for c in dataset]
    start = bisect_left(stamps, window[0].ts_ms)
    end = bisect_right(stamps, window[-1].ts_ms) - 1
    return sum(1 for position in dropped_at if start < position <= end)


def window_pin_for(coverage: dict) -> WindowPin:
    """The window pin a `coverage_manifest` names: its market, first and last bar, and bytes."""

    return WindowPin(
        venue=coverage["venue"],
        pair=coverage["pair"],
        tf=coverage["tf"],
        window_from_ms=coverage["first_bar_ms"],
        window_to_ms=coverage["last_bar_ms"],
        window_sha256=coverage["window_sha256"],
    )


# ---- costs ---------------------------------------------------------------


def cost_assumptions(
    fills: dict[int, list[dict]] | None,
    records: list[BarRecord],
    *,
    starting_cash: Decimal,
    fee_bps: int,
    slippage_bps: int,
    slippage_mult: float,
) -> dict:
    """Build the nominal costs block for one completed backtest.

    ``fills`` is `bar_fills` output for ``records``: every leg, including the
    entry leg an entry-candle stop drops from `BarRecord.fill`, reconciled
    with the ledger. The block names the fee model, the fee and slippage in
    force, the Decimal total of every leg's fee and the run's exact return.
    When the legs could not be reconciled (``fills`` is None) the fee total
    and fill count are ``None``, never a guess. Money and returns are plain
    Decimal text (no exponent); counts and basis points are ints.
    `ResearchService.run_with_cost_reruns` adds the zero-cost and stressed
    reruns. These are backtest figures, not live trading costs.
    """

    legs = None if fills is None else [leg for bar_legs in fills.values() for leg in bar_legs]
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


def bar_fills(
    records: list[BarRecord],
    *,
    starting_cash: Decimal,
    fee_bps: int,
    slippage_bps: int,
    slippage_mult: float,
) -> dict[int, list[dict]] | None:
    """Return the backtest's simulated fills keyed by the `bar_ts` they filled on.

    Each leg is `{side, price, qty, fee, is_stop}` with exact Decimal values,
    in execution order. A zero-quantity buy bought nothing and is left out.

    `BarRecord.fill` keeps one slot per bar. When a fresh long is stopped on
    its own entry candle, that slot holds only the stop, so the entry leg is
    rebuilt here exactly as `Backtester._execute_pending` priced it: the
    bar's open plus slippage, the stop's quantity, and the fee on that cost.
    Every bar's legs must reproduce the ledger's `cash_after` and
    `qty_after` exactly; if any bar does not, this returns None rather than
    report fills that disagree with the result.
    """
    fee = Decimal(int(fee_bps))
    slip = (Decimal(int(slippage_bps)) / _TEN_THOUSAND) * Decimal(str(slippage_mult))
    out: dict[int, list[dict]] = {}
    cash = Decimal(starting_cash)
    qty = Decimal(0)
    for record in records:
        legs: list[dict] = []
        slot = record.fill
        if slot is not None:
            if slot["side"] == "sell" and slot["is_stop"] and qty == 0:
                # Entry-candle stop: the buy filled at this bar's open first.
                price = record.open * (Decimal(1) + slip)
                legs.append(
                    {
                        "side": "buy",
                        "price": price,
                        "qty": slot["qty"],
                        "fee": slot["qty"] * price * fee / _TEN_THOUSAND,
                        "is_stop": False,
                    }
                )
            if slot["qty"] > 0:
                legs.append(
                    {
                        "side": slot["side"],
                        "price": slot["price"],
                        "qty": slot["qty"],
                        "fee": slot["fee"],
                        "is_stop": bool(slot["is_stop"]),
                    }
                )
        for leg in legs:
            amount = leg["qty"] * leg["price"]
            if leg["side"] == "buy":
                cash -= amount + leg["fee"]
                qty += leg["qty"]
            else:
                cash += amount - leg["fee"]
                qty -= leg["qty"]
        if cash != record.cash_after or qty != record.qty_after:
            return None
        if legs:
            out[record.ts_ms] = legs
    return out


def fills_to_json(fills: dict[int, list[dict]]) -> dict[str, list[dict]]:
    """Render `bar_fills` output for JSON: string `bar_ts` keys, plain decimal strings."""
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
