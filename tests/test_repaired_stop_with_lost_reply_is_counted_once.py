"""A repaired stop whose reply was lost is counted once, however it fills.

When a live arm's stop is re-placed and the reply is lost, the stop stays an
obligation. The journal takes off only fills that name the stop, by fill id,
once each: ``_resolve_obligations`` journals the fills its snapshot lists
under the stop's coid, and the tick journals any listed later. What the
venue's order record says the stop executed is never taken off; it is only
compared with what those fills explain (``stop_fill_explained``):

* the stop is retired only once its fills explain all its order record
  says executed;
* while they explain less (the fill is not listed yet, or left the venue's
  recent history unseen) or more (the fill is listed before the order record
  shows it), the tick holds the arm's entries, its exits, its stop repair and
  its stop raise, and cancels nothing, until the evidence agrees or the
  operator resolves the stop;
* a restart, a replayed bar and a repeated reconcile debit no fill twice;
* once the operator resolves the stop with a quantity no fill id backs, a
  fill naming it that is listed later (delayed, or new) is never debited:
  it is held for the operator, with the arm's entries, exits, stop repair and
  stop raise, through restarts, and taken off only as the operator says.

Nothing is sold of the external units. Both venues run on the fake exchanges
of ``test_live_missing_stop_is_replaced_not_sold`` (orders kept by txid or
order id, with fills that name their order), with the release gate patched
in-process (``live_capable_release``); ``PAPER_ONLY_RELEASE`` stays True in
source.
"""

from __future__ import annotations

import dataclasses
from decimal import Decimal
from urllib.parse import parse_qs, urlsplit

import pytest
from fakes.live_grant import write_grant

from krellbot import run
from krellbot.execution.obligations import read_obligations
from krellbot.run.reconcile import asserted_stop_coids
from krellbot.venues.base import OrderOutcome
from tests.test_live_missing_stop_is_replaced_not_sold import (
    EXTERNAL,
    KRAKEN_PAIR,
    H,
    _arm,
    _bar_record,
    _bars,
    _coid,
    _coinbase_fill,
    _CoinbaseLive,
    _identity,
    _kraken_trade,
    _KrakenExchange,
    _KrakenLive,
    _ledger,
    _owned,
    _records,
    _resolutions,
    _seed_owned,
    _tick,
    _unresolved,
)


@pytest.fixture(params=["kraken", "coinbase"])
def live(request, home, monkeypatch, live_capable_release):
    """A live arm owning its entry on the fake exchange, whose protective stop is missing."""
    monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "1")
    cls = {"kraken": _KrakenLive, "coinbase": _CoinbaseLive}[request.param]
    write_grant(home, venue=cls.venue, pair=cls.pair)
    _arm(home, venue=cls.venue, pair=cls.pair)
    _seed_owned(home, venue=cls.venue, pair=cls.pair, qty=cls.qty)
    return cls(home)


def _lose_the_stop_reply(live) -> str:
    """The tick on bar 3 re-places the arm's missing stop and loses the reply; returns the stop coid."""
    stop_coid = _coid(live.venue, live.pair, intent="stop", bar_ts=3 * H)
    live.exchange.stop_reply = "lose_ack"
    with pytest.raises(OSError):
        _tick(live, _bars("13"))
    live.exchange.stop_reply = "accept"
    assert _unresolved(live.home) == {stop_coid: "stop"}
    return stop_coid


def _execute_stop_part(live, qty: Decimal, *, fill_id: str) -> None:
    """The resting stop executes ``qty`` more; the venue lists one more fill naming it."""
    exchange = live.exchange
    if live.venue == "kraken":
        [(txid, row)] = [(t, r) for t, r in exchange.open_rows.items() if r["descr"]["ordertype"] == "stop-loss"]
        executed = Decimal(row["vol_exec"]) + qty
        done = executed == Decimal(row["vol"])
        updated = {**row, "vol_exec": format(executed, "f"), "status": "closed" if done else "open"}
        if done:
            del exchange.open_rows[txid]
            exchange.closed_rows[txid] = updated
        else:
            exchange.open_rows[txid] = updated
        exchange.trades[fill_id] = _kraken_trade(txid, qty)
        exchange.balances["SUI"] = str(Decimal(exchange.balances["SUI"]) - qty)
    else:
        [row] = [r for r in exchange.order_rows if r["status"] == "OPEN"]
        size = Decimal(row["order_configuration"]["stop_limit_stop_limit_gtc"]["base_size"])
        executed = Decimal(row["filled_size"]) + qty
        row.update(status="FILLED" if executed == size else "OPEN", filled_size=format(executed, "f"))
        exchange.fill_rows.append(_coinbase_fill(fill_id, row["order_id"], qty))
        exchange.balances["BTC"] -= qty


def _stop_rests(live) -> bool:
    """A stop of the arm still rests on the fake exchange."""
    if live.venue == "kraken":
        return any(r["descr"]["ordertype"] == "stop-loss" for r in live.exchange.open_rows.values())
    return any(
        r["status"] == "OPEN" and "stop_limit_stop_limit_gtc" in r["order_configuration"]
        for r in live.exchange.order_rows
    )


