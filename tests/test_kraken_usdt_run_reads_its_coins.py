"""A live Kraken USDT/USD run reads, owns and sells its own coins; a paper run keeps its wallet's names.

Kraken keys Get Tradable Asset Pairs by the asset-pair key and names open
and closed order rows by the pair's ``altname``
(https://docs.kraken.com/api-reference/market-data/get-tradable-asset-pairs,
https://docs.kraken.com/api-reference/account-data/get-open-orders). For
USDT/USD the key is ``USDTZUSD`` and the altname ``USDTUSD``, and ``Balance``
lists the coins as ``USDT`` and the dollars as ``ZUSD``. The key puts a newer
asset's name before a legacy quote code, so its ordinary split,
``USDTZ``/``USD``, names no balance at all.

Pins:

* ``balance_assets`` reads both names of USDT/USD as ``USDT`` and ``ZUSD``.
  Names that only look alike keep the keys they had.
* A live arm on either name, armed without reserved cash as production live
  arms are, on an account that also holds USDT of the person's own: the
  entry is sized from ZUSD, the run counts what it bought as owned, and the
  exit and Close each sell exactly that, never the person's USDT.
* A paper arm on ``XXBTZUSD`` keeps the names its own wallet uses
  (``XXBTZ``, ``USD``): its exit and Close sell what it bought. Kraken's
  balance names are for live arms only.

What a live arm does with its own stop while Kraken names it by the altname
(whether it repairs it, and whether it cancels it before a sale) is
M46.F16's, and nothing here asserts it either way. The fake never renames
an order row to the arm's pair. Runs on fake transports with the release
gate patched in-process (``live_capable_release``); ``PAPER_ONLY_RELEASE``
stays True in source.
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
NOW = 1_700_000_000
CASH = Decimal(100)  # ZUSD
OWN_USDT = Decimal(250)  # USDT the person held before the arm: never the strategy's
ENTRY_TXID = "OENTRY-AAAAA-BBBBBB"
STOP_TXID = "OSTOP-CCCCC-DDDDDD"
# Kraken's answer to an order or a cancel. Two follow the buy: the sale takes one, and a
# cancel of the stop before it, when one is sent, takes the other.
ACCEPTED = {"error": [], "result": {"count": 1, "txid": ["OSELL0-11111-222222"]}}

# Kraken's own names for the assets below, and names a wrong split would pick instead.
BALANCES = {"USDT", "ZUSD", "ZEUR", "CHF", "XXBT", "XETH", "AI16Z", "SUI", "XTZ"} | {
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


USDT_ENTRY = _bars("0.9990", "0.9990", "1.0010", spread="0.0005")
USDT_EXIT = _bars("0.9990", "0.9990", "1.0010", "0.9980", spread="0.0005")
USDT_HOLD = _bars("0.9990", "0.9990", "1.0010", "1.0020", spread="0.0005")
# What the 100 ZUSD alone buys at the entry bar's close, as the tick sizes a full-cap entry.
ENTRY_QTY = run._fundable_entry_qty(
    CASH, close_price=USDT_ENTRY[-1].close, rules=USDT_RULES, fee_bps=run._fee_bps_for_venue("kraken")
)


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
    ],
)
def test_names_that_only_look_alike_keep_their_keys(pair, keys):
    assert balance_assets(pair, run._base_quote(pair), BALANCES) == keys


# ---- a live USDT/USD arm ---------------------------------------------------------------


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

    def adds(self) -> list:
        return [c for c in self.transport.calls if c.url.endswith("/AddOrder")]

    def market_sells(self) -> list[Decimal]:
        return [
            Decimal(c.form["volume"])
            for c in self.adds()
            if c.form.get("type") == "sell" and c.form.get("ordertype") == "market"
        ]

    def owned(self) -> Decimal:
        identity = OwnershipIdentity(pack_id=PACK, venue="kraken", pair=self.pair, mode="live")
        return project_ownership(self.home, identity).attributable_qty

    def enter(self) -> Decimal:
        """Buy on the entry bar; Kraken then shows the buy executed, its stop resting and the coins held."""
        self.tick(USDT_ENTRY)
        [buy] = self.adds()
        assert (buy.form["type"], buy.form["ordertype"], buy.form["pair"]) == ("buy", "market", self.pair)
        qty = Decimal(buy.form["volume"])
        # Sized from the 100 ZUSD alone: the person's USDT is not cash.
        assert qty == ENTRY_QTY
        self._bought(qty)
        self.tick(USDT_ENTRY)  # the same bar again: Kraken's record of the buy settles it
        assert self.owned() == qty
        return qty

    def holding(self, qty: Decimal) -> None:
        """The arm's entry of ``qty`` already settled, journaled as the engine journals it, and Kraken after the buy.

        A close refuses while any intent on the venue is open, and an entry
        on the asset-pair key settles only once its stop is recognized under
        the altname (M46.F16), so a close starts from the settled entry.
        """
        kb_journal.append(
            {
                "ts": 2,
                "kind": "tick",
                "venue": "kraken",
                "pack": PACK,
                "bar_ts": ENTRY_BAR,
                "detail": {
                    "pair": self.pair,
                    "mode": "live",
                    "reason": "entry",
                    "entry_qty": str(qty),
                    "exit_qty": "0",
                    "stop_qty": "0",
                    "entry_coid": self.entry_coid,
                },
            }
        )
        self._bought(qty)
        assert self.owned() == qty

    def _bought(self, qty: Decimal) -> None:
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


@pytest.fixture(params=[KEY, ALTNAME], ids=["asset-pair-key", "altname"])
def account(home, monkeypatch, live_capable_release, request):
    monkeypatch.setitem(market.ASSET_PAIRS, KEY, USDT_USD)
    monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "1")
    write_grant(home, venue="kraken", pair=request.param)
    _arm(home, pair=request.param, mode="live", starting_cash=None)
    return _UsdtAccount(home, request.param)


def test_a_live_usdt_exit_sells_exactly_the_coins_the_run_bought(account):
    qty = account.enter()

    account.tick(USDT_EXIT)

    # The run read its coins under USDT: it owns what it bought, not nothing
    # and not the person's USDT beside it, and sells exactly that.
    assert Decimal(_bar_record(account.home, 3 * H)["owned_qty_after"]) == qty
    assert account.market_sells() == [qty]
    assert {c.form["pair"] for c in account.adds()} == {account.pair}


def test_a_live_usdt_close_sells_exactly_the_coins_the_run_bought(account):
    qty = ENTRY_QTY
    account.holding(qty)

    result = run.close_position(
        venue="kraken",
        pair=account.pair,
        confirmation=account.pair,
        open_venue=lambda _armed: (account.venue(), lambda *_: USDT_HOLD),
        home=account.home,
        clock=lambda: NOW,
    )

    assert result.code == "close_pending"
    assert result.requested_qty == qty
    assert account.market_sells() == [qty]
    assert {c.form["pair"] for c in account.adds()} == {account.pair}


# ---- a paper XXBTZUSD arm --------------------------------------------------------------

BTC = "XXBTZUSD"
BTC_RULES = PairRules(ordermin=Decimal("0.0001"), costmin=Decimal("0.5"), lot_decimals=8, price_decimals=1)
BTC_ENTRY = _bars("60000", "60000", "61000", spread="100")
BTC_EXIT = _bars("60000", "60000", "61000", "59000", spread="100")
BTC_HOLD = _bars("60000", "60000", "61000", "62000", spread="100")


class _PaperRun:
    """A paper arm on ``XXBTZUSD``; its wallet splits the pair as ``XXBTZ``/``USD``."""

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

    def wallet(self) -> dict:
        return json.loads((self.home / "run" / "paper-kraken.json").read_text(encoding="utf-8"))

    def sells(self) -> list[Decimal]:
        fills = self.wallet()["recent_fills"]
        return [Decimal(str(f["qty"])) for f in fills if f["side"] == "sell" and f.get("kind") != "stop"]

    def enter(self) -> Decimal:
        self.tick(BTC_ENTRY)
        [buy] = [f for f in self.wallet()["recent_fills"] if f["side"] == "buy"]
        qty = Decimal(str(buy["qty"]))
        balances = self.wallet()["balances"]
        assert qty > 0
        assert Decimal(str(balances["XXBTZ"])) == qty
        assert not {"XBT", "XXBT"} & balances.keys()
        return qty


@pytest.fixture
def paper(home):
    return _PaperRun(home)


def test_a_paper_xxbtzusd_exit_sells_what_its_wallet_holds_under_xxbtz(paper):
    qty = paper.enter()

    paper.tick(BTC_EXIT)

    record = _bar_record(paper.home, 3 * H)
    assert Decimal(record["exit_qty"]) == qty
    assert Decimal(record["owned_qty_after"]) == 0
    assert paper.sells() == [qty]
    assert Decimal(str(paper.wallet()["balances"]["XXBTZ"])) == 0


def test_a_paper_xxbtzusd_close_sells_what_its_wallet_holds_under_xxbtz(paper):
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

    assert result.code == "position_closed"
    assert result.sold_qty == qty
    assert paper.sells() == [qty]
    assert Decimal(str(paper.wallet()["balances"]["XXBTZ"])) == 0
