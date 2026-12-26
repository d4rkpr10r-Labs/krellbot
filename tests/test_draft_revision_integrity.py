"""A saved revision is used only while its file holds the bytes its id names.

A revision's id is the sha256 of the bytes the draft store saved. When the
file is later replaced (other valid rules) or damaged, nothing may show,
validate, research, export, import over or paper-start it under that id:
each refuses with ``revision_changed`` in plain words that name the file.
The store never writes over it (ADR 1305); the steps the words give, moving
the file out and saving again, work with one saved revision or several, in
Strategies, Markets and an import alike. One read of the bytes, checked
against the id, is what every use runs, so a file swapped after that check
is never read again. A file that cannot be read is refused in plain words
too. A revision of any size is read as before, but a paper run refuses one
over 1 MiB (ADR 0625), in words of its own. An id that is not a digest names
no revision. The metadata beside a revision is not sealed, as before: a
change there alone leaves the revision usable.

Every candle below is synthetic local data, never market data, and every
number is a backtest fixture, never market performance.
"""

from __future__ import annotations

import hashlib
import json
import os
from decimal import Decimal
from pathlib import Path

import pytest

from krellbot.agent import arm_registry
from krellbot.agent.actors import KRELL, Actor
from krellbot.agent.core import AgentToolCore
from krellbot.agent.tools_research import register_research_tools
from krellbot.api.jobs import JobManager
from krellbot.application import strategy_bundle
from krellbot.application.paper import PaperService
from krellbot.application.research_batch import member_message
from krellbot.application.research_sweep import sweep_message
from krellbot.application.research_walk_forward import WALK_FORWARD_PACK_UNREADABLE_MESSAGE
from krellbot.application.strategy import (
    MAX_REVISION_BYTES,
    REVISION_TOO_LARGE_FOR_PAPER_MESSAGE,
    RevisionUnreadable,
    StrategyDraftService,
    revision_changed_message,
    revision_unreadable_message,
)
from krellbot.backtest.receipt import pack_sha256 as receipt_pack_sha256
from krellbot.config import load_config
from krellbot.mcp import McpTools
from krellbot.strategy_ir.v1 import strip_editor
from tests.test_joint_paper_replay import example as _joint_example
from tests.test_joint_workstation import DAMAGED as JOINT_DAMAGED
from tests.test_joint_workstation import post as _joint_post
from tests.test_joint_workstation import refused as _joint_refused
from tests.test_joint_workstation import saved as _joint_saved
from tests.test_krell_arm_card_risk import _arm as _krell_arm
from tests.test_krell_arm_card_risk import _core as _krell_core
from tests.test_live_preflight_order_check_answers_truthfully import _no_network, preflight  # noqa: F401
from tests.test_live_preflight_order_check_answers_truthfully import _validated_revision as _preflight_revision
from tests.test_markets_read_api import call as _markets_call
from tests.test_markets_read_api import session as _markets_session
from tests.test_ns06_api import TEST_PORT, _post_json, asgi_call
from tests.test_ns08_strategy_drafts import (
    _arm_by_rev,
    _auth_headers,
    _bootstrap_via_test,
    _build_app,
    _post_draft,
    _put_draft,
    _valid_pack_dict,
    _validate_draft,
)
from tests.test_recurring_spot_orders import plan
from tests.test_research_run_identity import HOUR_MS, _pack, _write_csv
from tests.test_research_sweep_trial_ledger import _inputs as _sweep_inputs
from tests.test_research_sweep_trial_ledger import _sweep as _sweep_payload
from tests.test_research_walk_forward import _walk_forward as _walk_forward_payload
from tests.test_research_walk_forward import _wf_inputs
from tests.test_running_revision_compare import PROMPT_S, _answered_within, _release_pipe_readers

pytestmark = pytest.mark.usefixtures("fresh_keyring")

CHANGED = "revision_changed"
UNREADABLE = "revision_unreadable"
TOO_LARGE = "revision_too_large_for_paper"
CURSOR = Actor.mcp("cursor")


