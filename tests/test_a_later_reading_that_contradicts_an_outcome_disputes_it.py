"""A later reading that contradicts a settled outcome marks the forecast disputed (ADR 1204).

A reading stamped after the outcome's reading, of the forecast's own listing, contradicts a settled result when it
shows the market trading again or names another event. A moved close alone does not: Kalshi markets can close early
and Polymarket's end date is nominal. Nor does a settlement dated after the reading, which ADR 0914 reads as the
clocks disagreeing. Late, void and unresolved outcomes have no target, so these readings leave them as they are. Each
case runs through the outcome-check route with the provider's own adapter.
"""

import json
from datetime import datetime, timedelta, timezone

import pytest

from krellbot.application.forecast_scores import frozen_scores
from krellbot.application.forecast_split import FrozenSplit, _scorable
from krellbot.application.forecasts import ForecastRegistry, _pairs
from krellbot.application.markets import prediction_providers
from krellbot.domain.event_contract import SETTLEMENT_CLOCK_TOLERANCE_MS
from krellbot.storage.read_only import read_sqlite_snapshot
from tests import test_prediction_market_workflow as events
from tests.test_forecast_keeps_its_polymarket_pair import OTHER, relist, settled_kalshi
from tests.test_forecast_keeps_its_polymarket_pair import settle as resolve_polymarket
from tests.test_forecast_registry import declared
from tests.test_kalshi_public_markets import MARKET as KALSHI_ID
from tests.test_markets_read_api import call

workstation = events.workstation
LIST = "/api/v1/prediction-forecasts"
CONTRACT = {"kalshi": KALSHI_ID, "polymarket": "123"}
# The Kalshi fixture settles YES. The Polymarket fixture's result is NO.
SETTLED = {"kalshi": ("settled", "1"), "polymarket": ("settled", "0")}
# What a reading adds to a record when it records the outcome.
FIRST = ("outcome_ms", "close_ms", "event_ticker", "undecided_ms", "not_open_ms", "decided_ms")
DECLARATION = ("provider", "market_id", "horizon", "probability_yes", "source", "input_version", "as_of_ms")


def post(app, headers, path, body):
    return call(app, path, headers, "POST", json.dumps(body).encode())[::2]


