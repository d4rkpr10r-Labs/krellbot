"""Applying a revision must account for the same paper commitments as a new arm."""

import json

import pytest
import test_paper_apply_revision_keeps_position as fixture

from krellbot import config


def _prepare(home, mode):
    running = fixture._save(home, fixture._pack(cap=10))
    fixture._arm(home, running)
    larger = fixture._save(home, fixture._pack(cap=100, version="1.1.0"), parent=running)
    path = config.config_path(home)
    original = path.read_bytes()
    data = json.loads(original)
    data["armed"].append(
        {
            "pack_id": "other",
            "venue": "coinbase" if fixture.VENUE != "coinbase" else "kraken",
            "pair": "ETHUSD",
            "mode": mode,
            "cap": "20",
            "starting_cash": "1000",
            "armed_at_ts": "soon",
        }
    )
    path.write_text(json.dumps(data), encoding="utf-8")
    assert len(config.load_config(home).unread) == 1
    return larger, original


@pytest.mark.parametrize("mode", ["paper", "shadow"])
def test_apply_waits_for_unread_possible_paper_reservation(home, mode):
    larger, original = _prepare(home, mode)
    before = fixture._on_disk(home)
    result = fixture._apply(home, larger)
    assert (result.ok, result.code) == (False, "over_reserved")
    assert result.revision_after == result.revision_before
    assert fixture._on_disk(home) == before

    config.config_path(home).write_bytes(original)
    assert fixture._apply(home, larger).ok
    assert fixture._record(home).pack_sha256 == larger


def test_unread_live_run_elsewhere_never_reserves_paper_cash(home):
    larger, _ = _prepare(home, "live")
    unread = config.load_config(home).unread
    assert fixture._apply(home, larger).ok
    assert fixture._record(home).pack_sha256 == larger
    assert config.load_config(home).unread == unread
