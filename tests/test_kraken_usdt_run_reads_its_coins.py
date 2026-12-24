"""A live Kraken USDT/USD run reads, protects and sells only its own coins; a paper run is unchanged.

Kraken keys USDT/USD as ``USDTZUSD``, writing USDT before the legacy quote
code (``_legacy_era_bases`` in ``krellbot.application.research_portfolio``),
so the ordinary split, ``USDTZ``/``USD``, names no balance at all. The fake
lists the pair with the altname ``USDTUSD``, names every order row by that
altname whichever name the arm uses, and answers ``Balance`` with ``USDT``
and ``ZUSD``.

Pins:

* ``balance_assets`` reads both names of USDT/USD as ``USDT`` and ``ZUSD``
  and takes the quote after ``USDT`` from the pair. Names that only look
  alike keep the keys they had.
* A live arm on either name, armed without reserved cash as production live
  arms are, on an account that also holds USDT of the person's own: the
  entry is sized from ZUSD, the run counts what it bought as owned, hold
  bars send nothing, and the exit and Close each cancel the arm's stop, then
  sell exactly what it bought, leaving no stop open.
* A paper arm on ``XXBTZUSD`` exits and Closes what it bought: Kraken's
  balance names are for live arms only.

Runs on fake transports with the release gate patched in-process
(``live_capable_release``); ``PAPER_ONLY_RELEASE`` stays True in source.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest
import test_kraken_stop_fill_attribution_uses_asset_pair_key as market
from fakes.fake_kraken import order_info
from fakes.live_grant import write_grant

from krellbot import journal as kb_journal
from krellbot import run
from krellbot.config import ArmedPack, Config, save_config
from krellbot.pack.model import Candle
from krellbot.run.reconcile import OwnershipIdentity, project_ownership
from krellbot.venues.base import PairRules
from krellbot.venues.kraken import balance_assets, coid_userref
from krellbot.venues.paper import PaperVenue

KEY = "USDTZUSD"
ALTNAME = "USDTUSD"
# The Get Tradable Asset Pairs entry for USDT/USD, keyed by KEY.
USDT_USD = {
    "altname": ALTNAME,
    "wsname": "USDT/USD",
    "base": "USDT",
    "quote": "ZUSD",
    "ordermin": "5",
    "costmin": "0.5",
    "lot_decimals": 8,
    "pair_decimals": 4,
}
USDT_RULES = PairRules(ordermin=Decimal(5), costmin=Decimal("0.5"), lot_decimals=8, price_decimals=4)

PACK = "kraken-usdt-coins"
VERSION = "1.0.0"
H = 3_600_000
ENTRY_BAR = 2 * H
EXIT_BAR = 5 * H
NOW = 1_700_000_000
CASH = Decimal(100)  # ZUSD
OWN_USDT = Decimal(250)  # USDT the person held before the arm: never the strategy's
ENTRY_TXID = "OENTRY-AAAAA-BBBBBB"
STOP_TXID = "OSTOP-CCCCC-DDDDDD"
# Kraken's answer to the cancel of the stop, and to the sale after it.
ACCEPTED = {"error": [], "result": {"count": 1, "txid": ["OSELL0-11111-222222"]}}

# Kraken's own names for the assets below, and names a wrong split would pick instead.
BALANCES = {"USDT", "ZUSD", "ZEUR", "USDC", "CHF", "XXBT", "XETH", "AI16Z", "SUI", "XTZ"} | {
    "USDTZ",
    "USD",
    "EUR",
    "XBT",
    "AI16",
    "TZ",
    "XXBTZ",
}


def _bars(*closes: str, spread: str) -> list[Candle]:
    """Hourly bars from H 0; the pack enters on a cross above sma2 and exits on a cross below."""
    return [
        Candle(
            ts_ms=i * H,
            open=Decimal(close),
            high=Decimal(close) + Decimal(spread),
            low=Decimal(close) - Decimal(spread),
            close=Decimal(close),
            volume=Decimal(100),
        )
        for i, close in enumerate(closes)
    ]


# Entry on bar 2, holds on bars 3 and 4, exit on bar 5.
USDT_EXIT = _bars("0.9990", "0.9990", "1.0010", "1.0020", "1.0030", "1.0000", spread="0.0005")
USDT_ENTRY = USDT_EXIT[:3]
USDT_HOLDS = [USDT_EXIT[:4], USDT_EXIT[:5]]


def _arm(home: Path, *, pair: str, mode: str, starting_cash: Decimal | None) -> None:
    pack = {
        "schema_version": 1,
        "id": PACK,
        "version": VERSION,
        "label": "Kraken USDT coins",
        "author": "krellbot tests",
        "timeframe": "1h",
        "indicators": {"sma2": {"fn": "sma", "src": "close", "len": 2}},
        "entry": ["close", "crosses_above", "sma2"],
        "exit": ["close", "crosses_below", "sma2"],
        "risk": {"max_account_pct": 100, "stop": {"type": "pct", "pct": 50}},
        "markets": [{"venue": "kraken", "pair": pair}],
    }
    path = home / f"{PACK}.json"
    path.write_text(json.dumps(pack), encoding="utf-8")
    armed = ArmedPack(
        pack_path=str(path),
        pack_sha256="0" * 64,
        pack_id=PACK,
        pack_version=VERSION,
        venue="kraken",
        pair=pair,
        cap=Decimal(100),
        stop=Decimal(5),
        mode=mode,
        starting_cash=starting_cash,
        requires_license=False,
        armed_at_ts=1,
    )
    save_config(home, Config(armed=[armed]))


def _bar_record(home: Path, bar_ts: int) -> dict:
    """The arm's own decision record for ``bar_ts``."""
    [record] = [
        r["detail"]
        for r in kb_journal.read_records_lenient(home)
        if r.get("kind") == "tick"
        and r.get("pack") == PACK
        and r.get("bar_ts") == bar_ts
        and (r.get("detail") or {}).get("reason") != run.RECONCILED_REASON
    ]
    return record