def iso(ms):
    return datetime.fromtimestamp(ms / 1000, timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def later(text, days):
    """A provider time moved by whole days, in the provider's own format."""
    moved = datetime.fromisoformat(text.replace("Z", "+00:00")) + timedelta(days=days)
    return moved.isoformat().replace("+00:00", "Z") if text.endswith("Z") else moved.isoformat()


def outcome(row):
    return row["outcome"], row["target_yes"]


def listed(app, headers, provider):
    (row,) = [
        row
        for row in call(app, LIST, headers)[2]["forecasts"]
        if (row["provider"], row["market_id"]) == (provider, CONTRACT[provider])
    ]
    return row


def check(workstation, provider):
    """Check the outcome as the panel does, and return the forecast as listed."""
    app, headers, _ = workstation
    body = {"provider": provider, "market_id": CONTRACT[provider]}
    assert post(app, headers, LIST + "/observe", body) == (200, {"checked": True})
    return listed(app, headers, provider)


def horizons(workstation, provider):
    """Check the outcome once, as the panel does, and return every forecast on the contract by horizon."""
    app, headers, _ = workstation
    body = {"provider": provider, "market_id": CONTRACT[provider]}
    assert post(app, headers, LIST + "/observe", body) == (200, {"checked": True})
    rows = call(app, LIST, headers)[2]["forecasts"]
    return {
        row["horizon"]: row for row in rows if (row["provider"], row["market_id"]) == (provider, CONTRACT[provider])
    }


def finish(venues, provider):
    """The provider's final read: Kalshi settles YES now, Polymarket resolves NO."""
    if provider == "kalshi":
        venues.kalshi.update(
            status="finalized", result="yes", settlement_value_dollars="1.0000", settlement_ts=iso(venues.ms)
        )
    else:
        resolve_polymarket(venues)


def declare(workstation, provider, horizon="resolution"):
    """Register a research forecast on the provider's contract now."""
    app, headers, venues = workstation
    item = declared(
        provider=provider,
        market_id=CONTRACT[provider],
        horizon=horizon,
        as_of_ms=venues.ms,
        expires_at_ms=venues.ms + 600_000,
    )
    venues.ms += 1
    assert post(app, headers, LIST, item) == (200, {"registered": True})


def settled(workstation, provider):
    """Declare a forecast now, read the market open after it, then read it settled. Returns the settled record."""
    _, _, venues = workstation
    declare(workstation, provider)
    assert check(workstation, provider)["undecided_ms"] is not None
    finish(venues, provider)
    row = check(workstation, provider)
    assert outcome(row) == SETTLED[provider] and _scorable(row)
    return row


def reopen(venues, provider):
    """The provider shows the market trading again, with no result."""
    if provider == "kalshi":
        venues.kalshi.update(status="active", result="", settlement_value_dollars=None, settlement_ts=None)
    else:
        venues.poly.row.update(closed=False, umaResolutionStatus=None, resolutionStatus=None)


def move_event(venues, provider):
    """The provider names another event for the same market and result."""
    if provider == "kalshi":
        venues.kalshi["event_ticker"] = "KXTEST-27DEC"
    else:
        venues.poly.row["events"] = [{"id": "45"}]


def stamp(venues):
    """The time the next Kalshi read is stamped: one fixture step later, by the HTTP Date header's whole second."""
    return (venues.ms + 1000) // 1000 * 1000


def settle_ahead(venues):
    """Kalshi dates the settlement after the next read that reports it, beyond the clock tolerance (ADR 0914)."""
    venues.kalshi["settlement_ts"] = iso(stamp(venues) + SETTLEMENT_CLOCK_TOLERANCE_MS + 1)


def recorded(workstation, provider, kind):
    """Declare a forecast and record an outcome without a target: late, void or unresolved."""
    _, _, venues = workstation
    declare(workstation, provider)
    if kind != "late":
        # Late means no reading after the declaration showed the market open.
        check(workstation, provider)
    finish(venues, provider)
    if kind != "late":
        venues.kalshi.update(result="void" if kind == "void" else "", settlement_value_dollars=None)
    row = check(workstation, provider)
    assert outcome(row) == (kind, None)
    return row


def move_close(venues, provider, days=10):
    if provider == "kalshi":
        venues.kalshi["close_time"] = later(venues.kalshi["close_time"], days)
    else:
        venues.poly.row["endDate"] = later(venues.poly.row["endDate"], days)


CONTRADICTIONS = [
    ("kalshi", reopen),
    ("polymarket", reopen),
    ("kalshi", move_event),
    ("polymarket", move_event),
]


@pytest.mark.parametrize(("provider", "contradict"), CONTRADICTIONS)
def test_a_later_contradicting_reading_disputes_the_outcome_and_keeps_the_rest(workstation, provider, contradict):
    _, _, venues = workstation
    first = settled(workstation, provider)
    contradict(venues, provider)
    row = check(workstation, provider)
    assert outcome(row) == ("disputed", None) and not _scorable(row)
    # Only the outcome and its target change. The declaration, the first outcome's time, close, event and evidence stay.
    assert {k: row[k] for k in (*DECLARATION, "declared_ms", *FIRST)} == {
        k: first[k] for k in (*DECLARATION, "declared_ms", *FIRST)
    }
    # The reading's event joins the record's events, as every reading's does.
    named = venues.kalshi["event_ticker"] if provider == "kalshi" else venues.poly.row["events"][0]["id"]
    assert row["events"] == sorted({*first["events"], named})


@pytest.mark.parametrize(("provider", "contradict"), CONTRADICTIONS)
def test_a_later_agreeing_reading_never_undoes_a_dispute(workstation, provider, contradict):
    _, _, venues = workstation
    settled(workstation, provider)
    kalshi, gamma = dict(venues.kalshi), dict(venues.poly.row)
    contradict(venues, provider)
    check(workstation, provider)
    venues.kalshi.clear()
    venues.kalshi.update(kalshi)
    venues.poly.row.clear()
    venues.poly.row.update(gamma)
    assert outcome(check(workstation, provider)) == ("disputed", None)


def test_the_same_final_read_again_keeps_the_outcome(workstation):
    for provider in ("kalshi", "polymarket"):
        first = settled(workstation, provider)
        assert check(workstation, provider) == first


@pytest.mark.parametrize("provider", ["kalshi", "polymarket"])
def test_one_check_of_a_contract_with_a_pending_horizon_disputes_its_contradicted_settled_one(workstation, provider):
    """The panel offers a check while any horizon is pending, and that one reading also tests the settled ones."""
    _, _, venues = workstation
    if provider == "kalshi":
        declare(workstation, provider)
        horizons(workstation, provider)
        finish(venues, provider)
        # The 1h forecast registers 400 ms into a second, and Kalshi's next reply arrives 200 ms later, dated by that
        # whole second: before the registration, so it records no outcome for it. The fixture steps 1000 ms a request.
        second = (venues.ms // 1000 + 1) * 1000
        venues.ms = second + 400
        declare(workstation, provider, "1h")
        venues.ms = second + 600 - 1000
    else:
        # The 1h forecast keeps the pair it was first read under. Polymarket then lists the market again, and the
        # resolution forecast is first read under the new pair.
        declare(workstation, provider, "1h")
        horizons(workstation, provider)
        relist(venues, OTHER)
        declare(workstation, provider)
        horizons(workstation, provider)
        finish(venues, provider)
    rows = horizons(workstation, provider)
    assert outcome(rows["resolution"]) == SETTLED[provider] and outcome(rows["1h"]) == ("pending", None)
    reopen(venues, provider)
    rows = horizons(workstation, provider)
    assert outcome(rows["resolution"]) == ("disputed", None) and outcome(rows["1h"]) == ("pending", None)


@pytest.mark.parametrize("provider", ["kalshi", "polymarket"])
def test_a_close_moved_ten_days_later_alone_keeps_the_outcome(workstation, provider):
    _, _, venues = workstation
    first = settled(workstation, provider)
    move_close(venues, provider)
    row = check(workstation, provider)
    assert outcome(row) == SETTLED[provider] and row["close_ms"] == first["close_ms"] and _scorable(row)


@pytest.mark.parametrize("provider", ["kalshi", "polymarket"])
def test_a_close_moved_earlier_but_after_the_proof_keeps_the_outcome(workstation, provider):
    _, _, venues = workstation
    first = settled(workstation, provider)
    close = first["undecided_ms"] + 1
    assert close < first["close_ms"]
    if provider == "kalshi":
        venues.kalshi["close_time"] = iso(close)
    else:
        venues.poly.row["endDate"] = iso(close)
    row = check(workstation, provider)
    assert outcome(row) == SETTLED[provider] and row["close_ms"] == first["close_ms"] and _scorable(row)


def test_a_close_moved_to_before_the_proof_disputes_by_the_lead_time_rule(workstation):
    """The registry's own rule: a close at or before the open reading leaves the forecast unproven."""
    _, _, venues = workstation
    first = settled(workstation, "kalshi")
    venues.kalshi["close_time"] = iso(first["undecided_ms"])
    assert outcome(check(workstation, "kalshi")) == ("disputed", None)


def test_a_final_dated_before_its_own_settlement_settles_and_is_never_contradicted(workstation):
    """The clocks disagree (ADR 0914): the first such final settles, as before, and a later one disputes nothing."""
    _, _, venues = workstation
    declare(workstation, "kalshi")
    check(workstation, "kalshi")
    finish(venues, "kalshi")
    settle_ahead(venues)
    row = check(workstation, "kalshi")
    assert outcome(row) == SETTLED["kalshi"] and _scorable(row)
    settle_ahead(venues)
    assert outcome(check(workstation, "kalshi")) == SETTLED["kalshi"]


def test_another_result_after_a_final_dated_before_its_settlement_disputes_it(workstation):
    _, _, venues = workstation
    declare(workstation, "kalshi")
    check(workstation, "kalshi")
    finish(venues, "kalshi")
    settle_ahead(venues)
    assert outcome(check(workstation, "kalshi")) == SETTLED["kalshi"]
    venues.kalshi.update(result="no", settlement_value_dollars="0.0000")
    assert outcome(check(workstation, "kalshi")) == ("disputed", None)


@pytest.mark.parametrize("provider", ["kalshi", "polymarket"])
def test_a_field_the_provider_leaves_out_keeps_the_outcome(workstation, provider):
    _, _, venues = workstation
    settled(workstation, provider)
    if provider == "kalshi":
        del venues.kalshi["settlement_ts"]
    else:
        # Without explicit winner flags the read shows a closed market and no result.
        for token in venues.poly.final["tokens"]:
            del token["winner"]
    assert outcome(check(workstation, provider)) == SETTLED[provider]


@pytest.mark.parametrize("provider", ["kalshi", "polymarket"])
def test_a_reading_stamped_with_the_outcome_is_not_later(workstation, provider):
    _, _, venues = workstation
    first = settled(workstation, provider)
    reopen(venues, provider)
    move_event(venues, provider)
    # Both providers stamp this read one fixture step after the clock: at the outcome's own time.
    venues.ms = first["outcome_ms"] - 1000
    assert outcome(check(workstation, provider)) == SETTLED[provider]


@pytest.mark.parametrize("provider", ["kalshi", "polymarket"])
def test_a_failed_read_changes_nothing(workstation, provider):
    app, headers, venues = workstation
    first = settled(workstation, provider)
    reopen(venues, provider)
    if provider == "kalshi":
        del venues.kalshi["status"]
    else:
        venues.poly.row["events"] = []
    status, body = post(app, headers, LIST + "/observe", {"provider": provider, "market_id": CONTRACT[provider]})
    assert (status, body["error"]["code"]) == (502, "prediction_bad_response")
    assert listed(app, headers, provider) == first


@pytest.mark.parametrize("contradict", [reopen, move_event])
def test_a_reading_of_another_polymarket_pair_disputes_nothing(workstation, contradict):
    _, _, venues = workstation
    settled(workstation, "polymarket")
    relist(venues, OTHER)
    contradict(venues, "polymarket")
    assert outcome(check(workstation, "polymarket")) == SETTLED["polymarket"]


@pytest.mark.parametrize("contradict", [reopen, move_event])
def test_a_polymarket_outcome_recorded_without_a_pair_is_never_contradicted(workstation, tmp_path, contradict):
    """Its record keeps no pair, so a reading that names one may be of another listing."""
    app, headers, venues = workstation
    polymarket = prediction_providers(transport=venues)["polymarket"]
    registry = ForecastRegistry(tmp_path)
    declare(workstation, "polymarket")
    # As an earlier build checked it: open, then settled, with no pair.
    registry.observe(polymarket.get_paper_market("123"))
    finish(venues, "polymarket")
    registry.observe(polymarket.get_paper_market("123"))
    assert outcome(listed(app, headers, "polymarket")) == SETTLED["polymarket"]
    contradict(venues, "polymarket")
    assert outcome(check(workstation, "polymarket")) == SETTLED["polymarket"]
    assert read_sqlite_snapshot(registry.path, _pairs, missing={}) == {}


@pytest.mark.parametrize("contradict", [reopen, move_event])
@pytest.mark.parametrize(
    ("provider", "kind"), [("kalshi", "late"), ("polymarket", "late"), ("kalshi", "void"), ("kalshi", "unresolved")]
)
def test_a_contradicting_reading_keeps_an_outcome_without_a_target(workstation, provider, kind, contradict):
    _, _, venues = workstation
    first = recorded(workstation, provider, kind)
    contradict(venues, provider)
    row = check(workstation, provider)
    assert outcome(row) == (kind, None)
    assert {k: row[k] for k in FIRST} == {k: first[k] for k in FIRST}


@pytest.mark.parametrize("provider", ["kalshi", "polymarket"])
def test_a_dispute_after_the_lock_shows_nothing_new_and_keeps_the_sealed_outcome(workstation, tmp_path, provider):
    app, headers, venues = workstation
    registry = ForecastRegistry(tmp_path)
    settled_kalshi(registry, venues, "TRAIN")
    cutoff = venues.ms
    settled_kalshi(registry, venues, "TEST")
    settled(workstation, provider)
    sealed = FrozenSplit(tmp_path).lock(cutoff, embargo_ms=0)
    shown, scores = call(app, LIST, headers)[2], frozen_scores(tmp_path)
    assert listed(app, headers, provider)["outcome"] == "withheld"
    reopen(venues, provider)
    assert check(workstation, provider)["outcome"] == "withheld"
    assert call(app, LIST, headers)[2] == shown and frozen_scores(tmp_path) == scores
    assert FrozenSplit(tmp_path).lock(cutoff, embargo_ms=0) == sealed
    revealed = FrozenSplit(tmp_path).reveal(sealed["sha256"])
    (test,) = [row for row in revealed["test"] if row["market_id"] == CONTRACT[provider]]
    assert outcome(test) == SETTLED[provider]
    # The registry now shows the dispute. The sealed sample and its scores keep the outcome they were locked with.
    assert outcome(listed(app, headers, provider)) == ("disputed", None)
    assert frozen_scores(tmp_path)["test"]["n"] == 2


@pytest.mark.parametrize("provider", ["kalshi", "polymarket"])
def test_a_forecast_disputed_before_the_lock_is_purged_from_the_split(workstation, tmp_path, provider):
    _, _, venues = workstation
    registry = ForecastRegistry(tmp_path)
    settled_kalshi(registry, venues, "TRAIN")
    cutoff = venues.ms
    settled_kalshi(registry, venues, "TEST")
    settled(workstation, provider)
    reopen(venues, provider)
    check(workstation, provider)
    sealed = FrozenSplit(tmp_path).lock(cutoff, embargo_ms=0)
    revealed = FrozenSplit(tmp_path).reveal(sealed["sha256"])
    assert [row["market_id"] for row in revealed["test"]] == ["TEST"]
    (purged,) = revealed["purged"]
    assert purged["market_id"] == CONTRACT[provider] and outcome(purged) == ("disputed", None)
