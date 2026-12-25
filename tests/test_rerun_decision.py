"""Both versioned stop rules at one compared decision, without changing either scenario or any evidence.

``GET /api/v1/paper/stop-variant`` takes an optional ``selected_ms``. With it the same
replay also reports what the rule did on the compared bar whose candle opened then.
Every candle is synthetic fixture data and every figure a local simulation: none of it
is a live result or market performance.
"""

import json

import pytest

from krellbot.backtest.engine import Backtester
from krellbot.research.holdout_locks import HoldoutLockKey, record_holdout_lock
from tests.test_ns06_api import asgi_call
from tests.test_paper_vs_replay_attribution import (
    ETH_BREAKOUT,
    HOUR_MS,
    J10_BARS,
    J10_HISTORY_ROWS,
    J10_ROWS,
    _arm_eth,
    _build_app,
    _eth_engine_run,
    _flat_until_entry,
    _get,
    _journal,
    _session,
    _store_dataset,
    _tree,
)
from tests.test_spot_stop_variants import URL

pytestmark = pytest.mark.usefixtures("fresh_keyring")

COMPARISON = "/api/v1/paper/replay-compare?venue=coinbase&pair=ETH-USD&start=first"
# What the screen holds equal between the comparison's replay and each rule before it shows the pair.
SETTINGS = (
    "pack_sha256",
    "data_manifest_sha256",
    "engine_version",
    "history_bars",
    "trade_from_ms",
    "to_ms",
    "starting_cash",
    "fee_bps",
    "slippage_bps",
)
UNAVAILABLE = {
    "schema_version": "1",
    "status": "unavailable",
    "unavailable": {
        "code": "selected_bar_unavailable",
        "message": "The compared interval has no replay candle at the selected time.",
    },
}


def _steps(monkeypatch) -> list[int]:
    """Every bar the backtest engine steps from now on."""
    stepped: list[int] = []
    step = Backtester.step_bar

    def counted(self, t, *args):
        stepped.append(t)
        return step(self, t, *args)

    monkeypatch.setattr(Backtester, "step_bar", counted)
    return stepped


def test_both_stop_rules_at_the_eth_divergence_add_only_that_bar_to_each_scenario(home, monkeypatch):
    _eth_engine_run(home)
    _store_dataset(home, J10_ROWS)
    app = _build_app(home)
    session = _session(app)
    before = _tree(home)
    original = _get(app, COMPARISON, session=session)[1]
    divergence = original["comparison"]["first_divergence"]
    assert (divergence["index"], divergence["bar_ts"]) == (10, J10_BARS[10])
    stepped = _steps(monkeypatch)
    for model in ("static_v1", "ratcheted_v1"):
        status, summary = _get(app, URL + model, session=session)
        assert status == 200 and len(stepped) == summary["bar_count"] == 24
        stepped.clear()
        status, result = _get(app, URL + model + f"&selected_ms={J10_BARS[10]}", session=session)
        # One replay per rule, as without a selection.
        assert status == 200 and len(stepped) == 24
        stepped.clear()
        selected = result.pop("selected")
        # Every other field, hashes included, in the same order as the scenario without a selection.
        assert list(result.items()) == list(summary.items())
        assert {key: result[key] for key in SETTINGS} == {key: original["replay"][key] for key in SETTINGS}
        assert (selected["bar_ts"], selected["index"], selected["signal"]) == (J10_BARS[10], 10, "exit")
        assert selected["position_before"] == "long" and selected["unfunded"] is False
        first = result["first_stop"]
        if model == "static_v1":
            # The replay's rule: still long at the close with its exit queued, its entry stop fires on bar 11.
            assert selected["fills"] == [] and selected["queued"] == "exit"
            assert selected["position_after"] == "long"
            assert selected["stop_before"] == selected["stop_after"] == "2963.885000000000210"
            assert first["index"] == 11
        else:
            # The raised stop fires on this bar's open, as the paper wallet's did.
            [stop] = selected["fills"]
            assert (stop["kind"], stop["trigger"], stop["price"]) == ("stop", first["trigger"], first["price"])
            assert (first["index"], first["trigger"], first["price"]) == (10, "3403.11301269531268", "3059.9892400")
            assert selected["stop_before"] == "3403.11301269531268"
            assert (selected["position_after"], selected["stop_after"], selected["queued"]) == ("flat", None, None)
    # Static v1 is the replay's own rule: its entry is the comparison's modelled entry fill, exactly.
    entry = _get(app, URL + f"static_v1&selected_ms={J10_BARS[5]}", session=session)[1]["selected"]
    modelled = original["bars"][4]["replay"]["fill"]
    assert (modelled["kind"], modelled["bar_ts"]) == ("entry", J10_BARS[5])
    assert entry["fills"] == [{"kind": "entry", "trigger": None, "price": modelled["price"], "qty": modelled["qty"]}]
    assert (entry["position_before"], entry["stop_before"], entry["position_after"]) == ("flat", None, "long")
    # The raised stop sold the whole position that entry bought.
    assert stop["qty"] == modelled["qty"]
    # The paper evidence and the comparison read exactly as before. Nothing is written.
    assert _get(app, COMPARISON, session=session)[1] == original
    assert _tree(home) == before


