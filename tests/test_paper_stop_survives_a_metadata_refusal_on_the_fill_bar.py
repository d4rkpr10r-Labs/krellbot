"""A paper stop whose fill bar meets a refused rules read fills on that bar once the rules are back.

The paper wallet fills a resting stop on the first closed bar whose low
touches it, at min(stop, open) less 5 bps sell slippage
(``PaperVenue._apply_triggered_stops``). Recording that fill reads the pair's
instrument rules. When the read refuses, for example because the saved
instrument terms are past ``usable_until`` and their refresh failed, the
wallet leaves that bar unsettled. A write the same wallet makes before the
terms come back (here another run raising its own stop) saves the bar cursor
where it was, so the next read, by the same wallet or by the next tick's
wallet loaded from the saved file, fills the stop on that bar exactly once,
with the amounts a read with no refusal gives.

Kraken and Binance paper wallets, the tick's own rules provider
(``build_paper_rules_provider``) over a fixture instrument snapshot,
hand-made 1h bars on a pinned clock and an isolated home: no network, no
keys, paper only.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest

from krellbot.application.paper import build_paper_rules_provider
from krellbot.data.instruments import (
    METADATA_STALE,
    SCHEMA_VERSION,
    InstrumentMetadataError,
    InstrumentRulesSnapshot,
    InstrumentRulesV1,
)
from krellbot.pack.model import Candle
from krellbot.venues.paper import PaperVenue

HOUR_MS = 3_600_000
ENTRY_BAR = 1_700_000_000_000
# Opens at 9.2, under the 9.5 stop: the stop fills here at 9.2 x 0.9995 = 9.1954.
GAP_BAR = ENTRY_BAR + HOUR_MS
# Back above the stop (low 9.55): it fills nothing.
NEXT_BAR = GAP_BAR + HOUR_MS
ENTRY = ("10", "10.2", "9.9", "10")
GAP = ("9.2", "9.3", "9.0", "9.1")
RECOVERY = ("9.6", "10.0", "9.55", "9.9")

SUI_STOP = Decimal("9.5")
ETH_STOP = Decimal(18)
ETH_RAISED_STOP = Decimal(19)

# venue: (quote asset, fee on the stop sale, quote cash once it is sold).
# Buys: 10 SUI at 10 x 1.0005 = 10.0050 and 2 ETH at 20.0100 from 1000 cash.
# Stop sale: 10 SUI at 9.1954 = 91.954. Fees are rounded down to the 0.0001
# price step. Kraken (40 bps): 1000 - 100.05 - 0.4002 - 40.02 - 0.16
# + 91.954 - 0.3678 = 950.956. Binance (10 bps): 1000 - 100.05 - 0.1
# - 40.02 - 0.04 + 91.954 - 0.0919 = 951.6521.
MARKETS = {
    "kraken": ("USD", Decimal("0.3678"), Decimal("950.956")),
    "binance": ("USDT", Decimal("0.0919"), Decimal("951.6521")),
}
_AMOUNTS = ("qty", "price", "stop_price", "fee")


def _terms(venue: str, pair: str, base: str, quote: str, *, usable: bool) -> InstrumentRulesV1:
    return InstrumentRulesV1(
        schema_version=SCHEMA_VERSION,
        venue=venue,
        canonical_pair=pair,
        venue_symbol=pair,
        base_asset=base,
        quote_asset=quote,
        min_quantity="0.1",
        min_notional="1",
        quantity_increment="0.00001",
        price_increment="0.0001",
        source={
            "endpoint": "fixture://paper-stop-terms",
            "retrieved_at": "2020-01-01T00:00:00Z",
            "source_version": "paper-stop-terms",
            "payload_sha256": "0" * 64,
        },
        usable_until="2099-01-01T00:00:00Z" if usable else "2020-01-01T00:00:00Z",
    )


def _bar(ts_ms: int, o: str, h: str, low: str, c: str) -> Candle:
    return Candle(
        ts_ms=ts_ms, open=Decimal(o), high=Decimal(h), low=Decimal(low), close=Decimal(c), volume=Decimal(100)
    )


class _Desk:
    """One paper wallet on ``venue`` holding SUI and ETH runs, over hand-made 1h bars and saved instrument terms."""

    def __init__(self, home: Path, venue: str) -> None:
        self.home = home
        self.venue = venue
        self.quote = MARKETS[venue][0]
        self.sui = f"SUI{self.quote}"
        self.eth = f"ETH{self.quote}"
        self.feed: dict[str, list[Candle]] = {self.sui: [], self.eth: []}
        self.now_ms = 0
        self.terms(sui_usable=True)
        self.close_bar(ENTRY_BAR, sui=ENTRY)

    def terms(self, *, sui_usable: bool) -> None:
        """Save both pairs' instrument terms; SUI's are past ``usable_until`` unless ``sui_usable``."""
        records = {
            self.sui: _terms(self.venue, self.sui, "SUI", self.quote, usable=sui_usable),
            self.eth: _terms(self.venue, self.eth, "ETH", self.quote, usable=True),
        }
        InstrumentRulesSnapshot(self.home).write({self.venue: records})

    def close_bar(self, ts_ms: int, *, sui: tuple[str, str, str, str]) -> None:
        """Add the 1h bar at ``ts_ms`` on both pairs and move the clock to its close. ETH stays above its stop."""
        self.feed[self.sui].append(_bar(ts_ms, *sui))
        self.feed[self.eth].append(_bar(ts_ms, "20", "20.5", "19.8", "20"))
        self.now_ms = ts_ms + HOUR_MS

    def wallet(self) -> PaperVenue:
        """The wallet as a paper tick builds it, with the tick's rules provider over the saved terms."""
        return PaperVenue(
            self.venue,
            rules_provider=build_paper_rules_provider(self.home, self.venue),
            candle_reader=lambda _venue, pair: list(self.feed[pair]),
            home=self.home,
            starting_cash=Decimal(1000),
            clock=lambda: self.now_ms / 1000,
            timeframe_for_pair=lambda _pair: "1h",
        )

    def open_positions(self) -> PaperVenue:
        wallet = self.wallet()
        wallet.place_entry_with_stop("sui-entry", Decimal(10), SUI_STOP, pair=self.sui)
        wallet.place_entry_with_stop("eth-entry", Decimal(2), ETH_STOP, pair=self.eth)
        return wallet

    def saved_bytes(self) -> bytes:
        return (self.home / "run" / f"paper-{self.venue}.json").read_bytes()

    def saved(self) -> dict:
        return json.loads(self.saved_bytes())


