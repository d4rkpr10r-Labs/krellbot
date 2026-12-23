"""A frozen forecast cohort excludes overlapping outcomes, related events and settlement features."""

import hashlib
import json
import sqlite3
from contextlib import closing
from copy import deepcopy
from dataclasses import replace
from decimal import Decimal

import pytest

from krellbot.application.forecast_split import FrozenSplit, _read, grouped_split, past_inputs
from krellbot.application.forecasts import ForecastRegistry
from krellbot.execution import family_risk
from krellbot.storage.database import OperationalStore
from tests import test_prediction_run_recovery as recovery
from tests.test_forecast_registry import declared
from tests.test_markets_read_api import call, session
from tests.test_ns06_api import _build_app

fixture = recovery.fixture
SPLIT = "/api/v1/prediction-forecasts/split"
FINAL = {"provider_status": "finalized", "lifecycle": "finalized", "result": "yes", "settlement_value": Decimal(1)}
VOID = {"result": "void", "settlement_value": None}
# A record outside training while sealed, and everything a market reading adds.
WITHHELD = dict.fromkeys(("outcome_ms", "target_yes", "undecided_ms", "not_open_ms", "decided_ms"), None)
WITHHELD["outcome"] = "withheld"
OBSERVED = {*WITHHELD, "close_ms", "event_ticker"}


def event(key, start, end, group=None, provider="kalshi"):
    """A settled forecast declared at ``start`` whose final reading came at ``end``."""
    return {
        "market_id": key,
        "declared_ms": start,
        "outcome_ms": end,
        "close_ms": end - 1,
        "provider": provider,
        "event_ticker": group or key,
        "horizon": "resolution",
        "as_of_ms": start - 1,
        "probability_yes": "0.7",
        "outcome": "settled",
        "target_yes": "1",
        "undecided_ms": start + 1,
        "not_open_ms": end,
        "decided_ms": end,
    }


def resolve(registry, client, clock, key, *, proven=True, **final):
    """Declare a forecast, see its market open afterwards if proven, then record its final reading."""
    registry.declare(declared(market_id=key, as_of_ms=clock.ms))
    if proven:
        clock.ms += 1
        registry.observe(replace(client.get_paper_market(key), event_ticker=key))
    clock.ms += 100
    registry.observe(
        replace(client.get_paper_market(key), event_ticker=key, close_ts_ms=clock.ms, **{**FINAL, **final})
    )
    clock.ms += 100


def holdout(path, payload, revealed=0):
    with closing(sqlite3.connect(path / "ops.sqlite")) as db, db:
        db.execute("DROP TABLE IF EXISTS forecast_holdout_v1")
        db.execute("CREATE TABLE forecast_holdout_v1(singleton,payload,digest,revealed)")
        db.execute(
            "INSERT INTO forecast_holdout_v1 VALUES (1,?,?,?)",
            (payload, hashlib.sha256(payload.encode()).hexdigest(), revealed),
        )


def test_group_before_boundary_and_transitive_family_purge():
    rows = [
        event("A", 10, 20),
        event("B", 20, 49),
        event("C", 31, 51),
        event("D", 53, 66),
        event("E", 15, 22, "D"),
        event("F", 24, 30),
        event("77", 59, 79, "77", "polymarket"),
    ]
    links = [["kalshi:F", "kalshi:related"], ["kalshi:related", "polymarket:77"]]
    split = grouped_split(rows, cutoff_ms=50, embargo_ms=1, links=links)
    assert [r["market_id"] for r in split["train"]] == ["A"]
    assert {r["market_id"] for r in split["test"]} == {"D", "77"}
    assert {r["market_id"] for r in split["purged"]} == {"B", "C", "E", "F"}
    assert grouped_split(rows[::-1], cutoff_ms=50, embargo_ms=1, links=links[::-1]) == split
    assert not {r["group"] for r in split["train"]} & {r["group"] for r in split["test"]}


def test_boundary_timestamps_are_strict():
    rows = [event("A", 10, 44), event("B", 10, 45), event("C", 51, 70), event("D", 50, 70)]
    split = grouped_split(rows, cutoff_ms=50, embargo_ms=5)
    # A ends one millisecond before the embargo. B ends on it. C's source is
    # stamped at the cutoff. D's source is one millisecond earlier.
    assert [r["market_id"] for r in split["train"]] == ["A"]
    assert [r["market_id"] for r in split["test"]] == ["C"]
    assert [r["market_id"] for r in split["purged"]] == ["B", "D"]
    for cutoff, embargo in ((50, 50), (50, -1), (50, True), (50.0, 0), (False, 0)):
        with pytest.raises(ValueError):
            grouped_split(rows, cutoff_ms=cutoff, embargo_ms=embargo)


