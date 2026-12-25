"""Local, authenticated replay of one exact validated margin plan. Nothing is saved, armed or sent to a venue."""

import asyncio
import json
from pathlib import Path

import pytest
from fastapi.responses import JSONResponse

from krellbot.application.strategy import StrategyDraftService
from tests.test_basket_replay import basket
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
from tests.test_margin_replay import HOUR, plan, recording, run, set_bar
from tests.test_ns06_api import TEST_PORT, asgi_call

# The margin panel's tests replay these answers. When an answer changes on purpose, write the file again from
# `examples` with the same fixtures: ``json.dumps(found, indent=2, sort_keys=True) + "\n"``.
EXAMPLES = Path(__file__).parents[1] / "frontend/src/features/strategies/marginReplayExamples.json"


def _path(revision, query=""):
    return f"/api/v1/strategies/drafts/{revision}/margin-replay{query}"


def _gap():
    """Bar 4's marks open at 130: funding settles on that mark, then the short liquidates past its collateral."""
    tape = recording()
    set_bar(tape["marks"], 4, open=130, high=130, low=130, close=130)
    return tape


def _borrow():
    """A borrowed short pays interest at bars 3 and 4, then bar 4's trade high reaches its 5% stop."""
    tape = recording("spot_margin_short")
    tape["frames"][4]["high"] = "106"
    return plan(product="spot_margin_short", stop=5), tape


def _refused():
    """Bar 2 is frozen and bar 3's opening mark of 125 would leave a new short at maintenance, so bar 4 opens it."""
    tape = recording()
    tape["frozen_ms"] = [2 * HOUR]
    set_bar(tape["marks"], 3, open=125, high=125)
    return tape


def _too_precise():
    """A long whose funding at bar 3 needs 61 significant digits."""
    tape = recording(rate="0.999999999999")
    tape["cash"] = "999999999999.999999999999"
    tape["instrument"]["lot"] = "0.000000000007"
    set_bar(tape["frames"], 2, open="0.000000000001", low="0.000000000001")
    set_bar(tape["marks"], 3, open="999999999999.999999999999", high="999999999999.999999999999")
    return tape


def test_a_validated_margin_plan_replays_its_saved_revision_and_writes_nothing(home):
    drafts = StrategyDraftService(home)
    revision = drafts.create(plan())["revision_id"]
    app, auth = _session(home)
    body = json.dumps(recording()).encode()
    for partial in (auth[1:], auth[:1] + auth[2:], auth[:2]):
        assert _send(app, _path(revision), body, partial)[0] == 403
    status, _, raw = _send(app, _path(revision), body, auth)
    assert (status, json.loads(raw)["error"]["code"]) == (409, "margin_not_validated")
    saved = drafts.validate(revision)
    assert (saved["state"], saved["runnable"]) == ("validated", False)
    before = _files(home)
    status, headers, raw = _send(app, _path(revision), body, auth)
    assert status == 200 and headers["cache-control"] == "no-store"
    answer = json.loads(raw)
    assert answer == {"revision_id": revision, "result": run(plan(), recording())}
    held = answer["result"]
    assert held["sha256"]["pack"] == revision and held["signed_quantity"] == "-20.000"
    assert [row["bar"] for row in held["carry"]] == [3, 4] and held["liquidations"] == 0
    status, _, raw = _send(app, _path(revision), json.dumps(_gap()).encode(), auth)
    gap = json.loads(raw)["result"]
    assert status == 200 and gap == run(plan(), _gap())
    assert [fill["reason"] for fill in gap["fills"]] == ["entry", "liquidation"]
    assert (gap["liquidations"], gap["uncovered"], gap["cash"]) == (1, "95.400000", "500.000")
    # Nothing is armed, saved or paid: the home holds the same files with the same bytes.
    assert _files(home) == before
    assert drafts.get(revision)["state"] == "validated"
    assert not (home / "run" / "paper-kraken.json").exists()
    assert not list((home / "run").glob("paper-*.json"))


def test_a_foreign_host_or_origin_a_missing_session_or_csrf_or_a_malformed_id_reads_no_revision(home, monkeypatch):
    _, revision = _validated(home, plan())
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


