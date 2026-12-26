"""The forward plan review in Strategies states only what the engines do.

``frontend/src/features/paper/forwardSummary.ts`` writes the review of a forward grid or basket. Every
sentence it shows for the examples in ``forwardPlanExamples.json`` is listed there once, as a claim with an
id, and the frontend test pins each example's rows to exactly those claims. Here each claim is proven: by a
test below that runs the engines a forward paper account uses (``@proves``), or, for the account rules, by
the existing forward account tests named in ``ACCOUNT_TESTS``. A claim no test proves fails the suite.
"""

import copy
import importlib
import json
import re
from decimal import Decimal, localcontext
from pathlib import Path

import pytest

from krellbot.application import forward, research_portfolio
from krellbot.application.basket import check_plan, replay_basket
from krellbot.application.research_portfolio import market_identity
from krellbot.execution.grid import replay_grid
from krellbot.pack.indicators import compute
from krellbot.pack.lint import check_document
from krellbot.pack.model import Candle
from tests.test_forward_basket import Basket
from tests.test_forward_grid import Session
from tests.test_grid_replay import booked
from tests.test_grid_replay import pack as depth_pack

PAPER = Path(__file__).resolve().parents[1] / "frontend" / "src" / "features" / "paper"
EXAMPLES = json.loads((PAPER / "forwardPlanExamples.json").read_text(encoding="utf-8"))
PLANS = EXAMPLES["plans"]
CLAIMS = {row["id"]: row for row in EXAMPLES["claims"]}
REVIEW = (PAPER / "forwardSummary.ts").read_text(encoding="utf-8")
HOUR = 3_600_000
DAY = 24 * HOUR
PERIOD = {"1h": HOUR, "4h": 4 * HOUR, "1d": DAY}
LOT = Decimal("0.00000001")
PROVEN: dict[str, list[str]] = {}

# The account's own rules, pinned by the forward account tests: (module, test) for each claim.
ACCOUNT_TESTS = {
    "account.moves": [
        ("test_forward_grid", "test_observations_cannot_change_the_market_or_skip_a_bar"),
        ("test_forward_basket", "test_an_observation_without_exactly_the_next_bar_of_every_market_changes_nothing"),
    ],
    "account.start": [
        (
            "test_forward_grid",
            "test_a_forward_grid_buys_only_after_its_warm_up_and_shows_in_paper_risk_after_a_restart",
        ),
        ("test_forward_grid", "test_a_bar_already_open_at_the_start_never_buys"),
    ],
    "account.later": [
        ("test_forward_commit_clock", "test_only_a_bar_still_current_under_the_lock_can_add_exposure"),
        ("test_forward_grid", "test_a_freeze_or_a_new_freeze_generation_stops_buying_while_sales_continue"),
        ("test_forward_grid", "test_a_freeze_while_a_bar_is_open_stops_it_buying_even_after_a_late_step"),
        ("test_forward_grid", "test_after_a_release_buying_waits_for_a_bar_that_opens_after_a_step_has_seen_it"),
        ("test_forward_grid", "test_a_close_waits_for_the_first_open_after_the_request"),
        ("test_forward_grid", "test_a_loss_realized_by_a_stop_engages_the_freeze"),
    ],
    "account.price_age": [
        ("test_forward_grid", "test_under_a_loss_limit_a_purchase_needs_a_bar_no_older_than_its_limit")
    ],
    "account.cannot_buy_sells": [
        ("test_forward_basket", "test_a_new_freeze_generation_or_a_late_bar_keeps_sales_and_stops_but_buys_nothing"),
        ("test_forward_commit_clock", "test_sales_still_settle_when_processing_outlasts_the_next_close"),
    ],
    "basket.every_market": [
        ("test_forward_basket", "test_an_observation_without_exactly_the_next_bar_of_every_market_changes_nothing"),
    ],
}


def proves(*ids):
    """Marks the claims a test proves. Each must be a claim of the review."""

    def mark(test):
        for claim in ids:
            assert claim in CLAIMS, claim
            PROVEN.setdefault(claim, []).append(test.__name__)
        return test

    return mark


