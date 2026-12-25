"""A registry v2 paper buy settled after a restart owns exactly the lot its stop protects.

A HollaEx paper buy pays its taker fee in BTC. The wallet keeps the gross
quantity less that fee, and the stop rests for the net amount rounded down to
the market's lot. Any smaller remainder is wallet dust, outside the strategy
(ADR 1009). When the process stops after the buy and before the Outbox marks
it sent, the next tick settles the entry from the paper wallet's record and
journals the protected lot that record holds, never the gross quantity. So the
strategy owns what its stop covers, the stop keeps resting, and an exit
signal sells that lot. A tick that sends the buy itself journals the same
recorded lot, not one it works out again from its own copy of the rules.

That tick reads the lot from the wallet it just wrote, never from a price
read: a provider failure after the buy executed cannot leave the strategy
looking flat, so it never buys a second lot once the buy's bar has left the
candle window. When the wallet shows no order under the buy's id, the tick
credits nothing, and the buy holds entries until the next settle journals
the lot its fill records, once.

Hyperliquid charges its fee in USDC, so its lot is the gross quantity and the
same settle journals it unchanged.

The tick, Outbox, journal and paper wallet are the real ones. Public terms
come from fake transports, the home is isolated, and nothing here is market
performance. Registry v2 venues are not armable yet, so the arm allow-list is
widened inside these tests only.
"""

from __future__ import annotations

import dataclasses
import json
from decimal import Decimal as D

import pytest

from krellbot import journal as kb_journal
from krellbot import run, secrets
from krellbot.cli import CandleFetchError
from krellbot.execution import obligations as kb_obligations
from krellbot.pack import Candle
from krellbot.storage.database import OperationalStore
from krellbot.storage.outbox import Outbox, dispatched_coids
from krellbot.venues.base import OrderOutcome
from krellbot.venues.paper import PaperVenue
from tests.test_expanded_spot_rules import MARKETS, mocked, qualify

H = 3_600_000
T0 = 1_750_000_000 * 1000
CASH = D(1000)
# Bar 1 closes above its two-bar mean and buys with a 25% cap, so the stop
# rests 5% under 1200. Bar 2 holds and raises it. Bar 3 closes under the
# mean, above that stop, and exits.
CLOSES = [D(1000), D(1200), D(1250), D(1200)]
# The same buy at 1200, then every bar closes above its two-bar mean: each
# signals an entry, and none comes near the stop.
RISING = [D(1000), D(1200), D(1250), D(1300), D(1350)]
# What the buy at 1200 gets: (gross quantity, lot the stop protects).
BOUGHT = {
    # 250 USDT at 1200.6 buys 0.20820 BTC in 0.00005 lots. Its 0.125% fee,
    # 0.00026025 BTC, leaves 0.20793975 BTC, and the lot under that is 0.20790.
    "hollaex": (D("0.2082"), D("0.2079")),
    # The fee is paid in USDC: the lot is everything bought.
    "hyperliquid": (D("0.20808"), D("0.20808")),
}


class _ProcessStopped(BaseException):
    """The process stops: no handler in the tick catches it."""


def _arm(home, monkeypatch, venue):
    monkeypatch.setattr(secrets, "VENUES", secrets.VENUES | frozenset(MARKETS))
    pack = home / "managed-lot.json"
    pack.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "id": "managed-lot",
                "version": "1.0.0",
                "label": "Managed lot",
                "author": "krellbot tests",
                "timeframe": "1h",
                "indicators": {"sma2": {"fn": "sma", "src": "close", "len": 2}},
                "entry": ["close", ">", "sma2"],
                "exit": ["close", "<", "sma2"],
                "risk": {"max_account_pct": 25, "stop": {"type": "pct", "pct": 5}},
                "venue_registry_version": 2,
                "markets": [{"venue": venue, "pair": MARKETS[venue]}],
            }
        ),
        encoding="utf-8",
    )
    assert run.arm_pack(pack, venue=venue, mode="paper", paper_balance=CASH, home=home) == 0


def _bars(count, closes=CLOSES):
    return [Candle(T0 + i * H, close, close + 1, close - 1, close, D(100)) for i, close in enumerate(closes[:count])]


def _rising(count):
    """The latest two of the first ``count`` rising bars: a buy's bar leaves this window two bars later."""
    return _bars(count, RISING)[-2:]


def _tick(home, rules, count, *, provider=None, bars=_bars, prices=None):
    """One check of the latest of ``count`` bars, from a paper wallet loaded afresh as a new process loads it.

    ``prices`` replaces the wallet's own price reader; the check still reads ``bars``.
    """
    at = (T0 + count * H) / 1000
    paper = PaperVenue(
        rules.venue,
        rules_provider=provider or (lambda _pair: rules),
        candle_reader=prices or (lambda *_: bars(count)),
        home=home,
        starting_cash=CASH,
        clock=lambda: at,
    )
    return run.tick(venue=rules.venue, venue_obj=paper, reader=lambda *_: bars(count), home=home, clock=lambda: at)


def _wallet(home, venue):
    return json.loads((home / "run" / f"paper-{venue}.json").read_bytes())


