"""Kraken's two names for one pair resolve to one pair, so a BTC/USD stop fill reaches its arm.

Kraken keys Get Tradable Asset Pairs and Get Ticker Information by the
asset-pair key (``XXBTZUSD``) even when asked for the requested name
(``XBTUSD``, the entry's ``altname``), and Get Trades History names a trade's
pair by that key
(https://docs.kraken.com/api-reference/market-data/get-tradable-asset-pairs,
https://docs.kraken.com/api-reference/account-data/get-trade-history).

Pins:

* ``rules`` and the size check's ticker read find the entry Kraken lists
  under the key, for the requested name or the key; order rules are read
  afresh on every call.
* ``same_pair`` says two names are one pair only when AssetPairs resolves
  both to the same entry, and different pairs when it resolves them apart or
  Kraken lists no pair by one of them. A read that fails is unknown
  (``None``), never a different pair.
* A live ``XBTUSD`` arm's protective-stop fill that Kraken reports on
  ``XXBTZUSD`` is journaled once against the entry that placed it, sells
  nothing, and a close afterwards finds nothing to sell. A sell on
  ``XXBTZUSD`` that cannot be linked holds the arm's exits, as one named
  ``XBTUSD`` would. A fill on another pair is never attributed.
* When AssetPairs cannot be read, a sell on another name is unresolved: from
  that snapshot nothing is sold, no stop is re-placed and a close refuses,
  even with unrelated base in the account, and the next tick attributes it.
  A close that finds such a sell only after cancelling the stop sells
  nothing and says the stop was cancelled.

The fake answers ``Balance`` under the names the run reads today (``XBT``,
``USD``); Kraken's own asset names there (``XXBT``, ``ZUSD``) are a separate
PARKING line, outside this file. Runs on fake transports with the release
gate patched in-process (``live_capable_release``); ``PAPER_ONLY_RELEASE``
stays True in source.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from fakes.fake_kraken import FakeKrakenTransport, order_info
from fakes.fake_kraken import RecordedCall as KrakenCall
from fakes.live_grant import write_grant

from krellbot import journal as kb_journal
from krellbot import run
from krellbot.config import ArmedPack, Config, load_config, save_config
from krellbot.execution.obligations import read_obligations
from krellbot.pack.model import Candle
from krellbot.run.reconcile import OwnershipIdentity, project_ownership
from krellbot.venues.kraken import KrakenVenue, coid_userref

KRAKEN_KEY = "FAKE_KEY_FOR_KRAKEN_TESTS"
KRAKEN_SECRET = "kQH5HW/8p1uGOVjbgWA7FunAmGO8lsSUXNsu3eow76sz84Q18fWxnyRzBHCd3pd5nE9qa99HAZtuZuj6F1huXg=="

# Two Get Tradable Asset Pairs entries as Kraken lists them: keyed by the
# asset-pair key, with the requested name as ``altname``.
ASSET_PAIRS = {
    "XXBTZUSD": {
        "altname": "XBTUSD",
        "wsname": "XBT/USD",
        "base": "XXBT",
        "quote": "ZUSD",
        "ordermin": "0.0001",
        "costmin": "0.5",
        "lot_decimals": 8,
        "pair_decimals": 1,
    },
    "XETHZUSD": {
        "altname": "ETHUSD",
        "wsname": "ETH/USD",
        "base": "XETH",
        "quote": "ZUSD",
        "ordermin": "0.002",
        "costmin": "0.5",
        "lot_decimals": 8,
        "pair_decimals": 2,
    },
}

PAIR = "XBTUSD"
KEY = "XXBTZUSD"
PACK = "kraken-pair-names"
H = 3_600_000
ENTRY_BAR = 2 * H
EXTERNAL = Decimal(100)
ENTRY_TXID = "OENTRY-AAAAA-BBBBBB"
STOP_TXID = "OSTOP-CCCCC-DDDDDD"


def _listed(name: str) -> str | None:
    """The asset-pair key Kraken lists ``name`` under: its key or its altname."""
    if name in ASSET_PAIRS:
        return name
    for key, row in ASSET_PAIRS.items():
        if row["altname"] == name:
            return key
    return None


class DocumentedKraken(FakeKrakenTransport):
    """A Kraken fake whose public and history reads use Kraken's own names.

    AssetPairs and Ticker answer under the asset-pair key, whichever listed
    name was asked; an unlisted name gets Kraken's error and no result.
    ``asset_pairs_failures`` AssetPairs reads drop as a reset connection does.
    TradesHistory rows (``trades``) name their pair by the key, and
    QueryOrders returns the rows in ``orders`` it is asked for.
    """

    def __init__(self, *, ticker_last: str = "12", **kwargs) -> None:
        super().__init__(**kwargs)
        self.last = ticker_last
        self.pairs = {key: dict(row) for key, row in ASSET_PAIRS.items()}
        self.trades: dict[str, dict] = {}
        self.orders: dict[str, dict] = {}
        self.asset_pairs_failures = 0
        self.on_cancel = None  # called when a CancelOrder arrives, before it is answered

    def get(self, url: str, headers: dict[str, str] | None = None) -> dict:
        self.gets.append(url)
        endpoint = urlsplit(url).path.rsplit("/", 1)[-1]
        if endpoint == "AssetPairs" and self.asset_pairs_failures > 0:
            self.asset_pairs_failures -= 1
            raise OSError("connection reset")
        if endpoint not in ("AssetPairs", "Ticker"):
            return {"error": [], "result": {}}
        asked = parse_qs(urlsplit(url).query).get("pair", [""])[0]
        key = _listed(asked)
        if key is None:
            return {"error": ["EQuery:Unknown asset pair"]}
        if endpoint == "AssetPairs":
            return {"error": [], "result": {key: dict(self.pairs[key])}}
        return {"error": [], "result": {key: {"c": [self.last, "1"]}}}

    def post(self, url: str, form: dict[str, str], headers: dict[str, str]) -> dict:
        endpoint = url.rsplit("/", 1)[-1]
        if endpoint == "TradesHistory":
            self.calls.append(KrakenCall(url=url, form=dict(form), headers=dict(headers)))
            return {"error": [], "result": {"trades": dict(self.trades), "count": len(self.trades)}}
        if endpoint == "CancelOrder" and self.on_cancel is not None:
            self.on_cancel()
        if endpoint == "QueryOrders":
            self.calls.append(KrakenCall(url=url, form=dict(form), headers=dict(headers)))
            asked = [txid for txid in str(form.get("txid", "")).split(",") if txid]
            return {"error": [], "result": {txid: self.orders[txid] for txid in asked if txid in self.orders}}
        return super().post(url, form, headers)


class _Unreachable:
    """A transport whose every read fails as a dropped connection does."""

    def get(self, url: str, headers: dict[str, str] | None = None) -> dict:
        raise OSError("connection reset")

    def post(self, url: str, form: dict[str, str], headers: dict[str, str]) -> dict:
        raise OSError("connection reset")


def _venue(transport, home: Path | None = None) -> KrakenVenue:
    return KrakenVenue(
        KRAKEN_KEY,
        KRAKEN_SECRET,
        transport,
        now_ms=lambda: 1_700_000_000_000,
        min_interval_ms=0,
        home=home,
    )


def _asset_pair_reads(transport: DocumentedKraken) -> list[str]:
    return [url for url in transport.gets if "/AssetPairs?" in url]


# ---- rules, ticker and names ----------------------------------------------------------


@pytest.mark.parametrize("name", [PAIR, KEY], ids=["requested-name", "asset-pair-key"])
def test_rules_read_the_entry_kraken_lists_under_the_asset_pair_key(name):
    rules = _venue(DocumentedKraken()).rules(name)

    assert rules.ordermin == Decimal("0.0001")
    assert rules.costmin == Decimal("0.5")
    assert rules.lot_decimals == 8
    assert rules.price_decimals == 1


def test_rules_are_read_afresh_on_every_call():
    transport = DocumentedKraken()
    venue = _venue(transport)

    assert venue.rules(PAIR).ordermin == Decimal("0.0001")
    transport.pairs[KEY]["ordermin"] = "0.0002"
    assert venue.rules(PAIR).ordermin == Decimal("0.0002")
    assert len(_asset_pair_reads(transport)) == 2


def test_a_pair_kraken_does_not_list_has_no_rules():
    with pytest.raises(TypeError):
        _venue(DocumentedKraken()).rules("NOPEUSD")


def test_the_size_check_reads_the_ticker_kraken_keys_by_asset_pair_key():
    transport = DocumentedKraken(ticker_last="60000")
    venue = _venue(transport)

    venue.validate_entry_with_stop("validate-coid", Decimal("0.001"), Decimal(55000), pair=PAIR)

    [add] = [c for c in transport.calls if c.url.endswith("/AddOrder")]
    assert add.form["validate"] == "true"
    assert add.form["pair"] == PAIR
    assert any("/Ticker?" in url for url in transport.gets)


def test_the_size_check_still_refuses_an_order_below_the_minimum_cost():
    transport = DocumentedKraken(ticker_last="1")
    venue = _venue(transport)

    with pytest.raises(ValueError):
        venue.validate_entry_with_stop("validate-coid", Decimal("0.001"), Decimal("0.5"), pair=PAIR)
    assert [c for c in transport.calls if c.url.endswith("/AddOrder")] == []


@pytest.mark.parametrize(
    ("a", "b", "same"),
    [
        (KEY, PAIR, True),
        (PAIR, KEY, True),
        (PAIR, PAIR, True),
        (KEY, KEY, True),
        (KEY, "XETHZUSD", False),
        (PAIR, "ETHUSD", False),
        (PAIR, "NOPEUSD", False),
        ("NOPEUSD", "NOPEUSD", True),
        ("", PAIR, False),
    ],
)
def test_same_pair_holds_only_for_names_asset_pairs_resolves_to_one_entry(a, b, same):
    assert _venue(DocumentedKraken()).same_pair(a, b) is same


def test_same_pair_reads_each_entry_once_per_adapter():
    transport = DocumentedKraken()
    venue = _venue(transport)

    for _ in range(3):
        assert venue.same_pair(KEY, PAIR)
        assert venue.same_pair("XBT/USD", PAIR)

    assert len(_asset_pair_reads(transport)) == 1


def test_same_pair_is_unknown_when_asset_pairs_cannot_be_read():
    venue = _venue(_Unreachable())

    assert venue.same_pair(KEY, PAIR) is None
    assert venue.same_pair(PAIR, PAIR) is True


def test_same_pair_is_unknown_when_one_read_drops_and_known_once_it_answers():
    transport = DocumentedKraken()
    transport.asset_pairs_failures = 1
    venue = _venue(transport)

    assert venue.same_pair(KEY, PAIR) is None
    assert venue.same_pair(KEY, PAIR) is True


class _KrakenUnavailable:
    """A Kraken whose public reads answer with a service error and no result."""

    def get(self, url: str, headers: dict[str, str] | None = None) -> dict:
        return {"error": ["EService:Unavailable"]}

    def post(self, url: str, form: dict[str, str], headers: dict[str, str]) -> dict:
        return {"error": ["EService:Unavailable"]}


def test_same_pair_is_unknown_when_kraken_answers_with_a_service_error():
    assert _venue(_KrakenUnavailable()).same_pair(KEY, PAIR) is None


def test_a_name_kraken_does_not_list_is_another_pair_even_when_the_other_read_drops():
    transport = DocumentedKraken()
    transport.asset_pairs_failures = 1
    venue = _venue(transport)

    assert venue.same_pair(KEY, "NOPEUSD") is False


# ---- a live XBTUSD arm ----------------------------------------------------------------


def _candle(ts_ms: int, close: str) -> Candle:
    c = Decimal(close)
    return Candle(ts_ms=ts_ms, open=c, high=c + 1, low=c - 1, close=c, volume=Decimal(100))


# The pack enters when close crosses above sma2 and exits when it crosses below.
ENTRY_BARS = [_candle(0, "10"), _candle(H, "10"), _candle(ENTRY_BAR, "12")]


def _bars(*closes: str) -> list[Candle]:
    return [*ENTRY_BARS, *(_candle((3 + i) * H, close) for i, close in enumerate(closes))]


def _arm(home: Path) -> None:
    pack = {
        "schema_version": 1,
        "id": PACK,
        "version": "1.0.0",
        "label": "Kraken pair names",
        "author": "krellbot tests",
        "timeframe": "1h",
        "indicators": {"sma2": {"fn": "sma", "src": "close", "len": 2}},
        "entry": ["close", "crosses_above", "sma2"],
        "exit": ["close", "crosses_below", "sma2"],
        "risk": {"max_account_pct": 100, "stop": {"type": "pct", "pct": 50}},
        "markets": [{"venue": "kraken", "pair": PAIR}],
    }
    pack_path = home / f"{PACK}.json"
    pack_path.write_text(json.dumps(pack), encoding="utf-8")
    armed = ArmedPack(
        pack_path=str(pack_path),
        pack_sha256="0" * 64,
        pack_id=PACK,
        pack_version="1.0.0",
        venue="kraken",
        pair=PAIR,
        cap=Decimal(100),
        stop=Decimal(5),
        mode="live",
        starting_cash=Decimal(100),
        requires_license=False,
        armed_at_ts=1,
    )
    save_config(home, Config(armed=[armed]))


def _trade(ordertxid: str, vol: Decimal, *, pair: str = KEY, ordertype: str = "stop-loss") -> dict:
    """One documented TradesHistory row; Kraken names its pair by the asset-pair key."""
    return {
        "ordertxid": ordertxid,
        "postxid": "TKH2SE-M7IF5-CFI7LT",
        "pair": pair,
        "time": 1_700_000_100.25,
        "type": "sell",
        "ordertype": ordertype,
        "price": "6.0",
        "cost": str(vol * 6),
        "fee": "0.01",
        "vol": str(vol),
        "margin": "0.00000",
        "misc": "",
        "trade_id": 4_242,
        "maker": False,
    }


class _Arm:
    """A live XBTUSD arm on the documented Kraken fake, entered with its stop resting."""

    def __init__(self, home: Path) -> None:
        self.home = home
        self.entry_coid = run.coid_for(
            pack_id=PACK, pack_version="1.0.0", venue="kraken", pair=PAIR, bar_ts=ENTRY_BAR, intent="entry"
        )
        self.transport = DocumentedKraken(
            responses=[{"error": [], "result": {"descr": {"order": "buy XBTUSD @ market"}, "txid": [ENTRY_TXID]}}],
            balances={"USD": "100"},
        )
        self.qty = Decimal(0)

    def venue(self) -> KrakenVenue:
        return _venue(self.transport, self.home)

    def tick(self, bars: list[Candle], venue: KrakenVenue | None = None) -> None:
        rc = run.tick(
            venue="kraken",
            venue_obj=venue or self.venue(),
            reader=lambda *_: bars,
            home=self.home,
            clock=lambda: 1_700_000_000,
        )
        assert rc == 0

    def _entry_row(self) -> dict:
        # Open and closed order rows name the pair by its altname.
        return order_info(
            vol=str(self.qty),
            vol_exec=str(self.qty),
            status="closed",
            pair=PAIR,
            cl_ord_id=self.entry_coid,
            userref=coid_userref(self.entry_coid),
        )

    def _stop_row(self, *, executed: bool) -> dict:
        return order_info(
            vol=str(self.qty),
            vol_exec=str(self.qty if executed else 0),
            status="closed" if executed else "open",
            pair=PAIR,
            side="sell",
            ordertype="stop-loss",
            refid=ENTRY_TXID,
            stopprice="6.0",
        )

    def enter(self) -> Decimal:
        self.tick(ENTRY_BARS)
        [add] = self.adds()
        self.qty = Decimal(add.form["volume"])
        self.transport.orders[ENTRY_TXID] = self._entry_row()
        stop = self._stop_row(executed=False)
        self.transport.orders[STOP_TXID] = stop
        self.transport.set_order_books(open_rows={STOP_TXID: stop}, closed_rows={ENTRY_TXID: self._entry_row()})
        self.transport.balances["XBT"] = str(self.qty + EXTERNAL)
        self.tick(ENTRY_BARS)
        return self.qty

    def stop_fills(self, *, pair: str = KEY) -> None:
        """The protective stop executes in full; Kraken's trade names ``pair``."""
        stop = self._stop_row(executed=True)
        self.transport.orders[STOP_TXID] = stop
        self.transport.set_order_books(closed_rows={ENTRY_TXID: self._entry_row(), STOP_TXID: stop})
        self.transport.trades["TSTOP0-AAAAA-BBBBBB"] = _trade(STOP_TXID, self.qty, pair=pair)
        self.transport.balances["XBT"] = str(EXTERNAL)

    def stop_fills_part(self, part: Decimal, *, resting: bool) -> None:
        """The stop executes ``part`` on the key; ``resting`` leaves the rest open, else it is cancelled."""
        stop = order_info(
            vol=str(self.qty),
            vol_exec=str(part),
            status="open" if resting else "canceled",
            pair=PAIR,
            side="sell",
            ordertype="stop-loss",
            refid=ENTRY_TXID,
            stopprice="6.0",
        )
        self.transport.orders[STOP_TXID] = stop
        if resting:
            self.transport.set_order_books(open_rows={STOP_TXID: stop}, closed_rows={ENTRY_TXID: self._entry_row()})
        else:
            self.transport.set_order_books(closed_rows={ENTRY_TXID: self._entry_row(), STOP_TXID: stop})
        self.transport.trades["TSTOP0-AAAAA-BBBBBB"] = _trade(STOP_TXID, part)

    def unlinkable_sell(self, qty: Decimal) -> None:
        """A sell stop with no ``cl_ord_id`` and no ``refid`` executes ``qty`` on the key."""
        self.transport.orders["OEDITED-EEEEE-FFFFFF"] = order_info(
            vol=str(qty), vol_exec=str(qty), status="closed", pair=PAIR, side="sell", ordertype="stop-loss"
        )
        self.transport.trades["TUNLINK-AAAAA-BBBBBB"] = _trade("OEDITED-EEEEE-FFFFFF", qty)
        self.transport.set_order_books(closed_rows={ENTRY_TXID: self._entry_row()})
        self.transport.balances["XBT"] = str(self.qty + EXTERNAL - qty)

    def adds(self) -> list:
        return [c for c in self.transport.calls if c.url.endswith("/AddOrder")]

    def sells(self) -> list[Decimal]:
        return [Decimal(c.form["volume"]) for c in self.adds() if c.form.get("type") == "sell"]


