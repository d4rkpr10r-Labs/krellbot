"""After the restore's own kill switch is released, a later kill switch holds only new buys.

A home restore pauses every live arm's entries and engages the kill switch:
the restore fence, which sends nothing at all, stands until that kill switch
is released (``live_gate.restore_fence_engaged``). From then on the venue's
restore hold (``run.restored_home``) keeps the run's sales and stops held
until the exchange agrees with the restored records, and its new buys held
until the person confirms. A kill switch engaged after that release (by hand,
by a remote entry freeze, or by the automatic paper-loss hold) refuses new
entries only, as in a home that was never restored: the tick still reads the
exchange, reconciles, and runs the exits and stops the restore hold allows.

Nothing is loosened while the restore's own kill switch stands (even under
another reason), for a live arm whose entries are paused but whose venue
records no restore hold (as a restore by an older build left it), while the
hold cannot be read, or while the freeze record cannot show a release since
the restore (a generation the record cannot have kept shows none): then the
fence still sends nothing. A kill switch with the restore's reason keeps the
fence even beside a release on record.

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
from krellbot.config import load_config
from krellbot.venues.base import OrderOutcome

pytestmark = pytest.mark.usefixtures("live_capable_release", "home")

KRAKEN = restore.KRAKEN
KRAKEN_PAIR = restore.KRAKEN_PAIR
OWNED = restore.OWNED
LATER_KILLS = ["by hand", "remote entry freeze", "paper loss hold"]


def _restored(tmp_path_factory, monkeypatch) -> Path:
    """A live run that holds OWNED, saved and restored into a new home; the restore's kill switch released."""
    source = restore._saved_home(
        tmp_path_factory,
        monkeypatch,
        arms=[lambda d: restore._arm(d, venue=KRAKEN)],
        records=[restore._entry_record(venue=KRAKEN)],
    )
    restored = restore._restore(source, tmp_path_factory, monkeypatch)
    live_gate.release_kill(restored)
    restore._live(restored, monkeypatch, venue=KRAKEN)
    return restored


def _kill_later(home: Path, how: str) -> None:
    """Engage the kill switch again, the way ``how`` names."""
    if how == "by hand":
        live_gate.engage_kill(home, reason="operator halt", now=restore.NOW)
    elif how == "remote entry freeze":
        live_gate.freeze_paper_entries(home, generation=live_gate.freeze_state(home).generation, now=restore.NOW)
    else:
        # The paper-loss limit cannot be read, so the automatic hold engages the kill switch (fail closed).
        (home / "run" / "paper-loss-v1.json").write_bytes(b"{not json")
        live_gate.check_paper_loss(home)
    state = live_gate.kill_state(home)
    assert state.engaged is True
    assert not (state.reason or "").startswith(live_gate.RESTORE_FENCE_REASON_PREFIX)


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


@pytest.mark.parametrize("later", LATER_KILLS)
def test_a_later_kill_switch_lets_the_sales_and_stops_the_restore_hold_allows_run(later, tmp_path_factory, monkeypatch):
    restored = _restored(tmp_path_factory, monkeypatch)
    exchange = restore._Exchange(pair=KRAKEN_PAIR, base=OWNED, stops=[restore._own_stop()])
    assert restore._tick(restored, KRAKEN, exchange, restore.HOLD) == 0
    assert restore._held(restored, restore.HOLD) == [("unconfirmed", "restore_unconfirmed")], "the exchange agreed"

    _kill_later(restored, later)
    exchange.calls.clear()
    assert restore._tick(restored, KRAKEN, exchange, restore.EXIT) == 0

    exit_coid = restore._coid("exit", restore._bar_ts(restore.EXIT), venue=KRAKEN, pair=KRAKEN_PAIR)
    assert exchange.sent() == [("cancel_stops",), ("exit", exit_coid, OWNED)], "the exit runs, as in any home"
    assert not _fenced(restored), "a later kill switch is no restore fence"
    [record] = restore._ticks(restored, bar_ts=restore._bar_ts(restore.EXIT))
    assert record["detail"]["restore_hold"] == "unconfirmed"
    assert record["detail"]["kill_switch"] is True
    assert restore._hold(restored, KRAKEN) is not None, "the restore still waits for the person"
    assert [a.entries_paused for a in load_config(restored).armed] == [True]


def test_new_buys_still_wait_for_the_person_after_a_later_kill_switch_is_released(tmp_path_factory, monkeypatch):
    restored = _restored(tmp_path_factory, monkeypatch)
    exchange = restore._Exchange(pair=KRAKEN_PAIR, base=OWNED, stops=[restore._own_stop()])
    assert restore._tick(restored, KRAKEN, exchange, restore.HOLD) == 0
    _kill_later(restored, "by hand")
    assert restore._tick(restored, KRAKEN, exchange, restore.EXIT) == 0
    exit_coid = restore._coid("exit", restore._bar_ts(restore.EXIT), venue=KRAKEN, pair=KRAKEN_PAIR)
    exchange.outcomes[exit_coid] = OrderOutcome(status="filled", filled_qty=OWNED, authoritative=True)

    live_gate.release_kill(restored)
    exchange.calls.clear()
    assert restore._tick(restored, KRAKEN, exchange, restore.REENTRY) == 0

    assert exchange.sent() == [], "the entry signal waits until the person confirms"
    assert restore._held(restored, restore.REENTRY) == [("unconfirmed", "restore_unconfirmed")]
    assert ("order_outcome", exit_coid) in exchange.calls, "the exit is reconciled from the exchange's own record"


