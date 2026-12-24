"""Separately funded pools share one research window without commingling cash (ADR 0713).

A ``research.portfolio`` request with ``profile: "pools_v1"`` runs up to 16
saved revisions in pools. Each pool is one ledger: its own venue, quote
asset and timeframe, its own starting capital, its packs in declared order.
Every pool is read and checked before any is scored, the study id binds
every pool's run inputs in order, and nothing is converted, summed or moved
between pools. Without the profile, a request is the single ledger it
always was.

Every candle below is synthetic local data, never market data, and every
number is a backtest fixture, never market performance.
"""

import json
import threading
from decimal import Decimal

import pytest

from krellbot.api import jobs as jobs_module
from krellbot.api.jobs import compute_portfolio_run_id
from krellbot.application.research_portfolio import pool_study_inputs
from krellbot.backtest.portfolio import PortfolioBacktester
from krellbot.research.holdout_locks import HoldoutLockKey, read_holdout_locks, record_holdout_lock
from tests.test_ns06_api import asgi_call
from tests.test_ns06_jobs import _cancel_job, _get_job, _submit_job
from tests.test_pack_evidence_binding import _read_headers
from tests.test_research_portfolio_job_records_refusals import (
    A_QTY,
    BARS_A,
    BARS_B,
    CAPITAL,
    DOCUMENT_KEYS,
    LAST_BAR,
    LEFTOVER,
    T0,
    H,
    _csv,
    _get,
    _pack,
    _portfolio,
    _revision,
    _run,
    _session,
    _side_car,
    _wait_terminal,
)

LETTERS = "ABCDEFGHIJKLMNO"


def _spec(home, name, pair, **kwargs):
    return {
        "revision_id": _revision(home, _pack(name, pair, **kwargs)),
        "dataset_csv": str(_csv(home, name + ".csv", BARS_A, step=H * 4 if kwargs else H)),
    }


def _request(home, kraken=9):
    return {
        "kind": "research.portfolio",
        "correlation_id": "pools",
        "profile": "pools_v1",
        "from_ms": T0,
        "to_ms": LAST_BAR + 15 * H,
        "fee_bps": 10,
        "slippage_bps": 0,
        "pools": [
            {
                "starting_capital": CAPITAL,
                "packs": [_spec(home, "pack-" + letter.lower(), letter * 3 + "USD") for letter in LETTERS[:kraken]],
            },
            {
                "starting_capital": "200.20",
                "packs": [_spec(home, "pack-z", "ETH-USDC", venue="coinbase", timeframe="4h")],
            },
        ],
    }


def _models(app, job_id, csrf, session):
    headers = [*_read_headers(csrf, session), ("X-Krellbot-Fill-Models", "1")]
    status, _hdrs, body, _cookies = asgi_call(
        app, method="GET", path=f"/api/v1/jobs/{job_id}/portfolio", headers=headers
    )
    assert status == 200
    return json.loads(body)["fill_models"]


def _holding_runs(monkeypatch, *, hold_call=1):
    """Hold the ``hold_call``-th backtest until released; every call's venue is listed."""

    entered, release = threading.Event(), threading.Event()
    calls: list[str] = []
    real = jobs_module.run_prepared

    def held(prepared):
        calls.append(prepared.venue)
        if len(calls) == hold_call:
            entered.set()
            assert release.wait(20)
        return real(prepared)

    monkeypatch.setattr(jobs_module, "run_prepared", held)
    return entered, release, calls


# ---------------------------------------------------------------------------
# Two venues, two quotes, two intervals: each pool its own ledger
# ---------------------------------------------------------------------------


