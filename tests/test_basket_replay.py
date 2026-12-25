"""One shared paper wallet replays a target-weight basket over local recordings."""

import json
from decimal import ROUND_FLOOR, Decimal, Inexact, localcontext

import pytest

from krellbot.backtest.receipt import pack_sha256
from krellbot.domain.spot_fill_models import BASKET_MODELS, REGISTRY, declaration
from krellbot.pack.lint import check_document

HOUR = 3600000
EXACT = "amounts exceed exact decimal precision"


def basket():
    return {
        "schema_version": 1.1,
        "id": "mode-rebalance",
        "version": "1.0.0",
        "label": "Shared basket",
        "author": "krellbot tests",
        "origin": "Test fixture.",
        "timeframe": "1h",
        "indicators": {"sma2": {"fn": "sma", "src": "close", "len": 2}},
        "entry": ["close", ">", 1],
        "exit": ["sma2", "<", 1],
        "markets": [{"venue": "kraken", "pair": "BTCUSD"}, {"venue": "kraken", "pair": "ETHUSD"}],
        "mode": {
            "kind": "rebalance",
            "threshold_pct": 0.05,
            "targets": [
                {"symbol": "BTC", "weight_pct": 50},
                {"symbol": "ETH", "weight_pct": 30},
                {"symbol": "USD", "weight_pct": 20},
            ],
        },
        "risk": {"max_account_pct": 80, "stop": {"type": "pct", "pct": 20}},
        "execution": {
            "entries": [{"order_type": "market", "time_in_force": "ioc", "weight_bps": 10000}],
            "basket": {"signal_pair": "BTCUSD", "model": "basket_next_open"},
        },
    }


def bars(prices):
    return [
        {"ts_ms": i * HOUR, **{field: str(n) for field in ("open", "high", "low", "close")}, "volume": "1000"}
        for i, n in enumerate(prices)
    ]


def recording():
    return {
        "venue": "kraken",
        "timeframe": "1h",
        "cash": "1000",
        "fee_bps": 40,
        "series": {"BTCUSD": bars([10, 10, 10, 10, 20]), "ETHUSD": bars([5] * 5)},
    }


def run(pack, tape):
    from krellbot.application.basket import replay_basket

    return replay_basket(pack, tape)


def rebuilt_cash(result, fee_bps):
    """Cash from the starting balance and the fills alone. Every row must agree with it exactly."""
    with localcontext() as context:
        context.prec = 200  # Far beyond any amount a replay can record, so nothing here rounds.
        cash = Decimal(result["starting_cash"])
        for fill in result["fills"]:
            amount = Decimal(fill["qty"]) * Decimal(fill["price"])
            assert Decimal(fill["fee"]) == amount * fee_bps / 10000
            cash += (amount if fill["side"] == "sell" else -amount) - Decimal(fill["fee"])
            assert cash == Decimal(fill["cash"]) and cash >= 0
    return cash


def trades(result, bar=None):
    return [
        (f["bar"], f["symbol"], f["side"], f["price"], f["reason"])
        for f in result["fills"]
        if bar is None or f["bar"] == bar
    ]


def test_a_doubled_asset_funds_the_shortfall_and_the_basket_lands_within_tolerance():
    assert check_document(basket()) == []
    result = run(basket(), recording())
    assert result["mode"] == "paper_replay"
    assert result["model"] == declaration("basket_next_open", "1h", BASKET_MODELS)
    assert result["model"]["size"] == "unknown" and result["model"]["assumptions"] != REGISTRY["next_open"].assumptions
    assert [(bar, symbol, side, reason) for bar, symbol, side, _price, reason in trades(result)] == [
        (2, "BTC", "buy", "rebalance"),
        (2, "ETH", "buy", "rebalance"),
        (4, "BTC", "sell", "rebalance"),
        (4, "ETH", "buy", "rebalance"),
    ]
    assert [row["reason"] for row in result["decisions"]] == ["warmup", "rebalance", "within_band", "rebalance"]
    assert [row["open_drift_pct"] is None for row in result["decisions"]] == [True, False, False, False]
    sale, purchase = result["fills"][2:]
    proceeds = Decimal(sale["qty"]) * Decimal(sale["price"]) - Decimal(sale["fee"])
    cost = Decimal(purchase["qty"]) * Decimal(purchase["price"]) + Decimal(purchase["fee"])
    assert 0 < cost <= proceeds  # BTC's gain pays for the ETH that restores its 30%.
    assert result["starting_cash"] == "1000" and rebuilt_cash(result, 40) == Decimal(result["cash"])
    weights = {row["symbol"]: row for row in result["weights"]}
    assert [weights[symbol]["target_pct"] for symbol in ("BTC", "ETH", "USD")] == ["50", "30", "20"]
    for row in weights.values():
        assert abs(Decimal(row["weight_pct"]) - Decimal(row["target_pct"])) <= Decimal("0.05")
    assert result["within_tolerance"] is True
    assert json.loads(json.dumps(result)) == result


