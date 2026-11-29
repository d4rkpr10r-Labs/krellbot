"""The paper venue keeps the fee it charged and the stop that fired with each fill.

Each fill ``PaperVenue`` writes to ``run/paper-<venue>.json`` carries two
additive fields:

* ``fee``: the exact fee charged, as a Decimal string, the same value that
  moved the wallet's cash. So cash changes by exactly the notional plus (a
  buy) or minus (a sell) the recorded fee, for a buy, an exit sell and a
  stop sell.
* ``stop_price``, on a stop fill only: the trigger the resting stop had when
  it filled. A stop trails upward, so this is the raised stop, not the
  entry's first one, and a gap down fills below it.

Nothing else about a fill, a price, the cash or the open orders changes, and
a wallet written before these fields existed loads and ticks as it did.

Fixture candles and fixture instrument rules under an isolated home; no
exchange, key or network. The numbers are fixture data, not market
performance.
"""

from __future__ import annotations

import json
from decimal import ROUND_DOWN, Decimal
from pathlib import Path

import pytest

from krellbot.application.paper import PaperService
from krellbot.pack.model import Candle
from krellbot.venues.base import PairRules
from krellbot.venues.paper import PaperVenue

pytestmark = pytest.mark.usefixtures("fresh_keyring")

HOUR_MS = 3_600_000


def _bar(index: int, open_: str, high: str, low: str, close: str) -> Candle:
    return Candle(index * HOUR_MS, Decimal(open_), Decimal(high), Decimal(low), Decimal(close), Decimal(100))


class _Wallet:
    """A paper venue over a growing list of bars, with each fill's cash move."""

    def __init__(self, home: Path, venue: str, *, price_decimals: int = 2) -> None:
        rules = PairRules(
            ordermin=Decimal("0.00001"), costmin=Decimal(1), lot_decimals=5, price_decimals=price_decimals
        )
        self.home, self.venue, self.bars = home, venue, []
        self.paper = PaperVenue(
            venue,
            rules_provider=lambda _pair: rules,
            candle_reader=lambda _venue, _pair: list(self.bars),
            home=home,
            starting_cash=Decimal(1000),
            clock=lambda: 1_772_409_600.0,
        )

    def state(self) -> dict:
        return json.loads((self.home / "run" / f"paper-{self.venue}.json").read_text(encoding="utf-8"))

    def cash(self, quote: str) -> Decimal:
        return Decimal(self.state()["balances"][quote])


def _charged(before: Decimal, after: Decimal, fill: dict) -> Decimal:
    """The fee a fill took from the cash: the cash change less the notional."""
    notional = Decimal(fill["qty"]) * Decimal(fill["price"])
    return before - after - notional if fill["side"] == "buy" else before + notional - after


@pytest.mark.parametrize(
    ("venue", "pair", "quote", "price_decimals"),
    [("coinbase", "ETH-USD", "USD", 2), ("kraken", "ETHUSD", "USD", 4), ("ourbit", "ETHUSDT", "USDT", 2)],
)
def test_each_fill_records_the_fee_that_moved_its_cash(
    home: Path, venue: str, pair: str, quote: str, price_decimals: int
) -> None:
    wallet = _Wallet(home, venue, price_decimals=price_decimals)
    wallet.bars.append(_bar(0, "3300", "3420", "3290", "3401.1137"))
    moves: list[tuple[Decimal, Decimal]] = []

    before = wallet.cash(quote)
    wallet.paper.place_entry_with_stop("entry-1", Decimal("0.10696"), Decimal("3350.55"), pair=pair)
    moves.append((before, wallet.cash(quote)))
    wallet.bars.append(_bar(1, "3401.1137", "3480", "3390", "3466.4271"))
    before = wallet.cash(quote)
    wallet.paper.place_exit("exit-1", Decimal("0.10696"), pair=pair)  # an exit sell
    moves.append((before, wallet.cash(quote)))
    before = wallet.cash(quote)
    wallet.paper.place_entry_with_stop("entry-2", Decimal("0.05"), Decimal(3300), pair=pair)
    moves.append((before, wallet.cash(quote)))
    before = wallet.cash(quote)
    wallet.bars.append(_bar(2, "3061.5271", "3100", "2950", "3010"))
    wallet.paper.snapshot()  # a gap down fires the resting stop: a stop sell
    moves.append((before, wallet.cash(quote)))

    fills = wallet.state()["recent_fills"]
    assert [(f["side"], f.get("kind")) for f in fills] == [
        ("buy", None),
        ("sell", None),
        ("buy", None),
        ("sell", "stop"),
    ]
    for fill, (cash_before, cash_after) in zip(fills, moves, strict=True):
        assert isinstance(fill["fee"], str)
        assert Decimal(fill["fee"]) == _charged(cash_before, cash_after, fill), fill
    if venue == "ourbit":
        assert {f["fee"] for f in fills} == {"0.00"}  # a zero-fee venue still records its fee
    else:
        assert all(Decimal(f["fee"]) > 0 for f in fills)
        # Rounded down to the price step, as charged.
        assert all(
            Decimal(f["fee"]) == Decimal(f["fee"]).quantize(Decimal(1).scaleb(-price_decimals), rounding=ROUND_DOWN)
            for f in fills
        )


