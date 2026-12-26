"""One joint pack replays one decision in isolated paper through the frozen BTC study, and writes nothing.

The pack, recording and spot bar are the synthetic documented example. A receipt is simulated research
evidence about that tape, never market performance.
"""

import json
from copy import deepcopy
from decimal import ROUND_UP, Inexact, Rounded, localcontext
from pathlib import Path

import pytest

from krellbot.application.btc_events import bind
from krellbot.application.experiment_verifier import ExperimentRefused
from krellbot.application.joint_paper import RECEIPT, replay, verify
from krellbot.pack import check_document
from krellbot.research import experiment_manifest as manifest
from krellbot.research.holdout_locks import HoldoutLockKey, holdout_locks_path, record_holdout_lock
from tests.test_btc_events import DECISION, NOW
from tests.test_forecast_split import locked_registry
from tests.test_prediction_run_recovery import fixture as recovery_fixture

fixture = recovery_fixture

EXAMPLE = Path(__file__).resolve().parents[1] / "docs" / "examples" / "joint"
MARK = "DEMO-VALUE"


def example():
    """The documented joint pack and its inputs, as JSON."""
    return tuple(json.loads((EXAMPLE / name).read_bytes()) for name in ("pack.json", "inputs.json"))


def files(home):
    return {path.relative_to(home).as_posix(): path.read_bytes() for path in home.rglob("*") if path.is_file()}


def outcome(receipt):
    paper = receipt["paper"]
    return paper["status"], paper["reason"], paper["sequence"]


def shown_by_decision(pack, inputs, field, value):
    """The example with a later decision and, after the source time and by that decision, a reading that shows
    the outcome."""
    pack, inputs = deepcopy(pack), deepcopy(inputs)
    pack["decision_ms"] = NOW + 500
    shown = deepcopy(inputs["recording"]["observations"][0])
    shown["captured_at_ms"] = shown["market"]["observed_at_ms"] = shown["book"]["observed_at_ms"] = NOW + 300
    shown["market"][field] = value
    inputs["recording"]["observations"].insert(1, shown)
    return pack, inputs


def test_the_documented_joint_pack_replays_one_paper_decision_in_an_empty_home(tmp_path):
    pack, inputs = example()
    original = deepcopy((pack, inputs))
    receipt = replay(tmp_path / "home", pack, inputs)
    assert (pack, inputs) == original
    assert not (tmp_path / "home").exists()
    assert receipt["format"] == RECEIPT and "python" not in receipt["engine"]
    assert receipt["pack_sha256"] == manifest.digest(pack)
    assert receipt["recording_sha256"] == manifest.digest(inputs["recording"])
    assert receipt["spot_sha256"] == manifest.digest(inputs["spot"])
    terms = bind(inputs["recording"], pack["spot_input"], decision_ms=DECISION, as_of_ms=pack["as_of_ms"])
    assert receipt["contract_sha256"] == terms["contract_sha256"]
    assert receipt["receipt_sha256"] == manifest.digest({k: v for k, v in receipt.items() if k != "receipt_sha256"})
    # The prior 0.50 and the uncalibrated probe 0.60, averaged with equal weight.
    assert (receipt["probe"]["probability_yes"], receipt["probability_yes"]) == ("0.60", "0.55")
    paper = receipt["paper"]
    assert (paper["status"], paper["reason"], paper["probability_yes"]) == ("ran", None, "0.55")
    assert [step["status"] for step in paper["sequence"]] == ["waiting", "filled", "settled"]
    assert [step["at_ms"] for step in paper["sequence"]] == [DECISION, NOW + 1000, NOW + 2000]
    assert paper["sequence"][1]["fills"] == [
        {"side": "buy_yes", "quantity": "2", "price": "0.5", "fee": "0.035", "is_stop": False}
    ]
    assert paper["sequence"][2]["payout"] == "2"
    assert paper["sequence_sha256"] == manifest.digest(paper["sequence"])


def test_a_receipt_is_the_same_in_any_home_under_any_context_and_line_ending(tmp_path):
    pack, inputs = example()
    receipt = replay(tmp_path / "a", pack, inputs)
    with localcontext() as context:
        context.prec, context.rounding = 3, ROUND_UP
        context.traps[Inexact] = context.traps[Rounded] = True
        assert replay(tmp_path / "b", pack, inputs) == receipt
    crlf = [json.loads((EXAMPLE / name).read_bytes().replace(b"\n", b"\r\n")) for name in ("pack.json", "inputs.json")]
    assert replay(tmp_path / "c", *crlf) == receipt


