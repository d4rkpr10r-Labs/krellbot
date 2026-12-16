"""Filling the proposal store never evicts a draft under review."""

import pytest

from krellbot.application import workstation_drafts as drafts
from krellbot.run.lock import TickLock
from tests.test_mcp_workstation_drafts import ACTOR, WATCH, core


@pytest.mark.parametrize("limit", ["MAX_PROPOSALS", "MAX_PROPOSAL_BYTES"])
def test_limit_keeps_existing_draft_readable_and_idempotent(home, monkeypatch, limit):
    saved = core(home).call(ACTOR, "draft_watchlist", WATCH)
    path = home / "workstation-drafts-v1" / (saved["draft_id"] + ".json")
    original = path.read_bytes()
    monkeypatch.setattr(drafts, limit, 1 if limit == "MAX_PROPOSALS" else len(original))
    assert core(home).call(ACTOR, "draft_watchlist", WATCH)["draft_id"] == saved["draft_id"]
    refused = core(home).call(ACTOR, "draft_watchlist", {**WATCH, "market_id": "XYZ"})
    assert not refused["ok"] and refused["code"] == "unavailable"
    assert "archive reviewed drafts" in str(refused)
    assert list(path.parent.iterdir()) == [path]
    assert path.read_bytes() == original
    assert core(home).call(ACTOR, "workstation_draft", {"draft_id": saved["draft_id"]})["ok"]
    path.rename(home / "archived.json")
    assert core(home).call(ACTOR, "draft_watchlist", {**WATCH, "market_id": "XYZ"})["ok"]


def test_budget_is_checked_under_one_writer_lock(home):
    with TickLock(home, "workstation-drafts-v1") as held:
        assert held
        assert not core(home).call(ACTOR, "draft_watchlist", WATCH)["ok"]
    assert core(home).call(ACTOR, "draft_watchlist", WATCH)["ok"]


def test_duplicate_save_does_not_silently_replace_changed_evidence(home):
    saved = core(home).call(ACTOR, "draft_watchlist", WATCH)
    path = home / "workstation-drafts-v1" / (saved["draft_id"] + ".json")
    changed = path.read_bytes().replace(b"ABC", b"XYZ")
    path.write_bytes(changed)
    assert not core(home).call(ACTOR, "draft_watchlist", WATCH)["ok"]
    assert path.read_bytes() == changed
