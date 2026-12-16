"""Lower candles establish ordering only when they reconcile to a verified replay bar."""

import hashlib
import json

import pytest

from tests.test_ns06_api import _post_json
from tests.test_ns06_jobs import _auth_headers, _bootstrap_session
from tests.test_spot_stop_variants import (
    J10_BARS,
    J10_ROWS,
    URL,
    _build_app,
    _eth_engine_run,
    _get,
    _store_dataset,
    _tree,
)

pytestmark = pytest.mark.usefixtures("fresh_keyring")
ENDPOINT = "/api/v1/paper/intrabar-detail"
TS = J10_BARS[10]
HEADER = "ts_ms,open,high,low,close,volume\n"
PROFIT = HEADER + f"{TS},3061.52,3067.64,3051,3063,300\n{TS + 1800000},3063,3064,3009.57,3015.60,300\n"
STOP = HEADER + f"{TS},3061.52,3063,3009.57,3052,400\n{TS + 1800000},3052,3067.64,3012,3015.60,200\n"
BOTH = PROFIT.replace("3051", "3009.57")


@pytest.fixture
def inspect_bar(home):
    _eth_engine_run(home)
    _store_dataset(home, J10_ROWS)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    scenario = _get(app, URL + "static_v1", session=session)[1]["scenario_sha256"]

    def inspect(*, token=csrf, **options):
        payload = {
            "venue": "coinbase",
            "pair": "ETH-USD",
            "stop_model": "static_v1",
            "scenario_sha256": scenario,
            "index": 10,
            "stop": "3050",
            "take_profit": "3065",
            "csv": PROFIT,
        }
        status, headers, raw, _ = _post_json(
            app, ENDPOINT, dict(payload, **options), headers=_auth_headers(token, session)
        )
        if status == 200:
            assert dict(headers)["cache-control"] == "no-store"
        return status, json.loads(raw)

    return inspect


def test_same_parent_two_opposite_orders_and_unresolved_crossing(home, inspect_bar):
    before = _tree(home)
    hashes = set()
    for csv, expected in [(PROFIT, "take_profit"), (STOP, "stop"), (BOTH, "unknown")]:
        status, row = inspect_bar(csv=csv)
        assert status == 200 and row["status"] == "inspected"
        assert row["first"] == expected and row["interval_ms"] == 1800000
        assert row["child_ts_ms"] == row["bar_ts_ms"] == TS
        assert row["size"] == "unknown" and row["source"] == "unverified_csv"
        assert row["csv_sha256"] == hashlib.sha256(csv.encode()).hexdigest()
        assert inspect_bar(csv=csv)[1] == row
        hashes.add(row["inspection_sha256"])
    assert len(hashes) == 3
    assert before == _tree(home)


def test_opening_gaps_precede_extrema_and_no_touch_is_distinct_from_unknown(inspect_bar):
    for stop, profit, expected in [
        ("3062", "3065", "stop"),
        ("3050", "3061.52", "take_profit"),
        ("2999", "3070", "none"),
    ]:
        status, row = inspect_bar(stop=stop, take_profit=profit, csv=BOTH)
        assert status == 200 and row["first"] == expected
        assert row["child_ts_ms"] == (None if expected == "none" else TS)
    row = inspect_bar(take_profit="3100")[1]
    assert row["first"] == "stop" and row["child_ts_ms"] == TS + 1800000


def test_declines_stale_replays_partial_or_unrelated_candles_and_invalid_bounds(inspect_bar):
    for bad in [
        PROFIT.replace("3061.52", "3061.51"),
        PROFIT.replace("3009.57", "3009.58"),
        PROFIT.replace("300\n", "301\n"),
        PROFIT.replace("3064", "3014"),
        PROFIT.replace(str(TS + 1800000), str(TS)),
        PROFIT.splitlines()[0],
        PROFIT.replace("300\n", "NaN\n"),
        PROFIT.replace("3051", "-100"),
        PROFIT.replace("3051", "1e999"),
    ]:
        status, body = inspect_bar(csv=bad)
        assert status == 200 and body["unavailable"]["code"] == "invalid_detail"
        assert "first" not in body
    for opts in [{"index": 24}, {"scenario_sha256": "0" * 64}, {"stop_model": "ratcheted_v1"}]:
        status, body = inspect_bar(**opts)
        assert status == 200 and body["unavailable"]["code"] == "stale_scenario"
    assert inspect_bar(token="")[0] == 403
    for opts in [
        {"stop": "3066"},
        {"stop": 30},
        {"stop": "1e3"},
        {"csv": None},
        {"index": True},
        {"path": "/tmp/data.csv"},
    ]:
        status, body = inspect_bar(**opts)
        assert status == 400 and "tmp" not in str(body)
    assert inspect_bar(csv="x" * 1048576)[0] == 413
