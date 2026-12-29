"""Reconcile journal state with venue state for one trading identity.

A strategy's "owned" quantity is `min(base balance on the venue for the pair,
qty this identity's journal says it filled)`. Anything else is the user's
other holdings and is never touched.

Ownership identity is `(pack, venue, pair, mode)`. The same pack and pair
armed on two venues, or in paper and live, owns two separate inventories.
Pack version is not part of the identity: a position bought under 1.0.0 stays
manageable after the pack is re-armed at 1.1.0.

A journal record is attributed only when its identity is supported by what
the record itself durably says:

* ``venue`` (record) and ``pair`` (detail) are written by every engine tick.
* ``mode`` (detail) has been written since 2026-11-25. Paper ticks have also
  carried ``decision_trace_bars`` since 2026-09-28, and the engine writes that
  key only for paper arms, so it is positive evidence of paper mode.

A record for this pack that matches every dimension it does carry, but lacks
one, is *ambiguous*; so is any record with a quantity that is not a finite,
nonnegative number. Ambiguous history is never credited to the identity being
projected, and its identity is never inferred from what the rest of the
journal happens to contain. Readable decreases still count, and an unusable
decrease drops the bound to zero at that point, so uncertainty can only shrink
what the recorded history supports. A projection with ambiguity cannot
establish that the strategy is flat; the tick holds new entries for it and
does not let requested open-order quantity stand in for executed inventory.

The projection describes recorded history only. Fills the engine never
journaled (for example paper stop-outs, which tick records as
``stop_qty: "0"``) are outside it.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path

_INCREASE_KEY = "entry_qty"
_DECREASE_KEYS = ("exit_qty", "stop_qty")
# Written into tick detail only when ``armed.mode == "paper"`` (run.tick).
_PAPER_ONLY_TRACE_KEY = "decision_trace_bars"


@dataclass(frozen=True)
class OwnershipIdentity:
    """The trading identity a strategy position belongs to."""

    pack_id: str
    venue: str
    pair: str
    mode: str


@dataclass(frozen=True)
class OwnershipProjection:
    """What the recorded journal history establishes for one identity.

    ``attributable_qty`` is the quantity the recorded history supports
    without crediting anything uncertain; it is never negative. It is a bound
    over *recorded* history only: fills the engine never journaled are not
    in it. ``ambiguous_records`` counts records for this pack whose identity
    or quantities could not be established and that may belong to it.
    ``position_stop_qty`` is the ``stop_qty`` that established records took
    off since the bound was last zero: what the journal has already debited
    for the stops of the position held now (an identity holds one position
    at a time). A readable stop decrease from a record whose identity is not
    established lowers the bound but is not counted here, so it can only
    leave a stop's execution counted as not yet debited.
    """

    attributable_qty: Decimal
    ambiguous_records: int = 0
    position_stop_qty: Decimal = Decimal(0)

    @property
    def ambiguous(self) -> bool:
        return self.ambiguous_records > 0


def _journal_dir(home: Path) -> Path:
    return Path(home) / "journal"


def _tick_records(home: Path, *, include_gaps: bool = False):
    """Yield ticks in order. Only ownership needs a marker for lost evidence.

    A path that is a directory, or that is gone by the time it is opened,
    holds no record: it is skipped. A file that exists but cannot be read is
    one marker at its place.
    """
    for path in sorted(_journal_dir(home).glob("*.jsonl")):
        try:
            if path.is_dir():
                continue  # decided before the open: on Windows that raises PermissionError
            with path.open("rb") as stream:
                for line in stream:
                    try:
                        rec = json.loads(line.decode("utf-8"))
                    except UnicodeDecodeError:
                        if include_gaps:
                            yield None
                        continue
                    except (ValueError, RecursionError):
                        continue
                    if isinstance(rec, dict) and rec.get("kind") == "tick":
                        yield rec
        except FileNotFoundError:
            continue  # gone between the listing and the open
        except OSError:
            if include_gaps:
                yield None


def tick_records_in(text: str) -> Iterator[dict]:
    """The tick records in one journal file's text, in order; a line that is not one is skipped."""
    # Match binary iteration in _tick_records. A Unicode line separator can
    # be part of a JSON string, including in a record that debits an exit.
    for line in text.split("\n"):
        try:
            rec = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(rec, dict) and rec.get("kind") == "tick":
            yield rec


def _text(raw: object) -> str | None:
    if isinstance(raw, str) and raw.strip():
        return raw
    return None


def _record_mode(detail: dict) -> str | None:
    explicit = _text(detail.get("mode"))
    if explicit is not None:
        return explicit
    if _PAPER_ONLY_TRACE_KEY in detail:
        return "paper"
    return None


