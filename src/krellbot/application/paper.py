"""Paper command service — the single application boundary for paper commands.

`PaperService` owns:

    paper.arm          (paper mode only — the legacy live path stays in run.arm_pack)
    paper.disarm
    paper.pause_entries
    paper.resume_entries
    paper.raise_stop
    paper.apply_revision (switch a paper run to another revision of its strategy)
    paper.export       (read the on-disk pack bytes for an armed paper record)

Every method validates completely before mutating the armed-pack config and
returns a typed `CommandResultV1`. CLI, dashboard forms, and any future
versioned API route through this service; nothing else re-implements pause
semantics, entitlement checks, or persistence.

Command contracts:

  * `home` is explicit. A supplied `home` always wins over `KRELLBOT_HOME`
    or `Path.home()`; the service never reads the process environment to
    decide where to write.
  * `clock` is injected; the service has no internal `time.time()` call.
  * The service does NOT read the OS keyring and does NOT open a network
    transport. Paper commands are local-only.
  * `entries_paused` persists and survives `load_config`. Pause and resume
    are idempotent. Pause does NOT disarm or liquidate. Resume also clears
    an operator close's entry hold (`closed_by_operator_at`).
  * Invalid venue, mode, pack, balance, stop, or a live command sent here
    refuses before any config byte changes. Refusals leave `revision_after`
    equal to `revision_before`.
  * Pause, resume and raise-stop read the first armed record on the market
    and refuse with stored_mode_not_paper when its mode is not paper.
    Disarm removes every record on a market, so it checks each matching
    record and refuses if any is non-paper. The caller payload does not
    influence these stored-mode checks.
  * `stop_live_run`, beside the service, is Run's Stop on a live arm (the
    workstation's `live.disarm`): it removes the stored live record as
    `run.disarm_pack` does, refuses a record that is not live with
    `stored_mode_not_live`, sends nothing to the exchange and leaves the
    same `disarm` receipt, with the live mode.
  * `arm` may carry a daily loss limit (`daily_loss_limit_pct`, M28.31). It
    is validated before any write, set in the same paper command transaction
    as the arm, and an arm whose limit cannot be set is rolled back. Without
    it, `arm` behaves and writes exactly as before.
  * `raise_stop` moves the stop the paper wallet rests for the run, under one
    of the run's journaled order coids, through the venue's `raise_stop`. It
    never writes config: `armed.stop` keeps the pack's stop setting.
  * `set_daily_loss_limit` is the workstation's ``risk.set_daily_loss_limit``:
    it sets or clears an arm's daily loss limit under the paper command lock.
  * `apply_revision` switches a paper run to another saved revision of the
    same strategy on the same venue and pair: a stop and a start of the run,
    made as one config write under the paper command lock and the venue's
    tick lock. The run keeps the position, quantity and resting stop it owns
    and its own settings, and the switch sends no order. It refuses, changing
    no config byte and leaving no receipt, for a live run, when the run no
    longer uses the revision it was compared with, when the arm's own checks
    refuse the revision, when its markets or timeframe differ, while an
    order on the venue has no known outcome, while the paper wallet holds a
    position the run bought that its journal does not show (the tick would
    lose it under another version), and while the check that sent the run's
    last entry is not in the journal and no later check of the run is (the
    next tick could decide that bar again and, under another version, buy
    again).
  * Receipts: each stop, pause, resume, stop raise and loss-limit change that
    names a known venue leaves one `paper_command` record in the journal:
    who gave it (the person, ``krell`` or ``mcp:<client>``), the command,
    the market and run, and the outcome (`applied`, `unchanged` or
    `refused`, with the command's code). A request naming no known venue
    names no market, so it is refused without one. A stop's receipt names
    the arm it ended, so the forward ledger keeps that arm's row and Paper
    runs dates the run's end at the stop. An agent's new arm that its limits
    refused and that was removed again is no stop: its one receipt is an
    ``undo_arm`` (``agent_arm_undone``), never an arm row or an end time. An
    applied revision leaves one ``apply_revision`` receipt naming the arm it
    replaced and the new one: the ledger keeps the replaced arm's row, and
    the run, which did not stop, gets no end time.
"""

from __future__ import annotations

import base64
import dataclasses
import datetime
import hashlib
import json
import math
import os
import re
import sqlite3
import stat
import time
from collections.abc import Callable
from dataclasses import dataclass
from decimal import ROUND_DOWN, Decimal, InvalidOperation
from pathlib import Path
from types import SimpleNamespace

from krellbot import catalog as kb_catalog
from krellbot import config as kb_config
from krellbot import sanitize
from krellbot import secrets as kb_secrets
from krellbot.application.strategy import MAX_REVISION_BYTES, _read_regular_file
from krellbot.data import TF_MS
from krellbot.data.expanded_spot import Rules as PublicRules
from krellbot.data.instruments import (
    METADATA_UNAVAILABLE,
    PAPER_WAVE_KRAKEN_BTC_USD,
    InstrumentMetadataError,
    InstrumentRulesSnapshot,
    pairrules_from_instrument,
)
from krellbot.execution import reservations
from krellbot.execution.paper_history import StrategyIntents, entry_history, unexplained_buys
from krellbot.pack import lint as kb_pack_lint
from krellbot.pack.venue_registry import PUBLIC_MARKETS, paper_venues
from krellbot.venues.base import Truth

SCHEMA_VERSION = "1"

# Stable codes per contracts/commands.md v1 closed set.
CODE_ARMED = "armed"
CODE_DISARMED = "disarmed"
CODE_ENTRIES_PAUSED = "entries_paused"
CODE_ENTRIES_RESUMED = "entries_resumed"
CODE_STOP_RAISED = "stop_raised"
CODE_ALREADY_PAUSED = "already_paused"
CODE_ALREADY_RESUMED = "already_resumed"
CODE_ALREADY_ARMED = "already_armed"
CODE_VENUE_MODE_CONFLICT = "venue_mode_conflict"
CODE_NOT_ARMED = "not_armed"
CODE_INVALID_REQUEST = "invalid_request"
CODE_INVALID_PACK = "invalid_pack"
CODE_LEGACY_PACK_NOT_RUNNABLE = "legacy_pack_not_runnable"
CODE_UNKNOWN_VENUE = "unknown_venue"
CODE_PACK_HAS_NO_MARKET = "pack_has_no_market"
CODE_INVALID_BALANCE = "invalid_balance"
CODE_INVALID_STOP = "invalid_stop"
CODE_MINIMUM_NOT_MET = "minimum_not_met"
CODE_STORED_MODE_NOT_PAPER = "stored_mode_not_paper"
CODE_EXPORTED = "exported"
CODE_OVER_RESERVED = reservations.CODE_OVER_RESERVED
CODE_KILL_SWITCH_ENGAGED = "kill_switch_engaged"
CODE_USER_POLICY_DENIED = "user_policy_denied"
# An arm with a daily loss limit. The first two match the workstation's
# ``risk.set_daily_loss_limit`` codes; ``loss_limit_not_applied`` means the
# arm was rolled back, ``loss_limit_rollback_failed`` that it could not be.
CODE_INVALID_LOSS_LIMIT = "invalid_loss_limit"
CODE_CONFIG_BUSY = "config_busy"
CODE_LOSS_LIMIT_NOT_APPLIED = "loss_limit_not_applied"
CODE_LOSS_LIMIT_ROLLBACK_FAILED = "loss_limit_rollback_failed"
# A stop raise: the run holds nothing or rests no stop of its own; a tick is
# running on the venue (the code ``run.close_position`` uses); the wallet did
# not take the new stop.
CODE_NO_RESTING_STOP = "no_resting_stop"
CODE_TICK_RUNNING = "tick_running"
CODE_STOP_NOT_APPLIED = "stop_not_applied"
# Applying a saved revision to a paper run: it went through; the run no longer
# uses the revision it was compared with; the revision is another strategy's,
# or the one the run uses; its markets or timeframe differ (a stop and a start
# changes those); an order on the venue has no known outcome, or the Outbox
# cannot be read; the revision the run uses cannot be read, or is no longer the
# one its record names; the paper wallet holds a position the run bought that
# its journal does not show; the check that sent the run's last entry is not in
# the journal, and no later check of the run is; the paper wallet, or the
# journal, cannot be read to check those.
CODE_REVISION_APPLIED = "revision_applied"
CODE_RUNNING_REVISION_CHANGED = "running_revision_changed"
CODE_DIFFERENT_STRATEGY = "different_strategy"
CODE_REVISION_ALREADY_RUNNING = "revision_already_running"
CODE_MARKETS_CHANGED = "markets_changed"
CODE_TIMEFRAME_CHANGED = "timeframe_changed"
CODE_UNRESOLVED_ORDER = "unresolved_order"
CODE_OBLIGATIONS_UNAVAILABLE = "obligations_unavailable"
CODE_RUNNING_PACK_UNREADABLE = "running_pack_unreadable"
CODE_POSITION_NOT_JOURNALED = "position_not_journaled"
CODE_ENTRY_NOT_JOURNALED = "entry_not_journaled"
CODE_PAPER_WALLET_UNREADABLE = "paper_wallet_unreadable"
CODE_JOURNAL_UNREADABLE = "journal_unreadable"
_TICK_RUNNING = "A check is running for this market right now. Try again in a moment."
_NO_RESTING_STOP = "No resting stop to raise: this run holds nothing."
_NOT_CHECKED_FIRST = (
    "Another run's stop on this market is checked first, so this raise wouldn't take effect. "
    "Stop that run, or raise its stop instead."
)

# The journal receipt every paper command leaves, its commands and its outcomes.
PAPER_COMMAND_KIND = "paper_command"
COMMAND_DISARM = "disarm"
COMMAND_PAUSE_ENTRIES = "pause_entries"
COMMAND_RESUME_ENTRIES = "resume_entries"
COMMAND_RAISE_STOP = "raise_stop"
COMMAND_SET_DAILY_LOSS_LIMIT = "set_daily_loss_limit"
# A paper run switched to another revision: it names the arm it replaced, as a stop does, and the new one.
COMMAND_APPLY_REVISION = "apply_revision"
# An agent's new arm that its limits refused (or that could not be checked),
# removed again: not a stop anyone gave, so never a run's end or arm row.
COMMAND_UNDO_ARM = "undo_arm"
CODE_AGENT_ARM_UNDONE = "agent_arm_undone"
_REFUSAL_CODE = re.compile(r"[a-z0-9_]{1,64}")
OUTCOME_APPLIED = "applied"
OUTCOME_UNCHANGED = "unchanged"
OUTCOME_REFUSED = "refused"
# Who gave a command when no agent did.
ACTOR_PERSON = "person"
_BUSY_MESSAGE = "another paper command is updating config"
# A refused stop ended no arm.
_NO_ARM_ENDED: dict[str, object] = {"armed_at_ts": None, "pack_version": None}


@dataclass(frozen=True)
class CommandResultV1:
    """Versioned paper-command result.

    `schema_version` is the literal string `"1"`. `effect` is one of
    `changed`, `unchanged`, `refused`. `revision_before` and
    `revision_after` are sha256 hex strings of the on-disk armed-pack
    config bytes; `None` when the file does not yet exist. A refusal
    leaves both revisions equal.
    """

    schema_version: str
    correlation_id: str
    code: str
    ok: bool
    message: str
    effect: str
    revision_before: str | None
    revision_after: str | None
    # Optional. Set only on ``paper.export`` so the on-disk pack bytes
    # can ship to the client. Base64 in the wire shape for JSON safety.
    pack_bytes: bytes | None = None

    def to_dict(self) -> dict:
        out = {
            "schema_version": self.schema_version,
            "correlation_id": self.correlation_id,
            "code": self.code,
            "ok": self.ok,
            "message": self.message,
            "effect": self.effect,
            "revision_before": self.revision_before,
            "revision_after": self.revision_after,
        }
        if self.pack_bytes is not None:
            out["pack_bytes_b64"] = base64.b64encode(self.pack_bytes).decode("ascii")
            out["pack_sha256"] = hashlib.sha256(self.pack_bytes).hexdigest()
            out["pack_bytes_len"] = len(self.pack_bytes)
        return out


def _paper_wallet_text(path: Path) -> str:
    """Only read regular wallets, even if the path changes between stat and open."""
    if not path.is_file():
        raise OSError("Not a regular paper wallet")
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOCTTY", 0)
    with os.fdopen(os.open(path, flags), "r", encoding="utf-8") as wallet:
        if not stat.S_ISREG(os.fstat(wallet.fileno()).st_mode):
            raise OSError("Not a regular paper wallet")
        return wallet.read()


def read_paper_state(home: Path, venue: str) -> dict:
    """Read the paper venue's state file, or return a blank state."""
    path = Path(home) / "run" / f"paper-{venue}.json"
    try:
        state = json.loads(_paper_wallet_text(path))
    except (OSError, ValueError, RecursionError):
        state = None
    if isinstance(state, dict):
        return state
    return {"venue": venue, "balances": {}, "open_orders": [], "recent_fills": []}


def base_quote(pair: str) -> tuple[str, str]:
    """Split a venue pair into ``(base, quote)``.

    Mirrors the paper venue's pair split so the owned-position projection
    and the engine agree on which balance is this market's holding.
    Coinbase product ids use ``BASE-QUOTE`` (wave paper arm: ``BTC-USD``);
    Binance-class compact symbols strip longer stablecoin suffixes first
    (``BTCUSDT`` → BTC/USDT); Kraken-style compact pairs like ``SUIUSD``
    strip a trailing ``USD``.
    """
    if not pair:
        return ("", "")
    if "-" in pair:
        base, _, quote = pair.partition("-")
        if base and quote and "-" not in quote:
            return base, quote
    for quote in ("USDT", "USDC", "USD"):
        if pair.endswith(quote) and len(pair) > len(quote):
            return pair[: -len(quote)], quote
    if len(pair) >= 6:
        return pair[:-3], pair[-3:]
    return pair, ""


def project_owned_position(
    home: Path,
    *,
    venue: str,
    pair: str,
    mode: str,
    as_of_run: str | None,
    starting_cash: Decimal | str | float | None = None,
) -> dict:
    """Project the owned position for one armed market from persisted state.

    Holdings are scoped to this market's base asset only. A shared venue
    wallet may hold balances for other pairs; those are never presented as
    this market's owned position. ``free_cash`` is the quote-asset balance
    string exactly as the state file persists it. When the quote balance
    is absent (just-armed, engine has not materialised ``paper-<venue>.json``
    yet), ``starting_cash`` from the armed record is projected instead of a
    false ``\"0\"``. An explicit persisted ``\"0\"`` stays ``\"0\"``.
    """
    state = read_paper_state(home, venue)
    balances = state.get("balances") or {}
    if not isinstance(balances, dict):
        balances = {}
    base, quote = base_quote(pair)
    free_cash_raw = balances.get(quote) if quote else None
    if isinstance(free_cash_raw, (str, int, float)) and str(free_cash_raw) != "":
        free_cash = str(free_cash_raw)
    elif starting_cash is not None and str(starting_cash) != "":
        free_cash = format(Decimal(str(starting_cash)), "f")
    else:
        free_cash = "0"
    holdings: list[dict] = []
    if base:
        raw = balances.get(base)
        if raw is not None:
            try:
                if Decimal(str(raw)) > 0:
                    # The simulator persists Kraken's historical pair-derived balance key.
                    symbol = "BTC" if venue == "kraken" and pair == PAPER_WAVE_KRAKEN_BTC_USD else base
                    holdings.append({"symbol": symbol, "qty": str(raw)})
            except (InvalidOperation, ValueError, ArithmeticError):
                pass
    return {
        "schema_version": SCHEMA_VERSION,
        "armed": True,
        "venue": venue,
        "pair": pair,
        "mode": mode,
        "free_cash": free_cash,
        "holdings": holdings,
        "as_of_run": as_of_run,
    }


# Cap for workstation chart series. Journal and fill evidence can grow
# without bound; the UI needs a bounded polyline, so we keep the first
# and last points and downsample the middle evenly when over the cap.
PAPER_CHART_MAX_POINTS = 256

# Taker fees match ``krellbot.venues.paper`` Phase-3 costs so fill replay
# for the P&L series uses the same bps the paper venue applied. Duplicated
# here so the chart projection never imports the venue risk path.
_PAPER_TAKER_BPS = {
    "kraken": 40,
    "coinbase": 120,
    "binance": 10,
    "gate": 20,
    "pionex": 5,
    "okx": 10,
    "bybit": 10,
    "kucoin": 10,
    "ourbit": 0,
    "toobit": 0,
    "xt": 20,
    "mexc": 5,
    "deepcoin": 10,
    "lbank": 10,
    "bitget": 10,
    "htx": 20,
    "btcc": 30,
    "cryptocom": 50,
    "binanceus": 2,
    "phemex": 10,
    "bingx": 10,
    "coinex": 20,
    "bitmart": 10,
    "weex": 10,
}

# Slippage the paper venue moves every simulated fill by: a buy fills above
# the close, a sell or stop fill below it. A copy of
# ``krellbot.venues.paper.SLIPPAGE_BPS`` so the assumptions read never imports
# the venue risk path; tests/test_paper_assumptions_route.py pins the two equal.
_PAPER_SLIPPAGE_BPS = 5

# The price step, in decimals, that SUIUSD's fees round down to when no
# instrument snapshot is on disk. It comes from
# ``krellbot.venues.paper.default_rules``, the only built-in rules the paper
# venue has. Copied so the P&L replay never imports the venue risk path.
# tests/test_paper_pnl_matches_wallet.py pins the two equal.
_PAPER_BUILT_IN_PRICE_DECIMALS = {"SUIUSD": 4}


