"""A restored home holds live entries until the person confirms.

A home restore (``storage.home_backup.restore``, behind the workstation's
Home restore) fences the home (``live_gate.engage_restore_fence``): it pauses
every live arm's entries, engages the kill switch with
``live_gate.RESTORE_FENCE_REASON``, records for each venue with a live arm a
restore hold (``live_gate.restore_hold``) that keeps each restored journal
file as the restore left it, and drops a live grant the archive carried. A
kill switch engaged any other way records no hold. The restored records
(:func:`restored_records`) are the journal as the restore left it, plus the
settlements written since: an intent the restored outbox left unresolved is
settled from the venue's own record.

While a venue's hold stands:

* ``live_gate.check_live_send`` refuses a new live arm and promotion there;
* each live arm's tick opens no entry (:func:`tick_hold`), and until the
  venue's answer agrees with the restored records (:func:`judge`) its exits,
  stop repair and stop raise hold too, and a close is refused. A stale record
  never sells, or re-places a stop, for a position the account no longer
  holds. A stop resting at the venue stays, and nothing cancels, moves or
  sells an order the person placed. The tick journals why (``restore_hold``,
  and an ``intent_refused`` code that Operations raises as an alert);
* an intent the restored outbox left unresolved is reconciled by the live
  tick from the venue's own record (``run._resolve_obligations``, only while
  live ticks run on the venue: never behind the restore fence
  (``live_gate.restore_fence_engaged``), nor while a live arm there has no
  live grant), never sent again,
  and holds its arm until it is settled. A buy that record says
  filled is settled only once a stop rests on its pair, and the hold places
  no stop: until the person protects or sells what it bought at the venue,
  nothing from Krellbot does, and the tick says so (``CODE_UNPROTECTED``).

The first tick that finds the venue agreeing with an arm's records records it
(``agreed_at``): from then on that arm's exits and stops run, and only its
entries wait. The person reads the comparison (:func:`read_view`: the venue
account the tick uses, and the restored positions, stops and orders beside
what the venue reports now) and confirms it (:func:`confirm`). Confirming
needs a comparison that covers every live run on the venue, and the venue
to agree, as the person saw it; it clears the restore's entries pause on
each live arm of the venue and removes the hold. It never releases the kill
switch.

Only live arms read the hold. Paper arms, and live arms in a home that was
never restored, never see one. A hold that cannot be read holds every live
arm on its venue, exits and stops included, until the person confirms.
"""

from __future__ import annotations

import functools
import hashlib
import http.client
import json
import os
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from decimal import Decimal
from pathlib import Path
from typing import Any

from krellbot import config as kb_config
from krellbot import release_policy
from krellbot.application import live_gate
from krellbot.execution import obligations as kb_obligations
from krellbot.run.lock import TickLock
from krellbot.run.reconcile import OwnershipIdentity, project_ownership, tick_records_in
from krellbot.storage import live_marker

# What a held live arm may do, journaled with its tick as ``restore_hold``.
UNREADABLE = "unreadable"  # the hold cannot be read: nothing is sent
UNMATCHED = "unmatched"  # the venue does not agree with the records yet: nothing is sent
UNCONFIRMED = "unconfirmed"  # the venue agreed: exits and stops run, entries wait for the person

# The tick's ``intent_refused`` code for each; Operations raises an alert for it.
CODE_UNREADABLE = "restore_unreadable"
CODE_UNMATCHED = "restore_unmatched"
CODE_UNCONFIRMED = "restore_unconfirmed"
REFUSAL_CODES = {UNREADABLE: CODE_UNREADABLE, UNMATCHED: CODE_UNMATCHED, UNCONFIRMED: CODE_UNCONFIRMED}
# ``UNMATCHED``'s code when the venue's own record says a buy the restored
# outbox did not know filled, and no stop rests on its pair: nothing from
# Krellbot protects what it bought (:func:`judge`).
CODE_UNPROTECTED = "restore_unprotected"

# ``confirm`` codes.
CODE_CONFIRMED = "restore_confirmed"
CODE_NOT_HELD = "restore_not_held"
# The comparison could not cover every live run on the venue (:func:`comparison`).
CODE_NOT_COMPARED = "restore_not_compared"
CODE_CHANGED = "restore_changed"
CODE_ACCOUNT_UNAVAILABLE = "restore_account_unavailable"
CODE_NOT_SAVED = "restore_not_saved"
CODE_BAD_INPUT = "bad_input"
CODE_TICK_RUNNING = "tick_running"
CODE_CONFIG_BUSY = "config_busy"

# The venues whose account Krellbot can open for the comparison, as the person reads them.
VENUE_LABELS = {"kraken": "Kraken", "coinbase": "Coinbase"}
_KEY_SOURCE_WORDS = {
    "environment": "set in this computer's environment variables",
    "keychain": "saved in this computer's keychain",
    "key file": "in the key file this computer names",
}
_VENUE_ERRORS = (http.client.HTTPException, OSError, RuntimeError, ValueError, TypeError, KeyError)


def venue_label(venue: str) -> str:
    return VENUE_LABELS.get(venue) or venue[:1].upper() + venue[1:]


def _amount(value: Decimal) -> str:
    text = format(Decimal(value).normalize(), "f")
    return "0" if Decimal(text) == 0 else text


def _identity(armed: kb_config.ArmedPack) -> OwnershipIdentity:
    return OwnershipIdentity(pack_id=armed.pack_id, venue=armed.venue, pair=armed.pair, mode=armed.mode)


def _may_be_theirs(obligation: kb_obligations.Obligation, identity: OwnershipIdentity) -> bool:
    """True when an unresolved intent may be ``identity``'s: a field it does not record matches."""
    return (
        (obligation.venue is None or obligation.venue == identity.venue)
        and (obligation.mode is None or obligation.mode == identity.mode)
        and (obligation.pair is None or obligation.pair == identity.pair)
        and (obligation.pack_id is None or obligation.pack_id == identity.pack_id)
    )