def numbers(claim):
    """The numbers a claim states, in order, so a test can check them against what the engine used."""
    return [Decimal(n) for n in re.findall(r"\d+(?:\.\d+)?", CLAIMS[claim]["text"])]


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


def never_short(rows):
    """No sale is larger than what its level or asset holds at the time: neither kind goes short."""
    held = {}
    for row in rows:
        key = row.get("level", row.get("symbol"))
        held[key] = held.get(key, Decimal(0)) + Decimal(row["qty"]) * (1 if row["side"] == "buy" else -1)
        assert held[key] >= 0, row


def trend(plan, exit_=("low", "<", 9)):
    """The plan on an efficiency ratio, which has no value over two bars of flat closes, and a low exit."""
    plan = copy.deepcopy(plan)
    plan["indicators"] = {"trend": {"fn": "efficiency_ratio", "src": "close", "len": 2}}
    plan["entry"] = ["trend", ">", 0.1]
    plan["exit"] = list(exit_)
    assert check_document(plan) == []
    return plan


def test_every_claim_is_one_sentence_proven_by_an_engine_test():
    for claim, tests in ACCOUNT_TESTS.items():
        assert claim in CLAIMS, claim
        for module, name in tests:  # Each named test exists, so the claim stays pinned.
            assert callable(getattr(importlib.import_module(f"tests.{module}"), name)), (module, name)
    assert set(CLAIMS) == set(PROVEN) | set(ACCOUNT_TESTS)
    for claim in CLAIMS.values():
        assert re.fullmatch(r"[A-Z].*\.", claim["text"]) and not re.search(r"\. [A-Z]", claim["text"]), claim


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


@proves("grid.entry", "grid.candle.fills", "grid.cash", "grid.levels", "grid.share", "fee", "grid.buys_again")
@proves("grid.no_short")
def test_a_candle_grid_buys_at_its_price_through_it_under_the_last_close_and_after_warm_up():
    """Each level's fixed share pays its buy and fee in whole lots, at the level's own price."""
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
    assert numbers("grid.cash") == [20] and numbers("grid.levels") == [10, 12, 50, 8, 10, 50]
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
    never_short(result["fills"])


@proves("grid.stop", "grid.candle.stop_sells", "grid.stop_beats_target")
def test_a_candle_grid_stop_sits_below_the_buy_never_moves_and_wins_its_purchase_bar_and_target():
    grid = PLANS["grid"]
    assert numbers("grid.stop") == [30]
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
    # The stop stays at 7 while the price climbs: set once.
    climbing = replay_grid(grid, grid_tape(warm + [("11", "11", "9.5", "11"), ("11", "11.9", "11", "11.9")]))
    assert Decimal(climbing["levels"][0]["stop"]) == 7


@proves("grid.candle.exit", "exit_wins")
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


RISING = [("10", "10", "10", "10"), ("10", "10.5", "10", "10.5"), ("11", "11", "11", "11")]  # Bar 2 has a ratio.


