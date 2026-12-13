"""Visible research outputs need only one explanation and independent rerun scores."""

from decimal import Decimal

import pytest

from krellbot.application.research import ResearchService
from tests.test_research_cost_assumptions import ENTRY_CANDLE_STOP_BARS, _request


@pytest.mark.parametrize("fee,slippage", [(10, 20), (0, 0), (35, 5)])
def test_only_the_nominal_result_builds_a_trace_without_changing_costs(home, monkeypatch, fee, slippage):
    service = ResearchService(home)
    request = _request(
        home, ENTRY_CANDLE_STOP_BARS, starting_cash=Decimal("10030.02"), fee_bps=fee, slippage_bps=slippage
    )
    nominal = service.run(request)
    gross = service.cost_rerun(request, fee_bps=0, slippage_bps=0)
    stressed = service.cost_rerun(request, fee_bps=2 * fee, slippage_bps=2 * slippage)
    assert nominal.detail["trace"] == gross.detail["trace"] == stressed.detail["trace"]
    assert nominal.detail["trace"]

    traces = []
    build = service._build_trace

    def count(*args):
        traces.append(len(args[1]))
        return build(*args)

    monkeypatch.setattr(service, "_build_trace", count)
    result = service.run_with_cost_reruns(request)
    assert result.detail == nominal.detail
    assert result.legacy_receipt == nominal.legacy_receipt
    assert result.fills == nominal.fills
    assert result.costs["gross_return_pct"] == gross.costs["net_return_pct"]
    assert result.costs["stressed"]["return_pct"] == stressed.costs["net_return_pct"]
    assert traces == [len(ENTRY_CANDLE_STOP_BARS)]


def test_authorized_get_serializes_published_result_without_deep_copy(home, monkeypatch):
    from krellbot.api.jobs import _InternalJob
    from tests.test_ns06_jobs import _bootstrap_session, _build_app, _submit_job
    from tests.test_research_run_identity import (
        _get,
        _job_file,
        _pack,
        _read_headers,
        _wait_terminal,
        _write_csv,
        _write_pack,
    )
    from tests.test_research_run_identity import _request as job_request

    request = job_request(_write_pack(home, "pack.json", _pack()), _write_csv(home, "series.csv"))
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    status, job = _submit_job(app, csrf, session, request)
    assert status == 200, job
    job_id = job["id"]
    assert _wait_terminal(app, csrf, session, job_id)["state"] == "succeeded"
    stored = _job_file(home, job_id)["result"]
    snapshots = []
    original = _InternalJob.result_snapshot

    def spy(self):
        snapshots.append(self.job.id)
        return original(self)

    monkeypatch.setattr(_InternalJob, "result_snapshot", spy)
    route = f"/api/v1/jobs/{job_id}/result"
    headers = _read_headers(csrf, session)
    status, first = _get(app, route, headers)
    assert status == 200 and first == stored
    first["trace"].clear()
    assert _get(app, route, headers) == (200, stored)
    assert snapshots == []


def test_cost_scenarios_reread_csv_but_do_not_reparse_or_reevaluate_identical_inputs(home, monkeypatch):
    from pathlib import Path

    from krellbot.application import research
    from krellbot.backtest import engine

    request = _request(home, ENTRY_CANDLE_STOP_BARS, starting_cash=Decimal("10030.02"), fee_bps=10, slippage_bps=20)
    service = ResearchService(home)
    reads = []
    parses = []
    evaluations = []
    original = (Path.read_bytes, research.parse_csv_with_counts, engine.run_series)

    def read(path):
        if path == request.dataset_csv:
            reads.append(path)
        return original[0](path)

    def parse(body):
        parses.append(body)
        return original[1](body)

    def evaluate(pack, bars):
        evaluations.append(pack)
        return original[2](pack, bars)

    monkeypatch.setattr(Path, "read_bytes", read)
    monkeypatch.setattr(research, "parse_csv_with_counts", parse)
    monkeypatch.setattr(engine, "run_series", evaluate)
    first = service.run_with_cost_reruns(request)
    assert first.ok
    assert len(reads) == 3 and len(parses) == len(evaluations) == 1
    second = service.run_with_cost_reruns(request)
    assert second == first
    assert len(reads) == 6 and len(parses) == len(evaluations) == 2


