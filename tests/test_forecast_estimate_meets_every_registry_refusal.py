"""An estimate meets every refusal a typed forecast meets, and an accepted one leaves exactly the same record."""

import sqlite3
from contextlib import closing
from dataclasses import replace

import pytest

from krellbot.application.forecast_estimate import digest, probability
from krellbot.application.forecast_split import FrozenSplit, _read
from krellbot.application.forecasts import ForecastRegistry
from krellbot.application.observation_store import ObservationStore
from krellbot.storage.read_only import read_sqlite_snapshot
from tests.test_forecast_registry import DECLARE, declared, post
from tests.test_forecast_scores import public
from tests.test_forecast_split import FINAL, VOID, damage, locked_registry
from tests.test_markets_read_api import call, session
from tests.test_ns06_api import _build_app
from tests.test_prediction_run_recovery import Clock, PublicData

ESTIMATE = "/api/v1/prediction-forecasts/estimate"
DAY = 86_400_000
# A reading that already shows the result while the provider has not finalized it.
DETERMINED = {"provider_status": "determined", "lifecycle": "determined", "result": "yes"}


def counts(clock, **change):
    return {
        "provider": "kalshi",
        "market_id": "BINARY",
        "cases": 30,
        "yes": 9,
        "source": "Thirty earlier releases in my sheet",
        "as_of_ms": clock.ms - 1,
        "expires_at_ms": clock.ms + DAY,
        **change,
    }


def declaration(inputs):
    """The forecast an estimate stands for, written out by hand as a typed declaration."""
    yes, cases = inputs["yes"], inputs["cases"]
    return {
        "provider": inputs["provider"],
        "market_id": inputs["market_id"],
        "horizon": "resolution",
        "probability_yes": probability(yes, cases),
        "source": inputs["source"],
        "input_version": f"past-outcomes-v1/{yes}-of-{cases}",
        "as_of_ms": inputs["as_of_ms"],
        "expires_at_ms": inputs["expires_at_ms"],
    }


def other_horizon(home, clock, client):
    ForecastRegistry(home, clock_ms=clock).declare(declared(horizon="1h", as_of_ms=clock.ms))
    clock.ms += 10


def same_horizon(home, clock, client):
    ForecastRegistry(home, clock_ms=clock).declare(declared(as_of_ms=clock.ms))
    clock.ms += 10


def recorded(final):
    def prepare(home, clock, client):
        registry = ForecastRegistry(home, clock_ms=clock)
        registry.declare(declared(horizon="1h", as_of_ms=clock.ms))
        clock.ms += 1
        registry.observe(client.get_paper_market("BINARY"))
        clock.ms += 100
        registry.observe(replace(client.get_paper_market("BINARY"), close_ts_ms=clock.ms, **{**FINAL, **final}))
        clock.ms += 100

    return prepare


def decided(*, step_back):
    def prepare(home, clock, client):
        registry = ForecastRegistry(home, clock_ms=clock)
        registry.declare(declared(horizon="1h", as_of_ms=clock.ms))
        clock.ms += 100
        registry.observe(replace(client.get_paper_market("BINARY"), **DETERMINED))
        clock.ms += -1_000 if step_back else 100

    return prepare


def rules_changed(home, clock, client):
    archive = ObservationStore(home)
    for at, rules in ((clock.ms - 20, "rules v1"), (clock.ms - 10, "rules v2")):
        archive.append(
            "kalshi",
            "BINARY",
            sample=public("BINARY", at, rules=rules),
            observed_ms=at,
            next_due_ms=at + 1,
            expires_ms=None,
            rules_digest=rules.replace(" ", "-"),
        )
    registry = ForecastRegistry(home, clock_ms=clock)
    registry.declare(declared(horizon="1h", as_of_ms=clock.ms))
    clock.ms += 1
    registry.observe(replace(client.get_paper_market("BINARY"), rules_primary="Changed rules"))
    clock.ms += 10


def split_locked(home, clock, client):
    locked_registry(home, client, clock)
    clock.ms += 10


def damaged(home, clock, client):
    ForecastRegistry(home, clock_ms=clock).declare(declared(horizon="1h", as_of_ms=clock.ms))
    damage(home, "UPDATE forecast_v1 SET outcome='{' WHERE market='BINARY'")
    clock.ms += 10


def nothing(home, clock, client):
    pass


