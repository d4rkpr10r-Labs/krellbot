"""Markets studies a joint decision straight from its saved revision and the inputs it was replayed on (ADR 1309).

The four `joint/` study routes build the decision's one case from the saved revision, read as the joint replay reads
it, and the inputs file. Nobody writes a cases file. Each route runs the study once and shows nothing unless that study
gives the joint receipt the request names, so a protection added after the replay hides the decision as it hides any
other change. They are study routes: the same checks before the body, reader, limits, place and fixed words. A study
file made this way is an ordinary study file, digests of the case and nothing of the pack, recording or spot history.
The joint study section's example answers are generated here from the same routes, so the page cannot drift from them.
When an answer changes on purpose, write the file again from the repository root:
``PYTHONPATH=src:. python -c "from tests.test_joint_study import save; save()"``
"""

import asyncio
import json
import re
import tempfile
import threading
from copy import deepcopy
from decimal import ROUND_UP, Inexact, Rounded, localcontext
from pathlib import Path

import pytest

from krellbot.api import studies
from krellbot.application import cross_market_study, study_comparison, study_transfer
from krellbot.application.strategy import StrategyDraftService
from krellbot.predictions import replay
from krellbot.research import experiment_manifest as manifest
from krellbot.research.holdout_locks import holdout_locks_path
from tests.test_forecast_split import locked_registry, save_family_limits
from tests.test_joint_paper_replay import example, files
from tests.test_joint_workstation import DAMAGED, NOT_SAVED, UNAVAILABLE, saved
from tests.test_joint_workstation import post as joint_post
from tests.test_markets_read_api import session
from tests.test_ns06_api import _build_app
from tests.test_prediction_large_recording import Client
from tests.test_prediction_run_recovery import fixture as recovery_fixture
from tests.test_study_transfer import blocked, inputs, lock, reseal
from tests.test_study_withholds_event_families import LINKED
from tests.test_study_workstation import BUSY, INVALID_REQUEST, TOO_LARGE, answered, post, refused, until_free

fixture = recovery_fixture
MiB = 1024 * 1024
ROUTE = "/api/v1/prediction-study/"
EXAMPLES = Path(__file__).parents[1] / "frontend/src/features/markets/jointStudyExamples.json"
ACTIONS = ("compare", "export", "verify", "rerun")
RECEIPT_CHANGED = "The decision no longer replays to the receipt sent. Replay it again."
INVALID_INPUTS = "Check the event recording and the spot history."
# Text that only the pack and the inputs hold: the contract and event, the settlement reference, the forecast's source
# and input version, the market's title and written rules, and the names of their fields.
PRIVATE = (
    "KXBTC",
    "Synthetic BTC/USD test index",
    "Published reading",
    "station",
    "Mock Bitcoin threshold",
    "above $100",
    "UTC",
    "rules_primary",
    "observations",
    "candles",
    "spot_input",
    "event_contract",
)


def written(pack, data):
    """The one case the docs say to write by hand for a joint pack and its inputs."""
    return {
        **data,
        "mapping": pack["spot_input"],
        "decision_ms": pack["decision_ms"],
        "as_of_ms": pack["as_of_ms"],
        "pack": pack["event_contract"],
    }


def replayed(app, headers, pack, data):
    """Inspect and save ``pack``, then replay it on ``data`` through the joint routes, as the panel does."""
    revision = saved(app, headers, pack)
    status, _, receipt = joint_post(app, headers, "replay", {"revision_id": revision, "inputs": data})
    assert status == 200, receipt
    return revision, receipt


def decision(revision, receipt, data):
    """What a joint study request names: the saved revision, the receipt its replay gave and the inputs file's text."""
    return {"revision_id": revision, "receipt_sha256": receipt["receipt_sha256"], "inputs": json.dumps(data)}


