"""Agent research tools: ``backtest``, ``compare`` and ``load_candles``, with the M29.1 run identity.

Both run in-process through :class:`~krellbot.application.research.ResearchService`
and never create a research job: roadmap decision 16 forbids a second
``JobManager`` over the home and job creation over MCP.

Run identity. Every completed run returns
``run: {run_id, receipt_canonical_sha256, pack_sha256, data_manifest_sha256}``,
built by the web job's own helpers (``api.jobs.build_run_record`` and
``api.jobs.receipt_canonical_sha256``): the receipt states the pack identity,
the data manifest, the engine version, the costs, the venue, pair and
timeframe; the four window bounds are what the call sent (``None`` when not
sent). The same inputs therefore give the same ``run_id`` whether a web job or
an agent ran them, so an agent's claim can be checked in the workstation.

Input files. Agents pass untrusted, possibly prompt-injected text, and tool
results go to an AI provider. A pack named by ``pack_path`` must be a
``.json`` file under the home's ``packs/``, ``drafts/`` or ``agent-packs/``;
``revision_id`` names a draft revision instead. A dataset must be a ``.csv``
file in the home folder itself or under its ``cache/`` or
``datasets/imported/``. Paths are resolved (symlinks and ``..`` included)
before the check, and each file is read once, bounded and regular-file only
(:func:`krellbot.agent.core.read_regular_file_bounded`). The bytes read are
copied to a private temporary folder and the run reads only those copies, so
a file swapped after the check cannot change or flood the run. A refusal
names the param but never echoes the path, and research refusals carry a
fixed message per code, never engine text that may quote the file. A hard
link inside an allowed folder, or a swap between the check and the read,
needs write access inside the home, which is out of scope.

``load_candles`` (M39.2) is the one research tool that reaches the network. It
asks a venue's public candle endpoint, through the existing fetchers in
``krellbot.data``, and writes the local cache the other tools read. It uses no
keys and tries once: it never retries. The core's injected ``fetch`` stands in
for the network in tests; otherwise :func:`default_public_fetch` is used.

What a model reads (M39.22). A backtest's ``detail.trace`` has one row per
bar, so a model (Krell's, or an MCP client's) reads :func:`research_view` of
a ``backtest`` or ``compare`` result: the same result without the trace,
through :func:`krellbot.agent.tools_read.bounded_result`. The person's cards
keep the whole result.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import tempfile
import time
import urllib.error
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from krellbot.agent.core import (
    LABEL_SIMULATED,
    MAX_PACK_BYTES,
    SCHEMA_VERSION,
    AgentToolCore,
    ToolContext,
    ToolRefusal,
    ToolSpec,
    invalid_request,
    read_regular_file_bounded,
)
from krellbot.api.jobs import JOB_STATE_SUCCEEDED, build_run_record, receipt_canonical_sha256
from krellbot.application import research
from krellbot.application.research import ResearchRequest, ResearchService
from krellbot.application.strategy import RevisionNotFound, StrategyDraftService, revision_changed_message
from krellbot.data import cache as candle_cache
from krellbot.data.candles import TF_MS, drop_forming
from krellbot.data.gaps import dedupe
from krellbot.data.instruments import human_pair, native_pair
from krellbot.data.spot_public import (
    MAX_HISTORY_BARS,
    PAGED_SPOT_VENUES,
    SPOT_FEEDS,
    fetch_spot_candles,
    fetch_spot_history,
    public_transport_for,
    supported_spot_pairs,
)
from krellbot.pack.model import Candle
from krellbot.research import holdout_locks

TOOL_BACKTEST = "backtest"
TOOL_COMPARE = "compare"
TOOL_LOAD_CANDLES = "load_candles"

COMPARE_MIN_REVISIONS = 2
COMPARE_MAX_REVISIONS = 4

# A dataset CSV is read whole, once, before the run.
MAX_DATASET_BYTES = 64 * 1024 * 1024

# Home-relative folders an agent may name files in, per kind.
PACK_ROOTS: tuple[str, ...] = ("packs", "drafts", "agent-packs")
DATASET_ROOTS: tuple[str, ...] = ("cache", "datasets/imported")

MESSAGE_PACK_INPUT = (
    "pack_path must name a readable .json file of at most 1 MiB under the Krellbot home's "
    "packs/, drafts/ or agent-packs/ folder; or pass revision_id"
)
MESSAGE_DATASET_INPUT = (
    "dataset_csv must name a readable .csv file of at most 64 MiB in the Krellbot home folder "
    "or under its cache/ or datasets/imported/ folder"
)
MESSAGE_REVISION_UNREADABLE = "the draft revision could not be read"
MESSAGE_AMBIGUOUS_PACK = "pass pack_path or revision_id, not both"
MESSAGE_COMPARE_COUNT = (
    f"compare takes {COMPARE_MIN_REVISIONS} to {COMPARE_MAX_REVISIONS} distinct revision_ids in a list"
)

CODE_RESEARCH_REFUSED = "research_refused"
MESSAGE_RESEARCH_REFUSED = "the backtest was refused"

# One fixed message per research refusal code. Engine refusal text can quote
# what it read (timestamps, pack values, paths), so it never reaches an agent.
_REFUSAL_MESSAGES: dict[str, str] = {
    research.CODE_MISSING_PACK: "the pack is not a JSON object",
    research.CODE_INVALID_PACK: "the pack failed validation; save it as a draft and run validate to see why",
    research.CODE_LEGACY_PACK_NOT_RUNNABLE: "legacy packs are not runnable",
    research.CODE_PACK_HAS_NO_MARKET: "the pack has no market for this venue and pair",
    research.CODE_UNKNOWN_VENUE: "Choose a registered paper venue for this backtest.",
    research.CODE_UNSUPPORTED_TIMEFRAME: "unsupported timeframe",
    research.CODE_GAPPED_DATA: (
        "the dataset has out-of-order or missing candles; allow_gaps true accepts missing ones"
    ),
    research.CODE_EMPTY_DATASET: "no candles for this pair in the dataset and window",
    research.CODE_NO_DATASET_AND_NO_FETCH: (
        "backtest needs dataset_csv. No cached candles for this venue, pair and timeframe yet? "
        "Load them with load_candles first, then pass the cache file it names as dataset_csv."
    ),
    research.CODE_INVALID_DATASET: "the dataset could not be read as candles",
    research.CODE_INVALID_HOLDOUT: (
        "holdout_from_ms and holdout_to_ms must be sent together, with holdout_from_ms on or before holdout_to_ms"
    ),
    research.CODE_HOLDOUT_OVERLAP: "the scored window overlaps the holdout window",
    holdout_locks.CODE_HOLDOUT_LOCK_CHANGED: (
        "this strategy's holdout is locked to other dates; send none or the locked ones"
    ),
    holdout_locks.CODE_HOLDOUT_LOCKS_UNREADABLE: (
        "the holdout lock file cannot be read; research runs are refused until it is restored"
    ),
    research.CODE_FUTURE_DATA: "the strategy read data after its decision bar",
    research.CODE_INVALID_NODES: "nodes must be a list",
    research.CODE_NUMERIC_OUT_OF_RANGE: research.NUMERIC_OUT_OF_RANGE_MESSAGE,
}

_WINDOW_PARAMS: tuple[str, ...] = ("from_ms", "to_ms", "holdout_from_ms", "holdout_to_ms")
_COST_PARAMS: tuple[str, ...] = ("fee_bps", "slippage_bps")
_WORKDIR_PREFIX = "krellbot-agent-research-"

# Every line break ``str.splitlines`` splits on, as UTF-8 bytes: the breaks the
# engine's CSV loader sees. ASCII bytes never occur inside a multi-byte UTF-8
# sequence, and each multi-byte entry has one encoding, so each is counted exactly.
_LINE_BREAKS: tuple[bytes, ...] = (
    b"\n",
    b"\r",
    b"\x0b",
    b"\x0c",
    b"\x1c",
    b"\x1d",
    b"\x1e",
    b"\xc2\x85",
    b"\xe2\x80\xa8",
    b"\xe2\x80\xa9",
)
# Dataset line shapes for counting bars (whitespace as ``bytes.strip`` sees it, newline aside).
_BLANK_LINE = re.compile(rb"^[ \t\r\f\v]*$", re.MULTILINE)
_HEADER_LINE = re.compile(rb"^[ \t\r\f\v]*ts_ms,", re.MULTILINE)


# ---- input files ----------------------------------------------------------


def _home_file(home: Path, value: object, *, suffix: str, roots: tuple[str, ...], top_level: bool) -> Path | None:
    """Resolve an agent-named file to its real path inside an allowed home folder, or ``None``.

    A relative name is taken from the home. The real path (symlinks and
    ``..`` resolved) must end in ``suffix`` and lie under one of ``roots``,
    or, with ``top_level``, directly in the home folder.
    """
    if isinstance(value, os.PathLike):
        value = os.fspath(value)
    if not isinstance(value, str) or not value:
        return None
    try:
        home_real = Path(os.path.realpath(home))
        candidate = Path(value)
        if not candidate.is_absolute():
            candidate = home_real / candidate
        real = Path(os.path.realpath(candidate))
        parts = real.relative_to(home_real).parts
    except (OSError, ValueError):
        return None
    if not parts or real.suffix.lower() != suffix:
        return None
    if len(parts) == 1:
        return real if top_level else None
    for root in roots:
        root_parts = tuple(root.split("/"))
        if len(parts) > len(root_parts) and parts[: len(root_parts)] == root_parts:
            return real
    return None


def read_pack_input(home: Path, value: object) -> bytes | None:
    """Bytes of an agent-named pack file in an allowed home folder, or ``None``."""
    path = _home_file(home, value, suffix=".json", roots=PACK_ROOTS, top_level=False)
    return None if path is None else read_regular_file_bounded(path, MAX_PACK_BYTES)


def read_dataset_input(home: Path, value: object) -> bytes | None:
    """Bytes of an agent-named dataset CSV in the home or an allowed home folder, or ``None``.

    A ``.csv`` directly in the home folder is accepted: Krellbot writes none
    there itself, so it is one the user put there.
    """
    path = _home_file(home, value, suffix=".csv", roots=DATASET_ROOTS, top_level=True)
    return None if path is None else read_regular_file_bounded(path, MAX_DATASET_BYTES)


def count_csv_bars(raw: bytes) -> int:
    """Count the data rows (bars) of dataset CSV bytes without splitting them into lines.

    The engine's loader (``data.cache._parse_csv``) splits the decoded text
    with ``str.splitlines``, so it accepts CR-only files and every other
    break in :data:`_LINE_BREAKS`. This count uses exactly those breaks
    (``\\r\\n`` is one), and a last line without a break still counts. It then
    subtracts the ``\\n``-delimited blank or whitespace-only lines and one
    ``ts_ms,`` header line. Lines it cannot be sure are blank stay counted,
    so the result never falls below the rows the engine reads: the M38.7
    confirm gate relies on that. It can be higher, for example for blank
    lines in a CR-only file.

    Memory stays flat: the breaks are counted in place and the blank lines
    are matched one at a time.
    """
    if not raw:
        return 0
    breaks = sum(raw.count(separator) for separator in _LINE_BREAKS) - raw.count(b"\r\n")
    lines = breaks + (0 if raw.endswith(_LINE_BREAKS) else 1)
    blank = sum(1 for _ in _BLANK_LINE.finditer(raw))
    if raw.endswith(b"\n"):
        # In multiline mode ``^...$`` also matches the empty tail after the last newline: not a line.
        blank -= 1
    header = 1 if _HEADER_LINE.search(raw) is not None else 0
    return max(0, lines - blank - header)


def dataset_bars(home: Path, value: object) -> int | None:
    """Bars in an agent-named dataset, read bounded; ``None`` when it may not or cannot be read."""
    raw = read_dataset_input(home, value)
    return None if raw is None else count_csv_bars(raw)


# ---- run inputs ---------------------------------------------------------------


@dataclass(frozen=True)
class RunInputs:
    """The run inputs an agent call sends, checked; unsent costs are the engine's defaults."""

    venue: str
    pair: str | None
    timeframe: str | None
    allow_gaps: bool
    fee_bps: int | None
    slippage_bps: int | None
    slippage_mult: float | None
    from_ms: int | None
    to_ms: int | None
    holdout_from_ms: int | None
    holdout_to_ms: int | None

    def request(self, pack_path: Path, dataset_csv: Path | None) -> ResearchRequest:
        return ResearchRequest(
            pack_path=pack_path,
            venue=self.venue,
            pair=self.pair,
            timeframe=self.timeframe,
            dataset_csv=dataset_csv,
            fee_bps=self.fee_bps,
            slippage_bps=self.slippage_bps,
            slippage_mult=self.slippage_mult,
            from_ms=self.from_ms,
            to_ms=self.to_ms,
            holdout_from_ms=self.holdout_from_ms,
            holdout_to_ms=self.holdout_to_ms,
            allow_gaps=self.allow_gaps,
        )

    def window(self) -> dict:
        """The run-id window inputs: a bound the call did not send is ``None``, as for a web job."""
        return {name: getattr(self, name) for name in _WINDOW_PARAMS}


