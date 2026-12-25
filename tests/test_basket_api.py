"""Local, authenticated replay of one exact validated basket revision. Nothing is saved, armed or paid."""

import asyncio
import json
from pathlib import Path

import pytest
from fastapi.responses import JSONResponse

from krellbot.application.strategy import StrategyDraftService
from tests.test_basket_replay import HOUR, bars, basket, recording, run
from tests.test_basket_replay_writes_no_negative_zero import full_stop
from tests.test_grid_api import (
    MIB,
    NESTED,
    _files,
    _marked_validated,
    _not_a_grid,
    _send,
    _session,
    _unreadable,
    _validated,
)
from tests.test_grid_replay import pack as grid
from tests.test_ns06_api import TEST_PORT, asgi_call

# The basket panel's tests replay these answers. When an answer changes on purpose, write the file again from
# `examples` with the same fixtures: ``json.dumps(found, indent=2, sort_keys=True) + "\n"``.
EXAMPLES = Path(__file__).parents[1] / "frontend/src/features/strategies/basketReplayExamples.json"


def _path(revision, query=""):
    return f"/api/v1/strategies/drafts/{revision}/basket-replay{query}"


def _frozen():
    tape = recording()
    tape["frozen_ms"] = [4 * HOUR]  # The bar of the second rebalance refuses its purchase.
    return tape


def _stops():
    """ETH opens below its stop on bar 3, BTC's low reaches its stop on bar 5, and BTC's average then turns exit."""
    tape = recording()
    tape["series"] = {"BTCUSD": bars([10] * 8), "ETHUSD": bars([5, 5, 5] + ["3.9"] * 5)}
    tape["series"]["BTCUSD"][5].update(low="0.5", close="0.5")
    for frame in tape["series"]["BTCUSD"][6:]:
        frame.update(open="0.5", high="0.5", low="0.5", close="0.5")
    return tape


def test_a_validated_basket_replays_its_saved_revision_and_writes_nothing(home):
    drafts = StrategyDraftService(home)
    revision = drafts.create(basket())["revision_id"]
    app, auth = _session(home)
    body = json.dumps(recording()).encode()
    for partial in (auth[1:], auth[:1] + auth[2:], auth[:2]):
        assert _send(app, _path(revision), body, partial)[0] == 403
    status, _, raw = _send(app, _path(revision), body, auth)
    assert (status, json.loads(raw)["error"]["code"]) == (409, "basket_not_validated")
    saved = drafts.validate(revision)
    assert (saved["state"], saved["runnable"]) == ("validated", False)
    before = _files(home)
    status, headers, raw = _send(app, _path(revision), body, auth)
    assert status == 200 and headers["cache-control"] == "no-store"
    answer = json.loads(raw)
    assert answer == {"revision_id": revision, "result": run(basket(), recording())}
    assert answer["result"]["sha256"]["pack"] == revision and answer["result"]["within_tolerance"] is True
    status, _, raw = _send(app, _path(revision), json.dumps(_frozen()).encode(), auth)
    frozen = json.loads(raw)["result"]
    assert status == 200 and frozen == run(basket(), _frozen())
    assert frozen["decisions"][-1]["reason"] == "frozen" and frozen["within_tolerance"] is False
    # Nothing is armed, saved or paid: the home holds the same files with the same bytes.
    assert _files(home) == before
    assert drafts.get(revision)["state"] == "validated"
    assert not (home / "run" / "paper-kraken.json").exists()


def test_a_foreign_host_or_origin_a_missing_session_or_csrf_or_a_malformed_id_reads_no_revision(home, monkeypatch):
    _, revision = _validated(home, basket())
    app, (origin, csrf, cookie) = _session(home)
    reads = []
    monkeypatch.setattr(StrategyDraftService, "get", lambda self, revision_id: reads.append(revision_id))
    local = ("Host", f"127.0.0.1:{TEST_PORT}")
    body = json.dumps(recording()).encode()
    for headers in (
        [("Host", "workstation.example"), origin, csrf, cookie],
        [local, ("Origin", "http://workstation.example"), csrf, cookie],
        [local, origin, cookie],
        [local, origin, csrf],
    ):
        status, _, _, _ = asgi_call(
            app,
            method="POST",
            path=_path(revision),
            body=body,
            headers=[*headers, ("Content-Type", "application/json")],
        )
        assert status == 403
    status, _, raw = _send(app, _path("A" * 64), body, [origin, csrf, cookie])
    assert (status, json.loads(raw)["error"]["code"]) == (404, "draft_not_found")
    assert reads == []


