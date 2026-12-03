"""Uncertainty of the per-round-trip return, pinned against hand-worked values.

``krellbot.backtest.metrics.round_trip_return_uncertainty`` reads the M29.3
trade list's closed round trips and gives the mean, the sample standard
deviation and the standard error of their ``return_pct``, and a 95% interval
for the mean (normal approximation, z = 1.96) only from 30 round trips on;
below that it says "too few round trips for an interval (N)". A research job
stores it under ``uncertainty`` in the analytics side-car
(``research-analytics/<job_id>.json``), never in the receipt.

Each expected value below is worked out by hand in this file, with the
arithmetic in the comments; the code under test never produces one. Where a
square root is irrational, the expected value is the comment's closed form
evaluated with Decimal here, and also a 12-place literal. Every return is a
synthetic fixture, never market performance.
"""

from __future__ import annotations

import dataclasses
import inspect
import json
import re
from decimal import ROUND_DOWN, Context, Decimal, localcontext
from pathlib import Path

import krellbot.backtest.receipt as receipt_module
from krellbot.api.jobs import receipt_canonical_sha256
from krellbot.application.research import ResearchService, research_analytics
from krellbot.backtest import metrics as metrics_module
from krellbot.backtest.metrics import (
    INTERVAL_MIN_ROUND_TRIPS,
    INTERVAL_Z,
    Metrics,
    ReturnUncertainty,
    round_trip_return_uncertainty,
)
from krellbot.backtest.trades import RoundTrip
from tests.test_backtest_trade_excursions import CASH0, _backtest
from tests.test_ns06_jobs import _bootstrap_session, _build_app, _get_job
from tests.test_research_batch_records_every_member import (
    JOB_FILE_KEYS,
    JOBV1_KEYS,
    PINNED_DETAIL_DIGESTS,
    PINNED_STORED_RESULT_DIGESTS,
)
from tests.test_research_coverage_manifest import (
    PINNED_ENGINE_VERSION,
    PINNED_RECEIPT_DIGESTS,
    _determinism_cases,
    _determinism_inputs,
    _get,
    _job_file,
    _read_headers,
    _run,
)
from tests.test_research_run_identity import RUN_RECORD_KEYS

# Two Decimal evaluations of one closed form may differ in the 28th digit.
CLOSE = Decimal("1E-20")
REPO_ROOT = Path(__file__).resolve().parents[1]
# The view test whose fixtures say they are this module's output, copied verbatim.
FRONTEND_FIXTURE_TEST = REPO_ROOT / "frontend" / "src" / "features" / "research" / "ResearchView.resultLabel.test.tsx"
# The trade-list fixture's three round trips (tests/test_backtest_trade_excursions),
# to the digit: the block the side-car stores for them.
THREE_TRIPS_TEXT = {
    "mean_return_pct": "-6.62255545216895244113534805",
    "stdev_return_pct": "6.782413603520176488429874048",
    "stderr_return_pct": "3.915828319747753607307227339",
}
TWELVE = Decimal("0.000000000001")

UNCERTAINTY_KEYS = {
    "measure",
    "round_trips",
    "mean_return_pct",
    "stdev_return_pct",
    "stdev_kind",
    "stderr_return_pct",
    "min_round_trips_for_interval",
    "interval",
    "interval_note",
}
INTERVAL_KEYS = {"confidence_pct", "z", "method", "low_return_pct", "high_return_pct"}

