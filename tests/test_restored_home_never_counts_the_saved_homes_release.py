"""A restored home never counts the saved home's kill switch release as its own.

The freeze record (``run/entry-freeze.json``) keeps the generation of the kill
switch a home restore engaged (``restored``) and that of the latest release
(``released``). Once the restore's own kill switch is released, a later kill
switch holds only new buys on a venue its restore hold holds
(``live_gate._restore_kill_released``). Both generations are the home's own:
in another home they would read as a release there, and a later kill switch
would let sales and stops run on an agreement the saved home recorded with its
exchange.

``storage.home_backup.create`` leaves both out of the freeze record it
archives and leaves the home's own record as it is, so a restore by an older
build, which copies the record as the archive carries it, brings neither. An
archive that carries them (one an older build made of a home this build ran
in, or one this build made before it left them out) loses them in
``storage.home_backup.restore`` before any file moves into the home, so
neither does a restore that stopped before it engaged its own kill switch, or
before it wrote the freeze record. Everything else in the record stays as it
was, and a record that is missing, cannot be read or keeps neither is archived
and restored as it is, as before the record kept them.

In-memory venues and an isolated home; ``PAPER_ONLY_RELEASE`` stays True in
source and the live release is simulated in-process (``live_capable_release``).
"""

from __future__ import annotations

import hashlib
import io
import json
import tarfile
from pathlib import Path

import pytest
import test_restored_home_holds_live_entries_until_confirmed as restore

from krellbot import run
from krellbot.application import live_gate
from krellbot.config import load_config
from krellbot.storage import home_backup

pytestmark = pytest.mark.usefixtures("live_capable_release", "home")

KRAKEN = restore.KRAKEN
KRAKEN_PAIR = restore.KRAKEN_PAIR
OWNED = restore.OWNED
HISTORY = ("restored", "released")
FREEZE_FILE = "run/entry-freeze.json"


def _freeze_path(home: Path) -> Path:
    return home / FREEZE_FILE


def _without_history(record: dict) -> dict:
    return {key: value for key, value in record.items() if key not in HISTORY}


def _agreed_and_released(tmp_path_factory, monkeypatch) -> Path:
    """A restored home: its restore's kill switch released, and its exchange agreed with the restored records."""
    source = restore._saved_home(
        tmp_path_factory,
        monkeypatch,
        arms=[lambda d: restore._arm(d, venue=KRAKEN)],
        records=[restore._entry_record(venue=KRAKEN)],
    )
    saved = restore._restore(source, tmp_path_factory, monkeypatch)
    live_gate.release_kill(saved)
    restore._live(saved, monkeypatch, venue=KRAKEN)
    exchange = restore._Exchange(pair=KRAKEN_PAIR, base=OWNED, stops=[restore._own_stop()])
    assert restore._tick(saved, KRAKEN, exchange, restore.HOLD) == 0
    assert restore._held(saved, restore.HOLD) == [("unconfirmed", "restore_unconfirmed")], "the exchange agreed"
    return saved


def _members(archive: Path) -> dict[str, bytes]:
    with tarfile.open(archive, "r:gz") as archived:
        return {member.name: archived.extractfile(member).read() for member in archived.getmembers()}


def _archive_keeping_history(saved: Path, tmp_path_factory) -> tuple[Path, Path]:
    """``saved`` backed up with its freeze record as it stands, history included, and the empty home it goes to.

    So an older build backs up a home this build ran in, and so this build did before it left the history out.
    """
    archive, restored = restore._archive(saved, tmp_path_factory)
    members = _members(archive)
    manifest = json.loads(members.pop("manifest.json"))
    if _freeze_path(saved).is_file():
        raw = _freeze_path(saved).read_bytes()
        members["files/" + FREEZE_FILE] = raw
        (entry,) = [entry for entry in manifest["files"] if entry["path"] == FREEZE_FILE]
        entry.update(sha256=hashlib.sha256(raw).hexdigest(), size=len(raw))
    with tarfile.open(archive, "w:gz") as archived:
        for name, data in {"manifest.json": json.dumps(manifest).encode("utf-8"), **members}.items():
            member = tarfile.TarInfo(name)
            member.size = len(data)
            archived.addfile(member, io.BytesIO(data))
    return archive, restored