def test_separate_balances_preserve_each_ledger_all_orders_and_ids_after_restart(home):
    payload = _request(home)
    app, *auth = _session(home)
    job = _run(app, *auth, payload)
    stored = _side_car(home, job)
    app, *auth = _session(home)
    status, body = _get(app, f"/api/v1/jobs/{job}/portfolio", *auth)
    assert status == 200 and body["label"] == "development" and str(home) not in json.dumps(body)
    p = body["portfolio"]
    assert p["profile"] == "pools_v1" and p["pool_sizes"] == [9, 1]
    assert p["starting_capital"] is p["quote"] is p["equity_summary"] is p["refusal_count"] is None
    assert [row["index"] for row in p["declared_order"]] == list(range(10))
    assert set(p["result"]) == {"pools"}
    kraken, coinbase = p["result"]["pools"]
    for doc in (p, kraken, coinbase):
        assert doc["run_id"] == compute_portfolio_run_id(doc["run_inputs"])
    assert p["run_inputs"] == pool_study_inputs([kraken["run_inputs"], coinbase["run_inputs"]])
    assert [(pool["venue"], pool["quote"], pool["timeframe"]) for pool in (kraken, coinbase)] == [
        ("kraken", "USD", "1h"),
        ("coinbase", "USDC", "4h"),
    ]
    # Eight Kraken entries lack the shared USD; Coinbase spends its own USDC untouched.
    assert kraken["refusal_count"] == 8 and coinbase["refusal_count"] == 0
    assert Decimal(kraken["result"]["final_equity"]) == LEFTOVER + A_QTY * 112
    assert Decimal(coinbase["result"]["final_equity"]) == 224
    for index, pool in enumerate((kraken, coinbase)):
        assert "equity_curve" not in pool["result"]
        assert len(stored["result"]["pools"][index]["result"]["equity_curve"]) == 6
    payload["pools"][1]["starting_capital"] = "100.10"
    other = _side_car(home, _run(app, *auth, payload))
    assert p["run_id"] != other["run_id"]
    assert stored["result"]["pools"][0]["job_id"] == job
    assert {**stored["result"]["pools"][0], "job_id": other["job_id"]} == other["result"]["pools"][0]


def test_each_pool_scores_exactly_as_its_own_portfolio_with_its_protections(home):
    # A capital-relative drawdown lock holds the second entry of the Coinbase pack (bar 7).
    guarded = _pack("pack-z", "ETH-USDC", venue="coinbase", timeframe="4h", pct=10)
    guarded["risk"]["protections"] = {
        "version": 1,
        "drawdown_lock": {"lock_bars": 3, "trades": 1, "max_drawdown_bps": 100},
    }
    closes = ["100", "100", "110", "112", "100", "100", "110", "112", "112"]
    usdc = {
        "starting_capital": "200.20",
        "packs": [
            {
                "revision_id": _revision(home, guarded),
                "dataset_csv": str(_csv(home, "z.csv", [(close,) for close in closes], step=4 * H)),
            }
        ],
    }
    usd = {
        "starting_capital": CAPITAL,
        "packs": [
            {
                "revision_id": _revision(home, _pack("pack-a", "AAAUSD")),
                "dataset_csv": str(_csv(home, "a.csv", BARS_A)),
            },
            {
                "revision_id": _revision(home, _pack("pack-b", "BBBUSD")),
                "dataset_csv": str(_csv(home, "b.csv", BARS_B)),
            },
        ],
    }
    shared = {"kind": "research.portfolio", "from_ms": T0, "to_ms": T0 + 32 * H, "fee_bps": 10, "slippage_bps": 0}
    app, *auth = _session(home)
    study = _side_car(
        home, _run(app, *auth, {**shared, "correlation_id": "s", "profile": "pools_v1", "pools": [usd, usdc]})
    )
    for pool, alone in zip(study["result"]["pools"], (usd, usdc)):
        single = _side_car(home, _run(app, *auth, {**shared, "correlation_id": "one", **alone}))
        # A single ledger's side-car, unchanged; each pool is that document, under this study's job.
        assert set(single) == DOCUMENT_KEYS
        assert {**pool, "job_id": single["job_id"]} == single
    held = study["result"]["pools"][1]
    assert [fill["bar"] for fill in held["result"]["packs"][0]["fills"]] == [3, 5]
    assert held["result"]["bar_count"] == 9 and study["result"]["pools"][0]["result"]["bar_count"] == 6


