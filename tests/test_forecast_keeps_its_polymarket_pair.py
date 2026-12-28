"""A Polymarket forecast is scored only on the condition and outcome-token pair it was first read under (ADR 0913).

Polymarket can list a market ID again with another condition, or with its two outcome tokens the other way round.
"""

import json
import sqlite3
from contextlib import closing

import pytest

from krellbot.application.forecast_scores import frozen_scores
from krellbot.application.forecast_split import FrozenSplit, _scorable
from krellbot.application.forecasts import ForecastRegistry
from krellbot.application.markets import prediction_providers
from krellbot.application.observation_store import ObservationStore
from krellbot.predictions.polymarket import CLOB
from krellbot.predictions.replay import capture
from krellbot.storage import home_backup
from krellbot.storage.database import StoreBusy
from tests import test_prediction_market_workflow as events
from tests.test_event_paper_ledger import market as kalshi_market
from tests.test_forecast_registry import FINAL, HOUR, declared
from tests.test_markets_read_api import call
from tests.test_polymarket_public_binary_markets import CONDITION
from tests.test_prediction_position_identity import edit

workstation = events.workstation
LIST = "/api/v1/prediction-forecasts"
CHECK = {"provider": "polymarket", "market_id": "123"}
OTHER = "0x" + "0e" * 32


def post(app, headers, path, body):
    return call(app, path, headers, "POST", json.dumps(body).encode())[::2]


def declare(workstation, horizon="resolution"):
    """Register a research forecast for Polymarket market 123 now."""
    app, headers, venues = workstation
    item = declared(
        provider="polymarket", market_id="123", horizon=horizon, as_of_ms=venues.ms, expires_at_ms=venues.ms + 600_000
    )
    venues.ms += 1
    assert post(app, headers, LIST, item) == (200, {"registered": True})


def listed(app, headers, horizon="resolution"):
    (row,) = [
        row
        for row in call(app, LIST, headers)[2]["forecasts"]
        if (row["provider"], row["horizon"]) == ("polymarket", horizon)
    ]
    return row


def check(workstation, horizon="resolution"):
    """Check the outcome as the panel does, and return the forecast as listed."""
    app, headers, _ = workstation
    assert post(app, headers, LIST + "/observe", CHECK) == (200, {"checked": True})
    return listed(app, headers, horizon)


def outcome(row):
    return row["outcome"], row["target_yes"]


def relist(venues, condition):
    """List market 123 under ``condition``, which has its own result."""
    poly = venues.poly
    poly.row["conditionId"] = poly.yes["market"] = poly.no["market"] = poly.final["condition_id"] = condition
    if "get_json" not in vars(poly):
        read = poly.get_json
        poly.get_json = lambda url: poly.final if url == CLOB + "/markets/" + poly.final["condition_id"] else read(url)


def swap(venues):
    """List market 123 with its two outcome tokens the other way round, or back again."""
    poly = venues.poly
    poly.row["clobTokenIds"] = json.dumps(json.loads(poly.row["clobTokenIds"])[::-1])
    for token in poly.final["tokens"]:
        token["token_id"] = {"456": "789", "789": "456"}[token["token_id"]]


def version_two(venues):
    """List market 123 under protocol version 2, with the same condition and token IDs."""
    venues.poly.row.update(version="v2", positionIds=venues.poly.row["clobTokenIds"])


def settle(venues):
    """Close and resolve market 123. NO wins, as the fixture's result says."""
    venues.poly.row.update(closed=True, umaResolutionStatus="resolved", resolutionStatus="resolved")


def settled_kalshi(registry, venues, key):
    """A Kalshi forecast on an event of its own, read open after registration and then settled."""
    start = venues.ms
    assert registry.declare(declared(market_id=key, as_of_ms=start, expires_at_ms=start + HOUR))
    venues.ms += 1
    open_read = kalshi_market(ticker=key, event_ticker=key, observed_at_ms=venues.ms, close_ts_ms=venues.ms + 50)
    registry.observe(open_read)
    venues.ms += 100
    registry.observe(
        kalshi_market(ticker=key, event_ticker=key, observed_at_ms=venues.ms, close_ts_ms=venues.ms, **FINAL)
    )
    venues.ms += 1


def archive(home, venues):
    """Capture market 123 into the archive, as a watch does."""
    data = capture(home, "polymarket", "123", venues)
    at = data["observations"][0]["captured_at_ms"]
    ObservationStore(home).append(
        "polymarket", "123", sample=data, observed_ms=at, next_due_ms=at + 1, expires_ms=None, rules_digest=None
    )


