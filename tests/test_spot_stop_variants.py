"""A replay change must reproduce the ETH stop difference without mutating a run."""

from decimal import Decimal

import pytest

from krellbot.backtest.engine import Backtester, LoopState
from krellbot.backtest.ledger import Ledger
from krellbot.pack.model import Candle, Target
from krellbot.research.holdout_locks import HoldoutLockKey, record_holdout_lock
from tests.test_paper_vs_replay_attribution import (
    ETH_BREAKOUT,
    J10_BARS,
    J10_ROWS,
    _build_app,
    _compare,
    _eth_engine_run,
    _get,
    _session,
    _store_dataset,
    _tree,
)

pytestmark = pytest.mark.usefixtures("fresh_keyring")
URL = "/api/v1/paper/stop-variant?venue=coinbase&pair=ETH-USD&stop_model="


def test_same_eth_pack_and_bars_reproduce_both_stop_paths_without_rewriting_history(home):
    _eth_engine_run(home)
    sha = _store_dataset(home, J10_ROWS)
    app = _build_app(home)
    session = _session(app)
    before = _tree(home)
    baseline = _compare(home)
    variants = {}
    for model, index, open_price in (("static_v1", 11, "2653.73"), ("ratcheted_v1", 10, "3061.52")):
        status, row = _get(app, URL + model, session=session)
        assert status == 200 and row["status"] == "simulated"
        assert row["stop_model"]["id"] == model and row["stop_model"]["assumptions"]
        assert row["fill_model"]["id"] == "next_open" and row["fill_model"]["size"] == "unknown"
        assert row["data_manifest_sha256"] == sha and row["bar_count"] == 24
        first = row["first_stop"]
        assert (first["index"], first["bar_ts"]) == (index, J10_BARS[index])
        assert Decimal(first["price"]) == Decimal(open_price) * Decimal("0.9995")
        for name in ("scenario_sha256", "ordered_decision_sha256", "cash_sha256"):
            assert len(row[name]) == 64
        assert row == _get(app, URL + model, session=session)[1]
        variants[model] = row
    static, ratchet = variants.values()
    assert Decimal(static["first_stop"]["trigger"]) == Decimal("2963.885000000000210")
    assert Decimal(ratchet["first_stop"]["trigger"]) == Decimal("3403.11301269531268")
    assert static["raise_count"] == 0 < ratchet["raise_count"]
    for name in ("scenario_sha256", "ordered_decision_sha256", "cash_sha256", "pnl"):
        assert static[name] != ratchet[name]
    assert baseline == _compare(home)
    assert baseline["bars"][10]["class"] == "decision_differs"
    assert before == _tree(home)


def test_ratchet_moves_only_up_on_held_entry_and_only_after_the_bar_low():
    bars = [
        Candle(i, Decimal(100), Decimal(110), Decimal(low), Decimal(100), Decimal(1))
        for i, low in enumerate([93, 95, 95, 94])
    ]
    engine = Backtester(ETH_BREAKOUT, bars, stop_model="ratcheted_v1")
    ledger = Ledger(Decimal(0), Decimal(1))
    state = LoopState(stop_price=Decimal(90))
    for i, (reason, stop) in enumerate([("entry", 94), ("entry", 91), ("flat", None)]):
        assert (
            engine.step_bar(
                i, Target(reason == "entry", Decimal(stop) if stop is not None else None, reason), ledger, state
            )
            == []
        )
        assert state.stop_price == Decimal(94)
    (leg,) = engine.step_bar(3, Target(False, None, "exit"), ledger, state)
    assert leg["is_stop"] and leg["price"] == Decimal(94) and ledger.qty == 0
    with pytest.raises(ValueError):
        Backtester(ETH_BREAKOUT, bars, stop_model="unversioned")


def test_variant_refuses_malformed_models_and_preserves_session_and_holdout_checks(home):
    app = _build_app(home)
    session = _session(app)
    assert _get(app, URL + "static_v1", session=None)[0] == 403
    for model in ("", "static", "other_v1", "static_v1&stop_model=ratcheted_v1", "static_v1&foo=bar"):
        assert _get(app, URL + model, session=session)[0] == 400
    assert _get(app, URL + "static_v1", session=session)[0] == 404
    _eth_engine_run(home)
    _store_dataset(home, J10_ROWS)
    record_holdout_lock(
        home,
        HoldoutLockKey(strategy_id=ETH_BREAKOUT["id"], venue="coinbase", pair="ETH-USD", tf="1h"),
        holdout_from_ms=J10_BARS[10],
        holdout_to_ms=J10_BARS[12],
        locked_at="2026-03-01T00:00:00Z",
        job_id="fixture",
        run_id=None,
    )
    before = _tree(home)
    _, blocked = _get(app, URL + "ratcheted_v1", session=session)
    assert blocked["unavailable"]["code"] == "holdout_locked" and "pnl" not in blocked
    assert before == _tree(home)