def body(action, joint, draft=None):
    """The request ``action`` takes: the joint decision, and for a check the study file and, to replay, decision 1."""
    if action in ("compare", "export"):
        return joint
    return {"draft": draft, **joint, **({"index": 0} if action == "rerun" else {})}


def ask(app, headers, action, sent):
    return post(app, headers, "joint/" + action, sent)


def nothing_runs(monkeypatch):
    # Every study reads what the split withholds once, whichever module runs it.
    monkeypatch.setattr(cross_market_study, "_withheld", lambda *_: pytest.fail("a study ran"))


@pytest.fixture
def joint(tmp_path):
    """A workstation with the documented joint pack saved and replayed, and a study file of it made elsewhere."""
    app = _build_app(tmp_path)
    headers = session(app)
    pack, data = example()
    revision, receipt = replayed(app, headers, pack, data)
    draft = study_transfer.export(tmp_path / "elsewhere", [written(pack, data)]).decode()
    return app, headers, decision(revision, receipt, data), draft


def test_a_joint_decision_is_studied_and_reproduced_elsewhere_from_its_saved_revision_and_inputs(tmp_path):
    pack, data = example()
    sender, receiver = _build_app(tmp_path / "sender"), _build_app(tmp_path / "receiver")
    mine, theirs = session(sender), session(receiver)
    revision, receipt = replayed(sender, mine, pack, data)
    sent = decision(revision, receipt, data)
    case = written(pack, data)
    before = files(tmp_path)
    # The comparison and the study file are the ones the hand-written case gives, from a study that gave the receipt.
    compared = answered(ask(sender, mine, "compare", sent))
    assert compared == study_comparison.compare(tmp_path / "elsewhere", [case])
    assert compared["study_sha256"] == receipt["study_sha256"]
    created = answered(ask(sender, mine, "export", sent))
    document = created["document"]
    assert document.encode() == study_transfer.export(tmp_path / "elsewhere", [case])
    assert (created["count"], created["blocked"], created["study_sha256"]) == (1, [], receipt["study_sha256"])
    assert created["inputs"] == [manifest.digest(case)]
    # Digests of the case only: nothing of the pack, the recording, the spot history or their free text.
    for text in PRIVATE:
        assert text not in document
    # Neither the comparison nor the study file wrote anything, in either home.
    assert files(tmp_path) == before
    # Another home that saved the same revision and replayed the same inputs checks every fill and skip.
    assert replayed(receiver, theirs, pack, data) == (revision, receipt)
    before = files(tmp_path)
    verified = answered(ask(receiver, theirs, "verify", {"draft": document, **sent}))
    assert verified == study_transfer.verify(tmp_path / "third", document.encode(), [case])
    assert (verified["status"], verified["decisions"], verified["fills"], verified["not_run"]) == ("verified", 1, 1, 1)
    disputed = answered(ask(receiver, theirs, "rerun", {"draft": document, **sent, "index": 0}))
    assert disputed == study_transfer.rerun(tmp_path / "fourth", document.encode(), [case], 0)
    assert disputed["status"] == "decision_reproduced" and disputed["draft"] == disputed["local"]
    # The same study file checks out with the hand-written case in Frozen BTC studies.
    cases = json.dumps([case])
    assert answered(post(receiver, theirs, "verify", {"draft": document, "cases": cases}))["status"] == "verified"
    # Nothing is saved, armed or recorded, and the draft stays unarmed in both homes.
    assert files(tmp_path) == before
    for home in ("sender", "receiver"):
        assert StrategyDraftService(tmp_path / home).get(revision)["runnable"] is False


@pytest.mark.parametrize("action", ACTIONS)
def test_one_study_gives_both_the_receipt_and_the_answer(joint, monkeypatch, action):
    app, headers, sent, draft = joint
    runs = []
    real = cross_market_study._withheld

    def counted(home):
        runs.append(threading.current_thread() is not threading.main_thread())
        return real(home)

    # Every study reads what the split withholds once, whichever module runs it.
    monkeypatch.setattr(cross_market_study, "_withheld", counted)
    answered(ask(app, headers, action, body(action, sent, draft)))
    # Once, in the worker thread.
    assert runs == [True]


