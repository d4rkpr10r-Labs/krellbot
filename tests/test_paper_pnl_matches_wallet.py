"""Portfolio P&L matches the paper wallet exactly, so it matches to the cent.

The paper venue charges each taker fee rounded down to the pair's price step,
from the instrument rules its rules provider reads. The P&L and equity series
replay the venue's fills, so they must price each fee the same way. If they
don't, they drift from the wallet by a fraction of a step on every fill.

These tests drive real fills through ``PaperVenue`` (entries, exits and stops
that fill through a gap) with the CLI's own rules provider. Then they read the
projections the workstation serves, and require them to equal the wallet in
Decimal: P&L is the wallet's cash change plus the held base marked at the
pair's last fill. The API keeps exact values; only the screen rounds.

Prices are synthetic and seeded. Nothing here is market performance.
"""

from __future__ import annotations

import json
import random
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

import pytest

from krellbot.application import paper as paper_app
from krellbot.application.paper import (
    PaperService,
    project_paper_pnl_position_chart,
    project_portfolio_history,
    read_paper_state,
)
from krellbot.cli import _build_paper_rules_provider
from krellbot.data.instruments import InstrumentMetadataError, InstrumentRulesSnapshot, InstrumentRulesV1
from krellbot.pack.model import Candle
from krellbot.venues import paper as paper_venue
from krellbot.venues.paper import PaperVenue

START = Decimal(1000)
T0 = 1_704_067_200  # 2024-01-01T00:00:00Z, the synthetic clock the fills land on
HOUR = 3_600
STEPS = 40
FRESH = "2099-01-01T00:00:00Z"


@dataclass(frozen=True)
class Market:
    venue: str
    pair: str
    base: str
    quote: str
    start_price: str
    # None: no snapshot record, so the venue uses its built-in SUIUSD rules.
    price_increment: str | None
    quantity_increment: str = "0.00001"

    @property
    def label(self) -> str:
        return f"{self.venue}-{self.pair}"


MARKETS = [
    Market("binance", "BTCUSDT", "BTC", "USDT", "67012.37", "0.01"),
    Market("coinbase", "ETH-USD", "ETH", "USD", "3403.11", "0.01"),
    Market("kraken", "SOLUSD", "SOL", "USD", "151.77", "0.01"),
    Market("kraken", "SUIUSD", "SUI", "USD", "1.2345", None),
    Market("gate", "BTC-USDT", "BTC", "USDT", "67012.3", "0.1", "0.0001"),
    Market("okx", "DOGE-USDT", "DOGE", "USDT", "0.16321", "0.00001", "1"),
]


def _record(m: Market, *, usable_until: str) -> InstrumentRulesV1:
    assert m.price_increment is not None
    return InstrumentRulesV1(
        schema_version="1",
        venue=m.venue,
        canonical_pair=m.pair,
        venue_symbol=m.pair,
        base_asset=m.base,
        quote_asset=m.quote,
        min_quantity=m.quantity_increment,
        min_notional="1",
        quantity_increment=m.quantity_increment,
        price_increment=m.price_increment,
        source={
            "endpoint": "synthetic://paper-pnl-matches-wallet",
            "retrieved_at": "2024-01-01T00:00:00Z",
            "source_version": "synthetic",
            "payload_sha256": "0" * 64,
        },
        usable_until=usable_until,
    )


def _seed_rules(home: Path, markets: list[Market], *, usable_until: str = FRESH) -> None:
    records: dict[str, dict[str, InstrumentRulesV1]] = {}
    for m in markets:
        if m.price_increment is not None:
            records.setdefault(m.venue, {})[m.pair] = _record(m, usable_until=usable_until)
    if records:
        InstrumentRulesSnapshot(home).write(records)