def _stop_before_the_fence(patched: pytest.MonkeyPatch) -> None:
    """The restore stops once the archive's files are in the home, before it engages its own kill switch."""

    def stopped(home: Path, *, now: int) -> None:
        raise PermissionError("the restore stopped before its own kill switch")

    patched.setattr(live_gate, "engage_restore_fence", stopped)


def _restore_stopping(saved: Path, tmp_path_factory, monkeypatch, stop) -> Path:
    archive, restored = _archive_keeping_history(saved, tmp_path_factory)
    with monkeypatch.context() as failing:
        stop(failing)
        with pytest.raises(OSError):
            home_backup.restore(archive, restored)
    monkeypatch.setenv("KRELLBOT_HOME", str(restored))
    return restored


def _fenced(home: Path) -> bool:
    return any(r["detail"].get("reason") == "live_fenced" for r in restore._ticks(home))


def _close(home: Path):
    return run.close_position(
        venue=KRAKEN,
        pair=KRAKEN_PAIR,
        confirmation=KRAKEN_PAIR,
        open_venue=lambda _arms: (restore._Untouchable(), lambda v, p: restore._bars(restore.EXIT)),
        home=home,
    )


def _exit_tick_sends_nothing(home: Path, monkeypatch) -> None:
    restore._live(home, monkeypatch, venue=KRAKEN)
    # Since the save, the run's position was sold elsewhere: the account holds 5 of the person's own coins.
    exchange = restore._Exchange(pair=KRAKEN_PAIR, base=OWNED)

    assert restore._tick(home, KRAKEN, exchange, restore.EXIT) == 0

    assert exchange.sent() == [] and exchange.calls == [], "the restore fence sends nothing and touches no exchange"
    assert _fenced(home)
    closed = _close(home)
    assert (closed.ok, closed.code) == (False, "restore_fence")


def test_a_restore_that_stops_before_its_own_kill_switch_keeps_the_saved_kill_switch_a_fence(
    tmp_path_factory, monkeypatch
):
    saved = _agreed_and_released(tmp_path_factory, monkeypatch)
    live_gate.engage_kill(saved, reason="operator halt", now=restore.NOW)
    record = json.loads(_freeze_path(saved).read_bytes())
    assert record["released"] > record["restored"], "the saved home released its restore's kill switch"

    restored = _restore_stopping(saved, tmp_path_factory, monkeypatch, _stop_before_the_fence)

    assert live_gate.kill_state(restored).reason == "operator halt", "the kill switch the saved home had on"
    _exit_tick_sends_nothing(restored, monkeypatch)
    assert json.loads(_freeze_path(restored).read_bytes()) == _without_history(record)


def test_a_restore_that_cannot_write_its_freeze_record_keeps_a_later_kill_switch_a_fence(tmp_path_factory, monkeypatch):
    saved = _agreed_and_released(tmp_path_factory, monkeypatch)

    restored = _restore_stopping(
        saved, tmp_path_factory, monkeypatch, lambda failing: restore._refuse_writes(failing, "entry-freeze.json")
    )

    assert live_gate.kill_state(restored).reason == live_gate.RESTORE_FENCE_REASON, "its kill switch comes first"
    live_gate.engage_kill(restored, reason="operator halt", now=restore.NOW)
    _exit_tick_sends_nothing(restored, monkeypatch)
    assert not set(HISTORY) & set(json.loads(_freeze_path(restored).read_bytes()))


