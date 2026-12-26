"""One isolated short or linear perpetual position replays over recorded trades, marks and carry rates."""

import json
from decimal import ROUND_FLOOR, Decimal, Inexact, localcontext

import pytest

from krellbot.backtest.receipt import pack_sha256
from krellbot.domain.spot_fill_models import MARGIN_MODELS, REGISTRY, declaration
from krellbot.pack.lint import check_document

HOUR = 3600000


def plan(side="short", product="linear_perpetual", leverage=4, stop=50):
    """The entry fires from bar 1's close, so bar 2 opens the position. A volume above 5 signals an exit."""
    return {
        "schema_version": 1.1,
        "id": "isolated-margin",
        "version": "1.0.0",
        "label": "Isolated margin",
        "author": "krellbot tests",
        "origin": "Test fixture.",
        "timeframe": "1h",
        "indicators": {"sma2": {"fn": "sma", "src": "close", "len": 2}},
        "entry": ["sma2", ">", 1],
        "exit": ["volume", ">", 5],
        "markets": [{"venue": "binance", "pair": "BTCUSDT"}],
        "risk": {"max_account_pct": 50, "stop": {"type": "pct", "pct": stop}},
        "execution": {
            "entries": [{"order_type": "market", "time_in_force": "ioc", "weight_bps": 10000}],
            "margin": {
                "product": product,
                "side": side,
                "leverage": leverage,
                "collateral": "isolated",
                "model": "isolated_mark",
            },
        },
    }


def candles(count=5):
    return [
        {"ts_ms": i * HOUR, "open": "100", "high": "100", "low": "100", "close": "100", "volume": "1"}
        for i in range(count)
    ]


def recording(product="linear_perpetual", rate="0.001"):
    """Trades and marks never move. Every bar is a funding time."""
    return {
        "venue": "binance",
        "pair": "BTCUSDT",
        "timeframe": "1h",
        "cash": "1000",
        "fee_bps": 0,
        "frames": candles(),
        "marks": candles(),
        "instrument": {
            "venue": "binance",
            "pair": "BTCUSDT",
            "product": product,
            "quote": "USDT",
            "lot": "0.001",
            "max_leverage": 10,
            "maintenance_bps": 500,
            "liquidation_fee_bps": 25,
            "rate_period_bars": 1,
            "first_rate_ms": 0,
            "source": "public_recording",
        },
        "rates": [{"ts_ms": i * HOUR, "rate": rate} for i in range(5)],
    }


def run(document, tape):
    from krellbot.application.margin_replay import replay_margin

    return replay_margin(document, tape)


def trades(result):
    return [(f["bar"], f["side"], f["reason"], Decimal(f["price"])) for f in result["fills"]]


def carried(result):
    return [(row["bar"], Decimal(row["mark"]), Decimal(row["collateral_change"])) for row in result["carry"]]


def reasons(result):
    return [row["reason"] for row in result["decisions"]]


def set_bar(series, bar, **prices):
    series[bar].update({key: str(value) for key, value in prices.items()})


