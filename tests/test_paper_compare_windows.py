"""Full-interval comparison, exact paging and the legacy latest-bar contract."""

from pathlib import Path

import pytest

from tests.test_ns06_api import _build_app
from tests.test_paper_vs_replay_attribution import (
    HOUR_MS,
    J10_BARS,
    J10_ROWS,
    _arm_eth,
    _eth_engine_run,
    _get,
    _journal,
    _session,
    _store_dataset,
    _tick,
    _tree,
)

pytestmark = pytest.mark.usefixtures("fresh_keyring")

URL = "/api/v1/paper/replay-compare?venue=coinbase&pair=ETH-USD"


def test_divergence_precedes_the_latest_thousand_and_survives_paging(home: Path) -> None:
    arm = _eth_engine_run(home)
    tail = [J10_BARS[-1] + HOUR_MS * i for i in range(1, 1005)]
    _store_dataset(home, J10_ROWS + [f"{ts},2200,2200,2200,2200,10" for ts in tail])
    _journal(home, {**_tick(arm, 23, "flat"), "bar_ts": tail[-1]})
    app = _build_app(home)
    session = _session(app)
    before = _tree(home)
    status, latest = _get(app, URL, session=session)
    assert status == 200 and len(latest["bars"]) == 1000
    assert latest["bars"][0]["bar_ts"] > J10_BARS[10]
    status, window = _get(app, URL + "&start=first&limit=7", session=session)
    assert status == 200
    focus = window["comparison"]["first_divergence"]
    assert focus == {
        "index": 10,
        "bar_ts": J10_BARS[10],
        "class": "decision_differs",
        "reason_code": "positions_differ",
    }
    assert [bar["bar_ts"] for bar in window["bars"]] == J10_BARS[7:14]
    assert window["comparison"]["page"] == {"start": 7, "limit": 7, "previous": 0, "next": 14}
    assert window["counts"] == latest["counts"]
    assert window["bars_omitted"] == 1021
    for start, stop in ((0, 7), (14, 21), (1025, 1028), (3020, 1028)):
        status, body = _get(app, URL + f"&start={start}&limit=7", session=session)
        assert status == 200
        assert body["comparison"]["first_divergence"] == focus
        assert [row["bar_ts"] for row in body["bars"]] == (J10_BARS + tail)[start:stop]
    assert _tree(home) == before


def test_unknown_is_distinct_from_an_observed_divergence(home: Path) -> None:
    arm = _arm_eth(home)
    _journal(home, _tick(arm, 0, "warmup"), _tick(arm, 0, "warmup"), _tick(arm, 1, "warmup"))
    _store_dataset(home, J10_ROWS)
    app = _build_app(home)
    status, body = _get(app, URL + "&limit=1", session=_session(app))
    assert status == 200
    assert body["comparison"]["first_divergence"] is None
    assert body["comparison"]["first_unknown"]["index"] == 0
    assert body["bars"][0]["class"] == "unknown"


@pytest.mark.parametrize(
    "query", ["start=-1", "start=0&start=1", "limit=0", "limit=1001", "limit=", "start=" + "1" * 21]
)
def test_bad_comparison_page_refused_before_looking_up_arm(home: Path, query: str) -> None:
    app = _build_app(home)
    status, body = _get(app, URL + "&" + query, session=_session(app))
    assert status == 400 and body["code"] == "invalid_comparison_page"