def _stop_qty_total(live) -> Decimal:
    return sum((Decimal(r.get("stop_qty") or "0") for r in _records(live.home)), Decimal(0))


def _debited_ids(live) -> list[str]:
    return [i for r in _records(live.home) for i in (r.get("stop_fill_ids") or [])]


def _fill_ids_naming(live, coid: str) -> set[str]:
    fills = live.make_venue().snapshot().recent_fills
    return {f.id for f in fills if f.side == "sell" and f.order_coid == coid}


def _assert_counted_once(live, stop_coid: str) -> None:
    assert _stop_qty_total(live) == live.qty, "the journal carries the stop quantity once"
    debited = _debited_ids(live)
    assert len(debited) == len(set(debited)), "no fill id is journaled twice"
    assert set(debited) == _fill_ids_naming(live, stop_coid)
    assert _owned(live) == 0
    assert live.sells() == []
    assert live.base_balance() == EXTERNAL, "the external units stay"
    assert live.stop_coids() == [stop_coid], "the stop was sent once"
    fills = live.make_venue().snapshot().recent_fills
    assert run._stop_fills_for(live.home, _identity(live), fills) == ([], Decimal(0))
    assert _unresolved(live.home) == {}
    assert not read_obligations(live.home).blocks_entries(venue=live.venue, mode="live")


def _venue_hiding(live, *hidden: str, between_reads=None):
    """A venue whose snapshots list none of the fills ``hidden``; ``between_reads`` runs before its second read."""
    venue = live.make_venue()
    real_snapshot = venue.snapshot
    reads: list[int] = []

    def snapshot():
        reads.append(1)
        if len(reads) == 2 and between_reads is not None:
            between_reads()
        truth = real_snapshot()
        return dataclasses.replace(truth, recent_fills=[f for f in truth.recent_fills if f.id not in hidden])

    venue.snapshot = snapshot
    return venue


def _venue_hiding_the_stops_fills(live, stop_coid: str):
    """A venue that lists no fill naming the stop: not yet, or no longer (it left the recent history)."""
    venue = live.make_venue()
    real_snapshot = venue.snapshot

    def snapshot():
        truth = real_snapshot()
        return dataclasses.replace(truth, recent_fills=[f for f in truth.recent_fills if f.order_coid != stop_coid])

    venue.snapshot = snapshot
    return venue


def _venue_whose_stop_record_lags(live, behind: Decimal):
    """A venue whose order record for the stop shows ``behind`` less executed than its listed fills do."""
    venue = live.make_venue()
    real_lookup = getattr(venue, "stop_outcome", None) or venue.order_outcome

    def stop_outcome(coid: str, *, pair: str) -> OrderOutcome:
        truth = real_lookup(coid, pair=pair)
        status = "open" if truth.status == "filled" else truth.status
        return dataclasses.replace(truth, status=status, filled_qty=truth.filled_qty - behind)

    venue.stop_outcome = stop_outcome
    return venue


@pytest.fixture
def raises(monkeypatch) -> list[Decimal]:
    """Each stop raise the tick asks the venue for."""
    calls: list[Decimal] = []
    real = run._raise_arm_stop

    def spy(venue_obj, home, identity, pair, stop_price):
        calls.append(stop_price)
        return real(venue_obj, home, identity, pair, stop_price)

    monkeypatch.setattr(run, "_raise_arm_stop", spy)
    return calls


def _assert_held(live, bars, stop_coid: str) -> None:
    """The tick on ``bars`` held the arm: no exit, no new stop, entries refused as ambiguous."""
    record = _bar_record(live.home, int(bars[-1].ts_ms))
    assert record["stops_unexplained"] == [stop_coid]
    assert record["intent_refused"] == run.OWNERSHIP_AMBIGUOUS
    assert live.sells() == []
    assert live.stop_coids() == [stop_coid], "the stop is not re-placed"
    assert _unresolved(live.home) == {stop_coid: "stop"}


# ---- the fills explain the execution -----------------------------------------------------


def test_a_stop_that_filled_before_the_next_tick_is_counted_once(live):
    stop_coid = _lose_the_stop_reply(live)
    live.execute_stop()

    assert _tick(live, _bars("13")) == 0  # a restart replays the bar
    assert _tick(live, _bars("13", "14")) == 0
    assert _tick(live, _bars("13", "14", "10")) == 0  # a bar the pack exits on

    [settled] = [r for r in _records(live.home) if r.get("resolved_coid") == stop_coid]
    assert Decimal(settled["stop_qty"]) == live.qty
    assert settled["entry_coid"] == stop_coid
    assert settled["stop_fill_ids"] == sorted(_fill_ids_naming(live, stop_coid))
    assert [(r["coid"], r["outcome"], Decimal(r["filled_qty"])) for r in _resolutions(live.home)] == [
        (stop_coid, "filled", live.qty)
    ]
    _assert_counted_once(live, stop_coid)


