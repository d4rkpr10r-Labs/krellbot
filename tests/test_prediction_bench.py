"""Mocked market data, real replay and persisted 10-market rotation."""

import json
import re
from copy import deepcopy
from functools import partial

import pytest

import bench.prediction as bench_prediction
from bench.prediction import (
    FIXTURES,
    FixtureFeed,
    FixtureLoop,
    decision_facts,
    digest,
    document,
    ledger_facts,
    main,
    observe_loop,
    observe_replay,
    replay_inputs,
    validate,
)
from krellbot.application.observation_scheduler import ObservationScheduler, RequestWindow
from krellbot.application.observation_store import ObservationStore
from krellbot.domain.event_contract import PRODUCTION, EventContractId
from krellbot.execution.event_contracts import PredictionPaperLedger
from krellbot.predictions.public_http import PredictionReadError
from krellbot.predictions.replay import _frame

ID = partial(EventContractId, "kalshi", PRODUCTION)


@pytest.mark.parametrize("provider", ["kalshi", "polymarket"])
def test_each_native_side_is_twenty_levels_for_all_hundred_frames(provider):
    recording, _ = replay_inputs(provider)
    assert len(recording["observations"]) == 100
    for index, frame in enumerate(recording["observations"]):
        for leg in ("yes", "no"):
            for side in ("asks", "bids"):
                assert len(frame["book"][leg + "_" + side]) == 20
        assert frame["captured_at_ms"] == recording["observations"][0]["captured_at_ms"] + index * 1000
    row = observe_replay(provider, clock=iter([1, 13]).__next__)
    assert row["elapsed_ns"] == 12
    assert row["events"] == 100 and row["filled"] == ("5" if provider == "polymarket" else "2")
    assert row["fees"] != "0"
    for key in ("workload_sha256", "ordered_event_sha256", "final_ledger_sha256"):
        assert len(row[key]) == 64


def test_all_ten_markets_have_persisted_evidence_without_network(monkeypatch):
    monkeypatch.delenv("KRELLBOT_PREDICTIONS_OFFLINE", raising=False)
    monkeypatch.setattr("urllib.request.build_opener", lambda *a, **k: pytest.fail("unexpected network"))
    loop = observe_loop(clock=iter([0, 12]).__next__)
    assert loop["elapsed_ns"] == 12
    assert loop["markets"] == 10 and loop["passes"] == 90
    # Each run buys at its first check. A holding is next due after four minutes, outside these 90 s.
    assert loop["checks"] == 10 and loop["order_count"] == 10
    # Six sweeps: each contract is due again 15 s after its last capture.
    assert loop["captures"] == 60
    # A buying check reads the market, the fees and the book twice. A capture reads once.
    assert loop["request_count"] == 4 * loop["checks"] + loop["captures"]
    assert loop["age_count"] == 810 and loop["age_p95_ms"] < 30_000
    assert loop["shortfall"] == 0 and loop["gaps"] == 0
    for key in ("workload_sha256", "ordered_event_sha256", "final_ledger_sha256"):
        assert len(loop[key]) == 64


def test_a_check_that_raises_and_recovers_next_minute_still_refuses_the_rotation(monkeypatch):
    monkeypatch.delenv("KRELLBOT_PREDICTIONS_OFFLINE", raising=False)
    fees, failed = FixtureFeed.get_paper_fees, []

    def fail_once(self, market):
        # The scheduler names the run, carries on and retries it in the next minute, where it buys.
        if market.endswith("T3") and not failed:
            failed.append(market)
            raise RuntimeError("fixture fault")
        return fees(self, market)

    monkeypatch.setattr(FixtureFeed, "get_paper_fees", fail_once)
    with pytest.raises(ValueError, match="Failed observation pass"):
        observe_loop(clock=iter([0, 12]).__next__)


def test_timing_without_full_workload_and_digests_is_rejected(monkeypatch):
    monkeypatch.delenv("KRELLBOT_PREDICTIONS_OFFLINE", raising=False)
    result = document("fixture", clock=iter(range(6)).__next__)
    validate(result)
    for key in ("workload_sha256", "ordered_event_sha256", "final_ledger_sha256", "elapsed_ns"):
        broken = deepcopy(result)
        del broken["runs"][0][key]
        with pytest.raises(ValueError):
            validate(broken)
    broken = deepcopy(result)
    broken["runs"][0]["elapsed_ns"] = True
    with pytest.raises(ValueError):
        validate(broken)
    with pytest.raises(ValueError):
        validate(dict(result, runs=result["runs"][:2]))

    for key in ("ordered_event_sha256", "final_ledger_sha256", "workload_sha256"):
        altered = deepcopy(result)
        altered["runs"][2][key] = "0" * 64
        with pytest.raises(ValueError):
            validate(altered)