def _run_inputs(tool: str, params: dict) -> RunInputs | dict:
    """Check the run inputs of a ``backtest`` or ``compare`` call; the inputs, or a refusal."""
    venue = params.get("venue")
    if venue is None or venue == "":
        venue = "kraken"
    if not isinstance(venue, str):
        return invalid_request(tool, "venue must be a string").to_dict()
    text: dict[str, str | None] = {}
    for name in ("pair", "timeframe"):
        value = params.get(name)
        if value is not None and not isinstance(value, str):
            return invalid_request(tool, f"{name} must be a string").to_dict()
        text[name] = value or None
    numbers: dict[str, int | None] = {}
    for name in _COST_PARAMS:
        value = params.get(name)
        if value is not None and (type(value) is not int or value < 0):
            return invalid_request(tool, f"{name} must be a whole number of basis points, 0 or more").to_dict()
        numbers[name] = value
    for name in _WINDOW_PARAMS:
        value = params.get(name)
        if value is not None and type(value) is not int:
            return invalid_request(tool, f"{name} must be a whole number of epoch milliseconds").to_dict()
        numbers[name] = value
    mult = params.get("slippage_mult")
    if mult is not None:
        if type(mult) not in (int, float) or not math.isfinite(mult) or mult < 0:
            return invalid_request(tool, "slippage_mult must be a finite number, 0 or more").to_dict()
        mult = float(mult)
    return RunInputs(
        venue=venue,
        pair=text["pair"],
        timeframe=text["timeframe"],
        # As for a web job, only the literal boolean true allows gaps.
        allow_gaps=params.get("allow_gaps") is True,
        fee_bps=numbers["fee_bps"],
        slippage_bps=numbers["slippage_bps"],
        slippage_mult=mult,
        from_ms=numbers["from_ms"],
        to_ms=numbers["to_ms"],
        holdout_from_ms=numbers["holdout_from_ms"],
        holdout_to_ms=numbers["holdout_to_ms"],
    )


