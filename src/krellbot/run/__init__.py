"""Run engine: arm, disarm, tick, status, journal.

`tick` is the only function that talks to a venue. It:
    1. Acquires `$KRELLBOT_HOME/run/<venue>.lock`. If held, exit 0 silently
       with `another tick running` on stdout.
    2. Loads the armed packs config, then the license cache and the content
       of the packs installed from the paid catalogue.
    3. Snapshots the venue and settles, from its evidence, the unresolved
       intents of the tick's mode (``_resolve_obligations``): those whose
       Outbox record stores the mode its arms share. Another mode's intent
       waits for its own mode's tick, and one with no readable mode for the
       operator.
    4. For each armed pack on the venue: ensure a resting stop if owned > 0
       (the venue's ``place_stop``), priced by the pack's own stop rule
       (``_stop_price``). When that rule gives no price, the stop recorded at
       entry is re-placed (no stop when none is recorded) and the tick
       journals ``stop_price_unavailable``. If the venue refuses the stop or
       has no ``place_stop``, market-exit the owned qty in the same tick,
       journaling only what the venue shows executed.
    5. Acts on the latest closed bar only. Missed bars are coalesced by
       feeding every candle up to and including the latest into evaluate.run
       so indicator state includes them.
    6. Entry / exit / raise_stop per the engine rules. Before the entry
       decision the arm's equity is measured and persisted with the UTC day's
       opening value (``daily_loss``); an arm with a daily loss limit refuses
       entries with ``daily_loss_limit`` or ``loss_limit_unavailable``. Exits
       and stops are not gated by it.
    7. Journal one tick record per pack per bar, including refusals. A paper
       entry signal the sizing gates refuse (cash or the pair's minimums)
       adds ``entry_skipped`` and the figures compared to that record.
    8. If entries are blocked by the license gate, print the lapsed message.
       The gate judges an arm by its record, where its file resolves and the
       pack the tick loaded for it (``entitlements.EntryGate.blocks_arm``):
       an installed paid pack, or an unchanged copy of it (a draft, an
       agent's snapshot, a copy under any file name), is held however it was
       armed. An edited copy is not, nor one renamed to another pack id, nor
       one in ``packs/community/`` whose record lacks ``requires_license``,
       nor, on a tick whose listing of the installed packs fails, a run that
       only its content ties to one. The gate is not copy protection.

`close_position` runs the tick's exit on request (``positions.close``, the
pair typed back): under the same lock and without waiting for a bar, it
cancels the arm's stop, sells exactly the strategy-owned quantity, journals
what executed and holds new entries with ``closed_by_operator_at``.

`settle_stop_cancel_by_operator` settles an arm's stop cancel record on
request (``operations.settle_stop_cancel``) from the venue's answer only:
under the same lock it runs the tick's own read of the record
(``_reconcile_stop_cancel``). It never sends, places, cancels or sells.

`arm_pack` records a pack into config. It refuses a second pack on the same
venue+pair, refuses if the cap cannot meet the pair's costmin (paper), and
for live mode requires ``skip_confirm=True`` (web ``live.arm`` after an
operator grant that already required typed LIVE). The CLI no longer prompts
``Type LIVE to arm:`` on stdin — that path is refused with an honest
workstation-grant message (M13.5).

A downgrade never strands a live position (``storage.live_marker``). A build
that can manage live trading records the home's live-state marker before a
live arm is saved and before a live intent is committed, and when a live
tick sees the arm's position or resting stop. A build that cannot manage the
marker (older, or paper-only) is read-only for live state: ``tick`` skips
live arms before any venue call and settles no live intent, live arm and
close refuse at the live gate, ``remove_armed`` (so ``disarm_pack`` and the
workstation's live Stop), ``reconcile_intents``, ``resolve_order_by_operator``
and ``settle_stop_cancel_by_operator`` refuse, and no live record is rewritten. The
tick prints the guard's message, which names the build to reinstall and says
the stop resting at the venue stays there. Paper runs carry on.

Money is `Decimal`. No HTTP. No secret in any log/journal line.
"""

from __future__ import annotations

import dataclasses
import errno
import functools
import hashlib
import http.client
import json
import os
import re
import sqlite3
import stat
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from decimal import ROUND_DOWN, Decimal, InvalidOperation
from functools import partial
from pathlib import Path
from typing import Any

from krellbot import catalog as kb_catalog
from krellbot import config as kb_config
from krellbot import journal as kb_journal
from krellbot import paths as kb_paths
from krellbot import secrets as kb_secrets
from krellbot.application import entitlements as kb_entitlements
from krellbot.application import live_gate, live_pause
from krellbot.application.packs import decode_pack_object, read_pack_file
from krellbot.data.instruments import InstrumentMetadataError
from krellbot.domain import paper_actions
from krellbot.domain import trace as kb_trace
from krellbot.domain.spot_fill_models import declaration as fill_model
from krellbot.execution import obligations as kb_obligations
from krellbot.execution.recurring import TAKE_PROFIT, Installment, installment, previous_installment
from krellbot.execution.timing import LIMIT_WAITING
from krellbot.pack import evaluate as kb_evaluate
from krellbot.pack import lint as kb_pack_lint
from krellbot.pack.model import Candle as Candle
from krellbot.pack.spot_plan import recurring_plan, signal_rules
from krellbot.pack.venue_registry import PUBLIC_MARKETS
from krellbot.run.reconcile import (
    JournalGaps,
    OwnershipIdentity,
    asserted_stop_coids,
    journal_gaps,
    project_ownership,
    stop_fill_explained,
    stop_fill_history,
)
from krellbot.storage import live_marker, paper_tick_evidence
from krellbot.storage.database import OperationalStore, StoreError, StoreFull, tick_store_scope
from krellbot.storage.outbox import (
    ModeError,
    Outbox,
    audit_late_fill,
    audit_needs_reconcile,
    audit_partial_fill,
    audit_unknown_ack,
    audited_coids,
    dispatched_coids,
)
from krellbot.venues.base import (
    Fill,
    OrderOutcome,
    OrderRef,
    PairRules,
    ProtectiveStopRejectedError,
    Truth,
    VenueRejectedError,
)
from krellbot.venues.paper import SLIPPAGE_BPS, InsufficientQuoteCash, PaperVenue

from . import daily_loss as kb_daily_loss
from . import restored_home as kb_restored_home
from .lock import TickLock

# Tick ``intent_refused`` code when journal history for an arm cannot be attributed.
OWNERSHIP_AMBIGUOUS = "ownership_ambiguous"
# Tick ``intent_refused`` code when the snapshot listed an open order it could
# not read (``Truth.unread_orders``): it may be the arm's stop or hold base, so
# entries, stop repair and stop raise are held, and this is recorded only on a
# bar that would otherwise send one. No pending pack version is adopted on such
# a tick. Exits and Close still sell what the arm owns: the venue's read of the
# arm's stops refuses a row that may be the arm's.
OPEN_ORDERS_UNREAD = "open_orders_unread"
# Close code when, after the stop was cancelled, a sell's pair cannot be checked.
CLOSE_HELD = "close_held"
# Close code when a stop fill first seen after the cancel sold the whole position.
CLOSED_BY_STOP = "closed_by_stop"
# Close code when such a fill sold all the balance showed, but less than the journal attributes.
CLOSE_UNRESOLVED = "close_unresolved"
# Close code when the paper run a close names or first read was armed again, or
# was stopped once the close held the venue's tick lock (a stop before then is
# ``not_armed``). Nothing is cancelled or sold.
PAPER_RUN_CHANGED = "paper_run_changed"
# Tick ``intent_refused`` code (and close refusal) when the arm's stop could not
# be confirmed cancelled: the exit is held and nothing is sold.
STOP_CANCEL_FAILED = "stop_cancel_failed"
# Journal ``reason`` for a record that accounts a reconciled intent's outcome.
RECONCILED_REASON = "reconciled"
# Journal ``reason`` for the record an operator close writes (``close_position``).
CLOSE_REASON = "close"
# Obligation kind of an exit hold: a sell on an arm's pair whose order the venue
# could not establish (``Fill.order_unknown``), so it may be that arm's stop.
# It holds the arm's exits and stop repair. No venue order carries its coid, so
# only an operator resolve settles it; "executed N" journals ``stop_qty`` N.
UNLINKED_SELL_KIND = "unlinked_sell"
# Obligation kind of a stop hold: an arm's stop whose own order record, read once
# an exit or a close cancelled it, shows execution that no fill the journal
# debited or the venue listed explains. The exit sells only what the record
# leaves; the hold then keeps the arm's exits, Close, stop repair and stop raise
# (and entries on the venue and mode) back, because the journal still counts
# those units as owned. It settles once fills naming that stop are debited by
# id for all of it, or when an operator confirms the quantity the record showed
# (nothing less: the venue already said it executed); that journals ``stop_qty``
# under the stop, and a fill of that stop listed later is then held for the
# operator rather than debited a second time.
UNLISTED_STOP_KIND = "unlisted_stop_execution"
# A stop cancel in progress is recorded in a write-ahead marker file, one per
# identity under ``<home>/stop-cancels/``, before an exit or a close sends any
# cancel: it names, with their requested sizes, the arm's stops the venue's
# complete read found to cancel and the stops the snapshot showed on the pair
# that the read no longer finds resting (``cancel_stops``' ``record``). It is removed once what those stops executed has
# been read and anything no fill explains is held (``UNLISTED_STOP_KIND``). A
# run that stopped in between, or a cancel, read or hold that failed, leaves
# it: the arm's next tick, or a close, first reads the record of each of those
# orders that left the book (``stop_records``). Until it can, the arm's exits,
# Close, stop repair, stop raise and entries are held
# (``STOP_CANCEL_UNRECONCILED``). One the snapshot still shows resting is not
# proof its cancel never happened (one accepted can still show the order
# open): it stays recorded, and stop raise and entries stay held, until it
# leaves the book or an exit or a close cancels it again. An operator settles
# it only through that same read (``settle_stop_cancel_by_operator``, Check the
# stop in Operations): only the venue's record says what a cancelled stop executed.
STOP_CANCEL_DIR = "stop-cancels"
STOP_CANCEL_UNRECONCILED = "stop_cancel_unreconciled"
# What ``_reconcile_stop_cancel`` leaves of a marker: a stop that left the book
# whose record cannot be read yet (exits and Close are held too), or only stops
# the snapshot still shows resting (an exit or a close may cancel them again).
_CANCEL_UNREAD = "unread"
_CANCEL_RESTING = "resting"
_QTY_FIELD_FOR_INTENT = {
    "entry": "entry_qty",
    "exit": "exit_qty",
    "stop": "stop_qty",
    UNLINKED_SELL_KIND: "stop_qty",
    UNLISTED_STOP_KIND: "stop_qty",
}
# Tick detail key (M30.6) for a paper entry signal that the tick's two sizing
# gates refused, so nothing was sent. ``insufficient_cash``: ``cash_for_cap`` is
# below the pair's ``costmin``, so nothing is sized. ``minimum_not_met``: the
# sized quantity is below ``ordermin``, or quantity x close is below
# ``costmin``, or a registry v2 wallet's own rule (``Rules.entry``) refuses the
# buy: the order, its protective stop at the stop price, or the lot it protects
# misses the market's limits (in practice its minimum notional or size). That is
# asked before any intent is committed. The size preview
# (``application.paper``, M30.5) answers ``would_skip`` with the same codes from
# the same gates.
ENTRY_SKIPPED_KEY = "entry_skipped"
ENTRY_SKIPPED_INSUFFICIENT_CASH = "insufficient_cash"
ENTRY_SKIPPED_MINIMUM_NOT_MET = "minimum_not_met"
# Tick ``intent_refused`` code on a bar a spot plan 1.1 would buy on that this
# arm cannot run as a recurring plan: a live arm, an arm without its number, or
# a plan file that no longer passes the plan check. It buys nothing; its exits,
# stop repair and stop raise still follow its v1 rules (``signal_rules``).
PLAN_REFUSED = "plan_refused"
# Tick ``intent_refused`` code on each bar, other than an exit bar, a spot plan
# 1.1 arm finds stops on its pair other than its own resting sell for exactly
# what it owns (``Installment.protected_by``). It is also the reason of a due
# installment it holds. The arm buys nothing, sells nothing at a profit target
# and raises no stop. Its pack exit still sells what it owns.
PROTECTION_MISMATCH = "protection_mismatch"
# Why a numbered paper arm holds new buys while its strategy file cannot be read
# (``tick_rules``), as a tick ``intent_refused`` code and a due installment's
# reason, recorded on every check it holds. With ``RULES_KEPT_COPY`` its stop,
# exits and timed sales follow the copy of the bytes it armed with, so an edit
# made to the file before it was lost no longer applies. With
# ``RULES_UNAVAILABLE`` no copy matches either: it follows no rules, no candle
# is read for it (``cli``), and so its stop is not checked until the file is back.
RULES_KEPT_COPY = "strategy_file_unreadable"
RULES_UNAVAILABLE = "strategy_rules_unavailable"


# ---- coid ----------------------------------------------------------------


def coid_for(
    *,
    pack_id: str,
    pack_version: str,
    venue: str,
    pair: str,
    bar_ts: int,
    intent: str,
) -> str:
    """First 18 hex chars of sha256 over the canonical intent key."""
    raw = f"{pack_id}|{pack_version}|{venue}|{pair}|{bar_ts}|{intent}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:18]


# ---- arm -----------------------------------------------------------------


@dataclass(frozen=True)
class ArmTerms:
    """What an arm takes from a pack file that passed the arm checks (``read_arm_terms``)."""

    pair: str
    pack_id: str
    pack_version: str
    cap: Decimal
    stop: Decimal
    pack: dict


def read_arm_terms(pack_path: Path, *, venue: str, mode: str) -> ArmTerms | int:
    """The pack checks every arm makes, in ``arm_pack``'s order, then what it arms with.

    Returns 2, after printing why, when the file is missing or not a JSON
    object, the pack is legacy or fails ``pack.lint.check``, ``venue`` or
    ``mode`` is unknown, or the pack names no market for ``venue``. Reads
    only. The apply command shares the checks in ``arm_terms_from_pack``.
    """
    if not pack_path.exists():
        # Do not interpolate pack_path: CodeQL treats path args reachable
        # from the web live.arm entry as sensitive for clear-text logging.
        print("no such pack", flush=True)
        return 2
    try:
        pack_data = json.loads(pack_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        print("invalid JSON", flush=True)
        return 2
    return arm_terms_from_pack(pack_data, venue=venue, mode=mode)


def arm_terms_from_pack(pack_data: object, *, venue: str, mode: str) -> ArmTerms | int:
    """Check the very same pack bytes the caller has decoded and identified."""
    if not isinstance(pack_data, dict):
        print("pack must be a JSON object", flush=True)
        return 2
    if kb_pack_lint.is_legacy(pack_data):
        print("legacy: not runnable", flush=True)
        return 2
    if mode == "paper" and recurring_plan(pack_data):
        errors = kb_pack_lint.check_document(pack_data)
    else:
        errors = kb_pack_lint.check(pack_data)
    if errors:
        for err in errors:
            print(f"{err['field']}: {err['message']}", flush=True)
        return 2

    from krellbot.pack.venue_registry import paper_venues

    admitted = paper_venues(pack_data.get("venue_registry_version", 1)) if mode == "paper" else kb_secrets.VENUES
    if venue not in admitted:
        print(f"unknown venue: {venue}", flush=True)
        return 2
    if mode not in {"paper", "live"}:
        print(f"unknown mode: {mode}", flush=True)
        return 2

    markets = pack_data.get("markets") or []
    market = next((m for m in markets if m.get("venue") == venue), None)
    if market is None:
        print(f"pack has no market for {venue}", flush=True)
        return 2
    pair = str(market.get("pair", ""))

    pack_id = str(pack_data.get("id", ""))
    pack_version = str(pack_data.get("version", ""))
    cap = Decimal(str(pack_data["risk"]["max_account_pct"]))
    stop_block = pack_data.get("risk", {}).get("stop", {}) or {}
    # Compute the stop. The engine stores a Decimal; the broker will quantize.
    if stop_block.get("type") == "pct":
        stop = Decimal(str(stop_block["pct"]))
    elif stop_block.get("type") == "atr":
        stop = Decimal(str(stop_block.get("mult", "1")))
    else:
        stop = Decimal(0)
    return ArmTerms(pair=pair, pack_id=pack_id, pack_version=pack_version, cap=cap, stop=stop, pack=pack_data)


def _read_paper_arm_terms(pack_path: Path, *, venue: str) -> tuple[ArmTerms | int, bytes | None]:
    """``read_arm_terms`` for a paper arm, from one read: the terms and the bytes they were checked from.

    The arm digests and keeps those very bytes, so the copy its ticks follow
    while the file cannot be read (``tick_rules``) is what passed the checks,
    even if the file changes before the arm is saved. The file must be one a
    tick can read: a regular file of at most ``MAX_REVISION_BYTES``.
    """
    if not pack_path.exists():
        print("no such pack", flush=True)
        return 2, None
    raw = _rules_bytes(pack_path)
    if raw is None:
        print("pack cannot be read", flush=True)
        return 2, None
    try:
        pack_data = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):
        print("invalid JSON", flush=True)
        return 2, None
    return arm_terms_from_pack(pack_data, venue=venue, mode="paper"), raw


def paper_cash_refusal(paper_balance: Decimal | None, cap: Decimal) -> int | None:
    """``arm_pack``'s paper balance checks: 2 without a positive balance, 1 when ``cap`` cannot meet the minimum.

    ``None`` when the balance passes. Prints why, as ``arm_pack`` does.
    """
    if paper_balance is None:
        print("paper arm requires --paper-balance", flush=True)
        return 2
    if paper_balance <= Decimal(0):
        print("paper-balance must be positive", flush=True)
        return 2
    # Cap must be able to meet costmin: rough check uses a floor of
    # $1 per unit. We don't know the price without a candle feed, so we
    # require paper_balance * cap / 100 >= 0.5 USD (costmin floor).
    cash_for_cap = paper_balance * cap / Decimal(100)
    if cash_for_cap < Decimal("0.5"):
        print("cap cannot meet the pair minimum", flush=True)
        return 1
    return None


def armed_record(
    pack_path: Path,
    terms: ArmTerms,
    *,
    venue: str,
    mode: str,
    paper_balance: Decimal | None,
    requires_license: bool,
    armed_at_ts: int,
    pack_bytes: bytes | None = None,
    home: Path | None = None,
) -> kb_config.ArmedPack:
    """The record an arm of ``pack_path`` saves: the sha256 of its bytes, ``terms``, and a new arm number.

    ``save_config`` gives the arm its number (``NEW_ARM_ID``), so it is another
    run than any earlier arm here, even within the same second.
    """
    raw = pack_path.read_bytes() if pack_bytes is None else pack_bytes
    sha = hashlib.sha256(raw).hexdigest()
    if not requires_license and home is not None and not kb_catalog.is_community(pack_path, home):
        verified_paid = kb_entitlements.verified_paid_packs(home)
        if verified_paid:
            requires_license = kb_entitlements.matches_verified_paid_pack(
                kb_entitlements.pack_from_bytes(raw), verified_paid
            )
    return kb_config.ArmedPack(
        pack_path=str(pack_path),
        pack_sha256=sha,
        pack_id=terms.pack_id,
        pack_version=terms.pack_version,
        venue=venue,
        pair=terms.pair,
        cap=terms.cap,
        stop=terms.stop,
        mode=mode,
        starting_cash=paper_balance if mode == "paper" else None,
        requires_license=bool(requires_license),
        armed_at_ts=armed_at_ts,
        arm_id=kb_config.NEW_ARM_ID,
    )


def arm_pack(
    pack_path: Path | str,
    *,
    venue: str,
    mode: str,
    paper_balance: Decimal | None = None,
    requires_license: bool | None = None,
    confirm_fn: Callable[[], str] | None = None,
    key_check: Callable[[str], Any] | None = None,
    home: Path | None = None,
    skip_confirm: bool = False,
    read_loss_basis: Callable[[str, str], Decimal | None] | None = None,
    freeze_generation: int | None = None,
) -> int:
    """Arm a pack on a venue. Returns 0 on success, 1 on refusal, 2 on bad input.

    ``key_check`` is injected so tests don't touch the network. The CLI wires
    ``cli_keys._probe`` for live attempts that still run key diagnostics.

    ``skip_confirm`` is required for a successful live arm: the web
    ``live.arm`` path sets it after the operator typed LIVE to grant
    authorization. Without it, live arm refuses with a workstation-grant
    message instead of blocking on ``Type LIVE to arm:`` stdin.
    ``confirm_fn`` is retained for call-site compatibility and is never
    invoked for live confirmation.
    """
    from krellbot.venues.base import WithdrawCapableError

    home = Path(home) if home is not None else kb_paths.home()
    delegated = freeze_generation is not None
    if mode == "paper" and not delegated:
        start = live_gate.freeze_state(home)
        if start.engaged:
            print("paper refused: kill_switch_engaged", flush=True)
            return 1
        freeze_generation = start.generation
    pack_path = Path(pack_path)
    pack_bytes = None
    if mode == "paper":
        terms, pack_bytes = _read_paper_arm_terms(pack_path, venue=venue)
    else:
        terms = read_arm_terms(pack_path, venue=venue, mode=mode)
    if isinstance(terms, int):
        return terms
    pair, pack_id, pack_version, cap, stop = terms.pair, terms.pack_id, terms.pack_version, terms.cap, terms.stop

    from krellbot.application.paper import venue_mode_refusal

    conflict = venue_mode_refusal(home, venue, mode)
    try:
        config = kb_config.load_config(home)
        if config.unread_numbers or config.unread_file:
            raise ValueError("unread run configuration")
    except (ArithmeticError, OSError, TypeError, ValueError, RecursionError):
        print("Krellbot cannot read config.json to verify the saved runs.", flush=True)
        return 1
    if kb_config.find_armed(config, venue, pair) is not None or kb_config.unread_market(config, venue, pair):
        print(f"already armed: {venue} {pair}", flush=True)
        return 1
    if conflict:
        if mode == "live" and live_gate.release_policy.paper_only_release_active():
            print(f"live refused: {live_gate.release_policy.paper_only_message()}", flush=True)
        print(conflict, flush=True)
        return 1

    if mode == "live":
        gate_result = live_gate.check_live_send(home, venue=venue, pair=pair)
        if not gate_result.ok:
            if gate_result.code in (
                live_gate.CODE_PAPER_ONLY_RELEASE,
                live_gate.CODE_LIVE_DISABLED,
                live_gate.CODE_LIVE_READ_ONLY,
                live_gate.CODE_RESTORE_UNCONFIRMED,
            ):
                print(f"live refused: {gate_result.message}", flush=True)
            else:
                print(f"live refused: {gate_result.code}", flush=True)
            return 1
        # Must have a stored key for this venue.
        try:
            kb_secrets.get(venue)
        except FileNotFoundError:
            print(f"no key stored for {venue}", flush=True)
            return 1
        except (ValueError, PermissionError) as exc:
            print(f"could not read key for {venue}: {type(exc).__name__}", flush=True)
            return 1
        # Permissions must be trade-yes, withdraw-no.
        if key_check is None:
            print("live arm requires a key_check callable", flush=True)
            return 1
        try:
            perms = key_check(venue)
        except WithdrawCapableError:
            print(f"{venue}: key can withdraw; trade-only keys refused", flush=True)
            return 1
        except (OSError, RuntimeError, ValueError, TypeError):
            print(f"{venue}: key check failed", flush=True)
            return 1
        # Check `can_withdraw` BEFORE `can_trade` so a confirmed-withdraw
        # key reports "withdraw is on" (the actual cause) instead of
        # collapsing to the generic "trade is off" — without changing
        # the engine's refusal contract: every non-`trade_only` outcome
        # still returns 1.
        if getattr(perms, "can_withdraw", False):
            print(f"{venue}: withdraw is on; trade-only keys refused", flush=True)
            return 1
        if perms is None or not getattr(perms, "can_trade", False):
            print(f"{venue}: trade is off", flush=True)
            return 1
        if stop <= Decimal(0):
            print("live arm requires a stop", flush=True)
            return 1
        if cap <= Decimal(0):
            print("live arm requires a cap > 0", flush=True)
            return 1
        # Live arm confirmation lives on the workstation grant (typed LIVE).
        # Do not prompt CLI stdin ``Type LIVE to arm:`` (M13.5). Web
        # ``live.arm`` passes skip_confirm=True after the grant check.
        _ = confirm_fn  # retained for API compatibility; never used for LIVE
        if not skip_confirm:
            print(
                "live arm uses the workstation grant; use live.arm in the web "
                "workstation (CLI does not prompt Type LIVE)",
                flush=True,
            )
            return 1
        basis = read_loss_basis(venue, pair) if read_loss_basis is not None else None
        if not config.live_first_armed:
            config.live_first_armed = True

    if requires_license is None:
        requires_license = kb_catalog.requires_license_for(pack_path, home)

    if mode == "paper":
        refused = paper_cash_refusal(paper_balance, cap)
        if refused is not None:
            return refused

    def save_refusal() -> str:
        # Preserve the exact-market diagnostic when a concurrent writer won it.
        conflict = venue_mode_refusal(home, venue, mode)
        if conflict:
            try:
                if kb_config.find_armed(kb_config.load_config(home), venue, pair) is None:
                    return conflict
            except (ArithmeticError, OSError, TypeError, ValueError, RecursionError):
                return conflict
        message = f"already armed: {venue} {pair}"
        return f"{message}. {conflict}" if conflict else message

    kb_paths.ensure_layout()
    armed = armed_record(
        pack_path,
        terms,
        venue=venue,
        mode=mode,
        paper_balance=paper_balance,
        requires_license=bool(requires_license),
        armed_at_ts=int(_now_seconds()),
        pack_bytes=pack_bytes,
        home=home,
    )
    if mode == "live":
        # The balance request can outlast the grant or an operator stop.
        if read_loss_basis is not None:
            gate_result = live_gate.check_live_send(home, venue=venue, pair=pair)
            if not gate_result.ok:
                print(f"live refused: {gate_result.code}", flush=True)
                return 1
        armed.live_loss_basis = str(basis) if basis is not None else "unavailable"
        # The marker names the build that may manage this arm before the arm
        # exists, and its lock is held until the arm is saved, so a disarm
        # listing this venue again sees either both or neither.
        try:
            with live_marker.locked(home):
                live_marker.raise_marker(home, venue, {live_marker.REASON_ARM})
                config.armed.append(armed)
                kb_config.save_config(home, config)
        except StoreError as exc:
            print(f"live refused: {exc.code}", flush=True)
            return 1
        except kb_config.ConfigConflict:
            # Another writer may have armed a different pair in the opposite mode.
            # Nothing was saved. Settle the marker against the winning snapshot.
            _settle_live_state(home, venue)
            print(save_refusal(), flush=True)
            return 1
        except kb_config.ArmCountUntrusted:
            # Nothing was saved: the marker lists what the venue holds, and the
            # arm fails as any save that cannot be made does.
            _settle_live_state(home, venue)
            raise
    else:
        # The copy a tick follows while the file cannot be read: the bytes checked above.
        kb_config._pin_pack(home, armed, pack_bytes)
        config.armed.append(armed)
        config.entry_generation = freeze_generation
        try:
            kb_config.save_config(home, config)
        except live_gate.EntryFrozen:
            if delegated:
                raise
            print("paper refused: kill_switch_engaged", flush=True)
            return 1
        except kb_config.ConfigConflict:
            print(save_refusal(), flush=True)
            return 1
    print(f"armed {pack_id} {pack_version} on {venue} {pair}", flush=True)
    return 0


# What ``remove_armed`` did with the record on a venue and pair.
REMOVE_DISARMED = "disarmed"
REMOVE_NOT_ARMED = "not_armed"
REMOVE_OTHER_MODE = "other_mode"
REMOVE_LIVE_REFUSED = "live_refused"
REMOVE_ARMED_AGAIN = "armed_again"


@dataclass(frozen=True)
class Removal:
    """What ``remove_armed`` did: ``code`` is one of the ``REMOVE_*`` codes above.

    ``armed`` is the record the removal read (``None`` when nothing was armed
    there): the one removed, or the one that refused it. ``detail`` is the
    guard's words for ``live_refused`` and the conflict's for ``armed_again``.
    """

    code: str
    armed: kb_config.ArmedPack | None = None
    detail: str = ""


def remove_armed(home: Path, *, venue: str, pair: str, mode: str | None = None) -> Removal:
    """Remove the armed record on ``venue`` ``pair`` from config.json: the step every disarm of a run shares.

    It reads the first record on the market, as ``kb_config.find_armed`` does.
    All records there must match the requested mode, or the first record's
    mode when none was requested. A mismatch refuses the whole removal
    (``other_mode``) before retiring a paper run or changing live state. When
    that first record is live, a build that cannot manage the home's live
    state removes nothing (``live_refused``, with ``live_marker.guard``'s
    words). Otherwise every record on the market is removed in one save, and
    when another writer armed it again meanwhile nothing is written
    (``armed_again``).

    It takes no lock, sends nothing to a venue and does not list the venue's
    live state again: after a live removal the caller runs
    ``_settle_live_state``, once it holds no lock on the venue.
    """
    config = kb_config.load_config(home)
    found = kb_config.find_armed(config, venue, pair)
    if found is None:
        return Removal(REMOVE_NOT_ARMED)
    expected_mode = found.mode if mode is None else mode
    for arm in config.armed:
        if arm.venue == venue and arm.pair == pair and arm.mode != expected_mode:
            return Removal(REMOVE_OTHER_MODE, arm)
    if found.mode == "live":
        guard = live_marker.guard(home)
        if guard.blocked:
            return Removal(REMOVE_LIVE_REFUSED, found, guard.message(venue))
    if found.mode == "paper":
        from krellbot.run import transient

        config.holding_entries = True
        if not transient.bound(home, found):
            config.retiring = found
    config.armed = [a for a in config.armed if not (a.venue == venue and a.pair == pair)]
    try:
        kb_config.save_config(home, config)
    except kb_config.ConfigConflict as exc:
        return Removal(REMOVE_ARMED_AGAIN, found, str(exc))
    return Removal(REMOVE_DISARMED, found)


def disarm_pack(
    *,
    venue: str,
    pair: str,
    home: Path | None = None,
) -> int:
    """Remove an armed record. Returns 0 on success, 1 if not armed or refused.

    A live record is never removed by a build that cannot manage the home's
    live state (``storage.live_marker``). After a live disarm, a build that
    can manage it lists the venue's live state again, so the marker clears
    once nothing live remains there. The workstation's live Stop
    (``application.paper.stop_live_run``) removes a live record through the
    same ``remove_armed``.
    """
    home = Path(home) if home is not None else kb_paths.home()
    removal = remove_armed(home, venue=venue, pair=pair)
    if removal.code == REMOVE_OTHER_MODE:
        print(f"not disarmed: conflicting run modes for {venue} {pair}", flush=True)
        return 1
    if removal.code == REMOVE_LIVE_REFUSED:
        print(f"live refused: {removal.detail}", flush=True)
        return 1
    if removal.code == REMOVE_ARMED_AGAIN:
        print(f"not disarmed: {removal.detail}", flush=True)
        return 1
    if removal.code != REMOVE_DISARMED or removal.armed is None:
        print(f"not armed: {venue} {pair}", flush=True)
        return 1
    if removal.armed.mode == "live":
        _settle_live_state(home, venue)
    print(f"disarmed {venue} {pair}", flush=True)
    return 0


def set_stop(
    *,
    venue: str,
    pair: str,
    new_stop: Decimal,
    home: Path | None = None,
) -> int:
    """Raise this run's resting paper stop through ``PaperService.raise_stop``. Never writes ``armed.stop``."""
    from krellbot.application.paper import PaperService

    home = Path(home) if home is not None else kb_paths.home()
    result = PaperService(home=home).raise_stop(venue=venue, pair=pair, new_stop=new_stop)
    print(result.message, flush=True)
    return 0 if result.ok else 1


# ---- paper send + fault-fill audit ---------------------------------------


def _paper_send_via_outbox(
    *,
    home: Path,
    mode: str,
    coid: str,
    body: str,
    send: Callable[[str, str], None],
    journal_sink: Callable[[dict], Path] | None = None,
) -> str:
    """Commit-then-send a paper order through the Outbox.

    Refuses for non-paper mode by raising ``ModeError``; live arms bypass
    the Outbox entirely and write no ``paper-<venue>.json``. The Outbox
    is the boundary that prevents double-sends across restarts: a second
    call for an already-sent coid returns ``"already_sent"`` without
    invoking ``send``; a committed-but-not-sent coid returns
    ``"needs_reconcile"`` and we record the audit so the next tick can
    reconcile from the venue's snapshot.
    """
    if mode != "paper":
        raise ModeError(f"paper-send invoked in mode={mode!r}; only paper arms route through the outbox")
    store = OperationalStore(home / "ops.sqlite")
    state = Outbox(store).dispatch(coid, body, send, mode=mode, venue=None)
    if state == "needs_reconcile":
        audit_needs_reconcile(store, coid=coid)
        if journal_sink is not None:
            try:
                journal_sink(
                    {
                        "kind": "needs_reconcile",
                        "coid": coid,
                        "body": body,
                    }
                )
            except (ValueError, TypeError):
                pass
    return state


def _paper_dispatch_place(
    *,
    home: Path,
    mode: str,
    coid: str,
    body: str,
    venue_obj: Any,
) -> tuple[str, OrderRef | None]:
    """Thin wrapper that forwards ``_dispatch_place`` with ``mode="paper"``."""
    return _dispatch_place(
        home=home,
        mode="paper",
        venue=None,
        coid=coid,
        body=body,
        venue_obj=venue_obj,
    )


class _RunHeld(Exception):
    """A local pause, stop or new run preceded this buy. ``reason`` is what a scheduled buy records."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class _EntryBusy(Exception):
    """The entry lock stayed busy, so nothing was committed: neither a hold nor a freeze refused this buy."""


class _EntryUnderWalletRule(Exception):
    """A registry v2 wallet's own rule refuses this buy (``PaperVenue.entry_rule_refused``): nothing was committed."""


@contextmanager
def _paper_entry_gate(home: Path, generation: int | None) -> Iterator[None]:
    """The entry lock, then the freeze check under it. A lock that stays busy is not a freeze."""
    with live_gate.entry_lock(home) as acquired:
        if not acquired:
            raise _EntryBusy
        with live_gate.entry_commit(home, generation):
            yield


def _limit_run_hold(home: Path, armed: kb_config.ArmedPack, generation: int | None) -> str | None:
    """What a scheduled buy's write boundary would refuse now (``_dispatch_place``), for a limit that waits.

    In the buy's order: "frozen" when the entry freeze is engaged or is not
    the one the tick began with, or a paper loss limit holds; "stopped" when
    the run's record is gone or is another run; "paused" when its holds
    changed or it may not buy. None otherwise. It takes no lock and writes
    nothing: the next bar compares the generations the limit recorded, and
    the next paper loss check engages the freeze.
    """
    from krellbot.application import global_loss

    state = live_gate.freeze_state(home)
    if state.engaged or type(generation) is not int or state.generation != generation:
        return "frozen"
    if global_loss.enabled(home):
        # As ``live_gate.entry_decision`` reads it for a buy. One it cannot read holds.
        try:
            if global_loss.refusal(home) is not None:
                return "frozen"
        except (OSError, ValueError, TypeError, ArithmeticError):
            return "frozen"
    try:
        current = kb_config.find_armed(kb_config.load_config(home), armed.venue, armed.pair)
    except (OSError, ValueError):
        current = None
    if current is None or not _same_run(current, armed):
        return "stopped"
    if current.hold_generation != armed.hold_generation or not paper_actions.transition(
        paper_actions.spot_state(current), "buy"
    ):
        return "paused"
    return None


