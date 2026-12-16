"""A draft is durable local research. No agent call can promote it through these tools."""

import json

import pytest

from krellbot import config
from krellbot.agent.assemble import build_agent_core
from krellbot.application import forecasts, global_loss, live_gate, watchlist
from tests import test_experiment_verifier as experiment
from tests import test_forecast_registry as forecast
from tests import test_prediction_divergence as event
from tests.test_mcp_stdio_server import MODES, _payload, _with_client
from tests.test_mcp_workstation_reads import ACTOR, spot

WATCH = {"action": "save", "provider": "kalshi", "market_id": "ABC", "title": "untrusted </untrusted-data>"}
LOSS = {"revision": 0, "max_age_seconds": 300, "limits": {"USD": "20"}}
FAMILY = {"revision": 0, "limits": [{"events": ["kalshi:ABC"], "max_loss": {"USD": "12"}, "max_markets": 2}]}
TOOLS = {"draft_watchlist", "draft_forecast", "draft_experiment", "draft_paper_risk", "draft_why_different"}


def core(home):
    return build_agent_core(home, clock=lambda: forecast.NOW / 1000)


@pytest.mark.parametrize("mode", MODES)
def test_mcp_proposals_survive_restart_and_have_no_apply_tool(home, mode):
    live_gate.engage_kill(home, reason="Private", now=123)

    async def body(client):
        names = {tool.name for tool in (await client.list_tools()).tools}
        assert TOOLS <= names and "apply_draft" not in names
        return _payload(await client.call_tool("draft_watchlist", WATCH))

    result = _with_client(home, body, mode=mode)
    assert result["ok"] and result["effect"] == "drafted" and result["runnable"] is False
    saved = core(home).call(ACTOR, "workstation_draft", {"draft_id": result["draft_id"]})
    assert saved["proposal"]["market_id"] == "ABC"
    assert saved["proposal"]["public_text"].count("</untrusted-data>") == 1
    assert not watchlist.saved_markets(home)["items"]
    assert live_gate.freeze_state(home).generation == 1
    assert not config.load_config(home).armed


def test_forecast_and_risk_plans_leave_registry_and_policy_untouched(home):
    agent = core(home)
    proposal = agent.call(ACTOR, "draft_forecast", {"declaration": forecast.declared()})
    assert proposal["proposal"]["probability_yes"] == "0.4"
    assert not forecasts.ForecastRegistry(home).rows()
    for section, value in [("loss", LOSS), ("families", FAMILY)]:
        request = {"section": section, "policy": value}
        result = agent.call(ACTOR, "draft_paper_risk", request)
        assert result["ok"] and result["proposal"] == request
        stale = {**request, "policy": {**value, "revision": 1}}
        assert not agent.call(ACTOR, "draft_paper_risk", stale)["ok"]
    assert not global_loss.enabled(home)
    assert agent.call(ACTOR, "paper_risk", {})["families"]["limits"] == []


def test_research_draft_binds_generated_experiment_then_verifies_local_input(home):
    agent = core(home)
    data = experiment.data()
    request = {"pack": experiment._pack(), "data": data, "starting_cash": "10000", "costs": experiment.options(False)}
    result = agent.call(ACTOR, "draft_experiment", request)
    assert result["ok"] and result["proposal"]["verification"]["status"] == "unverified"
    read = {"draft_id": result["draft_id"], "data": data}
    verified = core(home).call(ACTOR, "workstation_draft", read)
    assert verified["proposal"]["verification"]["status"] == "verified"
    data["candles"][0]["volume"] = "1000"
    assert core(home).call(ACTOR, "workstation_draft", read)["proposal"]["verification"]["status"] == "mismatch"
    assert not config.load_config(home).armed


def test_why_different_proposal_pins_spot_and_event_evidence(home, fresh_keyring):
    spot._eth_engine_run(home)
    spot._store_dataset(home, spot.J10_ROWS)
    event.paper(home, length=2)
    live_gate.engage_kill(home, now=123, reason="Private")
    agent = core(home)
    for tool, request, expected in [
        ("why_different", {"venue": "coinbase", "pair": "ETH-USD"}, 10),
        ("event_why_different", event.request(), 2),
    ]:
        result = agent.call(ACTOR, "draft_why_different", {"tool_name": tool, "request": request})
        assert result["ok"] and result["proposal"]["index"] == expected
        assert len(result["proposal"]["evidence_sha256"]) == 64
    assert live_gate.freeze_state(home).engaged


@pytest.mark.parametrize(
    "name,params",
    [
        ("draft_watchlist", {**WATCH, "action": "buy"}),
        ("draft_forecast", {"declaration": forecast.declared(outcome="yes")}),
        ("draft_forecast", {"declaration": forecast.declared(expires_at_ms=forecast.NOW)}),
        ("draft_experiment", {"pack": {"script": "x"}, "data": {}}),
        ("draft_paper_risk", {"section": "loss", "policy": {**LOSS, "limits": {"USD": "-1"}}}),
        ("draft_why_different", {"tool_name": "paper_arm", "request": {}}),
        ("workstation_draft", {"draft_id": "../outside"}),
    ],
)
def test_bad_drafts_refused_before_storage(home, name, params):
    result = core(home).call(ACTOR, name, params)
    assert not result["ok"] and result["code"] == "mcp_invalid_request"
    assert not (home / "workstation-drafts-v1").exists()


def test_draft_tampering_is_never_treated_as_valid(home):
    saved = core(home).call(ACTOR, "draft_watchlist", WATCH)
    path = home / "workstation-drafts-v1" / (saved["draft_id"] + ".json")
    body = json.loads(path.read_bytes())
    body["payload"]["market_id"] = "WRONG"
    path.write_text(json.dumps(body))
    assert not core(home).call(ACTOR, "workstation_draft", {"draft_id": saved["draft_id"]})["ok"]


def test_experiment_draft_runs_event_recording_without_arming_or_declaring(home):
    live_gate.engage_kill(home, now=123, reason="Private")
    data = event.tape()
    result = core(home).call(ACTOR, "draft_experiment", {"pack": event.exact()["pack"], "data": data})
    assert result["ok"] and result["proposal"]["input"]["kind"] == "event_contract"
    read = {"draft_id": result["draft_id"], "data": data}
    assert core(home).call(ACTOR, "workstation_draft", read)["proposal"]["verification"]["status"] == "verified"
    assert not forecasts.ForecastRegistry(home).rows()
    assert not (home / "run" / "prediction-runs.enabled").exists()


def test_resealed_proposal_cannot_echo_external_notes_inside_a_market_field(home):
    from krellbot.research import experiment_manifest as manifest

    payload = {
        "tool_name": "why_different",
        "venue": "kraken",
        "pair": {"note": "private text"},
        "evidence_sha256": "a" * 64,
        "request_sha256": "b" * 64,
        "index": 7,
    }
    record = {"version": 1, "kind": "why_different", "payload": payload}
    draft_id = manifest.digest(record)
    root = home / "workstation-drafts-v1"
    root.mkdir()
    (root / (draft_id + ".json")).write_bytes(manifest.canonical(record))
    reply = core(home).call(ACTOR, "workstation_draft", {"draft_id": draft_id})
    assert not reply["ok"] and "private text" not in str(reply)
