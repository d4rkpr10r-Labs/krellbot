"""Diagnosis may inspect one bar of each stop rule without changing the experiment."""

import pytest

from tests.test_paper_vs_replay_attribution import (
    J10_BARS,
    J10_ROWS,
    _build_app,
    _eth_engine_run,
    _get,
    _session,
    _store_dataset,
    _tree,
)
from tests.test_spot_stop_variants import URL

pytestmark = pytest.mark.usefixtures("fresh_keyring")


def test_eth_gap_input_has_distinct_versioned_stops_and_the_original_replay_is_unchanged(home):
    _eth_engine_run(home)
    _store_dataset(home, J10_ROWS)
    app = _build_app(home)
    session = _session(app)
    before = _tree(home)
    comparison = "/api/v1/paper/replay-compare?venue=coinbase&pair=ETH-USD&start=first"
    original = _get(app, comparison, session=session)[1]
    divergence = original["comparison"]["first_divergence"]
    assert divergence["index"] == 10
    for model in ("static_v1", "ratcheted_v1"):
        status, summary = _get(app, URL + model, session=session)
        assert status == 200
        status, result = _get(app, URL + model + f"&selected_ms={divergence['bar_ts']}", session=session)
        assert status == 200
        selected = result.pop("selected")
        assert result == summary
        assert selected["bar_ts"] == J10_BARS[10] and selected["index"] == 10
        assert selected["position_before"] == "long"
        if model == "static_v1":
            assert not selected["fills"]
            assert selected["position_after"] == "long"
            assert selected["stop_after"] == "2963.885000000000210"
            assert result["first_stop"]["index"] == 11
        else:
            (fill,) = selected["fills"]
            assert fill["kind"] == "stop" and fill["price"] == result["first_stop"]["price"]
            assert selected["stop_before"] == result["first_stop"]["trigger"] == "3403.11301269531268"
            assert selected["position_after"] == "flat" and selected["stop_after"] is None
    assert _get(app, comparison, session=session)[1] == original
    assert before == _tree(home)


def test_unavailable_or_malformed_timestamp_never_substitutes_another_bar(home):
    _eth_engine_run(home)
    _store_dataset(home, J10_ROWS)
    app = _build_app(home)
    session = _session(app)
    url = URL + "static_v1&selected_ms="
    assert _get(app, url + str(J10_BARS[4]), session=None)[0] == 403
    for bad in ("", "1&selected_ms=2", "-1", "3.5", "1" * 17, "3&x=1"):
        assert _get(app, url + bad, session=session)[0] == 400
    assert _get(app, url.replace("stop-variant", "bar-sensitivity") + "1", session=session)[0] == 400
    status, missing = _get(app, url + str(J10_BARS[0] + 1), session=session)
    assert status == 200 and missing["status"] == "unavailable" and "pnl" not in missing
    assert missing["unavailable"]["code"] == "selected_bar_unavailable"
    status, entry = _get(app, url + str(J10_BARS[4]), session=session)
    assert status == 200
    assert entry["selected"]["queued"] == "buy" and not entry["selected"]["fills"]
    assert entry["selected"]["stop_after"] is None
    status, buy = _get(app, url + str(J10_BARS[5]), session=session)
    assert status == 200 and buy["selected"]["fills"][0]["kind"] == "buy"
    assert buy["selected"]["stop_before"] is None