def _arm(home: Path, m: Market) -> None:
    packs = home / "packs"
    packs.mkdir(parents=True, exist_ok=True)
    pack_id = f"pnl-{m.venue}-{m.base.lower()}"
    body = {
        "schema_version": 1,
        "id": pack_id,
        "version": "1.0.0",
        "label": pack_id,
        "author": "paper P&L tests",
        "timeframe": "1h",
        "indicators": {"sma20": {"fn": "sma", "src": "close", "len": 20}},
        "entry": ["close", ">", "sma20"],
        "exit": ["close", "<", "sma20"],
        "risk": {"max_account_pct": 10, "stop": {"type": "pct", "pct": 5}},
        "markets": [{"venue": m.venue, "pair": m.pair}],
    }
    path = packs / f"{pack_id}.json"
    path.write_text(json.dumps(body), encoding="utf-8")
    result = PaperService(home=home).arm(
        path, venue=m.venue, mode="paper", paper_balance=START, correlation_id=f"pnl-{m.label}"
    )
    assert result.ok, result.message


class Desk:
    """One venue's paper wallet, driven bar by bar on a synthetic hourly clock."""

    def __init__(self, home: Path, venue: str, markets: list[Market], monkeypatch) -> None:
        self.home = home
        self.markets = {m.pair: m for m in markets}
        self.now = T0
        self.candles: dict[str, list[Candle]] = {m.pair: [] for m in markets}
        self.close = {m.pair: Decimal(m.start_price) for m in markets}
        self.fills = 0
        # The rules provider checks a record's freshness on the snapshot's clock: keep it on the fills' clock.
        monkeypatch.setattr("krellbot.data.instruments._default_now", lambda: self.now)
        self.provider = _build_paper_rules_provider(home, venue)
        self.venue = PaperVenue(
            venue,
            rules_provider=self.provider,
            candle_reader=lambda _venue, pair: list(self.candles[pair]),
            home=home,
            starting_cash=START,
            clock=lambda: self.now,
        )

    def _bar(self, pair: str, open_: Decimal, close: Decimal, low: Decimal | None = None) -> None:
        self.now += HOUR
        low = min(open_, close) * Decimal("0.999") if low is None else low
        high = max(open_, close) * Decimal("1.001")
        self.candles[pair].append(Candle(self.now * 1000, open_, high, low, close, Decimal(100)))
        self.close[pair] = close

    def drift(self, pair: str, rng: random.Random) -> None:
        """A bar that moves up to 3% from the last close."""
        move = Decimal(str(round(rng.uniform(-0.03, 0.03), 6)))
        prev = self.close[pair]
        self._bar(pair, prev, (prev * (1 + move)).quantize(Decimal("0.000001")))

    def _filled(self, before: int) -> None:
        self.fills += len(read_paper_state(self.home, self.venue.venue)["recent_fills"]) - before

    def _fill_count(self) -> int:
        return len(read_paper_state(self.home, self.venue.venue)["recent_fills"])

    def buy(self, pair: str, fraction: float) -> None:
        m = self.markets[pair]
        lot = Decimal(m.quantity_increment)
        rules = self.venue.rules(pair)
        cash = self.venue.balances().get(m.quote, Decimal(0))
        price = self.close[pair] * Decimal("1.02")
        qty = (cash * Decimal(str(round(fraction, 4))) / price).quantize(lot)
        qty = max(qty, rules.ordermin.quantize(lot))
        if qty * price < rules.costmin or qty * price * Decimal("1.02") > cash:
            return
        before = self._fill_count()
        self.venue.place_entry_with_stop(f"{pair}-buy-{self.now}", qty, self.close[pair] * Decimal("0.85"), pair=pair)
        self._filled(before)

    def sell_all(self, pair: str) -> None:
        held = self.venue.owned_qty(pair)
        if held <= 0:
            return
        before = self._fill_count()
        self.venue.place_exit(f"{pair}-sell-{self.now}", held, pair=pair)
        self._filled(before)

    def gap_through_stop(self, pair: str) -> None:
        """A bar that opens 7% below the resting stop, so the stop fills at the gapped open."""
        stop = self.venue.resting_stop(pair)
        if stop is None:
            return
        open_ = (stop * Decimal("0.93")).quantize(Decimal("0.000001"))
        before = self._fill_count()
        self._bar(pair, open_, open_, low=open_ * Decimal("0.99"))
        self.venue.snapshot()
        self._filled(before)

    def wallet(self) -> dict:
        return read_paper_state(self.home, self.venue.venue)

    def wallet_cash(self, quote: str) -> Decimal:
        return Decimal(str(self.wallet()["balances"].get(quote, "0")))

    def marked(self) -> Decimal:
        """Every held base marked at its pair's last fill price, as the projections mark it."""
        state = self.wallet()
        total = Decimal(0)
        for pair, m in self.markets.items():
            fills = [f for f in state["recent_fills"] if f["pair"] == pair]
            if fills:
                total += Decimal(str(state["balances"].get(m.base, "0"))) * Decimal(str(fills[-1]["price"]))
        return total