@pytest.mark.parametrize("later", LATER_KILLS)
def test_a_later_kill_switch_leaves_the_restore_hold_keeping_sales_and_stops_until_the_exchange_agrees(
    later, tmp_path_factory, monkeypatch
):
    restored = _restored(tmp_path_factory, monkeypatch)
    _kill_later(restored, later)
    # After the save, the run's stop sold its position: the account holds 5 of the person's own coins.
    exchange = restore._Exchange(pair=KRAKEN_PAIR, base=OWNED)

    assert restore._tick(restored, KRAKEN, exchange, restore.EXIT) == 0

    assert not _fenced(restored)
    assert ("snapshot",) in exchange.calls, "the tick reads the exchange, as under any kill switch"
    assert exchange.sent() == [], "the stale restored record never sells or re-places a stop"
    assert restore._held(restored, restore.EXIT) == [("unmatched", "restore_unmatched")]
    closed = _close(restored)
    assert (closed.ok, closed.code) == (False, "restore_unmatched"), "a close waits for the exchange to agree"


def _drop_hold(home: Path) -> None:
    """The venue records no restore hold, as a restore by an older build left a home."""
    live_gate.clear_restore_hold(home, KRAKEN)


def _damage_hold(home: Path) -> None:
    live_gate.restore_hold_path(home, KRAKEN).write_bytes(b"{not json")


def _freeze_record(home: Path) -> dict:
    return json.loads((home / "run" / "entry-freeze.json").read_bytes())


def _forget_freeze_history(home: Path, *keys: str) -> None:
    """Rewrite the freeze record without ``keys``, as a build that does not record them writes it."""
    record = _freeze_record(home)
    for key in keys:
        record.pop(key, None)
    (home / "run" / "entry-freeze.json").write_text(json.dumps(record, sort_keys=True), encoding="utf-8")


def _released_before_saved(home: Path) -> None:
    """The saved home's kill switch was engaged and released before the backup: its freeze record says so."""
    live_gate.engage_kill(home, reason="operator halt", now=restore.SAVED_AT)
    live_gate.release_kill(home)
    assert "released" in _freeze_record(home)


@pytest.mark.parametrize(
    "case",
    [
        "restore kill switch overwritten by hand, never released",
        "restore kill switch overwritten by hand, in a home released before it was saved",
        "no restore hold on the venue",
        "restore hold cannot be read",
        "no release on record",
        "the restore on record by no generation",
    ],
)
def test_the_restore_fence_still_sends_nothing_where_a_release_since_the_restore_cannot_be_shown(
    case, tmp_path_factory, monkeypatch
):
    source = restore._saved_home(
        tmp_path_factory,
        monkeypatch,
        arms=[lambda d: restore._arm(d, venue=KRAKEN)],
        records=[restore._entry_record(venue=KRAKEN)],
        setup=_released_before_saved if "released before it was saved" in case else None,
    )
    restored = restore._restore(source, tmp_path_factory, monkeypatch)
    restore._live(restored, monkeypatch, venue=KRAKEN)
    if case.startswith("restore kill switch overwritten by hand"):
        live_gate.engage_kill(restored, reason="operator halt", now=restore.NOW)
    else:
        if case == "the restore on record by no generation":
            _forget_freeze_history(restored, "restored")
        live_gate.release_kill(restored)
        if case == "no restore hold on the venue":
            _drop_hold(restored)
        elif case == "restore hold cannot be read":
            _damage_hold(restored)
        elif case == "no release on record":
            _forget_freeze_history(restored, "released")
        _kill_later(restored, "by hand")
    assert [a.entries_paused for a in load_config(restored).armed] == [True]

    assert restore._tick(restored, KRAKEN, restore._Untouchable(), restore.EXIT) == 0

    assert _fenced(restored), "the restore fence sends nothing and touches no exchange"
    closed = _close(restored)
    assert (closed.ok, closed.code) == (False, "restore_fence")


def test_the_freeze_record_keeps_the_generation_of_the_restore_and_of_each_release(tmp_path_factory, monkeypatch):
    source = restore._saved_home(tmp_path_factory, monkeypatch, arms=[lambda d: restore._arm(d, venue=KRAKEN)])
    restored = restore._restore(source, tmp_path_factory, monkeypatch)
    fenced = _freeze_record(restored)
    assert fenced["engaged"] is True
    assert fenced["restored"] == fenced["generation"], "the restore's kill switch engaged at this generation"
    assert "released" not in fenced

    live_gate.release_kill(restored)
    released = _freeze_record(restored)
    assert (released["engaged"], released["restored"]) == (False, fenced["restored"])
    assert released["released"] == released["generation"] == fenced["generation"] + 1

    live_gate.engage_kill(restored, reason="operator halt", now=restore.NOW)
    later = _freeze_record(restored)
    assert (later["engaged"], later["restored"], later["released"]) == (True, fenced["restored"], released["released"])
    assert later["generation"] == released["generation"] + 1
    assert live_gate.freeze_state(restored) == live_gate.FreezeState(later["generation"], True)