def test_the_callers_decimal_context_never_changes_a_replay():
    tape = recording()
    tape["fee_bps"] = 7
    expected = run(basket(), tape)
    with localcontext() as context:
        context.rounding = ROUND_FLOOR
        context.traps[Inexact] = True
        assert run(basket(), tape) == expected


def test_the_ledger_keeps_sixty_significant_digits():
    from krellbot.application import basket as engine
    from krellbot.execution.grid import CONTEXT

    # The basket shares the grid's context. Exact amounts and the documented cash rebuild need 60 digits.
    assert min(CONTEXT.prec, engine.EXACT.prec, engine.FLOOR.prec) >= 60


def test_digests_bind_the_plan_the_recording_and_the_ledger():
    result = run(basket(), recording())
    assert run(basket(), recording()) == result
    assert result["sha256"]["pack"] == pack_sha256(basket())
    assert result["sha256"]["recording"] == pack_sha256(recording())
    tape = recording()
    tape["cash"] = "1001"
    assert run(basket(), tape)["sha256"]["cash"] != result["sha256"]["cash"]


def test_a_later_low_in_one_market_never_changes_the_trades_at_the_open():
    def bar_4(eth_low):
        tape = recording()
        tape["series"]["ETHUSD"][4]["low"] = eth_low  # ETH's stop from its purchase at 5 is 4.0.
        result = run(basket(), tape)
        return result, [fill for fill in result["fills"] if fill["bar"] == 4]

    held, opened = bar_4("4.1")
    stopped, fills = bar_4("3.9")
    assert [(f["symbol"], f["side"], f["reason"]) for f in opened] == [
        ("BTC", "sell", "rebalance"),
        ("ETH", "buy", "rebalance"),
    ]
    assert fills[:2] == opened  # Only the open is known at the open, so BTC's sale is the same in both.
    eth = Decimal(held["fills"][1]["qty"]) + Decimal(opened[1]["qty"])  # Bought at bars 2 and 4.
    assert [(f["symbol"], f["side"], Decimal(f["qty"]), f["price"], f["reason"]) for f in fills[2:]] == [
        ("ETH", "sell", eth, "4.0", "stop")
    ]
    at_the_open = ("signal", "reason", "first_fill", "open_drift_pct")
    assert [held["decisions"][-1][key] for key in at_the_open] == [stopped["decisions"][-1][key] for key in at_the_open]
    assert stopped["decisions"][-1]["reason"] == "rebalance" and stopped["within_tolerance"] is False
    assert rebuilt_cash(stopped, 40) == Decimal(stopped["cash"])


@pytest.mark.parametrize("opening", ["3.5", "4.0"])
def test_a_holding_that_opens_at_or_below_its_stop_sells_at_the_open_and_the_bar_buys_nothing(opening):
    tape = recording()
    tape["series"]["ETHUSD"][4].update(open=opening, low=opening)
    result = run(basket(), tape)
    assert trades(result, bar=4) == [(4, "ETH", "sell", opening, "stop")]  # BTC's doubling waits for the next bar.
    last = result["decisions"][-1]
    assert (last["signal"], last["reason"], last["open_drift_pct"]) == ("entry", "stop", None)


def test_a_stop_at_the_open_and_another_markets_stop_during_the_bar_both_sell():
    tape = recording()
    tape["series"]["ETHUSD"][4].update(open="3.5", low="3.5")  # Under ETH's 4.0 stop at the open.
    tape["series"]["BTCUSD"][4].update(open="10", high="10", low="7.9", close="10")  # BTC's 8.0 stop, later.
    result = run(basket(), tape)
    assert trades(result, bar=4) == [(4, "ETH", "sell", "3.5", "stop"), (4, "BTC", "sell", "8.0", "stop")]
    assert result["decisions"][-1]["reason"] == "stop"
    assert [row["quantity"] for row in result["weights"]] == ["0", "0", result["cash"]]


