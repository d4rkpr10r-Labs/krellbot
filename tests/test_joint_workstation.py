"""Markets inspects a joint pack 3, saves that exact revision as an unarmed draft and replays it in isolated paper.

Inspection reads only the request. Saving goes through the draft store and keeps the state a revision already has.
A replay runs the saved revision exactly as stored, refuses one that is not saved or whose saved copy is damaged, and
writes nothing (ADR 1305).
"""

import asyncio
import errno
import hashlib
import json
import os
from copy import deepcopy

import pytest
from fastapi.responses import JSONResponse

from krellbot import paths as kb_paths
from krellbot.application import joint_paper, live_gate
from krellbot.application.strategy import JOINT_ARM_REFUSAL, DraftNotRunnable, StrategyDraftService
from krellbot.research.experiment_manifest import canonical, digest
from krellbot.research.holdout_locks import HoldoutLockKey, holdout_locks_path, record_holdout_lock
from tests.test_btc_events import NOW
from tests.test_forecast_split import locked_registry
from tests.test_joint_paper_replay import example, files
from tests.test_markets_read_api import call, session
from tests.test_ns06_api import _build_app
from tests.test_prediction_run_recovery import fixture as recovery_fixture

fixture = recovery_fixture
ROUTE = "/api/v1/prediction-joint/"
# The most each route reads: a pack of 64 KiB or inputs of 2 MiB, each with a 256-byte envelope.
PACK_LIMIT = 64 * 1024 + 256
INPUTS_LIMIT = 2 * 1024 * 1024 + 256
REVISION = "779ba39d67dd0c2bc09ad233b07e5d7cd30f23d8b1b861554066552e58e26bc2"
NOT_SAVED = "This revision is not saved. Save it as a draft again."
DAMAGED = (
    "The saved copy of this revision is damaged or incomplete, and saving again cannot replace it. "
    "If this answer stays the same a moment later, move <revision SHA-256>.json out of the drafts folder in the "
    "Krellbot home, then save it again as a new draft."
)
UNAVAILABLE = "The local files for this experiment could not be read or written."
INVALID_INPUTS = "invalid_joint_inputs"


@pytest.fixture
def workstation(tmp_path):
    app = _build_app(tmp_path)
    return app, session(app)


def post(app, headers, action, body):
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    extra = [("Content-Type", "application/json"), ("Content-Length", str(len(raw)))]
    return call(app, ROUTE + action, [*headers, *extra], "POST", raw)


def saved(app, headers, pack):
    """Inspect ``pack`` and save the revision the inspection named, as the panel does."""
    status, _, review = post(app, headers, "inspect", {"pack": pack})
    assert status == 200, review
    status, _, answer = post(app, headers, "import", {"revision_id": review["revision_id"], "pack": pack})
    assert status == 200, answer
    return answer["revision_id"]


def refused(answer, status, code):
    """A refusal in the shared shape: fixed words under `error`, never cached and never echoing the request."""
    got, extra, body = answer
    assert (got, set(body), set(body["error"]), body["error"]["code"]) == (status, {"error"}, {"code", "message"}, code)
    assert extra["cache-control"] == "no-store" and "CANARY" not in json.dumps(body)
    return body["error"]["message"]


def test_inspecting_a_pack_reads_only_the_request_and_shows_the_terms_to_check(workstation, tmp_path):
    app, headers = workstation
    pack, _ = example()
    before = files(tmp_path)
    status, extra, review = post(app, headers, "inspect", {"pack": pack})
    assert (status, extra["cache-control"]) == (200, "no-store")
    assert review == {
        "status": "inspected",
        "revision_id": REVISION,
        "id": "example",
        "provider": "kalshi",
        "market_id": "KXBTC-TEST",
        "prior_yes": "0.50",
        "minimum_edge": "0.02",
        "max_loss": "4.20",
        "rules_digest": pack["rules_digest"],
        "decision_ms": 1796256000101,
        "as_of_ms": 1796256000100,
        "reference": "Synthetic BTC/USD test index",
        "timezone": "UTC",
        "cutoff_ms": 1796256001800,
        "strike_usd": "100",
        "comparison": "above",
        "venue": "kraken",
        "pair": "BTCUSD",
        "timeframe": "1h",
    }
    # The revision the store would give these exact bytes. Nothing is saved yet.
    assert review["revision_id"] == digest(pack)
    assert files(tmp_path) == before and not (tmp_path / "drafts").exists()
    for bad in (
        {**pack, "spot_input": {**pack["spot_input"], "reference": "api_key=CANARY"}},
        {**pack, "model": "CANARY"},
        {**pack, "CANARY": True},
        {**pack, "event_contract": {**pack["event_contract"], "schema_version": 2.0}},
    ):
        message = refused(post(app, headers, "inspect", {"pack": bad}), 400, "invalid_joint_pack")
        assert message == "Choose a joint pack of at most 64 KiB that passes lint."
    assert files(tmp_path) == before