def _pool(home, name, pair, *, venue="kraken", timeframe="1h", capital=CAPITAL):
    """One pool of one pack over BARS_A, at its timeframe's bar spacing."""

    step = 4 * H if timeframe == "4h" else H
    return {
        "starting_capital": capital,
        "packs": [
            {
                "revision_id": _revision(home, _pack(name, pair, venue=venue, timeframe=timeframe)),
                "dataset_csv": str(_csv(home, name + ".csv", BARS_A, step=step)),
            }
        ],
    }


def _one_difference(home):
    """Four pools; each later pool differs from the first by its interval, its quote or its venue alone."""

    return {
        "kind": "research.portfolio",
        "correlation_id": "one-difference",
        "profile": "pools_v1",
        "from_ms": T0,
        "to_ms": T0 + 20 * H,
        "fee_bps": 10,
        "slippage_bps": 0,
        "pools": [
            _pool(home, "pack-a", "AAAUSD"),
            _pool(home, "pack-b", "BBBUSD", timeframe="4h", capital="500"),
            _pool(home, "pack-c", "CCC-USDT", capital="300"),
            _pool(home, "pack-d", "DDD-USD", venue="coinbase", capital="200.20"),
        ],
    }


def test_pools_that_differ_by_interval_quote_or_venue_alone_each_keep_their_own_ledger(home):
    app, *auth = _session(home)
    job = _run(app, *auth, _one_difference(home))
    pools = _side_car(home, job)["result"]["pools"]
    assert [(pool["venue"], pool["quote"], pool["timeframe"]) for pool in pools] == [
        ("kraken", "USD", "1h"),
        ("kraken", "USD", "4h"),
        ("kraken", "USDT", "1h"),
        ("coinbase", "USD", "1h"),
    ]
    assert [pool["starting_capital"] for pool in pools] == [CAPITAL, "500", "300", "200.2"]
    assert len({pool["run_id"] for pool in pools}) == 4
    # Matching the first pool's interval, quote or venue as well leaves two pools on one balance.
    for index, pair, venue, timeframe, words in (
        (1, "BBBUSD", "kraken", "1h", "Pool 2 runs on kraken in USD on 1h bars, as pool 1 does."),
        (2, "CCCUSD", "kraken", "1h", "Pool 3 runs on kraken in USD on 1h bars, as pool 1 does."),
        (3, "DDDUSD", "kraken", "1h", "Pool 4 runs on kraken in USD on 1h bars, as pool 1 does."),
    ):
        request = _one_difference(home)
        request["pools"][index] = _pool(home, f"pack-same-{index}", pair, venue=venue, timeframe=timeframe)
        status, body = _submit_job(app, *auth, request)
        assert status == 400 and body["code"] == "duplicate_pool" and body["message"].startswith(words), body


def test_sixteen_revisions_run_and_fill_models_name_each_pool_at_its_own_interval(home):
    app, *auth = _session(home)
    job = _run(app, *auth, _request(home, kraken=15))
    stored = _side_car(home, job)
    assert stored["pool_sizes"] == [15, 1] and len(stored["declared_order"]) == 16
    rows = _models(app, job, *auth)
    pools = stored["result"]["pools"]
    assert [row["run_id"] for row in rows] == [pool["run_id"] for pool in pools]
    assert [row["model"]["timeframe"] for row in rows] == ["1h", "4h"]
    assert all(row["model"]["id"] == "next_open" and row["receipt_canonical_sha256"] is None for row in rows)
    restarted, *again = _session(home)
    assert _models(restarted, job, *again) == rows


# ---------------------------------------------------------------------------
# What pools cannot combine is refused before a job exists
# ---------------------------------------------------------------------------