def _revision_bytes(ctx: ToolContext, tool: str, revision_id: str) -> bytes | dict:
    """The stored pack bytes of a draft revision (its id is checked by the core), or a refusal.

    The bytes are read once and used only while they hash to the revision's
    id, as the draft store checks a revision it reads
    (``StrategyDraftService.checked_revision``): a file changed since it was
    saved is refused, never scored under the revision's id.
    """
    try:
        path = StrategyDraftService(ctx.home, clock=ctx.clock).revision_path(revision_id)
    except RevisionNotFound:
        return invalid_request(tool, f"revision not found: {revision_id}").to_dict()
    raw = read_pack_input(ctx.home, path)
    if raw is None:
        return invalid_request(tool, MESSAGE_REVISION_UNREADABLE).to_dict()
    if hashlib.sha256(raw).hexdigest() != revision_id:
        return invalid_request(tool, revision_changed_message(revision_id)).to_dict()
    return raw


def _pack_bytes(ctx: ToolContext, tool: str, params: dict) -> bytes | dict:
    revision_id = params.get("revision_id")
    pack_path = params.get("pack_path")
    if revision_id and pack_path:
        return invalid_request(tool, MESSAGE_AMBIGUOUS_PACK).to_dict()
    if revision_id:
        return _revision_bytes(ctx, tool, str(revision_id))
    if not pack_path:
        return invalid_request(tool, f"{tool} requires pack_path or revision_id").to_dict()
    raw = read_pack_input(ctx.home, pack_path)
    return raw if raw is not None else invalid_request(tool, MESSAGE_PACK_INPUT).to_dict()