def test_saving_needs_the_inspected_revision_and_keeps_an_unarmed_draft(workstation, tmp_path):
    app, headers = workstation
    pack, _ = example()
    other = {**pack, "event_contract": {**pack["event_contract"], "minimum_edge": "0.03"}}
    before = files(tmp_path)
    for revision in (digest(other), "0" * 64):
        message = refused(
            post(app, headers, "import", {"revision_id": revision, "pack": pack}), 409, "joint_pack_changed"
        )
        assert message == "This pack is not the revision you inspected. Inspect it again."
    assert files(tmp_path) == before
    body = {"revision_id": REVISION, "pack": pack}
    status, extra, answer = post(app, headers, "import", body)
    assert (status, extra["cache-control"]) == (200, "no-store")
    assert answer == {"status": "saved", "revision_id": REVISION, "state": "draft"}
    written = files(tmp_path)
    # Saving the same bytes again finds the same draft and writes nothing.
    assert post(app, headers, "import", body)[0:3:2] == (200, answer)
    assert files(tmp_path) == written
    store = StrategyDraftService(tmp_path)
    draft = store.get(REVISION)
    assert (draft["pack_format"], draft["state"], draft["runnable"], draft["pack"]) == ("joint", "draft", False, pack)
    # Saved, never armed: no engine can arm it and no run or paper account exists.
    with pytest.raises(DraftNotRunnable) as caught:
        store.pack_for_arm(REVISION)
    assert caught.value.reason == JOINT_ARM_REFUSAL
    assert not (tmp_path / "run").exists() and not (tmp_path / "ops.sqlite").exists()


def test_saving_a_revision_that_was_already_validated_keeps_its_state(workstation, tmp_path):
    app, headers = workstation
    pack, _ = example()
    store = StrategyDraftService(tmp_path)
    store.create(pack)
    store.validate(REVISION)
    before = files(tmp_path)
    status, _, answer = post(app, headers, "import", {"revision_id": REVISION, "pack": pack})
    assert (status, answer) == (200, {"status": "saved", "revision_id": REVISION, "state": "validated"})
    assert files(tmp_path) == before
    assert store.get(REVISION)["state"] == "validated" and not store.is_runnable(REVISION)


def test_a_replay_runs_the_saved_revision_in_isolated_paper_even_while_entries_are_frozen(workstation, tmp_path):
    app, headers = workstation
    pack, inputs = example()
    revision = saved(app, headers, pack)
    live_gate.engage_kill(tmp_path, reason="private", now=7)
    before = files(tmp_path)
    status, extra, receipt = post(app, headers, "replay", {"revision_id": revision, "inputs": inputs})
    assert (status, extra["cache-control"]) == (200, "no-store")
    # The library's own receipt for the saved pack, which is the same in any home: the route adds and drops nothing.
    assert receipt == joint_paper.replay(tmp_path / "elsewhere", pack, inputs)
    assert receipt["pack_sha256"] == revision and receipt["probability_yes"] == "0.55" and receipt["label"] is None
    assert [step["status"] for step in receipt["paper"]["sequence"]] == ["waiting", "filled", "settled"]
    assert post(app, headers, "replay", {"revision_id": revision, "inputs": inputs})[2] == receipt
    late = deepcopy(inputs)
    late["spot"]["candles"] = []
    skipped = post(app, headers, "replay", {"revision_id": revision, "inputs": late})[2]
    assert skipped["label"] == {"effect": "skipped", "reason": "no_available_close"}
    paper = skipped["paper"]
    assert (paper["status"], paper["reason"], paper["sequence"]) == ("skipped", "no_available_close", [])
    assert paper["probability_yes"] is paper["ledger_sha256"] is None
    # Nothing is written, armed or paid: the home holds the same files, the draft its state, the freeze stays.
    assert files(tmp_path) == before and not (tmp_path / "ops.sqlite").exists()
    assert StrategyDraftService(tmp_path).get(revision)["state"] == "draft"
    assert live_gate.kill_state(tmp_path).engaged


