"""A frozen BTC study and a forecast midpoint use only readings taken while the market was open, in its own unit."""

from copy import deepcopy

import pytest

from krellbot.application import btc_events, cross_market_study, forecast_scores, joint_paper, study_transfer
from krellbot.application.btc_events import Skip, bind
from krellbot.application.cross_market_study import study
from krellbot.application.forecast_assessment import missed
from krellbot.application.forecast_scores import baseline, sample_baseline, score
from krellbot.application.historical_forecasts import historical_scores
from krellbot.application.observation_store import ObservationStore
from krellbot.predictions.edge import MAX_AGE_MS
from krellbot.predictions.replay import UNIT_MISMATCH, capture
from krellbot.research.holdout_locks import HoldoutLockKey, record_holdout_lock
from tests.test_btc_events import AS_OF, DECISION, NOW, candle, frame, source, stream
from tests.test_cross_market_study import case, fills, shown_result, statuses
from tests.test_cross_market_study import tape as recorded
from tests.test_forecast_split import event, locked_registry
from tests.test_historical_forecasts import DAY, history
from tests.test_historical_forecasts import forecast as settled
from tests.test_joint_paper_replay import example
from tests.test_joint_workstation import INVALID_INPUTS, post, refused, saved
from tests.test_joint_workstation import workstation as joint_workstation
from tests.test_polymarket_public_binary_markets import Transport
from tests.test_prediction_run_recovery import fixture as recovery_fixture

fixture = recovery_fixture
workstation = joint_workstation

SKIPPED = {
    "status": "skipped",
    "reason": "before_open_time",
    "probability_yes": None,
    "pack_sha256": None,
    "input_sha256": None,
    "costs": None,
    "sequence": [],
    "sequence_sha256": None,
    "ledger_sha256": None,
}


def opened(item, at=NOW):
    """Every reading of the case says the market opened at ``at``. The first reading is read exactly then."""
    for row in item["recording"]["observations"]:
        row["market"]["open_ts_ms"] = at
    return item


def early_market(rows):
    rows[0]["market"]["observed_at_ms"] = NOW - 1


def early_book(rows):
    rows[0]["book"]["observed_at_ms"] = NOW - 1


def early_capture(rows):
    # The decision is after this opening. The reading, and so each read in it, is a millisecond before it.
    for row in rows:
        row["market"]["open_ts_ms"] = NOW + 1


@pytest.mark.parametrize("change", [early_market, early_book, early_capture])
def test_a_reading_taken_before_the_opening_is_never_bound_and_skips_the_decision(tmp_path, change):
    item = opened(case())
    change(item["recording"]["observations"])
    with pytest.raises(Skip) as skip:
        bind(item["recording"], item["mapping"], decision_ms=DECISION, as_of_ms=AS_OF)
    assert skip.value.reason == "before_open_time"
    report = study(tmp_path, [item])
    row = report["decisions"][0]
    assert (row["effect"], row["reason"], row["contract"], row["baseline"]) == (
        "skipped",
        "before_open_time",
        None,
        None,
    )
    assert row["probabilities"] == {"market": None, "spot": None, "removed": None}
    assert row["executions"] == dict.fromkeys(("market", "spot", "removed"), SKIPPED)
    # The decision stays in the study's counts, as every other skip does.
    assert report["effects"] == {"skipped": 1} and report["common"]["n"] == 0
    for coverage in report["coverage"].values():
        assert coverage == {
            "decisions": 1,
            "forecasts": 0,
            "resolved": 0,
            "no_forecast": {"before_open_time": 1},
            "ran": 0,
            "not_run": {"before_open_time": 1},
        }
    assert not (tmp_path / "ops.sqlite").exists()


def stale_and_early(raw):
    raw["market"]["observed_at_ms"] = DECISION - MAX_AGE_MS - 1


def early_and_without_rules(raw):
    raw["book"]["observed_at_ms"] = NOW - 1
    raw["market"]["rules_primary"] = " "


@pytest.mark.parametrize(
    ("change", "reason"),
    [(stale_and_early, "stale_contract_observation"), (early_and_without_rules, "missing_rules")],
)
def test_an_earlier_skip_of_a_reading_taken_before_the_opening_keeps_its_reason(change, reason):
    item = opened(case())
    change(item["recording"]["observations"][0])
    with pytest.raises(Skip) as skip:
        bind(item["recording"], item["mapping"], decision_ms=DECISION, as_of_ms=AS_OF)
    assert skip.value.reason == reason


