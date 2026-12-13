"""Watch exports must respect the same local family holdout as attached studies."""

import json

import pytest

from krellbot.application import watch_recording
from krellbot.application.forecast_split import FrozenSplit
from tests import test_prediction_run_recovery as recovery
from tests.test_event_family_risk import limit
from tests.test_study_guardrails import _freeze, _link
from tests.test_watch_recording import KEY, NOW, _build_app, add, pin, request, save, session

fixture = recovery.fixture


def start(home):
    save(home)
    for at in (NOW, NOW + 15_000):
        add(home, at, edit=lambda data: data["observations"][0]["market"].update(event_ticker="QUESTION"))
    app = _build_app(home)
    auth = session(app)
    proof = pin(json.loads(request(app, auth, KEY)[2]))
    return app, auth, proof


@pytest.mark.parametrize("when", ["sibling", "earlier", "current", "bridge"])
def test_preview_and_prior_download_pin_cannot_reveal_a_withheld_relative(tmp_path, fixture, when):
    app, auth, proof = start(tmp_path)
    if when == "earlier":
        _link(tmp_path, limit("kalshi:HELD", "kalshi:QUESTION"))
    if when == "bridge":
        _link(tmp_path, limit("kalshi:HELD", "kalshi:LINK"))
    digest = _freeze(tmp_path, fixture, "QUESTION" if when == "sibling" else "HELD")
    if when == "earlier":
        _link(tmp_path)
    if when == "current":
        assert request(app, auth, proof)[0] == 200
        _link(tmp_path, limit("kalshi:HELD", "kalshi:QUESTION"))
    if when == "bridge":
        _link(tmp_path, limit("kalshi:LINK", "kalshi:QUESTION"))
    for body in (KEY, proof):
        status, _, reply, _ = request(app, auth, body)
        assert status == 409 and json.loads(reply) == {"status": "unavailable"}
    FrozenSplit(tmp_path).reveal(digest)
    assert request(app, auth, proof)[0] == 200


def test_a_new_lock_during_file_preparation_prevents_release(tmp_path, fixture, monkeypatch):
    app, auth, proof = start(tmp_path)
    check = watch_recording.recording_preview

    def seal(raw):
        result = check(raw)
        _freeze(tmp_path, fixture, "QUESTION")
        return result

    monkeypatch.setattr(watch_recording, "recording_preview", seal)
    assert request(app, auth, proof)[0] == 409