@proves("grid.no_value")
def test_a_bar_without_an_indicator_value_still_trades_on_the_bar_before_it_and_the_grid_bar_after_it_does_not():
    grid = trend(PLANS["grid"])
    # Bar 4's closes (11, 11, 11) give no ratio, yet it buys level 10 on bar 3's signal. Bar 5 follows a bar
    # without a value: its 7.9 low buys no level 8, and its own low meets the exit rule, which goes unread.
    after = RISING + [("11", "11", "11", "11"), ("11", "11", "9.5", "11"), ("11", "11", "7.9", "11")]
    held = replay_grid(grid, grid_tape(after + flat("11", 1)))
    assert fills(held) == [(4, 1, "buy", 10, 4, "limit")]
    assert Decimal(held["levels"][0]["held"]) == 4
    # Bar 5 closing at 11.2 gives a ratio instead: the same low makes the exit sell at bar 6's open.
    read = replay_grid(grid, grid_tape(after[:5] + [("11", "11.2", "7.9", "11.2"), ("10.6",) * 4]))
    assert fills(read)[-1] == (6, 1, "sell", Decimal("10.6"), 4, "signal_exit")
    # After a bar without a value, targets and stops still sell.
    target = replay_grid(grid, grid_tape(after + [("11", "12.5", "11", "11")]))
    assert fills(target)[-1] == (6, 1, "sell", 12, 4, "limit")
    stopped = replay_grid(grid, grid_tape(after + [("11", "11", "6.9", "11")]))
    assert fills(stopped)[-1] == (6, 1, "sell", 7, 4, "stop")
    # The exit rule held on bar 4, which has a ratio; bar 5 has none, yet sells at its open on bar 4's signal.
    exits = RISING + [("11", "11.2", "9.5", "11.2"), ("11", "11.2", "8.5", "11.2"), ("11.1", "11.2", "11.1", "11.2")]
    sold = replay_grid(grid, grid_tape(exits))
    assert fills(sold) == [(3, 1, "buy", 10, 4, "limit"), (5, 1, "sell", Decimal("11.1"), 4, "signal_exit")]


@proves("grid.no_value")
def test_after_a_depth_bar_without_an_indicator_value_the_exit_rule_starts_no_sale_but_one_started_goes_on():
    books = [([], [])] * 3 + [([["10", "40"]], []), ([], []), ([], [["10.4", "2"]]), ([], [["10.4", "3"]])]
    books += [([], [["10.4", "100"]])]
    rows = [("10", "12", "10", "10"), ("10.5", "12.5", "10.5", "10.5"), ("11", "13", "11", "11")]
    tape = {"cash": "1000", "period": DAY, "timeframe": "1d"}
    # Bar 4's closes (11, 11, 11) give no ratio: its 10.5 low meets the exit rule, which starts no sale.
    quiet = trend(PLANS["depthGrid"], exit_=("low", "<", 10.6))
    unread = rows + [("11", "13", "10.9", "11"), ("11", "12", "10.5", "11")] + [("11", "12", "10.9", "11.3")] * 3
    assert fills(replay_grid(quiet, grid_tape(unread, books=books, **tape))) == [(3, 1, "buy", 10, 25, "limit")]
    # An exit started on bars with a value keeps selling into bids after a bar without one (bar 6).
    queued = trend(PLANS["depthGrid"], exit_=("close", "<", 10.6))
    started = (
        rows + [("11", "13", "10.9", "11"), ("11", "12", "10.5", "10.55")] + [("10.55", "12", "10.5", "10.55")] * 3
    )
    assert fills(replay_grid(queued, grid_tape(started, books=books, **tape))) == [
        (3, 1, "buy", 10, 25, "limit"),
        (5, 1, "sell", Decimal("10.4"), 2, "signal_exit"),
        (6, 1, "sell", Decimal("10.4"), 1, "signal_exit"),
        (7, 1, "sell", Decimal("10.4"), 22, "signal_exit"),
    ]


@proves("grid.fine.cash", "grid.fine.levels", "grid.fine.stop", "grid.buys_again")
def test_a_fine_grid_keeps_24_digit_prices_and_its_stop_and_never_buys_a_share_under_one_lot():
    grid = PLANS["fineGrid"]
    assert numbers("grid.fine.cash") == [1] and numbers("grid.fine.stop") == [Decimal("0.000001")]
    assert numbers("grid.fine.levels")[:3] == [
        Decimal("999999999999.000000000001"),
        Decimal("999999999999.000000000002"),
        Decimal("99.99"),
    ]
    buy = "999999999999.000000000001"
    rows = [("999999999999.9", "999999999999.9", "999999999999.9", "999999999999.9")] * 2 + [
        ("999999999999.9", "999999999999.9", "999999999999", "999999999999.9")
    ]
    tape = grid_tape(rows, cash="999999999999", pair="BTC-USD", venue="coinbase", period=4 * HOUR, timeframe="4h")
    result = replay_grid(grid, tape)
    (bar, level, side, price, qty, _reason), *_ = fills(result)
    assert (bar, level, side, price) == (2, 1, "buy", Decimal(buy))
    # 1% of the cash, 99.99% of that for level 1, in whole lots.
    assert qty * price <= Decimal(999999999999) / 100 * Decimal("0.9999") < (qty + LOT) * price
    with localcontext() as context:
        context.prec = 80
        assert Decimal(result["levels"][0]["stop"]) == Decimal(buy) * (1 - Decimal("0.000001") / 100)
    # With 1 cash the first level's share, 0.009999, buys less than one lot at its price: never.
    tiny = replay_grid(grid, {**tape, "cash": "1"})
    assert tiny["fills"] == []


