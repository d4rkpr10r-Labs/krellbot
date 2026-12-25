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
    slippage, each through `cost_rerun`, the one cost rerun (a research
    sweep scores its other cost scenarios with it too).
  * A request may carry its pack in memory (`ResearchRequest.pack`) instead
    of a file: a research sweep's trial scores one variant of the pack's
    declared grid that way, linted with ``expand_parameters=False``
    (`ResearchRequest.expand_parameters`) because the sweep already linted
    the whole grid once. Every other request reads `pack_path` and lints in
    full, as before.
  * On a service built with ``analytics=True`` (the research job runner),
    a success also carries `analytics` (see `research_analytics`): the trade
    list and the risk metrics, from the same records and fill legs as
    `costs`. Its cost reruns, the CLI and the agent tools build none. Like
    `costs` it is never part of `legacy_receipt` or `detail`.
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
  * An optional `checkpoint` (the research job runner's) is called at each
    phase boundary in `RUN_PHASES`, with the phase just finished and what
    the nominal run resolved (see `ResearchService`). It may raise to stop
    the run there, and the exception then leaves `run` and
    `run_with_cost_reruns` with no result. No phase is cut short, a
    `Backtester.run()` included, and the checkpoint changes nothing the run
    computes.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
from bisect import bisect_left, bisect_right
from collections import Counter
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from decimal import Decimal, DecimalException
from pathlib import Path

from krellbot.application.timed_equity import marks as equity_marks
from krellbot.backtest import engine as backtest_engine
from krellbot.backtest.engine import Backtester, BarRecord
from krellbot.backtest.metrics import (
    INTERVAL_CONFIDENCE_PCT,
    INTERVAL_MIN_ROUND_TRIPS,
    INTERVAL_Z,
    ReturnUncertainty,
    buy_and_hold_curve,
    longest_drawdown,
    return_risk,
    round_trip_return_uncertainty,
    trade_stats,
)
from krellbot.backtest.receipt import build_receipt
from krellbot.backtest.trades import legs_by_bar_ts, record_legs, round_trips, trade_list_to_json
from krellbot.data import TF_MS, GapError, cache, check_gaps
from krellbot.data.cache import dataset_version_path, parse_csv_with_counts, sha256_bytes
from krellbot.domain.spot_fill_models import declaration as fill_model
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


FetchFn = Callable[[str, str, str], list[Candle]]

# The phase boundaries a `checkpoint` sees, in order. The first three belong
# to the nominal run: its inputs and window resolved, its backtest run, its
# receipt, trace, fills, costs and analytics built. The last two follow each
# cost rerun.
PHASE_DATA = "data"
PHASE_BACKTEST = "backtest"
PHASE_RECEIPT = "receipt"
PHASE_GROSS_RERUN = "gross_rerun"
PHASE_STRESSED_RERUN = "stressed_rerun"
RUN_PHASES: tuple[str, ...] = (PHASE_DATA, PHASE_BACKTEST, PHASE_RECEIPT, PHASE_GROSS_RERUN, PHASE_STRESSED_RERUN)
# The run inputs the nominal run resolves before its backtest.
RESOLVED_RUN_INPUT_KEYS: tuple[str, ...] = ("pair", "tf", "fee_bps", "slippage_bps", "slippage_mult")

# ``checkpoint(phase, resolved)``: see `ResearchService`.
Checkpoint = Callable[[str, dict], None]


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
    # A pack already in memory, scored instead of the file at `pack_path`: a
    # research sweep's trial runs one variant of the pack's declared grid
    # (`krellbot.pack.parameters.variants`). ``None`` reads `pack_path`.
    pack: dict | None = None
    # ``False`` lints the pack without building its declared variants
    # (`lint.check(..., expand_parameters=False)`): a sweep trial is one
    # variant of a grid the sweep already linted in full.
    expand_parameters: bool = True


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
    # The scored window's coverage manifest (see `coverage_manifest`), set
    # once the window resolved, refusals included; ``None`` before that.
    # Never part of `legacy_receipt` or `detail`.
    coverage: dict | None = None
    # On a success that declared holdout bounds or confirmed a locked holdout,
    # what the job layer records (`research.holdout_locks.HoldoutCheck`);
    # ``None`` otherwise. Never part of `legacy_receipt` or `detail`.
    holdout_check: HoldoutCheck | None = None
    # Attached to the result without changing the canonical receipt or trace.
    fill_model: dict | None = None
    # Each bar's (time, equity mark, buy-and-hold mark) as exact text, for the
    # research charts only; never in the receipt, detail or stored result.
    timed_equity: list | None = None


@dataclass
class _CostReuse:
    """One nominal run and its two cost variants. No state survives this call."""

    body: bytes | None = None
    parsed: cache.CsvParse | None = None
    nominal: Backtester | None = None

    def read(self, body: bytes) -> cache.CsvParse:
        # Read and compare every byte again. Any change takes the normal
        # independent parse path and must also pass the receipt digest check.
        if self.parsed is None:
            self.parsed = parse_csv_with_counts(body)
            self.body = body
        return self.parsed if self.body == body else parse_csv_with_counts(body)


# Cost scenarios share only one nominal invocation. Keep the public
# run(request) contract and isolate concurrent calls on the same service.
_cost_scope: ContextVar[tuple[object, ResearchRequest, _CostReuse] | None] = ContextVar("cost_scope", default=None)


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

    `checkpoint`, when given, is called as ``checkpoint(phase, resolved)``
    at each boundary in `RUN_PHASES` the run reaches. ``resolved`` is what
    the nominal run had resolved before its backtest: ``run_inputs`` (the
    `RESOLVED_RUN_INPUT_KEYS`, defaults applied) and ``coverage``. A run
    refused before its backtest reaches no boundary. The checkpoint may
    raise to stop the run at that boundary; nothing is caught, so the
    exception leaves `run` or `run_with_cost_reruns` and no result is
    returned. The research job runner checks its cancel flag and reports
    progress here; the CLI and the agent tools pass none.
    """

    def __init__(
        self,
        home: Path,
        *,
        fetch: FetchFn | None = None,
        analytics: bool = False,
        checkpoint: Checkpoint | None = None,
    ) -> None:
        self._home = Path(home)
        self._fetch = fetch
        self._analytics = bool(analytics)
        self._checkpoint = checkpoint

    @property
    def home(self) -> Path:
        return self._home

    # ---- public ----------------------------------------------------------

    def run(self, request: ResearchRequest, *, with_analytics: bool | None = None) -> ResearchResult:
        """Run a research request and return a typed result.

        The return is always a `ResearchResult`; refusals come back with
        `ok=False`, `legacy_receipt=None`, and `detail["refusal"]` set.
        Successes come back with `ok=True`, the locked `legacy_receipt`,
        and `detail["trace"]` populated. A result reached after the scored
        window resolved, refusal or success, also carries `coverage`.

        `analytics` (the trade list and risk metrics) is built only when
        ``with_analytics`` asks for it; ``None`` follows the service's
        ``analytics`` setting. The cost reruns build none. Everything else,
        the receipt included, is the same either way.
        """
        if with_analytics is None:
            with_analytics = self._analytics
        resolved: dict = {}
        scope = _cost_scope.get()
        reuse = None
        if scope is not None and scope[0] is self and scope[1] is request:
            reuse = scope[2]
            _cost_scope.set(None)  # The nominal run owns it, never a nested call.
        result = self._run(request, resolved, with_analytics=with_analytics, checkpoint=self._checkpoint, _reuse=reuse)
        coverage = resolved.get("coverage")
        return result if coverage is None else replace(result, coverage=coverage)

    def _run(
        self,
        request: ResearchRequest,
        resolved: dict,
        *,
        _reuse: _CostReuse | None = None,
        with_coverage: bool = True,
        with_trace: bool = True,
        with_analytics: bool = False,
        checkpoint: Checkpoint | None = None,
    ) -> ResearchResult:
        """`run`'s body; records the window's coverage in `resolved` once known.

        A cost rerun passes ``with_coverage=False``: it scores the nominal
        run's window again, so it neither rebuilds the coverage manifest nor
        checks the window pin (`run_with_cost_reruns` ties it to the nominal
        run's bytes instead). It leaves ``with_analytics`` off: a rerun needs
        only its return. It passes no ``checkpoint`` either:
        `run_with_cost_reruns` reaches one boundary after each rerun.
        """
        refusal = self._validate_request(request)
        if refusal is not None:
            return ResearchResult(
                ok=False,
                legacy_receipt=None,
                detail={"schema_version": SCHEMA_VERSION, "refusal": refusal},
                refusal=refusal,
            )

        pack = self._load_pack(request.pack_path) if request.pack is None else _pack_copy(request.pack)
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

        # A sweep trial is one variant of a grid already linted in full.
        errors = (
            kb_pack_lint.check(pack, expand_parameters=False)
            if request.expand_parameters is False
            else kb_pack_lint.check(pack)
        )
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
            request, venue=request.venue, pair=pair, tf=timeframe, _reuse=_reuse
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
        holdout_check, refusal = self._check_holdout_lock(
            pack,
            venue=request.venue,
            pair=pair,
            tf=holdout_lock_timeframe(pack, timeframe),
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
        # Every input is resolved and every pre-backtest check has passed.
        resolved["run_inputs"] = {
            "pair": pair,
            "tf": timeframe,
            "fee_bps": fee_bps,
            "slippage_bps": slippage_bps,
            "slippage_mult": slippage_mult,
        }
        _reach(checkpoint, PHASE_DATA, resolved)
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
            # Only the engine's own class reuses signals. A stand-in, subclass or
            # not, evaluates every cost scenario itself.
            if _reuse is not None and type(runner) is backtest_engine.Backtester:
                if _reuse.nominal is None:
                    _reuse.nominal = runner
                else:
                    runner._reuse_cost_signals(_reuse.nominal)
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
        _reach(checkpoint, PHASE_BACKTEST, resolved)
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

        # Score-only cost reruns keep all ledger, protection and refusal
        # checks. Their explanations would repeat the nominal run and are
        # never displayed, so they carry no trace rows to annotate.
        trace = self._build_trace(receipt_pack, candles) if with_trace else []
        # Preserve the rule target. A held signal is still a signal.
        if with_trace and (protections := getattr(bt, "protections", None)):
            for row, report in zip(trace, protections, strict=True):
                row["protections"] = report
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
        # Each bar's exact equity and buy-and-hold marks, for the research
        # charts only (ADR 0814): the receipt's own curves, recomputed in the
        # receipt's context, and never part of the receipt or the trace.
        timed_equity = None
        if with_analytics and _runs_targets(bt):
            try:
                benchmark = buy_and_hold_curve(
                    records, Decimal(request.starting_cash), fee_bps, slippage_bps, slippage_mult
                )
            except ArithmeticError:
                benchmark = None
            if benchmark is not None:
                timed_equity = equity_marks(records, benchmark)
        _reach(checkpoint, PHASE_RECEIPT, resolved)
        return ResearchResult(
            ok=True,
            legacy_receipt=receipt,
            fill_model=fill_model("next_open", timeframe),
            detail=detail,
            refusal=None,
            fills=fills,
            costs=costs,
            holdout_check=holdout_check,
            analytics=analytics,
            timed_equity=timed_equity,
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

        # Only the nominal run builds the trade list and risk metrics (when
        # this service builds them at all); the reruns need only their return.
        reuse = _CostReuse() if request.dataset_csv is not None else None
        token = _cost_scope.set((self, request, reuse) if reuse is not None else None)
        try:
            result = self.run(request)
        finally:
            _cost_scope.reset(token)
        if not result.ok or result.costs is None:
            return result
        fee_bps = int(result.costs["fee_bps"])
        slippage_bps = int(result.costs["slippage_bps"])
        stressed_fee_bps = fee_bps * COST_STRESS_FACTOR
        stressed_slippage_bps = slippage_bps * COST_STRESS_FACTOR
        receipt = result.legacy_receipt if isinstance(result.legacy_receipt, dict) else {}
        data_sha = receipt.get("data_manifest_sha256")
        data_sha = data_sha if isinstance(data_sha, str) else None
        nominal = _nominal_resolved(result)
        gross = self.cost_rerun_return_pct(
            request, fee_bps=0, slippage_bps=0, data_manifest_sha256=data_sha, _reuse=reuse
        )
        _reach(self._checkpoint, PHASE_GROSS_RERUN, nominal)
        stressed = self.cost_rerun_return_pct(
            request,
            fee_bps=stressed_fee_bps,
            slippage_bps=stressed_slippage_bps,
            data_manifest_sha256=data_sha,
            _reuse=reuse,
        )
        _reach(self._checkpoint, PHASE_STRESSED_RERUN, nominal)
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
        _reuse: _CostReuse | None = None,
    ) -> Decimal | None:
        """Rerun ``request`` at another fee and slippage; its exact return in percent.

        ``None`` when the rerun refuses (for example it leaves the engine's
        numeric range) or reports no return, and, when
        ``data_manifest_sha256`` is given, when the rerun read other dataset
        bytes than that digest names. The rerun builds no coverage manifest
        and checks no window pin: it scores the window its caller already
        resolved. It builds no trade list or risk metrics either: only the
        nominal run's are reported.
        """

        rerun = self.cost_rerun(
            request,
            fee_bps=fee_bps,
            slippage_bps=slippage_bps,
            data_manifest_sha256=data_manifest_sha256,
            with_trace=False,
            _reuse=_reuse,
        )
        if rerun is None or not rerun.ok or rerun.costs is None:
            return None
        net = rerun.costs.get("net_return_pct")
        return Decimal(net) if isinstance(net, str) else None

    def cost_rerun(
        self,
        request: ResearchRequest,
        *,
        fee_bps: int,
        slippage_bps: int,
        data_manifest_sha256: str | None = None,
        with_trace: bool = True,
        _reuse: _CostReuse | None = None,
    ) -> ResearchResult | None:
        """Rerun ``request`` at another fee and slippage; the rerun's whole result.

        The one cost rerun (M28.9): `cost_rerun_return_pct` reads its return,
        and a research sweep (`application.research_sweep`) scores its trials
        under each cost scenario with it. The rerun is an ordinary run of the
        same request, window pin dropped, over the window its caller already
        resolved: it builds no coverage manifest and no trade list, checks no
        window pin and reaches no checkpoint. A refusal comes back as the
        refused result. ``None`` only when ``data_manifest_sha256`` is given
        and the rerun scored other dataset bytes than that digest names, so
        no figure is ever read from other data. A caller reading only the
        return may omit the explanation by passing with_trace=False.
        """

        rerun_request = replace(request, fee_bps=int(fee_bps), slippage_bps=int(slippage_bps), pin_id=None)
        rerun = self._run(
            rerun_request, {}, with_coverage=False, with_analytics=False, with_trace=with_trace, _reuse=_reuse
        )
        if (
            rerun.ok
            and data_manifest_sha256 is not None
            and (
                not isinstance(rerun.legacy_receipt, dict)
                or rerun.legacy_receipt.get("data_manifest_sha256") != data_manifest_sha256
            )
        ):
            return None
        return rerun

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

    def load_pack(self, path: Path) -> dict | None:
        """The pack at ``path`` as a run reads it: a JSON object, or ``None`` when there is none to read.

        A research sweep reads its pack here once, to lint its declared grid
        and build its variants, so it reads exactly the bytes a run would.
        ``None`` covers a missing or unreadable file, bytes that are not
        UTF-8 JSON, JSON nested too deeply to parse (``RecursionError``), and
        JSON that is not an object.
        """
        try:
            return self._load_pack(Path(path))
        except (OSError, UnicodeDecodeError, ValueError, RecursionError):
            return None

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
        _reuse: _CostReuse | None = None,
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
                parsed = _reuse.read(body) if _reuse is not None else parse_csv_with_counts(body)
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


# ---- packs and holdout locks ---------------------------------------------


def _pack_copy(pack: object) -> dict | None:
    """A deep copy of an in-memory request pack, so a run never changes its caller's dict."""
    return copy.deepcopy(pack) if isinstance(pack, dict) else None


def holdout_lock_timeframe(pack: dict, timeframe: str) -> str:
    """The timeframe a run's holdout lock is keyed by: the pack's own, whatever the run scored.

    The lock is the strategy's, so a request that names another timeframe
    still meets it. A pack that declares no supported timeframe keys it by
    the one the run scored.
    """
    pack_timeframe = pack.get("timeframe")
    return pack_timeframe if isinstance(pack_timeframe, str) and pack_timeframe in TF_MS else timeframe


def holdout_lock_key(pack: dict, *, venue: str, pair: str, timeframe: str) -> HoldoutLockKey | None:
    """The holdout lock key a run of ``pack`` meets on this market, as `run` keys it.

    ``None`` for a pack with no ``id``: such a pack has no lock to meet.
    """
    strategy_id = pack.get("id")
    if not isinstance(strategy_id, str) or not strategy_id:
        return None
    return HoldoutLockKey(strategy_id=strategy_id, venue=venue, pair=pair, tf=holdout_lock_timeframe(pack, timeframe))


# ---- checkpoints ---------------------------------------------------------


def _reach(checkpoint: Checkpoint | None, phase: str, resolved: dict) -> None:
    """Call ``checkpoint`` at ``phase`` with what the nominal run resolved; no-op without one."""
    if checkpoint is None:
        return
    run_inputs = resolved.get("run_inputs")
    checkpoint(
        phase,
        {
            "run_inputs": dict(run_inputs) if isinstance(run_inputs, dict) else {},
            "coverage": resolved.get("coverage"),
        },
    )


def _nominal_resolved(result: ResearchResult) -> dict:
    """What a completed nominal run resolved, as its receipt and coverage state it."""
    receipt = result.legacy_receipt if isinstance(result.legacy_receipt, dict) else {}
    return {
        "run_inputs": {key: receipt.get(key) for key in RESOLVED_RUN_INPUT_KEYS},
        "coverage": result.coverage,
    }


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
    (``krellbot.backtest.metrics``). ``uncertainty`` is the mean, standard
    deviation and standard error of the round trips' ``return_pct``, with a
    95% interval for the mean from 30 round trips on
    (``round_trip_return_uncertainty``). When the legs do not reconcile the
    trade fields and ``uncertainty`` are ``None``, never a guess. Money,
    prices and ratios are plain Decimal text; counts, bars and timestamps
    are ints. Definitions are in docs/metrics.md. These are backtest
    figures, not market performance; fee totals and fee impact are the
    costs block's.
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
    uncertainty = round_trip_return_uncertainty(trade_list.trips) if trade_list is not None else None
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
        "uncertainty": _uncertainty_json(uncertainty),
    }


# What the uncertainty block measures: each closed round trip's ``return_pct``.
UNCERTAINTY_MEASURE = "round_trip_return_pct"
# The standard deviation divides by n - 1 (docs/metrics.md says why).
UNCERTAINTY_STDEV_KIND = "sample"
UNCERTAINTY_INTERVAL_METHOD = "normal_approximation"


def _uncertainty_json(uncertainty: ReturnUncertainty | None) -> dict | None:
    """The side-car's ``uncertainty`` block: exact Decimal text, ``None`` where undefined."""
    if uncertainty is None:
        return None
    interval = None
    if uncertainty.interval_low_pct is not None and uncertainty.interval_high_pct is not None:
        interval = {
            "confidence_pct": INTERVAL_CONFIDENCE_PCT,
            "z": _decimal_text(INTERVAL_Z),
            "method": UNCERTAINTY_INTERVAL_METHOD,
            "low_return_pct": _decimal_text(uncertainty.interval_low_pct),
            "high_return_pct": _decimal_text(uncertainty.interval_high_pct),
        }
    return {
        "measure": UNCERTAINTY_MEASURE,
        "round_trips": uncertainty.round_trips,
        "mean_return_pct": _decimal_text(uncertainty.mean_return_pct),
        "stdev_return_pct": _decimal_text(uncertainty.stdev_return_pct),
        "stdev_kind": UNCERTAINTY_STDEV_KIND,
        "stderr_return_pct": _decimal_text(uncertainty.stderr_return_pct),
        "min_round_trips_for_interval": INTERVAL_MIN_ROUND_TRIPS,
        "interval": interval,
        "interval_note": uncertainty.interval_note,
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