@pytest.mark.parametrize("action", ACTIONS)
def test_nothing_is_shown_unless_a_fresh_study_gives_the_receipt_the_request_names(joint, action):
    app, headers, sent, draft = joint
    other = {**sent, "receipt_sha256": "0" * 64}
    assert refused(ask(app, headers, action, body(action, other, draft)), 409, "joint_receipt_changed") == (
        RECEIPT_CHANGED
    )


def test_inputs_changed_since_the_replay_show_nothing_or_differ_before_anything_runs(joint, monkeypatch):
    app, headers, sent, draft = joint
    _, data = example()
    data["spot"]["candles"][0]["received_ms"] += 1
    changed = {**sent, "inputs": json.dumps(data)}
    for action in ("compare", "export"):
        assert refused(ask(app, headers, action, changed), 409, "joint_receipt_changed") == RECEIPT_CHANGED
    # A check compares the case with the study file's own digest first, so nothing runs.
    nothing_runs(monkeypatch)
    for action in ("verify", "rerun"):
        result = answered(ask(app, headers, action, body(action, changed, draft)))
        assert (result["status"], result["group"], result["index"]) == ("mismatch", "input", 0)


def test_a_withheld_event_family_sealed_after_the_replay_hides_the_decision_as_any_change_does(tmp_path, fixture):
    _, clock, client, _ = fixture
    app = _build_app(tmp_path)
    headers = session(app)
    pack, data = example()
    revision, receipt = replayed(app, headers, pack, data)
    elsewhere = study_transfer.export(tmp_path / "elsewhere", [written(pack, data)]).decode()
    # The decision's event is linked to one the split withholds, as #1074 seals it, once the receipt is on the page.
    save_family_limits(tmp_path, 0, [LINKED])
    locked_registry(tmp_path, client, clock)
    sent = decision(revision, receipt, data)
    for action in ACTIONS:
        assert refused(ask(app, headers, action, body(action, sent, elsewhere)), 409, "joint_receipt_changed") == (
            RECEIPT_CHANGED
        )
    # Replayed again, the decision is blocked, and each study shows its block and nothing else.
    _, again = replayed(app, headers, pack, data)
    assert again["label"] == {"effect": "blocked", "reason": "forecast_withheld"}
    sent = decision(revision, again, data)
    (row,) = answered(ask(app, headers, "compare", sent))["decisions"]
    shown = [row[key] for key in ("effect", "reason", "outcome", "cutoff_ms")]
    assert shown == ["blocked", "forecast_withheld", None, None]
    assert answered(ask(app, headers, "export", sent))["blocked"] == [0]
    for action in ("verify", "rerun"):
        assert answered(ask(app, headers, action, body(action, sent, elsewhere))) == blocked(0, "forecast_withheld")


def test_a_holdout_lock_added_after_the_replay_hides_the_decision_as_any_change_does(joint, tmp_path):
    app, headers, sent, draft = joint
    lock(tmp_path, "example")
    for action in ACTIONS:
        assert refused(ask(app, headers, action, body(action, sent, draft)), 409, "joint_receipt_changed") == (
            RECEIPT_CHANGED
        )
    pack, data = example()
    _, again = replayed(app, headers, pack, data)
    assert again["label"] == {"effect": "blocked", "reason": "holdout_overlap"}
    again_sent = {**sent, "receipt_sha256": again["receipt_sha256"]}
    assert answered(ask(app, headers, "verify", body("verify", again_sent, draft))) == blocked(0, "holdout_overlap")