def _dispatch_place(
    *,
    home: Path,
    mode: str,
    venue: str | None,
    coid: str,
    body: str,
    venue_obj: Any,
    identity: dict | None = None,
    track: bool = False,
    entry_generation: int | None = None,
    scheduled: Installment | None = None,
    entry_arm: kb_config.ArmedPack | None = None,
    paper_exit_ids: set[str] | None = None,
) -> tuple[str, OrderRef | None]:
    """Commit-before-send dispatch for every ``place_*`` call.

    Both paper and live arms route through here. Paper takes the same
    Outbox path as before; live goes through the same Outbox so a
    coid is durable in ``<home>/ops.sqlite`` BEFORE the venue call.
    On ``needs_reconcile`` the helper records the audit and returns
    ``"needs_reconcile"`` without invoking ``venue_obj``. ``StoreError``
    is propagated; the caller is responsible for refusing before any
    venue call.

    ``track`` marks the committed intent for reconcile after its commit and
    before the venue call, for an order whose acknowledgement proves nothing
    about what executed. It is then an obligation until ``order_outcome`` (or
    the operator) settles it, wherever the process stops after the send.
    """
    if scheduled is not None and mode != "paper":
        raise ModeError("scheduled orders are paper-only")
    captured: list[OrderRef | None] = [None]
    store = OperationalStore(home / "ops.sqlite")

    def _send(c: str, b: str) -> None:
        if track:
            audit_needs_reconcile(store, coid=c)
        payload = json.loads(b)
        kind = str(payload.get("kind", ""))
        if scheduled is not None:
            scheduled.coid = c
        if kind == "entry":
            captured[0] = venue_obj.place_entry_with_stop(
                c,
                Decimal(str(payload["qty"])),
                Decimal(str(payload["stop"])),
                pair=str(payload["pair"]),
                **({"order": scheduled} if scheduled is not None else {}),
            )
        elif kind == "exit":
            scope = venue_obj.exit_stops(paper_exit_ids) if paper_exit_ids is not None else nullcontext()
            with scope:
                captured[0] = venue_obj.place_exit(
                    c,
                    Decimal(str(payload["qty"])),
                    pair=str(payload["pair"]),
                    **({"order": scheduled} if scheduled is not None else {}),
                )
        elif kind == "stop":
            captured[0] = venue_obj.place_stop(
                c,
                Decimal(str(payload["qty"])),
                Decimal(str(payload["stop"])),
                pair=str(payload["pair"]),
            )

    if identity:
        # Owner context travels in the committed intent itself, durable before
        # any send, so a later process can attribute the outcome.
        body = json.dumps({**json.loads(body), **identity}, separators=(",", ":"), sort_keys=True)
    if mode == "live":
        # The marker records the live intent before its commit. A new entry is
        # refused (``StoreError``, before any venue call) when it cannot be
        # recorded; an exit or stop protects what is already held, so it is sent.
        try:
            live_marker.raise_marker(home, venue or "unscoped", {live_marker.REASON_OUTBOX_INTENT})
        except StoreError as exc:
            if json.loads(body).get("kind") == "entry":
                raise
            print(f"live-state marker not updated: {exc.code}", flush=True)
    # Only the local paper buy holds the entry lock. Cover the durable
    # intent, simulated fill and sent marker together. Stops and exits can
    # still run under a freeze, including after an interrupted entry.
    guard = nullcontext()
    prices = nullcontext()
    priced: dict | None = None
    if mode == "paper" and json.loads(body).get("kind") == "entry":
        if entry_generation is None:
            entry_generation = live_gate.freeze_state(home).generation
        guard = _paper_entry_gate(home, entry_generation)
        if isinstance(venue_obj, PaperVenue) and coid not in dispatched_coids(store):
            # Every price is read first, so a pause, stop or freeze never waits on a provider.
            prices = venue_obj.entry_prices(coid, str(json.loads(body)["pair"]))
            if venue in PUBLIC_MARKETS:
                priced = json.loads(body)
    try:
        with prices, guard:
            if mode == "paper" and entry_arm is not None:
                # Under the lock, which a local pause or stop also takes: one saved before this commit wins.
                current = kb_config.find_armed(kb_config.load_config(home), entry_arm.venue, entry_arm.pair)
                if current is None or not _same_run(current, entry_arm):
                    raise _RunHeld("stopped")
                if current.hold_generation != entry_arm.hold_generation or not paper_actions.transition(
                    paper_actions.spot_state(current), "buy"
                ):
                    raise _RunHeld("paused")
            if priced is not None and venue_obj.entry_rule_refused(
                coid, Decimal(str(priced["qty"])), Decimal(str(priced["stop"])), pair=str(priced["pair"])
            ):
                # A registry v2 wallet would refuse it after the commit: the order, its
                # protective stop or the lot it protects misses the market's limits. Asked on
                # the same reads, before anything is committed, so no intent is left behind.
                raise _EntryUnderWalletRule
            state = Outbox(store).dispatch(coid, body, _send, mode=mode, venue=venue)
    except ProtectiveStopRejectedError:
        audit_needs_reconcile(store, coid=coid)
        raise
    if state == "needs_reconcile":
        audit_needs_reconcile(store, coid=coid)
    return state, captured[0]


def _audit_paper_fault_fills(*, home: Path, venue_obj: Any) -> None:
    """Classify venue fills for paper mode and write late_fill / unknown_ack audits.

    A fill whose coid is in the Outbox's dispatched set but matches no
    currently-open order is a late fill (the position was already exited
    or the stop was cancelled). A fill whose coid is not in the dispatched
    set at all is an unknown ack — the venue reported a coid we never
    generated; we audit it but do not resubmit.
    """
    try:
        snap = venue_obj.snapshot()
    except (InstrumentMetadataError, RuntimeError, ValueError, OSError):
        # Metadata refusals and transient venue errors must not crash the
        # tick; the audit is best-effort and the next tick can re-run it.
        return
    store = OperationalStore(home / "ops.sqlite")
    dispatched = dispatched_coids(store)
    already = audited_coids(store, kinds=("late_fill", "unknown_ack"))
    fills = list(getattr(snap, "recent_fills", []) or [])
    open_coids = {getattr(o, "coid", None) for o in (getattr(snap, "open_orders", []) or [])}
    for fill in fills:
        coid = getattr(fill, "coid", None)
        if not coid or coid in already:
            continue
        qty = str(getattr(fill, "qty", "0"))
        price = str(getattr(fill, "price", "0"))
        ts_ms = int(getattr(fill, "ts_ms", 0))
        if coid not in dispatched:
            audit_unknown_ack(store, coid=coid, qty=qty, price=price, ts_ms=ts_ms)
        elif coid not in open_coids:
            audit_late_fill(store, coid=coid, qty=qty, price=price, ts_ms=ts_ms)


# ---- tick ----------------------------------------------------------------


def _backfill_paid_arms(
    home: Path, arms: list[kb_config.ArmedPack], gate: kb_entitlements.EntryGate
) -> set[tuple[str, str]]:
    """Save verified legacy provenance before buying, or return the markets still held."""
    verified: dict[tuple[str, str], kb_config.ArmedPack] = {}
    for arm in arms:
        if arm.requires_license:
            continue
        kept = _kept_copy(home, arm) if _is_digest(arm.pack_sha256) else None
        if gate.can_backfill(arm, kept):
            verified[arm.venue, arm.pair] = arm
    if not verified:
        return set()
    try:
        saved = kb_config.save_paid_provenance(home, list(verified.values()))
    except (OSError, ValueError, TypeError, ArithmeticError, RecursionError):
        saved = set()
    for market in saved:
        verified[market].requires_license = True
    return verified.keys() - saved