def unsettled_intents(
    view: kb_obligations.ObligationsView, identity: OwnershipIdentity
) -> tuple[kb_obligations.Obligation, ...] | None:
    """The unresolved intents that may be ``identity``'s; ``None`` when the outbox cannot be read."""
    if not view.available:
        return None
    return tuple(o for o in view.unresolved if _may_be_theirs(o, identity))


def filled_buy(obligation: kb_obligations.Obligation) -> bool:
    """True when the venue's own record says this unresolved buy filled.

    The tick settles such a buy only once a stop rests on its pair
    (``run._resolve_obligations``), so its outcome is known and it waits for
    a stop. Kraken and Coinbase answer ``filled`` only from the order's own
    record. Every other unresolved intent has no outcome the tick can settle
    yet.
    """
    qty = obligation.observed_qty
    return obligation.kind == "entry" and obligation.observed_status == "filled" and qty is not None and qty > 0


def unknown_count(intents: tuple[kb_obligations.Obligation, ...] | None) -> int | None:
    """How many of ``intents`` have no outcome from the venue yet (:func:`filled_buy`); ``None`` passes through."""
    if intents is None:
        return None
    return sum(1 for o in intents if not filled_buy(o))


# ---------------------------------------------------------------------------
# The restored records
# ---------------------------------------------------------------------------


def _settlement(record: dict) -> bool:
    from krellbot import run as kb_run

    detail = record.get("detail")
    return isinstance(detail, dict) and detail.get("reason") == kb_run.RECONCILED_REASON


def restored_records(home: Path, hold: live_gate.RestoreHold) -> list[dict] | None:
    """The restored records: the journal's tick records as the restore left them, then the settlements since.

    The journal is only appended to, so the bytes the hold recorded of each
    file are what the restore wrote. A settlement (``run.RECONCILED_REASON``)
    records an order's outcome from the venue's own record, or the person's
    resolve in Operations, so it belongs with the records it settles.

    The files are read in the tick's order (``reconcile._tick_records``),
    and each is cut where the restore left it only at the end of a line, so
    every record here is one the tick reads too. ``None`` when they cannot
    be read that way: the hold did not record the journal, or a restored
    file is gone, unreadable, shorter, no longer the bytes the restore
    wrote, or was left ending part-way through a line. A later append
    can separate new records but cannot complete the saved evidence.
    """
    if hold.unreadable or hold.journal is None:
        return None
    extent = {f.name: f for f in hold.journal}
    journal_dir = Path(home) / "journal"
    try:
        names = {p.name for p in journal_dir.glob("*.jsonl")} if journal_dir.is_dir() else set()
    except OSError:
        return None
    records: list[dict] = []
    for path in sorted(journal_dir / name for name in names | set(extent)):
        restored = extent.get(path.name)
        try:
            data = path.read_bytes()
        except OSError:
            if restored is not None:
                return None
            continue  # the journal's own reader skips such a file too
        cut = 0
        if restored is not None:
            cut = restored.size
            if len(data) < cut:
                return None
            if cut and data[cut - 1 : cut] != b"\n":
                return None
            if hashlib.sha256(data[:cut]).hexdigest() != restored.sha256:
                return None
        try:
            head, tail = data[:cut].decode("utf-8"), data[cut:].decode("utf-8")
        except UnicodeDecodeError:
            return None
        records.extend(tick_records_in(head))
        records.extend(r for r in tick_records_in(tail) if _settlement(r))
    return records


def restored_baseline(home: Path, hold: live_gate.RestoreHold, identity: OwnershipIdentity) -> Decimal | None:
    """What the restored records say ``identity`` holds; ``None`` when they cannot be read."""
    records = restored_records(home, hold)
    if records is None:
        return None
    return project_ownership(home, identity, records=records).attributable_qty


# ---------------------------------------------------------------------------
# Does the venue agree with the restored records?
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Evidence:
    """What the records and the venue say now about one live arm.

    ``current`` is what the arm's journal attributes now, less the stop fills
    the venue reports that the journal has not taken off yet (as the tick
    computes it). ``own_stops`` are the arm's resting stops, told apart from
    the person's by coid (``None``: not read, no candle was read to derive
    the arm's coids from, or the venue could not tell).
    ``records_settled`` is False while any other hold of the tick stands on
    the arm's records (a sale the venue cannot link while the arm holds
    something, a fill of a stop resolved without fill ids, a stop cancel,
    ambiguous history).
    ``unsettled`` are the unresolved intents that may be the arm's
    (:func:`unsettled_intents`), and ``orders_on_pair`` counts every order
    resting on the arm's pair at the venue. ``ticks_run_under_kill`` says
    that the kill switch is on and the venue's live ticks still run under it
    (:func:`_ticks_run_under_kill`). A recorded journal must verify before
    the account can agree, even if later records show a flat position.
    """

    current: Decimal
    venue_base: Decimal | None
    own_stops: tuple | None
    stop_on_pair: bool
    obligations_readable: bool
    unsettled: tuple[kb_obligations.Obligation, ...]
    records_settled: bool
    orders_on_pair: int = 0
    journal_ambiguous: bool = False
    ticks_run_under_kill: bool = False
    journal_recorded: bool = False


@dataclass(frozen=True)
class Judgement:
    """``code`` is the tick's ``intent_refused`` code for a disagreement (``None``: ``CODE_UNMATCHED``)."""

    agrees: bool
    expected: Decimal
    message: str
    code: str | None = None


def expected_qty(baseline: Decimal | None, current: Decimal) -> Decimal:
    """The position the venue must show for the arm.

    What the restored records say it holds (``baseline``), or less when the
    records have since taken a stop fill or a sale off it. A position the
    records gained since the restore other than by a settlement was recorded
    by this home, not restored, so it is not compared. When the restored
    records cannot be read (``None``), every record counts as restored.
    """
    return current if baseline is None else min(baseline, current)


def _remaining(order: Any) -> Decimal:
    qty = Decimal(str(order.qty))
    filled = getattr(order, "filled_qty", None)
    left = qty - (Decimal(str(filled)) if filled is not None else Decimal(0))
    return left if left > 0 else Decimal(0)