# Each state, its inputs, and what a typed declaration of the same forecast gets.
STATES = {
    "nothing declared": (nothing, {}, (200, True)),
    "another horizon of the contract declared": (other_horizon, {}, (200, True)),
    "the same horizon already declared": (same_horizon, {}, (200, False)),
    "an outcome already recorded": (recorded({}), {}, (200, False)),
    "a void outcome already recorded": (recorded(VOID), {}, (200, False)),
    "a reading already showed the result": (decided(step_back=False), {}, (200, True)),
    "the clock stepped back after that reading": (decided(step_back=True), {}, (200, True)),
    "the contract's rules changed": (rules_changed, {}, (200, True)),
    "the split is locked": (split_locked, {}, (200, True)),
    "a record of the contract is damaged": (damaged, {}, (503, None)),
    "the forecast has expired": (nothing, {"expires_at_ms": 0}, (400, None)),
    "the data time is in the future": (nothing, {"as_of_ms": 2}, (400, None)),
    "a window longer than 30 days": (nothing, {"expires_at_ms": 30 * DAY + 2}, (400, None)),
    "a Polymarket ID that is not a number": (nothing, {"provider": "polymarket"}, (400, None)),
}


def stored(home):
    with closing(sqlite3.connect(home / "ops.sqlite")) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='forecast_v1'").fetchone():
            return []
        return db.execute("SELECT * FROM forecast_v1 ORDER BY provider,market,horizon").fetchall()


def answer(status, body):
    return status, body.get("registered") if status == 200 else None


def run(home, monkeypatch, prepare, change, route):
    clock = Clock()
    client = PublicData(clock)
    home.mkdir()
    prepare(home, clock, client)
    monkeypatch.setattr("time.time_ns", lambda: clock.ms * 1_000_000)
    app = _build_app(home)
    headers = session(app)
    # A time changes by an offset from the clock once the state is ready. Any other value is replaced.
    inputs = counts(clock)
    for key, value in change.items():
        inputs[key] = clock.ms + value if key.endswith("_ms") else value
    if route == "typed":
        status, _, body = post(app, DECLARE, headers, declaration(inputs))
        return answer(status, body), body, clock
    status, _, preview = post(app, ESTIMATE, headers, {"inputs": inputs})
    if status == 200:
        assert preview == {"forecast": declaration(inputs), "sha256": digest(declaration(inputs))}
    else:
        assert status == 400
    confirm = {"inputs": inputs, "confirm": digest(declaration(inputs))}
    status, _, body = post(app, ESTIMATE, headers, confirm)
    return answer(status, body), body, clock


@pytest.mark.parametrize("state", list(STATES))
def test_an_estimate_gets_exactly_what_a_typed_declaration_gets(tmp_path, monkeypatch, state):
    prepare, change, expected = STATES[state]
    typed, typed_body, _ = run(tmp_path / "typed", monkeypatch, prepare, change, "typed")
    estimated, estimated_body, _ = run(tmp_path / "estimate", monkeypatch, prepare, change, "estimate")
    assert typed == estimated == expected
    # The same records, byte for byte, whatever the route.
    assert stored(tmp_path / "typed") == stored(tmp_path / "estimate")
    if expected[0] == 503:
        # The same refusal, and a damaged record that stays as it was.
        assert typed_body == estimated_body
    else:
        assert ForecastRegistry(tmp_path / "typed").rows() == ForecastRegistry(tmp_path / "estimate").rows()


def test_an_estimate_after_the_lock_is_withheld_and_never_joins_the_frozen_sample(tmp_path, monkeypatch):
    clock = Clock()
    client = PublicData(clock)
    registry, _, sealed = locked_registry(tmp_path, client, clock)
    frozen = read_sqlite_snapshot(tmp_path / "ops.sqlite", _read, missing=None)
    monkeypatch.setattr("time.time_ns", lambda: clock.ms * 1_000_000)
    app = _build_app(tmp_path)
    headers = session(app)
    clock.ms += 10
    inputs = counts(clock)
    shown = post(app, ESTIMATE, headers, {"inputs": inputs})[2]
    assert post(app, ESTIMATE, headers, {"inputs": inputs, "confirm": shown["sha256"]})[::2] == (
        200,
        {"registered": True},
    )
    listed = {row["market_id"]: row["outcome"] for row in call(app, DECLARE, headers[:3])[2]["forecasts"]}
    assert listed == {"TRAIN": "settled", "TEST": "withheld", "BINARY": "withheld"}
    # Its own outcome stays hidden while sealed, and the frozen sample does not change.
    clock.ms += 1
    registry.observe(client.get_paper_market("BINARY"))
    clock.ms += 100
    registry.observe(replace(client.get_paper_market("BINARY"), close_ts_ms=clock.ms, **FINAL))
    assert read_sqlite_snapshot(tmp_path / "ops.sqlite", _read, missing=None) == frozen
    revealed = FrozenSplit(tmp_path).reveal(sealed["sha256"])
    assert [row["market_id"] for row in revealed["test"]] == ["TEST"]
    assert "BINARY" not in str(revealed)
