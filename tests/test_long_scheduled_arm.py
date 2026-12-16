"""Measure the full scheduled index separately from the bounded detail window."""

import json
from decimal import Decimal
from time import perf_counter
from types import SimpleNamespace

import pytest

from krellbot.application.paper_replay_compare import ComparisonPage
from krellbot.application.scheduled_decisions import project


def _tick(i, count):
    blocked = i == count // 2
    return {
        "detail": {
            "mode": "paper",
            "reason": "entry",
            "entry_qty": "0",
            "exit_qty": "0",
            "stop_qty": "0",
            "installment": {
                "arm_id": "synthetic",
                "version": 1,
                "bar_ms": i * 3600000,
                "period_ms": 7200000,
                "missed_slots": 0,
                "reason": "frozen" if blocked else "not_due",
                "outcome": "skipped" if blocked else "waiting",
                "cap": "100",
                "allocated": "0",
                "budget": "10",
                "debit": "0",
            },
        }
    }


@pytest.mark.parametrize("count", [1000, 10000])
def test_detailed_page_keeps_first_hold_unknown_count_and_full_interval_index(count):
    armed = SimpleNamespace(arm_id="synthetic", pack_sha256="a" * 64, starting_cash=Decimal(100), cap=100)
    plan = {"timeframe": "1h", "execution": {"budget_schedule": {"every_bars": 2, "cap_quote": "100"}}}
    ticks = {i * 3600000: [_tick(i, count)] for i in range(count, 0, -1)}
    ticks[0] = [ticks[3600000][0]] * 2
    identity = None
    for start in (None, 0):
        before = perf_counter()
        page = project(ticks, armed, plan, ComparisonPage(start, 25), exit_gate=lambda _: None)
        projected = perf_counter()
        payload = json.dumps(page, separators=(",", ":")).encode()
        elapsed = perf_counter() - before
        print(
            f"{count=} {start=} bytes={len(payload)} project_ms={(projected - before) * 1000:.2f} total_ms={elapsed * 1000:.2f}"
        )
        assert page["unknown"] == 1 and len(page["rows"]) == 25
        assert len(page["index"]) == count
        assert [r["bar_ts"] for r in page["index"] if r["blocked"]] == [count // 2 * 3600000]
        if start is None:
            assert page["rows"][12]["reason"] == "frozen"
            identity = page["identity"]
        else:
            assert page["start"] == 0 and page["identity"] == identity