def test_measured_prediction_report_matches_published_workloads():
    measured = json.loads((FIXTURES / "report.json").read_bytes())
    validate(measured)
    assert len(measured["revision"]) == 40


def test_a_market_captured_once_and_never_again_refuses_the_rotation(monkeypatch):
    monkeypatch.delenv("KRELLBOT_PREDICTIONS_OFFLINE", raising=False)
    append = ObservationStore.append

    def never_due_again(self, provider, market_id, **row):
        # The contract keeps its first sample and is never captured again, without a gap.
        if market_id.endswith("T7"):
            row["next_due_ms"] += 3_600_000
        return append(self, provider, market_id, **row)

    monkeypatch.setattr(ObservationStore, "append", never_due_again)
    with pytest.raises(ValueError, match="Incomplete rotation"):
        observe_loop(clock=iter([0, 12]).__next__)


def test_a_check_refused_once_that_buys_next_minute_still_refuses_the_rotation(monkeypatch):
    monkeypatch.delenv("KRELLBOT_PREDICTIONS_OFFLINE", raising=False)
    fees, refused = FixtureFeed.get_paper_fees, []

    def missing_once(self, market):
        # The run stores a refusal, is due again next minute and buys then. Nothing raises.
        if market.endswith("T3") and not refused:
            refused.append(market)
            raise PredictionReadError(404, "prediction_market_not_found", "fixture fault")
        return fees(self, market)

    monkeypatch.setattr(FixtureFeed, "get_paper_fees", missing_once)
    with pytest.raises(ValueError, match="Incomplete rotation"):
        observe_loop(clock=iter([0, 12]).__next__)
    assert refused


def test_the_fixture_loop_refuses_to_really_wait(tmp_path):
    loop = FixtureLoop(tmp_path, FixtureFeed())
    for wait in (loop.windows["kalshi"].sleep, loop.windows["polymarket"].sleep, loop.runs.wait):
        with pytest.raises(RuntimeError, match="would wait"):
            wait(0.5)


def test_a_changed_fact_names_its_row_and_keys():
    measured = json.loads((FIXTURES / "report.json").read_bytes())
    altered = deepcopy(measured)
    altered["runs"][2]["captures"] += 1
    altered["runs"][2]["ordered_event_sha256"] = "0" * 64
    with pytest.raises(ValueError, match="Missing or changed captures, ordered_event_sha256 for rotation"):
        validate(altered)
    altered = deepcopy(measured)
    altered["runs"][0]["unexpected"] = 1
    del altered["runs"][0]["fees"]
    with pytest.raises(ValueError, match="Missing or changed fees, unexpected for kalshi"):
        validate(altered)


def test_unrelated_new_report_and_ledger_fields_keep_the_reference(monkeypatch):
    monkeypatch.delenv("KRELLBOT_PREDICTIONS_OFFLINE", raising=False)
    step, snapshot = ObservationScheduler.step, PredictionPaperLedger.snapshot

    def wider_step(self, **options):
        report = step(self, **options)
        for part in (report, report.get("capture", {}), report.get("age", {})):
            part["unrelated"] = "added later"
        return report

    def wider_snapshot(self, owner):
        account = snapshot(self, owner)
        account["unrelated"] = "added later"
        for row in account["positions"] + account["orders"]:
            row["unrelated"] = "added later"
        return account

    monkeypatch.setattr(ObservationScheduler, "step", wider_step)
    monkeypatch.setattr(PredictionPaperLedger, "snapshot", wider_snapshot)
    validate(document("fixture", clock=iter(range(6)).__next__))


