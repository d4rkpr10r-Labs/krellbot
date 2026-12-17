"""The two native token IDs and condition must follow a forecast until resolution."""

import json
import sqlite3
from contextlib import closing

import pytest

from krellbot.application.forecast_scores import baseline
from krellbot.application.forecast_split import FrozenSplit
from krellbot.application.forecasts import ForecastRegistry
from krellbot.application.observation_store import ObservationStore
from krellbot.predictions.replay import capture
from tests import test_prediction_market_workflow as events
from tests.test_forecast_registry import declared
from tests.test_markets_read_api import call

workstation = events.workstation
IDENTITY = {"provider": "polymarket", "market_id": "123"}
URL = "/api/v1/prediction-forecasts"


def checked(workstation):
    app, headers, _ = workstation
    status, _, body = call(app, URL + "/observe", headers, "POST", json.dumps(IDENTITY).encode())
    assert status == 200 and body == {"checked": True}
    (row,) = call(app, URL, headers)[2]["forecasts"]
    return row


def setup(workstation, home, source):
    app, headers, venues = workstation
    if source == "paper":
        run = events.config("polymarket")
        events.command(app, headers, "arm", **run)
        result = events.command(app, headers, "tick", run_id=run["run_id"], request_id="buy")
        assert result["last_decision"]["status"] == "filled"
        return
    if source == "archive":
        data = capture(home, "polymarket", "123", venues)
        at = data["observations"][0]["captured_at_ms"]
        ObservationStore(home).append(
            "polymarket", "123", sample=data, observed_ms=at, next_due_ms=at + 1, expires_ms=None, rules_digest=None
        )
    item = declared(**IDENTITY, as_of_ms=venues.ms, expires_at_ms=venues.ms + 600_000)
    venues.ms += 1
    before = list(venues.calls)
    assert call(app, URL, headers, "POST", json.dumps(item).encode())[2] == {"registered": True}
    assert before == venues.calls
    if source == "open":
        assert checked(workstation)["outcome"] == "pending"


def finalize(venues, swap=False):
    if swap:
        venues.poly.row["clobTokenIds"] = '["789","456"]'
        tokens = venues.poly.final["tokens"]
        tokens[0]["token_id"], tokens[1]["token_id"] = "456", "789"
    venues.poly.row.update(closed=True, outcomePrices='["1","0"]', umaResolutionStatus="resolved")


@pytest.mark.parametrize("source", ["archive", "open", "paper"])
@pytest.mark.parametrize("swap", [False, True])
def test_consistent_public_rows_cannot_reassign_the_declared_yes_and_no(workstation, tmp_path, source, swap):
    setup(workstation, tmp_path, source)
    venues = workstation[2]
    finalize(venues, swap=swap)
    row = checked(workstation)
    assert (row["outcome"], row["target_yes"]) == (("disputed", None) if swap else ("settled", "0"))
    assert checked(workstation) == row
    result = FrozenSplit(tmp_path).preview(events.NOW - 2000, embargo_ms=0)
    assert result["test"]["n"] == int(not swap)
    assert result["test"]["paired"] == int(source == "archive" and not swap)


def test_condition_change_while_still_open_is_sticky(workstation, tmp_path):
    setup(workstation, tmp_path, "open")
    venues = workstation[2]
    first = venues.poly.row["conditionId"]
    venues.poly.row["conditionId"] = "0x" + "0e" * 32
    assert checked(workstation)["outcome"] == "disputed"
    venues.poly.row["conditionId"] = first
    finalize(venues)
    last = checked(workstation)
    assert last["outcome"] == "disputed" and last["target_yes"] is None


def test_lone_final_read_never_establishes_a_historical_identity(workstation, tmp_path):
    setup(workstation, tmp_path, None)
    finalize(workstation[2])
    row = checked(workstation)
    assert row["outcome"] == "unresolved" and row["target_yes"] is None
    assert checked(workstation) == row


