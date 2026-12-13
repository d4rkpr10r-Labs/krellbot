"""Use controlled provider timestamps. These gates never establish a real-market latency."""

import math

import pytest

from krellbot.application.observation_scheduler import ObservationScheduler, RequestWindow
from krellbot.predictions.public_http import PredictionReadError
from tests.test_observation_capture import NOW, sample, watch

pytest_plugins = ["tests.test_prediction_run_recovery"]


@pytest.mark.parametrize("rate_limited", [True, False])
def test_repeated_outage_backs_off_across_restart_and_recovers(tmp_path, rate_limited):
    clock = NOW
    attempts = []

    class Source:
        def get_json(self, url):
            attempts.append(clock)
            if len(attempts) == 1 and rate_limited:
                raise PredictionReadError(429, "rate", "private", retry_after=7)
            if len(attempts) < 3:
                raise ConnectionError("private")
            return "restored"

    def client():
        return RequestWindow(tmp_path, "kalshi", Source(), limit=10, clock_ms=lambda: clock)

    with pytest.raises((PredictionReadError, ConnectionError)):
        client().get_json("request")
    clock -= 1000
    assert client().remaining() == 0
    delay = 7000 if rate_limited else 1000
    clock = NOW + delay - 1
    with pytest.raises(PredictionReadError):
        client().get_json("early")
    assert attempts == [NOW]
    clock += 1
    with pytest.raises(ConnectionError):
        client().get_json("second")
    clock += 1999
    assert client().remaining() == 0
    clock += 1
    assert client().get_json("third") == "restored"
    assert len(attempts) == 3


@pytest.mark.parametrize("count", [10, 40])
def test_ten_market_age_gate_and_visible_overload(tmp_path, count):
    watch(tmp_path, count)
    clock = NOW

    class Worker(ObservationScheduler):
        def _capture(self, home, provider, market):
            return sample(market, clock - 250)

    ages = []
    reports = []
    for n in range(90):
        clock = NOW + 1000 * n
        worker = Worker(tmp_path, clock_ms=lambda clock=clock: clock)
        summary = worker.step()
        coverage = summary["age"]
        assert coverage["watched"] == count
        if n < 9:
            assert coverage["unknown"] == count - n - 1 and coverage["p95_ms"] is None
        elif count == 10:
            assert coverage["unknown"] == 0 and coverage["shortfall"] == 0
            ages.extend(coverage["ages_ms"])
        reports.append(coverage)
    if count == 10:
        assert len(ages) == 810
        assert sorted(ages)[math.ceil(0.95 * len(ages)) - 1] < 30_000
        assert max(row["p95_ms"] for row in reports[9:]) < 30_000
    else:
        assert reports[-1]["p95_ms"] >= 30_000 and reports[-1]["shortfall"] == 10


@pytest.mark.parametrize("stamp", [NOW + 1000, NOW - 60_001])
def test_future_or_expired_book_cannot_confirm_a_fill_or_a_fresh_capture(tmp_path, fixture, stamp, monkeypatch):
    svc, clock, client, config = fixture
    svc.command("arm", config)
    original = client.get_book

    def skew(key):
        return {**original(key), "observed_at_ms": clock.ms + stamp - NOW}

    monkeypatch.setattr(client, "get_book", skew)
    result = svc.command("tick", {"run_id": "forecast", "request_id": "skew"})
    assert result["last_decision"]["reason"] == "stale_book" and not result["account"]["orders"]
    watch(tmp_path)

    class Worker(ObservationScheduler):
        def _capture(self, home, provider, market):
            row = sample(market, NOW)
            row["observations"][0]["book"]["observed_at_ms"] = stamp
            return row

    report = Worker(tmp_path, clock_ms=lambda: NOW).step(check_budgets={})
    assert report["age"]["unknown"] == 1 and report["age"]["shortfall"] == 1
    assert report["capture"]["gaps"] == 1


@pytest.mark.parametrize("status", [429, 503])
def test_loss_of_later_book_records_refusal_without_cash_or_order(tmp_path, fixture, status, monkeypatch):
    svc, _, client, config = fixture
    svc.command("arm", config)
    read = client.get_book
    calls = []

    def drop_second_book(market):
        calls.append(market)
        if len(calls) == 2:
            raise PredictionReadError(status, "later_depth_missing", "unavailable")
        return read(market)

    monkeypatch.setattr(client, "get_book", drop_second_book)
    run = svc.command("tick", {"run_id": "forecast", "request_id": "outage"})
    assert len(calls) == 2
    assert run["last_decision"]["status"] == "refused"
    assert run["last_decision"]["reason"] == "later_depth_missing"
    assert not run["account"]["orders"] and not run["account"]["positions"]
    assert run["account"]["cash"] == "10"


@pytest.mark.parametrize("payload", [{}, {"observations": [{}]}, sample("KX-WRONG", NOW)])
def test_corrupt_latest_sample_is_visible_as_unknown(tmp_path, payload):
    from krellbot.application.observation_store import ObservationStore

    watch(tmp_path)
    store = ObservationStore(tmp_path)
    assert store.append(
        "kalshi", "KX-0", sample=payload, observed_ms=NOW, next_due_ms=NOW + 10_000, expires_ms=None, rules_digest=None
    )
    result = ObservationScheduler(tmp_path, clock_ms=lambda: NOW).step()
    assert result["age"]["unknown"] == result["age"]["shortfall"] == 1
    assert result["age"]["p95_ms"] is None
