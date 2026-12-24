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
from krellbot.application.forecasts import ForecastRegistry, note_market
from krellbot.execution import family_risk
from krellbot.storage.database import OperationalStore
from tests import test_prediction_run_recovery as recovery
from tests.test_forecast_registry import declared
from tests.test_markets_read_api import call, session
from tests.test_ns06_api import _build_app

fixture = recovery.fixture
LIST = "/api/v1/prediction-forecasts"
OBSERVE = LIST + "/observe"
SPLIT = LIST + "/split"
FINAL = {"provider_status": "finalized", "lifecycle": "finalized", "result": "yes", "settlement_value": Decimal(1)}
VOID = {"result": "void", "settlement_value": None}
# A record outside training while sealed, and everything a market reading adds.
WITHHELD = dict.fromkeys(("outcome_ms", "target_yes", "undecided_ms", "not_open_ms", "decided_ms"), None)
WITHHELD["outcome"] = "withheld"
OBSERVED = {*WITHHELD, "close_ms", "event_ticker", "events"}
LINK = {"events": ["kalshi:EARLY", "kalshi:LATER"], "max_loss": {"USD": "1"}, "max_markets": 1}
UNREADABLE = {"error": {"code": "forecasts_unavailable", "message": "The local forecast records could not be read."}}
BUSY = {"error": {"code": "holdout_busy", "message": "The local store is busy. Try again shortly."}}
REFUSED = {"error": {"code": "holdout_unavailable", "message": "Check the frozen split or eligible event coverage."}}
NO_LINKS = {
    "error": {
        "code": "family_risk_unknown",
        "message": "The saved event family limits could not be read. Restore them before freezing a split.",
    }
}
# Damage to a sealed home that leaves the holdout record unreadable.
DAMAGED_HOLDOUT = {
    "digest": "UPDATE forecast_holdout_v1 SET digest='0'",
    "shape": "DROP TABLE forecast_holdout_v1; CREATE TABLE forecast_holdout_v1(unexpected)",
}
# ... or a registry record, with or without the holdout.
DAMAGED = {
    **DAMAGED_HOLDOUT,
    "no holdout record": "DELETE FROM forecast_holdout_v1",
    "record not an object": "UPDATE forecast_v1 SET outcome='[]' WHERE market='TEST'",
    "record unreadable": "UPDATE forecast_v1 SET declaration='{' WHERE market='TRAIN'",
    "record not plain JSON": """UPDATE forecast_v1 SET outcome='{"outcome": NaN}' WHERE market='TRAIN'""",
    "record without identity": (
        "UPDATE forecast_v1 SET declaration=json_remove(declaration,'$.provider') WHERE market='TEST'"
    ),
    "registry shape": "DROP TABLE forecast_v1; CREATE TABLE forecast_v1(unexpected)",
    "registry record, no holdout": "DROP TABLE forecast_holdout_v1; UPDATE forecast_v1 SET outcome='[]'",
}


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