@pytest.mark.parametrize(
    ("case", "status", "code"),
    [
        ("unknown revision", 404, "draft_not_found"),
        ("malformed revision", 404, "draft_not_found"),
        ("not validated", 409, "basket_not_validated"),
        ("validated grid", 409, "basket_not_validated"),
        ("validated v1 spot pack", 409, "basket_not_validated"),
        ("marked validated by hand", 409, "basket_not_validated"),
        ("lint rule added since validation", 409, "basket_not_validated"),
        ("saved plan nested too deeply to check", 409, "basket_not_validated"),
        ("bytes changed on disk", 409, "basket_not_validated"),
        ("unreadable saved revision", 500, "basket_revision_unreadable"),
        ("saved revision nested too deeply", 500, "basket_revision_unreadable"),
        ("query parameter", 400, "invalid_request"),
        ("text content type", 400, "invalid_request"),
        ("no content type", 400, "invalid_request"),
        ("repeated field", 400, "invalid_basket_inputs"),
        ("not JSON", 400, "invalid_basket_inputs"),
        ("recording nested too deeply", 400, "invalid_basket_inputs"),
        ("wrong market", 400, "invalid_basket_inputs"),
        ("unaligned bars", 400, "invalid_basket_inputs"),
        ("a target the replay cannot match to a market", 400, "invalid_basket_inputs"),
        ("amounts beyond exact precision", 400, "invalid_basket_inputs"),
        ("more fills than the bound", 400, "invalid_basket_inputs"),
        ("over 1 MiB", 413, "recording_too_large"),
    ],
)
def test_every_basket_refusal_has_a_fixed_code_and_message_and_echoes_nothing(home, monkeypatch, case, status, code):
    drafts, revision = _validated(home, basket())
    tape = recording()
    body = json.dumps(tape).encode()
    content_type = "application/json"
    query = ""
    if case == "unknown revision":
        revision = "0" * 64
    elif case == "malformed revision":
        revision = "CANARY"
    elif case == "not validated":
        revision = drafts.create({**basket(), "label": "Unvalidated basket"})["revision_id"]
    elif case == "validated grid":
        revision = _validated(home, grid())[1]
    elif case == "validated v1 spot pack":
        revision = _not_a_grid(home)
    elif case == "marked validated by hand":
        # The weights total 99.995, so validation keeps it a draft with errors.
        broken = basket()
        broken["mode"]["targets"][2]["weight_pct"] = 19.995
        revision = drafts.create(broken)["revision_id"]
        assert drafts.validate(revision)["state"] == "draft"
        _marked_validated(home, revision)
    elif case == "lint rule added since validation":
        from krellbot.api import grid as grid_api
        from krellbot.application import basket as engine

        def newer_rule(plan):
            return [{"field": "execution.basket", "message": "a rule this revision predates"}]

        monkeypatch.setattr(engine, "check_document", newer_rule)
        monkeypatch.setattr(grid_api, "check_document", newer_rule)
    elif case == "saved plan nested too deeply to check":
        # How a deep plan breaks the check depends on the Python version, so the check must never see one.
        from krellbot.api import grid as grid_api

        nested = basket()
        for _ in range(97):
            nested["entry"] = {"all": [nested["entry"]]}
        revision = drafts.create(nested)["revision_id"]
        _marked_validated(home, revision)
        monkeypatch.setattr(grid_api, "check_document", lambda plan: pytest.fail("the check read a deep plan"))
    elif case == "bytes changed on disk":
        forged = basket()
        forged["mode"]["targets"][0]["symbol"] = "SOL"
        drafts.revision_path(revision).write_text(json.dumps(forged))
    elif case == "unreadable saved revision":
        _unreadable(home, revision)
    elif case == "saved revision nested too deeply":
        drafts.revision_path(revision).with_name(f"{revision}.meta.json").write_bytes(b'{"state":' + NESTED + b"}")
    elif case == "query parameter":
        query = "?path=/private/CANARY"
    elif case == "text content type":
        content_type = "text/plain"
    elif case == "no content type":
        content_type = None
    elif case == "repeated field":
        # The same valid value twice: only the repeat itself can refuse it.
        body = body[:-1] + b',"venue":' + json.dumps(tape["venue"]).encode() + b"}"
    elif case == "not JSON":
        body = b"/private/CANARY"
    elif case == "recording nested too deeply":
        body = NESTED
    elif case == "wrong market":
        tape["series"]["/private/CANARY"] = tape["series"].pop("ETHUSD")
        body = json.dumps(tape).encode()
    elif case == "unaligned bars":
        tape["series"]["ETHUSD"].pop()
        body = json.dumps(tape).encode()
    elif case == "a target the replay cannot match to a market":
        # Validation passes, but Kraken's XBTUSD reads as BTC, so the replay finds no market for XBT.
        plan = basket()
        plan["markets"][0]["pair"] = plan["execution"]["basket"]["signal_pair"] = "XBTUSD"
        plan["mode"]["targets"][0]["symbol"] = "XBT"
        revision = _validated(home, plan)[1]
        tape["series"]["XBTUSD"] = tape["series"].pop("BTCUSD")
        body = json.dumps(tape).encode()
    elif case == "amounts beyond exact precision":
        plan = basket()
        plan["entry"], plan["exit"] = ["close", ">", 0], ["sma2", "<", 0]
        revision = _validated(home, plan)[1]
        tiny, huge = "0.000000000001", "999999999999.999999999999"
        tape["cash"] = huge
        tape["series"] = {"BTCUSD": bars([tiny] * 3 + [huge] * 3), "ETHUSD": bars([tiny] * 4 + [huge] * 2)}
        body = json.dumps(tape).encode()
    elif case == "more fills than the bound":
        from krellbot.application import basket as engine

        monkeypatch.setattr(engine, "MAX_FILLS", 3)  # The acceptance replay makes four fills.
    elif case == "over 1 MiB":
        body = body[:-1] + b',"note":"/private/CANARY' + b"x" * MIB + b'"}'
    app, auth = _session(home)
    answer, headers, raw = _send(app, _path(revision, query), body, auth, content_type)
    assert (answer, json.loads(raw)["error"]["code"]) == (status, code)
    assert isinstance(json.loads(raw)["error"]["message"], str)
    assert headers["cache-control"] == "no-store"
    assert b"CANARY" not in raw and b"private" not in raw and len(raw) < 500


