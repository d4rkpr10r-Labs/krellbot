"""Current-arm paper receipts remain inspectable when the v1 replay cannot model an order plan."""

import json
from copy import deepcopy

import pytest

from krellbot import config, journal, run
from krellbot.application import live_gate
from krellbot.application.paper_replay_compare import ComparisonPage, project_replay_compare
from tests import test_recurring_spot_orders as paper
from tests.test_limit_schedule import scheduled
from tests.test_paper_vs_replay_attribution import _tree
from tests.test_recurring_protection_matrix import guarded

pytestmark = pytest.mark.usefixtures("fresh_keyring")


@pytest.fixture(autouse=True)
def align_arm(monkeypatch):
    monkeypatch.setattr(run, "_now_seconds", lambda: paper.fixture.NOW_S - 1)


def read(home, start=None, limit=25):
    before = _tree(home)
    body = project_replay_compare(home, **paper.MARKET, page=ComparisonPage(start, limit))
    assert _tree(home) == before
    assert body["status"] == "unavailable" and body["unavailable"]["code"] == "scheduled_paper_only"
    assert body["replay"] is None and body["bars"] == [] and "comparison" not in body
    return body["scheduled"]


def test_freeze_blocks_a_supplemental_buy_and_preserves_the_prior_spending(home, monkeypatch):
    paper.arm(home, paper.plan(every=1))
    for n in (1, 2):
        paper.step(home, monkeypatch, *(["10"] * n))
    live_gate.engage_kill(home, reason="private operator text", now=paper.fixture.NOW_S)
    paper.step(home, monkeypatch, "10", "10", "10")
    detail = read(home)
    assert [r["reason"] for r in detail["index"]] == ["filled", "filled", "frozen"]
    assert [r["blocked"] for r in detail["index"]] == [False, False, True]
    assert "freeze" in detail["rules"]["frozen"]
    assert detail["rows"][1]["entry_qty"] != "0"
    assert detail["rows"][2]["allocated"] == "50" and detail["rows"][2]["cap"] == "60"
    assert detail["rows"][2]["entry_qty"] == "0"
    assert "private operator text" not in json.dumps(detail)
    assert "arm_id" not in json.dumps(detail)
    assert detail["start"] == 0 and len(detail["identity"]) == 64
    assert "scheduled" not in project_replay_compare(home, **paper.MARKET)


def test_current_limit_deadline_and_rule_survive_paging(home, monkeypatch):
    paper.arm(home, scheduled())
    for prices in (("11",), ("11", "10.1"), ("11", "10.1", "10.1")):
        slot = paper.step(home, monkeypatch, *prices)
    first = read(home, limit=1)
    assert [r["reason"] for r in first["index"]] == ["limit_waiting", "limit_waiting", "limit_expired"]
    assert [r["blocked"] for r in first["index"]] == [False, False, True]
    assert first["start"] == 2
    assert "deadline" in first["rules"]["limit_expired"]
    assert first["rows"][0]["deadline_ms"] == slot["limit"]["expires_ms"]
    previous = read(home, start=0, limit=1)
    assert previous["identity"] == first["identity"] and previous["index"] == first["index"]
    assert previous["start"] == 0 and len(previous["rows"]) == 1
    assert previous["rows"][0]["signal"] == "entry"


def test_protection_guard_and_stop_observed_on_distinct_bars(home, monkeypatch):
    paper.arm(home, guarded())
    prices = ("10", "10", "8", "10")
    for i in range(1, 5):
        paper.step(home, monkeypatch, *prices[:i])
    report = read(home)
    assert report["index"][3]["reason"] == "cooldown"
    assert "lock bars 2" in report["rules"]["cooldown"]
    assert report["rows"][2]["stop_qty"] != "0" and report["rows"][3]["stop_qty"] == "0"


@pytest.mark.parametrize("issue", ["foreign", "missing", "unreadable", "duplicate", "future_reason", "oversized"])
def test_unbound_or_inconsistent_receipts_cannot_claim_a_block_or_fill(home, monkeypatch, issue):
    paper.arm(home, paper.plan(every=1))
    paper.step(home, monkeypatch, "10")
    records = deepcopy(paper.fixture._tick_records(home))
    current = records[-1]
    row = current["detail"]["installment"]
    if issue == "foreign":
        row["arm_id"] = "old"
    elif issue == "missing":
        del current["detail"]["installment"]
    elif issue == "unreadable":
        row["bar_ms"] += 1
    elif issue == "duplicate":
        records.append(current)
    elif issue == "future_reason":
        row["reason"] = "untrusted explanation"
    else:
        row["allocated"] = "1e999999999"
    monkeypatch.setattr(journal, "read_records_lenient", lambda _: records)
    result = read(home)
    assert not result["index"] and result["unknown"] == 1
    assert "untrusted explanation" not in json.dumps(result)