def test_unreadable_holdout_locks_refuse_in_fixed_words_and_a_check_returns_refused(joint, tmp_path):
    app, headers, sent, draft = joint
    holdout_locks_path(tmp_path).parent.mkdir(parents=True, exist_ok=True)
    holdout_locks_path(tmp_path).write_text("{", encoding="utf-8")
    for action in ("compare", "export"):
        assert refused(ask(app, headers, action, sent), 503, "holdout_locks_unreadable") == (
            "The local holdout locks could not be read, so no study ran."
        )
    for action in ("verify", "rerun"):
        result = answered(ask(app, headers, action, body(action, sent, draft)))
        assert (result["status"], result["reason"]) == ("refused", "holdout_locks_unreadable")


@pytest.mark.parametrize("action", ACTIONS)
def test_a_revision_not_saved_changed_since_it_was_saved_or_unreadable_is_refused_before_anything_runs(
    joint, tmp_path, monkeypatch, action
):
    app, headers, sent, draft = joint
    nothing_runs(monkeypatch)
    sent = body(action, sent, draft)
    path = StrategyDraftService(tmp_path).revision_path(sent["revision_id"])
    assert refused(ask(app, headers, action, {**sent, "revision_id": "0" * 64}), 409, "joint_revision_not_saved") == (
        NOT_SAVED
    )
    # The revision file no longer holds the bytes its id names.
    original = path.read_bytes()
    path.write_bytes(original + b" ")
    assert refused(ask(app, headers, action, sent), 409, "joint_revision_damaged") == DAMAGED
    path.write_bytes(original)
    # A details file the system cannot read, here a directory in its place.
    details = path.with_suffix(".meta.json")
    details.unlink()
    details.mkdir()
    assert refused(ask(app, headers, action, sent), 503, "joint_files_unavailable") == UNAVAILABLE


def test_malformed_digests_fields_and_inputs_are_refused_in_fixed_words_before_anything_runs(joint, monkeypatch):
    app, headers, sent, _ = joint
    pack, data = example()
    nothing_runs(monkeypatch)
    for value in ("0" * 63, "0" * 65, "A" * 64, "../" + "0" * 61, ""):
        for field in ("revision_id", "receipt_sha256"):
            assert refused(ask(app, headers, "compare", {**sent, field: value}), 400, "invalid_study_request") == (
                INVALID_REQUEST
            )
    # A digest that is not text, a cases file, an index or a missing field: not this request.
    for wrong in (
        {**sent, "receipt_sha256": 1},
        {**sent, "cases": "[]"},
        {**sent, "index": 0},
        {key: value for key, value in sent.items() if key != "inputs"},
    ):
        assert refused(ask(app, headers, "export", wrong), 400, "invalid_study_request") == INVALID_REQUEST
    text = json.dumps(data)
    for bad, words in (
        ("{", INVALID_INPUTS),
        (text[:-1] + ', "spot": {}}', INVALID_INPUTS),
        ('{"recording": NaN, "spot": {}}', INVALID_INPUTS),
        (json.dumps({"spot": data["spot"]}), "Supply exactly one event recording and one spot history."),
        (json.dumps({**data, "pack": pack}), "Supply exactly one event recording and one spot history."),
        (json.dumps([data]), "Supply exactly one event recording and one spot history."),
    ):
        assert refused(ask(app, headers, "compare", {**sent, "inputs": bad}), 400, "invalid_joint_inputs") == words


def test_inputs_for_another_contract_are_refused_in_the_replays_own_words(joint):
    app, headers, sent, _ = joint
    _, data = example()
    for row in data["recording"]["observations"]:
        row["market"]["rules_primary"] = "BTC/USD test index above $101 at cutoff."
    terms = {**sent, "inputs": json.dumps(data)}
    for action in ("compare", "export"):
        assert refused(ask(app, headers, action, terms), 400, "invalid_joint_inputs") == (
            "The recorded contract terms are not the ones this pack names."
        )
    data["recording"]["observations"][0]["market"]["id"]["market_ticker"] = "KXBTC-OTHER"
    assert refused(ask(app, headers, "compare", {**sent, "inputs": json.dumps(data)}), 400, "invalid_joint_inputs") == (
        INVALID_INPUTS
    )