def _chart_decimal(value: object) -> str | None:
    """Finite Decimal as a plain string (no exponent / trailing zeros)."""
    if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal)):
        return None
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError, ArithmeticError):
        return None
    if not number.is_finite():
        return None
    if number.is_zero():
        return "0"
    text = format(number, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _downsample_points(points: list[dict], *, max_points: int = PAPER_CHART_MAX_POINTS) -> list[dict]:
    """Keep first and last; evenly sample the middle when over the cap."""
    if len(points) <= max_points or max_points < 2:
        return points
    last_index = len(points) - 1
    # Always include endpoints; sample the remaining slots across the span.
    inner_slots = max_points - 2
    chosen = {0, last_index}
    for slot in range(inner_slots):
        # Map slot onto (1 .. last_index-1) inclusive.
        idx = 1 + round(slot * (last_index - 2) / max(inner_slots - 1, 1))
        chosen.add(min(max(idx, 1), last_index - 1))
    return [points[i] for i in sorted(chosen)]


def _read_journal_dicts(home: Path) -> list[dict]:
    """Return readable records in journal order for paper history and export."""
    from krellbot import journal as kb_journal

    return kb_journal.read_records_lenient(home)


def _position_series_from_journal(
    records: list[dict],
    *,
    venue: str,
    pair: str,
) -> list[dict]:
    """Build ``[{ts_ms, qty}, …]`` from tick ``owned_qty_after`` for one market."""
    points: list[dict] = []
    for record in records:
        if record.get("kind") != "tick":
            continue
        if record.get("venue") != venue:
            continue
        detail = record.get("detail")
        if not isinstance(detail, dict) or detail.get("pair") != pair:
            continue
        qty = _chart_decimal(detail.get("owned_qty_after"))
        if qty is None:
            continue
        ts = record.get("ts")
        if not isinstance(ts, (int, float)):
            continue
        points.append({"ts_ms": int(ts) * 1000, "qty": qty})
    return _downsample_points(points)


def _recorded_fee(item: dict) -> Decimal | None:
    """The fee the paper venue recorded with a fill, or None for a fill written before it did."""
    fee = _chart_decimal(item.get("fee"))
    return Decimal(fee) if fee is not None else None


def _finite_fill_time(value: object) -> bool:
    """Only place numeric fills on a timeline. Keep integers out of float conversion."""
    return isinstance(value, int) or (isinstance(value, float) and math.isfinite(value))


def _fills_for_pair(state: dict, pair: str) -> list[dict]:
    """Return fill rows for ``pair`` with finite qty/price/ts_ms, sorted."""
    raw = state.get("recent_fills")
    if not isinstance(raw, list):
        return []
    fills: list[dict] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        if item.get("pair") != pair:
            continue
        side = item.get("side")
        if side not in ("buy", "sell"):
            continue
        qty = _chart_decimal(item.get("qty"))
        price = _chart_decimal(item.get("price"))
        ts_ms = item.get("ts_ms")
        if qty is None or price is None or not _finite_fill_time(ts_ms):
            continue
        fills.append(
            {
                "side": side,
                "qty": Decimal(qty),
                "price": Decimal(price),
                "ts_ms": int(ts_ms),
                "fee": _recorded_fee(item),
            }
        )
    fills.sort(key=lambda row: row["ts_ms"])
    return fills


def _paper_fee_price_decimals(home: Path, venue: str, pair: str, fills: list[dict]) -> int | None:
    """Decimals of the price step the paper venue rounded ``pair``'s fees down to.

    Reads the rules the same way the venue's rules provider does
    (``build_paper_rules_provider``): the persisted instrument snapshot
    through ``pairrules_from_instrument``, else SUIUSD's built-in rules. The
    snapshot is read as of the pair's last fill, which is when the venue last
    checked it. So a record that has aged out since then still prices the
    fills it was used for. Returns None when no rules apply (no fills, or no
    usable record); the replay then charges the exact fee.
    """
    if not fills:
        return None
    as_of = max(fill["ts_ms"] for fill in fills) / 1000
    snapshot = InstrumentRulesSnapshot(home, clock=lambda: as_of)
    try:
        return pairrules_from_instrument(snapshot.read_pair(venue, pair, offline=True)).price_decimals
    except InstrumentMetadataError as exc:
        if exc.code == METADATA_UNAVAILABLE:
            return _PAPER_BUILT_IN_PRICE_DECIMALS.get(pair)
        return None
    except (OSError, ValueError):
        return None


def _paper_fee(notional: Decimal, fee_bps: Decimal, price_decimals: int | None) -> Decimal:
    """A fill's taker fee as the paper venue charges it: rounded down to the price step.

    Mirrors the fee on ``PaperVenue``'s entry, exit and stop fills. When the
    step is unknown (``price_decimals`` is None), the fee stays exact.
    """
    fee = notional * fee_bps / Decimal(10_000)
    if price_decimals is None:
        return fee
    return fee.quantize(Decimal(1).scaleb(-price_decimals), rounding=ROUND_DOWN)


def _pnl_and_mark_series(
    *,
    venue: str,
    starting_cash: Decimal,
    fills: list[dict],
    price_decimals: int | None,
) -> tuple[list[dict], list[dict]]:
    """Replay fills into P&L + mark series (Decimal-as-string wire points).

    P&L at each fill is ``cash + qty * fill_price − starting_cash`` after
    that fill is applied the way the paper venue applied it. The fee is the
    one the venue recorded with the fill; a fill written before it recorded
    fees is charged the venue's taker bps, rounded down to the pair's price
    step (``price_decimals``, from ``_paper_fee_price_decimals``). Either way
    a flat P&L equals the wallet's cash change exactly. Marks are the fill prices
    themselves: evidence, never a made-up candle series.
    """
    fee_bps = Decimal(_PAPER_TAKER_BPS.get(venue, 40))
    cash = starting_cash
    qty = Decimal(0)
    pnl_points: list[dict] = []
    mark_points: list[dict] = []

    for fill in fills:
        notional = fill["qty"] * fill["price"]
        # The fee the venue recorded, else (an older fill) the fee as the venue charges it.
        fee = fill["fee"] if fill.get("fee") is not None else _paper_fee(notional, fee_bps, price_decimals)
        # Same order of operations as the venue's balance update.
        if fill["side"] == "buy":
            cash = cash - notional - (0 if venue == "hollaex" else fee)
            qty += fill["qty"] - (fee if venue == "hollaex" else 0)
        else:
            cash = cash + notional - fee
            qty -= fill["qty"]
        equity = cash + qty * fill["price"]
        pnl = equity - starting_cash
        pnl_text = _chart_decimal(pnl)
        price_text = _chart_decimal(fill["price"])
        if pnl_text is None or price_text is None:
            continue
        pnl_points.append({"ts_ms": fill["ts_ms"], "value": pnl_text})
        mark_points.append({"ts_ms": fill["ts_ms"], "price": price_text})

    return _downsample_points(pnl_points), _downsample_points(mark_points)


class PaperChartMarketError(ValueError):
    """A chart read named a market it cannot draw; ``code`` and ``detail`` go on the wire."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


def project_paper_pnl_position_chart(
    home: Path,
    *,
    venue: str | None = None,
    pair: str | None = None,
) -> dict:
    """Closed-shape P&L + position (or mark) series for one armed paper market.

    * ``position`` — journal tick ``owned_qty_after`` over time for the
      armed ``(venue, pair)``.
    * ``pnl`` — fill-replay equity minus ``starting_cash`` (paper-state
      ``recent_fills`` for the armed pair).
    * ``marks`` — fill prices for the same pair (the mark series the
      milestone allows when position evidence is thin).

    ``venue`` and ``pair`` pick the armed record, so each strategy's status
    draws its own series. Without either, the first armed record is used,
    as ``/api/v1/paper/position`` does. Only one of them, or a market with
    no armed record, raises ``PaperChartMarketError`` rather than drawing
    another strategy's series.

    When no pack is armed and no market is named, the body is
    ``{"schema_version", "armed": false}``. Series stay empty rather than
    fabricated when journal/fills are absent.
    """
    home = Path(home)
    if bool(venue) != bool(pair):
        raise PaperChartMarketError("market_incomplete", "Send both venue and pair, or neither.")
    try:
        config = kb_config.load_config(home)
    except (OSError, ValueError):
        return {"schema_version": SCHEMA_VERSION, "armed": False}
    if venue and pair:
        selected = kb_config.find_armed(config, venue, pair)
        if selected is None:
            raise PaperChartMarketError("not_armed", "No strategy is armed on this venue and pair.")
        armed = selected
    elif not config.armed:
        return {"schema_version": SCHEMA_VERSION, "armed": False}
    else:
        armed = config.armed[0]
    starting_raw = armed.starting_cash
    starting_cash = Decimal(str(starting_raw)) if starting_raw is not None else Decimal(0)
    starting_text = _chart_decimal(starting_cash) or "0"

    records = _read_journal_dicts(home)
    position = _position_series_from_journal(records, venue=armed.venue, pair=armed.pair)

    state = read_paper_state(home, armed.venue)
    fills = _fills_for_pair(state, armed.pair)
    pnl, marks = _pnl_and_mark_series(
        venue=armed.venue,
        starting_cash=starting_cash,
        fills=fills,
        price_decimals=_paper_fee_price_decimals(home, armed.venue, armed.pair, fills),
    )

    return {
        "schema_version": SCHEMA_VERSION,
        "armed": True,
        "venue": armed.venue,
        "pair": armed.pair,
        "mode": armed.mode,
        "pack_id": armed.pack_id,
        "starting_cash": starting_text,
        "pnl": pnl,
        "position": position,
        "marks": marks,
    }


def _positive_number_text(value: object) -> str | None:
    """A finite positive JSON number as plain Decimal text, else None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    text = _chart_decimal(value)
    if text is None or Decimal(text) <= 0:
        return None
    return text


def _assumption_stop(pack: dict) -> dict | None:
    """The pack's ``risk.stop`` rule as the engine reads it, or None.

    ``pct`` and ``atr`` are the stop types ``run.arm_pack`` and the tick
    compute; any other shape is not described.
    """
    risk = pack.get("risk")
    stop = risk.get("stop") if isinstance(risk, dict) else None
    if not isinstance(stop, dict):
        return None
    if stop.get("type") == "pct":
        pct = _positive_number_text(stop.get("pct"))
        return {"type": "pct", "pct": pct} if pct is not None else None
    if stop.get("type") == "atr":
        length = stop.get("len")
        mult = _positive_number_text(stop.get("mult"))
        if isinstance(length, int) and not isinstance(length, bool) and length > 0 and mult is not None:
            return {"type": "atr", "len": length, "mult": mult}
    return None


def project_paper_assumptions(home: Path, *, venue: str, pair: str | None = None) -> dict:
    """What a paper run on ``venue`` assumes, as the paper engine uses it.

    * ``fee_bps`` — the venue's taker fee from ``_PAPER_TAKER_BPS``, charged
      on every buy and every sell fill (``fee_model``, the research label).
      A registered public market charges its own: Hyperliquid 7, HollaEx
      the tier fee its saved terms record, while it is a whole number of
      basis points (else None, as without fresh terms).
    * ``slippage_bps`` — ``_PAPER_SLIPPAGE_BPS``, applied against each fill.

    Both are None for a venue the paper engine does not list. With ``pair``,
    the paper-mode armed record for ``(venue, pair)`` adds what that run was
    armed with: the pack's ``timeframe`` (decisions act on closed candles of
    it), its ``stop`` rule, and ``starting_cash`` in the pair's ``quote``
    asset. Each is None when the record or its pack does not give it.

    Read-only: reads config and the armed pack file as ``run`` does, and
    never constructs a venue or writes.
    """
    from krellbot.application.research import FEE_MODEL

    known = venue in _PAPER_TAKER_BPS or venue in PUBLIC_MARKETS
    rate = _PAPER_TAKER_BPS.get(venue)
    if venue == "hyperliquid":
        rate = 7
    if venue == "hollaex":
        # The observed tier fee from the saved terms, never a float: whole basis points, else unknown.
        rules, _ = _pair_rules(Path(home), venue, pair or PUBLIC_MARKETS[venue])
        bps = rules.fee_rate * 10000 if rules else None
        rate = int(bps) if bps is not None and bps == bps.to_integral_value() else None
    body: dict = {
        "schema_version": SCHEMA_VERSION,
        "venue": venue,
        "pair": pair or None,
        "fee_model": FEE_MODEL if known else None,
        "fee_bps": rate,
        "slippage_bps": _PAPER_SLIPPAGE_BPS if known else None,
        "timeframe": None,
        "stop": None,
        "starting_cash": None,
        "quote": None,
    }
    if not known or not pair:
        return body
    try:
        config = kb_config.load_config(Path(home))
    except (OSError, ValueError):
        return body
    armed = kb_config.find_armed(config, venue, pair)
    if armed is None or armed.mode != "paper":
        return body

    # The pack file alone, as ``run.armed_pack_dict`` reads it. While a numbered
    # paper run's file can't be read, its tick follows the run's kept copy
    # (``run.tick_rules``); here a missing or unparseable file reads as unknown.
    try:
        pack = json.loads(Path(armed.pack_path).read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        pack = {}
    if not isinstance(pack, dict):
        pack = {}
    timeframe = pack.get("timeframe")
    body["timeframe"] = timeframe if isinstance(timeframe, str) and timeframe in TF_MS else None
    body["stop"] = _assumption_stop(pack)
    if armed.starting_cash is not None:
        body["starting_cash"] = _chart_decimal(armed.starting_cash)
    body["quote"] = base_quote(armed.pair)[1] or None
    return body


# ---- what a stopped paper run left in place (read-only) -----------------------

# A venue id that names a paper wallet file under ``<home>/run``.
_PAPER_WALLET_VENUE = re.compile(r"[a-z0-9_-]+")


def _paper_wallet_missing(home: Path, venue: str) -> bool:
    """Only a missing entry is first use. Treat unresolved links as existing wallets."""
    path = Path(home) / "run" / f"paper-{venue}.json"
    try:
        path.lstat()
    except FileNotFoundError:
        return True
    except OSError:
        # The regular-file reader handles inaccessible paths without guessing balances.
        return False
    return False


def _read_paper_wallet(home: Path, venue: str) -> dict:
    """The paper wallet ``<home>/run/paper-<venue>.json``, fractions as Decimal; ``{}`` when unreadable.

    Not ``read_paper_state``: that parses JSON fractions as binary floats, and
    ``parse_float=Decimal`` keeps a quantity or stop price exact if a wallet
    ever holds one as a number rather than a string.
    """
    path = Path(home) / "run" / f"paper-{venue}.json"
    try:
        state = json.loads(_paper_wallet_text(path), parse_float=Decimal)
    except (OSError, ValueError, InvalidOperation, RecursionError):
        return {}
    return state if isinstance(state, dict) else {}


def _wallet_decimal(value: object) -> Decimal | None:
    """A finite Decimal from a wallet or journal value, keeping its exponent, else ``None``."""
    if isinstance(value, bool) or not isinstance(value, (str, int, Decimal)):
        return None
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError, ArithmeticError):
        return None
    return number if number.is_finite() else None


def _tick_mode(detail: dict) -> str | None:
    """A tick's mode as the ownership projection reads it: explicit, or paper's trace key; else ``None``."""
    mode = detail.get("mode")
    if isinstance(mode, str) and mode.strip():
        return mode
    return "paper" if "decision_trace_bars" in detail else None


def _journaled_order_coids(ticks: list[dict]) -> set[str]:
    """The order coids a run's ticks journaled (``entry_coid``): its entries, and its repaired stops."""
    return {c for t in ticks if isinstance(c := t["detail"].get("entry_coid"), str) and c}


def _own_resting_stop(state: dict, *, pair: str, order_coids: set[str]) -> tuple[str, Decimal | None] | None:
    """The first stop resting on ``pair`` under one of ``order_coids``: ``(coid, price)``, else ``None``.

    A paper stop rests under its entry's coid, so a run's own stop is the one
    under a coid the run journaled. The price is ``None`` when the wallet's
    value is not a finite number.
    """
    orders = state.get("open_orders")
    for order in orders if isinstance(orders, list) else []:
        if not isinstance(order, dict) or order.get("pair") != pair or order.get("stop_price") is None:
            continue
        coid = order.get("coid")
        if isinstance(coid, str) and coid in order_coids:
            return coid, _wallet_decimal(order["stop_price"])
    return None


def _first_resting_stop_coid(state: dict, *, pair: str) -> object:
    """The coid of the stop the paper venue checks for ``pair``: the first one resting on it (``resting_stop``)."""
    orders = state.get("open_orders")
    for order in orders if isinstance(orders, list) else []:
        if isinstance(order, dict) and order.get("pair") == pair and order.get("stop_price") is not None:
            return order.get("coid")
    return None


def _left_in_place(state: dict, *, venue: str, pair: str, ticks: list[dict]) -> dict | None:
    """What one stopped paper run still holds in ``state``, from its paper ticks (journal order).

    The quantity is what the strategy owned at its last tick that counted it
    (``owned_qty_after``), less any stop of its own that filled after that tick
    and that the journal never accounted, and never more than the wallet holds
    of the asset. So external inventory of the same asset is never counted. A
    later feed-failure tick (``fetch_error``, ``check_incomplete``) carries no
    quantity: it ran no engine step, so the earlier count still stands. The
    stop is the one the wallet still rests on the pair under one of the run's
    own journaled order coids (a paper stop rests under its entry's coid, and
    a repaired stop's coid is journaled as ``entry_coid`` too), or ``None``.
    """
    last = next((t for t in reversed(ticks) if _wallet_decimal(t["detail"].get("owned_qty_after")) is not None), None)
    if last is None:
        return None
    held = _wallet_decimal(last["detail"]["owned_qty_after"])
    if held is None or held <= 0:
        return None
    base, _quote = base_quote(pair)
    balances = state.get("balances")
    in_wallet = _wallet_decimal(balances.get(base)) if isinstance(balances, dict) and base else None
    if in_wallet is None or in_wallet <= 0:
        return None

    # The run's own resting stops share its journaled order coids; a fill the
    # tick explained is listed in that tick's ``stop_fill_ids``.
    order_coids = _journaled_order_coids(ticks)
    accounted: set[str] = set()
    for t in ticks:
        ids = t["detail"].get("stop_fill_ids")
        if isinstance(ids, list):
            accounted.update(i for i in ids if isinstance(i, str))
    since_ms = int(last["ts"]) * 1000 if isinstance(last.get("ts"), (int, float)) else 0
    stopped_since = Decimal(0)
    fills = state.get("recent_fills")
    for fill in fills if isinstance(fills, list) else []:
        if not isinstance(fill, dict) or fill.get("pair") != pair or fill.get("side") != "sell":
            continue
        order_coid, fill_id = fill.get("order_coid"), fill.get("id")
        if not isinstance(order_coid, str) or order_coid not in order_coids:
            continue
        if isinstance(fill_id, str) and fill_id in accounted:
            continue
        ts_ms = fill.get("ts_ms")
        qty = _wallet_decimal(fill.get("qty"))
        if isinstance(ts_ms, (int, float)) and ts_ms >= since_ms and qty is not None and qty > 0:
            stopped_since += qty
    qty = min(held - stopped_since, in_wallet)
    if qty <= 0:
        return None

    own = _own_resting_stop(state, pair=pair, order_coids=order_coids)
    stop = own[1] if own is not None else None
    # The simulator persists Kraken's historical pair-derived balance key (see project_owned_position).
    asset = "BTC" if venue == "kraken" and pair == PAPER_WAVE_KRAKEN_BTC_USD else base
    return {"asset": asset, "qty": format(qty, "f"), "stop": format(stop, "f") if stop is not None else None}


def _left_in_place_by_run(
    home: Path, config: kb_config.Config, records: list[dict]
) -> dict[tuple[str, str, str], dict]:
    """``left_in_place`` for each stopped paper run with something left, keyed ``(venue, pack, pair)``.

    A run is the journal's ticks for one ``(venue, pack, pair)``, as Paper runs
    and Portfolio list them. It is stopped when no strategy is armed on its
    venue and pair: a run still armed, or a market armed again by another
    strategy, is managed, so nothing is "left" by it. Only a run whose last
    tick is paper is read; a live run's wallet is never opened. Read-only.
    """
    armed_markets = {(armed.venue, armed.pair) for armed in config.armed}
    ticks: dict[tuple[str, str, str], list[dict]] = {}
    for record in records:
        if record.get("kind") != "tick":
            continue
        venue = record.get("venue")
        pack_id = record.get("pack")
        detail = record.get("detail")
        if not isinstance(venue, str) or not isinstance(pack_id, str) or not pack_id or not isinstance(detail, dict):
            continue
        pair = detail.get("pair")
        if isinstance(pair, str) and pair:
            ticks.setdefault((venue, pack_id, pair), []).append(record)

    left: dict[tuple[str, str, str], dict] = {}
    wallets: dict[str, dict] = {}
    for (venue, pack_id, pair), run_ticks in ticks.items():
        if (venue, pair) in armed_markets or not _PAPER_WALLET_VENUE.fullmatch(venue):
            continue
        # A last tick with no mode (e.g. a ``live_refused`` record) is skipped on purpose, so live is never read.
        if _tick_mode(run_ticks[-1]["detail"]) != "paper":
            continue
        if venue not in wallets:
            wallets[venue] = _read_paper_wallet(home, venue)
        paper_ticks = [t for t in run_ticks if _tick_mode(t["detail"]) == "paper"]
        found = _left_in_place(wallets[venue], venue=venue, pair=pair, ticks=paper_ticks)
        if found is not None:
            left[(venue, pack_id, pair)] = found
    return left


def project_left_in_place(home: Path) -> list[dict]:
    """Every stopped paper run that still holds a position, and what it left in place.

    One ``{"venue", "pair", "pack_id", "left_in_place"}`` per run, where
    ``left_in_place`` is ``{"asset", "qty", "stop"}``: the strategy-owned
    quantity and the resting stop's price (``None`` when none rests) as exact
    Decimal strings from ``<home>/run/paper-<venue>.json``. New stops retain
    an exit-only manager until flat. Read-only: never constructs a venue or writes.
    """
    home = Path(home)
    try:
        config = kb_config.load_config(home)
    except (OSError, ValueError):
        config = kb_config.Config()
    left = _left_in_place_by_run(home, config, _read_journal_dicts(home))
    return [
        {"venue": venue, "pair": pair, "pack_id": pack_id, "left_in_place": found}
        for (venue, pack_id, pair), found in left.items()
    ]


# ---- committed versus available paper capital (M30.4, read-only) ---------------

# Whether the listed commitments agree with the arm-time check's own total.
CAPITAL_CHECK_MATCHES = "matches"
CAPITAL_CHECK_MISMATCH = "mismatch"
CAPITAL_CHECK_UNAVAILABLE = "unavailable"
# The run config as this read found it.
CAPITAL_CONFIG_OK = "ok"
CAPITAL_CONFIG_MISSING = "missing"
CAPITAL_CONFIG_UNREADABLE = "unreadable"
# A venue wallet's quote cash.
CAPITAL_WALLET_OK = "ok"
CAPITAL_WALLET_NONE_YET = "no_wallet"
CAPITAL_WALLET_UNREADABLE = "unreadable"
CAPITAL_WALLET_NO_QUOTE = "no_quote"
CAPITAL_WALLET_INVALID_BALANCE = "invalid_balance"
# Why a config entry is not listed. ``unreadable_entry`` is one config.load_config drops (so no tick or
# arm-time check sees it either); the rest load, but hold a value no paper run can be counted with.
CAPITAL_SKIP_UNREADABLE = "unreadable_entry"
CAPITAL_SKIP_UNKNOWN_MODE = "unknown_mode"
CAPITAL_SKIP_UNKNOWN_VENUE = "unknown_venue"
CAPITAL_SKIP_NO_QUOTE = "no_quote_asset"
CAPITAL_SKIP_CAP = "cap_not_usable"
CAPITAL_SKIP_CASH = "starting_cash_not_usable"
# Whether a listed run can buy at the next tick, as far as its record, journal and wallet tell. Only
# ``can_buy`` runs count against a wallet's free cash; the others are named, never counted.
CAPITAL_NEXT_CAN_BUY = "can_buy"
CAPITAL_NEXT_IN_POSITION = "in_position"
CAPITAL_NEXT_PAUSED = "paused"
CAPITAL_NEXT_CLOSED = "closed"
CAPITAL_NEXT_KILL_SWITCH = "kill_switch"
CAPITAL_NEXT_UNRESOLVED_ORDER = "unresolved_order"
CAPITAL_NEXT_OWNERSHIP_UNKNOWN = "ownership_unknown"
# Longest pack id a skipped entry is named by; a longer one is not a pack id.
_CAPITAL_PACK_ID_MAX = 128


def _capital_commitment(armed: kb_config.ArmedPack) -> Decimal | None:
    """What this paper arm reserves at arm time, or ``None`` when it records no starting cash.

    This is the term ``reservations.reserved_cash`` adds for the arm, written the same way, so the
    commitments listed here add up to that total. ``project_capital_commitments`` checks that they do
    and reports any difference instead of hiding it.
    """
    if armed.starting_cash is None:
        return None
    return Decimal(str(armed.starting_cash)) * Decimal(str(armed.cap)) / Decimal(100)


def _capital_skip_reason(armed: kb_config.ArmedPack) -> str | None:
    """Why a loaded paper or live record is not a countable paper run, else ``None``."""
    if armed.mode not in ("paper", "live"):
        return CAPITAL_SKIP_UNKNOWN_MODE
    if armed.mode == "live":
        return None
    if not _names_a_market(armed.venue):
        return CAPITAL_SKIP_UNKNOWN_VENUE
    if not base_quote(armed.pair)[1]:
        return CAPITAL_SKIP_NO_QUOTE
    cap = armed.cap
    if not cap.is_finite() or cap <= 0 or cap > 100:
        return CAPITAL_SKIP_CAP
    cash = armed.starting_cash
    if cash is not None and (not cash.is_finite() or cash <= 0):
        return CAPITAL_SKIP_CASH
    return None


def _capital_skipped_pack_id(pack_id: object) -> str | None:
    if isinstance(pack_id, str) and 0 < len(pack_id) <= _CAPITAL_PACK_ID_MAX and pack_id.isprintable():
        return pack_id
    return None


def _capital_config(home: Path) -> tuple[str, list[kb_config.ArmedPack], int]:
    """``(config state, loaded records in config order, entries config.load_config dropped)``.

    The records are decoded as ``config.load_config`` decodes them, the list both ``run.tick`` and
    the arm-time check read. A config it cannot load (it raises on a value that is not a number) or
    that is not a JSON object with an ``armed`` list is ``unreadable``: nothing in it is counted. The
    records and the entry count come from one read, so a stop saved between two reads never shows
    as an unreadable entry, and a file removed after the existence check is ``unreadable``, never
    an empty account.
    """
    path = kb_config.config_path(home)
    if not path.exists():
        return CAPITAL_CONFIG_MISSING, [], 0
    try:
        snapshot = kb_config.read_existing_config(home)
        raw = snapshot.loaded.raw if snapshot.loaded is not None else None
        loaded = snapshot.armed
    except (OSError, ValueError, ArithmeticError, TypeError, RecursionError):
        return CAPITAL_CONFIG_UNREADABLE, [], 0
    entries = raw.get("armed", []) if isinstance(raw, dict) else None
    if not isinstance(entries, list):
        return CAPITAL_CONFIG_UNREADABLE, [], 0
    return CAPITAL_CONFIG_OK, loaded, max(len(entries) - len(loaded), 0)


def _capital_reservation_totals(home: Path) -> tuple[Decimal, Decimal] | None:
    """``(reserved, pool)`` from the arm-time check's own functions; ``None`` when it cannot add them up."""
    try:
        reserved = reservations.reserved_cash(home)
        pool = reservations.paper_account_cash(home)
    except (OSError, ValueError, ArithmeticError, TypeError, RecursionError):
        return None
    if not (reserved.is_finite() and pool.is_finite()):
        return None
    return reserved, pool


def _capital_wallet(home: Path, venue: str, wallets: dict[str, dict | None]) -> dict | None:
    """The venue's paper wallet, read once per call: ``None`` before it exists, ``{}`` when unreadable."""
    if venue not in wallets:
        wallets[venue] = None if _paper_wallet_missing(home, venue) else _read_paper_wallet(home, venue)
    return wallets[venue]


def _capital_next_buy(
    home: Path, armed: kb_config.ArmedPack, wallet: dict | None, *, kill_engaged: bool, obligations
) -> str:
    """Whether this paper run is counted against its wallet's free cash, or why not.

    A run is counted (``can_buy``) when none of the holds ``run.tick`` reads here stops its next buy:
    new buys not paused and not held since an operator close; the kill switch off
    (``live_gate.kill_state``, fail-closed); no unsettled order on its venue and mode, and a readable
    order store (``obligations.blocks_entries``); a journal that can show what it holds; and nothing
    held, the journal-attributed quantity bounded by the base the wallet holds, as the tick bounds it.
    A wallet that does not exist or cannot be read holds no base, as the tick reads it. A daily loss
    limit and a lapsed license can still hold a counted run's buy: they need candles or the license
    cache, are not read here, and the screen says so.
    """
    from krellbot.run.reconcile import OwnershipIdentity, project_ownership

    if armed.entries_paused:
        return CAPITAL_NEXT_PAUSED
    if armed.closed_by_operator_at is not None:
        return CAPITAL_NEXT_CLOSED
    if kill_engaged:
        return CAPITAL_NEXT_KILL_SWITCH
    if obligations.blocks_entries(venue=armed.venue, mode="paper"):
        return CAPITAL_NEXT_UNRESOLVED_ORDER
    identity = OwnershipIdentity(pack_id=armed.pack_id, venue=armed.venue, pair=armed.pair, mode="paper")
    ownership = project_ownership(home, identity)
    if ownership.ambiguous:
        return CAPITAL_NEXT_OWNERSHIP_UNKNOWN
    balances = wallet.get("balances") if isinstance(wallet, dict) else None
    held = _wallet_decimal(balances.get(base_quote(armed.pair)[0])) if isinstance(balances, dict) else None
    wallet_base = held if held is not None and held > 0 else Decimal(0)
    return CAPITAL_NEXT_IN_POSITION if min(ownership.attributable_qty, wallet_base) > 0 else CAPITAL_NEXT_CAN_BUY


def _capital_free_cash(state: dict | None, quote: str) -> tuple[str, Decimal | None]:
    """A venue wallet's free ``quote`` cash as the tick reads it: ``(state, amount)``.

    A wallet not created yet, or one that cannot be read, has no amount. A missing quote balance is
    zero, as the tick reads it. A balance that is not a finite amount of at least zero is never shown.
    """
    if state is None:
        return CAPITAL_WALLET_NONE_YET, None
    balances = state.get("balances", {})
    if not state or not isinstance(balances, dict):
        return CAPITAL_WALLET_UNREADABLE, None
    if quote not in balances:
        return CAPITAL_WALLET_NO_QUOTE, Decimal(0)
    amount = _wallet_decimal(balances[quote])
    if amount is None or amount < 0:
        return CAPITAL_WALLET_INVALID_BALANCE, None
    return CAPITAL_WALLET_OK, amount


def project_capital_commitments(home: Path) -> dict:
    """Committed versus available spot paper capital, in the order runs size from cash.

    Read-only, from ``<home>/config.json`` (through ``config.load_config``), the paper wallets
    ``<home>/run/paper-<venue>.json`` of venues with a paper run, and the arm-time check's own
    ``reservations.reserved_cash`` and ``reservations.paper_account_cash``. Never constructs a
    venue, evaluates a stop, writes, or reaches the network.

    * ``arms`` — paper runs in declared order: the config's insertion order, which is the order
      ``run.tick`` walks a venue's runs in. ``position`` counts across all of them, ``venue_order``
      within the venue: earlier runs size first. ``commitment`` is the run's arm-time reservation,
      ``starting_cash * cap / 100`` (``None`` without a recorded starting cash). It never sizes a
      buy: the tick buys ``cap`` percent of the free cash left when the run's turn comes.
      ``next_buy`` says whether the run is counted against its wallet (``can_buy``) or why not
      (``paused``, ``closed``, ``kill_switch``, ``unresolved_order``, ``ownership_unknown``,
      ``in_position``). A daily loss limit or a lapsed license can still hold a counted run's buy.
    * ``reservations`` — the arm-time check: ``reserved`` and ``pool`` are its own totals,
      ``listed`` adds the commitments above, and ``check`` says whether they agree (``matches``),
      differ (``mismatch``, both shown) or cannot be added up (``unavailable``, no totals shown).
      The check spans every venue. ``left_to_reserve`` is how much more a new run starting with at
      most ``pool`` may reserve (a larger deposit raises the pool for its own arm); ``over_reserved``
      how far reservations already exceed it. Both are derived, and ``None`` unless ``check`` is
      ``matches``. ``quotes`` names every quote asset the check adds together as plain numbers.
    * ``wallets`` — one per venue and quote asset with a paper run: the wallet's free quote cash,
      ``committed``, what the counted runs reserved (``counted`` lists them; ``positions`` lists every
      run on the wallet), and ``shortfall``, committed minus free cash and never below
      zero (derived). An unknown free cash (no wallet yet, unreadable, not a usable amount) leaves
      both ``None``.
    * ``skipped`` — config entries not counted, with why. Live runs are not listed or read.

    Open-order quantity and base balances are never part of the answer. Amounts are exact Decimal
    strings without exponent.
    """
    home = Path(home)
    config_state, loaded, dropped = _capital_config(home)
    skipped: list[dict] = [{"pack_id": None, "reason": CAPITAL_SKIP_UNREADABLE} for _ in range(dropped)]

    arms: list[dict] = []
    commitments: list[Decimal] = []
    venue_counts: dict[str, int] = {}
    wallet_rows: dict[tuple[str, str], dict] = {}
    wallet_reads: dict[str, dict | None] = {}
    # Holds that stop every paper buy the tick would make, read once (both read-only, fail-closed).
    from krellbot.application import live_gate as kb_live_gate
    from krellbot.execution.obligations import read_obligations

    kill_engaged = kb_live_gate.kill_state(home).engaged
    obligations = read_obligations(home)
    for armed in loaded:
        reason = _capital_skip_reason(armed)
        if reason is not None:
            skipped.append({"pack_id": _capital_skipped_pack_id(armed.pack_id), "reason": reason})
            continue
        if armed.mode != "paper":
            continue
        quote = base_quote(armed.pair)[1]
        commitment = _capital_commitment(armed)
        next_buy = _capital_next_buy(
            home,
            armed,
            _capital_wallet(home, armed.venue, wallet_reads),
            kill_engaged=kill_engaged,
            obligations=obligations,
        )
        venue_counts[armed.venue] = venue_counts.get(armed.venue, 0) + 1
        position = len(arms) + 1
        arms.append(
            {
                "position": position,
                "venue_order": venue_counts[armed.venue],
                "venue": armed.venue,
                "pair": armed.pair,
                "pack_id": armed.pack_id,
                "quote": quote,
                "cap_pct": _exact(armed.cap),
                "starting_cash": _exact(armed.starting_cash),
                "commitment": _exact(commitment),
                "next_buy": next_buy,
            }
        )
        row = wallet_rows.setdefault((armed.venue, quote), {"committed": Decimal(0), "positions": [], "counted": []})
        row["positions"].append(position)
        if commitment is not None:
            commitments.append(commitment)
        # A wallet counts only what the runs that can buy next reserved: a run in a position, or with
        # new buys held, does not draw on free cash at the next tick.
        if next_buy == CAPITAL_NEXT_CAN_BUY:
            row["counted"].append(position)
            if commitment is not None:
                row["committed"] += commitment

    wallets: list[dict] = []
    for (venue, quote), row in wallet_rows.items():
        state, free = _capital_free_cash(wallet_reads[venue], quote)
        shortfall = None if free is None else max(row["committed"] - free, Decimal(0))
        wallets.append(
            {
                "venue": venue,
                "quote": quote,
                "state": state,
                "free_cash": _exact(free),
                "committed": _exact(row["committed"]),
                "shortfall": _exact(shortfall),
                "positions": row["positions"],
                "counted": row["counted"],
            }
        )

    listed = sum(commitments, Decimal(0))
    totals = _capital_reservation_totals(home) if config_state != CAPITAL_CONFIG_UNREADABLE else None
    if totals is None:
        check, reserved, pool = CAPITAL_CHECK_UNAVAILABLE, None, None
    else:
        reserved, pool = totals
        check = CAPITAL_CHECK_MATCHES if reserved == listed else CAPITAL_CHECK_MISMATCH
    # Room to reserve is derived from the check's totals only while they agree with this list.
    matches = totals is not None and check == CAPITAL_CHECK_MATCHES
    quotes = sorted({a["quote"] for a in arms if a["commitment"] is not None})
    return {
        "schema_version": SCHEMA_VERSION,
        "mode": "paper",
        "scope": "spot_paper",
        "config": config_state,
        "reservations": {
            "check": check,
            "pool": _exact(pool),
            "reserved": _exact(reserved),
            "listed": _exact(listed),
            "left_to_reserve": _exact(max(pool - reserved, Decimal(0))) if matches else None,
            "over_reserved": _exact(max(reserved - pool, Decimal(0))) if matches else None,
            "quotes": quotes,
        },
        "arms": arms,
        "wallets": wallets,
        "skipped": skipped,
    }


# ---- paper command receipts and the stop raise's reads -------------------------


def _append_paper_command_receipt(
    home: Path,
    *,
    ts: int,
    command: str,
    mode: str,
    venue: str,
    pair: object,
    pack_id: str | None,
    values: dict[str, object],
    outcome: str,
    code: str,
    actor: str = ACTOR_PERSON,
) -> None:
    """Append one paper command's receipt to ``home/journal``.

    ``kind`` is ``paper_command`` and ``detail`` names the command, the
    ``actor`` (``person`` unless told otherwise), the ``mode`` of the record
    it acted on (so a refused command on a live record never reads as
    paper), the market and run, the command's own ``values`` (a stop raise's
    or a loss limit's ``from`` and ``to``, a stop's ``armed_at_ts`` and
    ``pack_version``), the ``outcome`` (``applied``, ``unchanged`` or
    ``refused``) and its ``code``. A requested pair is kept only as short
    plain text. Written under the explicit ``home``, never the process
    environment's. A failed
    write is swallowed, as the agent audit's is, so a read-only journal never
    turns a refusal into a crash or a success.
    """
    record = {
        "ts": int(ts),
        "kind": PAPER_COMMAND_KIND,
        "venue": venue,
        "pack": pack_id or "-",
        "bar_ts": 0,
        "detail": {
            "command": command,
            "actor": actor,
            "mode": mode,
            "venue": venue,
            "pair": sanitize.text(pair[:256], max_len=64) if isinstance(pair, str) else None,
            "pack_id": pack_id,
            **values,
            "outcome": outcome,
            "code": code,
        },
    }
    journal_dir = Path(home) / "journal"
    try:
        journal_dir.mkdir(parents=True, exist_ok=True)
        if os.name != "nt":
            os.chmod(journal_dir, 0o700)
        month = datetime.datetime.fromtimestamp(int(ts), tz=datetime.timezone.utc)
        path = journal_dir / f"{month:%Y-%m}.jsonl"
        line = json.dumps(sanitize.redact(record), separators=(",", ":"), ensure_ascii=False, default=str) + "\n"
        fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            with os.fdopen(fd, "a", encoding="utf-8", newline="\n", closefd=False) as fh:
                fh.write(line)
                fh.flush()
                os.fsync(fd)
        finally:
            os.close(fd)
        if os.name != "nt":
            os.chmod(path, 0o600)
    except (OSError, ValueError, OverflowError):
        return


def _names_a_market(venue: object) -> bool:
    """True when a command's venue is one Krellbot knows, as a plain name: only then does it leave a receipt."""
    # A known runtime venue still needs a plain wallet name and an
    # independently qualified market. Public additions use no credentials.
    return (
        isinstance(venue, str)
        and (venue in kb_secrets.VENUES or venue in PUBLIC_MARKETS)
        and _PAPER_WALLET_VENUE.fullmatch(venue) is not None
        and venue in paper_venues(2)
    )


def _percent_text(pct: Decimal | None) -> str | None:
    """A loss-limit percent as plain text, without exponent or trailing zeros (``50``, ``2.5``)."""
    if pct is None:
        return None
    if not pct.is_finite():
        return None
    text = format(pct, "f")
    return (text.rstrip("0").rstrip(".") if "." in text else text) or "0"


def _paper_stops(records: list[dict], *, commands: tuple[str, ...] = (COMMAND_DISARM,)) -> list[dict]:
    """The journal's applied paper stops, in journal order.

    One ``{"ts", "venue", "pack_id", "pair", "armed_at_ts", "pack_version"}``
    per ``disarm`` receipt whose outcome is ``applied`` and whose record was
    paper. ``armed_at_ts`` and ``pack_version`` are the arm the stop ended,
    or ``None`` when the receipt does not carry them. ``commands`` names the
    receipts read: the forward ledger also reads ``apply_revision``, whose
    arm was replaced by another of the same run, so the run did not stop.
    Read-only.
    """
    stops: list[dict] = []
    for record in records:
        detail = record.get("detail")
        if record.get("kind") != PAPER_COMMAND_KIND or not isinstance(detail, dict):
            continue
        if detail.get("command") not in commands or (detail.get("outcome"), detail.get("mode")) != (
            OUTCOME_APPLIED,
            "paper",
        ):
            continue
        ts, venue, pack_id, pair = record.get("ts"), record.get("venue"), detail.get("pack_id"), detail.get("pair")
        if isinstance(ts, bool) or not isinstance(ts, int):
            continue
        if not all(isinstance(text, str) and text for text in (venue, pack_id, pair)):
            continue
        armed_at = detail.get("armed_at_ts")
        version = detail.get("pack_version")
        stops.append(
            {
                "ts": ts,
                "venue": venue,
                "pack_id": pack_id,
                "pair": pair,
                "armed_at_ts": armed_at if isinstance(armed_at, int) and not isinstance(armed_at, bool) else None,
                "pack_version": version if isinstance(version, str) and version else None,
            }
        )
    return stops


def paper_run_stop_times(records: list[dict]) -> dict[tuple[str, str, str], int]:
    """When each paper run was last stopped, in seconds, keyed ``(venue, pack, pair)`` as Paper runs keys runs.

    Read from the stop receipts in ``records`` (the journal); a run stopped
    before receipts existed has none.
    """
    stopped: dict[tuple[str, str, str], int] = {}
    for stop in _paper_stops(records):
        key = (stop["venue"], stop["pack_id"], stop["pair"])
        stopped[key] = max(stopped.get(key, stop["ts"]), stop["ts"])
    return stopped


def _paper_run_ticks(home: Path, armed: kb_config.ArmedPack) -> list[dict]:
    """The armed run's paper ticks in journal order, as Paper runs groups them by venue, pack and pair."""
    ticks = []
    for record in _read_journal_dicts(home):
        detail = record.get("detail")
        if record.get("kind") != "tick" or not isinstance(detail, dict):
            continue
        if (record.get("venue"), record.get("pack"), detail.get("pair")) != (armed.venue, armed.pack_id, armed.pair):
            continue
        if _tick_mode(detail) == "paper":
            ticks.append(record)
    return ticks


def _paper_rules_provider(home: Path, venue: str, *, clock: Callable[[], float]) -> Callable[[str], object]:
    """The paper venue's pair rules, read as the tick's provider reads them (``build_paper_rules_provider``).

    The persisted instrument snapshot wins; SUIUSD without a record has the
    venue's built-in rules; any other pair without a usable record raises
    ``InstrumentMetadataError``.
    """
    from krellbot.venues.paper import default_rules

    snapshot = InstrumentRulesSnapshot(home, clock=clock)

    def provider(pair: str):
        if venue in PUBLIC_MARKETS:
            from krellbot.data.expanded_spot import load
            from krellbot.data.instruments import METADATA_UNAVAILABLE

            try:
                return load(home, venue, pair)
            except ValueError as exc:
                raise InstrumentMetadataError(
                    METADATA_UNAVAILABLE, venue, pair, "Refresh public paper market terms."
                ) from exc
        try:
            return pairrules_from_instrument(snapshot.read_pair(venue, pair, offline=True))
        except InstrumentMetadataError as exc:
            if pair == "SUIUSD" and exc.code == METADATA_UNAVAILABLE:
                return default_rules(pair)
            raise

    return provider


class _CandlesNotRead(RuntimeError):
    """A stop raise reads no candles; a wallet that needs them first refuses the raise."""


def _no_candles(_venue: str, _pair: str) -> list:
    raise _CandlesNotRead("a stop raise reads no candles")


# The longest requested stop a receipt records as text.
_MAX_STOP_TEXT = 64


def _stop_text(value: Decimal) -> str | None:
    """A requested stop as exact text for a receipt, including a non-finite one; ``None`` past 64 characters.

    The plain text's length is worked out from the digits and exponent before
    any text is built, so a stop such as ``1E+999999`` never becomes a
    megabyte of zeros in the journal.
    """
    if not value.is_finite():
        text = str(value)
        return text if len(text) <= _MAX_STOP_TEXT else None
    _sign, digits, exponent = value.as_tuple()
    assert isinstance(exponent, int)
    length = len(digits) + exponent if exponent >= 0 else max(len(digits), 1 - exponent) + 1
    if length + 1 > _MAX_STOP_TEXT:
        return None
    text = format(value, "f")
    return text if len(text) <= _MAX_STOP_TEXT else None


# Cap for portfolio deployment cards — same order of magnitude as the
# paper "Last runs" panel so the wire stays bounded.
PORTFOLIO_HISTORY_MAX_DEPLOYMENTS = 20


def _all_fills(state: dict) -> list[dict]:
    """Return every finite fill in ``state`` with pair/side/qty/price/ts_ms."""
    raw = state.get("recent_fills")
    if not isinstance(raw, list):
        return []
    fills: list[dict] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        pair = item.get("pair")
        if not isinstance(pair, str) or not pair:
            continue
        side = item.get("side")
        if side not in ("buy", "sell"):
            continue
        qty = _chart_decimal(item.get("qty"))
        price = _chart_decimal(item.get("price"))
        ts_ms = item.get("ts_ms")
        if qty is None or price is None or not _finite_fill_time(ts_ms):
            continue
        fills.append(
            {
                "pair": pair,
                "side": side,
                "qty": Decimal(qty),
                "price": Decimal(price),
                "ts_ms": int(ts_ms),
                "fee": _recorded_fee(item),
            }
        )
    fills.sort(key=lambda row: row["ts_ms"])
    return fills


def _account_equity_points(
    *,
    venue: str,
    starting_cash: Decimal,
    fills: list[dict],
    price_decimals_by_pair: dict[str, int | None],
) -> tuple[list[tuple[int, Decimal]], Decimal]:
    """Replay one wallet account's fills into equity points (cash + marks), and its final cash.

    An account is a venue's paper wallet in one quote currency, with the pairs
    priced in it. Tracks per-pair qty and last mark so multi-pair wallets mark
    correctly after each fill. Each fee is the one the venue recorded with the
    fill; an older fill is charged the venue's taker bps, rounded down to its
    pair's price step, as the P&L chart charges it.
    """
    fee_bps = Decimal(_PAPER_TAKER_BPS.get(venue, 40))
    cash = starting_cash
    qty_by_pair: dict[str, Decimal] = {}
    mark_by_pair: dict[str, Decimal] = {}
    points: list[tuple[int, Decimal]] = []

    for fill in fills:
        pair = fill["pair"]
        notional = fill["qty"] * fill["price"]
        fee = (
            fill["fee"]
            if fill.get("fee") is not None
            else _paper_fee(notional, fee_bps, price_decimals_by_pair.get(pair))
        )
        held = qty_by_pair.get(pair, Decimal(0))
        if fill["side"] == "buy":
            cash = cash - notional - (0 if venue == "hollaex" else fee)
            held += fill["qty"] - (fee if venue == "hollaex" else 0)
        else:
            cash = cash + notional - fee
            held -= fill["qty"]
        qty_by_pair[pair] = held
        mark_by_pair[pair] = fill["price"]
        marked = sum(
            (qty_by_pair.get(p, Decimal(0)) * mark_by_pair.get(p, Decimal(0)) for p in qty_by_pair),
            Decimal(0),
        )
        points.append((fill["ts_ms"], cash + marked))
    return points, cash


@dataclass
class _EquityAccount:
    """One paper wallet's cash in one quote currency, as Portfolio's equity counts it.

    The deposit is read back from the wallet (``_seeded_cash``): a venue's
    wallet is seeded once, by its first run's first tick, and a later run
    there adds no money. ``armed_cash`` is what that first tick would seed
    while no wallet exists yet: the starting cash of the first run armed on
    the venue, in config order, when it is paper and priced in this quote;
    else ``None``. ``start_ms`` is when the account began to count: its
    earliest arm time or first paper tick, or ``None`` when neither is known.
    """

    venue: str
    quote: str
    armed_cash: Decimal | None = None
    start_ms: int | None = None

    def counts_from(self, ts_ms: int) -> None:
        self.start_ms = ts_ms if self.start_ms is None else min(self.start_ms, ts_ms)


def _equity_accounts(config: kb_config.Config, records: list[dict]) -> dict[tuple[str, str], _EquityAccount]:
    """Every paper wallet account a paper run counts in, keyed ``(venue, quote)``.

    An armed paper run brings its arm time, and the first run armed on a
    venue the cash its first tick seeds the wallet with. A run the journal
    records counts from its first tick when its last tick is paper, as
    ``_left_in_place_by_run`` reads a stopped run, so a stopped run's wallet
    still counts and a live run's is never read. Runs on one venue and quote
    share one wallet, and so one account and one deposit.
    """
    accounts: dict[tuple[str, str], _EquityAccount] = {}

    def account(venue: str, pair: str) -> _EquityAccount | None:
        quote = base_quote(pair)[1]
        if not quote or not _PAPER_WALLET_VENUE.fullmatch(venue):
            return None
        return accounts.setdefault((venue, quote), _EquityAccount(venue, quote))

    seeders: set[str] = set()
    for armed in config.armed:
        # The tick seeds a new wallet from the first record armed on its venue (``cli._tick_one_venue``).
        first_on_venue = armed.venue not in seeders
        seeders.add(armed.venue)
        if armed.mode != "paper" or (found := account(armed.venue, armed.pair)) is None:
            continue
        if first_on_venue and armed.starting_cash is not None:
            found.armed_cash = Decimal(str(armed.starting_cash))
        if armed.armed_at_ts:
            found.counts_from(int(armed.armed_at_ts) * 1000)

    runs: dict[tuple[str, str, str], list[dict]] = {}
    for record in records:
        if record.get("kind") != "tick":
            continue
        venue, pack_id, detail = record.get("venue"), record.get("pack"), record.get("detail")
        if not isinstance(venue, str) or not isinstance(pack_id, str) or not pack_id or not isinstance(detail, dict):
            continue
        pair = detail.get("pair")
        if isinstance(pair, str) and pair:
            runs.setdefault((venue, pack_id, pair), []).append(record)
    for (venue, _pack_id, pair), ticks in runs.items():
        if _tick_mode(ticks[-1]["detail"]) != "paper" or (found := account(venue, pair)) is None:
            continue
        stamps = [int(t["ts"]) * 1000 for t in ticks if _tick_mode(t["detail"]) == "paper" and _is_stamp(t.get("ts"))]
        if stamps:
            found.counts_from(min(stamps))
    return accounts


def _is_stamp(value: object) -> bool:
    """A journal ``ts`` that names a moment: a positive, finite number of seconds."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return value > 0 and value != float("inf")


def _seeded_cash(state: dict, quote: str, net_flow: Decimal) -> Decimal | None:
    """The cash a wallet account started with: its ``quote`` balance now, less every fill's cash flow.

    A venue's wallet is seeded once, so this is its deposit whichever runs are
    armed there now, and stopping or arming a run never changes it. Each
    fill's flow uses the fee the venue recorded, so it is the deposit to the
    cent. ``None`` when the wallet holds none of ``quote`` or the result is
    not positive: nothing is guessed.
    """
    balances = state.get("balances")
    balance = _wallet_decimal(balances.get(quote)) if isinstance(balances, dict) else None
    if balance is None:
        return None
    seeded = balance - net_flow
    return seeded if seeded > 0 else None


def _merge_account_equity(
    accounts: list[tuple[int | None, Decimal, list[tuple[int, Decimal]]]],
) -> tuple[list[dict], list[int]]:
    """One currency's total equity over time, from its accounts' ``(start_ms, starting_cash, points)``.

    Each account counts from its start (or its first fill, if that is
    earlier): its starting cash until its first fill, then its last known
    equity, which stays flat after its run stops. The series opens with the
    total of the accounts already counting when the first fill came, as one
    point at that fill's time just before the fill's own point; it then has
    a point at each fill and at each later start. Empty when no account has
    a fill: never a flat fabricated line.

    Also returns the times of those later starts: where the total steps up
    by a new account's starting cash, which is not a gain.
    """
    firsts = [points[0][0] for _start, _cash, points in accounts if points]
    if not firsts:
        return [], []
    first_fill = min(firsts)
    events: list[tuple[int, int, int, Decimal]] = []  # (ts_ms, 0 start / 1 fill, account, value)
    for index, (start_ms, cash, points) in enumerate(accounts):
        if points:
            start_ms = points[0][0] if start_ms is None else min(start_ms, points[0][0])
        # An account with no known start and no fill counts from the first fill.
        events.append((first_fill if start_ms is None else start_ms, 0, index, cash))
        events.extend((ts_ms, 1, index, value) for ts_ms, value in points)
    # Starts before fills at the same moment; fills keep their replay order.
    events.sort(key=lambda event: (event[0], event[1]))

    last: dict[int, Decimal] = {}
    merged: list[dict] = []

    def emit(ts_ms: int) -> None:
        text = _chart_decimal(sum(last.values(), Decimal(0)))
        if text is not None:
            merged.append({"ts_ms": ts_ms, "value": text})

    # Nothing fills before the first fill, so the starts before it lead the sorted events. Their total
    # opens the series, stamped with the first fill's time: a stopped run's arm time is not kept, but
    # the fills are, so the opening point stays when a run stops.
    opening = [event for event in events if event[0] < first_fill]
    for _ts, _kind, index, cash in opening:
        last[index] = cash
    if opening:
        emit(first_fill)
    later = events[len(opening) :]
    new_runs: set[int] = set()
    for position, (ts_ms, kind, index, value) in enumerate(later):
        last[index] = value
        if kind == 0:
            new_runs.add(ts_ms)
        # A start at the moment of a fill is in that fill's point; a start alone gets its own point.
        alone = position + 1 == len(later) or later[position + 1][0] != ts_ms
        if kind == 1 or alone:
            emit(ts_ms)
    return _downsample_points(merged), sorted(new_runs)


def _equity_by_quote(
    home: Path, accounts: dict[tuple[str, str], _EquityAccount], venue_states: dict[str, dict]
) -> tuple[dict[str, list[dict]], dict[str, list[int]]]:
    """Each quote currency's total equity series and new-run steps, from its wallet accounts.

    An account's deposit is read back from its wallet (``_seeded_cash``), or
    is its ``armed_cash`` while the wallet does not exist yet. An account
    whose deposit cannot be known, such as one in a quote its wallet holds
    none of, is left out, never guessed. Reads only the paper wallets in
    ``venue_states`` (read when missing) and whether each wallet file exists.
    See ``_merge_account_equity`` for the series.
    """
    by_quote: dict[str, list[tuple[int | None, Decimal, list[tuple[int, Decimal]]]]] = {}
    for (venue, quote), found in sorted(accounts.items()):
        if venue not in venue_states:
            venue_states[venue] = read_paper_state(home, venue)
        state = venue_states[venue]
        fills = [fill for fill in _all_fills(state) if base_quote(fill["pair"])[1] == quote]
        fills_by_pair: dict[str, list[dict]] = {}
        for fill in fills:
            fills_by_pair.setdefault(fill["pair"], []).append(fill)
        price_decimals = {
            pair: _paper_fee_price_decimals(home, venue, pair, pair_fills) for pair, pair_fills in fills_by_pair.items()
        }
        if not _paper_wallet_missing(home, venue):
            _points, net_flow = _account_equity_points(
                venue=venue, starting_cash=Decimal(0), fills=fills, price_decimals_by_pair=price_decimals
            )
            starting = _seeded_cash(state, quote, net_flow)
        else:
            starting = found.armed_cash
        if starting is None:
            continue
        points, _cash = _account_equity_points(
            venue=venue, starting_cash=starting, fills=fills, price_decimals_by_pair=price_decimals
        )
        by_quote.setdefault(quote, []).append((found.start_ms, starting, points))
    series: dict[str, list[dict]] = {}
    new_runs: dict[str, list[int]] = {}
    for quote, accounts_in_quote in sorted(by_quote.items()):
        series[quote], steps = _merge_account_equity(accounts_in_quote)
        if steps:
            new_runs[quote] = steps
    return series, new_runs


def project_portfolio_history(home: Path) -> dict:
    """Closed-shape cross-deployment portfolio history from journal + fills.

    * ``deployments`` — one row per ``(venue, pack, pair)`` the journal
      records (plus currently armed markets with no ticks yet), newest
      ``last_ts_ms`` first, capped at ``PORTFOLIO_HISTORY_MAX_DEPLOYMENTS``.
      Pair-scoped ``pnl`` / ``last_pnl`` appear only when ``starting_cash``
      is known from the armed config for that market.
    * ``equity_by_quote`` — total paper equity over time, one series per
      quote currency (``{"USD": [...], "USDT": [...]}``), never added
      across currencies. Each paper wallet (one per venue, shared by its
      runs) is replayed from its fills, as cash plus each held coin marked
      at its pair's last fill, from the one deposit it was seeded with, read
      back from the wallet. It counts from its runs' arm time, so before its
      first fill it is worth that deposit, never 0. A stopped run's wallet
      keeps counting at its last known equity. Its arm time is not kept, so
      it counts from its first paper tick: its past points stay when that
      tick came before any other same-currency wallet's first fill, and
      otherwise lose its deposit before that tick, never gain one
      (``_merge_account_equity``). A currency's series is empty until a fill
      exists, never a fabricated flat line. Omitted when no paper wallet
      account is known.
    * ``equity`` — the one currency's series while exactly one exists
      (``[]`` when none does). Omitted with several, since a sum of USD and
      USDT means nothing.
    * ``equity_new_runs_by_quote`` — for a currency whose total stepped up
      after it began because a new wallet's deposit joined it, the times of
      those steps: a new run's starting cash, not a gain. Omitted when none.

    Each deployment row's ``left_in_place`` is what a stopped paper run
    still holds (``project_left_in_place``), or ``None``.

    Read-only. Does not invent Learn/marketing sample bots or touch
    telemetry consent.
    """
    home = Path(home)
    try:
        config = kb_config.load_config(home)
    except (OSError, ValueError):
        config = kb_config.Config()

    armed_by_market: dict[tuple[str, str], kb_config.ArmedPack] = {}
    for armed in config.armed:
        armed_by_market[(armed.venue, armed.pair)] = armed

    records = _read_journal_dicts(home)
    deployments: dict[tuple[str, str, str], dict] = {}
    for record in records:
        if record.get("kind") != "tick":
            continue
        venue = record.get("venue")
        pack_id = record.get("pack")
        if not isinstance(venue, str) or not isinstance(pack_id, str) or not pack_id:
            continue
        detail = record.get("detail")
        pair = detail.get("pair") if isinstance(detail, dict) else None
        if not isinstance(pair, str) or not pair:
            continue
        ts = record.get("ts")
        ts_ms = int(ts) * 1000 if isinstance(ts, (int, float)) else 0
        key = (venue, pack_id, pair)
        row = deployments.setdefault(
            key,
            {
                "venue": venue,
                "pair": pair,
                "pack_id": pack_id,
                "mode": "paper",
                "status": "closed",
                "starting_cash": None,
                "fills_total": 0,
                "first_ts_ms": ts_ms,
                "last_ts_ms": ts_ms,
                "last_pnl": None,
                "pnl": [],
            },
        )
        row["first_ts_ms"] = min(row["first_ts_ms"], ts_ms)
        row["last_ts_ms"] = max(row["last_ts_ms"], ts_ms)

    for armed in config.armed:
        key = (armed.venue, armed.pack_id, armed.pair)
        row = deployments.setdefault(
            key,
            {
                "venue": armed.venue,
                "pair": armed.pair,
                "pack_id": armed.pack_id,
                "mode": armed.mode,
                "status": "active",
                "starting_cash": None,
                "fills_total": 0,
                "first_ts_ms": int(armed.armed_at_ts) * 1000 if armed.armed_at_ts else 0,
                "last_ts_ms": int(armed.armed_at_ts) * 1000 if armed.armed_at_ts else 0,
                "last_pnl": None,
                "pnl": [],
            },
        )
        row["status"] = "active"
        row["mode"] = armed.mode
        if armed.starting_cash is not None:
            row["starting_cash"] = _chart_decimal(armed.starting_cash)

    venue_states: dict[str, dict] = {}

    for row in deployments.values():
        armed = armed_by_market.get((row["venue"], row["pair"]))
        if armed is not None and armed.starting_cash is not None:
            row["starting_cash"] = _chart_decimal(Decimal(str(armed.starting_cash)))

        if row["venue"] not in venue_states:
            venue_states[row["venue"]] = read_paper_state(home, row["venue"])
        state = venue_states[row["venue"]]
        pair_fills = _fills_for_pair(state, row["pair"])
        row["fills_total"] = len(pair_fills)
        if pair_fills:
            first_fill_ts = pair_fills[0]["ts_ms"]
            last_fill_ts = pair_fills[-1]["ts_ms"]
            if row["first_ts_ms"] == 0:
                row["first_ts_ms"] = first_fill_ts
            else:
                row["first_ts_ms"] = min(row["first_ts_ms"], first_fill_ts)
            row["last_ts_ms"] = max(row["last_ts_ms"], last_fill_ts)

        if row["starting_cash"] is None:
            continue
        pnl, _marks = _pnl_and_mark_series(
            venue=row["venue"],
            starting_cash=Decimal(row["starting_cash"]),
            fills=pair_fills,
            price_decimals=_paper_fee_price_decimals(home, row["venue"], row["pair"], pair_fills),
        )
        row["pnl"] = pnl
        if pnl:
            row["last_pnl"] = pnl[-1]["value"]

    equity_by_quote, new_runs_by_quote = _equity_by_quote(home, _equity_accounts(config, records), venue_states)

    left_in_place = _left_in_place_by_run(home, config, records)
    for key, row in deployments.items():
        row["left_in_place"] = left_in_place.get(key)

    body_deployments = sorted(
        deployments.values(),
        key=lambda row: row["last_ts_ms"],
        reverse=True,
    )[:PORTFOLIO_HISTORY_MAX_DEPLOYMENTS]

    body: dict = {"schema_version": SCHEMA_VERSION}
    if len(equity_by_quote) <= 1:
        body["equity"] = next(iter(equity_by_quote.values()), [])
    if equity_by_quote:
        body["equity_by_quote"] = equity_by_quote
    if new_runs_by_quote:
        body["equity_new_runs_by_quote"] = new_runs_by_quote
    body["deployments"] = body_deployments
    return body


# ---- account-wide exposure by asset (M30.9, read-only) -------------------------
#
# What the armed paper runs hold, per venue and coin, valued at the last paper
# fill price and set against that venue's paper wallet value. Nothing here is
# worked out a second time:
#
# * A run's quantity and its mark come from the M30.1 ledger
#   (``project_paper_pnl_ledger``): its ``owned_qty`` (the fills its journal
#   links to it, checked there against ``project_ownership``) and its ``mark``
#   (the newest paper fill on its pair). So the ledger and this view never
#   disagree, and every check the ledger flags on a run flags its coin here.
# * The wallet value is Portfolio history's replayed equity
#   (``_equity_by_quote`` over the venue's one ``(venue, quote)`` account from
#   ``_equity_accounts``): the deposit read back from the wallet, replayed
#   through every fill in that quote, as cash plus each coin at its pair's
#   last fill. Its last point is the value here.
# * The wallet is read once per venue, and that one snapshot feeds both the
#   ledger and the replay, so a tick can't land between the rows and the
#   value they are set against.
#
# Rows are per venue, coin and quote: a coin priced in USD and in USDT gives
# two rows, and amounts in different quotes are never added. Only armed paper
# runs count; coins from fills no run's journal links (external inventory)
# and coins a stopped run left in place are in the wallet value, never in a
# row. No caps and no correlation: it only shows what is held.

ASSET_EXPOSURE_LABEL = "paper, last fill mark"
# A share is the ratio of a row's value to its wallet's value, rounded half to even to this step.
ASSET_EXPOSURE_SHARE_STEP = Decimal("1E-18")
# Ledger notes that leave every coin on the venue in doubt.
_EXPOSURE_VENUE_NOTES = ("fills_skipped", "fill_linked_to_two_runs", "order_records_unreadable", "wallet_unreadable")
# Reasons the runs may hold more than their quantity says: an ambiguous journal credits a run nothing, and a fill
# linked to two runs counts for neither. A value from that quantity could understate, so it is not known.
_EXPOSURE_HOLDING_UNKNOWN = ("journal_ambiguous", "fill_linked_to_two_runs")


def _exposure_run_reasons(run: dict, *, wallet_exists: bool) -> set[str]:
    """Why one armed run's quantity in the ledger may not be exact; empty when every check matches."""
    reasons = set(run["figures"]["reasons"])  # a sale no run links may be its own
    quantity, holding = run["quantity_check"], run["wallet_check"]
    if quantity["status"] == "ambiguous":
        reasons.add("journal_ambiguous")
    if not wallet_exists:
        # Nothing has filled; only a journal that records a holding makes that doubtful.
        if quantity["journal_qty"] not in (None, "0"):
            reasons.add("no_wallet")
        return reasons
    if quantity["status"] == "mismatch":
        reasons.add("journal_differs")
    elif quantity["status"] == "unchecked":
        reasons.add("quantity_unchecked")
    if holding["status"] == "mismatch":
        reasons.add("owned_exceeds_wallet")  # never clamped: the fills' figure stays, flagged
    elif holding["status"] == "unchecked":
        reasons.add("wallet_unchecked")
    return reasons


def _exposure_coin_reasons(row: dict | None) -> set[str]:
    """What the ledger's wallet row for a coin says about the runs' quantity of it."""
    if row is None:
        return set()
    if row["reason"] == "owned_exceeds_wallet":
        return {"owned_exceeds_wallet"}
    if row["status"] == "unchecked" and row["reason"] in ("order_records_unreadable", "balance_unreadable"):
        return {row["reason"]}  # one coin's balance unreadable is not the whole wallet unreadable
    return set()


def _exposure_wallet_value(
    home: Path, account: _EquityAccount | None, *, venue: str, quote: str, state: dict
) -> tuple[Decimal | None, int | None, str | None]:
    """A venue's paper wallet value in ``quote`` as Portfolio history replays it, its time, and why it is unknown.

    ``_equity_by_quote`` over this one account: the last point of its series,
    which is the cash plus each coin priced in ``quote`` at its pair's last
    fill, after the newest fill. Unknown (``None``) with ``no_account`` when no
    paper run counts in that quote there, ``deposit_unknown`` when the deposit
    can't be read back from the wallet (it holds none of ``quote``), and
    ``no_fills`` before any fill in ``quote``: never the deposit alone shown as
    a replay, never 0. ``state`` is the wallet snapshot the ledger read, so
    the replay never reads the wallet a second time.
    """
    if account is None:
        return None, None, "no_account"
    series, _steps = _equity_by_quote(home, {(venue, quote): account}, {venue: state})
    points = series.get(quote)
    if points is None:
        return None, None, "deposit_unknown"
    if not points:
        return None, None, "no_fills"
    last = points[-1]
    return Decimal(last["value"]), int(last["ts_ms"]), None


def asset_exposure_share(value: Decimal | None, wallet_value: Decimal | None) -> tuple[Decimal | None, str | None]:
    """``value / wallet_value`` as a Decimal ratio, rounded half to even to ``ASSET_EXPOSURE_SHARE_STEP``.

    Unknown (``None``) with a reason whenever either side is: ``value_unknown``,
    ``wallet_value_unknown``, or ``wallet_value_not_positive`` for a wallet
    worth 0 or less. Never a guessed or zero share. The rounding is set here,
    never taken from the caller's context.
    """
    from decimal import ROUND_HALF_EVEN, localcontext

    if value is None:
        return None, "value_unknown"
    if wallet_value is None:
        return None, "wallet_value_unknown"
    if wallet_value <= 0:
        return None, "wallet_value_not_positive"
    with localcontext() as ctx:
        ctx.prec = _PNL_PRECISION
        ctx.rounding = ROUND_HALF_EVEN
        try:
            return (value / wallet_value).quantize(ASSET_EXPOSURE_SHARE_STEP, rounding=ROUND_HALF_EVEN), None
        except InvalidOperation:
            return None, "share_out_of_range"


def _exposure_value_reason(
    reasons: set[str], runs: list[dict], coin_row: dict | None, missing_mark: bool
) -> str | None:
    """Why a row's value can't be known from its quantity and mark, or ``None`` when it can.

    * ``wallet_unreadable``: the wallet, and so every fill, can't be read.
    * ``balance_unreadable``: the wallet's balance of this coin can't be read,
      so no run's holding of it can be checked.
    * ``holding_unknown``: a run's holding isn't certain, so the quantity could
      understate it: an ambiguous journal, a fill linked to two runs, or a
      journal that records more than the run's linked fills while the wallet
      holds coins no run's fills explain (they may be that run's).
    * ``owned_exceeds_wallet``: the runs' fills claim more of the coin than the
      wallet holds (flagged, or left unchecked because the order records can't
      be read); the quantity stays unclamped, but no value is put on coins the
      wallet doesn't hold.
    * ``no_fill``: a pair has no fill, so no price.
    """
    if "wallet_unreadable" in reasons:
        return "wallet_unreadable"
    if "balance_unreadable" in reasons:
        return "balance_unreadable"
    if reasons & set(_EXPOSURE_HOLDING_UNKNOWN):
        return "holding_unknown"
    if coin_row is not None and coin_row["actual"] is not None and coin_row.get("owned_by_runs") is not None:
        unexplained = Decimal(coin_row["actual"]) > Decimal(coin_row["owned_by_runs"])
        for run in runs:
            journal = run["quantity_check"]["journal_qty"]
            if unexplained and journal is not None and Decimal(journal) > Decimal(run["owned_qty"]):
                return "holding_unknown"
    exceeds = "owned_exceeds_wallet" in reasons
    # The coin row totals every run's fills of the coin, so it also catches one run's shortfall that the ledger
    # left unchecked (order records unreadable) and a shortfall only the runs together make.
    if coin_row is not None and coin_row["actual"] is not None and coin_row.get("owned_by_runs") is not None:
        exceeds = exceeds or Decimal(coin_row["owned_by_runs"]) > Decimal(coin_row["actual"])
    if exceeds:
        return "owned_exceeds_wallet"
    return "no_fill" if missing_mark else None


def _exposure_rows(
    home: Path, ledger: dict, accounts: dict[tuple[str, str], _EquityAccount], *, venue: str, state: dict
) -> tuple[list[dict], list[dict]]:
    """One venue's asset rows (per wallet coin and quote) and its wallet values, from its M30.1 ledger.

    ``state`` is the wallet snapshot the ledger was given, which the wallet value replays.
    """
    from decimal import localcontext

    wallet = ledger["wallet"]
    coin_rows = {row["asset"]: row for row in wallet["rows"]}
    venue_reasons = set(ledger["notes"]) & set(_EXPOSURE_VENUE_NOTES)
    # The wallet's coins differ from what its fills say, so the replayed value (from the fills) may not be the
    # wallet's; cash can't do that, since the replay reads the deposit back from the actual cash.
    differs = any(row["kind"] != "cash" and row["difference"] not in (None, "0") for row in wallet["rows"])
    value_reasons = (venue_reasons & {"fills_skipped"}) | ({"wallet_differs_from_fills"} if differs else set())

    groups: dict[tuple[str, str], list[dict]] = {}
    for run in ledger["runs"]:
        if run["armed"]:
            groups.setdefault(base_quote(run["pair"]), []).append(run)

    wallets: dict[str, dict] = {}
    rows: list[dict] = []
    for (coin, quote), runs in groups.items():
        if quote not in wallets:
            if "wallet_unreadable" in venue_reasons:
                value, as_of, why = None, None, "wallet_unreadable"
            else:
                value, as_of, why = _exposure_wallet_value(
                    home, accounts.get((venue, quote)), venue=venue, quote=quote, state=state
                )
            wallets[quote] = {
                "venue": venue,
                "quote": quote,
                "equity": _pnl_text(value),
                "equity_ts_ms": as_of,
                "equity_reason": why,
                "reasons": sorted(value_reasons),
            }
        pairs = list(dict.fromkeys(run["pair"] for run in runs))
        marks = {run["pair"]: run["mark"] for run in runs if run["mark"] is not None}
        reasons = set(venue_reasons) | _exposure_coin_reasons(coin_rows.get(coin)) | value_reasons
        run_rows: list[dict] = []
        for run in runs:
            own = _exposure_run_reasons(run, wallet_exists=wallet["exists"])
            reasons |= own
            run_rows.append(
                {
                    "pack_id": run["pack_id"],
                    "pair": run["pair"],
                    "owned_qty": run["owned_qty"],
                    "journal_qty": run["quantity_check"]["journal_qty"],
                    "wallet_qty": run["wallet_check"]["wallet_qty"],
                    "shortfall": run["wallet_check"]["shortfall"],
                    "reasons": sorted(own),
                }
            )
        coin_row = coin_rows.get(coin)
        # No price, an uncertain holding, or coins the wallet doesn't hold: the value is not known, never 0.
        value_reason = _exposure_value_reason(reasons, runs, coin_row, any(pair not in marks for pair in pairs))
        with localcontext() as ctx:
            ctx.prec = _PNL_PRECISION
            owned = sum((Decimal(run["owned_qty"]) for run in runs), Decimal(0))
            value = (
                None
                if value_reason is not None
                else sum((Decimal(run["owned_qty"]) * Decimal(marks[run["pair"]]["price"]) for run in runs), Decimal(0))
            )
        wallet_value = Decimal(wallets[quote]["equity"]) if wallets[quote]["equity"] is not None else None
        share, share_reason = asset_exposure_share(value, wallet_value)
        if share_reason == "wallet_value_unknown":
            share_reason = wallets[quote]["equity_reason"]  # why the wallet's value isn't known
        rows.append(
            {
                "venue": venue,
                "asset": runs[0]["base"],
                "wallet_asset": coin,
                "quote": quote,
                "pairs": pairs,
                "owned_qty": _pnl_text(owned),
                "marks": [
                    {
                        "pair": pair,
                        "source": marks[pair]["source"],
                        "price": marks[pair]["price"],
                        "ts_ms": marks[pair]["ts_ms"],
                        "side": marks[pair]["side"],
                    }
                    for pair in pairs
                    if pair in marks
                ],
                "value": _pnl_text(value),
                "value_reason": value_reason,
                "share": _pnl_text(share),
                "share_reason": share_reason,
                "figures": "not_exact" if reasons else "exact",
                "reasons": sorted(reasons),
                # What the wallet holds of the coin, and what every run's fills hold of it (stopped runs and other
                # quotes included); the rest of the wallet's coin is never counted here.
                "wallet_qty": coin_row["actual"] if coin_row is not None else None,
                "held_by_all_runs": coin_row.get("owned_by_runs") if coin_row is not None else None,
                "runs": run_rows,
            }
        )
    return rows, list(wallets.values())


def project_asset_exposure(home: Path, *, venue: str | None = None) -> dict | None:
    """Account-wide paper exposure by asset: per venue and coin, what armed runs hold, at the last paper fill.

    Read-only, over the same files the M30.1 ledger and Portfolio history read
    (the journal, ``<home>/run/paper-<venue>.json``, the Outbox's exit intents
    and the instrument snapshot). Never constructs a venue, writes, or reaches
    the network; a live run is never read.

    ``assets`` has one row per venue, wallet coin and quote that an armed
    paper run trades, in declared (config) order:

    * ``owned_qty``: the sum of each armed run's ``owned_qty`` in the M30.1
      ledger. Never clamped to the wallet; a run whose fills hold more than
      the wallet does is flagged ``owned_exceeds_wallet``.
    * ``marks``: each pair's ledger mark, the newest paper fill on it
      (``mark_source``: ``last_paper_fill``), with its time.
    * ``value``: ``owned_qty`` at the mark, in ``quote``; ``None`` with a
      ``value_reason`` (``_exposure_value_reason``) while a pair has no fill,
      a run's holding isn't certain, the runs' fills claim more than the
      wallet holds, or the wallet can't be read.
    * ``share``: ``value`` over the venue's wallet value in the same quote,
      a Decimal ratio rounded half to even to ``1E-18``
      (``asset_exposure_share``); ``None`` with ``share_reason`` when either
      side is unknown or the wallet value is not positive.
    * ``figures``: ``exact``, or ``not_exact`` with ``reasons`` when any run's
      ledger check is ambiguous, partial, mismatched or unchecked, or the
      wallet's coins differ from its fills.

    ``wallets`` has, per venue and quote, the wallet value Portfolio history
    replays (``_exposure_wallet_value``) and its time, or why it is unknown,
    and ``reasons`` it may be off. Each venue's wallet is read once, and that
    snapshot feeds both its ledger and its replay. With ``venue``, only that
    venue; ``None`` when it has no armed paper run.
    """
    home = Path(home)
    try:
        config = kb_config.load_config(home)
    except (OSError, ValueError):
        config = kb_config.Config()
    venues: list[str] = []
    for armed in config.armed:
        # Only a known venue names a paper wallet file under <home>/run.
        if armed.mode == "paper" and _names_a_market(armed.venue) and armed.venue not in venues:
            venues.append(armed.venue)
    if venue is not None:
        if venue not in venues:
            return None
        venues = [venue]
    accounts = _equity_accounts(config, _read_journal_dicts(home)) if venues else {}
    assets: list[dict] = []
    wallets: list[dict] = []
    for name in venues:
        # One read of the wallet for both the rows and the value they are set against.
        state = _read_paper_wallet(home, name)
        ledger = project_paper_pnl_ledger(home, venue=name, state=state)
        if ledger is None:
            continue
        rows, values = _exposure_rows(home, ledger, accounts, venue=name, state=state)
        assets.extend(rows)
        wallets.extend(values)
    return {
        "schema_version": SCHEMA_VERSION,
        "mode": "paper",
        "presentation": "simulated",
        "label": ASSET_EXPOSURE_LABEL,
        "mark_source": PNL_LEDGER_MARK_SOURCE,
        "share_step": format(ASSET_EXPOSURE_SHARE_STEP, "f"),
        "venue": venue,
        "wallets": wallets,
        "assets": assets,
    }


# Cap keeps the wire bounded while preserving oldest→newest order for
# outsider reproduction (drop the newest surplus, never reverse).
FORWARD_PAPER_LEDGER_MAX_EVENTS = 5000
_FORWARD_PAPER_LEDGER_KIND_ORDER = {"arm": 0, "tick": 1, "fill": 2, "refusal": 3}
FORWARD_PAPER_LEDGER_DISCLAIMER = "Paper evidence — not live P&L"


def _forward_ledger_refusal_code(detail: dict) -> str | None:
    """Return the refusal code a tick detail carries, else ``None``.

    Matches the paper-history refusal keys: ``code``, ``intent_refused``,
    ``metadata_refusal``. A plain decision ``reason`` is not a refusal.
    """

    for key in ("code", "intent_refused", "metadata_refusal"):
        value = detail.get(key)
        if isinstance(value, str) and value:
            return value
    return None


def _forward_ledger_safe_detail(detail: object) -> dict:
    """Drop export secret fields from a tick detail for the ledger wire."""

    from krellbot import journal as kb_journal

    if not isinstance(detail, dict):
        return {}
    cleaned = kb_journal.drop_export_secret_fields(detail)
    return cleaned if isinstance(cleaned, dict) else {}


def project_forward_paper_ledger(home: Path, *, max_events: int | None = FORWARD_PAPER_LEDGER_MAX_EVENTS) -> dict:
    """Forward (oldest→newest) paper evidence ledger for outsider reproduction.

    Projects journal-backed ticks and refusals, paper-state fills, and
    paper-mode arm records into a single chronological ``events`` list.
    An arm is listed while it is armed and after it is stopped or replaced by
    an applied revision: the stop's or the apply's journal receipt names the
    arm it ended. Never fabricates live P&L: fill
    qty/price and owned cash stay off the wire; the body is labeled ``mode:
    paper`` / ``presentation: local_evidence``. Read-only over
    ``<home>/journal`` + ``<home>/run/paper-*.json`` + paper armed config.

    ``max_events`` caps the list, dropping the newest surplus, so the wire
    stays bounded. ``None`` keeps every event, for an in-process reader
    that only counts them (the pack evidence record, M29.11).
    """

    from krellbot import journal as kb_journal

    home = Path(home)
    events: list[dict] = []
    records = kb_journal.read_records_lenient(home)

    try:
        config = kb_config.load_config(home)
    except (OSError, ValueError):
        config = kb_config.Config()

    def arm_row(*, ts: int, venue: str, pack_id: str, pair: str, pack_version: object) -> dict:
        detail: dict = {"mode": "paper"}
        if isinstance(pack_version, str) and pack_version:
            detail["pack_version"] = pack_version
        return {"ts": ts, "kind": "arm", "venue": venue, "pack": pack_id, "pair": pair, "detail": detail}

    arms: set[tuple[int, str, str, str]] = set()
    for armed in config.armed:
        if armed.mode != "paper":
            continue
        ts = int(armed.armed_at_ts) if armed.armed_at_ts else 0
        arms.add((ts, armed.venue, armed.pack_id, armed.pair))
        events.append(
            arm_row(ts=ts, venue=armed.venue, pack_id=armed.pack_id, pair=armed.pair, pack_version=armed.pack_version)
        )
    # A stopped run's arm, or an arm an applied revision replaced: the receipt names it. Each arm is listed once.
    for stop in _paper_stops(records, commands=(COMMAND_DISARM, COMMAND_APPLY_REVISION)):
        if stop["armed_at_ts"] is None:
            continue
        key = (stop["armed_at_ts"], stop["venue"], stop["pack_id"], stop["pair"])
        if key in arms:
            continue
        arms.add(key)
        events.append(
            arm_row(
                ts=stop["armed_at_ts"],
                venue=stop["venue"],
                pack_id=stop["pack_id"],
                pair=stop["pair"],
                pack_version=stop["pack_version"],
            )
        )

    for record in records:
        if record.get("kind") != "tick":
            continue
        venue = record.get("venue")
        pack_id = record.get("pack")
        if not isinstance(venue, str) or not isinstance(pack_id, str):
            continue
        raw_detail = record.get("detail")
        detail = raw_detail if isinstance(raw_detail, dict) else {}
        pair = detail.get("pair")
        pair_text = pair if isinstance(pair, str) and pair else None
        ts = record.get("ts")
        ts_value = int(ts) if isinstance(ts, (int, float)) else 0
        safe_detail = _forward_ledger_safe_detail(detail)
        events.append(
            {
                "ts": ts_value,
                "kind": "tick",
                "venue": venue,
                "pack": pack_id,
                "pair": pair_text,
                "detail": safe_detail,
            }
        )
        refusal = _forward_ledger_refusal_code(detail)
        if refusal is not None:
            events.append(
                {
                    "ts": ts_value,
                    "kind": "refusal",
                    "venue": venue,
                    "pack": pack_id,
                    "pair": pair_text,
                    "detail": {"code": refusal},
                }
            )

    run_dir = home / "run"
    if run_dir.is_dir():
        for path in sorted(run_dir.glob("paper-*.json")):
            name = path.name
            if not (name.startswith("paper-") and name.endswith(".json")):
                continue
            venue = name[len("paper-") : -len(".json")]
            if not venue:
                continue
            state = read_paper_state(home, venue)
            raw_fills = state.get("recent_fills")
            if not isinstance(raw_fills, list):
                continue
            for item in raw_fills:
                if not isinstance(item, dict):
                    continue
                pair = item.get("pair")
                if not isinstance(pair, str) or not pair:
                    continue
                side = item.get("side")
                if side not in ("buy", "sell"):
                    continue
                ts_ms = item.get("ts_ms")
                if not _finite_fill_time(ts_ms):
                    continue
                ts_ms_int = int(ts_ms)
                coid = item.get("coid", item.get("id", ""))
                events.append(
                    {
                        "ts": ts_ms_int // 1000,
                        "kind": "fill",
                        "venue": venue,
                        "pack": "",
                        "pair": pair,
                        "detail": {
                            "coid": str(coid) if coid is not None else "",
                            "side": side,
                            "ts_ms": ts_ms_int,
                        },
                    }
                )

    events.sort(
        key=lambda row: (
            int(row["ts"]),
            _FORWARD_PAPER_LEDGER_KIND_ORDER.get(str(row["kind"]), 99),
            str(row.get("venue") or ""),
            str(row.get("pack") or ""),
            str(row.get("pair") or ""),
        )
    )
    if max_events is not None and len(events) > max_events:
        events = events[:max_events]

    return {
        "schema_version": SCHEMA_VERSION,
        "mode": "paper",
        "order": "forward",
        "presentation": "local_evidence",
        "disclaimer": FORWARD_PAPER_LEDGER_DISCLAIMER,
        "events": events,
    }


# ---- one paper run's fills (read-only) -------------------------------------


def _fill_decimal(value: object) -> Decimal | None:
    """A finite Decimal from a paper wallet value, else ``None``."""
    if isinstance(value, (bool, float)) or not isinstance(value, (str, int, Decimal)):
        return None
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError, ArithmeticError):
        return None
    return number if number.is_finite() else None


