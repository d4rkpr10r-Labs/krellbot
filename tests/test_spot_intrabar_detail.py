"""Lower candles establish ordering only when they reconcile to a verified replay bar."""

import hashlib
import json
from decimal import Decimal

import pytest

from krellbot.application.intrabar_detail import _children
from krellbot.application.spot_variants import _digest
from krellbot.data.candles import TF_MS
from krellbot.pack.model import Candle
from krellbot.research.holdout_locks import HoldoutLockKey, record_holdout_lock
from tests.test_ns06_api import TEST_PORT, asgi_call
from tests.test_ns06_jobs import _auth_headers, _bootstrap_session
from tests.test_paper_vs_replay_attribution import ETH_BREAKOUT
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
THIRDS = ["3061.52,3067.64,3051,3063", "3063,3064,3020,3030", "3030,3040,3009.57,3015.60"]
# These reconcile to bar 10 as a whole, but the middle candle opens outside its own range.
OPEN_ABOVE_HIGH = ["3061.52,3064,3051,3063", "3066,3064,3020,3030", "3030,3067.64,3009.57,3015.60"]
OPEN_BELOW_LOW = ["3061.52,3064,3051,3063", "3010,3064,3020,3030", "3030,3067.64,3009.57,3015.60"]


def _rows(*starts: int, prices: list[str] = THIRDS) -> str:
    """Three candles that reconcile to bar 10 when they start at its 20-minute marks."""
    return HEADER + "".join(f"{TS + s},{row},200\n" for s, row in zip(starts, prices, strict=True))


