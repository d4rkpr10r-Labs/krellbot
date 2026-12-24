"""The history panel's example answers are exactly what the workstation answers, so the page cannot drift.

When an answer changes on purpose, write the file again from `answers` with the same fixtures:
``json.dumps(found, indent=2, sort_keys=True) + "\\n"``.
"""

import json
from pathlib import Path

from tests import test_historical_forecasts as histories
from tests.test_forecast_history_assessment import ROUTE, post
from tests.test_historical_forecasts import LATER, forecast, history, renamed, sample, unread

workstation = histories.workstation
readings = histories.readings
EXAMPLES = Path(__file__).parents[1] / "frontend/src/features/markets/historyExamples.json"
PROBABILITIES = ("0.05", "0.15", "0.35", "0.5", "0.62", "0.8", "0.93")


def result(i, probability):
    """YES about as often as the forecast says, from the row number alone."""
    return "yes" if i * 37 % 100 < float(probability) * 100 else "no"


def meets_every_floor(readings):
    """104 scored forecasts, 84 with a midpoint in 32 event groups, and one skipped, one pending and one void."""
    rows = []
    for i in range(84):
        reading = renamed(readings["kalshi"], f"KX-P{i}")
        event = f"KXEV{i % 32}-26DEC"
        reading["observations"][0]["market"]["event_ticker"] = event
        p = PROBABILITIES[i % len(PROBABILITIES)]
        rows.append(forecast(reading, event_ticker=event, family=f"f{i % 32}", probability_yes=p, result=result(i, p)))
    for i in range(20):
        # Three in the 20-30% range, too few to judge its calibration.
        p = "0.25" if i < 3 else PROBABILITIES[i % len(PROBABILITIES)]
        rows.append(unread(f"KX-U{i}", family=f"u{i}", probability_yes=p, result=result(i, p)))
    rows += [
        unread("KX-VOID", family="void", result="void"),
        unread("KX-PENDING", family="pending", result="pending", outcome_ms=None),
        unread("KX-SKIP", family="skip", probability_yes=None, skip_reason="insufficient_history"),
    ]
    return history(*rows)


def refusal(answer):
    status, _, body = answer
    return {"status": status, "body": body}


def answers(workstation, readings, tmp_path):
    """Every answer the panel's tests replay."""
    from tests.test_tailnet_session_read_only_scope import _serve, _Session, _tailnet_session

    app, headers, venues = workstation
    venues.ms = LATER
    found = {
        "full": post(app, headers, meets_every_floor(readings))[2],
        # Two forecasts with a midpoint in one family.
        "sparse": post(app, headers, sample(readings))[2],
        "unread": post(app, headers, history(unread("KX-ALONE")))[2],
        "none_scored": post(app, headers, history(unread("KX-VOID", result="void")))[2],
        "invalid_history": refusal(post(app, headers, history())),
        "invalid_request": refusal(post(app, headers, b'{"format": "forecast-history/v1", "format": "", "rows": []}')),
        "too_large": refusal(post(app, headers, b" " * (2 * 1024 * 1024 + 1))),
        "session": refusal(post(app, headers[:3], sample(readings))),
    }
    with _serve(tmp_path, tmp_path / "remote", tailnet=True) as server:
        remote = _tailnet_session(server)
        status, _, body = remote.send("POST", ROUTE, history())
        found["remote_read_only"] = {"status": status, "body": json.loads(body)}
        # A login the workstation no longer knows, as after a restart.
        name = remote.headers["Cookie"].split("=", 1)[0]
        status, _, body = _Session(server, {**remote.headers, "Cookie": name + "=gone"}).send("POST", ROUTE, history())
        found["signed_out"] = {"status": status, "body": json.loads(body)}
    return found


def test_history_panel_examples_are_the_workstations_own_answers(workstation, readings, tmp_path):
    found = answers(workstation, readings, tmp_path)
    full, sparse, alone = found["full"]["scores"], found["sparse"]["scores"], found["unread"]["scores"]
    # The states the panel must handle, so a regenerated file still covers each.
    assert full["coverage_only"] is False and (full["n"], full["paired"], full["clusters"]) == (104, 84, 32)
    assert found["full"]["excluded"] == {"skipped": 1, "pending": 1, "void": 1} and full["unmatched"] == 20
    assert any(0 < d["n"] < 10 for d in full["deciles"]) and full["interval"] is not None
    assert sparse["coverage_only"] is True and [m["short"] for m in sparse["missed"]] == [98, 29]
    assert alone["coverage_only"] is True and alone["paired"] == 0 and len(alone["missed"]) == 3
    assert found["none_scored"]["scores"]["n"] == 0 and found["none_scored"]["excluded"]["void"] == 1
    statuses = [found[k]["status"] for k in ("invalid_history", "invalid_request", "too_large", "session")]
    assert statuses == [400, 400, 413, 403] and found["remote_read_only"]["status"] == 403
    assert found["remote_read_only"]["body"]["code"] == "remote_read_only" and found["signed_out"]["status"] == 401
    assert json.loads(EXAMPLES.read_text(encoding="utf-8")) == found