# Computed on main's code (before this block existed) for the determinism
# fixture of tests/test_research_coverage_manifest (fee 10 bps, slippage 20 bps,
# engine version pinned): each web job's run record, its run id, and its
# analytics side-car without the random ``job_id``. The run record and the
# side-car's other keys must stay byte for byte as they were.
PINNED_RUN_IDS = {
    "full": "c6fa6456434c70de8df9256b1d2c1bdeaaed09dc5b4c680f0b832c013d38ef34",
    "window": "de8c53c7a5775695675a6f2f19110fd531a6121f372f827754a63f6e7163ff4c",
    "messy": "3c09bb9d687928fa30a0dde9c571731e7c08fbe13c7277214ed0ceb250b206a9",
}
PINNED_RUN_RECORD_DIGESTS = {
    "full": "794208ed88a452fc4aec2a222bde4106a87b12de076ec786a98c22025d2656e2",
    "window": "38d470c213da33924610788e39902375e74527549d299120a5c0a964d0107ab9",
    "messy": "06fb0f7d3544e741e31ae52a8ce85b4380215047ea15bf68d66bb09aae0d6dba",
}
PINNED_ANALYTICS_WITHOUT_JOB_ID_DIGESTS = {
    "full": "afa2131cdcb35a095522ab5c79f9f61ef3429e0ca1ff8698f366738170f903ac",
    "window": "712acc6ed8e8eee146107aea37fcbab092c71c56f18ad247ebe662ec65ea76b2",
    "messy": "6e2913d5378b45f679b359750c8c402bb0260465cf13da74d4ea985675cd7b28",
}


def _trip(return_pct: str) -> RoundTrip:
    """A round trip whose only figure that matters here is its return."""
    one = Decimal(1)
    return RoundTrip(
        entry_ts_ms=0,
        exit_ts_ms=3_600_000,
        bars_held=1,
        qty=one,
        entry_price=one,
        exit_price=one,
        entry_fee=Decimal(0),
        exit_fee=Decimal(0),
        fees=Decimal(0),
        exit_kind="signal",
        planned_stop=None,
        stop_fill=None,
        net_pnl=Decimal(0),
        return_pct=Decimal(return_pct),
        mae_price=one,
        mae_pct=Decimal(0),
        mfe_price=one,
        mfe_pct=Decimal(0),
    )


def _trips(*groups: tuple[int, str]) -> list[RoundTrip]:
    return [_trip(value) for count, value in groups for _ in range(count)]


def _near(actual: Decimal | None, expected: Decimal) -> bool:
    assert actual is not None
    return abs(actual - expected) < CLOSE


# ---------------------------------------------------------------------------
# 1. Fewer than 30 round trips: no interval
# ---------------------------------------------------------------------------


def test_four_round_trips_give_mean_spread_and_error_but_no_interval() -> None:
    # Returns, in percent: -0.5, -0.5, -0.5, 7.5.
    # mean = (-0.5 - 0.5 - 0.5 + 7.5) / 4 = 6 / 4 = 1.5
    # deviations from the mean: -2, -2, -2, +6; squares 4, 4, 4, 36; sum 48
    # sample variance = 48 / (4 - 1) = 16, so s = sqrt(16) = 4
    # standard error = s / sqrt(n) = 4 / sqrt(4) = 4 / 2 = 2
    # 4 < 30: no interval, and the note says so with the count.
    u = round_trip_return_uncertainty(_trips((3, "-0.5"), (1, "7.5")))
    assert u.round_trips == 4
    assert u.mean_return_pct == Decimal("1.5")
    assert u.stdev_return_pct == Decimal(4)
    assert u.stderr_return_pct == Decimal(2)
    assert (u.interval_low_pct, u.interval_high_pct) == (None, None)
    assert u.interval_note == "too few round trips for an interval (4)"


def test_twenty_nine_round_trips_still_give_no_interval() -> None:
    # 29 round trips: 14 at 1% and 15 at 3%.
    # mean = (14 * 1 + 15 * 3) / 29 = 59 / 29
    # squared deviations: 14 * (1 - 59/29)^2 + 15 * (3 - 59/29)^2
    #   = 14 * (30/29)^2 + 15 * (28/29)^2 = (12600 + 11760) / 841 = 24360 / 841
    # s = sqrt((24360 / 841) / 28) = sqrt(870 / 841) = sqrt(870) / 29
    # se = s / sqrt(29) = sqrt(870) / 29^1.5 = 0.188869847416 (12 places)
    u = round_trip_return_uncertainty(_trips((14, "1"), (15, "3")))
    assert u.round_trips == 29
    with localcontext(Context(prec=40)):
        mean = Decimal(59) / Decimal(29)
        stdev = Decimal(870).sqrt() / Decimal(29)
        stderr = stdev / Decimal(29).sqrt()
    assert _near(u.mean_return_pct, mean)
    assert _near(u.stdev_return_pct, stdev)
    assert _near(u.stderr_return_pct, stderr)
    assert abs(u.stderr_return_pct - Decimal("0.188869847416")) < TWELVE
    assert (u.interval_low_pct, u.interval_high_pct) == (None, None)
    assert u.interval_note == "too few round trips for an interval (29)"