@pytest.mark.parametrize("listing", ["another condition", "swapped tokens"])
def test_an_outcome_read_under_another_pair_is_never_recorded(workstation, listing):
    _, _, venues = workstation
    change, back = {
        "another condition": (lambda: relist(venues, OTHER), lambda: relist(venues, CONDITION)),
        "swapped tokens": (lambda: swap(venues), lambda: swap(venues)),
    }[listing]
    declare(workstation)
    assert check(workstation)["undecided_ms"] is not None
    change()
    settle(venues)
    assert outcome(check(workstation)) == ("pending", None)
    # Once the market lists the forecast's own pair again, its result is recorded and scored as usual.
    back()
    row = check(workstation)
    assert outcome(row) == ("settled", "0") and _scorable(row)


def test_a_listing_that_changes_only_its_protocol_version_keeps_the_pair(workstation):
    _, _, venues = workstation
    declare(workstation)
    check(workstation)
    version_two(venues)
    settle(venues)
    row = check(workstation)
    assert outcome(row) == ("settled", "0") and _scorable(row)


def test_a_paper_check_of_the_market_keeps_the_pair_for_the_runs_forecast(workstation):
    app, headers, venues = workstation
    run = events.config("polymarket")
    events.command(app, headers, "arm", **run)
    events.command(app, headers, "tick", run_id=run["run_id"], request_id="open")
    assert listed(app, headers)["undecided_ms"] is not None
    relist(venues, OTHER)
    settle(venues)
    assert outcome(check(workstation)) == ("pending", None)


@pytest.mark.parametrize("reader", ["outcome check", "paper check"])
def test_a_reading_of_another_pair_never_proves_the_lead_time(workstation, reader):
    app, headers, venues = workstation
    declare(workstation, horizon="1h")
    # Read open under its own pair, but less than an hour after registration.
    assert check(workstation, "1h")["undecided_ms"] is not None
    relist(venues, OTHER)
    venues.ms += HOUR
    if reader == "outcome check":
        check(workstation, "1h")
    else:
        # A run of the new listing reads the market open.
        run = events.config("polymarket", run_id="relisted", as_of_ms=venues.ms, expires_at_ms=venues.ms + 600_000)
        events.command(app, headers, "arm", **run)
        events.command(app, headers, "tick", run_id="relisted", request_id="open")
    relist(venues, CONDITION)
    settle(venues)
    assert outcome(check(workstation, "1h")) == ("late", None)


@pytest.mark.parametrize(
    ("listing", "matched"), [("the same listing", True), ("another condition", False), ("protocol version 2", True)]
)
def test_a_frozen_midpoint_comes_only_from_a_capture_of_the_forecasts_pair(workstation, tmp_path, listing, matched):
    _, _, venues = workstation
    settled_kalshi(ForecastRegistry(tmp_path), venues, "TRAIN")
    cutoff = venues.ms
    archive(tmp_path, venues)
    if listing == "another condition":
        relist(venues, OTHER)
    elif listing == "protocol version 2":
        version_two(venues)
    declare(workstation)
    check(workstation)
    settle(venues)
    assert _scorable(check(workstation))
    sealed = FrozenSplit(tmp_path).lock(cutoff, embargo_ms=0)
    (test,) = FrozenSplit(tmp_path).reveal(sealed["sha256"])["test"]
    assert (test["baseline"] is not None) is matched


@pytest.mark.parametrize("listing", ["its own pair", "another pair"])
def test_an_outcome_check_after_the_lock_shows_nothing_new(workstation, tmp_path, listing):
    app, headers, venues = workstation
    registry = ForecastRegistry(tmp_path)
    settled_kalshi(registry, venues, "TRAIN")
    cutoff = venues.ms
    settled_kalshi(registry, venues, "TEST")
    declare(workstation)
    check(workstation)
    sealed = FrozenSplit(tmp_path).lock(cutoff, embargo_ms=0)
    shown, scores = call(app, LIST, headers)[2], frozen_scores(tmp_path)
    assert listed(app, headers)["outcome"] == "withheld"
    if listing == "another pair":
        relist(venues, OTHER)
    settle(venues)
    assert post(app, headers, LIST + "/observe", CHECK) == (200, {"checked": True})
    assert call(app, LIST, headers)[2] == shown and frozen_scores(tmp_path) == scores
    assert FrozenSplit(tmp_path).lock(cutoff, embargo_ms=0) == sealed