def _deployment(home: Path, m: Market) -> dict:
    rows = [r for r in project_portfolio_history(home)["deployments"] if (r["venue"], r["pair"]) == (m.venue, m.pair)]
    assert len(rows) == 1, rows
    return rows[0]


def _fee_has_a_remainder(desk: Desk, m: Market) -> bool:
    """True when some fill's exact fee is not a whole number of price steps, so rounding matters."""
    step = Decimal(1).scaleb(-desk.venue.rules(m.pair).price_decimals)
    bps = Decimal(paper_venue._fee_bps_for(m.venue))
    return any(
        Decimal(str(f["qty"])) * Decimal(str(f["price"])) * bps / Decimal(10_000) % step != 0
        for f in desk.wallet()["recent_fills"]
        if f["pair"] == m.pair
    )


@pytest.mark.parametrize("m", MARKETS, ids=[m.label for m in MARKETS])
def test_pnl_equals_the_wallets_cash_change_after_every_fill(home, monkeypatch, m: Market) -> None:
    _seed_rules(home, [m])
    _arm(home, m)
    desk = Desk(home, m.venue, [m], monkeypatch)
    rng = random.Random(f"paper-pnl-{m.label}")
    places: set[int] = set()

    def check() -> None:
        expected = desk.wallet_cash(m.quote) - START + desk.marked()
        deployment = _deployment(home, m)
        assert Decimal(deployment["last_pnl"]) == expected, (desk.fills, deployment["last_pnl"], expected)
        chart = project_paper_pnl_position_chart(home)
        assert Decimal(chart["pnl"][-1]["value"]) == expected
        equity = project_portfolio_history(home)["equity"]
        assert Decimal(equity[-1]["value"]) == desk.wallet_cash(m.quote) + desk.marked()
        places.add(len(deployment["last_pnl"].partition(".")[2]))

    for _ in range(STEPS):
        desk.drift(m.pair, rng)
        roll = rng.random()
        before = desk.fills
        if desk.venue.owned_qty(m.pair) == 0 or roll < 0.35:
            desk.buy(m.pair, rng.uniform(0.05, 0.3))
        elif roll < 0.65:
            desk.sell_all(m.pair)
        elif roll < 0.85:
            desk.gap_through_stop(m.pair)
        if desk.fills > before:
            check()
    desk.sell_all(m.pair)
    check()

    # Flat at the end: P&L is exactly the cash the wallet gained or lost.
    assert desk.venue.owned_qty(m.pair) == 0
    assert Decimal(_deployment(home, m)["last_pnl"]) == desk.wallet_cash(m.quote) - START
    # The run had teeth: enough fills, a stop among them, and fees the venue rounded.
    kinds = [f.get("kind") for f in desk.wallet()["recent_fills"]]
    assert desk.fills >= 20 and "stop" in kinds, (desk.fills, kinds)
    assert _fee_has_a_remainder(desk, m)
    # The API stays exact: P&L keeps digits below the cent.
    assert max(places) > 2, places