IDENTITY = OwnershipIdentity(pack_id=PACK, venue="kraken", pair=PAIR, mode="live")


@pytest.fixture
def arm(home, monkeypatch, live_capable_release):
    monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "1")
    write_grant(home, venue="kraken", pair=PAIR)
    _arm(home)
    return _Arm(home)


def _bar_record(home: Path, bar_ts: int) -> dict:
    [record] = [
        r["detail"]
        for r in kb_journal.read_records_lenient(home)
        if r.get("kind") == "tick"
        and r.get("bar_ts") == bar_ts
        and (r.get("detail") or {}).get("reason") != run.RECONCILED_REASON
    ]
    return record


def _stop_records(home: Path) -> list[dict]:
    return [
        r["detail"]
        for r in kb_journal.read_records_lenient(home)
        if r.get("kind") == "tick" and r.get("pack") == PACK and (r.get("detail") or {}).get("stop_fill_ids")
    ]


def _holds(home: Path) -> list:
    return [o for o in read_obligations(home).unresolved if o.kind == run.UNLINKED_SELL_KIND]


def test_a_stop_fill_kraken_names_by_its_key_is_journaled_once_against_the_xbtusd_entry(arm):
    qty = arm.enter()
    assert qty > 0
    assert project_ownership(arm.home, IDENTITY).attributable_qty == qty

    arm.stop_fills()
    venue = arm.venue()
    arm.tick(_bars("13"), venue)
    arm.tick(_bars("13", "14"), venue)  # the same adapter snapshots again
    arm.tick(_bars("13", "14", "10"))  # a restart; the pack's exit bar

    record = _bar_record(arm.home, 3 * H)
    assert Decimal(record["stop_qty"]) == qty
    assert record["stop_fill_ids"] == ["TSTOP0-AAAAA-BBBBBB"]
    assert Decimal(record["owned_qty_after"]) == 0
    assert len(_stop_records(arm.home)) == 1
    assert project_ownership(arm.home, IDENTITY).attributable_qty == 0
    assert _holds(arm.home) == []
    assert arm.sells() == []  # neither a repair nor the exit sold external units