def _canonical(pack: dict) -> bytes:
    return json.dumps(pack, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _other_rules(pack: dict) -> dict:
    """The same strategy with another stop: valid rules that are not the saved revision."""

    other = json.loads(json.dumps(pack))
    other["risk"]["stop"] = {"type": "pct", "pct": 9}
    return other


# How a saved revision's file can change after it was checked: other valid rules, or damaged bytes.
def _replace_with_other_rules(path: Path) -> None:
    path.write_bytes(_canonical(_other_rules(json.loads(path.read_bytes()))))


def _damage(path: Path) -> None:
    path.write_bytes(path.read_bytes()[:-1])


CHANGES = {"other rules": _replace_with_other_rules, "damaged bytes": _damage}


def _make_unreadable(path: Path) -> Path:
    """Put a folder where the revision's file was, as no other program can make a file unreadable on every system.

    Returns where the file was moved, so a test can make it a file again.
    """

    kept = path.with_name(path.name + ".kept")
    path.rename(kept)
    path.mkdir()
    return kept


def _restore(path: Path, kept: Path) -> None:
    path.rmdir()
    kept.rename(path)


def _move_out(home: Path, path: Path) -> None:
    """Move a revision's file out of the drafts folder, keeping it to look at, as the refusal's words say."""

    kept = home / "kept"
    kept.mkdir(exist_ok=True)
    path.rename(kept / path.name)


def _headers(csrf: str, session: str) -> list[tuple[str, str]]:
    return [("Host", f"127.0.0.1:{TEST_PORT}"), *_auth_headers(csrf, session)]


def _get(app, path: str, csrf: str, session: str) -> tuple[int, dict]:
    status, _h, body, _c = asgi_call(app, method="GET", path=path, headers=_headers(csrf, session))
    return status, json.loads(body)


def _validated_revision(app, csrf: str, session: str, pack: dict) -> str:
    status, body = _post_draft(app, csrf, session, pack)
    assert status == 200, body
    revision = json.loads(body)["revision_id"]
    status, body = _validate_draft(app, csrf, session, revision)
    assert (status, json.loads(body)["state"]) == (200, "validated"), body
    return revision


def _files(home: Path) -> dict[str, bytes]:
    return {path.relative_to(home).as_posix(): path.read_bytes() for path in sorted(home.rglob("*")) if path.is_file()}


def _drafts(home: Path) -> dict[str, bytes]:
    return {name: data for name, data in _files(home).items() if name.startswith("drafts/")}


# ---------------------------------------------------------------------------
# The workstation's draft routes
# ---------------------------------------------------------------------------


def _reads(app, csrf: str, session: str, revision: str) -> dict:
    """The draft routes that use a saved revision as it is: open, validate and save its layout."""

    path = f"/api/v1/strategies/drafts/{revision}"
    return {
        "open": _get(app, path, csrf, session),
        "validate": _validate_draft(app, csrf, session, revision),
        "save layout": _post_json(
            app, f"{path}/editor", {"editor": {"layout": {}}}, headers=_auth_headers(csrf, session)
        )[0:3:2],
    }


def _assert_refused(answers: dict, home: Path, code: str, message: str) -> None:
    for name, (status, body) in answers.items():
        decoded = body if isinstance(body, dict) else json.loads(body)
        assert (status, decoded["code"], decoded["message"]) == (409, code, message), name
        # Plain words: they name the revision's file, never a path or the home.
        assert str(home) not in decoded["message"] and "drafts/" not in decoded["message"], name


@pytest.mark.parametrize("change", CHANGES.values(), ids=CHANGES)
def test_every_draft_route_refuses_a_revision_whose_file_changed(home: Path, change) -> None:
    app = _build_app(home)
    csrf, session = _bootstrap_via_test(app)
    revision = _validated_revision(app, csrf, session, _valid_pack_dict())
    change(StrategyDraftService(home).revision_path(revision))
    before = _drafts(home)
    _assert_refused(_reads(app, csrf, session, revision), home, CHANGED, revision_changed_message(revision))
    # Nothing was approved or laid out over the changed file.
    assert _drafts(home) == before

    query = f"venue=kraken&revision_id={revision}&paper_balance=1000"
    status, preview = _get(app, f"/api/v1/paper/size-preview?{query}", csrf, session)
    assert (status, preview["code"], preview["detail"]) == (400, CHANGED, revision_changed_message(revision))


def _usable_again(app, csrf: str, session: str, home: Path, revision: str, pack: dict) -> None:
    """The revision opens with its own rules, validates and starts a paper run."""

    status, opened = _get(app, f"/api/v1/strategies/drafts/{revision}", csrf, session)
    assert (status, opened["pack"]) == (200, pack), opened
    status, body = _validate_draft(app, csrf, session, revision)
    assert (status, json.loads(body)["state"]) == (200, "validated"), body
    status, body = _arm_by_rev(app, csrf, session, revision)
    assert (status, json.loads(body)["code"]) == (200, "armed"), body
    (armed,) = load_config(home).armed
    assert armed.pack_sha256 == revision


SAVES = ["save as new", "save from the editor that has it open", "save its rules from an earlier revision"]


@pytest.mark.parametrize("change", CHANGES.values(), ids=CHANGES)
@pytest.mark.parametrize("save", SAVES)
def test_a_changed_revision_saves_again_as_a_new_draft_once_its_file_is_moved_out(home: Path, change, save) -> None:
    app = _build_app(home)
    csrf, session = _bootstrap_via_test(app)
    first = _validated_revision(app, csrf, session, _valid_pack_dict())
    pack, revision, parent = _valid_pack_dict(), first, None
    if save == "save its rules from an earlier revision":
        # Several saved revisions: the one that changes was saved from the first, which the editor has open.
        pack = {**pack, "label": "Later"}
        revision = json.loads(_put_draft(app, csrf, session, first, pack)[1])["revision_id"]
        assert json.loads(_validate_draft(app, csrf, session, revision)[1])["state"] == "validated"
        parent = first
    sends = {
        "save as new": lambda: _post_draft(app, csrf, session, pack),
        "save from the editor that has it open": lambda: _put_draft(app, csrf, session, revision, pack),
        "save its rules from an earlier revision": lambda: _put_draft(app, csrf, session, first, pack),
    }
    path = StrategyDraftService(home).revision_path(revision)
    change(path)
    before = _drafts(home)

    # Refused in words that name the changed file, and nothing is written over it (ADR 1305).
    words = revision_changed_message(revision)
    _assert_refused({save: sends[save]()}, home, CHANGED, words)
    assert _drafts(home) == before
    # Step by step, what the words say: move <id>.json out of the drafts folder, then save it again.
    assert f"Move {revision}.json out of the drafts folder in the Krellbot home" in words
    assert words.endswith("then save it again as a new draft.")
    _move_out(home, path)
    status, body = sends[save]()
    summary = json.loads(body)
    assert (status, summary["revision_id"], summary["outcome"]) == (200, revision, "created"), body
    assert (summary["state"], summary["parent_revision_id"], summary["pack"]) == ("draft", parent, pack)
    assert path.read_bytes() == _canonical(pack)
    # No other saved revision was written.
    assert {name: data for name, data in _drafts(home).items() if revision not in name} == {
        name: data for name, data in before.items() if revision not in name
    }
    _usable_again(app, csrf, session, home, revision, pack)


# How a saved joint revision's file can change: another prior (valid rules that are not the revision), or damage.
JOINT_CHANGES = {
    "other rules": lambda path: path.write_bytes(path.read_bytes().replace(b'"0.50"', b'"0.15"')),
    "damaged bytes": _damage,
}


@pytest.mark.parametrize("change", JOINT_CHANGES.values(), ids=JOINT_CHANGES)
def test_markets_and_strategies_give_one_changed_joint_revision_the_same_steps_and_both_work(
    home: Path, change
) -> None:
    app = _build_app(home)
    headers = _markets_session(app)
    pack, inputs = _joint_example()
    revision = _joint_saved(app, headers, pack)
    path = StrategyDraftService(home).revision_path(revision)
    change(path)
    before = _drafts(home)

    status, _h, opened = _markets_call(app, f"/api/v1/strategies/drafts/{revision}", headers)
    assert (status, opened["code"]) == (409, CHANGED), opened
    body = {"revision_id": revision, "pack": pack}
    markets = _joint_refused(_joint_post(app, headers, "import", body), 409, "joint_revision_damaged")
    assert markets == JOINT_DAMAGED
    # The same file and the same steps: Markets names it by its kind, Strategies by its id.
    step = ".json out of the drafts folder in the Krellbot home"
    assert f"{revision}{step}" in opened["message"] and f"<revision SHA-256>{step}" in markets
    assert opened["message"].endswith("then save it again as a new draft.")
    assert markets.endswith("then save it again as a new draft.")
    assert _drafts(home) == before
    _move_out(home, path)
    saved = _joint_post(app, headers, "import", body)
    assert saved[0:3:2] == (200, {"status": "saved", "revision_id": revision, "state": "draft"})
    status, _h, opened = _markets_call(app, f"/api/v1/strategies/drafts/{revision}", headers)
    assert (status, opened["revision_id"], opened["pack"]) == (200, revision, pack), opened
    assert _joint_post(app, headers, "replay", {"revision_id": revision, "inputs": inputs})[0] == 200


@pytest.mark.parametrize("change", CHANGES.values(), ids=CHANGES)
@pytest.mark.parametrize("others", [0, 1], ids=["one saved revision", "two saved revisions"])
def test_other_rules_save_as_a_new_revision_even_from_a_changed_one(home: Path, change, others) -> None:
    # The editor saves from the revision it has open, here the changed one: the parent's file is not read.
    app = _build_app(home)
    csrf, session = _bootstrap_via_test(app)
    pack = _valid_pack_dict()
    revision = _validated_revision(app, csrf, session, pack)
    sibling = None
    if others:
        status, body = _put_draft(app, csrf, session, revision, {**pack, "label": "Another revision"})
        sibling = json.loads(body)["revision_id"]
    change(StrategyDraftService(home).revision_path(revision))
    untouched = {name: data for name, data in _drafts(home).items() if revision not in name}

    new_pack = {**_other_rules(pack), "label": "Saved again"}
    status, body = _put_draft(app, csrf, session, revision, new_pack)
    summary = json.loads(body)
    assert (status, summary["outcome"], summary["parent_revision_id"]) == (200, "created", revision), body
    assert summary["revision_id"] not in (revision, sibling)
    assert summary["revision_id"] == hashlib.sha256(_canonical(new_pack)).hexdigest()
    _usable_again(app, csrf, session, home, summary["revision_id"], new_pack)
    # The changed revision is still refused, and no other file was written over.
    _assert_refused(_reads(app, csrf, session, revision), home, CHANGED, revision_changed_message(revision))
    assert {name: data for name, data in _drafts(home).items() if name in untouched} == untouched


def test_a_revision_file_that_cannot_be_read_is_refused_in_words_that_name_it(home: Path) -> None:
    app = _build_app(home)
    csrf, session = _bootstrap_via_test(app)
    pack = _valid_pack_dict()
    revision = _validated_revision(app, csrf, session, pack)
    path = StrategyDraftService(home).revision_path(revision)
    kept = _make_unreadable(path)
    words = revision_unreadable_message(revision)

    answers = {
        **_reads(app, csrf, session, revision),
        "save again": _post_draft(app, csrf, session, pack),
        "save unchanged": _put_draft(app, csrf, session, revision, pack),
    }
    _assert_refused(answers, home, UNREADABLE, words)
    status, body = _arm_by_rev(app, csrf, session, revision)
    decoded = json.loads(body)
    assert (status, decoded["code"], decoded["message"], decoded["effect"]) == (409, UNREADABLE, words, "refused")
    assert load_config(home).armed == [] and path.is_dir()
    # What the words say: it may not be a normal file, so check it where it is; once it is one again, it is used.
    assert "may not be a normal file" in words
    assert f"Check {revision}.json in the drafts folder in the Krellbot home" in words
    _restore(path, kept)
    _usable_again(app, csrf, session, home, revision, pack)


def test_a_revision_file_that_grows_while_it_is_read_is_unreadable(home: Path, monkeypatch) -> None:
    store = StrategyDraftService(home)
    pack = _valid_pack_dict()
    revision = store.create(pack)["revision_id"]
    taken = os.fstat

    def before_its_last_byte(fd: int) -> os.stat_result:
        # The size the open file had before one more byte was written to it.
        found = taken(fd)
        return os.stat_result((*found[:6], found.st_size - 1, *found[7:10]))

    with monkeypatch.context() as growing:
        growing.setattr(os, "fstat", before_its_last_byte)
        with pytest.raises(RevisionUnreadable):
            store.checked_revision(revision)
    assert store.checked_revision(revision)[2] == pack


def test_a_change_to_the_metadata_alone_leaves_the_revision_usable(home: Path) -> None:
    # The metadata is not sealed (as before this check): only the revision's bytes must hash to its id.
    app = _build_app(home)
    csrf, session = _bootstrap_via_test(app)
    pack = _valid_pack_dict()
    revision = _validated_revision(app, csrf, session, pack)
    meta = StrategyDraftService(home).revision_path(revision).with_suffix(".meta.json")
    meta.write_text(json.dumps({**json.loads(meta.read_text()), "created_at": "2026-01-01T00:00:00Z"}))
    status, body = _get(app, f"/api/v1/strategies/drafts/{revision}", csrf, session)
    assert (status, body["revision_id"], body["pack"], body["created_at"]) == (
        200,
        revision,
        pack,
        "2026-01-01T00:00:00Z",
    )
    status, armed = _arm_by_rev(app, csrf, session, revision)
    assert (status, json.loads(armed)["code"]) == (200, "armed")


@pytest.mark.parametrize(
    "pack",
    [_valid_pack_dict(), plan()],
    ids=["spot", "spot plan"],
)
def test_revisions_saved_by_the_store_keep_hashing_to_their_ids(home: Path, pack: dict) -> None:
    # The store has written each revision once, as these canonical bytes under their sha256, since its first
    # release: a revision saved before this check reads, validates and arms as it did.
    store = StrategyDraftService(home)
    revision = store.create({**pack, "editor": {"layout": {"a": 1}}})["revision_id"]
    path = store.revision_path(revision)
    assert hashlib.sha256(path.read_bytes()).hexdigest() == revision
    assert path.read_bytes() == _canonical(pack)
    assert store.checked_revision(revision) == (path, _canonical(pack), pack)
    assert store.validate(revision)["state"] == "validated"
    assert store.pack_for_arm(revision) == (path, pack)


# ---------------------------------------------------------------------------
# Starting a paper run
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("change", CHANGES.values(), ids=CHANGES)
def test_a_paper_start_refuses_a_revision_whose_file_changed(home: Path, change) -> None:
    app = _build_app(home)
    csrf, session = _bootstrap_via_test(app)
    revision = _validated_revision(app, csrf, session, _valid_pack_dict())
    change(StrategyDraftService(home).revision_path(revision))
    status, body = _arm_by_rev(app, csrf, session, revision)
    decoded = json.loads(body)
    assert (status, decoded["code"], decoded["message"], decoded["effect"]) == (
        409,
        CHANGED,
        revision_changed_message(revision),
        "refused",
    )
    assert load_config(home).armed == []
    assert not (home / "agent-packs").exists()


def test_a_file_replaced_after_the_check_is_never_what_a_paper_start_arms(home: Path, monkeypatch) -> None:
    app = _build_app(home)
    csrf, session = _bootstrap_via_test(app)
    revision = _validated_revision(app, csrf, session, _valid_pack_dict())
    path = StrategyDraftService(home).revision_path(revision)
    real_arm = PaperService.arm

    def replaced_first(self, pack_path, **kwargs):  # the draft file changes once every check has passed
        _replace_with_other_rules(path)
        return real_arm(self, pack_path, **kwargs)

    monkeypatch.setattr(PaperService, "arm", replaced_first)
    status, body = _arm_by_rev(app, csrf, session, revision)
    assert (status, json.loads(body)["code"]) == (200, "armed"), body
    (armed,) = load_config(home).armed
    # What arms is a copy of the checked bytes, never the draft file read again.
    assert armed.pack_sha256 == revision
    assert Path(armed.pack_path) == home / "agent-packs" / f"{revision}.json"
    assert Path(armed.pack_path).read_bytes() == _canonical(_valid_pack_dict())
    # A revision whose file no longer holds its bytes is not marked deployed.
    assert StrategyDraftService(home).get(revision)["state"] == "validated"


def test_a_file_replaced_between_the_store_check_and_the_copy_is_refused(home: Path, monkeypatch) -> None:
    app = _build_app(home)
    csrf, session = _bootstrap_via_test(app)
    revision = _validated_revision(app, csrf, session, _valid_pack_dict())
    path = StrategyDraftService(home).revision_path(revision)
    real = StrategyDraftService.pack_for_arm

    def replaced_after(self, revision_id):
        answer = real(self, revision_id)
        _replace_with_other_rules(path)
        return answer

    monkeypatch.setattr(StrategyDraftService, "pack_for_arm", replaced_after)
    status, body = _arm_by_rev(app, csrf, session, revision)
    assert (status, json.loads(body)["code"]) == (409, CHANGED), body
    assert load_config(home).armed == []


def test_a_revision_whose_file_changes_during_the_apply_check_is_refused_as_not_runnable(
    home: Path, monkeypatch
) -> None:
    # Applying a revision to a paper run already refuses a changed file as not runnable; a change just after that
    # check is refused in the same words, before any run is read.
    app = _build_app(home)
    csrf, session = _bootstrap_via_test(app)
    revision = _validated_revision(app, csrf, session, _valid_pack_dict())
    path = StrategyDraftService(home).revision_path(revision)
    real = StrategyDraftService.running_revision_id

    def replaced_after(self, pack_path, pack_sha256):
        answer = real(self, pack_path, pack_sha256)
        _replace_with_other_rules(path)
        return answer

    monkeypatch.setattr(StrategyDraftService, "running_revision_id", replaced_after)
    body = {"venue": "kraken", "pair": "SUIUSD", "revision_id": revision, "running_revision_id": "0" * 64}
    status, _h, raw, _c = _post_json(app, "/api/v1/paper/apply-revision", body, headers=_auth_headers(csrf, session))
    assert (status, json.loads(raw)["code"]) == (403, "draft_not_runnable"), raw


def test_a_run_armed_before_its_draft_file_changed_is_left_as_it_is(home: Path) -> None:
    # A run armed from the draft file itself, as every web start was before this check, keeps its record and stays
    # listed when that file later changes: no check here reads a run that is already armed.
    app = _build_app(home)
    csrf, session = _bootstrap_via_test(app)
    revision = _validated_revision(app, csrf, session, _valid_pack_dict())
    path = StrategyDraftService(home).revision_path(revision)
    armed = PaperService(home).arm(path, venue="kraken", mode="paper", paper_balance=Decimal(1000))
    assert armed.ok, armed
    config = (home / "config.json").read_bytes()
    _replace_with_other_rules(path)
    status, listed = _get(app, "/api/v1/paper/armed", csrf, session)
    assert status == 200, listed
    assert [(row["pack_id"], row["venue"], row["pair"]) for row in listed["records"]] == [
        ("trend-follow", "kraken", "SUIUSD")
    ]
    assert (home / "config.json").read_bytes() == config


@pytest.mark.parametrize("blocker", ["a folder", "a copy the system will not replace"])
def test_a_paper_start_whose_copy_cannot_be_saved_names_it_and_starts_once_it_is_moved_out(
    home: Path, monkeypatch, blocker
) -> None:
    app = _build_app(home)
    csrf, session = _bootstrap_via_test(app)
    revision = _validated_revision(app, csrf, session, _valid_pack_dict())
    copy = home / "agent-packs" / f"{revision}.json"  # where the start saves its copy of the checked bytes
    if blocker == "a folder":
        copy.mkdir(parents=True)
    else:
        # A damaged copy that the system refuses to replace, as Windows refuses a read-only file.
        copy.parent.mkdir(parents=True)
        copy.write_bytes(b"{}")
        real = arm_registry._write_unique_then_replace

        def refused_over_a_file(path: Path, raw: bytes) -> None:
            if path.exists():
                raise PermissionError(13, "Access is denied", str(path))
            real(path, raw)

        monkeypatch.setattr(arm_registry, "_write_unique_then_replace", refused_over_a_file)
    status, body = _arm_by_rev(app, csrf, session, revision)
    decoded = json.loads(body)
    assert (status, decoded["code"], decoded["effect"]) == (409, "pack_copy_failed", "refused"), body
    assert decoded["message"].startswith("Krellbot couldn't save the copy of this revision that a paper run starts")
    assert str(home) not in decoded["message"]
    assert load_config(home).armed == []
    # What the words say: with that file moved out of the agent-packs folder, the start works.
    assert f"If the agent-packs folder in the Krellbot home holds {revision}.json, move it out" in decoded["message"]
    copy.rename(home / "moved-out")
    status, body = _arm_by_rev(app, csrf, session, revision)
    assert (status, json.loads(body)["code"]) == (200, "armed"), body
    assert copy.read_bytes() == _canonical(_valid_pack_dict())


@pytest.mark.parametrize("found", ["damaged bytes", "a larger file", "a named pipe"])
def test_a_paper_start_copy_replaces_whatever_holds_its_name_without_waiting_on_it(home: Path, found) -> None:
    raw = _canonical(_valid_pack_dict())
    copy = arm_registry.snapshot_dir(home) / f"{hashlib.sha256(raw).hexdigest()}.json"
    copy.parent.mkdir(parents=True)
    if found == "a named pipe":
        if not hasattr(os, "mkfifo"):
            pytest.skip("named pipes (os.mkfifo) are POSIX only")
        os.mkfifo(copy)
    else:
        copy.write_bytes(raw[:-1] if found == "damaged bytes" else raw + b" ")
    # The copy there is read only as a regular file of at most the copy's own size: never waited on or loaded.
    answer = _answered_within(
        PROMPT_S, lambda: arm_registry.snapshot_pack(home, raw), unblock=lambda: _release_pipe_readers(copy)
    )
    assert answer == copy and copy.read_bytes() == raw


def _large(pack: dict, name_length: int) -> dict:
    """``pack`` with its one indicator renamed to ``name_length`` letters: valid rules far over a mebibyte."""

    ((old_name, indicator),) = pack["indicators"].items()
    name = "s" * name_length
    text = json.dumps({key: value for key, value in pack.items() if key != "indicators"})
    larger = json.loads(text.replace(f'"{old_name}"', f'"{name}"'))
    larger["indicators"] = {name: indicator}
    return larger


def test_a_revision_over_a_mebibyte_saves_opens_validates_and_researches_but_paper_starts_refuse_it_plainly(
    home: Path,
) -> None:
    # The store has never bounded a revision's size: the check reads it whole, however large.
    app = _build_app(home)
    csrf, session = _bootstrap_via_test(app)
    pack = _large(_valid_pack_dict(), 400_000)
    assert len(_canonical(pack)) > MAX_REVISION_BYTES
    status, body = _post_draft(app, csrf, session, pack)
    assert (status, json.loads(body)["outcome"]) == (200, "created")
    revision = json.loads(body)["revision_id"]
    status, opened = _get(app, f"/api/v1/strategies/drafts/{revision}", csrf, session)
    assert (status, opened["pack"]) == (200, pack)
    status, body = _validate_draft(app, csrf, session, revision)
    assert (status, json.loads(body)["state"]) == (200, "validated"), body
    assert json.loads(_post_draft(app, csrf, session, pack)[1])["outcome"] == "existing"
    status, body = _put_draft(app, csrf, session, revision, {**pack, "label": "Larger again"})
    assert (status, json.loads(body)["outcome"]) == (200, "created")

    # A paper run reads at most 1 MiB of its strategy on each check, so it cannot run this one (ADR 0625). Each way
    # to put it on paper says so, with the limit, and starts, applies and copies nothing.
    assert "larger than 1 MiB" in REVISION_TOO_LARGE_FOR_PAPER_MESSAGE
    status, body = _arm_by_rev(app, csrf, session, revision)
    started = json.loads(body)
    assert (status, started["ok"], started["code"], started["effect"]) == (200, False, TOO_LARGE, "refused"), body
    assert started["message"] == REVISION_TOO_LARGE_FOR_PAPER_MESSAGE
    apply = {"venue": "kraken", "pair": "SUIUSD", "revision_id": revision, "running_revision_id": "0" * 64}
    status, _h, raw, _c = _post_json(app, "/api/v1/paper/apply-revision", apply, headers=_auth_headers(csrf, session))
    assert (status, json.loads(raw)["code"], json.loads(raw)["message"]) == (
        403,
        TOO_LARGE,
        REVISION_TOO_LARGE_FOR_PAPER_MESSAGE,
    ), raw
    krell = _krell_core(home).call(KRELL, "paper_arm", _krell_arm(revision))
    assert (krell["ok"], krell["code"], krell["message"]) == (False, TOO_LARGE, REVISION_TOO_LARGE_FOR_PAPER_MESSAGE)
    assert load_config(home).armed == [] and not (home / "agent-packs").exists()

    research_pack = _large(_pack(strategy_id="synthetic-large-revision"), 400_000)
    researched = StrategyDraftService(home).create(research_pack)["revision_id"]
    outcome = _research(home, researched)
    assert outcome["ok"] is True, outcome
    assert outcome["run_identity"]["pack_sha256"] == receipt_pack_sha256(strip_editor(research_pack))


def _sized(pack: dict, size: int) -> dict:
    """``pack`` renamed and labelled so that its saved bytes are exactly ``size`` long."""

    per_letter = len(_canonical(_large(pack, 2))) - len(_canonical(_large(pack, 1)))
    sized = _large(pack, (size - len(_canonical(_large(pack, 0)))) // per_letter)
    sized["label"] += "s" * (size - len(_canonical(sized)))
    assert len(_canonical(sized)) == size
    return sized


@pytest.mark.parametrize("extra", [0, 1], ids=["exactly 1 MiB", "one byte more"])
def test_paper_starts_take_a_revision_of_at_most_a_mebibyte_as_a_paper_run_reads_it(home: Path, extra: int) -> None:
    app = _build_app(home)
    csrf, session = _bootstrap_via_test(app)
    pack = _sized(_valid_pack_dict(), MAX_REVISION_BYTES + extra)
    revision = _validated_revision(app, csrf, session, pack)

    krell = _krell_core(home).call(KRELL, "paper_arm", _krell_arm(revision, daily_loss_limit_pct="5"))
    status, body = _arm_by_rev(app, csrf, session, revision)
    started = json.loads(body)
    if extra:
        assert (krell["code"], started["code"]) == (TOO_LARGE, TOO_LARGE), (krell, body)
        assert load_config(home).armed == []
        return
    assert (krell["code"], krell["effect"]) == ("agent_confirm_required", "needs_confirm"), krell  # its card
    assert (status, started["code"]) == (200, "armed"), body
    # The run keeps the very bytes the start checked, under the revision's id, as the copy it follows.
    assert [armed.pack_sha256 for armed in load_config(home).armed] == [revision]
    assert (home / "run" / "managed-exits" / f"{revision}.json").read_bytes() == _canonical(pack)


@pytest.mark.parametrize("state", ["validated", "draft"])
def test_an_id_that_is_not_a_digest_names_no_saved_revision_and_reads_no_file(home: Path, state: str) -> None:
    app = _build_app(home)
    csrf, session = _bootstrap_via_test(app)
    pack = _valid_pack_dict()
    revision = _validated_revision(app, csrf, session, pack)
    store = StrategyDraftService(home)
    folder = store.revision_path(revision).parent
    details = json.loads((folder / f"{revision}.meta.json").read_bytes())
    details = json.dumps({**details, "state": state, "runnable": state == "validated"}).encode()
    # A revision's bytes and details outside the drafts folder, and in it under a name that is no digest. Read,
    # either would answer otherwise: a validated one starts or is approved, a draft one is refused as not runnable.
    (home / "x.json").write_bytes(_canonical(pack))
    (home / "x.meta.json").write_bytes(details)
    not_a_digest = hashlib.sha256(b"never saved").hexdigest().upper()
    (folder / f"{not_a_digest}.json").write_bytes(_canonical(pack))
    (folder / f"{not_a_digest}.meta.json").write_bytes(details)
    before = _files(home)

    status, body = _arm_by_rev(app, csrf, session, "../../x")
    started = json.loads(body)
    assert (status, started["code"], started["effect"]) == (404, "draft_not_found", "refused"), body
    status, opened = _get(app, f"/api/v1/strategies/drafts/{not_a_digest}", csrf, session)
    assert (status, opened["code"]) == (404, "draft_not_found"), opened
    status, body = _validate_draft(app, csrf, session, not_a_digest)
    assert (status, json.loads(body)["code"]) == (404, "draft_not_found"), body
    assert load_config(home).armed == [] and not (home / "agent-packs").exists()
    assert _drafts(home) == {name: data for name, data in before.items() if name.startswith("drafts/")}
    for other in ("../../x", not_a_digest):
        assert store.get(other, checked=True) is None
        with pytest.raises(FileNotFoundError):
            store.checked_revision(other)


# ---------------------------------------------------------------------------
# Live reads: guardrails, preflight and arm
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("change", CHANGES.values(), ids=CHANGES)
def test_the_live_reads_refuse_a_revision_whose_file_changed(home: Path, change, live_capable_release) -> None:
    del live_capable_release  # a live-capable release, so the live arm reaches the revision read
    app = _build_app(home)
    csrf, session = _bootstrap_via_test(app)
    revision = _validated_revision(app, csrf, session, _valid_pack_dict())
    rails = f"/api/v1/operations/live-guardrails?venue=kraken&revision_id={revision}"
    evaluate = {
        "schema_version": "1",
        "command": "live.guardrails",
        "payload": {"venue": "kraken", "revision_id": revision, "journal": False},
    }
    arm = {
        "schema_version": "1",
        "command": "live.arm",
        "payload": {"venue": "kraken", "revision_id": revision, "mode": "live", "confirmation": "LIVE"},
    }
    auth = _auth_headers(csrf, session)
    assert _get(app, rails, csrf, session)[0] == 200
    assert _post_json(app, "/api/v1/commands", evaluate, headers=auth)[0] == 200
    change(StrategyDraftService(home).revision_path(revision))

    answers = {
        "guardrails": _get(app, rails, csrf, session),
        "evaluate guardrails": _post_json(app, "/api/v1/commands", evaluate, headers=auth)[0:3:2],
        "live arm": _post_json(app, "/api/v1/commands", arm, headers=auth)[0:3:2],
    }
    for name, (status, body) in answers.items():
        decoded = body if isinstance(body, dict) else json.loads(body)
        assert (status, decoded["ok"], decoded["code"], decoded["message"]) == (
            409,
            False,
            CHANGED,
            revision_changed_message(revision),
        ), name
    assert load_config(home).armed == []


@pytest.mark.parametrize("change", CHANGES.values(), ids=CHANGES)
def test_a_live_preflight_refuses_a_revision_whose_file_changed(home: Path, preflight, change) -> None:  # noqa: F811
    revision = _preflight_revision(home)
    change(StrategyDraftService(home).revision_path(revision))
    answer, _body, checks, _candles = preflight(revision)
    assert (answer["ok"], answer["code"], answer["message"]) == (
        False,
        "preflight_blocked",
        revision_changed_message(revision),
    )
    assert checks == []  # no order check was sent for the changed rules


# ---------------------------------------------------------------------------
# Research
# ---------------------------------------------------------------------------


def _research(home: Path, revision: str, **extra) -> dict:
    payload = {
        "revision_id": revision,
        "dataset_csv": str(_write_csv(home / "inputs", "bars.csv")),
        "venue": "kraken",
        "fee_bps": 10,
        "slippage_bps": 20,
        "from_ms": 0,
        "to_ms": 5 * HOUR_MS,
        **extra,
    }
    return JobManager(home=home)._default_runner({key: value for key, value in payload.items() if value is not None})


def _saved_research_revision(home: Path) -> str:
    store = StrategyDraftService(home)
    return store.create(_pack(strategy_id="synthetic-checked-revision"))["revision_id"]


@pytest.mark.parametrize("change", CHANGES.values(), ids=CHANGES)
def test_a_research_run_refuses_a_revision_whose_file_changed(home: Path, change) -> None:
    revision = _saved_research_revision(home)
    store = StrategyDraftService(home)
    change(store.revision_path(revision))
    outcome = _research(home, revision)
    words = revision_changed_message(revision)
    assert (outcome["ok"], outcome["code"], outcome["message"]) == (False, CHANGED, words)
    # Other rules saved from it run as a new revision.
    other = store.edit(revision, _other_rules(_pack(strategy_id="synthetic-checked-revision")))
    assert other["outcome"] == "created" and _research(home, other["revision_id"])["ok"] is True
    # The steps the words give: with its file moved out, its rules saved again run as the revision they were.
    _move_out(home, store.revision_path(revision))
    assert store.create(_pack(strategy_id="synthetic-checked-revision"))["outcome"] == "created"
    assert _research(home, revision)["ok"] is True


def test_a_research_run_scores_and_places_the_checked_revision_even_if_the_file_is_replaced_after(
    home: Path, monkeypatch
) -> None:
    revision = _saved_research_revision(home)
    path = StrategyDraftService(home).revision_path(revision)
    real = JobManager._resolve_pack_path

    def replaced_after(self, request_payload):
        answer = real(self, request_payload)
        other = _other_rules(json.loads(path.read_bytes()))
        other["markets"] = [{"venue": "coinbase", "pair": "SUI-USD"}]
        path.write_bytes(_canonical(other))
        return answer

    monkeypatch.setattr(JobManager, "_resolve_pack_path", replaced_after)
    # No venue named: the run takes the market of the revision it checked, not the one in the file now.
    outcome = _research(home, revision, venue=None)
    assert outcome["ok"] is True, outcome
    saved = _pack(strategy_id="synthetic-checked-revision")
    assert outcome["legacy_receipt"]["pack_sha256"] == receipt_pack_sha256(strip_editor(saved))
    assert outcome["run_identity"]["pack_sha256"] == receipt_pack_sha256(strip_editor(saved))
    assert outcome["run_identity"]["venue"] == "kraken"


def test_research_on_a_revision_file_that_cannot_be_read_is_refused_in_plain_words(home: Path) -> None:
    revision = _saved_research_revision(home)
    path = StrategyDraftService(home).revision_path(revision)
    kept = _make_unreadable(path)
    outcome = _research(home, revision)
    assert (outcome["ok"], outcome["code"], outcome["message"]) == (
        False,
        "missing_pack",
        revision_unreadable_message(revision),
    )
    # A sweep or walk-forward is refused before a job exists, as an unreadable pack always was.
    csv_path = str(home / "inputs" / "bars.csv")
    payload = {"revision_id": revision, "dataset_csv": csv_path, "venue": "kraken"}
    manager = JobManager(home=home)
    assert manager.sweep_submit_refusal({**payload, "kind": "research.sweep"})["code"] == "invalid_pack"
    assert manager.walk_forward_submit_refusal({**payload, "kind": "research.walk_forward"}) == {
        "code": "invalid_pack",
        "message": WALK_FORWARD_PACK_UNREADABLE_MESSAGE,
    }
    _restore(path, kept)
    assert _research(home, revision)["ok"] is True


def test_a_sweep_walk_forward_or_batch_member_on_a_changed_revision_runs_nothing(home: Path) -> None:
    revision = _saved_research_revision(home)
    _replace_with_other_rules(StrategyDraftService(home).revision_path(revision))
    words = sweep_message(CHANGED)
    # The steps the research refusal gives (followed in the test above), with the file named by its kind.
    assert words == (
        "The saved revision's file has changed since it was saved, so no trial ran. Move <revision SHA-256>.json out "
        "of the drafts folder in the Krellbot home (keep it if you want to look at it), then save it again as a new "
        "draft and run that."
    )
    sweep = _research(
        home,
        revision,
        kind="research.sweep",
        selection_metric="total_return_pct",
        cost_scenarios=[{"fee_bps": 10, "slippage_bps": 20}],
        fee_bps=None,
        slippage_bps=None,
    )
    assert (sweep["ok"], sweep["code"], sweep["message"]) == (False, CHANGED, words)
    walk = _research(
        home,
        revision,
        kind="research.walk_forward",
        selection_metric="total_return_pct",
        in_sample_bars=2,
        out_of_sample_bars=1,
    )
    assert (walk["ok"], walk["code"], walk["message"]) == (False, CHANGED, words)
    member = JobManager(home=home)._run_batch_member(
        {"revision_id": revision, "dataset_csv": str(home / "inputs" / "bars.csv"), "venue": "kraken"}
    )
    assert (member.ok, member.code) == (False, CHANGED)
    assert member_message(member.code) == (
        "The saved revision's file has changed since it was saved. Move <revision SHA-256>.json out of the drafts "
        "folder in the Krellbot home (keep it if you want to look at it), then save it again as a new draft and run "
        "that."
    )


def test_a_sweep_runs_the_grid_of_the_checked_revision_even_if_the_file_is_replaced_after(
    home: Path, monkeypatch
) -> None:
    csv_path, pack_path, stamps = _sweep_inputs(home)
    store = StrategyDraftService(home)
    revision = store.create(json.loads(pack_path.read_text(encoding="utf-8")))["revision_id"]
    path = store.revision_path(revision)
    grown = json.loads(path.read_bytes())
    grown["parameters"] = [
        {"path": "risk.stop.pct", "type": "number", "values": [2, 3, 4, 5, 10, 20, 30, 50]},
        {"path": "risk.max_account_pct", "type": "integer", "values": [10, 20, 30, 40, 50, 60, 70, 100]},
    ]
    real = JobManager._resolve_pack_path

    def replaced_after(self, request_payload):
        answer = real(self, request_payload)
        path.write_bytes(_canonical(grown))  # a grid far over the trial cap, after the check
        return answer

    monkeypatch.setattr(JobManager, "_resolve_pack_path", replaced_after)
    outcome = JobManager(home=home)._default_runner(_sweep_payload(None, csv_path, stamps, revision_id=revision))
    assert outcome["ok"] is True, outcome  # the checked grid ran; the grown one would be refused as too large


def test_a_walk_forward_runs_its_folds_on_the_checked_revision_even_if_the_file_is_replaced_after(
    home: Path, monkeypatch
) -> None:
    csv_path, pack_path, stamps = _wf_inputs(home)
    store = StrategyDraftService(home)
    revision = store.create(json.loads(pack_path.read_text(encoding="utf-8")))["revision_id"]
    path = store.revision_path(revision)
    grown = json.loads(path.read_bytes())
    grown["parameters"] = [
        {"path": "risk.stop.pct", "type": "number", "values": [2, 3, 4, 5, 10, 20, 30, 50]},
        {"path": "risk.max_account_pct", "type": "integer", "values": [10, 20, 30, 40, 50, 60, 70, 100]},
        {"path": "indicators.sma2.len", "type": "integer", "values": [2, 3]},
    ]
    grown["markets"] = [{"venue": "coinbase", "pair": "SUI-USD"}]
    real = JobManager._resolve_pack_path

    def replaced_after(self, request_payload):
        answer = real(self, request_payload)
        path.write_bytes(_canonical(grown))  # far over a fold's trial cap, on another market, after the check
        return answer

    monkeypatch.setattr(JobManager, "_resolve_pack_path", replaced_after)
    payload = _walk_forward_payload(None, csv_path, stamps, revision_id=revision, venue=None)
    outcome = JobManager(home=home)._default_runner(payload)
    # Every fold ran the checked grid on the checked market; the grown one would be refused as too large.
    assert outcome["ok"] is True, outcome


def test_a_portfolio_names_the_pack_whose_revision_changed(home: Path) -> None:
    store = StrategyDraftService(home)
    first = store.create(_pack(strategy_id="synthetic-portfolio-a"))["revision_id"]
    changed = store.create(
        {**_pack(strategy_id="synthetic-portfolio-b"), "markets": [{"venue": "kraken", "pair": "ETHUSD"}]}
    )["revision_id"]
    _replace_with_other_rules(store.revision_path(changed))
    csv_path = str(_write_csv(home / "inputs", "bars.csv"))
    outcome = JobManager(home=home)._default_runner(
        {
            "kind": "research.portfolio",
            "packs": [
                {"revision_id": first, "dataset_csv": csv_path},
                {"revision_id": changed, "dataset_csv": csv_path},
            ],
            "starting_capital": "1000",
            "from_ms": 0,
            "to_ms": 5 * HOUR_MS,
        }
    )
    assert outcome["ok"] is False and outcome["code"] == CHANGED, outcome
    assert outcome["message"].startswith(
        "Pack 2: its saved revision's file has changed since it was saved. Move <revision SHA-256>.json out of the "
        "drafts folder in the Krellbot home (keep it if you want to look at it), then save it again as a new draft "
        "and add that."
    ), outcome


def test_krell_research_tools_refuse_a_revision_whose_file_changed(home: Path) -> None:
    store = StrategyDraftService(home)
    intact = store.create(_pack(strategy_id="synthetic-compare", sma_len=2))["revision_id"]
    changed = store.create(_pack(strategy_id="synthetic-compare", sma_len=3))["revision_id"]
    _replace_with_other_rules(store.revision_path(changed))
    csv_path = str(_write_csv(home / "cache", "kraken__SUIUSD__1h.csv"))
    tools = McpTools(home, actor=CURSOR)
    backtest = tools.call("backtest", revision_id=changed, dataset_csv=csv_path, venue="kraken")
    assert (backtest["ok"], backtest["message"]) == (False, revision_changed_message(changed)), backtest
    core = AgentToolCore(home, clock=lambda: 1_700_000_000)
    register_research_tools(core)
    params = {"revision_ids": [intact, changed], "dataset_csv": csv_path, "venue": "kraken"}
    compare = core.call(CURSOR, "compare", params)
    assert compare["ok"] is False and revision_changed_message(changed) in json.dumps(compare), compare
    assert tools.call("backtest", revision_id=intact, dataset_csv=csv_path, venue="kraken")["ok"] is True


@pytest.mark.parametrize("parent", [False, True], ids=["as a new draft", "from the revision it has open"])
def test_krell_refuses_a_revision_whose_file_changed_and_saves_it_again_once_it_is_moved_out(
    home: Path, parent
) -> None:
    store = StrategyDraftService(home)
    pack = _valid_pack_dict()
    revision = store.create(pack)["revision_id"]
    path = store.revision_path(revision)
    _replace_with_other_rules(path)
    changed = path.read_bytes()
    tools = McpTools(home, actor=CURSOR)
    words = revision_changed_message(revision)
    answer = tools.call("validate", revision_id=revision)
    assert (answer["ok"], answer["message"]) == (False, words), answer
    assert store.get(revision)["state"] == "draft"  # nothing was approved
    params = {"pack": pack, **({"parent_revision_id": revision} if parent else {})}
    answer = tools.call("draft", **params)
    assert (answer["ok"], answer["message"]) == (False, words), answer
    assert path.read_bytes() == changed  # nothing is written over the file, for Krell either
    # The steps the words give: with the file moved out, Krell saves the same rules again (and validates them).
    _move_out(home, path)
    answer = tools.call("draft", **params)
    assert answer["ok"] is True, answer
    assert store.checked_revision(revision)[2] == pack


# ---------------------------------------------------------------------------
# Strategy files: export and import
# ---------------------------------------------------------------------------


def _bundle_revision(home: Path) -> tuple[str, bytes]:
    store = StrategyDraftService(home)
    revision = store.create(_valid_pack_dict())["revision_id"]
    store.validate(revision)
    return revision, strategy_bundle.export_bundle(home, "trend-follow", jobs=None)


@pytest.mark.parametrize("change", CHANGES.values(), ids=CHANGES)
def test_an_import_names_a_changed_local_copy_and_saves_it_once_that_copy_is_moved_out(home: Path, change) -> None:
    revision, source = _bundle_revision(home)
    assert [row["action"] for row in strategy_bundle.dry_run(home, source)["revisions"]] == ["exists"]
    path = StrategyDraftService(home).revision_path(revision)
    change(path)
    review = strategy_bundle.dry_run(home, source)
    assert [(row["revision_id"], row["action"], row["reason"]) for row in review["revisions"]] == [
        (revision, "left_out", "changed_here")
    ]
    words = review["revisions"][0]["message"]
    assert words.startswith("Its copy on this computer has changed since it was saved, so Krellbot won't use")
    # The same file and step the Strategies refusal names (revision_changed_message), and nothing is written.
    assert f"Move {revision}.json out of the drafts folder in the Krellbot home" in revision_changed_message(revision)
    assert f"Move {revision}.json out of the drafts folder in the Krellbot home" in words
    assert words.endswith("then import this file again to save it as a new draft.")
    before = _drafts(home)
    committed = strategy_bundle.commit(home, source, plan_sha256=review["plan_sha256"])
    assert (committed["ok"], committed["created"]) == (True, []), committed
    assert _drafts(home) == before
    # What the words say: with that copy's file moved out, an import of this file saves it as a new draft.
    _move_out(home, path)
    review = strategy_bundle.dry_run(home, source)
    assert [row["action"] for row in review["revisions"]] == ["create"]
    committed = strategy_bundle.commit(home, source, plan_sha256=review["plan_sha256"])
    assert (committed["ok"], committed["created"]) == (True, [revision]), committed
    assert StrategyDraftService(home).checked_revision(revision)[1] == _canonical(_valid_pack_dict())
    assert StrategyDraftService(home).get(revision)["state"] == "draft"


def test_an_import_leaves_out_the_child_of_a_changed_local_copy_until_that_copy_is_moved_out(home: Path) -> None:
    store = StrategyDraftService(home)
    parent = store.create(_valid_pack_dict())["revision_id"]
    store.validate(parent)
    child = store.edit(parent, {**_valid_pack_dict(), "label": "Child"})["revision_id"]
    store.validate(child)
    source = strategy_bundle.export_bundle(home, "trend-follow", jobs=None)
    child_path = store.revision_path(child)
    for path in (child_path.with_suffix(".meta.json"), child_path):
        path.unlink()  # this computer never had the child
    parent_path = store.revision_path(parent)
    _replace_with_other_rules(parent_path)
    review = strategy_bundle.dry_run(home, source)
    assert {row["revision_id"]: (row["action"], row["reason"]) for row in review["revisions"]} == {
        parent: ("left_out", "changed_here"),
        child: ("left_out", "parent_left_out"),
    }
    # The parent's step brings the child in with it.
    parent_path.rename(home / "moved-out.json")
    review = strategy_bundle.dry_run(home, source)
    assert [row["action"] for row in review["revisions"]] == ["create", "create"]
    committed = strategy_bundle.commit(home, source, plan_sha256=review["plan_sha256"])
    assert (committed["ok"], sorted(committed["created"])) == (True, sorted([parent, child])), committed
    assert store.checked_revision(child)[2] == {**_valid_pack_dict(), "label": "Child"}


def test_a_local_copy_that_cannot_be_read_keeps_its_import_words(home: Path) -> None:
    revision, source = _bundle_revision(home)
    _make_unreadable(StrategyDraftService(home).revision_path(revision))
    review = strategy_bundle.dry_run(home, source)
    assert [(row["action"], row["reason"]) for row in review["revisions"]] == [("left_out", "not_usable_here")]


@pytest.mark.parametrize("then", ["export the other revisions", "save it again first"])
def test_an_export_refuses_a_strategy_with_a_revision_whose_file_changed(home: Path, then) -> None:
    revision, _source = _bundle_revision(home)
    path = StrategyDraftService(home).revision_path(revision)
    if then == "export the other revisions":
        kept = StrategyDraftService(home).create({**_valid_pack_dict(), "label": "Kept"})["revision_id"]
    _replace_with_other_rules(path)
    with pytest.raises(strategy_bundle.BundleRefused) as refused:
        strategy_bundle.export_bundle(home, "trend-follow", jobs=None)
    assert (refused.value.code, refused.value.status) == ("revision_changed", 409)
    assert refused.value.message.startswith(f"Revision {revision[:12]} saved ")
    assert "has changed since it was saved, so this strategy is not exported." in refused.value.message
    assert str(home) not in refused.value.message
    # What the words say: move <id>.json out of the drafts folder, then export again.
    assert f"Move {revision}.json out of the drafts folder in the Krellbot home" in refused.value.message
    _move_out(home, path)
    if then == "save it again first":
        assert StrategyDraftService(home).create(_valid_pack_dict())["outcome"] == "created"
        kept = revision
    bundle = json.loads(strategy_bundle.export_bundle(home, "trend-follow", jobs=None))
    assert [item["revision_id"] for item in bundle["revisions"]] == [kept]
