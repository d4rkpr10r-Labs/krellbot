"""A repaired stop whose reply was lost is counted once, however it fills.

When a live arm's stop is re-placed and the reply is lost, the stop stays an
obligation. If the stop fills before the next tick, ``_resolve_obligations``
settles it ``filled`` from the venue's order record and journals its executed
quantity. Kraken and Coinbase outcomes carry no fill ids, so it now journals
the ids of the snapshot's fills that name the stop (``stop_fill_ids``), and the
same tick's ``_stop_fills_for`` skips them. The journal carries the stop
quantity once:

* when the stop filled in full before the next tick;
* when it filled partly, then the rest before a later tick;
* when it kept filling between the tick's two venue reads, so the tick
  credited a fill before the obligation was settled;
* when the order record showed the execution before the fill was listed, so
  the obligation was settled with no fill to name: the part no fill explains
  is journaled as ``stop_qty_unmatched``, and the fill the tick sees later is
  matched against it (``stop_fill_matches``) instead of being taken off
  again, in full or in part;
* when Kraken names the fill's pair by its asset-pair key: the fill is named
  as the arm's pair before it is matched to the stop, as the tick names it;
* when a newer fill of a stop still executing shows before the fill its order
  record already covered: nothing places it inside or after that credit, so
  the tick and Close hold until the order's next read settles it.

Nothing is sold, and the external units stay. Both venues run on the fake
exchanges of ``test_live_missing_stop_is_replaced_not_sold`` (orders kept by
txid or order id, with fills that name their order), with the release gate
patched in-process (``live_capable_release``); ``PAPER_ONLY_RELEASE`` stays
True in source.
"""

from __future__ import annotations

import dataclasses
from decimal import Decimal
from urllib.parse import parse_qs, urlsplit

import pytest
from fakes.live_grant import write_grant

from krellbot import run
from krellbot.execution.obligations import read_obligations, record_resolution
from krellbot.storage.database import OperationalStore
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


def _stop_qty_total(live) -> Decimal:
    return sum((Decimal(r.get("stop_qty") or "0") for r in _records(live.home)), Decimal(0))


def _credited_ids(live) -> list[str]:
    return [i for r in _records(live.home) for i in (r.get("stop_fill_ids") or [])]


def _fill_ids_naming(live, coid: str) -> set[str]:
    fills = live.make_venue().snapshot().recent_fills
    return {f.id for f in fills if f.side == "sell" and f.order_coid == coid}


def _assert_counted_once(live, stop_coid: str) -> None:
    assert _stop_qty_total(live) == live.qty, "the journal carries the stop quantity once"
    credited = _credited_ids(live)
    assert len(credited) == len(set(credited)), "no fill id is journaled twice"
    assert set(credited) == _fill_ids_naming(live, stop_coid)
    assert _owned(live) == 0
    assert live.sells() == []
    assert live.base_balance() == EXTERNAL, "the external units stay"
    assert live.stop_coids() == [stop_coid], "the stop was sent once"
    fills = live.make_venue().snapshot().recent_fills
    assert run._stop_fills_for(live.home, _identity(live), fills) == ([], Decimal(0))
    assert _unresolved(live.home) == {}
    assert not read_obligations(live.home).blocks_entries(venue=live.venue, mode="live")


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


def test_the_settling_tick_credits_no_stop_fill_of_its_own(live):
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

    assert _tick(live, _bars("13", "14")) == 0  # settles the part that executed; the rest still rests
    assert _stop_qty_total(live) == first
    assert _unresolved(live.home) == {stop_coid: "stop"}
    assert _owned(live) == live.qty - first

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
        if len(reads) == 2:  # after the obligation was settled from the first read
            _execute_stop_part(live, live.qty - first, fill_id="FILL-PART-2")
        return real_snapshot()

    venue.snapshot = snapshot
    assert _tick(live, _bars("13", "14"), venue) == 0
    assert _stop_qty_total(live) == live.qty, "the tick credited the second fill"

    assert _tick(live, _bars("13", "14", "15")) == 0  # settles the stop filled; nothing new to journal
    assert _tick(live, _bars("13", "14", "15", "16")) == 0

    _assert_counted_once(live, stop_coid)
    assert [(r["coid"], r["outcome"]) for r in _resolutions(live.home)] == [(stop_coid, "filled")]


