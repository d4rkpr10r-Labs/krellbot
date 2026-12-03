"""Every paper fill records the fee it took and the asset it took it from.

Each fill ``PaperVenue`` writes to ``run/paper-<venue>.json`` carries:

* ``fee``: exactly what left the wallet, as it has since M39.29: the venue's
  taker bps on the fill's notional, rounded down to the pair's price step.
  Unchanged here.
* ``fee_asset``: the asset that fee left, the pair's quote. Additive, and
  appended after every existing key.

That holds for every kind of fill the venue writes (an entry buy, an exit
sell, a stop sell on a closed bar and one on a still-forming bar) on USD and
USDT wallets, each at its venue's own taker bps. The fee leaves that asset
and no other.

Nothing else changes. The same days written without the key leave every
other byte of the home identical, and a replay writes identical bytes. An
older fill without ``fee`` or ``fee_asset`` stays byte for byte as it was,
and the P&L ledger reads it as before: a 'derived' fee, taken from the quote.
A fee recorded in any other asset is never counted in the quote's P&L.

Fixture candles and fixture rules under an isolated home; no exchange, key or
network. The numbers are fixture data, not market performance.
"""

from __future__ import annotations

import gc
import json
from decimal import ROUND_DOWN, Decimal
from pathlib import Path

import pytest

from krellbot.application.paper import project_paper_pnl_ledger, project_paper_run_fills
from krellbot.pack.model import Candle
from krellbot.venues.base import PairRules
from krellbot.venues.paper import PaperVenue, default_rules
from tests.test_paper_pnl_reconciles_with_balance import (
    T_FILL,
    _arm_sui,
    _engine_run,
    _journal,
    _rewrite_wallet,
    _row,
    _run,
    _SuiDesk,
    _tick,
)

pytestmark = pytest.mark.usefixtures("fresh_keyring")

HOUR_MS = 3_600_000
# Ten hours in: the bars at 0h to 3h have closed, and a bar at 10h is still forming.
NOW_S = 10 * 3600
# The keys a fill carried before fee_asset, in the order the venue writes them (M39.29).
MARKET_KEYS = ["id", "coid", "pair", "side", "qty", "price", "ts_ms", "fee"]
STOP_KEYS = ["id", "coid", "pair", "side", "qty", "price", "ts_ms", "kind", "order_coid", "fee", "stop_price"]
FIXTURE_RULES = PairRules(ordermin=Decimal("0.00001"), costmin=Decimal(1), lot_decimals=5, price_decimals=2)


class _Desk:
    """One paper wallet on a 1h timeframe, keeping each fill with the balances either side of it."""

    def __init__(self, home: Path, venue: str, pair: str, rules) -> None:
        self.home, self.venue, self.pair, self.bars = home, venue, pair, []
        self.paper = PaperVenue(
            venue,
            rules_provider=rules,
            candle_reader=lambda _venue, _pair: list(self.bars),
            home=home,
            starting_cash=Decimal(100_000),
            clock=lambda: float(NOW_S),
            timeframe_for_pair=lambda _pair: "1h",
        )
        self.moves: list[tuple[dict, dict[str, Decimal], dict[str, Decimal]]] = []

    def bar(self, hour: int, open_: Decimal, high: Decimal, low: Decimal, close: Decimal) -> None:
        self.bars.append(Candle(hour * HOUR_MS, open_, high, low, close, Decimal(100)))

    def state(self) -> dict:
        return json.loads((self.home / "run" / f"paper-{self.venue}.json").read_text(encoding="utf-8"))

    def fill(self, action) -> None:
        """Run ``action``, which must write exactly one fill, and keep it with the balances either side."""
        before = self.state()
        action()
        after = self.state()
        (new,) = after["recent_fills"][len(before["recent_fills"]) :]
        assert after["recent_fills"][: len(before["recent_fills"])] == before["recent_fills"]
        self.moves.append((new, _balances(before), _balances(after)))


def _balances(state: dict) -> dict[str, Decimal]:
    return {asset: Decimal(value) for asset, value in state["balances"].items()}


