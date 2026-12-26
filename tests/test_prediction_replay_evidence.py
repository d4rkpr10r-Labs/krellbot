"""Named replay hashes distinguish a recorded pack, its environment and a changed strategy."""

import hashlib
import json
from copy import deepcopy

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


def without_revision(result):
    """Events and final account with each recorded pack revision removed: decisions and amounts only."""
    events = [{key: value for key, value in event.items() if key != "pack_revision"} for event in result["events"]]
    account = deepcopy(result["account"])
    for order in account["orders"]:
        del order["provenance"]["pack_revision"]
    return events, account


def test_a_variant_changes_outcome_digests_even_when_decisions_and_amounts_match():
    saved = exact()
    run = replay(tape(), saved)
    # The 4.20 loss limit already bounds funding, so a larger run cap changes no decision or amount.
    request = {**saved, "changes": {"risk.per_run_capital": "19.5"}}
    same = replay(tape(), request)
    # No recorded edge reaches 0.8000, so this variant never orders.
    idle = replay(tape(), {**saved, "changes": {"minimum_edge": "0.8000"}})
    assert replay(tape(), request)["evidence"] == same["evidence"]
    for variant in (same, idle):
        assert variant["evidence"]["pack_sha256"] == run["evidence"]["pack_sha256"]
        for key in ("effective_pack_sha256", "scenario_sha256", "ordered_decisions_sha256", "cash_sha256"):
            assert variant["evidence"][key] != run["evidence"][key]

    assert without_revision(same) == without_revision(run)
    assert [event["status"] for event in same["events"]] == ["waiting", "filled", "settled"]
    assert same["account"]["cash"] == run["account"]["cash"] == "5.165"
    assert without_revision(idle) != without_revision(run)
    assert idle["account"]["orders"] == [] and idle["account"]["cash"] == idle["account"]["funding"] == "4.2"


def test_cash_digest_carries_no_revision_without_an_order():
    idle = [replay(tape(), {**exact(), "changes": {"minimum_edge": edge}}) for edge in ("0.8000", "0.9000")]
    first, second = (result["evidence"] for result in idle)
    assert first["effective_pack_sha256"] != second["effective_pack_sha256"]
    assert first["ordered_decisions_sha256"] != second["ordered_decisions_sha256"]
    assert without_revision(idle[0]) == without_revision(idle[1])
    assert first["cash_sha256"] == second["cash_sha256"]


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