DEEP = 200_000  # nested further than ``json`` reads
# Each saved record; what reaches the home when the restore stops before its own kill switch ("same": the bytes
# as saved); and the generation the gate reads in it (``None``: it cannot be read; 0: there is none).
FREEZE_RECORDS = [
    pytest.param(None, "none", 0, id="no record"),
    pytest.param(b'{ "schema_version": "1", "generation": 4, "engaged": false }', "same", 4, id="no history"),
    pytest.param(
        b'{"engaged": false, "generation": 4, "released": 4, "restored": 2, "schema_version": "1"}',
        {"engaged": False, "generation": 4, "schema_version": "1"},
        4,
        id="a restore and its release",
    ),
    pytest.param(
        b'{"schema_version": "1", "released": 6, "generation": 7, "engaged": true}',
        {"engaged": True, "generation": 7, "schema_version": "1"},
        7,
        id="a release only",
    ),
    pytest.param(
        b'{"engaged": true, "generation": 7, "later": {"kept": [1, 2.5, "x", null, true, "\\u00e9"]}, '
        b'"released": 6, "restored": 3, "schema_version": "1"}',
        {
            "engaged": True,
            "generation": 7,
            "later": {"kept": [1, 2.5, "x", None, True, "\u00e9"]},
            "schema_version": "1",
        },
        7,
        id="beside a key this build does not know",
    ),
    pytest.param(
        b'{"engaged": false, "generation": 4, "released": "4", "restored": null, "schema_version": "1"}',
        {"engaged": False, "generation": 4, "schema_version": "1"},
        4,
        id="a history that is no generation",
    ),
    pytest.param(
        b'{"released": 4, "restored": 2, "deep": ' + b"[" * 50 + b"]" * 50 + b', "engaged": false, '
        b'"generation": 4, "schema_version": "1"}',
        {"deep": json.loads(b"[" * 50 + b"]" * 50), "engaged": False, "generation": 4, "schema_version": "1"},
        4,
        id="nested",
    ),
    pytest.param(
        b'{"engaged": false, "generation": 4, "released": 4, "restored": 2, "schema_version": "2"}',
        {"engaged": False, "generation": 4, "schema_version": "2"},
        None,
        id="a record this build cannot read",
    ),
    pytest.param(b'{"released": 4, "restored": 2, "engaged": fals', "same", None, id="not JSON"),
    pytest.param(b'\xff{"released": 4, "restored": 2}', "same", None, id="not UTF-8"),
    pytest.param(b'[{"released": 4, "restored": 2}]', "same", None, id="not an object"),
    pytest.param(
        b'{"released": 4, "restored": 2, "deep": ' + b"[" * DEEP + b"]" * DEEP + b"}",
        "same",
        None,
        id="nested too deep",
    ),
    pytest.param(b'{"released": 4, "restored": 2}', "folder", None, id="a folder where the record stands"),
]


def _saved_with_freeze_record(raw: bytes | None, kept, tmp_path_factory, monkeypatch) -> Path:
    def put(directory: Path) -> None:
        if raw is None:
            return
        path = _freeze_path(directory)
        path.parent.mkdir(parents=True, exist_ok=True)
        if kept == "folder":
            path.mkdir()
            (path / "inside.json").write_bytes(raw)
        else:
            path.write_bytes(raw)

    return restore._saved_home(
        tmp_path_factory,
        monkeypatch,
        arms=[lambda d: restore._arm(d, venue=KRAKEN)],
        records=[restore._entry_record(venue=KRAKEN)],
        setup=put,
    )


@pytest.mark.parametrize("raw, kept, generation", FREEZE_RECORDS)
def test_a_restore_moves_the_saved_freeze_record_into_the_home_without_its_release_history(
    raw, kept, generation, tmp_path_factory, monkeypatch
):
    saved = _saved_with_freeze_record(raw, kept, tmp_path_factory, monkeypatch)

    restored = _restore_stopping(saved, tmp_path_factory, monkeypatch, _stop_before_the_fence)

    path = _freeze_path(restored)
    if kept == "none":
        assert not path.exists()
    elif kept == "same":
        assert path.read_bytes() == raw, "a record that keeps no history, or cannot be read, is left as it was"
    elif kept == "folder":
        assert (path / "inside.json").read_bytes() == raw
    else:
        assert json.loads(path.read_bytes()) == kept, "only the history is dropped"


