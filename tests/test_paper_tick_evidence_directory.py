"""Each paper tick checks its evidence directory without recreating it."""

from pathlib import Path

from krellbot.storage import paper_tick_evidence as evidence


def test_repeated_ticks_reuse_the_directory_and_repair_it_after_removal(home, monkeypatch):
    folder = home / "evidence" / "paper-ticks-v1"
    pack = "a" * 64
    mkdir = Path.mkdir
    attempts = []

    def track(path, *args, **kwargs):
        if path == folder:
            attempts.append(path.exists())
        return mkdir(path, *args, **kwargs)

    def save(index):
        tick = {"kind": "tick", "bar_ts": index, "detail": {"mode": "paper"}}
        evidence.save(home, tick, pack, blocked=True, reference=None)
        assert evidence.read(home, tick, pack)["reconcile_blocked"] is True

    monkeypatch.setattr(Path, "mkdir", track)
    save(1)
    attempts.clear()
    save(2)
    assert not attempts
    folder.rename(folder.with_name("previous"))
    save(3)
    assert attempts == [False]
    assert len(list(folder.glob("*.json"))) == 1
