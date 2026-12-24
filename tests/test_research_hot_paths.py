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


def test_cost_scope_ends_when_the_nominal_run_fails_before_it_starts(home, monkeypatch):
    from krellbot.application import research

    service = ResearchService(home)
    request = _request(home, ENTRY_CANDLE_STOP_BARS, starting_cash=Decimal("10030.02"), fee_bps=10, slippage_bps=20)

    def refuse(_received):
        raise RuntimeError("cancelled before the nominal run")

    monkeypatch.setattr(service, "run", refuse)
    with pytest.raises(RuntimeError, match="cancelled before"):
        service.run_with_cost_reruns(request)
    assert research._cost_scope.get() is None


def test_score_only_reruns_apply_entry_protections_to_their_own_closed_trades(home):
    import json

    from krellbot.application.research import ResearchRequest
    from tests import test_research_trace_fills as trace_fills
    from tests import test_spot_protections as protections

    fixture = protections.fixture
    # 12 to 12.03 gains before fees and loses after 40 bps a side, so only
    # the nominal run locks the entries that follow its first exit.
    bars = fixture._bars("10", "12", "12", "8", "12.03", "12", "12", "12")
    path, csv = trace_fills._write_inputs(home, [(b.ts_ms, b.open, b.high, b.low, b.close) for b in bars])
    rules = {"low_profit_lock": {"lock_bars": 2, "trades": 1, "min_profit_bps": 0}}
    path.write_text(json.dumps(protections.flipping(**rules)), encoding="utf-8")
    request = ResearchRequest(
        pack_path=path,
        dataset_csv=csv,
        venue="kraken",
        pair=fixture.PAIR,
        starting_cash=fixture.STARTING_CASH,
        fee_bps=40,
        slippage_bps=0,
        slippage_mult=1.0,
    )
    service = ResearchService(home)
    result = service.run_with_cost_reruns(request)
    assert result.ok, result.refusal
    stressed = result.costs["stressed"]
    gross_run = service.cost_rerun(request, fee_bps=0, slippage_bps=0)
    stressed_run = service.cost_rerun(request, fee_bps=stressed["fee_bps"], slippage_bps=stressed["slippage_bps"])
    assert result.costs["gross_return_pct"] == gross_run.costs["net_return_pct"]
    assert stressed["return_pct"] == stressed_run.costs["net_return_pct"]

    def statuses(run):
        return [row["protections"]["status"] for row in run.detail["trace"]][4:7]

    assert statuses(result) == ["locked"] * 3
    assert statuses(gross_run) == ["clear"] * 3


def test_a_mid_run_pack_change_scores_cost_reruns_on_the_pack_they_read(home):
    import json

    from krellbot.application.research import PHASE_RECEIPT, _decimal_text
    from tests.test_research_cost_assumptions import ROUND_TRIP_THEN_ENTRY_STOP_BARS

    request = _request(
        home, ROUND_TRIP_THEN_ENTRY_STOP_BARS, starting_cash=Decimal("10030.02"), fee_bps=10, slippage_bps=20
    )
    original = request.pack_path.read_text(encoding="utf-8")
    pack = json.loads(original)
    # A wider stop keeps the last entry open instead of stopping it out.
    changed = json.dumps({**pack, "risk": {**pack["risk"], "stop": {"type": "pct", "pct": 25}}})

    def change(phase, _resolved):
        if phase == PHASE_RECEIPT:
            request.pack_path.write_text(changed, encoding="utf-8")

    result = ResearchService(home, checkpoint=change).run_with_cost_reruns(request)
    assert result.ok
    digest = result.legacy_receipt["data_manifest_sha256"]
    independent = ResearchService(home)

    def score(fee_bps: int, slippage_bps: int) -> str | None:
        return _decimal_text(
            independent.cost_rerun_return_pct(
                request, fee_bps=fee_bps, slippage_bps=slippage_bps, data_manifest_sha256=digest
            )
        )

    stressed = result.costs["stressed"]
    expected = (score(0, 0), score(stressed["fee_bps"], stressed["slippage_bps"]))
    assert (result.costs["gross_return_pct"], stressed["return_pct"]) == expected
    request.pack_path.write_text(original, encoding="utf-8")
    assert score(0, 0) != expected[0]


