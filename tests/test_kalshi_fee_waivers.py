"""Public fee contract, waiver boundaries and resulting paper cash."""

from datetime import datetime, timezone
from decimal import Decimal

import pytest

from krellbot.predictions.fees import (
    DIRECT_MEMBER_PRECISION,
    FEE_MODEL_VERSION,
    MAKER,
    TAKER,
    FeeSchedule,
    FeeUnavailable,
    OrderFeeState,
    estimate_fill,
)
from krellbot.predictions.kalshi import KalshiPublic
from krellbot.predictions.replay import capture, replay
from tests import test_prediction_market_workflow as workflow
from tests.fakes.fake_kalshi import FakeKalshi, binary_market
from tests.test_kalshi_public_markets import EVENT, MARKET, SERIES, _change
from tests.test_prediction_market_workflow import command, config
from tests.test_prediction_record_replay import NOW, observation, recording, strategy

# Keep this fixture local. Registering its module globally changes which
# workstation fixture later prediction-pack tests receive after spot tests.
workstation = workflow.workstation

D = Decimal


def time_at(ms):
    return datetime.fromtimestamp(ms / 1000, timezone.utc).isoformat()


def schedule(waiver, *, changes=(), events=(), series=SERIES):
    transport = FakeKalshi(
        {"market": binary_market(fee_waiver_expiration_time=waiver)},
        EVENT,
        series,
        {"series_fee_change_arr": list(changes)},
        {"event_fee_changes": list(events), "cursor": ""},
    )
    return KalshiPublic(transport, clock_ms=lambda: NOW).get_paper_fees(MARKET)


@pytest.mark.parametrize(
    "kind,mult,role,price,fee",
    [
        ("quadratic", "1", TAKER, "0.5", "1.75"),
        ("quadratic", "1", TAKER, "0.10", "0.63"),
        ("quadratic", "0.5", TAKER, "0.5", "0.875"),
        ("quadratic", "1", MAKER, "0.5", "0"),
        ("quadratic_with_maker_fees", "1", MAKER, "0.5", "0.4375"),
        ("quadratic_with_combo_maker_fees", "1", MAKER, "0.5", "0.875"),
    ],
)
def test_schedule_and_sdk_coefficients_in_direct_member_dollars(kind, mult, role, price, fee):
    fill = estimate_fill(
        FeeSchedule(kind, D(mult)),
        OrderFeeState(DIRECT_MEMBER_PRECISION),
        price=D(price),
        count=D(100),
        liquidity=role,
        buy=True,
    )
    assert fill.model_version == "kalshi-fees-2026-12-13"
    assert fill.charge.net_fee == D(fee)


@pytest.mark.parametrize("waiver", [False, 1, "", "not-an-expiry", "2026-12-03T10:00:00"])
def test_unreadable_waiver_prevents_fee_estimate(waiver):
    assert isinstance(schedule(waiver), FeeUnavailable)


def test_waiver_cannot_mask_unsupported_fees_or_conflicting_changes():
    until = time_at(NOW + 5000)
    unknown = _change("flat", 1, time_at(NOW - 100))
    assert isinstance(schedule(until, events=[unknown]), FeeUnavailable)
    change = {"series_ticker": "KXHIGHNY", "fee_type": "quadratic", "fee_multiplier": 1, "scheduled_ts": until}
    assert isinstance(schedule(until, changes=[change, {**change, "fee_multiplier": 2}]), FeeUnavailable)


@pytest.mark.parametrize("offset,expected", [(None, "0.0875"), (-1, "0.0875"), (0, "0.0875"), (60_000, "0")])
def test_market_waiver_applies_to_estimate_and_ledger_until_expiry(workstation, offset, expected):
    app, headers, venues = workstation
    until = NOW + offset if offset is not None else None
    venues.kalshi.update(fee_waiver_expiration_time=time_at(until) if until else None)
    run = config("kalshi")
    command(app, headers, "arm", **run)
    result = command(app, headers, "tick", run_id=run["run_id"], request_id="check")
    decision = result["last_decision"]
    assert decision["status"] == "filled"
    assert D(decision["estimated_cost"]) == D("2.5") + D(expected)
    order = result["account"]["orders"][0]
    assert order["fee_model"] == FEE_MODEL_VERSION
    assert D(order["fee"]) == D(expected)
    assert D(result["account"]["cash"]) == D("7.5") - D(expected)
    if expected == "0":
        assert order["fee_schedule"]["waiver_until_ms"] == str(until)


def test_expiry_between_decision_and_fill_prevents_entry(workstation):
    app, headers, venues = workstation
    venues.kalshi.update(fee_waiver_expiration_time=time_at(NOW + 8000))
    run = config("kalshi")
    command(app, headers, "arm", **run)
    result = command(app, headers, "tick", run_id=run["run_id"], request_id="expire")
    assert result["last_decision"]["reason"] == "fee_schedule_expired"
    assert not result["account"]["orders"] and D(result["account"]["cash"]) == 10


def test_next_known_change_bounds_the_fee_decision_even_during_waiver():
    change = _change("quadratic", D(2), time_at(NOW + 250))
    fees = schedule(time_at(NOW + 1000), events=[change])
    assert fees.valid_until_ms == NOW + 250
    assert fees.waiver_until_ms == NOW + 1000


def test_capture_and_offline_replay_preserve_waiver_and_refuse_expired_terms(workstation, tmp_path):
    _, _, venues = workstation
    until = NOW + 60000
    venues.kalshi.update(fee_waiver_expiration_time=time_at(until))
    first = capture(tmp_path, "kalshi", MARKET, venues)
    second = capture(tmp_path, "kalshi", MARKET, venues)
    first["observations"].extend(second["observations"])
    assert first["observations"][0]["fees"]["waiver_until_ms"] == until
    result = replay(first, strategy())
    assert result["events"][1]["order"]["fee"] == "0"
    assert result["account"]["cash"] == "99"
    first["observations"][1]["fees"]["waiver_until_ms"] = NOW
    with pytest.raises(ValueError, match="fee"):
        replay(first, strategy())


def test_unknown_schedule_invalidates_prior_intent():
    frames = [observation(NOW + i * 1000) for i in range(3)]
    frames[1]["fees"] = None
    result = replay(recording(*frames), strategy())
    assert [e["status"] for e in result["events"]] == ["waiting", "refused", "waiting"]
    assert not result["account"]["orders"]