def test_only_proven_settled_forecasts_with_a_probability_are_scored():
    unscored = [
        {k: v for k, v in event("NONE", 10, 20).items() if k not in {"undecided_ms", "not_open_ms", "decided_ms"}},
        {**event("BEFORE", 10, 20), "undecided_ms": 10},
        {**event("AFTERCLOSE", 10, 20), "undecided_ms": 19},
        {**event("DECIDED", 10, 20), "decided_ms": 10},
        {**event("SHORT", 10, 20), "horizon": "1h"},
        {**event("TARGET", 10, 20), "target_yes": None},
        {**event("NOPROOF", 60, 80), "undecided_ms": None},
        {**event("SKIP", 10, 20), "probability_yes": None, "skip_reason": "insufficient_history"},
        *(
            {**event(status.upper(), 10, 20), "outcome": status, "target_yes": None}
            for status in ("late", "void", "unresolved")
        ),
        {**event("DISPUTED", 60, 80), "outcome": "disputed", "target_yes": None},
    ]
    split = grouped_split([event("OK", 10, 20), *unscored], cutoff_ms=50, embargo_ms=0)
    assert [r["market_id"] for r in split["train"]] == ["OK"]
    assert not split["test"]
    assert len(split["purged"]) == len(unscored)
    # An unscored record still keeps its whole event family out of training.
    family = [event("SIBLING", 10, 20, "H"), {**event("LATER", 60, 80, "H"), "probability_yes": None}]
    assert not grouped_split(family, cutoff_ms=50, embargo_ms=0)["train"]


def test_only_predeclared_non_settlement_ticks_before_cutoff_are_features():
    row = event("A", 10, 20)
    inputs = [
        {"captured_at_ms": n, "market": {"lifecycle": "open", "observed_at_ms": n}, "book": {"observed_at_ms": n}}
        for n in range(1, 21)
    ]
    inputs[1]["market"].update(lifecycle="finalized", result="yes")
    inputs[2]["book"]["observed_at_ms"] = 12
    inputs[3]["market"]["settlement_value"] = "1"
    before = deepcopy(inputs)
    assert [o["captured_at_ms"] for o in past_inputs(row, inputs)] == [1, 5, 6, 7, 8, 9]
    assert inputs == before


def test_unknown_group_and_pending_never_appear_in_training():
    rows = [event("A", 10, 30), event("B", 5, 25), event("C", 61, 100)]
    rows[0]["event_ticker"] = None
    rows[1].update(outcome="pending", outcome_ms=None, target_yes=None)
    split = grouped_split(rows, cutoff_ms=50, embargo_ms=0)
    assert not split["train"]
    assert len(split["purged"]) == 2
    with pytest.raises(ValueError):
        grouped_split(rows + [rows[2]], cutoff_ms=50, embargo_ms=0)


def test_frozen_test_set_no_peeking_refit_or_cohort_drift(tmp_path, fixture):
    _, clock, client, _ = fixture
    registry = ForecastRegistry(tmp_path, clock_ms=clock)
    first = clock.ms
    for i in range(2):
        resolve(registry, client, clock, f"KX-{i}")
    frozen = FrozenSplit(tmp_path)
    cutoff = first + 150
    sealed = frozen.lock(cutoff, embargo_ms=0)
    assert sealed["counts"] == {"train": 1, "held": 1}
    assert "test" not in sealed and "KX-1" not in str(sealed)
    assert sealed == FrozenSplit(tmp_path).lock(cutoff, embargo_ms=0)
    assert registry.rows()[1]["outcome"] == "withheld" and registry.rows()[1]["target_yes"] is None
    for plan in ((first + 50, 0), (cutoff, False), (cutoff + 0.0, 0)):
        with pytest.raises(ValueError):
            frozen.lock(plan[0], embargo_ms=plan[1])
    for digest in ("0" * 64, None, [sealed["sha256"]]):
        with pytest.raises(ValueError):
            frozen.reveal(digest)
    registry.declare(declared(market_id="LATE"))
    result = frozen.reveal(sealed["sha256"])
    assert len(result["test"]) == 1 and result["test"][0]["market_id"] == "KX-1"
    assert result["test"][0]["target_yes"] == "1"
    assert FrozenSplit(tmp_path).reveal(sealed["sha256"]) == result
    assert registry.rows()[1]["target_yes"] == "1"
    with pytest.raises(ValueError):
        frozen.lock(cutoff, embargo_ms=0)


