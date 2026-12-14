"""Re-open simulated decisions only after verifying the private local inputs."""

import asyncio
import hashlib
import json
import threading

import pytest

from krellbot.predictions import replay_history
from krellbot.predictions.replay import capture, replay
from krellbot.predictions.replay_history import history, reopen_replay, save_replay
from tests import test_prediction_market_workflow as events
from tests import test_prediction_run_recovery as recovery
from tests.test_markets_read_api import HOST, call, session
from tests.test_ns06_api import _build_app
from tests.test_prediction_exact_replay import exact, tape
from tests.test_prediction_large_recording import IMPORT, Client
from tests.test_prediction_record_replay import PATH, strategy
from tests.test_replay_refuses_a_withheld_market import WAYS, withhold

URL = PATH + "/history"
fixture = recovery.fixture
workstation = events.workstation


def upload(**options):
    return json.dumps({"strategy": exact(), **options}).encode() + b"\n" + json.dumps(tape()).encode()


def post_history(app, headers, body=b"", *, path=URL):
    client = Client(body)
    status, result = asyncio.run(client.request(app, headers, path=path))
    return status, client.headers, result


def test_local_history_is_explicit_private_and_authenticated(tmp_path):
    app = _build_app(tmp_path)
    auth = session(app)
    assert call(app, URL, [HOST])[0] == 403
    assert post_history(app, auth[:-1], upload())[0] == 403
    assert post_history(app, auth, b'{"strategy":{},"strategy":{}}\n{}')[0] == 400
    assert call(app, URL, auth)[2] == []
    status, _, result = post_history(app, auth, upload())
    assert status == 200
    ref = result.pop("reference")
    assert result == replay(tape(), exact())
    assert call(app, URL, auth)[2] == [ref]
    path = URL + "/" + ref
    assert post_history(app, auth[:-1], path=path)[0] == 403
    status, headers, opened = post_history(app, auth, path=path)
    assert status == 200 and headers["cache-control"] == "no-store"
    assert opened["reference"] == ref and opened["evidence"] == result["evidence"]
    assert "Published reading" not in json.dumps(opened)
    assert "strategy:example" not in json.dumps(opened)
    assert opened["steps"][-1]["position"] == "settled"
    assert opened["steps"][-1]["ask"] is None


@pytest.mark.parametrize(
    "options",
    [
        {"recording_sha256": 42},
        {"recording_sha256": None},
        {"execution": None},
        {"comparison": {}},
    ],
)
def test_history_save_rejects_malformed_replay_options(tmp_path, options):
    app = _build_app(tmp_path)
    status, headers, result = post_history(app, session(app), upload(**options))
    assert status == 400 and headers["cache-control"] == "no-store"
    assert result["error"]["code"] == "invalid_replay"
    assert not (tmp_path / "event-replays").exists()


@pytest.mark.parametrize("end", ["disconnect", "shutdown"])
def test_reopened_history_holds_the_import_slot_and_honors_request_end(tmp_path, monkeypatch, end):
    app = _build_app(tmp_path)
    headers = session(app)
    reference = save_replay(tmp_path, tape(), exact())["reference"]
    started, leave = threading.Event(), threading.Event()
    real = replay_history.reopen_replay
    noticed = []

    def blocked(home, reference, *, stop, announce):
        started.set()
        noticed.append(stop.wait(10))
        return real(home, reference, stop=stop, announce=announce)

    monkeypatch.setattr(replay_history, "reopen_replay", blocked)

    async def overlap():
        replay = Client(leave=leave if end == "disconnect" else None)
        first = asyncio.create_task(replay.request(app, headers, path=URL + "/" + reference))
        try:
            assert await asyncio.to_thread(started.wait, 10)
            busy = await Client(upload()).request(app, headers, path=IMPORT)
            assert busy[0] == 409 and busy[1]["error"]["code"] == "import_busy"
        finally:
            if end == "disconnect":
                leave.set()
            else:
                app.state.krellbot.closing.set()
        return await first

    status, result = asyncio.run(overlap())
    assert noticed == [True]
    expected = (409, "replay_stopped") if end == "disconnect" else (503, "workstation_stopping")
    assert (status, result["error"]["code"]) == expected
    assert history(tmp_path) == [reference]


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
    _, clock, client, _ = fixture
    withhold(tmp_path, client, clock, WAYS[1])
    for status, headers, result in (post_history(app, auth, upload()), post_history(app, auth, path=URL + "/" + ref)):
        assert status == 409 and result["error"]["code"] == "holdout_refused"
        assert headers["cache-control"] == "no-store"


@pytest.mark.parametrize("operation", ["save", "open"])
def test_a_holdout_added_during_replay_never_publishes_or_returns_history(tmp_path, fixture, monkeypatch, operation):
    _, clock, client, _ = fixture
    app = _build_app(tmp_path)
    auth = session(app)
    refs = [save_replay(tmp_path, tape(), exact())["reference"]] if operation == "open" else []
    simulate = replay_history._simulate

    def seal_after_simulating(*args, **kwargs):
        answer = simulate(*args, **kwargs)
        withhold(tmp_path, client, clock, WAYS[1])
        return answer

    monkeypatch.setattr(replay_history, "_simulate", seal_after_simulating)
    status, headers, result = (
        post_history(app, auth, path=URL + "/" + refs[0]) if refs else post_history(app, auth, upload())
    )
    assert status == 409 and headers["cache-control"] == "no-store"
    assert result == {"error": {"code": "holdout_refused", "message": "The local forecast holdout blocks this replay."}}
    assert history(tmp_path) == refs
    assert list((tmp_path / "event-replays").glob("*")) == [
        tmp_path / "event-replays" / (reference + ".replay") for reference in refs
    ]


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
    # Exercise the spelling returned by a case-insensitive filesystem.
    private = home / "event-replays"
    temp = home / "rename-history"
    private.rename(temp)
    temp.rename(home / "Event-Replays")
    receipt = create(home, tmp_path / "backup.tar.gz", now=123)
    assert report["reference"] not in json.dumps(receipt)
    assert not any(row["path"].casefold().startswith("event-replays/") for row in receipt["files"])


def test_wrong_settlement_unit_cannot_be_saved_as_verifiable(tmp_path):
    data = tape()
    for frame in data["observations"]:
        frame["market"]["payoff"]["currency"] = "pUSD"
    with pytest.raises(ValueError):
        save_replay(tmp_path, data, exact())
    assert history(tmp_path) == []


def test_changed_waiting_limit_invalidates_history_even_with_identical_fills(tmp_path, monkeypatch):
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
