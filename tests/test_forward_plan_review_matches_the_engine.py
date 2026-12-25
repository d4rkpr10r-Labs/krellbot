"""The forward plan review in Strategies states only what the engines do.

``frontend/src/features/paper/forwardSummary.ts`` writes the review of a forward grid or basket. Its
examples (``forwardPlanExamples.json``, which the frontend tests read too) run here through the engines a
forward paper account uses, one claim at a time. Every plan is replayed as saved, with odd values: many
markets, 24-digit prices, tiny and whole-account caps, zero and non-zero fees.
"""

import copy
import json
import re
from decimal import Decimal, localcontext
from pathlib import Path

import pytest

from krellbot.application import research_portfolio
from krellbot.application.basket import check_plan, replay_basket
from krellbot.application.research_portfolio import market_identity
from krellbot.execution.grid import replay_grid
from krellbot.pack.lint import check_document

PAPER = Path(__file__).resolve().parents[1] / "frontend" / "src" / "features" / "paper"
EXAMPLES = json.loads((PAPER / "forwardPlanExamples.json").read_text(encoding="utf-8"))
PLANS = EXAMPLES["plans"]
REVIEW = (PAPER / "forwardSummary.ts").read_text(encoding="utf-8")
HOUR = 3_600_000
DAY = 24 * HOUR
PERIOD = {"1h": HOUR, "4h": 4 * HOUR, "1d": DAY}
LOT = Decimal("0.00000001")


def frames(rows, period=HOUR, books=None):
    """Bars from (open, high, low, close) rows, with a recorded book per bar when given."""
    bars = []
    for i, (open_, high, low, close) in enumerate(rows):
        bar = {"ts_ms": i * period, "open": open_, "high": high, "low": low, "close": close, "volume": "100"}
        if books is not None:
            asks, bids = books[i]
            bar["book"] = {"observed_at_ms": (i + 1) * period, "asks": asks, "bids": bids}
        bars.append(bar)
    return bars


def grid_tape(rows, *, cash="400", fee_bps=0, pair="SUIUSD", venue="kraken", period=HOUR, books=None, timeframe="1h"):
    return {
        "venue": venue,
        "pair": pair,
        "timeframe": timeframe,
        "cash": cash,
        "fee_bps": fee_bps,
        "frames": frames(rows, period, books),
    }


def fills(result):
    return [
        (f["bar"], f["level"], f["side"], Decimal(f["price"]), Decimal(f["qty"]), f["reason"]) for f in result["fills"]
    ]


def flat(price, count):
    return [(price, price, price, price)] * count


def test_every_review_example_is_a_plan_the_engine_runs():
    for name, plan in PLANS.items():
        assert check_document(plan) == [], name
        if "basket" in plan["execution"]:
            check_plan(plan)  # The forward start's own basket check.
            continue
        depth = plan["execution"]["grid"]["model"] == "depth_constrained"
        for market in plan["markets"]:  # A grid account runs on any one of its markets.
            tape = grid_tape(
                flat("11", 3),
                period=PERIOD[plan["timeframe"]],
                timeframe=plan["timeframe"],
                books=[([], [])] * 3 if depth else None,
                **market,
            )
            assert replay_grid(plan, tape)["fills"] == []


def test_the_review_reads_basket_pairs_as_the_engine_does_or_leaves_them_unknown():
    for venue, pair, expected in EXAMPLES["pairs"]:
        read = market_identity(venue, pair)
        if expected is not None:
            assert read == tuple(expected), (venue, pair)
        else:
            # Unknown in the review: the engine refuses the pair, or reads a Kraken symbol that ends in a
            # legacy code, a reading the review leaves to the engine rather than guess.
            kraken_suffix = venue == "kraken" and any(
                pair.endswith(code) for code in research_portfolio._KRAKEN_LEGACY_CODES
            )
            assert read is None or kraken_suffix, (venue, pair, read)


def test_the_review_keeps_the_engines_kraken_codes_and_usd_quotes():
    legacy = re.search(r"const KRAKEN_LEGACY = new Set\(\[(.*?)\]\);", REVIEW, re.DOTALL).group(1)
    assert set(re.findall(r'"([A-Z]+)"', legacy)) == set(research_portfolio._KRAKEN_LEGACY_CODES)
    quotes = re.search(r"const USD_QUOTES = \[(.*?)\];", REVIEW).group(1)
    assert set(re.findall(r'"([A-Z]+)"', quotes)) == set(research_portfolio._USD_QUOTES)
    common = re.search(r"const COMMON_QUOTES = new Set\(\[(.*?)\]\);", REVIEW).group(1)
    assert set(re.findall(r'"([A-Z]+)"', common)) == set(research_portfolio._COMMON_QUOTES)
    aliases = dict(re.findall(r'(\w+): "(\w+)"', re.search(r"const KRAKEN_ALIASES[^{]*\{(.*?)\}", REVIEW).group(1)))
    assert aliases == research_portfolio._kraken_aliases()