def test_the_settling_tick_debits_no_stop_fill_of_its_own(live):
    stop_coid = _lose_the_stop_reply(live)
    live.execute_stop()

    assert _tick(live, _bars("13", "14")) == 0

    tick_records = [r for r in _records(live.home) if r.get("reason") != run.RECONCILED_REASON]
    assert [r.get("stop_qty") for r in tick_records if r.get("stop_fill_ids")] == []
    assert sum((Decimal(r.get("stop_qty") or "0") for r in tick_records), Decimal(0)) == 0
    _assert_counted_once(live, stop_coid)


def test_a_stop_that_filled_partly_then_fully_across_ticks_is_counted_once(live):
    stop_coid = _lose_the_stop_reply(live)
    first = live.qty * 2 / 5
    _execute_stop_part(live, first, fill_id="FILL-PART-1")

    assert _tick(live, _bars("13", "14")) == 0  # debits the part that executed; the rest still rests
    assert _stop_qty_total(live) == first
    assert _owned(live) == live.qty - first
    assert "stops_unexplained" not in _bar_record(live.home, int(_bars("13", "14")[-1].ts_ms))

    _execute_stop_part(live, live.qty - first, fill_id="FILL-PART-2")
    assert _tick(live, _bars("13", "14", "15")) == 0
    assert _tick(live, _bars("13", "14", "15", "16")) == 0

    _assert_counted_once(live, stop_coid)


def test_a_stop_that_kept_filling_between_the_ticks_two_reads_is_counted_once(live):
    stop_coid = _lose_the_stop_reply(live)
    first = live.qty * 2 / 5
    _execute_stop_part(live, first, fill_id="FILL-PART-1")
    venue = live.make_venue()
    real_snapshot = venue.snapshot
    reads: list[int] = []

    def snapshot():
        reads.append(1)
        if len(reads) == 2:  # after the stop's order record was read with the first part only
            _execute_stop_part(live, live.qty - first, fill_id="FILL-PART-2")
        return real_snapshot()

    venue.snapshot = snapshot
    bars = _bars("13", "14")
    assert _tick(live, bars, venue) == 0
    assert _stop_qty_total(live) == live.qty, "the tick debited the second fill"
    record = _bar_record(live.home, int(bars[-1].ts_ms))
    assert record["stop_fill_ids"] == ["FILL-PART-2"]
    # The stop is still unsettled, so the tick names the order its fill executed.
    assert record["stop_fills"] == [{"id": "FILL-PART-2", "coid": stop_coid, "qty": str(live.qty - first)}]

    assert _tick(live, _bars("13", "14", "15")) == 0  # its order record now shows all of it: settled
    assert _tick(live, _bars("13", "14", "15", "16")) == 0

    _assert_counted_once(live, stop_coid)
    assert [(r["coid"], r["outcome"]) for r in _resolutions(live.home)] == [(stop_coid, "filled")]


def test_a_stop_that_rests_after_a_lost_reply_still_debits_its_later_fill_once(live):
    stop_coid = _lose_the_stop_reply(live)
    assert _tick(live, _bars("13")) == 0  # the venue shows it resting: settled ``open``
    live.execute_stop()

    assert _tick(live, _bars("13", "14")) == 0
    assert _tick(live, _bars("13", "14", "15")) == 0

    assert [(r["coid"], r["outcome"]) for r in _resolutions(live.home)] == [(stop_coid, "open")]
    _assert_counted_once(live, stop_coid)


# ---- the order record leads the fills ----------------------------------------------------


def test_a_part_executed_before_its_fill_is_listed_holds_the_exit_and_the_raise_and_keeps_the_stop(live, raises):
    stop_coid = _lose_the_stop_reply(live)
    first = live.qty * 2 / 5
    _execute_stop_part(live, first, fill_id="FILL-PART-1")
    held_balance = EXTERNAL + live.qty - first

    long_bars = _bars("13", "14")
    assert _tick(live, long_bars, _venue_hiding(live, "FILL-PART-1")) == 0
    _assert_held(live, long_bars, stop_coid)
    assert _stop_qty_total(live) == 0, "nothing is taken off by the order record's quantity"
    assert _owned(live) == live.qty

    exit_bars = _bars("13", "14", "10")
    assert _tick(live, exit_bars, _venue_hiding(live, "FILL-PART-1")) == 0
    assert _tick(live, exit_bars, _venue_hiding(live, "FILL-PART-1")) == 0  # a restart replays the bar
    _assert_held(live, exit_bars, stop_coid)
    assert _stop_rests(live), "the stop that rests is not cancelled"

    signal_bars = _bars("13", "14", "10", "15")  # the pack signals again, with a higher stop
    assert _tick(live, signal_bars, _venue_hiding(live, "FILL-PART-1")) == 0
    _assert_held(live, signal_bars, stop_coid)
    assert raises == [], "the stop is not amended from an execution no fill explains"
    assert _stop_rests(live)
    assert live.base_balance() == held_balance
    assert _stop_qty_total(live) == 0

    later = _bars("13", "14", "10", "15", "16")
    assert _tick(live, later) == 0  # FILL-PART-1 is listed at last
    assert _stop_qty_total(live) == first
    assert _debited_ids(live) == ["FILL-PART-1"]
    assert "stops_unexplained" not in _bar_record(live.home, int(later[-1].ts_ms))
    assert _stop_rests(live)

    _execute_stop_part(live, live.qty - first, fill_id="FILL-PART-2")
    assert _tick(live, _bars("13", "14", "10", "15", "16", "17")) == 0
    assert _tick(live, _bars("13", "14", "10", "15", "16", "17", "18")) == 0
    _assert_counted_once(live, stop_coid)


