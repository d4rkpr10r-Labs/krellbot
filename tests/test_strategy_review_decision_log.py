"""The local review log records operator choices without sending any paper commands."""

from pathlib import Path

import pytest

from krellbot import config
from tests.test_ns06_api import _post_json
from tests.test_ns06_jobs import _auth_headers
from tests.test_paper_vs_replay_attribution import _get, _tree
from tests.test_synchronized_modes import _with_backtest

pytestmark = pytest.mark.usefixtures("fresh_keyring")
URL = "/api/v1/paper/strategy-review"
GET = URL + "?venue=coinbase&pair=ETH-USD"


def test_session_origin_and_csrf_are_required_and_decisions_do_not_control_the_arm(home: Path):
    app, session, job = _with_backtest(home)
    state = app.state.krellbot
    before = _tree(home)
    assert _get(app, GET, session=None)[0] == 403
    assert _get(app, GET, session=session, origin="https://example.org")[0] == 403
    status, first = _get(app, GET, session=session)
    assert status == 200 and first["history"] == []
    assert _tree(home) == before
    assert first["run_id"] == state.jobs.run_for(job)["run"]["run_id"]
    assert first["expected"]["trade_count"] > 0
    assert first["observed"]["match"] == 23
    assert first["pack_sha256"] == state.jobs.run_for(job)["run"]["inputs"]["pack_sha256"]
    headers = _auth_headers(state.sessions[session], session)
    body = {"venue": "coinbase", "pair": "ETH-USD", "review_key": first["review_key"]}
    for decision in ("keep", "pause_entries", "retire"):
        request = {**body, "decision": decision, "reason": "Inspect the gap."}
        assert _post_json(app, URL, request, headers=_auth_headers("", session))[0] == 403
        assert _post_json(app, URL, request, headers=headers)[0] == 200
    history = _get(app, GET, session=session)[1]["history"]
    assert [item["decision"] for item in history] == ["keep", "pause_entries", "retire"]
    assert all(item["run_id"] == first["run_id"] and item["recorded_ms"] > 0 for item in history)
    assert all(item["reason"] == "Inspect the gap." for item in history)
    after = _tree(home)
    assert before.keys() <= after.keys()
    assert {Path(name).as_posix() for name in after if before.get(name) != after[name]} == {
        "strategy-reviews",
        "strategy-reviews/" + first["pack_sha256"],
        "strategy-reviews/" + first["pack_sha256"] + "/coinbase-ETH-USD.json",
    }


def test_changes_cannot_be_attributed_to_another_pack_or_rearmed_run(home: Path):
    app, session, _ = _with_backtest(home)
    first = _get(app, GET, session=session)[1]
    headers = _auth_headers(app.state.krellbot.sessions[session], session)
    body = {
        "venue": "coinbase",
        "pair": "ETH-USD",
        "review_key": first["review_key"],
        "decision": "keep",
        "reason": "Review.",
    }
    for bad in ({"decision": "arm"}, {"extra": "x"}, {"reason": ""}, {"reason": "x" * 601}, {"pair": "../file"}):
        assert _post_json(app, URL, {**body, **bad}, headers=headers)[0] == 400
    assert _post_json(app, URL, {**body, "review_key": "0" * 64}, headers=headers)[0] == 409
    settings = config.load_config(home)
    settings.armed[0].arm_id = "99"
    config.save_config(home, settings)
    assert _post_json(app, URL, body, headers=headers)[0] == 409
    Path(settings.armed[0].pack_path).write_text("{}")
    assert _get(app, GET, session=session)[0] == 409
    assert not (home / "strategy-reviews").exists()


def test_unverified_backtest_is_unknown_and_cannot_replace_the_prior_link(home: Path):
    app, session, job = _with_backtest(home)
    first = _get(app, GET, session=session)[1]
    state = app.state.krellbot
    state.jobs._jobs[job].result["legacy_receipt"]["metrics"]["trade_count"] += 1
    current = _get(app, GET, session=session)[1]
    assert current["expected"] is current["run_id"] is None
    assert current["review_key"] != first["review_key"]
    assert current["observed"] == first["observed"]
    status, _, _, _ = _post_json(
        app,
        URL,
        {
            "venue": "coinbase",
            "pair": "ETH-USD",
            "review_key": first["review_key"],
            "decision": "retire",
            "reason": "Only the original.",
        },
        headers=_auth_headers(state.sessions[session], session),
    )
    assert status == 409
    assert not (home / "strategy-reviews").exists()


def test_busy_and_damaged_reviews_are_never_overwritten(home: Path):
    from krellbot.run.lock import TickLock

    app, session, _ = _with_backtest(home)
    first = _get(app, GET, session=session)[1]
    headers = _auth_headers(app.state.krellbot.sessions[session], session)
    data = {
        "venue": "coinbase",
        "pair": "ETH-USD",
        "review_key": first["review_key"],
        "decision": "pause_entries",
        "reason": "Operator note.",
    }
    with TickLock(home, "coinbase") as held:
        assert held and _post_json(app, URL, data, headers=headers)[0] == 409
    assert not (home / "strategy-reviews").exists()
    assert _post_json(app, URL, data, headers=headers)[0] == 200
    path = next((home / "strategy-reviews").glob("*/*.json"))
    path.write_bytes(b"bad file")
    status, _, response, _ = _post_json(app, URL, data, headers=headers)
    assert status == 500 and str(home).encode() not in response and b"Operator note." not in response
    assert path.read_bytes() == b"bad file"