def test_two_pairs_on_one_wallet_mark_portfolio_equity_to_the_wallet(home, monkeypatch) -> None:
    eth = Market("coinbase", "ETH-USD", "ETH", "USD", "3403.11", "0.01")
    btc = Market("coinbase", "BTC-USD", "BTC", "USD", "67012.37", "0.01")
    _seed_rules(home, [eth, btc])
    _arm(home, eth)
    _arm(home, btc)
    desk = Desk(home, "coinbase", [eth, btc], monkeypatch)
    rng = random.Random("paper-pnl-two-pairs")
    for _ in range(STEPS):
        m = rng.choice([eth, btc])
        desk.drift(m.pair, rng)
        before = desk.fills
        if desk.venue.owned_qty(m.pair) == 0 or rng.random() < 0.5:
            desk.buy(m.pair, rng.uniform(0.05, 0.2))
        else:
            desk.sell_all(m.pair)
        if desk.fills > before:
            equity = project_portfolio_history(home)["equity"]
            assert Decimal(equity[-1]["value"]) == desk.wallet_cash("USD") + desk.marked()
    assert desk.fills >= 20
    assert _fee_has_a_remainder(desk, eth) and _fee_has_a_remainder(desk, btc)


def test_fees_follow_the_rules_the_venue_read_when_it_filled_even_once_they_are_stale(home, monkeypatch) -> None:
    """The snapshot ages out for new orders, but it is still how the past fills were charged."""
    m = Market("coinbase", "ETH-USD", "ETH", "USD", "3403.11", "0.01")
    _seed_rules(home, [m], usable_until="2024-03-01T00:00:00Z")
    _arm(home, m)
    desk = Desk(home, m.venue, [m], monkeypatch)
    rng = random.Random("paper-pnl-stale-rules")
    for _ in range(12):
        desk.drift(m.pair, rng)
        if desk.venue.owned_qty(m.pair) == 0:
            desk.buy(m.pair, 0.2)
        else:
            desk.sell_all(m.pair)
    assert desk.fills >= 10 and _fee_has_a_remainder(desk, m)

    # Today the record is stale: the venue would refuse a new order on it.
    desk.now = T0 + 400 * 24 * HOUR
    with pytest.raises(InstrumentMetadataError) as refused:
        desk.provider(m.pair)
    assert refused.value.code == "metadata_stale"
    assert Decimal(_deployment(home, m)["last_pnl"]) == desk.wallet_cash(m.quote) - START + desk.marked()


def test_without_instrument_rules_the_replay_keeps_the_exact_fee(home) -> None:
    """No rules on disk for a pair that has fills: the fee step is unknown, so the fee stays exact."""
    m = Market("coinbase", "ABC-USD", "ABC", "USD", "200", "0.01")
    _arm(home, m)
    (home / "run").mkdir(parents=True, exist_ok=True)
    state = {
        "venue": "coinbase",
        "balances": {"USD": "998", "ABC": "0.01"},
        "open_orders": [],
        "recent_fills": [
            {"id": "c1", "coid": "c1", "pair": "ABC-USD", "side": "buy", "qty": "0.01", "price": "200", "ts_ms": 1}
        ],
    }
    (home / "run" / "paper-coinbase.json").write_text(json.dumps(state), encoding="utf-8")
    # Coinbase's 120 bps on a notional of 2 is 0.024, charged in full.
    assert _deployment(home, m)["last_pnl"] == "-0.024"


def test_the_built_in_fee_step_is_the_venues_built_in_rules() -> None:
    """SUIUSD's built-in rules are copied so the projection never imports the venue risk path."""
    assert paper_app._PAPER_BUILT_IN_PRICE_DECIMALS == {
        "SUIUSD": paper_venue.default_rules("SUIUSD").price_decimals,
    }