def test_a_low_exactly_at_a_stop_reaches_it_and_a_bar_that_held_reads_stop():
    tape = recording()
    tape["series"]["ETHUSD"][3]["low"] = "4.0"
    result = run(basket(), tape)
    assert trades(result, bar=3) == [(3, "ETH", "sell", "4.0", "stop")]
    row = result["decisions"][2]
    assert row["reason"] == "stop" and row["open_drift_pct"] is not None  # The band was checked at the open.


def test_a_purchase_is_protected_on_its_own_bar_and_a_later_rebalance_buys_again():
    tape = recording()
    tape["series"]["BTCUSD"][2]["low"] = "7.5"  # Bought at the open of 10, stopped at 8 inside the same bar.
    result = run(basket(), tape)
    assert trades(result, bar=2) == [
        (2, "BTC", "buy", "10", "rebalance"),
        (2, "ETH", "buy", "5", "rebalance"),
        (2, "BTC", "sell", "8.0", "stop"),
    ]
    assert ("BTC", "buy") in [trade[1:3] for trade in trades(result, bar=3)]  # The entry signal still holds.
    assert rebuilt_cash(result, 40) == Decimal(result["cash"])


def test_a_later_buy_at_a_lower_price_never_lowers_the_stop():
    tape = recording()
    tape["series"]["BTCUSD"] = bars([10] * 5)
    tape["series"]["ETHUSD"] = bars([5, 5, 5, 5, 4.5])
    result = run(basket(), tape)
    assert trades(result, bar=4)[-1][1:3] == ("ETH", "buy")
    assert {row["symbol"]: row["stop"] for row in result["weights"]} == {"BTC": "8.0", "ETH": "4.0", "USD": None}


@pytest.mark.parametrize(
    ("eth_bar_4", "price"),
    [({"low": "3.9"}, "4.0"), ({"open": "3.5", "low": "3.5"}, "3.5")],
    ids=["during the bar", "at the open"],
)
@pytest.mark.parametrize("hold", ["flat", "warmup"])
def test_a_stop_on_a_bar_whose_signal_holds_reads_stop(hold, eth_bar_4, price):
    plan, tape = basket(), recording()
    if hold == "flat":
        plan["entry"] = ["close", ">", 9]
        tape["series"]["BTCUSD"] = bars([10, 10, 10, 9, 9])  # A close at 9 no longer enters.
    else:
        plan["indicators"] = {"er2": {"fn": "efficiency_ratio", "src": "close", "len": 2}}
        plan["entry"], plan["exit"] = ["er2", ">=", 0], ["er2", "<", 0]
        tape["series"]["BTCUSD"] = bars([10, 11, 11, 11, 11])  # No movement leaves the ratio without a value.
    tape["series"]["ETHUSD"][4].update(eth_bar_4)  # ETH's stop is 4.0.
    result = run(plan, tape)
    last = result["decisions"][-1]
    assert (last["signal"], last["reason"], last["open_drift_pct"]) == (hold, "stop", None)
    assert trades(result, bar=4) == [(4, "ETH", "sell", price, "stop")]


def test_a_holding_its_stop_sold_takes_a_fresh_stop_when_bought_again_lower():
    tape = recording()
    tape["series"]["BTCUSD"] = bars([10, 10, 10, 7, 7])  # Bought at 10 with a stop at 8.0, then opens at 7.
    result = run(basket(), tape)
    assert trades(result, bar=3) == [(3, "BTC", "sell", "7", "stop")]
    assert [trade[1:] for trade in trades(result, bar=4) if trade[1] == "BTC"] == [("BTC", "buy", "7", "rebalance")]
    assert {row["symbol"]: row["stop"] for row in result["weights"]}["BTC"] == "5.6"


def test_a_stop_rounds_down_to_the_recordings_twelve_decimals():
    tape = recording()
    tape["series"]["ETHUSD"] = bars(["0.123456789012"] * 5)  # 80% of the price is 0.0987654312096.
    result = run(basket(), tape)
    assert {row["symbol"]: row["stop"] for row in result["weights"]}["ETH"] == "0.098765431209"