# ---- balance names ---------------------------------------------------------------------


@pytest.mark.parametrize("pair", [KEY, ALTNAME], ids=["asset-pair-key", "altname"])
def test_both_names_of_usdt_usd_read_usdt_and_zusd(pair):
    assert balance_assets(pair, run._base_quote(pair), BALANCES) == ("USDT", "ZUSD")


def test_usdt_before_a_legacy_quote_code_reads_the_quote_that_code_names():
    # Pins the rule, not a pair Kraken is known to list.
    assert balance_assets("USDTZEUR", run._base_quote("USDTZEUR"), BALANCES) == ("USDT", "ZEUR")


def test_the_quote_is_found_when_the_account_lists_it_by_its_plain_name():
    # An account that lists ``USD``, not ``ZUSD``, must not read as having no cash.
    assert balance_assets(KEY, run._base_quote(KEY), {"USDT", "USD"}) == ("USDT", "USD")


@pytest.mark.parametrize(
    "pair,keys",
    [
        ("AI16ZUSD", ("AI16Z", "ZUSD")),
        ("SUIUSD", ("SUI", "ZUSD")),
        ("XTZUSD", ("XTZ", "ZUSD")),
        ("XXBTZUSD", ("XXBT", "ZUSD")),
        ("XETHXXBT", ("XETH", "XXBT")),
        ("XBTUSDT", ("XXBT", "USDT")),
        ("USDTEUR", ("USDT", "ZEUR")),
        ("USDTCHF", ("USDT", "CHF")),
        ("USDTUSDC", ("USDT", "USDC")),  # USDT and four letters that are no legacy code
    ],
)
def test_names_that_only_look_alike_keep_their_keys(pair, keys):
    assert balance_assets(pair, run._base_quote(pair), BALANCES) == keys


# ---- a live USDT/USD arm ---------------------------------------------------------------


def _sent(call) -> tuple:
    """An order, amendment or cancel, by endpoint and what it asked for."""
    endpoint = call.url.rsplit("/", 1)[-1]
    if endpoint == "AddOrder":
        return endpoint, call.form["type"], call.form["ordertype"], call.form["pair"], Decimal(call.form["volume"])
    return endpoint, call.form.get("txid")