def test_refuses_unknown_fields_overflow_duplicate_pools_and_any_bad_pool_before_a_job_exists(home):
    request = _request(home)
    app, *auth = _session(home)
    a, b = request["pools"]
    extra = {**a["packs"][0], "fill_model": "bar_close"}
    coinbase_pack = b["packs"][0]
    # The third 4h bar is missing.
    gapped = home / "inputs" / "gapped.csv"
    rows = [f"{T0 + bar * 4 * H},100,100,100,100,1" for bar in (0, 1, 3, 4)]
    gapped.write_text("\n".join(["ts_ms,open,high,low,close,volume", *rows]) + "\n", encoding="utf-8")
    for bad, code, words in (
        ({"profile": "pools_v2"}, "invalid_portfolio", 'profile must be "pools_v1"'),
        ({"profile": None}, "invalid_portfolio", 'profile must be "pools_v1"'),
        ({"packs": a["packs"]}, "invalid_portfolio", "Each pool's packs and starting_capital go inside its pool."),
        ({"starting_capital": CAPITAL}, "invalid_portfolio", "This one has a field it does not take."),
        ({"fill_model": "bar_close"}, "invalid_portfolio", "This one has a field it does not take."),
        ({"confirmation": False}, "invalid_portfolio", "This one has a field it does not take."),
        ({"holdout_from_ms": T0, "holdout_to_ms": T0 + H}, "invalid_portfolio", "a field it does not take"),
        ({"pools": []}, "invalid_portfolio", "needs a pools list of 1 to 16 pools"),
        ({"pools": {"0": a}}, "invalid_portfolio", "needs a pools list of 1 to 16 pools"),
        ({"pools": [a, "b"]}, "invalid_portfolio", "Pool 2 must hold its packs and starting_capital"),
        ({"pools": [{**a, "fee_bps": 0}]}, "invalid_portfolio", "Pool 1 must hold its packs and starting_capital"),
        ({"pools": [a, {**b, "fill_model": "bar_close"}]}, "invalid_portfolio", "Pool 2 must hold its packs"),
        (
            {"pools": [a, {**b, "packs": a["packs"][:8]}]},
            "portfolio_too_large",
            "These pools list 17 packs; at most 16 can run in one study. Remove 1.",
        ),
        ({"to_ms": T0 - 1}, "invalid_portfolio", "A portfolio needs its window"),
        ({"pools": [a, {**b, "starting_capital": "0200.20"}]}, "invalid_portfolio", "Pool 2. Starting capital must"),
        ({"pools": [{**a, "packs": [extra]}, b]}, "invalid_portfolio", "Pool 1. Pack 1 has a field"),
        ({"pools": [b, b]}, "duplicate_pool", "Pool 2 runs on coinbase in USDC on 4h bars, as pool 1 does."),
        (
            {"pools": [{**a, "packs": a["packs"][:1]}, {**a, "packs": a["packs"][1:]}]},
            "duplicate_pool",
            "Pool 2 runs on kraken in USD on 1h bars, as pool 1 does.",
        ),
        ({"pools": [{**a, "packs": [*a["packs"], a["packs"][0]]}, b]}, "duplicate_pair", "Pool 1. Pack 10 trades"),
        (
            {"pools": [{**a, "packs": [a["packs"][0], coinbase_pack]}]},
            "mixed_venues",
            "Pool 1. Pack 2 runs on coinbase",
        ),
        (
            {"pools": [a, {**b, "packs": [{**coinbase_pack, "dataset_csv": str(gapped)}]}]},
            "gapped_data",
            "Pool 2. Pack 1: its dataset has gaps.",
        ),
    ):
        status, body = _submit_job(app, *auth, {**request, **bad})
        assert status == 400 and body["code"] == code and words in body["message"], (bad, body)
        assert set(body) == {"schema_version", "code", "message"}
    record_holdout_lock(
        home,
        HoldoutLockKey(strategy_id="pack-z", venue="coinbase", pair="ETH-USDC", tf="4h"),
        holdout_from_ms=T0 + H,
        holdout_to_ms=T0 + 2 * H,
        locked_at="2026-12-01T00:00:00Z",
        job_id="earlier",
        run_id=None,
    )
    status, body = _submit_job(app, *auth, request)
    assert status == 400 and body["code"] == "holdout_overlap" and body["message"].startswith("Pool 2. Pack 1:")
    assert not app.state.krellbot.jobs.list_jobs()