def test_a_frozen_bar_sells_the_excess_and_refuses_the_buys():
    tape = recording()
    tape["frozen_ms"] = [4 * HOUR]
    result = run(basket(), tape)
    assert [(side, symbol) for _bar, symbol, side, _price, _reason in trades(result, bar=4)] == [("sell", "BTC")]
    assert result["decisions"][-1]["reason"] == "frozen" and result["within_tolerance"] is False


def test_a_frozen_bar_still_sells_at_a_stop_its_low_reaches():
    tape = recording()
    tape["frozen_ms"] = [4 * HOUR]
    tape["series"]["ETHUSD"][4]["low"] = "3.9"
    result = run(basket(), tape)
    assert trades(result, bar=4) == [(4, "BTC", "sell", "20", "rebalance"), (4, "ETH", "sell", "4.0", "stop")]
    assert result["decisions"][-1]["reason"] == "frozen"


def test_a_frozen_bar_that_needs_no_buy_rebalances_in_full():
    tape = recording()
    tape["series"]["ETHUSD"] = bars([5, 5, 5, 5, 10])
    tape["frozen_ms"] = [4 * HOUR]
    result = run(basket(), tape)
    assert [(side, symbol) for _bar, symbol, side, _price, _reason in trades(result, bar=4)] == [
        ("sell", "BTC"),
        ("sell", "ETH"),
    ]
    assert result["decisions"][-1]["reason"] == "rebalance" and result["within_tolerance"] is True


def test_a_freeze_applies_to_the_bar_whose_open_it_names():
    tape = recording()
    tape["frozen_ms"] = [2 * HOUR]  # The bar of the first rebalance.
    result = run(basket(), tape)
    assert [row["reason"] for row in result["decisions"]][:3] == ["warmup", "frozen", "rebalance"]
    assert trades(result, bar=2) == [] and {trade[1] for trade in trades(result, bar=3)} == {"BTC", "ETH"}


def test_a_fully_frozen_recording_never_buys():
    tape = recording()
    tape["frozen_ms"] = [index * HOUR for index in range(5)]
    result = run(basket(), tape)
    assert result["fills"] == [] and result["cash"] == "1000" and result["within_tolerance"] is False


def test_an_exit_sells_the_whole_basket_at_the_open_even_while_frozen():
    plan = basket()
    plan["exit"] = {"any": [["sma2", "<", 1], ["close", ">", 15]]}
    tape = recording()
    tape["series"]["BTCUSD"][3].update(high="16", close="16")
    tape["series"]["BTCUSD"][4].update(open="16", high="16", low="16", close="16")
    tape["frozen_ms"] = [4 * HOUR]
    result = run(plan, tape)
    assert trades(result, bar=4) == [(4, "BTC", "sell", "16", "signal_exit"), (4, "ETH", "sell", "5", "signal_exit")]
    assert result["decisions"][-1]["reason"] == "exit"
    assert [row["quantity"] for row in result["weights"]] == ["0", "0", result["cash"]]


@pytest.mark.parametrize(
    ("eth_bar_4", "expected"),
    [
        ({"low": "3"}, [(4, "BTC", "sell", "16", "signal_exit"), (4, "ETH", "sell", "5", "signal_exit")]),
        ({"open": "3.5", "low": "3.5"}, [(4, "ETH", "sell", "3.5", "stop"), (4, "BTC", "sell", "16", "signal_exit")]),
    ],
    ids=["a later low under a stop", "a stop at the open"],
)
def test_an_exit_sells_every_holding_at_the_open_and_reads_exit(eth_bar_4, expected):
    plan = basket()
    plan["exit"] = {"any": [["sma2", "<", 1], ["close", ">", 15]]}
    tape = recording()
    tape["series"]["BTCUSD"][3].update(high="16", close="16")
    tape["series"]["BTCUSD"][4].update(open="16", high="16", low="16", close="16")
    tape["series"]["ETHUSD"][4].update(eth_bar_4)  # ETH's stop is 4.0.
    result = run(plan, tape)
    assert trades(result, bar=4) == expected
    assert result["decisions"][-1]["reason"] == "exit"
    assert [row["quantity"] for row in result["weights"]] == ["0", "0", result["cash"]]