def _release_leaving_the_kill_switch_file(home: Path, monkeypatch) -> None:
    """The release records itself, but the restore's kill switch file cannot be removed."""
    unlink = Path.unlink
    kill_file = live_gate.kill_path(home)

    def refusing(path: Path, *args, **kwargs) -> None:
        if path == kill_file:
            raise PermissionError("the kill switch file is in use")
        unlink(path, *args, **kwargs)

    with monkeypatch.context() as failing:
        failing.setattr(Path, "unlink", refusing)
        with pytest.raises(OSError):
            live_gate.release_kill(home)


@pytest.mark.parametrize(
    "case",
    [
        "the release could not remove the restore's kill switch",
        "a kill switch engaged with the restore's words after the release",
    ],
)
def test_the_restores_own_reason_keeps_the_fence_beside_a_release_on_record(case, tmp_path_factory, monkeypatch):
    source = restore._saved_home(
        tmp_path_factory,
        monkeypatch,
        arms=[lambda d: restore._arm(d, venue=KRAKEN)],
        records=[restore._entry_record(venue=KRAKEN)],
    )
    restored = restore._restore(source, tmp_path_factory, monkeypatch)
    restore._live(restored, monkeypatch, venue=KRAKEN)
    if case.startswith("the release could not"):
        _release_leaving_the_kill_switch_file(restored, monkeypatch)
    else:
        live_gate.release_kill(restored)
        live_gate.engage_kill(restored, reason=live_gate.RESTORE_FENCE_REASON, now=restore.NOW)
    assert live_gate.kill_state(restored).reason == live_gate.RESTORE_FENCE_REASON
    record = _freeze_record(restored)
    assert record["released"] > record["restored"], "the freeze record shows a release since the restore"
    assert restore._hold(restored, KRAKEN) is not None
    assert [a.entries_paused for a in load_config(restored).armed] == [True]

    assert restore._tick(restored, KRAKEN, restore._Untouchable(), restore.EXIT) == 0

    assert _fenced(restored), "the restore fence sends nothing and touches no exchange"
    closed = _close(restored)
    assert (closed.ok, closed.code) == (False, "restore_fence")


@pytest.mark.parametrize(
    "case",
    [
        "a release after the record's own generation",
        "the restore at generation 0",
        "the restore at a negative generation",
    ],
)
def test_a_generation_the_freeze_record_cannot_have_kept_shows_no_release(case, tmp_path_factory, monkeypatch):
    restored = _restored(tmp_path_factory, monkeypatch)
    _kill_later(restored, "by hand")
    record = _freeze_record(restored)
    if case.startswith("a release after"):
        record["released"] = record["generation"] + 1
    else:
        record["restored"] = 0 if "generation 0" in case else -1
    (restored / "run" / "entry-freeze.json").write_text(json.dumps(record, sort_keys=True), encoding="utf-8")
    assert record["released"] > record["restored"]

    assert restore._tick(restored, KRAKEN, restore._Untouchable(), restore.EXIT) == 0

    assert _fenced(restored), "the restore fence sends nothing and touches no exchange"
    closed = _close(restored)
    assert (closed.ok, closed.code) == (False, "restore_fence")


def test_a_later_kill_switch_whose_freeze_record_could_not_be_written_is_still_only_a_kill_switch(
    tmp_path_factory, monkeypatch
):
    restored = _restored(tmp_path_factory, monkeypatch)
    exchange = restore._Exchange(pair=KRAKEN_PAIR, base=OWNED, stops=[restore._own_stop()])
    assert restore._tick(restored, KRAKEN, exchange, restore.HOLD) == 0
    assert restore._held(restored, restore.HOLD) == [("unconfirmed", "restore_unconfirmed")], "the exchange agreed"

    with monkeypatch.context() as failing:
        restore._refuse_writes(failing, "entry-freeze.json")
        with pytest.raises(OSError):
            live_gate.engage_kill(restored, reason="operator halt", now=restore.NOW)
    assert live_gate.kill_state(restored).reason == "operator halt", "the kill switch file was written first"
    record = _freeze_record(restored)
    assert (record["engaged"], record["released"]) == (False, record["generation"]), "the release is its latest"
    exchange.calls.clear()

    assert restore._tick(restored, KRAKEN, exchange, restore.EXIT) == 0

    exit_coid = restore._coid("exit", restore._bar_ts(restore.EXIT), venue=KRAKEN, pair=KRAKEN_PAIR)
    assert exchange.sent() == [("cancel_stops",), ("exit", exit_coid, OWNED)], "the exit runs, as in any home"
    assert not _fenced(restored)
