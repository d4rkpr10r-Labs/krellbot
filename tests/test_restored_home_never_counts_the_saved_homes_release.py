"""A restored home never counts the saved home's kill switch release as its own.

The freeze record (``run/entry-freeze.json``) keeps the generation of the kill
switch a home restore engaged (``restored``) and that of the latest release
(``released``). Once the restore's own kill switch is released, a later kill
switch holds only new buys on a venue its restore hold holds
(``live_gate._restore_kill_released``). A home backup carries the record, so a
restore that stopped before it engaged its own kill switch, or before it wrote
the freeze record, would leave the saved home's release in the restored home as
if it had happened there: a later kill switch would let sales and stops run on
an agreement the saved home recorded with its exchange.
``storage.home_backup.restore`` drops both generations from the staged record
before any file moves into the home. Everything else in the record stays as it
was, and a record that is missing, cannot be read or keeps neither is left as
the archive carried it, so a restore ends as it did before the record kept them.

In-memory venues and an isolated home; ``PAPER_ONLY_RELEASE`` stays True in
source and the live release is simulated in-process (``live_capable_release``).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import test_restored_home_holds_live_entries_until_confirmed as restore

from krellbot import run
from krellbot.application import live_gate
from krellbot.storage import home_backup

pytestmark = pytest.mark.usefixtures("live_capable_release", "home")

KRAKEN = restore.KRAKEN
KRAKEN_PAIR = restore.KRAKEN_PAIR
OWNED = restore.OWNED
HISTORY = ("restored", "released")


def _freeze_path(home: Path) -> Path:
    return home / "run" / "entry-freeze.json"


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


def _stop_before_the_fence(patched: pytest.MonkeyPatch) -> None:
    """The restore stops once the archive's files are in the home, before it engages its own kill switch."""

    def stopped(home: Path, *, now: int) -> None:
        raise PermissionError("the restore stopped before its own kill switch")

    patched.setattr(live_gate, "engage_restore_fence", stopped)


def _restore_stopping(saved: Path, tmp_path_factory, monkeypatch, stop) -> Path:
    archive, restored = restore._archive(saved, tmp_path_factory)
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
    archive, restored = restore._archive(saved, tmp_path_factory)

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