def _fee_moves(fill: dict, before: dict[str, Decimal], after: dict[str, Decimal], base: str, quote: str) -> dict:
    """Each asset's change beyond the trade itself (the coin bought or sold, its notional): the fee, by asset."""
    qty = Decimal(fill["qty"])
    notional = qty * Decimal(fill["price"])
    trade = {base: qty, quote: -notional} if fill["side"] == "buy" else {base: -qty, quote: notional}
    moves = {}
    for asset in sorted(set(before) | set(after)):
        beyond = after.get(asset, Decimal(0)) - before.get(asset, Decimal(0)) - trade.get(asset, Decimal(0))
        if beyond != 0:
            moves[asset] = beyond
    return moves


# ---- every kind of fill, on USD and USDT wallets, at each venue's own taker bps ----------


@pytest.mark.parametrize(
    ("venue", "pair", "base", "quote", "taker_bps", "scale"),
    [
        ("kraken", "SUIUSD", "SUI", "USD", 40, Decimal("0.001")),  # built-in SUIUSD rules: a 4-place price step
        ("coinbase", "ETH-USD", "ETH", "USD", 120, Decimal(1)),
        ("binance", "BTCUSDT", "BTC", "USDT", 10, Decimal(1)),
        ("gate", "BTC-USDT", "BTC", "USDT", 20, Decimal(1)),
        ("ourbit", "ETHUSDT", "ETH", "USDT", 0, Decimal(1)),  # a zero-fee venue still records its fee and asset
    ],
)
def test_every_fill_kind_records_the_fee_it_took_and_the_asset_it_took_it_from(
    home: Path, venue: str, pair: str, base: str, quote: str, taker_bps: int, scale: Decimal
) -> None:
    rules = default_rules if pair == "SUIUSD" else (lambda _pair: FIXTURE_RULES)
    step = Decimal(1).scaleb(-(4 if pair == "SUIUSD" else 2))
    desk = _Desk(home, venue, pair, rules)
    paper = desk.paper

    def px(value: str) -> Decimal:
        return Decimal(value) * scale

    qty = Decimal(100) if pair == "SUIUSD" else Decimal("0.10696")
    desk.bar(0, px("3300"), px("3420"), px("3290"), px("3401.1137"))
    desk.fill(lambda: paper.place_entry_with_stop("entry-1", qty, px("3350.55"), pair=pair))
    desk.bar(1, px("3401.1137"), px("3480"), px("3390"), px("3466.4271"))
    desk.fill(lambda: paper.place_exit("exit-1", qty, pair=pair))
    desk.fill(lambda: paper.place_entry_with_stop("entry-2", qty / 2, px("3300"), pair=pair))
    paper.raise_stop(pair, px("3403.11"))
    desk.bar(2, px("3061.5271"), px("3100"), px("2950"), px("3010"))
    desk.fill(paper.snapshot)  # a closed bar gaps through the stop
    desk.fill(lambda: paper.place_entry_with_stop("entry-3", qty, px("2900"), pair=pair))
    desk.bar(3, px("3000"), px("3050"), px("2990"), px("3020"))
    desk.fill(lambda: paper.place_exit("exit-2", qty / 4, pair=pair))
    paper.place_stop("repair-1", qty / 2, px("2500"), pair=pair)
    desk.bar(10, px("2600"), px("2650"), px("2400"), px("2450"))
    desk.fill(paper.snapshot)  # the still-forming 10h bar touches the repaired stop

    fills = [fill for fill, _before, _after in desk.moves]
    assert [(f["side"], f.get("kind"), f.get("order_coid")) for f in fills] == [
        ("buy", None, None),
        ("sell", None, None),
        ("buy", None, None),
        ("sell", "stop", "entry-2"),
        ("buy", None, None),
        ("sell", None, None),
        ("sell", "stop", "repair-1"),
    ]
    assert [f["id"] for f in fills][3::3] == [f"stop-{pair}-{2 * HOUR_MS}", f"stop-{pair}-{10 * HOUR_MS}"]
    for fill, before, after in desk.moves:
        # The fee is the venue's taker bps on the notional, rounded down to the price step, as it was.
        notional = Decimal(fill["qty"]) * Decimal(fill["price"])
        assert fill["fee"] == str((notional * taker_bps / Decimal(10_000)).quantize(step, rounding=ROUND_DOWN)), fill
        # It left the asset the fill names, and no other asset moved beyond the trade.
        assert fill["fee_asset"] == quote, fill
        fee = Decimal(fill["fee"])
        assert _fee_moves(fill, before, after, base, quote) == ({quote: -fee} if fee else {}), fill
        assert set(fill) == {*(STOP_KEYS if fill.get("kind") == "stop" else MARKET_KEYS), "fee_asset"}, fill
    if taker_bps:
        assert all(Decimal(f["fee"]) > 0 for f in fills)
    else:
        assert {f["fee"] for f in fills} == {"0.00"}
    # The file is written with sorted keys; in the venue's own record every earlier key keeps its
    # place and fee_asset comes last.
    assert [list(f) for f in paper._state["recent_fills"]] == [
        [*(STOP_KEYS if f.get("kind") == "stop" else MARKET_KEYS), "fee_asset"] for f in fills
    ]


