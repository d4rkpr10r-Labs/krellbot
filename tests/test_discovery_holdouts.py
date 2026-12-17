"""A feed selection binds the books, never the receiving home's permission to simulate."""

import pytest

from krellbot.application.forecast_split import FrozenSplit
from tests import test_prediction_run_recovery as recovery
from tests.test_event_family_risk import limit
from tests.test_markets_read_api import call
from tests.test_prediction_discovery import BASE, post, read_pair
from tests.test_study_guardrails import _freeze, _link

fixture = recovery.fixture


@pytest.mark.parametrize("state", ["sibling", "linked"])
def test_a_fresh_pin_cannot_authorize_a_trial_during_a_family_holdout(tmp_path, fixture, state):
    app, headers = read_pair(tmp_path)
    (original,) = call(app, BASE, headers)[2]["items"]
    pin = original["trial"]
    assert pin and post(app, headers, pin)[0] == 200
    digest = _freeze(tmp_path, fixture, "KXTEST-26DEC" if state == "sibling" else "OTHER-FAMILY")
    if state == "linked":
        assert post(app, headers, pin)[0] == 200
        _link(tmp_path, limit("kalshi:OTHER-FAMILY", "kalshi:KXTEST-26DEC"))
    status, cache, denied = post(app, headers, pin)
    assert status == 409 and cache["cache-control"] == "no-store"
    assert denied == {"code": "discovery_unavailable"}
    (masked,) = call(app, BASE, headers)[2]["items"]
    assert masked == {**original, "trial": None, "reason": "trial_unavailable"}
    FrozenSplit(tmp_path).reveal(digest)
    assert post(app, headers, pin)[0] == 200


def test_new_feed_does_not_offer_a_trial_until_eligibility_is_known(tmp_path, fixture):
    app, headers = read_pair(tmp_path)
    _freeze(tmp_path, fixture, "KXTEST-26DEC")
    (item,) = call(app, BASE, headers)[2]["items"]
    assert item["trial"] is None and item["reason"] == "trial_unavailable"
    assert item["matches"] and item["midpoint"] == "0.29"


def test_unknown_holdout_state_cannot_release_trial_evidence(tmp_path, fixture):
    import sqlite3
    from contextlib import closing

    app, headers = read_pair(tmp_path)
    (original,) = call(app, BASE, headers)[2]["items"]
    _freeze(tmp_path, fixture, "OTHER-FAMILY")
    with closing(sqlite3.connect(tmp_path / "ops.sqlite")) as db, db:
        db.execute("UPDATE forecast_holdout_v1 SET payload='private-unreadable'")
    (masked,) = call(app, BASE, headers)[2]["items"]
    assert masked == {**original, "trial": None, "reason": "trial_unavailable"}
    status, _, reply = post(app, headers, original["trial"])
    assert status == 409 and reply == {"code": "discovery_unavailable"}