# The tick asks the venue and settles only while live ticks run on it (``live_gate.check_live_tick``):
# ``KRELLBOT_ENABLE_LIVE`` set, a build that runs live ticks, a live grant in force for every live arm on the venue,
# and no arm there behind the restore fence, because one refused arm stops the venue's whole tick. The fence stands
# until the restore's own kill switch is released. After that, a kill switch stops a held venue's ticks only where
# the fence comes back (``live_gate.restore_fence_engaged``); elsewhere they run under it and send no new buy
# (``Evidence.ticks_run_under_kill``). The restore's fence removes any grant before a live tick can run, unless the
# restore can neither record its progress nor remove the grant (``live_gate.engage_restore_fence``). The person can
# read these texts before then, so they say when, and name the grant only as something live ticks need.
_UNKNOWN_OUTCOME_MESSAGE = (
    "An order in the restored records has an unknown outcome. Krellbot never sends it again. When the kill switch "
    "is released and live ticks run on this exchange again (they need a live grant for this market), each live "
    "tick asks the exchange for that order's own record, and the comparison runs again once the exchange answers."
)
_UNKNOWN_OUTCOME_UNDER_KILL_MESSAGE = (
    "An order in the restored records has an unknown outcome. Krellbot never sends it again. The kill switch is on, "
    "but here it stops only new buys, so while live ticks run on this exchange (they need a live grant for this "
    "market), each live tick asks the exchange for that order's own record, and the comparison runs again once the "
    "exchange answers."
)


def _names_run(obligation: kb_obligations.Obligation) -> bool:
    """True when the intent records every field :func:`_may_be_theirs` matches, so it is the arm's own."""
    return None not in (obligation.venue, obligation.mode, obligation.pair, obligation.pack_id)


def _bought_message(buys: int, bought: str, *, named: bool) -> str:
    """What the venue's own records say the restored buys of :func:`filled_buy` filled.

    ``named``: every buy records which run sent it (:func:`_names_run`);
    otherwise they may be this run's.
    """
    if buys == 1:
        which = "this run's buy" if named else "a buy that may be this run's"
        return f"The exchange has answered: {which}, not yet settled in the restored records, filled {bought}."
    which = f"this run's {buys} buys" if named else f"{buys} buys that may be this run's"
    return f"The exchange has answered: {which}, not yet settled in the restored records, filled {bought} in all."


def _settling_message(buys: int, bought: str, *, named: bool, under_kill: bool = False) -> str:
    """The buys filled and a stop rests on the pair: the tick settles them, then compares.

    ``under_kill``: the kill switch is on and the venue's live ticks run under it.
    """
    when = (
        "A stop rests on this market now. The kill switch is on, but here it stops only new buys, so while live "
        "ticks run on this exchange (they need a live grant for this market),"
        if under_kill
        else "A stop rests on this market now, so when the kill switch is released and live ticks run on this "
        "exchange again (they need a live grant for this market),"
    )
    if buys == 1:
        rest = (
            f"{when} the next live tick settles the buy from the exchange's record. Krellbot never sends it again, "
            "and the comparison runs again once it is settled."
        )
    else:
        rest = (
            f"{when} the next live tick settles the buys from the exchange's records. Krellbot never sends them "
            "again, and the comparison runs again once they are settled."
        )
    return f"{_bought_message(buys, bought, named=named)} {rest}"


def _unprotected_message(buys: int, bought: str, account: str, others: int, *, named: bool) -> str:
    """Restored buys filled, and no stop rests on the pair: nothing from Krellbot protects what they bought."""
    if others == 0:
        now = f"Now the account holds {account}, and no stop from this run or any other order rests on this market."
    else:
        orders = "the other order" if others == 1 else f"the {others} other orders"
        now = (
            f"Now the account holds {account}, no stop from this run rests on this market, and Krellbot leaves "
            f"{orders} there alone."
        )
    the_buys = "the buy" if buys == 1 else "the buys"
    return " ".join(
        (
            _bought_message(buys, bought, named=named),
            now,
            (
                f"Krellbot does not place a stop or sell for this run, and never sends {the_buys} again: the "
                f"restored records cannot show these {bought} are still this run's, because another copy of this "
                "home may have traded after the backup."
            ),
            f"So nothing from Krellbot protects these {bought}.",
            (
                "You can place a stop or sell at the exchange yourself, and Krellbot leaves those orders alone "
                "while this run is held."
            ),
            (
                "This run's buys, sales and stop changes stay held, the account and records cannot be confirmed, "
                "and the hold does not clear by itself."
            ),
        )
    )