def test_one_wallet_with_usd_and_usdt_pairs_takes_each_fee_from_its_own_quote(home: Path) -> None:
    path = home / "run" / "paper-kraken.json"
    path.parent.mkdir(parents=True)
    wallet = {"balances": {"USD": "1000", "USDT": "1000"}, "open_orders": [], "recent_fills": [], "seeded": True}
    path.write_text(json.dumps({**wallet, "venue": "kraken"}), encoding="utf-8")
    bars: dict[str, list[Candle]] = {"SUIUSD": [], "ETHUSDT": []}
    rules = {"SUIUSD": default_rules("SUIUSD"), "ETHUSDT": FIXTURE_RULES}
    paper = PaperVenue(
        "kraken",
        rules_provider=rules.__getitem__,
        candle_reader=lambda _venue, pair: list(bars[pair]),
        home=home,
        clock=lambda: float(NOW_S),
    )
    moves: list[tuple[dict, dict[str, Decimal], dict[str, Decimal]]] = []

    def bar(pair: str, hour: int, price: str) -> None:
        bars[pair].append(Candle(hour * HOUR_MS, *(Decimal(price),) * 4, Decimal(1)))

    def fill(action) -> None:
        before = json.loads(path.read_text(encoding="utf-8"))
        action()
        after = json.loads(path.read_text(encoding="utf-8"))
        (new,) = after["recent_fills"][len(before["recent_fills"]) :]
        moves.append((new, _balances(before), _balances(after)))

    bar("SUIUSD", 0, "2.0000")
    fill(lambda: paper.place_entry_with_stop("sui-1", Decimal(100), Decimal("1.9"), pair="SUIUSD"))
    bar("ETHUSDT", 0, "3000")
    fill(lambda: paper.place_entry_with_stop("eth-1", Decimal("0.1"), Decimal(2000), pair="ETHUSDT"))
    bar("ETHUSDT", 1, "3100")
    fill(lambda: paper.place_exit("eth-x", Decimal("0.1"), pair="ETHUSDT"))
    # A USDT stop in a wallet the venue seeds with USD: its fee is USDT, never the seed quote.
    fill(lambda: paper.place_entry_with_stop("eth-2", Decimal("0.1"), Decimal(3050), pair="ETHUSDT"))
    bar("ETHUSDT", 2, "3000")  # opens below the ETHUSDT stop
    fill(paper.snapshot)
    bar("SUIUSD", 1, "1.8500")  # opens below the SUIUSD stop
    fill(paper.snapshot)

    assert [(f["pair"], f["side"], f.get("kind"), f["fee"], f["fee_asset"]) for f, _b, _a in moves] == [
        ("SUIUSD", "buy", None, "0.8004", "USD"),
        ("ETHUSDT", "buy", None, "1.20", "USDT"),
        ("ETHUSDT", "sell", None, "1.23", "USDT"),
        ("ETHUSDT", "buy", None, "1.24", "USDT"),  # 0.1 at 3101.55: 1.24062, down to 1.24
        ("ETHUSDT", "sell", "stop", "1.19", "USDT"),  # 0.1 at 3000 x 0.9995 = 2998.50: 1.1994, down to 1.19
        ("SUIUSD", "sell", "stop", "0.7396", "USD"),
    ]
    for fill_, before, after in moves:
        base, quote = ("SUI", "USD") if fill_["pair"] == "SUIUSD" else ("ETH", "USDT")
        # The fee left the fill's own quote; the other quote did not move.
        assert _fee_moves(fill_, before, after, base, quote) == {quote: -Decimal(fill_["fee"])}, fill_


# ---- the only bytes it adds, and a replay ---------------------------------------------------