@pytest.mark.parametrize("raw, kept, generation", FREEZE_RECORDS)
def test_a_restore_of_any_saved_freeze_record_ends_as_one_that_keeps_no_history(
    raw, kept, generation, tmp_path_factory, monkeypatch
):
    saved = _saved_with_freeze_record(raw, kept, tmp_path_factory, monkeypatch)
    archive, restored = _archive_keeping_history(saved, tmp_path_factory)

    if generation is None:
        # The restore's kill switch comes first, and a record the gate cannot read keeps it engaged, as before.
        with pytest.raises(live_gate.EntryFrozen):
            home_backup.restore(archive, restored)
        assert live_gate.kill_state(restored).reason == live_gate.RESTORE_FENCE_REASON
        assert live_gate.freeze_state(restored) == live_gate.FreezeState(None, True)
    else:
        home_backup.restore(archive, restored)
        record = json.loads(_freeze_path(restored).read_bytes())
        following = generation + 1
        assert record == {"schema_version": "1", "generation": following, "engaged": True, "restored": following}


def _home_files(home: Path) -> dict[str, bytes]:
    """Every file in ``home`` but the ledger's database, which a backup reads through SQLite."""
    return {
        path.relative_to(home).as_posix(): path.read_bytes()
        for path in sorted(home.rglob("*"))
        if path.is_file() and not path.name.startswith("ops.sqlite")
    }


def _backed_up(saved: Path, tmp_path_factory) -> tuple[dict, dict[str, bytes]]:
    """``saved`` backed up: the manifest the backup returned, and each archived file's bytes by its path."""
    archive = tmp_path_factory.mktemp("backup") / "home-backup.tar.gz"
    manifest = home_backup.create(saved, archive, now=restore.SAVED_AT)
    members = _members(archive)
    assert json.loads(members.pop("manifest.json")) == manifest
    return manifest, {name.removeprefix("files/"): data for name, data in members.items()}


def test_a_backup_of_a_restored_home_carries_none_of_its_kill_switch_history(tmp_path_factory, monkeypatch):
    saved = _agreed_and_released(tmp_path_factory, monkeypatch)
    live_gate.engage_kill(saved, reason="operator halt", now=restore.NOW)
    record = json.loads(_freeze_path(saved).read_bytes())
    assert record["released"] > record["restored"], "the saved home released its restore's kill switch"
    before = _home_files(saved)

    manifest, archived = _backed_up(saved, tmp_path_factory)

    data = archived[FREEZE_FILE]
    assert json.loads(data) == _without_history(record), "every other key as the home keeps it"
    (entry,) = [entry for entry in manifest["files"] if entry["path"] == FREEZE_FILE]
    assert (entry["sha256"], entry["size"]) == (hashlib.sha256(data).hexdigest(), len(data))
    assert _home_files(saved) == before, "the home's own record keeps its history"


@pytest.mark.parametrize("raw, kept, generation", FREEZE_RECORDS)
def test_a_backup_archives_the_freeze_record_without_its_release_history(
    raw, kept, generation, tmp_path_factory, monkeypatch
):
    saved = _saved_with_freeze_record(raw, kept, tmp_path_factory, monkeypatch)
    before = _home_files(saved)

    manifest, archived = _backed_up(saved, tmp_path_factory)

    if kept == "none":
        assert FREEZE_FILE not in archived
    elif kept == "same":
        assert archived[FREEZE_FILE] == raw, "a record that keeps no history, or cannot be read, is archived as it is"
    elif kept == "folder":
        assert archived[FREEZE_FILE + "/inside.json"] == raw
    else:
        assert json.loads(archived[FREEZE_FILE]) == kept, "only the history is left out"
    assert {entry["path"]: (entry["sha256"], entry["size"]) for entry in manifest["files"]} == {
        path: (hashlib.sha256(data).hexdigest(), len(data)) for path, data in archived.items()
    }, "the manifest describes the bytes archived"
    assert _home_files(saved) == before, "the home is left as it is"