class _UsdtAccount:
    """A live arm on ``pair`` and the documented Kraken fake it trades on.

    The account holds ZUSD to spend and USDT of the person's own. Kraken's
    order rows name the pair ``USDTUSD``, whichever name the arm uses.
    """

    def __init__(self, home: Path, pair: str) -> None:
        self.home = home
        self.pair = pair
        self.entry_coid = run.coid_for(
            pack_id=PACK, pack_version=VERSION, venue="kraken", pair=pair, bar_ts=ENTRY_BAR, intent="entry"
        )
        self.transport = market.DocumentedKraken(
            ticker_last="1.0010",
            responses=[{"error": [], "result": {"descr": {"order": "buy USDTUSD @ market"}, "txid": [ENTRY_TXID]}}],
            balances={"ZUSD": str(CASH), "USDT": str(OWN_USDT)},
        )

    def venue(self):
        return market._venue(self.transport, self.home)

    def tick(self, bars: list[Candle]) -> None:
        rc = run.tick(venue="kraken", venue_obj=self.venue(), reader=lambda *_: bars, home=self.home, clock=lambda: NOW)
        assert rc == 0

    def writes(self, since: int = 0) -> list:
        """The orders, amendments and cancels sent from call ``since`` on."""
        endpoints = ("/AddOrder", "/AmendOrder", "/CancelOrder")
        return [c for c in self.transport.calls[since:] if c.url.endswith(endpoints)]

    def owned(self) -> Decimal:
        identity = OwnershipIdentity(pack_id=PACK, venue="kraken", pair=self.pair, mode="live")
        return project_ownership(self.home, identity).attributable_qty

    def enter(self) -> Decimal:
        """Buy on the entry bar; Kraken then shows the buy executed, its stop resting and the coins held."""
        self.tick(USDT_ENTRY)
        [buy] = self.writes()
        assert (buy.form["type"], buy.form["ordertype"], buy.form["pair"]) == ("buy", "market", self.pair)
        qty = Decimal(buy.form["volume"])
        # Sized from the 100 ZUSD alone: the person's USDT is not cash.
        assert qty == run._fundable_entry_qty(
            CASH, close_price=USDT_ENTRY[-1].close, rules=USDT_RULES, fee_bps=run._fee_bps_for_venue("kraken")
        )

        entry = order_info(
            vol=str(qty),
            vol_exec=str(qty),
            status="closed",
            pair=ALTNAME,
            cl_ord_id=self.entry_coid,
            userref=coid_userref(self.entry_coid),
        )
        stop = order_info(
            vol=str(qty),
            vol_exec="0",
            status="open",
            pair=ALTNAME,
            side="sell",
            ordertype="stop-loss",
            refid=ENTRY_TXID,
            stopprice="0.5005",
        )
        self.transport.orders.update({ENTRY_TXID: entry, STOP_TXID: stop})
        self.transport.set_order_books(open_rows={STOP_TXID: stop}, closed_rows={ENTRY_TXID: entry})
        self.transport.balances = {"ZUSD": "0", "USDT": str(OWN_USDT + qty)}
        self.transport.on_cancel = lambda: stop.update(status="canceled")
        self.transport._responses.extend([ACCEPTED, ACCEPTED])

        self.tick(USDT_ENTRY)  # the same bar again: Kraken's record of the buy settles it
        assert self.owned() == qty
        return qty

    def assert_stop_cancelled_then_sold(self, qty: Decimal, *, since: int) -> None:
        """From call ``since`` on: the arm's stop cancelled, then ``qty`` sold, and no stop left open."""
        assert [_sent(c) for c in self.writes(since)] == [
            ("CancelOrder", STOP_TXID),
            ("AddOrder", "sell", "market", self.pair, qty),
        ]
        assert not [row for row in self.transport._book("open").values() if "stop" in row["descr"]["ordertype"]]


@pytest.fixture(params=[KEY, ALTNAME], ids=["asset-pair-key", "altname"])
def account(home, monkeypatch, live_capable_release, request):
    monkeypatch.setitem(market.ASSET_PAIRS, KEY, USDT_USD)
    monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "1")
    write_grant(home, venue="kraken", pair=request.param)
    _arm(home, pair=request.param, mode="live", starting_cash=None)
    return _UsdtAccount(home, request.param)


