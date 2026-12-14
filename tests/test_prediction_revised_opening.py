"""A pending decision cannot outlive its evidence under revised trading terms."""

from dataclasses import replace

import pytest

from krellbot.predictions.replay import recording_preview, replay
from tests import test_prediction_run_recovery as recovery
from tests.test_prediction_exact_replay import exact, tape
from tests.test_prediction_record_replay import NOW, observation

fixture = recovery.fixture


@pytest.mark.parametrize("before", ["intent", "market", "book"])
def test_pending_signal_keeps_its_original_timestamps_under_a_revised_opening(before):
    data = tape()
    first, later, final = data["observations"]
    first["market"]["open_ts_ms"] = NOW - 100
    revised = NOW + 500 if before == "intent" else NOW
    if before != "intent":
        first[before]["observed_at_ms"] = NOW - 1
    for row in (later, final):
        row["market"]["open_ts_ms"] = revised
    # The two open frames are independently valid and remain inspectable.
    assert recording_preview(data)["book_count"] == 2
    result = replay(data, exact())
    assert result["events"][0]["status"] == "waiting"
    second = result["events"][1]
    assert (second["status"], second["reason"]) == ("refused", "before_open_time")
    assert not result["pending_at_end"]
    assert not result["account"]["orders"] and result["account"]["cash"] == "4.2"


def test_updated_schedule_still_allows_a_decision_at_the_revised_opening_and_later_settlement():
    data = tape()
    first, later, final = data["observations"]
    first["market"]["open_ts_ms"] = NOW - 100
    for row in (later, final):
        row["market"].update(open_ts_ms=NOW, close_ts_ms=NOW + 1500)
    result = replay(data, exact())
    assert [event["status"] for event in result["events"]] == ["waiting", "filled", "settled"]
    assert result["account"]["cash"] == "5.165"


def test_next_eligible_decision_uses_its_own_book_and_intent_after_a_refusal():
    data = tape()
    first, later, final = data["observations"]
    first["market"]["open_ts_ms"] = NOW
    data["observations"] = [first, later, observation(NOW + 1200), observation(NOW + 1500), final]
    for row in data["observations"][1:]:
        row["market"]["open_ts_ms"] = NOW + 500
    result = replay(data, exact())
    assert [event["status"] for event in result["events"]] == ["waiting", "refused", "waiting", "filled", "settled"]
    assert len(result["account"]["orders"]) == 1
    assert result["account"]["orders"][0]["created_ms"] == NOW + 1200


@pytest.mark.parametrize(
    ("fault", "reason"),
    [("market", "before_open_time"), ("book", "before_open_time"), ("unit", "settlement_unit_mismatch")],
)
def test_invalid_first_read_cannot_seed_a_signal_for_a_later_valid_tick(fixture, monkeypatch, fault, reason):
    svc, clock, client, config = fixture
    svc.command("arm", config)
    client.frozen = True
    opened = clock()
    market, book = client.get_paper_market, client.get_book

    def read_market(ticker):
        row = replace(market(ticker), open_ts_ms=opened)
        if clock() == opened:
            if fault == "unit":
                return replace(row, payoff=replace(row.payoff, currency="pUSD"))
            if fault == "market":
                return replace(row, observed_at_ms=opened - 1)
        return row

    def read_book(ticker):
        row = book(ticker)
        if fault == "book" and clock() == opened:
            row["observed_at_ms"] = opened - 1
        return row

    monkeypatch.setattr(client, "get_paper_market", read_market)
    monkeypatch.setattr(client, "get_book", read_book)

    def tick(request_id):
        return svc.command("tick", {"run_id": "forecast", "request_id": request_id})

    bad = tick("bad")
    assert bad["last_decision"]["status"] == "refused" and bad["last_decision"]["reason"] == reason
    assert bad["account"]["orders"] == []
    clock.ms += 100
    assert tick("new")["last_decision"]["status"] == "waiting"
    clock.ms += 100
    filled = tick("confirmed")
    assert filled["last_decision"]["status"] == "filled"
    assert filled["account"]["orders"][0]["provenance"]["decision_id"] == "new"
