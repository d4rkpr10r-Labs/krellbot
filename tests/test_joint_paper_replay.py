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
    assert receipt["probe"] is receipt["probability_yes"] is None
    assert files(tmp_path) == before
    holdout_locks_path(tmp_path).write_text("{", encoding="utf-8")
    with pytest.raises(ExperimentRefused) as caught:
        replay(tmp_path, pack, inputs)
    assert caught.value.code == "holdout_locks_unreadable"


def test_a_pack_that_fails_lint_or_other_inputs_are_refused_with_fixed_messages(tmp_path):
    pack, inputs = example()
    for joint in ({**pack, "model": MARK}, {**pack, "schema_version": 2}, [pack], None):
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
