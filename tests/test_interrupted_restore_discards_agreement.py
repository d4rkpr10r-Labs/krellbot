"""A restored home must compare its own account before managing a position."""

import pytest
import test_restored_home_never_counts_the_saved_homes_release as prior

from krellbot.application import live_gate
from krellbot.storage import home_backup

pytestmark = pytest.mark.usefixtures("live_capable_release", "home")


@pytest.mark.parametrize("stage", ["before_pause", "before_kill", "freeze_record"])
def test_interrupted_restore_never_inherits_an_exchange_agreement(tmp_path_factory, monkeypatch, stage):
    saved = prior._agreed_and_released(tmp_path_factory, monkeypatch)
    hold_file = live_gate.restore_hold_path(saved, prior.KRAKEN)
    original = hold_file.read_bytes()
    assert live_gate.restore_hold(saved, prior.KRAKEN).agreed

    def stop(patches):
        if stage == "before_pause":

            def interrupted(home, *, now):
                raise OSError("pause interrupted")

            patches.setattr(home_backup, "_fence_restored_home", interrupted)
        elif stage == "before_kill":
            prior._stop_before_the_fence(patches)
        else:
            prior.restore._refuse_writes(patches, "entry-freeze.json")

    restored = prior._restore_stopping(saved, tmp_path_factory, monkeypatch, stop)
    assert hold_file.read_bytes() == original
    if live_gate.kill_state(restored).engaged:
        live_gate.release_kill(restored)
    hold = live_gate.restore_hold(restored, prior.KRAKEN)
    assert hold is not None and not hold.agreed and hold.journal is None

    # The stop sold the position since backup. The account now contains only
    # the operator's own coins, despite the old agreement for the same quantity.
    prior.restore._live(restored, monkeypatch, venue=prior.KRAKEN)
    exchange = prior.restore._Exchange(pair=prior.KRAKEN_PAIR, base=prior.OWNED)
    assert prior.restore._tick(restored, prior.KRAKEN, exchange, prior.restore.EXIT) == 0
    assert exchange.sent() == []
    assert not live_gate.restore_hold(restored, prior.KRAKEN).agreed


def test_copying_stops_before_config_if_a_hold_cannot_be_installed(tmp_path_factory, monkeypatch):
    saved = prior._agreed_and_released(tmp_path_factory, monkeypatch)
    archive, target = prior._archive_keeping_history(saved, tmp_path_factory)
    hold = live_gate.restore_hold_path(target, prior.KRAKEN)
    install = home_backup._install_restored_file

    def interrupt(source, destination):
        if destination == hold:
            raise OSError("hold cannot be installed")
        install(source, destination)

    monkeypatch.setattr(home_backup, "_install_restored_file", interrupt)
    with pytest.raises(OSError, match="hold cannot be installed"):
        home_backup.restore(archive, target)
    assert not (target / "config.json").exists()
