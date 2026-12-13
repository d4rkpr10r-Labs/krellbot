"""Measure frozen paper entry through authenticated routes, never an exchange."""

import json

from krellbot.application.live_gate import engage_kill, kill_state
from tests.test_markets_read_api import PAPER, call
from tests.test_prediction_market_workflow import command, config


def probe_frozen_entry(workstation, home, provider):
    app, headers, venues = workstation
    engage_kill(home, reason="synthetic entry probe", now=venues.ms // 1000)
    run = config(provider)
    status, _, response = call(app, PAPER + "arm", headers, method="POST", body=json.dumps(run).encode())
    if status == 200:
        command(app, headers, "tick", run_id=run["run_id"], request_id="frozen-probe")
    read_status, _, body = call(app, PAPER + "runs", headers)
    assert read_status == 200
    runs = body["runs"]
    assert len(runs) <= 1
    account = runs[0]["account"] if runs else {}
    decision = runs[0].get("last_decision") if runs else None
    return {
        "frozen": kill_state(home).engaged,
        "arm_status": status,
        "arm_response": response,
        "armed": bool(runs),
        "fills": [fill for order in account.get("orders", []) for fill in order["fills"]],
        "cash": account.get("cash"),
        "intent": (decision or {}).get("intent"),
    }