def test_a_reading_taken_exactly_at_the_opening_is_bound_priced_and_filled(tmp_path):
    item = opened(case())
    assert bind(item["recording"], item["mapping"], decision_ms=DECISION, as_of_ms=AS_OF)["captured_at_ms"] == NOW
    row = study(tmp_path, [item])["decisions"][0]
    assert (row["effect"], row["baseline"]["midpoint"]) == ("helped", "0.45")
    assert statuses(row, "spot") == ["waiting", "filled", "settled"] and len(fills(row)) == 1


def test_a_later_reading_taken_before_the_opening_blocks_every_fill_with_its_reason(tmp_path):
    item = opened(case())
    item["recording"]["observations"][1]["market"]["observed_at_ms"] = NOW - 1
    row = study(tmp_path, [item])["decisions"][0]
    # The decision is still judged on its outcome and priced from its own reading. Only execution is blocked.
    assert (row["effect"], row["baseline"]["midpoint"]) == ("helped", "0.45")
    assert {(run["status"], run["reason"], len(run["sequence"])) for run in row["executions"].values()} == {
        ("blocked", "before_open_time", 0)
    }
    pack, inputs = example()
    pack["rules_digest"] = row["contract"]["rules_digest"]
    inputs["recording"] = item["recording"]
    paper = joint_paper.replay(tmp_path, pack, inputs)["paper"]
    assert (paper["status"], paper["reason"], paper["sequence"]) == ("blocked", "before_open_time", [])
    assert not (tmp_path / "ops.sqlite").exists()


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (lambda row: row.update(book=None), "missing_later_depth"),
        (lambda row: row["market"].update(lifecycle="paused", provider_status="inactive"), "missing_later_depth"),
        (lambda row: row["book"].update(observed_at_ms=DECISION), "repeated_depth"),
    ],
)
def test_an_earlier_check_of_the_later_reading_keeps_its_reason(tmp_path, change, reason):
    item = opened(case())
    later = item["recording"]["observations"][1]
    later["market"]["observed_at_ms"] = NOW - 1
    change(later)
    row = study(tmp_path, [item])["decisions"][0]
    assert {(run["status"], run["reason"]) for run in row["executions"].values()} == {("blocked", reason)}


def foreign(item):
    """The case with every reading settling in Polymarket's unit, although the contract is Kalshi's."""
    for row in item["recording"]["observations"]:
        row["market"]["payoff"]["currency"] = "pUSD"
    return item


@pytest.mark.parametrize("later_book", [True, False])
def test_a_decision_on_a_recording_in_another_unit_is_refused_in_the_replays_words_even_when_nothing_replays(
    tmp_path, later_book
):
    item = case()
    if not later_book:
        item["recording"]["observations"][1]["book"] = None
    foreign(item)
    with pytest.raises(ValueError, match=f"^{UNIT_MISMATCH}$"):
        study(tmp_path, [item])
    pack, inputs = example()
    inputs["recording"] = item["recording"]
    with pytest.raises(ValueError, match=f"^{UNIT_MISMATCH}$"):
        joint_paper.replay(tmp_path, pack, inputs)
    assert not (tmp_path / "ops.sqlite").exists()


def test_a_decision_in_another_unit_keeps_its_label_only_if_withheld_held_out_late_by_its_clock_or_unbound(
    tmp_path, fixture
):
    _, clock, client, _ = fixture
    locked_registry(tmp_path, client, clock)
    held_out = case()
    record_holdout_lock(
        tmp_path,
        HoldoutLockKey(held_out["pack"]["id"], "kraken", "BTCUSD", "1h"),
        holdout_from_ms=NOW - 10,
        holdout_to_ms=NOW + 1000,
        locked_at="2026-12-13T00:00:00Z",
        job_id="x",
        run_id=None,
    )
    # Too late by its own clock: past the cutoff, or an outcome shown by a reading captured by the source time.
    shown = case(market="KXBTC-SHOWN")
    shown["recording"]["observations"][0]["market"]["result"] = "yes"
    unbound, late = case(reference="unknown", market="KXBTC-UNBOUND"), case(cutoff_ms=DECISION, market="KXBTC-LATE")
    for item in (unbound, late, shown):
        item["pack"]["id"] = "another-pack"
    items = [case(market="TEST"), held_out, unbound, late, shown]
    expected = study(tmp_path, items)
    rows = study(tmp_path, [foreign(deepcopy(item)) for item in items])["decisions"]
    assert [(row["effect"], row["reason"]) for row in rows] == [
        ("blocked", "forecast_withheld"),
        ("blocked", "holdout_overlap"),
        ("skipped", "unknown_reference"),
        ("too_late", "past_cutoff"),
        ("too_late", "outcome_known"),
    ]
    assert [(row["effect"], row["reason"]) for row in expected["decisions"]] == [
        (row["effect"], row["reason"]) for row in rows
    ]