def _exact(value: Decimal | None) -> str | None:
    """An exact Decimal string with no exponent, or ``None``."""
    return None if value is None else format(value, "f")


def project_paper_run_fills(home: Path, *, venue: str, pair: str, limit: int) -> dict:
    """One paper run's fills with side, quantity, price and fee.

    Read-only, from ``<home>/run/paper-<venue>.json`` and the instrument
    snapshot. A paper fill names its pair but not its pack, so a run's fills
    are its venue and pair's, as Paper runs lists them: the newest ``limit``,
    oldest first. Each row carries:

    * ``qty`` and ``price`` — the wallet's exact Decimal strings.
    * ``fee`` — what the wallet charged: the fee the venue recorded with the
      fill, or for a fill written before it did, the fee priced as the venue
      charges it (``_paper_fee``). ``None`` when the fill has none and the
      pair's instrument rules are unknown. In the quote asset, except as
      ``fee_asset`` names.
    * ``fee_asset`` — registry v2 markets only: the asset the fee was taken
      in, by the ledger's rule (``pnl_fill_fee_asset``), and only when it is
      the pair's base or quote (a HollaEx buy pays in the base). A fee the
      wallet recorded in any other asset has no unit here, so ``fee`` and
      ``fee_asset`` are both ``None``. Other venues' rows carry no
      ``fee_asset``: their fees are in the quote.
    * ``kind`` — ``"stop"`` for a resting stop that fired, else ``"market"``.
    * ``trigger`` — a stop fill's trigger, the ``stop_price`` the venue
      records with it, else (an older stop fill) ``None``. Never guessed
      from the fill price.

    Balances (owned cash) and other pairs' fills are never in the body. The
    caller validates ``venue`` and ``pair``; nothing here writes.
    """
    base, quote = base_quote(pair)
    # The simulator persists Kraken's historical pair-derived balance key (see project_owned_position).
    symbol = "BTC" if venue == "kraken" and pair == PAPER_WAVE_KRAKEN_BTC_USD else base
    body: dict = {
        "schema_version": SCHEMA_VERSION,
        "mode": "paper",
        "venue": venue,
        "pair": pair,
        "base": symbol,
        "quote": quote,
        "fills": [],
    }
    raw = _read_paper_wallet(home, venue).get("recent_fills")
    if not isinstance(raw, list):
        return body
    fills = [item for item in raw if isinstance(item, dict) and item.get("pair") == pair][-limit:]
    if not fills:
        return body

    stamps: list[int] = []
    for item in fills:
        try:
            stamps.append(int(item.get("ts_ms", 0) or 0))
        except (TypeError, ValueError, ArithmeticError):
            stamps.append(0)
    # The rules as of the newest fill, as Portfolio's P&L reads them (_paper_fee_price_decimals).
    price_decimals = _paper_fee_price_decimals(Path(home), venue, pair, [{"ts_ms": ts} for ts in stamps])
    fee_bps = _PAPER_TAKER_BPS.get(venue)
    rows: list[dict] = []
    for item, ts_ms in zip(fills, stamps, strict=True):
        qty = _fill_decimal(item.get("qty"))
        price = _fill_decimal(item.get("price"))
        stop = item.get("kind") == "stop"
        # The fee the venue recorded with the fill. An older fill has none: price it as the
        # venue charges it, and with no price step show none, never the unrounded fee.
        fee = _fill_decimal(item.get("fee"))
        if fee is None and qty is not None and price is not None and price_decimals is not None and fee_bps is not None:
            fee = _paper_fee(qty * price, Decimal(fee_bps), price_decimals)
        named: dict = {}
        if venue in PUBLIC_MARKETS:
            # The ledger's rule (recorded, else the quote), and only this pair's own assets.
            fee_asset: str | None = pnl_fill_fee_asset(item, quote=quote)
            if fee_asset not in (base, quote):
                fee, fee_asset = None, None
            named = {"fee_asset": fee_asset}
        rows.append(
            {
                "coid": str(item.get("coid", "")),
                "side": str(item.get("side", "")),
                "kind": "stop" if stop else "market",
                "qty": _exact(qty),
                "price": _exact(price),
                "fee": _exact(fee),
                **named,
                "trigger": _exact(_fill_decimal(item.get("stop_price"))) if stop else None,
                "ts_ms": ts_ms,
            }
        )
    body["fills"] = rows
    return body