def judge(baseline: Decimal | None, evidence: Evidence) -> Judgement:
    """Whether the venue's answer agrees with the restored records for one arm.

    Every branch the answer cannot decide disagrees, so the arm holds. While
    an unresolved intent may be the arm's, the records are not compared:
    either the venue has not given its outcome yet, or every one is a buy the
    venue's own record says filled (:func:`filled_buy`). Such a buy is
    settled once a stop rests on its pair; while none does, the hold places
    no stop for it, so nothing from Krellbot protects what it bought
    (``CODE_UNPROTECTED``).
    """
    expected = expected_qty(baseline, evidence.current)
    held = _amount(expected)

    def no(message: str) -> Judgement:
        return Judgement(False, expected, message)

    if not evidence.obligations_readable:
        return no("Krellbot cannot read its own order records right now, so it cannot compare them with the exchange.")
    if evidence.unsettled:
        buys = [o for o in evidence.unsettled if filled_buy(o)]
        if len(buys) < len(evidence.unsettled):
            return no(
                _UNKNOWN_OUTCOME_UNDER_KILL_MESSAGE if evidence.ticks_run_under_kill else _UNKNOWN_OUTCOME_MESSAGE
            )
        bought = _amount(sum((o.observed_qty or Decimal(0) for o in buys), Decimal(0)))
        named = all(_names_run(o) for o in buys)
        if evidence.venue_base is None:
            return no("The exchange account could not be read.")
        if evidence.stop_on_pair:
            return no(_settling_message(len(buys), bought, named=named, under_kill=evidence.ticks_run_under_kill))
        return Judgement(
            False,
            expected,
            _unprotected_message(len(buys), bought, _amount(evidence.venue_base), evidence.orders_on_pair, named=named),
            CODE_UNPROTECTED,
        )
    if evidence.journal_ambiguous:
        from krellbot import run as kb_run

        # The alert says what any home's tick says of such a journal, not that the venue disagrees.
        return Judgement(
            False,
            expected,
            "Krellbot cannot determine this run's position from the journal. Check the journal before confirming.",
            kb_run.OWNERSHIP_AMBIGUOUS,
        )
    if evidence.journal_recorded and baseline is None:
        # A readable later settlement is not proof of the saved position.
        return no("Krellbot cannot verify the saved journal. Check the backup before confirming this run.")
    if not evidence.records_settled:
        return no("Krellbot is still checking a sale or a stop of this run against the exchange's records.")
    if evidence.venue_base is None:
        return no("The exchange account could not be read.")
    if expected > 0:
        if evidence.venue_base < expected:
            return no(
                f"The restored records say this run holds {held}, but the account holds only "
                f"{_amount(evidence.venue_base)}."
            )
        if evidence.own_stops is None:
            return no(
                "Krellbot could not tell this run's stop at the exchange apart from other orders, so it cannot "
                "check this run's position yet."
            )
        covered = sum((_remaining(o) for o in evidence.own_stops), Decimal(0))
        if not evidence.own_stops:
            return no(f"The restored records say this run holds {held}, but no stop of this run rests at the exchange.")
        if covered != expected:
            return no(
                f"This run's stop at the exchange covers {_amount(covered)}, but the restored records say it "
                f"holds {held}."
            )
        return Judgement(
            True, expected, f"The exchange shows this run's position of {held} and its stop, as the records say."
        )
    if evidence.own_stops is None and evidence.stop_on_pair:
        return no("A stop rests on this pair, and Krellbot could not tell whether it is this run's.")
    if evidence.own_stops:
        return no(
            "The restored records say this run holds nothing, but a stop of this run still rests at the exchange."
        )
    return Judgement(
        True,
        expected,
        "The restored records say this run holds nothing, and no stop of this run rests at the exchange.",
    )


def _stop_on_pair(orders: Iterable[Any], pair: str) -> bool:
    return any(getattr(o, "pair", None) == pair and getattr(o, "stop_price", None) is not None for o in orders)


def _read_own_stops(venue_obj: Any, pair: str, own: Callable[[], set[str]] | None) -> tuple | None:
    """The arm's resting stops; ``None`` when they cannot be told from the person's.

    ``own`` gives the arm's order coids (``run._own_order_coids``); ``None``
    when they are not all known (no candle was read to derive them from).
    """
    if own is None:
        return None
    reader = getattr(venue_obj, "own_stops", None)
    if not callable(reader):
        return None
    try:
        return tuple(reader(pair, own()))
    except _VENUE_ERRORS:
        return None


# ---------------------------------------------------------------------------
# The tick
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ArmHold:
    """What a venue's restore hold lets one live arm do on this tick.

    ``refusal`` is the judgement's own ``intent_refused`` code, when it has one.
    """

    state: str
    message: str
    refusal: str | None = None

    @property
    def code(self) -> str:
        return self.refusal or REFUSAL_CODES[self.state]

    @property
    def holds_exits(self) -> bool:
        """True when exits, stop repair and the stop raise hold too, not only entries."""
        return self.state != UNCONFIRMED


_UNCONFIRMED_MESSAGE = (
    "The exchange agrees with the restored records, so this run's sales and stops run. "
    "New buys wait until you confirm the restored home in Operations."
)


def tick_hold(
    home: Path,
    hold: live_gate.RestoreHold,
    armed: kb_config.ArmedPack,
    *,
    venue_obj: Any,
    current: Decimal,
    venue_base: Decimal,
    snap_orders: list,
    own: Callable[[], set[str]] | None,
    view: kb_obligations.ObligationsView,
    records_settled: bool,
    now: float,
    journal_ambiguous: bool = False,
) -> ArmHold:
    """Decide what ``hold`` lets the live arm ``armed`` do; the caller holds the venue's tick lock.

    An arm the venue already agreed with is not compared again. Otherwise the
    venue's answer is judged; when it agrees, ``agreed_at`` is recorded (a
    record that cannot be written leaves the arm held, and the next tick
    checks again). An unreadable hold is never compared or rewritten.
    ``own`` gives the arm's order coids from this tick's candles; ``None``
    when the tick read no candle, so the arm's stops are not all known.
    """
    if hold.unreadable:
        return ArmHold(
            UNREADABLE,
            "The record of this home's restore cannot be read, so this run's buys, sales and stop changes "
            "hold until you confirm the restored home in Operations.",
        )
    if hold.agreed_at(armed.pack_id, armed.pair) is not None:
        return ArmHold(UNCONFIRMED, _UNCONFIRMED_MESSAGE)
    identity = _identity(armed)
    unsettled = unsettled_intents(view, identity)
    readable = unsettled is not None
    needs_stops = readable and not unsettled and records_settled
    verdict = judge(
        restored_baseline(home, hold, identity),
        Evidence(
            current=current,
            venue_base=venue_base,
            own_stops=_read_own_stops(venue_obj, armed.pair, own) if needs_stops else None,
            stop_on_pair=_stop_on_pair(snap_orders, armed.pair),
            obligations_readable=readable,
            journal_recorded=hold.journal is not None,
            unsettled=unsettled or (),
            journal_ambiguous=journal_ambiguous,
            records_settled=records_settled,
            orders_on_pair=sum(1 for o in snap_orders if getattr(o, "pair", None) == armed.pair),
            # This tick passed the gate, so a kill switch on now is one the venue's live ticks run under.
            ticks_run_under_kill=live_gate.kill_state(home).engaged,
        ),
    )
    if not verdict.agrees:
        return ArmHold(UNMATCHED, verdict.message, verdict.code)
    try:
        _record_agreement(home, armed, now=int(now))
    except OSError:
        return ArmHold(
            UNMATCHED,
            "The exchange agrees with the restored records, but Krellbot could not record it; it checks again next tick.",
        )
    return ArmHold(UNCONFIRMED, _UNCONFIRMED_MESSAGE)