@pytest.fixture
def inspect_bar(request, home):
    # Parametrized indirectly with a bar number, the paper run first ticks there and earlier bars are history.
    _eth_engine_run(home, skip=tuple(range(getattr(request, "param", 0))))
    _store_dataset(home, J10_ROWS)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    scenario = _get(app, URL + "static_v1", session=session)[1]["scenario_sha256"]

    def inspect(*, token=csrf, change=None, query="", edit=None, **options):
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
        sent = {
            "Host": f"127.0.0.1:{TEST_PORT}",
            "Content-Type": "application/json",
            **dict(_auth_headers(token, session)),
        }
        for name, value in (change or {}).items():
            sent.pop(name)
            if value is not None:
                sent[name] = value
        text = json.dumps(dict(payload, **options))
        body = (edit(text) if edit else text).encode()
        status, headers, raw, _ = asgi_call(
            app, method="POST", path=ENDPOINT + query, body=body, headers=list(sent.items())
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


def test_the_inspection_hash_binds_the_csv_and_both_levels(inspect_bar):
    row = inspect_bar()[1]
    assert row["inspection_sha256"] == _digest({k: v for k, v in row.items() if k != "inspection_sha256"})
    # Each change keeps the outcome, so only the changed input itself can move the hash.
    split = HEADER + f"{TS},3061.52,3067.64,3051,3063,400\n{TS + 1800000},3063,3064,3009.57,3015.60,200\n"
    for change, field in [
        ({"csv": split}, "csv_sha256"),
        ({"stop": "3049"}, "stop"),
        ({"take_profit": "3066"}, "take_profit"),
    ]:
        other = inspect_bar(**change)[1]
        assert {k for k in row if other[k] != row[k]} == {field, "inspection_sha256"}


def test_opening_gaps_precede_extrema_and_no_touch_is_distinct_from_unknown(inspect_bar):
    for stop, profit, expected in [
        ("3062", "3065", "stop"),
        # An open equal to the stop is a stop, even though the same candle then reaches the take-profit.
        ("3061.52", "3065", "stop"),
        ("3050", "3061.52", "take_profit"),
        ("2999", "3070", "none"),
        # A level equal to a candle's low or high counts as reached, as a stop at the low does in the engines.
        ("3009.57", "3100", "stop"),
        ("3009.56", "3067.64", "take_profit"),
        ("3009.57", "3067.64", "unknown"),
        ("3009.56", "3067.65", "none"),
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
        PROFIT.replace("3051", "3051.0000000000000000001"),
        PROFIT.replace("3067.64", "3067.63"),
        PROFIT.replace("3015.60", "3015.61"),
        PROFIT.replace(str(TS + 1800000), str(TS + 1740000)),
        PROFIT.replace(f"{TS},", f"{TS - 1800000},"),
        _rows(0, 900000, 2700000),
        _rows(1200000, 2400000, 3600000),
        _rows(0, 1200000, 2400000, prices=OPEN_ABOVE_HIGH),
        _rows(0, 1200000, 2400000, prices=OPEN_BELOW_LOW),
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


def test_engine_stop_with_more_decimals_than_a_candle_price_is_accepted(inspect_bar):
    # An ATR stop keeps up to 28 significant digits, so a sub-dollar stop can carry over 18 decimals.
    stop = "3050.0000000000000000000000001"
    status, row = inspect_bar(stop=stop)
    assert status == 200 and row["first"] == "take_profit" and row["stop"] == stop


def test_three_candles_on_the_bar_grid_reconcile(inspect_bar):
    status, row = inspect_bar(csv=_rows(0, 1200000, 2400000), take_profit="3066")
    assert status == 200 and row["interval_ms"] == 1200000
    assert row["first"] == "take_profit" and row["child_ts_ms"] == TS


def test_request_is_one_json_object_without_duplicate_keys_other_media_types_or_a_query(inspect_bar):
    refused = (400, {"code": "invalid_detail_request"})
    assert inspect_bar()[0] == 200
    # Both copies are valid levels, so only the duplicate itself can be refused.
    assert inspect_bar(edit=lambda text: text.replace('"stop": "3050"', '"stop": "3049", "stop": "3050"')) == refused
    for media in ("text/plain", "application/x-www-form-urlencoded", None):
        assert inspect_bar(change={"Content-Type": media}) == refused
    assert inspect_bar(query="?index=10") == refused
    # Nesting past the parser's recursion limit is a malformed request, not a server error.
    assert inspect_bar(edit=lambda _: "[" * 100000) == refused


def test_a_negative_bar_index_is_stale_and_never_wraps_to_the_last_bar(inspect_bar):
    ts, open_, high, low, close, volume = J10_ROWS[-1].split(",")
    # The replay's last bar: its full range in the first half hour, then a rise to its close.
    last = HEADER + f"{ts},{open_},{high},{low},{open_},{volume}\n"
    last += f"{int(ts) + 1800000},{open_},{close},{open_},{close},0\n"
    levels = {"stop": "1800", "take_profit": "1950"}
    assert inspect_bar(index=len(J10_ROWS) - 1, csv=last, **levels)[1]["first"] == "take_profit"
    status, body = inspect_bar(index=-1, csv=last, **levels)
    assert status == 200 and body["unavailable"]["code"] == "stale_scenario" and "first" not in body


@pytest.mark.parametrize("inspect_bar", [6], indirect=True)
def test_a_bar_index_counts_from_the_first_traded_bar_after_the_history(inspect_bar):
    # The run first ticked on bar 6, so bars 0 to 5 are history and bar 4 of the replay is the dataset's bar 10.
    status, row = inspect_bar(index=4)
    assert status == 200 and row["status"] == "inspected" and row["first"] == "take_profit"
    assert (row["index"], row["bar_ts_ms"], row["child_ts_ms"]) == (4, TS, TS)


def test_a_child_count_that_splits_minutes_is_refused(inspect_bar):
    # Eight candles split the hour into whole 450,000 ms steps, but each is 7.5 minutes, not a whole number.
    step = 3600000 // 8
    prices = ["3061.52,3067.64,3051,3063"] + ["3063,3064,3020,3063"] * 6 + ["3063,3064,3009.57,3015.60"]
    csv = HEADER + "".join(f"{TS + step * i},{p},75\n" for i, p in enumerate(prices))
    status, body = inspect_bar(csv=csv)
    assert status == 200 and body["unavailable"]["code"] == "invalid_detail" and "first" not in body


def test_the_candle_refusal_names_the_count_and_number_limits(inspect_bar):
    # A 13-digit volume breaks the number format, so the reason must name that format, not only the bar's totals.
    status, body = inspect_bar(csv=PROFIT.replace(",300\n", ",1000000000000\n", 1))
    assert status == 200 and body["unavailable"]["code"] == "invalid_detail" and "first" not in body
    message = body["unavailable"]["message"]
    assert "2 to 1,440 candles" in message and "12 digits before the decimal point and 18 after" in message


def test_1440_one_minute_volumes_at_the_precision_limit_sum_exactly():
    # Thirty significant digits each. Their exact sum needs 34, more than Decimal's default 28.
    volumes = ["999999999999.999999999999999999"] * 1439 + ["999999999999.999999999999999998"]
    csv = HEADER + "".join(f"{60000 * i},1,1,1,1,{v}\n" for i, v in enumerate(volumes))
    day = TF_MS["1d"]
    one = Decimal(1)
    exact = Candle(0, one, one, one, one, Decimal("1439999999999999.999999999999998559"))
    assert len(_children(exact, day, csv)) == 1440
    for wrong in ("1439999999999999.999999999999998558", "1439999999999999.999999999999998560"):
        assert _children(Candle(0, one, one, one, one, Decimal(wrong)), day, csv) == []


def test_holdout_lock_blocks_inspection_without_writes(home, inspect_bar):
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
    status, body = inspect_bar()
    assert status == 200 and body["unavailable"]["code"] == "holdout_locked" and "first" not in body
    assert before == _tree(home)


@pytest.mark.parametrize(
    "change, detail",
    [
        ({"Cookie": None}, "session required"),
        ({"Cookie": "krellbot_session=invented"}, "csrf required"),
        ({"X-Krellbot-CSRF": "wrong"}, "csrf required"),
        ({"Origin": None}, "origin not loopback"),
        ({"Origin": "http://evil.example"}, "origin not loopback"),
        ({"Origin": f"http://127.0.0.1:{TEST_PORT + 1}"}, "origin not loopback"),
        ({"Host": None}, "loopback only"),
        ({"Host": "evil.example"}, "loopback only"),
    ],
)
def test_inspection_keeps_the_loopback_session_origin_host_and_csrf_gate(home, inspect_bar, change, detail):
    before = _tree(home)
    assert inspect_bar(change=change) == (403, {"detail": detail})
    assert before == _tree(home)