def test_one_round_trip_has_a_mean_but_no_spread() -> None:
    # One return of 2.25%: the mean is 2.25; a sample standard deviation
    # needs two (it divides by n - 1 = 0), so it and the error stay None.
    u = round_trip_return_uncertainty([_trip("2.25")])
    assert u == ReturnUncertainty(
        round_trips=1,
        mean_return_pct=Decimal("2.25"),
        stdev_return_pct=None,
        stderr_return_pct=None,
        interval_low_pct=None,
        interval_high_pct=None,
        interval_note="too few round trips for an interval (1)",
    )


def test_no_round_trips_have_no_mean() -> None:
    assert round_trip_return_uncertainty([]) == ReturnUncertainty(
        0, None, None, None, None, None, "too few round trips for an interval (0)"
    )


# ---------------------------------------------------------------------------
# 2. From 30 round trips: a 95% interval for the mean
# ---------------------------------------------------------------------------


def test_sixty_four_round_trips_give_the_hand_worked_95_percent_interval() -> None:
    # 64 round trips: 14 at +3.5%, 14 at -2.5%, 36 at +0.5%.
    # mean = (14 * 3.5 - 14 * 2.5 + 36 * 0.5) / 64 = (49 - 35 + 18) / 64 = 32 / 64 = 0.5
    # deviations: +3 (14 of them), -3 (14), 0 (36); squares 9 * 28 = 252
    # sample variance = 252 / (64 - 1) = 252 / 63 = 4, so s = 2
    # standard error = 2 / sqrt(64) = 2 / 8 = 0.25
    # half width = 1.96 * 0.25 = 0.49
    # interval = 0.5 -/+ 0.49 = 0.01 to 0.99
    u = round_trip_return_uncertainty(_trips((14, "3.5"), (14, "-2.5"), (36, "0.5")))
    assert u.round_trips == 64
    assert u.mean_return_pct == Decimal("0.5")
    assert u.stdev_return_pct == Decimal(2)
    assert u.stderr_return_pct == Decimal("0.25")
    assert u.interval_low_pct == Decimal("0.01")
    assert u.interval_high_pct == Decimal("0.99")
    assert u.interval_note is None


def test_thirty_round_trips_are_the_first_to_get_an_interval() -> None:
    # 30 round trips: 15 at 1% and 15 at 3%.
    # mean = (15 + 45) / 30 = 2; deviations -1 and +1, squares sum to 30
    # s = sqrt(30 / 29); se = s / sqrt(30) = 1 / sqrt(29) = 0.185695338177 (12 places)
    # half width = 1.96 / sqrt(29) = 0.363962862827 (12 places)
    # interval = 2 -/+ 0.363962862827... = 1.636037137173 to 2.363962862827
    u = round_trip_return_uncertainty(_trips((15, "1"), (15, "3")))
    assert INTERVAL_MIN_ROUND_TRIPS == 30
    assert u.round_trips == 30
    assert u.mean_return_pct == Decimal(2)
    with localcontext(Context(prec=40)):
        stdev = (Decimal(30) / Decimal(29)).sqrt()
        stderr = Decimal(1) / Decimal(29).sqrt()
        half = Decimal("1.96") * stderr
    assert _near(u.stdev_return_pct, stdev)
    assert _near(u.stderr_return_pct, stderr)
    assert abs(u.stderr_return_pct - Decimal("0.185695338177")) < TWELVE
    assert _near(u.interval_low_pct, Decimal(2) - half)
    assert _near(u.interval_high_pct, Decimal(2) + half)
    assert abs(u.interval_low_pct - Decimal("1.636037137173")) < TWELVE
    assert abs(u.interval_high_pct - Decimal("2.363962862827")) < TWELVE
    assert u.interval_note is None