def _record_agreement(home: Path, armed: kb_config.ArmedPack, *, now: int) -> None:
    """Record that the venue agreed with ``armed``'s records. ``OSError`` when it cannot be."""
    hold = live_gate.restore_hold(home, armed.venue)
    if hold is None:
        return  # confirmed meanwhile: nothing holds the arm any more
    if hold.unreadable:
        raise OSError("the restore hold cannot be read")
    if hold.agreed_at(armed.pack_id, armed.pair) is not None:
        return
    agreed = (*hold.agreed, live_gate.AgreedArm(armed.pack_id, armed.pair, now))
    live_gate.write_restore_hold(home, replace(hold, agreed=agreed))


def close_refused(home: Path, armed: kb_config.ArmedPack) -> bool:
    """True when the restore hold refuses a close of the live arm ``armed``.

    A close sells what the arm owns, so it waits like the tick's exit: until
    the venue agreed with the arm's records.
    """
    if armed.mode != "live":
        return False
    hold = live_gate.restore_hold(home, armed.venue)
    if hold is None:
        return False
    return hold.unreadable or hold.agreed_at(armed.pack_id, armed.pair) is None


# ---------------------------------------------------------------------------
# What the person reads, and confirms
# ---------------------------------------------------------------------------


def _blocked(home: Path, venue: str) -> tuple[str, str] | None:
    """Why this build may not read or confirm a live venue, as (code, message); ``None`` when it may."""
    guard = live_marker.guard(home)
    if guard.blocked:
        return live_gate.CODE_LIVE_READ_ONLY, guard.message(venue)
    if release_policy.paper_only_release_active():
        return live_gate.CODE_PAPER_ONLY_RELEASE, release_policy.paper_only_message()
    return None


def _pack_label(home: Path, armed: kb_config.ArmedPack) -> str:
    from krellbot import run as kb_run

    label = kb_run.armed_pack_dict(home, armed).get("label")
    return label if isinstance(label, str) and label.strip() else armed.pack_id


def _ticks_run_under_kill(home: Path, venue: str, arms: Iterable[kb_config.ArmedPack]) -> bool:
    """True when the kill switch is on and ``venue``'s live ticks still run under it.

    They do unless an arm of the venue is behind the restore fence: then
    ``live_gate.check_live_tick`` refuses it with ``kill_switch_engaged``,
    and one refused arm stops the venue's whole tick.
    """
    if not live_gate.kill_state(home).engaged:
        return False
    for armed in arms:
        gate = live_gate.check_live_tick(home, venue=venue, pair=armed.pair, entries_paused=armed.entries_paused)
        if not gate.ok and gate.code == live_gate.CODE_KILL_SWITCH:
            return False
    return True