@tick_store_scope()
def tick(
    *,
    venue: str,
    venue_obj: Any,
    reader: Callable[[str, str], list],
    journal_sink: Callable[[dict], Path] | None = None,
    clock: Callable[[], float] | None = None,
    home: Path | None = None,
    transport: Any | None = None,
    on_pack_completed: Callable[[str, str], None] | None = None,
    tick_lock: TickLock | None = None,
) -> int:
    """Run one tick. Returns 0 on success, 1 on refusal.

    `venue_obj` is duck-typed: it must satisfy the Venue protocol surface.
    `journal_sink` defaults to `journal.append` (which requires the required
    keys). Tests inject a recording sink. `transport` defaults to a no-op
    so the CLI does not need to wire one; tests inject a spy to assert that
    telemetry calls happen (or do not happen) when expected.

    `tick_lock` is the venue's `TickLock` when the caller already holds it:
    `cli._tick_one_venue` takes it before it builds the venue, so the paper
    wallet it loads cannot change before the tick saves it. The tick then
    uses that lock and leaves releasing it to the caller. Without one the
    tick takes the venue's lock itself, and refuses when another holder has it.

    Refusal order (the brief):
      1. live gate (A1) — refuses BEFORE any ``venue_obj`` attribute.
      2. store open (C3) — refuses BEFORE any ``venue_obj`` attribute.
      3. per-venue send (C4) — catches ``StoreError`` before generic
         ``RuntimeError``, so a commit failure refuses without a place.
    """
    home = Path(home) if home is not None else kb_paths.home()
    initial_freeze = live_gate.freeze_state(home)
    journal = journal_sink if journal_sink is not None else kb_journal.append
    now = clock() if clock is not None else _now_seconds()

    lock = tick_lock if tick_lock is not None else TickLock(home, venue)
    if not lock.acquire():
        print("another tick running", flush=True)
        return 0

    try:
        kb_paths.ensure_layout()
        from krellbot.run import transient

        armed_for_venue = [a for a in kb_config.tick_records(home) if a.venue == venue]
        armed_for_venue = transient.for_engine(home, venue, venue_obj, armed_for_venue)
        if not armed_for_venue:
            print(f"no armed packs for {venue}", flush=True)
            return 0

        # A0: live state this build cannot manage (``storage.live_marker``) is
        # read-only, before the live gate and any venue_obj attribute access.
        # Live arms are not ticked and their records are not rewritten; no
        # live intent is settled. Paper arms tick on.
        guard = live_marker.guard(home)
        skipped_live = False
        if guard.blocked:
            skipped_live = any(a.mode == "live" for a in armed_for_venue)
            if skipped_live or guard.covers(venue):
                print(f"live read-only: {guard.message(venue)}", flush=True)
            armed_for_venue = [a for a in armed_for_venue if a.mode != "live"]
            if not armed_for_venue:
                return 1

        # A1: live gate comes BEFORE any venue_obj attribute access.
        # The kill switch alone lets the tick run as paper does: entries are
        # suppressed below while exits, stop repair, raise_stop and reconcile
        # run. A kill-switch refusal here is the restore fence: nothing
        # sends, tick succeeds (rc=0).
        fenced_live = False
        ungranted: set[str] = set()
        for live_armed in armed_for_venue:
            if live_armed.mode != "live":
                continue
            gate_result = live_gate.check_live_tick(
                home, venue=venue, pair=live_armed.pair, entries_paused=live_armed.entries_paused
            )
            if gate_result.ok:
                continue
            if gate_result.code == live_gate.CODE_KILL_SWITCH:
                _record_tick(
                    journal,
                    now=int(now),
                    venue=venue,
                    pack=live_armed.pack_id,
                    bar_ts=0,
                    detail={
                        "reason": "live_fenced",
                        "mode": live_armed.mode,
                        "code": gate_result.code,
                        "pair": live_armed.pair,
                    },
                )
                fenced_live = True
                continue
            print(f"live refused: {gate_result.code}", flush=True)
            _record_tick(
                journal,
                now=int(now),
                venue=venue,
                pack=live_armed.pack_id,
                bar_ts=0,
                detail={
                    "reason": "live_refused",
                    "mode": live_armed.mode,
                    "code": gate_result.code,
                    "pair": live_armed.pair,
                },
            )
            if gate_result.code != live_gate.CODE_LIVE_NOT_AUTHORIZED:
                return 1
            ungranted.add(live_armed.pair)
        if fenced_live:
            return 0
        if ungranted:
            # A missing market grant is local. Never turn mixed-mode arms
            # into a valid adapter selection by filtering out a live arm.
            if _settling_mode(armed_for_venue) != "live":
                return 1
            armed_for_venue = [arm for arm in armed_for_venue if arm.pair not in ungranted]
            if not armed_for_venue:
                return 1

        # C3: store open BEFORE any venue call.
        try:
            OperationalStore(home / "ops.sqlite").connect()
        except StoreError as exc:
            print(f"store refused: {exc.code}", flush=True)
            for live_armed in armed_for_venue:
                _record_tick(
                    journal,
                    now=int(now),
                    venue=venue,
                    pack=live_armed.pack_id,
                    bar_ts=0,
                    detail={
                        "reason": "store_refused",
                        **_paper_model(live_armed.mode, {}),
                        "mode": live_armed.mode,
                        "code": exc.code,
                        "intent_refused": exc.code,
                        "pair": live_armed.pair,
                    },
                )
            return 1

        # The scheduler chose its adapter from an earlier config read. Check
        # against this lock's arms before using any evidence or sending.
        mode = _settling_mode(armed_for_venue)
        if mode is None or not _adapter_matches(venue_obj, mode, scheduled=tick_lock is not None):
            print("tick refused: unknown or conflicting venue mode", flush=True)
            return 0 if mode is None and tick_lock is None else 1

        # The license cache and the installed paid packs' content, read once
        # before any venue call (``application.entitlements``).
        license_gate = kb_entitlements.entry_gate(home, now=now)
        provenance_held = _backfill_paid_arms(home, armed_for_venue, license_gate)
        if provenance_held:
            print("Paid pack identity not saved: entries off, exits on", flush=True)

        snap = venue_obj.snapshot()
        # Settle durable intents from venue evidence before any new decision,
        # independent of signals, bars or which packs are armed now, but only
        # those of the mode the armed packs and adapter share.
        stops_seen = _resolve_obligations(
            home,
            venue=venue,
            venue_obj=venue_obj,
            snap=snap,
            journal=journal,
            now=now,
            mode=mode,
            paper_intents_only=guard.blocked,
        )
        snap = venue_obj.snapshot()
        obligations_view = kb_obligations.read_obligations(home)
        # A restored home's hold on this venue (``run.restored_home``), read
        # once for its live arms. Paper arms never read it.
        restore_hold = live_gate.restore_hold(home, venue) if any(a.mode == "live" for a in armed_for_venue) else None
        snap_balances = _snapshot_balances(snap)
        all_orders = _snapshot_orders(snap)
        orders_unread = _snapshot_unread(snap)
        unread_rows = _snapshot_unread_rows(snap)
        fills_before = {f.coid for f in (snap.recent_fills or [])}
        fill_context: dict[str, dict] = {}
        warned = False
        # C4: per-pack refusal on StoreError during a venue send.
        pack_intent_refused: dict[str, str] = {}
        any_refused = skipped_live or bool(ungranted)
        # Daily-loss gate: this venue's per-arm equity states (None when the
        # file cannot be read: an arm with a limit then holds entries and the
        # file is left as it is), and this tick's updates to them.
        loss_states = kb_daily_loss.read_states(home, venue)
        loss_updates: dict[str, dict] = {}

        for arm_order_index, armed in enumerate(armed_for_venue):
            # A numbered paper arm whose file cannot be read follows the rules it
            # armed with and holds new buys (``tick_rules``). Live arms read as before.
            _keep_missing_copy(home, armed)
            pack, rules_held = tick_rules(home, armed)
            rules_missing = not pack
            if rules_missing:
                rules_held = RULES_UNAVAILABLE
            # Holds new entries only, for an arm the gate judges a run of an
            # installed paid pack (by its record, its file, or the content
            # loaded just above). Stops and exits never ask.
            blocked = license_gate.blocks_arm(armed, pack)
            schedule = None
            plan_refused: str | None = None
            if isinstance(pack, dict) and pack.get("schema_version") == 1.1:
                # The signal evaluator never reads a 1.1 document: it gets the
                # plan's v1 rules, whether or not this arm can run the plan.
                if (
                    armed.mode == "paper"
                    and armed.arm_id
                    and recurring_plan(pack)
                    and not kb_pack_lint.check_document(pack)
                ):
                    schedule = pack
                else:
                    plan_refused = PLAN_REFUSED
                pack = signal_rules(pack)
            if blocked and not warned:
                print("License lapsed or unreachable: entries off, exits on", flush=True)
                warned = True

            blocked = blocked or (armed.venue, armed.pair) in provenance_held

            # A reader with trusted candles can still drive recorded stop repairs.
            candles = list(reader(venue, armed.pair) or [])
            latest = candles[-1] if candles else None
            bar_ts = int(latest.ts_ms) if latest is not None else 0
            if armed.mode == "paper":
                from krellbot.application import global_loss

                if latest:
                    global_loss.record_close(home, venue, armed.pair, pack, latest)
                if global_loss.enabled(home):
                    live_gate.check_paper_loss(home)
            if candles and _already_journaled(home, armed.pack_id, bar_ts, venue=venue, pair=armed.pair):
                if on_pack_completed is not None:
                    on_pack_completed(armed.pack_id, armed.pair)
                continue

            base, _quote = _base_quote(armed.pair)
            if armed.mode == "live" and venue == "kraken":
                from krellbot.venues.kraken import balance_assets

                base, _quote = balance_assets(armed.pair, (base, _quote), snap_balances)
            identity = _ownership_identity(armed, venue)
            # Work from the original snapshot for every arm. An unknown
            # stop market can neither prove protection nor prove absence.
            snap_orders = _stop_orders_for(venue_obj, all_orders, armed.pair)
            if snap_orders is None:
                # Do not mark this bar evaluated. Retry it with a fresh snapshot.
                _record_tick(
                    journal,
                    now=int(now),
                    venue=venue,
                    pack=armed.pack_id,
                    bar_ts=0,
                    detail={
                        "reason": "stop_market_unknown",
                        "mode": armed.mode,
                        "pair": armed.pair,
                        "intent_refused": OWNERSHIP_AMBIGUOUS,
                    },
                )
                print("orders held: the venue could not identify a stop market", flush=True)
                if on_pack_completed is not None:
                    on_pack_completed(armed.pack_id, armed.pair)
                continue
            # Receipts that wait for an unreadable journal line to be read again.
            receipts_waiting: list[str] = []
            if armed.mode == "paper":
                # Before anything reads the journal: a scheduled fill no record
                # names yet is journaled from the wallet's receipt, once.
                _journal_unrecorded_installment(
                    home,
                    journal,
                    now=now,
                    venue=venue,
                    armed=armed,
                    identity=identity,
                    snap=snap,
                    waiting=receipts_waiting,
                )
            venue_base = snap_balances.get(base, Decimal(0)) + _held_by_own_stops(
                venue_obj, snap, home, armed, venue, identity, candles, obligations_view
            )
            ownership = project_ownership(home, identity)
            # A resting stop of this strategy that filled (possibly inside this
            # tick's own snapshot) is a decrease the journal has not recorded
            # yet. It is recorded below with its fill ids, exactly once.
            arm_fills, unresolved_sells = _fills_named_as(venue_obj, snap.recent_fills or [], armed.pair)
            _journal_live_fills(home, venue, arm_fills, journal, now, mode)
            stop_fills = _stop_fill_rows(home, identity, arm_fills)
            stop_fill_ids = [row["id"] for row in stop_fills]
            stop_fill_qty = sum((Decimal(row["qty"]) for row in stop_fills), Decimal(0))
            journal_qty = max(ownership.attributable_qty - stop_fill_qty, Decimal(0))
            # A sell whose pair the venue could not check this tick may be this
            # arm's stop. Until it can, what the arm owns is not known: nothing
            # is sold, re-protected or entered from this snapshot, and the next
            # tick checks again.
            pair_unresolved = unresolved_sells if journal_qty > 0 else []
            # A sell on the pair that the venue could not link to an order may be
            # this arm's stop. It is never guessed at: while the arm holds
            # something, the sell holds its exits and stop repair until an
            # operator resolves it from Operations.
            hold_refused = False
            if journal_qty > 0:
                try:
                    if _hold_unlinked_sells(home, armed, identity, arm_fills, bar_ts=bar_ts):
                        obligations_view = kb_obligations.read_obligations(home)
                except StoreError as exc:
                    pack_intent_refused[armed.pack_id] = exc.code
                    any_refused = True
                    hold_refused = True
                    print(f"intent refused: {exc.code}", flush=True)
            # A fill naming a repaired stop that an operator resolved without
            # fill ids may be one the assertion already counted: it is never
            # debited (``_stop_fill_rows``) and is held for the operator, even
            # when the journal shows nothing left to take off.
            asserted_fills: list[dict] = []
            asserted_refused = False
            try:
                asserted_new, asserted_fills = _hold_asserted_stop_fills(
                    home, armed, identity, arm_fills, bar_ts=bar_ts
                )
                if asserted_new:
                    obligations_view = kb_obligations.read_obligations(home)
            except StoreError as exc:
                pack_intent_refused[armed.pack_id] = exc.code
                any_refused = True
                hold_refused = asserted_refused = True
                print(f"intent refused: {exc.code}", flush=True)
            # A stop cancel this arm began without holding what it took off the
            # book (the run stopped, or the cancel, a read or a hold failed) is
            # read back from each stop's own record first; what no fill explains
            # is then held below. Until it is, what the arm owns is not known.
            cancel_state: str | None = None
            if _stop_cancel_pending(home, identity):
                try:
                    cancel_state, _held_now = _reconcile_stop_cancel(
                        home,
                        armed,
                        identity,
                        venue_obj,
                        snap_orders=snap_orders,
                        own=_own_order_coids(home, armed, venue, identity, candles, obligations_view),
                        ownership=ownership,
                        bar_ts=bar_ts,
                    )
                except StoreError as exc:
                    pack_intent_refused[armed.pack_id] = exc.code
                    any_refused = True
                    hold_refused = True
                    cancel_state = _CANCEL_UNREAD if _stop_cancel_pending(home, identity) else None
                    print(f"intent refused: {exc.code}", flush=True)
                obligations_view = kb_obligations.read_obligations(home)
                if cancel_state is not None:
                    pack_intent_refused.setdefault(armed.pack_id, STOP_CANCEL_UNRECONCILED)
            # A stop that left the book with its record unread holds exits too;
            # one still resting holds the stop raise and entries, and an exit
            # below may cancel it again.
            stops_cancelling = cancel_state == _CANCEL_UNREAD
            stops_cancel_resting = cancel_state == _CANCEL_RESTING
            exits_held_by = _exit_holds(obligations_view, identity)
            # While such a hold is unresolved, the stop is not raised either.
            # A resolved hold is settled: its fill is no longer reported.
            attribution = _attribution_holds(home, exits_held_by)
            # Execution of a cancelled stop that only its order record showed
            # is still counted as owned by the journal: until fills naming the
            # stop are debited for it, or an operator resolves it, nothing is
            # sold, re-protected or raised for those units.
            stops_unlisted = _unlisted_stop_holds(obligations_view, identity)
            attribution_held = (
                asserted_refused
                or bool(attribution)
                or bool(stops_unlisted)
                or stops_cancelling
                or stops_cancel_resting
            )
            asserted_fills = [row for row in asserted_fills if row["hold"] in exits_held_by]
            # An earlier exit of this identity whose outcome is not settled may
            # have sold what the journal still records as owned, so nothing more
            # is sold or re-protected until order_outcome (or the operator) says
            # what it executed.
            exits_pending = _unsettled_exits(obligations_view, identity)
            # A repaired stop whose execution, as its order record gives it, is
            # not what its journaled fills explain (or that a fill names before
            # any record of it) may have sold more, or less, than the journal
            # took off. Nothing is sold, re-protected, raised or entered from
            # this snapshot; the stop that rests stays, and the next tick checks
            # again.
            repaired_stops = _unsettled_stops(obligations_view, identity)
            # The fills this tick debits are journaled with the order each
            # executed (``stop_fill_explained``): a repaired stop's settle on
            # them, and off paper so does a stop hold (``UNLISTED_STOP_KIND``).
            # A paper record names only a repaired stop's, as it always has.
            journaled_fills = (
                stop_fills
                if armed.mode != "paper"
                else [row for row in stop_fills if row["coid"] in {o.coid for o in repaired_stops}]
            )
            stops_unexplained = _unexplained_stops(home, repaired_stops, identity, arm_fills, stop_fills, stops_seen)
            exits_held = (
                hold_refused
                or bool(pair_unresolved)
                or bool(stops_unexplained)
                or bool(exits_held_by)
                or bool(exits_pending)
                or bool(stops_unlisted)
                or stops_cancelling
            )
            if pair_unresolved:
                print(
                    "exits held: the venue could not say which pair a sell was on; checked again next tick", flush=True
                )
            if any(coid not in attribution for coid in exits_held_by):
                print("exits held: a sell on the pair is not linked to an order; resolve it in Operations", flush=True)
            for row in asserted_fills:
                print(
                    f"exits held: fill {row['id']} names stop {row['coid']}, which an operator resolved without "
                    f"fill ids; resolve {row['hold']} in Operations with the part of it not already counted",
                    flush=True,
                )
            if any(coid not in {row["hold"] for row in asserted_fills} for coid in attribution):
                print(
                    "exits held: a fill of a stop an operator resolved without fill ids is not resolved yet; "
                    "resolve it in Operations",
                    flush=True,
                )
            if exits_pending:
                print("exits held: an earlier exit's outcome is not settled yet", flush=True)
            if stops_unlisted:
                print(
                    "exits held: a stop's order record showed execution no listed fill explains; "
                    "held until the fill is listed or it is resolved in Operations",
                    flush=True,
                )
            if stops_cancelling:
                print(
                    "exits held: what a cancelled stop executed cannot be read from its order record yet; "
                    "read again next tick",
                    flush=True,
                )
            if stops_cancel_resting:
                print(
                    "stop raise and entries held: a stop whose cancel began still rests; "
                    "held until it leaves the book, or an exit or Close cancels it",
                    flush=True,
                )
            if stops_unexplained:
                print(
                    "exits held: a repaired stop executed what its listed fills do not explain yet; "
                    "checked again next tick",
                    flush=True,
                )
            # A restored home holds its live arm until the person confirms it:
            # no entry, and until the venue's answer agrees with the restored
            # records, no exit, stop repair or stop raise either. Nothing is
            # cancelled: a stop resting at the venue stays.
            restore_state: str | None = None
            if armed.mode == "live" and restore_hold is not None:
                held_by_restore = kb_restored_home.tick_hold(
                    home,
                    restore_hold,
                    armed,
                    venue_obj=venue_obj,
                    current=journal_qty,
                    venue_base=venue_base,
                    snap_orders=snap_orders,
                    # With no candle the arm's own coids are not all known.
                    own=functools.partial(_own_order_coids, home, armed, venue, identity, candles, obligations_view)
                    if candles
                    else None,
                    view=obligations_view,
                    journal_ambiguous=ownership.ambiguous,
                    records_settled=not (
                        exits_held or attribution_held or ownership.ambiguous or cancel_state is not None
                    ),
                    now=now,
                )
                restore_state = held_by_restore.state
                pack_intent_refused.setdefault(armed.pack_id, held_by_restore.code)
                if held_by_restore.holds_exits:
                    exits_held = True
                    attribution_held = True
                    print(f"exits held: {held_by_restore.message}", flush=True)
                else:
                    print(f"entries held: {held_by_restore.message}", flush=True)
            ambiguous = (
                ownership.ambiguous
                or bool(pair_unresolved)
                or bool(stops_unexplained)
                or stops_cancelling
                or stops_cancel_resting
            )
            if ambiguous:
                # History that may belong to this arm cannot be attributed, so
                # the strategy cannot be shown to be flat: hold new entries.
                # Exits and stop maintenance act only on what the recorded
                # history supports. A requested open-order quantity is not
                # proof of executed inventory, so it cannot raise that bound;
                # resting orders are left as they are.
                pack_intent_refused.setdefault(armed.pack_id, OWNERSHIP_AMBIGUOUS)
                owned = min(venue_base, journal_qty)
            else:
                recognized = _recognized_open_qty(armed, venue, candles, snap_orders)
                owned = min(venue_base, max(journal_qty, recognized))
            stops = [
                o
                for o in snap_orders
                if getattr(o, "pair", None) == armed.pair and getattr(o, "stop_price", None) is not None
            ]
            resting = stops[0].stop_price if stops else None
            if armed.mode == "live":
                _record_live_state(home, venue, owned=owned, resting=resting)

            target = kb_evaluate.run(pack, candles)
            # Intents the venue's documented response refused, as (coid, code).
            venue_refusals: list[tuple[str, str]] = []
            ensure_stop_failed = False
            # Set when this tick's stop repair found no price to place.
            stop_price_unavailable = False
            ensure_stop_entry = ""
            exit_qty = Decimal(0)
            modeled_px: str | None = None
            stop_change: dict[str, str] | None = None
            # Stop holds this tick's exit committed (``_commit_unlisted_stop_holds``).
            unlisted_held: list[str] = []
            # The stop cancel marker this tick's exit left (``_commit_stop_cancel``).
            cancel_left: Path | None = None
            # Set when the repair below falls back to an exit: nothing else is
            # sent for this pack in this tick.
            repair_exited = False
            # On a bar the pack exits, its own exit below sells what it owns. A
            # stop rested first would only be cancelled again, and one that
            # triggered at once would be a second sale of the same units.
            can_repair = owned > Decimal(0) and latest is not None and not exits_held and target.reason != "exit"
            repair_unread = orders_unread
            repair_hold = None
            if armed.mode == "live" and stops and can_repair:
                from krellbot.venues.kraken import KrakenVenue, RepairIdentityError

                try:
                    own = _own_order_coids(home, armed, venue, identity, candles, obligations_view)
                    own.update(_committed_order_coids(home, identity))
                    protection = _repair_stops(venue_obj, armed.pair, stops, own)
                    # Kraken Balance includes units reserved for open sells.
                    # Never try a full repair (or its fallback sale) against them.
                    if not protection and isinstance(venue_obj, KrakenVenue) and not repair_unread:
                        held = Decimal(0)
                        for order in stops:
                            if order.side != "sell":
                                continue
                            filled = order.filled_qty if order.filled_qty is not None else Decimal(0)
                            if not order.qty.is_finite() or not filled.is_finite() or not 0 <= filled <= order.qty:
                                raise _RepairHold("reserved_stop_quantity_unknown")
                            held += order.qty - filled
                        if held > venue_base - owned:
                            can_repair = False
                            repair_hold = "stop_coins_reserved"
                            pack_intent_refused.setdefault(armed.pack_id, OWNERSHIP_AMBIGUOUS)
                            print(
                                "stop repair held: another stop reserves coins this run needs. Check remaining sell quantities and available balance at Kraken.",
                                flush=True,
                            )
                    stops = protection
                except (InstrumentMetadataError, OSError, RuntimeError, ValueError, http.client.HTTPException) as exc:
                    repair_hold = (
                        str(exc)
                        if isinstance(exc, (_RepairHold, RepairIdentityError)) and str(exc) in _REPAIR_MESSAGES
                        else "stop_lookup_failed"
                    )
                    # A child whose parent we could not read might already
                    # protect this position. Never replace it on uncertainty.
                    stops = []
                    repair_unread = True
            needs_repair = can_repair and not stops
            if needs_repair and repair_unread:
                # An order the snapshot could not read may be the arm's stop,
                # and a second stop could sell the same units twice.
                pack_intent_refused.setdefault(armed.pack_id, OPEN_ORDERS_UNREAD)
                # Preserve the existing broad refusal for consumers. The
                # specific reason travels on the same tick as its message.
                repair_hold = repair_hold or OPEN_ORDERS_UNREAD
                print(f"stop repair held: {_REPAIR_MESSAGES[repair_hold]}", flush=True)
            if needs_repair and not repair_unread:
                stop_refused = False
                if not callable(getattr(venue_obj, "place_stop", None)):
                    # This adapter cannot rest a stop on its own. No stop intent
                    # is committed: it could never be sent, so it would hold
                    # entries for good. The position is protected by exiting it.
                    print("ensure_stop failed: the venue cannot place a stop", flush=True)
                    stop_refused = True
                else:
                    stop_coid = coid_for(
                        pack_id=armed.pack_id,
                        pack_version=armed.pack_version,
                        venue=venue,
                        pair=armed.pair,
                        bar_ts=bar_ts,
                        intent="stop",
                    )
                    try:
                        # The pack's own stop rule over this tick's candles, never
                        # below the stop recorded with the position's entry.
                        repair, rule_priced = _stop_price(pack, candles, home=home, identity=identity)
                        if not rule_priced:
                            # The rule gives no price. Nothing is guessed and
                            # nothing is sold: the stop recorded at entry is
                            # re-placed when there is one, the tick journals the
                            # gap and Operations raises a critical alert.
                            stop_price_unavailable = True
                            print(
                                "ensure_stop: the pack's stop rule gives no price; "
                                + ("re-placing the stop recorded at entry" if repair is not None else "no stop placed"),
                                flush=True,
                            )
                        if repair is None:
                            ensure_stop_failed = True
                        else:
                            stop_body = json.dumps(
                                {"kind": "stop", "qty": str(owned), "stop": str(repair), "pair": armed.pair},
                                separators=(",", ":"),
                                sort_keys=True,
                            )
                            # The stop coid is committed before the send and never
                            # sent again: a stop whose reply is lost stays an
                            # obligation until the venue's record shows it resting.
                            stop_state, _stop_ref = _dispatch_place(
                                home=home,
                                mode=armed.mode,
                                venue=venue,
                                identity=_intent_identity(armed, bar_ts),
                                coid=stop_coid,
                                body=stop_body,
                                venue_obj=venue_obj,
                            )
                            if stop_state == "sent":
                                ensure_stop_entry = stop_coid
                            if ensure_stop_entry:
                                fill_context[ensure_stop_entry] = {
                                    "pack_id": armed.pack_id,
                                    "pack_version": armed.pack_version,
                                    "bar_ts": bar_ts,
                                    "modeled_px": str(repair),
                                    "fee_bps": _fee_bps_for_venue(venue),
                                    "kind": "stop",
                                }
                    except StoreError as exc:
                        pack_intent_refused[armed.pack_id] = exc.code
                        any_refused = True
                        print(f"intent refused: {exc.code}", flush=True)
                        ensure_stop_failed = True
                    except (RuntimeError, ValueError) as exc:
                        if isinstance(exc, VenueRejectedError):
                            # Journaled with the tick, then the stop intent is
                            # resolved as not executed: it holds nothing.
                            pack_intent_refused[armed.pack_id] = _venue_refused(exc, stop_coid, venue_refusals)
                        print("ensure_stop failed: stop", flush=True)
                        stop_refused = True
                if stop_refused:
                    ensure_stop_failed = True
                    repair_exited = True
                    exit_coid = coid_for(
                        pack_id=armed.pack_id,
                        pack_version=armed.pack_version,
                        venue=venue,
                        pair=armed.pair,
                        bar_ts=bar_ts,
                        intent="exit",
                    )
                    exit_body = json.dumps(
                        {"kind": "exit", "qty": str(owned), "pair": armed.pair},
                        separators=(",", ":"),
                        sort_keys=True,
                    )
                    # A live exit is an obligation from its commit: its
                    # acknowledgement proves nothing about what executed.
                    exit_tracked = armed.mode != "paper"
                    try:
                        exit_state, exit_ref = _dispatch_place(
                            home=home,
                            mode=armed.mode,
                            venue=venue,
                            identity=_intent_identity(armed, bar_ts),
                            coid=exit_coid,
                            body=exit_body,
                            venue_obj=venue_obj,
                            track=exit_tracked,
                            paper_exit_ids=(
                                _own_order_coids(home, armed, venue, identity, candles, obligations_view)
                                | _committed_order_coids(home, identity)
                                if armed.mode == "paper" and isinstance(venue_obj, PaperVenue)
                                else None
                            ),
                        )
                        if exit_state == "sent":
                            fill_context[exit_coid] = {
                                "pack_id": armed.pack_id,
                                "pack_version": armed.pack_version,
                                "bar_ts": bar_ts,
                                "modeled_px": str(Decimal(str(latest.close))),
                                "fee_bps": _fee_bps_for_venue(venue),
                                "kind": "exit",
                            }
                            modeled_px = fill_context[exit_coid]["modeled_px"]
                        if exit_state in ("sent", "already_sent"):
                            sold = _executed_exit_qty(armed.mode, exit_ref, requested=owned)
                            if sold is None:
                                # Nothing proves what executed. The exit stays an
                                # obligation that holds this identity's exits and
                                # repair (and entries on this venue and mode) until
                                # order_outcome settles it, journaled once by
                                # resolved_coid. Ownership stays as recorded. A
                                # tracked exit was marked before its send.
                                if not exit_tracked:
                                    audit_needs_reconcile(OperationalStore(home / "ops.sqlite"), coid=exit_coid)
                            else:
                                exit_qty = sold
                                owned -= sold
                    except StoreError as exc:
                        pack_intent_refused[armed.pack_id] = exc.code
                        any_refused = True
                        print(f"intent refused: {exc.code}", flush=True)
                    except VenueRejectedError as exc:
                        pack_intent_refused[armed.pack_id] = _venue_refused(exc, exit_coid, venue_refusals)
                    except (AttributeError, RuntimeError, ValueError):
                        pass
                    obligations_view = kb_obligations.read_obligations(home)

            trace_extra = _paper_model(armed.mode, pack)
            if not candles:
                _record_tick(
                    journal,
                    now=int(now),
                    venue=venue,
                    pack=armed.pack_id,
                    bar_ts=0,
                    detail={
                        "reason": "no_candles",
                        **trace_extra,
                        "mode": armed.mode,
                        "pair": armed.pair,
                        "ensure_stop_failed": ensure_stop_failed,
                        # No rules means no candle interval can be trusted.
                        **({"intent_refused": RULES_UNAVAILABLE} if rules_missing else {}),
                    },
                )
                if on_pack_completed is not None:
                    on_pack_completed(armed.pack_id, armed.pair)
                continue

            if armed.mode == "paper":
                paper_trace = kb_trace.paper_decision_trace(pack, candles)
                trace_extra["decision_trace_bars"] = len(paper_trace)
                if paper_trace:
                    last_reason = paper_trace[-1]["target"]["reason"]
                    if isinstance(last_reason, str):
                        trace_extra["decision_reason"] = last_reason
            entry_qty = Decimal(0)
            entry_coid_for_signal = ""
            # Why a paper entry signal bought nothing at the sizing gates (M30.6);
            # journaled with the tick, never read by any decision below.
            entry_skipped: dict = {}
            current_freeze = live_gate.freeze_state(home)
            kill_engaged = current_freeze.engaged or (
                armed.mode == "paper" and (initial_freeze.engaged or current_freeze != initial_freeze)
            )
            # An operator close (``close_position``) holds entries with its own
            # marker, never with ``entries_paused``: on live that flag is the
            # restore fence's mark, which would halt the whole venue's tick.
            entries_suppressed = (
                not paper_actions.transition(paper_actions.spot_state(armed), "buy", frozen=kill_engaged)
                if armed.mode == "paper"
                else (
                    armed.entries_paused
                    or kill_engaged
                    or armed.closed_by_operator_at is not None
                    or live_pause.paused(home, armed)
                    or restore_state is not None
                )
            )
            # The daily-loss gate holds new entries only: it is checked last,
            # below, and the exit and stop paths never read it.
            loss_refusal = _daily_loss_refusal(
                home,
                armed,
                identity,
                ownership=ownership,
                states=loss_states,
                updates=loss_updates,
                fills=snap.recent_fills or [],
                candles=candles,
                stop_fill_ids=stop_fill_ids,
                stop_fill_qty=stop_fill_qty,
                venue=venue,
                now=now,
            )
            if pack.get("risk", {}).get("protections"):
                from krellbot.domain.protections import unknown

                from .protections import paper_status, protection_ref

                if armed.mode == "paper":
                    protections = paper_status(
                        home,
                        identity,
                        pack,
                        # None while the ledger cannot be read: entries wait until it can.
                        flows=(
                            kb_daily_loss.cached_cash_flows(loss_updates.get(kb_daily_loss.arm_key(identity)))
                            if loss_states is not None
                            else None
                        ),
                        starting_cash=armed.starting_cash,
                        bar_ms=bar_ts,
                        # Before a repair exit of this tick: like any exit, its record counts it next tick.
                        owned=owned + exit_qty,
                        stop_qty=stop_fill_qty,
                        stop_fill_ids=stop_fill_ids,
                        fills=snap.recent_fills or [],
                        fee_bps=_fee_bps_for_venue(venue),
                    )
                    # Evidence only: binds this receipt to this run and the rules it checked. Nothing reads it to decide.
                    receipt_ref = protection_ref(armed, pack["risk"]["protections"])
                    if receipt_ref is not None:
                        trace_extra["protection_ref"] = receipt_ref
                else:
                    # Only paper rebuilds the closed trades these rules read. A
                    # live arm holds new entries rather than buy past them.
                    protections = unknown()
                trace_extra["protections"] = protections
                # As in backtesting, a stopped bar cannot also open a new position.
                loss_refusal = loss_refusal or protections["reason"] or ("same_bar_stop" if stop_fill_qty else None)
            # Unresolved intents on this venue and mode (or of unknown scope),
            # or an unreadable store, hold new entries. Exits and protection
            # are not gated here.
            reconcile_blocked = obligations_view.blocks_entries(venue=venue, mode=armed.mode)
            metadata_refusal: str | None = None
            rules: PairRules | None = None
            try:
                rules = venue_obj.rules(armed.pair)
            except InstrumentMetadataError as exc:
                metadata_refusal = exc.code
            order = None
            # The pack's own decision. A plan's profit sale replaces ``target``.
            signal = target
            # A plan's limit or holding time replaced ``target``: the record keeps ``signal``.
            clocked = False
            mismatch = False
            if schedule is not None and latest is not None:
                order = installment(
                    armed,
                    schedule,
                    previous_installment(snap.installments, kb_journal.read_records_lenient(home), armed),
                    bar_ts=bar_ts,
                    owned=owned,
                    blocked=(
                        "frozen"
                        if kill_engaged
                        else "paused"
                        if entries_suppressed
                        else rules_held
                        if rules_held
                        else "license"
                        if blocked
                        else "reconciliation"
                        if reconcile_blocked or ambiguous or exits_held
                        else "protection"
                        # A tick that found the position without a stop adds
                        # nothing to it. Its repair stop rests under its own
                        # coid, and the record names only that one: a buy
                        # would fold it into a stop under a coid no record names.
                        if ensure_stop_failed or repair_exited or stop_fill_qty > 0 or needs_repair
                        else target.reason
                        if not target.long
                        else metadata_refusal or loss_refusal
                    ),
                )
                if order.clock:
                    # The plan's limit model or holding time (``execution.timing``)
                    # can buy on a flat bar or sell on a bar the pack holds.
                    timed = order.clock.evaluate(
                        order,
                        None
                        if order.changed
                        else schedule["execution"]["entries"][order.ladder.level if order.ladder else 0],
                        target,
                        close=Decimal(str(latest.close)),
                        price_decimals=rules.price_decimals if rules is not None else None,
                        slippage_bps=SLIPPAGE_BPS,
                        stop=target.stop_price if target.long else kb_evaluate.stop_price(pack, candles),
                        held=metadata_refusal or loss_refusal,
                        freeze_generation=initial_freeze.generation,
                        hold_generation=armed.hold_generation,
                    )
                    clocked = timed is not target
                    target = timed
                if ensure_stop_entry:
                    order.stop_coid = ensure_stop_entry
                elif (
                    owned
                    and resting is not None
                    and not any(o.coid == order.stop_coid for o in snap_orders if o.pair == armed.pair)
                ):
                    # A prior arm may predate stop IDs in the installment
                    # receipt, or a repair's record may be lost after its
                    # send. Adopt a stop this identity journaled or committed,
                    # as ``_raise_arm_stop`` does.
                    known = stop_fill_history(home, identity)[0] | _committed_order_coids(home, identity)
                    order.stop_coid = next(
                        (
                            o.coid
                            for o in snap_orders
                            if o.pair == armed.pair and o.stop_price is not None and o.coid in known
                        ),
                        "",
                    )
                current_stops = [
                    (o.coid, o.side, o.qty) for o in snap_orders if o.pair == armed.pair and o.stop_price is not None
                ]
                mismatch = not ensure_stop_entry and target.reason != "exit" and not order.protected_by(current_stops)
                if mismatch:
                    # A stop this arm cannot verify holds its scheduled buys
                    # (and cancels a limit placed or waiting), profit sales and
                    # stop raises, and is recorded on every bar. The pack's own
                    # exit still sells what is owned, as it does for any run.
                    order.hold(PROTECTION_MISMATCH)
                    pack_intent_refused.setdefault(armed.pack_id, PROTECTION_MISMATCH)
                    print("scheduled orders held: the arm's protection cannot be verified", flush=True)
                    if order.ladder is not None and schedule["execution"].get("trailing_stop_bps"):
                        # The trail's peak still follows what this bar traded at.
                        order.ladder.observe(latest, order.owned)
                elif order.ladder is not None:
                    target = order.ladder.evaluate(
                        order,
                        schedule["execution"],
                        latest,
                        target,
                        rules,
                        partial(_sale_price, venue_obj, armed.pair, latest, rules),
                    )
            stop_to_raise = target.stop_price
            if (
                order is not None
                and order.ladder is not None
                and (order.ladder.targets or target.reason in ("flat", "warmup"))
            ):
                # A flat or warmup bar raises a plan's trail. A bar that decides
                # a profit sale still raises the signal's stop, or the trail
                # where it is higher, whether the sale fills, is refused or is held.
                stop_to_raise = order.ladder.stop
            if mismatch:
                stop_to_raise = None
            entry_ready = (
                not blocked
                and not entries_suppressed
                and not reconcile_blocked
                and not ambiguous
                and not repair_exited
                and plan_refused is None
                and rules_held is None
                and target.long
                and (order.ready if order is not None else owned == Decimal(0))
                and target.stop_price is not None
                and rules is not None
            )
            # A limit placed or still waiting on this bar (``execution.timing``)
            # meets each check below that a buy placed now meets. One that
            # holds cancels it and names the hold, as the plan's holds above do.
            limit_pending = order is not None and order.reason == LIMIT_WAITING
            if plan_refused is not None and target.long:
                # On every bar the plan would buy on. Its exits and stops run below.
                pack_intent_refused.setdefault(armed.pack_id, plan_refused)
                print(f"entries held: {plan_refused}", flush=True)
            if rules_held is not None:
                # On every bar the kept copy decides, a sale's included, or that no rules are known.
                pack_intent_refused.setdefault(armed.pack_id, rules_held)
                print(f"entries held: {rules_held}", flush=True)
            if (entry_ready or limit_pending) and orders_unread:
                # Recorded only for an entry that would otherwise be placed: an
                # order the snapshot could not read may hold base or be the
                # arm's stop, so the arm cannot be shown to own nothing.
                pack_intent_refused.setdefault(armed.pack_id, OPEN_ORDERS_UNREAD)
                print("entries held: the venue listed an open order it could not read", flush=True)
                entry_ready = False
                if order is not None and limit_pending:
                    order.hold(OPEN_ORDERS_UNREAD)
                    limit_pending = False
            if (entry_ready or limit_pending) and loss_refusal is None and armed.mode == "paper":
                from krellbot.data.candles import TF_MS
                from krellbot.execution.paper_history import bar_decided_again, entry_history, unexplained_buys

                prior = entry_history(home, pack_id=armed.pack_id, pair=armed.pair, venue=venue)
                # This bar's entry under this version. The Outbox never sends an
                # id it holds again: it answers it as already sent (the tick then
                # credits only the fill the venue reports for it) or as needing
                # reconcile.
                own_id = coid_for(
                    pack_id=armed.pack_id,
                    pack_version=armed.pack_version,
                    venue=venue,
                    pair=armed.pair,
                    bar_ts=bar_ts,
                    intent="entry",
                )
                # A paper buy made since this bar opened may be a buy of this bar.
                # One the Outbox does not place on a strategy and a bar (its row
                # is lost or damaged, or a build before v0.9.9 wrote it) needs
                # its exact order id in the journal for this pack, venue, pair
                # and mode, even across rearming, unless it is ``own_id`` and
                # the Outbox holds it. Older buys are no buy of it.
                unmatched = (
                    unexplained_buys(prior, arm_fills, pair=armed.pair, since_ms=bar_ts) if prior is not None else set()
                )
                if prior is not None and own_id in prior.coids:
                    unmatched.discard(own_id)
                timeframe = pack.get("timeframe") if isinstance(pack, dict) else None
                bar_ms = TF_MS.get(timeframe) if isinstance(timeframe, str) else None
                if prior is None or (unmatched and not unmatched.issubset(stop_fill_history(home, identity)[0])):
                    loss_refusal = "obligations_unavailable"
                elif bar_decided_again(prior.last_entry_bar, bar_ts, bar_ms) and own_id not in prior.coids:
                    # The exact original id still goes through Outbox recovery.
                    # A changed pack version must not mint a second id here.
                    loss_refusal = "entry_bar_already_seen"
            if (entry_ready or limit_pending) and loss_refusal is not None:
                # Recorded only for an entry that would otherwise be placed.
                # A hold blocks entries only. Scheduled buys can add to holdings.
                pack_intent_refused.setdefault(armed.pack_id, loss_refusal)
                print(f"entries held: {loss_refusal}", flush=True)
                if order is not None and limit_pending:
                    order.hold(loss_refusal)
                    limit_pending = False
            if order is not None and limit_pending and rules is not None:
                # The cash and minimum checks of a buy placed now, sized at this
                # bar's close as it would be. The limit fills at or under it.
                close_now = Decimal(str(candles[-1].close))
                sized = _fundable_entry_qty(
                    order.budget, close_price=close_now, rules=rules, fee_bps=_fee_bps_for_venue(venue)
                )
                if _cash_for(venue_obj, armed.pair) < order.budget:
                    order.hold("insufficient_cash")
                elif order.budget < rules.costmin or sized < rules.ordermin or sized * close_now < rules.costmin:
                    order.hold("minimum_not_met")
            entry_tried = entry_ready and loss_refusal is None
            if entry_tried:
                entry_coid_for_signal = coid_for(
                    pack_id=armed.pack_id,
                    pack_version=armed.pack_version,
                    venue=venue,
                    pair=armed.pair,
                    bar_ts=bar_ts,
                    intent="entry",
                )
                if venue_obj.order_by_coid(entry_coid_for_signal) is None:
                    assert rules is not None
                    close_price = Decimal(str(candles[-1].close))
                    # Live packs with a recorded reservation size against that
                    # reserved cash, never the venue account balance. Paper and
                    # unreserved live arms keep the balance * cap rule.
                    if armed.mode == "live" and armed.starting_cash is not None:
                        cash_for_cap = Decimal(str(armed.starting_cash)) * armed.cap / Decimal(100)
                    else:
                        cash = _cash_for(venue_obj, armed.pair)
                        cash_for_cap = cash * armed.cap / Decimal(100)
                    if order is not None:
                        cash_for_cap = order.budget
                        if cash < order.budget:
                            order.reason = "insufficient_cash"
                            cash_for_cap = Decimal(0)
                        elif cash_for_cap < rules.costmin:
                            order.reason = "minimum_not_met"
                    if cash_for_cap >= rules.costmin and close_price > 0:
                        qty = _fundable_entry_qty(
                            cash_for_cap,
                            close_price=close_price,
                            rules=rules,
                            fee_bps=_fee_bps_for_venue(venue),
                        )
                        if qty >= rules.ordermin and qty * close_price >= rules.costmin:
                            entry_body = json.dumps(
                                {
                                    "kind": "entry",
                                    "qty": str(qty),
                                    "stop": str(target.stop_price),
                                    "pair": armed.pair,
                                },
                                separators=(",", ":"),
                                sort_keys=True,
                            )
                            try:
                                entry_state, entry_ref = _dispatch_place(
                                    home=home,
                                    mode=armed.mode,
                                    venue=venue,
                                    identity=_intent_identity(armed, bar_ts),
                                    coid=entry_coid_for_signal,
                                    body=entry_body,
                                    entry_generation=initial_freeze.generation,
                                    entry_arm=armed,
                                    venue_obj=venue_obj,
                                    scheduled=order,
                                )
                                if entry_state == "sent":
                                    ref_filled = getattr(entry_ref, "filled_qty", None)
                                    if armed.mode == "live" and not _fill_evidence(ref_filled):
                                        # A live acknowledgement without an executed
                                        # quantity credits nothing. The entry becomes an
                                        # obligation that holds entries on this venue and
                                        # mode until order_outcome reports what executed;
                                        # _resolve_obligations journals that once by
                                        # resolved_coid. The coid is never resent.
                                        audit_needs_reconcile(
                                            OperationalStore(home / "ops.sqlite"), coid=entry_coid_for_signal
                                        )
                                        obligations_view = kb_obligations.read_obligations(home)
                                    else:
                                        filled = ref_filled if isinstance(ref_filled, Decimal) else qty
                                        if filled < qty:
                                            owned = filled
                                            entry_qty = filled
                                            audit_partial_fill(
                                                OperationalStore(home / "ops.sqlite"),
                                                coid=entry_coid_for_signal,
                                                requested=str(qty),
                                                filled=str(filled),
                                            )
                                        else:
                                            entry_qty = qty
                                            owned = qty
                                        if order is not None:
                                            owned += order.owned
                                    fill_context[entry_coid_for_signal] = {
                                        "pack_id": armed.pack_id,
                                        "pack_version": armed.pack_version,
                                        "bar_ts": bar_ts,
                                        "modeled_px": str(close_price),
                                        "fee_bps": _fee_bps_for_venue(venue),
                                        "kind": "entry",
                                    }
                                    modeled_px = fill_context[entry_coid_for_signal]["modeled_px"]
                                elif entry_state == "already_sent":
                                    snap_dedup = venue_obj.snapshot()
                                    _journal_live_fills(home, venue, snap_dedup.recent_fills or [], journal, now, mode)
                                    if armed.mode == "paper" and isinstance(venue_obj, PaperVenue):
                                        dedup_fill = _recoverable_paper_buy(
                                            snap_dedup, armed.pair, entry_coid_for_signal
                                        )
                                    else:
                                        dedup_fill = next(
                                            (
                                                f
                                                for f in (snap_dedup.recent_fills or [])
                                                if f.coid == entry_coid_for_signal
                                            ),
                                            None,
                                        )
                                    # A prior process sent this coid. Credit only a fill the
                                    # venue reports; never invent the requested quantity.
                                    if dedup_fill is not None:
                                        owned = Decimal(str(dedup_fill.qty))
                                        entry_qty = Decimal(str(dedup_fill.qty))
                                if entry_qty and venue in PUBLIC_MARKETS and armed.mode == "paper":
                                    # The lot the wallet recorded with the buy's fill, as a settle
                                    # after a restart counts it: never one worked out again from this
                                    # tick's rules. The fee and any dust stay outside it. It is read
                                    # from what the wallet holds, never from a venue read that can
                                    # fail after the buy executed: the stop just placed rests under
                                    # the entry's coid for exactly that lot.
                                    lot = (
                                        getattr(dedup_fill, "managed_qty", None)
                                        if entry_state == "already_sent"
                                        else getattr(venue_obj.order_by_coid(entry_coid_for_signal), "qty", None)
                                    )
                                    if (
                                        isinstance(lot, Decimal)
                                        and lot.is_finite()
                                        and entry_qty.is_finite()
                                        and Decimal(0) < lot <= entry_qty
                                    ):
                                        entry_qty = owned = lot
                                    else:
                                        # No lot to read: the wallet held this buy before this
                                        # send, or its record holds none. Any amount credited
                                        # here could count the buy twice, or the fee and dust as
                                        # the strategy's. Credit nothing: as an obligation the buy
                                        # holds entries on this venue and mode until its settle
                                        # journals the recorded lot, once, by resolved_coid. If the
                                        # fill records no lot, nothing settles it: it waits for an
                                        # operator.
                                        entry_qty = owned = Decimal(0)
                                        audit_needs_reconcile(
                                            OperationalStore(home / "ops.sqlite"), coid=entry_coid_for_signal
                                        )
                                        obligations_view = kb_obligations.read_obligations(home)
                                        print("entry lot not read; held for reconcile", flush=True)
                            except _RunHeld as held:
                                entries_suppressed = True
                                entry_coid_for_signal = ""
                                if order is not None:
                                    order.reason = held.reason  # "paused", as a hold seen before sizing, or "stopped"
                            except _EntryBusy:
                                # Nothing was committed and no reason is recorded. The journaled bar is not tried again.
                                entry_coid_for_signal = ""
                                print("entry not placed: another paper buy or run change was being saved", flush=True)
                            except live_gate.EntryFrozen:
                                kill_engaged = entries_suppressed = True
                                entry_coid_for_signal = ""
                                if order is not None:
                                    order.reason = "frozen"
                            except StoreError as exc:
                                pack_intent_refused[armed.pack_id] = exc.code
                                any_refused = True
                                print(f"intent refused: {exc.code}", flush=True)
                                entry_qty = Decimal(0)
                            except ProtectiveStopRejectedError:
                                ensure_stop_failed = True
                                print("entry protective stop rejected; reconciliation required", flush=True)
                            except VenueRejectedError as exc:
                                pack_intent_refused[armed.pack_id] = _venue_refused(
                                    exc, entry_coid_for_signal, venue_refusals
                                )
                            except _EntryUnderWalletRule:
                                # The registry v2 wallet's own limits, with its protective stop: nothing was sent.
                                entry_skipped = _entry_skipped(
                                    ENTRY_SKIPPED_MINIMUM_NOT_MET,
                                    cash_for_cap=cash_for_cap,
                                    rules=rules,
                                    arm_order_index=arm_order_index,
                                    sized_qty=qty,
                                    sized_notional=qty * close_price,
                                )
                            except InsufficientQuoteCash:
                                entry_qty = Decimal(0)
                                if venue in PUBLIC_MARKETS and armed.mode == "paper":
                                    # The registry v2 wallet refused it before buying anything. It is
                                    # journaled as refused and then retired, so it holds no later entry.
                                    pack_intent_refused[armed.pack_id] = _venue_refused(
                                        VenueRejectedError(venue, "insufficient_funds"),
                                        entry_coid_for_signal,
                                        venue_refusals,
                                    )
                            except InstrumentMetadataError as exc:
                                entry_qty = Decimal(0)
                                if venue in PUBLIC_MARKETS and armed.mode == "paper":
                                    # Its terms went out of use between sizing and the buy: refused as at sizing.
                                    metadata_refusal = exc.code
                            except (RuntimeError, ValueError):
                                entry_qty = Decimal(0)
                        elif armed.mode == "paper":
                            # Sized, but under the pair's minimums: nothing was sent.
                            entry_skipped = _entry_skipped(
                                ENTRY_SKIPPED_MINIMUM_NOT_MET,
                                cash_for_cap=cash_for_cap,
                                rules=rules,
                                arm_order_index=arm_order_index,
                                sized_qty=qty,
                                sized_notional=qty * close_price,
                            )
                    elif armed.mode == "paper" and cash_for_cap < rules.costmin:
                        # The budget cannot meet the pair's minimum notional: never sized.
                        entry_skipped = _entry_skipped(
                            ENTRY_SKIPPED_INSUFFICIENT_CASH,
                            cash_for_cap=cash_for_cap,
                            rules=rules,
                            arm_order_index=arm_order_index,
                        )
            elif target.reason == "exit" and owned > Decimal(0) and not exits_held and not repair_exited:
                # What the exit sells, and whether it may sell at all.
                exit_sell: Decimal | None = owned
                scaled = order.ladder if order is not None and order.ladder and order.ladder.targets else None
                if scaled:
                    # The paper venue atomically resizes the stop with the
                    # sale. Cancelling first would expose the unsold units.
                    # A profit sale of no units sells nothing: it is never
                    # the whole exit.
                    exit_sell = scaled.sell if scaled.sell > 0 else None
                    if receipts_waiting:
                        # Its receipt would replace this arm's last one in the
                        # wallet, which may be one that waits to be journaled.
                        exit_sell = None
                        print("profit sale held: a scheduled fill waits for an unreadable journal line", flush=True)
                elif _tells_own_stops(venue_obj):
                    # A live venue: cancel only this arm's stops, and sell only
                    # once the venue shows none of them open. Otherwise the
                    # exit is held: the stop still protects the position, and
                    # selling under it could sell the same units twice.
                    baseline = _stops_on(snap_orders, armed.pair)
                    cleared: tuple | str | None = None
                    # The stops the snapshot shows, and those the cancel's own
                    # complete read finds, are recorded before any cancel is
                    # sent: a run that stops before what they executed is held
                    # reads them back.
                    recorder = _StopCancelRecorder(home, identity, _stop_sizes(snap_orders, armed.pair), bar_ts=bar_ts)
                    try:
                        cleared = _cancel_own_stops(
                            venue_obj,
                            armed.pair,
                            own=_own_order_coids(home, armed, venue, identity, candles, obligations_view),
                            seen=set(baseline),
                            base=base,
                            owned=owned,
                            external=venue_base - owned,
                            record=recorder,
                            unread=unread_rows,
                        )
                    except StoreError as exc:
                        pack_intent_refused[armed.pack_id] = exc.code
                        any_refused = True
                        print(f"intent refused: {exc.code}", flush=True)
                        exit_sell = None
                    cancel_left = recorder.path
                    if cleared is None:
                        pass
                    elif isinstance(cleared, str):
                        pack_intent_refused[armed.pack_id] = cleared
                        print("exit held: the strategy's stop could not be confirmed cancelled", flush=True)
                        exit_sell = None
                    else:
                        sellable, after, executed = cleared
                        after_fills, after_unresolved = _fills_named_as(venue_obj, after.recent_fills or [], armed.pair)
                        _journal_live_fills(home, venue, after_fills, journal, now, mode)
                        sale = _stop_sold_since_cancel(
                            home,
                            identity,
                            arm_fills,
                            after_fills,
                            after_unresolved,
                            executed=executed,
                            baseline=baseline,
                            requested=_stop_sizes(snap_orders, armed.pair),
                            debited_rows=stop_fills,
                            position_debit=ownership.position_stop_qty,
                            bound=ownership.attributable_qty,
                        )
                        stop_sold = Decimal(0)
                        if isinstance(sale, str):
                            # A sell since the cancel may be this arm's stop, and
                            # neither the fills nor the balance can say: nothing
                            # is sold. The next tick reads the sell again.
                            pack_intent_refused[armed.pack_id] = OWNERSHIP_AMBIGUOUS
                            print(f"exit held: {sale}; checked again next tick", flush=True)
                            exit_sell = None
                        else:
                            stop_sold = sale.sold
                            try:
                                # What only a stop's record shows is taken off this
                                # exit, but the journal still counts it as owned:
                                # it is held until fills naming the stop are
                                # debited for it, or an operator resolves it.
                                unlisted_held = _commit_unlisted_stop_holds(
                                    home, armed, identity, sale.unlisted, bar_ts=bar_ts
                                )
                                # Held: the cancel's marker is removed.
                                _settle_stop_cancel(cancel_left)
                                cancel_left = None
                            except StoreError as exc:
                                pack_intent_refused[armed.pack_id] = exc.code
                                any_refused = True
                                print(f"intent refused: {exc.code}", flush=True)
                                exit_sell = None
                            else:
                                if unlisted_held:
                                    print(
                                        "exit: a stop's order record shows execution no listed fill explains; "
                                        "it is held until the fill is listed or resolved in Operations",
                                        flush=True,
                                    )
                                if stop_sold >= owned or min(sellable, owned - stop_sold) <= 0:
                                    # The arm's stop sold what is owned as the exit
                                    # began (its fills say so even when other base
                                    # arrived), or the base the venue lost covers it.
                                    # It is journaled from the venue's fills, never
                                    # sold again.
                                    exit_sell = None
                                else:
                                    exit_sell = min(sellable, owned - stop_sold)
                elif not (armed.mode == "paper" and isinstance(venue_obj, PaperVenue)):
                    try:
                        venue_obj.cancel_stops(armed.pair)
                    except (RuntimeError, ValueError):
                        pass
                if exit_sell is not None:
                    exit_coid = coid_for(
                        pack_id=armed.pack_id,
                        pack_version=armed.pack_version,
                        venue=venue,
                        pair=armed.pair,
                        bar_ts=bar_ts,
                        intent="exit",
                    )
                    close_price = Decimal(str(candles[-1].close))
                    exit_body = json.dumps(
                        {"kind": "exit", "qty": str(exit_sell), "pair": armed.pair},
                        separators=(",", ":"),
                        sort_keys=True,
                    )
                    # A live acknowledgement is not an executed quantity: Kraken's
                    # reports none and Coinbase's echoes the requested size. So a
                    # live exit is an obligation from its commit, before the send,
                    # and journals exit_qty 0 here. Ownership stays as recorded,
                    # which holds this identity's exits and stop repair (and entries
                    # on this venue and mode) until order_outcome reports what
                    # executed; _resolve_obligations journals that once by
                    # resolved_coid. A residual stays strategy-owned, and the repair
                    # above re-protects it on a later bar. The coid is never resent.
                    exit_tracked = armed.mode != "paper"
                    try:
                        exit_state, _exit_ref = _dispatch_place(
                            home=home,
                            scheduled=order if scaled else None,
                            mode=armed.mode,
                            venue=venue,
                            identity=_intent_identity(armed, bar_ts),
                            coid=exit_coid,
                            body=exit_body,
                            venue_obj=venue_obj,
                            track=exit_tracked,
                            paper_exit_ids=(
                                _own_order_coids(home, armed, venue, identity, candles, obligations_view)
                                | _committed_order_coids(home, identity)
                                if not scaled and armed.mode == "paper" and isinstance(venue_obj, PaperVenue)
                                else None
                            ),
                        )
                        if exit_state == "sent" and not exit_tracked:
                            # The paper venue sells exactly the quantity it is
                            # asked to: its acknowledgement is its whole record.
                            exit_qty = exit_sell
                            # A whole exit leaves exactly zero, written as main writes it.
                            owned = Decimal(0) if exit_sell >= owned else owned - exit_sell
                        if exit_state == "sent":
                            fill_context[exit_coid] = {
                                "pack_id": armed.pack_id,
                                "pack_version": armed.pack_version,
                                "bar_ts": bar_ts,
                                "modeled_px": str(close_price),
                                "fee_bps": _fee_bps_for_venue(venue),
                                "kind": "exit",
                            }
                            modeled_px = fill_context[exit_coid]["modeled_px"]
                    except StoreError as exc:
                        pack_intent_refused[armed.pack_id] = exc.code
                        any_refused = True
                        print(f"intent refused: {exc.code}", flush=True)
                    except VenueRejectedError as exc:
                        pack_intent_refused[armed.pack_id] = _venue_refused(exc, exit_coid, venue_refusals)
                    except (RuntimeError, ValueError):
                        pass
                    if exit_tracked:
                        obligations_view = kb_obligations.read_obligations(home)
            # A long bar raises the stop of what is held when this tick tried no
            # entry, as before, and also when a scheduled buy was tried and
            # bought nothing: an installment refused for cash or the pair's
            # minimums never keeps the stop down. One that filled rested its
            # stop at the higher of the two. A v1 entry is tried only while
            # flat, so a v1 tick that tried one still raises nothing. A plan's
            # trailing stop also rises on a flat bar (``stop_to_raise``).
            if (
                (not entry_tried or (order is not None and entry_qty == Decimal(0)))
                and owned > Decimal(0)
                and stop_to_raise is not None
                and not repair_exited
                and not stops_unexplained
                and not attribution_held
            ):
                cur_stop = resting
                if callable(getattr(venue_obj, "raise_linked_stop", None)):
                    # That venue moves only the arm's linked stop and never
                    # lowers it, so it is asked whenever any sell stop on the
                    # pair rests below the target: the first stop listed may be
                    # the person's own, higher or lower than the arm's.
                    cur_stop = _lowest_sell_stop(snap_orders, armed.pair)
                if (cur_stop is None or stop_to_raise > cur_stop) and orders_unread:
                    # An order the snapshot could not read may be the arm's stop.
                    pack_intent_refused.setdefault(armed.pack_id, OPEN_ORDERS_UNREAD)
                    print("stop raise held: the venue listed an open order it could not read", flush=True)
                elif cur_stop is None or stop_to_raise > cur_stop:
                    try:
                        _raise_arm_stop(venue_obj, home, identity, armed.pair, stop_to_raise)
                        if armed.mode == "paper" and isinstance(venue_obj, PaperVenue):
                            # Reporting only: the stop the wallet now rests, never the level requested.
                            stop_change = paper_tick_evidence.stop_change(
                                snap_orders, armed.pair, venue_obj.order_by_coid
                            )
                    except (RuntimeError, ValueError):
                        pass

            if order is not None and order.reason == LIMIT_WAITING:
                # The record below is a limit's write boundary, as the outbox
                # commit is a buy's: a stop, pause or freeze saved since this
                # tick read its run cancels it.
                late_hold = _limit_run_hold(home, armed, initial_freeze.generation)
                if late_hold is not None:
                    order.hold(late_hold)
            if order is not None:
                refusal = pack_intent_refused.get(armed.pack_id) or entry_skipped.get(ENTRY_SKIPPED_KEY)
                trace_extra["installment"] = order.finish(refusal)
            if receipts_waiting:
                # A stale candle can be decided while an existing wallet receipt
                # waits. Its bar cannot date the receipt relative to the gap.
                trace_extra["receipt_pending"] = True
            # A profit sale that was refused, held or empty sold nothing.
            scaled_unsold = bool(order and order.ladder and order.ladder.targets) and not exit_qty
            armed.owned_qty = owned
            transient.remember(home, venue_obj, armed)
            recorded = _record_tick(
                journal,
                now=int(now),
                venue=venue,
                pack=armed.pack_id,
                bar_ts=bar_ts,
                detail={
                    "pair": armed.pair,
                    "mode": armed.mode,
                    # It records the pack's own decision, not an exit.
                    "reason": (signal if scaled_unsold or clocked else target).reason,
                    "entry_qty": str(entry_qty),
                    "exit_qty": str(exit_qty),
                    "stop_qty": str(stop_fill_qty),
                    **({"stop_fill_ids": stop_fill_ids} if stop_fill_ids else {}),
                    **({"stop_fills": journaled_fills} if journaled_fills else {}),
                    **({"exits_held_by": exits_held_by} if exits_held_by else {}),
                    **({"stop_fills_held": asserted_fills} if asserted_fills else {}),
                    **({"exits_pending": exits_pending} if exits_pending else {}),
                    **({"sells_pair_unresolved": pair_unresolved} if pair_unresolved else {}),
                    **({"stops_unexplained": stops_unexplained} if stops_unexplained else {}),
                    **(
                        {"stops_unlisted": [*stops_unlisted, *(c for c in unlisted_held if c not in stops_unlisted)]}
                        if stops_unlisted or unlisted_held
                        else {}
                    ),
                    **({"stop_cancel_pending": True} if _stop_cancel_pending(home, identity) else {}),
                    "owned_qty_after": str(owned),
                    "entries_blocked": blocked,
                    "entries_paused": entries_suppressed,
                    "kill_switch": kill_engaged,
                    "ensure_stop_failed": ensure_stop_failed,
                    **({"stop_price_unavailable": True} if stop_price_unavailable else {}),
                    "entry_coid": ensure_stop_entry or entry_coid_for_signal,
                    "no_double_order": bool(ensure_stop_entry),
                    "metadata_refusal": metadata_refusal,
                    "intent_refused": pack_intent_refused.get(armed.pack_id),
                    **({"restore_hold": restore_state} if restore_state is not None else {}),
                    **({"stop_repair_hold": repair_hold} if repair_hold else {}),
                    **trace_extra,
                    **entry_skipped,
                },
            )
            if recorded and armed.mode == "paper" and journal is kb_journal.append:
                paper_tick_evidence.save(
                    home,
                    recorded,
                    armed.pack_sha256,
                    arm_id=armed.arm_id,
                    blocked=reconcile_blocked,
                    reference=modeled_px,
                    stop_change=stop_change,
                )
            if armed.mode == "paper":
                live_gate.check_paper_loss(home)
            # Journal first, then retire: an interruption in between keeps the
            # hold instead of losing the refusal code. Nothing is resent.
            for refused_coid, code in venue_refusals:
                try:
                    kb_obligations.record_rejection(OperationalStore(home / "ops.sqlite"), coid=refused_coid, code=code)
                except StoreError as exc:
                    any_refused = True  # the intent stays unresolved and keeps holding entries
                    print(f"intent refused: {exc.code}", flush=True)
            if on_pack_completed is not None:
                on_pack_completed(armed.pack_id, armed.pair)

        if loss_states is not None and loss_updates:
            try:
                kb_daily_loss.write_states(home, venue, {**loss_states, **loss_updates})
            except OSError as exc:
                # The next tick measures again; an arm whose day open was not
                # saved records it then.
                print(f"daily loss state not saved: {type(exc).__name__}", flush=True)

        config = kb_config.load_config(home)
        for armed in config.armed:
            if armed.venue != venue or armed.pair in ungranted:
                continue
            if guard.blocked and armed.mode == "live":
                continue  # read-only: its record is saved back as it was loaded
            # The same run only: a venue and pair armed again during the tick never takes its holdings.
            held = next((a for a in armed_for_venue if _same_run(a, armed)), None)
            if held is not None:
                armed.owned_qty = held.owned_qty
            # An order the snapshot could not read may hold what an arm owns, so
            # a version waiting for the arm to be flat waits for a snapshot that
            # read every order.
            if armed.pending_version and armed.owned_qty == Decimal(0) and not orders_unread:
                armed.pack_version = armed.pending_version
                armed.pending_version = None
        try:
            kb_config.save_config(home, config)
        except kb_config.ConfigConflict as exc:
            # Armed again since the reload: the next tick measures that run afresh.
            print(f"config not saved: {exc}", flush=True)
        except OSError as exc:
            if getattr(exc, "errno", None) == errno.ENOSPC:
                for _refused in armed_for_venue:
                    pack_intent_refused[_refused.pack_id] = StoreFull.code
                any_refused = True
                print(f"intent refused: {StoreFull.code}", flush=True)
            else:
                raise

        if any(a.mode == "paper" for a in armed_for_venue):
            _audit_paper_fault_fills(home=home, venue_obj=venue_obj)

        _emit_telemetry(
            venue=venue,
            venue_obj=venue_obj,
            fills_before=fills_before,
            fill_context=fill_context,
            home=home,
            transport=transport,
        )

        if any_refused:
            return 1
        return 0
    finally:
        if tick_lock is None:
            lock.release()