def test_a_third_is_pinned_to_its_exact_28_digits() -> None:
    # Returns 0%, 0% and 1%. Each step is one Decimal operation rounded to 28
    # significant digits, half to even, as the code takes them:
    #   mean = 1 / 3                      = 0.3333333333333333333333333333
    #   deviations: 0 - mean (twice)      = -0.3333333333333333333333333333
    #               1 - mean              = 0.6666666666666666666666666667
    #   squares: 0.33...33^2 = 0.111...1110888...889 -> 0.1111111111111111111111111111
    #            0.66...67^2 = 0.444...4448888...889 -> 0.4444444444444444444444444445
    #   sum = 0.1111...1111 * 2 + 0.4444...4445   = 0.6666666666666666666666666667
    #   variance = sum / (3 - 1) = 0.33333333333333333333333333335
    #            -> half to even on its 28th digit = 0.3333333333333333333333333334
    #   s = sqrt(0.3333333333333333333333333334) = 0.5773502691896257645091487806
    #     (the closed form sqrt(1/3) = 0.57735026918962576450914878050196... rounds
    #     to ...805; the variance above is a hair over 1/3, so s rounds to ...806)
    #   sqrt(3) = 1.732050807568877293527446342
    #   se = s / sqrt(3)                  = 0.3333333333333333333333333333
    u = round_trip_return_uncertainty(_trips((2, "0"), (1, "1")))
    assert str(u.mean_return_pct) == "0.3333333333333333333333333333"
    assert str(u.stdev_return_pct) == "0.5773502691896257645091487806"
    assert str(u.stderr_return_pct) == "0.3333333333333333333333333333"
    # Within one unit of the 28th digit of the closed forms.
    with localcontext(Context(prec=60)):
        third = Decimal(1) / Decimal(3)
        root_third = third.sqrt()
    assert abs(u.mean_return_pct - third) < Decimal("1E-28")
    assert abs(u.stdev_return_pct - root_third) < Decimal("2E-28")
    assert abs(u.stderr_return_pct - third) < Decimal("1E-28")
    # The side-car carries the same digits as text.
    from krellbot.application.research import _uncertainty_json

    block = _uncertainty_json(u)
    assert (block["mean_return_pct"], block["stdev_return_pct"], block["stderr_return_pct"]) == (
        "0.3333333333333333333333333333",
        "0.5773502691896257645091487806",
        "0.3333333333333333333333333333",
    )


def test_equal_returns_give_a_zero_width_interval_not_a_guess() -> None:
    # 30 trips at 1.2%: every deviation is 0, so s = 0, se = 0 and the
    # interval is 1.2 to 1.2. The sample did not vary; nothing is invented.
    u = round_trip_return_uncertainty(_trips((30, "1.2")))
    assert (u.mean_return_pct, u.stdev_return_pct, u.stderr_return_pct) == (Decimal("1.2"), 0, 0)
    assert (u.interval_low_pct, u.interval_high_pct) == (Decimal("1.2"), Decimal("1.2"))


def test_z_is_1_96_and_the_standard_deviation_divides_by_n_minus_one() -> None:
    assert INTERVAL_Z == Decimal("1.96")
    # Two returns 0 and 2: mean 1, squared deviations 1 + 1 = 2.
    # Sample: sqrt(2 / (2 - 1)) = sqrt(2); a population one would be sqrt(2 / 2) = 1.
    u = round_trip_return_uncertainty([_trip("0"), _trip("2")])
    assert _near(u.stdev_return_pct, Decimal(2).sqrt())
    # se = sqrt(2) / sqrt(2) = 1.
    assert _near(u.stderr_return_pct, Decimal(1))