def test_a_stop_executed_in_full_before_its_fill_is_listed_re_places_no_stop_and_sells_nothing(live, raises):
    stop_coid = _lose_the_stop_reply(live)
    live.execute_stop()

    for closes in (("13", "14"), ("13", "14", "10"), ("13", "14", "10", "15")):  # long, exit, signal again
        bars = _bars(*closes)
        assert _tick(live, bars, _venue_hiding_the_stops_fills(live, stop_coid)) == 0
        _assert_held(live, bars, stop_coid)
    assert raises == []
    assert live.base_balance() == EXTERNAL
    assert _stop_qty_total(live) == 0

    # The fill is listed. Bars that do not cross the average again, so the
    # flat arm does not enter again.
    assert _tick(live, _bars("13", "14", "10", "15", "16")) == 0
    assert _tick(live, _bars("13", "14", "10", "15", "16", "17")) == 0
    _assert_counted_once(live, stop_coid)


def test_a_close_refuses_while_a_repaired_stops_execution_is_unexplained(live):
    stop_coid = _lose_the_stop_reply(live)
    first = live.qty * 2 / 5
    _execute_stop_part(live, first, fill_id="FILL-PART-1")
    assert _tick(live, _bars("13", "14"), _venue_hiding(live, "FILL-PART-1")) == 0

    result = run.close_position(
        venue=live.venue,
        pair=live.pair,
        confirmation=live.pair,
        open_venue=lambda _armed: (_venue_hiding(live, "FILL-PART-1"), lambda *_: _bars("13", "14")),
        home=live.home,
    )

    assert result.code == "obligation_open"
    assert live.sells() == []
    assert live.stop_coids() == [stop_coid]
    assert _stop_rests(live)


# ---- the fills lead the order record -----------------------------------------------------


def test_a_fill_listed_before_its_order_record_shows_it_holds_the_arm_until_the_record_catches_up(live, raises):
    stop_coid = _lose_the_stop_reply(live)
    first = live.qty * 2 / 5
    _execute_stop_part(live, first, fill_id="FILL-PART-1")

    long_bars = _bars("13", "14")
    assert _tick(live, long_bars, _venue_whose_stop_record_lags(live, first)) == 0
    assert _debited_ids(live) == ["FILL-PART-1"], "the listed fill is debited by its id"
    assert _stop_qty_total(live) == first
    _assert_held(live, long_bars, stop_coid)
    assert raises == []

    exit_bars = _bars("13", "14", "10")
    assert _tick(live, exit_bars, _venue_whose_stop_record_lags(live, first)) == 0
    _assert_held(live, exit_bars, stop_coid)
    assert _stop_rests(live)
    assert live.base_balance() == EXTERNAL + live.qty - first
    assert _stop_qty_total(live) == first, "the fill is not debited again"

    later = _bars("13", "14", "10", "15")
    assert _tick(live, later) == 0  # the order record catches up
    assert "stops_unexplained" not in _bar_record(live.home, int(later[-1].ts_ms))
    assert _stop_qty_total(live) == first
    assert raises, "explained again, the stop follows the strategy"

    _execute_stop_part(live, live.qty - first, fill_id="FILL-PART-2")
    assert _tick(live, _bars("13", "14", "10", "15", "16")) == 0
    assert _tick(live, _bars("13", "14", "10", "15", "16", "17")) == 0
    _assert_counted_once(live, stop_coid)


@pytest.mark.parametrize(
    "record",
    [
        OrderOutcome(status="unknown"),  # the lookup cannot establish anything
        OrderOutcome(status="absent", authoritative=True),  # the venue says no such order
    ],
    ids=["unknown", "absent"],
)
def test_a_fill_naming_the_stop_while_its_order_record_says_otherwise_holds_the_arm(live, raises, record):
    stop_coid = _lose_the_stop_reply(live)
    live.execute_stop()

    for closes in (("13", "14"), ("13", "14", "10"), ("13", "14", "10", "15")):  # long, exit, signal again
        bars = _bars(*closes)
        venue = live.make_venue()
        venue.stop_outcome = lambda _coid, *, pair, _record=record: _record
        assert _tick(live, bars, venue) == 0
        _assert_held(live, bars, stop_coid)
    assert raises == []
    assert _stop_qty_total(live) == 0, "no record names the stop as this arm's order, so its fill is not debited"
    assert live.base_balance() == EXTERNAL

    assert _tick(live, _bars("13", "14", "10", "15", "16")) == 0  # the order record agrees again
    assert _tick(live, _bars("13", "14", "10", "15", "16", "17")) == 0
    _assert_counted_once(live, stop_coid)


