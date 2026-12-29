"""A linked wallet can temporarily disappear while its run still owns a position."""

import pytest

from tests import test_paper_apply_revision_keeps_position as apply


@pytest.mark.parametrize("damage", ["dangling", "loop", "stat_denied"])
def test_apply_preserves_running_revision_until_linked_wallet_is_readable(home, monkeypatch, damage):
    running = apply._save(home, apply._pack(cap=40))
    newer = apply._save(home, apply._pack(cap=40, stop_pct=40, version="1.1.0"), parent=running)
    apply._arm(home, running)
    apply._paper_tick(home, apply.ENTRY)
    wallet = home / "run" / f"paper-{apply.VENUE}.json"
    original = wallet.read_bytes()
    saved = wallet.with_name("saved-wallet")
    if damage != "stat_denied":
        wallet.rename(saved)
        wallet.symlink_to("external-wallet")
        if damage == "loop":
            (wallet.parent / "external-wallet").symlink_to(wallet.name)
    before = apply._on_disk(home)
    with monkeypatch.context() as patch:
        if damage == "stat_denied":
            stat = type(wallet).lstat

            def denied(path):
                if path == wallet:
                    raise PermissionError
                return stat(path)

            patch.setattr(type(wallet), "lstat", denied)
        result = apply._apply(home, newer)
    assert (result.ok, result.effect, result.code) == (False, "refused", "paper_wallet_unreadable")
    assert apply._on_disk(home) == before
    assert apply._record(home).pack_sha256 == running
    if damage != "stat_denied":
        assert wallet.is_symlink()
        target = wallet.parent / "external-wallet"
        if damage == "loop":
            assert target.is_symlink()
            target.unlink()
        saved.rename(target)
    assert wallet.read_bytes() == original
    assert apply._apply(home, newer).ok
    assert apply._record(home).pack_sha256 == newer
    assert wallet.read_bytes() == original