def _dataset_bytes(ctx: ToolContext, tool: str, params: dict, *, required: bool) -> bytes | dict | None:
    value = params.get("dataset_csv")
    if value is None or value == "":
        return invalid_request(tool, f"{tool} requires dataset_csv").to_dict() if required else None
    raw = read_dataset_input(ctx.home, value)
    return raw if raw is not None else invalid_request(tool, MESSAGE_DATASET_INPUT).to_dict()


# ---- runs ---------------------------------------------------------------------


def run_identity(receipt: dict, window: dict) -> dict:
    """``{run_id, receipt_canonical_sha256, pack_sha256, data_manifest_sha256}`` of a completed run.

    Built by the web job's run-record helper, so the same inputs give the
    same ``run_id``. The receipt states every input but the window bounds.
    """
    record = build_run_record(
        state=JOB_STATE_SUCCEEDED,
        request={},
        identity=window,
        receipt=receipt,
        receipt_digest=receipt_canonical_sha256(receipt),
    )
    inputs = record["inputs"]
    return {
        "run_id": record["run_id"],
        "receipt_canonical_sha256": record["receipt_canonical_sha256"],
        "pack_sha256": inputs["pack_sha256"],
        "data_manifest_sha256": inputs["data_manifest_sha256"],
    }


def _write(directory: Path, name: str, raw: bytes) -> Path:
    path = directory / name
    path.write_bytes(raw)
    return path


def _run(ctx: ToolContext, inputs: RunInputs, pack: Path, dataset: Path | None) -> dict:
    """One in-process research run over private copies.

    Returns ``{"ok": True, "receipt", "detail", "run"}``, or
    ``{"ok": False, "code", "message"}`` with a fixed message.
    """
    result = ResearchService(home=ctx.home, fetch=ctx.fetch).run(inputs.request(pack, dataset))
    receipt = result.legacy_receipt
    if not result.ok or not isinstance(receipt, dict):
        code = (result.refusal or {}).get("code")
        if code not in _REFUSAL_MESSAGES:
            return {"ok": False, "code": CODE_RESEARCH_REFUSED, "message": MESSAGE_RESEARCH_REFUSED}
        return {"ok": False, "code": code, "message": _REFUSAL_MESSAGES[code]}
    return {"ok": True, "receipt": receipt, "detail": result.detail, "run": run_identity(receipt, inputs.window())}


def _backtest(ctx: ToolContext, params: dict) -> dict:
    inputs = _run_inputs(TOOL_BACKTEST, params)
    if isinstance(inputs, dict):
        return inputs
    pack = _pack_bytes(ctx, TOOL_BACKTEST, params)
    if isinstance(pack, dict):
        return pack
    dataset = _dataset_bytes(ctx, TOOL_BACKTEST, params, required=False)
    if isinstance(dataset, dict):
        return dataset
    with tempfile.TemporaryDirectory(prefix=_WORKDIR_PREFIX) as workdir:
        pack_path = _write(Path(workdir), "pack.json", pack)
        dataset_path = None if dataset is None else _write(Path(workdir), "dataset.csv", dataset)
        # Offline unless the core was given a fetch: no network and no keyring.
        outcome = _run(ctx, inputs, pack_path, dataset_path)
    if not outcome["ok"]:
        return ToolRefusal(outcome["code"], outcome["message"], TOOL_BACKTEST).to_dict()
    return {
        "schema_version": SCHEMA_VERSION,
        "ok": True,
        "effect": "unchanged",
        "tool": TOOL_BACKTEST,
        "legacy_receipt": outcome["receipt"],
        "detail": outcome["detail"],
        "run": outcome["run"],
    }


def _compare_row(revision_id: str, outcome: dict) -> dict:
    if outcome["ok"]:
        return {
            "revision_id": revision_id,
            "ok": True,
            "metrics": outcome["receipt"].get("metrics"),
            "run": outcome["run"],
        }
    return {
        "revision_id": revision_id,
        "ok": False,
        "code": outcome["code"],
        "message": outcome["message"],
        "metrics": None,
        "run": None,
    }