def test_a_stop_fill_named_by_the_requested_name_is_still_attributed(arm):
    qty = arm.enter()

    arm.stop_fills(pair=PAIR)
    arm.tick(_bars("13"))

    assert Decimal(_bar_record(arm.home, 3 * H)["stop_qty"]) == qty
    assert project_ownership(arm.home, IDENTITY).attributable_qty == 0
    assert arm.sells() == []


def test_a_sell_on_another_pair_is_never_attributed_to_the_xbtusd_arm(arm):
    qty = arm.enter()
    eth_stop = order_info(
        vol="2", vol_exec="2", status="closed", pair="ETHUSD", side="sell", ordertype="stop-loss", refid=ENTRY_TXID
    )
    arm.transport.orders["OETHSTOP-11111-111111"] = eth_stop
    arm.transport.trades["TETH-AAAAA-AAAAAA"] = _trade("OETHSTOP-11111-111111", Decimal(2), pair="XETHZUSD")

    arm.tick(_bars("13"))

    record = _bar_record(arm.home, 3 * H)
    assert Decimal(record["stop_qty"]) == 0
    assert "stop_fill_ids" not in record
    assert project_ownership(arm.home, IDENTITY).attributable_qty == qty
    assert _holds(arm.home) == []


def test_an_unlinkable_sell_kraken_names_by_its_key_holds_the_xbtusd_arms_exits(arm):
    qty = arm.enter()
    arm.unlinkable_sell((qty / 4).quantize(Decimal("0.00000001")))

    arm.tick(_bars("13", "10"))  # the pack's exit bar

    [hold] = _holds(arm.home)
    assert hold.kind == run.UNLINKED_SELL_KIND
    assert arm.sells() == []
    assert project_ownership(arm.home, IDENTITY).attributable_qty == qty


