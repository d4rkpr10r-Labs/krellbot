"""An archive write a crash interrupted refuses the lock with a retry answer, not a repair answer."""

import sqlite3
from contextlib import closing

import pytest

from krellbot.application.forecasts import ForecastRegistry
from krellbot.application.observation_store import ObservationStore
from tests import test_prediction_run_recovery as recovery
from tests.test_forecast_scores import NO_ARCHIVE, forecast
from tests.test_forecast_split import has_holdout, post
from tests.test_markets_read_api import session
from tests.test_ns06_api import _build_app

fixture = recovery.fixture
INTERRUPTED = {
    "error": {
        "code": "capture_interrupted",
        "message": "The local capture archive has an unfinished write. The next capture pass clears it. Then try again.",
    }
}


def leave_hot_journal(store):
    """Leave the journal of a write that never finished, as a crash would. Nothing holds the archive."""
    with closing(sqlite3.connect(store.path, isolation_level=None)) as db:
        # A one-page cache spills the change to the archive, so the journal is synced and must be rolled back.
        db.execute("PRAGMA cache_size=1")
        db.execute("BEGIN IMMEDIATE")
        db.execute("UPDATE observation_v1 SET next_due_ms=next_due_ms+1")
        db.execute("CREATE TABLE spill(x)")
        db.execute("INSERT INTO spill VALUES (zeroblob(100000))")
        journal = store.path.with_name(store.path.name + "-journal")
        saved = journal.read_bytes()
        db.execute("ROLLBACK")
    journal.write_bytes(saved)
    return journal


def two_forecasts(home, fixture):
    """A home with a training and a test forecast, each with a capture, and the lock that splits them."""
    _, clock, client, _ = fixture
    store = ObservationStore(home)
    registry = ForecastRegistry(home, clock_ms=clock)
    forecast(registry, client, clock, store, "TRAIN")
    plan = {"cutoff_ms": clock.ms, "embargo_ms": 0}
    forecast(registry, client, clock, store, "TEST")
    return store, plan


class ReadOnlyError:
    """An archive open that fails as Python 3.10 reports it: SQLite's message and no extended code."""

    exists = staticmethod(ObservationStore.exists)

    def __init__(self, home, **kwargs):
        error = sqlite3.OperationalError("attempt to write a readonly database")
        assert not hasattr(error, "sqlite_errorcode")
        raise error


def test_interrupted_archive_write_answers_retry_and_the_next_writable_open_clears_it(tmp_path, fixture):
    app = _build_app(tmp_path)
    headers = session(app)
    store, plan = two_forecasts(tmp_path, fixture)
    journal = leave_hot_journal(store)
    status, extra, body = post(app, headers, plan)
    assert (status, extra["retry-after"], body) == (409, "1", INTERRUPTED)
    assert not has_holdout(tmp_path) and journal.exists()
    # A capture pass opens the archive writable, which rolls the unfinished write back.
    ObservationStore(tmp_path)
    assert not journal.exists()
    assert post(app, headers, plan)[2]["train"][0]["baseline"]["midpoint"] == "0.45"


def test_the_same_answer_without_an_extended_error_code(tmp_path, fixture, monkeypatch):
    app = _build_app(tmp_path)
    headers = session(app)
    store, plan = two_forecasts(tmp_path, fixture)
    leave_hot_journal(store)
    monkeypatch.setattr("krellbot.application.forecast_scores.ObservationStore", ReadOnlyError)
    status, extra, body = post(app, headers, plan)
    assert (status, extra["retry-after"], body) == (409, "1", INTERRUPTED)


@pytest.mark.parametrize("journal", ["missing", "empty", "not writable"])
def test_a_read_only_error_no_capture_pass_can_clear_keeps_the_repair_answer(tmp_path, fixture, monkeypatch, journal):
    app = _build_app(tmp_path)
    headers = session(app)
    store, plan = two_forecasts(tmp_path, fixture)
    path = store.path.with_name(store.path.name + "-journal")
    if journal == "empty":
        path.write_bytes(b"")
    if journal == "not writable":
        leave_hot_journal(store)
        # As on a read-only disk, where a capture pass cannot roll the journal back either.
        monkeypatch.setattr("krellbot.application.forecast_scores.os.access", lambda *args: False)
    monkeypatch.setattr("krellbot.application.forecast_scores.ObservationStore", ReadOnlyError)
    assert post(app, headers, plan)[0:3:2] == (503, NO_ARCHIVE)
    assert not has_holdout(tmp_path)