def _compare(ctx: ToolContext, params: dict) -> dict:
    """Backtest each revision in turn on one dataset; one row per revision, in the order given.

    Every revision and the dataset are read before anything runs, so a bad
    input refuses the whole call. A revision the engine refuses (no market
    for the venue, say) gets a refused row and the others still run.
    """
    ids = params.get("revision_ids")
    if not isinstance(ids, list | tuple) or not COMPARE_MIN_REVISIONS <= len(ids) <= COMPARE_MAX_REVISIONS:
        return invalid_request(TOOL_COMPARE, MESSAGE_COMPARE_COUNT).to_dict()
    revision_ids = [str(value) for value in ids]
    if len(set(revision_ids)) != len(revision_ids):
        return invalid_request(TOOL_COMPARE, MESSAGE_COMPARE_COUNT).to_dict()
    inputs = _run_inputs(TOOL_COMPARE, params)
    if isinstance(inputs, dict):
        return inputs
    # One pinned dataset, so every row scores the same candles.
    dataset = _dataset_bytes(ctx, TOOL_COMPARE, params, required=True)
    if isinstance(dataset, dict):
        return dataset
    assert dataset is not None
    packs: list[bytes] = []
    for revision_id in revision_ids:
        pack = _revision_bytes(ctx, TOOL_COMPARE, revision_id)
        if isinstance(pack, dict):
            return pack
        packs.append(pack)
    rows: list[dict] = []
    with tempfile.TemporaryDirectory(prefix=_WORKDIR_PREFIX) as workdir:
        dataset_path = _write(Path(workdir), "dataset.csv", dataset)
        for index, (revision_id, pack) in enumerate(zip(revision_ids, packs, strict=True)):
            pack_path = _write(Path(workdir), f"pack-{index}.json", pack)
            rows.append(_compare_row(revision_id, _run(ctx, inputs, pack_path, dataset_path)))
    return {
        "schema_version": SCHEMA_VERSION,
        "ok": True,
        "effect": "unchanged",
        "tool": TOOL_COMPARE,
        "rows": rows,
    }


# ---- what a model reads of a run (M39.22) ----------------------------------------


def _run_view(run: Any) -> Any:
    """A backtest result or compare row without ``detail.trace``; ``detail.trace_omitted`` counts its bars."""
    detail = run.get("detail") if isinstance(run, dict) else None
    if not isinstance(detail, dict) or "trace" not in detail:
        return run
    trace = detail["trace"]
    kept = {key: value for key, value in detail.items() if key != "trace"}
    kept["trace_omitted"] = {"bars": len(trace) if isinstance(trace, list | tuple) else None}
    return {**run, "detail": kept}


def research_view(result: dict) -> dict:
    """What a model reads of a ``backtest`` result, or of each ``compare`` row: all of it but the per-bar trace.

    The trace is one row per bar (about 600 bytes each), so a few backtests
    would outgrow a model's context window; the person's cards show it. The
    metrics, trade counts, labels, run ids, cost assumptions and the rest of
    ``detail`` stay as they are, and ``trace_omitted: {"bars": N}`` tells the
    model the trace exists. The result carries no list of trades, only their
    count. Any other result is returned as it is. The view is a new dict: the
    person's result is never changed.
    """
    tool = result.get("tool")
    if tool == TOOL_BACKTEST:
        return _run_view(result)
    rows = result.get("rows")
    if tool == TOOL_COMPARE and isinstance(rows, list):
        return {**result, "rows": [_run_view(row) for row in rows]}
    return result


# ---- load_candles ---------------------------------------------------------------

# Venues with a public candle fetcher in ``krellbot.data``, and the engine's timeframes.
LOAD_VENUES: tuple[str, ...] = ("kraken", "coinbase", "binance", "mexc", "hyperliquid", *SPOT_FEEDS)
LOAD_TIMEFRAMES: tuple[str, ...] = tuple(TF_MS)
LOAD_MIN_BARS = 50
LOAD_DEFAULT_BARS = 500
LOAD_MAX_BARS = MAX_HISTORY_BARS

CODE_LOAD_CANDLES_UNSUPPORTED = "load_candles_unsupported"
CODE_LOAD_CANDLES_UNAVAILABLE = "load_candles_unavailable"
CODE_LOAD_CANDLES_NO_DATA = "load_candles_no_data"

MESSAGE_LOAD_VENUE = f"venue is not supported; use one of {', '.join(LOAD_VENUES)}"
MESSAGE_LOAD_PAIR = "pair is not supported; write it like BTC/USD (base and quote, letters and digits)"
MESSAGE_LOAD_TIMEFRAME = f"timeframe is not supported; use one of {', '.join(LOAD_TIMEFRAMES)}"
MESSAGE_LOAD_BARS = f"bars must be a whole number from {LOAD_MIN_BARS} to {LOAD_MAX_BARS}"
MESSAGE_LOAD_REPLACE_FLAG = "replace_disjoint must be true or false"
CODE_LOAD_CANDLES_WOULD_REPLACE = "load_candles_would_replace"
MESSAGE_LOAD_UNAVAILABLE = (
    "The venue could not be reached just now. Nothing was loaded and nothing was retried. "
    "Tell the person, and try again only if they ask."
)
MESSAGE_LOAD_RATE_LIMITED = (
    "The venue is rate-limiting requests right now. Nothing was loaded and nothing was retried. "
    "Tell the person, and try again only if they ask."
)
MESSAGE_LOAD_NO_DATA = (
    "The venue returned no candles for this pair and timeframe. Check that the venue lists the pair; "
    "Binance and MEXC list USDT pairs."
)