def test_a_time_outside_the_compared_interval_is_unavailable_never_another_bar(home):
    # Paper ticks for bars 0 to 4, on a dataset with a day of history before them and bars after.
    _journal(home, *_flat_until_entry(_arm_eth(home)))
    _store_dataset(home, J10_HISTORY_ROWS + J10_ROWS)
    app = _build_app(home)
    session = _session(app)
    before = _tree(home)
    window = _get(app, COMPARISON, session=session)[1]["window"]
    assert (window["from_bar_ms"], window["to_bar_ms"]) == (J10_BARS[0], J10_BARS[4])
    url = URL + "static_v1&selected_ms="
    status, last = _get(app, url + str(J10_BARS[4]), session=session)
    assert status == 200 and last["selected"]["index"] == 4
    # The entry is queued for the next open: no position yet, so no resting stop either.
    assert (last["selected"]["signal"], last["selected"]["queued"], last["selected"]["fills"]) == ("entry", "entry", [])
    assert last["selected"]["stop_before"] is None and last["selected"]["stop_after"] is None
    # Bar 5 is stepped only to fill bar 4's decision, history bars are only evaluated,
    # and no candle opens between two bars.
    for stamp in (J10_BARS[5], J10_BARS[0] - HOUR_MS, J10_BARS[0] + 1):
        assert _get(app, url + str(stamp), session=session) == (200, UNAVAILABLE)
    assert _tree(home) == before


def test_a_selection_passes_every_check_of_the_comparison_first(home):
    _journal(home, *_flat_until_entry(_arm_eth(home)))
    _store_dataset(home, J10_ROWS)
    record_holdout_lock(
        home,
        HoldoutLockKey(strategy_id=ETH_BREAKOUT["id"], venue="coinbase", pair="ETH-USD", tf="1h"),
        holdout_from_ms=J10_BARS[2],
        holdout_to_ms=J10_BARS[3],
        locked_at="2026-03-01T00:00:00Z",
        job_id="fixture",
        run_id=None,
    )
    app = _build_app(home)
    session = _session(app)
    before = _tree(home)
    status, blocked = _get(app, URL + f"ratcheted_v1&selected_ms={J10_BARS[2]}", session=session)
    assert status == 200 and set(blocked) == {"schema_version", "status", "unavailable"}
    assert blocked["unavailable"]["code"] == "holdout_locked"
    assert _tree(home) == before


def test_the_new_field_cannot_get_round_the_route_checks(home):
    _journal(home, *_flat_until_entry(_arm_eth(home)))
    _store_dataset(home, J10_ROWS)
    app = _build_app(home)
    session = _session(app)
    url = URL + "static_v1&selected_ms="
    good = url + str(J10_BARS[4])
    assert _get(app, good, session=None) == (403, {"detail": "session required"})
    assert _get(app, good, session="invented") == (403, {"detail": "session required"})
    assert _get(app, good, session=session, origin="http://evil.example") == (403, {"detail": "origin not loopback"})
    status, _headers, raw, _cookies = asgi_call(
        app,
        method="GET",
        path=good,
        headers=[("Host", "evil.example"), ("Cookie", f"krellbot_session={session}")],
    )
    assert (status, json.loads(raw)) == (403, {"detail": "loopback only"})
    invalid = {"code": "invalid_stop_variant", "message": "Select a supported market and stop rule."}
    for bad in ("", "1&selected_ms=2", "-1", "3.5", "1e3", "%EF%BC%91", "%201", "1" * 17, "3&x=1"):
        assert _get(app, url + bad, session=session) == (400, invalid), bad
    assert _get(app, f"{URL}static_v1&selected_ms={J10_BARS[4]}&stop_model=static_v1", session=session)[0] == 400
    # The sweep takes no selection.
    sweep = "/api/v1/paper/bar-sensitivity?venue=coinbase&pair=ETH-USD&stop_model=static_v1&selected_ms="
    assert _get(app, sweep + str(J10_BARS[4]), session=session) == (400, invalid)
    other = "/api/v1/paper/stop-variant?venue=coinbase&pair=BTC-USD&stop_model=static_v1&selected_ms="
    status, body = _get(app, other + str(J10_BARS[4]), session=session)
    assert (status, body["code"]) == (404, "no_paper_arm")
    assert _get(app, good, session=session)[0] == 200