def test_verify_compares_the_whole_receipt_with_a_local_rerun(tmp_path):
    pack, inputs = example()
    receipt = replay(tmp_path, pack, inputs)
    assert verify(tmp_path / "elsewhere", pack, inputs, receipt)
    fee = deepcopy(receipt)
    fee["paper"]["sequence"][1]["fills"][0]["fee"] = "0"
    later = deepcopy(inputs)
    later["spot"]["candles"][0]["received_ms"] += 1
    edge = deepcopy(pack)
    edge["event_contract"]["minimum_edge"] = "0.01"
    assert not verify(tmp_path, pack, inputs, fee)
    assert not verify(tmp_path, pack, later, receipt)
    assert not verify(tmp_path, edge, inputs, receipt)


def test_recorded_contract_terms_other_than_the_packs_refuse_the_replay(tmp_path):
    pack, inputs = example()
    other = deepcopy(pack)
    other["rules_digest"] = "0" * 64
    changed = deepcopy(inputs)
    for row in changed["recording"]["observations"]:
        row["market"]["rules_primary"] = "BTC/USD test index above $101 at cutoff."
    for joint, data in ((other, inputs), (pack, changed)):
        with pytest.raises(ValueError, match=r"^The recorded contract terms are not the ones this pack names\.$"):
            replay(tmp_path, joint, data)


def test_the_rules_digest_is_checked_exactly_when_the_receipt_names_a_contract(tmp_path):
    pack, inputs = example()
    late = deepcopy(inputs)
    late["spot"]["candles"][0]["received_ms"] = DECISION
    # The study records the contract of a decision that is too late only by a later reading or a late bar.
    for joint, data in (shown_by_decision(pack, inputs, "result", "yes"), (pack, late)):
        assert replay(tmp_path, joint, data)["contract_sha256"] is not None
        with pytest.raises(ValueError, match=r"^The recorded contract terms are not the ones this pack names\.$"):
            replay(tmp_path, {**joint, "rules_digest": "0" * 64}, data)
    # A decision too late by its own clock names no contract, so no digest is compared and nothing runs.
    cutoff = deepcopy(pack)
    cutoff["spot_input"]["cutoff_ms"] = cutoff["decision_ms"]
    receipt = replay(tmp_path, {**cutoff, "rules_digest": "0" * 64}, inputs)
    assert receipt["contract_sha256"] is None and outcome(receipt) == ("skipped", "past_cutoff", [])


@pytest.mark.parametrize(("field", "value"), [("result", "yes"), ("settlement_value", "1")])
def test_a_receipt_says_when_a_reading_by_the_decision_already_showed_the_outcome(tmp_path, field, value):
    pack, inputs = shown_by_decision(*example(), field, value)
    receipt = replay(tmp_path, pack, inputs)
    # The paper execution is the one the decision would have had, payout included: only the label tells.
    assert outcome(receipt)[:2] == ("ran", None) and receipt["paper"]["sequence"][-1]["payout"] == "2"
    assert receipt["label"] == {"effect": "too_late", "reason": "outcome_known"}


def test_a_receipt_carries_the_studys_label_only_for_a_decision_the_study_does_not_judge(tmp_path):
    pack, inputs = example()
    settled_no = deepcopy(inputs)
    settled_no["recording"]["observations"][2]["market"]["result"] = "no"
    won, lost = replay(tmp_path, pack, inputs), replay(tmp_path, pack, settled_no)
    # Judged on a settled outcome: one helps the blend and one hurts it, and neither receipt says which.
    assert [receipt["paper"]["sequence"][-1]["payout"] for receipt in (won, lost)] == ["2", "0"]
    assert won["label"] is lost["label"] is None
    unsettled = deepcopy(inputs)
    del unsettled["recording"]["observations"][2]
    late = deepcopy(inputs)
    late["spot"]["candles"][0]["received_ms"] = DECISION
    cutoff = deepcopy(pack)
    cutoff["spot_input"]["cutoff_ms"] = cutoff["decision_ms"]
    unknown = deepcopy(pack)
    unknown["spot_input"]["reference"] = "unknown"
    for joint, data, effect, reason in (
        (pack, unsettled, "unknown", "no_final"),
        (pack, late, "too_late", "late_publication"),
        (cutoff, inputs, "too_late", "past_cutoff"),
        (unknown, inputs, "skipped", "unknown_reference"),
    ):
        assert replay(tmp_path, joint, data)["label"] == {"effect": effect, "reason": reason}