def test_a_stop_that_rests_after_a_lost_reply_still_credits_its_later_fill_once(live):
    stop_coid = _lose_the_stop_reply(live)
    assert _tick(live, _bars("13")) == 0  # the venue shows it resting: settled ``open``
    live.execute_stop()

    assert _tick(live, _bars("13", "14")) == 0
    assert _tick(live, _bars("13", "14", "15")) == 0

    assert [(r["coid"], r["outcome"]) for r in _resolutions(live.home)] == [(stop_coid, "open")]
    _assert_counted_once(live, stop_coid)


def _venue_listing_the_stops_fills_late(live, stop_coid: str, *, hidden_reads: int = 1):
    """A venue whose first ``hidden_reads`` snapshots list no fill naming the stop; its order record already shows them."""
    venue = live.make_venue()
    real_snapshot = venue.snapshot
    reads: list[int] = []

    def snapshot():
        reads.append(1)
        truth = real_snapshot()
        if len(reads) <= hidden_reads:
            return dataclasses.replace(truth, recent_fills=[f for f in truth.recent_fills if f.order_coid != stop_coid])
        return truth

    venue.snapshot = snapshot
    return venue


def test_a_stop_fill_listed_only_after_its_order_settled_the_stop_is_counted_once(live):
    stop_coid = _lose_the_stop_reply(live)
    live.execute_stop()

    assert _tick(live, _bars("13", "14"), _venue_listing_the_stops_fills_late(live, stop_coid)) == 0
    assert _stop_qty_total(live) == live.qty, "the fill seen after the stop was settled is not taken off again"

    [settled] = [r for r in _records(live.home) if r.get("resolved_coid") == stop_coid]
    assert Decimal(settled["stop_qty"]) == live.qty
    assert "stop_fill_ids" not in settled  # no fill named the stop when it was settled
    assert Decimal(settled["stop_qty_unmatched"]) == live.qty
    [matching] = [r for r in _records(live.home) if r.get("stop_fill_matches")]
    assert Decimal(matching["stop_qty"]) == 0
    assert set(matching["stop_fill_ids"]) == _fill_ids_naming(live, stop_coid)
    assert sum((Decimal(m["qty"]) for m in matching["stop_fill_matches"]), Decimal(0)) == live.qty
    assert {m["coid"] for m in matching["stop_fill_matches"]} == {stop_coid}

    assert _tick(live, _bars("13", "14", "15")) == 0
    assert _tick(live, _bars("13", "14", "15", "16")) == 0
    _assert_counted_once(live, stop_coid)


def test_a_partial_stop_fill_listed_after_its_order_settled_it_and_the_rest_are_counted_once(live):
    stop_coid = _lose_the_stop_reply(live)
    first = live.qty * 2 / 5
    _execute_stop_part(live, first, fill_id="FILL-PART-1")

    assert _tick(live, _bars("13", "14"), _venue_listing_the_stops_fills_late(live, stop_coid)) == 0
    assert _stop_qty_total(live) == first
    assert _owned(live) == live.qty - first
    assert _unresolved(live.home) == {stop_coid: "stop"}

    _execute_stop_part(live, live.qty - first, fill_id="FILL-PART-2")
    assert _tick(live, _bars("13", "14", "15")) == 0
    assert _tick(live, _bars("13", "14", "15", "16")) == 0

    _assert_counted_once(live, stop_coid)