# ---------------------------------------------------------------------------
# 3. Deterministic Decimal, under a fixed 28-digit context
# ---------------------------------------------------------------------------


def test_the_same_trips_give_the_same_digits_whatever_the_callers_context() -> None:
    trips = _trips((15, "1"), (15, "3"), (3, "-0.7"))
    plain = round_trip_return_uncertainty(trips)
    with localcontext(Context(prec=5, rounding=ROUND_DOWN)):
        coarse = round_trip_return_uncertainty(trips)
    assert coarse == plain
    assert round_trip_return_uncertainty(list(trips)) == plain
    # The square roots are rounded to 28 significant digits, half to even.
    assert len(plain.stderr_return_pct.as_tuple().digits) == 28
    for value in (plain.mean_return_pct, plain.stdev_return_pct, plain.stderr_return_pct):
        assert isinstance(value, Decimal)


def test_the_uncertainty_stays_outside_compute_metrics_and_the_receipt_metrics() -> None:
    assert "uncertainty" not in {f.name for f in dataclasses.fields(Metrics)}
    source = inspect.getsource(metrics_module.compute_metrics)
    assert "round_trip_return_uncertainty" not in source
    assert "uncertainty" not in source


# ---------------------------------------------------------------------------
# 4. The trade list it reads: open trades and missed entries never count
# ---------------------------------------------------------------------------


def test_an_open_position_is_not_a_round_trip_and_is_left_out() -> None:
    # The trade-list fixture closes three round trips and still holds a fourth
    # position at the last bar (tests/test_backtest_trade_excursions).
    _bt, _records, trades = _backtest()
    assert trades is not None and trades.open_trade is not None and len(trades.trips) == 3
    u = round_trip_return_uncertainty(trades.trips)
    assert u.round_trips == 3
    returns = [trip.return_pct for trip in trades.trips]
    with localcontext(Context(prec=28)):
        assert u.mean_return_pct == sum(returns, Decimal(0)) / Decimal(3)
    assert u.interval_note == "too few round trips for an interval (3)"


def test_missed_entries_are_not_round_trips_and_give_no_mean() -> None:
    # A budget too small to buy the smallest quantity: four missed entries, no trade.
    _bt, _records, trades = _backtest(starting_cash=Decimal("0.0000001"))
    assert trades is not None and len(trades.missed_entries) == 4 and trades.trips == ()
    u = round_trip_return_uncertainty(trades.trips)
    assert (u.round_trips, u.mean_return_pct) == (0, None)
    assert u.interval_note == "too few round trips for an interval (0)"


def test_research_analytics_carries_the_uncertainty_block_as_exact_text() -> None:
    bt, records, _trades = _backtest()
    block = research_analytics(
        records,
        stop_prices=[target.stop_price for target in bt.targets],
        bar_ms=3_600_000,
        timeframe="1h",
        starting_cash=CASH0,
        fee_bps=10,
        slippage_bps=20,
        slippage_mult=1.0,
    )
    u = block["uncertainty"]
    assert set(u) == UNCERTAINTY_KEYS
    assert u["measure"] == "round_trip_return_pct"
    assert u["stdev_kind"] == "sample"
    assert u["min_round_trips_for_interval"] == 30
    assert u["round_trips"] == len(block["trades"]) == 3
    # The mean of the side-car's own exact return texts.
    returns = [Decimal(t["return_pct"]) for t in block["trades"]]
    with localcontext(Context(prec=28)):
        assert Decimal(u["mean_return_pct"]) == sum(returns, Decimal(0)) / Decimal(3)
    # Every digit, as the frontend fixture copies it.
    assert {key: u[key] for key in THREE_TRIPS_TEXT} == THREE_TRIPS_TEXT
    for key in ("mean_return_pct", "stdev_return_pct", "stderr_return_pct"):
        assert isinstance(u[key], str) and "E" not in u[key]
    assert u["interval"] is None
    assert u["interval_note"] == "too few round trips for an interval (3)"
    # The receipt-side figures stay where they were.
    assert set(block["risk"]) >= {"trade_count", "win_rate_pct", "profit_factor", "expectancy"}