def _amounts(row: dict) -> dict:
    """A saved fill with its amounts read as Decimals and its time left out."""
    return {key: Decimal(value) if key in _AMOUNTS else value for key, value in row.items() if key != "ts_ms"}


def _assert_stopped_once_on_the_gap_bar(desk: _Desk, wallet: PaperVenue) -> None:
    """The SUI stop filled on the gap bar once, at the modeled price, and the wallet holds exactly one sale."""
    _, fee, cash = MARKETS[desk.venue]
    fill_id = f"stop-{desk.sui}-{GAP_BAR}"

    truth = wallet.snapshot()
    sells = [(f.id, f.order_coid, f.qty, f.price) for f in truth.recent_fills if f.side == "sell"]
    assert sells == [(fill_id, "sui-entry", Decimal(10), Decimal("9.1954"))]
    assert [(o.coid, o.pair, o.stop_price) for o in truth.open_orders] == [("eth-entry", desk.eth, ETH_RAISED_STOP)]

    saved = desk.saved()
    assert [_amounts(f) for f in saved["recent_fills"] if f["side"] == "sell"] == [
        {
            "id": fill_id,
            "coid": fill_id,
            "order_coid": "sui-entry",
            "kind": "stop",
            "pair": desk.sui,
            "side": "sell",
            "qty": Decimal(10),
            "price": Decimal("9.1954"),
            "stop_price": SUI_STOP,
            "fee": fee,
            "fee_asset": desk.quote,
        }
    ]
    balances = {asset: Decimal(value) for asset, value in saved["balances"].items()}
    assert balances == {desk.quote: cash, "SUI": Decimal(0), "ETH": Decimal(2)}


@pytest.mark.parametrize("venue", MARKETS)
def test_with_readable_terms_the_gap_bar_fills_the_stop_once_at_its_modeled_price(home: Path, venue: str) -> None:
    """The control: the same bars and the same write with no refusal give the same single fill and cash."""
    desk = _Desk(home, venue)
    wallet = desk.open_positions()

    desk.close_bar(GAP_BAR, sui=GAP)
    assert [f.id for f in wallet.snapshot().recent_fills if f.side == "sell"] == [f"stop-{desk.sui}-{GAP_BAR}"]
    wallet.raise_stop(desk.eth, ETH_RAISED_STOP, coid="eth-entry")
    desk.close_bar(NEXT_BAR, sui=RECOVERY)

    _assert_stopped_once_on_the_gap_bar(desk, wallet)
    _assert_stopped_once_on_the_gap_bar(desk, desk.wallet())


@pytest.mark.parametrize("reload", [False, True], ids=["same-wallet", "next-tick-wallet"])
@pytest.mark.parametrize("venue", MARKETS)
def test_a_refused_rules_read_on_the_gap_bar_leaves_the_stop_to_fill_there_once_the_terms_are_back(
    home: Path, venue: str, reload: bool
) -> None:
    """A write between the refusal and the retry cannot make the wallet skip the bar the stop touched."""
    desk = _Desk(home, venue)
    wallet = desk.open_positions()

    desk.close_bar(GAP_BAR, sui=GAP)
    desk.terms(sui_usable=False)  # SUI's saved terms expired and their refresh failed
    before = desk.saved_bytes()
    with pytest.raises(InstrumentMetadataError) as refused:
        wallet.snapshot()
    assert (refused.value.code, refused.value.pair) == (METADATA_STALE, desk.sui)
    assert desk.saved_bytes() == before  # the refused read saves nothing

    # Another run on the same wallet raises its stop: this write saves the wallet's state.
    wallet.raise_stop(desk.eth, ETH_RAISED_STOP, coid="eth-entry")
    saved = desk.saved()
    assert [Decimal(o["stop_price"]) for o in saved["open_orders"] if o["pair"] == desk.eth] == [ETH_RAISED_STOP]
    assert [f["id"] for f in saved["recent_fills"] if f["side"] == "sell"] == []

    desk.close_bar(NEXT_BAR, sui=RECOVERY)
    desk.terms(sui_usable=True)  # the refresh succeeds
    retried = desk.wallet() if reload else wallet

    _assert_stopped_once_on_the_gap_bar(desk, retried)
    # Read again, and by a wallet loaded afresh: nothing fills twice.
    _assert_stopped_once_on_the_gap_bar(desk, retried)
    _assert_stopped_once_on_the_gap_bar(desk, desk.wallet())