@pytest.mark.parametrize("packs", [[], None, {"0": "pack"}])
def test_a_pool_without_a_packs_list_is_told_the_pool_limit_and_one_ledger_keeps_its_words(home, packs):
    request = _request(home, kraken=1)
    app, *auth = _session(home)
    status, body = _submit_job(
        app, *auth, {**request, "pools": [request["pools"][0], {**request["pools"][1], "packs": packs}]}
    )
    assert (status, body["code"]) == (400, "invalid_portfolio")
    assert body["message"] == (
        "Pool 2. A pool needs a packs list of 1 to 16 saved revisions, each with its dataset, and all pools "
        "together hold at most 16."
    )
    status, body = _submit_job(app, *auth, _portfolio(packs))
    assert (status, body["code"]) == (400, "invalid_portfolio")
    assert body["message"] == "A portfolio needs a packs list of 1 to 8 saved revisions, each with its dataset."


def test_a_misaligned_window_inside_a_pool_names_the_pool_and_counts_packs_within_it(home):
    request = _request(home, kraken=2)
    late = {
        "revision_id": _revision(home, _pack("pack-y", "BTC-USDC", venue="coinbase", timeframe="4h")),
        "dataset_csv": str(_csv(home, "late.csv", BARS_B, start=T0 + 4 * H, step=4 * H)),
    }
    request["pools"][1]["packs"].append(late)
    app, *auth = _session(home)
    status, body = _submit_job(app, *auth, request)
    assert status == 400 and body["code"] == "series_misaligned"
    assert body["message"].startswith("Pool 2. Bar 1 of pack 2 inside the window opens at another time")
    outcome = app.state.krellbot.jobs._run_portfolio({**request, "id": "direct"}, None)
    assert outcome["code"] == "series_misaligned" and outcome["message"] == body["message"]
    assert outcome["portfolio"]["series"] == {
        "pool": 2,
        "pack": 2,
        "bar": 1,
        "ts_ms": T0 + 4 * H,
        "expected_ts_ms": T0,
        "bars": 5,
        "expected_bars": 6,
    }
    assert outcome["portfolio"]["pool_sizes"] == [2, 2]
    assert [entry["index"] for entry in outcome["portfolio"]["declared_order"]] == [0, 1, 2, 3]
    assert not app.state.krellbot.jobs.list_jobs()


def test_without_the_profile_a_request_keeps_its_eight_pack_ledger_and_words(home):
    request = _request(home)
    nine = request["pools"][0]["packs"]
    app, *auth = _session(home)
    status, body = _submit_job(app, *auth, _portfolio(nine))
    assert status == 400 and body == {
        "schema_version": body["schema_version"],
        "code": "portfolio_too_large",
        "message": "This portfolio lists 9 packs; at most 8 can share one ledger. Remove 1.",
    }
    # The same nine packs are one pool of a study.
    assert _side_car(home, _run(app, *auth, {**request, "pools": request["pools"][:1]}))["pool_sizes"] == [9]


# ---------------------------------------------------------------------------
# A study that does not finish keeps no pool's result
# ---------------------------------------------------------------------------


