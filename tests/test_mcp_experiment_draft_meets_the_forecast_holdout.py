"""The MCP experiment draft refuses what Research's Export refuses, for the reason each case names."""

import json

import pytest

from krellbot.agent.actors import Actor
from krellbot.agent.assemble import build_agent_core
from krellbot.application import experiment_export
from krellbot.application.forecast_split import FrozenSplit
from tests.test_experiment_api import SPOT, _files, post, workstation
from tests.test_experiment_verifier import candles
from tests.test_forecast_split import damage
from tests.test_mcp_drafts_match_the_workstation_routes import EXPORT_REFUSALS
from tests.test_prediction_run_recovery import fixture as recovery_fixture
from tests.test_replay_refuses_a_withheld_market import FILES, UNAVAILABLE, WAYS, WITHHELD, ledgers, seal, withhold
from tests.test_research_trace_fills import _pack

fixture = recovery_fixture
CURSOR = Actor.mcp("Cursor")


def draft(home, fields):
    return build_agent_core(home).call(CURSOR, "draft_experiment", fields)


def refused_alike(home, fields, message):
    """The draft and the Export route refuse ``fields`` with one code and ``message``."""
    app, headers = workstation(home)
    status, _, answer = post(app, headers, "export", fields)
    assert (status, answer) == (409, {"error": {"code": "experiment_refused", "message": message}})
    made = draft(home, fields)
    assert (made["ok"], made["code"], made["message"]) == (False, "experiment_refused", message)


@pytest.mark.parametrize("way", WAYS)
def test_a_sealed_split_refuses_an_event_draft_of_a_withheld_market_as_export_does(tmp_path, fixture, monkeypatch, way):
    _, clock, client, _ = fixture
    digest = withhold(tmp_path, client, clock, way)
    made = ledgers(monkeypatch)

    refused_alike(tmp_path, FILES, f"{WITHHELD[2].rstrip('.')}, so no draft was made.")

    assert made == []
    FrozenSplit(tmp_path).reveal(digest)
    assert draft(tmp_path, FILES)["ok"] is True


def test_an_event_draft_is_refused_only_while_a_sealed_split_withholds_it_or_cannot_be_read(tmp_path, fixture):
    _, clock, client, _ = fixture
    plain = draft(tmp_path / "plain", FILES)
    # A sealed split that withholds another market changes nothing.
    seal(tmp_path, client, clock, market="TEST", event="TEST")
    assert draft(tmp_path, FILES) == plain and plain["ok"] is True
    damage(tmp_path, "UPDATE forecast_holdout_v1 SET digest='0'")
    refused_alike(tmp_path, FILES, f"{UNAVAILABLE[2].rstrip('.')}, so no draft was made.")


# The route's code for each refusal when both files are within their real limits.
CODES = {
    "a spot pack as an event": "invalid_experiment",
    "a prediction pack as spot": "invalid_experiment",
    "a fee with a fraction": "invalid_experiment",
    "a candle whose high is below its low": "invalid_experiment",
    "a lone surrogate": "invalid_request",
}


@pytest.mark.parametrize("name", list(CODES))
def test_an_experiment_draft_within_the_size_limits_is_refused_for_its_own_fault(tmp_path, name):
    fields = EXPORT_REFUSALS[name]
    app, headers = workstation(tmp_path)

    made = draft(tmp_path, fields)

    _, _, answer = post(app, headers, "export", fields)
    assert made["ok"] is False and made["code"] == answer["error"]["code"] == CODES[name]
    if CODES[name] != "invalid_request":
        assert made["message"] == answer["error"]["message"]
    assert "inconsistent" not in made["message"] and all(name.startswith("journal/") for name in _files(tmp_path))


@pytest.mark.parametrize(("field", "past"), [("data", 0), ("data", 1), ("pack", 1)])
def test_an_experiment_draft_is_too_large_only_past_a_files_own_limit(tmp_path, monkeypatch, field, past):
    fields = {"source": "spot", "pack": json.dumps(_pack()), "data": json.dumps(candles()), **SPOT}
    monkeypatch.setitem(experiment_export.LIMITS, field, len(fields[field]) - past)

    made = draft(tmp_path, fields)

    assert (made["ok"], made.get("code")) == ((False, "too_large") if past else (True, None))