def test_each_joint_route_reads_at_most_its_limit_and_its_inputs_at_most_two_mib(joint, monkeypatch):
    app, headers, sent, _ = joint
    # The joint replay's own limit for the inputs. JSON escaping at most doubles each file.
    assert studies.INPUTS_BYTES == replay.MAX_BYTES == 2 * MiB
    assert studies.INPUTS_CONTAINERS == 131_072
    assert {action: studies._limit(action) for action in studies._JOINT_FIELDS} == {
        "joint/compare": 4 * MiB + 256,
        "joint/export": 4 * MiB + 256,
        "joint/verify": 52 * MiB + 256,
        "joint/rerun": 52 * MiB + 256,
    }
    monkeypatch.setattr(studies, "DRAFT_BYTES", 1000)
    monkeypatch.setattr(studies, "INPUTS_BYTES", 500)
    for action, limit in (("compare", 1256), ("export", 1256), ("verify", 3256), ("rerun", 3256)):
        assert refused(ask(app, headers, action, b" " * limit), 400, "invalid_study_request") == INVALID_REQUEST
        assert refused(ask(app, headers, action, b" " * (limit + 1)), 413, "payload_too_large") == TOO_LARGE
    # Both digests and an index fit in the envelope beside two files at their limits, each escaped to twice its size.
    full = json.dumps({"draft": '"' * 1000, **sent, "inputs": '"' * 500, "index": 127}).encode()
    assert len(full) <= studies._limit("joint/rerun")
    refused(ask(app, headers, "rerun", full), 400, "invalid_study_draft")
    # An inputs file's limit counts its own UTF-8 bytes, inside a body the route reads: "é" is two.
    for text in (" " * 500, "é" * 250):
        raw = json.dumps({**sent, "inputs": text}, ensure_ascii=False).encode()
        refused(ask(app, headers, "compare", raw), 400, "invalid_joint_inputs")
    for text in (" " * 501, "é" * 251):
        raw = json.dumps({**sent, "inputs": text}, ensure_ascii=False).encode()
        assert refused(ask(app, headers, "compare", raw), 413, "payload_too_large") == TOO_LARGE
    # Its objects and lists are counted before it is parsed.
    monkeypatch.setattr(studies, "INPUTS_CONTAINERS", 10)
    monkeypatch.setattr(studies, "_json", lambda text: pytest.fail("parsed"))
    assert refused(ask(app, headers, "compare", {**sent, "inputs": "[" * 11}), 400, "invalid_joint_inputs") == (
        INVALID_INPUTS
    )


@pytest.mark.parametrize("action", ACTIONS)
def test_a_refused_caller_is_turned_away_before_any_body_is_read(joint, monkeypatch, action):
    served, headers, _, _ = joint
    monkeypatch.setattr(studies, "DRAFT_BYTES", 1000)
    monkeypatch.setattr(studies, "INPUTS_BYTES", 1000)
    taken = []

    async def app(scope, receive, send):
        async def counted():
            message = await receive()
            taken.append(message["type"])
            return message

        await served(scope, counted, send)

    host, origin, cookie, csrf = headers
    callers = {
        "no CSRF token": [host, origin, cookie],
        "no session": [host, origin, csrf],
        "no origin": [host, cookie, csrf],
        "another origin": [host, ("Origin", "http://evil.example"), cookie, csrf],
        "another host": [("Host", "evil.example"), origin, cookie, csrf],
    }
    limit = studies._limit("joint/" + action)
    bodies = {"too large": b" " * (limit + 1), "not JSON": b"{", "a repeated key": b'{"a": 1, "a": 2}'}
    for caller, given in callers.items():
        for kind, raw in bodies.items():
            status, _, answer = ask(app, given, action, raw)
            assert (status, set(answer)) == (403, {"detail"}), (caller, kind)
            assert "http.request" not in taken, (caller, kind)
    # Let in, the same bodies meet their own checks.
    assert [ask(app, headers, action, raw)[0] for raw in bodies.values()] == [413, 400, 400]
    assert "http.request" in taken


