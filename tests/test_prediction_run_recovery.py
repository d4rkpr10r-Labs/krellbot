"""Prediction ticks retain evidence across independent HTTP and scheduler invocations."""

import sqlite3
from contextlib import closing
from dataclasses import replace
from decimal import Decimal

import pytest

from krellbot.application.prediction_runs import PredictionRuns, tick_scheduled_predictions
from krellbot.predictions.edge import parse_run
from krellbot.predictions.public_http import PredictionReadError
from tests.test_event_paper_ledger import FEES, NOW, market


class Clock:
    def __init__(self):
        self.ms = NOW + 17

    def __call__(self):
        return self.ms


class PublicData:
    def __init__(self, clock):
        self.clock = clock
        self.frozen = False
        self.final = False
        self.down = False
        self.price = "0.41"

    def get_paper_market(self, market_id):
        if self.down:
            raise PredictionReadError(503, "provider_unavailable", "Unavailable")
        row = market(ticker=market_id, observed_at_ms=self.clock())
        return (
            replace(row, lifecycle="finalized", provider_status="finalized", result="yes", settlement_value=Decimal(1))
            if self.final
            else row
        )

    def get_paper_fees(self, market_id):
        return FEES

    def get_book(self, market_id):
        if not self.frozen:
            self.clock.ms += 2
        return {
            "provider": "kalshi",
            "market_id": market_id,
            "observed_at_ms": self.clock(),
            "yes_bids": [{"price": "0.30", "quantity": "9"}],
            "yes_asks": [{"price": self.price, "quantity": "3"}],
            "no_bids": [],
            "no_asks": [],
        }


@pytest.fixture
def fixture(tmp_path):
    clock = Clock()
    provider = PublicData(clock)
    svc = PredictionRuns(tmp_path, {"kalshi": provider}, clock_ms=clock)
    config = {
        "run_id": "forecast",
        "provider": "kalshi",
        "market_id": "BINARY",
        "capital": "10.00",
        "quantity": "2.31",
        "minimum_edge": "0.02",
        "probability_yes": "0.77",
        "source": "Synthetic forecast",
        "as_of_ms": NOW,
        "expires_at_ms": NOW + 1000000,
    }
    return svc, clock, provider, config


def test_wait_for_new_depth_then_settle_after_pause_and_transient_outage(fixture, tmp_path):
    svc, clock, client, config = fixture
    svc.command("arm", config)
    client.frozen = True
    tick = {"run_id": "forecast", "request_id": "first"}
    waiting = svc.command("tick", tick)
    assert waiting["last_decision"]["status"] == "waiting"
    assert waiting["account"]["orders"] == []
    clock.ms += 100
    # The original request remains idempotent even though the source clock moved.
    assert svc.command("tick", tick)["last_decision"] == waiting["last_decision"]
    second = svc.command("tick", {**tick, "request_id": "second"})
    assert second["last_decision"]["status"] == "filled"
    assert len(second["account"]["orders"]) == 1
    assert second["account"]["orders"][0]["provenance"]["decision_id"] == "first"
    svc.command("stop", {"run_id": "forecast"})
    client.down = True
    assert tick_scheduled_predictions(tmp_path, providers=svc.providers, clock_ms=clock) == 0
    assert svc.status()["runs"][0]["last_decision"]["reason"] == "provider_unavailable"
    client.down = False
    client.final = True
    clock.ms += 61000
    assert tick_scheduled_predictions(tmp_path, providers=svc.providers, clock_ms=clock) == 0
    settled = svc.status()["runs"][0]
    assert settled["last_decision"]["status"] == "settled"
    assert settled["account"]["positions"][0]["payout"] == "2.31"
    cash = settled["account"]["cash"]
    assert svc.command("tick", {**tick, "request_id": "final_again"})["account"]["cash"] == cash