def test_the_weights_are_marked_at_the_last_close():
    tape = recording()
    tape["series"]["BTCUSD"][4].update(high="25", close="25")  # Rebalanced at the open of 20, then BTC rose.
    result = run(basket(), tape)
    weights = {row["symbol"]: row for row in result["weights"]}
    held = Decimal(weights["BTC"]["quantity"]) * 25
    equity = Decimal(result["cash"]) + held + Decimal(weights["ETH"]["quantity"]) * 5
    assert Decimal(result["equity"]) == equity
    assert abs(Decimal(weights["BTC"]["weight_pct"]) - held * 100 / equity) < Decimal("1e-20")
    assert result["decisions"][-1]["reason"] == "rebalance" and result["within_tolerance"] is False


def test_a_recording_that_never_leaves_warmup_buys_nothing():
    plan = basket()
    plan["indicators"]["sma2"]["len"] = 500
    result = run(plan, recording())
    assert result["fills"] == [] and {row["reason"] for row in result["decisions"]} == {"warmup"}
    assert result["within_tolerance"] is False


def test_a_basket_without_a_cash_target_spends_its_wallet_without_going_negative():
    plan = basket()
    plan["risk"]["max_account_pct"] = 100
    plan["mode"]["targets"] = [{"symbol": "BTC", "weight_pct": 70}, {"symbol": "ETH", "weight_pct": 30}]
    result = run(plan, recording())
    assert result["within_tolerance"] is True
    assert Decimal(0) <= rebuilt_cash(result, 40) == Decimal(result["cash"]) < Decimal("0.000001")
    assert {row["symbol"]: row["target_pct"] for row in result["weights"]}["USD"] == "0"


def test_the_band_counts_the_cash_weight():
    tape = recording()
    tape["series"]["BTCUSD"] = bars([10, 10, 10, "10.04", "10.04"])  # Both assets rise 0.4% after the rebalance.
    tape["series"]["ETHUSD"] = bars([5, 5, 5, "5.02", "5.02"])
    result = run(basket(), tape)
    btc, eth = (Decimal(fill["qty"]) for fill in result["fills"][:2])
    with localcontext() as context:
        context.prec = 60
        values = {
            "BTC": btc * Decimal("10.04"),
            "ETH": eth * Decimal("5.02"),
            "USD": Decimal(result["fills"][1]["cash"]),
        }
        equity = sum(values.values())
        gaps = {
            key: abs(values[key] / equity - Decimal(goal)) * 100
            for key, goal in (("BTC", "0.5"), ("ETH", "0.3"), ("USD", "0.2"))
        }
    assert gaps["BTC"] < Decimal("0.05") and gaps["ETH"] < Decimal("0.05") < gaps["USD"]  # Only cash left the band.
    row = result["decisions"][2]
    assert row["reason"] == "rebalance" and abs(Decimal(row["open_drift_pct"]) - gaps["USD"]) < Decimal("1e-50")


def test_drift_exactly_at_the_band_holds():
    plan = basket()
    plan["mode"]["threshold_pct"] = 25
    tape = recording()
    tape["fee_bps"] = 0  # 50 BTC, 60 ETH and 200 cash exactly, so 50 BTC at 30 is exactly 75% of 2000.
    tape["series"]["BTCUSD"] = bars([10, 10, 10, 30, 30])
    result = run(plan, tape)
    assert [(row["reason"], Decimal(row["open_drift_pct"] or 0)) for row in result["decisions"][2:]] == [
        ("within_band", 25),
        ("within_band", 25),
    ]
    assert result["within_tolerance"] is True


def test_a_purchase_rounds_down_to_whole_lots_so_cash_never_goes_negative():
    plan = basket()
    plan["markets"] = [{"venue": "kraken", "pair": "BTCUSD"}]
    plan["mode"]["targets"] = [{"symbol": "BTC", "weight_pct": 100}]
    plan["risk"]["max_account_pct"] = 100
    tape = recording()
    tape["series"] = {"BTCUSD": bars([11] * 3)}
    result = run(plan, tape)
    # 1000 / 1.004 / 11 is 90.546903295...: one more lot would spend more than the cash.
    assert [fill["qty"] for fill in result["fills"]] == ["90.54690329"]
    assert Decimal(0) <= rebuilt_cash(result, 40) == Decimal(result["cash"])