def test_a_close_after_a_stop_fill_named_by_its_key_sells_nothing(arm):
    arm.enter()
    arm.stop_fills()
    adds_before = len(arm.adds())

    result = run.close_position(
        venue="kraken",
        pair=PAIR,
        confirmation=PAIR,
        open_venue=lambda _armed: (arm.venue(), lambda *_: _bars("13")),
        home=arm.home,
    )

    assert result.code == "nothing_to_close"
    assert len(arm.adds()) == adds_before
    assert arm.sells() == []


# ---- a sell whose pair cannot be checked ------------------------------------------------


def _stop_adds(arm: _Arm) -> list:
    return [c for c in arm.adds() if c.form.get("ordertype") == "stop-loss"]


def test_a_sell_whose_pair_cannot_be_checked_holds_the_exit_until_the_next_tick(arm):
    qty = arm.enter()
    adds_before = len(arm.adds())
    arm.stop_fills()  # the account still holds EXTERNAL XBT that is not the strategy's
    arm.transport.asset_pairs_failures = 1  # the cold adapter's first AssetPairs read drops

    arm.tick(_bars("13", "10"))  # the pack's exit bar

    record = _bar_record(arm.home, 4 * H)
    assert record["sells_pair_unresolved"] == ["TSTOP0-AAAAA-BBBBBB"]
    assert record["intent_refused"] == run.OWNERSHIP_AMBIGUOUS
    assert Decimal(record["stop_qty"]) == 0
    assert Decimal(record["exit_qty"]) == 0
    assert arm.sells() == []  # the exit would have sold external units
    assert len(arm.adds()) == adds_before
    assert project_ownership(arm.home, IDENTITY).attributable_qty == qty
    assert _holds(arm.home) == []  # nothing for an operator to resolve: the next tick checks again

    arm.tick(_bars("13", "10", "9"))  # AssetPairs answers again

    record = _bar_record(arm.home, 5 * H)
    assert Decimal(record["stop_qty"]) == qty
    assert record["stop_fill_ids"] == ["TSTOP0-AAAAA-BBBBBB"]
    assert "sells_pair_unresolved" not in record
    assert len(_stop_records(arm.home)) == 1
    assert project_ownership(arm.home, IDENTITY).attributable_qty == 0
    assert arm.sells() == []
    assert len(arm.adds()) == adds_before