def test_a_read_only_tailscale_session_is_refused_before_any_revision_is_read(tmp_path, monkeypatch):
    from tests.test_tailnet_session_read_only_scope import _code, _serve, _tailnet_session

    home = tmp_path / "home"
    _, revision = _validated(home, plan())
    reads = []
    monkeypatch.setattr(StrategyDraftService, "get", lambda self, revision_id: reads.append(revision_id))
    with _serve(tmp_path, home, tailnet=True) as server:
        status, _, raw = _tailnet_session(server).send("POST", _path(revision), recording())
    assert (status, _code(raw)) == (403, "remote_read_only")
    assert reads == []


@pytest.mark.parametrize(
    ("case", "status", "code"),
    [
        ("unknown revision", 404, "draft_not_found"),
        ("malformed revision", 404, "draft_not_found"),
        ("not validated", 409, "margin_not_validated"),
        ("validated grid", 409, "margin_not_validated"),
        ("validated basket", 409, "margin_not_validated"),
        ("validated v1 spot pack", 409, "margin_not_validated"),
        ("marked validated by hand", 409, "margin_not_validated"),
        ("lint rule added since validation", 409, "margin_not_validated"),
        ("saved plan nested too deeply to check", 409, "margin_not_validated"),
        ("bytes changed on disk", 409, "margin_not_validated"),
        ("unreadable saved revision", 500, "margin_revision_unreadable"),
        ("saved revision nested too deeply", 500, "margin_revision_unreadable"),
        ("query parameter", 400, "invalid_request"),
        ("text content type", 400, "invalid_request"),
        ("no content type", 400, "invalid_request"),
        ("repeated field", 400, "invalid_margin_recording"),
        ("not JSON", 400, "invalid_margin_recording"),
        ("recording nested too deeply", 400, "invalid_margin_recording"),
        ("wrong market", 400, "invalid_margin_recording"),
        ("terms for another venue", 400, "invalid_margin_recording"),
        ("marks out of step with the trades", 400, "invalid_margin_recording"),
        ("a missing carry rate", 400, "invalid_margin_recording"),
        ("amounts beyond exact precision", 400, "invalid_margin_recording"),
        ("more fills than the bound", 400, "invalid_margin_recording"),
        ("over 1 MiB", 413, "recording_too_large"),
    ],
)
def test_every_margin_refusal_has_a_fixed_code_and_message_and_echoes_nothing(home, monkeypatch, case, status, code):
    drafts, revision = _validated(home, plan())
    tape = recording()
    body = json.dumps(tape).encode()
    content_type = "application/json"
    query = ""
    if case == "unknown revision":
        revision = "0" * 64
    elif case == "malformed revision":
        revision = "CANARY"
    elif case == "not validated":
        revision = drafts.create({**plan(), "label": "Unvalidated margin"})["revision_id"]
    elif case == "validated grid":
        revision = _validated(home, grid())[1]
    elif case == "validated basket":
        revision = _validated(home, basket())[1]
    elif case == "validated v1 spot pack":
        revision = _not_a_grid(home)
    elif case == "marked validated by hand":
        # Leverage above 100 fails validation, so it stays a draft with errors.
        broken = plan()
        broken["execution"]["margin"]["leverage"] = 101
        revision = drafts.create(broken)["revision_id"]
        assert drafts.validate(revision)["state"] == "draft"
        _marked_validated(home, revision)
    elif case == "lint rule added since validation":
        from krellbot.api import grid as grid_api
        from krellbot.application import margin_replay as engine

        def newer_rule(document):
            return [{"field": "execution.margin", "message": "a rule this revision predates"}]

        monkeypatch.setattr(engine, "check_document", newer_rule)
        monkeypatch.setattr(grid_api, "check_document", newer_rule)
    elif case == "saved plan nested too deeply to check":
        # How a deep plan breaks the check depends on the Python version, so the check must never see one.
        from krellbot.api import grid as grid_api

        nested = plan()
        for _ in range(97):
            nested["entry"] = {"all": [nested["entry"]]}
        revision = drafts.create(nested)["revision_id"]
        _marked_validated(home, revision)
        monkeypatch.setattr(grid_api, "check_document", lambda document: pytest.fail("the check read a deep plan"))
    elif case == "bytes changed on disk":
        forged = plan()
        forged["execution"]["margin"]["leverage"] = 5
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
        body = body[:-1] + b',"pair":' + json.dumps(tape["pair"]).encode() + b"}"
    elif case == "not JSON":
        body = b"/private/CANARY"
    elif case == "recording nested too deeply":
        body = NESTED
    elif case == "wrong market":
        tape["pair"] = "/private/CANARY"
        body = json.dumps(tape).encode()
    elif case == "terms for another venue":
        tape["instrument"]["venue"] = "/private/CANARY"
        body = json.dumps(tape).encode()
    elif case == "marks out of step with the trades":
        tape["marks"].pop()
        body = json.dumps(tape).encode()
    elif case == "a missing carry rate":
        tape["rates"].pop()
        body = json.dumps(tape).encode()
    elif case == "amounts beyond exact precision":
        revision = _validated(home, plan("long"))[1]
        body = json.dumps(_too_precise()).encode()
    elif case == "more fills than the bound":
        from krellbot.application import margin_replay as engine

        monkeypatch.setattr(engine, "MAX_FILLS", 0)  # The acceptance replay makes one fill.
    elif case == "over 1 MiB":
        body = body[:-1] + b',"note":"/private/CANARY' + b"x" * MIB + b'"}'
    app, auth = _session(home)
    answer, headers, raw = _send(app, _path(revision, query), body, auth, content_type)
    assert (answer, json.loads(raw)["error"]["code"]) == (status, code)
    assert isinstance(json.loads(raw)["error"]["message"], str)
    assert headers["cache-control"] == "no-store"
    assert b"CANARY" not in raw and b"private" not in raw and len(raw) < 500