# ---- paper P&L ledger per ownership identity (M30.1, read-only) ----------------
#
# Every paper fill in a venue's wallet is joined to the run that placed it, and
# each run's P&L is worked out at average cost. The ledger then checks itself
# against the wallet: the cash and coins the fills say the wallet should hold
# must equal what it holds, and any difference is reported, never hidden.
#
# Ownership identity is ``(pack, venue, pair, mode)`` (``run/reconcile.py``),
# paper only. A fill belongs to an identity when the journal links it:
#
# * a buy whose ``coid`` is one of the identity's ``entry_coid`` values;
# * a sell whose ``order_coid`` is one of the identity's journaled order coids
#   (its resting stop fired), or whose id is in its ``stop_fill_ids``;
# * a sell whose ``coid`` is one of the identity's exit intents in the Outbox
#   (committed before any send, as ``run/daily_loss.py`` reads them), or the
#   ``close_coid`` / ``resolved_coid`` one of its records names.
#
# Any other fill is "not linked to a run": external inventory, never counted as
# any run's own. What reconciles where:
#
# * Per run (identity): its quantity. What its own fills bought less what they
#   sold must equal what its journal records executed (``project_ownership``,
#   less any stop fill of its own the journal has not recorded yet). A
#   requested quantity that never filled is never credited.
# * Per wallet (venue): cash and coins, because runs on one venue share one
#   paper wallet, funded once by the first run armed there. For each asset:
#   starting cash + every fill's effect = the wallet's balance. For the quote
#   that is: starting cash + realized P&L − fees − cost of what runs still hold
#   + the cash flow of fills not linked to a run.

PNL_LEDGER_DISCLAIMER = "Paper ledger from simulated fills, not live P&L"
# Where unrealized P&L is marked: the newest paper fill on the pair, from the
# wallet itself. Never a network read, never a guessed price.
PNL_LEDGER_MARK_SOURCE = "last_paper_fill"
# A partial sale takes its share of the cost basis rounded to this step, so
# every ledger figure is a fixed-point Decimal and sums stay exact.
_PNL_COST_STEP = Decimal("1E-18")
# Precision for ledger arithmetic, fixed so no caller's context changes a figure.
_PNL_PRECISION = 60


@dataclass(frozen=True)
class _PnlFill:
    """One readable paper fill, in wallet order, with the fee it paid."""

    index: int
    fill_id: str
    coid: str
    order_coid: str
    pair: str
    base: str
    quote: str
    side: str
    stop: bool
    qty: Decimal
    price: Decimal
    ts_ms: int
    fee: Decimal | None
    fee_source: str
    fee_asset: str
    dust: Decimal = Decimal(0)
    base_fee: Decimal | None = None
    # A fill whose fee came out of the base: the quantity it bought, as stored, before the fee.
    gross_qty: Decimal | None = None


def pnl_fill_fee(
    item: dict, *, notional: Decimal, fee_bps: int | None, price_decimals: int | None
) -> tuple[Decimal | None, str]:
    """The fee one paper fill paid, and where the figure comes from.

    The one place the ledger decides a fill's fee:

    * ``recorded``: the ``fee`` the paper venue wrote with the fill, exactly
      what left the wallet's cash. Every fill written since M39.29 has one.
    * ``derived``: an older fill without it. The fee is worked out as
      ``PaperVenue`` charges it: the venue's taker bps on the fill's
      notional, rounded down to the pair's price step (``_paper_fee``). With
      no price step known it stays the exact, unrounded fee.
    * ``unknown``: no taker rate is known for the venue, so no fee (``None``).
    """
    recorded = _fill_decimal(item.get("fee"))
    if recorded is not None and recorded >= 0:
        return recorded, "recorded"
    if fee_bps is None:
        return None, "unknown"
    return _paper_fee(notional, Decimal(fee_bps), price_decimals), "derived"


# ---- the asset a paper fill's fee left (M30.2, read-only) -----------------------


def pnl_fill_fee_asset(item: dict, *, quote: str) -> str:
    """The asset one paper fill's fee was taken from.

    The ``fee_asset`` the paper venue wrote with the fill when it has one
    (every fill written since M30.2). An older fill has none: its fee came
    out of the pair's quote, as every paper fee does, so that is ``quote``.
    The ledger's figures are in the quote, so a fee recorded in any other
    asset is not counted: the fill's fee reads unknown (``_pnl_fills``).
    """
    recorded = item.get("fee_asset")
    return recorded if isinstance(recorded, str) and recorded else quote


def _pnl_text(value: Decimal | None) -> str | None:
    """A ledger figure as exact plain Decimal text, or ``None``."""
    return None if value is None else _chart_decimal(value)


def _pnl_fill_fields(item: object) -> tuple[str, str, Decimal, Decimal, int] | None:
    """``(pair, side, qty, price, ts_ms)`` of a readable fill record, else ``None`` (a corrupt record)."""
    if not isinstance(item, dict):
        return None
    pair, side, ts_ms = item.get("pair"), item.get("side"), item.get("ts_ms")
    if not isinstance(pair, str) or not all(base_quote(pair)) or side not in ("buy", "sell"):
        return None
    if isinstance(ts_ms, bool) or not isinstance(ts_ms, int) or ts_ms < 0:
        return None
    qty, price = _fill_decimal(item.get("qty")), _fill_decimal(item.get("price"))
    if qty is None or price is None or qty <= 0 or price <= 0:
        return None
    return pair, side, qty, price, ts_ms


def _pnl_fills(home: Path, venue: str, state: dict) -> tuple[list[_PnlFill], int]:
    """Every readable fill in the wallet, in wallet order, and how many records were skipped as corrupt."""
    raw = state.get("recent_fills", [])
    if not isinstance(raw, list):
        return [], 1
    readable: list[tuple[int, dict, tuple[str, str, Decimal, Decimal, int]]] = []
    skipped = 0
    for index, item in enumerate(raw):
        fields = _pnl_fill_fields(item)
        if fields is None:
            skipped += 1
            continue
        assert isinstance(item, dict)
        readable.append((index, item, fields))
    # Each pair's fees round down to its price step as of its newest fill (_paper_fee_price_decimals).
    stamps: dict[str, list[dict]] = {}
    for _index, _item, (pair, _side, _qty, _price, ts_ms) in readable:
        stamps.setdefault(pair, []).append({"ts_ms": ts_ms})
    steps = {pair: _paper_fee_price_decimals(home, venue, pair, rows) for pair, rows in stamps.items()}
    fee_bps = _PAPER_TAKER_BPS.get(venue)
    fills: list[_PnlFill] = []
    for index, item, (pair, side, qty, price, ts_ms) in readable:
        fee, source = pnl_fill_fee(item, notional=qty * price, fee_bps=fee_bps, price_decimals=steps[pair])
        if source == "derived" and steps[pair] is None:
            source = "derived_unrounded"
        base, quote = base_quote(pair)
        fee_asset = pnl_fill_fee_asset(item, quote=quote)
        dust, base_fee, gross_qty = Decimal(0), None, None
        if venue == "hollaex" and side == "buy" and fee_asset == base and fee is not None:
            # Chart and ledger report quote value. Keep native units for exports.
            managed = _fill_decimal(item.get("managed_qty"))
            if fee < 0 or managed is None or not 0 < managed <= qty - fee:
                skipped += 1
                continue
            gross_qty = qty
            qty -= fee
            base_fee = fee
            fee *= price
            dust = qty - managed
        elif fee_asset != quote:
            # Every figure here is in the pair's quote: a fee taken in another asset can't be counted in it.
            fee, source = None, "unknown"
        fill_id, coid, order_coid = item.get("id"), item.get("coid"), item.get("order_coid")
        fills.append(
            _PnlFill(
                index=index,
                fill_id=fill_id if isinstance(fill_id, str) else "",
                coid=coid if isinstance(coid, str) else "",
                order_coid=order_coid if isinstance(order_coid, str) else "",
                pair=pair,
                base=base,
                quote=quote,
                side=side,
                stop=item.get("kind") == "stop",
                qty=qty,
                price=price,
                ts_ms=ts_ms,
                fee=fee,
                fee_source=source,
                fee_asset=fee_asset,
                dust=dust,
                base_fee=base_fee,
                gross_qty=gross_qty,
            )
        )
    return fills, skipped


class _PnlBook:
    """One run's average-cost book over its own fills, in wallet order.

    ``qty`` and ``basis`` are the position and what it cost, before fees. A
    sale takes the cost of what it sells at the average cost (all of it when
    it sells everything) and realizes its proceeds less that cost. Fees are
    kept apart, by side, and reduce P&L as they are paid: they are never added
    to the cost basis. So, for the run's own fills, exactly:
    ``proceeds − purchases − fees = realized − fees − basis``.

    A sale beyond what the run's fills bought would open a short, which spot
    paper cannot do; the run's quantity check then reports it.
    """

    def __init__(self) -> None:
        self.qty = Decimal(0)
        self.basis = Decimal(0)
        self.realized = Decimal(0)
        self.fees_on_buys = Decimal(0)
        self.fees_on_sells = Decimal(0)
        self.bought = Decimal(0)
        self.sold = Decimal(0)
        self.buys = 0
        self.sells = 0
        self.stops = 0
        self.fees_unknown = 0
        self.fee_sources: set[str] = set()

    def apply(self, fill: _PnlFill) -> None:
        direction = 1 if fill.side == "buy" else -1
        remaining = fill.qty
        if self.qty * direction < 0:
            held = abs(self.qty)
            closing = min(remaining, held)
            if closing == held:
                removed = self.basis
            else:
                removed = (self.basis * closing / held).quantize(_PNL_COST_STEP)
            self.realized += -direction * closing * fill.price - removed
            self.basis -= removed
            self.qty += direction * closing
            remaining -= closing
        if remaining > 0:
            self.qty += direction * remaining
            self.basis += direction * remaining * fill.price
        if fill.side == "buy":
            self.buys += 1
            self.bought += fill.qty
        else:
            self.sells += 1
            self.sold += fill.qty
            self.stops += 1 if fill.stop else 0
        self.fee_sources.add(fill.fee_source)
        if fill.fee is None:
            self.fees_unknown += 1
        elif fill.side == "buy":
            self.fees_on_buys += fill.fee
        else:
            self.fees_on_sells += fill.fee

    @property
    def fees(self) -> Decimal:
        return self.fees_on_buys + self.fees_on_sells


class _PnlRun:
    """One paper identity on the venue: what its journal links, and its book."""

    def __init__(
        self,
        home: Path,
        *,
        venue: str,
        pack_id: str,
        pair: str,
        armed: kb_config.ArmedPack | None,
        exit_coids: set[str],
    ) -> None:
        from krellbot.run.reconcile import OwnershipIdentity, project_ownership, stop_fill_history

        self.pack_id = pack_id
        self.pair = pair
        self.armed = armed
        identity = OwnershipIdentity(pack_id=pack_id, venue=venue, pair=pair, mode="paper")
        self.ownership = project_ownership(home, identity)
        # Order coids the run journaled (``entry_coid``: its entries, and the stops it
        # repaired) and the stop fill ids its ticks accounted (``stop_fill_ids``).
        self.order_coids, self.accounted = stop_fill_history(home, identity)
        self.exit_coids = exit_coids
        self.book = _PnlBook()
        # Its own stop fills that its journal has not recorded yet.
        self.unrecorded_stop_qty = Decimal(0)
        self.unmanaged_dust = Decimal(0)
        # Wallet positions of the fills it took, so a later fill nobody links can be told apart.
        self.fill_indexes: set[int] = set()
        # Why its figures may leave a sale out (``partial``); filled in by the projector.
        self.partial_reasons: set[str] = set()

    def links(self, fill: _PnlFill, named: set[str]) -> bool:
        """Whether the run's journal links ``fill`` to it (``named``: close and resolved coids it records)."""
        if fill.pair != self.pair:
            return False
        if fill.coid and fill.coid in (self.order_coids | self.exit_coids | named):
            return True
        if fill.order_coid and fill.order_coid in (self.order_coids | named):
            return True
        return bool(fill.fill_id) and fill.fill_id in self.accounted

    def take(self, fill: _PnlFill) -> None:
        self.book.apply(fill)
        self.unmanaged_dust += fill.dust
        self.fill_indexes.add(fill.index)
        if fill.side == "sell" and fill.order_coid in self.order_coids and fill.fill_id not in self.accounted:
            self.unrecorded_stop_qty += fill.qty

    def quantity_check(self, *, wallet_readable: bool) -> dict:
        """What the run's fills hold against what its journal records it executed.

        The journal side is ``project_ownership`` less the run's stop fills it
        has not recorded yet, as the tick counts it. ``ambiguous`` when the
        journal holds records for this pack it cannot attribute; ``unchecked``
        when the wallet, and so its fills, cannot be read.
        """
        journal = max(self.ownership.attributable_qty - self.unrecorded_stop_qty, Decimal(0))
        managed = self.book.qty - self.unmanaged_dust
        if self.ownership.ambiguous:
            status = "ambiguous"
        elif not wallet_readable:
            status = "unchecked"
        else:
            status = "matches" if journal == managed else "mismatch"
        return {
            "status": status,
            "journal_qty": _pnl_text(journal),
            "fills_qty": _pnl_text(managed),
            "difference": _pnl_text(managed - journal),
            **({"wallet_dust": _pnl_text(self.unmanaged_dust)} if self.unmanaged_dust else {}),
        }


def _pnl_fee_source(sources: set[str]) -> str:
    """One label for a run's fill fee sources: ``none``, ``recorded``, ``derived`` or ``mixed``."""
    named = {"derived" if s.startswith("derived") else s for s in sources}
    if not named:
        return "none"
    return named.pop() if len(named) == 1 else "mixed"


def _pnl_identities(
    config: kb_config.Config, records: list[dict], venue: str
) -> list[tuple[str, str, kb_config.ArmedPack | None]]:
    """``(pack_id, pair, armed record or None)`` for each paper identity on ``venue``.

    Armed paper records come first in declared (config) order, then runs the
    journal records that are no longer armed, in journal order. A journal run
    counts only from records that name its venue, pack, pair and paper mode.
    """
    found: dict[tuple[str, str], kb_config.ArmedPack | None] = {}
    for armed in config.armed:
        if armed.venue == venue and armed.mode == "paper":
            found.setdefault((armed.pack_id, armed.pair), armed)
    for record in records:
        detail = record.get("detail")
        if record.get("kind") != "tick" or record.get("venue") != venue or not isinstance(detail, dict):
            continue
        pack_id, pair = record.get("pack"), detail.get("pair")
        if not isinstance(pack_id, str) or not pack_id.strip() or not isinstance(pair, str) or not pair.strip():
            continue
        if _tick_mode(detail) == "paper":
            found.setdefault((pack_id, pair), None)
    return [(pack_id, pair, armed) for (pack_id, pair), armed in found.items()]


def _pnl_named_coids(records: list[dict], venue: str) -> dict[tuple[str, str], set[str]]:
    """The ``close_coid`` and ``resolved_coid`` each paper run's records name, keyed ``(pack, pair)``."""
    out: dict[tuple[str, str], set[str]] = {}
    for record in records:
        detail = record.get("detail")
        if record.get("kind") != "tick" or record.get("venue") != venue or not isinstance(detail, dict):
            continue
        pack_id, pair = record.get("pack"), detail.get("pair")
        if not isinstance(pack_id, str) or not isinstance(pair, str) or _tick_mode(detail) != "paper":
            continue
        for name in ("close_coid", "resolved_coid"):
            coid = detail.get(name)
            if isinstance(coid, str) and coid:
                out.setdefault((pack_id, pair), set()).add(coid)
    return out


def _pnl_exit_coids(home: Path, venue: str) -> dict[tuple[str, str], set[str]] | None:
    """Each paper identity's exit intent coids in the Outbox, keyed ``(pack, pair)``; ``None`` when unreadable.

    The tick and Close position commit every exit intent, with its pack, to
    ``<home>/ops.sqlite`` before the send; ``run/daily_loss.py``
    (``_exit_coids``) reads them the same way. The read never writes the
    store or its write-ahead log:

    * With no log on disk (or an empty one) the file is first read as
      immutable: nothing is created, locked or checkpointed. Another
      connection that checkpoints into the store during that read can tear
      it (SQLite: "database disk image is malformed"), so any failure is
      retried once, read-only.
    * Read-only (``mode=ro``) takes SQLite's read locks and reads the log's
      rows, but never checkpoints the log into the store or deletes it. It
      may create or update the ``-shm`` index (about 32 KB) and create an
      empty log, which is SQLite's lock state, not data.

    Each attempt opens one connection and closes it in ``finally``; the store
    is never migrated or created. No store file: no exit intents. ``None``
    when no attempt can read it.
    """
    from urllib.parse import quote

    path = Path(home) / "ops.sqlite"
    if not path.is_file():
        return {}
    wal = path.with_name(path.name + "-wal")
    try:
        logged = wal.is_file() and wal.stat().st_size > 0
    except OSError:
        logged = True
    target = f"file:{quote(path.resolve().as_posix())}"
    rows: list | None = None
    for mode in ("mode=ro",) if logged else ("immutable=1", "mode=ro"):
        try:
            conn = sqlite3.connect(f"{target}?{mode}", uri=True, timeout=0.5)
            try:
                conn.execute("PRAGMA query_only=ON")
                rows = conn.execute("SELECT payload FROM ledger WHERE kind = 'outbox' ORDER BY id").fetchall()
            finally:
                conn.close()
        except (sqlite3.Error, OSError):
            continue
        break
    if rows is None:
        return None
    out: dict[tuple[str, str], set[str]] = {}
    for (payload,) in rows:
        try:
            record = json.loads(payload)
            body = json.loads(record["body"])
        except (TypeError, ValueError, KeyError):
            continue
        if not isinstance(record, dict) or not isinstance(body, dict):
            continue
        if (record.get("venue"), record.get("mode"), body.get("kind")) != (venue, "paper", "exit"):
            continue
        pack_id, pair, coid = body.get("pack_id"), body.get("pair"), record.get("coid")
        if isinstance(pack_id, str) and isinstance(pair, str) and isinstance(coid, str) and coid:
            out.setdefault((pack_id, pair), set()).add(coid)
    return out