def _rewrite(store, revision, raw):
    store.revision_path(revision).write_bytes(raw)


def _details(store, revision, text):
    store.revision_path(revision).with_suffix(".meta.json").write_text(text, encoding="utf-8")


def _forge(store, revision, raw):
    """A revision filed under the digest of ``raw``, with a copy of the saved details."""
    path = store.revision_path(revision)
    forged = hashlib.sha256(raw).hexdigest()
    meta = json.loads(path.with_suffix(".meta.json").read_text(encoding="utf-8"))
    path.with_name(forged + ".json").write_bytes(raw)
    path.with_name(forged + ".meta.json").write_text(json.dumps({**meta, "revision_id": forged}), encoding="utf-8")
    return forged


def _directory(store, revision):
    path = store.revision_path(revision)
    path.unlink()
    path.mkdir()


def _remove(store, revision, *suffixes):
    path = store.revision_path(revision)
    for suffix in suffixes:
        path.with_suffix(suffix).unlink()


NOT_SAVED_CHANGES = {
    "never saved": lambda store, revision: digest({**example()[0], "decision_ms": 1796256000102}),
    "deleted": lambda store, revision: _remove(store, revision, ".json", ".meta.json"),
    "only its details left": lambda store, revision: _remove(store, revision, ".json"),
}
# A saved copy that is there but does not read as this complete draft. The draft store never rewrites a revision file
# it finds, so saving again cannot replace any of these.
DAMAGED_CHANGES = {
    "other bytes": lambda store, revision: _rewrite(
        store, revision, store.revision_path(revision).read_bytes().replace(b'"0.50"', b'"0.15"')
    ),
    "a trailing space": lambda store, revision: _rewrite(
        store, revision, store.revision_path(revision).read_bytes() + b" "
    ),
    "a repeated field under its own digest": lambda store, revision: _forge(
        store, revision, b'{"id":"CANARY",' + store.revision_path(revision).read_bytes()[1:]
    ),
    "invalid UTF-8 under its own digest": lambda store, revision: _forge(
        store, revision, store.revision_path(revision).read_bytes().replace(b"Synthetic", b"Synth\xffetic")
    ),
    "no saved details": lambda store, revision: store.revision_path(revision).with_suffix(".meta.json").unlink(),
    "damaged details": lambda store, revision: _details(store, revision, "{"),
    "details of another kind": lambda store, revision: _details(
        store, revision, json.dumps({"state": "deployed", "runnable": True})
    ),
    "a directory in its place": _directory,
}
CHANGES = {
    **{name: (change, "joint_revision_not_saved", NOT_SAVED) for name, change in NOT_SAVED_CHANGES.items()},
    **{name: (change, "joint_revision_damaged", DAMAGED) for name, change in DAMAGED_CHANGES.items()},
}


@pytest.mark.parametrize(("change", "code", "message"), CHANGES.values(), ids=CHANGES)
def test_a_revision_that_is_not_saved_or_whose_saved_copy_is_damaged_is_never_replayed(
    workstation, tmp_path, monkeypatch, change, code, message
):
    app, headers = workstation
    pack, inputs = example()
    revision = saved(app, headers, pack)
    store = StrategyDraftService(tmp_path)
    revision = change(store, revision) or revision
    replays = []
    monkeypatch.setattr(joint_paper, "replay", lambda *args: replays.append(args))
    answer = post(app, headers, "replay", {"revision_id": revision, "inputs": inputs})
    assert refused(answer, 409, code) == message
    assert replays == []


