"""A paper run decides and fills a new buy only from reads taken once the market opened, in its venue's unit.

Kalshi settles in USD and Polymarket in pUSD. A read taken exactly at the opening counts (ADR 1168). The rule
never blocks, drops or changes a position the run already holds: the run keeps observing it.
"""

from dataclasses import replace
from decimal import Decimal

import pytest

from krellbot.application.prediction_runs import PredictionRuns
from krellbot.domain.event_contract import LOCAL_PAPER, AccountRef, EventContractId, OrderProvenance
from krellbot.domain.event_prices import BUY_YES, EventContractBook
from krellbot.execution.event_contracts import OutcomeBooks, PredictionPaperLedger
from krellbot.predictions.fees import FeeUnavailable
from krellbot.predictions.polymarket_fees import PaperFeeRate
from krellbot.predictions.replay import replay
from krellbot.storage.database import OperationalStore
from krellbot.storage.outbox import Outbox
from tests.test_event_paper_ledger import FEES, NOW, market
from tests.test_prediction_exact_replay import exact
from tests.test_prediction_record_replay import NOW as RECORDED
from tests.test_prediction_record_replay import observation, recording

OPEN = NOW + 10_017
UNIT = {"kalshi": "USD", "polymarket": "pUSD"}
OTHER_UNIT = {"kalshi": "pUSD", "polymarket": "USD"}
MARKET_ID = {"kalshi": "BINARY", "polymarket": "101"}


class Clock:
    def __init__(self):
        self.ms = OPEN

    def __call__(self):
        return self.ms


class Venue:
    """Public reads of one market. Each read is stamped by the clock unless a test fixes its time."""

    def __init__(self, provider, clock):
        self.provider, self.clock = provider, clock
        self.unit = UNIT[provider]
        self.open_ms = OPEN
        self.market_ms = None
        self.book_ms = None
        self.changes = {}
        self.fees = FEES if provider == "kalshi" else PaperFeeRate(Decimal(0))
        self.final = False

    def get_paper_market(self, market_id):
        stamp = self.clock() if self.market_ms is None else self.market_ms
        row = market(ticker=market_id, observed_at_ms=stamp, open_ts_ms=self.open_ms)
        if self.provider == "polymarket":
            row = replace(
                row, id=EventContractId("polymarket", "production", market_id), provider_status="accepting_orders"
            )
        if self.final:
            status = "finalized" if self.provider == "kalshi" else "resolved_winner"
            row = replace(row, lifecycle="finalized", provider_status=status, result="yes", settlement_value=Decimal(1))
        return replace(row, payoff=replace(row.payoff, currency=self.unit), **self.changes)

    def get_paper_fees(self, market_id):
        return self.fees

    def get_book(self, market_id):
        if self.book_ms is None:
            # Each new read comes a little later, so a decision's next book can fill it.
            self.clock.ms += 2
        return {
            "provider": self.provider,
            "market_id": market_id,
            "observed_at_ms": self.clock() if self.book_ms is None else self.book_ms,
            "yes_bids": [{"price": "0.30", "quantity": "9"}],
            "yes_asks": [{"price": "0.41", "quantity": "3"}],
            "no_bids": [],
            "no_asks": [],
        }


def service(home, venue):
    return PredictionRuns(home, {venue.provider: venue}, clock_ms=venue.clock, wait=lambda _: None)


@pytest.fixture(params=["kalshi", "polymarket"])
def paper(request, tmp_path):
    venue = Venue(request.param, Clock())
    svc = service(tmp_path, venue)
    svc.command(
        "arm",
        {
            "run_id": "window",
            "provider": request.param,
            "market_id": MARKET_ID[request.param],
            "capital": "10.00",
            "quantity": "2.31",
            "minimum_edge": "0.02",
            "probability_yes": "0.77",
            "source": "Synthetic forecast",
            "as_of_ms": NOW,
            "expires_at_ms": NOW + 1_000_000,
        },
    )
    return svc, venue


def tick(svc, request_id):
    return svc.command("tick", {"run_id": "window", "request_id": request_id})


def outcome(view):
    return view["last_decision"]["status"], view["last_decision"]["reason"]


def untouched(view):
    """No decision kept, no order and no cash set aside."""
    account = view["account"]
    return "signal" not in view and account["orders"] == [] and account["reserved"] == "0"