def outcome_shown_at_the_decision():
    item = case()
    # A reading after the source time and at the decision shows the outcome.
    item["recording"]["observations"].insert(1, shown_result(frame(DECISION)))
    return item


# Each decision's label in the venue's own unit. Main gave the same label in another unit when nothing replayed.
LABELS_NOW_REFUSED = {
    "too late only by a reading after the source time": (outcome_shown_at_the_decision, ("too_late", "outcome_known")),
    "skipped for an unfinished spot bar": (
        lambda: case(spot=stream(candle(start=NOW))),
        ("skipped", "no_available_close"),
    ),
    "too late only by a late bar": (
        lambda: case(spot=stream(candle(at=DECISION + 1))),
        ("too_late", "late_publication"),
    ),
    "no final": (lambda: case(recording=recorded(frame(NOW), frame(NOW + 1000))), ("unknown", "no_final")),
}


@pytest.mark.parametrize("name", LABELS_NOW_REFUSED)
def test_a_decision_in_another_unit_skipped_by_forecast_late_only_by_its_label_or_unknown_is_refused(tmp_path, name):
    build, label = LABELS_NOW_REFUSED[name]
    item = build()
    # The first reading after the decision has no book, so no alternative replays.
    after = next(row for row in item["recording"]["observations"] if row["captured_at_ms"] > DECISION)
    after["book"] = None
    row = study(tmp_path, [deepcopy(item)])["decisions"][0]
    assert (row["effect"], row["reason"]) == label
    assert "ran" not in {run["status"] for run in row["executions"].values()}
    with pytest.raises(ValueError, match=f"^{UNIT_MISMATCH}$"):
        study(tmp_path, [foreign(item)])
    assert not (tmp_path / "ops.sqlite").exists()


def test_the_joint_route_refuses_a_recording_in_another_unit_in_the_replays_words(workstation):
    app, headers = workstation
    pack, inputs = example()
    revision = saved(app, headers, pack)
    rows = inputs["recording"]["observations"]
    rows[1]["book"] = None
    status, _, receipt = post(app, headers, "replay", {"revision_id": revision, "inputs": inputs})
    assert (status, receipt["paper"]["status"], receipt["paper"]["reason"]) == (200, "blocked", "missing_later_depth")
    for row in rows:
        row["market"]["payoff"]["currency"] = "pUSD"
    answer = post(app, headers, "replay", {"revision_id": revision, "inputs": inputs})
    assert refused(answer, 400, INVALID_INPUTS) == UNIT_MISMATCH


def declaration(tape):
    raw = tape["observations"][0]["market"]
    return event(tape["market_id"], DECISION, NOW + 1801, raw["event_ticker"], provider=tape["provider"])


def test_a_polymarket_midpoint_comes_only_from_its_own_unit(tmp_path, monkeypatch):
    monkeypatch.setattr("time.time_ns", lambda: NOW * 1_000_000)
    tape = capture(tmp_path, "polymarket", "123", Transport())
    raw = tape["observations"][0]
    tape = {**tape, "source": "Polymarket public data"}
    row = declaration(tape)
    assert sample_baseline(row, tape) is not None
    raw["market"]["payoff"]["currency"] = "USD"
    assert sample_baseline(row, tape) is None


def public(market_id="KXBTC-TEST", at=NOW):
    """One public Kalshi reading of ``market_id`` that opened at ``at`` and was read and captured then."""
    reading = frame(at, open_ts_ms=at)
    reading["market"]["id"]["market_ticker"] = market_id
    tape = source(reading)
    return {**tape, "market_id": market_id, "source": "Kalshi public data"}