def test_no_close_or_no_later_depth_never_fills_and_never_falls_back_to_the_prior(tmp_path):
    pack, inputs = example()
    late = deepcopy(inputs)
    late["spot"]["candles"][0]["received_ms"] = DECISION
    receipt = replay(tmp_path, pack, late)
    assert receipt["probability_yes"] is None and receipt["probe"]["skip_reason"] == "no_available_close"
    assert outcome(receipt) == ("skipped", "no_available_close", [])
    depth = deepcopy(inputs)
    depth["recording"]["observations"][1]["book"] = None
    receipt = replay(tmp_path, pack, depth)
    assert receipt["probability_yes"] == "0.55"
    assert outcome(receipt) == ("blocked", "missing_later_depth", [])


def test_a_placeholder_reference_or_a_decision_at_the_cutoff_is_a_named_skip(tmp_path):
    pack, inputs = example()
    unknown = deepcopy(pack)
    unknown["spot_input"]["reference"] = "unknown"
    late = deepcopy(pack)
    late["spot_input"]["cutoff_ms"] = late["decision_ms"]
    for joint, reason in ((unknown, "unknown_reference"), (late, "past_cutoff")):
        assert check_document(joint) == []
        receipt = replay(tmp_path, joint, inputs)
        assert outcome(receipt) == ("skipped", reason, [])
        assert receipt["probe"] is receipt["probability_yes"] is receipt["contract_sha256"] is None


def test_a_withheld_forecast_blocks_the_replay_and_the_home_is_unchanged(tmp_path, fixture):
    _, clock, client, _ = fixture
    locked_registry(tmp_path, client, clock)
    pack, inputs = example()
    inputs["recording"]["market_id"] = pack["event_contract"]["market"]["market_id"] = "TEST"
    for row in inputs["recording"]["observations"]:
        row["market"]["id"]["market_ticker"] = "TEST"
    before = files(tmp_path)
    receipt = replay(tmp_path, pack, inputs)
    assert outcome(receipt) == ("blocked", "forecast_withheld", [])
    assert receipt["label"] == {"effect": "blocked", "reason": "forecast_withheld"}
    assert receipt["probe"] is receipt["probability_yes"] is receipt["contract_sha256"] is None
    assert files(tmp_path) == before


def test_a_holdout_lock_blocks_the_replay_and_an_unreadable_one_refuses_it(tmp_path):
    pack, inputs = example()
    record_holdout_lock(
        tmp_path,
        HoldoutLockKey(pack["id"], "kraken", "BTCUSD", "1h"),
        holdout_from_ms=NOW - 10,
        holdout_to_ms=NOW + 1000,
        locked_at="2026-12-13T00:00:00Z",
        job_id="x",
        run_id=None,
    )
    before = files(tmp_path)
    receipt = replay(tmp_path, pack, inputs)
    assert outcome(receipt) == ("blocked", "holdout_overlap", [])
    assert receipt["label"] == {"effect": "blocked", "reason": "holdout_overlap"}
    assert receipt["probe"] is receipt["probability_yes"] is None
    assert files(tmp_path) == before
    holdout_locks_path(tmp_path).write_text("{", encoding="utf-8")
    with pytest.raises(ExperimentRefused) as caught:
        replay(tmp_path, pack, inputs)
    assert caught.value.code == "holdout_locks_unreadable"


def test_a_pack_that_fails_lint_or_other_inputs_are_refused_with_fixed_messages(tmp_path):
    pack, inputs = example()
    decimal_version = {**pack, "event_contract": {**pack["event_contract"], "schema_version": 2.0}}
    for joint in ({**pack, "model": MARK}, {**pack, "schema_version": 2}, decimal_version, [pack], None):
        with pytest.raises(ValueError) as caught:
            replay(tmp_path, joint, inputs)
        assert str(caught.value) == "Choose a joint pack that passes lint."
    for data in ({**inputs, "pack": MARK}, {"spot": inputs["spot"]}, [inputs], None):
        with pytest.raises(ValueError) as caught:
            replay(tmp_path, pack, data)
        assert str(caught.value) == "Supply exactly one event recording and one spot history."
    foreign = deepcopy(inputs)
    foreign["recording"]["source"] = MARK
    with pytest.raises(ValueError) as caught:
        replay(tmp_path, pack, foreign)
    assert MARK not in str(caught.value)
    assert list(tmp_path.iterdir()) == []