def _ticks(home):
    return [r for r in kb_journal.read_records_lenient(home) if r.get("kind") == "tick"]


def _bar_record(home, count):
    [record] = [
        r
        for r in _ticks(home)
        if r["bar_ts"] == T0 + (count - 1) * H and r["detail"].get("reason") != run.RECONCILED_REASON
    ]
    return record["detail"]


@pytest.mark.parametrize("venue", MARKETS)
def test_entry_settled_after_a_restart_owns_the_lot_its_stop_protects(home, monkeypatch, venue):
    mocked(monkeypatch)
    rules = qualify(home, venue)
    gross, lot = BOUGHT[venue]
    _arm(home, monkeypatch, venue)

    # Bar 1 buys, and the process stops before the Outbox marks the buy sent.
    mark_sent = Outbox._mark_sent

    def stopped(_outbox, coid):
        raise _ProcessStopped(coid)

    monkeypatch.setattr(Outbox, "_mark_sent", stopped)
    with pytest.raises(_ProcessStopped) as stop:
        _tick(home, rules, 2)
    monkeypatch.setattr(Outbox, "_mark_sent", mark_sent)
    entry = str(stop.value)
    [bought] = _wallet(home, venue)["recent_fills"]
    assert (bought["coid"], D(bought["qty"]), D(bought["managed_qty"])) == (entry, gross, lot)
    assert [o.coid for o in kb_obligations.read_obligations(home).unresolved] == [entry]
    assert not _ticks(home)

    # Bar 2 holds. Its check settles the buy from the wallet's record first.
    assert _tick(home, rules, 3) == 0
    [settled] = [r["detail"] for r in _ticks(home) if r["detail"].get("resolved_coid") == entry]
    held = _wallet(home, venue)
    [stop_order] = held["open_orders"]
    assert (D(settled["entry_qty"]), settled["entry_coid"]) == (lot, entry)
    assert not kb_obligations.read_obligations(home).unresolved
    assert (stop_order["coid"], D(stop_order["qty"])) == (entry, lot)
    assert D(stop_order["stop_price"]) == rules.price(CLOSES[2] * D("0.95"))
    assert (D(_bar_record(home, 3)["owned_qty_after"]), _bar_record(home, 3)["ensure_stop_failed"]) == (lot, False)

    # Bar 3's exit sells the protected lot; any fee dust stays in the wallet.
    assert _tick(home, rules, 4) == 0
    sold = _wallet(home, venue)
    exit_record = _bar_record(home, 4)
    assert (D(exit_record["exit_qty"]), D(exit_record["owned_qty_after"])) == (lot, D(0))
    assert [(f["side"], D(f["qty"])) for f in sold["recent_fills"]] == [("buy", gross), ("sell", lot)]
    assert not sold["open_orders"]
    fee_in_base = gross * rules.fee_rate if venue == "hollaex" else D(0)
    assert D(sold["balances"].get(rules.base, "0")) == gross - fee_in_base - lot
    assert not kb_obligations.read_obligations(home).unresolved


def test_a_sent_buy_journals_the_lot_its_fill_records(home, monkeypatch):
    """The tick sizes the buy from the terms it read; newer terms land before the wallet places it."""
    mocked(monkeypatch)
    rules = qualify(home, "hollaex")
    gross, lot = BOUGHT["hollaex"]
    # The tick's read has a lower fee: 0.1% of 0.20820 leaves 0.2079918, and the lot under that is 0.20795.
    older = dataclasses.replace(rules, fee_rate=D("0.001"))
    assert older.spendable(gross) == D("0.20795") != lot

    def provider(_pair):
        # The refresh lands once the buy is committed to the Outbox.
        return rules if dispatched_coids(OperationalStore(home / "ops.sqlite")) else older

    _arm(home, monkeypatch, "hollaex")
    assert _tick(home, rules, 2, provider=provider) == 0

    [bought] = _wallet(home, "hollaex")["recent_fills"]
    [stop_order] = _wallet(home, "hollaex")["open_orders"]
    entry = _bar_record(home, 2)
    assert (D(bought["qty"]), D(bought["managed_qty"]), D(stop_order["qty"])) == (gross, lot, lot)
    assert (D(entry["entry_qty"]), D(entry["owned_qty_after"])) == (lot, lot)