# ---- recent history rolls over -----------------------------------------------------------


def test_a_fill_that_left_recent_history_after_it_was_debited_is_not_needed_again(live):
    stop_coid = _lose_the_stop_reply(live)
    first = live.qty * 2 / 5
    _execute_stop_part(live, first, fill_id="FILL-PART-1")
    assert _tick(live, _bars("13", "14")) == 0
    assert _debited_ids(live) == ["FILL-PART-1"]

    _execute_stop_part(live, live.qty - first, fill_id="FILL-PART-2")
    for closes in (("13", "14", "15"), ("13", "14", "15"), ("13", "14", "15", "16")):  # with a restart
        bars = _bars(*closes)
        assert _tick(live, bars, _venue_hiding(live, "FILL-PART-1")) == 0
        assert "stops_unexplained" not in _bar_record(live.home, int(bars[-1].ts_ms))

    _assert_counted_once(live, stop_coid)


def test_an_execution_whose_fill_left_recent_history_unseen_holds_until_the_operator_resolves_it(live, raises):
    stop_coid = _lose_the_stop_reply(live)
    live.execute_stop()

    for closes in (("13", "14"), ("13", "14"), ("13", "14", "10"), ("13", "14", "10", "15")):  # with a restart
        bars = _bars(*closes)
        assert _tick(live, bars, _venue_hiding_the_stops_fills(live, stop_coid)) == 0
        _assert_held(live, bars, stop_coid)
    assert raises == []
    assert _stop_qty_total(live) == 0
    needs_reconcile = [p["coid"] for kind, p in _ledger(live.home) if kind == "needs_reconcile"]
    assert needs_reconcile == [stop_coid], "Operations raises one critical alert for the stop"

    resolved = run.resolve_order_by_operator(
        coid=stop_coid,
        outcome=run.OPERATOR_EXECUTED,
        executed_qty=str(live.qty),
        confirmation=stop_coid,
        home=live.home,
    )
    assert resolved.code == "order_resolved"
    [asserted] = [r for r in _records(live.home) if r.get("resolved_coid") == stop_coid and Decimal(r["stop_qty"])]
    assert Decimal(asserted["stop_qty"]) == live.qty
    assert "stop_fill_ids" not in asserted, "no fill names what the operator asserted"

    later = _bars("13", "14", "10", "15", "16")  # no new cross: the flat arm does not enter again
    assert _tick(live, later, _venue_hiding_the_stops_fills(live, stop_coid)) == 0
    assert "stops_unexplained" not in _bar_record(live.home, int(later[-1].ts_ms))
    assert _stop_qty_total(live) == live.qty
    assert _owned(live) == 0
    assert live.sells() == []
    assert live.stop_coids() == [stop_coid]
    assert live.base_balance() == EXTERNAL, "the external units stay"
    assert _unresolved(live.home) == {}


def test_an_operator_resolve_takes_off_only_what_no_debited_fill_explains(live):
    stop_coid = _lose_the_stop_reply(live)
    first, second = live.qty * 2 / 5, live.qty / 5
    _execute_stop_part(live, first, fill_id="FILL-PART-1")  # its fill leaves the recent history unseen

    def second_fills() -> None:
        _execute_stop_part(live, second, fill_id="FILL-PART-2")

    bars = _bars("13", "14")
    assert _tick(live, bars, _venue_hiding(live, "FILL-PART-1", between_reads=second_fills)) == 0
    record = _bar_record(live.home, int(bars[-1].ts_ms))
    assert record["stop_fills"] == [{"id": "FILL-PART-2", "coid": stop_coid, "qty": str(second)}]
    _assert_held(live, bars, stop_coid)

    resolved = run.resolve_order_by_operator(
        coid=stop_coid,
        outcome=run.OPERATOR_EXECUTED,
        executed_qty=str(first + second),
        confirmation=stop_coid,
        home=live.home,
    )
    assert resolved.code == "order_resolved"
    assert _stop_qty_total(live) == first + second, "FILL-PART-2 is not taken off a second time"
    assert _owned(live) == live.qty - first - second

    # FILL-PART-3 names the stop the operator resolved: it may be what the
    # assertion counted, so it is held for the operator, never debited.
    rest = live.qty - first - second
    _execute_stop_part(live, rest, fill_id="FILL-PART-3")
    assert _tick(live, _bars("13", "14", "15"), _venue_hiding(live, "FILL-PART-1")) == 0
    assert _tick(live, _bars("13", "14", "15", "16"), _venue_hiding(live, "FILL-PART-1")) == 0
    assert _stop_qty_total(live) == first + second
    hold = run._unlinked_sell_coid(_identity(live), "FILL-PART-3")
    assert _unresolved(live.home) == {hold: run.UNLINKED_SELL_KIND}

    resolved = run.resolve_order_by_operator(
        coid=hold, outcome=run.OPERATOR_EXECUTED, executed_qty=str(rest), confirmation=hold, home=live.home
    )
    assert resolved.code == "order_resolved"
    assert _tick(live, _bars("13", "14", "15", "16", "17"), _venue_hiding(live, "FILL-PART-1")) == 0
    assert _stop_qty_total(live) == live.qty
    assert _debited_ids(live) == ["FILL-PART-2"]
    assert _owned(live) == 0
    assert live.sells() == []
    assert live.stop_coids() == [stop_coid]
    assert live.base_balance() == EXTERNAL, "the external units stay"
    assert _unresolved(live.home) == {}