def test_a_sell_whose_pair_cannot_be_checked_places_no_replacement_stop(arm):
    arm.enter()
    stops_before = len(_stop_adds(arm))
    adds_before = len(arm.adds())
    arm.stop_fills()  # no stop rests now; EXTERNAL XBT remains
    arm.transport.asset_pairs_failures = 1

    arm.tick(_bars("13"))  # not an exit bar: a missing stop would be re-placed

    assert _bar_record(arm.home, 3 * H)["sells_pair_unresolved"] == ["TSTOP0-AAAAA-BBBBBB"]
    assert len(_stop_adds(arm)) == stops_before
    assert len(arm.adds()) == adds_before
    assert arm.sells() == []


def test_a_close_refuses_while_a_sells_pair_cannot_be_checked(arm):
    arm.enter()
    arm.stop_fills()
    arm.transport.asset_pairs_failures = 1
    adds_before = len(arm.adds())
    calls_before = len(arm.transport.calls)

    result = run.close_position(
        venue="kraken",
        pair=PAIR,
        confirmation=PAIR,
        open_venue=lambda _armed: (arm.venue(), lambda *_: _bars("13")),
        home=arm.home,
    )

    assert result.code == run.OWNERSHIP_AMBIGUOUS
    assert len(arm.adds()) == adds_before
    assert not [c for c in arm.transport.calls[calls_before:] if c.url.endswith(("/CancelOrder", "/CancelAll"))]
    assert arm.sells() == []