def test_each_basket_refusal_code_always_carries_the_same_message(home):
    drafts, revision = _validated(home, basket())
    other = drafts.create({**basket(), "label": "Unvalidated basket"})["revision_id"]
    app, auth = _session(home)
    seen = {}
    for target, body in (
        (revision, b"[]"),
        (revision, b"{}"),
        (revision, b'{"series":1,"series":2}'),
        (revision, json.dumps({**recording(), "fee_bps": 10000}).encode()),
        (other, json.dumps(recording()).encode()),
        (_validated(home, grid())[1], json.dumps(recording()).encode()),
    ):
        _, _, raw = _send(app, _path(target), body, auth)
        error = json.loads(raw)["error"]
        seen.setdefault(error["code"], set()).add(error["message"])
    assert sorted(seen) == ["basket_not_validated", "invalid_basket_inputs"]
    assert all(len(messages) == 1 for messages in seen.values())


def test_a_basket_recording_of_exactly_one_mebibyte_replays_and_one_byte_more_is_refused(home):
    _, revision = _validated(home, basket())
    app, auth = _session(home)
    tape = json.dumps(recording()).encode()
    exact = b" " * (MIB - len(tape)) + tape
    status, _, raw = _send(app, _path(revision), exact, auth)
    assert status == 200 and json.loads(raw)["result"] == run(basket(), recording())
    status, _, raw = _send(app, _path(revision), b" " + exact, auth)
    assert (status, json.loads(raw)["error"]["code"]) == (413, "recording_too_large")