@pytest.mark.parametrize(
    ("fire", "bar", "fired_at"),
    [
        ("gap_down", ("3061.52", "3100", "2950", "3010"), "3059.98"),  # opens below the stop
        ("touch", ("3443.11", "3450", "3400", "3402"), "3401.40"),  # opens above it and trades through
    ],
)
def test_a_stop_fill_records_the_resting_stop_that_fired(home: Path, fire: str, bar: tuple, fired_at: str) -> None:
    wallet = _Wallet(home, "coinbase")
    wallet.bars.append(_bar(0, "3300", "3420", "3290", "3380"))
    wallet.paper.place_entry_with_stop("entry-1", Decimal("0.10696"), Decimal("2963.88"), pair="ETH-USD")
    # The stop trails up, as the engine raises it, to 3403.11 before the bar that fires it.
    for raised in ("3125.27", "3313.58", "3403.11"):
        wallet.paper.raise_stop("ETH-USD", Decimal(raised))
    assert wallet.paper.resting_stop("ETH-USD") == Decimal("3403.11")

    wallet.bars.append(_bar(1, *bar))
    wallet.paper.snapshot()

    (stop,) = [f for f in wallet.state()["recent_fills"] if f.get("kind") == "stop"]
    assert (stop["stop_price"], stop["price"], stop["order_coid"]) == ("3403.11", fired_at, "entry-1")
    assert Decimal(stop["price"]) < Decimal(stop["stop_price"])
    assert wallet.state()["open_orders"] == []
    # A market fill has no trigger.
    (buy,) = [f for f in wallet.state()["recent_fills"] if f["side"] == "buy"]
    assert "stop_price" not in buy


# ---- a wallet written before the fields existed -------------------------------------

J10_ETH_CANDLES = (
    Path(__file__).parent / "fixtures" / "candles" / "j10_coinbase_ETH-USD_1h_rally_crash_chop_synthetic.csv"
)
ETH_BREAKOUT = {
    "schema_version": 1,
    "id": "j10-eth-breakout",
    "version": "1.0.0",
    "label": "ETH range breakout",
    "author": "paper fills tests",
    "timeframe": "1h",
    "indicators": {"top": {"fn": "sma", "src": "high", "len": 4}, "floor": {"fn": "sma", "src": "low", "len": 4}},
    "entry": {"all": [["close", ">", "top"], ["volume", ">", 150]]},
    "exit": {"any": [["close", "<", "floor"], ["volume", "<=", 150]]},
    "risk": {"max_account_pct": 33, "stop": {"type": "atr", "len": 4, "mult": 2}},
    "markets": [{"venue": "coinbase", "pair": "ETH-USD"}],
}
RULES = {
    "schema_version": "1",
    "records": {
        "coinbase": {
            "ETH-USD": {
                "schema_version": "1",
                "venue": "coinbase",
                "canonical_pair": "ETH-USD",
                "venue_symbol": "ETH-USD",
                "base_asset": "ETH",
                "quote_asset": "USD",
                "min_quantity": "0.00001",
                "min_notional": "1",
                "quantity_increment": "0.00001",
                "price_increment": "0.01",
                "source": {
                    "endpoint": "fixture://paper-fills",
                    "retrieved_at": "2026-03-02T00:00:00Z",
                    "source_version": "paper-fills-fixture",
                    "payload_sha256": "0" * 64,
                },
                "usable_until": "2099-01-01T00:00:00Z",
            }
        }
    },
}