def _qty(detail: dict, key: str) -> Decimal | None:
    """Return a finite, nonnegative quantity; ``None`` when it is unusable.

    An absent field is zero. A present field that is not a finite,
    nonnegative number is unusable: its true value is unknown.
    """
    raw = detail.get(key)
    if raw is None:
        return Decimal(0)
    try:
        value = Decimal(str(raw))
    except (InvalidOperation, ValueError, TypeError):
        return None
    if not value.is_finite() or value < 0:
        return None
    return value


def project_ownership(
    home: Path, identity: OwnershipIdentity, *, records: Iterable[dict] | None = None
) -> OwnershipProjection:
    """Replay journal ticks for ``identity`` and bound what they establish.

    Records are replayed in journal order. Each quantity field is read on its
    own, so an unusable field never discards a readable one. ``records``, when
    given, are the tick records to replay instead of ``home``'s journal (a
    restored home's records, ``run.restored_home``).

    * Increases are credited only from records whose identity is established
      and whose ``entry_qty`` is usable.
    * Readable decreases always lower the bound, including from ambiguous
      records, so uncertainty can only shrink it.
    * An unusable decrease could have consumed everything held at that point,
      so the bound drops to zero there; later established entries still count.
    * The bound never goes below zero.

    ``position_stop_qty`` restarts from zero whenever the bound is zero.
    """
    bound = Decimal(0)
    position_stop = Decimal(0)
    ambiguous_records = 0
    expected = (identity.venue, identity.pair, identity.mode)
    for rec in _tick_records(home, include_gaps=True) if records is None else records:
        if rec is None:
            # An unknown exit could have consumed the entire position here.
            ambiguous_records += 1
            bound = position_stop = Decimal(0)
            continue
        if rec.get("pack") != identity.pack_id:
            continue
        detail = rec.get("detail")
        if not isinstance(detail, dict):
            continue
        increase = _qty(detail, _INCREASE_KEY)
        decreases = [_qty(detail, key) for key in _DECREASE_KEYS]
        quantities = [increase, *decreases]
        if all(q is not None and q == 0 for q in quantities):
            continue
        recorded = (_text(rec.get("venue")), _text(detail.get("pair")), _record_mode(detail))
        if any(value is not None and value != want for value, want in zip(recorded, expected, strict=True)):
            continue  # provably another identity
        established = None not in recorded
        if not established or None in quantities:
            ambiguous_records += 1
        if established and increase is not None:
            bound += increase
        if any(d is None for d in decreases):
            bound = Decimal(0)
        else:
            bound -= sum(decreases, Decimal(0))
        bound = max(bound, Decimal(0))
        stop = decreases[_DECREASE_KEYS.index("stop_qty")]
        if bound == 0:
            position_stop = Decimal(0)
        elif established and stop is not None:
            position_stop += stop
    return OwnershipProjection(
        attributable_qty=bound, ambiguous_records=ambiguous_records, position_stop_qty=position_stop
    )


def stop_fill_history(home: Path, identity: OwnershipIdentity) -> tuple[set[str], set[str]]:
    """Return the order coids ``identity`` journaled and the fill ids it accounted.

    Only records whose identity is established count. Order coids come from
    ``detail.entry_coid`` (the entry order, whose protective stop shares its
    coid on the paper venue, or a repaired stop's coid). Accounted fill ids
    come from ``detail.stop_fill_ids``, which the tick writes in the same
    record as the ``stop_qty`` they explain, so a fill is counted at most once.
    Fill ids are scoped to the identity because they are only unique per venue.
    """
    order_coids: set[str] = set()
    accounted: set[str] = set()
    expected = (identity.venue, identity.pair, identity.mode)
    for rec in _tick_records(home):
        if rec.get("pack") != identity.pack_id:
            continue
        detail = rec.get("detail")
        if not isinstance(detail, dict):
            continue
        recorded = (_text(rec.get("venue")), _text(detail.get("pair")), _record_mode(detail))
        if recorded != expected:
            continue
        coid = _text(detail.get("entry_coid"))
        if coid is not None:
            order_coids.add(coid)
        ids = detail.get("stop_fill_ids")
        if isinstance(ids, list):
            accounted.update(i for i in ids if isinstance(i, str) and i)
    return order_coids, accounted