def test_the_largest_basket_a_one_mebibyte_recording_holds_answers_in_under_eight_megabytes(home):
    # The shortest frames a replay accepts, and a price that leaves the band on every bar, so every bar trades.
    plan = basket()
    plan["markets"] = [{"venue": "kraken", "pair": "BTCUSD"}]
    plan["mode"]["targets"] = [{"symbol": "BTC", "weight_pct": 37}, {"symbol": "USD", "weight_pct": 63}]
    plan["risk"] = {"max_account_pct": 100, "stop": {"type": "pct", "pct": 100}}
    prices = ("11", "9", "13")
    frames = [
        {"ts_ms": i * HOUR, **dict.fromkeys(("open", "high", "low", "close"), prices[i % 3]), "volume": "0"}
        for i in range(12_876)
    ]
    tape = {"venue": "kraken", "timeframe": "1h", "cash": "1000", "fee_bps": 1, "series": {"BTCUSD": frames}}
    body = json.dumps(tape, separators=(",", ":")).encode()
    assert MIB - 100 < len(body) <= MIB
    _, revision = _validated(home, plan)
    app, auth = _session(home)
    status, _, raw = _send(app, _path(revision), body, auth)
    assert status == 200
    assert len(json.loads(raw)["result"]["fills"]) == len(frames) - 2
    assert len(raw) < 8_000_000


def test_the_basket_is_read_replayed_and_serialized_off_the_event_loop(home, monkeypatch):
    from krellbot.api import grid as grid_api

    _, revision = _validated(home, basket())
    app, auth = _session(home)
    seen = []

    def where():
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return "worker thread"
        return "event loop"

    def watched(name, function):
        def call(*args, **kwargs):
            seen.append((name, where()))
            return function(*args, **kwargs)

        return call

    render = JSONResponse.render

    def rendered(self, content):
        if isinstance(content, dict) and "result" in content:
            seen.append(("serialize", where()))
        return render(self, content)

    monkeypatch.setattr(StrategyDraftService, "get", watched("read", StrategyDraftService.get))
    monkeypatch.setattr(grid_api, "replay_basket", watched("replay", grid_api.replay_basket))
    monkeypatch.setattr(JSONResponse, "render", rendered)
    status, _, _ = _send(app, _path(revision), json.dumps(recording()).encode(), auth)
    assert status == 200
    assert seen == [("read", "worker thread"), ("replay", "worker thread"), ("serialize", "worker thread")]


def examples(home):
    """The answers the panel's tests replay, through the real route and its checks."""
    app, auth = _session(home)
    found = {}
    for name, plan, tape in (
        ("inside", basket(), recording()),
        ("frozen", basket(), _frozen()),
        ("stops", basket(), _stops()),
        ("full_stop", *full_stop()),
    ):
        _, revision = _validated(home, plan)
        status, _, raw = _send(app, _path(revision), json.dumps(tape).encode(), auth)
        assert status == 200
        found[name] = {"plan": plan, "recording": tape, "body": json.loads(raw)}
    return found


def test_the_panels_example_answers_are_the_routes_own(home):
    found = examples(home)
    assert found["inside"]["body"]["result"]["within_tolerance"] is True
    assert [row["reason"] for row in found["frozen"]["body"]["result"]["decisions"]][-1] == "frozen"
    stops = found["stops"]["body"]["result"]["decisions"]
    assert [(row["signal"], row["reason"], row["open_drift_pct"] is None) for row in stops] == [
        ("warmup", "warmup", True),
        ("entry", "rebalance", False),
        ("entry", "stop", True),  # A stop at the open: the band is not checked.
        ("entry", "rebalance", False),
        ("entry", "stop", False),  # A stop during the bar, after the band held at the open.
        ("flat", "flat", True),
        ("exit", "exit", True),
    ]
    # A 100% stop on a held asset is written as zero, never as negative zero.
    assert [row["stop"] for row in found["full_stop"]["body"]["result"]["weights"]] == ["0", "0", None]
    assert json.loads(EXAMPLES.read_text(encoding="utf-8")) == found