def test_a_live_usdt_exit_sells_exactly_the_coins_the_run_bought(account):
    qty = account.enter()
    since = len(account.transport.calls)

    for bars in USDT_HOLDS:
        account.tick(bars)
        assert Decimal(_bar_record(account.home, bars[-1].ts_ms)["owned_qty_after"]) == qty
    # Holding what it bought sends nothing: the stop Kraken lists under USDTUSD is the arm's.
    assert [_sent(c) for c in account.writes(since)] == []

    account.tick(USDT_EXIT)

    # The run read its coins under USDT: it owns what it bought, not nothing
    # and not the person's USDT beside it.
    assert Decimal(_bar_record(account.home, EXIT_BAR)["owned_qty_after"]) == qty
    account.assert_stop_cancelled_then_sold(qty, since=since)


def test_a_live_usdt_close_sells_exactly_the_coins_the_run_bought(account):
    qty = account.enter()
    since = len(account.transport.calls)

    result = run.close_position(
        venue="kraken",
        pair=account.pair,
        confirmation=account.pair,
        open_venue=lambda _armed: (account.venue(), lambda *_: USDT_HOLDS[0]),
        home=account.home,
        clock=lambda: NOW,
    )

    assert (result.code, result.requested_qty) == ("close_pending", qty)
    account.assert_stop_cancelled_then_sold(qty, since=since)


# ---- a paper XXBTZUSD arm --------------------------------------------------------------

BTC = "XXBTZUSD"
BTC_RULES = PairRules(ordermin=Decimal("0.0001"), costmin=Decimal("0.5"), lot_decimals=8, price_decimals=1)
BTC_ENTRY = _bars("60000", "60000", "61000", spread="100")
BTC_EXIT = _bars("60000", "60000", "61000", "59000", spread="100")
BTC_HOLD = _bars("60000", "60000", "61000", "62000", spread="100")


class _PaperRun:
    """A paper arm on ``XXBTZUSD``, whose Kraken balance names (``XXBT``, ``ZUSD``) are not its wallet's."""

    def __init__(self, home: Path) -> None:
        self.home = home
        self.bars = BTC_ENTRY
        _arm(home, pair=BTC, mode="paper", starting_cash=Decimal(1000))

    def venue(self) -> PaperVenue:
        return PaperVenue(
            "kraken",
            rules_provider=lambda _pair: BTC_RULES,
            candle_reader=lambda *_: list(self.bars),
            home=self.home,
            starting_cash=Decimal(1000),
            clock=lambda: NOW,
            timeframe_for_pair=lambda _pair: "1h",
        )

    def tick(self, bars: list[Candle]) -> None:
        self.bars = bars
        rc = run.tick(venue="kraken", venue_obj=self.venue(), reader=lambda *_: bars, home=self.home, clock=lambda: NOW)
        assert rc == 0

    def fills(self, side: str) -> list[Decimal]:
        wallet = json.loads((self.home / "run" / "paper-kraken.json").read_text(encoding="utf-8"))
        return [Decimal(str(f["qty"])) for f in wallet["recent_fills"] if f["side"] == side and f.get("kind") != "stop"]

    def enter(self) -> Decimal:
        self.tick(BTC_ENTRY)
        [qty] = self.fills("buy")
        return qty


@pytest.fixture
def paper(home):
    return _PaperRun(home)


def test_a_paper_xxbtzusd_exit_sells_what_it_bought(paper):
    qty = paper.enter()

    paper.tick(BTC_EXIT)

    record = _bar_record(paper.home, 3 * H)
    assert (Decimal(record["exit_qty"]), Decimal(record["owned_qty_after"])) == (qty, 0)
    assert paper.fills("sell") == [qty]


def test_a_paper_xxbtzusd_close_sells_what_it_bought(paper):
    qty = paper.enter()
    paper.bars = BTC_HOLD

    result = run.close_position(
        venue="kraken",
        pair=BTC,
        confirmation=BTC,
        open_venue=lambda _armed: (paper.venue(), lambda *_: BTC_HOLD),
        home=paper.home,
        clock=lambda: NOW,
    )

    assert (result.code, result.sold_qty) == ("position_closed", qty)
    assert paper.fills("sell") == [qty]
