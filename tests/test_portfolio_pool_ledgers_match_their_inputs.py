"""Each separately funded pool names exactly what its own hashed inputs ran (ADR 0713).

A ``pools_v1`` study is pack evidence only when every pool's ledger repeats
its own run inputs: the same packs in the same order, market, interval,
capital, costs and window, in its declared order and in its result. A pool
that disagrees leaves the whole study unavailable to every reader, and pack
evidence counts it as an unverifiable job, so no pack is ever linked to
another pack's result. Every study the runner writes still reads whole:
single ledgers and pooled studies, scored or not, at any costs it accepts.

Every candle below is synthetic local data, never market data, and every
number is a backtest fixture, never market performance.
"""

import json

import pytest

from krellbot.api.jobs import compute_portfolio_run_id
from krellbot.application.research_portfolio import bound_pools
from krellbot.backtest.portfolio import PortfolioBacktester
from tests.test_ns06_jobs import _cancel_job, _submit_job
from tests.test_portfolio_pools import _holding_runs, _request, _restamped
from tests.test_research_portfolio_job_records_refusals import (
    BARS_A,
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

STEPS = {"1h": H, "4h": 4 * H, "1d": 24 * H}
UNVERIFIABLE = {"linked_jobs": [], "unverifiable_jobs": 1}


def _spec(home, name, pair, *, venue="kraken", timeframe="1h"):
    return {
        "revision_id": _revision(home, _pack(name, pair, venue=venue, timeframe=timeframe)),
        "dataset_csv": str(_csv(home, name + ".csv", BARS_A, step=STEPS[timeframe])),
    }


def _readers(app, auth, job, pack):
    """What each reader makes of the stored study: the served document, the route's code, fill models, pack links."""

    manager = app.state.krellbot.jobs
    return {
        "portfolio": manager.portfolio_for(job),
        "route": _get(app, f"/api/v1/jobs/{job}/portfolio", *auth)[1].get("code"),
        "fill_models": manager.fill_models_for(job),
        "links": manager.linked_research(strategy_id="pack-a", pack_sha256=pack),
    }


def _withheld(readers):
    return (
        readers["portfolio"] is None
        and readers["route"] == "portfolio_unavailable"
        and readers["fill_models"] is None
        and readers["links"] == UNVERIFIABLE
    )


# ---------------------------------------------------------------------------
# A pool that disagrees with its own inputs withholds the whole study
# ---------------------------------------------------------------------------


def _first_pool(stored, **changes):
    """``stored`` with its first pool changed, and the study's sizes, order, inputs and id recomputed to agree."""

    usd, usdc = stored["result"]["pools"]
    return _restamped({**stored, "result": {"pools": [{**usd, **changes}, usdc]}})


def _window(stored, key):
    """The study's and every pool's window moved by an hour at ``key``; each pool's inputs keep theirs."""

    moved = {key: stored[key] + H}
    return {**stored, **moved, "result": {"pools": [{**pool, **moved} for pool in stored["result"]["pools"]]}}


def _forgeries(stored):
    usd = stored["result"]["pools"][0]
    result, (a, b) = usd["result"], usd["declared_order"]
    a_out, b_out = result["packs"]
    # The first pool's inputs, and so the study's, with one pack left out, every id recomputed.
    short = {**usd["run_inputs"], "packs": usd["run_inputs"]["packs"][:1]}

    def outcome(**changes):
        return {**result, "packs": [{**a_out, **changes}, b_out]}

    def entry(**changes):
        return [{**a, **changes}, b]

    return {
        "pool venue": _first_pool(stored, venue="coinbase"),
        "pool quote": _first_pool(stored, quote="EUR"),
        "pool interval": _first_pool(stored, timeframe="4h"),
        "pool and result interval": _first_pool(stored, timeframe="4h", result={**result, "timeframe": "4h"}),
        "pool capital": _first_pool(stored, starting_capital="999"),
        "pool fee": _first_pool(stored, fee_bps=999),
        "pool slippage": _first_pool(stored, slippage_bps=7),
        "pool slippage multiplier": _first_pool(stored, slippage_mult=2.0),
        "window start": _window(stored, "from_ms"),
        "window end": _window(stored, "to_ms"),
        "inputs leave out a pack": _first_pool(stored, run_inputs=short, run_id=compute_portfolio_run_id(short)),
        "result interval": _first_pool(stored, result={**result, "timeframe": "4h"}),
        "result capital": _first_pool(stored, result={**result, "starting_capital": "999"}),
        "result capital not a number": _first_pool(stored, result={**result, "starting_capital": "ten"}),
        "result fee": _first_pool(stored, result={**result, "fee_bps": 999}),
        "result slippage": _first_pool(stored, result={**result, "slippage_bps": 7}),
        "result slippage multiplier": _first_pool(stored, result={**result, "slippage_mult": "2"}),
        "result packs swapped": _first_pool(stored, result={**result, "packs": [b_out, a_out]}),
        "result pack position": _first_pool(stored, result=outcome(index=1)),
        "result pack bytes": _first_pool(stored, result=outcome(pack_sha256="0" * 64)),
        "result pack pair": _first_pool(stored, result=outcome(pair="CCCUSD")),
        "result pack renamed": _first_pool(stored, result=outcome(pack_id="pack-x")),
        "result pack version": _first_pool(stored, result=outcome(pack_version="9.9.9")),
        "order swapped": _first_pool(stored, declared_order=[b, a]),
        "order position": _first_pool(stored, declared_order=entry(index=1)),
        "order pack bytes": _first_pool(stored, declared_order=entry(pack_sha256=b["pack_sha256"])),
        "order data": _first_pool(stored, declared_order=entry(data_manifest_sha256="0" * 64)),
        "order venue": _first_pool(stored, declared_order=entry(venue="coinbase")),
        "order pair": _first_pool(stored, declared_order=entry(pair="CCCUSD")),
        "order market": _first_pool(stored, declared_order=entry(market="CCC/USD")),
        "order interval": _first_pool(stored, declared_order=entry(timeframe="4h")),
        "order and pool quote": _first_pool(
            stored, quote="EUR", declared_order=[{**row, "market": row["market"][:-3] + "EUR"} for row in (a, b)]
        ),
    }


def test_a_pool_that_disagrees_with_its_own_inputs_withholds_the_whole_study(home):
    app, *auth = _session(home)
    job = _run(app, *auth, _request(home, kraken=2))
    path = home / "research-portfolios" / f"{job}.json"
    stored = _side_car(home, job)
    pack = stored["declared_order"][0]["pack_sha256"]
    assert stored["declared_order"][0]["pack_id"] == "pack-a"
    assert _restamped(stored) == stored
    still_read = []
    for name, forged in _forgeries(stored).items():
        # Each forgery keeps the study whole: its ids, sizes and order agree with the pools it lists.
        assert forged != stored and _restamped(forged) == forged, name
        path.write_text(json.dumps(forged), encoding="utf-8")
        if not _withheld(_readers(app, auth, job, pack)):
            still_read.append(name)
    assert still_read == []
    path.write_text(json.dumps(stored), encoding="utf-8")
    readers = _readers(app, auth, job, pack)
    assert readers["portfolio"] is not None and len(readers["fill_models"]) == 2
    assert readers["links"]["linked_jobs"][0]["job_id"] == job and readers["links"]["unverifiable_jobs"] == 0


def test_a_study_stripped_of_its_profile_never_reads_as_one_ledger(home):
    app, *auth = _session(home)
    manager = app.state.krellbot.jobs
    job = _run(app, *auth, _request(home, kraken=2))
    path = home / "research-portfolios" / f"{job}.json"
    stored = _side_car(home, job)
    inputs = stored["run_inputs"]
    unrelated = "f" * 64
    # The flattened list alone, rehashed, would credit a pack no pool ran.
    flattened = {**inputs, "packs": [{**inputs["packs"][0], "pack_sha256": unrelated}, *inputs["packs"][1:]]}
    stripped = {key: value for key, value in stored.items() if key not in ("profile", "pool_sizes")}
    for run_inputs in (inputs, flattened):
        document = {
            **stripped,
            "status": "cancelled",
            "result": None,
            "run_inputs": run_inputs,
            "run_id": compute_portfolio_run_id(run_inputs),
        }
        path.write_text(json.dumps(document), encoding="utf-8")
        assert manager.portfolio_for(job) is None
        assert manager.linked_research(strategy_id="other", pack_sha256=unrelated) == UNVERIFIABLE


# ---------------------------------------------------------------------------
# Every study the runner writes still reads whole
# ---------------------------------------------------------------------------


def _spelled_pools(home, costs):
    """Six pools: legacy Kraken codes, dashed and bare pairs, PYUSD and USDT quotes, a daily pool, Coinbase."""

    return {
        "kind": "research.portfolio",
        "correlation_id": "spelled",
        "profile": "pools_v1",
        "from_ms": T0,
        "to_ms": T0 + 5 * STEPS["1d"],
        **costs,
        "pools": [
            {
                "starting_capital": "2500.50",
                "packs": [
                    _spec(home, "pack-a", "XXBTZUSD"),
                    _spec(home, "pack-eth", "ETH-USD"),
                    _spec(home, "pack-sol", "SOLUSD"),
                ],
            },
            {"starting_capital": "1000000000", "packs": [_spec(home, "pack-pyusd", "BTC-PYUSD")]},
            {"starting_capital": "300", "packs": [_spec(home, "pack-usdt", "XBTUSDT")]},
            {"starting_capital": "0.00000001", "packs": [_spec(home, "pack-day", "DOT-USD", timeframe="1d")]},
            {
                "starting_capital": "200.20",
                "packs": [_spec(home, "pack-cb", "ETH-USDC", venue="coinbase", timeframe="4h")],
            },
            {"starting_capital": "10000.00", "packs": [_spec(home, "pack-cbusd", "BTC-USD", venue="coinbase")]},
        ],
    }


COSTS = [
    {},
    {"fee_bps": 0, "slippage_bps": 0, "slippage_mult": 0},
    {"fee_bps": 26, "slippage_bps": 30, "slippage_mult": 2},
    {"slippage_mult": 0.5},
    {"slippage_mult": 1e-07},
    {"fee_bps": 10_000, "slippage_bps": 1, "slippage_mult": 100},
]


def _assert_read_whole(home, job, *, ledgers):
    stored = _side_car(home, job)
    assert bound_pools(stored, compute_portfolio_run_id)
    pack = stored["declared_order"][0]["pack_sha256"]
    for app, *auth in (_session(home), _session(home)):
        readers = _readers(app, auth, job, pack)
        assert readers["portfolio"]["portfolio"]["status"] == "scored"
        assert len(readers["fill_models"]) == ledgers
        assert job in [link["job_id"] for link in readers["links"]["linked_jobs"]]
        assert readers["links"]["unverifiable_jobs"] == 0


@pytest.mark.parametrize("costs", COSTS, ids=lambda costs: json.dumps(costs, sort_keys=True))
def test_every_scored_study_reads_whole_at_any_costs_and_market_spelling(home, costs):
    app, *auth = _session(home)
    pooled = _run(app, *auth, _spelled_pools(home, costs))
    ledgers = _side_car(home, pooled)["result"]["pools"]
    assert [(ledger["venue"], ledger["quote"], ledger["timeframe"]) for ledger in ledgers] == [
        ("kraken", "USD", "1h"),
        ("kraken", "PYUSD", "1h"),
        ("kraken", "USDT", "1h"),
        ("kraken", "USD", "1d"),
        ("coinbase", "USDC", "4h"),
        ("coinbase", "USD", "1h"),
    ]
    _assert_read_whole(home, pooled, ledgers=6)
    # The same packs on one ledger, without the profile, as main has always written it.
    packs = _spelled_pools(home, {})["pools"][0]["packs"]
    single = _run(app, *auth, {**_portfolio(packs, starting_capital="2500.50"), **costs})
    _assert_read_whole(home, single, ledgers=1)


def _engine_fails(monkeypatch, *, on_call):
    real = PortfolioBacktester.run
    calls = []

    def fails(engine):
        calls.append(len(engine.packs))
        if len(calls) == on_call:
            raise ArithmeticError("engine text")
        return real(engine)

    monkeypatch.setattr(PortfolioBacktester, "run", fails)


@pytest.mark.parametrize("pooled", [True, False], ids=["pools", "one ledger"])
def test_every_unscored_study_still_reads_as_before(home, monkeypatch, pooled):
    request = _request(home, kraken=2)
    if not pooled:
        request = _portfolio(request["pools"][0]["packs"])
    app, *auth = _session(home)
    entered, release, _calls = _holding_runs(monkeypatch)
    cancelled = _submit_job(app, *auth, request)[1]["id"]
    try:
        assert entered.wait(10)
        assert app.state.krellbot.jobs.portfolio_for(cancelled)["portfolio"]["status"] == "not_run"
        assert _cancel_job(app, *auth, cancelled)[1]["state"] == "cancelling"
    finally:
        release.set()
    assert _wait_terminal(app, *auth, cancelled)["state"] == "cancelled"
    _engine_fails(monkeypatch, on_call=2 if pooled else 1)
    refused = _run(app, *auth, request, expect="failed")
    entered, release, _calls = _holding_runs(monkeypatch)
    interrupted = _submit_job(app, *auth, request)[1]["id"]
    try:
        assert entered.wait(10)
        manager = _session(home)[0].state.krellbot.jobs
        expected = {cancelled: "cancelled", refused: "refused", interrupted: "not_run"}
        for job, status in expected.items():
            stored = _side_car(home, job)
            assert stored["status"] == status and stored["result"] is None
            assert ("profile" in stored) is pooled and bound_pools(stored, compute_portfolio_run_id)
            assert manager.portfolio_for(job)["portfolio"]["status"] == status
        assert manager.portfolio_for(interrupted)["state"] == "interrupted"
        # Jobs whose inputs resolved link the pack; the interrupted one never resolved, as before.
        pack = _side_car(home, refused)["declared_order"][0]["pack_sha256"]
        links = manager.linked_research(strategy_id="pack-a", pack_sha256=pack)
        assert sorted(link["job_id"] for link in links["linked_jobs"]) == sorted([cancelled, refused])
        assert links["unverifiable_jobs"] == 1
    finally:
        release.set()
        _wait_terminal(app, *auth, interrupted)