# The ways a saved revision can go that a save can mend, and those it cannot, each of the real revision.
REMOVED = ("deleted", "only its details left")
FILED = (
    "other bytes",
    "a trailing space",
    "no saved details",
    "damaged details",
    "details of another kind",
    "a directory in its place",
)


@pytest.mark.parametrize("name", REMOVED)
def test_a_revision_that_is_not_saved_any_more_can_be_saved_again_and_replayed(workstation, tmp_path, name):
    app, headers = workstation
    pack, inputs = example()
    revision = saved(app, headers, pack)
    NOT_SAVED_CHANGES[name](StrategyDraftService(tmp_path), revision)
    refused(post(app, headers, "replay", {"revision_id": revision, "inputs": inputs}), 409, "joint_revision_not_saved")
    assert post(app, headers, "import", {"revision_id": revision, "pack": pack})[0:3:2] == (
        200,
        {"status": "saved", "revision_id": revision, "state": "draft"},
    )
    assert post(app, headers, "replay", {"revision_id": revision, "inputs": inputs})[0] == 200


@pytest.mark.parametrize("name", FILED)
def test_saving_again_cannot_replace_a_damaged_saved_copy_and_says_how_it_can(workstation, tmp_path, name):
    app, headers = workstation
    pack, inputs = example()
    store = StrategyDraftService(tmp_path)
    revision = saved(app, headers, pack)
    assert store.validate(revision)["state"] == "validated"
    DAMAGED_CHANGES[name](store, revision)
    before = files(tmp_path)
    body = {"revision_id": revision, "pack": pack}
    for _ in range(2):
        assert refused(post(app, headers, "import", body), 409, "joint_revision_damaged") == DAMAGED
    # Nothing is repaired or overwritten.
    assert files(tmp_path) == before
    path = store.revision_path(revision)
    details = path.with_suffix(".meta.json")
    if details.exists():
        # The answer names <revision SHA-256>.json, because moving the details file beside it changes nothing.
        details.rename(tmp_path / details.name)
        assert refused(post(app, headers, "import", body), 409, "joint_revision_damaged") == DAMAGED
        (tmp_path / details.name).rename(details)
    # What the answer says works: with <revision SHA-256>.json moved out of the drafts folder, a save stores the
    # revision again, as a new draft: the validated state does not carry over.
    path.rename(tmp_path / path.name)
    assert post(app, headers, "import", body)[0:3:2] == (
        200,
        {"status": "saved", "revision_id": revision, "state": "draft"},
    )
    assert post(app, headers, "replay", {"revision_id": revision, "inputs": inputs})[0] == 200


@pytest.mark.parametrize("code", [errno.EACCES, errno.EIO], ids=["EACCES", "EIO"])
def test_a_saved_revision_the_system_cannot_read_is_unavailable_not_damaged(workstation, tmp_path, monkeypatch, code):
    app, headers = workstation
    pack, inputs = example()
    revision = saved(app, headers, pack)
    before = files(tmp_path)
    real_open = os.open

    def refusing(path, flags, *args, **kwargs):
        if str(path).endswith(revision + ".json"):
            raise OSError(code, os.strerror(code), str(path))
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", refusing)
    replays = []
    monkeypatch.setattr(joint_paper, "replay", lambda *args: replays.append(args))
    for action, body in (
        ("import", {"revision_id": revision, "pack": pack}),
        ("replay", {"revision_id": revision, "inputs": inputs}),
    ):
        assert refused(post(app, headers, action, body), 503, "joint_files_unavailable") == UNAVAILABLE, action
    monkeypatch.undo()
    assert replays == [] and files(tmp_path) == before


