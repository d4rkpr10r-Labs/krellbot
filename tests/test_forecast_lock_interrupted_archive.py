"""An archive write a crash interrupted refuses the lock with a retry answer, not a repair answer."""

import sqlite3
from contextlib import closing

from krellbot.application.forecasts import ForecastRegistry
from krellbot.application.observation_store import ObservationStore
from tests import test_prediction_run_recovery as recovery
from tests.test_forecast_scores import forecast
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


def test_interrupted_archive_write_answers_retry_and_the_next_writable_open_clears_it(tmp_path, fixture):
    _, clock, client, _ = fixture
    app = _build_app(tmp_path)
    headers = session(app)
    store = ObservationStore(tmp_path)
    registry = ForecastRegistry(tmp_path, clock_ms=clock)
    forecast(registry, client, clock, store, "TRAIN")
    plan = {"cutoff_ms": clock.ms, "embargo_ms": 0}
    forecast(registry, client, clock, store, "TEST")
    journal = leave_hot_journal(store)
    status, extra, body = post(app, headers, plan)
    assert (status, extra["retry-after"], body) == (409, "1", INTERRUPTED)
    assert not has_holdout(tmp_path) and journal.exists()
    # A capture pass opens the archive writable, which rolls the unfinished write back.
    ObservationStore(tmp_path)
    assert not journal.exists()
    assert post(app, headers, plan)[2]["train"][0]["baseline"]["midpoint"] == "0.45"