@proves("grid.zero_stop")
def test_a_100_percent_grid_stop_sits_at_zero_and_never_sells():
    grid = PLANS["zeroStopGrid"]
    # Lows of 0.00000001 under closes of 2, which keep the exit rule (a 2-bar average under 1) from selling.
    rows = flat("11", 2) + [("11", "11", "9.5", "11"), ("11", "11", "0.00000001", "2")]
    result = replay_grid(grid, grid_tape(rows + [("2", "2", "0.00000001", "2")] * 3))
    assert [Decimal(level["stop"]) for level in result["levels"]] == [0, 0]
    assert [row[5] for row in fills(result)] == ["limit", "limit"]  # Both levels bought; nothing ever stops out.
    assert [Decimal(level["held"]) for level in result["levels"]] == [4, 5]


@proves("whole_cash", "grid.buys_again")
def test_repeated_stopped_trades_spend_a_grids_same_share_until_almost_no_cash_is_left():
    grid = copy.deepcopy(PLANS["grid"])
    grid["execution"]["entries"][1]["limit_price"] = "1"  # Only level 10 trades.
    grid["execution"]["grid"]["sell_limits"][1] = "2"
    # Every bar buys at 10 and stops out at 7 on the same bar: 30% of the share lost each time.
    result = replay_grid(grid, grid_tape(flat("11", 2) + [("11", "11", "6.9", "11")] * 150))
    assert {(row[1], row[2], row[5]) for row in fills(result)} == {(1, "buy", "limit"), (1, "sell", "stop")}
    buys = [row[4] for row in fills(result) if row[2] == "buy"]
    assert buys[0] == 4 and buys[-1] < LOT * 10 and len(buys) < 150  # Low cash shrinks the buys, then skips them.
    assert Decimal(result["cash"]) < Decimal("0.000001")  # Of the 400 it started with.


@proves("whole_cash")
def test_a_grid_at_the_highest_fee_rate_it_accepts_ends_with_no_cash_and_no_units():
    tape = {**grid_tape(flat("11", 2) + [("11", "12.5", "9.5", "11")] * 80), "fee_bps": 10000}
    result = replay_grid(PLANS["grid"], tape)
    assert Decimal(result["cash"]) == 0
    assert all(Decimal(level["held"]) == 0 for level in result["levels"])


def depth_rows(count):
    """Bars with a range of 2 around 11 every time: the 2-bar average true range is 2."""
    return [("11", "12", "10", "11")] * count


@proves("grid.depth.fills", "grid.depth.stop_sells", "grid.depth.no_buy_while_selling")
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
    never_short(result["fills"])


