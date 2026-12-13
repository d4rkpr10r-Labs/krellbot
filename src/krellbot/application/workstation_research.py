"""Closed, local workstation projections. Nothing here promotes evidence or changes controls."""

from __future__ import annotations

from krellbot.application import (
    experiment_verifier,
    exposure,
    forecast_assessment,
    forecast_scores,
    forecasts,
    global_loss,
    live_gate,
    paper_replay_compare,
    protection_report,
)
from krellbot.execution import family_risk
from krellbot.execution.event_contracts import workstation_states
from krellbot.research import experiment_manifest
from krellbot.storage.database import OperationalStore
from krellbot.storage.read_only import read_sqlite_snapshot


def _only(row, fields):
    return {name: row[name] for name in fields if name in row}


def forecast_report(home):
    registry = forecasts.ForecastRegistry(home)
    fields = ("provider", "market_id", "horizon", "declared_ms", "expires_at_ms", "probability_yes", "outcome")
    rows = [_only(row, fields) for row in registry.rows()]
    return {
        "declarations": rows,
        "count": len(rows),
        "assessment": forecast_assessment.assess(forecast_scores.frozen_scores(home)),
    }


def experiment_report(home, manifest, data=None):
    experiment_manifest.validate(manifest)
    verification = {"status": "unverified"}
    if data is not None:
        comparison = experiment_verifier.verify(home, manifest, data)
        verification = _only(comparison, ("status", "reason", "index", "count", "ledger_sha256", "sequence_sha256"))
    return {
        "manifest_sha256": manifest["manifest_sha256"],
        "verification": verification,
        "input": manifest["input"],
    }


def risk_report(home):
    store = OperationalStore(home / "ops.sqlite")

    def read(db):
        return family_risk.report(db, workstation_states(store, db))

    capital = exposure.paper_exposure(home)
    return {
        "frozen": live_gate.freeze_state(home).engaged,
        "sources": capital["sources"],
        "pools": capital["pools"],
        "loss": global_loss.report(home),
        "protections": protection_report.protection_report(home)["runs"],
        "families": read_sqlite_snapshot(store.path, read, missing=family_risk.report(None, ())),
    }


def diagnosis(home, venue, pair, index=None):
    page = paper_replay_compare.ComparisonPage(index, 1)
    body = paper_replay_compare.project_replay_compare(home, venue=venue, pair=pair, page=page)
    if body is None:
        return {"status": "unavailable", "unavailable": {"code": "no_paper_run"}}
    result = _only(body, ("venue", "pair", "status", "unavailable", "timeframe", "counts", "bar_count", "comparison"))
    fields = ("bar_ts", "class", "reason_code", "attribution", "fill_comparisons")
    result["bars"] = [_only(row, fields) for row in body["bars"]]
    return result


def event_diagnosis(home, recording, strategy, recording_sha256, comparison, execution=None):
    from krellbot.predictions.replay import replay

    if set(comparison) != {"scenario_sha256"}:
        raise ValueError
    return replay(
        recording, strategy, recording_sha256=recording_sha256, comparison=comparison, execution=execution, home=home
    )