def test_changed_pack_bytes_never_expose_receipts(home, monkeypatch):
    from pathlib import Path

    paper.arm(home, paper.plan(every=1))
    paper.step(home, monkeypatch, "10")
    record = config.load_config(home).armed[0]
    path = Path(record.pack_path)
    path.write_bytes(path.read_bytes() + b" ")
    result = project_replay_compare(home, **paper.MARKET, page=ComparisonPage(None, 10))
    assert "scheduled" not in result and result["unavailable"]["code"] == "pack_changed_since_arm"


def test_stop_sale_and_take_profit_do_not_masquerade_as_skipped_buys(home, monkeypatch):
    from tests.test_scaled_spot_orders import ladder

    paper.arm(home, ladder())
    paper.step(home, monkeypatch, "10")
    paper.step(home, monkeypatch, "10", "10.6")
    paper.step(home, monkeypatch, "10", "10.6", "8")
    report = read(home)
    assert report["index"][1]["reason"] == "take_profit" and not report["index"][1]["blocked"]
    assert report["rows"][1]["exit_qty"] != "0"
    assert report["rows"][2]["stop_qty"] != "0"


def test_new_decision_invalidates_old_navigation_and_evidence_identity(home, monkeypatch):
    paper.arm(home, paper.plan(every=1))
    paper.step(home, monkeypatch, "10")
    first = read(home)
    paper.step(home, monkeypatch, "10", "10")
    second = read(home)
    assert first["identity"] != second["identity"] and first["index"] == second["index"][:1]


def test_scheduled_projection_stays_behind_the_workstation_session(home, monkeypatch):
    from tests.test_ns06_api import _build_app
    from tests.test_paper_vs_replay_attribution import _get, _session

    paper.arm(home, paper.plan(every=1, amount="0.001"))
    paper.step(home, monkeypatch, "10")
    app = _build_app(home)
    path = "/api/v1/paper/replay-compare?venue=kraken&pair=SUIUSD&start=first&limit=1"
    assert _get(app, path, session=None)[0] == 403
    auth = _session(app)
    before = _tree(home)
    status, body = _get(app, path, session=auth)
    assert status == 200 and body["scheduled"]["index"][0]["reason"] == "minimum_not_met"
    assert before == _tree(home)


def test_recorded_exit_hold_is_explicit_even_between_installments(home, monkeypatch):
    paper.arm(home, paper.plan(every=5))
    paper.step(home, monkeypatch, "10")
    paper.step(home, monkeypatch, "10", "10")
    rows = deepcopy(paper.fixture._tick_records(home))
    rows[-1]["detail"].update(reason="exit", exits_pending=["private-id"])
    monkeypatch.setattr(journal, "read_records_lenient", lambda _: rows)
    result = read(home)
    last = result["index"][-1]
    assert last["reason"] == "exits_pending" and last["blocked"]
    assert "earlier exit" in result["rules"]["exits_pending"]
    assert "private-id" not in json.dumps(result)


@pytest.mark.parametrize(
    "kind", ["zero_allocation", "over_budget", "false_debit", "missing_deadline", "future_deadline"]
)
def test_contradictory_spending_or_deadline_evidence_is_unknown(home, monkeypatch, kind):
    purchased = kind in ("zero_allocation", "over_budget")
    paper.arm(home, paper.plan(every=1) if purchased else scheduled(timeout=1))
    paper.step(home, monkeypatch, "11")
    if not purchased:
        paper.step(home, monkeypatch, "11", "11")
    rows = deepcopy(paper.fixture._tick_records(home))
    slot = rows[-1]["detail"]["installment"]
    if kind == "zero_allocation":
        slot["allocated"] = "0"
    elif kind == "over_budget":
        slot["debit"] = "26"
    elif kind == "false_debit":
        slot["debit"] = "1"
    elif kind == "missing_deadline":
        del slot["limit"]["expires_ms"]
    else:
        slot["limit"]["expires_ms"] = slot["bar_ms"] + 1
    monkeypatch.setattr(journal, "read_records_lenient", lambda _: rows)
    assert read(home)["unknown"] == 1