# ---- a stop the operator resolved without fill ids ---------------------------------------
#
# The operator's assertion journals a quantity no fill id backs. A fill of that
# stop listed later may be one the assertion counted, or a new execution, so it
# is never debited: it is held, as an unlinkable sell is, until the operator
# says how much of it the assertion did not count.


def _resolve_unseen_execution(live, stop_coid: str, qty: Decimal) -> None:
    """The operator asserts the stop executed ``qty``, which no listed fill explains."""
    resolved = run.resolve_order_by_operator(
        coid=stop_coid, outcome=run.OPERATOR_EXECUTED, executed_qty=str(qty), confirmation=stop_coid, home=live.home
    )
    assert resolved.code == "order_resolved"
    assert asserted_stop_coids(live.home, _identity(live)) == {stop_coid}


def _resolve_hold(live, hold: str, qty: Decimal | None) -> None:
    """The operator settles a held fill: ``None`` for "it did not execute", else the part not yet counted."""
    if qty is None:
        resolved = run.resolve_order_by_operator(
            coid=hold, outcome=run.OPERATOR_NOT_EXECUTED, confirmation=hold, home=live.home
        )
    else:
        resolved = run.resolve_order_by_operator(
            coid=hold, outcome=run.OPERATOR_EXECUTED, executed_qty=str(qty), confirmation=hold, home=live.home
        )
    assert resolved.code == "order_resolved"


def _held_rows(record: dict) -> list[tuple[str, str, Decimal, str]]:
    """The tick record's held fills, as (fill id, stop coid, quantity, hold coid)."""
    return [(r["id"], r["coid"], Decimal(r["qty"]), r["hold"]) for r in record["stop_fills_held"]]


def _hold_alerts(live, hold: str) -> int:
    return [p["coid"] for kind, p in _ledger(live.home) if kind == "needs_reconcile"].count(hold)


def test_a_delayed_fill_of_a_stop_the_operator_resolved_is_held_once_and_never_debited_again(live):
    stop_coid = _lose_the_stop_reply(live)
    live.execute_stop()
    bars = _bars("13", "14")
    assert _tick(live, bars, _venue_hiding_the_stops_fills(live, stop_coid)) == 0
    _assert_held(live, bars, stop_coid)
    _resolve_unseen_execution(live, stop_coid, live.qty)
    assert _stop_qty_total(live) == live.qty
    assert _owned(live) == 0

    [fill_id] = _fill_ids_naming(live, stop_coid)
    hold = run._unlinked_sell_coid(_identity(live), fill_id)
    # The delayed fill is listed at last: on a tick, on the same bar again (a
    # restart replays it) and on the next bar.
    for closes in (("13", "14", "15"), ("13", "14", "15"), ("13", "14", "15", "16")):
        bars = _bars(*closes)
        assert _tick(live, bars) == 0
        record = _bar_record(live.home, int(bars[-1].ts_ms))
        assert _held_rows(record) == [(fill_id, stop_coid, live.qty, hold)]
        assert record["exits_held_by"] == [hold]
    assert _stop_qty_total(live) == live.qty, "the delayed fill is not taken off again"
    assert _debited_ids(live) == []
    assert _unresolved(live.home) == {hold: run.UNLINKED_SELL_KIND}
    assert read_obligations(live.home).blocks_entries(venue=live.venue, mode="live"), "entries stay held"
    assert _hold_alerts(live, hold) == 1, "Operations raises one alert for the held fill"
    assert live.sells() == []
    assert live.stop_coids() == [stop_coid]

    _resolve_hold(live, hold, None)  # the assertion already counted it
    for closes in (("13", "14", "15", "16", "17"), ("13", "14", "15", "16", "17", "18")):
        bars = _bars(*closes)
        assert _tick(live, bars) == 0
        assert "stop_fills_held" not in _bar_record(live.home, int(bars[-1].ts_ms))
    assert _stop_qty_total(live) == live.qty
    assert _debited_ids(live) == []
    assert _hold_alerts(live, hold) == 1, "a resolved hold is never committed again"
    assert _unresolved(live.home) == {}
    assert not read_obligations(live.home).blocks_entries(venue=live.venue, mode="live")
    assert _owned(live) == 0
    assert live.sells() == []
    assert live.stop_coids() == [stop_coid]
    assert live.base_balance() == EXTERNAL, "the external units stay"


