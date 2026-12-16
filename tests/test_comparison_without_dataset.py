"""Recorded paper blockers stay available without any model or research results."""

import json

import pytest

from krellbot.application import paper_replay_compare as compare
from krellbot.application.paper import PaperService
from krellbot.research.holdout_locks import HoldoutLockKey, record_holdout_lock
from krellbot.storage import paper_tick_evidence
from tests.test_paper_vs_replay_attribution import (
    ETH_BREAKOUT,
    J10_BARS,
    J10_ROWS,
    _arm_eth,
    _flat_until_entry,
    _journal,
    _store_dataset,
    _tick,
    _tree,
)

pytestmark = pytest.mark.usefixtures("fresh_keyring")
MARKET = {"venue": "coinbase", "pair": "ETH-USD"}


def inspect(home):
    return compare.project_replay_compare(home, **MARKET, page=compare.ComparisonPage(None, 1))


def test_journal_only_blocks_without_prices_wallet_trades_or_holdout_reads(home, monkeypatch):
    arm = _arm_eth(home)
    ticks = _flat_until_entry(arm, intent_refused="daily_loss_limit")
    sale = _tick(arm, 8, "exit", owned_qty_after="1", intent_refused="stop_cancel_failed")
    held = _tick(arm, 6, "entry")
    paper_tick_evidence.save(home, held, arm.pack_sha256, blocked=True, reference="7999.9876", arm_id=arm.arm_id)
    _journal(home, *ticks, sale, held, _tick(arm, 7, "entry", intent_refused="private text"))

    def forbidden(*args, **kwargs):
        raise AssertionError("journal-only inspection cannot use the wallet or research model")

    for name in ("_wallet_fills", "_read_paper_wallet", "_replay", "check_holdout_lock", "holdout_lock_key"):
        monkeypatch.setattr(compare, name, forbidden)
    before = _tree(home)
    result = inspect(home)
    assert result["status"] == "unavailable"
    assert result["unavailable"]["code"] == "no_covering_dataset"
    assert result["bars"] == []
    assert result["replay"] is result["counts"] is result["bar_count"] is None
    assert "comparison" not in result
    report = result["journal_refusals"]
    assert report["version"] == "1" and report["unknown"] == 0
    assert [e["code"] for e in report["events"]] == [
        "daily_loss_limit",
        "reconcile_blocked",
        "unknown",
        "stop_cancel_failed",
    ]
    assert all(e["source"] == "paper" and report["rules"][e["code"]] for e in report["events"])
    assert report["events"][-1]["signal"] == "exit"
    assert report["events"][0]["bar_ts"] == J10_BARS[4]
    assert "private text" not in json.dumps(result)
    assert "7999.9876" not in json.dumps(result)
    assert "journal_refusals" not in compare.project_replay_compare(home, **MARKET)
    assert _tree(home) == before


def test_missing_coverage_does_not_convert_unknown_or_unfilled_ticks_into_rejections(home):
    first = _arm_eth(home)
    assert PaperService(home).disarm(**MARKET).ok
    arm = _arm_eth(home)
    boundary = _tick(first, 0, "entry", entries_paused=True)
    boundary["ts"] = arm.armed_at_ts
    duplicate = _tick(arm, 1, "entry", entries_blocked=True)
    malformed = _tick(arm, 2, "entry", intent_refused="minimum_not_met", entry_qty="bad")
    _journal(home, boundary, duplicate, duplicate, malformed, _tick(arm, 4, "entry"))
    report = inspect(home)["journal_refusals"]
    assert report["unknown"] == 3
    assert report["events"] == [] and report["rules"] == {}


def test_a_locked_comparison_does_not_return_a_journal_fallback(home):
    arm = _arm_eth(home)
    _journal(home, *_flat_until_entry(arm, intent_refused="daily_loss_limit"))
    _store_dataset(home, J10_ROWS)
    key = HoldoutLockKey(strategy_id=ETH_BREAKOUT["id"], tf="1h", **MARKET)
    record_holdout_lock(
        home,
        key,
        holdout_from_ms=J10_BARS[3],
        holdout_to_ms=J10_BARS[4],
        locked_at="2026-03-01T00:00:00Z",
        job_id="fixture-job",
        run_id=None,
    )
    result = inspect(home)
    assert result["unavailable"]["code"] == "holdout_locked"
    assert "journal_refusals" not in result and "comparison" not in result


def test_journal_only_counts_identical_cross_run_refusals_as_one_unknown_bar(home, monkeypatch):
    from tests.test_comparison_arm_identity import duplicate_refusals

    duplicate_refusals(home, monkeypatch)
    before = _tree(home)
    result = inspect(home)
    assert result["status"] == "unavailable"
    assert result["unavailable"]["code"] == "no_covering_dataset"
    assert result["window"]["paper_ticks"] == 2
    assert "comparison" not in result
    assert result["journal_refusals"] == {"version": "1", "events": [], "rules": {}, "unknown": 1}
    assert "entries_paused" not in json.dumps(result)
    assert _tree(home) == before