def default_public_fetch(venue: str, pair: str, timeframe: str) -> list[Candle]:
    """Closed public candles for ``venue``'s own symbol ``pair``: one call to the existing public fetcher."""
    from krellbot.data import fetch_coinbase_candles, fetch_kraken_ohlc

    if venue == "kraken":
        return fetch_kraken_ohlc(pair, timeframe)
    transport = public_transport_for(venue)
    if venue == "hyperliquid":
        from krellbot.data.hyperliquid_public import fetch_ubtc_usdc

        return fetch_ubtc_usdc(pair, timeframe, transport)
    if venue == "coinbase":
        # Coinbase pages include the bar still forming; the other fetchers already drop it.
        candles = fetch_coinbase_candles(pair, timeframe, transport)
        return drop_forming(candles, timeframe, time.time_ns() // 1_000_000)
    if venue == "binance":
        from krellbot.data.binance_public import fetch_binance_candles

        return fetch_binance_candles(pair, timeframe, transport)
    if venue == "mexc":
        from krellbot.data.mexc_public import fetch_mexc_candles

        return fetch_mexc_candles(pair, timeframe, transport)
    if venue in SPOT_FEEDS:
        return fetch_spot_candles(venue, pair, timeframe, transport)
    raise ValueError(f"unsupported venue for fetch: {venue!r}")


def _load_refusal(code: str, message: str) -> dict:
    return ToolRefusal(code, message, TOOL_LOAD_CANDLES).to_dict()


def _fetch_refusal(exc: Exception) -> dict:
    """A fixed-message refusal for a failed public fetch; the exception text never reaches the agent."""
    if isinstance(exc, urllib.error.HTTPError):
        if exc.code == 429:
            return _load_refusal(CODE_LOAD_CANDLES_UNAVAILABLE, MESSAGE_LOAD_RATE_LIMITED)
        if exc.code in (400, 404):
            return _load_refusal(CODE_LOAD_CANDLES_NO_DATA, MESSAGE_LOAD_NO_DATA)
    elif isinstance(exc, ValueError | TypeError | KeyError) and not isinstance(exc, json.JSONDecodeError):
        # The venue answered, but not with candles for this market (Kraken answers an unknown pair this way).
        return _load_refusal(CODE_LOAD_CANDLES_NO_DATA, MESSAGE_LOAD_NO_DATA)
    return _load_refusal(CODE_LOAD_CANDLES_UNAVAILABLE, MESSAGE_LOAD_UNAVAILABLE)


def _missing_bars(candles: list[Candle], timeframe: str) -> int:
    expected = (candles[-1].ts_ms - candles[0].ts_ms) // TF_MS[timeframe] + 1
    return max(0, expected - len(candles))


def _cached_candles(home: Path, venue: str, symbol: str, timeframe: str) -> tuple[list[Candle], str]:
    """``(candles, sha256)`` of the cached series, or ``([], "")`` when there is none or it is unreadable."""
    try:
        cached = candle_cache.read_cache(home, venue, symbol, timeframe)
    except (OSError, ValueError, KeyError, TypeError):
        return [], ""
    return ([], "") if cached is None else cached


def _day(ts_ms: int) -> str:
    return datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d")


def _would_replace_message(cached: list[Candle], fresh: list[Candle]) -> str:
    return (
        f"A longer series is already cached for this market: {len(cached)} bars from {_day(cached[0].ts_ms)} to "
        f"{_day(cached[-1].ts_ms)}. The {len(fresh)} bars from {_day(fresh[0].ts_ms)} to {_day(fresh[-1].ts_ms)} "
        "do not overlap it, so loading them would replace it. Nothing was changed. Ask the person before "
        "replacing it; if they agree, call load_candles again with replace_disjoint true."
    )


def _kept_version(home: Path, venue: str, symbol: str, timeframe: str, cached: list[Candle], digest: str) -> str:
    """Home-relative path of the version-store copy of the cached bytes about to be replaced."""
    path = candle_cache.dataset_version_path(home, venue, symbol, timeframe, digest)
    if not path.exists():
        # A cache written before the version store existed: keep its candles there first.
        _csv, digest = candle_cache.write_cache(home, venue, symbol, timeframe, cached)
        path = candle_cache.dataset_version_path(home, venue, symbol, timeframe, digest)
    return path.relative_to(home).as_posix()


def _joins(cached: list[Candle], fresh: list[Candle], timeframe: str) -> bool:
    """True when ``fresh`` overlaps or touches ``cached``, so merging them leaves no hole."""
    step = TF_MS[timeframe]
    return bool(cached) and fresh[0].ts_ms <= cached[-1].ts_ms + step and fresh[-1].ts_ms >= cached[0].ts_ms - step


def _load_candles(ctx: ToolContext, params: dict) -> dict:
    venue = params.get("venue")
    if not isinstance(venue, str) or venue not in LOAD_VENUES:
        return _load_refusal(CODE_LOAD_CANDLES_UNSUPPORTED, MESSAGE_LOAD_VENUE)
    symbol = native_pair(venue, params.get("pair"))
    pairs = ("UBTC-USDC",) if venue == "hyperliquid" else supported_spot_pairs(venue)
    if pairs and symbol not in pairs:
        return _load_refusal(CODE_LOAD_CANDLES_UNSUPPORTED, f"This public feed currently covers {', '.join(pairs)}.")
    if symbol is None:
        return _load_refusal(CODE_LOAD_CANDLES_UNSUPPORTED, MESSAGE_LOAD_PAIR)
    timeframe = params.get("timeframe")
    if not isinstance(timeframe, str) or timeframe not in LOAD_TIMEFRAMES:
        return _load_refusal(CODE_LOAD_CANDLES_UNSUPPORTED, MESSAGE_LOAD_TIMEFRAME)
    bars = params.get("bars")
    if bars is None:
        bars = LOAD_DEFAULT_BARS
    if type(bars) is not int or not LOAD_MIN_BARS <= bars <= LOAD_MAX_BARS:
        return invalid_request(TOOL_LOAD_CANDLES, MESSAGE_LOAD_BARS).to_dict()
    replace_disjoint = params.get("replace_disjoint")
    if replace_disjoint is None:
        replace_disjoint = False
    if type(replace_disjoint) is not bool:
        return invalid_request(TOOL_LOAD_CANDLES, MESSAGE_LOAD_REPLACE_FLAG).to_dict()

    history = None
    try:
        if ctx.fetch is None and venue in PAGED_SPOT_VENUES:
            try:
                history = fetch_spot_history(venue, symbol, timeframe, public_transport_for(venue), bars=bars)
            except (ValueError, KeyError, TypeError, AttributeError, IndexError, ArithmeticError):
                return _load_refusal(
                    CODE_LOAD_CANDLES_UNAVAILABLE, "The venue returned inconsistent candle history. Nothing was cached."
                )
            fresh = history.candles
        else:
            fetch = ctx.fetch or default_public_fetch
            fresh = dedupe(list(fetch(venue, symbol, timeframe) or []))[-bars:]
    except Exception as exc:  # noqa: BLE001 - only a fixed message leaves; the text may quote the venue.
        return _fetch_refusal(exc)
    if not fresh:
        return _load_refusal(CODE_LOAD_CANDLES_NO_DATA, MESSAGE_LOAD_NO_DATA)

    # New bars extend what is cached when they join it, so a long import is not cut short. Bars
    # that do not join it would leave a hole a backtest's gap check refuses, so they replace it,
    # but never a longer series unless the person agreed (replace_disjoint).
    cached, cached_digest = _cached_candles(ctx.home, venue, symbol, timeframe)
    replaced = None
    if _joins(cached, fresh, timeframe):
        keep = dedupe([*cached, *fresh])
    else:
        keep = fresh
        if cached:
            if len(cached) > len(fresh) and not replace_disjoint:
                return _load_refusal(CODE_LOAD_CANDLES_WOULD_REPLACE, _would_replace_message(cached, fresh))
            replaced = {
                "bars": len(cached),
                "dataset_csv": _kept_version(ctx.home, venue, symbol, timeframe, cached, cached_digest),
            }
    path, _digest = candle_cache.write_cache(ctx.home, venue, symbol, timeframe, keep)
    result = {
        "schema_version": SCHEMA_VERSION,
        "ok": True,
        "effect": "changed",
        "tool": TOOL_LOAD_CANDLES,
        "venue": venue,
        "pair": human_pair(str(params["pair"])),
        "symbol": symbol,
        "timeframe": timeframe,
        "bars_requested": bars,
        "bars_loaded": len(fresh),
        "bars_shortfall": bars - len(fresh),
        "first_ts": fresh[0].ts_ms,
        "last_ts": fresh[-1].ts_ms,
        "gaps": _missing_bars(fresh, timeframe),
        "bars_cached": len(keep),
        "dataset_csv": path.relative_to(ctx.home).as_posix(),
    }
    if history is not None:
        result.update(pages_read=history.pages, history_end=history.end_reason)
    if replaced is not None:
        result["replaced"] = replaced
    return result


# ---- specs --------------------------------------------------------------------


def _run_input_properties() -> dict:
    return {
        "venue": {"type": "string", "default": "kraken"},
        "pair": {"type": "string"},
        "timeframe": {"type": "string"},
        "allow_gaps": {"type": "boolean", "default": False},
        "fee_bps": {"type": "integer", "minimum": 0, "description": "Taker fee; the venue default when unsent."},
        "slippage_bps": {"type": "integer", "minimum": 0},
        "slippage_mult": {"type": "number", "minimum": 0},
        "from_ms": {"type": "integer", "description": "First scored bar, epoch ms."},
        "to_ms": {"type": "integer", "description": "Last scored bar, epoch ms."},
        "holdout_from_ms": {"type": "integer"},
        "holdout_to_ms": {"type": "integer"},
    }


_DATASET_PROPERTY_DESCRIPTION = (
    "Local OHLCV CSV: a .csv in the Krellbot home folder or under its cache/ or datasets/imported/ folder."
)


def backtest_spec() -> ToolSpec:
    """The ``backtest`` verb (registered by the core on construction)."""
    return ToolSpec(
        name=TOOL_BACKTEST,
        effect="research",
        cost="heavy",
        input_schema={
            "type": "object",
            "properties": {
                "pack_path": {
                    "type": "string",
                    "description": "A pack .json under the Krellbot home's packs/, drafts/ or agent-packs/ folder.",
                },
                "revision_id": {"type": "string", "description": "A draft revision, instead of pack_path."},
                "dataset_csv": {"type": "string", "description": _DATASET_PROPERTY_DESCRIPTION},
                **_run_input_properties(),
            },
        },
        labels=(LABEL_SIMULATED,),
        description=(
            "Backtest a pack file or a draft revision offline against a local dataset. Returns the receipt and "
            "the run identity (run_id and receipt digest) the workstation records for the same inputs. "
            "Pass as dataset_csv the path that market_snapshot or load_candles returned. "
            "Results are simulated, not market performance."
        ),
        handler=_backtest,
    )


def compare_spec() -> ToolSpec:
    """The ``compare`` tool: 2 to 4 draft revisions side by side on one dataset."""
    return ToolSpec(
        name=TOOL_COMPARE,
        effect="research",
        cost="heavy",
        input_schema={
            "type": "object",
            "properties": {
                "revision_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "minItems": COMPARE_MIN_REVISIONS,
                    "maxItems": COMPARE_MAX_REVISIONS,
                    "uniqueItems": True,
                },
                "dataset_csv": {"type": "string", "description": _DATASET_PROPERTY_DESCRIPTION},
                **_run_input_properties(),
            },
            "required": ["revision_ids", "dataset_csv"],
        },
        labels=(LABEL_SIMULATED,),
        description=(
            "Backtest 2 to 4 draft revisions one after another on one local dataset and return each one's "
            "metrics and run identity side by side. Pass as dataset_csv the path that market_snapshot or "
            "load_candles returned. Results are simulated, not market performance."
        ),
        handler=_compare,
    )


