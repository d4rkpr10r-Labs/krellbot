"""Exercise Windows sharing failures without accessing a venue."""

from pathlib import Path
from unittest.mock import Mock

import pytest

from krellbot.application import live_gate as gate

pytestmark = pytest.mark.usefixtures("live_capable_release")
NOW = 1_800_000_000


def _grant(home, pair):
    return gate.grant_authorization(home, venue="kraken", pair=pair, confirmation="LIVE", now=NOW, expires_at=NOW + 60)


def _busy():
    error = PermissionError("file in use")
    error.winerror = 32
    return error


def test_one_busy_open_does_not_hide_an_unchanged_grant(home, monkeypatch):
    assert _grant(home, "SUIUSD").ok
    path = gate.auth_path(home)
    read = Path.read_bytes
    attempts = []

    def open_file(p):
        if p == path:
            attempts.append(p)
            if len(attempts) == 1:
                raise _busy()
        return read(p)

    monkeypatch.setattr(Path, "read_bytes", open_file)
    assert gate.read_authorization(home, now=NOW) == [("kraken", "SUIUSD")]
    assert attempts == [path, path]


def test_busy_replace_preserves_both_markets(home, monkeypatch):
    assert _grant(home, "SUIUSD").ok
    write = gate.atomic_write
    calls = []

    def replace(path, raw, **kwargs):
        calls.append(raw)
        if len(calls) == 1:
            raise _busy()
        write(path, raw, **kwargs)

    monkeypatch.setattr(gate, "atomic_write", replace)
    assert _grant(home, "XXBTZUSD").ok
    assert len(calls) == 2 and calls[0] == calls[1]
    assert set(gate.read_authorization(home, now=NOW)) == {("kraken", "SUIUSD"), ("kraken", "XXBTZUSD")}


def test_persistent_contention_never_replaces_or_reuses_a_stale_grant(home, monkeypatch):
    assert _grant(home, "SUIUSD").ok
    path = gate.auth_path(home)
    before = path.read_bytes()
    with monkeypatch.context() as m:
        busy = Mock(side_effect=_busy())
        m.setattr(Path, "read_bytes", busy)
        assert not gate.read_authorization(home, now=NOW)
        assert 1 < busy.call_count <= 8
        assert not _grant(home, "XXBTZUSD").ok
    assert path.read_bytes() == before
