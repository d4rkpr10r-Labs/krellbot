"""Rebuild a paper arm's spot protections, after any restart, from its journal and the daily-loss ledger.

A trade closes where the tick recorded the arm owning nothing after a record
(``owned_qty_after``: what it owned, bounded by what the wallet holds). The
journal's quantities alone never close a trade, or keep one open: a record
that was lost, torn or written twice cannot hide a close the wallet shows, or
end a trade the wallet still holds. A record without that field (one
reconciled later) adds its quantities to the open trade, and the next record
that has it decides whether that trade closed. Each record's fee-inclusive
cash is the one the daily-loss ledger cached for it
(``daily_loss.cached_cash_flows``).

A close is clean when its trade bought what it sold and every record of it
was readable, priced and in date order. A sale, or a holding, with no buy on
record before it (a doubled sale, a lost entry) makes a trade that is never
clean. Any other close is unverified: it holds every configured rule for
that rule's ``lock_bars`` from the close, under ``closed_trade_unverified``,
and never joins a trade window (``domain.protections.assess``), so damage
neither clears the rules nor holds entries for good. A close is dated at the
bar of the record that shows it; a close no record dates yet, at the bar
being decided, and from the next tick on at the bar of that tick's record
(``_dates``). A store that cannot be read at all right now, the ledger or a
journal file, holds entries under ``protection_state_unreadable`` until it
can be read; nothing here rewrites either.
"""

import hashlib
import json
from decimal import Context, Decimal, localcontext

from krellbot.data.candles import TF_MS
from krellbot.domain.protections import UNREADABLE, Close, assess, unknown
from krellbot.run import daily_loss
from krellbot.run.reconcile import _journal_dir, _qty, _record_mode, _text

_QUANTITIES = ("entry_qty", "exit_qty", "stop_qty")


def paper_status(home, identity, pack, *, flows, starting_cash, bar_ms, owned, stop_qty, stop_fill_ids, fills, fee_bps):
    """The protection report of ``identity``'s paper arm on the bar that opens at ``bar_ms``.

    ``flows`` is the daily-loss ledger's cash by record after this tick's
    measure, or None when the ledger cannot be read. ``owned`` is what the
    tick owns before its own exit (an exit is counted from the next tick's
    read of its record). ``stop_qty`` is a stop sale the tick found that no
    record debits yet, made of the fills ``stop_fill_ids``.
    """
    if flows is None:
        return unknown(UNREADABLE)
    try:
        records = _priced_records(home, identity, flows)
    except (OSError, ValueError, RecursionError):  # Includes JSON nested beyond the decoder limit.
        return unknown(UNREADABLE)
    try:
        closed, unverified = _closes(
            identity,
            records,
            bar_ms=bar_ms,
            owned=owned,
            stop_qty=stop_qty,
            stop_fill_ids=stop_fill_ids,
            fills=fills,
            fee=Decimal(fee_bps) / Decimal(10_000),
        )
        return assess(
            pack["risk"]["protections"],
            closed,
            unverified=unverified,
            bar_ms=bar_ms,
            period_ms=TF_MS[pack["timeframe"]],
            capital=starting_cash,
        )
    except (ArithmeticError, KeyError, TypeError, ValueError):
        return unknown()


class _Trade:
    """One position from flat back to flat, as the records show it."""

    def __init__(self, *, sound: bool) -> None:
        self.bought = self.sold = self.net = Decimal(0)
        self.stopped = False
        self.sound = sound

    def add(self, cash: Decimal | None) -> None:
        if cash is None:
            self.sound = False
        else:
            self.net += cash