# ---- status / journal tail ------------------------------------------------


def status(*, venue: str | None = None, home: Path | None = None) -> int:
    """Print armed packs. Returns 0."""
    home = Path(home) if home is not None else kb_paths.home()
    config = kb_config.load_config(home)
    armed = config.armed
    if venue is not None:
        armed = [a for a in armed if a.venue == venue]
    if not armed:
        print("no armed packs", flush=True)
        return 0
    for a in armed:
        print(
            f"{a.pack_id} {a.pack_version} {a.venue} {a.pair} cap={a.cap} stop={a.stop} mode={a.mode} requires_license={a.requires_license}",
            flush=True,
        )
    return 0


def journal_tail(n: int = 5, *, home: Path | None = None) -> int:
    """Print the last `n` journal records across all months."""
    home = Path(home) if home is not None else kb_paths.home()
    journal_dir = Path(home) / "journal"
    if not journal_dir.is_dir():
        print("no journal", flush=True)
        return 0
    lines: list[str] = []
    for path in sorted(journal_dir.glob("*.jsonl")):
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        for line in text.splitlines():
            if line.strip():
                lines.append(line)
    tail = lines[-n:]
    for line in tail:
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        print(json.dumps(rec, sort_keys=True), flush=True)
    if not tail:
        print("no journal records", flush=True)
    return 0


# ---- internals ------------------------------------------------------------


def reconcile_intents(*, venue: str, venue_obj: Any, home: Path | None = None, clock=None) -> str:
    """Settle unresolved intents for ``venue`` from venue evidence, now.

    Takes the same per-venue lock as ``tick`` so an explicit request and a
    scheduled tick cannot account the same outcome twice. Returns ``"busy"``
    when a tick holds the lock, otherwise ``"done"``. It never sends orders.

    As the tick does, it settles only the intents of the one mode the venue's
    arms share (``_settling_mode``). With no arm, mixed arms or a
    conflicting adapter (``_adapter_matches``), it settles nothing.

    Returns ``"read_only"``, before the lock and any venue call, when the
    venue holds live state this build cannot manage (``storage.live_marker``).
    Such a build settles no live intent on any venue.
    """
    home = Path(home) if home is not None else kb_paths.home()
    guard = live_marker.guard(home)
    if guard.covers(venue):
        print(f"live read-only: {guard.message(venue)}", flush=True)
        return "read_only"
    lock = TickLock(home, venue)
    if not lock.acquire():
        return "busy"
    try:
        now = clock() if clock is not None else _now_seconds()
        try:
            config = kb_config.load_config(home)
        except UnicodeDecodeError:
            # Bytes that are not text name no arm, as a config that is not JSON
            # does (``load_config``): no mode, so nothing is settled.
            config = kb_config.Config()
        armed = [a for a in config.armed if a.venue == venue]
        mode = _settling_mode(armed)
        if mode is None or not _adapter_matches(venue_obj, mode, scheduled=False):
            return "done"
        _resolve_obligations(
            home,
            venue=venue,
            venue_obj=venue_obj,
            snap=venue_obj.snapshot(),
            journal=kb_journal.append,
            now=now,
            mode=mode,
            paper_intents_only=guard.blocked,
        )
        return "done"
    finally:
        lock.release()


OPERATOR_EXECUTED = "executed"
OPERATOR_NOT_EXECUTED = "not_executed"
# Venue observations that are an outcome. ``open`` and ``partial`` are not:
# the order may still be working, so only a typed assertion settles it.
_SETTLED_OBSERVATIONS = frozenset({"filled", "absent"})
# Lock for an intent committed without a venue: no tick accounts those, but two
# operator resolves of the same one must still not interleave.
_UNSCOPED_INTENT_LOCK = "unscoped-intents"
_OPERATOR_RESOLVE_MESSAGES = {
    "order_resolved": "Order resolved. Nothing was sent to the exchange.",
    "order_already_resolved": "This order was already resolved. Nothing changed.",
    "bad_input": "The resolve request is not well formed.",
    "obligations_unavailable": "Unresolved orders cannot be read right now. Nothing changed.",
    "order_not_found": "No unresolved order has this client order ID.",
    "tick_running": "A tick for this venue is running. Try again in a moment.",
    "no_venue_evidence": "No venue lookup is recorded for this order. Say what happened and type its client order ID.",
    "order_still_working": (
        "The last venue lookup shows this order still working. Cancel it at the exchange and wait for the next "
        "lookup, or say what happened and type its client order ID."
    ),
    "confirmation_required": "Type the client order ID to confirm what you assert.",
    "confirmation_mismatch": "The typed client order ID does not match this order.",
    "executed_qty_invalid": "Executed quantity must be a non-negative decimal number.",
    "executed_qty_above_requested": "Executed quantity cannot exceed the quantity the order requested.",
    "requested_qty_unknown": "The order's requested quantity cannot be read, so an executed quantity cannot be checked.",
    "executed_below_accounted": "The journal already records more executed quantity for this order than asserted.",
    "executed_below_stop_record": (
        "The exchange's record of this stop shows it executed the held quantity. Resolve it as executed with that "
        "quantity: less would count units the stop already sold as still owned. Nothing changed."
    ),
    "journal_unreadable": (
        "A journal line cannot be read, and it may already record this order, so resolving it now could count it "
        "twice. Repair the journal, then resolve the order. Nothing changed."
    ),
    live_marker.CODE_LIVE_READ_ONLY: (
        "This build cannot manage this home's live state, so it does not resolve its live orders. Nothing changed."
    ),
}


@dataclass(frozen=True)
class OperatorResolveResult:
    """What one operator resolve did. ``code`` is stable; see ``_OPERATOR_RESOLVE_MESSAGES``."""

    code: str
    ok: bool = False
    effect: str = "refused"
    outcome: str | None = None
    filled_qty: Decimal | None = None
    evidence: str | None = None
    attributed: bool = False
    detail: str | None = None

    @property
    def message(self) -> str:
        return self.detail or _OPERATOR_RESOLVE_MESSAGES.get(self.code, self.code)


def _operator_qty(raw: object) -> Decimal | None:
    """An operator-typed executed quantity: a finite, non-negative decimal string."""
    if not isinstance(raw, str):
        return None  # a JSON number is not an exact Decimal
    try:
        value = Decimal(raw)
    except (InvalidOperation, ValueError):
        return None
    if not value.is_finite() or value < 0:
        return None
    return value if value != 0 else Decimal(0)


def resolve_order_by_operator(
    *,
    coid: str,
    outcome: str | None = None,
    executed_qty: object = None,
    confirmation: object = None,
    home: Path | None = None,
    clock=None,
) -> OperatorResolveResult:
    """Retire one unresolved intent on the operator's word. Never sends an order.

    Without ``outcome`` the intent's latest recorded venue observation settles
    it, and no confirmation is needed, but only when that observation is an
    outcome (``filled`` or ``absent``); an ``open`` or ``partial`` order may
    still fill and is refused as ``order_still_working``. With ``outcome``
    (``not_executed``, or ``executed`` with ``executed_qty``) the operator
    asserts what happened without venue evidence and must type ``coid`` back
    as ``confirmation``.

    Runs under the intent venue's tick lock (``tick_running`` while a tick
    holds it). Durable writes follow ``_resolve_obligations``: evidence (the
    assertion row; a venue observation is already recorded), then the journal
    record for executed quantity not yet accounted under ``resolved_coid``,
    then the ``intent_resolved`` row. Quantity is attributed only to the owner
    recorded in the intent; without one it stays external and is not
    journaled. A resolved intent is left as it is (``order_already_resolved``).

    A stop hold (``UNLISTED_STOP_KIND``) holds what its stop's own order record
    showed executed, so only ``executed`` with that quantity settles it; less,
    or ``not_executed``, is ``executed_below_stop_record``.

    A resolve that would journal a quantity while an unreadable journal line
    may hold a record of the intent (``_record_may_be_unreadable``) is refused
    as ``journal_unreadable`` and writes nothing: what that record journaled
    would be journaled again.
    """
    if not isinstance(coid, str) or not coid:
        return OperatorResolveResult(code="bad_input")
    asserted: Decimal | None = None
    if outcome is None:
        if executed_qty is not None or confirmation is not None:
            return OperatorResolveResult(code="bad_input")
    elif outcome == OPERATOR_EXECUTED:
        asserted = _operator_qty(executed_qty)
        if asserted is None:
            return OperatorResolveResult(code="executed_qty_invalid")
    elif outcome == OPERATOR_NOT_EXECUTED:
        if executed_qty is not None:
            return OperatorResolveResult(code="bad_input")
        asserted = Decimal(0)
    else:
        return OperatorResolveResult(code="bad_input")
    if outcome is not None:
        if confirmation is None or confirmation == "":
            return OperatorResolveResult(code="confirmation_required")
        if confirmation != coid:
            return OperatorResolveResult(code="confirmation_mismatch")

    home = Path(home) if home is not None else kb_paths.home()
    intent = _unresolved_intent(home, coid)
    if not isinstance(intent, kb_obligations.Obligation):
        return intent
    guard = live_marker.guard(home)
    if guard.blocked and intent.mode != "paper":
        # A build that cannot manage the home's live state never rewrites it.
        return OperatorResolveResult(code=live_marker.CODE_LIVE_READ_ONLY, detail=guard.message(intent.venue))
    lock = TickLock(home, intent.venue or _UNSCOPED_INTENT_LOCK)
    if not lock.acquire():
        return OperatorResolveResult(code="tick_running")
    try:
        # Read again under the lock: a tick may have settled the intent meanwhile.
        intent = _unresolved_intent(home, coid)
        if not isinstance(intent, kb_obligations.Obligation):
            return intent
        now = clock() if clock is not None else _now_seconds()
        return _settle_by_operator(home, intent, outcome=outcome, asserted=asserted, now=now)
    finally:
        lock.release()


def _unresolved_intent(home: Path, coid: str) -> kb_obligations.Obligation | OperatorResolveResult:
    view = kb_obligations.read_obligations(home)
    if not view.available:
        return OperatorResolveResult(code="obligations_unavailable")
    intent = next((o for o in view.unresolved if o.coid == coid), None)
    if intent is not None:
        return intent
    try:
        resolution = kb_obligations.read_resolution(home, coid)
    except kb_obligations.ObligationsUnavailable:
        return OperatorResolveResult(code="obligations_unavailable")
    if resolution is None:
        return OperatorResolveResult(code="order_not_found")
    try:
        filled: Decimal | None = Decimal(str(resolution.get("filled_qty")))
    except (InvalidOperation, ValueError):
        filled = None
    return OperatorResolveResult(
        code="order_already_resolved",
        ok=True,
        effect="unchanged",
        outcome=resolution.get("outcome") if isinstance(resolution.get("outcome"), str) else None,
        filled_qty=filled if filled is not None and filled.is_finite() else None,
        evidence=resolution.get("evidence") if isinstance(resolution.get("evidence"), str) else None,
    )


def _settle_by_operator(
    home: Path, intent, *, outcome: str | None, asserted: Decimal | None, now: float
) -> OperatorResolveResult:
    """Account and retire ``intent`` while its venue's tick lock is held."""
    field = _QTY_FIELD_FOR_INTENT.get(intent.kind or "")
    attributed = field is not None and None not in (intent.venue, intent.pack_id, intent.mode)
    accounted = Decimal(0)
    stop_coid: str | None = None
    if attributed and intent.kind == "stop":
        # A repaired stop's fills may have been debited by any tick, by id:
        # what is accounted is what the journal's fills explain for it.
        identity = OwnershipIdentity(pack_id=intent.pack_id, venue=intent.venue, pair=intent.pair, mode=intent.mode)
        accounted = stop_fill_explained(home, identity).get(intent.coid, Decimal(0))
    elif attributed and intent.kind == UNLISTED_STOP_KIND:
        # Fills naming the held stop that a tick debited by id since the hold
        # count, and so does what an interrupted resolve already journaled.
        listed = _unlisted_stop_listed(home, intent)
        if listed is None:
            return OperatorResolveResult(code="obligations_unavailable")
        stop_coid = listed[0]
        accounted = listed[2] + _accounted_for(home, intent.coid, field)[0]
        if outcome is not None and (asserted is None or asserted < listed[1]):
            # The stop's own order record showed it executed all it holds, so
            # the operator only confirms that quantity: an answer of less (or
            # "not executed") would count units the stop sold as still owned.
            return OperatorResolveResult(code="executed_below_stop_record")
    elif attributed:
        accounted = _accounted_for(home, intent.coid, field)[0]
    store = OperationalStore(home / "ops.sqlite")
    if outcome is None:
        if intent.last_observation is None or intent.observed_status is None or intent.observed_qty is None:
            return OperatorResolveResult(code="no_venue_evidence")
        if intent.observed_status not in _SETTLED_OBSERVATIONS:
            # An open or partly executed order may still fill: its lookup is not
            # an outcome, so settling on it would lift the entry hold too early.
            return OperatorResolveResult(code="order_still_working")
        status = intent.observed_status
        # An observation row is written once per change of kind; later partial
        # lookups may have journaled more than the row shows.
        filled = max(intent.observed_qty, accounted)
        evidence = "operator_accepted_venue_observation"
    else:
        filled = asserted if asserted is not None else Decimal(0)
        if outcome == OPERATOR_EXECUTED:
            if intent.qty is None:
                return OperatorResolveResult(code="requested_qty_unknown")
            if filled > intent.qty:
                return OperatorResolveResult(code="executed_qty_above_requested")
        if filled < accounted:
            return OperatorResolveResult(code="executed_below_accounted")
        status = "filled" if filled > 0 else "absent"
        evidence = "operator_asserted"
    if (
        attributed
        and filled > accounted
        and _record_may_be_unreadable(home, intent, venue=intent.venue, stop_coid=stop_coid)
    ):
        return OperatorResolveResult(code="journal_unreadable")
    if outcome is not None:
        kb_obligations.record_assertion(store, coid=intent.coid, outcome=outcome, filled_qty=filled, ts=int(now))
    if attributed and filled > accounted and intent.kind == "stop":
        # No fill names the part the operator says executed beyond what fills
        # explain: it is journaled as asserted, under the stop's coid.
        _journal_stop_record(
            intent, venue=intent.venue, journal=kb_journal.append, now=now, qty=filled - accounted, fill_ids=[]
        )
    elif attributed and filled > accounted and stop_coid is not None:
        # The same for a stop hold: the record names the stop, so a fill of it
        # listed later is held for the operator, never debited a second time.
        _journal_unlisted_stop_record(intent, stop_coid, journal=kb_journal.append, now=now, qty=filled - accounted)
    elif attributed and filled > accounted:
        _account_intent(
            home,
            intent,
            OrderOutcome(status=status, filled_qty=filled, authoritative=True),
            venue=intent.venue,
            journal=kb_journal.append,
            now=now,
        )
    kb_obligations.record_resolution(store, coid=intent.coid, outcome=status, filled_qty=filled, evidence=evidence)
    return OperatorResolveResult(
        code="order_resolved",
        ok=True,
        effect="changed",
        outcome=status,
        filled_qty=filled,
        evidence=evidence,
        attributed=attributed,
    )


# ---- operator close ---------------------------------------------------------

_CLOSE_MESSAGES = {
    "position_closed": (
        "Position closed: only this strategy's quantity was sold, after its stop was cancelled. "
        "New buys stay paused until you resume them, or stop the run and arm it again."
    ),
    "close_pending": (
        "Close sent for only this strategy's quantity, after its stop was cancelled. What executed is settled "
        "from the exchange's own record. Once the sale is settled, use Resume new buys to release the hold "
        "when the safety checks pass."
    ),
    CLOSED_BY_STOP: (
        "The stop sold this strategy's position as the close began, so nothing more was sold. New buys stay off."
    ),
    CLOSE_UNRESOLVED: (
        "The stop sold what the account held of this strategy's position as the close began, but the journal "
        "says the strategy owned more than the account showed. Nothing more was sold, and new buys stay off. "
        "Check the account against the journal before resuming."
    ),
    CLOSE_HELD: (
        "The stop was cancelled, then the exchange showed a sale it could not place on a pair, so nothing was "
        "sold: it may have been this strategy's stop. The next tick checks it again and re-places the stop if "
        "the position is still held. New buys stay off."
    ),
    "venue_rejected": (
        "The exchange refused the close, so nothing was sold. The stop was cancelled first: the next tick "
        "re-places it. New buys stay off."
    ),
    "outcome_unknown": (
        "The close's outcome is not known yet. It is never sent again: the next tick settles it from the "
        "exchange's own record. New buys stay off."
    ),
    "bad_input": "The close request is not well formed.",
    "confirmation_required": "Type the pair to confirm the close.",
    "confirmation_mismatch": "The typed pair does not match this run's pair.",
    "not_armed": "No strategy is armed on this venue and pair.",
    "restore_fence": (
        "This home was restored, and live runs on this venue send nothing until the kill switch is released. "
        "Nothing was sent."
    ),
    "restore_unmatched": (
        "This home was restored, and the exchange does not agree with the restored records for this run, "
        "so nothing is sold. Compare them in Operations. Nothing was sent."
    ),
    "tick_running": "A tick for this venue is running. Try again in a moment.",
    "obligations_unavailable": "Unresolved orders cannot be read right now. Nothing was sent.",
    "obligation_open": (
        "An order on this venue is not settled yet: the next tick settles it from the exchange's record, or "
        "resolve it in Operations. Nothing was sent."
    ),
    "ownership_ambiguous": "The journal cannot show exactly what this strategy owns. Nothing was sent.",
    "nothing_to_close": "This strategy owns nothing on this pair. Nothing was sent.",
    "venue_unavailable": "The venue could not be reached. Nothing was sent.",
    "candles_unavailable": "No closed candle could be read for this pair. Nothing was sent.",
    RULES_UNAVAILABLE: (
        "The strategy file and the copy saved when the run started can't be read, so Krellbot can't tell which "
        "candles this run reads, or check its stop, until the file is back. Nothing was sent."
    ),
    STOP_CANCEL_FAILED: "The resting stop could not be cancelled, so nothing was sold. Check the stop at the venue.",
    STOP_CANCEL_UNRECONCILED: (
        "Krellbot cancelled this strategy's stop earlier and has not yet read from the exchange what that stop "
        "executed, so what the strategy owns is not known. Nothing was sent. Try again after the next tick."
    ),
    "stop_cancel_unwritable": (
        "Krellbot could not record the strategy's stop before cancelling it, so nothing was cancelled or sold. "
        "Check that the Krellbot home folder can be written."
    ),
    "config_busy": "Another command is updating this run's settings. Try again in a moment. Nothing was sent.",
    PAPER_RUN_CHANGED: (
        "The paper run you reviewed was stopped or armed again, so nothing was cancelled or sold. "
        "If a run is armed on this venue and pair now, review it, then confirm the close again."
    ),
}

# An arm number a close may name: what the paper status shows (``X-Krellbot-Paper-Arm``).
_ARM_NUMBER = re.compile(r"[1-9][0-9]{0,63}")

# What the paper loss check after a close found (``_check_loss_after_close``), added to the close's own words.
_LOSS_CHECK_MESSAGES = {
    "held": " The paper loss check then froze new entries everywhere. Review or release the freeze in Operations.",
    "pending": " The paper loss check did not finish. Every new buy still checks the paper loss limits first.",
}


@dataclass(frozen=True)
class ClosePositionResult:
    """What one operator close did. ``code`` is stable; see ``_CLOSE_MESSAGES``.

    ``ok`` is true for ``position_closed``, ``close_pending`` and
    ``closed_by_stop``. ``effect`` is
    ``changed`` once the stop was cancelled and entries held, ``refused``
    otherwise (a refusal writes nothing but the one paper record
    ``close_position`` names). ``sold_qty`` is the quantity
    journaled as executed (paper); a live close journals 0 and is settled
    later. ``gate_message`` carries the live gate's own words for its codes.
    ``loss_check`` is what the paper loss check after a paper close that
    changed something found, ``"held"`` or ``"pending"``
    (``_check_loss_after_close``); it never changes the other fields.
    """

    code: str
    ok: bool = False
    effect: str = "refused"
    mode: str | None = None
    client_order_id: str | None = None
    requested_qty: Decimal | None = None
    sold_qty: Decimal | None = None
    gate_message: str | None = None
    loss_check: str | None = None

    @property
    def message(self) -> str:
        words = _CLOSE_MESSAGES.get(self.code) or self.gate_message or self.code
        return words + _LOSS_CHECK_MESSAGES.get(self.loss_check or "", "")


def close_position(
    *,
    venue: object,
    pair: object,
    confirmation: object,
    arm_id: object = None,
    open_venue: Callable[[list[kb_config.ArmedPack]], Any] | None = None,
    home: Path | None = None,
    clock: Callable[[], float] | None = None,
) -> ClosePositionResult:
    """Sell exactly the strategy-owned quantity of the arm on ``venue`` ``pair`` now.

    The operator types ``pair`` back as ``confirmation``. This is the tick's
    exit, run on request under the venue's ``TickLock`` without waiting for a
    bar: it cancels the arm's stop, sells what the strategy owns (computed as
    the tick computes it, in Decimal, never external units), journals what
    executed and holds new entries with ``closed_by_operator_at``.

    ``arm_id`` is the arm number of the run the operator reviewed, as the
    paper status shows it (``X-Krellbot-Paper-Arm``), or None when the caller
    names none (an older page, the live panel, another caller). When given,
    a close of any other run is refused with ``paper_run_changed``.

    Refusals write nothing (no config, journal or ledger change), with one
    exception on paper: once the snapshot is read, a scheduled fill whose
    tick record was lost is journaled from the wallet's receipt before what
    the arm owns is worked out, as the tick journals it
    (``_journal_unrecorded_installment``), and a later refusal keeps that
    record. The order of checks: well-formed input (an ``arm_id`` that is
    not an arm number the status could show is ``bad_input``), the typed
    pair, the arm, the arm number when one is given, the live gate (on live
    the restore fence refuses; the kill switch alone does not), the tick
    lock, the arm again, unreadable or open obligations on the venue and
    mode, ambiguous ownership. Only then is
    ``open_venue(armed_for_venue)`` called (default: ``cli.venue_for_tick``),
    which returns ``(venue_obj, reader)`` or a refusal string; a candle must
    be readable (a paper run with no rules to follow reads none:
    ``strategy_rules_unavailable``) and the snapshot must show nothing unrecorded (an unlinked
    sell is ambiguous ownership) and an owned quantity above zero.

    A paper close acts only on the run it first read: the same run
    (``_same_run``) from the same armed bytes (``pack_sha256``). When it
    reads the arm again under the tick lock, nothing armed is still
    ``not_armed`` and another run is refused with ``paper_run_changed``.
    After the candles and before the snapshot, and under the config lock
    before the marker is saved, a run stopped or armed again is refused with
    ``paper_run_changed`` (``_paper_run_changed``). After that last check
    the close completes: a run stopped once its stop is cancelled keeps the
    sale, and a run armed again then is not held by it.

    Under the config lock the marker is saved and a fresh snapshot checks
    for a stop fill. PaperVenue removes this run's stops with its sale.
    For venues that cancel first, the relevant stops must be gone, else the
    marker is reverted and the close refused (``stop_cancel_failed``). What is
    sold never exceeds the owned quantity less any base the venue lost while
    the stop was cancelled, nor the owned quantity less any stop fill first
    seen after the cancel. When such a fill sold everything, nothing more is
    sent and the hold on new entries stays (``closed_by_stop``). When the fill
    covers only what the balance showed, and the journal attributes more,
    nothing more is sent, the hold stays and the close is not reported as done
    (``close_unresolved``). The exit is an Outbox intent of kind ``exit``
    under a fresh coid, committed before the send and never resent, with the
    latest closed bar as its owner bar (the journal record's ``bar_ts``).
    Paper journals what its venue executed. Live marks the intent before the
    send and journals ``exit_qty`` 0; ``_resolve_obligations`` settles it once
    by ``resolved_coid`` (M28.27), and the open obligation refuses a repeat. A
    documented venue refusal is journaled and resolves the intent as not
    executed (M28.28).

    The marker is not ``entries_paused``, so the restore fence never reads it
    and a live close under the kill switch leaves the venue's next tick, its
    exits, stops and reconcile running. Entries come back when the arm is
    explicitly resumed by the operator or replaced with a new arm.

    A paper close that changed something then runs the tick's paper loss
    check before it answers, still under the tick lock
    (``_check_loss_after_close``): a limit it reaches freezes new entries
    now, not at the next tick. The close stands whatever that check finds.
    """
    if not isinstance(venue, str) or not venue or not isinstance(pair, str) or not pair:
        return ClosePositionResult(code="bad_input")
    if confirmation is not None and not isinstance(confirmation, str):
        return ClosePositionResult(code="bad_input")
    if arm_id is not None and not (isinstance(arm_id, str) and _ARM_NUMBER.fullmatch(arm_id)):
        return ClosePositionResult(code="bad_input")
    if not confirmation:
        return ClosePositionResult(code="confirmation_required")
    if confirmation != pair:
        return ClosePositionResult(code="confirmation_mismatch")

    home = Path(home) if home is not None else kb_paths.home()
    config = kb_config.load_config(home)
    armed = kb_config.find_armed(config, venue, pair)
    if armed is None:
        return ClosePositionResult(code="not_armed")
    if arm_id is not None and armed.arm_id != arm_id:
        # The operator reviewed another run than the one armed now.
        return ClosePositionResult(code=PAPER_RUN_CHANGED, mode=armed.mode)
    refused = _close_gate(home, venue, armed, config)
    if refused is not None:
        return refused

    lock = TickLock(home, venue)
    if not lock.acquire():
        return ClosePositionResult(code="tick_running", mode=armed.mode)
    try:
        now = clock() if clock is not None else _now_seconds()
        observed: list[tuple[dict, Candle]] = []
        result = _close_locked(home, venue, pair, open_venue=open_venue, now=now, observed=observed, first=armed)
        if result.mode == "paper" and result.effect == "changed":
            result = dataclasses.replace(result, loss_check=_check_loss_after_close(home, venue, pair, observed))
        return result
    finally:
        lock.release()


def _check_loss_after_close(home: Path, venue: str, pair: str, observed: list[tuple[dict, Candle]]) -> str | None:
    """The scheduled run's paper loss check, once a paper close changed something; see ``ClosePositionResult``.

    As a tick does, it first saves the latest closed candle the close read as
    the pair's mark (``global_loss.record_close``), so what the run still holds
    is valued from the close's own read, then calls
    ``live_gate.check_paper_loss``: the same limits, price age, freeze and
    generation. It runs after the sale, holding only the venue's tick lock,
    and reads nothing over the network: the mark's lock and then the entry
    lock are each waited for within their bound, one after the other, in the
    tick's order. Whatever fails here leaves the close as it stands and
    answers ``"pending"``: every paper entry's admission checks the limits
    again under the entry lock, so a failure only delays the freeze.
    """
    try:
        if observed:
            from krellbot.application import global_loss

            pack, bar = observed[0]
            global_loss.record_close(home, venue, pair, pack, bar)
        return live_gate.check_paper_loss(home)
    except Exception as exc:  # noqa: BLE001 — the sale is done, and its answer must say so
        print(f"close: paper loss check pending: {type(exc).__name__}", flush=True)
        return "pending"


def _close_gate(
    home: Path, venue: str, armed: kb_config.ArmedPack, config: kb_config.Config
) -> ClosePositionResult | None:
    """The live gate for a close; None when it may run (paper always may).

    The restore fence of any live arm on the venue refuses, as it halts that
    venue's whole tick. The kill switch alone does not: ``check_live_tick``
    lets exits run under it. Any other gate refusal of the arm is returned
    with the gate's code (``live_disabled_paper_only_release`` in this build).
    A restored home's hold refuses until the venue agreed with the arm's
    records (``run.restored_home``), as it holds the tick's exits.
    """
    if armed.mode != "live":
        return None
    for live_armed in config.armed:
        if live_armed.venue != venue or live_armed.mode != "live":
            continue
        result = live_gate.check_live_tick(
            home, venue=venue, pair=live_armed.pair, entries_paused=live_armed.entries_paused
        )
        if not result.ok and result.code == live_gate.CODE_KILL_SWITCH:
            return ClosePositionResult(code="restore_fence", mode="live")
    result = live_gate.check_live_tick(home, venue=venue, pair=armed.pair, entries_paused=armed.entries_paused)
    if not result.ok:
        return ClosePositionResult(code=result.code, mode="live", gate_message=result.message)
    if kb_restored_home.close_refused(home, armed):
        return ClosePositionResult(code=kb_restored_home.CODE_UNMATCHED, mode="live")
    return None