MIDPOINT_CHANGES = {
    "market record a millisecond before the opening": lambda raw: raw["market"].update(observed_at_ms=NOW - 1),
    "book a millisecond before the opening": lambda raw: raw["book"].update(observed_at_ms=NOW - 1),
    "another unit": lambda raw: raw["market"]["payoff"].update(currency="pUSD"),
}


@pytest.mark.parametrize("name", MIDPOINT_CHANGES)
def test_a_midpoint_comes_only_from_a_reading_taken_after_the_opening_in_the_venues_own_unit(name):
    tape = public()
    row = declaration(tape)
    assert sample_baseline(row, tape)["midpoint"] == "0.45"
    MIDPOINT_CHANGES[name](tape["observations"][0])
    assert sample_baseline(row, tape) is None


def test_the_archive_never_falls_back_past_a_latest_reading_with_a_book_read_before_the_opening(tmp_path):
    tape = public(at=NOW + 50)
    row = declaration(tape)
    store = ObservationStore(tmp_path)
    for stamp in (NOW + 60, AS_OF):
        sample = deepcopy(tape)
        raw = sample["observations"][0]
        raw["captured_at_ms"] = raw["market"]["observed_at_ms"] = raw["book"]["observed_at_ms"] = stamp
        if stamp == AS_OF:
            # Captured after the opening, but its book is from before it.
            raw["book"]["observed_at_ms"] = NOW + 49
        store.append(
            "kalshi",
            tape["market_id"],
            sample=sample,
            observed_ms=stamp,
            next_due_ms=stamp + 1,
            expires_ms=None,
            rules_digest=None,
        )
        if stamp == NOW + 60:
            assert baseline(store, row)["midpoint"] == "0.45"
    assert baseline(store, row) is None


def test_a_withheld_midpoint_counts_as_unmatched_and_never_leaves_the_denominators():
    readings = {market: public(market) for market in ("KXBTC-A", "KXBTC-B", "KXBTC-C")}
    forecasts = []
    for (market, tape), probability, target in zip(readings.items(), ("0.8", "0.7", "0.6"), "110", strict=True):
        forecasts.append({**declaration(tape), "probability_yes": probability, "target_yes": target, "group": market})

    def scores():
        return score([{**row, "baseline": sample_baseline(row, readings[row["market_id"]])} for row in forecasts])

    control = scores()
    readings["KXBTC-C"]["observations"][0]["market"]["observed_at_ms"] = NOW - 1
    withheld = scores()
    # The forecast keeps its own score: it is unmatched, as a forecast with no saved midpoint is.
    assert (control["n"], control["paired"], control["unmatched"], control["clusters"]) == (3, 3, 0, 3)
    assert (withheld["n"], withheld["paired"], withheld["unmatched"], withheld["clusters"]) == (3, 2, 1, 2)
    assert withheld["brier"] == control["brier"]
    assert withheld["deciles"] == control["deciles"]
    # The paired difference is recomputed over the remaining pairs, as for any missing midpoint. Here it rises.
    assert control["difference"] == "0.105833333333333333333333333333333333333333333333"
    assert withheld["difference"] == "0.2375"
    # Each coverage floor is as hard or harder to meet.
    assert missed(control["n"], control["paired"], control["clusters"]) == [
        {"floor": "scored_forecasts", "required": 100, "short": 97},
        {"floor": "event_groups", "required": 30, "short": 27},
    ]
    assert missed(withheld["n"], withheld["paired"], withheld["clusters"]) == [
        {"floor": "scored_forecasts", "required": 100, "short": 97},
        {"floor": "paired_midpoints", "required": 3, "short": 1},
        {"floor": "event_groups", "required": 30, "short": 28},
    ]


@pytest.mark.parametrize("name", MIDPOINT_CHANGES)
def test_a_historical_import_scores_a_reading_taken_before_the_opening_or_in_another_unit_as_unmatched(name):
    tape = public()
    paired = historical_scores(history(settled(tape)), clock_ms=lambda: NOW + DAY)
    MIDPOINT_CHANGES[name](tape["observations"][0])
    output = historical_scores(history(settled(tape)), clock_ms=lambda: NOW + DAY)
    assert (paired["scores"]["paired"], len(paired["readings"])) == (1, 1)
    assert (output["scores"]["n"], output["scores"]["paired"], output["scores"]["unmatched"]) == (1, 0, 1)
    assert output["readings"] == [] and output["scores"]["brier"] == paired["scores"]["brier"]