def test_a_new_fill_of_a_stop_the_operator_resolved_is_held_until_the_operator_counts_it(live, raises):
    stop_coid = _lose_the_stop_reply(live)
    first = live.qty * 2 / 5
    _execute_stop_part(live, first, fill_id="FILL-PART-1")
    bars = _bars("13", "14")
    assert _tick(live, bars, _venue_hiding(live, "FILL-PART-1")) == 0
    _assert_held(live, bars, stop_coid)
    _resolve_unseen_execution(live, stop_coid, first)
    assert _owned(live) == live.qty - first

    # The delayed FILL-PART-1 is listed while the rest of the stop rests: it is
    # held, and so are the strategy exit and the stop raise. Nothing is cancelled.
    hold_1 = run._unlinked_sell_coid(_identity(live), "FILL-PART-1")
    exit_bars = _bars("13", "14", "10")
    assert _tick(live, exit_bars) == 0
    assert _tick(live, exit_bars) == 0  # a restart replays the bar
    assert _bar_record(live.home, int(exit_bars[-1].ts_ms))["exits_held_by"] == [hold_1]
    assert live.sells() == [], "the strategy exit is held"
    assert _stop_rests(live), "the stop that rests is not cancelled"
    signal_bars = _bars("13", "14", "10", "15")  # the pack signals again, with a higher stop
    assert _tick(live, signal_bars) == 0
    assert raises == [], "the stop is not amended while the fill is unattributed"
    assert _stop_rests(live)
    assert live.stop_coids() == [stop_coid], "no stop is re-placed"
    assert _stop_qty_total(live) == first
    assert _unresolved(live.home) == {hold_1: run.UNLINKED_SELL_KIND}

    _resolve_hold(live, hold_1, None)  # the assertion counted it
    assert _stop_qty_total(live) == first

    # The rest of the stop executes: a new fill of the same stop is held in
    # turn, through a restart, and taken off only once the operator counts it.
    rest = live.qty - first
    _execute_stop_part(live, rest, fill_id="FILL-PART-2")
    hold_2 = run._unlinked_sell_coid(_identity(live), "FILL-PART-2")
    for closes in (
        ("13", "14", "10", "15", "16"),
        ("13", "14", "10", "15", "16"),
        ("13", "14", "10", "15", "16", "17"),
    ):
        bars = _bars(*closes)
        assert _tick(live, bars) == 0
        record = _bar_record(live.home, int(bars[-1].ts_ms))
        assert _held_rows(record) == [("FILL-PART-2", stop_coid, rest, hold_2)]
    assert _unresolved(live.home) == {hold_2: run.UNLINKED_SELL_KIND}
    assert _stop_qty_total(live) == first, "the new fill is not debited without the operator"
    assert live.sells() == []
    assert live.stop_coids() == [stop_coid], "the missing stop is not re-placed while the fill is held"

    _resolve_hold(live, hold_2, rest)
    assert _stop_qty_total(live) == live.qty
    for closes in (("13", "14", "10", "15", "16", "17", "18"), ("13", "14", "10", "15", "16", "17", "18")):
        assert _tick(live, _bars(*closes)) == 0
    assert _stop_qty_total(live) == live.qty, "each part of the stop is taken off once"
    assert _debited_ids(live) == []
    assert _hold_alerts(live, hold_1) == 1
    assert _hold_alerts(live, hold_2) == 1
    assert _owned(live) == 0
    assert live.sells() == []
    assert live.stop_coids() == [stop_coid]
    assert live.base_balance() == EXTERNAL, "the external units stay"
    assert _unresolved(live.home) == {}
    assert not read_obligations(live.home).blocks_entries(venue=live.venue, mode="live")


def test_a_close_refuses_while_a_fill_of_a_stop_the_operator_resolved_is_not_held_yet(live):
    stop_coid = _lose_the_stop_reply(live)
    first = live.qty * 2 / 5
    _execute_stop_part(live, first, fill_id="FILL-PART-1")
    assert _tick(live, _bars("13", "14"), _venue_hiding(live, "FILL-PART-1")) == 0
    _resolve_unseen_execution(live, stop_coid, first)

    result = run.close_position(
        venue=live.venue,
        pair=live.pair,
        confirmation=live.pair,
        open_venue=lambda _armed: (live.make_venue(), lambda *_: _bars("13", "14", "15")),
        home=live.home,
    )
    assert result.code == run.OWNERSHIP_AMBIGUOUS
    assert live.sells() == []
    assert _stop_rests(live)
    assert _stop_qty_total(live) == first


# ---- retries ---------------------------------------------------------------------------------