def test_a_holdout_locked_in_the_last_pool_before_the_run_scores_no_pool_and_records_no_reveal(home, monkeypatch):
    request = _request(home)
    entered, release, calls = _holding_runs(monkeypatch)
    app, *auth = _session(home)
    first = _submit_job(app, *auth, _portfolio(request["pools"][0]["packs"][:1]))[1]["id"]
    try:
        assert entered.wait(10)
        # Checked before the job exists: no lock yet, so it queues.
        status, job = _submit_job(app, *auth, request)
        assert status == 200 and job["state"] == "queued"
        key = HoldoutLockKey(strategy_id="pack-z", venue="coinbase", pair="ETH-USDC", tf="4h")
        record_holdout_lock(
            home,
            key,
            holdout_from_ms=T0 + H,
            holdout_to_ms=T0 + 2 * H,
            locked_at="2026-12-01T00:00:00Z",
            job_id="earlier",
            run_id=None,
        )
    finally:
        release.set()
    _wait_terminal(app, *auth, first)
    final = _wait_terminal(app, *auth, job["id"])
    assert final["state"] == "failed" and final["error"]["code"] == "holdout_overlap"
    assert final["error"]["message"].startswith("Pool 2. Pack 1:")
    # Only the earlier job's backtest ran: the first pool was read and checked, never scored.
    assert calls == ["kraken"]
    stored = _side_car(home, job["id"])
    assert stored["status"] == "refused" and stored["result"] is None and stored["run_id"] is None
    assert [entry["pack_id"] for entry in stored["declared_order"]][-1] == "pack-z"
    assert read_holdout_locks(home)[key].reveals == ()
    assert app.state.krellbot.jobs.recorded_holdout_reveals("pack-z") == {}
    assert _models(app, job["id"], *auth) is None


def test_one_refused_pool_among_scored_ones_keeps_no_result(home, monkeypatch):
    real = PortfolioBacktester.run
    runs: list[int] = []

    def second_fails(engine):
        runs.append(len(engine.packs))
        if len(runs) == 2:
            raise ArithmeticError("SECRET engine text")
        return real(engine)

    monkeypatch.setattr(PortfolioBacktester, "run", second_fails)
    app, *auth = _session(home)
    job = _run(app, *auth, _request(home), expect="failed")
    assert runs == [9, 1]
    error = _get_job(app, *auth, job)[1]["error"]
    assert error == {
        "code": "numeric_out_of_range",
        "message": "Pool 2. The portfolio left the supported numeric range, so no result was kept.",
    }
    stored = _side_car(home, job)
    assert stored["status"] == "refused" and stored["result"] is None
    assert stored["run_id"] == compute_portfolio_run_id(stored["run_inputs"])
    assert "SECRET" not in json.dumps(stored)
    status, body = _get(app, f"/api/v1/jobs/{job}/portfolio", *auth)
    assert status == 200 and body["portfolio"]["result"] is None
    assert _models(app, job, *auth) is None


def test_a_cancel_between_pools_keeps_no_result_and_never_starts_the_next(home, monkeypatch):
    entered, release, calls = _holding_runs(monkeypatch)
    app, *auth = _session(home)
    status, job = _submit_job(app, *auth, _request(home))
    assert status == 200, job
    try:
        assert entered.wait(10)
        # Every pack of both pools was read and checked before the first backtest.
        assert _get_job(app, *auth, job["id"])[1]["progress"] == {"done": 10, "total": 12, "unit": "step"}
        assert _cancel_job(app, *auth, job["id"])[1]["state"] == "cancelling"
    finally:
        release.set()
    final = _wait_terminal(app, *auth, job["id"])
    assert final["state"] == "cancelled" and final["result_ref"] is None
    assert calls == ["kraken"]
    stored = _side_car(home, job["id"])
    assert stored["status"] == "cancelled" and stored["result"] is None and stored["profile"] == "pools_v1"


def test_the_time_limit_between_pools_names_the_pool_that_never_started(home, monkeypatch):
    now = [0.0]
    monkeypatch.setattr(jobs_module, "_sweep_clock", lambda: now[0])
    real = jobs_module.run_prepared
    calls: list[str] = []

    def slow(prepared):
        calls.append(prepared.venue)
        now[0] = jobs_module.SWEEP_WALL_TIME_LIMIT_S + 1.0
        return real(prepared)

    monkeypatch.setattr(jobs_module, "run_prepared", slow)
    app, *auth = _session(home)
    job = _run(app, *auth, _request(home), expect="failed")
    assert calls == ["kraken"]
    assert _get_job(app, *auth, job)[1]["error"] == {
        "code": "portfolio_time_limit",
        "message": "Pool 2. The portfolio did not reach its backtest within 15 minutes, so it stopped. "
        "No result was kept.",
    }
    assert _side_car(home, job)["result"] is None