def test_an_opening_moved_by_a_reading_after_the_decision_refuses_the_study(tmp_path):
    item = opened(case())
    item["recording"]["observations"][1]["market"]["open_ts_ms"] = NOW + 1
    with pytest.raises(ValueError, match="^The recorded contract changed after the decision.$"):
        study(tmp_path, [item])


def without_the_opening_rule(monkeypatch):
    """This change's checks of when a reading was read, switched off. The replay still refuses, as on main."""
    for module in (btc_events, forecast_scores, cross_market_study):
        monkeypatch.setattr(module, "read_before_open", lambda market, book: False)


def later_market_early(item):
    item["recording"]["observations"][1]["market"]["observed_at_ms"] = NOW - 1


@pytest.mark.parametrize(
    ("change", "group", "alternative"),
    [(early_market, "forecast", "market"), (early_book, "forecast", "market"), (later_market_early, "run", "market")],
)
def test_a_study_file_made_without_the_rule_reports_a_mismatch_where_it_used_an_early_read(
    tmp_path, monkeypatch, change, group, alternative
):
    item = opened(case())
    change(item if change is later_market_early else item["recording"]["observations"])
    with monkeypatch.context() as patched:
        without_the_opening_rule(patched)
        draft = study_transfer.export(tmp_path, [item])
    result = study_transfer.verify(tmp_path, draft, [item])
    assert (result["status"], result["group"], result["index"], result["alternative"]) == (
        "mismatch",
        group,
        0,
        alternative,
    )
    replayed = study_transfer.rerun(tmp_path, draft, [item], 0)
    assert replayed["status"] == "mismatch" and replayed["local"]["executions"]["spot"]["reason"] == "before_open_time"


def test_a_study_file_of_reads_taken_after_the_opening_verifies_byte_for_byte(tmp_path, monkeypatch):
    items = [opened(case()), case(market="KXBTC-OTHER")]
    with monkeypatch.context() as patched:
        without_the_opening_rule(patched)
        draft = study_transfer.export(tmp_path, items)
    assert study_transfer.export(tmp_path, items) == draft
    assert study_transfer.verify(tmp_path, draft, items)["status"] == "verified"


def test_a_study_file_with_a_decision_in_another_unit_is_refused_when_verified_or_rerun(tmp_path, monkeypatch):
    item = case()
    item["recording"]["observations"][1]["book"] = None
    foreign(item)
    with monkeypatch.context() as patched:
        # Main saved this decision with its label, as nothing replayed it.
        patched.setattr(cross_market_study, "own_unit", lambda market: True)
        draft = study_transfer.export(tmp_path, [item])
    with pytest.raises(ValueError, match=f"^{UNIT_MISMATCH}$"):
        study_transfer.verify(tmp_path, draft, [item])
    with pytest.raises(ValueError, match=f"^{UNIT_MISMATCH}$"):
        study_transfer.rerun(tmp_path, draft, [item], 0)


def test_a_reading_in_another_unit_taken_before_the_opening_is_skipped_so_the_study_is_accepted(tmp_path, monkeypatch):
    item = foreign(opened(case()))
    early_market(item["recording"]["observations"])
    report = study(tmp_path, [deepcopy(item)])
    row = report["decisions"][0]
    assert (row["effect"], row["reason"], row["contract"], row["baseline"]) == (
        "skipped",
        "before_open_time",
        None,
        None,
    )
    assert row["executions"] == dict.fromkeys(("market", "spot", "removed"), SKIPPED)
    # Nothing is scored.
    assert report["effects"] == {"skipped": 1} and report["common"]["n"] == 0
    assert all(coverage["forecasts"] == coverage["ran"] == 0 for coverage in report["coverage"].values())
    with monkeypatch.context() as patched:
        # Without the skip, the unit refuses the study, as the replay did on main.
        without_the_opening_rule(patched)
        with pytest.raises(ValueError, match=f"^{UNIT_MISMATCH}$"):
            study(tmp_path, [item])