def test_a_mid_run_dataset_change_invalidates_costs_and_cannot_reuse_decisions(home, monkeypatch):
    from krellbot.application.research import PHASE_BACKTEST
    from krellbot.backtest import engine

    request = _request(home, ENTRY_CANDLE_STOP_BARS, starting_cash=Decimal("10030.02"), fee_bps=10, slippage_bps=20)
    evaluations = []
    build = engine.run_series

    def evaluate(pack, bars):
        evaluations.append(len(bars))
        return build(pack, bars)

    def change(phase, _):
        if phase == PHASE_BACKTEST:
            raw = request.dataset_csv.read_bytes()
            request.dataset_csv.write_bytes(b"\n".join(raw.splitlines()[:-1]) + b"\n")

    monkeypatch.setattr(engine, "run_series", evaluate)
    result = ResearchService(home, checkpoint=change).run_with_cost_reruns(request)
    assert result.ok and result.costs["gross_return_pct"] is None and result.costs["stressed"]["return_pct"] is None
    assert evaluations[1] == evaluations[0] - 1


def test_cost_scope_keeps_public_runner_contract_and_ends_on_failure(home, monkeypatch):
    from krellbot.application import research

    service = ResearchService(home)
    request = _request(home, ENTRY_CANDLE_STOP_BARS, starting_cash=Decimal("10030.02"), fee_bps=10, slippage_bps=20)
    original = service.run

    def wrapped(received):
        assert received is request
        assert original(received).ok
        raise RuntimeError("cancelled")

    monkeypatch.setattr(service, "run", wrapped)
    with pytest.raises(RuntimeError, match="cancelled"):
        service.run_with_cost_reruns(request)
    assert research._cost_scope.get() is None
    assert original(request).ok


def test_initial_population_is_preserved_as_a_failed_attempt():
    import json

    from bench.runner import ROOT, summary, verify

    initial = json.loads((ROOT / "bench/history/cad0f36.json").read_bytes())
    control = json.loads((ROOT / "bench/baseline.json").read_bytes())
    assert initial["revision"] == "cad0f3628edc1fb4b65af16da63750559adeaca4"
    assert len(initial["runs"]) == 60 and initial["summary"] == summary(initial["runs"])
    assert initial["summary"]["cold"]["p95_detail_ms"] == 316
    with pytest.raises(ValueError, match="cold detail p95"):
        verify(initial, control)


def test_measured_indexed_workstation_matches_control_and_beats_both_targets():
    import json
    from math import isfinite

    from bench.runner import ROOT, summary, verify

    control = json.loads((ROOT / "bench/baseline.json").read_bytes())
    candidate = json.loads((ROOT / "bench/candidate.json").read_bytes())
    stages = json.loads((ROOT / "bench/stages-smoke.json").read_bytes())["runs"][0]["stages_ms"]
    assert candidate["revision"] == "2f5530cf0b73108e38ff507c97cfc76dd83073fe"
    assert candidate["summary"] == summary(candidate["runs"])
    assert len(candidate["runs"]) == 60
    for run in candidate["runs"]:
        assert run["node"] == candidate["machine"]["node"]
        assert run["browser"] == candidate["machine"]["chromium"]
        assert run["stages_ms"].keys() == stages.keys()
        assert all(type(d) in (int, float) and isfinite(d) and d >= 0 for d in run["stages_ms"].values())
        assert abs(sum(run["stages_ms"].values()) - run["first_summary_ms"]) <= 0.01
        assert 0 < run["first_summary_ms"] <= run["run_ms"]
    verify(candidate, control)