@proves("grid.depth.stop", "grid.depth.atr_warmup", "grid.stop_beats_target")
def test_a_depth_grid_stop_takes_the_average_true_range_of_the_bar_before_the_buy_and_never_goes_below_zero():
    grid = PLANS["depthGrid"]
    assert numbers("grid.depth.stop") == [Decimal("0.5"), 2]
    rows = [
        ("11", "12", "10", "11"),
        ("11", "12", "10", "11"),  # No 2-bar average true range yet: bar 2 buys nothing against its asks.
        ("11", "13", "9", "11"),
        ("11", "14", "8", "11"),  # The last closed bar before the buy: its range widens the average again.
        ("11", "11.5", "10.5", "11"),  # Level 10 buys 25 here, against the ask at 10.
    ]
    books = [([], []), ([], []), ([["10", "25"]], []), ([], []), ([["10", "25"]], [])]
    tape = grid_tape(rows, cash="1000", books=books, period=DAY, timeframe="1d")
    result = replay_grid(grid, tape)
    assert fills(result) == [(4, 1, "buy", 10, 25, "limit")]
    candles = [Candle(i, *(Decimal(price) for price in row), Decimal(100)) for i, row in enumerate(rows)]
    atr = compute(candles, {"fn": "atr", "len": 2})
    assert atr[1] is None and len({atr[2], atr[3], atr[4]}) == 3  # A different average on each bar.
    stop = Decimal(result["levels"][0]["stop"])
    assert stop == 10 - Decimal("0.5") * Decimal(str(atr[3])) == Decimal("7.75")
    # A stop that would be below zero sits at zero, and a bar's lowest price never reaches it.
    deep = copy.deepcopy(grid)
    deep["risk"]["stop"]["mult"] = 20
    floor = {**tape, "frames": tape["frames"] + frames([("1", "1", "0.00000001", "1")], DAY, [([], [["1", "25"]])])}
    floor["frames"][-1].update(ts_ms=5 * DAY, book={"observed_at_ms": 6 * DAY, "asks": [], "bids": [["1", "25"]]})
    zero = replay_grid(deep, floor)
    assert Decimal(zero["levels"][0]["stop"]) == 0 and [row[5] for row in fills(zero)] == ["limit"]
    # One bar reaching the stop and with bids over the 11 target: the stop sells, at no more than the stop.
    both = {**tape, "frames": tape["frames"] + frames([("11", "12", "7", "11")], DAY, [([], [["11.5", "100"]])])}
    both["frames"][-1].update(ts_ms=5 * DAY, book={"observed_at_ms": 6 * DAY, "asks": [], "bids": [["11.5", "100"]]})
    assert fills(replay_grid(grid, both))[-1] == (5, 1, "sell", Decimal("7.75"), 25, "stop")


