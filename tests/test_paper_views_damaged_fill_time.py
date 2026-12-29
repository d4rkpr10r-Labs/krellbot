"""Read-only paper evidence stays usable alongside a damaged fill timestamp."""

import json
import os
from concurrent.futures import ThreadPoolExecutor

import pytest

from krellbot.api.app import _paper_history_view
from krellbot.application import paper
from tests.test_forward_paper_ledger import _fill, _journal_record, _seed_journal, _seed_paper_state
from tests.test_paper_apply_revision_keeps_position import _finished


@pytest.mark.parametrize("stamp", [float("nan"), float("inf"), float("-inf"), "yesterday", {}, []])
def test_history_preserves_ids_and_hides_money_even_when_time_is_unknown(tmp_path, stamp):
    _seed_journal(tmp_path, [_journal_record(ts=100, venue="kraken", pack="test", pair="SUIUSD", detail={})])
    _seed_paper_state(
        tmp_path,
        "kraken",
        fills=[
            dict(_fill("bad", "SUIUSD"), ts_ms=stamp),
            dict(_fill("good", "SUIUSD"), ts_ms="4000"),
        ],
    )
    path = tmp_path / "run" / "paper-kraken.json"
    before = path.read_bytes()
    (run,) = _paper_history_view(tmp_path)["runs"]
    assert run["recent_fills"] == [
        {"coid": "bad", "side": "buy", "ts_ms": 0},
        {"coid": "good", "side": "buy", "ts_ms": 4000},
    ]
    assert path.read_bytes() == before


@pytest.mark.parametrize("stamp", [float("nan"), float("inf"), float("-inf")])
def test_timed_views_keep_healthy_rows_in_order_without_inventing_a_date(tmp_path, stamp):
    _seed_paper_state(
        tmp_path,
        "kraken",
        fills=[
            _fill("later", "SUIUSD", ts_ms=4000),
            dict(_fill("bad", "SUIUSD"), ts_ms=stamp),
            _fill("first", "SUIUSD", ts_ms=2000),
        ],
    )
    path = tmp_path / "run" / "paper-kraken.json"
    before = path.read_bytes()
    state = json.loads(before)
    assert [f["ts_ms"] for f in paper._fills_for_pair(state, "SUIUSD")] == [2000, 4000]
    assert [f["ts_ms"] for f in paper._all_fills(state)] == [2000, 4000]
    events = paper.project_forward_paper_ledger(tmp_path)["events"]
    assert [(e["ts"], e["detail"]["coid"]) for e in events] == [(2, "first"), (4, "later")]
    assert path.read_bytes() == before


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="POSIX named pipe")
def test_history_does_not_wait_for_a_writer_when_the_wallet_is_a_pipe(tmp_path):
    _seed_journal(tmp_path, [_journal_record(ts=100, venue="kraken", pack="test", pair="SUIUSD", detail={})])
    path = tmp_path / "run" / "paper-kraken.json"
    path.parent.mkdir()
    os.mkfifo(path)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(_paper_history_view, tmp_path)
        try:
            (run,) = future.result(timeout=3)["runs"]
        finally:
            _finished(future, pipe=path, seconds=0)
    assert run["ticks_total"] == 1
    assert run["recent_fills"] == []
    assert path.is_fifo()
