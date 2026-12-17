"""A frozen forecast cohort excludes overlapping outcomes, related events and settlement features."""

from copy import deepcopy

import pytest

from krellbot.application.forecast_split import FrozenSplit, grouped_split, past_inputs
from krellbot.application.forecasts import ForecastRegistry
from tests import test_prediction_run_recovery as recovery
from tests.test_forecast_registry import declared

fixture = recovery.fixture


def event(key, start, end, group=None, provider="kalshi"):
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
    }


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
    client.final = True
    first = clock.ms
    for i in range(2):
        key = f"KX-{i}"
        registry.declare(declared(market_id=key, as_of_ms=clock.ms))
        clock.ms += 100
        from dataclasses import replace

        registry.observe(replace(client.get_paper_market(key), event_ticker=key, close_ts_ms=clock.ms))
        clock.ms += 100
    frozen = FrozenSplit(tmp_path)
    sealed = frozen.lock(first + 150, embargo_ms=0)
    assert sealed["counts"] == {"train": 1, "test": 1, "purged": 0}
    assert "test" not in sealed and "KX-1" not in str(sealed)
    assert sealed == FrozenSplit(tmp_path).lock(first + 150, embargo_ms=0)
    assert registry.rows()[1]["outcome"] == "withheld" and registry.rows()[1]["target_yes"] is None
    with pytest.raises(ValueError):
        frozen.lock(first + 50, embargo_ms=0)
    with pytest.raises(ValueError):
        frozen.reveal("0" * 64)
    registry.declare(declared(market_id="LATE"))
    result = frozen.reveal(sealed["sha256"])
    assert len(result["test"]) == 1 and result["test"][0]["market_id"] == "KX-1"
    assert result["test"][0]["target_yes"] == "1"
    assert FrozenSplit(tmp_path).reveal(sealed["sha256"]) == result
    with pytest.raises(ValueError):
        frozen.lock(first + 150, embargo_ms=0)


def test_source_before_cutoff_is_not_an_independent_test_prediction():
    spanning = {**event("X", 70, 100), "as_of_ms": 49}
    plan = grouped_split([spanning], cutoff_ms=50, embargo_ms=0)
    assert not plan["train"] and not plan["test"] and len(plan["purged"]) == 1


def test_http_lock_and_reveal_require_csrf_and_exact_frozen_digest(tmp_path, fixture):
    import json

    from tests.test_markets_read_api import call, session
    from tests.test_ns06_api import _build_app

    _, clock, client, _ = fixture
    app = _build_app(tmp_path)
    headers = session(app)
    register = ForecastRegistry(tmp_path, clock_ms=clock)
    cutoff = clock.ms + 150
    client.final = True
    from dataclasses import replace

    for key in ("FIRST", "SECOND"):
        register.declare(declared(market_id=key, as_of_ms=clock.ms))
        clock.ms += 100
        register.observe(replace(client.get_paper_market(key), event_ticker=key, close_ts_ms=clock.ms))
        clock.ms += 100

    def post(h, fields):
        b = json.dumps(fields).encode()
        return call(
            app,
            "/api/v1/prediction-forecasts/split",
            [*h, ("Content-Type", "application/json"), ("Content-Length", str(len(b)))],
            "POST",
            b,
        )

    plan = {"cutoff_ms": cutoff, "embargo_ms": 0}
    assert post(headers[:-1], plan)[0] == 403
    result = post(headers, plan)
    assert result[0] == 200 and "SECOND" not in str(result[2])
    assert post(headers, {"reveal": "wrong"})[0] == 409
    assert post(headers, {"reveal": result[2]["sha256"]})[2]["test"][0]["market_id"] == "SECOND"
    assert post(headers, plan)[0] == 409


def test_earlier_sibling_never_trains_when_family_settles_across_split():
    plan = grouped_split([event("EARLY", 10, 22, "G"), event("LATE", 20, 51, "G")], cutoff_ms=50, embargo_ms=1)
    assert not plan["train"]
    assert len(plan["purged"]) == 2


def test_damaged_reveal_flag_cannot_unmask_targets():
    import hashlib
    import sqlite3
    from contextlib import closing

    from krellbot.application.forecast_split import _read

    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE forecast_holdout_v1(singleton,payload,digest,revealed)")
        db.execute("INSERT INTO forecast_holdout_v1 VALUES (1,?,?,?)", ("{}", hashlib.sha256(b"{}").hexdigest(), "bad"))
        with pytest.raises(ValueError):
            _read(db)
