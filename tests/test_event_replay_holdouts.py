"""A sealed event must stay unavailable across replay, reruns and portable experiments."""

import json

import pytest

from krellbot.application.forecast_split import FrozenSplit
from krellbot.predictions.replay import replay
from tests import test_prediction_run_recovery as recovery
from tests.test_event_family_risk import limit
from tests.test_experiment_api import send
from tests.test_markets_read_api import call, session
from tests.test_ns06_api import _build_app
from tests.test_prediction_exact_replay import exact, tape
from tests.test_prediction_record_replay import PATH
from tests.test_study_guardrails import _freeze, _link

fixture = recovery.fixture
FAMILY = "KXTEST-26DEC"


def _rerun():
    pinned = replay(tape(), exact())
    return {
        "recording_sha256": pinned["sha256"],
        "comparison": {"scenario_sha256": pinned["evidence"]["scenario_sha256"], "rerun_index": 2},
    }


@pytest.mark.parametrize("mode", ["direct", "import", "rerun"])
def test_prior_recording_cannot_replay_or_rerun_a_sealed_sibling(tmp_path, fixture, mode):
    app = _build_app(tmp_path)
    auth = session(app)
    url = PATH
    options = {"strategy": exact(), **(_rerun() if mode == "rerun" else {})}
    if mode == "import":
        url += "/import"
        raw = json.dumps(options).encode() + b"\n" + json.dumps(tape()).encode()
    else:
        raw = json.dumps({**options, "recording": tape()}).encode()
    status, _, before = call(app, url, auth, "POST", raw)
    assert status == 200
    digest = _freeze(tmp_path, fixture, FAMILY)
    status, headers, blocked = call(app, url, auth, "POST", raw)
    assert status == 409 and headers["cache-control"] == "no-store"
    assert blocked == {
        "error": {"code": "holdout_refused", "message": "The local forecast holdout blocks this replay."}
    }
    FrozenSplit(tmp_path).reveal(digest)
    assert call(app, url, auth, "POST", raw)[2] == before


@pytest.mark.parametrize("action", ["export", "verify"])
def test_receiving_family_policy_blocks_an_attached_event_experiment(tmp_path, fixture, action):
    producer = _build_app(tmp_path / "other")
    pair = {"pack": json.dumps(exact()["pack"]), "data": json.dumps(tape())}
    raw = send(producer, session(producer), "export", **pair, execution=None)[2]["document"]
    app = _build_app(tmp_path)
    auth = session(app)
    payload = {"execution": None} if action == "export" else {"document": raw}
    _link(tmp_path, limit("kalshi:HELD", "kalshi:BRIDGE"))
    digest = _freeze(tmp_path, fixture, "HELD")
    assert send(app, auth, action, **pair, **payload)[0] == 200  # Unrelated event.
    _link(tmp_path, limit("kalshi:BRIDGE", f"kalshi:{FAMILY}"))
    assert send(app, auth, "inspect", document=raw)[2]["status"] == "draft"
    status, headers, blocked = send(app, auth, action, **pair, **payload)
    assert status == 409 and headers["cache-control"] == "no-store"
    assert blocked == {"code": "holdout_refused"}
    FrozenSplit(tmp_path).reveal(digest)
    assert send(app, auth, "verify", **pair, document=raw)[2]["status"] == "verified"


def test_refusal_precedes_private_ledger_creation(tmp_path, fixture, monkeypatch):
    _freeze(tmp_path, fixture, FAMILY)
    monkeypatch.setattr("krellbot.predictions.replay.PrivateReplay", lambda *a, **k: pytest.fail("simulated"))
    with pytest.raises(ValueError, match="holdout"):
        replay(tape(), exact(), home=tmp_path)


@pytest.mark.parametrize("selected", [False, True])
def test_a_split_frozen_during_simulation_withholds_even_the_last_selected_tick(tmp_path, fixture, selected):
    options = _rerun() if selected else {}

    def freeze_at_settlement(at, decision, account):
        if decision["status"] == "settled":
            _freeze(tmp_path, fixture, FAMILY)

    with pytest.raises(ValueError, match="holdout"):
        replay(tape(), exact(), home=tmp_path, _step=freeze_at_settlement, **options)


def test_a_split_frozen_during_scoring_also_blocks_an_all_skip_study(tmp_path, fixture, monkeypatch):
    from krellbot.application import cross_market_study
    from tests.test_cross_market_study import case

    item = case()
    item["recording"]["observations"][1]["book"] = None
    score = cross_market_study._scores
    sealed = False

    def seal_once(rows):
        nonlocal sealed
        if not sealed:
            _freeze(tmp_path, fixture, "KXBTC")
            sealed = True
        return score(rows)

    monkeypatch.setattr(cross_market_study, "_scores", seal_once)
    with pytest.raises(ValueError):
        cross_market_study.study(tmp_path, [item])
    assert sealed


def test_unreadable_seal_returns_the_same_nonidentifying_refusal(tmp_path, fixture):
    import sqlite3
    from contextlib import closing

    app = _build_app(tmp_path)
    auth = session(app)
    _freeze(tmp_path, fixture, FAMILY)
    raw = json.dumps({"strategy": exact(), "recording": tape()}).encode()
    sealed = call(app, PATH, auth, "POST", raw)
    with closing(sqlite3.connect(tmp_path / "ops.sqlite")) as db, db:
        db.execute("UPDATE forecast_holdout_v1 SET payload='private-unreadable'")
    unavailable = call(app, PATH, auth, "POST", raw)
    assert unavailable[0] == sealed[0] == 409
    assert unavailable[2] == sealed[2]
    assert "private-unreadable" not in str(unavailable)