def test_a_seeded_runner_evaluates_again_unless_pack_and_candle_objects_match():
    from dataclasses import replace

    from krellbot.backtest.engine import Backtester
    from tests.test_research_cost_assumptions import ROUND_TRIP_THEN_ENTRY_STOP_BARS, _candles, _pack

    candles = _candles(ROUND_TRIP_THEN_ENTRY_STOP_BARS)
    pack = _pack()
    nominal = Backtester(pack, candles, Decimal(10000), 10, 20)
    nominal.run()
    wider = {**pack, "risk": {**pack["risk"], "stop": {"type": "pct", "pct": 25}}}
    halved = [replace(c, open=c.open / 2, high=c.high / 2, low=c.low / 2, close=c.close / 2) for c in candles]
    variants = {
        "same pack and candle objects": (dict(pack), list(candles)),
        "other pack": (wider, candles),
        "fewer candles": (pack, candles[:-1]),
        "other candle objects": (pack, halved),
    }
    for name, (variant_pack, variant_candles) in variants.items():
        fresh = Backtester(variant_pack, variant_candles, Decimal(10000), 0, 0)
        expected = fresh.run()
        seeded = Backtester(variant_pack, variant_candles, Decimal(10000), 0, 0)
        seeded._reuse_cost_signals(nominal)
        assert seeded.run() == expected, name
        assert seeded.targets == fresh.targets, name
        assert (fresh.targets == nominal.targets) is (name == "same pack and candle objects"), name


def _reports_flat_targets():
    """A stand-in engine whose public ``targets`` view differs from what its run() traded on."""
    from krellbot.backtest.engine import Backtester
    from krellbot.pack.model import Target

    class ReportsFlatTargets(Backtester):
        @property
        def targets(self):
            return tuple(Target(long=False, stop_price=None, reason="flat") for _ in super().targets)

    return ReportsFlatTargets


def test_a_seeded_runner_takes_the_signals_its_source_traded_on_not_its_targets_view():
    from krellbot.backtest.engine import Backtester
    from tests.test_research_cost_assumptions import ROUND_TRIP_THEN_ENTRY_STOP_BARS, _candles, _pack

    candles = _candles(ROUND_TRIP_THEN_ENTRY_STOP_BARS)
    pack = _pack()
    source = _reports_flat_targets()(pack, candles, Decimal(10000), 10, 20)
    source.run()
    fresh = Backtester(pack, candles, Decimal(10000), 0, 0)
    seeded = Backtester(pack, candles, Decimal(10000), 0, 0)
    seeded._reuse_cost_signals(source)
    assert seeded.run() == fresh.run()
    assert seeded.targets == fresh.targets != source.targets


def test_a_stand_in_engine_evaluates_and_scores_each_cost_scenario_itself(home, monkeypatch):
    from krellbot.application import research
    from krellbot.backtest import engine
    from tests.test_research_cost_assumptions import ROUND_TRIP_THEN_ENTRY_STOP_BARS

    request = _request(
        home, ROUND_TRIP_THEN_ENTRY_STOP_BARS, starting_cash=Decimal("10030.02"), fee_bps=10, slippage_bps=20
    )
    evaluations = []
    build = engine.run_series

    def evaluate(pack, bars):
        evaluations.append(pack)
        return build(pack, bars)

    monkeypatch.setattr(research, "Backtester", _reports_flat_targets())
    monkeypatch.setattr(engine, "run_series", evaluate)
    service = ResearchService(home)
    result = service.run_with_cost_reruns(request)
    assert result.ok
    assert len(evaluations) == 3
    stressed = result.costs["stressed"]
    gross_run = service.cost_rerun(request, fee_bps=0, slippage_bps=0)
    stressed_run = service.cost_rerun(request, fee_bps=stressed["fee_bps"], slippage_bps=stressed["slippage_bps"])
    assert result.costs["gross_return_pct"] == gross_run.costs["net_return_pct"]
    assert stressed["return_pct"] == stressed_run.costs["net_return_pct"]


def test_negotiated_fill_model_rows_never_change_the_published_result(home, monkeypatch):
    import json

    from krellbot.api.jobs import _InternalJob
    from tests.test_ns06_api import asgi_call
    from tests.test_ns06_jobs import _bootstrap_session, _build_app, _submit_job
    from tests.test_research_run_identity import (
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
    route = f"/api/v1/jobs/{job_id}/result"
    snapshots = []
    original = _InternalJob.result_snapshot

    def spy(self):
        snapshots.append(self.job.id)
        return original(self)

    monkeypatch.setattr(_InternalJob, "result_snapshot", spy)

    def get(*extra):
        status, headers, body, _cookies = asgi_call(
            app, method="GET", path=route, headers=[*_read_headers(csrf, session), *extra]
        )
        assert status == 200
        assert {k.lower(): v for k, v in headers}["cache-control"] == "no-store"
        return json.loads(body)

    negotiated = get(("X-Krellbot-Fill-Models", "1"))
    # The response lists the result's own keys in order, then the negotiated rows.
    assert list(negotiated) == [*stored, "fill_models"]
    (row,) = negotiated.pop("fill_models")
    assert row["model"]["id"] == "next_open"
    assert negotiated == stored
    plain = get()
    assert plain == stored and list(plain) == list(stored)
    assert snapshots == []
    assert app.state.krellbot.jobs.result_for(job_id) == stored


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


def test_recorded_indexed_candidate_matches_control_and_passes_both_targets():
    """Checks the stored record only: its revision is not in this repository and the current code is untimed."""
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