def _persist_as_before(self: PaperVenue) -> None:
    """PaperVenue's writer before fills carried fee_asset: the same state, without it."""
    for fill in self._state["recent_fills"]:
        fill.pop("fee_asset", None)
    _PERSIST(self)


_PERSIST = PaperVenue._persist


def _home_files(home: Path) -> dict[str, bytes]:
    """Every file under ``home`` by its relative path, with the home's own path written as ``<home>``."""
    spellings = {str(home), home.as_posix(), json.dumps(str(home))[1:-1]}
    files = {}
    for path in sorted(home.rglob("*")):
        if path.is_file():
            data = path.read_bytes()
            for spelled in sorted(spellings, key=len, reverse=True):
                data = data.replace(spelled.encode("utf-8"), b"<home>")
            files[path.relative_to(home).as_posix()] = data
    return files


def test_fee_asset_is_the_only_byte_it_adds_and_a_replay_writes_the_same_bytes(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("time.time", lambda: 1_772_496_000.0)  # one fixed clock for every home
    homes = {}
    for name in ("current", "replay", "before"):
        home = tmp_path / name
        home.mkdir()
        monkeypatch.setenv("KRELLBOT_HOME", str(home))
        with monkeypatch.context() as patch:
            if name == "before":
                patch.setattr(PaperVenue, "_persist", _persist_as_before)
            # The engine's own ticks: two runs on one Coinbase wallet, with buys, stop fills and exits.
            _engine_run(home, btc_too=True)
        # The ticks' order-record connections close when collected, which folds their write-ahead
        # log into ops.sqlite, as it is when the process ends; so each home's files are final.
        gc.collect()
        homes[name] = _home_files(home)
    current, before = homes["current"], homes["before"]
    wallet = "run/paper-coinbase.json"

    # A replay writes the same bytes, every file.
    assert homes["replay"] == current
    # Without the key, the journal, the order records, the config and every other file are the same bytes.
    assert set(current) == set(before) and {"config.json", "ops.sqlite", wallet} <= set(current)
    assert any(name.startswith("journal/") for name in current)
    assert [name for name in current if current[name] != before[name]] == [wallet]
    # The wallet is the same bytes once each new fill's fee_asset is taken out again.
    state = json.loads(current[wallet])
    assert [(f["pair"], f["side"], f.get("kind", "market"), f["fee_asset"]) for f in state["recent_fills"]] == [
        ("ETH-USD", "buy", "market", "USD"),
        ("BTC-USD", "buy", "market", "USD"),
        ("BTC-USD", "sell", "stop", "USD"),  # stops fire pair by pair, in sorted order
        ("ETH-USD", "sell", "stop", "USD"),
        ("ETH-USD", "buy", "market", "USD"),
        ("BTC-USD", "buy", "market", "USD"),
        ("ETH-USD", "sell", "market", "USD"),
        ("BTC-USD", "sell", "market", "USD"),
        ("ETH-USD", "buy", "market", "USD"),
        ("BTC-USD", "buy", "market", "USD"),
    ]
    # It is on each fill once and nowhere else: not on a resting order, the journal or the order records.
    assert state["open_orders"] and current[wallet].count(b'"fee_asset"') == len(state["recent_fills"])
    assert [name for name, data in current.items() if b"fee_asset" in data] == [wallet]
    for fill in state["recent_fills"]:
        del fill["fee_asset"]
    assert json.dumps(state, sort_keys=True).encode("utf-8") == before[wallet]


# ---- an older fill without fee or fee_asset -------------------------------------------------


def test_an_older_wallet_keeps_its_fills_byte_for_byte_and_only_new_fills_gain_fee_asset(home: Path) -> None:
    older = [
        # Written before fills recorded a fee (before M39.29).
        {"coid": "E0", "id": "E0", "pair": "SUIUSD", "price": "2.0010", "qty": "100", "side": "buy", "ts_ms": 1},
        # Written with a fee but before fee_asset.
        {
            "coid": "X0",
            "fee": "0.3997",
            "id": "X0",
            "pair": "SUIUSD",
            "price": "2.4987",
            "qty": "40",
            "side": "sell",
            "ts_ms": 2,
        },
    ]
    state = {
        "balances": {"SUI": "60", "USD": "898.6479"},
        "last_applied_ts": 0,
        "last_applied_ts_by_pair": {"SUIUSD": 0},
        "open_orders": [
            {"coid": "E0", "pair": "SUIUSD", "qty": "60", "side": "sell", "stop_price": "1.5000", "ts_ms": 1}
        ],
        "recent_fills": older,
        "seeded": True,
        "venue": "kraken",
    }
    path = home / "run" / "paper-kraken.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(state, sort_keys=True), encoding="utf-8")
    older_bytes = [json.dumps(fill, sort_keys=True) for fill in older]
    bars = [Candle(0, Decimal(2), Decimal("2.1"), Decimal("1.9"), Decimal("2.0000"), Decimal(1))]
    paper = PaperVenue(
        "kraken", rules_provider=default_rules, candle_reader=lambda _v, _p: list(bars), home=home, clock=lambda: 10.0
    )

    paper.place_exit("X1", Decimal(20), pair="SUIUSD")  # 20 at 1.9990: fee 0.1599
    paper.place_stop("S1", Decimal(40), Decimal("1.5"), pair="SUIUSD")
    bars.append(Candle(HOUR_MS, Decimal("1.45"), Decimal("1.5"), Decimal("1.4"), Decimal("1.45"), Decimal(1)))
    paper.snapshot()  # 40 at 1.4492: fee 0.2318

    fills = json.loads(path.read_text(encoding="utf-8"))["recent_fills"]
    assert [json.dumps(fill, sort_keys=True) for fill in fills[:2]] == older_bytes
    assert [(f["coid"], f.get("kind"), f["fee"], f["fee_asset"]) for f in fills[2:]] == [
        ("X1", None, "0.1599", "USD"),
        ("stop-SUIUSD-3600000", "stop", "0.2318", "USD"),
    ]
    assert Decimal(json.loads(path.read_text(encoding="utf-8"))["balances"]["USD"]) == Decimal("898.6479") + Decimal(
        "39.98"
    ) - Decimal("0.1599") + Decimal("57.968") - Decimal("0.2318")


def test_the_ledger_reads_an_older_fill_without_fee_or_fee_asset_as_derived_from_the_quote(home: Path) -> None:
    _arm_sui(home)
    desk = _SuiDesk(home)
    # Buy 100 at 2.0000 x 1.0005 = 2.0010; fee 200.1 x 0.004 = 0.8004.
    desk.close_at("2.0000")
    desk.venue.place_entry_with_stop("E1", Decimal(100), Decimal("1.5"), pair="SUIUSD")
    # Sell 40 at 2.5000 x 0.9995 = 2.49875, down to 2.4987; fee 99.948 x 0.004 = 0.399792, down to 0.3997.
    desk.close_at("2.5000")
    desk.venue.place_exit("X1", Decimal(40), pair="SUIUSD")

    def three_generations(state: dict) -> None:
        buy, sale = state["recent_fills"]
        del buy["fee"], buy["fee_asset"]  # written before fills recorded a fee
        del sale["fee_asset"]  # written with a fee, before fee_asset

    _rewrite_wallet(home, "kraken", three_generations)
    older = json.loads((home / "run" / "paper-kraken.json").read_text(encoding="utf-8"))["recent_fills"]
    # A wallet the venue reopens keeps them as they are, and its next fill records both keys.
    # Sell the last 60 at 1.8000 x 0.9995 = 1.7991; fee 107.946 x 0.004 = 0.431784, down to 0.4317.
    desk = _SuiDesk(home)
    desk.close_at("1.8000")
    desk.venue.place_exit("X2", Decimal(60), pair="SUIUSD")
    fills = desk.state()["recent_fills"]
    assert fills[:2] == older and (fills[2]["fee"], fills[2]["fee_asset"]) == ("0.4317", "USD")
    _journal(
        home,
        _tick(T_FILL, entry_qty="100", entry_coid="E1"),
        _tick(T_FILL + 1, reason="close", close_coid="X1", exit_qty="40"),
        _tick(T_FILL + 2, reason="close", close_coid="X2", exit_qty="60"),
    )

    body = project_paper_pnl_ledger(home, venue="kraken", pair="SUIUSD")

    assert body is not None
    run = _run(body, "hand-sui")
    # The oldest fill's fee is derived as the venue charged it: the same 0.8004, from USD.
    assert run["fee_source"] == "mixed"
    assert (run["fees_on_buys"], run["fees_on_sells"], run["fees"]) == ("0.8004", "0.8314", "1.6318")
    usd = _row(body, "USD")
    assert (usd["status"], usd["difference"], usd["fees"]) == ("matches", "0", "1.6318")
    assert Decimal(usd["actual"]) == desk.cash() == Decimal(1000) + Decimal(run["net_pnl"])
    assert body["status"] == "matches"


def test_fee_asset_changes_no_figure_any_reader_shows_and_older_fills_read_the_same(home: Path) -> None:
    wallet = _engine_run(home)
    assert {f["fee_asset"] for f in wallet["recent_fills"]} == {"USD"}
    recorded = project_paper_pnl_ledger(home, venue="coinbase", pair="ETH-USD")
    fills_route = project_paper_run_fills(home, venue="coinbase", pair="ETH-USD", limit=50)

    # A wallet written before fee_asset reads exactly as one written with it.
    _rewrite_wallet(home, "coinbase", lambda state: [f.pop("fee_asset") for f in state["recent_fills"]])
    assert project_paper_pnl_ledger(home, venue="coinbase", pair="ETH-USD") == recorded
    assert project_paper_run_fills(home, venue="coinbase", pair="ETH-USD", limit=50) == fills_route

    # One written before fees too: each fee derived as the venue charged it, from the quote.
    _rewrite_wallet(home, "coinbase", lambda state: [f.pop("fee") for f in state["recent_fills"]])
    derived = project_paper_pnl_ledger(home, venue="coinbase", pair="ETH-USD")

    assert recorded is not None and derived is not None
    was, run = _run(recorded, "j10-eth-breakout"), _run(derived, "j10-eth-breakout")
    assert (was["fee_source"], run["fee_source"]) == ("recorded", "derived")
    assert {k: v for k, v in run.items() if k != "fee_source"} == {k: v for k, v in was.items() if k != "fee_source"}
    assert derived["wallet"] == recorded["wallet"] and derived["status"] == recorded["status"] == "matches"
    assert project_paper_run_fills(home, venue="coinbase", pair="ETH-USD", limit=50) == fills_route


# ---- a fee recorded in another asset ------------------------------------------------------------


@pytest.mark.parametrize("unreadable", ["", None, 7])
def test_an_unreadable_fee_asset_is_read_as_an_older_fill_from_the_quote(home: Path, unreadable: object) -> None:
    _arm_sui(home)
    desk = _SuiDesk(home)
    desk.close_at("2.0000")
    desk.venue.place_entry_with_stop("E1", Decimal(100), Decimal("1.5"), pair="SUIUSD")
    _journal(home, _tick(T_FILL, entry_qty="100", entry_coid="E1"))
    recorded = project_paper_pnl_ledger(home, venue="kraken", pair="SUIUSD")

    _rewrite_wallet(home, "kraken", lambda state: state["recent_fills"][0].update({"fee_asset": unreadable}))

    assert project_paper_pnl_ledger(home, venue="kraken", pair="SUIUSD") == recorded
    assert recorded is not None and recorded["status"] == "matches"


@pytest.mark.parametrize("asset", ["SUI", "KRL"])
def test_a_fee_recorded_in_another_asset_is_never_counted_in_the_quote(home: Path, asset: str) -> None:
    _arm_sui(home)
    desk = _SuiDesk(home)
    desk.close_at("2.0000")
    desk.venue.place_entry_with_stop("E1", Decimal(100), Decimal("1.5"), pair="SUIUSD")
    _journal(home, _tick(T_FILL, entry_qty="100", entry_coid="E1"))

    def another_asset(state: dict) -> None:
        state["recent_fills"][0]["fee_asset"] = asset
        state["balances"].setdefault(asset, "3")

    _rewrite_wallet(home, "kraken", another_asset)

    body = project_paper_pnl_ledger(home, venue="kraken", pair="SUIUSD")

    assert body is not None
    run = _run(body, "hand-sui")
    # P&L here is in USD: a fee taken in another asset is not known in it, never charged to USD.
    assert (run["fees"], run["fee_source"], run["net_pnl"]) == (None, "unknown", None)
    for row in (_row(body, "USD"), _row(body, asset)):
        assert (row["status"], row["reason"], row["expected"]) == ("unchecked", "fee_unknown", None), row
    assert body["status"] != "matches"