@proves("grid.depth.exit", "grid.depth.cash", "grid.depth.levels")
def test_a_depth_grid_exit_sells_into_the_next_recorded_bids():
    grid = copy.deepcopy(PLANS["depthGrid"])
    grid["exit"] = ["mean", "<", 10.5]
    rows = depth_rows(4) + [("11", "11", "9.9", "9.9"), ("11", "11", "10", "11"), ("11", "11", "10", "11")]
    books = [([], [])] * 3 + [([["10", "25"]], []), ([], []), ([], [["10.2", "10"]]), ([], [["10.1", "100"]])]
    result = replay_grid(grid, grid_tape(rows, cash="1000", books=books, period=DAY, timeframe="1d"))
    assert fills(result) == [
        (3, 1, "buy", 10, 25, "limit"),  # Level 10's 25% of the whole 1000: 25 at 10.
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


@proves("basket.signal", "basket.rebalance", "basket.one_cash", "basket.targets", "basket.invested")
def test_a_basket_rebalances_at_the_open_past_its_band_and_holds_within_it():
    basket = PLANS["basket"]
    assert numbers("basket.rebalance") == [Decimal("0.05"), 1] and numbers("basket.invested") == [80]
    assert numbers("basket.targets") == [50, 30, 20]
    result = replay_basket(basket, basket_tape({"BTCUSD": flat("10", 4), "ETHUSD": flat("5", 4)}))
    # Bar 1 follows a warm-up bar. Bar 2 buys the targets at its open with zero fees. Bar 3 is within the band.
    assert basket_fills(result) == [(2, "BTC", "buy", 10, 50, "rebalance"), (2, "ETH", "buy", 5, 60, "rebalance")]
    assert [row["reason"] for row in result["decisions"]] == ["warmup", "rebalance", "within_band"]
    assert Decimal(result["cash"]) == 200  # One cash balance: 20% of the value, so 80% in assets.
    # ETH 0.04 points past its target at the open stays within the 0.05-point band; 0.06 points past rebalances.
    for price, reason in (("5.0095", "within_band"), ("5.0145", "rebalance")):
        moved = replay_basket(basket, basket_tape({"BTCUSD": flat("10", 4), "ETHUSD": flat("5", 3) + [(price,) * 4]}))
        assert moved["decisions"][-1]["reason"] == reason, price


@proves("basket.aims", "fee")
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


@proves("basket.stop", "basket.stop_sells", "basket.stop_open_no_rebalance", "basket.no_short")
def test_a_basket_stop_follows_the_highest_price_paid_and_sells_at_it_or_a_lower_open():
    basket = PLANS["basket"]
    assert numbers("basket.stop") == [20]
    btc = flat("10", 3) + [("12.5", "12.5", "12.5", "12.5"), ("12.5", "12.5", "9.9", "11")]
    eth = flat("5", 3) + [("10", "10", "10", "10"), ("10", "10", "10", "10")]
    result = replay_basket(basket, basket_tape({"BTCUSD": btc, "ETHUSD": eth}))
    # BTC bought at 10 (stop 8), then at 12.5 (stop 10). Bar 4 opens within the band; its 9.9 low sells it all at 10.
    assert (3, "BTC", "buy", Decimal("12.5"), 7, "rebalance") in basket_fills(result)
    assert basket_fills(result)[-1] == (4, "BTC", "sell", 10, 57, "stop")
    assert result["decisions"][-1]["open_drift_pct"] is not None and result["decisions"][-1]["reason"] == "stop"
    # Holding none, BTC starts again: bought back at 9, its stop is 7.2, so a 7.5 low no longer sells it.
    again = btc + [("9", "9", "9", "9"), ("9", "9", "7.5", "9")]
    later = replay_basket(basket, basket_tape({"BTCUSD": again, "ETHUSD": eth + flat("10", 2)}))
    assert basket_fills(later)[-1] == (5, "BTC", "buy", 9, Decimal("71.25"), "rebalance")
    # An open at or under the stop sells there, and that bar rebalances nothing.
    gapped = replay_basket(
        basket, basket_tape({"BTCUSD": flat("10", 3) + [("7.9", "9", "7.9", "9")], "ETHUSD": flat("5", 4)})
    )
    assert basket_fills(gapped)[-1] == (3, "BTC", "sell", Decimal("7.9"), 50, "stop")
    assert gapped["decisions"][-1]["reason"] == "stop"
    never_short(result["fills"] + gapped["fills"])


@proves("basket.exit", "exit_wins", "basket.no_short")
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
    never_short(result["fills"])


@proves("basket.no_value")
def test_a_bar_without_an_indicator_value_still_trades_on_the_bar_before_it_and_the_basket_bar_after_it_does_not():
    basket = trend(PLANS["basket"])
    btc = [("10",) * 4, ("10.5",) * 4, ("11",) * 4]
    # Bar 4's closes (11, 11, 11) give no ratio, yet it rebalances at its open on bar 3's signal (ETH moved).
    # Bar 5 follows it and rebalances nothing, although ETH has moved again.
    moved = replay_basket(
        basket,
        basket_tape({"BTCUSD": btc + [("11",) * 4] * 3, "ETHUSD": flat("5", 4) + flat("6", 1) + flat("7", 1)}),
    )
    assert [(row["bar"], row["signal"], row["reason"]) for row in moved["decisions"]][-3:] == [
        (3, "entry", "rebalance"),
        (4, "entry", "rebalance"),
        (5, "warmup", "warmup"),
    ]
    assert {row[0] for row in basket_fills(moved)} == {3, 4}
    # BTC buys at bar 3's 11 open (stop 8.8). Bar 4 has no ratio and meets the exit rule with its 8.5 low, unread.
    unread = btc + [("11",) * 4, ("11", "11", "8.5", "11"), ("11",) * 4]
    eth = flat("5", 6)
    result = replay_basket(basket, basket_tape({"BTCUSD": unread, "ETHUSD": eth}))
    assert [(f[0], f[1], f[2], f[5]) for f in basket_fills(result)] == [
        (3, "BTC", "buy", "rebalance"),
        (3, "ETH", "buy", "rebalance"),
        (4, "BTC", "sell", "stop"),  # Only its stop sells BTC; ETH is never sold.
    ]
    assert {row["symbol"]: Decimal(row["quantity"]) for row in result["weights"]}["ETH"] == 60
    # With a ratio of 0 on that bar instead (closes 11, 11.2, 11), the exit rule sells ETH at the next open.
    read = btc + [("11", "11.2", "11", "11.2"), ("11", "11", "8.5", "11"), ("11",) * 4]
    sold = replay_basket(basket, basket_tape({"BTCUSD": read, "ETHUSD": eth}))
    assert basket_fills(sold)[-1][:3] + basket_fills(sold)[-1][5:] == (5, "ETH", "sell", "signal_exit")
    # The exit rule held on bar 4, which has a ratio; bar 5 has none, yet sells everything at its open.
    exits = trend(PLANS["basket"], exit_=("low", "<", 9.5))
    late = btc + [("11", "11.2", "11", "11.2"), ("11.2", "11.2", "9.2", "11.2"), ("11.1", "11.2", "11.1", "11.2")]
    last = replay_basket(exits, basket_tape({"BTCUSD": late, "ETHUSD": eth}))
    assert [row[:3] + row[5:] for row in basket_fills(last)[-2:]] == [
        (5, "BTC", "sell", "signal_exit"),
        (5, "ETH", "sell", "signal_exit"),
    ]
    assert basket_fills(last)[-2][3] == Decimal("11.1")


@proves("basket.wide.signal", "basket.wide.rebalance", "basket.wide.targets", "basket.wide.invested")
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
    assert Decimal(result["cash"]) < 10  # All of it in assets but what whole lots leave.
    # The signal is SOL's: with SOL closing at 0.5 the entry rule (close over 1) never holds, whatever the rest do.
    quiet = basket_tape(
        {**{pair: flat("10", 3) for pair in pairs}, "SOL-USD": flat("0.5", 3)}, timeframe="1d", period=DAY
    )
    assert replay_basket(basket, quiet)["fills"] == []


@proves("basket.zero_stop", "whole_cash")
def test_a_100_percent_basket_stop_sits_at_zero_never_sells_and_a_collapse_takes_nearly_all_the_cash():
    basket = PLANS["wideBasket"]
    pairs = ["XXBTZUSD", "ETHUSD", "SOL-USD", "DOTUSD"]
    # Lows of 0.00000001 sell nothing; then every price falls to 0.0001 and the exit rule sells there.
    collapse = flat("10", 3) + [("10", "10", "0.00000001", "2")] + flat("2", 1) + flat("0.0001", 3)
    tape = basket_tape({pair: collapse for pair in pairs}, timeframe="1d", period=DAY)
    result = replay_basket(basket, tape)
    assert {f["reason"] for f in result["fills"]} == {"rebalance", "signal_exit"}  # No stop ever sells.
    assert min(f["bar"] for f in result["fills"] if f["reason"] == "signal_exit") == 7
    value = Decimal(result["cash"]) + sum(
        Decimal(row["quantity"]) * Decimal("0.0001") for row in result["weights"] if row["symbol"] != "USD"
    )
    assert value < Decimal("0.02")  # Of 1000.


@pytest.mark.parametrize("pct", [79, 1])
@proves("basket.invested")
def test_a_basket_whose_assets_exceed_its_cap_never_runs(pct):
    basket = copy.deepcopy(PLANS["basket"])
    basket["risk"]["max_account_pct"] = pct
    with pytest.raises(ValueError):
        check_plan(basket)


def booked_rows(tape, rows):
    """The grid replay test's booked recording, with the given (open, high, low, close) on each bar."""
    for frame, (open_, high, low, close) in zip(tape["frames"], rows):
        frame.update(open=open_, high=high, low=low, close=close)
    return tape


@proves("account.closes")
def test_near_its_bar_limit_a_candle_grid_buys_nothing_and_sells_everything_at_the_next_open(home, monkeypatch):
    monkeypatch.setattr(forward, "MAX_BARS", 6)  # Within 1% of it means from 5 bars.
    rows = flat("11", 3) + [("11", "11", "9.5", "11"), ("11", "11", "7.9", "11"), ("10.5", "11", "10.5", "11")]
    s = Session(home, monkeypatch, copy.deepcopy(PLANS["grid"]), grid_tape(rows + flat("11", 1)))
    s.start()
    assert [fill["side"] for fill in s.tick(3)["result"]["fills"]] == ["buy"]
    closing = s.tick(4)  # Its 7.9 low would buy level 8: the fifth bar buys nothing.
    assert closing["status"] == "closing" and [fill["side"] for fill in closing["result"]["fills"]] == ["buy"]
    closed = s.tick(5)
    sold = [(f["bar"], f["side"], Decimal(f["price"]), f["reason"]) for f in closed["result"]["fills"]][1:]
    assert sold == [(5, "sell", Decimal("10.5"), "manual_exit")]
    assert closed["status"] == "closed"


@proves("account.closes")
def test_near_its_bar_limit_a_basket_buys_nothing_and_sells_everything_at_the_next_open(home, monkeypatch):
    monkeypatch.setattr(forward, "MAX_BARS", 6)
    btc = flat("10", 4) + flat("20", 1) + [("21", "21", "21", "21")] + flat("21", 1)
    tape = basket_tape({"BTCUSD": btc, "ETHUSD": flat("5", 7)})
    s = Basket(home, monkeypatch, tape, copy.deepcopy(PLANS["basket"]))
    s.start()
    assert {fill["side"] for fill in s.tick(3)["result"]["fills"]} == {"buy"}
    assert (4, "ETH", "buy", 5, 30, "rebalance") in basket_fills(replay_basket(PLANS["basket"], tape))
    closing = s.tick(4)  # BTC doubled: the rebalance sells BTC, but the fifth bar buys no ETH.
    assert closing["status"] == "closing"
    assert [(f["symbol"], f["side"]) for f in closing["result"]["fills"] if f["bar"] == 4] == [("BTC", "sell")]
    closed = s.tick(5)
    sold = [
        (f["symbol"], f["side"], Decimal(f["price"]), f["reason"]) for f in closed["result"]["fills"] if f["bar"] == 5
    ]
    assert sold == [("BTC", "sell", 21, "manual_exit"), ("ETH", "sell", 5, "manual_exit")]
    assert closed["status"] == "closed"


@proves("account.depth_closes")
def test_near_its_bar_limit_a_depth_grid_sells_only_into_bids_and_keeps_what_they_never_took(home, monkeypatch):
    monkeypatch.setattr(forward, "MAX_BARS", 6)
    tape = booked()
    tape["frames"][3]["book"]["asks"] = [["9", "3"]]
    tape["frames"][5]["book"]["bids"] = [["10", "1"]]  # The only bid after the close: 1 of the 3 units.
    s = Session(home, monkeypatch, depth_pack("depth_constrained"), tape)
    s.start()
    assert s.tick(3)["status"] == "active"
    assert s.tick(4)["status"] == "closing"
    sold = s.tick(5)
    assert [(f["side"], Decimal(f["qty"])) for f in sold["result"]["fills"] if f["bar"] == 5] == [("sell", 1)]
    s.now = 7 * H_MS
    advance = {"action": "advance", "receipt": s.receipt, "observation": s.sample(6)}
    assert s.code(advance, 409) == "forward_history_full"  # Past the limit no bar is taken: 2 units stay.
    assert Decimal(s.pool()["positions"][0]["quantity"]) == 2


H_MS = HOUR