def test_a_save_that_cannot_write_the_details_names_the_revision_file_it_left(workstation, tmp_path, monkeypatch):
    app, headers = workstation
    pack, inputs = example()
    body = {"revision_id": REVISION, "pack": pack}
    real_write = kb_paths.atomic_write

    def full_disk(path, data, *args, **kwargs):
        if str(path).endswith(".meta.json"):
            raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC), str(path))
        return real_write(path, data, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(kb_paths, "atomic_write", full_disk)
        assert refused(post(app, headers, "import", body), 409, "joint_revision_damaged") == DAMAGED
    path = StrategyDraftService(tmp_path).revision_path(REVISION)
    assert [item.name for item in path.parent.iterdir()] == [path.name]
    # With space again, saving still cannot replace it, and what the answer says works.
    assert refused(post(app, headers, "import", body), 409, "joint_revision_damaged") == DAMAGED
    path.rename(tmp_path / path.name)
    assert post(app, headers, "import", body)[0:3:2] == (
        200,
        {"status": "saved", "revision_id": REVISION, "state": "draft"},
    )
    assert post(app, headers, "replay", {"revision_id": REVISION, "inputs": inputs})[0] == 200


@pytest.mark.parametrize(
    "raised",
    [FileNotFoundError, lambda name: OSError(errno.EIO, os.strerror(errno.EIO), name)],
    ids=["create finds a file missing", "create fails with an I/O error"],
)
@pytest.mark.parametrize("finishes", [True, False], ids=["the other save finishes", "the other save never finishes"])
def test_a_save_that_meets_another_save_between_its_two_files_reads_once_more_before_refusing(
    workstation, tmp_path, monkeypatch, finishes, raised
):
    app, headers = workstation
    pack, _ = example()
    real_create, real_get = StrategyDraftService.create, StrategyDraftService.get
    aside = tmp_path / "details-not-written-yet"
    reads = []

    def create(self, pack, **kwargs):
        # Another save of this revision has written the revision file but not its details yet.
        real_create(self, pack, **kwargs)
        details = self.revision_path(digest(pack)).with_suffix(".meta.json")
        details.rename(aside)
        raise raised(str(details))

    def get(self, revision_id):
        reads.append(revision_id)
        try:
            return real_get(self, revision_id)
        finally:
            if finishes and len(reads) == 1:
                aside.rename(self.revision_path(revision_id).with_suffix(".meta.json"))

    monkeypatch.setattr(StrategyDraftService, "create", create)
    monkeypatch.setattr(StrategyDraftService, "get", get)
    answer = post(app, headers, "import", {"revision_id": REVISION, "pack": pack})
    assert reads == [REVISION, REVISION]
    if finishes:
        # Saved only because both files read back as this draft, whatever the store call raised.
        assert answer[0:3:2] == (200, {"status": "saved", "revision_id": REVISION, "state": "draft"})
        path = StrategyDraftService(tmp_path).revision_path(REVISION)
        assert (
            path.read_bytes() == canonical(pack)
            and json.loads(path.with_suffix(".meta.json").read_text())["state"] == "draft"
        )
    else:
        assert refused(answer, 409, "joint_revision_damaged") == DAMAGED


def test_repeated_fields_invalid_utf8_and_oversized_requests_are_refused_in_the_shared_shape(workstation, tmp_path):
    app, headers = workstation
    pack, inputs = example()
    revision = saved(app, headers, pack)
    before = files(tmp_path)
    goods = {
        "inspect": {"pack": pack},
        "import": {"revision_id": revision, "pack": pack},
        "replay": {"revision_id": revision, "inputs": inputs},
    }
    for action, good in goods.items():
        raw = json.dumps(good).encode()
        nested = b'"pack": {' if action != "replay" else b'"inputs": {'
        for name, body in {
            "a repeated field": b'{"CANARY": 1, "CANARY": 2, ' + raw[1:],
            "a repeated nested field": raw.replace(nested, nested + b'"id": "CANARY", "id": "CANARY", ', 1),
            "a byte that is not UTF-8": raw.replace(b'": "', b'": "\xffCANARY', 1),
            "NaN": raw.replace(b": ", b': NaN, "CANARY": ', 1),
            "deep nesting": b"[" * 60_000,
            "not an object": b'["CANARY"]',
            "nothing": b"",
        }.items():
            status, extra, body = post(app, headers, action, body)
            assert status == 400 and set(body) == {"error"} and set(body["error"]) == {"code", "message"}, (
                action,
                name,
            )
            assert "CANARY" not in json.dumps(body) and extra["cache-control"] == "no-store", (action, name)
    for action, limit in (("inspect", PACK_LIMIT), ("import", PACK_LIMIT), ("replay", INPUTS_LIMIT)):
        # The largest body each route reads is read. One byte more is refused unread.
        assert post(app, headers, action, b" " * limit)[0] == 400, action
        refused(post(app, headers, action, b" " * (limit + 1)), 413, "payload_too_large")
    assert files(tmp_path) == before


def test_extra_fields_and_malformed_revisions_are_refused_before_the_store_is_read(workstation, tmp_path, monkeypatch):
    app, headers = workstation
    pack, inputs = example()
    reads = []
    monkeypatch.setattr(StrategyDraftService, "revision_path", lambda self, revision: reads.append(revision))
    for action, body, code in (
        ("inspect", {"pack": pack, "arm": True}, "invalid_joint_pack"),
        ("inspect", {}, "invalid_joint_pack"),
        ("import", {"pack": pack, "revision_id": REVISION, "live": True}, "invalid_joint_pack"),
        ("import", {"pack": pack, "revision_id": "../CANARY"}, "invalid_joint_pack"),
        ("import", {"pack": pack, "revision_id": REVISION.upper()}, "invalid_joint_pack"),
        ("replay", {"inputs": inputs, "revision_id": "../CANARY"}, INVALID_INPUTS),
        ("replay", {"inputs": inputs, "revision_id": None}, INVALID_INPUTS),
        ("replay", {"inputs": inputs, "revision_id": REVISION, "arm": True}, INVALID_INPUTS),
    ):
        refused(post(app, headers, action, body), 400, code)
    assert reads == [] and not (tmp_path / "drafts").exists()


def test_inputs_that_do_not_fit_the_saved_pack_are_refused_with_fixed_words(workstation):
    app, headers = workstation
    pack, inputs = example()
    revision = saved(app, headers, pack)
    unknown = {"revision_id": revision, "inputs": {**inputs, "CANARY": 1}}
    assert refused(post(app, headers, "replay", unknown), 400, INVALID_INPUTS) == (
        "Supply exactly one event recording and one spot history."
    )
    foreign = deepcopy(inputs)
    foreign["recording"]["source"] = "CANARY"
    malformed = refused(post(app, headers, "replay", {"revision_id": revision, "inputs": foreign}), 400, INVALID_INPUTS)
    assert malformed == "Check the event recording and the spot history."
    # A pack written for other contract terms names them by digest. The recording's terms are not those.
    other = saved(app, headers, {**pack, "rules_digest": "1" * 64})
    terms = refused(post(app, headers, "replay", {"revision_id": other, "inputs": inputs}), 400, INVALID_INPUTS)
    assert terms == "The recorded contract terms are not the ones this pack names."


def test_a_withheld_forecast_or_a_locked_holdout_blocks_the_replay_without_showing_it(workstation, tmp_path, fixture):
    app, headers = workstation
    _, clock, client, _ = fixture
    locked_registry(tmp_path, client, clock)
    pack, inputs = example()
    withheld = deepcopy(pack)
    withheld["event_contract"]["market"]["market_id"] = "TEST"
    tested = deepcopy(inputs)
    tested["recording"]["market_id"] = "TEST"
    for row in tested["recording"]["observations"]:
        row["market"]["id"]["market_ticker"] = "TEST"
    revision = saved(app, headers, withheld)
    before = files(tmp_path)
    status, _, receipt = post(app, headers, "replay", {"revision_id": revision, "inputs": tested})
    assert status == 200 and receipt["label"] == {"effect": "blocked", "reason": "forecast_withheld"}
    assert receipt["probe"] is receipt["probability_yes"] is receipt["contract_sha256"] is None
    assert (receipt["paper"]["status"], receipt["paper"]["sequence"]) == ("blocked", [])
    # Nothing of the withheld forecast reaches the answer.
    assert "declared model" not in json.dumps(receipt) and "fit-1" not in json.dumps(receipt)
    assert files(tmp_path) == before
    record_holdout_lock(
        tmp_path,
        HoldoutLockKey(pack["id"], "kraken", "BTCUSD", "1h"),
        holdout_from_ms=NOW - 10,
        holdout_to_ms=NOW + 1000,
        locked_at="2026-12-13T00:00:00Z",
        job_id="x",
        run_id=None,
    )
    revision = saved(app, headers, pack)
    before = files(tmp_path)
    status, _, receipt = post(app, headers, "replay", {"revision_id": revision, "inputs": inputs})
    assert status == 200 and receipt["label"] == {"effect": "blocked", "reason": "holdout_overlap"}
    assert receipt["probe"] is receipt["probability_yes"] is None and receipt["paper"]["sequence"] == []
    assert files(tmp_path) == before


def test_unreadable_forecast_records_or_holdout_locks_refuse_the_replay_as_unavailable(workstation, tmp_path):
    app, headers = workstation
    pack, inputs = example()
    revision = saved(app, headers, pack)
    body = {"revision_id": revision, "inputs": inputs}
    holdout_locks_path(tmp_path).parent.mkdir(parents=True, exist_ok=True)
    holdout_locks_path(tmp_path).write_text("{", encoding="utf-8")
    assert refused(post(app, headers, "replay", body), 503, "holdout_locks_unreadable") == (
        "The local holdout locks could not be read."
    )
    holdout_locks_path(tmp_path).unlink()
    (tmp_path / "ops.sqlite").write_bytes(b"CANARY: not a store")
    assert refused(post(app, headers, "replay", body), 503, "forecasts_unavailable") == (
        "The local forecast records could not be read."
    )


@pytest.mark.parametrize("action", ["inspect", "import", "replay"])
def test_a_refused_caller_is_turned_away_before_any_body_is_read(workstation, action):
    served, headers = workstation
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
    bodies = {
        "too large": b" " * (INPUTS_LIMIT + 1),
        "not JSON": b"{",
        "a repeated key": b'{"pack": {}, "pack": {}}',
    }
    for caller, sent in callers.items():
        for kind, raw in bodies.items():
            status, _, body = post(app, sent, action, raw)
            assert (status, set(body)) == (403, {"detail"}), (caller, kind)
            assert "http.request" not in taken, (caller, kind)
    # Let in, the same bodies meet their own checks.
    assert [post(app, headers, action, raw)[0] for raw in bodies.values()] == [413, 400, 400]
    assert "http.request" in taken


def test_the_store_the_replay_and_each_answer_stay_off_the_event_loop(workstation, monkeypatch):
    from krellbot.api import joint as joint_api

    app, headers = workstation
    pack, inputs = example()
    seen = []

    def where():
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return "worker thread"
        return "event loop"

    def watched(name, function):
        def run(*args, **kwargs):
            seen.append((name, where()))
            return function(*args, **kwargs)

        return run

    render = JSONResponse.render

    def rendered(self, content):
        if isinstance(content, dict) and ("revision_id" in content or "receipt_sha256" in content):
            seen.append(("answer", where()))
        return render(self, content)

    monkeypatch.setattr(joint_api, "check_joint", watched("lint", joint_api.check_joint))
    monkeypatch.setattr(StrategyDraftService, "create", watched("save", StrategyDraftService.create))
    monkeypatch.setattr(StrategyDraftService, "get", watched("read", StrategyDraftService.get))
    monkeypatch.setattr(joint_paper, "replay", watched("replay", joint_paper.replay))
    monkeypatch.setattr(JSONResponse, "render", rendered)
    revision = saved(app, headers, pack)
    assert post(app, headers, "replay", {"revision_id": revision, "inputs": inputs})[0] == 200
    assert {name for name, _ in seen} == {"lint", "save", "read", "replay", "answer"}
    assert {place for _, place in seen} == {"worker thread"}


def test_the_saved_revision_is_the_one_the_inspection_named_byte_for_byte(workstation, tmp_path):
    app, headers = workstation
    pack, _ = example()
    revision = saved(app, headers, pack)
    stored = StrategyDraftService(tmp_path).revision_path(revision).read_bytes()
    assert stored == canonical(pack) and revision == REVISION
