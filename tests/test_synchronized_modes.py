"""Three clocks share a timestamp. Only a verified stored backtest can fill its row."""

from pathlib import Path

import pytest

from tests.test_ns06_jobs import _bootstrap_session, _build_app, _submit_job
from tests.test_paper_vs_replay_attribution import (
    J10_BARS,
    J10_ROWS,
    _catalog_dataset,
    _eth_engine_run,
    _get,
    _store_dataset,
    _tree,
)
from tests.test_research_run_identity import _wait_state

pytestmark = pytest.mark.usefixtures("fresh_keyring")
URL = "/api/v1/paper/replay-compare?venue=coinbase&pair=ETH-USD&start=first"


def _with_backtest(home):
    armed = _eth_engine_run(home)
    _catalog_dataset(home, J10_ROWS, "j10-eth")
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    status, job = _submit_job(
        app, csrf, session, {"kind": "research.backtest", "pack_path": armed.pack_path, "dataset_id": "j10-eth"}
    )
    assert status in (200, 201, 202)
    _wait_state(app, csrf, session, job["id"], "succeeded", timeout=30)
    return app, session, job["id"]


def test_same_timestamp_for_paper_replay_and_stored_backtest(home: Path) -> None:
    app, session, job = _with_backtest(home)
    before = _tree(home)
    status, body = _get(app, URL, session=session)
    assert status == 200
    original = app.state.krellbot.jobs.result_for(job)
    index = body["comparison"]["first_divergence"]["index"]
    bar = body["bars"][index]
    saved = bar["backtest"]
    assert bar["bar_ts"] == saved["bar_ts"] == original["trace"][index]["bar_ts"] == J10_BARS[10]
    assert saved["signal"] == original["trace"][index]["target"]["reason"]
    assert bar["paper"]["position"] == "flat" and bar["replay"]["position"] == "long"
    source = app.state.krellbot.jobs.fills_for(job)
    assert saved["fills"] == []
    assert body["bars"][5]["backtest"]["fills"][0]["qty"] == source[str(J10_BARS[5])][0]["qty"]
    assert body["bars"][11]["backtest"]["fills"][0]["is_stop"]
    assert before == _tree(home)


def test_missing_run_remains_unknown_instead_of_copying_replay(home):
    _eth_engine_run(home)
    _store_dataset(home, J10_ROWS)
    app = _build_app(home)
    _, session = _bootstrap_session(app)
    body = _get(app, URL, session=session)[1]
    assert body["research_run"] is None and all(row["backtest"] is None for row in body["bars"])


def test_receipt_mismatch_and_missing_legs_stay_unknown(home):
    app, session, job = _with_backtest(home)
    jobs = app.state.krellbot.jobs
    jobs._fills_path(job).unlink()
    bars = _get(app, URL, session=session)[1]["bars"]
    assert bars[5]["backtest"]["fills"] is None
    jobs._jobs[job].run["receipt_canonical_sha256"] = "0" * 64
    bars = _get(app, URL, session=session)[1]["bars"]
    assert all(bar["backtest"] is None for bar in bars)


def test_conflicting_trace_and_unexpected_leg_fields_are_not_displayed(home):
    app, session, job = _with_backtest(home)
    jobs = app.state.krellbot.jobs
    trace = jobs._jobs[job].result["trace"]
    trace[5]["input"]["close"] = 123
    trace[6]["target"]["reason"] = "/private/note"
    status, body = _get(app, URL, session=session)
    assert status == 200
    assert body["bars"][5]["backtest"] is None and body["bars"][6]["backtest"] is None
    assert "/private" not in str(body)
    trace[6]["bar_ts"] = trace[7]["bar_ts"]
    assert _get(app, URL, session=session)[1]["bars"][7]["backtest"] is None


def test_oversized_archived_values_never_break_other_comparison_rows(home):
    import json

    app, session, job = _with_backtest(home)
    jobs = app.state.krellbot.jobs
    path = jobs._fills_path(job)
    data = json.loads(path.read_text())
    data["fills"][str(J10_BARS[5])][0]["price"] = "1e999"
    path.write_text(json.dumps(data))
    jobs._jobs[job].result["trace"][4]["input"]["open"] = 10**400
    status, body = _get(app, URL, session=session)
    assert status == 200
    assert body["bars"][4]["backtest"] is None
    assert body["bars"][5]["backtest"]["fills"] is None
    assert body["bars"][11]["backtest"]["fills"][0]["is_stop"]