def _token(block: dict) -> str:
    material = {
        "venue": block["venue"],
        "record_readable": block["record_readable"],
        "key_source": block["account"]["key_source"],
        "account_available": block["account"]["available"],
        "can_confirm": block["can_confirm"],
        "arms": [{k: row[k] for k in ("pack_id", "pair", "agrees", "restored", "venue")} for row in block["arms"]],
    }
    return hashlib.sha256(json.dumps(material, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


CandleReader = Callable[[str, str], Any]


def tick_reader(home: Path, venue: str) -> CandleReader:
    """The candle reader the live tick and Close use for ``venue``'s live arms (``cli._build_fetch_reader``)."""
    from krellbot import cli as kb_cli

    arms = [a for a in kb_config.load_config(home).armed if a.venue == venue and a.mode == "live"]
    return kb_cli._build_fetch_reader(arms, fetch=kb_cli._default_fetch, transport=kb_cli._default_transport())


def _candles(armed: kb_config.ArmedPack, reader: CandleReader | None) -> list:
    if reader is None:
        return []
    try:
        return list(reader(armed.venue, armed.pair) or [])
    except _VENUE_ERRORS:
        return []


def _balance_assets(armed: kb_config.ArmedPack, balances: dict) -> tuple[str, str]:
    from krellbot import run as kb_run

    split = kb_run._base_quote(armed.pair)
    if armed.venue == "kraken":
        from krellbot.venues.kraken import balance_assets

        return balance_assets(armed.pair, split, balances)
    return split


def _arm_row(
    home: Path,
    armed: kb_config.ArmedPack,
    hold: live_gate.RestoreHold,
    *,
    venue_obj: Any,
    reader: CandleReader | None,
    snap: Any,
    view: kb_obligations.ObligationsView,
    blocked: str | None,
    ticks_run_under_kill: bool = False,
) -> dict:
    """One live arm's restored records beside what the venue reports now."""
    from krellbot import run as kb_run

    identity = _identity(armed)
    baseline = restored_baseline(home, hold, identity)
    ownership = project_ownership(home, identity)
    base_asset = kb_run._base_quote(armed.pair)[0]
    unsettled = unsettled_intents(view, identity)
    unknown_qty = ownership.ambiguous or (hold.journal is not None and baseline is None)
    restored_qty = None if unknown_qty else _amount(expected_qty(baseline, ownership.attributable_qty))
    row: dict = {
        "pack_id": armed.pack_id,
        "pair": armed.pair,
        "base": base_asset,
        "label": _pack_label(home, armed),
        "agrees": False,
        "message": "",
        # What the restored records hold, the stop cover they need at the venue, and how many of
        # the run's orders the venue has not given an outcome for (:func:`unknown_count`).
        "restored": {"position": restored_qty, "stop_qty": restored_qty, "unknown_orders": unknown_count(unsettled)},
        "venue": {"position": None, "stops": None, "other_orders": None},
    }
    if blocked is not None:
        row["message"] = "Krellbot does not read the exchange for this run in this build."
        return row
    if snap is None:
        row["message"] = "The exchange account could not be read, so these records cannot be compared with it yet."
        return row
    balances = kb_run._snapshot_balances(snap)
    key, _quote = _balance_assets(armed, balances)
    row["base"] = key
    candles = _candles(armed, reader)
    venue_base = balances.get(key, Decimal(0)) + kb_run._held_by_own_stops(
        venue_obj, snap, home, armed, armed.venue, identity, candles, view
    )
    resolved = kb_run._stop_orders_for(venue_obj, kb_run._snapshot_orders(snap), armed.pair)
    if resolved is None:
        row["message"] = "The exchange could not say which market a stop rests on, so this run cannot be compared yet."
        return row
    orders = [o for o in resolved if getattr(o, "pair", None) == armed.pair]
    arm_fills, unresolved_sells = kb_run._fills_named_as(venue_obj, list(snap.recent_fills or []), armed.pair)
    pending = sum((Decimal(r["qty"]) for r in kb_run._stop_fill_rows(home, identity, arm_fills)), Decimal(0))
    current = max(ownership.attributable_qty - pending, Decimal(0))
    records_settled = not (
        ownership.ambiguous
        or kb_run._stop_cancel_pending(home, identity)
        or (bool(unresolved_sells) and current > 0)
        # As the tick holds them: a sale the venue cannot link only while the run holds something
        # (``run._hold_unlinked_sells``), a fill of a stop an operator resolved without fill ids at any
        # position (``run._hold_asserted_stop_fills``).
        or (current > 0 and kb_run._unrecorded_unlinked_sell(home, identity, arm_fills))
        or kb_run._unrecorded_unlinked_sell(home, identity, kb_run._asserted_stop_fills(home, identity, arm_fills))
    )
    readable = unsettled is not None
    own_stops = None
    if readable and not unsettled and records_settled:
        own_fn = functools.partial(kb_run._own_order_coids, home, armed, armed.venue, identity, candles, view)
        own_stops = _read_own_stops(venue_obj, armed.pair, own_fn if candles else None)
    verdict = judge(
        baseline,
        Evidence(
            current=current,
            venue_base=venue_base,
            own_stops=own_stops,
            stop_on_pair=_stop_on_pair(orders, armed.pair),
            obligations_readable=readable,
            journal_recorded=hold.journal is not None,
            unsettled=unsettled or (),
            records_settled=records_settled,
            journal_ambiguous=ownership.ambiguous,
            orders_on_pair=len(orders),
            ticks_run_under_kill=ticks_run_under_kill,
        ),
    )
    if verdict.code == CODE_UNPROTECTED:
        # No stop rests on the pair at all, so none is this run's: every order there is another's.
        own_stops = ()
    own_ids = {getattr(o, "id", None) for o in own_stops or ()}
    row["agrees"] = verdict.agrees
    row["message"] = verdict.message
    row["restored"]["position"] = row["restored"]["stop_qty"] = None if unknown_qty else _amount(verdict.expected)
    row["venue"] = {
        "position": _amount(venue_base),
        "stops": None
        if own_stops is None
        else [
            {"qty": _amount(_remaining(o)), "stop_price": _amount(o.stop_price) if o.stop_price is not None else None}
            for o in own_stops
        ],
        "other_orders": None if own_stops is None else sum(1 for o in orders if getattr(o, "id", None) not in own_ids),
    }
    return row


def comparison(
    home: Path,
    venue: str,
    *,
    venue_obj: Any,
    reader: CandleReader | None,
    key_source: str | None = None,
    account_message: str | None = None,
) -> dict | None:
    """The restored records of ``venue``'s live arms beside what the venue reports now.

    ``None`` when the venue is not held. Only reads: ``venue_obj`` is asked
    for a snapshot and each arm's own stops, and ``reader`` (the tick's own,
    :func:`tick_reader`) for each arm's candles, from which the tick derives
    the coids that tell the arm's stops from the person's. With no candle
    they are not all known, so an arm whose answer depends on them does not
    agree. While this build cannot manage the home's live state, or is
    paper-only, nothing is read at all and nothing can be confirmed.
    Nothing can be confirmed either when the comparison cannot cover every
    live run on the venue: the config does not read entry by entry
    (``live_gate._config_arms``), so a run it hides could be one, or no
    live run on the venue is saved, so there is nothing to compare.
    ``confirm_token`` names exactly what was shown. Every sentence for the
    person is under a ``label`` or ``message`` key.
    """
    return _comparison(
        home,
        venue,
        venue_obj=venue_obj,
        reader=reader,
        key_source=key_source,
        account_message=account_message,
    )[0]


def _comparison(
    home: Path,
    venue: str,
    *,
    venue_obj: Any,
    reader: CandleReader | None,
    key_source: str | None = None,
    account_message: str | None = None,
) -> tuple[dict | None, str | None]:
    """:func:`comparison`, and why it cannot cover every live run on the venue (``None`` when it can)."""
    home = Path(home)
    hold = live_gate.restore_hold(home, venue)
    if hold is None:
        return None, None
    from krellbot import run as kb_run

    label = venue_label(venue)
    every = live_gate._config_arms(home)
    saved = every if every is not None else kb_config.load_config(home).armed
    arms = [a for a in saved if a.venue == venue and a.mode == "live"]
    if every is None:
        uncovered: str | None = (
            f"Krellbot cannot read every run saved in this home, so it cannot compare each live run on {label} "
            "with the exchange."
        )
    elif not arms:
        uncovered = f"No live run on {label} is saved in this home, so there is nothing to compare with the exchange."
    else:
        uncovered = None
    blocked = _blocked(home, venue)
    snap = None
    if blocked is None and venue_obj is not None:
        try:
            snap = venue_obj.snapshot()
        except _VENUE_ERRORS:
            snap = None
    view = kb_obligations.read_obligations(home)
    under_kill = blocked is None and _ticks_run_under_kill(home, venue, arms)
    rows = [
        _arm_row(
            home,
            armed,
            hold,
            venue_obj=venue_obj,
            reader=reader,
            snap=snap,
            view=view,
            blocked=blocked and blocked[1],
            ticks_run_under_kill=under_kill,
        )
        for armed in arms
    ]
    balances: list[dict] = []
    if snap is not None:
        held = kb_run._snapshot_balances(snap)
        assets = sorted({asset for a in arms for asset in _balance_assets(a, held) if asset})
        balances = [{"asset": asset, "amount": _amount(held.get(asset, Decimal(0)))} for asset in assets]
    available = snap is not None
    if blocked is not None:
        account_text = f"Krellbot does not read the {label} account in this build."
    elif not available:
        account_text = account_message or f"The {label} account could not be read."
    elif key_source in _KEY_SOURCE_WORDS:
        account_text = (
            f"Krellbot reads this account with the trade-only key {_KEY_SOURCE_WORDS[key_source]}. "
            f"Live runs on {label} use the same key."
        )
    else:
        account_text = account_message or f"Krellbot reads this account with the key live runs on {label} use."
    if balances and venue == "coinbase":
        account_text += " These balances are available funds. Each run also counts funds held by its own stops."
    can_confirm = blocked is None and available and uncovered is None and all(row["agrees"] for row in rows)
    if blocked is not None:
        message = blocked[1]
    elif every is None:
        message = (
            f"This home was restored from a backup. {uncovered} The restore cannot be confirmed until Krellbot "
            f"can read them all, and new live buys on {label} wait until then."
        )
    elif not arms:
        message = (
            f"This home was restored from a backup. {uncovered} The restore cannot be confirmed, and no live run "
            f"can be armed on {label} while it holds."
        )
    elif hold.unreadable:
        message = (
            f"This home was restored from a backup, and the record of what it restored cannot be read. Every live "
            f"run on {label} holds until you check the account and the records below and confirm them."
        )
    elif can_confirm:
        message = (
            f"This home was restored from a backup. The exchange agrees with the restored records. New live buys "
            f"on {label} start again once you confirm the account and the records below."
        )
    else:
        message = (
            f"This home was restored from a backup. New live buys on {label} wait until you confirm the account "
            "and the records below, and sales and stop changes wait until the exchange agrees with the records."
        )
    block = {
        "venue": venue,
        "label": label,
        "message": message,
        "record_readable": not hold.unreadable,
        "account": {
            "available": available,
            "key_source": key_source,
            "label": f"{label} account",
            "message": account_text,
            "balances": balances,
        },
        "arms": rows,
        "can_confirm": can_confirm,
    }
    block["confirm_token"] = _token(block)
    return block, uncovered


@dataclass(frozen=True)
class Account:
    """The venue account the live tick uses, opened for reading; ``venue_obj`` is ``None`` when it cannot be."""

    venue_obj: Any
    key_source: str | None
    message: str


def _key_source(venue: str) -> str:
    """Where ``secrets.get`` takes ``venue``'s key from, in the same order; never the key itself.

    A keyring that cannot be read raises, as ``secrets.get`` does.
    """
    import keyring

    from krellbot import secrets as kb_secrets

    ven = venue.upper()
    if os.environ.get(f"KRELLBOT_{ven}_KEY") is not None and os.environ.get(f"KRELLBOT_{ven}_SECRET") is not None:
        return "environment"
    service = kb_secrets._service(venue)
    if keyring.get_password(service, "key") is not None and keyring.get_password(service, "secret") is not None:
        return "keychain"
    return "key file"


def open_account(home: Path, venue: str, *, transport: Any = None) -> Account:
    """Open ``venue``'s account with the key the live tick uses (``secrets.get``), as the tick does.

    The key must be trade-only, as the tick requires. Messages never carry
    the key, the secret or an exception's text.
    """
    from keyring.errors import KeyringError

    from krellbot import secrets as kb_secrets
    from krellbot.venues.base import WithdrawCapableError

    label = venue_label(venue)
    if venue not in VENUE_LABELS:
        return Account(None, None, f"Krellbot cannot read a {label} account.")
    arms = [a for a in kb_config.load_config(home).armed if a.venue == venue and a.mode == "live"]
    try:
        api_key, api_secret = kb_secrets.get(venue)
        source = _key_source(venue)
    except (FileNotFoundError, ValueError, PermissionError, OSError, RuntimeError, KeyringError):
        return Account(
            None,
            None,
            f"No {label} key can be read on this computer, so the account cannot be read. "
            "Add the trade-only key in Settings.",
        )
    try:
        if venue == "kraken":
            from krellbot.venues import kraken

            venue_obj: Any = kraken.KrakenVenue(
                api_key, api_secret, transport or kraken.HttpTransport(), min_interval_ms=0, home=Path(home)
            )
        else:
            from krellbot.venues import coinbase

            venue_obj = coinbase.CoinbaseVenue(
                api_key, api_secret, transport or coinbase.HttpTransport(), product_id=arms[0].pair if arms else ""
            )
        perms = venue_obj.check_key()
    except WithdrawCapableError:
        return Account(
            None,
            source,
            f"{label} did not confirm this key as a trade-only key, so Krellbot does not read the account with it.",
        )
    except _VENUE_ERRORS:
        return Account(None, source, f"{label} did not answer for this key, so the account cannot be read right now.")
    if perms is None or perms.can_withdraw or not perms.can_trade:
        return Account(
            None,
            source,
            f"{label} did not confirm this key as a trade-only key, so Krellbot does not read the account with it.",
        )
    return Account(venue_obj, source, "")


def held_venues(home: Path) -> list[str]:
    """Every venue a restore hold names, readable or not."""
    home = Path(home)
    venues = {h.venue for h in live_gate.restore_holds(home)}
    venues |= {
        a.venue
        for a in kb_config.load_config(home).armed
        if a.mode == "live" and a.venue and live_gate.restore_hold(home, a.venue) is not None
    }
    return sorted(venues)


def read_view(home: Path, *, transport: Any = None) -> dict:
    """The comparison for every held venue (``{"venues": [...]}``); nothing is read when none is held."""
    home = Path(home)
    blocks = []
    for venue in held_venues(home):
        if _blocked(home, venue) is not None:
            block = comparison(home, venue, venue_obj=None, reader=None)
        else:
            account = open_account(home, venue, transport=transport)
            block = comparison(
                home,
                venue,
                venue_obj=account.venue_obj,
                reader=tick_reader(home, venue) if account.venue_obj is not None else None,
                key_source=account.key_source,
                account_message=account.message,
            )
        if block is not None:
            blocks.append(block)
    return {"venues": blocks}


def _utf8(text: str) -> bool:
    """True when UTF-8 can spell ``text``, as an answer that names it must.

    A JSON body can carry a lone surrogate; UTF-8 cannot.
    """
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


@dataclass(frozen=True)
class ConfirmResult:
    code: str
    ok: bool
    message: str

    def to_dict(self) -> dict[str, object]:
        return {
            "code": self.code,
            "ok": self.ok,
            "message": self.message,
            "effect": "changed" if self.ok else "refused",
        }


def confirm(
    home: Path,
    *,
    venue: object,
    token: object,
    venue_obj: Any,
    reader: CandleReader | None,
    key_source: str | None = None,
) -> ConfirmResult:
    """Confirm ``venue``'s restored home, exactly as the comparison named by ``token`` showed it.

    Under the venue's tick lock the venue and its candles are read again
    (:func:`comparison`); the comparison must be the one the person saw,
    cover every live run on the venue, and agree. Then the restore's
    entries pause is cleared on each live arm of the venue, and the hold is
    removed, both only while the config still reads entry by entry. The kill
    switch is left as it is. A failed hold removal can leave the pause
    cleared, but the hold still blocks entries.
    """
    if type(venue) is not str or not venue or not _utf8(venue) or type(token) is not str or not token:
        return ConfirmResult(CODE_BAD_INPUT, False, "The confirmation is not well formed. Nothing changed.")
    home = Path(home)
    blocked = _blocked(home, venue)
    if blocked is not None:
        return ConfirmResult(blocked[0], False, blocked[1])
    label = venue_label(venue)
    lock = TickLock(home, venue)
    if not lock.acquire():
        return ConfirmResult(
            CODE_TICK_RUNNING, False, f"A tick for {label} is running. Try again in a moment. Nothing changed."
        )
    try:
        block, uncovered = _comparison(home, venue, venue_obj=venue_obj, reader=reader, key_source=key_source)
        if block is None:
            return ConfirmResult(CODE_NOT_HELD, False, f"Nothing on {label} waits for confirmation.")
        if block["confirm_token"] != token:
            return ConfirmResult(
                CODE_CHANGED,
                False,
                "What the exchange reports changed since you looked. Read the comparison again before you "
                "confirm. Nothing changed.",
            )
        if uncovered is not None:
            return ConfirmResult(CODE_NOT_COMPARED, False, f"{uncovered} Nothing was confirmed.")
        if not block["can_confirm"]:
            return ConfirmResult(
                CODE_UNMATCHED,
                False,
                f"{label} does not agree with the restored records, so nothing was confirmed.",
            )
        with kb_config._paper_command_transaction(home) as acquired:
            if not acquired:
                return ConfirmResult(
                    CODE_CONFIG_BUSY, False, "Another change to the runs is being saved. Try again. Nothing changed."
                )
            if live_gate._config_arms(home) is None:
                # Changed since the comparison: a run the config now hides could be one it paused.
                return ConfirmResult(
                    CODE_NOT_COMPARED,
                    False,
                    f"Krellbot cannot read every run saved in this home, so it cannot compare each live run on "
                    f"{label} with the exchange. Nothing was confirmed.",
                )
            config = kb_config.load_config(home)
            paused = [a for a in config.armed if a.venue == venue and a.mode == "live" and a.entries_paused]
            for armed in paused:
                armed.entries_paused = False
            if paused:
                try:
                    kb_config.save_config(home, config)
                except OSError:  # ConfigConflict included: nothing was written
                    return ConfirmResult(CODE_NOT_SAVED, False, "The runs could not be saved. Nothing changed.")
        try:
            live_gate.clear_restore_hold(home, venue)
        except OSError:
            message = (
                "The restore's pause was cleared, but its hold could not be removed"
                if paused
                else "The restore hold could not be removed"
            )
            return ConfirmResult(CODE_NOT_SAVED, False, f"{message}, so new buys still wait. Confirm again.")
    finally:
        lock.release()
    tail = (
        " The kill switch is still on: new buys start once you release it."
        if live_gate.kill_state(home).engaged
        else ""
    )
    return ConfirmResult(CODE_CONFIRMED, True, f"Confirmed. The restore no longer holds live runs on {label}.{tail}")


def confirm_with_account(home: Path, *, venue: object, token: object, transport: Any = None) -> ConfirmResult:
    """Open the venue account and the candle reader the tick uses, then :func:`confirm` against them."""
    if type(venue) is not str or not venue or not _utf8(venue) or type(token) is not str or not token:
        return ConfirmResult(CODE_BAD_INPUT, False, "The confirmation is not well formed. Nothing changed.")
    home = Path(home)
    blocked = _blocked(home, venue)
    if blocked is not None:
        return ConfirmResult(blocked[0], False, blocked[1])
    if live_gate.restore_hold(home, venue) is None:
        return ConfirmResult(CODE_NOT_HELD, False, f"Nothing on {venue_label(venue)} waits for confirmation.")
    account = open_account(home, venue, transport=transport)
    if account.venue_obj is None:
        return ConfirmResult(CODE_ACCOUNT_UNAVAILABLE, False, f"{account.message} Nothing was confirmed.")
    return confirm(
        home,
        venue=venue,
        token=token,
        venue_obj=account.venue_obj,
        reader=tick_reader(home, venue),
        key_source=account.key_source,
    )
