"""A decision kept waiting never fills once a later market record moves the opening past the reads it used.

The run refuses it once, as before_open_time, and drops it (ADR 1168). A later check decides again from fresh
reads, with its own book and decision. A restart gives the same answer, and nothing is reserved meanwhile. A
decision that has lapsed anyway is dropped without a refusal, as before.
"""

import json
import sqlite3
from contextlib import closing
from dataclasses import replace
from decimal import Decimal

import pytest

from krellbot.predictions.fees import NO_WAIVER_MODEL, FeeSchedule
from krellbot.predictions.polymarket_fees import PaperFeeRate
from krellbot.predictions.replay import replay
from krellbot.storage.database import OperationalStore
from tests import test_event_paper_window as window
from tests.test_prediction_exact_replay import exact, tape
from tests.test_prediction_record_replay import NOW, observation, recording

paper = window.paper
tick, outcome, untouched = window.tick, window.outcome, window.untouched
DECIDED = window.OPEN + 1000


def wait(svc, venue, *, market_ms, book_ms):
    """Decide from these reads and keep the decision, as when the venue returns the same book again."""
    venue.clock.ms = DECIDED
    venue.market_ms, venue.book_ms = market_ms, book_ms
    waiting = tick(svc, "decided")
    assert outcome(waiting) == ("waiting", "awaiting_post_intent_book")
    choice = waiting["signal"]["choice"]
    assert (choice["market_observed_ms"], choice["decision_book_ms"]) == (market_ms, book_ms)
    venue.market_ms = venue.book_ms = None
    venue.clock.ms += 1000
    return waiting


def decides_again(svc, venue):
    """The next check makes its own decision from fresh reads, and only that one fills."""
    venue.clock.ms += 1000
    again = tick(svc, "fresh")
    assert again["last_decision"]["status"] == "filled"
    (order,) = again["account"]["orders"]
    assert order["provenance"]["decision_id"] == "fresh" and order["created_ms"] > DECIDED


@pytest.mark.parametrize("earliest", ["market", "book"])
def test_a_later_record_opening_after_a_read_refuses_the_waiting_decision_once(paper, earliest):
    svc, venue = paper
    early, late = DECIDED - 300, DECIDED - 200
    wait(svc, venue, market_ms=early if earliest == "market" else late, book_ms=early if earliest == "book" else late)
    # Only the earliest read is before the revised opening. The clock is past it.
    venue.open_ms = DECIDED - 250
    refused = tick(svc, "revised")
    assert outcome(refused) == ("refused", "before_open_time") and untouched(refused)
    decides_again(svc, venue)


@pytest.mark.parametrize("read", ["market", "book"])
def test_a_later_read_before_opening_fills_nothing_and_the_decision_waits_for_the_next(paper, read):
    svc, venue = paper
    wait(svc, venue, market_ms=DECIDED, book_ms=DECIDED)
    # The decision's reads stay valid. The next record or book is older than them and from before the opening,
    # as a quiet Polymarket book can be in the first minute after it.
    setattr(venue, read + "_ms", window.OPEN - 1)
    refused = tick(svc, "older-read")
    assert outcome(refused) == ("refused", "before_open_time")
    assert refused["signal"]["decision_id"] == "decided" and refused["account"]["orders"] == []
    assert refused["account"]["reserved"] == "0"
    setattr(venue, read + "_ms", None)
    venue.clock.ms += 1000
    filled = tick(svc, "newer-read")
    assert filled["last_decision"]["status"] == "filled"
    (order,) = filled["account"]["orders"]
    assert order["provenance"]["decision_id"] == "decided"


def test_a_waiting_decision_is_refused_once_while_the_revised_opening_is_still_ahead(paper):
    svc, venue = paper
    wait(svc, venue, market_ms=DECIDED, book_ms=DECIDED)
    venue.open_ms = venue.clock() + 500
    ahead = tick(svc, "not-yet")
    assert outcome(ahead) == ("refused", "before_open_time") and untouched(ahead)
    decides_again(svc, venue)


def test_a_restart_gives_the_same_refusal_and_reserves_nothing(paper):
    svc, venue = paper
    wait(svc, venue, market_ms=DECIDED - 300, book_ms=DECIDED - 200)
    venue.open_ms = DECIDED + 500
    store = OperationalStore(svc.path)
    rows = store.read_ledger()
    refused = tick(window.service(svc.home, venue), "revised")
    assert outcome(refused) == ("refused", "before_open_time") and untouched(refused)
    assert store.read_ledger() == rows
    repeated = tick(window.service(svc.home, venue), "revised")
    assert repeated["last_decision"] == refused["last_decision"] and repeated["account"] == refused["account"]
    assert store.read_ledger() == rows
    decides_again(svc, venue)


@pytest.mark.parametrize("opening", ["earlier", "at the earliest read"])
def test_a_waiting_decision_still_fills_when_the_opening_moves_no_later_than_its_reads(paper, opening):
    svc, venue = paper
    wait(svc, venue, market_ms=DECIDED - 300, book_ms=DECIDED - 200)
    venue.open_ms = window.OPEN - 5000 if opening == "earlier" else DECIDED - 300
    filled = tick(svc, "next")
    assert filled["last_decision"]["status"] == "filled"
    (order,) = filled["account"]["orders"]
    assert order["provenance"]["decision_id"] == "decided"


