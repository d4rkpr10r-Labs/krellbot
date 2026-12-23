"""Timing and cost scenarios use the same verified window, strategy and initial cash."""

import json
from decimal import Decimal

import pytest

from krellbot.application.paper_replay_compare import ReplayInputs, project_replay_compare
from krellbot.application.spot_variants import _digest, _simulate, bar_sensitivity
from krellbot.backtest.engine import STOP_MODELS, Backtester, LoopState
from krellbot.backtest.ledger import Ledger
from krellbot.domain.spot_fill_models import declaration
from krellbot.pack.model import Candle, Target
from krellbot.venues.paper import SLIPPAGE_BPS
from tests.test_paper_vs_replay_attribution import (
    ETH_BREAKOUT,
    HOUR_MS,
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
# The J10 bar-close rows' ordered decisions and final ledger, at nominal, zero and doubled costs.
J10_BAR_CLOSE_HASHES = [
    (
        "c4104eb97e6df01183458110618c7b71fa11ac893dafe957e01880fff35819ab",
        "46fe49285e047ced3ad664e536a394468625059ffab12b34719de6e67fdde427",
    ),
    (
        "1906cdfe32ed3347945a9e925caf440af1861bba53f44c66abba311b1035bbe3",
        "80f16ac4470418648c687ed6f36b27b9bcc145e1dd1cebe16ec392592b1e9b96",
    ),
    (
        "7e62db043e3c289c2a8a2226ba05860d3382f95eb28f5559c78371dff56f0e7f",
        "350109438ba98339700ea5ff3bc9636d086552b075b998bc597ad00d8617c8e4",
    ),
]
AFTER_MS = J10_BARS[-1] + HOUR_MS
# A bar after the paper window: a continuing entry, an exit signal, or a low under both runs' stop.
AFTER_WINDOW = {
    "entry": f"{AFTER_MS},1954.20,2010.00,1950.00,2005.00,300",
    "exit": f"{AFTER_MS},1954.20,1960.00,1950.00,1955.00,100",
    "stop": f"{AFTER_MS},1954.20,1960.00,1700.00,1720.00,300",
}


def _route_replay(home, rows: list[str]) -> ReplayInputs:
    """The inputs the route hands a variant: the J10 paper window replayed on ``rows``."""
    _eth_engine_run(home)
    _store_dataset(home, rows)
    seen = []
    project_replay_compare(home, venue="coinbase", pair="ETH-USD", variant=lambda replay: seen.append(replay) or {})
    (replay,) = seen
    return replay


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
    # Next open, then bar close; each at nominal, zero and doubled costs.
    assert [(r["fill_model"]["id"], r["fee_bps"], r["slippage_bps"]) for r in rows] == [
        (model, fee, slip) for model in ("next_open", "bar_close") for fee, slip in [(120, 5), (0, 0), (240, 10)]
    ]
    base = rows[0]
    assert base["scenario_sha256"] == body["baseline_sha256"]
    assert base["ordered_decision_sha256"] == "514a67aedf0545d066c76815dec68579f32b63005fc991e2289c57cfe6c428fe"
    assert base["cash_sha256"] == "90fb06e44fe384532b238502b776099084231a6bcad92eac9a6a17ec87995d03"
    assert [(r["ordered_decision_sha256"], r["cash_sha256"]) for r in rows[3:]] == J10_BAR_CLOSE_HASHES
    assert base["pnl_delta"] == "0"
    for row in rows:
        assert "E" not in row["pnl_delta"]
        assert row["stop_model"] == {"id": "static_v1", "assumptions": STOP_MODELS["static_v1"]}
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
    # Every open, low, close and next open differs, so only the signal bar's own close can be the fill.
    bars = [(100, 80, 110), (105, 96, 120), (112, 98, 103), (108, 97, 125)]
    candles = [
        Candle(i, Decimal(open_), Decimal(130), Decimal(low), Decimal(close), Decimal(5))
        for i, (open_, low, close) in enumerate(bars)
    ]
    engine = Backtester(ETH_BREAKOUT, candles, fill_model="bar_close")
    ledger, state = Ledger(cash=Decimal(1000)), LoopState()
    # The entry candle's low reaches its stop, but before the close fill: protection starts next bar.
    (buy,) = engine.step_bar(0, Target(True, Decimal(90), "entry"), ledger, state)
    assert (buy["price"], buy["qty"], ledger.cash, state.pending) == (110, 3, 670, None)
    (sell,) = engine.step_bar(1, Target(False, None, "exit"), ledger, state)
    assert (sell["price"], sell["is_stop"], ledger.cash, ledger.qty) == (120, False, 1030, 0)
    (rebuy,) = engine.step_bar(2, Target(True, Decimal(95), "entry"), ledger, state)
    assert (rebuy["price"], rebuy["qty"], ledger.cash) == (103, Decimal("3.3"), Decimal("690.1"))
    (last,) = engine.step_bar(3, Target(False, None, "exit"), ledger, state)
    assert (last["price"], ledger.cash, ledger.qty, state.trade_count) == (125, Decimal("1102.6"), 0, 2)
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


def test_a_gap_only_in_indicator_history_declines_the_sweep(home):
    # Paper first ticks on bar 6, so bars 0-5 only warm the indicators; bar 2 is missing.
    _eth_engine_run(home, skip=tuple(range(6)))
    _store_dataset(home, J10_ROWS[:2] + J10_ROWS[3:])
    app = _build_app(home)
    status, body = _get(app, URL, session=_session(app))
    assert status == 200 and body["unavailable"]["code"] == "incomplete_bars"


def test_a_buy_doubled_costs_cannot_fund_changes_each_bar_until_both_runs_are_flat(monkeypatch):
    # One unit of 1e-8 at nominal and zero costs; doubled fees and slippage leave the same budget short.
    candles = [Candle(i * HOUR_MS, *[Decimal(100)] * 4, Decimal(200)) for i in range(4)]
    targets = [
        Target(True, Decimal(90), "entry"),
        Target(False, None, "flat"),
        Target(False, None, "exit"),
        Target(False, None, "flat"),
    ]
    monkeypatch.setattr(Backtester, "prepare_targets", lambda self: targets)
    replay = ReplayInputs("coinbase", "ETH-USD", ETH_BREAKOUT, "p", "d", candles, 0, Decimal("0.0000031"), 120)
    rows = bar_sensitivity(replay, "static_v1")["variants"]
    assert [row["decision_changes"] for row in rows] == [0, 0, 3, 4, 4, 4]
    # Changed: the unfunded buy, the next bar's position, and the sale only the funded run makes.
    assert rows[2]["first_change"] == {"index": 1, "bar_ts": HOUR_MS}


@pytest.mark.parametrize("model", ["static_v1", "ratcheted_v1"])
@pytest.mark.parametrize("kind", ["entry", "exit", "stop"])
def test_a_bar_after_the_paper_window_is_stepped_for_stops_but_never_decides(home, kind, model):
    # The replay keeps the bar after the window so next open can fill the window's last signal.
    replay = _route_replay(home, [*J10_ROWS, AFTER_WINDOW[kind]])
    assert (len(replay.candles), replay.candles[-1].ts_ms) == (len(J10_ROWS) + 1, AFTER_MS)
    last = {}
    for timing in ("next_open", "bar_close"):
        decisions = []
        row = _simulate(replay, model, timing, replay.fee_bps, SLIPPAGE_BPS, decisions)
        last[timing] = (decisions[-1], row["raise_count"])
    # Both timings check and raise the stop on that bar alike; neither acts on its own signal.
    stopped = ((("sell", True, True),), False)
    assert last["bar_close"] == last["next_open"]
    assert last["bar_close"][0] == (stopped if kind == "stop" else ((), True))
    if kind == "entry":
        # A continuing entry on that bar still ratchets the stop, as the stop replay always has.
        assert last["next_open"][1] == (7 if model == "ratcheted_v1" else 0)
    rows = bar_sensitivity(replay, model)["variants"]
    # Every row covers the paper window's decisions: the same changes as a replay that ends with it.
    assert [row["decision_changes"] for row in rows] == [0] * 3 + [10 if model == "static_v1" else 8] * 3
    assert {(row["bar_count"], row["to_ms"]) for row in rows} == {(len(J10_ROWS) + 1, AFTER_MS)}
    # Where close fills stop is an input of the close scenario, so its hash binds it.
    assert [row.get("decisions_to_ms") for row in rows] == [None] * 3 + [J10_BARS[-1]] * 3


@pytest.mark.parametrize("model", ["static_v1", "ratcheted_v1"])
@pytest.mark.parametrize("side", ["buy", "sell"])
def test_next_open_fills_the_windows_last_signal_on_the_bar_after_it(side, model, monkeypatch):
    flat, entry, leave = Target(False, None, "flat"), Target(True, Decimal(90), "entry"), Target(False, None, "exit")
    # Bar 2 ends the window. Bar 3 opens elsewhere, so each fill shows which bar supplied it.
    targets = [flat, flat, entry, flat] if side == "buy" else [entry, flat, leave, flat]
    candles = [
        Candle(i * HOUR_MS, Decimal(open_), Decimal(130), Decimal(98), Decimal(100), Decimal(5))
        for i, open_ in enumerate([100, 100, 100, 104])
    ]
    monkeypatch.setattr(Backtester, "prepare_targets", lambda self: targets)
    replay = ReplayInputs("coinbase", "ETH-USD", ETH_BREAKOUT, "p", "d", candles, 0, Decimal(1000), 0, 3)
    seen = {}
    for timing in ("next_open", "bar_close"):
        _simulate(replay, model, timing, 0, 0, seen.setdefault(timing, []))
    fill, held = ((side, False, True),), side == "buy"
    assert seen["next_open"][2:] == [((), not held), (fill, held)]
    assert seen["bar_close"][2:] == [(fill, held), ((), held)]


@pytest.mark.parametrize("model", ["static_v1", "ratcheted_v1"])
def test_reentry_at_a_higher_close_does_not_raise_a_previous_positions_stop(model, monkeypatch):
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
            "decisions_to_ms",
            "pricing_note",
        )
        assert _digest({k: row[k] for k in fields}) == row["scenario_sha256"]
        assert row["decisions_to_ms"] == row["to_ms"] == J10_BARS[-1]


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