def texts(value):
    """Every string in a result, however deeply it sits."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for child in value.values():
            yield from texts(child)
    elif isinstance(value, list):
        for child in value:
            yield from texts(child)


def check_cash(result):
    """Free cash rebuilds exactly from the fills. A close pays fees only from what its collateral still holds."""
    with localcontext() as context:
        context.prec = 200  # Far beyond any amount a replay can record, so nothing here rounds.
        cash = Decimal(result["starting_cash"])
        for fill in result["fills"]:
            collateral, fee, change = (Decimal(fill[key]) for key in ("collateral", "fee", "cash_change"))
            if fill["reason"] == "entry":
                assert change == -(collateral + fee) and Decimal(fill["uncovered"]) == 0
            else:
                held = max(collateral, Decimal(0))
                assert 0 <= fee <= held and change == held - fee
                # Only a loss beyond the collateral is uncovered, never a fee.
                assert Decimal(fill["uncovered"]) == max(-collateral, Decimal(0))
            cash += change
            assert cash == Decimal(fill["cash"]) and cash >= 0
        assert cash == Decimal(result["cash"])


@pytest.mark.parametrize(
    ("side", "rate", "change"),
    [("short", "0.001", 2), ("long", "0.001", -2), ("short", "-0.001", -2), ("long", "-0.001", 2)],
)
def test_positive_funding_moves_from_long_to_short_on_the_mark_at_each_funding_time(side, rate, change):
    assert check_document(plan(side)) == []
    result = run(plan(side), recording(rate=rate))
    assert result["mode"] == "paper_replay"
    assert result["model"] == declaration("isolated_mark", "1h", MARGIN_MODELS)
    assert result["model"]["size"] == "unknown" and "isolated_mark" not in REGISTRY
    assert trades(result) == [(2, "sell" if side == "short" else "buy", "entry", 100)]
    entry = result["fills"][0]
    assert (Decimal(entry["qty"]), Decimal(entry["collateral"]), Decimal(entry["fee"])) == (20, 500, 0)
    # A position opened at bar 2's funding time takes no part in it.
    assert carried(result) == [(3, 100, change), (4, 100, change)]
    assert [Decimal(row["rate"]) for row in result["carry"]] == [Decimal(rate)] * 2
    assert Decimal(result["net_carry"]) == 2 * change
    assert Decimal(result["cash"]) == 500 and Decimal(result["collateral"]) == 500 + 2 * change
    assert Decimal(result["equity"]) == 1000 + 2 * change
    assert Decimal(result["signed_quantity"]) == (-20 if side == "short" else 20)
    assert result["liquidations"] == 0 and Decimal(result["uncovered"]) == 0
    assert reasons(result) == ["warmup", "entry", "hold", "hold"]
    last = result["decisions"][-1]
    assert last["liquidation_price"] == result["liquidation_price"] and last["stop"] == result["stop"]
    # Maintenance at the closing mark: 20 x 100 x 5%.
    assert Decimal(last["maintenance"]) == 100 and Decimal(last["collateral"]) == 500 + 2 * change
    check_cash(result)
    assert json.loads(json.dumps(result)) == result


@pytest.mark.parametrize(
    ("side", "rate", "price"),
    [
        ("short", "0.001", "119.238095238096"),  # (2000 + 504) / (20 * 1.05), rounded up
        ("long", "0.001", "79.157894736842"),  # (2000 - 496) / (20 * 0.95), rounded down
        ("short", "-0.001", "118.857142857143"),
        ("long", "-0.001", "78.736842105263"),
    ],
)
def test_the_liquidation_price_follows_the_collateral_and_rounds_against_the_position(side, rate, price):
    assert run(plan(side), recording(rate=rate))["liquidation_price"] == price


def test_a_position_opened_at_a_funding_time_skips_it_and_one_closed_at_a_funding_time_settles_it_first():
    tape = recording()
    tape["instrument"]["rate_period_bars"] = 2
    tape["rates"] = [{"ts_ms": bar * HOUR, "rate": "0.001"} for bar in (0, 2, 4)]
    tape["frames"][3]["volume"] = "10"  # Bar 3 closes on an exit signal, so bar 4's open closes the short.
    result = run(plan(), tape)
    assert carried(result) == [(4, 100, 2)]
    assert trades(result) == [(2, "sell", "entry", 100), (4, "buy", "signal_exit", 100)]
    closing = result["fills"][1]
    assert Decimal(closing["collateral"]) == 502 == Decimal(closing["cash_change"])
    assert Decimal(result["cash"]) == 1002 == Decimal(result["equity"])
    assert result["signed_quantity"] == "0" and result["collateral"] == "0"
    assert result["liquidation_price"] is None and result["stop"] is None and result["entry_price"] is None
    assert reasons(result) == ["warmup", "entry", "hold", "signal_exit"]
    check_cash(result)


def test_a_borrowed_short_pays_interest_on_the_mark_and_covers_at_its_stop():
    tape = recording("spot_margin_short")
    tape["frames"][4]["high"] = "106"
    result = run(plan(product="spot_margin_short", stop=5), tape)
    assert carried(result) == [(3, 100, -2), (4, 100, -2)]
    assert trades(result) == [(2, "sell", "entry", 100), (4, "buy", "stop", 105)]
    assert Decimal(result["net_carry"]) == -4
    assert Decimal(result["fills"][1]["collateral"]) == 396
    assert Decimal(result["cash"]) == 896 == Decimal(result["equity"])
    assert reasons(result) == ["warmup", "entry", "hold", "stop"]
    check_cash(result)


@pytest.mark.parametrize(
    ("side", "extreme", "price", "cash"),
    [
        ("short", {"high": 130}, "119.238095238096", Decimal("613.2761904761752")),
        ("long", {"low": 70}, "79.157894736842", Decimal("575.1999999999979")),
    ],
)
def test_a_mark_extreme_liquidates_at_the_liquidation_price_while_the_trade_candle_never_moves(
    side, extreme, price, cash
):
    tape = recording()
    set_bar(tape["marks"], 4, **extreme)
    result = run(plan(side), tape)
    assert all(row[key] == "100" for row in tape["frames"] for key in ("open", "high", "low", "close"))
    assert trades(result)[-1] == (4, "buy" if side == "short" else "sell", "liquidation", Decimal(price))
    closing = result["fills"][-1]
    # The liquidation fee is charged on the notional at the liquidation price.
    assert Decimal(closing["fee"]) == 20 * Decimal(price) * Decimal("0.0025")
    assert Decimal(closing["cash_change"]) == Decimal(closing["collateral"]) - Decimal(closing["fee"]) > 0
    assert Decimal(result["cash"]) == cash == Decimal(result["equity"])
    assert result["liquidations"] == 1 and Decimal(result["uncovered"]) == 0
    assert reasons(result)[-1] == "liquidation"
    check_cash(result)


@pytest.mark.parametrize(
    ("side", "mark", "uncovered"), [("short", 130, Decimal("95.4")), ("long", 70, Decimal("103.4"))]
)
def test_a_mark_gap_past_the_collateral_reports_the_uncovered_deficit_apart_from_cash(side, mark, uncovered):
    tape = recording()
    set_bar(tape["marks"], 4, open=mark, high=mark, low=mark, close=mark)
    result = run(plan(side), tape)
    # Funding settles on the opening mark first, then the opening mark liquidates the position there.
    assert carried(result)[-1] == (4, mark, Decimal(20 * mark) / 1000 * (1 if side == "short" else -1))
    assert trades(result)[-1] == (4, "buy" if side == "short" else "sell", "liquidation", mark)
    closing = result["fills"][-1]
    # Short: 502 + 2.6 of collateral less a 600 loss. Long: 498 - 1.4 less a 600 loss. Nothing is left for fees.
    assert Decimal(closing["collateral"]) == -uncovered and Decimal(closing["fee"]) == 0
    assert Decimal(closing["cash_change"]) == 0
    assert Decimal(closing["uncovered"]) == uncovered == Decimal(result["uncovered"])
    # Isolated collateral never draws on the cash held apart from it.
    assert Decimal(result["cash"]) == 500 == Decimal(result["equity"])
    check_cash(result)


def test_carry_that_exhausts_the_collateral_liquidates_at_the_same_open():
    result = run(plan("long"), recording(rate="0.3"))
    assert carried(result) == [(3, 100, -600)]
    assert trades(result)[:2] == [(2, "buy", "entry", 100), (3, "sell", "liquidation", 100)]
    # 500 of collateral less 600 of funding is -100: no fee can be paid, and only the 100 is uncovered.
    closing = result["fills"][1]
    assert (Decimal(closing["collateral"]), Decimal(closing["fee"])) == (-100, 0)
    assert Decimal(closing["uncovered"]) == 100 == Decimal(result["uncovered"])
    assert Decimal(closing["cash"]) == 500


def test_a_bar_that_reaches_both_the_liquidation_price_and_the_stop_liquidates():
    tape = recording()
    tape["frames"][4]["high"] = "115"
    tape["marks"][4]["high"] = "130"
    assert trades(run(plan(stop=10), tape))[-1] == (4, "buy", "liquidation", Decimal("119.238095238096"))
    tape["marks"][4]["high"] = "118"  # Below the liquidation price: the trades reached the stop.
    result = run(plan(stop=10), tape)
    assert trades(result)[-1] == (4, "buy", "stop", 110)
    assert Decimal(result["cash"]) == 804
    check_cash(result)


def test_at_the_open_a_mark_past_the_liquidation_price_wins_over_a_trade_gap_through_the_stop():
    tape = recording()
    set_bar(tape["frames"], 4, open=112, high=112, low=112, close=112)
    set_bar(tape["marks"], 4, open=125, high=125, low=125, close=125)
    result = run(plan(stop=10), tape)
    assert trades(result)[-1] == (4, "buy", "liquidation", 125)
    # 504.5 of collateral less a 500 loss leaves 4.5, less than the 6.25 fee due: the fee takes all of it.
    closing = result["fills"][-1]
    assert (Decimal(closing["collateral"]), Decimal(closing["fee"])) == (Decimal("4.5"), Decimal("4.5"))
    assert Decimal(result["uncovered"]) == 0 and Decimal(result["cash"]) == 500
    set_bar(tape["marks"], 4, open=112, high=112, low=112, close=112)
    result = run(plan(stop=10), tape)
    assert trades(result)[-1] == (4, "buy", "stop", 112)  # A trade gap through the stop closes at the open.
    assert Decimal(result["cash"]) == Decimal("764.24")
    check_cash(result)


@pytest.mark.parametrize(
    ("series", "extreme", "reason", "price"),
    [("marks", "130", "liquidation", Decimal("119.047619047620")), ("frames", "106", "stop", 105)],
)
def test_the_entry_bar_itself_can_liquidate_or_stop_the_new_position(series, extreme, reason, price):
    tape = recording()
    tape[series][2]["high"] = extreme
    result = run(plan(stop=5), tape)
    assert trades(result) == [(2, "sell", "entry", 100), (2, "buy", reason, price), (3, "sell", "entry", 100)]
    # Only the position opened again at bar 3 is held at a funding time.
    assert reasons(result) == ["warmup", reason, "entry", "hold"] and [row["bar"] for row in result["carry"]] == [4]
    check_cash(result)


def test_a_frozen_frame_refuses_the_entry_but_carry_and_liquidation_still_run():
    tape = recording()
    tape["frozen_ms"] = [2 * HOUR, 3 * HOUR, 4 * HOUR]
    result = run(plan(), tape)
    assert result["fills"] == [] and result["carry"] == []
    assert reasons(result) == ["warmup", "frozen", "frozen", "frozen"]
    tape["frozen_ms"] = [3 * HOUR, 4 * HOUR]
    tape["marks"][4]["high"] = "130"
    result = run(plan(), tape)
    assert [row["bar"] for row in result["carry"]] == [3, 4]
    assert [(bar, reason) for bar, _side, reason, _price in trades(result)] == [(2, "entry"), (4, "liquidation")]


def test_an_entry_the_opening_mark_puts_at_or_below_maintenance_is_refused():
    tape = recording()
    set_bar(tape["marks"], 2, open=125, high=125)  # 500 of collateral is worth 0 against a mark of 125.
    result = run(plan(), tape)
    assert reasons(result) == ["warmup", "below_maintenance", "entry", "hold"]
    assert trades(result) == [(3, "sell", "entry", 100)] and carried(result) == [(4, 100, 2)]


def test_a_budget_below_one_lot_opens_nothing():
    tape = recording()
    tape["cash"] = "0.01"
    result = run(plan(), tape)
    assert result["fills"] == [] and reasons(result) == ["warmup", "below_lot", "below_lot", "below_lot"]
    assert result["cash"] == "0.01" == result["equity"]


def test_the_cap_holds_margin_and_fee_whole_lots_round_down_and_fees_apply_on_both_sides():
    tape = recording(rate="0")
    tape.update(cash="999.97", fee_bps=10)
    tape["frames"][3]["volume"] = "10"
    result = run(plan(leverage=3), tape)
    entry, closing = result["fills"]
    assert Decimal(entry["qty"]) == Decimal("14.954")  # 14.955 would spend 499.9955 of a 499.985 cap.
    # Initial margin is 1495.4 / 3, rounded up to 12 decimals.
    assert Decimal(entry["collateral"]) == Decimal("498.466666666667")
    assert Decimal(entry["fee"]) == Decimal("1.4954") == Decimal(closing["fee"])
    assert Decimal(entry["cash"]) == Decimal("500.007933333333")
    assert closing["reason"] == "signal_exit" and Decimal(result["cash"]) == Decimal("996.9792")
    check_cash(result)


def test_a_liquidation_pays_the_trading_fee_and_the_liquidation_fee():
    tape = recording()
    tape["fee_bps"] = 10
    tape["marks"][4]["high"] = "130"
    result = run(plan(), tape)
    closing = result["fills"][-1]
    notional = Decimal(closing["qty"]) * Decimal(closing["price"])
    assert closing["reason"] == "liquidation" and Decimal(closing["fee"]) == notional * Decimal("0.0035")
    check_cash(result)


def test_a_liquidation_charges_no_more_fees_than_its_collateral_holds_and_leaves_nothing_uncovered():
    tape = recording(rate="0")
    tape["fee_bps"] = 5
    tape["instrument"].update(maintenance_bps=50, liquidation_fee_bps=125)
    tape["marks"][4]["high"] = "130"
    result = run(plan(), tape)
    entry, closing = result["fills"]
    # 19,960 lots of 0.001: 499 of margin and 0.998 of fee fit the 500 cap, and 19,961 would not.
    assert (Decimal(entry["qty"]), Decimal(entry["collateral"])) == (Decimal("19.96"), 499)
    assert Decimal(entry["fee"]) == Decimal("0.998") and Decimal(entry["cash"]) == Decimal("500.002")
    # (1996 + 499) / (19.96 x 1.005), rounded up.
    assert trades(result)[-1] == (4, "buy", "liquidation", Decimal("124.378109452737"))
    # 499 - 19.96 x 24.378109452737 is left. The fees due, 1.3% of 2482.58706467663052, are 32.27.
    assert Decimal(closing["collateral"]) == Decimal("12.41293532336948") == Decimal(closing["fee"])
    assert Decimal(closing["cash_change"]) == 0 == Decimal(closing["uncovered"]) == Decimal(result["uncovered"])
    assert Decimal(result["cash"]) == Decimal("500.002") and result["liquidations"] == 1
    check_cash(result)


@pytest.mark.parametrize(
    ("marks", "price", "left"),
    [
        ({"high": 130}, Decimal("119.238095238096"), Decimal("119.23809523808")),  # During the bar.
        ({"open": 125, "high": 125, "low": 125, "close": 125}, 125, Decimal("4.5")),  # At the open.
    ],
)
def test_a_liquidation_fee_at_the_maintenance_rate_leaves_the_venue_all_that_is_left(marks, price, left):
    tape = recording()
    tape["instrument"]["liquidation_fee_bps"] = 500  # The same as maintenance_bps.
    set_bar(tape["marks"], 4, **marks)
    result = run(plan(), tape)
    closing = result["fills"][-1]
    assert (closing["reason"], Decimal(closing["price"])) == ("liquidation", price)
    # 504 + 20 x (100 - price) is left, or 504.5 - 500 at the open. 5% of the notional is at least that.
    assert Decimal(closing["collateral"]) == left == Decimal(closing["fee"])
    assert Decimal(closing["cash_change"]) == 0 == Decimal(result["uncovered"]) and Decimal(result["cash"]) == 500
    check_cash(result)


@pytest.mark.parametrize(
    ("reason", "price", "left", "fee", "uncovered"),
    [
        ("stop", Decimal("125.1"), Decimal("1.992"), Decimal("1.992"), 0),  # The 2.491992 due takes what is left.
        ("stop", 200, Decimal("-1490.016"), 0, Decimal("1490.016")),  # Nothing is left: no fee, the loss is uncovered.
        ("signal_exit", Decimal("125.1"), Decimal("1.992"), Decimal("1.992"), 0),
        ("signal_exit", 140, Decimal("-294.816"), 0, Decimal("294.816")),
    ],
)
def test_a_stop_or_exit_past_the_collateral_follows_the_fee_rule_of_a_liquidation(reason, price, left, fee, uncovered):
    tape = recording()
    tape["fee_bps"] = 10  # A 19.92 short posts 498 and a 1.992 fee, then receives 1.992 of funding at bars 3 and 4.
    set_bar(tape["frames"], 4, open=price, high=price, low=price, close=price)  # The marks stay at 100.
    if reason == "signal_exit":
        tape["frames"][3]["volume"] = "10"  # Bar 3 closes on an exit signal, and the stop at 150 is never reached.
    result = run(plan(stop=10 if reason == "stop" else 50), tape)
    closing = result["fills"][-1]
    assert (closing["reason"], Decimal(closing["price"])) == (reason, price)
    # 501.984 of collateral less 19.92 x (price - 100).
    assert Decimal(closing["collateral"]) == left and Decimal(closing["fee"]) == fee
    assert Decimal(closing["cash_change"]) == 0 and Decimal(closing["uncovered"]) == uncovered
    assert Decimal(result["cash"]) == Decimal("500.008")
    check_cash(result)


def test_an_entry_posts_the_cap_less_the_fee_when_the_rounded_margin_would_exceed_it():
    tape = recording(rate="0")
    tape["cash"] = "100.000000000001"
    tape["instrument"]["lot"] = "1"
    set_bar(tape["frames"], 2, open="100.000000000001", high="100.000000000001")
    result = run(plan(leverage=2), tape)
    entry = result["fills"][0]
    # One lot's exact margin, 100.000000000001 / 2, is the whole 50% cap. Rounded up it would exceed the cap.
    assert Decimal(entry["qty"]) == 1 and Decimal(entry["collateral"]) == Decimal("50.0000000000005")
    assert Decimal(entry["cash"]) == Decimal("50.0000000000005")


def test_an_opening_mark_exactly_at_maintenance_refuses_the_entry_and_one_tick_better_opens_it():
    tape = recording(rate="0")
    tape["instrument"]["maintenance_bps"] = 2500
    # A 2x short of 10 posts 500. At a mark of 120 it holds 500 - 200 = 300, which is 25% of 10 x 120.
    set_bar(tape["marks"], 2, open=120, high=120)
    assert reasons(run(plan(leverage=2), tape)) == ["warmup", "below_maintenance", "entry", "hold"]
    set_bar(tape["marks"], 2, open="119.999999999999", high="119.999999999999")
    result = run(plan(leverage=2), tape)
    assert reasons(result) == ["warmup", "entry", "hold", "hold"] and trades(result) == [(2, "sell", "entry", 100)]
    assert Decimal(result["fills"][0]["qty"]) == 10


def test_a_stop_at_the_open_follows_the_trade_open_and_never_the_mark():
    tape = recording()
    set_bar(tape["frames"], 4, open=112, high=112, low=112, close=112)  # The marks stay at 100.
    assert trades(run(plan(stop=10), tape))[-1] == (4, "buy", "stop", 112)
    tape = recording()
    set_bar(tape["marks"], 4, open=112, high=112, low=112, close=112)  # The trades stay at 100.
    result = run(plan(stop=10), tape)
    assert reasons(result)[-1] == "hold" and len(result["fills"]) == 1


def test_a_trade_open_through_the_stop_on_an_exit_bar_closes_as_a_stop():
    tape = recording()
    tape["frames"][3]["volume"] = "10"  # Bar 3 closes on an exit signal.
    set_bar(tape["frames"], 4, open=112, high=112, low=112, close=112)
    result = run(plan(stop=10), tape)
    assert trades(result)[-1] == (4, "buy", "stop", 112) and reasons(result)[-1] == "stop"


def test_a_decision_values_the_position_and_its_maintenance_at_the_closing_mark():
    tape = recording()
    set_bar(tape["marks"], 3, high=110, close=110)  # The trades close at 100.
    row = run(plan(), tape)["decisions"][2]
    # 502 of collateral less 20 x (110 - 100). Maintenance is 5% of 20 x 110. Cash is 500.
    assert (row["bar"], row["reason"]) == (3, "hold")
    assert (Decimal(row["collateral"]), Decimal(row["maintenance"]), Decimal(row["equity"])) == (302, 110, 802)


def test_marks_without_volume_replay_like_marks_with_it():
    tape = recording()
    tape["marks"][4]["high"] = "130"
    expected = run(plan(), tape)
    for row in tape["marks"]:
        row["volume"] = "0"
    result = run(plan(), tape)
    assert [result[key] for key in ("fills", "carry", "decisions")] == [
        expected[key] for key in ("fills", "carry", "decisions")
    ]


def test_a_ledger_amount_beyond_sixty_significant_digits_is_refused():
    tape = recording(rate="0.999999999999")
    tape["cash"] = "999999999999.999999999999"
    tape["instrument"]["lot"] = "0.000000000007"
    set_bar(tape["frames"], 2, open="0.000000000001", low="0.000000000001")
    set_bar(tape["marks"], 3, open="999999999999.999999999999", high="999999999999.999999999999")
    # The long buys 1999999999999999999999998 at bar 2. Bar 3's funding, that quantity x the 24-digit mark x the
    # 12-digit rate, has 61 significant digits.
    with pytest.raises(ValueError, match="^amounts exceed exact decimal precision$"):
        run(plan("long"), tape)
    tape["rates"] = [{"ts_ms": row["ts_ms"], "rate": "0"} for row in tape["rates"]]
    assert Decimal(run(plan("long"), tape)["fills"][0]["qty"]) == 1999999999999999999999998


@pytest.mark.parametrize(("side", "stop"), [("long", "95"), ("short", "105.000000000002")])
def test_a_stop_rounds_away_from_the_entry_to_twelve_decimals(side, stop):
    tape = recording()
    set_bar(tape["frames"], 2, open="100.000000000001", high="100.000000000001")
    result = run(plan(side, stop=5), tape)
    assert result["entry_price"] == "100.000000000001" and result["stop"] == stop


def test_a_long_at_one_times_leverage_without_funding_cannot_be_liquidated():
    tape = recording(rate="0")
    tape["marks"][4]["low"] = "0.000000000001"
    result = run(plan("long", leverage=1), tape)
    assert trades(result) == [(2, "buy", "entry", 100)] and result["liquidations"] == 0
    assert [row["liquidation_price"] for row in result["decisions"]] == [None] * 4


def test_a_liquidated_strategy_can_enter_again_on_a_later_signal():
    tape = recording()
    tape["marks"][3]["high"] = "130"
    result = run(plan(), tape)
    assert [(bar, reason) for bar, _side, reason, _price in trades(result)] == [
        (2, "entry"),
        (3, "liquidation"),
        (4, "entry"),
    ]
    assert result["liquidations"] == 1 and reasons(result) == ["warmup", "entry", "liquidation", "entry"]
    check_cash(result)


def test_the_callers_decimal_context_never_changes_a_replay():
    tape = recording()
    tape.update(fee_bps=7)
    for row in tape["frames"] + tape["marks"]:
        row.update(open="100.123456789", high="100.123456789", low="100.123456789", close="100.123456789")
    tape["marks"][4]["high"] = "130"
    expected = run(plan(leverage=3, stop=3.3), tape)
    # The entry signal's stop, 100.123456789 x 0.967, needs more than five digits.
    with localcontext() as context:
        context.rounding = ROUND_FLOOR
        context.prec = 5
        context.traps[Inexact] = True
        assert run(plan(leverage=3, stop=3.3), tape) == expected
    assert [fill["reason"] for fill in expected["fills"]] == ["entry", "liquidation"]


@pytest.mark.parametrize("rate", ["0", "-0", "-0.000"])
def test_no_result_text_is_a_negative_zero(rate):
    tape = recording(rate=rate)
    tape["frames"][3]["volume"] = "10"
    for side in ("long", "short"):
        result = run(plan(side), tape)
        assert result["signed_quantity"] == "0" and Decimal(result["net_carry"]) == 0
        numbers = []
        for text in texts(result):
            try:
                numbers.append(Decimal(text))
            except ArithmeticError:
                continue
        assert numbers and not [number for number in numbers if not number and number.is_signed()]


def test_digests_bind_the_plan_the_recording_and_the_ledger():
    result = run(plan(), recording())
    assert run(plan(), recording()) == result
    assert result["sha256"]["pack"] == pack_sha256(plan())
    assert result["sha256"]["recording"] == pack_sha256(recording())
    tape = recording()
    tape["rates"][4]["rate"] = "0.002"
    changed = run(plan(), tape)["sha256"]
    assert changed["cash"] != result["sha256"]["cash"] and changed["decisions"] != result["sha256"]["decisions"]


def _plan_with(change):
    document = plan()
    change(document)
    return document


@pytest.mark.parametrize(
    ("change", "field", "message"),
    [
        (
            lambda doc: doc["risk"].update(stop={"type": "atr", "len": 14, "mult": 2}),
            "execution.margin",
            "margin replay requires the account cap and a percentage stop without additional protection rules",
        ),
        (
            lambda doc: doc["risk"].update(protections={"cooldown_bars": 2}),
            "execution.margin",
            "margin replay requires the account cap and a percentage stop without additional protection rules",
        ),
        (
            lambda doc: doc.update(mode={"kind": "grid", "levels": 2}),
            "mode",
            "margin replay trades one market without a mode",
        ),
        (
            lambda doc: doc["markets"].append({"venue": "binance", "pair": "ETHUSDT"}),
            "markets",
            "margin replay trades exactly one market",
        ),
        (
            lambda doc: doc["execution"].update(take_profits=[{"gain_bps": 500, "weight_bps": 10000}]),
            "execution.margin",
            "use one immediate-or-cancel market entry without other order rules",
        ),
        (
            lambda doc: doc["execution"].update(trailing_stop_bps=100),
            "execution.margin",
            "use one immediate-or-cancel market entry without other order rules",
        ),
        (
            lambda doc: doc["execution"]["entries"][0].update(time_in_force="fok"),
            "execution.margin",
            "use one immediate-or-cancel market entry without other order rules",
        ),
        (
            lambda doc: doc["execution"].update(time_exit_bars=4),
            "execution.time_exit_bars",
            "margin replay has its own fill model: remove limit_model and time_exit_bars",
        ),
        (
            lambda doc: doc["execution"]["margin"].update(product="spot_margin_short", side="long"),
            "execution.margin.side",
            "a spot margin position can only be short",
        ),
    ],
)
def test_validate_refuses_a_margin_plan_its_replay_cannot_model(change, field, message):
    assert {"field": field, "message": message} in check_document(_plan_with(change))


@pytest.mark.parametrize(
    "change",
    [
        lambda margin: margin.update(leverage=0),
        lambda margin: margin.update(leverage=101),
        lambda margin: margin.update(leverage=4.0),
        lambda margin: margin.update(leverage=True),
        lambda margin: margin.update(collateral="cross"),
        lambda margin: margin.update(model="next_open"),
        lambda margin: margin.pop("model"),
        lambda margin: margin.update(product="inverse_perpetual"),
        lambda margin: margin.update(side="both"),
        lambda margin: margin.update(stop="5"),
    ],
)
def test_validate_refuses_margin_fields_outside_the_schema(change):
    document = plan()
    change(document["execution"]["margin"])
    errors = check_document(document)
    assert errors and all(error["field"].startswith("execution.margin") for error in errors)


def _recording_with(change):
    tape = recording()
    change(tape)
    return tape


def _terms(**changes):
    return lambda tape: tape["instrument"].update(changes)


RATES = "expected one carry rate for each scheduled time"
TERMS = "contract terms do not match the plan and recording"
MALFORMED = [
    (lambda tape: tape.update(note="x"), "invalid margin recording"),
    (lambda tape: tape.pop("marks"), "invalid margin recording"),
    (lambda tape: tape.update(venue="bybit"), "recording market or timeframe mismatch"),
    (lambda tape: tape.update(fee_bps=10000), "invalid fee"),
    (lambda tape: tape.update(cash="0"), "expected a positive amount"),
    (lambda tape: tape["marks"].pop(), "marks must match the trade frames"),
    (
        lambda tape: [row.update(ts_ms=row["ts_ms"] + HOUR) for row in tape["marks"]],
        "marks must match the trade frames",
    ),
    (lambda tape: tape["marks"][2].update(high="99"), "invalid candle range"),
    (lambda tape: tape["marks"][2].update(open=100), "expected a fixed-point string"),
    (lambda tape: tape["instrument"].pop("maintenance_bps"), "expected the instrument's public contract terms"),
    (lambda tape: tape["instrument"].update(tick="0.1"), "expected the instrument's public contract terms"),
    (_terms(source="exchange_api"), "expected the instrument's public contract terms"),
    (lambda tape: tape.update(instrument=[]), "expected the instrument's public contract terms"),
    (_terms(pair="ETHUSDT"), TERMS),
    (_terms(venue="bybit"), TERMS),
    (_terms(product="spot_margin_short"), TERMS),
    (_terms(quote="USD"), TERMS),
    (_terms(lot="0"), "expected a positive amount"),
    (_terms(lot=0.001), "expected a fixed-point string"),
    (_terms(max_leverage=10.0), "expected integral contract terms"),
    (_terms(maintenance_bps=True), "expected integral contract terms"),
    (_terms(max_leverage=3), "invalid margin terms"),
    (_terms(max_leverage=1001), "invalid margin terms"),
    (_terms(maintenance_bps=2500), "invalid margin terms"),
    (_terms(maintenance_bps=0), "invalid margin terms"),
    (_terms(liquidation_fee_bps=10000), "invalid margin terms"),
    (_terms(liquidation_fee_bps=-1), "invalid margin terms"),
    (_terms(first_rate_ms=1), "unaligned carry calendar"),
    (_terms(first_rate_ms=HOUR), "unaligned carry calendar"),
    (_terms(first_rate_ms=-HOUR), "unaligned carry calendar"),
    (_terms(rate_period_bars=0), "unaligned carry calendar"),
    (lambda tape: tape["rates"].pop(), RATES),
    (lambda tape: tape["rates"].pop(2), RATES),
    (lambda tape: tape["rates"].append({"ts_ms": 5 * HOUR, "rate": "0.001"}), RATES),
    (lambda tape: tape["rates"].insert(3, dict(tape["rates"][2])), RATES),
    (lambda tape: tape["rates"].reverse(), RATES),
    (lambda tape: tape["rates"][1].update(ts_ms=HOUR + 1), RATES),
    (lambda tape: tape["rates"][1].update(ts_ms=True), RATES),
    (lambda tape: tape["rates"][1].update(source="x"), RATES),
    (lambda tape: tape.update(rates={}), RATES),
    (lambda tape: tape["rates"][1].update(rate=0.001), "expected a fixed-point string"),
    (lambda tape: tape["rates"][1].update(rate="1e-3"), "expected a fixed-point string"),
    (lambda tape: tape["rates"][1].update(rate="--0.001"), "expected a fixed-point string"),
    (lambda tape: tape["rates"][1].update(rate="1"), "invalid carry rate"),
    (lambda tape: tape["rates"][1].update(rate="-1.5"), "invalid carry rate"),
    (lambda tape: tape.update(frozen_ms=[HOUR + 1]), "invalid frozen timestamps"),
    (lambda tape: tape.update(frozen_ms=[HOUR, HOUR]), "invalid frozen timestamps"),
    (lambda tape: tape.update(frozen_ms=[True]), "invalid frozen timestamps"),
    (lambda tape: tape.update(frozen_ms=HOUR), "invalid frozen timestamps"),
]


@pytest.mark.parametrize(("change", "message"), MALFORMED)
def test_missing_repeated_out_of_order_or_inconsistent_inputs_are_refused_with_one_fixed_message(change, message):
    with pytest.raises(ValueError, match=f"^{message}$"):
        run(plan(), _recording_with(change))


def test_a_borrow_rate_is_never_negative():
    tape = recording("spot_margin_short")
    tape["rates"][3]["rate"] = "-0.001"
    with pytest.raises(ValueError, match="^invalid carry rate$"):
        run(plan(product="spot_margin_short"), tape)


def test_a_recording_with_no_funding_time_inside_it_carries_nothing():
    tape = recording()
    tape["instrument"].update(rate_period_bars=8, first_rate_ms=7 * HOUR)
    tape["rates"] = []
    result = run(plan(), tape)
    assert result["carry"] == [] and trades(result) == [(2, "sell", "entry", 100)]


@pytest.mark.parametrize(
    "document",
    [
        {"id": "old-pack", "public_label": "Old pack", "execution": {"margin": 1}},
        {**plan(), "schema_version": 1},
        None,
        [],
    ],
)
def test_a_document_that_is_not_a_validated_margin_plan_is_refused_as_a_value(document):
    with pytest.raises(ValueError, match="^expected a validated margin plan$"):
        run(document, recording())


def test_a_validated_grid_or_basket_is_not_a_margin_plan():
    from tests.test_basket_replay import basket
    from tests.test_grid_replay import pack as grid

    for document in (grid(), basket()):
        assert check_document(document) == []
        with pytest.raises(ValueError, match="^expected a validated margin plan$"):
            run(document, recording())


@pytest.mark.parametrize("value", [None, [], "text", 5])
def test_a_recording_of_the_wrong_type_is_refused_as_a_value(value):
    with pytest.raises(ValueError, match="^invalid margin recording$"):
        run(plan(), value)


def test_a_deeply_nested_plan_is_refused_as_a_value():
    deep = plan()
    rule = ["close", ">", 1]
    for _ in range(5000):
        rule = {"all": [rule]}
    deep["entry"] = rule
    with pytest.raises(ValueError, match="^plan or recording nests too deeply$"):
        run(deep, recording())


def test_a_replay_over_the_fill_bound_is_refused(monkeypatch):
    from krellbot.application import margin_replay as engine

    tape = recording()
    tape["frames"][3]["volume"] = "10"
    monkeypatch.setattr(engine, "MAX_FILLS", 2)  # One entry and one exit.
    assert len(run(plan(), tape)["fills"]) == 2
    monkeypatch.setattr(engine, "MAX_FILLS", 1)
    with pytest.raises(ValueError, match="^expected at most 1 fills$"):
        run(plan(), tape)