def test_pre_binding_rows_unverified_for_new_splits_only(workstation, tmp_path):
    setup(workstation, tmp_path, "open")
    finalize(workstation[2])
    row = checked(workstation)
    assert row["outcome"] == "settled"
    with closing(sqlite3.connect(tmp_path / "ops.sqlite")) as db, db:
        old = {k: row[k] for k in ("outcome", "target_yes", "event_ticker", "outcome_ms", "close_ms")}
        db.execute("UPDATE forecast_v1 SET outcome=?", (json.dumps(old),))
    (historical,) = ForecastRegistry(tmp_path).rows()
    assert historical["outcome"] == "unresolved" and historical["target_yes"] is None
    assert FrozenSplit(tmp_path).preview(events.NOW - 2000, embargo_ms=0)["purged"] == 1


def test_replacement_native_book_cannot_supply_a_benchmark(workstation, tmp_path):
    setup(workstation, tmp_path, "archive")
    finalize(workstation[2])
    row = checked(workstation)
    store = ObservationStore(tmp_path)
    assert baseline(store, row) is not None
    with closing(store._connect()) as db, db:
        raw = json.loads(db.execute("SELECT sample FROM observation_v1").fetchone()[0])
        frame = raw["observations"][0]
        for part in (frame, frame["book"]):
            part["instrument"]["condition_id"] = "0x" + "0e" * 32
        db.execute("UPDATE observation_v1 SET sample=?", (json.dumps(raw),))
    assert baseline(store, row) is None


@pytest.mark.parametrize("offset", [-1, 0])
def test_a_final_observation_must_follow_the_open_observation(workstation, tmp_path, offset):
    from dataclasses import replace

    from krellbot.application.markets import prediction_providers

    setup(workstation, tmp_path, "open")
    venues = workstation[2]
    earlier = venues.ms + offset
    finalize(venues)
    client = prediction_providers(transport=venues)["polymarket"]
    final, native = client.get_recording_market("123")
    with pytest.raises(ValueError):
        ForecastRegistry(tmp_path).observe(replace(final, observed_at_ms=earlier), native=native)
    assert ForecastRegistry(tmp_path).rows()[0]["outcome"] == "pending"


def test_legacy_frozen_cohort_remains_byte_identical_until_deliberate_reveal(workstation, tmp_path):
    import hashlib

    setup(workstation, tmp_path, "open")
    finalize(workstation[2])
    row = checked(workstation)
    old = {k: row[k] for k in ("outcome", "target_yes", "event_ticker", "outcome_ms", "close_ms")}
    # A pre-binding lock retained exactly the provider and event, with no native token map.
    sample = {**declared(**IDENTITY), **old, "declared_ms": events.NOW, "group": "polymarket:44", "baseline": None}
    payload = json.dumps({"train": [], "test": [sample], "purged": []}, sort_keys=True)
    digest = hashlib.sha256(payload.encode()).hexdigest()
    with closing(sqlite3.connect(tmp_path / "ops.sqlite")) as db, db:
        db.execute("UPDATE forecast_v1 SET outcome=?", (json.dumps(old),))
        db.execute(
            "CREATE TABLE forecast_holdout_v1(singleton INTEGER PRIMARY KEY,payload TEXT,digest TEXT,revealed INTEGER)"
        )
        db.execute("INSERT INTO forecast_holdout_v1 VALUES(1,?,?,0)", (payload, digest))
    assert checked(workstation)["outcome"] == "withheld"
    with closing(sqlite3.connect(tmp_path / "ops.sqlite")) as db:
        assert db.execute("SELECT payload,digest,revealed FROM forecast_holdout_v1").fetchone() == (payload, digest, 0)
    assert FrozenSplit(tmp_path).reveal(digest)["test"] == [sample]
    assert checked(workstation)["outcome"] == "unresolved"


def test_recheck_must_not_reassign_a_forecast_to_another_condition_with_the_same_winner(workstation, tmp_path):
    setup(workstation, tmp_path, "open")
    venues = workstation[2]
    finalize(venues)
    assert checked(workstation)["outcome"] == "settled"
    finalize(venues, swap=True)
    last = checked(workstation)
    assert last["outcome"] == "disputed" and last["target_yes"] is None