def test_a_later_record_in_another_unit_drops_the_waiting_decision(paper):
    svc, venue = paper
    wait(svc, venue, market_ms=DECIDED, book_ms=DECIDED)
    venue.unit = window.OTHER_UNIT[venue.provider]
    refused = tick(svc, "unit")
    assert outcome(refused) == ("refused", "settlement_unit_mismatch") and untouched(refused)


@pytest.mark.parametrize("lapse", ["older than a minute", "new fee schedule"])
def test_a_lapsed_decision_behind_a_later_opening_is_dropped_without_a_refusal(paper, lapse):
    svc, venue = paper
    wait(svc, venue, market_ms=DECIDED - 300, book_ms=DECIDED - 200)
    # The opening moves past the decision's reads, but not past this check's own reads.
    venue.open_ms = DECIDED - 250
    if lapse == "older than a minute":
        venue.clock.ms = DECIDED + 60_001
    elif venue.provider == "kalshi":
        venue.fees = FeeSchedule("quadratic", Decimal(1))
    else:
        venue.fees = PaperFeeRate(Decimal("0.02"))
    bought = tick(svc, "lapsed")
    assert bought["last_decision"]["status"] == "filled"
    (order,) = bought["account"]["orders"]
    assert order["provenance"]["decision_id"] == "lapsed" and order["created_ms"] > DECIDED


@pytest.mark.parametrize("paper", ["kalshi"], indirect=True)
def test_a_decision_under_an_older_kalshi_fee_model_behind_a_later_opening_is_dropped_without_a_refusal(paper):
    svc, venue = paper
    wait(svc, venue, market_ms=DECIDED - 300, book_ms=DECIDED - 200)
    venue.open_ms = DECIDED - 250
    venue.fees = replace(venue.fees, model_version=NO_WAIVER_MODEL)
    bought = tick(svc, "lapsed")
    assert bought["last_decision"]["status"] == "filled"
    (order,) = bought["account"]["orders"]
    assert order["provenance"]["decision_id"] == "lapsed"


def damage_saved_decision(svc, change):
    """Edit the waiting decision as the store holds it, as a damaged or hand-edited home would."""
    with closing(sqlite3.connect(svc.path)) as db:
        (payload,) = db.execute("SELECT payload FROM prediction_runs WHERE id = 'window'").fetchone()
        run = json.loads(payload)
        change(run["signal"])
        db.execute("UPDATE prediction_runs SET payload = ? WHERE id = 'window'", (json.dumps(run),))
        db.commit()


@pytest.mark.parametrize("damage", ["missing", None, "1000", 1.5, True, -1])
@pytest.mark.parametrize("field", ["market_observed_ms", "decision_book_ms"])
def test_a_waiting_decision_with_an_unreadable_read_time_is_refused_and_dropped(paper, field, damage):
    svc, venue = paper
    wait(svc, venue, market_ms=DECIDED, book_ms=DECIDED)
    if damage == "missing":
        damage_saved_decision(svc, lambda signal: signal["choice"].pop(field))
    else:
        damage_saved_decision(svc, lambda signal: signal["choice"].update({field: damage}))
    refused = tick(svc, "damaged")
    assert outcome(refused) == ("refused", "invalid_observation_time") and untouched(refused)
    decides_again(svc, venue)


@pytest.mark.parametrize(
    "damage", ["missing", None, [], "decided", 7], ids=["missing", "null", "list", "text", "number"]
)
def test_a_waiting_decision_saved_without_a_readable_choice_is_refused_on_both_venues(paper, damage):
    svc, venue = paper
    wait(svc, venue, market_ms=DECIDED, book_ms=DECIDED)
    if damage == "missing":
        damage_saved_decision(svc, lambda signal: signal.pop("choice"))
    else:
        damage_saved_decision(svc, lambda signal: signal.update(choice=damage))
    # A scheduled pass checks each run in turn. This one refuses, as before, rather than stopping the pass.
    refused = tick(svc, "damaged")
    assert outcome(refused) == ("refused", "invalid_market_data") and untouched(refused)
    decides_again(svc, venue)


def test_a_replay_refuses_a_later_book_read_before_opening_while_the_decision_waits_as_a_paper_run_does():
    data = recording(*(observation(NOW + 1000 * i, finalized=i == 3) for i in range(4)))
    for row in data["observations"]:
        row["market"]["open_ts_ms"] = NOW - 500
    # The second observation's book is older than the decision and from before the opening.
    data["observations"][1]["book"]["observed_at_ms"] = NOW - 501
    result = replay(data, exact())
    assert [(event["status"], event["reason"]) for event in result["events"]] == [
        ("waiting", "awaiting_post_intent_book"),
        ("refused", "before_open_time"),
        ("filled", "forecast_exceeds_estimated_cost"),
        ("settled", "observe_position"),
    ]
    assert result["account"]["orders"][0]["created_ms"] == NOW


def test_updated_schedule_still_allows_a_decision_at_the_revised_opening_and_later_settlement():
    data = tape()
    first, later, final = data["observations"]
    first["market"]["open_ts_ms"] = NOW - 100
    for row in (later, final):
        row["market"].update(open_ts_ms=NOW, close_ts_ms=NOW + 1500)
    result = replay(data, exact())
    assert [event["status"] for event in result["events"]] == ["waiting", "filled", "settled"]
    assert result["account"]["cash"] == "5.165"