def test_sealed_registry_shows_no_outcome_or_proof_outside_training(tmp_path, fixture):
    _, clock, client, _ = fixture
    registry = ForecastRegistry(tmp_path, clock_ms=clock)
    resolve(registry, client, clock, "TRAIN")
    cutoff = clock.ms
    resolve(registry, client, clock, "TEST")
    resolve(registry, client, clock, "VOID", **VOID)
    resolve(registry, client, clock, "LATE", proven=False)
    registry.declare(declared(market_id="OPEN", as_of_ms=clock.ms))
    clock.ms += 1
    registry.observe(client.get_paper_market("OPEN"))
    before = {row["market_id"]: row for row in registry.rows()}
    assert before["OPEN"]["undecided_ms"] is not None and before["LATE"]["decided_ms"] is not None
    sealed = FrozenSplit(tmp_path).lock(cutoff, embargo_ms=0)
    assert [row["market_id"] for row in sealed["train"]] == ["TRAIN"]
    registry.declare(declared(market_id="AFTER", as_of_ms=clock.ms))
    clock.ms += 1
    registry.observe(client.get_paper_market("AFTER"))
    rows = {row["market_id"]: row for row in registry.rows()}
    assert rows["TRAIN"] == before["TRAIN"]
    for key in ("TEST", "VOID", "LATE", "OPEN", "AFTER"):
        declaration = {k: v for k, v in rows[key].items() if k not in OBSERVED}
        assert rows[key] == {**declaration, **WITHHELD}
        if key in before:
            assert declaration == {k: v for k, v in before[key].items() if k not in OBSERVED}


def test_training_response_is_the_same_whatever_held_forecasts_resolved_to(tmp_path, fixture):
    _, clock, client, _ = fixture
    start = clock.ms
    responses = []
    for name, final in (("yes", {}), ("no", {"result": "no", "settlement_value": Decimal(0)}), ("void", VOID)):
        home = tmp_path / name
        clock.ms = start
        registry = ForecastRegistry(home, clock_ms=clock)
        resolve(registry, client, clock, "TRAIN")
        cutoff = clock.ms
        resolve(registry, client, clock, "TEST")
        resolve(registry, client, clock, "OTHER", proven=name != "void", **final)
        response = FrozenSplit(home).lock(cutoff, embargo_ms=0)
        responses.append({k: v for k, v in response.items() if k != "sha256"})
    assert responses[0] == responses[1] == responses[2]
    assert responses[0]["counts"] == {"train": 1, "held": 2}


def test_sealed_cohort_survives_policy_change_later_readings_and_reload(tmp_path, fixture):
    _, clock, client, _ = fixture
    registry = ForecastRegistry(tmp_path, clock_ms=clock)
    resolve(registry, client, clock, "TRAIN")
    cutoff = clock.ms
    resolve(registry, client, clock, "TEST")
    frozen = FrozenSplit(tmp_path)
    sealed = frozen.lock(cutoff, embargo_ms=0)
    with closing(sqlite3.connect(tmp_path / "ops.sqlite")) as db:
        (stored,) = db.execute("SELECT payload FROM forecast_holdout_v1").fetchone()
    store = OperationalStore(tmp_path / "ops.sqlite")
    with closing(store.connect()), store.transaction() as db:
        group = {"events": ["kalshi:TRAIN", "kalshi:TEST"], "max_loss": {"USD": "1"}, "max_markets": 1}
        family_risk.change(db, {"revision": 0, "limits": [group]})
    # A conflicting later reading disputes the test outcome in the registry.
    clock.ms += 100
    registry.observe(replace(client.get_paper_market("TEST"), event_ticker="TEST", **{**FINAL, **VOID}))
    registry.declare(declared(market_id="NEW", as_of_ms=clock.ms))
    assert FrozenSplit(tmp_path).lock(cutoff, embargo_ms=0) == sealed
    revealed = FrozenSplit(tmp_path).reveal(sealed["sha256"])
    assert {k: v for k, v in revealed.items() if k != "sha256"} == json.loads(stored)
    assert revealed["test"][0]["outcome"] == "settled" and revealed["family_revision"] == 0
    assert {row["market_id"]: row["outcome"] for row in registry.rows()}["TEST"] == "disputed"


def test_damaged_family_policy_or_holdout_record_fails_closed(tmp_path, fixture):
    _, clock, client, _ = fixture
    registry = ForecastRegistry(tmp_path, clock_ms=clock)
    resolve(registry, client, clock, "TRAIN")
    cutoff = clock.ms
    resolve(registry, client, clock, "TEST")
    with closing(sqlite3.connect(tmp_path / "ops.sqlite")) as db, db:
        db.execute("INSERT INTO ledger(kind,payload) VALUES ('event_family_policy_v1','[{}]')")
    with pytest.raises(family_risk.FamilyRefused):
        FrozenSplit(tmp_path).lock(cutoff, embargo_ms=0)
    with closing(sqlite3.connect(tmp_path / "ops.sqlite")) as db:
        assert not db.execute("SELECT 1 FROM sqlite_master WHERE name='forecast_holdout_v1'").fetchone()
    # A payload that matches its digest but is not a sealed cohort.
    for payload in ('{"version":1}', "[]", '{"version":1,"cutoff_ms":1,"embargo_ms":0,"train":[{}]}'):
        holdout(tmp_path, payload)
        with pytest.raises(ValueError):
            registry.rows()
        with pytest.raises(ValueError):
            FrozenSplit(tmp_path).lock(cutoff, embargo_ms=0)
        with pytest.raises(ValueError):
            FrozenSplit(tmp_path).reveal(hashlib.sha256(payload.encode()).hexdigest())