def test_the_time_limit_while_datasets_are_read_names_the_pool_it_reached(home, monkeypatch):
    now = [0.0]
    monkeypatch.setattr(jobs_module, "_sweep_clock", lambda: now[0])
    real = jobs_module._resolve_dataset_id

    def slow_second_pool(home_dir, dataset_id, dataset_csv):
        # Reading pool 2's only dataset takes past the limit, here and in the submit check alike.
        if str(dataset_csv).endswith("pack-z.csv"):
            now[0] += jobs_module.SWEEP_WALL_TIME_LIMIT_S + 1.0
        return real(home_dir, dataset_id, dataset_csv)

    monkeypatch.setattr(jobs_module, "_resolve_dataset_id", slow_second_pool)
    _entered, release, calls = _holding_runs(monkeypatch)
    release.set()
    app, *auth = _session(home)
    job = _run(app, *auth, _request(home), expect="failed")
    assert calls == []
    assert _get_job(app, *auth, job)[1]["error"] == {
        "code": "portfolio_time_limit",
        "message": "Pool 2. The portfolio did not reach its backtest within 15 minutes, so it stopped. "
        "No result was kept.",
    }
    stored = _side_car(home, job)
    assert stored["result"] is None and stored["declared_order"][-1]["pack_id"] == "pack-z"


def test_a_restart_interrupts_a_pooled_study_without_a_result(home, monkeypatch):
    entered, release, _calls = _holding_runs(monkeypatch)
    app, *auth = _session(home)
    status, job = _submit_job(app, *auth, _request(home))
    assert status == 200, job
    try:
        assert entered.wait(10)
        restarted, *again = _session(home)
        status, body = _get(restarted, f"/api/v1/jobs/{job['id']}/portfolio", *again)
        assert status == 200 and body["state"] == "interrupted"
        portfolio = body["portfolio"]
        assert portfolio["status"] == "not_run" and portfolio["result"] is None
        assert portfolio["profile"] == "pools_v1" and portfolio["pool_sizes"] == [9, 1]
    finally:
        release.set()
        _wait_terminal(app, *auth, job["id"])


# ---------------------------------------------------------------------------
# Readers show the whole study or nothing
# ---------------------------------------------------------------------------


def test_a_study_the_readers_would_refuse_is_never_kept_as_a_success(home, monkeypatch):
    real = jobs_module.pool_study_inputs

    def short(pools):
        # The runner's study inputs leave out the last pool's packs; the reader computes them in full.
        inputs = real(pools)
        return {**inputs, "packs": inputs["packs"][:-1]}

    monkeypatch.setattr(jobs_module, "pool_study_inputs", short)
    app, *auth = _session(home)
    job = _run(app, *auth, _request(home, kraken=2), expect="failed")
    assert _get_job(app, *auth, job)[1]["error"]["code"] == "portfolio_not_saved"
    assert _side_car(home, job)["result"] is None
    assert app.state.krellbot.jobs.fill_models_for(job) is None


def test_reject_nested_or_unbound_ledger_in_unreadable_group(home):
    app, *auth = _session(home)
    key = _run(app, *auth, _request(home))
    path = home / "research-portfolios" / f"{key}.json"
    stored = _side_car(home, key)
    first, second = stored["result"]["pools"]
    for invalid in ({}, {"pools": [first, stored]}, {"pools": [first, {**second, "job_id": "other"}]}):
        path.write_text(json.dumps({**stored, "result": invalid}), encoding="utf8")
        assert app.state.krellbot.jobs.portfolio_for(key) is None