def test_joint_studies_share_the_one_study_place(joint, monkeypatch):
    app, headers, sent, draft = joint
    started, release, finished = threading.Event(), threading.Event(), threading.Event()
    real = study_comparison.compare

    def hold(*args, **kwargs):
        started.set()
        try:
            assert release.wait(30)
            return real(*args, **kwargs)
        finally:
            finished.set()

    monkeypatch.setattr(study_comparison, "compare", hold)
    compare = json.dumps(sent).encode()
    inspect = json.dumps({"draft": draft}).encode()
    others = {
        "export": json.dumps({"cases": json.dumps(inputs())}).encode(),
        "inspect": inspect,
        "joint/export": compare,
        "joint/verify": json.dumps(body("verify", sent, draft)).encode(),
    }

    async def overlap():
        first = asyncio.ensure_future(Client(compare).request(app, headers, ROUTE + "joint/compare"))
        try:
            assert await asyncio.to_thread(started.wait, 30)
            busy = [await Client(raw).request(app, headers, ROUTE + action) for action, raw in others.items()]
        finally:
            release.set()
        assert await asyncio.to_thread(finished.wait, 30)
        return busy, await first, await until_free(app, headers, inspect)

    busy, first, after = asyncio.run(overlap())
    assert busy == [(409, {"error": {"code": "study_busy", "message": BUSY}})] * 4
    assert first[0] == 200 and after == (200, study_transfer.inspect(draft.encode()))


def test_a_joint_study_gives_the_same_receipt_and_answer_under_any_callers_decimal_context(joint):
    app, headers, sent, _ = joint
    plain = answered(ask(app, headers, "export", sent))
    with localcontext() as context:
        context.prec, context.rounding = 3, ROUND_UP
        context.traps[Inexact] = context.traps[Rounded] = True
        assert answered(ask(app, headers, "export", sent)) == plain


# The parts of an answer that name the engine release, so they change with every release.
RELEASE = ("study_sha256", "document")


def answer(result):
    status, _, found = result
    return found if status == 200 else {"status": status, "body": found}


def fill_forged(document):
    """The study file with the spot blend's fill fee changed, sealed again as its maker would."""
    draft = json.loads(document)
    draft["decisions"][0]["executions"]["spot"]["sequence"][1]["fills"][0]["fee"] = "0.004"
    return reseal(draft).decode()