@pytest.mark.parametrize("read", ["market", "book"])
def test_a_read_taken_before_opening_never_becomes_a_decision(paper, read):
    svc, venue = paper
    # One millisecond before opening is still fresh once the clock has reached it.
    setattr(venue, read + "_ms", OPEN - 1)
    refused = tick(svc, "early")
    assert outcome(refused) == ("refused", "before_open_time") and untouched(refused)
    setattr(venue, read + "_ms", None)
    venue.clock.ms += 100
    filled = tick(svc, "opened")
    assert filled["last_decision"]["status"] == "filled"
    (order,) = filled["account"]["orders"]
    assert order["provenance"]["decision_id"] == "opened"


def test_reads_taken_exactly_at_opening_decide_and_fill(paper):
    svc, venue = paper
    venue.market_ms = venue.book_ms = OPEN
    waiting = tick(svc, "at-opening")
    assert outcome(waiting) == ("waiting", "awaiting_post_intent_book")
    choice = waiting["signal"]["choice"]
    assert choice["market_observed_ms"] == choice["decision_book_ms"] == OPEN
    venue.market_ms = venue.book_ms = None
    venue.clock.ms += 100
    filled = tick(svc, "later-book")
    assert filled["last_decision"]["status"] == "filled"
    assert filled["account"]["orders"][0]["provenance"]["decision_id"] == "at-opening"


@pytest.mark.parametrize("unit", ["other venue", "usd", "pusd", "EUR"])
def test_a_market_in_another_unit_never_becomes_a_decision(paper, unit):
    svc, venue = paper
    venue.unit = OTHER_UNIT[venue.provider] if unit == "other venue" else unit
    refused = tick(svc, "unit")
    assert outcome(refused) == ("refused", "settlement_unit_mismatch") and untouched(refused)
    assert refused["account"]["available"] == "10"


def buy_on_the_ledger(svc, venue, decision_id):
    """Buy 2 YES on the run's own ledger directly, past the run engine's checks."""
    ledger = PredictionPaperLedger(OperationalStore(svc.path), AccountRef(LOCAL_PAPER, venue.provider, "workstation"))
    native = EventContractBook.from_yes_coordinate(bids=[], asks=[(Decimal("0.41"), Decimal(3))])
    now = venue.clock()
    order = ledger.execute(
        market=venue.get_paper_market(MARKET_ID[venue.provider]),
        book=native if venue.provider == "kalshi" else OutcomeBooks(native, native),
        book_observed_ms=now + 1,
        created_ms=now,
        now_ms=now + 1,
        max_age_ms=60_000,
        provenance=OrderProvenance("strategy:window", "window", "a" * 64, decision_id, decision_id),
        intent=BUY_YES,
        quantity=Decimal(2),
        limit_price=Decimal("0.41"),
        fees=venue.fees,
    )
    return order, ledger.snapshot("strategy:window")


def reserve_without_sending(svc, venue, monkeypatch):
    """Leave a reserved order behind, as a process that stopped before sending it would."""
    monkeypatch.setattr(Outbox, "dispatch", lambda *args, **kwargs: None)
    order, account = buy_on_the_ledger(svc, venue, "stopped")
    assert order["status"] == "needs_reconcile" and account["reserved"] != "0"
    monkeypatch.undo()


# Each case keeps a refusal from before this rule, its reason, and how the market is set up for it.
EARLIER = {
    "stale market record": ("stale_market", {"market_ms": OPEN - 60_001}),
    "market record dated after this clock": ("stale_market", {"market_ms": OPEN + 5}),
    "paused market": ("not_open", {"changes": "paused"}),
    "closed market": ("past_close_time", {"changes": {"close_ts_ms": OPEN}}),
    "open market with a result": ("open_with_outcome", {"changes": {"result": "yes"}}),
    "expired forecast": ("forecast_expired", {"clock": NOW + 1_000_000}),
    "no fee schedule": ("fee_schedule_unavailable", {"fees": FeeUnavailable("fixture")}),
    "stale book": ("stale_book", {"book_ms": OPEN - 60_001}),
    "book dated after this clock": ("stale_book", {"book_ms": OPEN + 5}),
    "unsent order": ("previous_order_needs_reconciliation", {}),
}