def test_a_candle_grid_buys_at_its_price_through_it_under_the_last_close_and_after_warm_up():
    """Trigger and size: each level's fixed share pays its buy and fee in whole lots, at the level's own price."""
    rows = [
        ("11", "11", "11", "11"),  # Its moving average has one bar: warm-up.
        ("11", "11", "9", "10"),  # Below 10, but the bar before was warm-up: no buy.
        ("10", "11", "9", "11"),  # 10 is not under the last close (10): no buy.
        ("11", "11", "10", "11"),  # Touches 10: no buy.
        ("9.5", "13", "9.5", "11"),  # Through 10: buys at 10, not at the 9.5 open. Its high cannot sell what it buys.
        ("11", "12", "9.5", "11"),  # Holds: no second buy below 10. Touches the 12 target: no sale.
        ("11", "12.01", "11", "11"),  # Through 12: sells at 12.
        ("11", "11", "9.9", "11"),  # Buys again with the same share after the gain.
    ]
    result = replay_grid(PLANS["grid"], grid_tape(rows, fee_bps=25))
    qty = Decimal("3.99002493")  # 20% of 400 cash, half of it, over 10 x (1 + 0.25%), down to whole lots.
    assert qty * 10 * Decimal("1.0025") <= 40 < (qty + LOT) * 10 * Decimal("1.0025")
    assert fills(result) == [
        (4, 1, "buy", 10, qty, "limit"),
        (6, 1, "sell", 12, qty, "limit"),
        (7, 1, "buy", 10, qty, "limit"),
    ]
    for row in result["fills"]:  # Each buy and sale pays the account's fee rate and nothing else.
        assert Decimal(row["fee"]) == Decimal(row["qty"]) * Decimal(row["price"]) * Decimal("0.0025")
        assert Decimal(row["qty"]) % LOT == 0


def test_a_candle_grid_stop_sits_below_the_buy_never_moves_and_wins_its_purchase_bar_and_target():
    grid = PLANS["grid"]
    warm = flat("11", 2)
    # Bought at 10 on a bar that falls through 7, 30% below: the stop sells on that bar. Level 8 holds (stop 5.6).
    bought = replay_grid(grid, grid_tape(warm + [("11", "11", "6.9", "7")]))
    assert fills(bought) == [
        (2, 1, "buy", 10, 4, "limit"),
        (2, 1, "sell", 7, 4, "stop"),
        (2, 2, "buy", 8, 5, "limit"),
    ]
    assert Decimal(bought["levels"][1]["stop"]) == Decimal("5.6")
    # A gap under the stop sells at the open.
    gapped = replay_grid(
        grid, grid_tape(warm + [("11", "11", "9.5", "11"), ("11", "11", "10", "11"), ("6", "8", "6", "8")])
    )
    assert fills(gapped)[1] == (4, 1, "sell", 6, 4, "stop")
    # One bar through both the stop and the target: the stop sells, at the stop.
    both = replay_grid(grid, grid_tape(warm + [("11", "11", "9.5", "11"), ("11", "12.5", "6.9", "11")]))
    assert fills(both)[1] == (3, 1, "sell", 7, 4, "stop")
    # The stop stays at 7 while the price climbs.
    climbing = replay_grid(grid, grid_tape(warm + [("11", "11", "9.5", "11"), ("11", "11.9", "11", "11.9")]))
    assert Decimal(climbing["levels"][0]["stop"]) == 7


def test_a_candle_grid_exit_sells_every_level_at_the_next_open_and_beats_the_entry():
    grid = copy.deepcopy(PLANS["grid"])
    grid["exit"] = ["mean", "<", 10.5]
    rows = flat("11", 2) + [
        ("11", "11", "7.9", "11"),  # Both levels buy.
        ("10", "10", "9.9", "9.9"),  # Close 9.9 > 1 and the average 10.45 < 10.5: both rules hold.
        ("10.2", "11", "7.5", "11"),  # The exit wins: every level sells at the 10.2 open and nothing buys.
    ]
    result = replay_grid(grid, grid_tape(rows))
    assert fills(result)[-2:] == [
        (4, 1, "sell", Decimal("10.2"), 4, "signal_exit"),
        (4, 2, "sell", Decimal("10.2"), 5, "signal_exit"),
    ]


