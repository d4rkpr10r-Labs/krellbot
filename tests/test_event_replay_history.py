"""Re-open simulated decisions only after verifying the private local inputs."""

import hashlib
import json

import pytest

from krellbot.predictions.replay import capture, replay
from krellbot.predictions.replay_history import history, reopen_replay, save_replay
from tests import test_prediction_market_workflow as events
from tests import test_prediction_run_recovery as recovery
from tests.test_event_replay_holdouts import FAMILY, _freeze
from tests.test_markets_read_api import HOST, call, session
from tests.test_ns06_api import _build_app
from tests.test_prediction_exact_replay import exact, tape
from tests.test_prediction_record_replay import PATH, strategy

URL = PATH + "/history"
fixture = recovery.fixture
workstation = events.workstation


def upload():
    return json.dumps({"strategy": exact()}).encode() + b"\n" + json.dumps(tape()).encode()


def test_local_history_is_explicit_private_and_authenticated(tmp_path):
    app = _build_app(tmp_path)
    auth = session(app)
    assert call(app, URL, [HOST])[0] == 403
    assert call(app, URL, auth[:-1], "POST", upload())[0] == 403
    assert call(app, URL, auth, "POST", b'{"strategy":{},"strategy":{}}\n{}')[0] == 400
    assert call(app, URL, auth)[2] == []
    status, _, result = call(app, URL, auth, "POST", upload())
    assert status == 200
    ref = result.pop("reference")
    assert result == replay(tape(), exact())
    assert call(app, URL, auth)[2] == [ref]
    path = URL + "/" + ref
    assert call(app, path, auth[:-1], "POST")[0] == 403
    status, headers, opened = call(app, path, auth, "POST")
    assert status == 200 and headers["cache-control"] == "no-store"
    assert opened["reference"] == ref and opened["evidence"] == result["evidence"]
    assert "Published reading" not in json.dumps(opened)
    assert "strategy:example" not in json.dumps(opened)
    assert opened["steps"][-1]["position"] == "settled"
    assert opened["steps"][-1]["ask"] is None


@pytest.mark.parametrize("provider", ["kalshi", "polymarket"])
def test_recorded_ask_is_from_the_selected_decision_not_the_intent(tmp_path, workstation, provider):
    _, _, venues = workstation
    market = events.config(provider)["market_id"]
    data = capture(tmp_path, provider, market, venues)
    data["observations"] += capture(tmp_path, provider, market, venues)["observations"]
    original, later = data["observations"]
    for frame, price, complement in [(original, "0.50", "0.50"), (later, "0.48", "0.52")]:
        frame["book"].update(
            yes_bids=[],
            no_asks=[],
            yes_asks=[{"price": price, "quantity": "8"}],
            no_bids=[{"price": complement, "quantity": "8"}],
        )
    # The Polymarket fixture requires a minimum of five contracts.
    if provider == "polymarket":
        below_minimum = save_replay(tmp_path, data, strategy())
        rejected = reopen_replay(tmp_path, below_minimum["reference"])["steps"][1]
        assert rejected["intent"] is rejected["filled"] is rejected["ask"] is None
    quantity, cost = ("2", "0.96") if provider == "kalshi" else ("5", "2.4")
    result = save_replay(tmp_path, data, strategy(quantity=quantity))
    opened = reopen_replay(tmp_path, result["reference"])
    pending, fill = opened["steps"]
    assert pending["fee"] is None and pending["filled"] is None
    assert fill["intent"] == "buy_yes" and fill["limit"] == "0.5"
    assert (fill["ask"], fill["size"], fill["requested"], fill["filled"]) == ("0.48", "8", quantity, quantity)
    assert fill["cost"] == cost and fill["position"] == "open"
    assert fill["cash"] == result["account"]["cash"] and fill["fee"] == result["account"]["fees"]
    assert opened["currency"] == ("USD" if provider == "kalshi" else "pUSD")
    assert opened["funding"] == "100" and opened["market_id"] == market


def test_same_history_entry_refuses_changed_inputs_and_changed_results(tmp_path):
    saved = save_replay(tmp_path, tape(), exact())
    ref = saved["reference"]
    assert save_replay(tmp_path, tape(), exact())["reference"] == ref
    assert history(tmp_path) == [ref]
    path = next(tmp_path.rglob(ref + ".replay"))
    raw = path.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == ref
    path.write_bytes(raw.replace(b"Published reading", b"Private token"))
    with pytest.raises(ValueError):
        reopen_replay(tmp_path, ref)
    with pytest.raises(ValueError):
        reopen_replay(tmp_path, "../" + ref)
    other = hashlib.sha256(path.read_bytes()).hexdigest()
    path.rename(path.with_name(other + ".replay"))
    with pytest.raises(ValueError):
        reopen_replay(tmp_path, other)


def test_history_rechecks_forecast_seals_on_save_and_open(tmp_path, fixture):
    app = _build_app(tmp_path)
    auth = session(app)
    ref = save_replay(tmp_path, tape(), exact())["reference"]
    _freeze(tmp_path, fixture, FAMILY)
    for path, payload in ((URL, upload()), (URL + "/" + ref, b"")):
        status, _, result = call(app, path, auth, "POST", payload)
        assert status == 409 and result["error"]["code"] == "holdout_refused"


def test_queue_depth_is_separate_from_recorded_size_and_missing_depth_stays_unknown(tmp_path):
    execution = {"queue_ahead": "9", "latency_ms": 1000}
    saved = save_replay(tmp_path, tape(), exact(), execution=execution)
    fill = reopen_replay(tmp_path, saved["reference"])["steps"][1]
    assert fill["filled"] == "1" and fill["size"] == "10"
    data = tape()
    data["observations"][1]["book"] = None
    ref = save_replay(tmp_path, data, exact())["reference"]
    missed = reopen_replay(tmp_path, ref)["steps"][1]
    assert missed["ask"] is None and missed["filled"] is None and missed["fee"] is None


def test_private_source_never_travels_in_home_backup(tmp_path):
    from krellbot.storage.home_backup import create

    home = tmp_path / "local"
    home.mkdir()
    report = save_replay(home, tape(), exact())
    receipt = create(home, tmp_path / "backup.tar.gz", now=123)
    assert report["reference"] not in json.dumps(receipt)


def test_wrong_settlement_unit_cannot_be_saved_as_verifiable(tmp_path):
    data = tape()
    for frame in data["observations"]:
        frame["market"]["payoff"]["currency"] = "pUSD"
    with pytest.raises(ValueError):
        save_replay(tmp_path, data, exact())
    assert history(tmp_path) == []


def test_changed_waiting_limit_invalidates_history_even_with_identical_fills(tmp_path, monkeypatch):
    from krellbot.predictions import replay_history

    ref = save_replay(tmp_path, tape(), exact())["reference"]
    project = replay_history._step

    def changed_projection(*args):
        row = project(*args)
        if row["status"] == "waiting":
            row["limit"] = "0.38"
        return row

    monkeypatch.setattr(replay_history, "_step", changed_projection)
    with pytest.raises(ValueError, match="no longer matches"):
        reopen_replay(tmp_path, ref)