def test_a_late_stop_fill_named_when_the_order_settles_again_spends_the_earlier_credit(live):
    stop_coid = _lose_the_stop_reply(live)
    first = live.qty * 2 / 5
    _execute_stop_part(live, first, fill_id="FILL-PART-1")
    hiding = _venue_listing_the_stops_fills_late(live, stop_coid, hidden_reads=2)
    assert _tick(live, _bars("13", "14"), hiding) == 0  # FILL-PART-1 is still unlisted when this tick ends
    assert _stop_qty_total(live) == first
    [settled] = [r for r in _records(live.home) if r.get("resolved_coid") == stop_coid]
    assert Decimal(settled["stop_qty_unmatched"]) == first

    second = live.qty / 5
    _execute_stop_part(live, second, fill_id="FILL-PART-2")
    venue = live.make_venue()
    real_snapshot = venue.snapshot
    reads: list[int] = []

    def snapshot():
        reads.append(1)
        if len(reads) == 2:  # after the order settled again from the first read
            _execute_stop_part(live, live.qty / 5, fill_id="FILL-PART-3")
        return real_snapshot()

    venue.snapshot = snapshot
    assert _tick(live, _bars("13", "14", "15"), venue) == 0
    assert _stop_qty_total(live) == first + second + live.qty / 5, "the third fill is taken off; no credit is left"
    assert _owned(live) == live.qty - (first + second + live.qty / 5)
    [_settled, resettled] = [r for r in _records(live.home) if r.get("resolved_coid") == stop_coid]
    assert Decimal(resettled["stop_qty"]) == second
    [match] = resettled["stop_fill_matches"]
    assert (match["fill_id"], match["coid"], Decimal(match["qty"])) == ("FILL-PART-1", stop_coid, first)
    assert "stop_qty_unmatched" not in resettled

    _execute_stop_part(live, live.qty / 5, fill_id="FILL-PART-4")
    assert _tick(live, _bars("13", "14", "15", "16")) == 0
    assert _tick(live, _bars("13", "14", "15", "16", "17")) == 0

    _assert_counted_once(live, stop_coid)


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


def test_a_newer_stop_fill_seen_before_the_one_its_order_covered_holds_the_exit(live):
    stop_coid = _lose_the_stop_reply(live)
    first, second = live.qty * 2 / 5, live.qty / 5
    _execute_stop_part(live, first, fill_id="FILL-PART-1")
    assert _tick(live, _bars("13", "14"), _venue_hiding(live, "FILL-PART-1")) == 0
    assert _stop_qty_total(live) == first  # settled from the order record; FILL-PART-1 is not listed

    def second_fills() -> None:
        _execute_stop_part(live, second, fill_id="FILL-PART-2")

    exit_bars = _bars("13", "14", "10")  # a bar the pack exits on
    assert _tick(live, exit_bars, _venue_hiding(live, "FILL-PART-1", between_reads=second_fills)) == 0
    assert live.sells() == [], "what the arm owns is not known, so the exit is held"
    assert live.base_balance() == EXTERNAL + live.qty - first - second
    assert _bar_record(live.home, int(exit_bars[-1].ts_ms))["stop_fills_unplaced"] == ["FILL-PART-2"]
    assert _stop_qty_total(live) == first

    later = _bars("13", "14", "10", "10")
    assert _tick(live, later, _venue_hiding(live, "FILL-PART-1")) == 0
    assert _stop_qty_total(live) == first + second, "the order's next read settles FILL-PART-2"
    assert _owned(live) == live.qty - first - second
    assert "stop_fills_unplaced" not in _bar_record(live.home, int(later[-1].ts_ms))

    assert _tick(live, _bars("13", "14", "10", "10", "10")) == 0  # FILL-PART-1 is listed at last
    assert _stop_qty_total(live) == first + second, "FILL-PART-1 spends the credit; nothing is taken off again"
    [late] = [r for r in _records(live.home) if r.get("resolved_coid") == stop_coid and r.get("stop_fill_matches")][-1:]
    assert late["stop_fill_ids"] == ["FILL-PART-1"]

    _execute_stop_part(live, live.qty - first - second, fill_id="FILL-PART-3")
    assert _tick(live, _bars("13", "14", "10", "10", "10", "10")) == 0
    _assert_counted_once(live, stop_coid)