def test_a_whole_cap_written_as_a_float_and_fractional_weights_replay_exactly():
    plan = basket()
    plan["risk"]["max_account_pct"] = 80.0
    assert run(plan, recording()) | {"sha256": None} == run(basket(), recording()) | {"sha256": None}
    plan["mode"]["targets"] = [
        {"symbol": "BTC", "weight_pct": 33.4},
        {"symbol": "ETH", "weight_pct": 33.3},
        {"symbol": "USD", "weight_pct": 33.3},
    ]
    assert check_document(plan) == []
    result = run(plan, recording())
    assert [row["target_pct"] for row in result["weights"]] == ["33.4", "33.3", "33.3"]
    assert result["within_tolerance"] is True


@pytest.mark.parametrize("fee_bps", [0, 1, 9999])
def test_any_fee_below_the_whole_amount_keeps_cash_whole(fee_bps):
    tape = recording()
    tape["fee_bps"] = fee_bps
    result = run(basket(), tape)
    assert rebuilt_cash(result, fee_bps) == Decimal(result["cash"])
    assert result["within_tolerance"] is True


def test_targets_that_land_on_whole_lots_buy_them_exactly():
    tape = recording()
    tape["cash"], tape["fee_bps"] = "501", 25  # 501 / 1.002 leaves exactly 500 to invest after fees.
    tape["series"]["BTCUSD"] = bars([10] * 5)
    result = run(basket(), tape)
    assert [(f["symbol"], Decimal(f["qty"]), Decimal(f["fee"])) for f in result["fills"]] == [
        ("BTC", 25, Decimal("0.625")),
        ("ETH", 30, Decimal("0.375")),
    ]
    assert Decimal(result["cash"]) == 100 and result["within_tolerance"] is True


def test_a_target_worth_less_than_one_lot_buys_nothing():
    tape = recording()
    tape["series"]["BTCUSD"] = bars(["999999999999"] * 5)  # 500 buys about 0.0000000005 BTC, below one lot.
    result = run(basket(), tape)
    assert {fill["symbol"] for fill in result["fills"]} == {"ETH"}
    assert (result["weights"][0]["symbol"], result["weights"][0]["quantity"], result["weights"][0]["stop"]) == (
        "BTC",
        "0",
        None,
    )
    assert rebuilt_cash(result, 40) == Decimal(result["cash"]) and result["within_tolerance"] is False


def test_extreme_prices_stay_exact_and_a_swing_beyond_exact_precision_is_refused():
    tiny, huge = "0.000000000001", "999999999999.999999999999"
    plan = basket()
    plan["entry"], plan["exit"] = ["close", ">", 0], ["sma2", "<", 0]
    tape = recording()
    tape["cash"] = huge
    # Two swings across the whole price range: the second sale needs more digits than an exact ledger holds.
    tape["series"] = {"BTCUSD": bars([tiny] * 3 + [huge] * 3), "ETHUSD": bars([tiny] * 4 + [huge] * 2)}
    with pytest.raises(ValueError, match=f"^{EXACT}$"):
        run(plan, tape)
    tape["series"] = {"BTCUSD": bars([tiny] * 3 + [huge] * 2), "ETHUSD": bars(["0.000000000003"] * 5)}
    result = run(plan, tape)
    assert len(result["fills"]) == 4 and rebuilt_cash(result, 40) == Decimal(result["cash"])


@pytest.mark.parametrize("weights", [[33.333, 33.333, 33.333], [50, 30, 19.995]])
def test_validate_refuses_basket_weights_that_do_not_total_exactly_100(weights):
    plan = basket()
    for row, weight in zip(plan["mode"]["targets"], weights, strict=True):
        row["weight_pct"] = weight
    assert {"field": "mode.targets", "message": "basket weights must total exactly 100"} in check_document(plan)
    with pytest.raises(ValueError, match="^expected a validated basket$"):
        run(plan, recording())


def _changed(path, value):
    plan = basket()
    *keys, leaf = path
    node = plan
    for key in keys:
        node = node[key]
    if value is None:
        del node[leaf]
    else:
        node[leaf] = value
    return plan


ONE_ENTRY = "use one immediate-or-cancel market entry without other order rules"
RISK = "basket replay requires the account cap and a percentage stop without additional protection rules"