def test_an_interval_serializes_with_its_z_confidence_and_method() -> None:
    from krellbot.application.research import _uncertainty_json

    u = round_trip_return_uncertainty(_trips((14, "3.5"), (14, "-2.5"), (36, "0.5")))
    block = _uncertainty_json(u)
    assert set(block) == UNCERTAINTY_KEYS
    assert set(block["interval"]) == INTERVAL_KEYS
    assert block["interval"]["confidence_pct"] == 95
    assert block["interval"]["z"] == "1.96"
    assert block["interval"]["method"] == "normal_approximation"
    assert Decimal(block["interval"]["low_return_pct"]) == Decimal("0.01")
    assert Decimal(block["interval"]["high_return_pct"]) == Decimal("0.99")
    assert block["interval_note"] is None
    assert block["round_trips"] == 64
    assert _uncertainty_json(None) is None
    # Round-trips through JSON as plain text, never a float.
    assert json.loads(json.dumps(block)) == block


# ---------------------------------------------------------------------------
# 5. The side-car: uncertainty beside the result, never in it
# ---------------------------------------------------------------------------


def _single(request) -> dict:
    payload = {
        "kind": "research.backtest",
        "correlation_id": "determinism",
        "pack_path": str(request.pack_path),
        "dataset_csv": str(request.dataset_csv),
        "venue": "kraken",
        "fee_bps": 10,
        "slippage_bps": 20,
    }
    if request.from_ms is not None:
        payload.update(from_ms=request.from_ms, to_ms=request.to_ms)
    return payload


def test_a_job_stores_the_uncertainty_in_the_analytics_side_car_and_nothing_else_moves(home: Path, monkeypatch) -> None:
    monkeypatch.setattr(receipt_module, "ENGINE_VERSION", PINNED_ENGINE_VERSION)
    cases = _determinism_cases(home)
    service = ResearchService(home)
    for name, request in cases.items():
        # The service path: receipt and detail digests as on main.
        result = service.run(request)
        assert receipt_canonical_sha256(result.legacy_receipt) == PINNED_RECEIPT_DIGESTS[name], name
        assert receipt_canonical_sha256(result.detail) == PINNED_DETAIL_DIGESTS[name], name
        assert "uncertainty" not in result.legacy_receipt and "uncertainty" not in result.detail

    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    headers = _read_headers(csrf, session)
    job_ids = []
    for name, request in cases.items():
        job_id = _run(app, csrf, session, _single(request))
        job_ids.append(job_id)
        _s, snap = _get_job(app, csrf, session, job_id)
        assert set(snap) == JOBV1_KEYS
        status, stored = _get(app, f"/api/v1/jobs/{job_id}/result", headers)
        assert status == 200 and set(stored) == {"legacy_receipt", "trace"}
        assert receipt_canonical_sha256(stored["legacy_receipt"]) == PINNED_RECEIPT_DIGESTS[name], name
        assert receipt_canonical_sha256(stored) == PINNED_STORED_RESULT_DIGESTS[name], name
        assert "uncertainty" not in json.dumps(stored)

        job_file = _job_file(home, job_id)
        assert set(job_file) == JOB_FILE_KEYS and job_file["result"] == stored
        record = job_file["run"]
        # The run record is byte for byte main's: same keys, same run id.
        assert set(record) == RUN_RECORD_KEYS
        assert record["run_id"] == PINNED_RUN_IDS[name], name
        assert record["receipt_canonical_sha256"] == PINNED_RECEIPT_DIGESTS[name], name
        assert receipt_canonical_sha256(record) == PINNED_RUN_RECORD_DIGESTS[name], name

        status, analytics = _get(app, f"/api/v1/jobs/{job_id}/analytics", headers)
        assert status == 200, analytics
        uncertainty = analytics["uncertainty"]
        assert set(uncertainty) == UNCERTAINTY_KEYS
        assert uncertainty["round_trips"] == len(analytics["trades"])
        assert uncertainty["interval"] is None
        assert uncertainty["interval_note"] == f"too few round trips for an interval ({len(analytics['trades'])})"
        # Every other key of the side-car is exactly what main wrote.
        rest = {key: value for key, value in analytics.items() if key not in ("job_id", "uncertainty")}
        assert receipt_canonical_sha256(rest) == PINNED_ANALYTICS_WITHOUT_JOB_ID_DIGESTS[name], name
        # Stored on disk beside the result, in the side-car outside research-jobs/.
        on_disk = json.loads((home / "research-analytics" / f"{job_id}.json").read_text(encoding="utf-8"))
        assert on_disk["uncertainty"] == uncertainty
    # No new file under research-jobs/: one job record per job, as before.
    assert sorted(p.name for p in (home / "research-jobs").rglob("*.json")) == sorted(f"{j}.json" for j in job_ids)


