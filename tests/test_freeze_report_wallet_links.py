"""A wallet entry that cannot be resolved must not look like no committed buys."""

from pathlib import Path

import pytest

from krellbot.application import live_gate
from tests import test_freeze_workstation as freeze

workstation = freeze.workstation


@pytest.mark.parametrize("loop", [False, True], ids=["dangling", "loop"])
def test_unresolved_wallet_fails_report_until_the_target_returns(workstation, tmp_path, loop):
    app, headers, _ = workstation
    wallet = freeze._frozen_wallet(tmp_path)
    target = wallet.with_name("retained-wallet")
    generation = live_gate.freeze_state(tmp_path)
    status, _, empty = freeze.call(app, freeze.PATH, headers)
    assert status == 200 and empty["markets"] == []

    wallet.symlink_to(target.name)
    if loop:
        target.symlink_to(wallet.name)
    freeze._unavailable(app, headers)
    assert wallet.is_symlink()
    assert live_gate.freeze_state(tmp_path) == generation

    if loop:
        target.unlink()
    target.write_bytes(b'{"recent_fills":[{"pair":"SUIUSD","side":"buy"}]}')
    status, _, recovered = freeze.call(app, freeze.PATH, headers)
    assert status == 200
    assert recovered["generation"] == empty["generation"]
    assert recovered["markets"] == [{"venue": "kraken", "market": "SUIUSD", "buy_fills": 1}]
    assert wallet.is_symlink()


def test_wallet_metadata_error_does_not_become_an_empty_report(workstation, tmp_path, monkeypatch):
    app, headers, _ = workstation
    wallet = freeze._frozen_wallet(tmp_path)
    original = Path.lstat

    def denied(path):
        if path == wallet:
            raise PermissionError("private wallet")
        return original(path)

    monkeypatch.setattr(Path, "lstat", denied)
    freeze._unavailable(app, headers)