def _no_fetch(*_args, **_kwargs):
    raise AssertionError("an offline tick never fetches")


def _eth_day_until(home: Path, bars: int, *, old_wallet_after: int | None = None) -> list[dict]:
    """Tick J10's ETH breakout bar by bar through the engine; returns the wallet after each tick.

    With ``old_wallet_after``, the wallet is rewritten after that many bars as
    one written before fills carried ``fee`` and ``stop_price``.
    """
    from krellbot.cli import cmd_tick

    (home / "run").mkdir(parents=True, exist_ok=True)
    (home / "run" / "instrument-rules.json").write_text(json.dumps(RULES), encoding="utf-8")
    pack_path = home / "eth-breakout.json"
    pack_path.write_text(json.dumps(ETH_BREAKOUT), encoding="utf-8")
    armed = PaperService(home=home).arm(
        pack_path, venue="coinbase", mode="paper", paper_balance=Decimal(1000), correlation_id="old-wallet"
    )
    assert armed.ok, (armed.code, armed.message)
    header, *rows = J10_ETH_CANDLES.read_text(encoding="utf-8").strip().split("\n")
    wallet_path = home / "run" / "paper-coinbase.json"
    states = []
    for n in range(1, bars + 1):
        csv = home / "data" / f"eth-{n:02d}.csv"
        csv.parent.mkdir(exist_ok=True)
        csv.write_text("\n".join([header, *rows[:n]]) + "\n", encoding="utf-8")
        assert (
            cmd_tick(["--venue", "coinbase", "--offline-candles", str(csv)], fetch=_no_fetch, transport=object()) == 0
        )
        if n == old_wallet_after:
            state = json.loads(wallet_path.read_text(encoding="utf-8"))
            for fill in state["recent_fills"]:
                fill.pop("fee", None)
                fill.pop("stop_price", None)
            wallet_path.write_text(json.dumps(state, sort_keys=True), encoding="utf-8")
        states.append(json.loads(wallet_path.read_text(encoding="utf-8")))
    return states


def _without_new_fields(state: dict) -> dict:
    fills = [{k: v for k, v in f.items() if k not in ("fee", "stop_price")} for f in state["recent_fills"]]
    return {**state, "recent_fills": fills}


def test_a_wallet_written_before_fills_recorded_fees_loads_and_ticks_as_before(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("time.time", lambda: 1_772_496_000.0)  # one fixed clock for both homes
    homes = {}
    for name, old_after in (("current", None), ("old", 9)):
        homes[name] = tmp_path / name
        monkeypatch.setenv("KRELLBOT_HOME", str(homes[name]))
        homes[name] = _eth_day_until(homes[name], 11, old_wallet_after=old_after)
    current, old = homes["current"], homes["old"]

    # Bar 4 bought; after bar 9 the old wallet's buy has no fee, and its stop rests at 3403.11.
    assert "fee" in current[8]["recent_fills"][0] and "fee" not in old[9]["recent_fills"][0]
    assert [o["stop_price"] for o in old[9]["open_orders"]] == ["3403.11"]
    # Bar 10 gaps through it. The old wallet ticks as the current one does: the same fills,
    # prices, cash and orders, apart from the fields its older fill never had.
    assert [_without_new_fields(s) for s in old] == [_without_new_fields(s) for s in current]
    stop = old[10]["recent_fills"][-1]
    assert (stop["kind"], stop["price"], stop["stop_price"], stop["fee"]) == ("stop", "3059.98", "3403.11", "3.92")
    assert old[10]["recent_fills"][0] == {k: v for k, v in current[10]["recent_fills"][0].items() if k != "fee"}