@dataclass(frozen=True)
class JournalGaps:
    """Whether the journal's last unreadable line came before one identity's orders.

    A writer about to journal a quantity of an order asks ``began_after``.
    When that line was written before the order was placed, no unreadable
    line holds a record of the order, and the writer journals as usual.
    Otherwise one may hold a record that already journaled that quantity,
    so the writer waits until the line can be read again, or is gone.

    Two kinds of readable record after the last unreadable line show that
    it came first. One names the order and is no reconcile: the record of
    the tick that placed it (``entry_coid``), journaled before any reconcile
    of it, or of the Close that did (``close_coid``). A tick also names an
    entry that an earlier run sent on its bar and stopped before recording,
    but only when it finds no obligation of that entry open. The other is a
    tick's decision of a bar earlier than the order's (``bar_ts``, 0 when
    the tick decided none): a tick decides the latest closed bar its candles
    give, so it decided that bar before the order was placed, unless those
    candles went back to an earlier bar. For a paper receipt, a decision
    that already saw a waiting receipt or replayed an installment is not
    evidence of an earlier decision, regardless of its candle timestamp.

    Neither a reconcile nor a Close is
    a tick's decision of its bar (``run._already_journaled`` skips both),
    and a reconcile is no record of the first kind either: when a run stops
    between placing an order and journaling it, the order's first record is
    a reconcile, which may be the unreadable line. Nor is a record of the
    order's own bar, which a tick writes again when it decides that bar
    while the bar's record cannot be read. A readable record that names the
    order (``entry_coid``, ``resolved_coid``, ``close_coid`` or
    ``stop_order_coid``) before the last unreadable line shows that the
    order came first, whatever follows that line.

    ``credited`` are the orders a readable record after the last unreadable
    line credits (``entry_qty`` under ``entry_coid``): positions the journal
    records after that line.
    """

    unreadable: int = 0
    last_unreadable: int = -1
    first_named: dict[str, int] = field(default_factory=dict)
    placed: frozenset[str] = frozenset()
    decided_from: int | None = None
    receipt_decided_from: int | None = None
    credited: frozenset[str] = frozenset()

    def began_after(self, coid: str, bar_ts: int | None = None, *, receipt: bool = False) -> bool:
        """Whether ``coid``, placed on ``bar_ts`` when that is given, came after the last unreadable line.

        True with no unreadable line. Otherwise True only when a readable
        record after that line shows it and none before it names the order.
        """
        if not self.unreadable:
            return True
        named = self.first_named.get(coid)
        if named is not None and named < self.last_unreadable:
            return False
        if coid in self.placed:
            return True
        earlier = self.receipt_decided_from if receipt else self.decided_from
        return bool(bar_ts) and earlier is not None and earlier < bar_ts


_NAMING_KEYS = ("entry_coid", "resolved_coid", "close_coid", "stop_order_coid")
# The run's ``RECONCILED_REASON`` and ``CLOSE_REASON``: an outcome journaled
# after the fact and an operator's close, neither a tick's decision of its bar.
_RECONCILED_REASON = "reconciled"
_CLOSE_REASON = "close"


def journal_gaps(home: Path, identity: OwnershipIdentity) -> JournalGaps:
    """Locate the journal's unreadable lines and what ``identity``'s records after the last one show.

    See ``JournalGaps``. Only records whose identity is established count,
    as in ``stop_fill_history``. With no unreadable line nothing is held.
    """
    unreadable = 0
    last = -1
    first_named: dict[str, int] = {}
    placed: set[str] = set()
    decided: int | None = None
    receipt_decided: int | None = None
    last_credit: dict[str, int] = {}
    expected = (identity.venue, identity.pair, identity.mode)
    for index, rec in enumerate(_tick_records(home, include_gaps=True)):
        if rec is None:
            unreadable += 1
            last = index
            placed.clear()
            decided = receipt_decided = None
            continue
        if rec.get("pack") != identity.pack_id:
            continue
        detail = rec.get("detail")
        if not isinstance(detail, dict):
            continue
        recorded = (_text(rec.get("venue")), _text(detail.get("pair")), _record_mode(detail))
        if recorded != expected:
            continue
        reason = detail.get("reason")
        for key in _NAMING_KEYS:
            coid = _text(detail.get(key))
            if coid is None:
                continue
            first_named.setdefault(coid, index)
            if reason != _RECONCILED_REASON:
                placed.add(coid)
        stamp = rec.get("bar_ts")
        if reason not in (_RECONCILED_REASON, _CLOSE_REASON) and type(stamp) is int and stamp > 0:
            decided = stamp if decided is None else min(decided, stamp)
            # Older journals lack receipt_pending. An already-processed
            # installment also proves that this bar was a replay.
            installment = detail.get("installment")
            replay = isinstance(installment, dict) and installment.get("reason") == "already_processed"
            if not detail.get("receipt_pending") and not replay:
                receipt_decided = stamp if receipt_decided is None else min(receipt_decided, stamp)
        coid = _text(detail.get("entry_coid"))
        increase = _qty(detail, _INCREASE_KEY)
        if coid is not None and increase is not None and increase > 0:
            last_credit[coid] = index
    if not unreadable:
        return JournalGaps()
    return JournalGaps(
        unreadable=unreadable,
        last_unreadable=last,
        first_named=first_named,
        placed=frozenset(placed),
        decided_from=decided,
        receipt_decided_from=receipt_decided,
        credited=frozenset(coid for coid, index in last_credit.items() if index > last),
    )