@pytest.mark.parametrize(
    ("path", "value", "expected"),
    [
        (
            ("execution", "budget_schedule"),
            {"every_bars": 1, "installment_quote": "10", "cap_quote": "10"},
            [("execution.basket", ONE_ENTRY)],
        ),
        (("execution", "take_profits"), [{"gain_bps": 500, "weight_bps": 10000}], [("execution.basket", ONE_ENTRY)]),
        (("execution", "trailing_stop_bps"), 120, [("execution.basket", ONE_ENTRY)]),
        (
            ("execution", "entries"),
            [{"order_type": "market", "time_in_force": "fok", "weight_bps": 10000}],
            [("execution.basket", ONE_ENTRY)],
        ),
        (
            ("execution", "time_exit_bars"),
            3,
            [
                (
                    "execution.time_exit_bars",
                    "basket replay has its own fill model: remove limit_model and time_exit_bars",
                )
            ],
        ),
        (
            ("execution", "limit_model"),
            "close_confirmed_v1",
            [
                ("execution.limit_model", "limit_model needs at least one limit entry"),
                (
                    "execution.limit_model",
                    "basket replay has its own fill model: remove limit_model and time_exit_bars",
                ),
            ],
        ),
        (("risk", "stop"), {"type": "atr", "len": 14, "mult": 2}, [("execution.basket", RISK)]),
        (("risk", "stop", "pct"), float("nan"), [("execution.basket", RISK)]),
        (("risk", "protections"), {"version": 1, "cooldown": {"lock_bars": 3}}, [("execution.basket", RISK)]),
        (
            ("execution", "basket", "signal_pair"),
            "SOLUSD",
            [("execution.basket.signal_pair", "the signal pair must be one of the markets")],
        ),
        (("markets", 1, "venue"), "coinbase", [("markets", "basket assets must share one venue")]),
        (("mode", "targets", 1, "symbol"), "BTC", [("mode.targets", "use each basket symbol once")]),
    ],
)
def test_validate_refuses_a_basket_that_combines_with_rules_its_replay_cannot_model(path, value, expected):
    plan = _changed(path, value)
    assert [(row["field"], row["message"]) for row in check_document(plan)] == expected
    with pytest.raises(ValueError, match="^expected a validated basket$"):
        run(plan, recording())


def test_validate_refuses_a_basket_outside_a_rebalance_mode_and_on_registry_v2():
    plan = basket()
    plan["id"] = "basket"
    del plan["mode"]
    assert ("mode", "basket replay requires rebalance targets") in [
        (row["field"], row["message"]) for row in check_document(plan)
    ]
    plan = basket()
    plan["venue_registry_version"] = 2
    assert check_document(plan)[0] == {
        "field": "venue_registry_version",
        "message": "Registry v2 requires a single-order v1 strategy.",
    }
    with pytest.raises(ValueError, match="^expected a validated basket$"):
        run(plan, recording())


def _with_markets(pairs, targets):
    plan, tape = basket(), recording()
    plan["markets"] = [{"venue": "kraken", "pair": pair} for pair in pairs]
    plan["execution"]["basket"]["signal_pair"] = pairs[0]
    plan["mode"]["targets"] = [{"symbol": symbol, "weight_pct": weight} for symbol, weight in targets]
    tape["series"] = {pair: bars([10, 10, 10, 10, 20]) for pair in pairs}
    return plan, tape


def test_a_target_names_the_asset_that_a_legacy_kraken_pair_reads_as():
    plan, tape = _with_markets(["XBTUSD", "ETHUSD"], [("BTC", 50), ("ETH", 30), ("USD", 20)])
    assert run(plan, tape)["within_tolerance"] is True
    plan, tape = _with_markets(["XBTUSD", "ETHUSD"], [("XBT", 50), ("ETH", 30), ("USD", 20)])
    with pytest.raises(ValueError, match="^targets must name every market asset and nothing but the quote$"):
        run(plan, tape)


TARGETS = "targets must name every market asset and nothing but the quote"


@pytest.mark.parametrize(
    ("pairs", "targets", "message"),
    [
        (["XBTUSD", "BTCUSD"], [("BTC", 50), ("USD", 50)], "use distinct assets from one quote pool"),
        (["BTCUSD", "ETHUSDT"], [("BTC", 50), ("ETH", 30), ("USD", 20)], "use distinct assets from one quote pool"),
        (["USDUSD", "ETHUSD"], [("USD", 50), ("ETH", 50)], "use distinct assets from one quote pool"),
        (["XRPRLUSD", "ETHUSD"], [("XRPRL", 50), ("ETH", 30), ("USD", 20)], "unreadable market pair"),
        (["BTCUSD", "ETHUSD"], [("BTC", 50), ("ETH", 20), ("SOL", 10), ("USD", 20)], TARGETS),
        (["BTCUSD", "ETHUSD"], [("BTC", 80), ("USD", 20)], TARGETS),
        (["BTCUSD", "WBTCUSD"], [("BTC", 50), ("WBTC", 31), ("USD", 19)], "asset weights exceed the account cap"),
    ],
)
def test_a_basket_that_names_one_asset_twice_mixes_quotes_or_mistargets_is_refused(pairs, targets, message):
    plan, tape = _with_markets(pairs, targets)
    assert check_document(plan) == []
    with pytest.raises(ValueError, match=f"^{message}$"):
        run(plan, tape)