def _close_locked(
    home: Path,
    venue: str,
    pair: str,
    *,
    open_venue: Callable[[list[kb_config.ArmedPack]], Any] | None,
    now: float,
    observed: list[tuple[dict, Candle]] | None = None,
    first: kb_config.ArmedPack | None = None,
) -> ClosePositionResult:
    """Everything after the tick lock; see ``close_position``.

    Once a paper close has read its rules and candles, it adds them to
    ``observed`` as ``(rules, latest candle)``, for the loss check after it.

    ``first`` is the arm the close read before it took the lock: a paper
    close refuses with ``paper_run_changed`` here once another run is armed
    (nothing armed is ``not_armed``), and after the candles and in
    ``_set_closed_marker`` once that run was stopped or armed again. The
    stop is cancelled only after the last of these checks.
    """
    config = kb_config.load_config(home)
    armed = kb_config.find_armed(config, venue, pair)
    if armed is None:
        return ClosePositionResult(code="not_armed")
    if first is not None and _paper_run_changed(first, armed):
        return ClosePositionResult(code=PAPER_RUN_CHANGED, mode=first.mode)
    mode = armed.mode
    identity = _ownership_identity(armed, venue)
    view = kb_obligations.read_obligations(home)
    if not view.available:
        return ClosePositionResult(code="obligations_unavailable", mode=mode)
    if view.blocks_entries(venue=venue, mode=mode):
        return ClosePositionResult(code="obligation_open", mode=mode)
    ownership = project_ownership(home, identity)
    if ownership.ambiguous:
        return ClosePositionResult(code=OWNERSHIP_AMBIGUOUS, mode=mode)

    armed_for_venue = [a for a in config.armed if a.venue == venue]
    opener = open_venue if open_venue is not None else _default_close_venue(home)
    try:
        opened = opener(armed_for_venue)
    except (InstrumentMetadataError, OSError, RuntimeError, ValueError, TypeError, KeyError):
        opened = None
    if not isinstance(opened, tuple) or len(opened) != 2:
        return ClosePositionResult(code="venue_unavailable", mode=mode)
    venue_obj, reader = opened
    try:
        candles = list(reader(venue, pair) or [])
    except (InstrumentMetadataError, OSError, RuntimeError, ValueError, TypeError, KeyError):
        candles = []  # a feed failure (``cli.CandleFetchError`` is a RuntimeError): no candle read
    if not candles:
        # A paper run with no rules to follow reads no candle (``cli``): say so.
        unread = mode == "paper" and tick_rules(home, armed)[1] == RULES_UNAVAILABLE
        return ClosePositionResult(code=RULES_UNAVAILABLE if unread else "candles_unavailable", mode=mode)
    bar_ts = int(candles[-1].ts_ms)
    # A missing or unreadable pack must never block a protective close.
    close_pack = {}
    if mode == "paper":
        try:
            # The rules the tick follows, whose timeframe the candles were read at.
            close_pack = tick_rules(home, armed)[0]
        except (OSError, ValueError, TypeError, RecursionError):
            pass
        if observed is not None:
            observed.append((close_pack, candles[-1]))
        # The candle read can take a while, and a stop or arm can land meanwhile:
        # the run is checked again before its snapshot is read.
        try:
            replaced = _paper_run_changed(armed, kb_config.find_armed(kb_config.load_config(home), venue, pair))
        except OSError:
            return ClosePositionResult(code="config_busy", mode=mode)
        if replaced:
            return ClosePositionResult(code=PAPER_RUN_CHANGED, mode=mode)
    try:
        snap = venue_obj.snapshot()
    except (InstrumentMetadataError, OSError, RuntimeError, ValueError):
        return ClosePositionResult(code="venue_unavailable", mode=mode)
    snap_orders = _stop_orders_for(venue_obj, _snapshot_orders(snap), pair)
    if snap_orders is None:
        return ClosePositionResult(code=OWNERSHIP_AMBIGUOUS, mode=mode)
    if mode == "paper" and _journal_unrecorded_installment(
        home, kb_journal.append, now=now, venue=venue, armed=armed, identity=identity, snap=snap
    ):
        # A scheduled fill whose tick record was lost, journaled before anything
        # below reads the journal, as the tick does. A fill of its stop is then
        # debited; while that stop rests, this close sells the fill and its
        # record takes it off again.
        ownership = project_ownership(home, identity)
        if ownership.ambiguous:
            return ClosePositionResult(code=OWNERSHIP_AMBIGUOUS, mode=mode)

    if _stop_cancel_pending(home, identity):
        # A cancel this arm began (a close or an exit that failed, or a run
        # that stopped) is held first from each stop's own record: while it
        # cannot be, or once it holds anything, the close is refused. Stops it
        # names that still rest are cancelled again below.
        try:
            left, held = _reconcile_stop_cancel(
                home,
                armed,
                identity,
                venue_obj,
                snap_orders=snap_orders,
                own=_own_order_coids(home, armed, venue, identity, candles, view),
                ownership=ownership,
                bar_ts=bar_ts,
            )
        except StoreError as exc:
            print(f"close refused: intent refused: {exc.code}", flush=True)
            return ClosePositionResult(code=STOP_CANCEL_UNRECONCILED, mode=mode)
        if left == _CANCEL_UNREAD:
            return ClosePositionResult(code=STOP_CANCEL_UNRECONCILED, mode=mode)
        if held:
            return ClosePositionResult(code="obligation_open", mode=mode)

    base, _quote = _base_quote(pair)
    if mode == "live" and venue == "kraken":
        from krellbot.venues.kraken import balance_assets

        base, _quote = balance_assets(pair, (base, _quote), _snapshot_balances(snap))
    fills, unresolved_sells = _fills_named_as(venue_obj, snap.recent_fills or [], pair)
    _journal_live_fills(home, venue, fills, kb_journal.append, now, mode)
    debited_rows = _stop_fill_rows(home, identity, fills)
    stop_fill_qty = sum((Decimal(row["qty"]) for row in debited_rows), Decimal(0))
    journal_qty = max(ownership.attributable_qty - stop_fill_qty, Decimal(0))
    if journal_qty > 0 and unresolved_sells:
        # The venue could not say which pair a sell was on, so it may be this
        # arm's stop and what is owned is not known; the tick holds the same.
        return ClosePositionResult(code=OWNERSHIP_AMBIGUOUS, mode=mode)
    if journal_qty > 0 and _unrecorded_unlinked_sell(home, identity, fills):
        # A sell the venue cannot link may be this arm's stop: the tick would
        # hold it for an operator resolve, so what is owned is not known.
        return ClosePositionResult(code=OWNERSHIP_AMBIGUOUS, mode=mode)
    venue_base = _snapshot_balances(snap).get(base, Decimal(0)) + _held_by_own_stops(
        venue_obj, snap, home, armed, venue, identity, candles, view
    )
    recognized = _recognized_open_qty(armed, venue, candles, snap_orders)
    attributed = max(journal_qty, recognized)
    owned = min(venue_base, attributed)
    if owned <= 0:
        return ClosePositionResult(code="nothing_to_close", mode=mode)
    external = venue_base - owned

    with kb_config._paper_command_transaction(home) as acquired:
        if not acquired:
            return ClosePositionResult(code="config_busy", mode=mode)
        marker_refused = _set_closed_marker(home, armed, int(now))
        if marker_refused is not None:
            return ClosePositionResult(code=marker_refused, mode=mode)
        own = _own_order_coids(home, armed, venue, identity, candles, view)
        baseline = _stops_on(snap_orders, pair)
        # The stops the snapshot shows, and those the cancel's own complete
        # read finds, are recorded before any cancel is sent: if the close
        # stops before what they executed is held, the next tick reads them.
        recorder = _StopCancelRecorder(home, identity, _stop_sizes(snap_orders, pair), bar_ts=bar_ts)
        try:
            cancelled = _cancel_stops_for_close(
                venue_obj,
                pair,
                own=own,
                seen=set(baseline),
                base=base,
                owned=owned,
                external=external,
                record=recorder,
                unread=_snapshot_unread_rows(snap),
            )
        except StoreError as exc:
            _clear_closed_marker(home, armed, int(now))  # a refusal writes nothing
            print(f"close refused: intent refused: {exc.code}", flush=True)
            return ClosePositionResult(code=StopCancelUnwritable.code, mode=mode)
        cancel_left = recorder.path
        if isinstance(cancelled, str):
            # The marker stays: a stop the cancel took off before it failed is
            # read back before anything else is sold or re-protected.
            _clear_closed_marker(home, armed, int(now))  # a refusal writes nothing
            return ClosePositionResult(code=cancelled, mode=mode)
        sellable, after, executed = cancelled

        after_fills, after_unresolved = _fills_named_as(venue_obj, after.recent_fills or [], pair)
        _journal_live_fills(home, venue, after_fills, kb_journal.append, now, mode)
        sale = _stop_sold_since_cancel(
            home,
            identity,
            fills,
            after_fills,
            after_unresolved,
            executed=executed,
            baseline=baseline,
            requested=_stop_sizes(snap_orders, pair),
            debited_rows=debited_rows,
            position_debit=ownership.position_stop_qty,
            bound=ownership.attributable_qty,
        )
        if isinstance(sale, str):
            # A sell that showed after the stop was cancelled may be this arm's
            # stop filling first, and the base balance cannot tell it from base
            # that arrived meanwhile, so nothing is sold. The stop stays
            # cancelled and new buys stay off; the next tick checks the sell
            # again and re-places the stop if it is needed.
            print(f"close held: {sale}", flush=True)
            return ClosePositionResult(code=CLOSE_HELD, effect="changed", mode=mode)
        try:
            # What only a stop's record shows comes off this close, but the
            # journal still counts it as owned: it is held until fills naming
            # the stop are debited for it, or an operator resolves it.
            held_now = _commit_unlisted_stop_holds(home, armed, identity, sale.unlisted, bar_ts=bar_ts)
            # Held: the cancel's marker is removed.
            _settle_stop_cancel(cancel_left)
            if held_now:
                print(
                    "close: a stop's order record shows execution no listed fill explains; "
                    "it is held until the fill is listed or resolved in Operations",
                    flush=True,
                )
        except StoreError as exc:
            # Nothing is sold: what the stop executed would not stay held. The
            # stop stays cancelled and new buys stay off, as for a held close.
            print(f"close held: intent refused: {exc.code}", flush=True)
            return ClosePositionResult(code=CLOSE_HELD, effect="changed", mode=mode)
        new_stop_qty = sale.sold
        if new_stop_qty > 0 and new_stop_qty >= owned and new_stop_qty < attributed:
            # The stop sold all the balance showed of the position, but the
            # journal attributes more. A balance short of the journal is no
            # proof the rest sold, so the close is not reported as done: nothing
            # more is sent and the hold on new buys is kept.
            print("close unresolved: the stop sold less than the journal attributes", flush=True)
            return ClosePositionResult(code=CLOSE_UNRESOLVED, effect="changed", mode=mode)
        if new_stop_qty > 0 and new_stop_qty >= owned:
            # The stop sold the position as the close began, whatever the
            # balance shows. The close the operator confirmed still stands: its
            # hold on new buys is kept, and nothing more is sent. The next tick
            # journals the stop fill.
            print("close: the stop sold the position as the close began", flush=True)
            return ClosePositionResult(code=CLOSED_BY_STOP, ok=True, effect="changed", mode=mode)
        if mode == "paper" and isinstance(venue_obj, PaperVenue) and 0 < sellable < owned - new_stop_qty:
            # A different stop can fill between snapshots. Do not retire our
            # protection for a sale that would leave part of this position.
            _clear_closed_marker(home, armed, int(now))
            return ClosePositionResult(code=CLOSE_UNRESOLVED, mode=mode)
        owned = min(sellable, owned - new_stop_qty)
        if owned <= 0:
            # Only the balance says nothing is left, and it cannot tell what took the base.
            _clear_closed_marker(home, armed, int(now))  # a refusal writes nothing
            return ClosePositionResult(code="nothing_to_close", mode=mode)
    stop_fills = _stop_fill_rows(home, identity, after_fills)
    stop_fill_ids = [row["id"] for row in stop_fills]
    stop_fill_qty = sum((Decimal(row["qty"]) for row in stop_fills), Decimal(0))
    coid = coid_for(
        pack_id=armed.pack_id,
        pack_version=armed.pack_version,
        venue=venue,
        pair=pair,
        bar_ts=int(now * 1000),
        intent="close",
    )
    body = json.dumps({"kind": "exit", "qty": str(owned), "pair": pair}, separators=(",", ":"), sort_keys=True)
    # A live acknowledgement is not an executed quantity (M28.27): the intent
    # is an obligation from before the send, settled by order_outcome.
    tracked = mode != "paper"
    venue_refusals: list[tuple[str, str]] = []
    intent_refused: str | None = None
    sold = Decimal(0)
    try:
        state, ref = _dispatch_place(
            home=home,
            mode=mode,
            venue=venue,
            # Persist the reason before dispatch in case the Close tick is lost.
            identity={**_intent_identity(armed, bar_ts), **({"operator_close": True} if tracked else {})},
            coid=coid,
            body=body,
            venue_obj=venue_obj,
            track=tracked,
            paper_exit_ids=own | _committed_order_coids(home, identity)
            if mode == "paper" and isinstance(venue_obj, PaperVenue)
            else None,
        )
    except StoreError as exc:
        # The commit, the mark or the sent flag failed: what was sent is not
        # known. A committed intent stays an obligation; nothing is resent.
        code, intent_refused = "outcome_unknown", exc.code
        print(f"intent refused: {exc.code}", flush=True)
    except VenueRejectedError as exc:
        code, intent_refused = "venue_rejected", _venue_refused(exc, coid, venue_refusals)
    except (InstrumentMetadataError, OSError, RuntimeError, ValueError, AttributeError):
        code = "outcome_unknown"  # committed before the send, so it stays an obligation
    else:
        if state != "sent":
            code = "outcome_unknown"  # a coid already committed is never sent again
        elif tracked:
            code = "close_pending"
        else:
            executed = _executed_exit_qty(mode, ref, requested=owned)
            if executed is None:
                audit_needs_reconcile(OperationalStore(home / "ops.sqlite"), coid=coid)
                code = "outcome_unknown"
            else:
                code, sold = "position_closed", executed
    _record_tick(
        kb_journal.append,
        now=int(now),
        venue=venue,
        pack=armed.pack_id,
        bar_ts=bar_ts,
        detail={
            "pair": pair,
            "mode": mode,
            "reason": CLOSE_REASON,
            **_paper_model(mode, close_pack),
            "close_coid": coid,
            "entry_qty": "0",
            "exit_qty": str(sold),
            "stop_qty": str(stop_fill_qty),
            **({"stop_fill_ids": stop_fill_ids} if stop_fill_ids else {}),
            # Which stop each fill executed (``stop_fill_explained``), for a
            # stop hold to settle on. A paper close records none, as before.
            **({"stop_fills": stop_fills} if stop_fills and mode != "paper" else {}),
            "owned_qty_after": str(owned - sold),
            "entries_paused": True,
            "kill_switch": live_gate.kill_state(home).engaged,
            "intent_refused": intent_refused,
        },
    )
    # Journal first, then retire the refused intent, as the tick does.
    for refused_coid, refused_code in venue_refusals:
        try:
            kb_obligations.record_rejection(OperationalStore(home / "ops.sqlite"), coid=refused_coid, code=refused_code)
        except StoreError as exc:
            print(f"intent refused: {exc.code}", flush=True)  # it stays unresolved and keeps holding entries
    return ClosePositionResult(
        code=code,
        ok=code in ("position_closed", "close_pending"),
        effect="changed",
        mode=mode,
        client_order_id=coid,
        requested_qty=owned,
        sold_qty=sold if code == "position_closed" else None,
    )


def _default_close_venue(home: Path) -> Callable[[list[kb_config.ArmedPack]], Any]:
    """The scheduler's own venue setup (``cli.venue_for_tick``) with its default fetch and transport.

    When every arm given is a paper arm on a public market (Hyperliquid,
    HollaEx), candles come from that venue's own public feed, as its scheduled
    tick reads them (``cli._public_tick_fetch``): the execution transport
    cannot read Hyperliquid's spot candles. Any other list, and so every live
    arm, keeps the default fetch.
    """

    def open_venue(armed_list: list[kb_config.ArmedPack]) -> Any:
        from krellbot import cli as kb_cli

        public = bool(armed_list) and all(a.mode == "paper" and a.venue in PUBLIC_MARKETS for a in armed_list)
        fetch = kb_cli._public_tick_fetch if public else kb_cli._default_fetch
        return kb_cli.venue_for_tick(home, armed_list, transport=kb_cli._default_transport(), fetch=fetch)

    return open_venue


def _cancel_stops_for_close(
    venue_obj: Any,
    pair: str,
    *,
    own: set[str],
    seen: set[str],
    base: str,
    owned: Decimal,
    external: Decimal,
    record: Callable[[dict[str, Decimal | None]], None] | None = None,
    unread: tuple = (),
) -> tuple[Decimal, Any, dict[str, tuple[str, Decimal]]] | str:
    """Cancel the pair's stops; return what may still be sold, the snapshot after and what stops executed, or a refusal code.

    A venue that tells its own stops apart cancels only the arm's (``own``)
    and must then show none of them open (``_cancel_own_stops``): a stop the
    person placed stays, and does not refuse the close. Any other venue
    cancels the pair's stops, and a fresh snapshot must show none resting.

    ``stop_cancel_failed`` when the cancel or a read raises, or a stop that
    must be gone is still resting: selling under it could sell the same units
    twice, and external ones after. Base the venue lost meanwhile may be that
    stop filling, so it comes off what is sold (``external`` is the base that
    was not the strategy's before the cancel). What may be sold can be zero;
    the snapshot is returned either way, so the caller can see whether a stop
    fill took the base. What the arm's stops executed (``_cancel_own_stops``)
    is returned too; a venue that does not tell its own stops says nothing.
    ``record`` goes to that venue's ``cancel_stops``; a ``StoreError`` it
    raises propagates, and nothing is cancelled. So do the rows the caller's
    snapshot could not read (``unread``; see ``_cancel_own_stops``).
    """
    if _tells_own_stops(venue_obj):
        return _cancel_own_stops(
            venue_obj,
            pair,
            own=own,
            seen=seen,
            base=base,
            owned=owned,
            external=external,
            record=record,
            unread=unread,
        )
    try:
        if isinstance(venue_obj, PaperVenue):
            # Recheck for a stop fill but keep protection until the wallet commits the sale.
            return (*_sellable_after(venue_obj.snapshot(), base=base, owned=owned, external=external), {})
        venue_obj.cancel_stops(pair)
        after = venue_obj.snapshot()
    except (InstrumentMetadataError, OSError, RuntimeError, ValueError):
        return STOP_CANCEL_FAILED
    remaining = _stop_orders_for(venue_obj, _snapshot_orders(after), pair)
    if remaining is None or any(
        getattr(o, "pair", None) == pair and getattr(o, "stop_price", None) is not None for o in remaining
    ):
        return STOP_CANCEL_FAILED
    return (*_sellable_after(after, base=base, owned=owned, external=external), {})


def _sale_price(venue_obj: Any, pair: str, latest: Candle, rules: PairRules) -> Decimal | None:
    """What a plan's profit sale would fill at now, or None when the wallet cannot say.

    The sale is decided at the paper wallet's own price, the forming bar's
    when there is one, so a sale the wallet would refuse at this price is not
    committed. The wallet reads its price again as it sells, from new candles
    on an online run. Below the target, it refuses the sale before anything
    changes (``VenueRejectedError``): the tick journals the code and settles
    the sale as never executed, and the next bar decides again. If the wallet
    cannot read a price as it sells, the sale stays open until the next run
    settles it, as any exit does.
    """
    modeled = getattr(venue_obj, "modeled_exit_price", None)
    if not callable(modeled):
        return (Decimal(str(latest.close)) * (10000 - SLIPPAGE_BPS) / 10000).quantize(
            Decimal(1).scaleb(-rules.price_decimals), rounding=ROUND_DOWN
        )
    try:
        return modeled(pair)
    except (RuntimeError, ValueError, OSError):
        return None


def _tells_own_stops(venue_obj: Any) -> bool:
    """True for a venue whose ``cancel_stops`` takes the arm's coids (``cancels_own_stops``).

    Kraken and Coinbase, the venues qualified for live orders, do: they
    cancel only the arm's stops, leave every other stop, and raise unless the
    venue then shows the arm's stops gone. PaperVenue instead removes
    this run's stops atomically with its sale.
    """
    return getattr(venue_obj, "cancels_own_stops", False) is True


def _cancel_own_stops(
    venue_obj: Any,
    pair: str,
    *,
    own: set[str],
    seen: set[str],
    base: str,
    owned: Decimal,
    external: Decimal,
    record: Callable[[dict[str, Decimal | None]], None] | None = None,
    unread: tuple = (),
) -> tuple[Decimal, Any, dict[str, tuple[str, Decimal]]] | str:
    """Cancel the arm's stops on ``pair`` and confirm they are gone; see ``_cancel_stops_for_close``.

    ``cancel_stops(pair, own=own, seen=seen, record=record)`` leaves the
    stops the person placed, and returns only once the venue shows none of
    the arm's stops open, with the coid and what each of the arm's stops
    executed in all, by order id: those it cancelled and those of ``seen``
    (the stop ids the snapshot before showed) that left the book. It calls
    ``record`` with the stops it is about to cancel before it sends any
    cancel: a ``StoreError`` from it (``StopCancelUnwritable``) propagates,
    and nothing is cancelled. Anything else (a refused cancel, a failed
    read, a stop still resting, a record it cannot read) raises and is
    ``stop_cancel_failed``: nothing is sold. A fresh snapshot then bounds
    what is sold, as for any close.

    ``unread`` holds the orders the caller's snapshot listed but could not
    read (``Truth.unread``; only Coinbase lists any). It goes to
    ``cancel_stops`` when it holds one, which then refuses while one may be
    the arm's stop: what the arm owns was read from that snapshot
    (``_held_by_own_stops``), so the cancel goes by it too, even where a
    later snapshot, such as the one an earlier arm's exit read after its
    cancel, reads that order in full.
    """
    kwargs: dict[str, Any] = {"own": own, "seen": seen}
    if record is not None:
        kwargs["record"] = record
    if unread:
        kwargs["unread"] = unread
    try:
        executed = venue_obj.cancel_stops(pair, **kwargs)
        after = venue_obj.snapshot()
    except StoreError:
        raise
    except (InstrumentMetadataError, OSError, RuntimeError, ValueError):
        return STOP_CANCEL_FAILED
    if not isinstance(executed, dict):
        return STOP_CANCEL_FAILED
    return (*_sellable_after(after, base=base, owned=owned, external=external), executed)


class _RepairHold(RuntimeError):
    """A known reason to hold this repair."""


_REPAIR_MESSAGES = {
    OPEN_ORDERS_UNREAD: "the venue listed an open order it could not read. Check open orders at the exchange.",
    "stop_lookup_failed": "the stop lookup failed. Check the order and its parent at the exchange.",
    "stop_owner_unknown": "this stop may belong to another run. Please compare the exchange order with the run history.",
    "legacy_stop_reference": "an older Kraken reference cannot identify the run. Check the order history at Kraken.",
    "stop_disappeared": "a stop disappeared during the check. Check recent fills at the exchange.",
    "stop_client_id_unknown": "a stop has no usable client ID. Check the order details at the exchange.",
    "stop_side_unknown": "a stop's side is unclear. Check whether it buys or sells at the exchange.",
    "reserved_stop_quantity_unknown": "the reserved quantity is unclear. Check the stop's remaining size at the exchange.",
}


def _repair_stops(venue_obj: Any, pair: str, stops: list, own: set[str]) -> list:
    """Which sell stops in the snapshot protect this arm? Never cancel a manual stop."""
    from krellbot.venues.coinbase import STOP_COID_SUFFIX, CoinbaseVenue
    from krellbot.venues.kraken import KrakenVenue, resolve_repair_stops

    if isinstance(venue_obj, CoinbaseVenue):
        own = own | {client + STOP_COID_SUFFIX for client in own}
    elif not isinstance(venue_obj, KrakenVenue):
        return stops

    sells = [order for order in stops if order.side == "sell"]
    linked = [order for order in sells if order.coid in own]
    if linked:
        return linked
    if isinstance(venue_obj, KrakenVenue):
        linked = resolve_repair_stops(venue_obj, pair, sells, own)
        if linked:
            return linked
    elif any(not order.coid.strip() or order.coid == "None" for order in sells):
        raise _RepairHold("stop_client_id_unknown")
    if any(order.side not in {"buy", "sell"} for order in stops):
        raise _RepairHold("stop_side_unknown")
    # A restored home may predate both the journal and the Outbox intent.
    # An unfamiliar bot-shaped id is neither proof of protection nor manual.
    if any(re.fullmatch(r"[0-9a-f]{18}(?:_stop)?", order.coid.strip()) for order in sells):
        raise _RepairHold("stop_owner_unknown")
    return []


def _stop_orders_for(venue_obj: Any, orders: list, pair: str) -> list | None:
    """Give stop lookups one arm-local spelling without changing the venue snapshot."""
    from krellbot.venues.kraken import KrakenVenue, resolve_stop_pairs

    if isinstance(venue_obj, KrakenVenue):
        return resolve_stop_pairs(venue_obj, orders, pair)
    return orders


def _stops_on(orders: list, pair: str) -> dict[str, Decimal | None]:
    """The stops ``orders`` (a snapshot's open orders) show resting on ``pair``: id to what each had executed."""
    return {
        str(o.id): getattr(o, "filled_qty", None)
        for o in orders
        if getattr(o, "pair", None) == pair and getattr(o, "stop_price", None) is not None and getattr(o, "id", "")
    }


def _stop_sizes(orders: list, pair: str) -> dict[str, Decimal | None]:
    """The same stops as ``_stops_on``: id to each one's requested size (``OpenOrder.qty``)."""
    return {
        str(o.id): getattr(o, "qty", None)
        for o in orders
        if getattr(o, "pair", None) == pair and getattr(o, "stop_price", None) is not None and getattr(o, "id", "")
    }


def _sellable_after(after: Any, *, base: str, owned: Decimal, external: Decimal) -> tuple[Decimal, Any] | str:
    """What may be sold once the stops are gone: ``owned``, less base the venue lost meanwhile."""
    sellable = min(owned, max(_snapshot_balances(after).get(base, Decimal(0)) - external, Decimal(0)))
    return sellable, after


@dataclass(frozen=True)
class _UnlistedStop:
    """Execution of one of the arm's stops that only its order record shows; see ``_stop_sold_since_cancel``.

    ``coid`` is the order coid the stop's fills name, ``order_ids`` its
    orders, ``qty`` what their records executed beyond everything the journal
    can attribute to that coid and every fill listed for it, and
    ``explained`` what ``stop_fill_explained`` gives for that coid once the
    fills counted here are debited by id. A fill of it debited later takes
    ``stop_fill_explained`` beyond ``explained``.
    """

    coid: str
    order_ids: tuple[str, ...]
    qty: Decimal
    explained: Decimal


@dataclass(frozen=True)
class _StopSale:
    """What the arm's stops sold since the snapshot before the cancel, and what of it no fill shows."""

    sold: Decimal
    unlisted: tuple[_UnlistedStop, ...] = ()


def _stop_sold_since_cancel(
    home: Path,
    identity: OwnershipIdentity,
    before: list,
    after_fills: list,
    after_unresolved: list[str],
    *,
    executed: dict[str, tuple[str, Decimal]],
    baseline: dict[str, Decimal | None],
    requested: dict[str, Decimal | None],
    debited_rows: list[dict],
    position_debit: Decimal,
    bound: Decimal,
) -> _StopSale | str:
    """What this arm's stops sold between the snapshots before and after the cancel, or why it is not known.

    ``before`` holds the fills of the snapshot taken before the cancel, and
    ``after_fills`` and ``after_unresolved`` those of the one after it, both
    named as the pair (``_fills_named_as``). What ``before`` sold is already
    off what the caller owns, so only what sold since counts, even when
    other base arrived meanwhile and the balance did not drop, or when the
    venue held base for the resting stop and the cancel released it: it is
    returned, so the caller takes it off what it sells rather than trust
    the balance.

    A missing fill never reads as nothing sold. ``executed`` holds, for each
    of the arm's stops that left the book, the order coid its fills name and
    what it executed in all, from the venue's own record of that order
    (``cancel_stops``); ``baseline`` and ``requested`` hold what each stop
    the snapshot before showed on the pair had executed then
    (``OpenOrder.filled_qty``) and its requested size (``OpenOrder.qty``).
    What a stop executed after that is sold since, whatever the fills list
    (one that could not be read, or has not caught up, lists less).

    What a stop had executed by then is off what the caller owns only as far
    as the journal debited it for that stop. Two debits are matched to it:
    - the stop fills this tick debits that name its coid (``debited_rows``,
      from ``_stop_fill_rows``);
    - a share of what the journal debited before, for the position held now
      (``OwnershipProjection.position_stop_qty``, ``position_debit``). That
      share is at most the stop's requested size less what the journal
      attributes now (``bound``). The run places a stop for no more than the
      journal attributed then, and only a stop's own debits lower the bound
      while it rests (an exit cancels it first; an entry needs nothing
      owned). So the share is never more than what the journal debited for
      that stop, and another stop's debit never covers it. The position's
      debit is shared once across the stops.
    Execution by then beyond those is a fill no list has shown yet: it is
    sold since too. For each coid the larger of what the records say it sold
    since and the stop fills first seen after the cancel counts. A stop with
    no baseline counts from nothing, and one with no requested size takes no
    share, so the caller can only sell less. A record that shows less
    executed than the baseline leaves what the stop sold not known: the
    reason is returned, and the caller sells nothing.

    What a stop's records executed beyond the debits matched to it and every
    fill listed for it is returned as ``unlisted``. The journal debits a
    stop's execution only by listed fill id, so it still counts those units
    as owned: the caller holds them (``_commit_unlisted_stop_hold``) until
    fills naming the stop are debited for all of it, or an operator resolves
    it.

    A sell after the cancel the venue could not place on a pair, or a new
    sell on the pair it could not link to an order
    (``_unrecorded_unlinked_sell``), may be that stop too, and nothing tells
    how much it sold: the reason is returned instead, and the caller sells
    nothing.
    """
    if after_unresolved:
        return "the venue could not say which pair a sell was on"
    by_then: dict[str, Decimal] = {}
    by_total: dict[str, Decimal] = {}
    by_size: dict[str, Decimal] = {}
    orders: dict[str, list[str]] = {}
    for order_id, (coid, total) in executed.items():
        # A stop the snapshot before did not show, or showed without saying
        # what it had executed, counts from nothing: all it executed is taken
        # as sold since, so the caller can only sell less.
        then = baseline.get(order_id) or Decimal(0)
        if total < then:
            return "the venue's record of the strategy's stop shows less executed than the snapshot before"
        by_then[coid] = by_then.get(coid, Decimal(0)) + then
        by_total[coid] = by_total.get(coid, Decimal(0)) + total
        size = requested.get(order_id)
        if size is not None:
            by_size[coid] = max(by_size.get(coid, Decimal(0)), size)
        orders.setdefault(coid, []).append(order_id)
    seen = {getattr(f, "id", "") for f in before}
    new_fills = [f for f in after_fills if getattr(f, "id", "") not in seen]
    if _unrecorded_unlinked_sell(home, identity, new_fills):
        return "a sell on the pair since the stop was cancelled is not linked to an order"
    by_tick: dict[str, Decimal] = {}
    for row in debited_rows:
        by_tick[row["coid"]] = by_tick.get(row["coid"], Decimal(0)) + Decimal(row["qty"])
    by_fills: dict[str, Decimal] = {}
    for row in _stop_fill_rows(home, identity, new_fills):
        by_fills[row["coid"]] = by_fills.get(row["coid"], Decimal(0)) + Decimal(row["qty"])
    pool = max(position_debit, Decimal(0))
    sold = Decimal(0)
    unlisted: list[_UnlistedStop] = []
    explained: dict[str, Decimal] | None = None
    for coid in sorted({*by_total, *by_fills}):
        total, then = by_total.get(coid, Decimal(0)), by_then.get(coid, Decimal(0))
        tick, listed = by_tick.get(coid, Decimal(0)), by_fills.get(coid, Decimal(0))
        share = max(by_size[coid] - bound, Decimal(0)) if coid in by_size else Decimal(0)
        earlier = min(max(then - tick, Decimal(0)), share, pool)
        pool -= earlier
        sold += max(total - min(then, tick) - earlier, listed)
        missing = total - tick - earlier - listed
        if coid in by_total and missing > 0:
            if explained is None:
                explained = stop_fill_explained(home, identity)
            unlisted.append(
                _UnlistedStop(
                    coid=coid,
                    order_ids=tuple(sorted(orders[coid])),
                    qty=missing,
                    explained=explained.get(coid, Decimal(0)) + tick + listed,
                )
            )
    return _StopSale(sold=sold, unlisted=tuple(unlisted))


def _own_order_coids(
    home: Path,
    armed: kb_config.ArmedPack,
    venue: str,
    identity: OwnershipIdentity,
    candles: list,
    view: kb_obligations.ObligationsView,
) -> set[str]:
    """Every order coid this arm may have at the venue: its stops rest only under these.

    The coids its journal records (``stop_fill_history``: its entries and
    repaired stops), those of its unresolved intents (a send whose reply was
    lost), and the entry and stop coids it derives for the bars in
    ``candles`` (a send whose journal write was lost). Each coid hashes the
    pack, version, venue and pair, so another arm's orders and the person's
    never match.
    """
    coids, _accounted = stop_fill_history(home, identity)
    coids.update(
        o.coid
        for o in view.unresolved
        if o.coid
        and o.venue == identity.venue
        and o.mode == identity.mode
        and o.pair == identity.pair
        and o.pack_id == identity.pack_id
    )
    coids.update(
        coid_for(
            pack_id=armed.pack_id,
            pack_version=armed.pack_version,
            venue=venue,
            pair=armed.pair,
            bar_ts=int(candle.ts_ms),
            intent=intent,
        )
        for candle in candles
        for intent in ("entry", "stop")
    )
    return coids


def _held_by_own_stops(
    venue_obj: Any,
    snap: Any,
    home: Path,
    armed: kb_config.ArmedPack,
    venue: str,
    identity: OwnershipIdentity,
    candles: list,
    view: kb_obligations.ObligationsView,
) -> Decimal:
    """Base the arm's own resting stops hold out of the snapshot's free balance, added to what the arm can own.

    Coinbase leaves base that a resting sell holds out of
    ``available_balance``, which its snapshot gives as free. Its
    ``held_by_own_stops`` says how much of that hold the arm's own stops
    (``_own_order_coids``) have left to sell, once the other sells the
    snapshot lists on the base have taken what they have left, if that fits
    in the hold. The rest of the hold, such as a transfer or an order the
    snapshot does not list, can still count, up to what those stops have left
    to sell, or all of it while ``snap`` could not read an order that may be
    one of the arm's stops. Only ``snap`` decides that, never a snapshot read
    since, such as the one an earlier arm's exit read after its cancel. The
    journal still bounds what is owned. A venue without that method (paper,
    and Kraken, whose balance counts held base) adds nothing.
    """
    held_by = getattr(venue_obj, "held_by_own_stops", None)
    if not callable(held_by):
        return Decimal(0)
    base, _quote = _base_quote(armed.pair)
    return held_by(snap, armed.pair, base=base, own=_own_order_coids(home, armed, venue, identity, candles, view))


def _set_closed_marker(home: Path, armed: kb_config.ArmedPack, at: int) -> str | None:
    """Save ``closed_by_operator_at`` on the arm; the close's refusal code when it was not saved.

    The caller holds the config lock and the venue's tick lock: a stop waits
    for the config lock, and an arm finds this record, so the run checked
    here is the run whose stop the caller then cancels. A paper arm must
    still be the run the close read (``_paper_run_changed``), else
    ``paper_run_changed``. ``config_busy`` when a live arm's pack or mode
    changed, or config cannot be written.
    """
    config = kb_config.load_config(home)
    target = kb_config.find_armed(config, armed.venue, armed.pair)
    if _paper_run_changed(armed, target):
        return PAPER_RUN_CHANGED
    if target is None or (target.pack_id, target.mode) != (armed.pack_id, armed.mode):
        return "config_busy"
    target.closed_by_operator_at = at
    try:
        kb_config.save_config(home, config)
    except OSError:
        return "config_busy"
    return None


def _clear_closed_marker(home: Path, armed: kb_config.ArmedPack, at: int) -> None:
    """Put the marker back as it was before a refused close set it (still under both locks)."""
    config = kb_config.load_config(home)
    target = kb_config.find_armed(config, armed.venue, armed.pair)
    if target is None or target.closed_by_operator_at != at:
        return
    target.closed_by_operator_at = armed.closed_by_operator_at
    try:
        kb_config.save_config(home, config)
    except OSError:
        print("close refused: entries stay held, the config could not be restored", flush=True)


def _unrecorded_unlinked_sell(home: Path, identity: OwnershipIdentity, fills: list) -> bool:
    """True when a sell on the pair that the tick would hold for an operator has no exit hold yet.

    That is a sell the venue could not link, or one naming a stop the
    operator resolved without fill ids (``_hold_asserted_stop_fills``).

    The tick would commit a hold for it (``_hold_unlinked_sells``); a close
    only reads, so it refuses instead. A committed hold is an obligation and
    refuses the close earlier while it is unresolved.
    """
    unknown = [
        f
        for f in fills
        if getattr(f, "order_unknown", False)
        and getattr(f, "side", "") == "sell"
        and getattr(f, "pair", None) == identity.pair
        and getattr(f, "id", "")
    ]
    unknown += _asserted_stop_fills(home, identity, fills)
    if not unknown:
        return False
    _order_coids, accounted = stop_fill_history(home, identity)
    held = _committed_coids(home)
    return any(f.id not in accounted and _unlinked_sell_coid(identity, f.id) not in held for f in unknown)