def test_a_fine_grid_keeps_24_digit_prices_and_its_stop_and_never_buys_a_share_under_one_lot():
    grid = PLANS["fineGrid"]
    buy = "999999999999.000000000001"
    rows = [("999999999999.9", "999999999999.9", "999999999999.9", "999999999999.9")] * 2 + [
        ("999999999999.9", "999999999999.9", "999999999999", "999999999999.9")
    ]
    tape = grid_tape(rows, cash="999999999999", pair="BTC-USD", venue="coinbase", period=4 * HOUR, timeframe="4h")
    result = replay_grid(grid, tape)
    (bar, level, side, price, qty, _reason), *_ = fills(result)
    assert (bar, level, side, price) == (2, 1, "buy", Decimal(buy))
    assert qty * price <= Decimal(999999999999) / 100 * Decimal("0.9999")
    with localcontext() as context:
        context.prec = 80
        assert Decimal(result["levels"][0]["stop"]) == Decimal(buy) * (1 - Decimal("0.000001") / 100)
    # With 1 cash the first level's share, 0.009999, buys less than one lot at its price: never.
    tiny = replay_grid(grid, {**tape, "cash": "1"})
    assert tiny["fills"] == []


def depth_rows(count):
    """Bars with a range of 2 around 11 every time: the 2-bar average true range is 2."""
    return [("11", "12", "10", "11")] * count


def test_a_depth_grid_fills_only_against_shown_size_and_its_atr_stop_sells_into_bids_at_no_more_than_it():
    grid = PLANS["depthGrid"]
    books = [([], [])] * 3 + [
        ([["9.5", "5"], ["10", "3"]], []),  # Level 10 buys 8 at 10 against asks at or under it, not its 25.
        ([], [["11", "3"]]),  # Sells 3 at its 11 target against the bid at or over it.
        ([["9", "100"]], [["8.9", "2"]]),  # Closing best bid 8.9 under the 9 stop: 2 sell at 8.9; no level buys.
        ([], [["9.5", "10"]]),  # The rest sell at 9, never above the stop.
    ]
    tape = grid_tape(depth_rows(7), cash="1000", books=books, period=DAY, timeframe="1d")
    result = replay_grid(grid, tape)
    assert fills(result) == [
        (3, 1, "buy", 10, 8, "limit"),
        (4, 1, "sell", 11, 3, "limit"),
        (5, 1, "sell", Decimal("8.9"), 2, "stop"),
        (6, 1, "sell", 9, 3, "stop"),
    ]
    # Stop 0.5 x the 2-bar average true range (2) below the 10 buy, the same on every later bar.
    for bars in (4, 5):
        partial = replay_grid(grid, {**tape, "frames": tape["frames"][:bars]})
        assert Decimal(partial["levels"][0]["stop"]) == 9


def test_a_depth_grid_exit_sells_into_the_next_recorded_bids():
    grid = copy.deepcopy(PLANS["depthGrid"])
    grid["exit"] = ["mean", "<", 10.5]
    rows = depth_rows(4) + [("11", "11", "9.9", "9.9"), ("11", "11", "10", "11"), ("11", "11", "10", "11")]
    books = [([], [])] * 3 + [([["10", "25"]], []), ([], []), ([], [["10.2", "10"]]), ([], [["10.1", "100"]])]
    result = replay_grid(grid, grid_tape(rows, cash="1000", books=books, period=DAY, timeframe="1d"))
    assert fills(result) == [
        (3, 1, "buy", 10, 25, "limit"),
        (5, 1, "sell", Decimal("10.2"), 10, "signal_exit"),  # Only the bids shown: the rest waits.
        (6, 1, "sell", Decimal("10.1"), 15, "signal_exit"),
    ]


def basket_tape(series, *, cash="1000", fee_bps=0, timeframe="1h", period=HOUR):
    return {
        "venue": "kraken",
        "timeframe": timeframe,
        "cash": cash,
        "fee_bps": fee_bps,
        "series": {pair: frames(rows, period) for pair, rows in series.items()},
    }


def basket_fills(result):
    return [
        (f["bar"], f["symbol"], f["side"], Decimal(f["price"]), Decimal(f["qty"]), f["reason"]) for f in result["fills"]
    ]


def test_a_basket_rebalances_at_the_open_past_its_band_and_holds_within_it():
    basket = PLANS["basket"]
    result = replay_basket(basket, basket_tape({"BTCUSD": flat("10", 4), "ETHUSD": flat("5", 4)}))
    # Bar 1 follows a warm-up bar. Bar 2 buys the targets at its open with zero fees. Bar 3 is within the band.
    assert basket_fills(result) == [(2, "BTC", "buy", 10, 50, "rebalance"), (2, "ETH", "buy", 5, 60, "rebalance")]
    assert [row["reason"] for row in result["decisions"]] == ["warmup", "rebalance", "within_band"]
    assert Decimal(result["cash"]) == 200