def test_source_before_cutoff_is_not_an_independent_test_prediction():
    spanning = {**event("X", 70, 100), "as_of_ms": 49}
    plan = grouped_split([spanning], cutoff_ms=50, embargo_ms=0)
    assert not plan["train"] and not plan["test"] and len(plan["purged"]) == 1


def post(app, headers, fields):
    body = json.dumps(fields).encode()
    extra = [("Content-Type", "application/json"), ("Content-Length", str(len(body)))]
    return call(app, SPLIT, [*headers, *extra], "POST", body)


def test_http_lock_and_reveal_require_session_csrf_origin_host_and_exact_digest(tmp_path, fixture):
    _, clock, client, _ = fixture
    app = _build_app(tmp_path)
    headers = session(app)
    register = ForecastRegistry(tmp_path, clock_ms=clock)
    cutoff = clock.ms + 201
    for key in ("FIRST", "SECOND"):
        resolve(register, client, clock, key)
    plan = {"cutoff_ms": cutoff, "embargo_ms": 0}
    host, origin, cookie, csrf = headers
    for refused in (
        [host, origin, cookie],
        [host, origin, csrf],
        [host, ("Origin", "http://evil.example"), cookie, csrf],
        [("Host", "evil.example"), origin, cookie, csrf],
    ):
        assert post(app, refused, plan)[0] == 403
    with closing(sqlite3.connect(tmp_path / "ops.sqlite")) as db:
        assert not db.execute("SELECT 1 FROM sqlite_master WHERE name='forecast_holdout_v1'").fetchone()
    result = post(app, headers, plan)
    assert result[0] == 200 and "SECOND" not in str(result[2])
    listed = call(app, "/api/v1/prediction-forecasts", [host, origin, cookie])[2]["forecasts"]
    assert [row["outcome"] for row in listed] == ["settled", "withheld"]
    assert post(app, [host, origin, cookie], {"reveal": result[2]["sha256"]})[0] == 403
    assert post(app, headers, {"reveal": "wrong"})[0] == 409
    assert post(app, headers, {"reveal": result[2]["sha256"], "cutoff_ms": cutoff})[0] == 400
    assert post(app, headers, {"reveal": result[2]["sha256"]})[2]["test"][0]["market_id"] == "SECOND"
    assert post(app, headers, plan)[0] == 409


def test_split_route_fails_closed_with_one_generic_error(tmp_path, fixture):
    _, clock, client, _ = fixture
    app = _build_app(tmp_path)
    headers = session(app)
    registry = ForecastRegistry(tmp_path, clock_ms=clock)
    resolve(registry, client, clock, "TRAIN")
    plan = {"cutoff_ms": clock.ms, "embargo_ms": 0}
    resolve(registry, client, clock, "TEST")
    refusals = []
    with closing(sqlite3.connect(tmp_path / "ops.sqlite", isolation_level=None)) as other:
        other.execute("BEGIN IMMEDIATE")
        refusals.append(post(app, headers, plan))
        other.execute("ROLLBACK")
    with closing(sqlite3.connect(tmp_path / "ops.sqlite")) as db, db:
        db.execute("CREATE TABLE forecast_holdout_v1(unexpected)")
    refusals.append(post(app, headers, plan))
    refusals.append(post(app, headers, {"reveal": "0" * 64}))
    for status, _, body in refusals:
        assert status == 409
        assert body == {
            "error": {"code": "holdout_unavailable", "message": "Check the frozen split or eligible event coverage."}
        }


def test_earlier_sibling_never_trains_when_family_settles_across_split():
    plan = grouped_split([event("EARLY", 10, 22, "G"), event("LATE", 20, 51, "G")], cutoff_ms=50, embargo_ms=1)
    assert not plan["train"]
    assert len(plan["purged"]) == 2


def test_damaged_reveal_flag_cannot_unmask_targets():
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE forecast_holdout_v1(singleton,payload,digest,revealed)")
        db.execute("INSERT INTO forecast_holdout_v1 VALUES (1,?,?,?)", ("{}", hashlib.sha256(b"{}").hexdigest(), "bad"))
        with pytest.raises(ValueError):
            _read(db)
