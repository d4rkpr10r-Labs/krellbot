"""Named replay hashes distinguish a recorded pack, its environment and a changed strategy."""

import hashlib
import json

import pytest

from krellbot.predictions.replay import replay
from tests.test_prediction_exact_replay import exact, tape
from tests.test_prediction_record_replay import strategy


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def test_named_hashes_bind_distinct_inputs_and_preserve_the_pinned_pack():
    saved = exact()
    result = replay(tape(), saved)
    evidence = result["evidence"]
    assert evidence["kind"] == "exact"
    assert evidence["pack_sha256"] == saved["pack_revision"] == evidence["effective_pack_sha256"]
    assert evidence["recording_sha256"] == digest(tape()) == result["sha256"]
    assert evidence["scenario_sha256"] == digest(evidence["scenario"])
    assert evidence["ordered_decisions_sha256"] == digest(result["events"])
    assert evidence["cash_sha256"] == digest(result["account"])
    assert evidence["metadata_sha256"] == digest(evidence["metadata"])
    assert "Published reading" not in json.dumps(evidence)
    assert replay(tape(), saved)["evidence"] == evidence

    variant = replay(tape(), {**saved, "changes": {"minimum_edge": "0.8000"}})
    changed = variant["evidence"]
    assert changed["kind"] == "variant" and saved == exact()
    for key in ("pack_sha256", "recording_sha256", "metadata_sha256"):
        assert changed[key] == evidence[key]
    for key in ("scenario_sha256", "effective_pack_sha256", "ordered_decisions_sha256", "cash_sha256"):
        assert changed[key] != evidence[key]
    assert changed["scenario"]["changes"] == {"minimum_edge": "0.8000"}
    assert variant["account"]["orders"] == []
    assert variant["events"][0]["pack_revision"] == changed["effective_pack_sha256"]
    assert replay(tape(), {**saved, "changes": {"risk.max_loss": "4.20"}})["evidence"] == evidence

    other = tape()
    other["observations"][0]["captured_at_ms"] += 1
    data = replay(other, saved)["evidence"]
    assert data["pack_sha256"] == evidence["pack_sha256"]
    for key in ("recording_sha256", "scenario_sha256", "metadata_sha256"):
        assert data[key] != evidence[key]


def test_manual_replay_has_distinct_legacy_and_canonical_digests():
    result = replay(tape(), strategy())
    assert result["evidence"]["kind"] == "manual"
    assert result["evidence"]["pack_sha256"] == result["pack_sha256"] != result["strategy_sha256"]


@pytest.mark.parametrize(
    "invalid", [{"market.market_id": "other"}, {"forecast.source": "/private"}, {"risk.max_loss": "-2"}, None]
)
def test_variant_is_bounded_and_cannot_switch_identity(invalid):
    with pytest.raises(ValueError):
        replay(tape(), {**exact(), "changes": invalid})