def _closes(identity, records, *, bar_ms, owned, stop_qty, stop_fill_ids, fills, fee):
    """The clean closes, and the times of the unverified ones, through this tick."""
    closed: list[Close] = []
    unverified: list[int] = []
    trade: _Trade | None = None
    # What the last anchored record showed the arm owning, moved by records reconciled since.
    position = Decimal(0)
    # Closes of the journal alone, dated by the next record that shows what the arm owned.
    undated = 0
    latest = 0  # No anchored record is dated before one ahead of it in the journal.

    def close(at: int, *, after_gap: bool = False) -> None:
        nonlocal trade, undated
        if trade.sound and trade.sold == trade.bought:
            closed.append(Close(at, trade.net, trade.stopped))
        elif after_gap:
            # The first intact record after a torn line can now survive.
            # Do not let it shorten the lock for an unverified close. Date
            # that close at the next position check, as before recovery.
            undated += 1
        else:
            unverified.append(at)
        trade = None

    def date(at: int) -> None:
        nonlocal undated
        unverified.extend([at] * undated)
        undated = 0

    with localcontext(Context(prec=60)):
        for (record, flow, after_gap), at in zip(records, _dates(records, bar_ms), strict=True):
            detail = record["detail"]
            entry, exited, stopped = (_qty(detail, name) for name in _QUANTITIES)
            anchored = "owned_qty_after" in detail
            after = _qty(detail, "owned_qty_after") if anchored else None
            # A record dated before one ahead of it is out of place (a clock set back across a month's file, a
            # lagging feed): the trade it lands in cannot be established, and nothing is dated before that record.
            doubtful = anchored and at < latest
            if anchored:
                latest = at = max(latest, at)
                date(at)
            if None in (entry, exited, stopped) or (anchored and after is None):
                # What this record did cannot be read: its trade's result cannot be established. All that is
                # left of it is what the tick owned after it, if that can be read.
                if trade is None:
                    trade = _Trade(sound=False)
                trade.sound = False
                if after is None:
                    continue
                entry = exited = stopped = Decimal(0)
            sales = exited + stopped
            if not anchored:
                if not entry and not sales:
                    continue
                if trade is not None and entry and position == 0:
                    # The open trade may have ended before this buy, at a time no record shows yet.
                    trade = None
                    undated += 1
                if trade is None:  # The arm owned nothing: a buy starts a trade, a sale sells what it never bought.
                    trade = _Trade(sound=True)
                trade.bought += entry
                trade.sold += sales
                trade.stopped |= stopped > 0
                trade.add(flow)
                # Never below nothing: what sold more than it owned stays sold more than it bought, and a buy
                # after it starts a new trade instead of balancing that one.
                position = max(position + entry - sales, Decimal(0))
                continue
            before = after - entry  # What the tick owned after this record's sales, before its buy.
            opens = entry > 0 and before <= 0  # This record's buy starts a new trade.
            if not opens:
                closing, opening = flow, Decimal(0)
            elif not sales:
                closing, opening = Decimal(0), flow
            else:
                # A stop and a new buy on one record, as before protections held a stopped bar's entry: the
                # buy's own cost is taken off the record's cash, from the wallet's fills of it.
                opening = None if flow is None else _buy_cost(identity, detail, entry, fills, fee)
                closing = None if opening is None else flow - opening
            if trade is None and (sales or before > 0):
                # Sold or owned with no buy on record: a doubled sale, or a lost entry the tick still holds.
                trade = _Trade(sound=False)
            if trade is not None:
                trade.sold += sales
                trade.stopped |= stopped > 0
                if not opens:
                    trade.bought += entry
                trade.add(closing)
                trade.sound &= not doubtful
                if before <= 0:
                    close(at, after_gap=after_gap)
            if opens:
                trade = _Trade(sound=not doubtful)
                trade.bought = entry
                trade.add(opening)
            position = after
        # This tick: a stop sale of the open trade that no record debits yet, then whether the tick owns anything.
        date(bar_ms)
        if trade is not None:
            if stop_qty:
                trade.sold += stop_qty
                trade.stopped = True
                with localcontext(daily_loss._CONTEXT):  # Priced as the ledger prices that record next tick.
                    pending = daily_loss._cash(
                        identity.pair, "sell", stop_qty, fills, set(), set(stop_fill_ids), lambda _: "", fee
                    )
                trade.add(pending)
            if owned == 0:
                close(bar_ms)
    return closed, unverified


