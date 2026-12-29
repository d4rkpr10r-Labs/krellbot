"""An unavailable wallet must not become a new paper account."""

import pytest

from krellbot import cli, journal
from tests import test_paper_apply_revision_keeps_position as paper


@pytest.mark.parametrize("damage", ["missing_target", "loop", "directory", "invalid_utf8"])
def test_unavailable_wallet_refuses_tick_then_recovers_original_stop(home, capsys, damage):
    paper._arm(home, paper._save(home, paper._pack(stop_pct=50)))
    paper._paper_tick(home, paper.ENTRY)
    stops = paper._resting(paper._paper_venue(home, paper.ENTRY))
    assert stops
    wallet = home / "run" / f"paper-{paper.VENUE}.json"
    saved = wallet.with_name("original-wallet")
    wallet.rename(saved)
    original = saved.read_bytes()
    if damage == "directory":
        wallet.mkdir()
    elif damage == "invalid_utf8":
        wallet.write_bytes(b"\xff")
    else:
        wallet.symlink_to(wallet.name if damage == "loop" else "unavailable")
    candles = home / "offline.csv"
    candles.write_text(
        "".join(f"{b.ts_ms},{b.open},{b.high},{b.low},{b.close},{b.volume}\n" for b in paper._bars(paper.ENTRY)),
        encoding="utf-8",
    )

    def tick():
        return cli._tick_one_venue(home, paper.VENUE, offline=candles, fetch=None, transport=None)

    assert tick() == 1
    assert "paper wallet" in capsys.readouterr().out
    record = journal.read_records_lenient(home)[-1]
    assert record["kind"] == "tick"
    assert record["detail"]["reason"] == "check_incomplete"
    assert record["detail"]["exception"] == "PaperWalletUnreadable"
    assert saved.read_bytes() == original
    if damage == "directory":
        wallet.rmdir()
    elif damage == "invalid_utf8":
        assert wallet.read_bytes() == b"\xff"
        wallet.unlink()
    else:
        assert wallet.is_symlink()
        wallet.unlink()
    saved.rename(wallet)
    assert tick() == 0
    assert paper._resting(paper._paper_venue(home, paper.ENTRY)) == stops