def _settling_mode(armed: list[kb_config.ArmedPack]) -> str | None:
    """The mode whose intents a settle over ``armed`` may retire: the one mode they all share.

    A venue's evidence is its own mode's: a paper venue never saw a live order,
    so its authoritative ``absent`` proves nothing about one, and a live venue
    never saw a paper order. Arms of both modes (``cli`` refuses to tick them),
    or no arm at all, share no mode: ``None``, and nothing is settled.
    """
    modes = {a.mode for a in armed}
    if modes == {"live"}:
        return "live"
    if modes == {"paper"}:
        return "paper"
    return None


def _adapter_matches(venue_obj: Any, mode: str, *, scheduled: bool) -> bool:
    """All scheduler paths build one of the three known adapters.

    A standalone caller may inject a duck-typed adapter, but it must
    declare its own mode. The arms cannot establish what kind of evidence
    the adapter supplies.
    """
    from krellbot.venues.coinbase import CoinbaseVenue
    from krellbot.venues.kraken import KrakenVenue
    from krellbot.venues.paper import PaperVenue

    if isinstance(venue_obj, PaperVenue):
        return mode == "paper"
    if isinstance(venue_obj, (KrakenVenue, CoinbaseVenue)):
        return mode == "live"
    if scheduled:
        return False
    declared = getattr(venue_obj, "mode", None)
    return isinstance(declared, str) and declared == mode


def _journal_live_fills(home: Path, venue: str, fills: list, journal, now: float, mode: str | None) -> None:
    """Record executions separately from quantity debits, including after settlement.

    Acknowledgements aren't fills. Join only venue-linked orders to durable
    live intents. The same snapshot may return on a later bar or restart.
    """
    if mode != "live":
        return
    linked = {}
    # Consume existing attribution only. A second AssetPairs lookup here
    # could mask the failure that must hold an exit on this tick.
    for fill in fills:
        coid = getattr(fill, "order_coid", None)
        if isinstance(coid, str) and coid and not getattr(fill, "order_unknown", False):
            linked.setdefault(coid, []).append(fill)
    path = home / "ops.sqlite"
    if not linked or not path.exists():
        return
    try:
        rows = OperationalStore(path).read_ledger()
    except (StoreError, sqlite3.Error, OSError):
        return  # Never prevent a protective exit. A later snapshot can recover.
    seen = set()
    closes = set()
    for record in kb_journal.read_records_lenient(home):
        detail = record.get("detail")
        if record.get("venue") != venue or not isinstance(detail, dict) or detail.get("mode") != "live":
            continue
        if record.get("kind") == "tick" and isinstance(detail.get("close_coid"), str):
            closes.add(detail["close_coid"])
        if record.get("kind") == "live_fill":
            key = tuple(detail.get(k) for k in ("pair", "order_coid", "side", "fill_id"))
            if all(isinstance(v, str) for v in key):
                seen.add(key)
    for _, kind, payload in rows:
        if kind != "outbox":
            continue
        try:
            row = json.loads(payload)
            if not isinstance(row, dict) or row.get("mode") != "live" or row.get("venue") != venue:
                continue
            coid = row["coid"]
            if coid not in linked:
                continue
            body = json.loads(row["body"])
            pack, pair, intent = body["pack_id"], body["pair"], body["kind"]
            bar = int(body["bar_ts"])
        except (KeyError, TypeError, ValueError, OverflowError, RecursionError):
            continue
        if not all(isinstance(v, str) and v for v in (pack, pair)) or intent not in ("entry", "exit", "stop"):
            continue
        for fill in linked[coid]:
            if fill.pair != pair or not isinstance(fill.id, str) or not fill.id.strip():
                continue
            if fill.side == "sell":
                is_close = body.get("operator_close") is True or coid in closes
                action = "stop" if intent != "exit" else "close" if is_close else "exit"
            elif fill.side == "buy" and intent == "entry":
                action = "entry"
            else:
                continue
            key = (pair, coid, fill.side, fill.id)
            if key in seen:
                continue
            fee = getattr(fill, "fee", None)
            detail = {
                "mode": "live",
                "pair": pair,
                "intent": action,
                "order_coid": coid,
                "fill_id": fill.id,
                "side": fill.side,
                "ts_ms": fill.ts_ms,
                "price": str(fill.price),
                "qty": str(fill.qty),
                "fee": str(fee) if fee is not None else None,
                "fee_asset": getattr(fill, "fee_asset", None),
            }
            try:
                journal(
                    {"ts": int(now), "kind": "live_fill", "venue": venue, "pack": pack, "bar_ts": bar, "detail": detail}
                )
            except OSError:
                print("live fill journal unavailable", flush=True)
                return
            seen.add(key)


def _resolve_obligations(
    home: Path,
    *,
    venue: str,
    venue_obj: Any,
    snap: Any,
    journal,
    now: float,
    mode: str | None,
    paper_intents_only: bool = False,
) -> dict[str, OrderOutcome]:
    """Record evidence for each unresolved intent of ``mode`` on ``venue`` and retire what it settles.

    Only intents whose Outbox record stores ``mode`` are considered, since
    ``venue_obj``'s evidence can be only one mode's. Both callers check the
    adapter before taking a snapshot (``_adapter_matches``).
    Every other intent is left as it is, with no lookup and no
    write: another mode's, one whose record has no readable mode (it may be
    either mode's), and every intent when ``mode`` is ``None``. Another mode's
    intent waits for its own mode's tick; one with no readable mode waits for
    the operator.

    ``paper_intents_only`` (a build that cannot manage the home's live state) leaves
    every intent that is not a paper intent as it is: no lookup, no write.

    Order of durable writes per intent: observation row, then journal
    accounting (idempotent by ``resolved_coid``), then the resolution row.
    An interruption anywhere leaves a state the next call converges from
    without double counting. Nothing is resubmitted.

    A repaired stop (kind ``stop``) is looked up through the venue's
    ``stop_outcome`` when it has one (the reference ``place_stop`` sent it
    under), else ``order_outcome``. An authoritative ``open`` is that stop's
    success: it rests, so the obligation is retired. For entries and exits
    ``open`` is no outcome.

    A repaired stop is debited only by the snapshot's fills that name it, by
    id, once each (``_account_stop``); what its order record says executed is
    never debited. It is retired only once the journal explains all of that
    (``stop_fill_explained``), and an ``absent`` record is no outcome while a
    fill names the stop. Until then it stays an obligation, and the tick holds
    the arm (``_unexplained_stops``). Returns each repaired stop's outcome
    looked up in this pass, by coid.
    """
    if not paper_intents_only:
        _journal_live_fills(home, venue, getattr(snap, "recent_fills", None) or [], journal, now, mode)
    seen: dict[str, OrderOutcome] = {}
    view = kb_obligations.read_obligations(home)
    if not view.available:
        return seen
    lookup = getattr(venue_obj, "order_outcome", None)
    stop_lookup = getattr(venue_obj, "stop_outcome", None) or lookup
    store = OperationalStore(home / "ops.sqlite")
    for intent in view.unresolved:
        if intent.venue != venue or intent.pair is None:
            continue
        if mode is None or intent.mode != mode:
            continue
        if paper_intents_only and intent.mode != "paper":
            continue
        if intent.kind == UNLINKED_SELL_KIND:
            # No venue order carries an exit hold's coid, so no lookup is made:
            # only an operator resolve settles it. It stays audited, once.
            if not intent.marked:
                audit_needs_reconcile(store, coid=intent.coid)
            continue
        if intent.kind == UNLISTED_STOP_KIND:
            # The stop's record is final and no lookup adds to it: the hold
            # settles once the journal has debited fills naming the stop, by
            # id, for all it holds (``_unlisted_stop_listed``). Otherwise it
            # stays audited, once, for the operator. Only a settle of the
            # hold's own mode gets here (the mode filter above): another
            # mode's hold is left for a tick of its own mode or the operator,
            # even when the journal already explains it.
            listed = _unlisted_stop_listed(home, intent)
            if listed is not None and listed[2] >= listed[1]:
                kb_obligations.record_resolution(
                    store, coid=intent.coid, outcome="filled", filled_qty=listed[1], evidence="stop_fill_listed"
                )
            elif not intent.marked:
                audit_needs_reconcile(store, coid=intent.coid)
            continue
        outcome: OrderOutcome | None = None
        find = stop_lookup if intent.kind == "stop" else lookup
        if find is not None:
            try:
                outcome = find(intent.coid, pair=intent.pair)
            except (InstrumentMetadataError, RuntimeError, ValueError, OSError):
                outcome = None
        if not isinstance(outcome, OrderOutcome) or outcome.status == "unknown":
            # The outcome cannot be established: keep the intent unresolved and
            # make sure it is audited for reconcile (critical alert), once.
            if not intent.marked:
                audit_needs_reconcile(store, coid=intent.coid)
            continue
        kb_obligations.record_observation(
            store,
            coid=intent.coid,
            status=outcome.status,
            filled_qty=outcome.filled_qty,
            previous=intent.last_observation,
        )
        stop_resting = outcome.status == "open" and intent.kind == "stop" and outcome.authoritative
        needs_accounting = outcome.status in ("filled", "partial") or stop_resting
        fills = _intent_fills(venue_obj, snap, intent) if intent.kind == "stop" else []
        if fills:
            _journal_live_fills(home, venue, fills, journal, now, mode)
        if needs_accounting and not _account_intent(
            home, intent, outcome, venue=venue, journal=journal, now=now, fills=fills
        ):
            # No durable owner context (never assign it to whoever is armed
            # now), or an unreadable journal line may hold its earlier record.
            continue
        if intent.kind == "stop":
            seen[intent.coid] = outcome
            if not _stop_outcome_explained(home, intent, outcome, venue=venue, fills=fills):
                # What the stop executed is not explained by its fills yet: it
                # stays an obligation, audited for reconcile once, since a fill
                # that left the venue's recent history unseen needs the operator.
                if not intent.marked:
                    audit_needs_reconcile(store, coid=intent.coid)
                continue
        if outcome.status == "absent" and outcome.authoritative:
            kb_obligations.record_resolution(
                store, coid=intent.coid, outcome="absent", filled_qty=Decimal(0), evidence="venue_record_complete"
            )
        elif stop_resting:
            # Accounted above with the stop coid as entry_coid, so the stop's
            # later fill is attributed to this identity once (M28.24).
            kb_obligations.record_resolution(
                store, coid=intent.coid, outcome="open", filled_qty=Decimal(0), evidence="protective_stop_resting"
            )
        elif outcome.status == "filled" and outcome.authoritative:
            if intent.kind == "entry" and not _protected_or_flat(
                home, intent, venue=venue, venue_obj=venue_obj, snap=snap
            ):
                continue  # executed but unprotected: the arm's ensure-stop path must act first
            kb_obligations.record_resolution(
                store, coid=intent.coid, outcome="filled", filled_qty=outcome.filled_qty, evidence="venue_fill"
            )
    return seen


def _account_intent(
    home: Path, intent, outcome: OrderOutcome, *, venue: str, journal, now: float, fills: list = ()
) -> bool:
    """Journal the executed quantity of ``intent`` once; False without owner context.

    A repaired stop is debited by its linked fills in ``fills`` only
    (``_account_stop``), never by ``outcome.filled_qty``.

    Also False, journaling nothing, while an unreadable journal line may hold
    an earlier record of the intent (``_record_may_be_unreadable``): what that
    record journaled would be journaled again. The intent stays unresolved and
    is accounted once the line can be read again, or is gone.
    """
    field = _QTY_FIELD_FOR_INTENT.get(intent.kind or "")
    if field is None or intent.pack_id is None or intent.mode is None:
        return False
    if intent.kind == "stop":
        return _account_stop(home, intent, venue=venue, journal=journal, now=now, fills=fills)
    already, already_ids = _accounted_for(home, intent.coid, field)
    has_record = already > 0 or bool(already_ids) or _has_resolved_record(home, intent.coid)
    delta = outcome.filled_qty - already
    if delta <= 0 and has_record:
        return True
    if _record_may_be_unreadable(home, intent, venue=venue):
        return False
    detail: dict = {
        "pair": intent.pair,
        "mode": intent.mode,
        "reason": RECONCILED_REASON,
        "resolved_coid": intent.coid,
        "entry_qty": "0",
        "exit_qty": "0",
        "stop_qty": "0",
    }
    if delta > 0:
        detail[field] = str(delta)
    if intent.kind == "entry":
        # An entry coid owns its protective stop's later fill.
        detail["entry_coid"] = intent.coid
    journal(
        {
            "ts": int(now),
            "kind": "tick",
            "venue": venue,
            "pack": intent.pack_id,
            "bar_ts": int(intent.bar_ts or 0),
            "detail": detail,
        }
    )
    return True


def _account_stop(home: Path, intent, *, venue: str, journal, now: float, fills: list) -> bool:
    """Journal a repaired stop's linked fills by id, once each, and name the stop as an order of its identity.

    The fills debited are those of ``fills`` that name the stop's coid and
    that its identity has not accounted (``_stop_fill_rows``). What the
    stop's order record says executed is never debited: it only tells the
    caller whether the fills explain it (``_stop_outcome_explained``). The
    record names the stop as ``entry_coid``, so a fill of it listed later is
    debited by the tick, by id, once. A record is written when it debits a
    fill, or when the stop has none yet.

    Returns False, journaling nothing, while an unreadable journal line may
    hold an earlier record of the stop (``_record_may_be_unreadable``): the
    fills it debited would be debited again.
    """
    identity = OwnershipIdentity(pack_id=intent.pack_id, venue=venue, pair=intent.pair, mode=intent.mode)
    rows = _stop_fill_rows(home, identity, fills, order_coids={intent.coid})
    if not rows and _has_resolved_record(home, intent.coid):
        return True
    if _record_may_be_unreadable(home, intent, venue=venue):
        return False
    _journal_stop_record(
        intent,
        venue=venue,
        journal=journal,
        now=now,
        qty=sum((Decimal(row["qty"]) for row in rows), Decimal(0)),
        fill_ids=[row["id"] for row in rows],
    )
    return True


def _record_may_be_unreadable(home: Path, intent, *, venue: str, stop_coid: str | None = None) -> bool:
    """True when an unreadable journal line may hold a record of ``intent`` that accounting it would repeat.

    It may unless a readable record shows that the last unreadable line came
    before the intent was placed (``JournalGaps.began_after``). That holds
    whether or not the venue was looked up for it: a scheduled fill's
    receipt and an operator's resolve journal an intent's quantity without a
    lookup. A stop hold's accounting also reads what its stop's own records
    explain (``stop_coid``), so that line must come before the stop too.
    """
    identity = OwnershipIdentity(pack_id=intent.pack_id, venue=venue, pair=intent.pair, mode=intent.mode)
    gaps = journal_gaps(home, identity)
    return not gaps.began_after(intent.coid, intent.bar_ts) or (
        stop_coid is not None and not gaps.began_after(stop_coid)
    )


def _journal_stop_record(intent, *, venue: str, journal, now: float, qty: Decimal, fill_ids: list[str]) -> None:
    """Journal ``qty`` off a repaired stop's identity under its coid (``resolved_coid``).

    ``fill_ids`` are the fills that make up ``qty``; an operator's assertion
    has none to name. Either way the record's ``stop_qty`` is what it explains
    of the stop's execution (``stop_fill_explained``).
    """
    detail: dict = {
        "pair": intent.pair,
        "mode": intent.mode,
        "reason": RECONCILED_REASON,
        "resolved_coid": intent.coid,
        "entry_qty": "0",
        "exit_qty": "0",
        "stop_qty": str(qty),
        # A repaired stop's coid owns its later fills.
        "entry_coid": intent.coid,
    }
    if fill_ids:
        detail["stop_fill_ids"] = fill_ids
    journal(
        {
            "ts": int(now),
            "kind": "tick",
            "venue": venue,
            "pack": intent.pack_id,
            "bar_ts": int(intent.bar_ts or 0),
            "detail": detail,
        }
    )


def _journal_unlisted_stop_record(intent, stop_coid: str, *, journal, now: float, qty: Decimal) -> None:
    """Journal ``qty`` an operator asserted of a stop hold, under the hold (``resolved_coid``) and the stop.

    No fill id backs it, so the record names the stop as ``stop_order_coid``
    and ``asserted_stop_coids`` holds a fill of that stop listed later for
    the operator instead of debiting it again.
    """
    journal(
        {
            "ts": int(now),
            "kind": "tick",
            "venue": intent.venue,
            "pack": intent.pack_id,
            "bar_ts": int(intent.bar_ts or 0),
            "detail": {
                "pair": intent.pair,
                "mode": intent.mode,
                "reason": RECONCILED_REASON,
                "resolved_coid": intent.coid,
                "entry_qty": "0",
                "exit_qty": "0",
                "stop_qty": str(qty),
                "stop_order_coid": stop_coid,
            },
        }
    )


def _stop_outcome_explained(home: Path, intent, outcome: OrderOutcome, *, venue: str, fills: list) -> bool:
    """True when a repaired stop's looked-up outcome may retire it.

    An ``absent`` record conflicts with a fill that names the stop. An
    outcome that executed, or a stop that rests, is explained only when the
    journal's fills for the stop add up to exactly what the order record
    says executed (``stop_fill_explained``): more is a fill listed before its
    order record caught up, less is an execution whose fill is not listed.
    """
    if outcome.status == "absent":
        return not _fills_naming(intent, fills)
    if outcome.status not in ("filled", "partial", "open"):
        return True
    identity = OwnershipIdentity(pack_id=intent.pack_id, venue=venue, pair=intent.pair, mode=intent.mode)
    return stop_fill_explained(home, identity).get(intent.coid, Decimal(0)) == outcome.filled_qty


def _intent_fills(venue_obj: Any, snap: Any, intent) -> list:
    """The snapshot's recent fills, named as the intent's pair where the venue confirms it (``_fills_named_as``)."""
    fills = list(getattr(snap, "recent_fills", None) or [])
    named, _unresolved = _fills_named_as(venue_obj, fills, intent.pair)
    return named


def _fills_naming(intent, fills: list) -> list[str]:
    """Ids of the sells on the intent's pair whose venue order is the intent's coid."""
    return [
        fill_id
        for fill in fills
        if (fill_id := getattr(fill, "id", ""))
        and getattr(fill, "order_coid", None) == intent.coid
        and getattr(fill, "side", "") == "sell"
        and getattr(fill, "pair", None) == intent.pair
    ]


def _unsettled_stops(
    view: kb_obligations.ObligationsView, identity: OwnershipIdentity
) -> list[kb_obligations.Obligation]:
    """``identity``'s repaired stops whose outcome is not settled yet."""
    return [
        o
        for o in view.unresolved
        if o.kind == "stop"
        and o.venue == identity.venue
        and o.mode == identity.mode
        and o.pair == identity.pair
        and o.pack_id == identity.pack_id
    ]


def _unexplained_stops(
    home: Path,
    stops: list[kb_obligations.Obligation],
    identity: OwnershipIdentity,
    fills: list,
    rows: list[dict],
    seen: dict[str, OrderOutcome],
) -> list[str]:
    """Coids of ``stops`` (``_unsettled_stops``) whose execution is not explained by fills.

    For each of the identity's unsettled repaired stops:

    * a fill naming it that this tick does not debit (no record names the
      stop as an order of the identity yet) is execution nothing journals;
    * otherwise what the stop's order record says executed (this tick's
      lookup, else the last observation) must equal what the journal's fills
      explain (``stop_fill_explained``) plus what this tick debits by fill id
      (``rows``). More executed is a fill not listed yet (or never to be, once
      it leaves the venue's recent history), less is a fill listed before the
      order record caught up. Either way the evidence does not agree.

    A stop whose order record has said nothing yet is not held here: its
    obligation already holds entries, and no fill of it has shown.
    """
    if not stops:
        return []
    explained = stop_fill_explained(home, identity)
    _order_coids, accounted = stop_fill_history(home, identity)
    debiting: dict[str, Decimal] = {}
    for row in rows:
        debiting[row["coid"]] = debiting.get(row["coid"], Decimal(0)) + Decimal(row["qty"])
    debited_ids = {row["id"] for row in rows}
    unexplained: list[str] = []
    for stop in stops:
        if any(i not in accounted and i not in debited_ids for i in _fills_naming(stop, fills)):
            unexplained.append(stop.coid)
            continue
        outcome = seen.get(stop.coid)
        if outcome is not None and outcome.status in ("filled", "partial", "open", "absent"):
            executed: Decimal | None = outcome.filled_qty
        elif stop.observed_status in ("filled", "partial", "open") and stop.observed_qty is not None:
            executed = stop.observed_qty
        else:
            executed = None
        if executed is not None and executed != explained.get(stop.coid, Decimal(0)) + debiting.get(
            stop.coid, Decimal(0)
        ):
            unexplained.append(stop.coid)
    return unexplained


def _accounted_for(home: Path, coid: str, field: str) -> tuple[Decimal, set[str]]:
    """``field`` quantity and stop fill ids already journaled under ``resolved_coid``."""
    already = Decimal(0)
    already_ids: set[str] = set()
    for rec in kb_journal.read_records_lenient(home):
        detail = rec.get("detail") if isinstance(rec, dict) else None
        if rec.get("kind") != "tick" or not isinstance(detail, dict) or detail.get("resolved_coid") != coid:
            continue
        try:
            already += Decimal(str(detail.get(field) or "0"))
        except (ArithmeticError, ValueError):
            pass
        ids = detail.get("stop_fill_ids")
        if isinstance(ids, list):
            already_ids.update(i for i in ids if isinstance(i, str))
    return already, already_ids


def _has_resolved_record(home: Path, coid: str) -> bool:
    return any(
        rec.get("kind") == "tick" and isinstance(rec.get("detail"), dict) and rec["detail"].get("resolved_coid") == coid
        for rec in kb_journal.read_records_lenient(home)
    )


def _protected_or_flat(home: Path, intent, *, venue: str, venue_obj: Any, snap: Any) -> bool:
    """True when a stop rests on the pair or the intent's identity owns nothing."""
    orders = _stop_orders_for(venue_obj, _snapshot_orders(snap), intent.pair)
    if orders is None:
        return False
    if any(getattr(o, "pair", None) == intent.pair and getattr(o, "stop_price", None) is not None for o in orders):
        return True
    identity = OwnershipIdentity(pack_id=intent.pack_id, venue=venue, pair=intent.pair, mode=intent.mode)
    return project_ownership(home, identity).attributable_qty == 0


def _fill_evidence(filled: Any) -> bool:
    """True when a venue acknowledgement reports a positive, finite Decimal fill."""
    return isinstance(filled, Decimal) and filled.is_finite() and filled > 0


def _recoverable_paper_buy(snap: Truth, pair: str, coid: str) -> Fill | None:
    """An Outbox receipt proves a send, not continued ownership of the lot."""
    buy = None
    # Paper fills are appended in execution order, even if the clock repeats.
    # A later sale breaks attribution. Other holdings cannot restore it.
    for fill in snap.recent_fills:
        # A linked stop still identifies the buy if its market field is damaged.
        if fill.order_coid == coid:
            return None
        if fill.coid == coid:
            if buy is not None or fill.pair != pair or fill.side != "buy" or not _fill_evidence(fill.qty):
                return None
            buy = fill
        elif buy is not None and fill.pair == pair and fill.side != "buy":
            return None
    if buy is None:
        return None
    lot = getattr(buy, "managed_qty", buy.qty)
    if not _fill_evidence(lot) or lot > buy.qty:
        # Preserve the registry v2 reconciliation hold for an unreadable lot.
        return buy
    base, _ = _base_quote(pair)
    available = _snapshot_balances(snap).get(base)
    return buy if _fill_evidence(available) and available >= lot else None


def _executed_exit_qty(mode: str, ref: Any, *, requested: Decimal) -> Decimal | None:
    """What an exit's acknowledgement proves executed; None when it proves nothing.

    Only the paper venue's acknowledgement is its complete record of what
    executed. A live one is not: Kraken reports no executed volume and
    Coinbase echoes the requested size, so a live exit is settled from
    ``order_outcome`` instead.
    """
    if mode != "paper":
        return None
    filled = getattr(ref, "filled_qty", None)
    if not isinstance(filled, Decimal) or not filled.is_finite() or not Decimal(0) <= filled <= requested:
        return None
    return filled


def _unsettled_exits(view: kb_obligations.ObligationsView, identity: OwnershipIdentity) -> list[str]:
    """Coids of ``identity``'s exits whose outcome is not settled yet."""
    return [
        o.coid
        for o in view.unresolved
        if o.kind == "exit"
        and o.venue == identity.venue
        and o.mode == identity.mode
        and o.pair == identity.pair
        and o.pack_id == identity.pack_id
    ]


def _venue_refused(exc: VenueRejectedError, coid: str, refusals: list[tuple[str, str]]) -> str:
    """Note that the venue's documented response refused ``coid``; return the code to journal.

    The intent is resolved as not executed after the tick record carrying the
    code is journaled. Only the classified code is kept, never venue text.
    """
    refusals.append((coid, exc.code))
    print(f"venue refused: {exc.code}", flush=True)
    return exc.code


def _intent_identity(armed: kb_config.ArmedPack, bar_ts: int) -> dict:
    """Durable owner context stored with an Outbox intent before it is sent."""
    return {"pack_id": armed.pack_id, "pack_version": armed.pack_version, "bar_ts": int(bar_ts)}


def _record_live_state(home: Path, venue: str, *, owned: Decimal, resting: Any) -> None:
    """Raise the home's live-state marker for what a live tick sees on one arm.

    The arm's own marker was recorded when it was armed; this adds the open
    position and the resting stop, and adopts an arm saved before the marker
    existed. The tick goes on when the file cannot be written: the position
    is already held, and a new entry refuses at its commit instead.
    """
    reasons = {live_marker.REASON_ARM}
    if owned > 0:
        reasons.add(live_marker.REASON_POSITION)
    if resting is not None:
        reasons.add(live_marker.REASON_STOP)
    try:
        live_marker.raise_marker(home, venue, reasons)
    except StoreError as exc:
        print(f"live-state marker not updated: {exc.code}", flush=True)


def _live_position_on(home: Path, venue: str) -> bool:
    """True when the journal shows (or cannot rule out) a live position on ``venue``."""
    owners = {
        (a.pack_id, a.pair)
        for a in kb_config.load_config(home).armed
        if a.venue == venue and a.mode == "live" and a.pack_id and a.pair
    }
    for rec in kb_journal.read_records_lenient(home):
        detail = rec.get("detail") if isinstance(rec, dict) else None
        if rec.get("kind") != "tick" or rec.get("venue") != venue or not isinstance(detail, dict):
            continue
        if detail.get("mode") not in (None, "live") or "decision_trace_bars" in detail:
            continue
        pack, pair = rec.get("pack"), detail.get("pair")
        if isinstance(pack, str) and pack and isinstance(pair, str) and pair:
            owners.add((pack, pair))
    for pack, pair in sorted(owners):
        projection = project_ownership(home, OwnershipIdentity(pack_id=pack, venue=venue, pair=pair, mode="live"))
        if projection.ambiguous or projection.attributable_qty > 0:
            return True
    return False


# How long a live disarm waits for a tick on its venue before it keeps the marker as recorded.
SETTLE_TICK_WAIT_S = 5.0


def _same_run(a: kb_config.ArmedPack, b: kb_config.ArmedPack) -> bool:
    """Whether two records are one run: the same venue, pair, mode, pack, arm time and arm id."""
    return (a.venue, a.pair, a.mode, a.pack_id, a.armed_at_ts, a.arm_id) == (
        b.venue,
        b.pair,
        b.mode,
        b.pack_id,
        b.armed_at_ts,
        b.arm_id,
    )


def _paper_run_changed(read: kb_config.ArmedPack, now: kb_config.ArmedPack | None) -> bool:
    """Whether a paper close's run (``read``) is gone from its market (``now``): stopped, or armed again.

    The same run from the same armed bytes (``pack_sha256``) is unchanged
    whatever its holds, marker or stop say. A live close is never bound here.
    """
    if read.mode != "paper":
        return False
    return now is None or not _same_run(read, now) or now.pack_sha256 != read.pack_sha256


def _may_have_live_arm(home: Path, venue: str) -> bool:
    """Release a venue only if the remaining records rule out a live arm."""
    try:
        config = kb_config.load_config(home)
    except (OSError, ArithmeticError, ValueError, RecursionError):
        return True
    if config.loaded is None or not isinstance(config.loaded.raw.get("armed", []), list):
        return True
    for entry in config.unread:
        name = entry.get("venue") if isinstance(entry, dict) else None
        if not isinstance(name, str) or (name not in kb_secrets.VENUES and name not in PUBLIC_MARKETS):
            return True
        if name == venue and entry.get("mode") != "paper":
            return True
    return any(a.venue == venue and a.mode == "live" for a in config.armed)


def _settle_live_state(home: Path, venue: str) -> None:
    """List ``venue``'s live state again from durable records; the marker clears once none remains.

    A live arm, an unresolved intent that may be live (or an unreadable
    store) and a live position the journal shows or cannot rule out each keep
    the venue. A recorded resting stop stays while a position does: without
    a position the strategy holds no protective stop. Only a build that can
    manage the marker changes it.

    It holds the venue's ``TickLock``, so no tick, close or reconcile there
    is between recording an intent and committing it, and then the marker
    lock across what it reads and writes, so no record made meanwhile is
    dropped. When a tick still holds the venue after ``SETTLE_TICK_WAIT_S``
    the marker stays as recorded.
    """
    marker = live_marker.read_marker(home)
    if not isinstance(marker, live_marker.Marker) or venue not in marker.venues:
        return
    tick_lock = TickLock(home, venue)
    deadline = time.monotonic() + SETTLE_TICK_WAIT_S
    while not tick_lock.acquire():
        if time.monotonic() >= deadline:
            print(f"live-state marker kept: a tick on {venue} is still running", flush=True)
            return
        time.sleep(0.05)
    try:
        with live_marker.locked(home):
            marker = live_marker.read_marker(home)
            if not isinstance(marker, live_marker.Marker) or venue not in marker.venues:
                return
            reasons: set[str] = set()
            if _may_have_live_arm(home, venue):
                reasons.add(live_marker.REASON_ARM)
            view = kb_obligations.read_obligations(home)
            if not view.available or any(o.mode != "paper" and o.venue in (None, venue) for o in view.unresolved):
                reasons.add(live_marker.REASON_OUTBOX_INTENT)
            if _live_position_on(home, venue):
                reasons.add(live_marker.REASON_POSITION)
                if live_marker.REASON_STOP in marker.venues[venue]:
                    reasons.add(live_marker.REASON_STOP)
            live_marker.settle(home, venue, reasons)
    except StoreError as exc:
        print(f"live-state marker not updated: {exc.code}", flush=True)
    finally:
        tick_lock.release()


def _ownership_identity(armed: kb_config.ArmedPack, venue: str) -> OwnershipIdentity:
    return OwnershipIdentity(pack_id=armed.pack_id, venue=venue, pair=armed.pair, mode=armed.mode)


def _daily_loss_refusal(
    home: Path,
    armed: kb_config.ArmedPack,
    identity: OwnershipIdentity,
    *,
    ownership,
    states: dict[str, dict] | None,
    updates: dict[str, dict],
    fills: list,
    candles: list,
    stop_fill_ids: list[str],
    stop_fill_qty: Decimal,
    venue: str,
    now: float,
) -> str | None:
    """Measure the arm's equity into ``updates``; return the daily-loss entry refusal, if any.

    Runs for every arm that acts on a bar, with or without a limit, so each
    UTC day's opening value is recorded; only an arm with a limit is held.
    A measurement that fails holds such an arm (``loss_limit_unavailable``)
    and never affects one without a limit. Never sends anything.
    """
    key = kb_daily_loss.arm_key(identity)
    previous = (states or {}).get(key)
    try:
        measured = kb_daily_loss.measure(
            home,
            identity,
            ownership=ownership,
            starting_cash=armed.daily_loss_basis,
            fills=fills,
            candles=candles,
            cached=kb_daily_loss.cached_cash_flows(previous),
            fee_bps=_fee_bps_for_venue(venue),
            hold_coid=lambda fill_id: _unlinked_sell_coid(identity, fill_id),
            stop_fill_ids=stop_fill_ids,
            stop_fill_qty=stop_fill_qty,
        )
    except (StoreError, OSError, ArithmeticError, ValueError, TypeError):
        measured = kb_daily_loss.Measure(None, "equity_unreadable")
    state = kb_daily_loss.observe(previous, measured, now=now)
    updates[key] = state
    # An arm without a verified initial quote balance cannot safely open
    # exposure. This gate is never used for reductions or stop management.
    if armed.mode == "live" and armed.live_loss_basis is not None and armed.daily_loss_basis is None:
        return kb_daily_loss.CODE_LOSS_LIMIT_UNAVAILABLE
    if states is None:
        return kb_daily_loss.CODE_LOSS_LIMIT_UNAVAILABLE if armed.daily_loss_limit_pct is not None else None
    code, _reason = kb_daily_loss.assess(armed.daily_loss_limit_pct, armed.daily_loss_basis, state, now=now)
    return code


def _lowest_sell_stop(orders: list, pair: str) -> Decimal | None:
    """The lowest trigger of the sell stops resting on ``pair``, whoever placed them; None when none rests."""
    triggers = [
        o.stop_price
        for o in orders
        if getattr(o, "pair", None) == pair
        and getattr(o, "side", None) == "sell"
        and getattr(o, "stop_price", None) is not None
    ]
    return min(triggers) if triggers else None


def _raise_arm_stop(venue_obj: Any, home: Path, identity: OwnershipIdentity, pair: str, stop_price: Decimal) -> None:
    """Raise the arm's stop on ``pair`` to ``stop_price``.

    A venue that can tell its stops apart offers ``raise_linked_stop``: it is
    given the orders this identity journaled and those of the entry and stop
    intents it committed (``_committed_order_coids``), and moves only a stop
    linked to one of them, never a stop the person placed by hand. Any other
    venue raises as before.
    """
    raise_linked = getattr(venue_obj, "raise_linked_stop", None)
    if callable(raise_linked):
        order_coids, _accounted = stop_fill_history(home, identity)
        order_coids = order_coids | _committed_order_coids(home, identity)
        raise_linked(pair, stop_price, order_coids=frozenset(order_coids))
    else:
        venue_obj.raise_stop(pair, stop_price)


def _committed_order_coids(home: Path, identity: OwnershipIdentity) -> set[str]:
    """The coids of the entry and stop intents ``identity`` committed to the Outbox.

    ``_raise_arm_stop`` moves only a stop these or the journal name. A
    scheduled plan's tick adopts one as the stop it checks.

    ``_dispatch_place`` commits each entry and repaired stop to
    ``<home>/ops.sqlite`` before it sends it, and the ledger keeps the row,
    so a stop is named here even when the tick's record that names it was
    lost: the process stopped after the send and before ``_record_tick``. A
    row counts only when its record names this identity's venue and mode,
    and its body this identity's pack and pair and the kind ``entry`` or
    ``stop``, as ``_dispatch_place`` writes them: an exit, a hold and an
    intent of another mode, pack, venue or pair never count. A coid
    no order carries (a send that never reached the venue) names no stop
    there. A row that cannot be read is skipped. A ledger that is missing or
    cannot be read gives nothing, and none is created, so the raise names
    only the orders the journal records: fewer stops, never another one.
    """
    path = Path(home) / "ops.sqlite"
    if not path.exists():
        return set()
    try:
        rows = OperationalStore(path).read_ledger()
    except (StoreError, sqlite3.Error, OSError):
        return set()
    coids: set[str] = set()
    for _row_id, kind, payload in rows:
        if kind != "outbox":
            continue
        try:
            record = json.loads(payload)
            body = json.loads(record["body"]) if isinstance(record, dict) else None
        except (ValueError, TypeError, KeyError, RecursionError):
            continue  # not a record and body as the Outbox writes them
        if not isinstance(body, dict):
            continue
        coid = record.get("coid")
        if (
            isinstance(coid, str)
            and coid.strip()
            and record.get("venue") == identity.venue
            and record.get("mode") == identity.mode
            and body.get("pack_id") == identity.pack_id
            and body.get("pair") == identity.pair
            and body.get("kind") in ("entry", "stop")
        ):
            coids.add(coid)
    return coids