def load_candles_spec() -> ToolSpec:
    """The ``load_candles`` tool: public candles for a market into the local cache."""
    return ToolSpec(
        name=TOOL_LOAD_CANDLES,
        effect="research",
        cost="heavy",
        input_schema={
            "type": "object",
            "properties": {
                "venue": {"type": "string", "enum": list(LOAD_VENUES), "description": "Where to load from."},
                "pair": {
                    "type": "string",
                    "description": "A pair written like BTC/USD. OKX, Bybit, Gate and KuCoin support BTC/USDT, ETH/USDT and SOL/USDT.",
                },
                "timeframe": {"type": "string", "enum": list(LOAD_TIMEFRAMES), "description": "Bar size."},
                "bars": {
                    "type": "integer",
                    "minimum": LOAD_MIN_BARS,
                    "maximum": LOAD_MAX_BARS,
                    "description": (
                        f"Newest bars to keep, {LOAD_MIN_BARS} to {LOAD_MAX_BARS}; {LOAD_DEFAULT_BARS} when unsent. "
                        "A venue may hold fewer."
                    ),
                },
                "replace_disjoint": {
                    "type": "boolean",
                    "description": "True only after the person agrees to the replacement.",
                },
            },
            "required": ["venue", "pair", "timeframe"],
        },
        labels=(),
        description=(
            "Load public price candles for a venue, pair and timeframe into the local cache, using no keys. "
            "Do this first when market_snapshot or backtest finds no cached candles. Returns what loaded "
            "(bars_requested, bars_loaded, bars_shortfall, first_ts, last_ts, gaps) and dataset_csv, the cache file to pass to backtest. "
            "OKX and Bybit page backwards for up to 1,500 closed bars. Kraken serves at most 720 recent bars, MEXC 500 and Binance 1000. It will not replace a longer "
            "cached series unless replace_disjoint is true. Market data, not a simulation."
        ),
        handler=_load_candles,
        param_defaults={"bars": LOAD_DEFAULT_BARS},
    )