def _pnl_wallet_seed(
    config: kb_config.Config, records: list[dict], fills: list[_PnlFill], venue: str
) -> tuple[Decimal | None, str, tuple[str, str] | None, str | None, bool]:
    """The wallet's starting cash, its quote, the run that funded it, why it is unknown, and if ``first`` did not.

    The last item is ``True`` only when ``first`` provably did not fund the
    wallet: a stopped arm made strictly before it was still armed at ``t0``,
    so it was ahead of ``first`` in config then.

    The paper venue funds a new wallet once, when it is first opened (by a
    tick, or by a command that opens it, such as Close position), from the
    record first in config order among those armed on the venue then
    (``cli``: ``armed_list[0]``), in the venue's seed quote. The wallet does not keep the amount, so it is read from
    the venue's first armed record now (``first``), and trusted only when
    ``first`` was that record when the wallet was funded. The ledger dates
    that by ``t0``, the venue's earliest tick or fill; a command that opened
    the venue without a tick or fill leaves no date (parked). ``first`` funded it when:

    * it was armed by ``t0`` (else an earlier run funded the wallet:
      ``funded_before_arm``);
    * no stopped paper arm on the venue, ended at or after ``t0``, was armed at
      or before ``first`` or at an unknown time (it may have been ahead of
      ``first`` at ``t0``: ``funder_stopped``). An arm stopped before ``t0``
      was gone before the wallet existed;
    * every run that ticked at ``t0`` is ``first``, is still armed from before
      ``t0``, or ended with a stop receipt that the rule above cleared
      (``funder_stopped`` otherwise).

    Otherwise the amount is ``None`` with that reason, or ``no_paper_arm`` /
    ``arm_details_missing`` when there is no usable first record: unknown,
    never guessed. A stopped run's starting cash is not kept anywhere.
    """
    from krellbot.venues.paper import _seed_quote_asset

    quote = _seed_quote_asset(venue)
    first = next((armed for armed in config.armed if armed.venue == venue), None)
    if first is None or first.mode != "paper":
        return None, quote, None, "no_paper_arm", False
    if first.starting_cash is None or not first.armed_at_ts:
        return None, quote, None, "arm_details_missing", False
    armed_at = int(first.armed_at_ts)
    ticks: list[tuple[int, object, object]] = []
    for record in records:
        ts, detail = record.get("ts"), record.get("detail")
        if record.get("kind") == "tick" and record.get("venue") == venue and _is_stamp(ts):
            ticks.append((int(ts), record.get("pack"), detail.get("pair") if isinstance(detail, dict) else None))  # type: ignore[arg-type]
    stamps = [ts for ts, _pack, _pair in ticks] + [fill.ts_ms // 1000 for fill in fills]
    if not stamps:
        # No wallet has been funded yet: the next tick funds it from ``first``.
        return Decimal(str(first.starting_cash)), quote, (first.pack_id, first.pair), None, False
    t0 = min(stamps)
    if t0 < armed_at:
        return None, quote, None, "funded_before_arm", True
    ended = [stop for stop in _paper_stops(records) if stop["venue"] == venue and stop["ts"] >= t0]
    if any(stop["armed_at_ts"] is None or stop["armed_at_ts"] <= armed_at for stop in ended):
        # An arm made strictly before ``first`` and still armed at ``t0`` was ahead of it: ``first`` didn't fund.
        ahead = any(stop["armed_at_ts"] is not None and stop["armed_at_ts"] < armed_at for stop in ended)
        return None, quote, None, "funder_stopped", ahead
    cleared = {(stop["pack_id"], stop["pair"]) for stop in ended}
    armed_since = {
        (armed.pack_id, armed.pair)
        for armed in config.armed
        if armed.venue == venue and armed.mode == "paper" and armed.armed_at_ts and int(armed.armed_at_ts) <= t0
    }
    for ts, pack_id, pair in ticks:
        if ts == t0 and (pack_id, pair) not in armed_since and (pack_id, pair) not in cleared:
            return None, quote, None, "funder_stopped", False
    return Decimal(str(first.starting_cash)), quote, (first.pack_id, first.pair), None, False


def _pnl_signed(fill: _PnlFill) -> int:
    return 1 if fill.side == "buy" else -1


def _pnl_wallet_rows(
    *,
    fills: list[_PnlFill],
    runs: list[_PnlRun],
    unlinked: list[_PnlFill],
    balances: dict[str, Decimal | None] | None,
    wallet_exists: bool,
    seed: Decimal | None,
    seed_quote: str,
    orders_readable: bool = True,
) -> list[dict]:
    """One reconciling row per wallet asset: expected from starting cash and fills, against the balance.

    ``expected`` is the starting cash (the seed quote only) plus every fill's
    effect on the asset: a buy adds its quantity to the coin and takes its
    notional and fee from the quote; a sale does the reverse, less its fee.
    ``actual`` is the wallet balance (an asset the wallet does not list holds
    0). A cash row also splits ``expected`` into the runs' realized P&L, fees
    and cost still held, and the cash flow of fills not linked to a run; a
    coin row into what the runs own and the unlinked fills' quantity.
    ``balances`` is ``None`` when the wallet file is missing or unreadable.
    """
    flows: dict[str, Decimal] = {}
    fee_unknown: set[str] = set()
    # Fees derived without the pair's price step stay unrounded, so they can be
    # above what the venue charged (it rounds down), never below: up to their sum.
    unrounded: dict[str, Decimal] = {}
    for fill in fills:
        sign = _pnl_signed(fill)
        flows[fill.base] = flows.get(fill.base, Decimal(0)) + sign * fill.qty
        flows[fill.quote] = flows.get(fill.quote, Decimal(0)) - sign * fill.qty * fill.price
        if fill.fee is None:
            fee_unknown.add(fill.quote)
            fee_unknown.add(fill.fee_asset)  # M30.2: a fee taken in another asset leaves that asset unchecked too
        else:
            flows[fill.quote] -= fill.fee
            if fill.fee_source == "derived_unrounded":
                unrounded[fill.quote] = unrounded.get(fill.quote, Decimal(0)) + fill.fee

    def runs_total(asset: str, pick: Callable[[_PnlBook], Decimal], *, quote: bool) -> Decimal:
        return sum((pick(r.book) for r in runs if base_quote(r.pair)[1 if quote else 0] == asset), Decimal(0))

    quotes = {f.quote for f in fills} | {base_quote(r.pair)[1] for r in runs}
    if balances is not None:
        quotes.add(seed_quote)
    coins = ({f.base for f in fills} | {base_quote(r.pair)[0] for r in runs}) - quotes
    others = set(balances or {}) - quotes - coins

    def row(asset: str, kind: str) -> dict:
        out: dict = {"asset": asset, "kind": kind}
        if kind == "cash":
            unlinked_flow = sum(
                (-_pnl_signed(f) * f.qty * f.price - (f.fee or Decimal(0)) for f in unlinked if f.quote == asset),
                Decimal(0),
            )
            out["starting_cash"] = _pnl_text(seed if asset == seed_quote else Decimal(0))
            out["realized_pnl"] = _pnl_text(runs_total(asset, lambda b: b.realized, quote=True))
            out["fees"] = _pnl_text(runs_total(asset, lambda b: b.fees, quote=True))
            out["cost_basis_held"] = _pnl_text(runs_total(asset, lambda b: b.basis, quote=True))
            out["unlinked_cash_flow"] = _pnl_text(unlinked_flow)
        elif kind == "coin":
            out["owned_by_runs"] = _pnl_text(runs_total(asset, lambda b: b.qty, quote=False))
            out["unlinked_qty"] = _pnl_text(
                sum((_pnl_signed(f) * f.qty for f in unlinked if f.base == asset), Decimal(0))
            )

        reason: str | None = None
        opening = Decimal(0)
        if asset == seed_quote and kind == "cash":
            if seed is None:
                reason = "starting_cash_unknown"
            else:
                opening = seed
        if asset in fee_unknown:
            reason = reason or "fee_unknown"
        expected = None if reason is not None else opening + flows.get(asset, Decimal(0))
        actual: Decimal | None = None
        if balances is None:
            reason = reason or ("wallet_unreadable" if wallet_exists else "no_wallet")
        else:
            actual = balances.get(asset, Decimal(0))
            if actual is None:
                reason = reason or "balance_unreadable"
        difference = actual - expected if actual is not None and expected is not None else None
        shortfall: Decimal | None = None
        if difference is None:
            status = "unchecked"
        elif asset in unrounded and Decimal(0) <= difference <= unrounded[asset]:
            # Within what unrounded fees can over-state: neither a match nor a mismatch.
            status, reason = "unchecked", "fee_step_unknown"
        else:
            status, reason = ("matches" if difference == 0 else "mismatch"), None
        if kind == "coin" and actual is not None:
            owned = runs_total(asset, lambda b: b.qty, quote=False)
            if owned > actual:
                # The runs' own fills claim more than the wallet holds: a sale is not linked to them.
                # With the order records unreadable no exit links, so it can't be checked.
                shortfall = owned - actual
                if orders_readable:
                    status, reason = "mismatch", "owned_exceeds_wallet"
                else:
                    status, reason = "unchecked", "order_records_unreadable"
        out.update(
            {
                "expected": _pnl_text(expected),
                "actual": _pnl_text(actual),
                "difference": _pnl_text(difference),
                "status": status,
                "reason": reason,
            }
        )
        if kind == "coin":
            out["shortfall"] = _pnl_text(shortfall)
        return out

    return (
        [row(asset, "cash") for asset in sorted(quotes)]
        + [row(asset, "coin") for asset in sorted(coins)]
        + [row(asset, "other") for asset in sorted(others)]
    )


def _pnl_run_row(
    run: _PnlRun,
    *,
    venue: str,
    mark: _PnlFill | None,
    in_wallet: Decimal | None,
    funded: bool | None,
    orders_readable: bool,
) -> dict:
    """One run's ledger row; see ``project_paper_pnl_ledger``.

    ``funded`` is whether the run funded the shared wallet: ``None`` when that
    cannot be told. With the order records unreadable its exits link to no
    run, so a difference in its quantity or holding is ``unchecked``, never a
    mismatch.
    """
    book = run.book
    base, quote = base_quote(run.pair)
    unrealized = book.qty * mark.price - book.basis if mark is not None else None
    if book.qty == 0 and book.basis == 0:
        unrealized = Decimal(0)
    fees = book.fees if book.fees_unknown == 0 else None
    net = book.realized - fees + unrealized if fees is not None and unrealized is not None else None
    average = (book.basis / book.qty).quantize(_PNL_COST_STEP) if book.qty > 0 else None
    quantity = run.quantity_check(wallet_readable=in_wallet is not None)
    # What the run's own fills hold against what the wallet holds of the coin: never clamped.
    if in_wallet is None:
        wallet_check = {"status": "unchecked", "owned_qty": _pnl_text(book.qty), "wallet_qty": None, "shortfall": None}
    else:
        short = book.qty - in_wallet if book.qty > in_wallet else Decimal(0)
        wallet_check = {
            "status": "mismatch" if short > 0 else "matches",
            "owned_qty": _pnl_text(book.qty),
            "wallet_qty": _pnl_text(in_wallet),
            "shortfall": _pnl_text(short),
        }
    if not orders_readable:
        for check in (quantity, wallet_check):
            if check["status"] == "mismatch":
                check["status"] = "unchecked"
    # The rest of the coin in the wallet, only when the run's own share is known: never while its
    # holding falls short, its journal is ambiguous or its figures may leave a sale out.
    known = (
        in_wallet is not None
        and wallet_check["status"] == "matches"
        and quantity["status"] != "ambiguous"
        and not run.partial_reasons
    )
    external = in_wallet - book.qty if known and in_wallet is not None else None
    return {
        "pack_id": run.pack_id,
        "pair": run.pair,
        "mode": "paper",
        "armed": run.armed is not None,
        # The simulator persists Kraken's historical pair-derived balance key (see project_owned_position).
        "base": "BTC" if venue == "kraken" and run.pair == PAPER_WAVE_KRAKEN_BTC_USD else base,
        "quote": quote,
        "starting_cash": _pnl_text(run.armed.starting_cash) if run.armed is not None else None,
        "funded_wallet": funded,
        "fills": book.buys + book.sells,
        "buys": book.buys,
        "sells": book.sells,
        "stop_fills": book.stops,
        "bought_qty": _pnl_text(book.bought),
        "sold_qty": _pnl_text(book.sold),
        "owned_qty": _pnl_text(book.qty),
        "average_cost": _pnl_text(average),
        "cost_basis": _pnl_text(book.basis),
        "realized_pnl": _pnl_text(book.realized),
        "fees": _pnl_text(fees),
        "fees_on_buys": _pnl_text(book.fees_on_buys),
        "fees_on_sells": _pnl_text(book.fees_on_sells),
        "fee_source": _pnl_fee_source(book.fee_sources),
        "mark": None
        if mark is None
        else {
            "source": PNL_LEDGER_MARK_SOURCE,
            "price": _pnl_text(mark.price),
            "ts_ms": mark.ts_ms,
            "side": mark.side,
            # The newest fill on the pair is this run's own (an open buy marks at its own price).
            "own_fill": mark.index in run.fill_indexes,
        },
        "unrealized_pnl": _pnl_text(unrealized),
        "net_pnl": _pnl_text(net),
        # ``partial``: a sale on the pair after this run's first fill is linked to no run, so these
        # figures may leave it out; ``reasons`` say why.
        "figures": {"status": "partial" if run.partial_reasons else "complete", "reasons": sorted(run.partial_reasons)},
        "wallet_qty": _pnl_text(in_wallet),
        "external_qty": _pnl_text(external),
        "quantity_check": quantity,
        "wallet_check": wallet_check,
    }


def project_paper_pnl_ledger(
    home: Path, *, venue: str, pair: str | None = None, state: dict | None = None, include_fill_prices: bool = False
) -> dict | None:
    """Paper P&L per ownership identity on one venue, checked against the paper wallet.

    Read-only, over ``<home>/journal``, ``<home>/run/paper-<venue>.json``, the
    Outbox's exit intents and the instrument snapshot. Never constructs a
    venue, writes, or reaches the network; a live run is never read.

    ``runs`` has one row per paper identity on the venue (only ``pair``'s when
    it is given). From the run's own fills, at average cost:

    * ``realized_pnl``: sale proceeds less the average cost of what was sold,
      before fees.
    * ``fees``: what its fills paid, on buys and on sells. Fees reduce P&L as
      they are paid and are not part of the cost basis. ``fee_source`` says
      whether they are ``recorded`` by the wallet, ``derived`` (worked out as
      the venue charges them), ``mixed`` or ``none``.
    * ``unrealized_pnl``: the owned quantity at the mark less its cost basis,
      before the fee a sale would pay. The mark is the newest paper fill on
      the pair (``mark_source``: ``last_paper_fill``), with its time, side
      and ``own_fill`` (it is this run's own fill, so an open buy marks at
      its own price).
    * ``net_pnl``: realized − fees + unrealized.
    * ``figures``: ``complete``, or ``partial`` when a sale on the pair after
      the run's first fill is linked to no run (an older wallet's stop fill
      has no order coid; or the Outbox cannot be read), so the figures may
      leave it out.
    * ``owned_qty`` from its own fills, never a requested quantity;
      ``quantity_check``, its fills against its journal; ``wallet_check``,
      its fills against what the wallet holds of the coin (a ``shortfall``
      is never clamped away); and ``external_qty``, the rest of that coin in
      the wallet, ``None`` while the run's own share is not known.

    ``wallet`` reconciles the whole wallet, which the venue's runs share; see
    ``_pnl_wallet_rows`` and ``_pnl_wallet_seed`` (``starting_cash_reason``
    says why the starting cash is unknown). ``status`` is the worst check:
    ``mismatch`` when any wallet row, run quantity or run wallet check
    differs; else ``unchecked`` when anything could not be checked or is not
    complete (a row, an ambiguous run, partial figures, skipped records, an
    unreadable source); else ``matches``. Corrupt fill records are skipped
    and counted in ``skipped_fills``. Returns ``None`` when the selection
    names no paper run (or, without ``pair``, the venue has no paper run and
    no paper wallet).

    ``state`` is a wallet snapshot the caller already read with
    ``_read_paper_wallet`` (``{}`` for no wallet), so a caller that also
    replays the wallet reads it once (M30.9); by default the ledger reads it.
    """
    from decimal import localcontext

    home = Path(home)
    try:
        config = kb_config.load_config(home)
    except (OSError, ValueError):
        config = kb_config.Config()
    records = _read_journal_dicts(home)
    identities = _pnl_identities(config, records, venue)
    wallet_exists = not _paper_wallet_missing(home, venue)
    if not any(pair is None or run_pair == pair for _pack, run_pair, _armed in identities) and (
        pair is not None or not wallet_exists
    ):
        return None

    notes: set[str] = set()
    if state is None:
        state = _read_paper_wallet(home, venue) if wallet_exists else {}
    raw_balances = state.get("balances")
    balances: dict[str, Decimal | None] | None = None
    if isinstance(raw_balances, dict):
        balances = {asset: _wallet_decimal(value) for asset, value in raw_balances.items() if isinstance(asset, str)}
    elif wallet_exists:
        notes.add("wallet_unreadable")

    with localcontext() as ctx:
        ctx.prec = _PNL_PRECISION
        fills, skipped = _pnl_fills(home, venue, state) if balances is not None else ([], 0)
        if skipped:
            notes.add("fills_skipped")
        if any(fill.fee_source == "derived_unrounded" for fill in fills):
            notes.add("fee_step_unknown")

        exits = _pnl_exit_coids(home, venue)
        if exits is None:
            notes.add("order_records_unreadable")
        runs = [
            _PnlRun(home, venue=venue, pack_id=p, pair=q, armed=a, exit_coids=(exits or {}).get((p, q), set()))
            for p, q, a in identities
        ]
        named = _pnl_named_coids(records, venue)
        unlinked: list[_PnlFill] = []
        marks: dict[str, _PnlFill] = {}
        for fill in fills:
            marks[fill.pair] = fill  # wallet order, so the newest fill on the pair is the mark
            owners = [run for run in runs if run.links(fill, named.get((run.pack_id, run.pair), set()))]
            if len(owners) == 1:
                owners[0].take(fill)
                continue
            if owners:
                notes.add("fill_linked_to_two_runs")
            unlinked.append(fill)
        # A sale on a run's pair, after its first fill, that no run's journal links may be
        # the run's own (an older wallet's stop fill carries no order coid): its figures
        # may leave that sale out.
        for run in runs:
            if not run.fill_indexes:
                continue
            first_fill = min(run.fill_indexes)
            for fill in unlinked:
                if fill.side == "sell" and fill.pair == run.pair and fill.index > first_fill:
                    run.partial_reasons.add("order_records_unreadable" if exits is None else "unlinked_sale")

        seed, seed_quote, funder, seed_reason, first_did_not_fund = _pnl_wallet_seed(config, records, fills, venue)
        if balances is not None and seed is None:
            notes.add("starting_cash_unknown")
        rows = _pnl_wallet_rows(
            fills=fills,
            runs=runs,
            unlinked=unlinked,
            balances=balances,
            wallet_exists=wallet_exists,
            seed=seed,
            seed_quote=seed_quote,
            orders_readable=exits is not None,
        )
        first_armed = next(((a.pack_id, a.pair) for a in config.armed if a.venue == venue), None)

        def funded(run: _PnlRun) -> bool | None:
            """Whether ``run`` funded the shared wallet; ``None`` when that cannot be told."""
            key = (run.pack_id, run.pair)
            if funder is not None:
                return funder == key
            if run.armed is None or seed_reason == "no_paper_arm":
                return None  # a stopped run may have funded it
            if key == first_armed and not first_did_not_fund:
                return None  # it may have: an arm ahead of it can't be ruled out
            # Provably not: armed after the wallet existed, behind the first in config, or behind an
            # arm that was ahead of it when the wallet was funded.
            return False

        shown = [
            _pnl_run_row(
                run,
                venue=venue,
                mark=marks.get(run.pair),
                in_wallet=balances.get(base_quote(run.pair)[0], Decimal(0)) if balances is not None else None,
                funded=funded(run),
                orders_readable=exits is not None,
            )
            for run in runs
            if pair is None or run.pair == pair
        ]

        if include_fill_prices:
            # Weighted prices for pack evidence use the same unique fill ownership
            # and wallet snapshot as the ledger, including signal exits.
            by_index = {fill.index: fill for fill in fills}
            for row, owner in zip(shown, (r for r in runs if pair is None or r.pair == pair)):
                for side, qty in (("buy", owner.book.bought), ("sell", owner.book.sold)):
                    value = sum(
                        (f.qty * f.price for i in sorted(owner.fill_indexes) if (f := by_index[i]).side == side),
                        Decimal(0),
                    )
                    row[f"average_{side}"] = _pnl_text((value / qty).quantize(_PNL_COST_STEP) if qty else None)

    # The worst of every check: a mismatch anywhere, else anything not checked or not
    # complete (a row, a run, a skipped record, an unreadable source), else matches.
    run_checks = [r["quantity_check"]["status"] for r in shown] + [r["wallet_check"]["status"] for r in shown]
    if any(r["status"] == "mismatch" for r in rows) or "mismatch" in run_checks:
        status = "mismatch"
    elif (
        balances is None
        or any(r["status"] != "matches" for r in rows)
        or any(check != "matches" for check in run_checks)
        or any(r["figures"]["status"] != "complete" for r in shown)
        or skipped
        or notes & {"fill_linked_to_two_runs", "order_records_unreadable", "wallet_unreadable"}
    ):
        status = "unchecked"
    else:
        status = "matches"
    return {
        "schema_version": SCHEMA_VERSION,
        "mode": "paper",
        "presentation": "simulated",
        "disclaimer": PNL_LEDGER_DISCLAIMER,
        "venue": venue,
        "pair": pair,
        "mark_source": PNL_LEDGER_MARK_SOURCE,
        "fee_taker_bps": _PAPER_TAKER_BPS.get(venue),
        "status": status,
        "runs": shown,
        "wallet": {
            "exists": wallet_exists,
            "starting_cash": _pnl_text(seed),
            "starting_cash_quote": seed_quote,
            "starting_cash_reason": seed_reason,
            "funded_by": None if funder is None else {"pack_id": funder[0], "pair": funder[1]},
            "fills": len(fills),
            "unlinked_fills": len(unlinked),
            "rows": rows,
        },
        "skipped_fills": skipped,
        "notes": sorted(notes),
    }


# ---- M30.3: paper fills export with a documented schema (read-only) ------------
#
# Every fill in every paper wallet, one row each, plus a starting cash row per
# wallet, for ``POST /api/v1/paper/fills/export``. The browser writes the rows
# as the CSV file, through the same formula guard as the rehearsal fills export.
# ``docs/export-schema.md`` documents every column; tests pin the two equal.
#
# Nothing is worked out twice. Each fill, its fee and where the fee comes from
# are the M30.1 ledger's own (``_pnl_fills``, so ``pnl_fill_fee``); the run a
# fill belongs to is the ledger's join (``_PnlRun.links``: exactly one run's
# journal links it); the starting cash is ``_pnl_wallet_seed``. The export and
# the ledger can't disagree about a fee, a pack or the starting cash.

PAPER_FILLS_EXPORT_SCHEMA = "1"
PAPER_FILLS_EXPORT_DISCLAIMER = "Paper fills from simulated trading, not live fills or market performance"
# The CSV's columns, in file order (docs/export-schema.md).
PAPER_FILLS_EXPORT_COLUMNS: tuple[str, ...] = (
    "row_type",
    "venue",
    "pair",
    "base_asset",
    "quote_asset",
    "side",
    "kind",
    "qty",
    "price",
    "fee",
    "fee_source",
    "fee_asset",
    "fee_asset_source",
    "ts_ms",
    "time_utc",
    "fill_id",
    "order_coid",
    "pack_id",
    "attribution",
    "mode",
    "amount",
    "note",
)
# Columns that hold a number: a plain, non-negative Decimal (no sign, no exponent), or empty.
PAPER_FILLS_EXPORT_NUMERIC_COLUMNS = frozenset({"qty", "price", "fee", "ts_ms", "amount"})
# Where a fill's fee comes from, by the ledger's own source: recorded by the wallet, or the
# venue's taker bps on the fill's notional ("derived_unrounded": no price step was known).
_EXPORT_FEE_SOURCES = {
    "recorded": "recorded",
    "derived": "derived_taker_bps",
    "derived_unrounded": "derived_taker_bps",
}


def _export_number(value: Decimal | None) -> str:
    """A number cell: the exact Decimal in plain notation, digits as stored; ``""`` when unknown.

    Never a float and never an exponent (``1E-8`` is ``0.00000001``). A zero
    carries no sign, so no number cell starts with ``-``.
    """
    if value is None:
        return ""
    return format(value.copy_abs() if value.is_zero() else value, "f")


def _export_time_utc(ts_ms: int) -> str:
    """``ts_ms`` as ISO 8601 UTC to the millisecond with a ``Z``; ``""`` past what a date can hold."""
    epoch = datetime.datetime(1970, 1, 1, tzinfo=datetime.timezone.utc)
    try:
        moment = epoch + datetime.timedelta(milliseconds=ts_ms)
    except OverflowError:
        return ""
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _export_row(**cells: str) -> list[str]:
    """One row in column order; a column not given is empty."""
    unknown = set(cells) - set(PAPER_FILLS_EXPORT_COLUMNS)
    if unknown:
        raise ValueError(f"not an export column: {sorted(unknown)}")
    return [cells.get(column, "") for column in PAPER_FILLS_EXPORT_COLUMNS]


def _export_fee_asset(fill: _PnlFill, item: object) -> tuple[str, str]:
    """The asset a fill's fee was taken from, and whether the wallet recorded it.

    The ledger's rule (M30.2's ``pnl_fill_fee_asset``): the ``fee_asset``
    the paper venue wrote with the fill, when it is a non-empty string, used
    exactly as recorded; else the pair's quote (``derived_quote``), where
    ``PaperVenue`` takes every fee. Once the ledger's own fill carries its fee
    asset, that value is the export's, so the two can't disagree; until then
    the same rule is applied to the record here.
    """
    recorded = item.get("fee_asset") if isinstance(item, dict) else None
    source = "recorded" if isinstance(recorded, str) and recorded else "derived_quote"
    ledgers = getattr(fill, "fee_asset", None)
    if isinstance(ledgers, str):
        return ledgers, source
    return (recorded if isinstance(recorded, str) and recorded else fill.quote), source


def _export_venue_rows(
    home: Path, venue: str, config: kb_config.Config, records: list[dict]
) -> tuple[list[str], list[list[str]], list[tuple[tuple[int, str, str, int], list[str]]], int]:
    """One paper wallet's starting cash row, notice rows and keyed fill rows, and how many records it skipped."""
    from decimal import localcontext

    state = _read_paper_wallet(home, venue)
    readable = isinstance(state.get("balances"), dict)
    notices: list[list[str]] = []
    keyed: list[tuple[tuple[int, str, str, int], list[str]]] = []
    with localcontext() as ctx:
        # The ledger's own precision, so a derived fee is the ledger's to the last digit.
        ctx.prec = _PNL_PRECISION
        # As the ledger: an unreadable wallet has no fills it can read.
        fills, skipped = _pnl_fills(home, venue, state) if readable else ([], 0)
        seed, seed_quote, funder, seed_reason, _first_did_not_fund = _pnl_wallet_seed(config, records, fills, venue)
        if not readable:
            notices.append(_export_row(row_type="notice", venue=venue, mode="paper", note="wallet_unreadable"))
        if skipped:
            notices.append(_export_row(row_type="notice", venue=venue, mode="paper", note="fill_records_skipped"))
        exits = _pnl_exit_coids(home, venue)
        runs = [
            _PnlRun(home, venue=venue, pack_id=p, pair=q, armed=a, exit_coids=(exits or {}).get((p, q), set()))
            for p, q, a in _pnl_identities(config, records, venue)
        ]
        named = _pnl_named_coids(records, venue)
        raw = state.get("recent_fills") if readable else None
        for fill in fills:
            # The ledger's join: a fill is a run's only when exactly one run's journal links it.
            owners = [run for run in runs if run.links(fill, named.get((run.pack_id, run.pair), set()))]
            if len(owners) == 1:
                pack_id, attribution = owners[0].pack_id, "run"
            elif owners:
                pack_id, attribution = "", "linked_to_two_runs"
            else:
                pack_id, attribution = "", "not_linked" if exits is not None else "order_records_unreadable"
            item = raw[fill.index] if isinstance(raw, list) else None
            fee_asset, fee_asset_source = _export_fee_asset(fill, item)
            fee, fee_source = fill.fee, fill.fee_source
            if fill.base_fee is not None:
                fee = fill.base_fee
            elif fee_asset != fill.quote:
                # As the ledger (M30.2): its figures are in the quote, so a fee taken in another asset is unknown.
                fee, fee_source = None, "unknown"
            source = _EXPORT_FEE_SOURCES.get(fee_source, "")
            note = {"derived_unrounded": "fee_step_unknown", "unknown": "fee_unknown"}.get(fee_source, "")
            # The simulator persists Kraken's historical pair-derived balance key (see project_owned_position).
            base = "BTC" if venue == "kraken" and fill.pair == PAPER_WAVE_KRAKEN_BTC_USD else fill.base
            row = _export_row(
                row_type="fill",
                venue=venue,
                pair=fill.pair,
                base_asset=base,
                quote_asset=fill.quote,
                side=fill.side,
                kind="stop" if fill.stop else "market",
                qty=_export_number(fill.qty if fill.gross_qty is None else fill.gross_qty),
                price=_export_number(fill.price),
                fee=_export_number(fee),
                fee_source=source,
                fee_asset=fee_asset,
                fee_asset_source=fee_asset_source,
                ts_ms=str(fill.ts_ms),
                time_utc=_export_time_utc(fill.ts_ms),
                fill_id=fill.fill_id,
                order_coid=fill.order_coid,
                pack_id=pack_id,
                attribution=attribution,
                mode="paper",
                note=note,
            )
            keyed.append(((fill.ts_ms, fill.fill_id, venue, fill.index), row))
    starting = _export_row(
        row_type="starting_cash",
        venue=venue,
        pair=funder[1] if funder is not None else "",
        quote_asset=seed_quote,
        pack_id=funder[0] if funder is not None else "",
        mode="paper",
        amount=_export_number(seed),
        note="" if seed is not None else (seed_reason or ""),
    )
    return starting, notices, keyed, skipped


def project_paper_fills_export(home: Path) -> dict:
    """Every paper fill in the home as export rows, in the documented column order.

    Read-only, over each known venue's ``<home>/run/paper-<venue>.json``, the
    journal, the Outbox's exit intents and the instrument snapshot. Never
    constructs a venue, writes, or reaches the network; a live run is never
    read.

    ``rows`` holds strings in ``columns`` order (``""`` for an empty cell):

    * one ``starting_cash`` row per paper wallet, in venue order: the cash
      the wallet was funded with (M30.1's trusted-funder rule), or an empty
      ``amount`` with the reason in ``note``, never a guess. A home with no
      paper wallet has one, with no venue and the note ``no_paper_wallet``;
    * a ``notice`` row for a wallet that can't be read, or whose fill records
      were skipped as unreadable;
    * one ``fill`` row per readable fill, ordered by ``ts_ms``, then fill id
      (then venue and wallet position, for an exact tie).

    Each fill's fee, fee source and pack are the M30.1 ledger's. Numbers are
    exact Decimal text with no exponent and no sign; text is exactly as
    stored, for the browser's formula guard. Only these columns are built,
    so no other field of a fill record, and no balance, is ever in the body.
    The whole body is built before it is returned: the wallets are read
    whole and the rows sorted across them, and a failure never leaves part
    of a file.
    """
    home = Path(home)
    try:
        config = kb_config.load_config(home)
    except (OSError, ValueError):
        config = kb_config.Config()
    records = _read_journal_dicts(home)
    starting: list[list[str]] = []
    notices: list[list[str]] = []
    keyed: list[tuple[tuple[int, str, str, int], list[str]]] = []
    skipped = 0
    for venue in sorted(paper_venues(2)):
        if not _names_a_market(venue) or _paper_wallet_missing(home, venue):
            continue
        seed_row, venue_notices, venue_rows, venue_skipped = _export_venue_rows(home, venue, config, records)
        starting.append(seed_row)
        notices.extend(venue_notices)
        keyed.extend(venue_rows)
        skipped += venue_skipped
    if not starting:
        starting.append(_export_row(row_type="starting_cash", mode="paper", note="no_paper_wallet"))
    keyed.sort(key=lambda pair: pair[0])
    return {
        "schema_version": SCHEMA_VERSION,
        "export_schema": PAPER_FILLS_EXPORT_SCHEMA,
        "mode": "paper",
        "presentation": "simulated",
        "disclaimer": PAPER_FILLS_EXPORT_DISCLAIMER,
        "columns": list(PAPER_FILLS_EXPORT_COLUMNS),
        "rows": starting + notices + [row for _key, row in keyed],
        "fills": len(keyed),
        "skipped_fills": skipped,
    }


def _revision(home: Path) -> str | None:
    path = kb_config.config_path(home)
    if not path.exists():
        return None
    return hashlib.sha256(kb_config.read_config_bytes(home)).hexdigest()


def _resolve_pair(pack_path: Path, venue: str) -> str:
    """Return the pack's pair for `venue`. Mirrors `run.arm_pack`'s lookup.

    The service does not read the engine's private state — it re-reads
    the same pack file the engine just validated. Raises if the pack
    has no market for the venue; the caller is responsible for mapping
    that case to a refusal before persistence would have happened.
    """
    try:
        data = json.loads(pack_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return ""
    if not isinstance(data, dict):
        return ""
    markets = data.get("markets") or []
    market = next((m for m in markets if m.get("venue") == venue), None)
    if market is None:
        return ""
    return str(market.get("pair", ""))


def _resolve_cap(pack_path: Path) -> Decimal | None:
    """Return the pack's `risk.max_account_pct` as a Decimal.

    Mirrors the engine's lookup in `run.arm_pack`. Returns None when
    the pack is missing or malformed; the caller treats None as "skip
    the over-reserve check" and lets the existing run.arm_pack
    validation classify the input.
    """
    try:
        data = json.loads(pack_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    risk = data.get("risk") or {}
    if not isinstance(risk, dict):
        return None
    raw = risk.get("max_account_pct", None)
    if raw is None:
        return None
    try:
        return Decimal(str(raw))
    except (ValueError, ArithmeticError):
        return None


def arm_terms(raw: bytes, venue: str) -> tuple[str, Decimal | None]:
    """Return ``(pair, risk cap)`` that an arm of these pack bytes on ``venue`` records.

    These are ``ArmedPack.pair`` and ``ArmedPack.cap`` (the pack's
    ``risk.max_account_pct``, shown as the risk cap since M28.7), parsed the
    way ``run.arm_pack`` parses them. The caller passes the exact bytes it
    will arm (agent arms arm an immutable snapshot of them), so what is
    checked is what is armed. ``""`` or ``None`` means the value cannot be
    read; agent limits (M38.3) refuse rather than guess.
    """
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return "", None
    if not isinstance(data, dict):
        return "", None
    pair = ""
    markets = data.get("markets") or []
    try:
        market = next((m for m in markets if m.get("venue") == venue), None)
    except (AttributeError, TypeError):
        # A malformed ``markets`` list (entries that are not objects).
        market = None
    if isinstance(market, dict):
        pair = str(market.get("pair", ""))
    cap: Decimal | None = None
    risk = data.get("risk") or {}
    if isinstance(risk, dict) and risk.get("max_account_pct") is not None:
        try:
            cap = Decimal(str(risk["max_account_pct"]))
        except (ValueError, ArithmeticError):
            cap = None
    return pair, cap


def pack_requires_license(home: Path, source_path: Path) -> bool:
    """True when a pack read from ``source_path`` needs a license (a paid catalog pack)."""
    return kb_catalog.requires_license_for(Path(source_path), Path(home))


# The daily loss limit as ``risk.set_daily_loss_limit`` accepts it: a plain
# decimal percent above 0 and at most 100.
_LOSS_LIMIT_PCT = re.compile(r"(?:0|[1-9][0-9]*)(?:\.[0-9]+)?")


def parse_daily_loss_limit_pct(raw: object) -> Decimal:
    """Parse an untrusted daily loss limit percent; ``ValueError`` when invalid.

    Accepts the workstation command's form (a plain decimal string) and the
    same digits sent as a JSON number. Booleans and anything outside
    (0, 100] are refused.
    """
    if isinstance(raw, str):
        text = raw
    elif isinstance(raw, (int, float, Decimal)) and not isinstance(raw, bool):
        text = str(raw)
    else:
        text = ""
    if not _LOSS_LIMIT_PCT.fullmatch(text):
        raise ValueError("daily loss limit must be a plain percent")
    pct = Decimal(text)
    if not valid_daily_loss_limit(pct):
        raise ValueError("daily loss limit must be above 0 and at most 100")
    return pct


def valid_daily_loss_limit(pct: object) -> bool:
    """True for a finite Decimal percent in (0, 100]."""
    return isinstance(pct, Decimal) and pct.is_finite() and Decimal(0) < pct <= Decimal(100)


ArmKey = tuple[str, str, int]


def arm_keys(config: kb_config.Config) -> set[ArmKey]:
    """``(venue, pair, armed_at_ts)`` of every armed record."""
    return {(a.venue, a.pair, a.armed_at_ts) for a in config.armed}


def new_arms_of(
    config: kb_config.Config, *, venue: str, pack_path: Path | str, before: set[ArmKey]
) -> list[kb_config.ArmedPack]:
    """Records an arm of ``pack_path`` on ``venue`` added since ``before``.

    The identity is the venue, a key that was not armed before, and the
    exact ``pack_path`` ``run.arm_pack`` stored. A record with another
    ``pack_path``, such as a human's arm of another pack, never matches.
    """
    stored = str(pack_path)
    return [
        a
        for a in config.armed
        if a.venue == venue and (a.venue, a.pair, a.armed_at_ts) not in before and a.pack_path == stored
    ]


def _new_arm(
    config: kb_config.Config, *, venue: str, pack_path: Path, before: set[ArmKey]
) -> kb_config.ArmedPack | None:
    """The one record this arm added, or None when there is none or more than one."""
    new = new_arms_of(config, venue=venue, pack_path=pack_path, before=before)
    return new[0] if len(new) == 1 else None


def _apply_loss_limit_to_new_arm(home: Path, *, venue: str, pack_path: Path, before: set[ArmKey], pct: Decimal) -> bool:
    """Set ``pct`` on the arm ``run.arm_pack`` just added; False when it cannot.

    The caller holds the paper command lock, so this makes the same checks as
    ``config.set_daily_loss_limit`` (a paper record with a positive starting
    cash) without taking the lock again.
    """
    config = kb_config.load_config(home)
    armed = _new_arm(config, venue=venue, pack_path=pack_path, before=before)
    if armed is None or armed.mode != "paper":
        return False
    cash = armed.starting_cash
    if cash is None or not cash.is_finite() or cash <= 0:
        return False
    armed.daily_loss_limit_pct = pct
    kb_config.save_config(home, config)
    return True


def _drop_new_arm(home: Path, *, venue: str, pack_path: Path, before: set[ArmKey], existed: bool) -> bool:
    """Roll back the arm this call added (matched by identity); False when it is not there.

    Only that record is removed. A config file that did not exist before the
    arm is removed again when nothing else is in it, so the rollback leaves
    the bytes as they were.
    """
    config = kb_config.load_config(home)
    armed = _new_arm(config, venue=venue, pack_path=pack_path, before=before)
    if armed is None:
        return False
    config.armed = [a for a in config.armed if a is not armed]
    if not existed and not config.armed and not config.live_first_armed:
        kb_config.config_path(home).unlink(missing_ok=True)
        return True
    kb_config.save_config(home, config)
    return True


def _classify_invalid_input(pack_path: Path, venue: str) -> tuple[str, str]:
    """Map an `rc=2` (invalid input) refusal to a specific code + message.

    `run.arm_pack` returns 2 for any input failure but does not expose
    which one. The service classifies by re-reading the pack file the
    engine just looked at; this is presentation logic only and does
    not change the engine's on-disk refusal contract.
    """
    if not pack_path.exists():
        return CODE_INVALID_REQUEST, "pack file not found"
    try:
        data = json.loads(pack_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return CODE_INVALID_PACK, "pack JSON parse error"
    return _classify_invalid_pack(data, venue)


def _classify_invalid_pack(data: object, venue: str) -> tuple[str, str]:
    if not isinstance(data, dict):
        return CODE_INVALID_PACK, "pack must be a JSON object"
    if kb_pack_lint.is_legacy(data):
        return CODE_LEGACY_PACK_NOT_RUNNABLE, "legacy packs are not runnable"
    errors = kb_pack_lint.check(data)
    if errors:
        return CODE_INVALID_PACK, "pack validation failed"
    market = next((m for m in data.get("markets") or [] if m.get("venue") == venue), None)
    if market is None or not str(market.get("pair", "")):
        return CODE_PACK_HAS_NO_MARKET, f"pack has no market for {venue}"
    return CODE_INVALID_REQUEST, "invalid input refused by paper service"


def _running_pack(armed: kb_config.ArmedPack) -> dict | None:
    """The armed JSON object, or ``None`` if unreadable or no longer the recorded revision.

    The apply reads it while it holds the paper command lock and the venue's
    tick lock, so only as a regular file of at most ``MAX_REVISION_BYTES``
    (the bound the running-revision comparison reads the same file with): a
    named pipe, a device or a directory is never opened to wait on, and a
    larger file is never read whole. Such a file is ``None``, as an unreadable one is.
    The path is read as a ``Path``, as the tick reads it (a trailing slash
    names the same file).
    """
    try:
        raw = _read_regular_file(Path(armed.pack_path), MAX_REVISION_BYTES)
    except ValueError:  # a path no file can have
        return None
    if raw is None or hashlib.sha256(raw).hexdigest() != armed.pack_sha256:
        return None
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):
        return None
    return data if isinstance(data, dict) else None


# The paper wallet a tick loads whole (``venues.paper.PaperVenue``), read by
# the apply only as a regular file of at most this many bytes, because the
# apply holds both locks while it reads. Far above any wallet a run fills:
# at a quarter of a kilobyte per fill, about a quarter of a million fills.
_MAX_PAPER_WALLET_BYTES = 64 * 1024 * 1024


def _strategy_intents(home: Path, *, pack_id: str, pair: str, venue: str) -> StrategyIntents | None:
    """The Outbox's intents of ``pack_id`` on ``pair``, or ``None`` when the Outbox cannot be read.

    The engine commits every order it places to the Outbox before the send,
    with the bar it decided it on (``run._intent_identity``), so an entry or
    a repaired stop of the strategy rests under a client order id of one of
    ``bars`` (as candles name them, ``ts_ms``): the tick's own candles name
    no other bar such an order could have. ``last_entry_bar`` is the latest
    bar an entry of the strategy on the pair was decided on, on ``venue`` or
    on no named venue. ``coids`` covers paper orders on this market and
    orders whose scope cannot be ruled out, across strategies;
    ``attributed``, the entries among them whose bodies name a strategy and
    a bar. Bodies written before v0.9.9 name neither
    (``_apply_finds_a_buy_its_history_misses``).
    """
    return entry_history(home, pack_id=pack_id, pair=pair, venue=venue)


# Apply needs stricter evidence than a tick when changing order IDs.
# An unreadable record or unusable bar must not authorize a version switch.
_JOURNAL_READ_ERRORS = (ValueError, TypeError, AttributeError, KeyError, ArithmeticError, RecursionError)
_JOURNAL_UNREADABLE = (CODE_JOURNAL_UNREADABLE, "the journal cannot be read to check the run")


def _finite_amounts(items: list) -> bool:
    """True when every amount of ``items`` (the paper wallet's balances, orders and fills) is a finite number.

    The position check compares them as the tick does, and a NaN or an
    infinity there is no quantity or price the check can compare.
    """
    for item in items:
        for spec in dataclasses.fields(item):
            value = getattr(item, spec.name)
            if isinstance(value, Decimal) and not value.is_finite():
                return False
    return True


def _paper_wallet_truth(home: Path, venue: str) -> Truth | tuple[str, str] | None:
    """The paper wallet of ``venue`` as the venue loads it; ``None`` when there is none; else a refusal.

    ``paper_wallet_unreadable`` when the wallet is not a regular file of at
    most ``_MAX_PAPER_WALLET_BYTES``, holds what the tick cannot read, or
    holds an amount that is not a finite number. A wallet that is not JSON is
    an empty one, as the venue loads it.
    """
    from krellbot.venues import paper as kb_paper_venue

    unreadable = (CODE_PAPER_WALLET_UNREADABLE, "the paper wallet cannot be read to check what the run holds")
    path = kb_paper_venue._state_path(home, venue)
    # An unresolved link may still name the wallet holding the run's position.
    try:
        path.lstat()
    except FileNotFoundError:
        return None
    except OSError:
        return unreadable
    raw = _read_regular_file(path, _MAX_PAPER_WALLET_BYTES)
    if raw is None:
        return unreadable
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return unreadable
    try:
        state = json.loads(text)
    except json.JSONDecodeError:
        state = {}
    except RecursionError:
        return unreadable
    try:
        truth = kb_paper_venue._to_truth(state if isinstance(state, dict) else {})
    except (AttributeError, TypeError, ValueError, ArithmeticError, KeyError):
        return unreadable
    if not _finite_amounts([*truth.balances, *truth.open_orders, *truth.recent_fills]):
        return unreadable
    return truth


def _run_started_at(home: Path, armed: kb_config.ArmedPack, *, venue: str) -> int:
    """When the run ``armed`` started, in seconds: its arm time, or that of the arm an applied revision replaced.

    An apply gives the run a new arm time, and its receipt names the arm time
    it replaced (``armed_at_ts``) and the new one (``to_armed_at_ts``), so the
    run's first arm time is found back through its apply receipts. A stop and
    a start begins another run.
    """
    from krellbot import journal as kb_journal

    replaced: dict[int, int] = {}
    for record in kb_journal.read_records_lenient(home):
        detail = record.get("detail") if isinstance(record, dict) else None
        if record.get("kind") != PAPER_COMMAND_KIND or not isinstance(detail, dict):
            continue
        if (detail.get("command"), detail.get("outcome"), detail.get("mode")) != (
            COMMAND_APPLY_REVISION,
            OUTCOME_APPLIED,
            "paper",
        ):
            continue
        if (record.get("venue"), detail.get("pack_id"), detail.get("pair")) != (venue, armed.pack_id, armed.pair):
            continue
        before, after = detail.get("armed_at_ts"), detail.get("to_armed_at_ts")
        if type(before) is int and type(after) is int:
            replaced[after] = min(before, replaced.get(after, before))
    started = int(armed.armed_at_ts)
    while started in replaced and replaced[started] < started:
        started = replaced[started]
    return started


def _apply_finds_a_buy_its_history_misses(
    home: Path, armed: kb_config.ArmedPack, *, venue: str, intents: StrategyIntents
) -> tuple[str, str] | None:
    """A refusal while the paper wallet holds a buy of the run that neither its Outbox nor its journal names.

    Every buy the run made is in the paper wallet, made after the run started
    (``_run_started_at``), and this build commits each one to the Outbox
    with the strategy and the bar it was decided on before the send. A buy
    on the pair made since then, or at no known time, that the Outbox does
    not attribute so (``paper_history.unexplained_buys``: its row was lost
    or damaged, or a build before v0.9.9 wrote it) and whose order id the
    run's journal does not name (``run.reconcile.stop_fill_history``) is a
    buy whose bar no record shows, so the next tick could decide that bar
    again under the new version's ids. It is refused with
    ``obligations_unavailable``, as the tick holds the entry. Buys made
    before the run started, and orders a build before v0.9.9 committed for
    them, are not this run's. Errors as
    ``_paper_wallet_truth``; ``journal_unreadable`` when the journal holds
    what the tick cannot read either.
    """
    from krellbot import run as kb_run
    from krellbot.run.reconcile import stop_fill_history

    truth = _paper_wallet_truth(home, venue)
    if truth is None or isinstance(truth, tuple):
        return truth
    try:
        started = _run_started_at(home, armed, venue=venue)
        missing = unexplained_buys(intents, truth.recent_fills, pair=armed.pair, since_ms=started * 1000)
        if not missing or missing <= stop_fill_history(home, kb_run._ownership_identity(armed, venue))[0]:
            return None
    except _JOURNAL_READ_ERRORS:
        return _JOURNAL_UNREADABLE
    return (
        CODE_OBLIGATIONS_UNAVAILABLE,
        "the paper wallet holds a buy of this run that neither its order history nor its journal shows",
    )


def _apply_would_lose_a_position(
    home: Path, armed: kb_config.ArmedPack, record: kb_config.ArmedPack, *, venue: str, bars: list[SimpleNamespace]
) -> tuple[str, str] | None:
    """A refusal when the tick would own less of the paper wallet under ``record`` than under ``armed``; else ``None``.

    The tick owns ``min(venue_base, max(journal, recognized))`` (``run.tick``).
    ``recognized`` is ``run._recognized_open_qty``: a stop resting under one of
    the run's own client order ids, which hash its version and the bar of the
    intent. It is how a tick still holds a position whose tick record was
    lost after its entry was sent: no later tick journals a signal entry's
    position, and the run's next check journals a scheduled buy's only from
    the paper wallet's receipt (``run._journal_unrecorded_installment``). A
    record of another version finds none of the old ids, so after such an
    apply the tick would own nothing, could buy again and would leave the
    first position to no run. That is refused with ``position_not_journaled``
    while the paper wallet holds such a position. A revision of the same
    version finds the same ids and applies.

    Both quantities are computed as the tick computes them, from the venue's
    paper wallet as it is on disk (stops it would fill at its next snapshot
    still rest), the journal and its stop fills, but over ``bars``: the bars
    of every Outbox intent of the strategy on the pair. Every bar of the
    tick's candles that names an order of the run is among them, and so are
    bars that have left its candles: once the bar of such an entry has left
    them, the tick finds its stop under neither version, and this still
    refuses until the stop no longer rests or the wallet no longer holds the
    position. Errors as ``_paper_wallet_truth``; ``journal_unreadable`` when
    the journal holds what the tick cannot read either. A wallet that is
    missing is an empty one, as the venue loads it.
    """
    from krellbot import run as kb_run
    from krellbot.run.reconcile import project_ownership

    if not bars:
        return None  # nothing was ever placed for the strategy on the pair: no order id to find
    truth = _paper_wallet_truth(home, venue)
    if truth is None or isinstance(truth, tuple):
        return truth

    orders = kb_run._snapshot_orders(truth)
    base, _quote = kb_run._base_quote(armed.pair)
    venue_base = kb_run._snapshot_balances(truth).get(base, Decimal(0))
    identity = kb_run._ownership_identity(armed, venue)
    try:
        _ids, stop_fill_qty = kb_run._stop_fills_for(home, identity, list(truth.recent_fills))
        attributable = project_ownership(home, identity).attributable_qty
    except _JOURNAL_READ_ERRORS:
        return _JOURNAL_UNREADABLE
    journal_qty = max(attributable - stop_fill_qty, Decimal(0))
    owned_now = min(venue_base, max(journal_qty, kb_run._recognized_open_qty(armed, venue, bars, orders)))
    owned_after = min(venue_base, max(journal_qty, kb_run._recognized_open_qty(record, venue, bars, orders)))
    if owned_after < owned_now:
        return (
            CODE_POSITION_NOT_JOURNALED,
            (
                "the paper wallet holds a position the run bought that its journal does not show; "
                "try again once that position is gone"
            ),
        )
    return None


def _apply_would_buy_again(
    home: Path, armed: kb_config.ArmedPack, record: kb_config.ArmedPack, *, venue: str, intents: StrategyIntents
) -> tuple[str, str] | None:
    """A refusal when the next tick could decide the bar of the run's last entry again under ``record``; else ``None``.

    The tick decides the latest bar of its candles unless the journal holds
    its own decision of that bar (``run._already_journaled``, which counts
    neither a reconciled outcome nor Close position's record), and the client
    order id of an entry hashes the version and the bar (``run.coid_for``).
    When the tick record of an entry is lost after the entry was sent, its
    bar has no decision on record, and once the position is gone without one
    (Close position records none, nor does a check whose own record is lost
    too), the next tick decides that bar again while it is still the latest
    of its candles. Under the version that bought on it, the Outbox holds
    that entry's id and sends no second order. Under another version the id
    is new, and the tick can buy again. So, checked after
    ``_apply_would_lose_a_position``, this refuses with
    ``entry_not_journaled`` while the Outbox does not hold ``record``'s
    entry id for that bar, the journal holds no decision of the bar, and it
    holds no decision of the run on a later bar
    (``_a_later_bar_is_journaled``). A revision of the same version applies.
    ``journal_unreadable`` when the journal holds what the tick cannot read
    either.

    A recurring plan's installment is such an entry: its order id hashes the
    version and the bar the same way. The switch gives the run a new arm
    number, which buys no installment while the run holds a position
    (``execution.recurring.inherits_position``), so, as for a v1 run, the
    bar could be bought again only once the position is gone.
    """
    from krellbot import run as kb_run

    bar = intents.last_entry_bar
    if bar is None:
        return None
    entry_coid = kb_run.coid_for(
        pack_id=record.pack_id,
        pack_version=record.pack_version,
        venue=venue,
        pair=record.pair,
        bar_ts=bar,
        intent="entry",
    )
    if entry_coid in intents.coids:
        return None
    try:
        if kb_run._already_journaled(home, armed.pack_id, bar, venue=venue, pair=armed.pair, require_readable=True):
            return None
        if _a_later_bar_is_journaled(home, armed.pack_id, bar, venue=venue, pair=armed.pair):
            return None
    except _JOURNAL_READ_ERRORS:
        return _JOURNAL_UNREADABLE
    return (
        CODE_ENTRY_NOT_JOURNALED,
        (
            "the check that sent the run's last entry is not in the journal, and under another version the next "
            "check could buy again on its bar; try again after the run's next check"
        ),
    )


def _a_later_bar_is_journaled(home: Path, pack_id: str, bar_ts: int, *, venue: str, pair: str) -> bool:
    """True when the journal holds the tick's decision of a bar after ``bar_ts`` for this run.

    Only a tick record of exactly this strategy, venue and pair counts, and
    only one ``run._already_journaled`` would count: neither a reconciled
    outcome, which names the bar of its intent, nor Close position's record.
    """
    from krellbot import journal as kb_journal
    from krellbot import run as kb_run

    for rec in kb_journal.read_records_lenient(home):
        if rec.get("kind") != "tick" or rec.get("pack") != pack_id or rec.get("venue") != venue:
            continue
        detail = rec.get("detail")
        if not isinstance(detail, dict) or detail.get("pair") != pair:
            continue
        if detail.get("reason") in (kb_run.RECONCILED_REASON, kb_run.CLOSE_REASON):
            continue
        recorded = rec.get("bar_ts")
        if isinstance(recorded, int) and not isinstance(recorded, bool) and recorded > bar_ts:
            return True
    return False


def _over_reserved_replacing(home: Path, armed: kb_config.ArmedPack, *, cap: Decimal) -> bool:
    """``reservations.would_over_reserve`` for an arm that replaces ``armed`` at its paper balance with ``cap``.

    The arm-time check's own terms and pool, with the replaced arm's own term
    (``_capital_commitment``, written as ``reserved_cash`` writes it) taken out,
    so the run's reservation is counted once: what a stop and a start of the
    run would check at the start.
    """
    cash = Decimal(str(armed.starting_cash))
    new_reservation = cash * Decimal(str(cap)) / Decimal(100)
    pool = reservations.paper_account_cash(home, new_starting_cash=cash)
    replaced = _capital_commitment(armed) or Decimal(0)
    return reservations.reserved_cash(home) - replaced + new_reservation > pool


def _now_seconds_default() -> float:
    return time.time()


def paper_entry_generation(home: Path) -> int | None:
    """Bind an entry request to the current unfrozen home generation."""
    from krellbot.application import live_gate

    state = live_gate.freeze_state(home)
    return None if state.engaged or live_gate.kill_state(home).engaged else state.generation


def venue_mode_refusal(home: Path, venue: str, mode: str) -> str | None:
    """Use the same set of runs as the tick, including managed paper exits."""
    other = "live" if mode == "paper" else "paper"
    unread = (
        "Krellbot cannot read the saved runs to verify paper and live modes. Check config.json before starting a run."
    )
    try:
        config = kb_config.load_config(home)
        if config.loaded is None or not isinstance(config.loaded.raw.get("armed", []), list):
            return unread
        if kb_config.unread_mode_conflict(config, venue, mode):
            return f"Krellbot cannot read a saved run that may conflict on {venue}. Check the saved runs or use another exchange."
        records = kb_config._tick_records(home, config)
    except (ArithmeticError, OSError, TypeError, ValueError, RecursionError):
        return unread
    for arm in records:
        if arm.venue != venue:
            continue
        if arm.mode not in ("paper", "live"):
            return f"Krellbot cannot identify the mode of a saved run on {venue}. Check config.json or use another exchange."
        if arm.mode == other:
            name = arm.pack_id or "without a pack ID"
            if arm.mode == "paper" and arm.entries_paused and kb_config.find_armed(config, venue, arm.pair) is None:
                return f"Wait for the managed paper exits for {name} on {venue} {arm.pair} to finish before starting a live run."
            return f"Stop the {other} run {name} on {venue} {arm.pair} before starting a {mode} run on this exchange, or use another exchange."
    return None


def _unread_market_pair(home: Path, pack_path: Path, venue: str) -> str | None:
    """The pack's pair on ``venue`` if an unread saved run holds that market, else None.

    ``reservations.would_over_reserve`` cannot value an unread paper run, so it
    refuses every new paper arm while one is saved. On the run's own market
    that refusal becomes ``already_armed``, as ``run.arm_pack`` answers there.
    An unread run in another mode never gets here: ``venue_mode_refusal``
    answers first.
    """
    try:
        pair = _resolve_pair(pack_path, venue)
        config = kb_config.load_config(home)
    except (ArithmeticError, AttributeError, OSError, TypeError, ValueError, RecursionError):
        return None
    return pair if pair and kb_config.unread_market(config, venue, pair) else None


class PaperService:
    """Single application-service boundary for paper commands."""

    def __init__(
        self,
        home: Path,
        *,
        clock: Callable[[], float] | None = None,
        last_close: Callable[[str, str], Decimal | None] | None = None,
        actor: str = ACTOR_PERSON,
        undoing_arm: str | None = None,
        entry_generation: int | None = None,
    ) -> None:
        """``last_close(venue, pair)`` is the last closed bar's close, or None when unknown.

        ``raise_stop`` refuses a stop at or above it. Without one, that check
        is skipped: nothing local records a close, and the venue fills such a
        stop on the next bar by its usual rules.

        ``actor`` is who gives this service's commands, as their receipts name
        them: ``person`` (the screen and the CLI), or an agent's label
        (``krell``, ``mcp:<client>``) when the command came through it.

        ``undoing_arm`` is set only by :meth:`for_undoing_arm`: then
        ``disarm`` removes an agent's new arm that must not stand, and its
        receipt says so instead of recording a stop.
        """
        self._home = Path(home)
        self._clock = clock or _now_seconds_default
        self._last_close = last_close
        self._actor = actor
        self._undoing_arm = undoing_arm
        self._entry_generation = entry_generation

    def _request_generation(self) -> int | None:
        current = paper_entry_generation(self._home)
        if self._entry_generation is not None and current != self._entry_generation:
            return None
        return current

    def for_undoing_arm(self, refusal_code: str) -> PaperService:
        """This service for undoing an agent's new arm that ``refusal_code`` refused.

        Its ``disarm`` removes the arm exactly as a stop does, but nobody gave
        a stop: the arm never ran. So it leaves one ``undo_arm`` receipt
        (code ``agent_arm_undone``, with the refusal's code) when it removed
        the arm, none when it removed nothing, and no stop receipt, so the
        ledger keeps no arm row for it and Paper runs no end time.
        """
        return PaperService(
            self._home, clock=self._clock, last_close=self._last_close, actor=self._actor, undoing_arm=refusal_code
        )

    @property
    def home(self) -> Path:
        return self._home

    # ---- arm -------------------------------------------------------------

    def arm(
        self,
        pack_path: Path,
        *,
        venue: str,
        mode: str,
        paper_balance: Decimal | None,
        correlation_id: str = "",
        requires_license: bool | None = None,
        daily_loss_limit_pct: Decimal | None = None,
        source_path: Path | None = None,
    ) -> CommandResultV1:
        """Arm a pack in paper mode, optionally with a daily loss limit.

        ``daily_loss_limit_pct`` (a percent of the paper balance in (0, 100],
        M28.31) is set on the new record in the same paper command
        transaction as the arm. If it cannot be set, the arm is rolled back
        and the result is ``loss_limit_not_applied``. ``None`` keeps the
        historic behaviour and config bytes.

        ``source_path`` is where ``pack_path``'s bytes were copied from when
        ``pack_path`` is a snapshot (agent arms arm an immutable copy of the
        pack they were checked against). License and pack-library
        classification then follow the source, exactly as an arm of the
        source path would. ``None`` means ``pack_path`` is the source.

        The service is the boundary; the engine's ``run.arm_pack``
        remains the single authority for live key checks, pack-shape
        validation, and the costmin check (so the existing live path
        and the existing engine guarantees are unchanged). Live typed
        ``LIVE`` confirmation is the workstation grant + ``skip_confirm``
        seam, not a CLI stdin prompt. For paper mode the service runs
        its own validation, then delegates to ``run.arm_pack`` with
        ``home=self._home`` so the persistence and the on-disk
        record are byte-identical to what the engine produces.

        Refuses a `mode=live` request before any config byte changes.
        """
        rev_before = _revision(self._home)

        if mode != "paper":
            return self._refusal(
                CODE_INVALID_REQUEST,
                "live arm is not handled by the paper service",
                correlation_id,
                rev_before,
            )

        from krellbot.application import user_policy as kb_user_policy

        policy = kb_user_policy.ensure_allowed(self._home, kb_user_policy.ACTION_PAPER_ARM)
        if not policy.ok:
            return self._refusal(
                CODE_USER_POLICY_DENIED,
                policy.message,
                correlation_id,
                rev_before,
            )

        generation = self._request_generation()
        if generation is None:
            return self._refusal(
                CODE_KILL_SWITCH_ENGAGED,
                "kill switch engaged; paper arm refused",
                correlation_id,
                rev_before,
            )

        if not _names_a_market(venue):
            return self._refusal(
                CODE_UNKNOWN_VENUE,
                f"unknown venue: {venue}",
                correlation_id,
                rev_before,
            )

        if paper_balance is None:
            return self._refusal(
                CODE_INVALID_BALANCE,
                "paper arm requires --paper-balance",
                correlation_id,
                rev_before,
            )
        if not paper_balance.is_finite():
            return self._refusal(CODE_INVALID_BALANCE, "paper-balance must be finite", correlation_id, rev_before)
        if paper_balance <= Decimal(0):
            return self._refusal(
                CODE_INVALID_BALANCE,
                "paper-balance must be positive",
                correlation_id,
                rev_before,
            )
        if daily_loss_limit_pct is not None and not valid_daily_loss_limit(daily_loss_limit_pct):
            return self._refusal(
                CODE_INVALID_LOSS_LIMIT,
                "daily loss limit must be a percent above 0 and at most 100",
                correlation_id,
                rev_before,
            )

        # Krell cards choose guidance by code. Changing pairs cannot resolve
        # this block. Keep the existing refusal contract for other callers.
        mode_code = CODE_VENUE_MODE_CONFLICT if self._actor == "krell" else CODE_ALREADY_ARMED
        conflict = venue_mode_refusal(self._home, venue, mode)
        if conflict:
            return self._refusal(mode_code, conflict, correlation_id, rev_before)

        try:
            cap = _resolve_cap(pack_path)
        except (OSError, json.JSONDecodeError, KeyError, ValueError, TypeError):
            cap = None

        if (
            cap is not None
            and cap > Decimal(0)
            and reservations.would_over_reserve(
                self._home,
                new_starting_cash=paper_balance,
                new_cap=cap,
            )
        ):
            held = _unread_market_pair(self._home, pack_path, venue)
            if held is not None:
                return self._refusal(CODE_ALREADY_ARMED, f"already armed: {venue} {held}", correlation_id, rev_before)
            return self._refusal(
                CODE_OVER_RESERVED,
                "combined paper reservation would exceed account cash",
                correlation_id,
                rev_before,
            )

        # Delegate the actual arm to ``run.arm_pack`` so the existing
        # engine guarantees (pack-shape validation, costmin check,
        # costmin refusal) and the on-disk record stay identical.
        # We pass ``home=self._home`` so persistence lands in the
        # supplied home, not in whatever ``KRELLBOT_HOME`` happens to
        # be at process start.
        from krellbot import run as kb_run

        if requires_license is None and source_path is not None:
            # A snapshot lives outside packs/catalog/; the source decides,
            # exactly as run.arm_pack would decide for the source path.
            requires_license = pack_requires_license(self._home, source_path)

        gate_refused = False

        def arm_pack() -> int:
            from krellbot.application import live_gate

            nonlocal gate_refused
            try:
                return kb_run.arm_pack(
                    pack_path,
                    venue=venue,
                    mode=mode,
                    paper_balance=paper_balance,
                    requires_license=requires_license,
                    freeze_generation=generation,
                    home=self._home,
                )
            except live_gate.EntryFrozen:
                gate_refused = True
                return 1

        if daily_loss_limit_pct is None:
            rc = arm_pack()
        else:
            limited = self._arm_with_loss_limit(
                arm_pack,
                pack_path=pack_path,
                venue=venue,
                pct=daily_loss_limit_pct,
                correlation_id=correlation_id,
                rev_before=rev_before,
            )
            if isinstance(limited, CommandResultV1):
                return limited
            rc = limited

        rev_after = _revision(self._home)

        if rc == 0:
            # Build the typed message from the on-disk record when one
            # is present (the production path). The record MAY be
            # absent in tests that monkeypatch ``run.arm_pack`` with a
            # spy that returns 0 without persisting — the service still
            # trusts the rc and emits a typed success result.
            config = kb_config.load_config(self._home)
            pair = _resolve_pair(pack_path, venue)
            armed = kb_config.find_armed(config, venue, pair) if pair else None
            if armed is not None:
                message = f"armed {armed.pack_id} {armed.pack_version} on {venue} {armed.pair}"
            else:
                message = f"armed {venue} {pair or '?'}"
            # Library packs (under <home>/packs/) get a deployed sidecar
            # so the pack-library classifier matches the arm flow. Use
            # the armed record's pack_id (never open the caller path).
            if armed is not None and isinstance(armed.pack_id, str) and armed.pack_id:
                from krellbot.application import pack_library as pack_library_app

                if pack_library_app.is_library_pack_path(source_path if source_path is not None else pack_path):
                    try:
                        pack_library_app.mark_deployed(
                            self._home,
                            armed.pack_id,
                            now=int(self._clock()),
                        )
                    except pack_library_app.InstallRefused:
                        pass
            return CommandResultV1(
                schema_version=SCHEMA_VERSION,
                correlation_id=correlation_id,
                code=CODE_ARMED,
                ok=True,
                message=message,
                effect="changed",
                revision_before=rev_before,
                revision_after=rev_after,
            )
        if rc == 1:
            if gate_refused:
                return self._refusal(CODE_KILL_SWITCH_ENGAGED, "entry freeze changed", correlation_id, rev_before)
            conflict = venue_mode_refusal(self._home, venue, mode)
            if conflict:
                return self._refusal(mode_code, conflict, correlation_id, rev_before)
            # State refusal. Distinguish already-armed from costmin by
            # inspecting the current config (costmin leaves no record;
            # already-armed leaves the record unchanged).
            pair = _resolve_pair(pack_path, venue)
            config = kb_config.load_config(self._home)
            armed = kb_config.find_armed(config, venue, pair)
            if armed is not None or kb_config.unread_market(config, venue, pair):
                return self._refusal(
                    CODE_ALREADY_ARMED,
                    f"already armed: {venue} {pair}",
                    correlation_id,
                    rev_before,
                )
            if any(a.venue == venue and a.pair == pair for a in kb_config.tick_records(self._home)):
                return self._refusal(
                    CODE_ALREADY_ARMED,
                    f"{venue} {pair} still has managed paper exits. Start the original strategy or wait until flat.",
                    correlation_id,
                    rev_before,
                )
            return self._refusal(
                CODE_MINIMUM_NOT_MET,
                "cap cannot meet the pair minimum",
                correlation_id,
                rev_before,
            )
        # rc == 2: invalid input — pack shape / venue / balance. The
        # service has already enforced the balance branch; anything
        # reaching this return is pack-shape. ``rev_after == rev_before``
        # proves no byte changed. Classify to a specific code so the
        # adapter can render the right reason.
        code, msg = _classify_invalid_input(pack_path, venue)
        return self._refusal(code, msg, correlation_id, rev_before)

    def _arm_with_loss_limit(
        self,
        arm_pack: Callable[[], int],
        *,
        pack_path: Path,
        venue: str,
        pct: Decimal,
        correlation_id: str,
        rev_before: str | None,
    ) -> int | CommandResultV1:
        """Arm and set the daily loss limit under the paper command lock.

        No stop, pause, resume or limit command can land between the two
        writes. ``run.arm_pack`` writes the record itself, so the limit is a
        second write. The new record is found by identity (this venue, a key
        not armed before, and this ``pack_path``), never by pair alone. If
        the limit cannot be set, that record is removed again and
        ``loss_limit_not_applied`` is returned; if it cannot even be found,
        ``loss_limit_rollback_failed`` (never a success). Returns
        ``arm_pack``'s code otherwise.
        """
        with kb_config._paper_command_transaction(self._home) as acquired:
            if not acquired:
                return self._refusal(
                    CODE_CONFIG_BUSY,
                    "another paper command is updating config",
                    correlation_id,
                    rev_before,
                )
            existed = kb_config.config_path(self._home).exists()
            before = arm_keys(kb_config.load_config(self._home))
            rc = arm_pack()
            if rc != 0:
                return rc
            try:
                applied = _apply_loss_limit_to_new_arm(
                    self._home, venue=venue, pack_path=pack_path, before=before, pct=pct
                )
            except OSError:
                applied = False
            if applied:
                return rc
            removed = _drop_new_arm(self._home, venue=venue, pack_path=pack_path, before=before, existed=existed)
        if removed:
            code = CODE_LOSS_LIMIT_NOT_APPLIED
            message = "the daily loss limit could not be set, so the arm was rolled back"
        else:
            code = CODE_LOSS_LIMIT_ROLLBACK_FAILED
            message = (
                "the daily loss limit could not be set and the new arm could not be found to roll it back; "
                "an arm on this venue may be running without it"
            )
        return CommandResultV1(
            schema_version=SCHEMA_VERSION,
            correlation_id=correlation_id,
            code=code,
            ok=False,
            message=message,
            effect="refused",
            revision_before=rev_before,
            revision_after=_revision(self._home),
        )

    # ---- apply a revision ------------------------------------------------

    def apply_revision(
        self,
        pack_path: Path,
        *,
        venue: str,
        pair: str,
        running_revision_id: str,
        expected_revision_id: str | None = None,
        correlation_id: str = "",
    ) -> CommandResultV1:
        """Switch the paper run on ``venue`` ``pair`` to the revision at ``pack_path``, in one step.

        A stop of the run and a start of the same venue and pair with the new
        revision, saved as one config write while this service holds the
        paper command lock and then the venue's tick lock: no other paper
        command and no tick on the venue runs meanwhile, and ``config.json``
        holds the run that was or the new one, never neither or both. The
        lock order is ``raise_stop``'s, and the tick lock is never waited for.

        The workstation supplies ``expected_revision_id``, the digest of the
        target it showed. Check it again under the locks and use those same
        bytes for both the arm terms and the recorded hash.

        ``running_revision_id`` is the revision the person compared the new
        one with (the ``pack_sha256`` the run's record held then). Only that
        revision is replaced: a run switched to another one since then (by
        another tab, an agent or a stop and a start) is refused, so a
        confirmed diff is never applied over a revision nobody compared.

        The new record is the one an arm of ``pack_path`` makes
        (``run.armed_record``: path, hash, version, cap and stop, a new arm
        time from the clock and a new arm number), carrying the run's own
        state: the quantity it owns, its paper balance, a pause on new buys,
        an operator close's hold and its daily loss limit. Paid identity also carries
        over when the new bytes have the same canonical receipt identity. A version waiting
        on the old record is dropped, as a stop drops it. The position, the
        owned quantity and the resting stop the journal records belong to the
        strategy, venue, pair and mode (``run.reconcile.OwnershipIdentity``),
        never to a version, so they stay the run's. A position the journal
        does not record (its tick record was lost after the entry was sent)
        is found by the tick only through its stop's client order id, which
        hashes the version: an apply that would lose it is refused
        (``_apply_would_lose_a_position``). So is one while no check of the
        run is on record for the bar of its last entry or a later bar: the
        next tick could decide that bar again under the new version's order
        ids (``_apply_would_buy_again``). The switch sends, places and
        cancels no order and changes no wallet: the next tick does what a
        re-armed run does, and never lowers a resting stop. A recurring
        plan's installment budget belongs to the arm number, so it is not
        carried: the new arm starts a new budget, and only from a flat
        position. While the run holds what it bought before the switch, it
        buys no installment (``execution.recurring.inherits_position``), as a
        re-armed run holding a position buys nothing, and its exits and stop
        run as before. The next check journals a last installment whose tick
        record was lost from the old arm's receipt
        (``run._journal_unrecorded_installment``).

        Refuses, changing no config byte and leaving no receipt: with
        ``unknown_venue`` before any lock; ``config_busy`` and
        ``tick_running`` when a lock is held; then ``not_armed``,
        ``stored_mode_not_paper`` (a live run keeps its human arm),
        ``running_revision_changed`` (the run no longer uses the revision
        it was compared with), the arm's own checks
        (``user_policy_denied``, whose own refusal record the policy
        journals; ``kill_switch_engaged``; the pack checks of
        ``run.arm_terms_from_pack`` on the bytes read from the revision's
        file, as ``arm`` classifies them: ``invalid_request`` for a file that
        cannot be read as a regular file of at most ``MAX_REVISION_BYTES``,
        ``invalid_pack`` (also when the bytes do not hash to
        ``expected_revision_id`` or change before the save),
        ``legacy_pack_not_runnable``, ``pack_has_no_market``),
        ``different_strategy``, ``running_pack_unreadable`` (the revision the
        run uses cannot be read, or is no longer the one its record names),
        ``revision_already_running``,
        ``markets_changed`` and ``timeframe_changed`` (those take a stop and
        a start), ``obligations_unavailable`` and ``unresolved_order`` (an
        order on the venue whose outcome is not known holds entries until
        the person resolves it in Operations: the apply never resolves,
        retires or resends it), ``position_not_journaled`` (while the paper
        wallet holds a position the run bought that its journal does not
        show; no tick journals such a position, except a scheduled buy's,
        which the run's next check journals from the paper wallet's receipt),
        ``paper_wallet_unreadable``,
        ``journal_unreadable``, ``entry_not_journaled`` (until the journal
        holds a check of the run on the bar of its last entry or on a later
        one), and the arm's cash checks
        (``invalid_balance``; ``over_reserved``, counting the replaced run's
        reservation once; ``minimum_not_met``). A save another writer's arm
        conflicts with is ``config_busy``. An applied revision leaves one
        ``apply_revision`` receipt naming the arm it replaced and the new one.
        """
        if not _names_a_market(venue):
            # The venue names the tick lock's file, so nothing is opened for an unknown one.
            return self._refusal(CODE_UNKNOWN_VENUE, f"unknown venue: {venue}", correlation_id, _revision(self._home))
        with kb_config._paper_command_transaction(self._home) as acquired:
            if not acquired:
                return self._refusal(CODE_CONFIG_BUSY, _BUSY_MESSAGE, correlation_id, _revision(self._home))
            from krellbot.run.lock import TickLock

            lock = TickLock(self._home, venue)
            if not lock.acquire():
                return self._refusal(CODE_TICK_RUNNING, _TICK_RUNNING, correlation_id, _revision(self._home))
            try:
                return self._apply_revision_locked(
                    Path(pack_path),
                    venue=venue,
                    pair=pair,
                    running_revision_id=running_revision_id,
                    expected_revision_id=expected_revision_id,
                    correlation_id=correlation_id,
                )
            finally:
                lock.release()

    def _apply_revision_locked(
        self,
        pack_path: Path,
        *,
        venue: str,
        pair: str,
        running_revision_id: str,
        expected_revision_id: str | None,
        correlation_id: str,
    ) -> CommandResultV1:
        """``apply_revision`` under the paper command lock and the venue's tick lock: check, then one save."""
        from krellbot import run as kb_run
        from krellbot.application import live_gate as kb_live_gate
        from krellbot.application import user_policy as kb_user_policy
        from krellbot.execution import obligations as kb_obligations

        rev_before = _revision(self._home)

        def refuse(code: str, message: str) -> CommandResultV1:
            return self._refusal(code, message, correlation_id, rev_before)

        config = kb_config.load_config(self._home)
        armed = kb_config.find_armed(config, venue, pair)
        if armed is None:
            if kb_config.unread_paper_balance(config, venue, pair):
                return refuse(CODE_INVALID_BALANCE, "this run records no positive paper balance")
            return refuse(CODE_NOT_ARMED, f"not armed: {venue} {pair}")
        # F01: the stored record's mode decides. Live authority stays with the human arm.
        if armed.mode != "paper":
            return refuse(
                CODE_STORED_MODE_NOT_PAPER,
                f"stored mode is {armed.mode!r}; paper service only mutates paper targets",
            )
        # Only the revision the person compared with is replaced, never one the run switched to since.
        if armed.pack_sha256 != running_revision_id:
            return refuse(
                CODE_RUNNING_REVISION_CHANGED,
                "the run no longer uses the revision it was compared with; nothing was applied",
            )

        # The arm's own checks, as ``arm`` and ``run.arm_pack`` make them.
        policy = kb_user_policy.ensure_allowed(self._home, kb_user_policy.ACTION_PAPER_ARM, clock=self._clock)
        if not policy.ok:
            return refuse(CODE_USER_POLICY_DENIED, policy.message)
        if kb_live_gate.kill_state(self._home).engaged:
            return refuse(CODE_KILL_SWITCH_ENGAGED, "kill switch engaged; paper arm refused")
        raw = _read_regular_file(pack_path, MAX_REVISION_BYTES)
        if raw is None:
            return refuse(CODE_INVALID_REQUEST, "the saved revision cannot be read")
        if expected_revision_id is not None and hashlib.sha256(raw).hexdigest() != expected_revision_id:
            return refuse(CODE_INVALID_PACK, "the saved revision has changed")
        try:
            pack = json.loads(raw.decode("utf-8"))
        except (ValueError, RecursionError):
            return refuse(CODE_INVALID_PACK, "pack JSON parse error")
        terms = kb_run.arm_terms_from_pack(pack, venue=venue, mode="paper")
        if isinstance(terms, int):
            return refuse(*_classify_invalid_pack(pack, venue))
        record = kb_run.armed_record(
            pack_path,
            terms,
            venue=armed.venue,
            mode="paper",
            paper_balance=armed.starting_cash,
            requires_license=kb_catalog.requires_license_for(pack_path, self._home),
            armed_at_ts=int(self._clock()),
            pack_bytes=raw,
            home=self._home,
        )

        # What the run is: its strategy (the ownership identity), the revision it
        # uses, and the markets and timeframe its ticks read.
        if record.pack_id != armed.pack_id:
            return refuse(CODE_DIFFERENT_STRATEGY, "the revision is another strategy's; a run keeps its strategy")
        running = _running_pack(armed)
        if running is None:
            return refuse(CODE_RUNNING_PACK_UNREADABLE, "the revision this run uses cannot be read or verified")
        if record.pack_sha256 == armed.pack_sha256:
            return refuse(CODE_REVISION_ALREADY_RUNNING, "this run already uses that revision")
        if terms.pack.get("markets") != running.get("markets") or record.pair != armed.pair:
            return refuse(CODE_MARKETS_CHANGED, "the revision changes the markets; stop the run and start it again")
        if terms.pack.get("timeframe") != running.get("timeframe"):
            return refuse(CODE_TIMEFRAME_CHANGED, "the revision changes the timeframe; stop the run and start it again")

        # An order on the venue whose outcome is not known holds new entries,
        # as the tick holds them. Only the person resolves it, in Operations.
        obligations = kb_obligations.read_obligations(self._home)
        if not obligations.available:
            return refuse(CODE_OBLIGATIONS_UNAVAILABLE, "unresolved orders cannot be read right now")
        if obligations.blocks_entries(venue=venue, mode="paper"):
            return refuse(CODE_UNRESOLVED_ORDER, "an order on this venue has no known outcome; resolve it first")
        intents = _strategy_intents(self._home, pack_id=armed.pack_id, pair=armed.pair, venue=venue)
        if intents is None:
            return refuse(CODE_OBLIGATIONS_UNAVAILABLE, "unresolved orders cannot be read right now")
        # A buy of the run whose bar no record shows could be bought again under the new version's ids.
        missing = _apply_finds_a_buy_its_history_misses(self._home, armed, venue=venue, intents=intents)
        if missing is not None:
            return refuse(*missing)
        # A position only the running version's order ids find stays with that version.
        lost = _apply_would_lose_a_position(self._home, armed, record, venue=venue, bars=intents.bars)
        if lost is not None:
            return refuse(*lost)
        # A bar the next tick would decide again under the new version's order ids is not switched.
        again = _apply_would_buy_again(self._home, armed, record, venue=venue, intents=intents)
        if again is not None:
            return refuse(*again)

        cash = armed.starting_cash
        if cash is None or not cash.is_finite() or cash <= 0:
            return refuse(CODE_INVALID_BALANCE, "this run records no positive paper balance")
        if terms.cap > 0 and _over_reserved_replacing(self._home, armed, cap=terms.cap):
            return refuse(CODE_OVER_RESERVED, "combined paper reservation would exceed account cash")
        short = kb_run.paper_cash_refusal(cash, terms.cap)
        if short is not None:
            if short == 1:
                return refuse(CODE_MINIMUM_NOT_MET, "cap cannot meet the pair minimum")
            return refuse(CODE_INVALID_BALANCE, "this run records no positive paper balance")

        # The run's own state carries over; the run identity (arm time and number) is new.
        from krellbot.application.entitlements import paid_pack_identity

        same_paid_revision = False
        if armed.requires_license:
            previous_identity = paid_pack_identity(running)
            same_paid_revision = previous_identity is not None and previous_identity == paid_pack_identity(pack)
        record = dataclasses.replace(
            record,
            owned_qty=armed.owned_qty,
            requires_license=record.requires_license or same_paid_revision,
            entries_paused=armed.entries_paused,
            closed_by_operator_at=armed.closed_by_operator_at,
            daily_loss_limit_pct=armed.daily_loss_limit_pct,
        )
        # The ownership and reservation checks can take time. A file changed
        # in the meantime would make the next tick read a different strategy.
        if _running_pack(armed) is None:
            return refuse(CODE_RUNNING_PACK_UNREADABLE, "the revision this run uses cannot be verified")
        if _read_regular_file(pack_path, MAX_REVISION_BYTES) != raw:
            return refuse(CODE_INVALID_PACK, "the saved revision has changed")
        config.armed = [record if a is armed else a for a in config.armed]
        try:
            kb_config.save_config(self._home, config)
        except kb_config.ConfigConflict:
            return refuse(CODE_CONFIG_BUSY, "another writer changed this run meanwhile; nothing was applied")
        # Inside the locks, as the stop's: receipts land in the order the changes did.
        self._command_receipt(
            COMMAND_APPLY_REVISION,
            venue,
            pair,
            armed,
            outcome=OUTCOME_APPLIED,
            code=CODE_REVISION_APPLIED,
            values={
                "armed_at_ts": int(armed.armed_at_ts),
                "pack_version": armed.pack_version or None,
                "to_armed_at_ts": int(record.armed_at_ts),
                "to_pack_version": record.pack_version or None,
            },
        )
        return CommandResultV1(
            schema_version=SCHEMA_VERSION,
            correlation_id=correlation_id,
            code=CODE_REVISION_APPLIED,
            ok=True,
            message=f"applied {record.pack_id} {record.pack_version} on {venue} {record.pair}",
            effect="changed",
            revision_before=rev_before,
            revision_after=_revision(self._home),
        )

    # ---- disarm ----------------------------------------------------------

    def disarm(self, *, venue: str, pair: str, correlation_id: str = "") -> CommandResultV1:
        rev_before = _revision(self._home)

        if not _names_a_market(venue):
            return self._refusal(
                CODE_UNKNOWN_VENUE,
                f"unknown venue: {venue}",
                correlation_id,
                rev_before,
            )

        def refuse(code: str, message: str, armed: kb_config.ArmedPack | None) -> CommandResultV1:
            # An undo that removed nothing undid nothing; the agent's audit says the cleanup failed.
            if self._undoing_arm is None:
                self._command_receipt(
                    COMMAND_DISARM, venue, pair, armed, outcome=OUTCOME_REFUSED, code=code, values=_NO_ARM_ENDED
                )
            return self._refusal(code, message, correlation_id, rev_before)

        # The paper command lock, as pause, resume and raise-stop take it: the
        # record is read and removed in one step that no other command and
        # no tick's end-of-tick save can interleave with.
        with kb_config._paper_command_transaction(self._home) as acquired:
            if not acquired:
                return refuse(CODE_INVALID_REQUEST, _BUSY_MESSAGE, self._stored(venue, pair))
            config = kb_config.load_config(self._home)
            armed = kb_config.find_armed(config, venue, pair)
            if armed is None:
                return refuse(CODE_NOT_ARMED, f"not armed: {venue} {pair}", None)

            # Disarm removes every record on this market. Check each one's
            # mode before changing config, including duplicate stored records.
            nonpaper = next(
                (a for a in config.armed if a.venue == venue and a.pair == pair and a.mode != "paper"),
                None,
            )
            if nonpaper is not None:
                return refuse(
                    CODE_STORED_MODE_NOT_PAPER,
                    f"stored mode is {nonpaper.mode!r}; paper service only mutates paper targets",
                    nonpaper,
                )

            disarmed_pack_id = armed.pack_id
            config.retiring = armed
            config.armed = [a for a in config.armed if not (a.venue == venue and a.pair == pair)]
            try:
                kb_config.save_config(self._home, config)
            except kb_config.ConfigConflict as exc:
                return refuse(CODE_INVALID_REQUEST, str(exc), armed)
            # Receipts land inside the lock, in the order the changes did.
            if self._undoing_arm is not None:
                # Not a stop: an agent's arm that must not stand, removed again. Never an arm row or an end time.
                refused = self._undoing_arm if _REFUSAL_CODE.fullmatch(self._undoing_arm) else None
                self._command_receipt(
                    COMMAND_UNDO_ARM,
                    venue,
                    pair,
                    armed,
                    outcome=OUTCOME_APPLIED,
                    code=CODE_AGENT_ARM_UNDONE,
                    values={"refusal_code": refused},
                )
            else:
                # The stop names the arm it ended, so the ledger keeps that arm's row.
                self._command_receipt(
                    COMMAND_DISARM,
                    venue,
                    pair,
                    armed,
                    outcome=OUTCOME_APPLIED,
                    code=CODE_DISARMED,
                    values={"armed_at_ts": int(armed.armed_at_ts), "pack_version": armed.pack_version or None},
                )

            # Still-armed copies of the same pack keep the deployed marker;
            # only demote when this pack_id is no longer armed anywhere.
            still_armed = any(a.pack_id == disarmed_pack_id for a in config.armed)
            if not still_armed and isinstance(disarmed_pack_id, str) and disarmed_pack_id:
                from krellbot.application import pack_library as pack_library_app

                pack_library_app.demote_deployed_to_configured(
                    self._home,
                    disarmed_pack_id,
                    now=int(self._clock()),
                )

        rev_after = _revision(self._home)

        return CommandResultV1(
            schema_version=SCHEMA_VERSION,
            correlation_id=correlation_id,
            code=CODE_DISARMED,
            ok=True,
            message=f"disarmed {venue} {pair}",
            effect="changed",
            revision_before=rev_before,
            revision_after=rev_after,
        )

    # ---- pause / resume --------------------------------------------------

    def pause_entries(self, *, venue: str, pair: str, correlation_id: str = "") -> CommandResultV1:
        return self._set_entries_paused(venue=venue, pair=pair, paused=True, correlation_id=correlation_id)

    def resume_entries(self, *, venue: str, pair: str, correlation_id: str = "") -> CommandResultV1:
        return self._set_entries_paused(venue=venue, pair=pair, paused=False, correlation_id=correlation_id)

    def _set_entries_paused(self, *, venue: str, pair: str, paused: bool, correlation_id: str) -> CommandResultV1:
        command = COMMAND_PAUSE_ENTRIES if paused else COMMAND_RESUME_ENTRIES
        generation = None if paused else self._request_generation()
        with kb_config._paper_command_transaction(self._home) as acquired:
            if not acquired:
                stored = self._stored(venue, pair)
                self._command_receipt(command, venue, pair, stored, outcome=OUTCOME_REFUSED, code=CODE_INVALID_REQUEST)
                return self._refusal(
                    CODE_INVALID_REQUEST,
                    _BUSY_MESSAGE,
                    correlation_id,
                    _revision(self._home),
                )
            return self._set_entries_paused_locked(
                venue=venue, pair=pair, paused=paused, correlation_id=correlation_id, generation=generation
            )

    def _set_entries_paused_locked(
        self, *, venue: str, pair: str, paused: bool, correlation_id: str, generation: int | None
    ) -> CommandResultV1:
        from krellbot.application import live_gate

        rev_before = _revision(self._home)
        command = COMMAND_PAUSE_ENTRIES if paused else COMMAND_RESUME_ENTRIES

        if not _names_a_market(venue):
            return self._refusal(
                CODE_UNKNOWN_VENUE,
                f"unknown venue: {venue}",
                correlation_id,
                rev_before,
            )

        def refuse(code: str, message: str, armed: kb_config.ArmedPack | None) -> CommandResultV1:
            self._command_receipt(command, venue, pair, armed, outcome=OUTCOME_REFUSED, code=code)
            return self._refusal(code, message, correlation_id, rev_before)

        config = kb_config.load_config(self._home)
        armed = kb_config.find_armed(config, venue, pair)
        if armed is None:
            return refuse(CODE_NOT_ARMED, f"not armed: {venue} {pair}", None)

        # F01: refuse before any byte change. The caller payload does not
        # override the stored-mode check.
        if armed.mode != "paper":
            return refuse(
                CODE_STORED_MODE_NOT_PAPER,
                f"stored mode is {armed.mode!r}; paper service only mutates paper targets",
                armed,
            )

        from krellbot.domain.paper_actions import spot_state, transition

        if transition(spot_state(armed), "pause" if paused else "resume", frozen=generation is None) is None:
            return refuse(CODE_KILL_SWITCH_ENGAGED, "new entries are frozen", armed)

        # Resume also lifts an operator close's entry hold
        # (``closed_by_operator_at``, ``run.close_position``): on a paper arm
        # it is the same operator hold as a pause. Pause leaves it as it is.
        closed = armed.closed_by_operator_at is not None
        if armed.entries_paused == paused and (paused or not closed):
            if paused:
                code, msg = CODE_ALREADY_PAUSED, f"already paused: {venue} {pair}"
            else:
                code, msg = CODE_ALREADY_RESUMED, f"already resumed: {venue} {pair}"
            # A command that changed nothing says so.
            self._command_receipt(command, venue, pair, armed, outcome=OUTCOME_UNCHANGED, code=code)
            return CommandResultV1(
                schema_version=SCHEMA_VERSION,
                correlation_id=correlation_id,
                code=code,
                ok=True,
                message=msg,
                effect="unchanged",
                revision_before=rev_before,
                revision_after=rev_before,
            )

        armed.entries_paused = paused
        if paused:
            config.holding_entries = True
            try:
                kb_config.save_config(self._home, config)
            except kb_config.ConfigConflict as exc:
                return refuse(CODE_INVALID_REQUEST, str(exc), armed)
        else:
            try:
                with live_gate.entry_commit(self._home, generation):
                    # Releasing a pause or close permits fresh decisions only.
                    armed.hold_generation += 1
                    armed.closed_by_operator_at = None
                    kb_config.save_config(self._home, config)
            except live_gate.EntryFrozen:
                return refuse(CODE_KILL_SWITCH_ENGAGED, "entry freeze changed", armed)
        rev_after = _revision(self._home)

        if paused:
            code, msg = CODE_ENTRIES_PAUSED, f"entries paused: {venue} {pair}"
        else:
            code, msg = CODE_ENTRIES_RESUMED, f"entries resumed: {venue} {pair}"
        self._command_receipt(command, venue, pair, armed, outcome=OUTCOME_APPLIED, code=code)

        return CommandResultV1(
            schema_version=SCHEMA_VERSION,
            correlation_id=correlation_id,
            code=code,
            ok=True,
            message=msg,
            effect="changed",
            revision_before=rev_before,
            revision_after=rev_after,
        )

    # ---- raise stop ------------------------------------------------------

    def raise_stop(
        self,
        *,
        venue: str,
        pair: str,
        new_stop: Decimal,
        correlation_id: str = "",
    ) -> CommandResultV1:
        with kb_config._paper_command_transaction(self._home) as acquired:
            if not acquired:
                self._command_receipt(
                    COMMAND_RAISE_STOP,
                    venue,
                    pair,
                    self._stored(venue, pair),
                    outcome=OUTCOME_REFUSED,
                    code=CODE_INVALID_REQUEST,
                    values={"from": None, "to": _stop_text(new_stop) if isinstance(new_stop, Decimal) else None},
                )
                return self._refusal(
                    CODE_INVALID_REQUEST,
                    _BUSY_MESSAGE,
                    correlation_id,
                    _revision(self._home),
                )
            return self._raise_stop_locked(venue=venue, pair=pair, new_stop=new_stop, correlation_id=correlation_id)

    def _raise_stop_locked(
        self,
        *,
        venue: str,
        pair: str,
        new_stop: Decimal,
        correlation_id: str,
    ) -> CommandResultV1:
        """Move the run's resting paper stop up to ``new_stop``, or refuse with no config or wallet byte changed.

        Checks, in order: armed and paper; a position and a resting stop of
        the run's own; above that stop; below the last closed bar's close when
        one is known. Config is never written: ``armed.stop`` keeps the pack's
        stop setting, so both revisions stay equal. Every outcome after the
        venue check leaves one receipt.
        """
        rev_before = _revision(self._home)

        if not _names_a_market(venue):
            return self._refusal(
                CODE_UNKNOWN_VENUE,
                f"unknown venue: {venue}",
                correlation_id,
                rev_before,
            )

        config = kb_config.load_config(self._home)
        armed = kb_config.find_armed(config, venue, pair)
        # From here on, a file or lock name only ever comes from the stored
        # record's venue, once it is a plain paper wallet name.
        if armed is not None and not _PAPER_WALLET_VENUE.fullmatch(armed.venue):
            return self._refusal(CODE_UNKNOWN_VENUE, f"unknown venue: {venue}", correlation_id, rev_before)

        def refuse(code: str, message: str, *, current: str | None = None, to: str | None) -> CommandResultV1:
            market = (armed.venue, armed.pair) if armed is not None else (venue, pair)
            self._raise_stop_receipt(*market, armed, current=current, to=to, outcome="refused", code=code)
            return self._refusal(code, message, correlation_id, rev_before)

        requested = _stop_text(new_stop)
        if armed is None:
            return refuse(CODE_NOT_ARMED, f"not armed: {venue} {pair}", to=requested)

        # F01: refuse before any byte change or wallet read. The caller payload
        # does not override the stored-mode check, and a live arm's raise
        # stays on the live path.
        if armed.mode != "paper":
            return refuse(
                CODE_STORED_MODE_NOT_PAPER,
                f"stored mode is {armed.mode!r}; paper service only mutates paper targets",
                to=requested,
            )

        if not new_stop.is_finite():
            return refuse(CODE_INVALID_STOP, "new stop must be finite", to=requested)
        if new_stop <= 0:
            return refuse(CODE_INVALID_STOP, "The new stop must be above 0.", to=requested)

        # A run that never ticked has no wallet, and so nothing to raise; it
        # takes no venue lock either.
        if not (self._home / "run" / f"paper-{armed.venue}.json").is_file():
            return refuse(CODE_NO_RESTING_STOP, _NO_RESTING_STOP, to=requested)

        # The venue's tick lock: no tick reads or writes the wallet meanwhile.
        from krellbot.run.lock import TickLock

        lock = TickLock(self._home, armed.venue)
        if not lock.acquire():
            return refuse(CODE_TICK_RUNNING, _TICK_RUNNING, to=requested)
        try:
            return self._raise_run_stop(armed, new_stop, refuse=refuse, correlation_id=correlation_id, rev=rev_before)
        finally:
            lock.release()

    def _raise_run_stop(
        self,
        armed: kb_config.ArmedPack,
        new_stop: Decimal,
        *,
        refuse: Callable[..., CommandResultV1],
        correlation_id: str,
        rev: str | None,
    ) -> CommandResultV1:
        """The raise under the venue's tick lock: find the run's own stop, check, move it, read it back."""
        venue, pair = armed.venue, armed.pair
        requested = _stop_text(new_stop)

        # The run's own stop: the one the wallet rests under an order coid the
        # run journaled (as Paper status reads a stopped run's), with a
        # position the strategy owns behind it.
        ticks = _paper_run_ticks(self._home, armed)
        state = _read_paper_wallet(self._home, venue)
        held = _left_in_place(state, venue=venue, pair=pair, ticks=ticks)
        own = _own_resting_stop(state, pair=pair, order_coids=_journaled_order_coids(ticks))
        if held is None or own is None or own[1] is None:
            return refuse(CODE_NO_RESTING_STOP, _NO_RESTING_STOP, to=requested)
        coid, current = own
        current_text = format(current, "f")
        not_moved = f"The stop didn't move. It is still {current_text}."
        # The paper venue checks only the first stop resting on a pair. Behind
        # another run's stop, a raised stop would never fire, so say so.
        if _first_resting_stop_coid(state, pair=pair) != coid:
            return refuse(CODE_STOP_NOT_APPLIED, _NOT_CHECKED_FIRST, current=current_text, to=requested)

        provider = _paper_rules_provider(self._home, venue, clock=self._clock)
        try:
            rules = provider(pair)
            decimals = rules.price_decimals
        except (InstrumentMetadataError, ValueError):
            return refuse(CODE_STOP_NOT_APPLIED, not_moved, current=current_text, to=requested)
        # Rounded down to the pair's price step, as the venue rests a stop: a
        # registered public market's own step, which no decimal count gives.
        try:
            if isinstance(rules, PublicRules):
                price = rules.price(new_stop)
            else:
                price = (
                    new_stop.quantize(Decimal(1).scaleb(-decimals), rounding=ROUND_DOWN) if decimals >= 0 else new_stop
                )
        except (InvalidOperation, ValueError):
            return refuse(CODE_INVALID_STOP, "The new stop is too large.", current=current_text, to=requested)
        to = format(price, "f")
        if price <= current:
            return refuse(
                CODE_INVALID_STOP,
                f"The new stop must be above the current stop, {current_text}.",
                current=current_text,
                to=to,
            )
        close = self._last_close(venue, pair) if self._last_close is not None else None
        if isinstance(close, Decimal) and close.is_finite() and close > 0 and price >= close:
            return refuse(
                CODE_INVALID_STOP,
                "A stop at or above the price would sell at once. To sell now, use Close position.",
                current=current_text,
                to=to,
            )

        from krellbot.venues.paper import PaperVenue

        try:
            # No candle is read: a wallet that would need one first refuses, unchanged.
            wallet = PaperVenue(venue, rules_provider=provider, candle_reader=_no_candles, home=self._home)
            wallet.raise_stop(pair, price, coid=coid)
        except (RuntimeError, ValueError, OSError):
            pass  # what the wallet now holds decides, below
        after = _own_resting_stop(_read_paper_wallet(self._home, venue), pair=pair, order_coids={coid})
        if after is None or after[1] != price:
            return refuse(CODE_STOP_NOT_APPLIED, not_moved, current=current_text, to=to)

        raised = format(after[1], "f")
        self._raise_stop_receipt(
            venue, pair, armed, current=current_text, to=raised, outcome="applied", code=CODE_STOP_RAISED
        )
        return CommandResultV1(
            schema_version=SCHEMA_VERSION,
            correlation_id=correlation_id,
            code=CODE_STOP_RAISED,
            ok=True,
            message=f"Stop raised to {raised} (was {current_text})",
            effect="changed",
            revision_before=rev,
            revision_after=_revision(self._home),
        )

    def _raise_stop_receipt(
        self,
        venue: str,
        pair: object,
        armed: kb_config.ArmedPack | None,
        *,
        current: str | None,
        to: str | None,
        outcome: str,
        code: str,
    ) -> None:
        self._command_receipt(
            COMMAND_RAISE_STOP, venue, pair, armed, outcome=outcome, code=code, values={"from": current, "to": to}
        )

    # ---- daily loss limit ------------------------------------------------

    def set_daily_loss_limit(self, *, venue: str, pair: str, pct: object) -> str:
        """Set the daily loss limit of the arm on ``venue`` ``pair`` to ``pct``, or clear it with ``None``.

        The workstation's ``risk.set_daily_loss_limit``. ``pct`` is the
        request's value as sent: a plain decimal percent string in (0, 100],
        or ``None`` to turn the limit off; anything else is
        ``invalid_loss_limit`` before any read. Otherwise the change is
        ``config.set_daily_loss_limit``'s, made under the paper command lock,
        and so is the result: ``changed``, ``unchanged``, ``not_armed``,
        ``starting_cash_unknown`` or ``busy``.

        A paper record's change, and any refusal for a known venue, leaves
        one receipt with the limit's ``from`` and ``to`` as plain percents
        (``to`` only when the request sent a plain decimal) and the code the
        workstation answers with (``daily_loss_limit_set`` or
        ``daily_loss_limit_off`` when it went through, else the refusal's).
        The daily loss limit also holds a live arm's entries; that change is
        not a paper command, so it leaves none.
        """
        requested = pct if isinstance(pct, str) and _LOSS_LIMIT_PCT.fullmatch(pct) else None
        value = None if requested is None else Decimal(requested)

        def receipt(armed: kb_config.ArmedPack | None, outcome: str, code: str) -> None:
            if armed is not None and armed.mode != "paper":
                return
            current = armed.daily_loss_limit_pct if armed is not None else None
            values = {"from": _percent_text(current), "to": _percent_text(value)}
            self._command_receipt(
                COMMAND_SET_DAILY_LOSS_LIMIT, venue, pair, armed, outcome=outcome, code=code, values=values
            )

        if pct is not None and (value is None or not valid_daily_loss_limit(value)):
            receipt(self._stored(venue, pair), OUTCOME_REFUSED, CODE_INVALID_LOSS_LIMIT)
            return CODE_INVALID_LOSS_LIMIT
        with kb_config._paper_command_transaction(self._home) as acquired:
            if not acquired:
                receipt(self._stored(venue, pair), OUTCOME_REFUSED, CODE_CONFIG_BUSY)
                return "busy"
            armed = kb_config.find_armed(kb_config.load_config(self._home), venue, pair)
            result = kb_config.set_daily_loss_limit_locked(self._home, venue=venue, pair=pair, pct=value)
            # Inside the lock, as pause, resume and raise stop: receipts land in the order the changes did.
            if result in ("changed", "unchanged"):
                code = "daily_loss_limit_off" if value is None else "daily_loss_limit_set"
                receipt(armed, OUTCOME_APPLIED if result == "changed" else OUTCOME_UNCHANGED, code)
            else:
                receipt(armed, OUTCOME_REFUSED, result)
        return result

    def _stored(self, venue: str, pair: str) -> kb_config.ArmedPack | None:
        """The stored record on a known venue's ``pair``, read only, for a receipt; ``None`` when there is none."""
        if not _names_a_market(venue):
            return None
        try:
            return kb_config.find_armed(kb_config.load_config(self._home), venue, pair)
        except (OSError, ValueError):
            return None

    # ---- receipts ----------------------------------------------------------

    def _command_receipt(
        self,
        command: str,
        venue: str,
        pair: object,
        armed: kb_config.ArmedPack | None,
        *,
        outcome: str,
        code: str,
        values: dict[str, object] | None = None,
    ) -> None:
        """One receipt for ``command`` on ``venue`` ``pair``, by this service's actor; none for an unknown venue.

        The run and mode come from the stored record the command acted on
        (``armed``), else the requested pair with no run, as paper. Never
        raises, as the journal write never does.
        """
        if not _names_a_market(venue):
            return
        _append_paper_command_receipt(
            self._home,
            ts=int(self._clock()),
            command=command,
            mode=armed.mode if armed is not None else "paper",
            venue=armed.venue if armed is not None else venue,
            pair=armed.pair if armed is not None else pair,
            pack_id=armed.pack_id if armed is not None else None,
            values=values or {},
            outcome=outcome,
            code=code,
            actor=self._actor,
        )

    # ---- export ----------------------------------------------------------

    def export(
        self,
        *,
        venue: str,
        pair: str,
        correlation_id: str = "",
    ) -> CommandResultV1:
        """Return the on-disk pack bytes for the armed (venue, pair) record.

        The workstation uses this to ship the same bytes the engine
        currently has armed — the canonical pack the user uploaded. The
        method refuses when no record exists, the venue is unknown, or
        the stored mode is not paper (the legacy live path owns live
        export). On success ``pack_bytes`` carries the verbatim file
        bytes; ``effect`` is ``unchanged`` so callers can distinguish
        a read from a write.
        """

        rev = _revision(self._home)

        if not _names_a_market(venue):
            return self._refusal(
                CODE_UNKNOWN_VENUE,
                f"unknown venue: {venue}",
                correlation_id,
                rev,
            )

        config = kb_config.load_config(self._home)
        armed = kb_config.find_armed(config, venue, pair)
        if armed is None:
            return self._refusal(
                CODE_NOT_ARMED,
                f"not armed: {venue} {pair}",
                correlation_id,
                rev,
            )

        if armed.mode != "paper":
            return self._refusal(
                CODE_STORED_MODE_NOT_PAPER,
                f"stored mode is {armed.mode!r}; paper service only exports paper targets",
                correlation_id,
                rev,
            )

        pack_path = Path(armed.pack_path)
        try:
            pack_bytes = pack_path.read_bytes()
        except OSError:
            return self._refusal(
                CODE_INVALID_PACK,
                f"pack file unreadable: {pack_path}",
                correlation_id,
                rev,
            )

        return CommandResultV1(
            schema_version=SCHEMA_VERSION,
            correlation_id=correlation_id,
            code=CODE_EXPORTED,
            ok=True,
            message=f"exported {venue} {pair}",
            effect="unchanged",
            revision_before=rev,
            revision_after=rev,
            pack_bytes=pack_bytes,
        )

    # ---- helpers ---------------------------------------------------------

    @staticmethod
    def _refusal(
        code: str,
        message: str,
        correlation_id: str,
        revision: str | None,
    ) -> CommandResultV1:
        return CommandResultV1(
            schema_version=SCHEMA_VERSION,
            correlation_id=correlation_id,
            code=code,
            ok=False,
            message=message,
            effect="refused",
            revision_before=revision,
            revision_after=revision,
        )


# ---- the workstation's live Stop ----------------------------------------------------

# A live Stop refused because the stored record on the market is not live, or
# because another writer armed the market again while it was being stopped.
CODE_STORED_MODE_NOT_LIVE = "stored_mode_not_live"
CODE_ARMED_AGAIN = "armed_again"
# The venue's tick lock is held by a check on any of its pairs, or by another
# Stop (and its settle), a Close, a stop raise, a reconcile or an operator
# resolve there: the words name no market, and no check in particular.
_LIVE_STOP_TICK_RUNNING = "A check or another command is running on this exchange right now. Try again in a moment."
_LIVE_STOP_BUSY = "Another command is changing this run right now. Try again in a moment."


def stop_live_run(
    home: Path,
    *,
    venue: str,
    pair: str,
    correlation_id: str = "",
    clock: Callable[[], float] | None = None,
) -> CommandResultV1:
    """Run's Stop on a live arm (the workstation's ``live.disarm``): remove the record, send nothing.

    It does what ``run.disarm_pack`` does for a live record, through the same
    ``run.remove_armed``: a build that cannot manage the home's live state
    refuses with the guard's words (``live_state_needs_newer_build``);
    otherwise the record is removed unless another writer armed the market
    again meanwhile (``armed_again``), and then the venue's live state is
    listed again (``run._settle_live_state``), so the marker keeps what still
    holds it. The stored record decides: a market holding any record that is
    not live is refused (``stored_mode_not_live``), whatever the request says.

    The venue's ``TickLock`` is taken first, without waiting, as Close
    position takes it (``tick_running`` while a check on any of the venue's
    pairs, or another command there, holds it), then the paper command lock
    (``config_busy`` when another command holds it past its deadline). So no
    tick, close or second stop runs on the venue while the record is read
    and removed, and the settle runs once both are released. The kill switch
    does not hold a stop back: stopping trades nothing.

    Nothing reaches a venue: no order is sent, cancelled or placed. Any
    position the run holds stays open, and any stop resting at the exchange
    for it stays there and can still sell. Nothing reads whether one rests:
    a Close cancels the stop before it sells, so a Close the exchange
    refused or that was held leaves none, and a stop may have executed or
    been cancelled by hand. Once the record is gone, Krellbot no longer
    manages the position: no tick raises or re-places a stop for it or acts
    on an exit signal, and Close position has no arm to close.

    Unresolved live orders and a held stop sale stay for a live check on the
    venue or the operator. An unfinished stop cancel stays for the same
    strategy armed live again on the market: only its next check or Close
    reads it, and no operator resolve settles one. The journal stays as it
    is.

    Each answer for a known venue leaves one ``disarm`` receipt, as a paper
    stop does, with the mode of the record it acted on (``live`` when there
    is none), so the paper ledger never reads it as a paper run's end. An
    error raised inside the locks (a config save that times out, say) leaves
    none, and both locks are released. A venue Krellbot does not know is
    refused with no receipt, before any lock is taken or anything is
    written.

    Not a ``PaperService`` method, so an agent's paper tools never reach it.
    """
    from krellbot import run as kb_run
    from krellbot.run.lock import TickLock
    from krellbot.storage import live_marker

    home = Path(home)
    now = clock or _now_seconds_default
    rev_before = _revision(home)

    # A venue name is a lock file's name below: only a known, plain one goes on.
    if not _names_a_market(venue):
        return PaperService._refusal(
            CODE_UNKNOWN_VENUE, "Unknown venue. Nothing was changed.", correlation_id, rev_before
        )

    def receipt(armed: kb_config.ArmedPack | None, outcome: str, code: str, values: dict[str, object]) -> None:
        _append_paper_command_receipt(
            home,
            ts=int(now()),
            command=COMMAND_DISARM,
            mode=armed.mode if armed is not None else "live",
            venue=armed.venue if armed is not None else venue,
            pair=armed.pair if armed is not None else pair,
            pack_id=armed.pack_id if armed is not None else None,
            values=values,
            outcome=outcome,
            code=code,
        )

    def stored() -> kb_config.ArmedPack | None:
        """The record on the market, read without a lock, for a refusal's receipt."""
        try:
            return kb_config.find_armed(kb_config.load_config(home), venue, pair)
        except (OSError, ValueError):
            return None

    def refuse(code: str, message: str, armed: kb_config.ArmedPack | None) -> CommandResultV1:
        receipt(armed, OUTCOME_REFUSED, code, _NO_ARM_ENDED)
        return PaperService._refusal(code, message, correlation_id, rev_before)

    tick_lock = TickLock(home, venue)
    if not tick_lock.acquire():
        return refuse(CODE_TICK_RUNNING, _LIVE_STOP_TICK_RUNNING, stored())
    try:
        with kb_config._paper_command_transaction(home) as acquired:
            if not acquired:
                return refuse(CODE_CONFIG_BUSY, _LIVE_STOP_BUSY, stored())
            removal = kb_run.remove_armed(home, venue=venue, pair=pair, mode="live")
            stopped = removal.armed
            if removal.code == kb_run.REMOVE_OTHER_MODE:
                paper = stopped is not None and stopped.mode == "paper"
                kind = "a paper run, not a live one" if paper else "not a live run"
                return refuse(CODE_STORED_MODE_NOT_LIVE, f"This run is {kind}. Nothing was changed.", stopped)
            if removal.code == kb_run.REMOVE_LIVE_REFUSED:
                return refuse(
                    live_marker.CODE_LIVE_READ_ONLY, f"The live run was not stopped. {removal.detail}", stopped
                )
            if removal.code == kb_run.REMOVE_ARMED_AGAIN:
                return refuse(
                    CODE_ARMED_AGAIN,
                    "This run was armed again while it was being stopped. Nothing was changed.",
                    stopped,
                )
            if removal.code != kb_run.REMOVE_DISARMED or stopped is None:
                return refuse(CODE_NOT_ARMED, "No run is armed on this market, so there was nothing to stop.", None)
            # The receipt lands inside the locks, in the order the changes did, and names the arm it ended.
            receipt(
                stopped,
                OUTCOME_APPLIED,
                CODE_DISARMED,
                {"armed_at_ts": int(stopped.armed_at_ts), "pack_version": stopped.pack_version or None},
            )
    finally:
        tick_lock.release()

    # As ``run.disarm_pack`` does after a live disarm, once no lock is held: the settle takes the tick lock itself.
    kb_run._settle_live_state(home, venue)
    return CommandResultV1(
        schema_version=SCHEMA_VERSION,
        correlation_id=correlation_id,
        code=CODE_DISARMED,
        ok=True,
        message=(
            f"Stopped the live run on {stopped.venue} {stopped.pair}. Nothing was sent to the exchange: any position "
            "the run holds there stays open, and any stop resting there for it stays and can still sell. Krellbot no "
            "longer manages that position or re-places a stop for it. To end it, close the position and cancel any "
            "stop left for it on the exchange."
        ),
        effect="changed",
        revision_before=rev_before,
        revision_after=_revision(home),
    )


# ---- M30.5: next-entry size preview (read-only) --------------------------------
#
# What the next paper tick would size for one run, before it runs: the same
# rules provider the tick builds, the same Decimal sizing (``run._fundable_entry_qty``,
# a read-only import) and the same two gates, over the latest close saved in the
# local candle cache. Nothing here arms, constructs a venue, fetches or writes a
# file. ``GET /api/v1/paper/size-preview`` serves it.


def build_paper_rules_provider(home, venue: str):
    """Build the rules provider for `PaperVenue` so a verified snapshot wins.

    Moved here from ``cli._build_paper_rules_provider`` (M30.5), which stays
    as a re-export, so the paper tick and the size preview read pair rules
    through one function.

    Precedence:
      1. A fresh persisted snapshot record for `(venue, pair)` →
         derive `PairRules` from the `InstrumentRulesV1` via
         `pairrules_from_instrument`.
      2. Pair is `SUIUSD` → return the labeled `default_rules('SUIUSD')`
         fixture so the existing engine tests keep passing.
      3. Any other pair without a snapshot → raise
         `InstrumentMetadataError(METADATA_UNAVAILABLE)`. `run.tick`
         catches it and skips the new entry while letting ownership
         protection run, so a non-SUI pair never silently inherits the
         SUIUSD minima.

    Paper ticks call `cli._ensure_paper_instrument_rules` first so wave
    Kraken ``XXBTZUSD`` / Coinbase ``BTC-USD`` / Binance ``BTCUSDT``
    (and any other armed pair) are written into
    `$KRELLBOT_HOME/run/instrument-rules.json` from public metadata
    before this provider runs.
    """
    from krellbot.data.instruments import (
        InstrumentMetadataError,
        InstrumentRulesSnapshot,
        pairrules_from_instrument,
    )
    from krellbot.venues.paper import default_rules

    snap = InstrumentRulesSnapshot(home=home)

    def provider(pair: str):
        if venue in PUBLIC_MARKETS:
            from krellbot.data.expanded_spot import load
            from krellbot.data.instruments import METADATA_UNAVAILABLE

            try:
                return load(home, venue, pair)
            except ValueError as exc:
                raise InstrumentMetadataError(
                    METADATA_UNAVAILABLE, venue, pair, "Refresh public paper market terms."
                ) from exc
        try:
            record = snap.read_pair(venue, pair, offline=True)
        except InstrumentMetadataError as exc:
            if pair == "SUIUSD" and exc.code == "metadata_unavailable":
                return default_rules(pair)
            raise
        return pairrules_from_instrument(record)

    return provider


# What the preview could say. ``sized`` carries a size; the others say why not.
SIZE_PREVIEW_SIZED = "sized"
# The run holds a position: the tick buys nothing until it sells (``owned == 0``).
# A scheduled run holding what its own installments bought is ``scheduled``.
SIZE_PREVIEW_HOLDING = "holding"
# A recurring plan, flat or holding only what its own installments bought: it can add to that position.
SIZE_PREVIEW_SCHEDULED = "scheduled"
SIZE_PREVIEW_NO_PRICE = "no_price"
SIZE_PREVIEW_NO_RULES = "no_rules"
# The saved instrument rules are past ``usable_until``; a scheduled tick refreshes them first.
SIZE_PREVIEW_RULES_STALE = "rules_stale"
SIZE_PREVIEW_NOT_ARMED = "not_armed"
SIZE_PREVIEW_ALREADY_ARMED = "already_armed"
SIZE_PREVIEW_WALLET_UNREADABLE = "wallet_unreadable"
# The tick's two entry gates, in its order. ``insufficient_cash``: the budget
# (free cash x cap) is below the pair's minimum notional, so the tick never
# sizes. ``minimum_not_met``: the sized quantity, or quantity x close, is
# below the pair's minimums. M30.6 journals the same two codes.
SIZE_SKIP_INSUFFICIENT_CASH = "insufficient_cash"
SIZE_SKIP_MINIMUM_NOT_MET = CODE_MINIMUM_NOT_MET
# How an earlier run on the venue is counted when every earlier run buys first.
# Only ``buys`` and ``unpriced`` runs take cash, so only they are returned.
EARLIER_RUN_BUYS = "buys"  # sized as the tick sizes it; spends what the paper wallet takes
EARLIER_RUN_UNPRICED = "unpriced"  # no usable saved close or rules: counted at its whole budget
EARLIER_RUN_SKIPS = "skips"  # a gate or the wallet refuses its entry; spends nothing
EARLIER_RUN_HOLDS = "holds"  # it holds a position, so it cannot buy; spends nothing
EARLIER_RUN_PAUSED = "paused"  # new buys paused, or held after Close position; spends nothing
# The candle cache files a market as ``<venue>__<pair>__<tf>.csv``; only a
# plain pair id names a file there.
_SIZE_PREVIEW_PAIR = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{1,31}")


class SizePreviewRefused(ValueError):
    """A pack the preview cannot size; ``code`` is the 400's code."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class _PreviewRun:
    """One paper run on a venue as the next tick sizes it.

    ``entries_held``: the arm's ``entries_paused`` or ``closed_by_operator_at``,
    which the tick reads to suppress the run's new entries. ``arm_id``: the
    arm's number, which names its installment budget; ``None`` for a pack
    not armed yet. ``pack``: the pack as read, for its stop rule; empty when
    unreadable.
    """

    pack_id: str
    pair: str
    timeframe: object
    cap: Decimal
    entries_held: bool = False
    scheduled: bool = False
    scheduled_budget: Decimal | None = None
    arm_id: str | None = None
    pack: dict = dataclasses.field(default_factory=dict, compare=False, hash=False, repr=False)


def _plain(value: Decimal | None) -> str | None:
    """An exact Decimal as plain text, never in exponent form."""
    return None if value is None else format(value, "f")


def _preview_run(armed: kb_config.ArmedPack) -> _PreviewRun:
    """An armed record's pair, cap and pack timeframe (read from its pack, as the tick's reader does)."""
    try:
        pack = json.loads(Path(armed.pack_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pack = {}
    timeframe = pack.get("timeframe") if isinstance(pack, dict) else None
    schedule = isinstance(pack, dict) and pack.get("schema_version") == 1.1
    try:
        amount = Decimal(pack["execution"]["budget_schedule"]["installment_quote"]) if schedule else None
    except (KeyError, TypeError, InvalidOperation):
        amount = None
    return _PreviewRun(
        pack_id=armed.pack_id,
        pair=armed.pair,
        timeframe=timeframe,
        cap=armed.cap,
        entries_held=bool(armed.entries_paused) or armed.closed_by_operator_at is not None,
        scheduled=schedule,
        scheduled_budget=_finite_positive(amount),
        arm_id=armed.arm_id,
        pack=pack if isinstance(pack, dict) else {},
    )


def _preview_body(*, venue: str, pair: str, pack_id: str | None, state: str) -> dict:
    base, quote = base_quote(pair)
    if venue == "kraken" and pair == PAPER_WAVE_KRAKEN_BTC_USD:
        base = "BTC"  # as the owned position names it
    return {
        "schema_version": SCHEMA_VERSION,
        "mode": "paper",
        "venue": venue,
        "pair": pair,
        "pack_id": pack_id,
        "base": base,
        "quote": quote,
        "state": state,
        "cap_pct": None,
        "free_cash": None,
        "budget": None,
        "close": None,
        "close_ts_ms": None,
        "qty": None,
        "notional": None,
        "min_quantity": None,
        "min_notional": None,
        "quantity_increment": None,
        "price_increment": None,
        "would_skip": None,
        "earlier_runs": [],
        "if_earlier_runs_buy": None,
    }


def _paper_wallet(home: Path, venue: str, seed: Decimal | None) -> dict[str, Decimal] | None:
    """The balances the paper venue would load for the next tick, or None when unreadable.

    Reads ``paper-<venue>.json`` the way ``PaperVenue`` loads it (a wallet
    without a ``seeded`` key counts as seeded) and, for a wallet the venue has
    not seeded yet, adds the starting cash the tick seeds (the venue's first
    paper arm's). Nothing is written. Triggered stops are not applied here,
    so these are the balances now, before the next bar.
    """
    from krellbot.venues.paper import _seed_quote_asset

    path = Path(home) / "run" / f"paper-{venue}.json"
    seeded = False
    balances: dict = {}
    # Only a missing wallet can be treated as new. A broken link still
    # identifies an existing wallet whose cash we cannot verify.
    try:
        path.lstat()
    except FileNotFoundError:
        pass
    except OSError:
        return None
    else:
        try:
            raw = json.loads(_paper_wallet_text(path))
        except (OSError, ValueError, RecursionError):
            return None
        if not isinstance(raw, dict):
            return None
        seeded = bool(raw.get("seeded", True))
        balances = raw.get("balances", {})
        if not isinstance(balances, dict):
            return None
        try:
            balances = {str(asset): Decimal(str(value)) for asset, value in balances.items()}
        except (InvalidOperation, ValueError):
            return None
        if not all(amount.is_finite() for amount in balances.values()):
            return None
    if seed is not None and not seeded:
        balances[_seed_quote_asset(venue)] = seed
    return balances


def _positive(value: Decimal | None) -> Decimal:
    """A balance as the venue reports it: only an amount above zero counts."""
    try:
        return value if value is not None and value > 0 else Decimal(0)
    except InvalidOperation:
        return Decimal(0)


def _cached_bars(home: Path, venue: str, pair: str, timeframe: object) -> list | None:
    """The market's bars in the local candle cache, or None. Never fetches."""
    from krellbot.data.cache import read_cache

    if not isinstance(timeframe, str) or timeframe not in TF_MS or _SIZE_PREVIEW_PAIR.fullmatch(pair) is None:
        return None
    try:
        cached = read_cache(Path(home), venue, pair, timeframe)
    except (OSError, ValueError, KeyError, TypeError, ArithmeticError):
        return None
    return None if cached is None else list(cached[0])


def _closed_close(bars: list | None, timeframe: object, now_ms: int):
    """``(bar, close)`` of the newest closed bar, or None.

    Bars still forming at ``now_ms`` are dropped as the tick's signal reader
    drops them, and the last remaining bar is the one the tick sizes from.
    """
    from krellbot.data.candles import drop_forming

    if not bars or not isinstance(timeframe, str) or timeframe not in TF_MS:
        return None
    closed = drop_forming(bars, timeframe, now_ms)
    if not closed:
        return None
    try:
        close = Decimal(str(closed[-1].close))
        if not close.is_finite() or close <= 0:
            return None
    except (InvalidOperation, ValueError):
        return None
    return closed[-1], close


def _pair_rules(home: Path, venue: str, pair: str):
    """``(rules, refusal code)``: the tick's own offline provider, never refreshed here."""
    try:
        return build_paper_rules_provider(home, venue)(pair), None
    except InstrumentMetadataError as exc:
        return None, exc.code
    except (ValueError, OSError):
        return None, METADATA_UNAVAILABLE


def _entry_stop(run: _PreviewRun, bars: list | None, now_ms: int) -> Decimal | None:
    """The stop the tick gives an entry on the newest closed bar: the pack's rule (``evaluate.stop_price``), or None."""
    from krellbot.data.candles import drop_forming
    from krellbot.pack.evaluate import stop_price

    if not bars or not isinstance(run.timeframe, str) or run.timeframe not in TF_MS:
        return None
    return stop_price(run.pack, drop_forming(bars, run.timeframe, now_ms))


def _registry_v2_entry(rules, qty: Decimal, fill_close: Decimal, stop: Decimal | None):
    """``(buy price, quote fee)`` a registry v2 wallet takes this entry at, or None when its own rule refuses it.

    The wallet's rule (``Rules.entry``) also checks the protective stop at
    ``stop`` and the lot it protects; with no stop, only the order's own
    limits are known.
    """
    from krellbot.venues.paper import SLIPPAGE_BPS

    slip = Decimal(SLIPPAGE_BPS) / Decimal(10_000)
    try:
        if stop is None:
            price = rules.price(fill_close * (1 + slip))
            rules.check(qty, price)
            return price, (price * qty * rules.fee_rate if rules.venue == "hyperliquid" else Decimal(0))
        price, _lot, _trigger, _base_fee, quote_fee = rules.entry(qty, fill_close, slip, stop)
    except (ValueError, ArithmeticError):
        return None
    return price, quote_fee


def _tick_entry(
    budget: Decimal,
    close: Decimal,
    rules,
    venue: str,
    *,
    fill_close: Decimal | None = None,
    stop: Decimal | None = None,
):
    """``(qty, notional, would_skip)`` exactly as ``run.tick``'s entry block sizes and gates it.

    For a registry v2 market with a known fill close and stop, the wallet's
    own rule is asked as the tick asks it before any commit: a buy it refuses
    is ``minimum_not_met``.
    """
    from krellbot import run as kb_run

    if not budget >= rules.costmin:
        return None, None, SIZE_SKIP_INSUFFICIENT_CASH
    qty = kb_run._fundable_entry_qty(
        budget,
        close_price=close,
        rules=rules,
        fee_bps=kb_run._fee_bps_for_venue(venue),
    )
    notional = qty * close
    if not (qty >= rules.ordermin and notional >= rules.costmin):
        return qty, notional, SIZE_SKIP_MINIMUM_NOT_MET
    if (
        isinstance(rules, PublicRules)
        and fill_close is not None
        and stop is not None
        and _registry_v2_entry(rules, qty, fill_close, stop) is None
    ):
        return qty, notional, SIZE_SKIP_MINIMUM_NOT_MET
    return qty, notional, None


def _wallet_entry_debit(
    venue: str, qty: Decimal, fill_close: Decimal, rules, cash: Decimal, *, stop: Decimal | None = None
) -> Decimal:
    """What ``PaperVenue.place_entry_with_stop`` takes from quote cash for this entry; 0 when it refuses it.

    The same buy price (close plus slippage, rounded down to the price step),
    fee (rounded down to the price step) and refusals as the paper wallet. A
    registry v2 market's own rule also checks the protective stop at ``stop``.
    """
    from krellbot.venues.paper import SLIPPAGE_BPS, _fee_bps_for

    if venue in PUBLIC_MARKETS:
        terms = _registry_v2_entry(rules, qty, fill_close, stop)
        if terms is None:
            return Decimal(0)
        price, quote_fee = terms
        cost = price * qty + quote_fee
        return cost if 0 < cost <= cash else Decimal(0)
    step = Decimal(1).scaleb(-rules.price_decimals)
    buy_price = (fill_close * (Decimal(1) + Decimal(SLIPPAGE_BPS) / Decimal(10_000))).quantize(
        step, rounding=ROUND_DOWN
    )
    notional = qty * buy_price
    if qty < rules.ordermin or notional < rules.costmin:
        return Decimal(0)
    fee = (notional * Decimal(_fee_bps_for(venue)) / Decimal(10_000)).quantize(step, rounding=ROUND_DOWN)
    if notional + fee > cash:
        return Decimal(0)
    return notional + fee


def _held_qty(home: Path, venue: str, run: _PreviewRun, balances: dict[str, Decimal]) -> Decimal:
    """What the run owns as the tick counts it: its journaled quantity, never more than the wallet holds."""
    from krellbot.run.reconcile import OwnershipIdentity, reconcile_owned_qty

    base, _quote = base_quote(run.pair)
    identity = OwnershipIdentity(pack_id=run.pack_id, venue=venue, pair=run.pair, mode="paper")
    return reconcile_owned_qty(home, identity, venue_owned_qty=_positive(balances.get(base)))


def _scheduled_run_inherits(home: Path, venue: str, run: _PreviewRun, held: Decimal) -> bool:
    """True when a scheduled run holds what none of its own installments bought: the tick then buys it nothing.

    ``execution.recurring.inherits_position`` over ``held`` (``_held_qty``)
    and what the run's budget has allocated, read from the paper wallet's
    receipt for its arm number as the tick reads it. A pack not armed yet has
    no arm number, so it has allocated nothing.
    """
    from krellbot.execution.recurring import inherits_position

    receipts = _read_paper_wallet(home, venue).get("installments") if run.arm_id else None
    receipt = receipts.get(run.arm_id) if isinstance(receipts, dict) else None
    allocated = _wallet_decimal(receipt.get("allocated")) if isinstance(receipt, dict) else None
    return inherits_position(held, allocated if allocated is not None else Decimal(0))


def _earlier_runs_buy_first(
    home: Path, venue: str, earlier: list[_PreviewRun], balances: dict[str, Decimal], now_ms: int
) -> tuple[list[dict], dict[str, Decimal]]:
    """Each earlier paper run on the venue buying first, in config order, as the tick runs them.

    Every earlier run that can buy is assumed to have an entry signal on the
    same bar. Each sizes from the cash the runs before it left, with its own
    cap, pair rules and close (``_tick_entry``), and spends what the paper
    wallet takes for that entry, at the price the wallet fills it (a bar
    still forming, when the cache holds one). A run that holds a position,
    or whose new buys are paused or held after Close position, cannot buy
    and spends nothing, as the tick suppresses it. A scheduled run that is
    flat, or holds only what its own installments bought, can add to it and
    counts at one whole installment; one holding anything else buys nothing
    until it is flat (``_scheduled_run_inherits``). A run with no usable saved
    close or rules counts at its whole budget at its last saved close; that
    is an estimate, not a bound, since a fill on a rising bar can take a
    little more. Returns one row per earlier run, with the quote it spends,
    and the balances after them.
    """
    from krellbot.data.candles import pricing_close

    after = dict(balances)
    rows: list[dict] = []
    for run in earlier:
        _base, quote = base_quote(run.pair)
        cash = _positive(after.get(quote))
        spend = Decimal(0)
        held = _held_qty(home, venue, run, balances)
        if run.scheduled and not run.entries_held and not _scheduled_run_inherits(home, venue, run, held):
            # The exact remaining allocation belongs to the wallet at tick
            # time. Reserve a full installment in this worst-case projection.
            sizing = EARLIER_RUN_UNPRICED
            spend = min(cash, run.scheduled_budget or cash)
        elif held > 0:
            sizing = EARLIER_RUN_HOLDS
        elif run.entries_held:
            sizing = EARLIER_RUN_PAUSED
        else:
            budget = cash * run.cap / Decimal(100)
            rules, _code = _pair_rules(home, venue, run.pair)
            bars = _cached_bars(home, venue, run.pair, run.timeframe)
            latest = _closed_close(bars, run.timeframe, now_ms)
            fill_close = _finite_positive(pricing_close(bars, str(run.timeframe), now_ms)) if latest else None
            if rules is None or latest is None or bars is None or fill_close is None:
                sizing = EARLIER_RUN_UNPRICED
                spend = max(budget, Decimal(0))
            else:
                stop = _entry_stop(run, bars, now_ms) if isinstance(rules, PublicRules) else None
                qty, _notional, skip = _tick_entry(budget, latest[1], rules, venue, fill_close=fill_close, stop=stop)
                if skip is None and qty is not None:
                    spend = _wallet_entry_debit(venue, qty, fill_close, rules, cash, stop=stop)
                sizing = EARLIER_RUN_BUYS if spend > 0 else EARLIER_RUN_SKIPS
        after[quote] = after.get(quote, Decimal(0)) - spend
        rows.append({"pack_id": run.pack_id, "pair": run.pair, "quote": quote, "sizing": sizing, "spend": spend})
    return rows, after


def _finite_positive(value: object) -> Decimal | None:
    """``value`` as a Decimal price when it is finite and above zero, else None (a corrupt cache row)."""
    try:
        price = Decimal(str(value))
        return price if price.is_finite() and price > 0 else None
    except (InvalidOperation, ValueError):
        return None


def _size_preview(
    home: Path,
    *,
    venue: str,
    run: _PreviewRun,
    earlier: list[_PreviewRun],
    seed: Decimal | None,
    now: float,
) -> dict:
    from krellbot.data.instruments import METADATA_STALE

    now_ms = int(now * 1000)
    body = _preview_body(venue=venue, pair=run.pair, pack_id=run.pack_id, state=SIZE_PREVIEW_SIZED)
    body["cap_pct"] = _plain(run.cap)
    balances = _paper_wallet(home, venue, seed)
    if balances is None:
        body["state"] = SIZE_PREVIEW_WALLET_UNREADABLE
        return body
    if run.scheduled:
        # Its installments add to what its own installments bought. Holding
        # anything else, it buys nothing until it sells, as a v1 run does.
        inherits = _scheduled_run_inherits(home, venue, run, _held_qty(home, venue, run, balances))
        body["state"] = SIZE_PREVIEW_HOLDING if inherits else SIZE_PREVIEW_SCHEDULED
        return body

    rules, rules_code = _pair_rules(home, venue, run.pair)
    if isinstance(rules, PublicRules):
        body["min_quantity"] = _plain(rules.ordermin)
        body["min_notional"] = _plain(rules.costmin)
        # A registered public market's own steps. Hyperliquid's price step follows the price.
        body["quantity_increment"] = _plain(rules.size_increment)
        body["price_increment"] = _plain(rules.price_increment) if venue == "hollaex" else None
    elif rules is not None:
        body["min_quantity"] = _plain(rules.ordermin)
        body["min_notional"] = _plain(rules.costmin)
        body["quantity_increment"] = _plain(Decimal(1).scaleb(-rules.lot_decimals))
        body["price_increment"] = _plain(Decimal(1).scaleb(-rules.price_decimals))
    bars = _cached_bars(home, venue, run.pair, run.timeframe)
    latest = _closed_close(bars, run.timeframe, now_ms)
    if latest is not None:
        body["close"] = _plain(latest[1])
        body["close_ts_ms"] = int(latest[0].ts_ms)
    quote = base_quote(run.pair)[1]
    rows, after = _earlier_runs_buy_first(home, venue, earlier, balances, now_ms)
    # Only the earlier runs that take this run's quote cash first are named.
    takers = [r for r in rows if r["quote"] == quote and r["spend"] > 0]
    body["earlier_runs"] = [
        {"pack_id": r["pack_id"], "pair": r["pair"], "sizing": r["sizing"], "spend": _plain(r["spend"])} for r in takers
    ]

    # The tick buys only for a run that owns nothing (``owned == 0``); its next
    # buy comes after a sale, from the cash free then. That holds for the arm
    # form too: a strategy armed again owns what its stopped run left in place
    # (the same pack, venue, pair and mode), so its first tick buys nothing.
    if _held_qty(home, venue, run, balances) > 0:
        body["earlier_runs"] = []
        body["state"] = SIZE_PREVIEW_HOLDING
        return body

    # The tick's budget for a paper arm: free quote cash x cap / 100.
    cash = _positive(balances.get(quote))
    budget = cash * run.cap / Decimal(100)
    body["free_cash"] = _plain(cash)
    body["budget"] = _plain(budget)
    if latest is None:
        body["state"] = SIZE_PREVIEW_NO_PRICE
        return body
    if rules is None:
        body["state"] = SIZE_PREVIEW_RULES_STALE if rules_code == METADATA_STALE else SIZE_PREVIEW_NO_RULES
        return body

    # A registry v2 wallet's own rule also checks the protective stop, priced as the wallet prices the buy.
    wallet_rule: dict = {}
    if isinstance(rules, PublicRules):
        from krellbot.data.candles import pricing_close

        wallet_rule = {
            "fill_close": _finite_positive(pricing_close(bars, str(run.timeframe), now_ms)),
            "stop": _entry_stop(run, bars, now_ms),
        }
    qty, notional, skip = _tick_entry(budget, latest[1], rules, venue, **wallet_rule)
    body["qty"] = _plain(qty)
    body["notional"] = _plain(notional)
    body["would_skip"] = skip
    if takers:
        cash_after = _positive(after.get(quote))
        budget_after = cash_after * run.cap / Decimal(100)
        qty_after, notional_after, skip_after = _tick_entry(budget_after, latest[1], rules, venue, **wallet_rule)
        body["if_earlier_runs_buy"] = {
            "free_cash": _plain(cash_after),
            "budget": _plain(budget_after),
            "qty": _plain(qty_after),
            "notional": _plain(notional_after),
            "would_skip": skip_after,
        }
    return body


def _paper_arms_on(config: kb_config.Config, venue: str) -> list[kb_config.ArmedPack]:
    """The venue's paper arms in config (arm) order: the order the tick sizes them in."""
    return [a for a in config.armed if a.venue == venue and a.mode == "paper"]


def _first_arm_seed(config: kb_config.Config, venue: str) -> Decimal | None:
    """The starting cash the tick seeds an unseeded wallet with: the venue's first paper arm's."""
    arms = _paper_arms_on(config, venue)
    return arms[0].starting_cash if arms else None


def project_armed_size_preview(home: Path, *, venue: str, pair: str, now: float) -> dict:
    """The next entry size of the paper run armed on ``(venue, pair)``.

    Only a paper arm is sized; a market with no paper arm (or a live one,
    which is never read) answers ``state: not_armed``. A run that holds a
    position answers ``state: holding``. Runs armed earlier on the venue size
    first on each bar (decision 21): ``earlier_runs`` lists them in arm order
    and ``if_earlier_runs_buy`` sizes this run as if every one of them bought
    first.
    """
    config = kb_config.load_config(Path(home))
    armed = kb_config.find_armed(config, venue, pair)
    if armed is None or armed.mode != "paper":
        return _preview_body(venue=venue, pair=pair, pack_id=None, state=SIZE_PREVIEW_NOT_ARMED)
    arms = _paper_arms_on(config, venue)
    earlier = arms[: next(i for i, a in enumerate(arms) if a.pair == armed.pair)]
    return _size_preview(
        home,
        venue=venue,
        run=_preview_run(armed),
        earlier=[_preview_run(a) for a in earlier],
        seed=_first_arm_seed(config, venue),
        now=now,
    )


def project_pack_size_preview(
    home: Path,
    *,
    venue: str,
    pack: object,
    paper_balance: Decimal,
    now: float,
) -> dict:
    """The first entry size of ``pack`` if it were armed on ``venue`` with ``paper_balance``.

    The pack is not armed: the pair and cap are read the way ``run.arm_pack``
    reads them, and the budget comes from the venue wallet the tick would see
    (seeded with ``paper_balance`` when no arm has seeded it). A new arm goes
    last, so every paper run already on the venue is an earlier run. This is
    a size preview, not an arm check: ``paper.arm`` may still refuse the arm.
    Raises ``SizePreviewRefused`` for a pack with no market on ``venue`` or no
    readable cap.
    """
    if not isinstance(pack, dict):
        raise SizePreviewRefused(CODE_INVALID_PACK, "the strategy could not be read")
    markets = pack.get("markets")
    market = None
    if isinstance(markets, list):
        market = next((m for m in markets if isinstance(m, dict) and m.get("venue") == venue), None)
    pair = str(market.get("pair", "")) if market is not None else ""
    if not pair:
        raise SizePreviewRefused(CODE_PACK_HAS_NO_MARKET, "the strategy has no market on this exchange")
    risk = pack.get("risk")
    try:
        cap = Decimal(str(risk["max_account_pct"])) if isinstance(risk, dict) else None
    except (KeyError, InvalidOperation, ValueError):
        cap = None
    if cap is None or not cap.is_finite():
        raise SizePreviewRefused(CODE_INVALID_PACK, "the strategy has no risk cap")
    pack_id = str(pack.get("id", ""))
    config = kb_config.load_config(Path(home))
    if kb_config.find_armed(config, venue, pair) is not None:
        return _preview_body(venue=venue, pair=pair, pack_id=pack_id, state=SIZE_PREVIEW_ALREADY_ARMED)
    seed = _first_arm_seed(config, venue)
    return _size_preview(
        home,
        venue=venue,
        run=_PreviewRun(
            pack_id=pack_id,
            pair=pair,
            timeframe=pack.get("timeframe"),
            cap=cap,
            scheduled=pack.get("schema_version") == 1.1,
            pack=pack,
        ),
        earlier=[_preview_run(a) for a in _paper_arms_on(config, venue)],
        seed=paper_balance if seed is None else seed,
        now=now,
    )


# ---- M31.12: how long the paper position has been held (read-only) -------------
#
# For the paper run armed on a (venue, pair): the bar its position opened on,
# and how many closed bars of the pack's timeframe have passed since.
# ``GET /api/v1/paper/position-age`` serves it; Paper status shows it as its own
# line beside the Owned position sentence, which stays as it is.
#
# Whether the run holds anything is the ownership projection's call
# (``run.reconcile.project_ownership``, which the tick, the M30.1 ledger and the
# capital view read). A journal it calls ambiguous has no opening bar, and a run
# it credits nothing is ``flat``. Nothing here decides ownership again: this only
# dates what that projection credits. It walks the same records (the run's own
# paper ticks, read with the projection's own quantity reader) in journal order,
# and the opening bar is the ``bar_ts`` of the first increase after the quantity
# was last zero. Within one record the decreases come first, as the tick applies
# them, so a stop that fired and a buy on the same bar open a new position on
# that bar. The walk must end on the projection's own quantity; when it does
# not, the age is not known.
#
# The journal can still credit coins the run no longer holds: a sale its ticks
# never recorded (a second paper stop fill on one forming bar shares the first
# one's fill id, so the tick takes it as already counted). So two more checks
# stand between a journal quantity and a number on screen. The run's newest tick
# must have counted the same quantity as owned (``owned_qty_after``: the wallet's
# coin, bounded by the journal), and a readable paper wallet must hold at least
# that much of the coin. Otherwise the age is not known (``history_unclear``).
#
# Age is counted in closed bars of the pack's timeframe, from the opening bar to
# the newest bar the run's journal saw. Never from a clock, so two reads of the
# same journal agree, and bars a scheduler skipped still count. ``opened_bar_ts``
# is the open time of the bar the buy was decided on; the buy fills as that bar
# closes, so the screen dates the position from the bar's close.
# Reads the config, the journal, the armed pack and the paper wallet; writes
# nothing.

POSITION_AGE_HELD = "held"
POSITION_AGE_FLAT = "flat"
POSITION_AGE_UNKNOWN = "unknown"
POSITION_AGE_NOT_ARMED = "not_armed"
# Why an age is ``unknown``.
POSITION_AGE_OWNERSHIP_AMBIGUOUS = "ownership_ambiguous"  # the ownership projection can't attribute the journal
# The run's records don't walk to the quantity it is credited, or its newest tick or its wallet holds another.
POSITION_AGE_HISTORY_UNCLEAR = "history_unclear"
POSITION_AGE_ENTRY_BAR_UNKNOWN = "entry_bar_unknown"  # the buy that opened the position names no bar
POSITION_AGE_TIMEFRAME_UNKNOWN = "timeframe_unknown"  # the armed pack's timeframe can't be read
POSITION_AGE_BARS_OFF_TIMEFRAME = "bars_off_timeframe"  # its bar times are not whole bars of that timeframe apart


@dataclass(frozen=True)
class _PositionAgeWalk:
    """Where a run's ticks leave it: the quantity, the bar that opened it and the newest bar seen.

    ``opened_bar_ts`` is ``None`` when nothing is held, or when the buy that
    opened the position names no bar.
    """

    qty: Decimal
    opened_bar_ts: int | None
    latest_bar_ts: int | None


def _position_age_bar(value: object) -> int | None:
    """A record's ``bar_ts`` as a bar time: a positive whole number of milliseconds, else ``None``."""
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


def _walk_position_age(ticks: list[dict]) -> _PositionAgeWalk | None:
    """Walk a run's paper ticks in journal order; ``None`` when a quantity can't be read."""
    from krellbot.run.reconcile import _qty

    qty = Decimal(0)
    opened: int | None = None
    latest: int | None = None
    for record in ticks:
        bar = _position_age_bar(record.get("bar_ts"))
        if bar is not None and (latest is None or bar > latest):
            latest = bar
        detail = record["detail"]
        increase = _qty(detail, "entry_qty")
        decreases = [_qty(detail, "exit_qty"), _qty(detail, "stop_qty")]
        if increase is None or any(d is None for d in decreases):
            return None
        qty = max(qty - sum(decreases, Decimal(0)), Decimal(0))
        if increase > 0:
            if qty == 0:
                opened = bar
            qty += increase
    return _PositionAgeWalk(qty=qty, opened_bar_ts=opened if qty > 0 else None, latest_bar_ts=latest)


# No tick of the run records the quantity it counted as owned (only reconcile records, or none yet).
_POSITION_AGE_NOT_COUNTED = object()


def _position_age_last_counted(ticks: list[dict]) -> object:
    """``owned_qty_after`` of the run's newest tick that records one, read as the ownership projection reads quantities.

    It is what that tick counted as owned: the wallet's coin, bounded by the
    journal. ``None`` when it can't be read; ``_POSITION_AGE_NOT_COUNTED`` when
    no tick records one.
    """
    from krellbot.run.reconcile import _qty

    for record in reversed(ticks):
        if "owned_qty_after" in record["detail"]:
            return _qty(record["detail"], "owned_qty_after")
    return _POSITION_AGE_NOT_COUNTED


def _position_age_wallet_coin(home: Path, armed: kb_config.ArmedPack) -> Decimal | None:
    """How much of the pair's coin the paper wallet holds now; ``None`` without a wallet that can be read.

    A readable wallet with no balance for the coin holds none. The tick owns
    ``min(wallet, journal)`` (``run.reconcile.reconcile_owned_qty``), so a
    wallet holding less than the journal credits means a sale the journal has
    not recorded.
    """
    if not (Path(home) / "run" / f"paper-{armed.venue}.json").is_file():
        return None
    balances = _read_paper_wallet(home, armed.venue).get("balances")
    if not isinstance(balances, dict):
        return None
    held = _wallet_decimal(balances.get(base_quote(armed.pair)[0], "0"))
    return held if held is not None and held >= 0 else None


def _position_age_body(
    *,
    venue: str,
    pair: str,
    pack_id: str | None,
    state: str,
    reason: str | None = None,
    opened_bar_ts: int | None = None,
    latest_bar_ts: int | None = None,
    timeframe: str | None = None,
    age_bars: int | None = None,
) -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "mode": "paper",
        "venue": venue,
        "pair": pair,
        "pack_id": pack_id,
        "state": state,
        "opened_bar_ts": opened_bar_ts,
        "latest_bar_ts": latest_bar_ts,
        "timeframe": timeframe,
        "age_bars": age_bars,
        "reason": reason,
    }


def project_position_age(home: Path, *, venue: str, pair: str) -> dict:
    """How long the paper run armed on ``(venue, pair)`` has held its position.

    ``state`` is ``held`` with ``opened_bar_ts`` (the ``bar_ts`` of the first
    increase after the strategy-owned quantity was last zero), ``latest_bar_ts``
    (the newest bar the run's journal saw), the pack's ``timeframe`` and
    ``age_bars``, the closed bars of that timeframe between the two. ``flat``
    when the run owns nothing. ``unknown`` with a ``reason`` when the age can't
    be worked out, including when the run's newest tick or its paper wallet
    holds other than the journal credits: what is known is still given, never
    a guess. ``not_armed``
    when no paper run is armed on the market; a live arm is never read, and a
    stopped run's pack (and so its timeframe) is no longer on record.

    Paper evidence from the journal, not market performance. No clock is read
    and nothing is written.
    """
    from krellbot.run.reconcile import OwnershipIdentity, project_ownership

    home = Path(home)
    armed = kb_config.find_armed(kb_config.load_config(home), venue, pair)
    if armed is None or armed.mode != "paper":
        return _position_age_body(venue=venue, pair=pair, pack_id=None, state=POSITION_AGE_NOT_ARMED)

    def body(state: str, **fields: object) -> dict:
        return _position_age_body(venue=venue, pair=pair, pack_id=armed.pack_id, state=state, **fields)

    identity = OwnershipIdentity(pack_id=armed.pack_id, venue=armed.venue, pair=armed.pair, mode="paper")
    ownership = project_ownership(home, identity)
    if ownership.ambiguous:
        return body(POSITION_AGE_UNKNOWN, reason=POSITION_AGE_OWNERSHIP_AMBIGUOUS)
    ticks = _paper_run_ticks(home, armed)
    counted = _position_age_last_counted(ticks)
    if counted is not _POSITION_AGE_NOT_COUNTED and counted != ownership.attributable_qty:
        return body(POSITION_AGE_UNKNOWN, reason=POSITION_AGE_HISTORY_UNCLEAR)
    if ownership.attributable_qty <= 0:
        return body(POSITION_AGE_FLAT)
    walk = _walk_position_age(ticks)
    if walk is None or walk.qty != ownership.attributable_qty:
        return body(POSITION_AGE_UNKNOWN, reason=POSITION_AGE_HISTORY_UNCLEAR)
    coin = _position_age_wallet_coin(home, armed)
    if coin is not None and coin < walk.qty:
        return body(POSITION_AGE_UNKNOWN, reason=POSITION_AGE_HISTORY_UNCLEAR)
    pack_timeframe = _preview_run(armed).timeframe  # the armed pack's, read as the tick reads it
    timeframe = pack_timeframe if isinstance(pack_timeframe, str) and pack_timeframe in TF_MS else None
    known = {"opened_bar_ts": walk.opened_bar_ts, "latest_bar_ts": walk.latest_bar_ts, "timeframe": timeframe}
    opened, latest = walk.opened_bar_ts, walk.latest_bar_ts
    if opened is None or latest is None:
        return body(POSITION_AGE_UNKNOWN, reason=POSITION_AGE_ENTRY_BAR_UNKNOWN, **known)
    if timeframe is None:
        return body(POSITION_AGE_UNKNOWN, reason=POSITION_AGE_TIMEFRAME_UNKNOWN, **known)
    span, bar_ms = latest - opened, TF_MS[timeframe]
    if span % bar_ms:
        return body(POSITION_AGE_UNKNOWN, reason=POSITION_AGE_BARS_OFF_TIMEFRAME, **known)
    return body(POSITION_AGE_HELD, age_bars=span // bar_ms, **known)
