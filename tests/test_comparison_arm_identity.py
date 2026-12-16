"""A paper run cannot inherit another run's decisions in the second it starts."""

import json
import time

import pytest

from krellbot import cli, journal, run
from krellbot.application.paper import PaperService
from krellbot.application.paper_replay_compare import ComparisonPage, project_replay_compare
from krellbot.storage import paper_tick_evidence
from tests.test_paper_vs_replay_attribution import (
    HEADER,
    J10_ROWS,
    _arm_eth,
    _journal,
    _store_dataset,
    _tick,
    _tick_engine,
)

pytestmark = pytest.mark.usefixtures("fresh_keyring")
MARKET = {"venue": "coinbase", "pair": "ETH-USD"}


def rearm(home):
    assert PaperService(home).disarm(**MARKET).ok
    return _arm_eth(home)


@pytest.fixture
def frozen_arm(home, monkeypatch):
    stamp = int(time.time())
    monkeypatch.setattr(run, "_now_seconds", lambda: stamp)
    monkeypatch.setattr(cli, "_now_seconds_tick", lambda: stamp)
    arm = _arm_eth(home)
    _store_dataset(home, J10_ROWS)
    return arm


DEFAULT_PAGE = ComparisonPage(0, 24)


def read(home, page=DEFAULT_PAGE):
    return project_replay_compare(home, **MARKET, page=page)


def test_real_refusal_belongs_only_to_the_original_numbered_arm(home, frozen_arm):
    assert PaperService(home).pause_entries(**MARKET).ok
    _tick_engine(home, "coinbase", HEADER, J10_ROWS[:5])
    old = read(home)
    assert old["comparison"]["refusals"]["events"][0]["code"] == "entries_paused"
    current = rearm(home)
    assert current.armed_at_ts == frozen_arm.armed_at_ts
    assert current.arm_id != frozen_arm.arm_id
    assert current.pack_sha256 == frozen_arm.pack_sha256
    assert read(home)["unavailable"]["code"] == "no_ticks_since_arm"
    assert read(home, None)["unavailable"]["code"] == "no_ticks_since_arm"
    _tick_engine(home, "coinbase", HEADER, J10_ROWS[:6])
    new = read(home)
    assert new["window"]["paper_ticks"] == 1
    assert new["bar_count"] == 1
    assert new["comparison"]["refusals"]["events"] == []
    assert new["comparison"]["run_sha256"] != old["comparison"]["run_sha256"]
    assert "arm_id" not in json.dumps(new)
    assert "arm_id" not in json.dumps(journal.read_records_lenient(home))


@pytest.mark.parametrize("source", ["missing", "legacy", "tampered"])
def test_unbound_boundary_is_unknown_but_a_later_legacy_decision_survives(home, frozen_arm, source):
    current = rearm(home)
    boundary = _tick(frozen_arm, 4, "entry", intent_refused="daily_loss_limit")
    boundary["ts"] = current.armed_at_ts
    later = _tick(current, 5, "entry", intent_refused="minimum_not_met")
    _journal(home, boundary, later)
    if source != "missing":
        options = {} if source == "legacy" else {"arm_id": frozen_arm.arm_id}
        paper_tick_evidence.save(home, boundary, current.pack_sha256, reference="100", blocked=False, **options)
    if source == "tampered":
        (path,) = (home / "evidence" / "paper-ticks-v1").glob("*.json")
        envelope = json.loads(path.read_bytes())
        envelope["body"]["arm_id"] = current.arm_id
        path.write_text(json.dumps(envelope), encoding="utf-8")
    result = read(home)
    first, second = result["bars"]
    assert first["class"] == "unknown"
    assert first["reason_code"] == "run_identity_unknown"
    assert not any(m["source"] == "paper" for m in first["markers"])
    assert first["paper"] is None
    assert first["attribution"]["data"] == "unknown"
    assert "daily_loss_limit" not in json.dumps(result)
    assert second["reason_code"] == "positions_differ"
    assert [m["action"] for m in second["markers"] if m["kind"] == "refusal"] == ["minimum_not_met"]
    assert [e["code"] for e in result["comparison"]["refusals"]["events"]] == ["minimum_not_met"]


def test_delayed_earlier_tick_and_different_pack_are_excluded_by_verified_evidence(home, frozen_arm):
    current = rearm(home)
    old = _tick(frozen_arm, 4, "entry", entries_paused=True)
    other = _tick(current, 5, "entry", intent_refused="minimum_not_met")
    _journal(home, old, other)
    paper_tick_evidence.save(home, old, current.pack_sha256, arm_id=frozen_arm.arm_id, blocked=False, reference=None)
    paper_tick_evidence.save(home, other, "a" * 64, blocked=False, reference=None)
    assert read(home)["unavailable"]["code"] == "no_ticks_since_arm"


def duplicate_refusals(home, monkeypatch):
    """Model a journal collision directly. The scheduler deduplicates a repeated bar."""
    stamp = int(time.time())
    monkeypatch.setattr(run, "_now_seconds", lambda: stamp)
    monkeypatch.setattr(cli, "_now_seconds_tick", lambda: stamp)
    first_arm = _arm_eth(home)
    first = _tick(first_arm, 4, "entry", entries_paused=True)
    first["ts"] = first_arm.armed_at_ts
    _journal(home, first)
    paper_tick_evidence.save(home, first, first_arm.pack_sha256, arm_id=first_arm.arm_id, blocked=False, reference=None)
    assert paper_tick_evidence.lookup(home, first).arm_id == first_arm.arm_id

    current = rearm(home)
    assert current.arm_id != first_arm.arm_id
    assert current.armed_at_ts == first_arm.armed_at_ts
    second = _tick(current, 4, "entry", entries_paused=True)
    second["ts"] = current.armed_at_ts
    assert json.dumps(first) == json.dumps(second)
    _journal(home, second)
    paper_tick_evidence.save(home, second, current.pack_sha256, arm_id=current.arm_id, blocked=False, reference=None)
    assert paper_tick_evidence.lookup(home, first).arm_id == current.arm_id


def test_identical_refusals_from_two_arms_cannot_borrow_the_last_sidecar(home, monkeypatch):
    duplicate_refusals(home, monkeypatch)
    _store_dataset(home, J10_ROWS)
    result = read(home)
    assert result["window"]["paper_ticks"] == 2
    (bar,) = result["bars"]
    assert bar["class"] == "unknown" and bar["reason_code"] == "duplicate_ticks"
    assert bar["attribution"]["data"] == "unknown"
    assert not any(m["source"] == "paper" for m in bar["markers"])
    assert not result["comparison"]["refusals"]["events"]
    assert "entries_paused" not in json.dumps(result)