def _recording_with(change):
    tape = recording()
    change(tape)
    return tape


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda tape: tape.update(note="x"), "invalid basket recording"),
        (lambda tape: tape.pop("venue"), "invalid basket recording"),
        (lambda tape: tape["series"].pop("ETHUSD"), "expected one series per market"),
        (lambda tape: tape["series"].update(SOLUSD=bars([1] * 5)), "expected one series per market"),
        (lambda tape: tape.update(series=[]), "expected one series per market"),
        (lambda tape: tape["series"]["BTCUSD"].pop(), "unaligned timestamps"),
        (lambda tape: [row.update(ts_ms=row["ts_ms"] + 1) for row in tape["series"]["ETHUSD"]], "unaligned timestamps"),
        (lambda tape: tape.update(venue="coinbase"), "recording market or timeframe mismatch"),
        (lambda tape: tape["series"].update(BTCUSD=bars([10])), "expected 2–100000 frames"),
        (lambda tape: tape["series"]["BTCUSD"][1].update(open=10), "expected a fixed-point string"),
        (lambda tape: tape.update(cash="0"), "expected a positive amount"),
        (lambda tape: tape.update(fee_bps=10000), "invalid fee"),
        (lambda tape: tape.update(fee_bps=4.0), "invalid fee"),
        (lambda tape: tape.update(frozen_ms=[HOUR + 1]), "invalid frozen timestamps"),
        (lambda tape: tape.update(frozen_ms=[HOUR, HOUR]), "invalid frozen timestamps"),
        (lambda tape: tape.update(frozen_ms=[True]), "invalid frozen timestamps"),
        (lambda tape: tape.update(frozen_ms=[[HOUR]]), "invalid frozen timestamps"),
        (lambda tape: tape.update(frozen_ms=HOUR), "invalid frozen timestamps"),
    ],
)
def test_a_malformed_recording_is_refused_with_one_fixed_message(change, message):
    with pytest.raises(ValueError, match=f"^{message}$"):
        run(basket(), _recording_with(change))


@pytest.mark.parametrize("execution", ["basket", ["basket"], {"basket": 1}])
def test_a_document_that_is_not_a_basket_is_refused_as_a_value(execution):
    legacy = {"id": "old-pack", "public_label": "Old pack", "execution": execution}
    with pytest.raises(ValueError, match="^expected a validated basket$"):
        run(legacy, recording())


@pytest.mark.parametrize("path", [("mode", "targets", 0, "weight_pct"), ("mode", "threshold_pct")])
def test_a_number_too_large_for_a_float_is_refused_as_a_value(path):
    with pytest.raises(ValueError, match="^expected a validated basket$"):
        run(_changed(path, 10**400), recording())


@pytest.mark.parametrize("value", [None, [], "text", 5])
def test_values_of_the_wrong_type_are_refused_as_values(value):
    with pytest.raises(ValueError, match="^expected a validated basket$"):
        run(value, recording())
    with pytest.raises(ValueError, match="^invalid basket recording$"):
        run(basket(), value)


def test_a_deeply_nested_plan_is_refused_as_a_value():
    deep = basket()
    rule = ["close", ">", 1]
    for _ in range(5000):
        rule = {"all": [rule]}
    deep["entry"] = rule
    with pytest.raises(ValueError, match="^plan or recording nests too deeply$"):
        run(deep, recording())


def test_a_replay_over_the_fill_bound_is_refused(monkeypatch):
    from krellbot.application import basket as engine

    monkeypatch.setattr(engine, "MAX_FILLS", 4)  # The acceptance replay makes exactly four fills.
    assert len(run(basket(), recording())["fills"]) == 4
    monkeypatch.setattr(engine, "MAX_FILLS", 3)
    with pytest.raises(ValueError, match="^expected at most 3 fills$"):
        run(basket(), recording())
