"""Timing and cost scenarios use the same verified window, strategy and initial cash."""

import json
from decimal import Decimal

import pytest

from krellbot.backtest.engine import Backtester, LoopState
from krellbot.backtest.ledger import Ledger
from krellbot.pack.model import Candle, Target
from tests.test_paper_vs_replay_attribution import (
    ETH_BREAKOUT,
    J10_BARS,
    J10_ROWS,
    _build_app,
    _eth_engine_run,
    _get,
    _rewrite_pack,
    _session,
    _store_dataset,
    _tree,
)

pytestmark = pytest.mark.usefixtures("fresh_keyring")
URL = "/api/v1/paper/bar-sensitivity?venue=coinbase&pair=ETH-USD&stop_model=static_v1"


def test_each_cost_and_fill_combination_reports_decision_and_marked_pnl_delta(home):
    _eth_engine_run(home)
    digest = _store_dataset(home, J10_ROWS)
    app = _build_app(home)
    session = _session(app)
    before = _tree(home)
    status, body = _get(app, URL, session=session)
    assert status == 200 and body["status"] == "simulated"
    rows = body["variants"]
    assert len(rows) == len({row["scenario_sha256"] for row in rows}) == 6
    assert {(r["fill_model"]["id"], r["fee_bps"], r["slippage_bps"]) for r in rows} == {
        (model, fee, slip) for model in ("next_open", "bar_close") for fee, slip in [(120, 5), (0, 0), (240, 10)]
    }
    base = rows[0]
    assert base["scenario_sha256"] == body["baseline_sha256"]
    assert base["ordered_decision_sha256"] == "514a67aedf0545d066c76815dec68579f32b63005fc991e2289c57cfe6c428fe"
    assert base["cash_sha256"] == "90fb06e44fe384532b238502b776099084231a6bcad92eac9a6a17ec87995d03"
    assert base["pnl_delta"] == "0"
    for row in rows:
        assert "E" not in row["pnl_delta"]
        assert row["fill_model"]["size"] == "unknown"
        assert row["data_manifest_sha256"] == digest
        assert Decimal(row["pnl_delta"]) == Decimal(row["pnl"]) - Decimal(base["pnl"])
        if row["fill_model"]["id"] == "bar_close":
            assert row["decision_changes"] > 0 and row["first_change"]["index"] == 4
            assert row["first_change"]["bar_ts"] == J10_BARS[4]
            assert "closed" in row["pricing_note"]
        else:
            assert row["decision_changes"] == 0 and row["first_change"] is None
            if row["fee_bps"] == 0:
                assert Decimal(row["pnl_delta"]) > 0
            elif row["fee_bps"] == 240:
                assert Decimal(row["pnl_delta"]) < 0
    assert _get(app, URL, session=session)[1] == body
    assert _tree(home) == before


def test_closed_bar_bracket_cannot_trigger_on_an_earlier_low_and_can_exit_on_final_close():
    candles = [
        Candle(i, Decimal(100), Decimal(130), Decimal(low), Decimal(close), Decimal(5))
        for i, (low, close) in enumerate([(80, 100), (96, 120)])
    ]
    engine = Backtester(ETH_BREAKOUT, candles, fill_model="bar_close")
    ledger, state = Ledger(cash=Decimal(1000)), LoopState()
    (buy,) = engine.step_bar(0, Target(True, Decimal(90), "entry"), ledger, state)
    assert buy["price"] == 100 and buy["qty"] == Decimal("3.3")
    assert ledger.cash == 670 and state.pending is None
    (sell,) = engine.step_bar(1, Target(False, None, "exit"), ledger, state)
    assert sell["price"] == 120 and not sell["is_stop"]
    assert ledger.cash == 1066 and ledger.qty == 0 and state.trade_count == 1
    with pytest.raises(ValueError):
        Backtester(ETH_BREAKOUT, candles, fill_model="depth_constrained")