@pytest.mark.parametrize("other_base_arrives", [True, False], ids=["balance-masked", "balance-drops"])
def test_a_close_sells_nothing_when_a_sell_it_cannot_check_shows_after_the_stop_is_cancelled(arm, other_base_arrives):
    qty = arm.enter()
    adds_before = len(arm.adds())

    def stop_fills_first() -> None:
        # The stop executes just before the cancel reaches it; then AssetPairs
        # drops the read that would name the sell. The account's XBT either
        # looks unchanged, because base that is not the strategy's arrives
        # meanwhile, or drops to that base.
        arm.stop_fills()
        if other_base_arrives:
            arm.transport.balances["XBT"] = str(qty + EXTERNAL)
        arm.transport.asset_pairs_failures = 1
        arm.transport.on_cancel = None

    arm.transport.on_cancel = stop_fills_first

    result = run.close_position(
        venue="kraken",
        pair=PAIR,
        confirmation=PAIR,
        open_venue=lambda _armed: (arm.venue(), lambda *_: _bars("13")),
        home=arm.home,
    )

    assert [c for c in arm.transport.calls if c.url.endswith("/CancelOrder")]  # the stop was cancelled first
    assert result.code == run.CLOSE_HELD
    assert result.effect == "changed"
    assert "stop was cancelled" in result.message
    assert len(arm.adds()) == adds_before
    assert arm.sells() == []
    assert project_ownership(arm.home, IDENTITY).attributable_qty == qty