def answers(root):
    """The joint study section's examples: the documented decision compared, made, checked and disputed elsewhere."""
    pack, data = example()
    sender, receiver = _build_app(root / "sender"), _build_app(root / "receiver")
    mine, theirs = session(sender), session(receiver)
    revision, receipt = replayed(sender, mine, pack, data)
    sent = decision(revision, receipt, data)
    found = {"compared": answer(ask(sender, mine, "compare", sent))}
    found["created"] = answer(ask(sender, mine, "export", sent))
    document = found["created"]["document"]
    # The other home saved the same revision and replayed the same inputs, so it names the same receipt.
    replayed(receiver, theirs, pack, data)
    found["inspected"] = answer(post(receiver, theirs, "inspect", {"draft": document}))
    found["verified"] = answer(ask(receiver, theirs, "verify", {"draft": document, **sent}))
    found["reproduced"] = answer(ask(receiver, theirs, "rerun", {"draft": document, **sent, "index": 0}))
    fill = fill_forged(document)
    found["fill_mismatch"] = answer(ask(receiver, theirs, "verify", {"draft": fill, **sent}))
    found["fill_mismatch_rerun"] = answer(ask(receiver, theirs, "rerun", {"draft": fill, **sent, "index": 0}))
    # A study file of this pack on other inputs, and one of the three documented cases.
    late = deepcopy(data)
    late["spot"]["candles"][0]["received_ms"] += 1
    other = study_transfer.export(root / "elsewhere", [written(pack, late)]).decode()
    found["inspected_other"] = answer(post(receiver, theirs, "inspect", {"draft": other}))
    found["input_mismatch"] = answer(ask(receiver, theirs, "verify", {"draft": other, **sent}))
    three = study_transfer.export(root / "elsewhere", inputs()).decode()
    found["inspected_three"] = answer(post(receiver, theirs, "inspect", {"draft": three}))
    found["cases_mismatch"] = answer(ask(receiver, theirs, "verify", {"draft": three, **sent}))
    # A study file from a home whose holdout lock blocked the decision when it replayed it carries only the block.
    blocker = _build_app(root / "blocker")
    lock(root / "blocker", "example")
    locked = session(blocker)
    _, withheld = replayed(blocker, locked, pack, data)
    marked = answer(ask(blocker, locked, "export", decision(revision, withheld, data)))["document"]
    found["inspected_blocked"] = answer(post(receiver, theirs, "inspect", {"draft": marked}))
    found["unverifiable"] = answer(ask(receiver, theirs, "verify", {"draft": marked, **sent}))
    found["unverifiable_rerun"] = answer(ask(receiver, theirs, "rerun", {"draft": marked, **sent, "index": 0}))
    found["receipt_changed"] = answer(ask(receiver, theirs, "compare", {**sent, "receipt_sha256": "0" * 64}))
    found["not_saved"] = answer(ask(receiver, theirs, "compare", {**sent, "revision_id": "0" * 64}))
    found["invalid_inputs"] = answer(ask(receiver, theirs, "compare", {**sent, "inputs": json.dumps(data["spot"])}))
    path = StrategyDraftService(root / "receiver").revision_path(revision)
    path.write_bytes(path.read_bytes() + b" ")
    found["damaged"] = answer(ask(receiver, theirs, "compare", sent))
    return found


def _without_release(found):
    return {key: {k: v for k, v in value.items() if k not in RELEASE} for key, value in found.items()}


def save():
    with tempfile.TemporaryDirectory() as root:
        found = answers(Path(root))
    EXAMPLES.write_text(json.dumps(found, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def test_the_sections_examples_are_the_workstations_own_answers(tmp_path):
    found = answers(tmp_path)
    assert [found[key]["status"] for key in ("verified", "reproduced")] == ["verified", "decision_reproduced"]
    named = ("status", "group", "index", "alternative", "step")
    assert [tuple(found[key][name] for name in named) for key in ("fill_mismatch", "fill_mismatch_rerun")] == [
        ("mismatch", "fill", 0, "spot", 1)
    ] * 2
    assert [found[key]["group"] for key in ("input_mismatch", "cases_mismatch")] == ["input", "cases"]
    assert found["inspected_blocked"]["blocked"] == [0]
    assert [(found[key]["status"], found[key]["reason"]) for key in ("unverifiable", "unverifiable_rerun")] == [
        ("unverifiable", "holdout_overlap")
    ] * 2
    refusals = ("receipt_changed", "not_saved", "invalid_inputs", "damaged")
    assert [(found[key]["status"], found[key]["body"]["error"]["code"]) for key in refusals] == [
        (409, "joint_receipt_changed"),
        (409, "joint_revision_not_saved"),
        (400, "invalid_joint_inputs"),
        (409, "joint_revision_damaged"),
    ]
    kept = json.loads(EXAMPLES.read_text(encoding="utf-8"))
    assert _without_release(kept) == _without_release(found)
    # The parts that name the release keep their form, and the file agrees with itself.
    assert kept["created"]["study_sha256"] == kept["inspected"]["study_sha256"] == kept["verified"]["study_sha256"]
    assert re.fullmatch("[0-9a-f]{64}", kept["created"]["study_sha256"])
    document = kept["created"]["document"]
    assert {**study_transfer.inspect(document.encode()), "document": document} == kept["created"]