def asserted_stop_coids(home: Path, identity: OwnershipIdentity) -> set[str]:
    """Return the stops of ``identity`` whose journaled quantity no fill id backs.

    A repaired stop's own record names it twice (``resolved_coid`` and
    ``entry_coid``). The record ``run._settle_by_operator`` writes for what
    an operator asserted beyond the stop's debited fills carries a positive
    ``stop_qty`` and no ``stop_fill_ids``: no fill tells which execution that
    quantity covers. What an operator asserted of a stop hold (execution of
    a cancelled stop that only its order record showed) names the stop as
    ``stop_order_coid`` the same way. A later fill naming such a stop may be
    one the assertion already counted, or a new one, so it is held for the
    operator instead of being debited. The journal is durable, so the answer
    survives a restart. Only records whose identity is established count, as
    in ``stop_fill_history``.
    """
    asserted: set[str] = set()
    expected = (identity.venue, identity.pair, identity.mode)
    for rec in _tick_records(home):
        if rec.get("pack") != identity.pack_id:
            continue
        detail = rec.get("detail")
        if not isinstance(detail, dict):
            continue
        recorded = (_text(rec.get("venue")), _text(detail.get("pair")), _record_mode(detail))
        if recorded != expected:
            continue
        held = _text(detail.get("stop_order_coid"))
        if held is not None:
            # What an operator asserted of a stop hold (``run.UNLISTED_STOP_KIND``)
            # names the stop the same way, with no fill id behind it.
            qty = _qty(detail, "stop_qty")
            if qty is not None and qty > 0 and not detail.get("stop_fill_ids") and detail.get("stop_fills") is None:
                asserted.add(held)
            continue
        coid = _text(detail.get("resolved_coid"))
        if coid is None or coid != _text(detail.get("entry_coid")):
            continue
        if detail.get("stop_fill_ids") or detail.get("stop_fills") is not None:
            continue
        qty = _qty(detail, "stop_qty")
        if qty is not None and qty > 0:
            asserted.add(coid)
    return asserted


def stop_fill_explained(home: Path, identity: OwnershipIdentity) -> dict[str, Decimal]:
    """Return, per stop order coid, the executed quantity the journal explains.

    A repaired stop's own record (``resolved_coid``) explains its
    ``stop_qty`` for that coid: the fills it debited by id, or what the
    operator asserted with no fill to name. A tick or a close off paper
    that debits stop fills lists them in ``detail.stop_fills`` as ``{"id",
    "coid", "qty"}``: the fill id, the order it names and its quantity. A
    paper tick lists only a repaired stop's. Each listed fill id counts once.

    This is compared with what the venue's order record says executed, only
    to tell whether that execution is explained; nothing is debited from it.
    Only records whose identity is established count, as in
    ``stop_fill_history``. A row that cannot be read explains nothing, so an
    unreadable record leaves the execution unexplained rather than covered.
    """
    explained: dict[str, Decimal] = {}
    seen: set[str] = set()
    expected = (identity.venue, identity.pair, identity.mode)
    for rec in _tick_records(home):
        if rec.get("pack") != identity.pack_id:
            continue
        detail = rec.get("detail")
        if not isinstance(detail, dict):
            continue
        recorded = (_text(rec.get("venue")), _text(detail.get("pair")), _record_mode(detail))
        if recorded != expected:
            continue
        rows = detail.get("stop_fills")
        if rows is None:
            coid = _text(detail.get("resolved_coid"))
            qty = _qty(detail, "stop_qty")
            if coid is not None and qty:
                explained[coid] = explained.get(coid, Decimal(0)) + qty
            continue
        if not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, dict):
                continue
            fill_id, coid, qty = _text(row.get("id")), _text(row.get("coid")), _qty(row, "qty")
            if fill_id is None or coid is None or qty is None or fill_id in seen:
                continue
            seen.add(fill_id)
            explained[coid] = explained.get(coid, Decimal(0)) + qty
    return explained


def reconcile_owned_qty(
    home: Path,
    identity: OwnershipIdentity,
    *,
    venue_owned_qty: Decimal,
) -> Decimal:
    """Return the canonical owned qty for ``identity``.

    The strategy owns `min(venue_owned_qty, attributable journal qty)`. Extra
    coins the user holds are not touched.
    """
    return min(venue_owned_qty, project_ownership(home, identity).attributable_qty)