def _close(live, venue) -> run.ClosePositionResult:
    return run.close_position(
        venue=live.venue,
        pair=live.pair,
        confirmation=live.pair,
        open_venue=lambda _armed: (venue, lambda *_: _bars("13", "14")),
        home=live.home,
    )


def test_a_close_refuses_while_the_stop_order_that_covered_a_fill_still_executes(live):
    stop_coid = _lose_the_stop_reply(live)
    first, second = live.qty * 2 / 5, live.qty / 5
    _execute_stop_part(live, first, fill_id="FILL-PART-1")
    assert _tick(live, _bars("13", "14"), _venue_hiding(live, "FILL-PART-1")) == 0
    _execute_stop_part(live, second, fill_id="FILL-PART-2")

    assert _close(live, _venue_hiding(live, "FILL-PART-1")).code == "obligation_open"
    assert live.sells() == []
    assert live.stop_coids() == [stop_coid]


def test_a_close_holds_on_a_stop_fill_its_unfinished_order_may_have_covered(live):
    # Settled without a record that marks the order final: no path writes this
    # today (a final settle or an operator's resolve marks it), so the close's
    # own check is what holds.
    stop_coid = _lose_the_stop_reply(live)
    first, second = live.qty * 2 / 5, live.qty / 5
    _execute_stop_part(live, first, fill_id="FILL-PART-1")
    assert _tick(live, _bars("13", "14"), _venue_hiding(live, "FILL-PART-1")) == 0
    record_resolution(
        OperationalStore(live.home / "ops.sqlite"),
        coid=stop_coid,
        outcome="filled",
        filled_qty=first,
        evidence="test_resolution_without_final_record",
    )
    _execute_stop_part(live, second, fill_id="FILL-PART-2")

    result = run.close_position(
        venue=live.venue,
        pair=live.pair,
        confirmation=live.pair,
        open_venue=lambda _armed: (_venue_hiding(live, "FILL-PART-1"), lambda *_: _bars("13", "14")),
        home=live.home,
    )

    assert result.code == run.OWNERSHIP_AMBIGUOUS
    assert live.sells() == []
    assert live.base_balance() == EXTERNAL + live.qty - first - second
    assert live.stop_coids() == [stop_coid], "the stop is not cancelled or sent again"


def test_an_operator_resolve_lets_a_later_stop_fill_spend_the_credit(live):
    stop_coid = _lose_the_stop_reply(live)
    first = live.qty * 2 / 5
    _execute_stop_part(live, first, fill_id="FILL-PART-1")
    assert _tick(live, _bars("13", "14"), _venue_hiding(live, "FILL-PART-1")) == 0

    resolved = run.resolve_order_by_operator(
        coid=stop_coid, outcome=run.OPERATOR_EXECUTED, executed_qty=str(first), confirmation=stop_coid, home=live.home
    )
    assert resolved.code == "order_resolved"
    [marked] = [r for r in _records(live.home) if r.get("resolved_coid") == stop_coid and r.get("stop_order_final")]
    assert Decimal(marked["stop_qty"]) == 0

    later = _bars("13", "14", "15")
    assert _tick(live, later) == 0  # FILL-PART-1 is listed now
    assert "stop_fills_unplaced" not in _bar_record(live.home, int(later[-1].ts_ms))
    assert _stop_qty_total(live) == first
    assert _credited_ids(live) == ["FILL-PART-1"]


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
    assert _stop_qty_total(live) == live.qty, "the fill is not taken off again once the tick names it"

    [settled] = [r for r in _records(live.home) if r.get("resolved_coid") == stop_coid]
    assert Decimal(settled["stop_qty"]) == live.qty
    assert settled["stop_fill_ids"] == sorted(f.id for f in fills), "the fill is named as the arm's pair"
    assert "stop_qty_unmatched" not in settled

    assert _tick(live, _bars("13", "14", "15")) == 0
    _assert_counted_once(live, stop_coid)