def test_a_basket_aims_at_its_targets_after_its_own_fees_with_the_cash_on_hand_in_whole_lots():
    result = replay_basket(PLANS["basket"], basket_tape({"BTCUSD": flat("10", 3), "ETHUSD": flat("5", 3)}, fee_bps=40))
    cash = Decimal(result["cash"])
    assert cash >= 0
    held = {row["symbol"]: Decimal(row["quantity"]) for row in result["weights"]}
    equity = cash + held["BTC"] * 10 + held["ETH"] * 5
    assert abs(held["BTC"] * 10 - equity / 2) <= LOT * 10  # Within a lot of 50% of what is left after fees.
    assert abs(held["ETH"] * 5 - equity * Decimal("0.3")) <= LOT * 5
    for row in result["fills"]:
        assert Decimal(row["qty"]) % LOT == 0
        assert Decimal(row["fee"]) == Decimal(row["qty"]) * Decimal(row["price"]) * Decimal("0.004")


def test_a_basket_stop_follows_the_highest_price_paid_and_sells_at_it_or_a_lower_open():
    basket = PLANS["basket"]
    btc = flat("10", 3) + [("12.5", "12.5", "12.5", "12.5"), ("12.5", "12.5", "9.9", "11")]
    eth = flat("5", 3) + [("10", "10", "10", "10"), ("10", "10", "10", "10")]
    result = replay_basket(basket, basket_tape({"BTCUSD": btc, "ETHUSD": eth}))
    # BTC bought at 10 (stop 8), then at 12.5 (stop 10). Bar 4 opens within the band; its 9.9 low sells it all at 10.
    assert (3, "BTC", "buy", Decimal("12.5"), 7, "rebalance") in basket_fills(result)
    assert basket_fills(result)[-1] == (4, "BTC", "sell", 10, 57, "stop")
    assert result["decisions"][-1]["open_drift_pct"] is not None and result["decisions"][-1]["reason"] == "stop"
    # An open at or under the stop sells there, and that bar rebalances nothing.
    gapped = replay_basket(
        basket, basket_tape({"BTCUSD": flat("10", 3) + [("7.9", "9", "7.9", "9")], "ETHUSD": flat("5", 4)})
    )
    assert basket_fills(gapped)[-1] == (3, "BTC", "sell", Decimal("7.9"), 50, "stop")
    assert gapped["decisions"][-1]["reason"] == "stop"


def test_a_basket_exit_sells_every_asset_at_the_next_open_and_beats_the_entry():
    basket = copy.deepcopy(PLANS["basket"])
    basket["exit"] = ["mean", "<", 9]
    btc = flat("10", 3) + flat("8.5", 2) + flat("8.6", 1)  # Close 8.5 > 1 and an 8.5 average under 9: both hold.
    result = replay_basket(basket, basket_tape({"BTCUSD": btc, "ETHUSD": flat("5", 6)}))
    assert [row[:4] + row[5:] for row in basket_fills(result)[-2:]] == [
        (5, "BTC", "sell", Decimal("8.6"), "signal_exit"),
        (5, "ETH", "sell", 5, "signal_exit"),
    ]
    assert {row["symbol"]: Decimal(row["quantity"]) for row in result["weights"]} == {
        "BTC": 0,
        "ETH": 0,
        "USD": Decimal(result["cash"]),
    }


def test_a_wide_basket_reads_krakens_legacy_name_and_puts_no_cash_target_at_zero():
    basket = PLANS["wideBasket"]
    pairs = ["XXBTZUSD", "ETHUSD", "SOL-USD", "DOTUSD"]
    tape = basket_tape({pair: flat("10", 3) for pair in pairs}, timeframe="1d", period=DAY)
    result = replay_basket(basket, tape)
    assert {row["symbol"]: row["target_pct"] for row in result["weights"]} == {
        "BTC": "25.5",
        "ETH": "24.4999",
        "SOL": "0.0001",
        "DOT": "50",
        "USD": "0",
    }
    assert {f["symbol"] for f in result["fills"]} == {"BTC", "ETH", "SOL", "DOT"}


@pytest.mark.parametrize("pct", [79, 1])
def test_a_basket_whose_assets_exceed_its_cap_never_runs(pct):
    basket = copy.deepcopy(PLANS["basket"])
    basket["risk"]["max_account_pct"] = pct
    with pytest.raises(ValueError):
        check_plan(basket)