def test_reading_around_the_request_window_is_caught(monkeypatch):
    monkeypatch.delenv("KRELLBOT_PREDICTIONS_OFFLINE", raising=False)
    monkeypatch.setattr(FixtureFeed, "read", lambda self, market: _frame(self.get_json(market), ID(market)))

    def capture_directly(self, home, provider, market):
        frame = self.feed.get_json(market)
        frame["book"]["observed_at_ms"] -= 250
        return {**self.feed.seed, "market_id": market, "observations": [frame]}

    monkeypatch.setattr(FixtureLoop, "_capture", capture_directly)
    row = observe_loop(clock=iter([0, 12]).__next__)
    assert row["request_count"] == 100
    measured = json.loads((FIXTURES / "report.json").read_bytes())
    measured["runs"][2] = {**row, "machine_sha256": measured["runs"][2]["machine_sha256"]}
    with pytest.raises(ValueError, match="reservations"):
        validate(measured)


def test_printed_facts_reproduce_the_reference(monkeypatch, capsys):
    monkeypatch.delenv("KRELLBOT_PREDICTIONS_OFFLINE", raising=False)
    main(["--facts"])
    assert capsys.readouterr().out == (FIXTURES / "reference.json").read_text(encoding="utf-8")


def test_an_existing_output_path_is_refused_before_measuring(monkeypatch, tmp_path):
    existing = tmp_path / "report.json"
    existing.write_text("kept")
    monkeypatch.setattr("bench.prediction.document", lambda *a, **k: pytest.fail("measured before refusing"))
    with pytest.raises(SystemExit):
        main([str(existing)])
    assert existing.read_text() == "kept"


def test_the_revision_comes_from_the_repository_in_any_working_directory(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    seen = {}

    def measured(revision, *, uncommitted):
        seen.update(revision=revision, uncommitted=uncommitted)
        return {"revision": revision, "uncommitted": uncommitted}

    monkeypatch.setattr("bench.prediction.document", measured)
    main([str(tmp_path / "report.json")])
    assert re.fullmatch("[0-9a-f]{40}", seen["revision"])
    assert all(path.startswith(("src/", "bench/")) for path in seen["uncommitted"])
    assert json.loads((tmp_path / "report.json").read_bytes()) == seen


def test_each_pinned_ledger_and_decision_field_changes_its_digest(monkeypatch):
    monkeypatch.delenv("KRELLBOT_PREDICTIONS_OFFLINE", raising=False)
    seen = {}
    for name in ("ledger_facts", "decision_facts"):
        real = getattr(bench_prediction, name)
        monkeypatch.setattr(
            bench_prediction, name, lambda *a, real=real, name=name: seen.setdefault(name, deepcopy(a)) and real(*a)
        )
    observe_loop(clock=iter([0, 12]).__next__)
    (account,), (run_id, decision) = seen["ledger_facts"], seen["decision_facts"]
    cases = (
        (ledger_facts, account, ["positions", 0], ("observed_ms", "lifecycle", "payout", "settled_quantity")),
        (ledger_facts, account, ["orders", 0], ("fee_model", "fee_schedule", "coid", "provenance")),
        (partial(decision_facts, run_id), decision, [], ("fee_model", "fee_schedule")),
        (partial(decision_facts, run_id), decision, [], ("edge_per_contract", "estimated_cost")),
        (partial(decision_facts, run_id), decision, ["order"], ("fee_model", "fee_schedule", "coid", "provenance")),
    )
    for project, value, path, keys in cases:
        base = digest(project(value))
        for key in keys:
            changed = deepcopy(value)
            row = changed
            for step in path:
                row = row[step]
            row[key] = "changed"
            assert digest(project(changed)) != base, (path, key)
        # A field added later changes nothing.
        added = deepcopy(value)
        row = added
        for step in path:
            row = row[step]
        row["added_later"] = 1
        assert digest(project(added)) == base, path


def test_a_reservation_that_persists_no_slot_is_not_counted(monkeypatch):
    monkeypatch.delenv("KRELLBOT_PREDICTIONS_OFFLINE", raising=False)
    monkeypatch.setattr(RequestWindow, "_reserve", lambda self: None)
    row = observe_loop(clock=iter([0, 12]).__next__)
    assert row["request_count"] == 100 and row["reservations"] == 0
    assert json.loads((FIXTURES / "reference.json").read_bytes())["rotation"]["reservations"] == 100


def test_the_published_report_was_measured_from_committed_source():
    assert json.loads((FIXTURES / "report.json").read_bytes())["uncommitted"] == []