def test_each_margin_refusal_code_always_carries_the_same_message(home):
    drafts, revision = _validated(home, plan())
    other = drafts.create({**plan(), "label": "Unvalidated margin"})["revision_id"]
    app, auth = _session(home)
    seen = {}
    for target, body in (
        (revision, b"[]"),
        (revision, b"{}"),
        (revision, b'{"rates":1,"rates":2}'),
        (revision, json.dumps({**recording(), "fee_bps": 10000}).encode()),
        (_validated(home, plan("long"))[1], json.dumps(_too_precise()).encode()),
        (other, json.dumps(recording()).encode()),
        (_validated(home, basket())[1], json.dumps(recording()).encode()),
    ):
        _, _, raw = _send(app, _path(target), body, auth)
        error = json.loads(raw)["error"]
        seen.setdefault(error["code"], set()).add(error["message"])
    assert sorted(seen) == ["invalid_margin_recording", "margin_not_validated"]
    assert all(len(messages) == 1 for messages in seen.values())


def test_a_margin_recording_of_exactly_one_mebibyte_replays_and_one_byte_more_is_refused(home):
    _, revision = _validated(home, plan())
    app, auth = _session(home)
    tape = json.dumps(recording()).encode()
    exact = b" " * (MIB - len(tape)) + tape
    status, _, raw = _send(app, _path(revision), exact, auth)
    assert status == 200 and json.loads(raw)["result"] == run(plan(), recording())
    status, _, raw = _send(app, _path(revision), b" " + exact, auth)
    assert (status, json.loads(raw)["error"]["code"]) == (413, "recording_too_large")


def test_a_margin_recording_that_starts_with_a_byte_order_mark_replays_as_one_without(home):
    # The panel strips the mark before it checks the recording's digest, so the route must read it the same way.
    _, revision = _validated(home, plan())
    app, auth = _session(home)
    status, _, raw = _send(app, _path(revision), b"\xef\xbb\xbf" + json.dumps(recording()).encode(), auth)
    assert status == 200 and json.loads(raw)["result"] == run(plan(), recording())


