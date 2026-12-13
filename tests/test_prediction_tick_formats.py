"""Historical tick bytes and current observation evidence must coexist, including recovery."""

import json
import sqlite3
from contextlib import closing

import pytest

from krellbot.application.prediction_runs import PredictionRuns
from krellbot.domain.event_contract import PRODUCTION, EventContractId
from krellbot.predictions.replay import _frame
from tests.test_prediction_divergence import exact, post, request, tape
from tests.test_prediction_record_replay import TICKER


def runs(home, mode, index):
    current = _frame(tape()["observations"][index], EventContractId("kalshi", PRODUCTION, TICKER))
    return PredictionRuns(
        home, {"kalshi": current}, clock_ms=lambda: current.at_ms, wait=lambda _: None, comparison_storage=mode
    )


def tick(service, index):
    return service.command("tick", {"run_id": "example", "request_id": f"request-{9 - index}"})["last_decision"]


def test_sidecar_retrieves_same_history_across_reopen_and_mixed_writes(tmp_path):
    outputs = []
    for sub, formats in (("old", ["inline-v1"] * 3), ("mixed", ["sidecar-v1", "inline-v1", "sidecar-v1"])):
        home = tmp_path / sub
        svc = runs(home, formats[0], 0)
        svc.command("arm", {"pack": exact()["pack"]})
        decisions = [tick(runs(home, mode, i), i) for i, mode in enumerate(formats)]
        outputs.append(decisions)
        assert tick(runs(home, "inline-v1", 2), 0) == decisions[0]
        assert post(home, request())["same"] == 3
        with closing(sqlite3.connect(svc.path)) as db:
            raw = [json.loads(row[0]) for row in db.execute("SELECT decision FROM prediction_ticks ORDER BY rowid")]
            assert ["comparison" in decision for decision in raw] == [mode == "inline-v1" for mode in formats]
            if sub == "mixed":
                assert list(
                    db.execute("SELECT sequence,request_id FROM prediction_tick_observations ORDER BY sequence")
                ) == [(1, "request-9"), (2, "request-7")]
    assert outputs[0] == outputs[1]
    with pytest.raises(ValueError):
        runs(tmp_path, "missing", 0)


@pytest.mark.parametrize(
    "corruption",
    [
        "DELETE FROM prediction_tick_observations",
        "UPDATE prediction_tick_observations SET comparison='{}'",
        "UPDATE prediction_tick_observations SET sequence=4",
        "UPDATE prediction_ticks SET decision=json_set(decision,'$.reason','changed')",
    ],
)
def test_missing_or_changed_sidecar_never_matches(tmp_path, corruption):
    service = runs(tmp_path, "sidecar-v1", 0)
    service.command("arm", {"pack": exact()["pack"]})
    tick(service, 0)
    with closing(sqlite3.connect(service.path)) as db, db:
        db.execute(corruption)
    result = post(tmp_path, request())
    assert result["same"] == 0 and result["first_difference"]["paper"] is None


def test_interrupted_write_never_leaves_unpaired_evidence(tmp_path, monkeypatch):
    service = runs(tmp_path, "sidecar-v1", 0)
    service.command("arm", {"pack": exact()["pack"]})

    def abort(db, run):
        assert db.execute("SELECT COUNT(*) FROM prediction_tick_observations").fetchone()[0] == 1
        raise RuntimeError("interrupted before commit")

    monkeypatch.setattr(service, "_save", abort)
    with pytest.raises(RuntimeError, match="interrupted before commit"):
        tick(service, 0)
    with closing(sqlite3.connect(service.path)) as db:
        assert db.execute("SELECT decision FROM prediction_ticks").fetchone() == (None,)
        if db.execute("SELECT name FROM sqlite_master WHERE name='prediction_tick_observations'").fetchone():
            assert not db.execute("SELECT * FROM prediction_tick_observations").fetchall()
    recovered = tick(runs(tmp_path, "inline-v1", 0), 0)
    assert recovered["reason"] == "interrupted_tick" and "comparison" not in recovered
    assert post(tmp_path, request())["same"] == 0