def _fills_named_as(venue_obj: Any, fills: list, pair: str) -> tuple[list, list[str]]:
    """``fills`` named as ``pair`` where the venue confirms it, and the sells it could not check.

    A venue may name one pair two ways: Kraken's TradesHistory uses the
    asset-pair key (``XXBTZUSD``) where an arm may hold the requested name
    (``XBTUSD``). A venue that knows its names says so through
    ``same_pair``: ``True`` relabels the fill ``pair``, so stop-fill
    attribution and unlinked-sell holds compare one name; ``False`` leaves
    it on its other pair. ``None`` means the venue could not tell (its pair
    list could not be read): the fill is left as reported, and a sell is
    listed, by fill id, as unresolved. A venue without ``same_pair`` reports
    one name per pair, and its fills pass as they are.
    """
    same_pair = getattr(venue_obj, "same_pair", None)
    if not callable(same_pair):
        return list(fills), []
    named: list = []
    unresolved: list[str] = []
    for fill in fills:
        reported = getattr(fill, "pair", None)
        if isinstance(reported, str) and reported != pair:
            same = same_pair(reported, pair)
            if same is True and dataclasses.is_dataclass(fill) and not isinstance(fill, type):
                fill = dataclasses.replace(fill, pair=pair)
            elif same is None and getattr(fill, "side", "") == "sell":
                unresolved.append(str(getattr(fill, "id", "") or reported))
        named.append(fill)
    return named, unresolved


def _stop_fills_for(home: Path, identity: OwnershipIdentity, fills: list) -> tuple[list[str], Decimal]:
    """The ids and total quantity of ``_stop_fill_rows``."""
    rows = _stop_fill_rows(home, identity, fills)
    return [row["id"] for row in rows], sum((Decimal(row["qty"]) for row in rows), Decimal(0))


def _stop_fill_rows(
    home: Path, identity: OwnershipIdentity, fills: list, *, order_coids: set[str] | None = None
) -> list[dict]:
    """Stop fills of this identity's own orders that the journal has not accounted.

    A fill counts only when the venue reports which order it executed
    (``order_coid``) and that order is one this identity journaled (or one
    of ``order_coids``, when given). Fills without that link are never
    attributed. A fill once held as unlinkable (``_hold_unlinked_sells``) is
    accounted only through the operator's resolve of that hold, so a later
    link never counts it a second time. A fill naming a repaired stop that
    an operator resolved without fill ids (``asserted_stop_coids``) is never
    debited here either: the tick holds it for the operator
    (``_hold_asserted_stop_fills``), because the assertion may already count it.

    Nor, on paper, is a fill of an order that may have been placed before an
    unreadable line (``JournalGaps.began_after``): that line may be the
    record that already debited it. It is debited once the line can be read
    again, or is gone; the paper wallet keeps every fill until then. A live
    venue lists a fill only while it is among its most recent, so one held
    there could be gone by then and never be debited: live debits it as
    before, which can count it twice (owning less) but never not at all. An
    order credited after that line is a position the journal records after
    it, so its fills count as usual. With ``order_coids`` the caller has
    checked its stop first (``_account_stop``).

    Returns one ``{"id", "coid", "qty"}`` row per fill, in the venue's order:
    the record that debits them journals the rows as ``stop_fills`` and their
    ids as ``stop_fill_ids``, so each is debited once and the journal tells
    which order each one executed (``stop_fill_explained``).
    """
    history_coids, accounted = stop_fill_history(home, identity)
    coids = history_coids if order_coids is None else order_coids
    held: set[str] | None = None
    asserted: set[str] | None = None
    gaps: JournalGaps | None = None
    rows: list[dict] = []
    seen: set[str] = set()
    for fill in fills:
        order_coid = getattr(fill, "order_coid", None)
        fill_id = getattr(fill, "id", "")
        if getattr(fill, "side", "") != "sell" or getattr(fill, "pair", None) != identity.pair:
            continue
        if not order_coid or order_coid not in coids or not fill_id or fill_id in accounted or fill_id in seen:
            continue
        if held is None:
            held = _committed_coids(home)
            asserted = asserted_stop_coids(home, identity)
            gaps = journal_gaps(home, identity) if order_coids is None and identity.mode == "paper" else None
        if _unlinked_sell_coid(identity, fill_id) in held or order_coid in (asserted or set()):
            continue
        if gaps is not None and order_coid not in gaps.credited and not gaps.began_after(order_coid):
            continue
        seen.add(fill_id)
        rows.append({"id": fill_id, "coid": order_coid, "qty": str(Decimal(str(fill.qty)))})
    return rows


class _HoldNotSent(Exception):
    """Raised by an exit hold's send: the Outbox commits the hold, and nothing is sent."""


def _never_send(_coid: str, _body: str) -> None:
    raise _HoldNotSent


def _unlinked_sell_coid(identity: OwnershipIdentity, fill_id: str) -> str:
    """The exit hold's coid: one per identity and venue fill id, stable across restarts."""
    raw = f"{identity.pack_id}|{identity.venue}|{identity.pair}|{identity.mode}|{fill_id}|{UNLINKED_SELL_KIND}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:18]


def _committed_coids(home: Path) -> set[str]:
    """Every coid the Outbox holds. Empty when the ledger cannot be read.

    Empty only lets a linked stop fill be credited, which can lower recorded
    ownership but never raise it, so nothing external is ever sold for it.
    """
    path = Path(home) / "ops.sqlite"
    if not path.exists():
        return set()
    try:
        return dispatched_coids(OperationalStore(path))
    except StoreError:
        return set()


def _hold_unlinked_sells(
    home: Path, armed: kb_config.ArmedPack, identity: OwnershipIdentity, fills: list, *, bar_ts: int
) -> bool:
    """Commit an exit hold for each unlinkable sell on the pair; True when one is new.

    A sell counts when the venue reported its order as unknown
    (``Fill.order_unknown``) and it is not already accounted as this
    identity's stop fill. The hold is an Outbox intent of kind
    ``UNLINKED_SELL_KIND``, committed and never sent: its venue and mode scope
    it (so KQ-02's per-venue-and-mode entry hold applies unchanged), and its
    body names the owner and the sell's quantity, which bounds what an
    operator may assert executed. A ``needs_reconcile`` marker lists it in
    Operations and raises the critical alert once. Its coid comes from the
    identity and the fill id, so repeated snapshots and restarts find the same
    hold, and a resolved hold is never committed again. ``StoreError``
    propagates: the caller then acts as held.
    """
    unknown = [
        f
        for f in fills
        if getattr(f, "order_unknown", False)
        and getattr(f, "side", "") == "sell"
        and getattr(f, "pair", None) == identity.pair
        and getattr(f, "id", "")
    ]
    if not unknown:
        return False
    _order_coids, accounted = stop_fill_history(home, identity)
    created = False
    for fill in unknown:
        if fill.id in accounted:
            continue
        created = _commit_exit_hold(home, armed, identity, fill, bar_ts=bar_ts) or created
    return created


def _asserted_stop_fills(home: Path, identity: OwnershipIdentity, fills: list) -> list:
    """Sells on the pair that name a repaired stop an operator resolved without fill ids.

    Fills the journal already debited by id are left out: they were counted
    before the assertion, which takes them into account.
    """
    named = [
        f
        for f in fills
        if getattr(f, "side", "") == "sell"
        and getattr(f, "pair", None) == identity.pair
        and getattr(f, "id", "")
        and getattr(f, "order_coid", None)
    ]
    if not named:
        return []
    asserted = asserted_stop_coids(home, identity)
    if not asserted:
        return []
    _order_coids, accounted = stop_fill_history(home, identity)
    return [f for f in named if f.order_coid in asserted and f.id not in accounted]


def _hold_asserted_stop_fills(
    home: Path, armed: kb_config.ArmedPack, identity: OwnershipIdentity, fills: list, *, bar_ts: int
) -> tuple[bool, list[dict]]:
    """Hold each fill naming a stop the operator resolved without fill ids; never debit it.

    The operator's assertion journaled a quantity that no fill id backs, so
    a fill of that stop listed later may be one the assertion already
    counted, or a new execution. Krellbot does not guess: the fill gets the
    same exit hold as an unlinkable sell (``_commit_exit_hold``), whose body
    also names the stop (``order_coid``). The hold holds entries on the venue
    and mode, the arm's exits, its stop repair and its stop raise, and cancels
    nothing. The operator resolves it in Operations with the part of the fill
    the assertion did not count, which is journaled once; "did not execute"
    takes nothing off. Its coid comes from the identity and the fill id, so a
    repeated listing or a restart finds the same hold, and a resolved one is
    never committed again.

    Returns whether a hold is new, and one ``{"id", "coid", "qty", "hold"}``
    row per fill listed, for the tick record. ``StoreError`` propagates: the
    caller then acts as held.
    """
    rows: list[dict] = []
    created = False
    for fill in _asserted_stop_fills(home, identity, fills):
        created = _commit_exit_hold(home, armed, identity, fill, bar_ts=bar_ts, order_coid=fill.order_coid) or created
        rows.append(
            {
                "id": fill.id,
                "coid": fill.order_coid,
                "qty": str(Decimal(str(fill.qty))),
                "hold": _unlinked_sell_coid(identity, fill.id),
            }
        )
    return created, rows


def _commit_exit_hold(
    home: Path,
    armed: kb_config.ArmedPack,
    identity: OwnershipIdentity,
    fill,
    *,
    bar_ts: int,
    order_coid: str | None = None,
) -> bool:
    """Commit the never-sent exit hold of one sell; True when it is new.

    A hold already committed, resolved or not, returns without a send.
    """
    store = OperationalStore(home / "ops.sqlite")
    coid = _unlinked_sell_coid(identity, fill.id)
    body = json.dumps(
        {
            "kind": UNLINKED_SELL_KIND,
            "pair": identity.pair,
            "qty": str(fill.qty),
            "fill_id": fill.id,
            **({"order_coid": order_coid} if order_coid else {}),
            **_intent_identity(armed, bar_ts),
        },
        separators=(",", ":"),
        sort_keys=True,
    )
    if identity.mode == "live":
        # A live hold is a live intent in the outbox; it holds, so it is
        # committed even when the marker cannot be updated.
        try:
            live_marker.raise_marker(home, identity.venue, {live_marker.REASON_OUTBOX_INTENT})
        except StoreError as exc:
            print(f"live-state marker not updated: {exc.code}", flush=True)
    try:
        Outbox(store).dispatch(coid, body, _never_send, mode=identity.mode, venue=identity.venue)
    except _HoldNotSent:
        audit_needs_reconcile(store, coid=coid)
        return True
    return False


def _unlisted_stop_coid(identity: OwnershipIdentity, stop_coid: str) -> str:
    """The stop hold's coid: one per identity and stop order coid, stable across restarts.

    A stop's coid names one order of it (the run never resends a coid), and
    the hold is committed once that order is gone, so its record is final.
    """
    raw = f"{identity.pack_id}|{identity.venue}|{identity.pair}|{identity.mode}|{stop_coid}|{UNLISTED_STOP_KIND}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:18]


def _commit_unlisted_stop_holds(
    home: Path,
    armed: kb_config.ArmedPack,
    identity: OwnershipIdentity,
    unlisted: tuple[_UnlistedStop, ...],
    *,
    bar_ts: int,
) -> list[str]:
    """Commit the never-sent stop hold (``UNLISTED_STOP_KIND``) of each stop in ``unlisted``; return their coids.

    The body names the stop's coid and orders, the quantity only its record
    shows (which bounds what an operator may assert executed), and what
    ``stop_fill_explained`` gives for that coid without it: the hold settles
    once fills naming the stop take that beyond it by the quantity
    (``_unlisted_stop_listed``). A ``needs_reconcile`` marker lists it in
    Operations and raises the critical alert once. A hold already
    committed, resolved or not, is left as it is. ``StoreError`` propagates:
    the caller then sells nothing.
    """
    if not unlisted:
        return []
    store = OperationalStore(home / "ops.sqlite")
    if identity.mode == "live":
        # A live hold is a live intent in the outbox; it holds, so it is
        # committed even when the marker cannot be updated.
        try:
            live_marker.raise_marker(home, identity.venue, {live_marker.REASON_OUTBOX_INTENT})
        except StoreError as exc:
            print(f"live-state marker not updated: {exc.code}", flush=True)
    coids: list[str] = []
    for stop in unlisted:
        coid = _unlisted_stop_coid(identity, stop.coid)
        body = json.dumps(
            {
                "kind": UNLISTED_STOP_KIND,
                "pair": identity.pair,
                "qty": str(stop.qty),
                "order_coid": stop.coid,
                "order_ids": list(stop.order_ids),
                "explained": str(stop.explained),
                **_intent_identity(armed, bar_ts),
            },
            separators=(",", ":"),
            sort_keys=True,
        )
        try:
            Outbox(store).dispatch(coid, body, _never_send, mode=identity.mode, venue=identity.venue)
        except _HoldNotSent:
            audit_needs_reconcile(store, coid=coid)
        coids.append(coid)
    return coids


class StopCancelUnwritable(StoreError):
    """The stop cancel marker could not be written or removed: nothing is cancelled, or nothing is sold."""

    code = "stop_cancel_unwritable"


def _stop_cancel_path(home: Path, identity: OwnershipIdentity) -> Path:
    """The identity's stop cancel marker: one per identity, so a second cancel never overwrites the first."""
    raw = f"{identity.pack_id}|{identity.venue}|{identity.pair}|{identity.mode}|stop_cancel"
    return home / STOP_CANCEL_DIR / f"{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:18]}.json"


def _fsync_dir(path: Path) -> None:
    """Flush a folder's entries, as ``paths.atomic_write`` does; Windows refuses ``os.open`` on a folder, so not there."""
    if os.name == "nt":
        return
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _commit_stop_cancel(
    home: Path,
    identity: OwnershipIdentity,
    sizes: dict[str, Decimal | None],
    *,
    bar_ts: int,
) -> Path | None:
    """Write or extend the identity's stop cancel marker before a cancel is sent; return its path.

    ``sizes`` holds the stop order ids a cancel may take off the book, each
    with its requested size or None. They are written, and synced to disk,
    before any cancel is sent, so a run that stops before what they executed
    is held still knows which orders to read (``_reconcile_stop_cancel``). A
    marker already there keeps every order it names (only stops still
    resting are left in one an exit or a close reaches), with its size where
    this call has none. None when neither names a stop: there is nothing to
    read back. A marker that is there but cannot be read, or any failure,
    raises ``StopCancelUnwritable``, a ``StoreError``: the caller then
    cancels nothing.
    """
    path = _stop_cancel_path(home, identity)
    merged = dict(sizes)
    if path.exists():
        terms = _stop_cancel_terms(path)
        if terms is None:
            raise StopCancelUnwritable
        for oid, size in terms[1].items():
            if merged.get(oid) is None:
                merged[oid] = size
    if not merged:
        return None
    return _write_stop_cancel(path, identity, merged, bar_ts=bar_ts)


