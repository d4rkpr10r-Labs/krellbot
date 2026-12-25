"""Both versioned stop rules at one compared decision, without changing either scenario or any evidence.

``GET /api/v1/paper/stop-variant`` takes an optional ``selected_ms``. With it the same
replay also reports what the rule did on the compared bar whose candle opened then.
Every candle is synthetic fixture data and every figure a local simulation: none of it
is a live result or market performance.
"""

import json
from decimal import Decimal

import pytest

from krellbot.application.paper_replay_compare import ReplayInputs, _replay
from krellbot.application.spot_variants import stop_variant
from krellbot.backtest.engine import Backtester
from krellbot.pack.model import Candle, Target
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


ENTRY, FLAT = Target(True, Decimal(90), "entry"), Target(False, None, "flat")


def _candle(index: int, open_: str, low: str, close: str) -> Candle:
    return Candle(
        index * HOUR_MS, Decimal(open_), max(Decimal(open_), Decimal(close)), Decimal(low), Decimal(close), Decimal(200)
    )


def _bar(monkeypatch, model: str, candles: list[Candle], targets: list[Target], cash: str, index: int) -> dict:
    """Bar ``index`` of a hand-made replay that decides ``targets``, as ``selected`` reports it."""
    monkeypatch.setattr(Backtester, "prepare_targets", lambda self: targets)
    replay = ReplayInputs("coinbase", "ETH-USD", ETH_BREAKOUT, "p", "d", candles, 0, Decimal(cash), 0)
    return stop_variant(replay, model, selected_ms=candles[index].ts_ms)["selected"]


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
    firsts = {}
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
        first = firsts[model] = result["first_stop"]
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
    # Static v1 is the replay's own rule and reproduces it: the comparison's replay sells on bar 11, at that price.
    sold = original["bars"][10]["replay"]["fill"]
    assert (sold["kind"], sold["bar_ts"], sold["price"]) == ("stop", J10_BARS[11], firsts["static_v1"]["price"])
    assert firsts["static_v1"]["bar_ts"] == J10_BARS[11]
    # Its entry is the comparison's modelled entry fill, exactly.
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
    # Bar 5 is stepped to fill and stop bar 4's decision but decides nothing, history
    # bars are only evaluated, and no candle opens between two bars.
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


@pytest.mark.parametrize("model", ["static_v1", "ratcheted_v1"])
def test_an_unfunded_entry_is_flagged_and_lists_no_empty_fill(model, monkeypatch):
    # 0.00000001 of cash cannot buy the smallest quantity, 0.00000001, at 100.
    candles = [_candle(index, "100", "100", "100") for index in range(3)]
    decided = _bar(monkeypatch, model, candles, [ENTRY, FLAT, FLAT], "0.00000001", 0)
    assert (decided["queued"], decided["fills"], decided["unfunded"]) == ("entry", [], False)
    # The engine records the buy it could not fund as a leg of quantity 0 on the next open.
    refused = _bar(monkeypatch, model, candles, [ENTRY, FLAT, FLAT], "0.00000001", 1)
    assert (refused["fills"], refused["unfunded"]) == ([], True)
    assert (refused["position_before"], refused["position_after"], refused["stop_after"]) == ("flat", "flat", None)


@pytest.mark.parametrize("model", ["static_v1", "ratcheted_v1"])
def test_an_entry_stopped_on_its_own_candle_lists_the_entry_then_the_stop(model, monkeypatch):
    # The entry queued at bar 0's close fills at bar 1's open, and bar 1's low reaches its stop at 90.
    candles = [_candle(0, "100", "100", "100"), _candle(1, "100", "80", "85"), _candle(2, "85", "85", "85")]
    bar = _bar(monkeypatch, model, candles, [ENTRY, FLAT, FLAT], "1000", 1)
    assert bar["fills"] == [
        {"kind": "entry", "trigger": None, "price": "100.05000", "qty": "3.29835082"},
        {"kind": "stop", "trigger": "90", "price": "89.95500", "qty": "3.29835082"},
    ]
    # Flat at the open and at the close, so no stop rested on either side of the trade.
    assert (bar["position_before"], bar["stop_before"], bar["position_after"], bar["stop_after"]) == (
        "flat",
        None,
        "flat",
        None,
    )


@pytest.mark.parametrize(
    ("prices", "stop", "cash", "qty"),
    [
        # Prices under a millionth, which Decimal's own text writes as 2.00100E-7.
        (("0.0000002", "0.00000019", "0.00000017"), "0.00000018", "1000", "1649175412.29385307"),
        # A quantity Decimal's own text writes as 1.0E-7.
        (("100", "95", "80"), "90", "0.0000310", "0.00000010"),
    ],
)
def test_selected_amounts_read_as_the_comparisons_own_fixed_point_text(prices, stop, cash, qty, monkeypatch):
    first, held, crossed = prices
    candles = [_candle(0, first, first, first), _candle(1, first, held, first), _candle(2, first, crossed, crossed)]
    targets = [Target(True, Decimal(stop), "entry"), FLAT, FLAT]
    entered = _bar(monkeypatch, "static_v1", candles, targets, cash, 1)
    stopped = _bar(monkeypatch, "static_v1", candles, targets, cash, 2)
    # The comparison's own replay of the same bars: the entry its bar 0 decided, and bar 2's stop.
    rows = list(_replay(ETH_BREAKOUT, candles, 0, starting_cash=Decimal(cash), fee_bps=0).values())
    fill, own = rows[0].fill, rows[2].stop
    assert entered["fills"] == [{"kind": "entry", "trigger": None, "price": fill["price"], "qty": qty}]
    assert stopped["fills"] == [{"kind": "stop", "trigger": stop, "price": own["price"], "qty": qty}]
    assert fill["qty"] == own["qty"] == qty
    assert entered["stop_after"] == stopped["stop_before"] == stop
    assert "E" not in fill["price"] + own["price"]