def test_requires_session_and_declines_incomplete_bar_comparisons(home):
    app = _build_app(home)
    session = _session(app)
    assert _get(app, URL, session=None)[0] == 403
    assert _get(app, URL + "&foo=extra", session=session)[0] == 400
    _eth_engine_run(home)
    _store_dataset(home, J10_ROWS[:10] + J10_ROWS[11:])
    status, body = _get(app, URL, session=session)
    assert status == 200 and body["unavailable"]["code"] == "incomplete_bars"
    assert "variants" not in body


@pytest.mark.parametrize("model", ["static_v1", "ratcheted_v1"])
def test_reentry_at_a_higher_close_does_not_raise_a_previous_positions_stop(model, monkeypatch):
    from krellbot.application.paper_replay_compare import ReplayInputs
    from krellbot.application.spot_variants import _simulate

    candles = [
        Candle(i, Decimal(100), Decimal(130), Decimal(98), Decimal(close), Decimal(5))
        for i, close in enumerate([100, 110, 120, 121])
    ]
    targets = [
        Target(True, Decimal(90), "entry"),
        Target(False, None, "exit"),
        Target(True, Decimal(95), "entry"),
        Target(True, Decimal(97), "entry"),
    ]
    monkeypatch.setattr(Backtester, "prepare_targets", lambda self: targets)
    replay = ReplayInputs("coinbase", "ETH-USD", ETH_BREAKOUT, "p", "d", candles, 0, Decimal(1000), 0)
    row = _simulate(replay, model, "bar_close", 0, 0)
    assert row["raise_count"] == (1 if model == "ratcheted_v1" else 0)


def test_closed_bar_variant_is_machine_readable_and_bound_to_the_scenario(home):
    from krellbot.application.spot_variants import _digest
    from krellbot.domain.spot_fill_models import declaration

    _eth_engine_run(home)
    _store_dataset(home, J10_ROWS)
    app = _build_app(home)
    status, body = _get(app, URL, session=_session(app))
    assert status == 200
    for row in body["variants"]:
        model = row["fill_model"]
        if model["id"] == "next_open":
            assert model == declaration("next_open", model["timeframe"])
            continue
        assert model["execution_variant"] == "closed_bar_next_bar_protection_v1"
        assert "execution_variant" not in declaration("bar_close", model["timeframe"])
        fields = (
            "engine_version",
            "venue",
            "pair",
            "pack_id",
            "pack_sha256",
            "data_manifest_sha256",
            "stop_model",
            "fill_model",
            "fee_bps",
            "slippage_bps",
            "starting_cash",
            "history_bars",
            "trade_from_ms",
            "to_ms",
            "pricing_note",
        )
        assert _digest({k: row[k] for k in fields}) == row["scenario_sha256"]


def test_a_recurring_plan_is_refused_as_the_stop_replay_refuses_it_and_never_swept(home):
    # The single-order backtester cannot model recurring installments, so neither timing may price them.
    plan = {
        **ETH_BREAKOUT,
        "schema_version": 1.1,
        "execution": {
            "entries": [{"order_type": "market", "time_in_force": "ioc", "weight_bps": 10000}],
            "budget_schedule": {"every_bars": 2, "installment_quote": "25", "cap_quote": "60"},
        },
    }
    _eth_engine_run(home)
    _store_dataset(home, J10_ROWS)
    _rewrite_pack(home, json.dumps(plan).encode())
    app = _build_app(home)
    session = _session(app)
    before = _tree(home)
    status, body = _get(app, URL, session=session)
    stop_status, stop_body = _get(app, URL.replace("bar-sensitivity", "stop-variant"), session=session)
    assert status == stop_status == 200
    assert body == stop_body
    assert body["status"] == "unavailable" and set(body) == {"schema_version", "status", "unavailable"}
    assert (body["unavailable"]["code"], body["unavailable"]["refusal_code"]) == ("replay_refused", "invalid_pack")
    assert _tree(home) == before