@pytest.mark.parametrize("venue", MARKETS)
def test_a_price_read_failing_after_the_buy_never_unbooks_its_lot(home, monkeypatch, venue):
    """The wallet's first price read after it saves the buy fails, and the bar still journals the protected lot.

    Each check sees only its latest two bars, so the buy's bar leaves the window
    two bars later. From then on only the journal says the strategy holds its
    lot: every later bar signals an entry, and none buys a second one.
    """
    mocked(monkeypatch)
    rules = qualify(home, venue)
    gross, lot = BOUGHT[venue]
    _arm(home, monkeypatch, venue)
    failed = []

    def prices(_venue, pair):
        # The provider fails once, on the first read after the wallet holds the buy.
        if not failed and _wallet(home, venue)["recent_fills"]:
            failed.append(pair)
            raise CandleFetchError("URLError", pair=pair)
        return _rising(2)

    assert _tick(home, rules, 2, bars=_rising, prices=prices) == 0
    assert failed == [rules.pair]
    entry = _bar_record(home, 2)
    assert (D(entry["entry_qty"]), D(entry["owned_qty_after"])) == (lot, lot)

    for count in range(3, len(RISING) + 1):
        assert _tick(home, rules, count, bars=_rising) == 0
        held = _bar_record(home, count)
        assert (held["reason"], D(held["entry_qty"]), D(held["owned_qty_after"])) == ("entry", D(0), lot)
    wallet = _wallet(home, venue)
    [stop_order] = wallet["open_orders"]
    assert [(f["side"], D(f["qty"])) for f in wallet["recent_fills"]] == [("buy", gross)]
    assert (stop_order["coid"], D(stop_order["qty"])) == (entry["entry_coid"], lot)
    assert D(stop_order["stop_price"]) == rules.price(RISING[-1] * D("0.95"))
    assert not kb_obligations.read_obligations(home).unresolved


def test_a_sent_buy_showing_no_lot_is_settled_from_its_fill_record(home, monkeypatch):
    """After the send the wallet lists no order under the buy's id, so the tick has no lot to read.

    It credits nothing, not the gross quantity: the buy becomes an obligation
    that holds entries on the venue, and the next check journals the lot the
    wallet recorded with the fill, once. The strategy then owns exactly what
    its stop protects and buys nothing more.
    """
    mocked(monkeypatch)
    rules = qualify(home, "hollaex")
    gross, lot = BOUGHT["hollaex"]
    _arm(home, monkeypatch, "hollaex")
    lists = PaperVenue.order_by_coid
    monkeypatch.setattr(PaperVenue, "order_by_coid", lambda _paper, _coid: None)
    assert _tick(home, rules, 2) == 0
    monkeypatch.setattr(PaperVenue, "order_by_coid", lists)

    entry = _bar_record(home, 2)
    [stop_order] = _wallet(home, "hollaex")["open_orders"]
    assert (D(entry["entry_qty"]), D(entry["owned_qty_after"])) == (D(0), D(0))
    assert (stop_order["coid"], D(stop_order["qty"])) == (entry["entry_coid"], lot)
    # Marked for reconcile: an alert, and a hold on entries until it settles.
    assert [(o.coid, o.marked) for o in kb_obligations.read_obligations(home).unresolved] == [
        (entry["entry_coid"], True)
    ]

    # Bar 2 signals an entry. Its check settles the buy first and buys nothing.
    assert _tick(home, rules, 3) == 0
    [settled] = [r["detail"] for r in _ticks(home) if r["detail"].get("resolved_coid") == entry["entry_coid"]]
    held = _bar_record(home, 3)
    assert D(settled["entry_qty"]) == lot
    assert not kb_obligations.read_obligations(home).unresolved
    assert (held["reason"], D(held["entry_qty"]), D(held["owned_qty_after"])) == ("entry", D(0), lot)
    assert [(f["side"], D(f["qty"])) for f in _wallet(home, "hollaex")["recent_fills"]] == [("buy", gross)]


def test_the_wallet_counts_a_buy_by_its_recorded_lot_whatever_venue_its_file_names(home, monkeypatch):
    """A settle and a snapshot read a registry v2 buy alike: by the venue the wallet serves, and never by its gross.

    A sale counts what it sold. A buy whose record holds no lot is no outcome
    at all, so the settle leaves the order for reconcile instead of handing
    the fee and dust to the strategy.
    """
    mocked(monkeypatch)
    rules = qualify(home, "hollaex")
    gross, lot = BOUGHT["hollaex"]
    bars = _bars(2)

    def wallet():
        """The wallet as a new process loads it."""
        return PaperVenue(
            "hollaex", rules_provider=lambda _pair: rules, candle_reader=lambda *_: bars, home=home, starting_cash=CASH
        )

    wallet().place_entry_with_stop("bid", gross, D(1140), pair=rules.pair)
    wallet().place_exit("ask", lot, pair=rules.pair)
    filled = OrderOutcome(status="filled", filled_qty=lot, fill_ids=("bid",), authoritative=True)
    assert wallet().order_outcome("bid", pair=rules.pair) == filled
    assert wallet().order_outcome("ask", pair=rules.pair) == dataclasses.replace(filled, fill_ids=("ask",))

    path = home / "run" / "paper-hollaex.json"
    saved = json.loads(path.read_bytes())
    saved["venue"] = "kraken"
    path.write_text(json.dumps(saved), encoding="utf-8")
    assert [f.managed_qty for f in wallet().snapshot().recent_fills] == [lot, lot]
    assert wallet().order_outcome("bid", pair=rules.pair) == filled

    del saved["recent_fills"][0]["managed_qty"]
    path.write_text(json.dumps(saved), encoding="utf-8")
    assert wallet().snapshot().recent_fills[0].managed_qty == 0
    assert wallet().order_outcome("bid", pair=rules.pair) == OrderOutcome(status="unknown")