@pytest.mark.parametrize("document", [plan, basket], ids=["margin", "basket"])
def test_a_validated_margin_or_basket_plan_cannot_open_a_forward_paper_account(home, document):
    _, revision = _validated(home, document())
    app, auth = _session(home)
    before = _files(home)
    command = json.dumps({"action": "start", "observation": recording()}).encode()
    status, _, raw = _send(app, f"/api/v1/strategies/drafts/{revision}/forward-paper", command, auth)
    assert (status, json.loads(raw)["error"]["code"]) == (409, "grid_not_validated")
    assert _files(home) == before


def test_the_largest_margin_answer_a_one_mebibyte_recording_holds_stays_under_six_megabytes(home):
    # The shortest frames a replay accepts, and a long whose tiny stop every bar's low reaches, so every bar after
    # the first opens a position and closes it again: two fills a bar. One carry time leaves one rate.
    document = plan("long", leverage=1, stop=0.0001)
    document["entry"], document["exit"] = ["sma2", ">", 0], ["sma2", "<", 0]
    document["risk"]["max_account_pct"] = 100
    frames, marks = [], []
    for i in range(6_589):
        frames.append({"ts_ms": i * HOUR, "open": "1", "high": "1", "low": "0.9", "close": "1", "volume": "0"})
        marks.append({"ts_ms": i * HOUR, "open": "1", "high": "1", "low": "1", "close": "1", "volume": "0"})
    tape = {**recording(), "fee_bps": 1, "frames": frames, "marks": marks, "rates": [{"ts_ms": 0, "rate": "0"}]}
    tape["instrument"].update(lot="0.000000000001", maintenance_bps=50, rate_period_bars=1_000_000)
    body = json.dumps(tape, separators=(",", ":")).encode()
    assert MIB - 200 < len(body) <= MIB
    _, revision = _validated(home, document)
    app, auth = _session(home)
    status, _, raw = _send(app, _path(revision), body, auth)
    assert status == 200
    assert len(json.loads(raw)["result"]["fills"]) == 2 * (len(frames) - 2)
    assert len(raw) < 6_000_000


def test_the_margin_plan_is_read_replayed_and_serialized_off_the_event_loop(home, monkeypatch):
    from krellbot.api import grid as grid_api

    _, revision = _validated(home, plan())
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
    monkeypatch.setattr(grid_api, "replay_margin", watched("replay", grid_api.replay_margin))
    monkeypatch.setattr(JSONResponse, "render", rendered)
    status, _, _ = _send(app, _path(revision), json.dumps(recording()).encode(), auth)
    assert status == 200
    assert seen == [("read", "worker thread"), ("replay", "worker thread"), ("serialize", "worker thread")]


def examples(home):
    """The answers the panel's tests replay, through the real route and its checks."""
    app, auth = _session(home)
    found = {}
    for name, document, tape in (
        ("short", plan(), recording()),
        ("gap", plan(), _gap()),
        ("borrow", *_borrow()),
        ("refused", plan(), _refused()),
    ):
        _, revision = _validated(home, document)
        status, _, raw = _send(app, _path(revision), json.dumps(tape).encode(), auth)
        assert status == 200
        found[name] = {"plan": document, "recording": tape, "body": json.loads(raw)}
    return found


def test_the_panels_example_answers_are_the_routes_own(home):
    found = examples(home)
    short = found["short"]["body"]["result"]
    assert (short["signed_quantity"], short["net_carry"], short["liquidation_price"]) == (
        "-20.000",
        "4.000000",
        "119.238095238096",
    )
    gap = found["gap"]["body"]["result"]
    assert [(row["bar"], row["mark"], row["collateral_change"]) for row in gap["carry"]][-1] == (4, "130", "2.600000")
    assert (gap["liquidations"], gap["uncovered"]) == (1, "95.400000")
    borrow = found["borrow"]["body"]["result"]
    assert [row["collateral_change"] for row in borrow["carry"]] == ["-2.000000", "-2.000000"]
    assert [fill["reason"] for fill in borrow["fills"]] == ["entry", "stop"]
    refused = found["refused"]["body"]["result"]
    assert [row["reason"] for row in refused["decisions"]] == ["warmup", "frozen", "below_maintenance", "entry"]
    assert json.loads(EXAMPLES.read_text(encoding="utf-8")) == found
