"""A strategy saved in several formats imports as drafts only, and importing it again changes nothing.

One strategy id holds a v1 spot pack, a recurring 1.1 plan, an event pack and a joint pack, each validated where it
was saved. Its strategy file brings the two spot revisions into another home as unvalidated drafts and leaves the
event and joint revisions out, as main already does: they start from Prediction markets, never from a strategy
file. The receiving owner then validates the plan, and the same file imported again finds both drafts already there
and writes nothing, so the owner's validation stands. No run, arm or operational store appears. Every pack is a
synthetic fixture or the documented joint example.
"""

from __future__ import annotations

from pathlib import Path

from krellbot.application import strategy_bundle
from krellbot.application.strategy import StrategyDraftService
from tests.test_joint_pack_format import example
from tests.test_recurring_spot_orders import plan
from tests.test_strategy_bundle_round_trip import _fixture_pack, _snapshot


def test_a_strategy_saved_in_several_formats_imports_as_drafts_only_and_importing_again_changes_nothing(
    tmp_path: Path,
) -> None:
    joint, _inputs = example()
    strategy_id = joint["id"]
    packs = {
        "spot": {**_fixture_pack(), "id": strategy_id},
        "spot_plan": {**plan(), "id": strategy_id},
        "event_contract": {**joint["event_contract"], "id": strategy_id},
        "joint": joint,
    }
    source = StrategyDraftService(tmp_path / "source")
    saved = {}
    for kind, pack in packs.items():
        revision_id = source.create(pack)["revision_id"]
        assert source.validate(revision_id)["state"] == "validated"
        saved[kind] = revision_id
    raw = strategy_bundle.export_bundle(tmp_path / "source", strategy_id, jobs=None)
    target = tmp_path / "target"

    review = strategy_bundle.dry_run(target, raw)
    strategy_bundle.commit(target, raw, plan_sha256=review["plan_sha256"])

    actions = {row["revision_id"]: (row["action"], row["reason"]) for row in review["revisions"]}
    assert actions == {
        saved["spot"]: ("create", None),
        saved["spot_plan"]: ("create", None),
        saved["event_contract"]: ("left_out", "unsupported_format"),
        saved["joint"]: ("left_out", "unsupported_format"),
    }
    received = StrategyDraftService(target)
    for kind in ("spot", "spot_plan"):
        summary = received.get(saved[kind])
        assert (summary["state"], summary["runnable"]) == ("draft", False)
    assert received.get(saved["event_contract"]) is None and received.get(saved["joint"]) is None
    assert received.validate(saved["spot_plan"])["runnable"] is True
    before = _snapshot(target)

    again = strategy_bundle.dry_run(target, raw)
    result = strategy_bundle.commit(target, raw, plan_sha256=again["plan_sha256"])

    assert result["created"] == []
    assert sorted(result["already_here"]) == sorted([saved["spot"], saved["spot_plan"]])
    assert _snapshot(target) == before
    assert received.get(saved["spot_plan"])["state"] == "validated"
    assert not (target / "ops.sqlite").exists()
    assert source.get(saved["spot"])["state"] == "validated"