def _buy_cost(identity, detail, entry, fills, fee):
    """The fee-inclusive cash of a record's buy, from the wallet's fills of its order; None without them."""
    with localcontext(daily_loss._CONTEXT):  # As the ledger priced it.
        coid = _text(detail.get("entry_coid")) or ""
        return daily_loss._cash(identity.pair, "buy", entry, fills, {coid}, set(), lambda _: "", fee, whole=True)


def _dates(records, bar_ms):
    """The bar each record dates a close at: the bar an anchored record was decided on.

    An anchored record that names no bar up to the one being decided (its
    ``bar_ts`` damaged) takes the bar of the next anchored record that does,
    or the bar being decided when none follows yet, so it is dated by the
    tick after it and never re-dated to every later bar. Only the anchored
    records' bars date anything: a reconciled record names its intent's bar,
    which can be far older than the time it was written.
    """
    dates = []
    following = bar_ms
    for record, _flow, _after_gap in reversed(records):
        stamp = record.get("bar_ts")
        if "owned_qty_after" in record["detail"] and type(stamp) is int and 0 < stamp <= bar_ms:
            following = stamp
        dates.append(following)
    dates.reverse()
    return dates


def _priced_records(home, identity, flows):
    """``identity``'s tick records in journal order, with cash and whether damage preceded the position check.

    The journal is read as ``reconcile._tick_records`` reads it, so a line
    that is not JSON (a torn write) is skipped, except that a file that
    cannot be read raises instead of being skipped. A record's cash is the
    ledger's under that record's key in ``daily_loss.attributed_records``,
    which reads the same lines in the same order: a record that is not that
    list's next one, and every record after it, has no price.
    """
    expected = (identity.venue, identity.pair, identity.mode)
    keyed = iter(daily_loss.attributed_records(home, identity))
    aligned = True
    gap = False
    out = []
    directory = _journal_dir(home)
    for path in sorted(directory.glob("*.jsonl")) if directory.is_dir() else []:
        # Only LF frames a journal record. Unicode separators are valid JSON string content.
        for line in path.read_bytes().decode("utf-8").split("\n"):
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                gap = True
                continue
            if not isinstance(record, dict) or record.get("kind") != "tick" or record.get("pack") != identity.pack_id:
                continue
            detail = record.get("detail")
            if not isinstance(detail, dict):
                continue
            if (_text(record.get("venue")), _text(detail.get("pair")), _record_mode(detail)) != expected:
                continue
            after_gap = gap
            if "owned_qty_after" in detail:
                gap = False
            if all(_qty(detail, name) == 0 for name in _QUANTITIES):
                out.append((record, Decimal(0), after_gap))
                continue
            key, twin = next(keyed, (None, None)) if aligned else (None, None)
            aligned = aligned and twin == record
            out.append((record, daily_loss._decimal(flows.get(key)) if aligned else None, after_gap))
    return out


def protection_ref(arm, rules):
    """A digest that binds a recorded protection receipt to one run and the rules it checked; None if it cannot.

    The run is what ``run._same_run`` compares (venue, pair, mode, pack, arm
    time and arm id), with the pack version and the rules themselves. A new
    run, or changed rules, never matches an earlier receipt. It is evidence
    for a read only: nothing decides on it.
    """
    fields = [arm.venue, arm.pair, arm.mode, arm.pack_id, arm.armed_at_ts, arm.arm_id, arm.pack_version, rules]
    try:
        text = json.dumps(fields, sort_keys=True, separators=(",", ":"))
    except (TypeError, ValueError, RecursionError):
        return None
    return hashlib.sha256(text.encode()).hexdigest()