def register_research_tools(core: AgentToolCore) -> None:
    """Add ``compare`` and ``load_candles`` to ``core`` unless already there; ``backtest`` is a built-in verb.

    Idempotent, so every front door (the MCP server, Krell) can call it on a
    shared core. A malformed spec still raises from ``register``.
    """
    if not core.has(TOOL_COMPARE):
        core.register(compare_spec())
    if not core.has(TOOL_LOAD_CANDLES):
        core.register(load_candles_spec())


__all__ = [
    "CODE_LOAD_CANDLES_NO_DATA",
    "CODE_LOAD_CANDLES_UNAVAILABLE",
    "CODE_LOAD_CANDLES_UNSUPPORTED",
    "CODE_LOAD_CANDLES_WOULD_REPLACE",
    "CODE_RESEARCH_REFUSED",
    "COMPARE_MAX_REVISIONS",
    "COMPARE_MIN_REVISIONS",
    "DATASET_ROOTS",
    "LOAD_DEFAULT_BARS",
    "LOAD_MAX_BARS",
    "LOAD_MIN_BARS",
    "LOAD_TIMEFRAMES",
    "LOAD_VENUES",
    "MAX_DATASET_BYTES",
    "MESSAGE_AMBIGUOUS_PACK",
    "MESSAGE_COMPARE_COUNT",
    "MESSAGE_DATASET_INPUT",
    "MESSAGE_PACK_INPUT",
    "MESSAGE_RESEARCH_REFUSED",
    "MESSAGE_REVISION_UNREADABLE",
    "PACK_ROOTS",
    "TOOL_BACKTEST",
    "TOOL_COMPARE",
    "TOOL_LOAD_CANDLES",
    "RunInputs",
    "backtest_spec",
    "compare_spec",
    "count_csv_bars",
    "dataset_bars",
    "default_public_fetch",
    "load_candles_spec",
    "public_transport_for",
    "read_dataset_input",
    "read_pack_input",
    "register_research_tools",
    "research_view",
    "run_identity",
]