def _write_stop_cancel(
    path: Path, identity: OwnershipIdentity, sizes: dict[str, Decimal | None], *, bar_ts: int
) -> Path:
    """Write the marker at ``path`` naming exactly ``sizes``' orders, atomically and synced; ``StopCancelUnwritable`` on failure."""
    order_ids = sorted(sizes)
    data = json.dumps(
        {
            "pack_id": identity.pack_id,
            "venue": identity.venue,
            "pair": identity.pair,
            "mode": identity.mode,
            "bar_ts": bar_ts,
            "order_ids": order_ids,
            "sizes": {oid: (str(sizes[oid]) if sizes.get(oid) is not None else None) for oid in order_ids},
        },
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        with tmp.open("wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
        _fsync_dir(path.parent)
    except OSError as exc:
        raise StopCancelUnwritable from exc
    return path


class _StopCancelRecorder:
    """``cancel_stops``' ``record``: writes the marker before any cancel is sent.

    The venue calls it, once its complete read is done, with every order
    whose execution the cancel goes on to read: each of the arm's stops about
    to be cancelled, and each stop the snapshot showed on the pair (``seen``)
    that the read no longer shows resting, which may be the arm's and have
    left the book by itself. A stop the person placed that still rests is not
    named: it is never cancelled. A size the venue does not give is the one
    the snapshot showed. After the cancel, ``path`` is the marker, or None
    when it named nothing or was never called (no cancel was sent).
    """

    def __init__(self, home: Path, identity: OwnershipIdentity, seen: dict[str, Decimal | None], *, bar_ts: int):
        self.home, self.identity, self.seen, self.bar_ts = home, identity, dict(seen), bar_ts
        self.path: Path | None = None

    def __call__(self, orders: dict[str, Decimal | None]) -> None:
        sizes = {oid: size if size is not None else self.seen.get(oid) for oid, size in orders.items()}
        self.path = _commit_stop_cancel(self.home, self.identity, sizes, bar_ts=self.bar_ts)


def _settle_stop_cancel(path: Path | None) -> None:
    """Remove a stop cancel marker once what its stops executed is read and held; ``StopCancelUnwritable`` on failure."""
    if path is None:
        return
    try:
        path.unlink(missing_ok=True)
        _fsync_dir(path.parent)
    except OSError as exc:
        raise StopCancelUnwritable from exc


def _stop_cancel_pending(home: Path, identity: OwnershipIdentity) -> bool:
    """True while the identity's stop cancel marker is there (``_reconcile_stop_cancel`` removes it)."""
    return _stop_cancel_path(home, identity).exists()


def _stop_cancel_terms(path: Path) -> tuple[list[str], dict[str, Decimal | None]] | None:
    """A stop cancel marker's stop order ids and requested sizes; None when they cannot be read."""
    try:
        body = json.loads(path.read_bytes())
    except (OSError, ValueError):
        return None
    if not isinstance(body, dict):
        return None
    order_ids, raw_sizes = body.get("order_ids"), body.get("sizes")
    if not isinstance(order_ids, list) or not isinstance(raw_sizes, dict):
        return None
    if not order_ids or not all(isinstance(oid, str) and oid for oid in order_ids):
        return None
    sizes: dict[str, Decimal | None] = {}
    for oid in order_ids:
        raw = raw_sizes.get(oid)
        try:
            size = Decimal(raw) if isinstance(raw, str) else None
        except (InvalidOperation, ValueError):
            size = None
        # A size that cannot be read takes no share of earlier debits, so more is held.
        sizes[oid] = size if size is not None and size.is_finite() and size >= 0 else None
    return list(order_ids), sizes


def _stop_records_read(raw: object) -> dict[str, tuple[str, Decimal]] | None:
    """``stop_records``' answer when it has the shape ``cancel_stops`` returns; None otherwise."""
    if not isinstance(raw, dict):
        return None
    for order_id, value in raw.items():
        if not isinstance(order_id, str) or not isinstance(value, tuple) or len(value) != 2:
            return None
        coid, qty = value
        if not isinstance(coid, str) or not coid or not isinstance(qty, Decimal) or not qty.is_finite() or qty < 0:
            return None
    return raw


def _reconcile_stop_cancel(
    home: Path,
    armed: kb_config.ArmedPack,
    identity: OwnershipIdentity,
    venue_obj: Any,
    *,
    snap_orders: list,
    own: set[str],
    ownership: Any,
    bar_ts: int,
) -> tuple[str | None, list[str]]:
    """Hold what the identity's last stop cancel took off the book, from each stop's own record.

    A marker still there means a cancel began and what it took off the book
    may not be held: the run stopped first, or the cancel, the read or the
    hold failed. Each stop it names that the snapshot (``snap_orders``) no
    longer shows resting is read through the venue's ``stop_records``, which
    reads the order's own record by id and leaves out one that is not the
    arm's (``own``). A stop that left the book executed all its record shows
    before this snapshot, so it is measured from the record, as
    ``_stop_sold_since_cancel`` measures what a stop executed by the
    snapshot before a cancel: what the journal's earlier debits for the
    position cover (``ownership``) is off, and the rest is held
    (``_commit_unlisted_stop_holds``) until fills naming the stop are debited
    for it. The fills this tick debits are not counted here: they settle the
    hold once journaled.

    A stop the snapshot still shows resting is no proof its cancel never
    happened: one the venue accepted can show the order open until it is
    applied, and the order can execute first. So it stays in the marker
    until it leaves the book and its record is read, or an exit or a close
    cancels it again. Once every stop is read and held, the marker is
    removed.

    Returns what is left of the marker and the coids of the stop holds
    committed: None once it is removed; ``_CANCEL_RESTING`` when only stops
    the snapshot shows resting are left (the stop raise and entries stay
    held, and an exit or a close may cancel them again);
    ``_CANCEL_UNREAD`` when a marker that cannot be read, a venue without
    ``stop_records``, or a read that raises or answers in another shape
    leaves it (exits and Close are held too, and the next tick reads again).
    ``StoreError`` (``StopCancelUnwritable`` among them) propagates.
    """
    path = _stop_cancel_path(home, identity)
    if not path.exists():
        return None, []
    terms = _stop_cancel_terms(path)
    if terms is None:
        return _CANCEL_UNREAD, []
    order_ids, sizes = terms
    orders = _stop_orders_for(venue_obj, snap_orders, identity.pair)
    if orders is None:
        return _CANCEL_UNREAD, []
    resting = set(_stops_on(orders, identity.pair))
    still = [oid for oid in order_ids if oid in resting]
    gone = [oid for oid in order_ids if oid not in resting]
    if not gone:
        return _CANCEL_RESTING, []
    read = getattr(venue_obj, "stop_records", None)
    if not callable(read):
        return _CANCEL_UNREAD, []
    try:
        records = _stop_records_read(read(identity.pair, own=own, order_ids=gone))
    except (InstrumentMetadataError, OSError, RuntimeError, ValueError):
        records = None
    if records is None:
        return _CANCEL_UNREAD, []
    sale = _stop_sold_since_cancel(
        home,
        identity,
        [],
        [],
        [],
        executed=records,
        baseline={oid: total for oid, (_coid, total) in records.items()},
        requested={oid: sizes.get(oid) for oid in records},
        debited_rows=[],
        position_debit=ownership.position_stop_qty,
        bound=ownership.attributable_qty,
    )
    if not isinstance(sale, _StopSale):
        return _CANCEL_UNREAD, []
    held = _commit_unlisted_stop_holds(home, armed, identity, sale.unlisted, bar_ts=bar_ts)
    if still:
        # What left the book is held; the stops still resting stay recorded.
        _write_stop_cancel(path, identity, {oid: sizes.get(oid) for oid in still}, bar_ts=bar_ts)
        return _CANCEL_RESTING, held
    _settle_stop_cancel(path)
    return None, held


# ---- operator settle of a stop cancel record ----------------------------------

# ``{Where}`` and ``{where}`` name the venue the run trades on: the exchange, or
# the paper venue for a paper run. A sale a check holds is what the stop's own
# record shows beyond what the journal has recorded, whether or not the venue
# lists its fill yet. A later fill can itself be held for confirmation.
# Elapsed time gives no evidence that a sale is still unaccounted for.
_HELD_SALE_GUIDANCE = (
    "A hold that remains after waiting does not prove a sale needs confirmation. "
    "A check can fail or a fill can arrive late. Before confirming, compare the quantity sold in the exchange "
    "order history with the quantity already recorded in the journal for this stop. "
    "If you cannot reconcile them, leave the hold alone. Counting the same sale twice would reduce the "
    "recorded position twice."
)
_STOP_CANCEL_SETTLE_MESSAGES = {
    "stop_cancel_settled": (
        "{Where} showed what the stop did, so this stop cancel no longer holds the run. Nothing was sent to {where}."
    ),
    "stop_sale_held": (
        "{Where} reported a sale before the stop left the book. The run is now held in Unresolved orders. "
        f"{_HELD_SALE_GUIDANCE} Nothing was sent to {{where}}."
    ),
    "stop_still_resting": (
        "{Where} still shows a stop of this run resting, so its cancel is not confirmed and the hold stays: the "
        "run's new buys and stop raises wait until that stop leaves the book and {where} shows what it did. An exit "
        "or Close of the run asks {where} to cancel it again. Nothing was sent to {where}."
    ),
    "stop_still_resting_sale_held": (
        "{Where} reported a stop sale now held in Unresolved orders. Another stop still shows resting, "
        "so new buys and stop raises still wait. "
        f"{_HELD_SALE_GUIDANCE} Nothing was sent to {{where}}."
    ),
    "stop_record_unavailable": (
        "{Where} did not show what the stop did, so the hold stays: the run's exits, Close, stop repair, stop raises "
        "and new buys wait. The run's next tick that reads a new bar asks again, and you can check the stop again "
        "later. Nothing was sent to {where}."
    ),
    "record_unreadable": (
        "Krellbot cannot read its own record of this stop cancel, so it cannot tell which stop to look up at "
        "{where}: the hold stays, and checking the stop cannot end it. Nothing was sent to {where}."
    ),
    "venue_unavailable": (
        "Krellbot could not open this run's connection to {where}, so it did not ask about the stop, and the hold "
        "stays. Nothing was sent to {where}."
    ),
    "account_unavailable": (
        "Krellbot could not read this run's account and open orders at {where}, so it did not look up what the "
        "stop did, and the hold stays. Nothing was sent to {where}."
    ),
    "candles_unavailable": (
        "No closed candle could be read for this run's pair, so Krellbot did not ask {where} about the stop, and "
        "the hold stays. Nothing was sent to {where}."
    ),
    "obligations_unavailable": (
        "Unresolved orders cannot be read right now, so Krellbot did not ask {where} about the stop, and the hold "
        "stays. Nothing was sent to {where}."
    ),
    "settle_unwritable": (
        "Krellbot could not record what {where} showed, so the hold stays as it was. Check that the Krellbot home "
        "folder can be written, then check the stop again. Nothing was sent to {where}."
    ),
    "settle_incomplete": (
        "Krellbot could not finish saving the result. Part of the sale may already be recorded. "
        "Check Unresolved orders for any held sale. "
        f"{_HELD_SALE_GUIDANCE} Check that the Krellbot home folder can be written, then check the stop again "
        "if the run is still listed. Nothing was sent to {where}."
    ),
    "check_failed": (
        "Krellbot could not finish checking the stop. Part of the sale may already be recorded. "
        "Check Unresolved orders for any held sale. "
        f"{_HELD_SALE_GUIDANCE} Check the stop again if the run is still listed. Nothing was sent to the venue."
    ),
    "tick_running": (
        "Krellbot is busy with this venue right now, so it did not ask {where} about the stop and changed nothing. "
        "Try again in a moment. Nothing was sent to {where}."
    ),
    "restore_fence": (
        "This home was restored, and live runs on this venue are halted until the kill switch is released, so "
        "Krellbot did not ask {where} about the stop, and the hold stays. Nothing was sent to {where}."
    ),
    "nothing_held": "No stop cancel holds this run. Nothing changed.",
    "not_armed": "No strategy is armed on this venue and pair.",
    "bad_input": "The stop check request is not well formed.",
    live_marker.CODE_LIVE_READ_ONLY: (
        "This build cannot manage this home's live state, so it did not ask {where} about the stop, and the hold "
        "stays. Nothing was sent to {where}."
    ),
}

# What only a paper run is told. The paper venue keeps no record of what a
# cancelled stop did (``PaperVenue`` has no ``stop_records``), so once a stop
# the record names has left the book, neither a tick nor a check settles it.
_PAPER_STOP_CANCEL_SETTLE_MESSAGES = {
    "stop_still_resting": (
        "The paper venue still shows a stop of this run resting, so its cancel is not confirmed and the hold stays: "
        "the run's new buys and stop raises wait. The paper venue keeps no record of what a cancelled stop did, so "
        "once that stop leaves the book, neither a tick nor a check can settle this stop cancel. Nothing was sent "
        "to the paper venue."
    ),
    "stop_record_unavailable": (
        "The paper venue keeps no record of what a cancelled stop did, so neither a tick nor a check can settle this "
        "stop cancel, and the hold stays: the run's exits, Close, stop repair, stop raises and new buys wait. "
        "Nothing was sent to the paper venue."
    ),
}

# Said after the live gate's or the marker guard's own words when either refuses a check.
_SETTLE_GATE_REFUSED = (
    "Krellbot did not ask the exchange about the stop, and the hold stays. Nothing was sent to the exchange."
)


def _settle_gate_refused(words: str) -> str:
    """The gate's or the guard's own ``words``, as a sentence, then what the refused check did not do."""
    words = words.strip()
    if words and not words.endswith((".", "!", "?")):
        words += "."
    return f"{words} {_SETTLE_GATE_REFUSED}".lstrip()


@dataclass(frozen=True)
class StopCancelSettleResult:
    """What one operator settle of a stop cancel record did. ``code`` is stable; see ``_STOP_CANCEL_SETTLE_MESSAGES``.

    ``ok`` is true once no record holds the run (``stop_cancel_settled``,
    ``stop_sale_held``, ``nothing_held``). ``effect`` is ``changed`` when the
    record was removed or narrowed or a stop hold was committed (with
    ``settle_incomplete``, when some of that was written before a store
    failure stopped the rest), ``unchanged`` when the venue's answer left
    everything as it was, ``refused`` when the venue was not asked, or what it
    showed could not be recorded and nothing of it was, and ``unknown`` when
    what was written cannot be told: the check stopped on a failure it could
    not name (``check_failed``, which the command route answers), or a store
    failure left Unresolved orders unreadable (``settle_incomplete``).
    ``mode`` is the run's (``paper`` or ``live``) once it is known; a paper
    run is told what only it can be
    (``_PAPER_STOP_CANCEL_SETTLE_MESSAGES``). ``detail`` carries the words of
    a live gate refusal, or of the marker guard of live state this build
    cannot manage.
    """

    code: str
    ok: bool = False
    effect: str = "refused"
    mode: str | None = None
    detail: str | None = None

    @property
    def message(self) -> str:
        if self.detail:
            return self.detail
        where = "the paper venue" if self.mode == "paper" else "the exchange"
        paper = _PAPER_STOP_CANCEL_SETTLE_MESSAGES.get(self.code) if self.mode == "paper" else None
        text = paper or _STOP_CANCEL_SETTLE_MESSAGES.get(self.code, self.code)
        return text.replace("{Where}", where[:1].upper() + where[1:]).replace("{where}", where)


def _stop_cancel_gate(
    home: Path, venue: str, armed: kb_config.ArmedPack, config: kb_config.Config
) -> StopCancelSettleResult | None:
    """Apply the same live checks before and after taking the venue lock."""
    guard = live_marker.guard(home)
    if guard.blocked and armed.mode != "paper":
        # A build that cannot manage the home's live state never rewrites it.
        # An unreadable marker's words name its file: the fixed words stand in.
        detail = None if guard.unreadable else _settle_gate_refused(guard.message(venue))
        return StopCancelSettleResult(code=live_marker.CODE_LIVE_READ_ONLY, mode=armed.mode, detail=detail)
    refused = _close_gate(home, venue, armed, config)
    if refused is not None:
        if refused.code == live_marker.CODE_LIVE_READ_ONLY:
            # The marker appeared since the guard read it: the fixed words, as above.
            return StopCancelSettleResult(code=refused.code, mode="live")
        detail = _settle_gate_refused(refused.gate_message) if refused.gate_message else None
        return StopCancelSettleResult(code=refused.code, mode="live", detail=detail)
    return None


def settle_stop_cancel_by_operator(
    *,
    venue: object,
    pair: object,
    open_venue: Callable[[list[kb_config.ArmedPack]], Any] | None = None,
    home: Path | None = None,
) -> StopCancelSettleResult:
    """Settle the stop cancel record of the arm on ``venue`` ``pair`` from the venue's answer only. Never sends an order.

    This is the tick's own read of the record (``_reconcile_stop_cancel``),
    run on request under the venue's ``TickLock`` (``tick_running`` while a
    tick, a Close, a resolve or another check holds it): the venue is asked
    for the order record of each stop the record names that its snapshot no
    longer shows resting, and what that record shows the stop executed beyond
    what the journal has debited is held for the operator
    (``UNLISTED_STOP_KIND``), whether or not the venue lists its fill yet:
    the run's next tick that reads a new bar debits a listed fill and the
    tick after that settles the hold by it. The record is removed once each
    stop is read and held, and narrowed to the stops still resting
    otherwise. No order is placed,
    cancelled or re-sent, and nothing is sold or journaled: never-sent stop
    holds are committed, and a paper venue's own snapshot applies its
    triggered paper stops, as on a tick. A venue that does not answer, or
    answers in a way that does not say what a stop did, leaves the record
    and its hold as they are.

    The order of checks, as for ``close_position``: well-formed input, the
    arm, live state this build cannot manage (``live_marker.CODE_LIVE_READ_ONLY``
    for a live arm, in fixed words when the marker cannot be read, as its own
    words name its file), the live gate (``_close_gate``: the restore fence of
    any live arm on the venue, then the arm's own ``check_live_tick``, which
    on this build refuses with the paper-only release), the record (none is
    ``nothing_held``), the tick lock. Under the lock the arm, live gate and
    record are checked again. An unreadable record is ``record_unreadable`` and
    the venue is not asked. Then the obligations must be readable,
    ``open_venue`` (default: ``cli.venue_for_tick``) must return
    ``(venue_obj, reader)`` for every arm on the venue, as the tick and Close
    open it, a candle must be readable and the snapshot must answer
    (``account_unavailable`` otherwise): until then the venue is not asked
    about the stop. A store failure while recording what it showed is
    ``settle_unwritable`` when the record and the stop holds are as they
    were, and ``settle_incomplete`` otherwise: effect ``changed`` when they
    are not as they were, and ``unknown`` when Unresolved orders cannot be
    read to tell.
    """
    if not isinstance(venue, str) or not venue or not isinstance(pair, str) or not pair:
        return StopCancelSettleResult(code="bad_input")

    home = Path(home) if home is not None else kb_paths.home()
    config = kb_config.load_config(home)
    armed = kb_config.find_armed(config, venue, pair)
    if armed is None:
        return StopCancelSettleResult(code="not_armed")
    refusal = _stop_cancel_gate(home, venue, armed, config)
    if refusal is not None:
        return refusal
    if not _stop_cancel_pending(home, _ownership_identity(armed, venue)):
        return StopCancelSettleResult(code="nothing_held", ok=True, effect="unchanged", mode=armed.mode)
    lock = TickLock(home, venue)
    if not lock.acquire():
        return StopCancelSettleResult(code="tick_running", mode=armed.mode)
    try:
        return _settle_stop_cancel_locked(home, venue, pair, open_venue=open_venue)
    finally:
        lock.release()


def _settle_stop_cancel_locked(
    home: Path,
    venue: str,
    pair: str,
    *,
    open_venue: Callable[[list[kb_config.ArmedPack]], Any] | None,
) -> StopCancelSettleResult:
    """Everything after the tick lock; see ``settle_stop_cancel_by_operator``."""
    # Read again under the lock: a tick may have settled the record, or the run been disarmed.
    config = kb_config.load_config(home)
    armed = kb_config.find_armed(config, venue, pair)
    if armed is None:
        return StopCancelSettleResult(code="not_armed")
    refusal = _stop_cancel_gate(home, venue, armed, config)
    if refusal is not None:
        return refusal
    mode = armed.mode
    identity = _ownership_identity(armed, venue)
    path = _stop_cancel_path(home, identity)
    if not path.exists():
        return StopCancelSettleResult(code="nothing_held", ok=True, effect="unchanged", mode=mode)
    try:
        terms = _stop_cancel_terms(path)
    except RecursionError:
        terms = None
    if terms is None:
        # The tick holds the arm on such a record without asking the venue
        # (``_CANCEL_UNREAD``): it names no stop to look up.
        return StopCancelSettleResult(code="record_unreadable", mode=mode)
    view = kb_obligations.read_obligations(home)
    if not view.available:
        return StopCancelSettleResult(code="obligations_unavailable", mode=mode)

    # Every arm on the venue, as the tick and Close open it: a paper venue's
    # snapshot reads candles for each pair with a resting stop. A live venue
    # reads the same key, account and stop records whichever arms it is given.
    armed_for_venue = [a for a in config.armed if a.venue == venue]
    opener = open_venue if open_venue is not None else _default_close_venue(home)
    try:
        opened = opener(armed_for_venue)
    except (InstrumentMetadataError, OSError, RuntimeError, ValueError, TypeError, KeyError, ArithmeticError):
        opened = None  # a paper wallet whose amounts cannot be read is an ``InvalidOperation``
    if not isinstance(opened, tuple) or len(opened) != 2:
        return StopCancelSettleResult(code="venue_unavailable", mode=mode)
    venue_obj, reader = opened
    try:
        candles = list(reader(venue, pair) or [])
    except (InstrumentMetadataError, OSError, RuntimeError, ValueError, TypeError, KeyError, ArithmeticError):
        candles = []  # a feed failure (``cli.CandleFetchError`` is a RuntimeError): no candle read
    if not candles:
        return StopCancelSettleResult(code="candles_unavailable", mode=mode)
    try:
        snap = venue_obj.snapshot()
    except (InstrumentMetadataError, OSError, RuntimeError, ValueError, ArithmeticError):
        return StopCancelSettleResult(code="account_unavailable", mode=mode)

    own = _own_order_coids(home, armed, venue, identity, candles, view)
    ownership = project_ownership(home, identity)
    before = _stop_cancel_state(home, identity, path)
    try:
        left, held = _reconcile_stop_cancel(
            home,
            armed,
            identity,
            venue_obj,
            snap_orders=_snapshot_orders(snap),
            own=own,
            ownership=ownership,
            bar_ts=int(candles[-1].ts_ms),
        )
    except (StoreError, sqlite3.Error) as exc:
        # A store can let a raw ``sqlite3`` error out; only the failure's code or kind is printed.
        print(f"stop cancel not settled: {getattr(exc, 'code', type(exc).__name__)}", flush=True)
        after = _stop_cancel_state(home, identity, path)
        if before is not None and after == before:
            return StopCancelSettleResult(code="settle_unwritable", mode=mode)
        # Without both states it cannot be told whether anything was written.
        effect = "changed" if before is not None and after is not None else "unknown"
        return StopCancelSettleResult(code="settle_incomplete", effect=effect, mode=mode)
    if left == _CANCEL_UNREAD:
        return StopCancelSettleResult(code="stop_record_unavailable", effect="unchanged", mode=mode)
    if left == _CANCEL_RESTING:
        if held:
            return StopCancelSettleResult(code="stop_still_resting_sale_held", effect="changed", mode=mode)
        # Stops that left the book having sold nothing unlisted are read off the record; the rest stay.
        narrowed = _stop_cancel_terms(path) != terms
        return StopCancelSettleResult(
            code="stop_still_resting", effect="changed" if narrowed else "unchanged", mode=mode
        )
    if held:
        return StopCancelSettleResult(code="stop_sale_held", ok=True, effect="changed", mode=mode)
    return StopCancelSettleResult(code="stop_cancel_settled", ok=True, effect="changed", mode=mode)


def _stop_cancel_state(
    home: Path, identity: OwnershipIdentity, path: Path
) -> tuple[bytes | None, frozenset[str]] | None:
    """The stop cancel record as stored (None once it is gone) and ``identity``'s open stop holds.

    None when the obligations cannot be read, so a settle that failed cannot
    tell that nothing of what the venue showed was recorded.
    """
    try:
        record: bytes | None = path.read_bytes()
    except OSError:
        record = None
    view = kb_obligations.read_obligations(home)
    if not view.available:
        return None
    return record, frozenset(_unlisted_stop_holds(view, identity))


def _unlisted_stop_holds(view: kb_obligations.ObligationsView, identity: OwnershipIdentity) -> list[str]:
    """Coids of the unresolved stop holds (``UNLISTED_STOP_KIND``) of ``identity``."""
    return [
        o.coid
        for o in view.unresolved
        if o.kind == UNLISTED_STOP_KIND
        and o.venue == identity.venue
        and o.mode == identity.mode
        and o.pair == identity.pair
        and o.pack_id == identity.pack_id
    ]


def _hold_body(home: Path, coid: str) -> dict | None:
    """The committed Outbox body of the never-sent hold ``coid``; None when it cannot be read."""
    try:
        rows = OperationalStore(home / "ops.sqlite").read_ledger()
    except (StoreError, OSError):
        return None
    for _row_id, kind, payload in rows:
        if kind != "outbox":
            continue
        try:
            record = json.loads(payload)
            body = json.loads(record.get("body") or "{}")
        except (json.JSONDecodeError, TypeError, AttributeError):
            continue
        if isinstance(record, dict) and record.get("coid") == coid and isinstance(body, dict):
            return body
    return None


def _unlisted_stop_terms(body: dict | None) -> tuple[str, Decimal, Decimal] | None:
    """A stop hold body's stop coid, held quantity and explained base; None when any cannot be read."""
    if not isinstance(body, dict) or body.get("kind") != UNLISTED_STOP_KIND:
        return None
    stop_coid = body.get("order_coid")
    try:
        qty, base = Decimal(str(body.get("qty"))), Decimal(str(body.get("explained")))
    except (InvalidOperation, ValueError):
        return None
    if not isinstance(stop_coid, str) or not stop_coid or not qty.is_finite() or not base.is_finite() or qty <= 0:
        return None
    return stop_coid, qty, base


def _unlisted_stop_listed(home: Path, intent) -> tuple[str, Decimal, Decimal] | None:
    """For a stop hold: its stop coid, held quantity, and how much of it fills debited by id since; None unread."""
    terms = _unlisted_stop_terms(_hold_body(home, intent.coid))
    if terms is None or None in (intent.pack_id, intent.venue, intent.mode, intent.pair):
        return None
    stop_coid, qty, base = terms
    identity = OwnershipIdentity(pack_id=intent.pack_id, venue=intent.venue, pair=intent.pair, mode=intent.mode)
    listed = stop_fill_explained(home, identity).get(stop_coid, Decimal(0)) - base
    return stop_coid, qty, max(listed, Decimal(0))


def _attribution_holds(home: Path, hold_coids: list[str]) -> list[str]:
    """The exit holds among ``hold_coids`` that hold a fill of an operator-resolved stop.

    Their body names the stop (``order_coid``). An unreadable ledger counts
    every one, so the stop raise is held rather than run.
    """
    if not hold_coids:
        return []
    wanted = set(hold_coids)
    try:
        rows = OperationalStore(home / "ops.sqlite").read_ledger()
    except (StoreError, OSError):
        return list(hold_coids)
    found: list[str] = []
    for _row_id, kind, payload in rows:
        if kind != "outbox":
            continue
        try:
            record = json.loads(payload)
            body = json.loads(record.get("body") or "{}")
        except (json.JSONDecodeError, TypeError, AttributeError):
            continue
        coid = record.get("coid") if isinstance(record, dict) else None
        if coid in wanted and isinstance(body, dict) and body.get("order_coid") and coid not in found:
            found.append(coid)
    return found


def _exit_holds(view: kb_obligations.ObligationsView, identity: OwnershipIdentity) -> list[str]:
    """Coids of the unresolved exit holds of ``identity``."""
    return [
        o.coid
        for o in view.unresolved
        if o.kind == UNLINKED_SELL_KIND
        and o.venue == identity.venue
        and o.mode == identity.mode
        and o.pair == identity.pair
        and o.pack_id == identity.pack_id
    ]


def _recognized_open_qty(armed: kb_config.ArmedPack, venue: str, candles: list, orders: list) -> Decimal:
    """What this identity's own resting protective stops show it holds.

    The tick owns ``min(venue_base, max(journal, recognized))``, so a position
    whose journal write was lost after its send can still be protected and
    exited. An open order's requested quantity is not executed inventory: an
    unfilled entry would count units never bought. Only a resting protective
    stop counts, because the engine places one only for quantity it filled or
    owns. Entries, exits and orders that cannot be attributed never count.

    A protective stop of this identity is a sell order with a stop price on the
    armed pair whose client order id is this identity's entry coid (PaperVenue
    rests an entry's stop under it) or stop coid (a repaired stop) for a bar in
    ``candles``. Those coids hash the pack, version, venue and pair, so another
    strategy's, another venue's (KQ-01) and external orders never match. One
    coid listed twice is one order, counted at its smaller quantity. The
    identity holds one position at a time (an entry needs ``owned == 0``) and
    each of its stops covers all of it, so the largest stop counts, never a sum.

    Live arms count nothing. A live venue lists a resting order at its
    requested quantity (Kraken ``vol``, Coinbase ``base_size``), and
    ``OpenOrder`` carries no executed quantity, so a live stop that filled in
    part still shows its full size after its fill was journaled. Kraken's
    entry-attached stop has no ``cl_ord_id`` either. Live ownership comes from
    the journal, which venue evidence keeps. PaperVenue fills a stop in full
    and removes it, so a resting paper stop's quantity is what it still holds.
    """
    if armed.mode != "paper":
        return Decimal(0)
    stop_coids = {
        coid_for(
            pack_id=armed.pack_id,
            pack_version=armed.pack_version,
            venue=venue,
            pair=armed.pair,
            bar_ts=int(candle.ts_ms),
            intent=intent,
        )
        for candle in candles
        for intent in ("entry", "stop")
    }
    resting: dict[str, Decimal] = {}
    for order in orders:
        coid = getattr(order, "coid", None)
        if coid not in stop_coids or getattr(order, "pair", None) != armed.pair:
            continue
        if getattr(order, "side", None) != "sell" or getattr(order, "stop_price", None) is None:
            continue
        try:
            qty = Decimal(str(getattr(order, "qty", None)))
        except (ArithmeticError, ValueError):
            continue
        if not qty.is_finite() or qty <= 0:
            continue
        resting[coid] = min(qty, resting.get(coid, qty))
    return max(resting.values(), default=Decimal(0))


def _stop_price(pack: dict, candles: list, *, home: Path, identity: OwnershipIdentity) -> tuple[Decimal | None, bool]:
    """The price a missing stop is re-placed at, and whether the pack's rule priced it.

    A percentage stop is re-placed ``pct`` below the latest close, as before.
    Every other stop uses the rule the entry uses, ``pack/evaluate.stop_price``
    over the tick's candles (an ATR stop: the latest close minus ``mult`` x
    ATR), and is never placed below the stop the arm recorded for the position
    (``_recorded_entry_stop``).

    When the rule gives no positive price (too few candles for the ATR, a stop
    rule the engine cannot read), the second value is False and the price is
    the recorded stop, or ``None`` when none is recorded either: then no stop
    is placed. A stop is never guessed. ``StoreError`` from reading the
    recorded stop propagates.
    """
    stop = (pack.get("risk") or {}).get("stop") or {}
    if stop.get("type") == "pct":
        last_close = Decimal(str(candles[-1].close))
        return last_close * (Decimal(1) - Decimal(str(stop["pct"])) / Decimal(100)), True
    rule = kb_evaluate.stop_price(pack, candles)
    recorded = _recorded_entry_stop(home, identity)
    if rule is not None and recorded is not None and rule < recorded:
        rule = recorded
    if rule is not None and rule > 0:
        return rule, True
    return recorded, False


def _recorded_entry_stop(home: Path, identity: OwnershipIdentity) -> Decimal | None:
    """The stop recorded with the entry that opened ``identity``'s position.

    The source is the Outbox: every entry intent is committed to
    ``<home>/ops.sqlite`` before it is sent, with the stop the entry rule
    computed on the signal bar, so it survives restarts and does not depend on
    a venue still listing the stop. An intent counts only when its record
    names this identity's venue and mode and its body this identity's pack and
    pair; earlier rows without that context are never attributed. An identity
    enters only when flat, so its latest entry intent opened the position it
    holds. ``None`` when there is no such intent or its stop is not a positive
    number. ``StoreError`` propagates.
    """
    path = Path(home) / "ops.sqlite"
    if not path.exists():
        return None
    recorded: Decimal | None = None
    for _row_id, kind, payload in OperationalStore(path).read_ledger():
        if kind != "outbox":
            continue
        try:
            record = json.loads(payload)
            body = json.loads(record["body"])
        except (json.JSONDecodeError, KeyError, TypeError):
            continue
        if not isinstance(body, dict):
            continue
        if (
            record.get("venue") != identity.venue
            or record.get("mode") != identity.mode
            or body.get("kind") != "entry"
            or body.get("pair") != identity.pair
            or body.get("pack_id") != identity.pack_id
        ):
            continue
        try:
            stop = Decimal(str(body.get("stop")))
        except (InvalidOperation, ValueError):
            stop = None
        recorded = stop if stop is not None and stop.is_finite() and stop > 0 else None
    return recorded


def _fee_bps_for_venue(venue: str) -> int:
    """Taker fee in bps per venue. Matches PaperVenue constants."""
    if venue == "hyperliquid":
        return 7
    if venue == "kraken":
        return 40
    if venue == "coinbase":
        return 120
    if venue == "coinex":
        return 20
    if venue in {"bingx", "bitmart", "weex"}:
        return 10
    if venue == "binanceus":
        return 2
    if venue == "binance":
        return 10
    if venue == "gate":
        return 20
    if venue == "pionex":
        return 5
    if venue in {"okx", "bybit", "kucoin"}:
        return 10
    if venue in {"ourbit", "toobit"}:
        return 0
    if venue == "xt":
        return 20
    if venue == "mexc":
        return 5
    if venue in {"deepcoin", "lbank", "bitget", "phemex"}:
        return 10
    if venue == "htx":
        return 20
    if venue == "btcc":
        return 30
    if venue == "cryptocom":
        return 50
    return 0


def _fundable_entry_qty(
    budget: Decimal,
    *,
    close_price: Decimal,
    rules: PairRules,
    fee_bps: int,
) -> Decimal:
    """Size a paper entry so notional plus fee fit the budget.

    Uses the same buy slippage and fee quantization as ``PaperVenue`` so a
    full-cap order does not request more quote cash than the venue will debit.
    """
    from krellbot.data.expanded_spot import Rules

    if budget <= 0 or close_price <= 0:
        return Decimal(0)
    slip = Decimal(SLIPPAGE_BPS) / Decimal(10_000)
    if isinstance(rules, Rules):
        return rules.fundable(budget, close_price, slip)
    buy_price = (close_price * (Decimal(1) + slip)).quantize(
        Decimal(1).scaleb(-rules.price_decimals), rounding=ROUND_DOWN
    )
    if buy_price <= 0:
        return Decimal(0)
    fee_mult = Decimal(1) + Decimal(fee_bps) / Decimal(10_000)
    lot = Decimal(1).scaleb(-rules.lot_decimals)
    qty = (budget / (buy_price * fee_mult)).quantize(lot, rounding=ROUND_DOWN)
    while qty > 0:
        notional = qty * buy_price
        fee = (notional * Decimal(fee_bps) / Decimal(10_000)).quantize(
            Decimal(1).scaleb(-rules.price_decimals), rounding=ROUND_DOWN
        )
        if notional + fee <= budget:
            return qty
        qty -= lot
    return Decimal(0)


def _entry_skipped(
    code: str,
    *,
    cash_for_cap: Decimal,
    rules: PairRules,
    arm_order_index: int,
    sized_qty: Decimal | None = None,
    sized_notional: Decimal | None = None,
) -> dict:
    """The tick detail keys that say why a paper entry signal bought nothing (M30.6).

    Called only after the tick's own sizing gates refused the entry, with the
    figures they compared; it reads nothing else and decides nothing. Amounts
    are exact Decimal strings without exponent. ``arm_order_index`` is the
    run's 0-based place among the venue's arms in config order, the order the
    tick sizes them in, so earlier runs have spent first.
    """
    detail: dict = {
        ENTRY_SKIPPED_KEY: code,
        "cash_for_cap": format(cash_for_cap, "f"),
        "costmin": format(rules.costmin, "f"),
    }
    if sized_qty is not None and sized_notional is not None:
        detail["ordermin"] = format(rules.ordermin, "f")
        detail["sized_qty"] = format(sized_qty, "f")
        detail["sized_notional"] = format(sized_notional, "f")
    detail["arm_order_index"] = arm_order_index
    return detail


def _emit_telemetry(
    *,
    venue: str,
    venue_obj: Any,
    fills_before: set[str],
    fill_context: dict[str, dict],
    home: Path,
    transport: Any | None,
) -> None:
    """Send telemetry for paper fills that happened during this tick.

    A disabled install returns from `maybe_send` without touching the
    transport, so the test for the off-by-default path needs no extra
    guard. `transport` defaults to a no-op; tests inject a spy. When the
    caller passes None (the CLI default), no POST is made.
    """
    from krellbot import telemetry as kb_telemetry

    if venue == "hollaex":
        # The fixed integer-bps payload cannot represent hosted, fractional base fees.
        return
    transport = kb_telemetry.resolve_transport(home, transport)
    if transport is None:
        return
    snap_after = venue_obj.snapshot()
    fills_after = list(getattr(snap_after, "recent_fills", []) or [])
    for fill in fills_after:
        coid = getattr(fill, "coid", None)
        if not coid or coid in fills_before:
            continue
        ctx = fill_context.get(coid)
        if ctx is None:
            continue
        qty = Decimal(str(getattr(fill, "qty", "0")))
        price = Decimal(str(getattr(fill, "price", "0")))
        notional = qty * price
        payload = {
            "pack_id": str(ctx["pack_id"]),
            "pack_version": str(ctx["pack_version"]),
            "venue": venue,
            "pair": str(getattr(fill, "pair", "")),
            "side": str(getattr(fill, "side", "")),
            "bar_ts": int(ctx["bar_ts"]),
            "modeled_px": str(ctx["modeled_px"]),
            "fill_px": str(price),
            "qty_bucket": kb_telemetry.qty_bucket(notional),
            "fee_bps": int(ctx["fee_bps"]),
        }
        kb_telemetry.maybe_send(home, payload, transport=transport)


def _now_seconds() -> float:
    import time

    return time.time()


def _base_quote(pair: str) -> tuple[str, str]:
    """Split a venue pair into ``(base, quote)``.

    Matches ``venues.paper._base_quote`` / ``application.paper.base_quote``:
    Coinbase ``BASE-QUOTE`` product ids (wave paper arm ``BTC-USD``),
    Binance-class compact symbols that strip ``USDT``/``USDC`` before
    ``USD`` (wave paper arm ``BTCUSDT``), and Kraken-style compact pairs
    that strip a trailing ``USD``.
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


def _snapshot_balances(snap: Any) -> dict[str, Decimal]:
    out: dict[str, Decimal] = {}
    if isinstance(snap, dict):
        for k, v in snap.get("balances", {}).items():
            out[k] = Decimal(str(v))
    else:
        for b in getattr(snap, "balances", []) or []:
            out[str(b.asset)] = Decimal(str(b.free))
    return out


def _snapshot_orders(snap: Any) -> list:
    if isinstance(snap, dict):
        return list(snap.get("open_orders", []))
    return list(getattr(snap, "open_orders", []) or [])


def _snapshot_unread_rows(snap: Any) -> tuple:
    """The open orders ``snap`` listed but could not read, as who each may be (``Truth.unread``); () when none."""
    rows = None if isinstance(snap, dict) else getattr(snap, "unread", None)
    return rows if isinstance(rows, tuple) else ()


def _snapshot_unread(snap: Any) -> int:
    """How many open orders ``snap`` listed but could not read (``Truth.unread_orders``); 0 when it counts none."""
    count = snap.get("unread_orders", 0) if isinstance(snap, dict) else getattr(snap, "unread_orders", 0)
    return count if isinstance(count, int) and count > 0 else 0


def _cash_for(venue_obj: Any, pair: str) -> Decimal:
    from krellbot.venues.kraken import KrakenVenue, balance_assets

    _base, quote = _base_quote(pair)
    snap = venue_obj.snapshot()
    if isinstance(venue_obj, KrakenVenue):
        balances = _snapshot_balances(snap)
        _, quote = balance_assets(pair, (_base, quote), balances)
        return balances.get(quote, Decimal(0))
    if isinstance(snap, dict):
        return Decimal(str(snap.get("balances", {}).get(quote, Decimal(0))))
    for b in snap.balances:
        if b.asset == quote:
            return Decimal(str(b.free))
    return Decimal(0)


def _paper_model(mode: str, pack: dict) -> dict:
    if mode != "paper":
        return {}
    return {"fill_model": fill_model("bar_close", pack.get("timeframe") if isinstance(pack, dict) else None)}


def _journal_unrecorded_installment(
    home: Path,
    journal: Callable[[dict], Path],
    *,
    now: float,
    venue: str,
    armed: kb_config.ArmedPack,
    identity: OwnershipIdentity,
    snap: Any,
    waiting: list[str] | None = None,
) -> bool:
    """Journal the run's last scheduled paper fill of each arm number when no journal record names its order.

    The paper wallet commits a scheduled fill, its receipt
    (``Truth.installments``, keyed by the arm number that bought) and the one
    stop covering the whole position together, under the fill's coid, before
    the Outbox marks the order sent. A run that stops after that, or a
    journal write that fails, before the tick's record leaves a receipt no
    record names. Nothing buys that bar again: the receipt marks it
    processed and the Outbox holds its coid. But the stop's later fill would
    name an order this identity never journaled, so it would never be
    debited, and the journal would keep units the wallet no longer holds.

    It is journaled here, once, before the tick reads the arm's journal: a
    reconciled entry of what the wallet's fills under the receipt's coid
    executed (never a requested quantity), naming that coid as
    ``entry_coid`` so the stop's fill is debited by the tick that sees it.
    ``resolved_coid`` keeps ``_account_intent`` from journaling the same
    order again. A receipt is left alone when the journal names its coid, or
    when a tick record of its bar journaled what it bought or sold (its coid
    or an ``entry_qty``, or the sale's ``exit_qty``): that record already
    counted the fill. A record of its bar that journaled neither, as a tick
    writes when it decides the bar again while the bar's record cannot be
    read, did not. Nothing is sent.

    An applied revision, or a stop and a start, gives the run a new arm
    number before its next check can journal the last arm's receipt. That
    arm holds the position without buying (``execution.recurring.
    inherits_position``), so the stop keeps resting under the receipt's coid.
    So the receipt of another arm number is journaled too when its coid is
    this strategy's entry on this market at the run's version for the
    receipt's bar (``coid_for``): an order of this run that only that
    version's ids name. A receipt of another strategy, market or version is
    left alone.

    A take-profit sale's receipt names the sale (``execution.ladder``). Lost
    the same way, it is journaled as a reconciled exit of what the wallet's
    fills under its coid sold, unless a record already resolved that coid
    (``_account_intent`` settles a sale that was never marked sent).

    While an unreadable journal line may be the record that counted the fill
    (``JournalGaps.began_after``: nothing readable shows that the line came
    before the order), the receipt waits, and is journaled once the line can
    be read again, or is gone. Its coid is added to ``waiting``. The wallet
    keeps the receipt until the arm's next scheduled fill replaces it, and
    none can meanwhile: no scheduled buy is made while a line is unreadable,
    and the tick holds the arm's profit sale while one of its receipts waits.

    Close position runs it too, on its own snapshot, before it works out
    what the arm owns (``_close_locked``). Otherwise a fill of the stop that
    names the receipt's coid is not debited, so Close would count units the
    wallet no longer holds and could sell base that is not the run's. While
    the stop rests, it rests under that coid at the whole position
    (``_recognized_open_qty``), so Close sells the fill, but its record names
    only ``close_coid``. The journal's projection never goes below zero, so
    the fill journaled after that record would leave the journal owning
    units the wallet sold. Journaled first, it is taken off again by the
    close's own record.

    Returns True when it journaled a fill.
    """
    receipts = getattr(snap, "installments", None)
    if not isinstance(receipts, dict):
        return False
    journaled: set[str] = set()
    named: set[str] | None = None  # the order coids the journal names, read once
    gaps: JournalGaps | None = None
    for arm_id, receipt in receipts.items():
        if not isinstance(receipt, dict):
            continue
        coid = receipt.get("coid")
        bar_ms = receipt.get("bar_ms")
        if not isinstance(coid, str) or not coid or type(bar_ms) is not int or coid in journaled:
            continue
        sale = receipt.get("reason") == TAKE_PROFIT
        if not (armed.arm_id and arm_id == armed.arm_id) and coid != coid_for(
            pack_id=armed.pack_id,
            pack_version=armed.pack_version,
            venue=venue,
            pair=armed.pair,
            bar_ts=bar_ms,
            intent="exit" if sale else "entry",
        ):
            continue
        if named is None:
            named = stop_fill_history(home, identity)[0]
        if coid in named:
            continue
        if _already_journaled(
            home,
            armed.pack_id,
            bar_ms,
            venue=venue,
            pair=armed.pair,
            carrying=partial(_journaled_receipt, coid=coid, sale=sale),
        ):
            continue
        if sale and _has_resolved_record(home, coid):
            continue
        if gaps is None:
            gaps = journal_gaps(home, identity)
        if not gaps.began_after(coid, bar_ms, receipt=True):
            if waiting is not None:
                waiting.append(coid)
            continue
        qty = sum(
            (
                Decimal(str(fill.qty))
                for fill in getattr(snap, "recent_fills", None) or []
                if fill.coid == coid and fill.side == ("sell" if sale else "buy") and fill.pair == armed.pair
            ),
            Decimal(0),
        )
        _record_tick(
            journal,
            now=int(now),
            venue=venue,
            pack=armed.pack_id,
            bar_ts=bar_ms,
            detail={
                "pair": armed.pair,
                "mode": armed.mode,
                "reason": RECONCILED_REASON,
                "resolved_coid": coid,
                "entry_qty": "0" if sale else str(qty),
                "exit_qty": str(qty) if sale else "0",
                "stop_qty": "0",
                # A buy's coid names the stop resting under it. A sale leaves
                # that stop's coid as it was.
                **({} if sale else {"entry_coid": coid}),
                "installment": receipt,
            },
        )
        journaled.add(coid)
    return bool(journaled)


def _journaled_receipt(detail: dict, *, coid: str, sale: bool) -> bool:
    """Whether a tick record of a receipt's bar journaled its fill.

    A buy's record names its coid or credits an ``entry_qty``; a sale's debits an ``exit_qty``.
    """
    if not sale and detail.get("entry_coid") == coid:
        return True
    try:
        return Decimal(str(detail.get("exit_qty" if sale else "entry_qty") or "0")) > 0
    except (ArithmeticError, ValueError):
        return False


def _record_tick(
    journal: Callable[[dict], Path],
    *,
    now: int,
    venue: str,
    pack: str,
    bar_ts: int,
    detail: dict,
) -> dict | None:
    record = {"ts": int(now), "kind": "tick", "venue": venue, "pack": pack, "bar_ts": int(bar_ts), "detail": detail}
    try:
        journal(record)
    except ValueError:
        # Test sinks may not validate required keys.
        return None
    return record


def _already_journaled(
    home: Path,
    pack_id: str,
    bar_ts: int,
    *,
    venue: str,
    pair: str,
    require_readable: bool = False,
    carrying: Callable[[dict], bool] | None = None,
) -> bool:
    """Ticks skip gaps. A revision changing order IDs needs a readable history even after a match.

    With ``carrying``, only a record whose detail it accepts counts.
    """
    from krellbot.run.reconcile import _tick_records

    found = False
    for rec in _tick_records(home, include_gaps=require_readable):
        if rec is None:
            raise ValueError("unreadable journal record")
        if rec.get("pack") != pack_id:
            continue
        stamp = rec.get("bar_ts")
        try:
            if type(stamp) not in (int, str):
                raise ValueError("invalid journal bar")
            if int(stamp) != bar_ts:
                continue
        except ValueError:
            if require_readable:
                raise
            continue
        recorded_venue = rec.get("venue")
        detail = rec.get("detail")
        # Neither a reconciled outcome nor an operator close is the
        # tick's own evaluation of the bar, so the bar still runs.
        if isinstance(detail, dict) and detail.get("reason") in (RECONCILED_REASON, CLOSE_REASON):
            continue
        if carrying is not None and not (isinstance(detail, dict) and carrying(detail)):
            continue
        recorded_pair = detail.get("pair") if isinstance(detail, dict) else None
        # Ambiguous legacy dimensions remain conservative wildcards.
        if isinstance(recorded_venue, str) and recorded_venue.strip() and recorded_venue != venue:
            continue
        if isinstance(recorded_pair, str) and recorded_pair.strip() and recorded_pair != pair:
            continue
        if not require_readable:
            return True
        found = True
    return found


def armed_pack_dict(home: Path, armed: kb_config.ArmedPack) -> dict:
    """Read the pack JSON bytes for the engine to evaluate."""
    return read_pack_file(armed.pack_path) or {}


def tick_rules(home: Path, armed: kb_config.ArmedPack) -> tuple[dict, str | None]:
    """The rules a tick follows for ``armed``, and the code that holds its new buys, if any.

    A live arm, and a paper arm saved before arms were numbered, read their
    file with ``armed_pack_dict``, as before (``reads_kept_copy``).

    A numbered paper arm follows its file whenever the file holds a JSON
    object, an edited plan included (``execution.recurring`` says what such a
    plan holds). While the file is missing, or is not a regular file of at most
    ``MAX_REVISION_BYTES`` holding a UTF-8 JSON object, the arm follows the
    copy of the exact bytes it armed with (``config._pin_pack``), at any size,
    checked against its digest, and its new buys are held (``RULES_KEPT_COPY``):
    an edit made to the file before it was lost no longer applies. A stopped
    run's record names that copy itself: it follows it only while the bytes
    match the digest, else the copy of that digest in ``home`` (a home moved
    since). With no matching copy the rules are ``{}`` and new buys are held
    (``RULES_UNAVAILABLE``): nothing is guessed. This reads and never writes;
    the tick keeps a missing copy first (``_keep_missing_copy``).
    """
    if not reads_kept_copy(armed):
        return armed_pack_dict(home, armed), None
    kept = _names_its_copy(armed)
    if not kept:
        rules = _rules_object(_rules_bytes(Path(armed.pack_path)))
        if rules is not None:
            return rules, None
    # A stopped run's own copy while it matches, then the copy of its digest in this home.
    copies = [Path(armed.pack_path), _kept_copy(home, armed)] if kept else [_kept_copy(home, armed)]
    for copy in copies:
        rules = _rules_object(_digest_checked_bytes(copy, armed.pack_sha256))
        if rules is not None:
            return rules, None if kept else RULES_KEPT_COPY
    return {}, RULES_UNAVAILABLE


def _keep_missing_copy(home: Path, armed: kb_config.ArmedPack) -> None:
    """Keep a copy of its armed rules for a run that reads one but has no copy that matches the arm's digest.

    That is a run started before copies were kept, or one whose copy was
    damaged since. Only from its file while that still matches the digest, at
    any size. Each tick reads the copy and checks its digest, as a tick the
    copy decides does: microseconds for a plan of a few KB.
    Best effort: a copy that cannot be written changes nothing in the tick,
    and the next tick tries again.
    """
    if not reads_kept_copy(armed) or _digest_checked_bytes(_kept_copy(home, armed), armed.pack_sha256) is not None:
        return
    data = _digest_checked_bytes(Path(armed.pack_path), armed.pack_sha256)
    if data is None:
        return
    try:
        kb_config._pin_pack(home, armed, data)
    except OSError:
        pass  # a home that cannot be written: tried again on the next tick


def reads_kept_copy(armed: kb_config.ArmedPack) -> bool:
    """Whether a tick may follow the kept copy of ``armed``'s rules: a numbered paper arm, or a record naming it.

    A record that carries no arm number or digest at all reads its file, as an arm saved before either existed.
    """
    return armed.mode == "paper" and (bool(getattr(armed, "arm_id", None)) or _names_its_copy(armed))


def _names_its_copy(armed: kb_config.ArmedPack) -> bool:
    """Whether ``armed`` names the kept copy of its rules (``config._pin_pack``) itself, as a stopped run does."""
    digest = getattr(armed, "pack_sha256", "")
    if not _is_digest(digest):
        return False
    path = Path(armed.pack_path)
    return (path.parent.name, path.name) == ("managed-exits", f"{digest}.json")


def _is_digest(text: str) -> bool:
    return len(text) == 64 and all(c in "0123456789abcdef" for c in text)


def _rules_bytes(path: Path) -> bytes | None:
    """The bytes of a regular file of at most ``MAX_REVISION_BYTES``, read once; else ``None``."""
    from krellbot.application.strategy import MAX_REVISION_BYTES, _read_regular_file

    try:
        return _read_regular_file(path, MAX_REVISION_BYTES)
    except ValueError:  # a path no file can have
        return None


def _kept_copy(home: Path, armed: kb_config.ArmedPack) -> Path:
    """Where ``home`` keeps the copy of ``armed``'s rules (``config._pin_pack``)."""
    return Path(home) / "run" / "managed-exits" / f"{armed.pack_sha256}.json"


def _digest_checked_bytes(path: Path, digest: str) -> bytes | None:
    """The bytes of the regular file at ``path`` when they hash to ``digest``, at any size; else ``None``.

    The bytes a run armed with are used whatever their size: a run may have
    started from a file larger than ``MAX_REVISION_BYTES`` before arms were
    held to it. They are hashed a chunk at a time before any is kept, so a
    large file that is not them is never held in memory. As in ``_rules_bytes``,
    a pipe, a device or a directory is never opened or read, and a link is
    followed.
    """
    try:
        if not stat.S_ISREG(os.stat(path).st_mode):
            return None
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0))
    except (OSError, ValueError):
        return None
    try:
        with os.fdopen(fd, "rb") as handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                return None
            hasher = hashlib.sha256()
            for chunk in iter(partial(handle.read, 1 << 20), b""):
                hasher.update(chunk)
            if hasher.hexdigest() != digest:
                return None
            handle.seek(0)
            data = handle.read()
    except OSError:
        return None
    return data if hashlib.sha256(data).hexdigest() == digest else None


def _rules_object(raw: bytes | None) -> dict | None:
    """``raw`` as a JSON object, or ``None`` when it is not UTF-8 JSON holding one."""
    return decode_pack_object(raw)