def arrange(svc, venue, case, monkeypatch):
    """Set up the market so that a refusal from before this rule applies, with both new faults present."""
    reason, setup = EARLIER[case]
    if reason == "previous_order_needs_reconciliation":
        reserve_without_sending(svc, venue, monkeypatch)
    if "clock" in setup:
        venue.clock.ms = venue.open_ms = setup["clock"]
        venue.changes = {"close_ts_ms": setup["clock"] + 1_000_000}
    # Another unit, and a market record read a millisecond before opening.
    venue.unit, venue.market_ms = OTHER_UNIT[venue.provider], venue.open_ms - 1
    venue.market_ms = setup.get("market_ms", venue.market_ms)
    venue.book_ms = setup.get("book_ms")
    venue.fees = setup.get("fees", venue.fees)
    if setup.get("changes") == "paused":
        status = "inactive" if venue.provider == "kalshi" else "not_accepting_orders"
        venue.changes = {"lifecycle": "paused", "provider_status": status}
    elif "changes" in setup:
        venue.changes = setup["changes"]
    return reason


@pytest.mark.parametrize("case", list(EARLIER))
def test_an_earlier_refusal_keeps_its_own_reason(paper, monkeypatch, case):
    svc, venue = paper
    reason = arrange(svc, venue, case, monkeypatch)
    refused = tick(svc, "earlier")
    assert outcome(refused) == ("refused", reason) and "signal" not in refused
    assert all(order["provenance"]["decision_id"] == "stopped" for order in refused["account"]["orders"])


HOLDING = ("market", "leg", "lifecycle", "status", "quantity", "cost_basis", "fees", "payout", "realized_pnl")


def still_observed(svc, venue, bought):
    """Each check observes the position again and leaves the holding, its orders and the cash as they were."""
    (before,) = bought["account"]["positions"]
    for check in ("hold", "hold-again"):
        venue.clock.ms += 100
        read = venue.clock()
        held = tick(svc, check)
        assert outcome(held) == ("holding", "observe_position")
        (position,) = held["account"]["positions"]
        assert position["observed_ms"] == read
        assert {key: position[key] for key in HOLDING} == {key: before[key] for key in HOLDING}
        assert held["account"]["orders"] == bought["account"]["orders"]
        assert held["account"]["cash"] == bought["account"]["cash"] and held["account"]["reserved"] == "0"


def settled_by_a_final_in_its_venues_unit(svc, venue, bought):
    venue.unit, venue.final = UNIT[venue.provider], True
    venue.clock.ms += 100
    settled = tick(svc, "final")
    assert settled["last_decision"]["status"] == "settled"
    (position,) = settled["account"]["positions"]
    quantity = Decimal(bought["account"]["positions"][0]["quantity"])
    assert Decimal(position["payout"]) == quantity
    assert Decimal(settled["account"]["cash"]) == Decimal(bought["account"]["cash"]) + quantity


@pytest.mark.parametrize("change", ["unit", "opening"])
def test_a_held_position_is_still_observed_when_a_later_record_changes_its_unit_or_opening(paper, change):
    svc, venue = paper
    bought = tick(svc, "buy")
    assert bought["last_decision"]["status"] == "filled"
    if change == "unit":
        venue.unit = OTHER_UNIT[venue.provider]
    else:
        # Later records open after every read so far, the purchase's and their own.
        venue.open_ms = venue.clock() + 10_000
    still_observed(svc, venue, bought)
    settled_by_a_final_in_its_venues_unit(svc, venue, bought)


def test_a_position_bought_in_another_unit_before_this_rule_is_still_observed(paper):
    svc, venue = paper
    venue.unit = OTHER_UNIT[venue.provider]
    # The run engine used to buy in any unit. Record such a purchase on the run's own ledger, as it did.
    order, account = buy_on_the_ledger(svc, venue, "earlier")
    assert order["status"] == "filled"
    still_observed(svc, venue, {"account": account})
    settled_by_a_final_in_its_venues_unit(svc, venue, {"account": account})


def test_a_replay_refuses_a_decision_from_a_record_read_before_opening_as_a_paper_run_does():
    data = recording(*(observation(RECORDED + 1000 * i, finalized=i == 3) for i in range(4)))
    for row in data["observations"]:
        row["market"]["open_ts_ms"] = RECORDED + 1
    # Captured once the market opened, from a market record and a book read just before it did.
    data["observations"][0]["captured_at_ms"] = RECORDED + 1
    result = replay(data, exact())
    assert [(event["status"], event["reason"]) for event in result["events"]] == [
        ("refused", "before_open_time"),
        ("waiting", "awaiting_post_intent_book"),
        ("filled", "forecast_exceeds_estimated_cost"),
        ("settled", "observe_position"),
    ]
    assert result["account"]["orders"][0]["created_ms"] == RECORDED + 1000