# ---- a stop fill confirmed only after the cancel ----------------------------------------


def _close(arm: _Arm) -> run.ClosePositionResult:
    return run.close_position(
        venue="kraken",
        pair=PAIR,
        confirmation=PAIR,
        open_venue=lambda _armed: (arm.venue(), lambda *_: _bars("13")),
        home=arm.home,
    )


@pytest.mark.parametrize("other_base_arrives", [False, True], ids=["balance-drops", "balance-masked"])
def test_a_close_sells_nothing_when_the_stop_fills_in_full_just_before_the_cancel(arm, other_base_arrives):
    qty = arm.enter()
    adds_before = len(arm.adds())

    def stop_fills_first() -> None:
        # The stop executes in full just before the cancel reaches it, and
        # AssetPairs answers, so the fill is this arm's. The account's XBT
        # either drops to the base that is not the strategy's, or other base
        # arrives meanwhile and it looks unchanged.
        arm.stop_fills()
        if other_base_arrives:
            arm.transport.balances["XBT"] = str(qty + EXTERNAL)
        arm.transport.on_cancel = None

    arm.transport.on_cancel = stop_fills_first

    result = _close(arm)

    assert [c for c in arm.transport.calls if c.url.endswith("/CancelOrder")]
    assert result.code == run.CLOSED_BY_STOP
    assert result.ok is True
    assert result.effect == "changed"
    assert "stop sold" in result.message
    assert len(arm.adds()) == adds_before
    assert arm.sells() == []  # the whole position went with the stop; the XBT left is not the strategy's

    # The operator's close stands: new buys stay held, even on a bar that would enter.
    [armed] = load_config(arm.home).armed
    assert armed.closed_by_operator_at is not None
    arm.tick(_bars("8", "12"))  # close crosses above sma2 again on the last bar
    assert [c for c in arm.adds()[adds_before:] if c.form.get("type") == "buy"] == []
    assert project_ownership(arm.home, IDENTITY).attributable_qty == 0