def resolve(registry, client, clock, key, *, proven=True, event=None, **final):
    """Declare a forecast, see its market open afterwards if proven, then record its final reading.

    Both readings name ``event``, or the market's own key, unless ``final`` names another.
    """
    event = event or key
    registry.declare(declared(market_id=key, as_of_ms=clock.ms))
    if proven:
        clock.ms += 1
        registry.observe(replace(client.get_paper_market(key), event_ticker=event))
    clock.ms += 100
    registry.observe(
        replace(client.get_paper_market(key), **{"event_ticker": event, "close_ts_ms": clock.ms, **FINAL, **final})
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


def locked_registry(home, client, clock):
    """One training and one test forecast, locked at the cutoff between them."""
    registry = ForecastRegistry(home, clock_ms=clock)
    resolve(registry, client, clock, "TRAIN")
    cutoff = clock.ms
    resolve(registry, client, clock, "TEST")
    return registry, cutoff, FrozenSplit(home).lock(cutoff, embargo_ms=0)


def save_family_limits(home, revision, limits):
    """Save a new revision of the event family limits and return its number."""
    store = OperationalStore(home / "ops.sqlite")
    with closing(store.connect()), store.transaction() as db:
        family_risk.change(db, {"revision": revision, "limits": limits})
        return family_risk.policy(db)[0]


def damage(home, script):
    with closing(sqlite3.connect(home / "ops.sqlite")) as db:
        db.executescript(script)


def has_holdout(home):
    with closing(sqlite3.connect(home / "ops.sqlite")) as db:
        return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='forecast_holdout_v1'").fetchone())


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
    # Only the whole digest opens it: not a prefix, an empty string or another spelling.
    for digest in ("0" * 64, None, [sealed["sha256"]], "", sealed["sha256"][:63], sealed["sha256"].upper()):
        with pytest.raises(ValueError):
            frozen.reveal(digest)
    assert registry.rows()[1]["outcome"] == "withheld"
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
    # A payload that matches its digest but is not a sealed cohort, the last
    # one only for want of its family revision.
    for payload in (
        '{"version":1}',
        "[]",
        '{"version":1,"cutoff_ms":1,"embargo_ms":0,"train":[{}]}',
        '{"cutoff_ms":1,"embargo_ms":0,"purged":[],"test":[],"train":[],"version":1}',
    ):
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


def post(app, headers, fields, path=SPLIT):
    body = json.dumps(fields).encode()
    extra = [("Content-Type", "application/json"), ("Content-Length", str(len(body)))]
    return call(app, path, [*headers, *extra], "POST", body)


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


def test_split_route_answers_a_busy_store_apart_from_a_refusal(tmp_path, fixture):
    _, clock, client, _ = fixture
    app = _build_app(tmp_path)
    headers = session(app)
    registry = ForecastRegistry(tmp_path, clock_ms=clock)
    resolve(registry, client, clock, "TRAIN")
    plan = {"cutoff_ms": clock.ms, "embargo_ms": 0}
    resolve(registry, client, clock, "TEST")

    def while_another_writer_holds_the_store(fields):
        with closing(sqlite3.connect(tmp_path / "ops.sqlite", isolation_level=None)) as other:
            other.execute("BEGIN IMMEDIATE")
            try:
                return post(app, headers, fields)
            finally:
                other.execute("ROLLBACK")

    busy = [while_another_writer_holds_the_store(plan)]
    assert not has_holdout(tmp_path)
    # A damaged store and every other refusal share one permanent error.
    damage(tmp_path, "CREATE TABLE forecast_holdout_v1(unexpected)")
    refusals = [post(app, headers, plan), post(app, headers, {"reveal": "0" * 64})]
    damage(tmp_path, "DROP TABLE forecast_holdout_v1")
    sealed = post(app, headers, plan)[2]
    refusals.append(post(app, headers, {"reveal": "0" * 64}))
    busy.append(while_another_writer_holds_the_store({"reveal": sealed["sha256"]}))
    assert {row["market_id"]: row["outcome"] for row in registry.rows()}["TEST"] == "withheld"
    for status, extra, body in busy:
        assert (status, extra["retry-after"], body) == (409, "1", BUSY)
    for status, _, body in refusals:
        assert (status, body) == (409, REFUSED)
    # A busy reveal opened nothing, and trying again opens the test set.
    assert post(app, headers, {"reveal": sealed["sha256"]})[2]["test"][0]["market_id"] == "TEST"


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


@pytest.mark.parametrize("unlinked_later", [False, True], ids=["linked", "link removed before the lock"])
def test_events_linked_in_any_saved_family_revision_stay_on_one_side(tmp_path, fixture, unlinked_later):
    _, clock, client, _ = fixture
    registry = ForecastRegistry(tmp_path, clock_ms=clock)
    resolve(registry, client, clock, "ALONE")
    resolve(registry, client, clock, "EARLY")
    cutoff = clock.ms
    resolve(registry, client, clock, "LATER")
    revision = save_family_limits(tmp_path, 0, [LINK])
    if unlinked_later:
        # For example, tidying the limits once both markets have settled.
        revision = save_family_limits(tmp_path, revision, [])
    sealed = FrozenSplit(tmp_path).lock(cutoff, embargo_ms=0)
    assert [row["market_id"] for row in sealed["train"]] == ["ALONE"]
    assert sealed["counts"] == {"train": 1, "held": 2}
    revealed = FrozenSplit(tmp_path).reveal(sealed["sha256"])
    assert [row["market_id"] for row in revealed["test"]] == ["LATER"]
    assert [row["market_id"] for row in revealed["purged"]] == ["EARLY"]
    assert revealed["family_revision"] == revision


@pytest.mark.parametrize("payload", ["[{}]", "not json", '[{"events":[]}]'])
def test_damaged_earlier_family_revision_refuses_the_lock(tmp_path, fixture, payload):
    _, clock, client, _ = fixture
    registry = ForecastRegistry(tmp_path, clock_ms=clock)
    resolve(registry, client, clock, "TRAIN")
    cutoff = clock.ms
    resolve(registry, client, clock, "TEST")
    with closing(sqlite3.connect(tmp_path / "ops.sqlite")) as db, db:
        rows = [(payload,), ("[]",)]
        db.executemany("INSERT INTO ledger(kind,payload) VALUES ('event_family_policy_v1',?)", rows)
    with pytest.raises(family_risk.FamilyRefused):
        FrozenSplit(tmp_path).lock(cutoff, embargo_ms=0)
    assert not has_holdout(tmp_path)


@pytest.mark.parametrize("script", DAMAGED_HOLDOUT.values(), ids=DAMAGED_HOLDOUT)
def test_outcome_check_keeps_an_open_reading_while_the_holdout_is_damaged(tmp_path, fixture, monkeypatch, script):
    _, clock, client, _ = fixture
    app = _build_app(tmp_path)
    headers = session(app)
    registry = ForecastRegistry(tmp_path, clock_ms=clock)
    resolve(registry, client, clock, "TRAIN")
    cutoff = clock.ms
    resolve(registry, client, clock, "TEST")
    registry.declare(declared(market_id="OPEN", as_of_ms=clock.ms))
    FrozenSplit(tmp_path).lock(cutoff, embargo_ms=0)
    monkeypatch.setattr("time.time_ns", lambda: clock.ms * 1_000_000)
    monkeypatch.setattr("krellbot.api.predictions.prediction_providers", lambda **kw: {"kalshi": client})

    def check(market):
        return post(app, headers, {"provider": "kalshi", "market_id": market}, OBSERVE)[::2]

    clock.ms += 1
    # Checking a withheld result answers the same as checking a pending forecast.
    assert check("TEST") == check("OPEN") == (200, {"checked": True})
    damage(tmp_path, script)
    clock.ms += 1
    assert check("OPEN") == (200, {"checked": True})
    with closing(sqlite3.connect(tmp_path / "ops.sqlite")) as db:
        (outcome,) = db.execute("SELECT outcome FROM forecast_v1 WHERE market='OPEN'").fetchone()
    assert json.loads(outcome)["undecided_ms"] == clock.ms


@pytest.mark.parametrize("script", DAMAGED.values(), ids=DAMAGED)
def test_forecast_list_answers_a_coded_503_and_no_rows_when_a_record_is_damaged(tmp_path, fixture, script):
    _, clock, client, _ = fixture
    app = _build_app(tmp_path)
    host, origin, cookie, _ = session(app)
    locked_registry(tmp_path, client, clock)
    damage(tmp_path, script)
    status, headers, body = call(app, LIST, [host, origin, cookie])
    assert (status, headers["cache-control"], body) == (503, "no-store", UNREADABLE)


def test_lock_refuses_a_split_without_training_or_test_rows(tmp_path, fixture):
    _, clock, client, _ = fixture
    for name, before, after in (("no training", [], ["TEST"]), ("no test", ["TRAIN"], [])):
        home = tmp_path / name
        registry = ForecastRegistry(home, clock_ms=clock)
        for key in before:
            resolve(registry, client, clock, key)
        cutoff = clock.ms
        for key in after:
            resolve(registry, client, clock, key)
        with pytest.raises(ValueError):
            FrozenSplit(home).lock(cutoff, embargo_ms=0)
        assert not has_holdout(home)
        assert {row["outcome"] for row in registry.rows()} == {"settled"}


def test_a_sibling_closing_or_ending_on_the_embargo_holds_its_whole_group():
    # A and C would train alone. B's outcome was recorded early, but its market
    # closes after the embargo starts. D's outcome is recorded as it starts.
    rows = [
        event("A", 10, 20, "CLOSES"),
        {**event("B", 10, 20, "CLOSES"), "close_ms": 46},
        event("C", 10, 20, "ENDS"),
        event("D", 10, 45, "ENDS"),
        event("E", 10, 44),
    ]
    split = grouped_split(rows, cutoff_ms=50, embargo_ms=5)
    assert [r["market_id"] for r in split["train"]] == ["E"]
    assert [r["market_id"] for r in split["purged"]] == ["A", "B", "C", "D"]


def test_features_exclude_a_settlement_time_and_ticks_from_the_close_on():
    # The market closed before the forecast's source time.
    row = {**event("A", 20, 40), "as_of_ms": 19, "close_ms": 13}
    inputs = [
        {"captured_at_ms": n, "market": {"lifecycle": "open", "observed_at_ms": n}, "book": {"observed_at_ms": n}}
        for n in range(1, 20)
    ]
    inputs[4]["market"]["settled_ts_ms"] = 5
    assert [o["captured_at_ms"] for o in past_inputs(row, inputs)] == [1, 2, 3, 4, 6, 7, 8, 9, 10, 11, 12]


def test_holdout_edited_after_the_lock_is_refused_everywhere(tmp_path, fixture):
    _, clock, client, _ = fixture
    registry, cutoff, sealed = locked_registry(tmp_path, client, clock)
    with closing(sqlite3.connect(tmp_path / "ops.sqlite")) as db, db:
        (payload,) = db.execute("SELECT payload FROM forecast_holdout_v1").fetchone()
        data = json.loads(payload)
        # Move the test row into training and keep the digest of the sealed cohort.
        data["train"], data["test"] = data["train"] + data["test"], []
        edited = json.dumps(data, sort_keys=True, separators=(",", ":"))
        db.execute("UPDATE forecast_holdout_v1 SET payload=?", (edited,))
    with pytest.raises(ValueError):
        registry.rows()
    with pytest.raises(ValueError):
        FrozenSplit(tmp_path).lock(cutoff, embargo_ms=0)
    with pytest.raises(ValueError):
        FrozenSplit(tmp_path).reveal(sealed["sha256"])
    with closing(sqlite3.connect(tmp_path / "ops.sqlite")) as db:
        assert db.execute("SELECT revealed FROM forecast_holdout_v1").fetchone() == (0,)


@pytest.mark.parametrize("moved", ["before its outcome", "after its outcome", "after its outcome, read as open"])
def test_market_moved_to_another_event_stays_with_its_siblings_in_each(tmp_path, fixture, moved):
    _, clock, client, _ = fixture
    registry = ForecastRegistry(tmp_path, clock_ms=clock)
    resolve(registry, client, clock, "ALONE")
    resolve(registry, client, clock, "EARLY", event="OLD")
    cutoff = clock.ms
    if moved == "before its outcome":
        # LATER is read in OLD after registration, and its final reading names NEW.
        resolve(registry, client, clock, "LATER", event="OLD", event_ticker="NEW")
    else:
        # EARLY's settled market is read again once the provider has moved it to NEW.
        final = {} if moved.endswith("open") else {"close_ts_ms": cutoff - 100, **FINAL}
        registry.observe(replace(client.get_paper_market("EARLY"), event_ticker="NEW", **final))
        resolve(registry, client, clock, "LATER", event="NEW")
    sealed = FrozenSplit(tmp_path).lock(cutoff, embargo_ms=0)
    assert [row["market_id"] for row in sealed["train"]] == ["ALONE"]
    revealed = FrozenSplit(tmp_path).reveal(sealed["sha256"])
    assert [row["market_id"] for row in revealed["test"]] == ["LATER"]
    assert [row["market_id"] for row in revealed["purged"]] == ["EARLY"]


@pytest.mark.parametrize("events", ["OLD", None, [None], [""]])
def test_settled_record_whose_events_cannot_be_read_refuses_the_split(events):
    with pytest.raises(ValueError):
        grouped_split([{**event("A", 10, 20), "events": events}], cutoff_ms=50, embargo_ms=0)


def test_a_link_between_two_linked_pairs_keeps_all_four_events_together():
    # The last link joins B's group to D's, whose leader is C, not D.
    links = [["kalshi:A", "kalshi:B"], ["kalshi:C", "kalshi:D"], ["kalshi:D", "kalshi:B"]]
    split = grouped_split([event("A", 60, 80), event("C", 10, 20)], cutoff_ms=50, embargo_ms=0, links=links)
    assert not split["train"]
    assert [r["market_id"] for r in split["test"]] == ["A"]
    assert [r["market_id"] for r in split["purged"]] == ["C"]


@pytest.mark.parametrize("revealed", [2, -1])
def test_reveal_flag_other_than_0_or_1_is_refused_and_unmasks_nothing(tmp_path, fixture, revealed):
    _, clock, client, _ = fixture
    app = _build_app(tmp_path)
    host, origin, cookie, _ = session(app)
    registry, cutoff, sealed = locked_registry(tmp_path, client, clock)
    damage(tmp_path, f"UPDATE forecast_holdout_v1 SET revealed={revealed}")
    with pytest.raises(ValueError):
        registry.rows()
    status, _, body = call(app, LIST, [host, origin, cookie])
    assert (status, body) == (503, UNREADABLE)
    with pytest.raises(ValueError):
        FrozenSplit(tmp_path).lock(cutoff, embargo_ms=0)
    with pytest.raises(ValueError):
        FrozenSplit(tmp_path).reveal(sealed["sha256"])
    with closing(sqlite3.connect(tmp_path / "ops.sqlite")) as db:
        assert db.execute("SELECT revealed FROM forecast_holdout_v1").fetchone() == (revealed,)


@pytest.mark.parametrize(
    "group",
    [{"events": LINK["events"]}, {**LINK, "max_loss": "1", "max_markets": -1}],
    ids=["events only", "unreadable limits"],
)
def test_family_revision_with_old_or_damaged_limits_still_links_its_events(tmp_path, fixture, group):
    _, clock, client, _ = fixture
    registry = ForecastRegistry(tmp_path, clock_ms=clock)
    resolve(registry, client, clock, "ALONE")
    resolve(registry, client, clock, "EARLY")
    cutoff = clock.ms
    resolve(registry, client, clock, "LATER")
    with closing(sqlite3.connect(tmp_path / "ops.sqlite")) as db, db:
        rows = [(json.dumps([group]),), ("[]",)]
        db.executemany("INSERT INTO ledger(kind,payload) VALUES ('event_family_policy_v1',?)", rows)
    sealed = FrozenSplit(tmp_path).lock(cutoff, embargo_ms=0)
    assert [row["market_id"] for row in sealed["train"]] == ["ALONE"]


def test_split_route_names_a_family_revision_whose_links_cannot_be_read(tmp_path, fixture):
    _, clock, client, _ = fixture
    app = _build_app(tmp_path)
    headers = session(app)
    registry = ForecastRegistry(tmp_path, clock_ms=clock)
    resolve(registry, client, clock, "TRAIN")
    plan = {"cutoff_ms": clock.ms, "embargo_ms": 0}
    resolve(registry, client, clock, "TEST")
    with closing(sqlite3.connect(tmp_path / "ops.sqlite")) as db, db:
        rows = [('[{"events":["kalshi:TRAIN","TEST"]}]',), ("[]",)]
        db.executemany("INSERT INTO ledger(kind,payload) VALUES ('event_family_policy_v1',?)", rows)
    status, extra, body = post(app, headers, plan)
    assert (status, extra["cache-control"], body) == (503, "no-store", NO_LINKS)
    assert not has_holdout(tmp_path)


@pytest.mark.parametrize("settled", [False, True], ids=["before its outcome", "after its outcome"])
def test_event_seen_only_by_a_paper_tick_keeps_related_records_together(tmp_path, fixture, settled):
    _, clock, client, _ = fixture
    registry = ForecastRegistry(tmp_path, clock_ms=clock)

    def tick(key, event):
        store = OperationalStore(tmp_path / "ops.sqlite")
        with closing(store.connect()):
            note_market(store, replace(client.get_paper_market(key), event_ticker=event), clock.ms)

    resolve(registry, client, clock, "ALONE")
    resolve(registry, client, clock, "EARLY", event="OLD")
    cutoff = clock.ms
    if settled:
        # Only a paper tick sees EARLY's settled market in NEW.
        tick("EARLY", "NEW")
        resolve(registry, client, clock, "LATER", event="NEW")
    else:
        # Only a paper tick sees LATER in OLD. Its outcome check then reads NEW.
        registry.declare(declared(market_id="LATER", as_of_ms=clock.ms))
        clock.ms += 1
        tick("LATER", "OLD")
        clock.ms += 100
        registry.observe(replace(client.get_paper_market("LATER"), event_ticker="NEW", close_ts_ms=clock.ms, **FINAL))
    sealed = FrozenSplit(tmp_path).lock(cutoff, embargo_ms=0)
    assert [row["market_id"] for row in sealed["train"]] == ["ALONE"]
    revealed = FrozenSplit(tmp_path).reveal(sealed["sha256"])
    assert [row["market_id"] for row in revealed["test"]] == ["LATER"]
    assert [row["market_id"] for row in revealed["purged"]] == ["EARLY"]


@pytest.mark.parametrize(
    "script",
    [
        "UPDATE forecast_v1 SET outcome=json_set(outcome,'$.events','OLD') WHERE horizon='resolution'",
        "UPDATE forecast_v1 SET outcome='[]' WHERE horizon='resolution'",
        "UPDATE forecast_v1 SET outcome='{' WHERE horizon='resolution'",
        """UPDATE forecast_v1 SET declaration=printf('{"declared_ms":%.5000c}','1') WHERE horizon='resolution'""",
        "UPDATE forecast_v1 SET outcome=x'ff' WHERE horizon='resolution'",
    ],
    ids=["events not a list", "record not an object", "record unreadable", "number too long", "blob not UTF-8"],
)
def test_outcome_check_of_a_damaged_record_answers_a_coded_503_and_records_nothing(
    tmp_path, fixture, monkeypatch, script
):
    _, clock, client, _ = fixture
    app = _build_app(tmp_path)
    headers = session(app)
    registry = ForecastRegistry(tmp_path, clock_ms=clock)
    for horizon in ("resolution", "1h"):
        registry.declare(declared(market_id="OPEN", horizon=horizon, as_of_ms=clock.ms))
    # The 1h record is read first and changed before the damaged one refuses, so its change must be rolled back.
    damage(tmp_path, script)
    with closing(sqlite3.connect(tmp_path / "ops.sqlite")) as db:
        stored = db.execute("SELECT horizon,outcome FROM forecast_v1").fetchall()
    monkeypatch.setattr("time.time_ns", lambda: clock.ms * 1_000_000)
    monkeypatch.setattr("krellbot.api.predictions.prediction_providers", lambda **kw: {"kalshi": client})
    clock.ms += 1
    status, extra, body = post(app, headers, {"provider": "kalshi", "market_id": "OPEN"}, OBSERVE)
    assert (status, extra["cache-control"], body) == (503, "no-store", UNREADABLE)
    with closing(sqlite3.connect(tmp_path / "ops.sqlite")) as db:
        assert db.execute("SELECT horizon,outcome FROM forecast_v1").fetchall() == stored


def test_outcome_check_of_a_reading_stamped_after_the_clock_stays_a_bad_request(tmp_path, fixture, monkeypatch):
    _, clock, client, _ = fixture
    app = _build_app(tmp_path)
    headers = session(app)
    ForecastRegistry(tmp_path, clock_ms=clock).declare(declared(market_id="OPEN", as_of_ms=clock.ms))
    with closing(sqlite3.connect(tmp_path / "ops.sqlite")) as db:
        stored = db.execute("SELECT horizon,outcome FROM forecast_v1").fetchall()
    clock.ms += 1
    ahead = replace(client.get_paper_market("OPEN"), observed_at_ms=clock.ms + 1)
    monkeypatch.setattr(client, "get_paper_market", lambda key: ahead)
    monkeypatch.setattr("time.time_ns", lambda: clock.ms * 1_000_000)
    monkeypatch.setattr("krellbot.api.predictions.prediction_providers", lambda **kw: {"kalshi": client})
    status, _, body = post(app, headers, {"provider": "kalshi", "market_id": "OPEN"}, OBSERVE)
    assert (status, body["error"]["code"]) == (400, "invalid_observation")
    with closing(sqlite3.connect(tmp_path / "ops.sqlite")) as db:
        assert db.execute("SELECT horizon,outcome FROM forecast_v1").fetchall() == stored