def test_an_older_side_car_without_uncertainty_still_loads_as_it_was(home: Path, monkeypatch) -> None:
    monkeypatch.setattr(receipt_module, "ENGINE_VERSION", PINNED_ENGINE_VERSION)
    csv_path, _messy, pack_path = _determinism_inputs(home)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    job_id = _run(
        app,
        csrf,
        session,
        {
            "kind": "research.backtest",
            "correlation_id": "older-side-car",
            "pack_path": str(pack_path),
            "dataset_csv": str(csv_path),
            "venue": "kraken",
            "fee_bps": 10,
            "slippage_bps": 20,
        },
    )
    # Rewrite the side-car as M29.3 wrote it, before the uncertainty block.
    path = home / "research-analytics" / f"{job_id}.json"
    older = json.loads(path.read_text(encoding="utf-8"))
    del older["uncertainty"]
    path.write_text(json.dumps(older), encoding="utf-8")
    before = path.read_bytes()

    restarted = _build_app(home)
    csrf2, session2 = _bootstrap_session(restarted)
    status, body = _get(restarted, f"/api/v1/jobs/{job_id}/analytics", _read_headers(csrf2, session2))
    assert status == 200
    # Served as stored: nothing is recomputed or added on read, and the file is untouched.
    assert body == older and "uncertainty" not in body
    assert path.read_bytes() == before


def _frontend_fixture(name: str) -> dict[str, str]:
    """The quoted string fields of ``const <name>: ResearchUncertainty = {...}`` in the view test."""
    source = FRONTEND_FIXTURE_TEST.read_text(encoding="utf-8")
    match = re.search(rf"const {name}: ResearchUncertainty = \{{(.*?)\n\}};", source, re.DOTALL)
    assert match is not None, name
    return dict(re.findall(r'(\w+): "([^"]*)"', match.group(1)))


def test_the_frontend_fixtures_are_this_modules_own_output() -> None:
    # threeTrips: the trade-list fixture's three round trips.
    _bt, _records, trades = _backtest()
    from krellbot.application.research import _uncertainty_json

    three = _uncertainty_json(round_trip_return_uncertainty(trades.trips))
    fixture = _frontend_fixture("threeTrips")
    assert fixture == {**THREE_TRIPS_TEXT, "interval_note": "too few round trips for an interval (3)"}
    assert {key: three[key] for key in fixture} == fixture

    # sixtyFourTrips: the hand-worked 64-trip fixture above.
    sixty_four = _uncertainty_json(round_trip_return_uncertainty(_trips((14, "3.5"), (14, "-2.5"), (36, "0.5"))))
    fixture = _frontend_fixture("sixtyFourTrips")
    flat = {
        **{key: sixty_four[key] for key in ("mean_return_pct", "stdev_return_pct", "stderr_return_pct")},
        **{key: sixty_four["interval"][key] for key in ("z", "method", "low_return_pct", "high_return_pct")},
    }
    assert fixture == flat