def test_repeated_reconciles_and_replayed_bars_debit_each_stop_fill_once(live, monkeypatch):
    stop_coid = _lose_the_stop_reply(live)
    first = live.qty * 2 / 5
    _execute_stop_part(live, first, fill_id="FILL-PART-1")
    for _ in range(2):
        assert run.reconcile_intents(venue=live.venue, venue_obj=live.make_venue(), home=live.home) == "done"
    assert _debited_ids(live) == ["FILL-PART-1"]
    for _ in range(2):
        assert _tick(live, _bars("13", "14")) == 0  # a restart replays the bar
    assert _debited_ids(live) == ["FILL-PART-1"]

    _execute_stop_part(live, live.qty - first, fill_id="FILL-PART-2")
    # The settle is interrupted after the fill is journaled and before the
    # stop is retired; the next reconcile retires it and debits nothing again.
    real_resolution = run.kb_obligations.record_resolution

    def interrupted(*_args, **_kwargs):
        monkeypatch.setattr(run.kb_obligations, "record_resolution", real_resolution)
        raise OSError("interrupted before the resolution was written")

    monkeypatch.setattr(run.kb_obligations, "record_resolution", interrupted)
    with pytest.raises(OSError):
        run.reconcile_intents(venue=live.venue, venue_obj=live.make_venue(), home=live.home)
    assert _debited_ids(live) == ["FILL-PART-1", "FILL-PART-2"]
    assert _unresolved(live.home) == {stop_coid: "stop"}
    for _ in range(2):
        assert run.reconcile_intents(venue=live.venue, venue_obj=live.make_venue(), home=live.home) == "done"
    assert _tick(live, _bars("13", "14", "15")) == 0
    assert _tick(live, _bars("13", "14", "15")) == 0

    _assert_counted_once(live, stop_coid)


# Kraken lists a pair under its asset-pair key, which can differ from the name
# the arm uses (``XXBTZUSD`` for ``XBTUSD``), and names TradesHistory trades by
# that key. The fake lists the arm's pair this way.
ASSET_PAIR_KEY = "XSUIZUSD"


class _KrakenNamingTradesByKey(_KrakenExchange):
    """AssetPairs and Ticker answer under the asset-pair key; trades name their pair by it."""

    def get(self, url: str, headers: dict[str, str] | None = None) -> dict:
        endpoint = urlsplit(url).path.rsplit("/", 1)[-1]
        asked = parse_qs(urlsplit(url).query).get("pair", [""])[0]
        if endpoint not in ("AssetPairs", "Ticker") or asked not in (KRAKEN_PAIR, ASSET_PAIR_KEY):
            return super().get(url, headers)
        self.gets.append(url)
        if endpoint == "Ticker":
            return {"error": [], "result": {ASSET_PAIR_KEY: {"c": [self._ticker_last, "1"]}}}
        row = {
            "altname": KRAKEN_PAIR,
            "wsname": "SUI/USD",
            "ordermin": "0.01",
            "costmin": "0.5",
            "lot_decimals": 5,
            "pair_decimals": 4,
        }
        return {"error": [], "result": {ASSET_PAIR_KEY: row}}

    def post(self, url: str, form: dict[str, str], headers: dict[str, str]) -> dict:
        reply = super().post(url, form, headers)
        if url.endswith("/TradesHistory"):
            trades = reply["result"]["trades"]
            reply["result"]["trades"] = {tid: {**trade, "pair": ASSET_PAIR_KEY} for tid, trade in trades.items()}
        return reply


@pytest.fixture
def kraken_by_key(home, monkeypatch, live_capable_release):
    """The Kraken arm of ``live``, on a Kraken that names its trades' pair by the asset-pair key."""
    monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "1")
    write_grant(home, venue="kraken", pair=KRAKEN_PAIR)
    _arm(home, venue="kraken", pair=KRAKEN_PAIR)
    _seed_owned(home, venue="kraken", pair=KRAKEN_PAIR, qty=_KrakenLive.qty)
    live = _KrakenLive(home)
    live.exchange = _KrakenNamingTradesByKey(base=live.qty + EXTERNAL)
    return live


def test_a_stop_fill_named_by_the_asset_pair_key_is_counted_once(kraken_by_key):
    live = kraken_by_key
    stop_coid = _lose_the_stop_reply(live)
    live.execute_stop()
    fills = [f for f in live.make_venue().snapshot().recent_fills if f.order_coid == stop_coid]
    assert {f.pair for f in fills} == {ASSET_PAIR_KEY}

    assert _tick(live, _bars("13", "14")) == 0
    assert _stop_qty_total(live) == live.qty, "the fill is debited once, under the arm's pair"

    [settled] = [r for r in _records(live.home) if r.get("resolved_coid") == stop_coid]
    assert Decimal(settled["stop_qty"]) == live.qty
    assert settled["stop_fill_ids"] == sorted(f.id for f in fills), "the fill is named as the arm's pair"

    assert _tick(live, _bars("13", "14", "15")) == 0
    _assert_counted_once(live, stop_coid)
