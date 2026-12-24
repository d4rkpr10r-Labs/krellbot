"""A forecast record the list cannot read refuses an outcome check or a new declaration the same way, writing nothing."""

import sqlite3
from contextlib import closing

import pytest

from krellbot.application.forecasts import ForecastRegistry
from krellbot.storage.database import StoreBusy, StoreCorrupt
from tests import test_prediction_run_recovery as recovery
from tests.test_forecast_registry import declared
from tests.test_forecast_split import LIST, OBSERVE, UNREADABLE, damage, post
from tests.test_markets_read_api import call, session
from tests.test_ns06_api import _build_app

fixture = recovery.fixture
NUMBERS = ("NaN", "Infinity", "-Infinity", "1e999")
# SQLite cannot decode the text, or the record holds a number that JSON cannot show. The list refuses each one.
NOT_READABLE = {
    "outcome text not UTF-8": "UPDATE forecast_v1 SET outcome=CAST(x'ff' AS TEXT)",
    "declaration text not UTF-8": "UPDATE forecast_v1 SET declaration=CAST(x'ff' AS TEXT)",
    **{
        f"outcome holds {number}": (
            f"""UPDATE forecast_v1 SET outcome=replace(outcome,'"decided_ms": null','"decided_ms": {number}')"""
        )
        for number in NUMBERS
    },
}
# A new declaration reads the outcome of each record of its contract.
BESIDE = {
    **{name: script for name, script in NOT_READABLE.items() if "declaration" not in name},
    "outcome not JSON": "UPDATE forecast_v1 SET outcome='{'",
    "outcome blob not UTF-8": "UPDATE forecast_v1 SET outcome=x'ff'",
    "outcome not an object": "UPDATE forecast_v1 SET outcome='[]'",
    "outcome without its state": "UPDATE forecast_v1 SET outcome='{}'",
}


def stored(home):
    """Every record as raw bytes, so damaged text can be compared too."""
    with closing(sqlite3.connect(home / "ops.sqlite")) as db:
        return db.execute("SELECT horizon,hex(declaration),hex(outcome) FROM forecast_v1 ORDER BY horizon").fetchall()


def corrupt_forecast_table(home):
    """Overwrite the registry table's page, as a damaged disk would."""
    path = home / "ops.sqlite"
    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        (page,) = db.execute("SELECT rootpage FROM sqlite_master WHERE name='forecast_v1'").fetchone()
        (size,) = db.execute("PRAGMA page_size").fetchone()
    with open(path, "r+b") as file:
        file.seek((page - 1) * size)
        file.write(b"\xff" * size)


@pytest.mark.parametrize("script", NOT_READABLE.values(), ids=NOT_READABLE)
def test_outcome_check_of_a_record_the_list_cannot_read_answers_the_same_503_and_writes_nothing(
    tmp_path, fixture, monkeypatch, script
):
    _, clock, client, _ = fixture
    app = _build_app(tmp_path)
    headers = session(app)
    registry = ForecastRegistry(tmp_path, clock_ms=clock)
    for horizon in ("resolution", "1h"):
        registry.declare(declared(market_id="OPEN", horizon=horizon, as_of_ms=clock.ms))
    # The 1h record is read first and changed before the damaged one refuses, so its change must be rolled back.
    damage(tmp_path, script + " WHERE horizon='resolution'")
    before = stored(tmp_path)
    monkeypatch.setattr("time.time_ns", lambda: clock.ms * 1_000_000)
    monkeypatch.setattr("krellbot.api.predictions.prediction_providers", lambda **kw: {"kalshi": client})
    clock.ms += 1
    assert call(app, LIST, headers[:3])[0:3:2] == (503, UNREADABLE)
    status, extra, body = post(app, headers, {"provider": "kalshi", "market_id": "OPEN"}, OBSERVE)
    assert (status, extra["cache-control"], body) == (503, "no-store", UNREADABLE)
    assert stored(tmp_path) == before


@pytest.mark.parametrize("script", BESIDE.values(), ids=BESIDE)
def test_declaring_beside_a_record_the_registry_cannot_read_answers_the_same_503_and_registers_nothing(
    tmp_path, fixture, monkeypatch, script
):
    _, clock, _, _ = fixture
    app = _build_app(tmp_path)
    headers = session(app)
    ForecastRegistry(tmp_path, clock_ms=clock).declare(declared(market_id="OPEN", as_of_ms=clock.ms))
    damage(tmp_path, script)
    before = stored(tmp_path)
    monkeypatch.setattr("time.time_ns", lambda: clock.ms * 1_000_000)
    status, extra, body = post(app, headers, declared(market_id="OPEN", horizon="1h", as_of_ms=clock.ms), LIST)
    assert (status, extra["cache-control"], body) == (503, "no-store", UNREADABLE)
    assert stored(tmp_path) == before


@pytest.mark.parametrize("number", NUMBERS)
def test_paper_arm_beside_a_record_holding_a_number_json_cannot_show_arms_nothing(fixture, tmp_path, number):
    svc, clock, _, config = fixture
    ForecastRegistry(tmp_path, clock_ms=clock).declare(declared(as_of_ms=clock.ms))
    damage(tmp_path, BESIDE[f"outcome holds {number}"])
    before = stored(tmp_path)
    with pytest.raises(ValueError):
        svc.command("arm", config)
    assert not svc.status()["runs"]
    assert stored(tmp_path) == before


def test_a_busy_or_damaged_store_is_never_reported_as_an_unreadable_record(tmp_path, fixture):
    _, clock, client, _ = fixture
    registry = ForecastRegistry(tmp_path, clock_ms=clock)
    registry.declare(declared(market_id="OPEN", as_of_ms=clock.ms))
    clock.ms += 1
    check = {"provider": "kalshi", "market_id": "OPEN"}
    with closing(sqlite3.connect(tmp_path / "ops.sqlite", isolation_level=None)) as other:
        other.execute("BEGIN IMMEDIATE")
        try:
            with pytest.raises(StoreBusy):
                registry.declare(declared(market_id="OPEN", horizon="1h", as_of_ms=clock.ms))
            with pytest.raises(StoreBusy):
                registry.refresh({"kalshi": client}, check)
        finally:
            other.execute("ROLLBACK")
    corrupt_forecast_table(tmp_path)
    with pytest.raises(StoreCorrupt):
        registry.declare(declared(market_id="OPEN", horizon="1h", as_of_ms=clock.ms))
    with pytest.raises(StoreCorrupt):
        registry.observe(client.get_paper_market("OPEN"))