def test_a_backup_leaves_the_history_out_of_a_freeze_record_named_in_another_case(tmp_path_factory, monkeypatch):
    """Where the file system ignores case, the live gate reads the record under any case of its name."""
    raw = b'{"engaged": false, "generation": 4, "released": 4, "restored": 2, "schema_version": "1"}'

    def put(directory: Path) -> None:
        (directory / "Run").mkdir(exist_ok=True)
        (directory / "Run" / "Entry-Freeze.JSON").write_bytes(raw)

    saved = restore._saved_home(tmp_path_factory, monkeypatch, arms=[], setup=put)

    _, archived = _backed_up(saved, tmp_path_factory)

    (name,) = [name for name in archived if name.casefold() == FREEZE_FILE]
    assert json.loads(archived[name]) == {"engaged": False, "generation": 4, "schema_version": "1"}


def _restored_by_an_older_build(archive: Path, home: Path) -> None:
    """``archive`` restored as a build from before the freeze record restores one.

    Its files are copied as the archive carries them, then only the restore's kill switch is written: the saved
    home's live run already has its buys paused.
    """
    with tarfile.open(archive, "r:gz") as archived:
        for member in archived.getmembers():
            if member.name.startswith("files/"):
                path = home / member.name.removeprefix("files/")
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(archived.extractfile(member).read())
    kill = {"engaged": True, "reason": live_gate.RESTORE_FENCE_REASON, "engaged_at": restore.SAVED_AT}
    live_gate.kill_path(home).write_text(json.dumps(kill, sort_keys=True, separators=(",", ":")))


def _legacy_archive_with_agreement(saved: Path, tmp_path_factory) -> tuple[Path, Path]:
    """Simulate a backup that removed freeze history but still copied the account agreement."""
    archive, restored = restore._archive(saved, tmp_path_factory)
    members = _members(archive)
    manifest = json.loads(members.pop("manifest.json"))
    hold = live_gate.restore_hold_path(saved, KRAKEN)
    rel = hold.relative_to(saved).as_posix()
    raw = hold.read_bytes()
    members["files/" + rel] = raw
    (entry,) = [entry for entry in manifest["files"] if entry["path"] == rel]
    entry.update(sha256=hashlib.sha256(raw).hexdigest(), size=len(raw))
    with tarfile.open(archive, "w:gz") as archived:
        for name, data in {"manifest.json": json.dumps(manifest).encode("utf-8"), **members}.items():
            member = tarfile.TarInfo(name)
            member.size = len(data)
            archived.addfile(member, io.BytesIO(data))
    return archive, restored


@pytest.mark.parametrize("released_here", [False, True], ids=["over its kill switch", "once this build released it"])
def test_an_older_builds_restore_of_a_backup_keeps_a_later_kill_switch_a_fence(
    released_here, tmp_path_factory, monkeypatch
):
    saved = _agreed_and_released(tmp_path_factory, monkeypatch)
    archive, restored = _legacy_archive_with_agreement(saved, tmp_path_factory)

    _restored_by_an_older_build(archive, restored)

    monkeypatch.setenv("KRELLBOT_HOME", str(restored))
    assert live_gate.restore_hold(restored, KRAKEN).agreed, "the archive carried the saved home's agreement"
    assert [arm.entries_paused for arm in load_config(restored).armed] == [True]
    # This build runs the home from here on.
    if released_here:
        live_gate.release_kill(restored)
    live_gate.engage_kill(restored, reason="operator halt", now=restore.NOW)
    _exit_tick_sends_nothing(restored, monkeypatch)