def _restamped(document):
    """A pooled side-car whose study inputs, order and id are recomputed from the pools it now lists."""

    pools = document["result"]["pools"]
    inputs = pool_study_inputs([pool["run_inputs"] for pool in pools])
    order = [entry for pool in pools for entry in pool["declared_order"]]
    return {
        **document,
        "pool_sizes": [len(pool["declared_order"]) for pool in pools],
        "declared_order": [{**entry, "index": index} for index, entry in enumerate(order)],
        "run_inputs": inputs,
        "run_id": compute_portfolio_run_id(inputs),
    }


def test_every_reader_refuses_a_pooled_study_that_is_not_whole(home):
    app, *auth = _session(home)
    job = _run(app, *auth, _request(home, kraken=2))
    manager = app.state.krellbot.jobs
    path = home / "research-portfolios" / f"{job}.json"
    stored = _side_car(home, job)
    usd, usdc = stored["result"]["pools"]
    pack = stored["declared_order"][0]["pack_sha256"]
    assert _restamped(stored) == stored
    assert manager.linked_research(strategy_id="pack-a", pack_sha256=pack) == {
        "linked_jobs": [
            {
                "kind": "research.portfolio",
                "job_id": job,
                "state": "succeeded",
                "runs": [{"run_id": stored["run_id"], "matches_pack": True, "state": "succeeded"}],
            }
        ],
        "unverifiable_jobs": 0,
    }
    flattened = {**stored["run_inputs"], "packs": stored["run_inputs"]["packs"][:1]}
    for broken in (
        _restamped({**stored, "result": {"pools": [usdc, usd]}}) | {"declared_order": stored["declared_order"]},
        _restamped({**stored, "result": {"pools": [usdc, usdc]}}),
        {**stored, "result": {"pools": [usd]}},
        {**stored, "result": {"pools": [usd, {**usdc, "profile": "pools_v1"}]}},
        {**stored, "result": {"pools": [usd, {**usdc, "status": "refused"}]}},
        {**stored, "result": {"pools": [usd, usdc], "total_return_pct": "1"}},
        {**stored, "to_ms": stored["to_ms"] + 1},
        {**stored, "result": {"pools": [usd, {**usdc, "from_ms": usdc["from_ms"] + 1}]}},
        {**stored, "refusal_count": 8},
        {**stored, "starting_capital": "10210.2000015"},
        {**stored, "quote": "USD"},
        {**stored, "profile": "pools_v2"},
        {**stored, "pool_sizes": [1, 2]},
        {**stored, "run_inputs": flattened, "run_id": compute_portfolio_run_id(flattened)},
        {
            **stored,
            "declared_order": [{**stored["declared_order"][0], "pack_sha256": "0" * 64}, *stored["declared_order"][1:]],
        },
        {key: value for key, value in stored.items() if key != "profile"},
        {**stored, "status": "refused"},
    ):
        path.write_text(json.dumps(broken), encoding="utf-8")
        assert manager.portfolio_for(job) is None, broken
        assert _get(app, f"/api/v1/jobs/{job}/portfolio", *auth)[1]["code"] == "portfolio_unavailable"
        assert manager.fill_models_for(job) is None
        assert manager.linked_research(strategy_id="pack-a", pack_sha256=pack) == {
            "linked_jobs": [],
            "unverifiable_jobs": 1,
        }
    path.write_text(json.dumps(stored), encoding="utf-8")
    assert manager.portfolio_for(job) is not None and len(manager.fill_models_for(job)) == 2


@pytest.mark.parametrize("key", ["pool_sizes", "result"])
def test_a_single_ledger_side_car_never_carries_pools(home, key):
    app, *auth = _session(home)
    packs = _request(home, kraken=1)["pools"][0]["packs"]
    job = _run(app, *auth, _portfolio(packs))
    stored = _side_car(home, job)
    assert "profile" not in stored and "pool_sizes" not in stored
    broken = {**stored, key: [1] if key == "pool_sizes" else {**stored["result"], "pools": []}}
    (home / "research-portfolios" / f"{job}.json").write_text(json.dumps(broken), encoding="utf-8")
    assert app.state.krellbot.jobs.portfolio_for(job) is None