def test_a_forecast_whose_outcome_was_recorded_without_a_pair_is_read_as_before(workstation, tmp_path):
    _, _, venues = workstation
    polymarket = prediction_providers(transport=venues)["polymarket"]
    registry = ForecastRegistry(tmp_path)
    declare(workstation)
    # As an earlier build checked it: open, then settled, with no pair.
    registry.observe(polymarket.get_paper_market("123"))
    settle(venues)
    registry.observe(polymarket.get_paper_market("123"))
    # Checks now read a pair, but the record takes none: the same result keeps it as it is ...
    assert outcome(check(workstation)) == ("settled", "0")
    # ... and another listing with another result disputes it, as before.
    relist(venues, OTHER)
    for token in venues.poly.final["tokens"]:
        token["winner"] = not token["winner"]
    assert outcome(check(workstation)) == ("disputed", None)


def test_a_reading_stamped_before_registration_gives_no_pair(workstation, tmp_path):
    _, _, venues = workstation
    polymarket = prediction_providers(transport=venues)["polymarket"]
    relist(venues, OTHER)
    early, native_ids = polymarket.get_recording_market("123")
    relist(venues, CONDITION)
    declare(workstation)
    # A reading of the earlier listing, stamped before registration, arrives after it.
    ForecastRegistry(tmp_path).observe(early, native_ids)
    check(workstation)
    settle(venues)
    assert outcome(check(workstation)) == ("settled", "0")


def test_a_restored_home_keeps_each_forecasts_pair(workstation, tmp_path, tmp_path_factory):
    _, _, venues = workstation
    polymarket = prediction_providers(transport=venues)["polymarket"]
    declare(workstation)
    check(workstation)
    saved = tmp_path_factory.mktemp("saved")
    home_backup.create(tmp_path, saved / "home.tar.gz", now=1)
    home_backup.restore(saved / "home.tar.gz", saved / "home")
    restored = ForecastRegistry(saved / "home")
    relist(venues, OTHER)
    settle(venues)
    restored.observe(*polymarket.get_recording_market("123"))
    (row,) = restored.rows()
    assert outcome(row) == ("pending", None)
    relist(venues, CONDITION)
    restored.observe(*polymarket.get_recording_market("123"))
    (row,) = restored.rows()
    assert outcome(row) == ("settled", "0")


@pytest.mark.parametrize("fault", ["busy store", "interrupted write"])
def test_a_check_that_records_nothing_keeps_no_pair(workstation, tmp_path, fault):
    app, headers, venues = workstation
    providers = prediction_providers(transport=venues)
    registry = ForecastRegistry(tmp_path)
    declare(workstation)
    if fault == "busy store":
        with closing(sqlite3.connect(tmp_path / "ops.sqlite", isolation_level=None)) as other:
            other.execute("BEGIN IMMEDIATE")
            with pytest.raises(StoreBusy):
                registry.refresh(providers, CHECK)
            other.execute("ROLLBACK")
    else:
        edit(tmp_path, "CREATE TRIGGER stop BEFORE UPDATE ON forecast_v1 BEGIN SELECT RAISE(ABORT, 'stopped'); END")
        with pytest.raises(sqlite3.IntegrityError):
            registry.refresh(providers, CHECK)
        edit(tmp_path, "DROP TRIGGER stop")
    assert listed(app, headers)["undecided_ms"] is None
    # The first check that is recorded keeps its own pair, so the earlier listing has no hold on the forecast.
    relist(venues, OTHER)
    check(workstation)
    settle(venues)
    assert outcome(check(workstation)) == ("settled", "0")


def test_a_damaged_kept_pair_records_nothing_and_freezes_nothing(workstation, tmp_path):
    app, headers, venues = workstation
    registry = ForecastRegistry(tmp_path)
    settled_kalshi(registry, venues, "TRAIN")
    cutoff = venues.ms
    settled_kalshi(registry, venues, "TEST")
    declare(workstation)
    first = check(workstation)
    # A damaged pair of another contract does not stop this contract's checks.
    edit(tmp_path, "INSERT INTO forecast_pair_v1 VALUES ('polymarket','999','resolution','not a pair')")
    shown = check(workstation)
    assert shown["undecided_ms"] > first["undecided_ms"]
    edit(tmp_path, "DELETE FROM forecast_pair_v1 WHERE market='999'", "UPDATE forecast_pair_v1 SET native_sha256='x'")
    settle(venues)
    status, body = post(app, headers, LIST + "/observe", CHECK)
    assert (status, body["error"]["code"]) == (503, "forecasts_unavailable")
    assert listed(app, headers) == shown
    status, body = post(app, headers, LIST + "/split", {"cutoff_ms": cutoff, "embargo_ms": 0})
    assert (status, body["error"]["code"]) == (409, "holdout_unavailable")
    edit(tmp_path, "DROP TABLE forecast_pair_v1")
    assert post(app, headers, LIST + "/split", {"cutoff_ms": cutoff, "embargo_ms": 0})[0] == 200
