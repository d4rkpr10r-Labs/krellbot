"""Read-only paper views must never wait for a writer or seed a blocked wallet."""

import os
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import pytest

from krellbot.application import paper
from tests.test_paper_apply_revision_keeps_position import _finished


def _wallet(home):
    path = home / "run" / "paper-kraken.json"
    path.parent.mkdir(exist_ok=True)
    return path


def _reads(home):
    return (
        paper.read_paper_state(home, "kraken")["balances"],
        paper._read_paper_wallet(home, "kraken"),
        paper.project_paper_run_fills(home, venue="kraken", pair="BTCUSD", limit=10)["fills"],
        paper._paper_wallet(home, "kraken", Decimal(1000)),
    )


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="POSIX named pipe")
def test_paper_views_return_without_a_writer(tmp_path):
    path = _wallet(tmp_path)
    os.mkfifo(path)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(_reads, tmp_path)
        try:
            assert future.result(timeout=3) == ({}, {}, [], None)
        finally:
            _finished(future, pipe=path, seconds=0)
    assert path.is_fifo()


def test_a_directory_never_supplies_a_preview_balance(tmp_path):
    _wallet(tmp_path).mkdir()
    assert _reads(tmp_path) == ({}, {}, [], None)


def test_regular_wallet_keeps_decimal_precision_and_does_not_change(tmp_path):
    path = _wallet(tmp_path)
    data = b'{"balances":{"USD":1.0000000000000001},"seeded":true}'
    path.write_bytes(data)
    assert paper._read_paper_wallet(tmp_path, "kraken")["balances"]["USD"] == Decimal("1.0000000000000001")
    assert path.read_bytes() == data


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="POSIX named pipe")
def test_wallet_replaced_after_the_file_check_is_not_read(tmp_path, monkeypatch):
    path = _wallet(tmp_path)
    path.write_text("{}", encoding="utf-8")
    original = os.open

    def swap(name, flags, *args, **kwargs):
        if name == path:
            assert flags & os.O_NONBLOCK
            path.unlink()
            os.mkfifo(path)
        return original(name, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", swap)
    assert paper._paper_wallet(tmp_path, "kraken", Decimal(1000)) is None
    assert path.is_fifo()