@pytest.mark.parametrize("other_base_arrives", [False, True], ids=["balance-drops", "balance-masked"])
def test_a_stop_fill_that_covers_only_a_balance_short_of_the_journal_is_not_reported_as_a_close(
    arm, other_base_arrives
):
    qty = arm.enter()
    held = (qty * 2 / 5).quantize(Decimal("0.00000001"))
    arm.transport.balances["XBT"] = str(held)  # the account shows less than the journal attributes
    adds_before = len(arm.adds())

    def stop_fills_what_the_balance_showed() -> None:
        # The stop executes the XBT the account showed just before the cancel
        # takes the rest. The account's XBT either drops to nothing or other
        # base arrives meanwhile and it looks unchanged.
        arm.stop_fills_part(held, resting=False)
        arm.transport.balances["XBT"] = str(held if other_base_arrives else 0)
        arm.transport.on_cancel = None

    arm.transport.on_cancel = stop_fills_what_the_balance_showed

    result = _close(arm)

    assert [c for c in arm.transport.calls if c.url.endswith("/CancelOrder")]
    assert result.code == run.CLOSE_UNRESOLVED
    assert result.ok is False
    assert result.effect == "changed"
    assert "journal" in result.message
    assert len(arm.adds()) == adds_before  # nothing more is sold
    [armed] = load_config(arm.home).armed
    assert armed.closed_by_operator_at is not None  # new buys stay held


def test_a_close_sells_only_what_a_stop_fill_just_before_the_cancel_left(arm):
    qty = arm.enter()
    part = (qty / 4).quantize(Decimal("0.00000001"))

    def stop_fills_part_first() -> None:
        # A quarter of the stop executes before the cancel takes the rest, and
        # the same amount of other base arrives, so the account's XBT looks unchanged.
        arm.stop_fills_part(part, resting=False)
        arm.transport.balances["XBT"] = str(qty + EXTERNAL)
        arm.transport.on_cancel = None

    arm.transport.on_cancel = stop_fills_part_first

    result = _close(arm)

    assert result.code == "close_pending"
    assert result.requested_qty == qty - part
    assert arm.sells() == [qty - part]


def test_a_stop_fill_seen_before_the_cancel_comes_off_the_close_once(arm):
    qty = arm.enter()
    part = (qty / 4).quantize(Decimal("0.00000001"))
    arm.stop_fills_part(part, resting=True)  # the rest of the stop still rests
    arm.transport.balances["XBT"] = str(qty - part + EXTERNAL)

    def cancel_takes_the_rest() -> None:
        arm.stop_fills_part(part, resting=False)  # the same fill, still in the trade history
        arm.transport.on_cancel = None

    arm.transport.on_cancel = cancel_takes_the_rest

    result = _close(arm)

    assert result.code == "close_pending"
    assert result.requested_qty == qty - part
    assert arm.sells() == [qty - part]