def test_recover_an_interrupted_tick_before_a_different_request(fixture, tmp_path):
    svc, clock, _, config = fixture
    svc.command("arm", config)
    filled = svc.command("tick", {"run_id": "forecast", "request_id": "order-1"})
    assert filled["last_decision"]["status"] == "filled"
    with closing(sqlite3.connect(tmp_path / "ops.sqlite")) as conn:
        conn.execute("UPDATE prediction_ticks SET decision=NULL")
        conn.commit()
    restarted = PredictionRuns(tmp_path, svc.providers, clock_ms=clock)
    retry = restarted.command("tick", {"run_id": "forecast", "request_id": "order-2"})
    assert retry["last_decision"]["status"] == "holding"
    assert len(retry["account"]["orders"]) == 1
    recorded = restarted.command("tick", {"run_id": "forecast", "request_id": "order-1"})
    assert recorded["last_decision"]["reason"] == "interrupted_tick"
    assert recorded["account"]["cash"] == filled["account"]["cash"]


def test_empty_status_and_idle_scheduler_leave_home_untouched(tmp_path):
    assert PredictionRuns(tmp_path, {}).status() == {"runs": []}
    assert tick_scheduled_predictions(tmp_path, providers={}) == 0
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "field,value",
    [
        ("source", "\n"),
        ("capital", "Infinity"),
        ("quantity", "1e2"),
        ("probability_yes", 0.5),
        ("expires_at_ms", NOW),
        ("run_id", "../../run"),
    ],
)
def test_invalid_run_is_refused(fixture, field, value):
    _, clock, _, config = fixture
    with pytest.raises(ValueError):
        parse_run({**config, field: value}, clock())


def test_exact_numeric_provider_id_and_limits(fixture):
    _, clock, _, config = fixture
    with pytest.raises(ValueError):
        parse_run({**config, "provider": "polymarket"}, clock())
    assert parse_run({**config, "market_id": "101", "provider": "polymarket"}, clock())["capital"] == "10"


def test_status_reads_checkpointed_storage_without_creating_sqlite_sidecars(fixture, tmp_path):
    svc, _, _, config = fixture
    svc.command("arm", config)
    before = {path.name: path.read_bytes() for path in tmp_path.glob("ops.sqlite*")}
    assert set(before) == {"ops.sqlite"}
    [run] = svc.status()["runs"]
    assert run["account"]["funding"] == "10"
    assert {path.name: path.read_bytes() for path in tmp_path.glob("ops.sqlite*")} == before


def test_status_includes_changes_committed_only_to_a_live_wal(fixture, tmp_path):
    import sqlite3
    from contextlib import closing

    svc, _, _, config = fixture
    svc.command("arm", config)
    with closing(sqlite3.connect(tmp_path / "ops.sqlite", isolation_level=None)) as writer:
        writer.execute("PRAGMA wal_autocheckpoint=0")
        writer.execute("UPDATE prediction_runs SET payload=json_set(payload,'$.state','paused')")
        wal = tmp_path / "ops.sqlite-wal"
        before = wal.read_bytes()
        assert before
        [row] = svc.status()["runs"]
        assert row["state"] == "paused" and row["account"]["cash"] == "10"
        assert wal.read_bytes() == before


def test_busy_runs_do_not_spend_the_two_run_scheduler_budget(fixture, tmp_path):
    from krellbot.run.lock import TickLock

    service, clock, client, config = fixture
    for identifier in ["a", "b", "c", "d", "e"]:
        service.command("arm", {**config, "run_id": identifier, "market_id": identifier.upper()})
    client.frozen = True
    with TickLock(tmp_path, "prediction-a") as first, TickLock(tmp_path, "prediction-b") as second:
        assert first and second
        assert tick_scheduled_predictions(tmp_path, providers=service.providers, clock_ms=clock) == 0
    checked = [r["run_id"] for r in service.status()["runs"] if r["last_decision"] is not None]
    assert checked == ["c", "d"]
