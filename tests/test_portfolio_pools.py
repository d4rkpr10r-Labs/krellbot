"""Independent quote ledgers can share a research window without commingling cash."""

import json
from decimal import Decimal

from krellbot.api.jobs import compute_portfolio_run_id
from krellbot.research.holdout_locks import HoldoutLockKey, record_holdout_lock
from tests.test_ns06_jobs import _submit_job
from tests.test_research_portfolio_job_records_refusals import (
    A_QTY,
    BARS_A,
    CAPITAL,
    LAST_BAR,
    LEFTOVER,
    T0,
    H,
    _csv,
    _get,
    _pack,
    _revision,
    _run,
    _session,
    _side_car,
)


def _request(home):
    def spec(name, pair, **kwargs):
        return {
            "revision_id": _revision(home, _pack(name, pair, **kwargs)),
            "dataset_csv": str(_csv(home, name + ".csv", BARS_A, step=H * 4 if kwargs else H)),
        }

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
                "packs": [spec("pack-" + letter.lower(), letter * 3 + "USD") for letter in "ABCDEFGHI"],
            },
            {"starting_capital": "200.20", "packs": [spec("pack-j", "ETH-USDC", venue="coinbase", timeframe="4h")]},
        ],
    }


def test_separate_balances_preserve_each_ledger_all_orders_and_ids_after_restart(home):
    payload = _request(home)
    app, *auth = _session(home)
    job = _run(app, *auth, payload)
    stored = _side_car(home, job)
    app, *auth = _session(home)
    status, body = _get(app, f"/api/v1/jobs/{job}/portfolio", *auth)
    assert status == 200 and body["label"] == "development" and str(home) not in json.dumps(body)
    p = body["portfolio"]
    assert p["profile"] == "pools_v1" and p["starting_capital"] is p["quote"] is p["equity_summary"] is None
    assert [row["index"] for row in p["declared_order"]] == list(range(10))
    assert set(p["result"]) == {"pools"}
    kraken, coinbase = p["result"]["pools"]
    for doc in (p, kraken, coinbase):
        assert doc["run_id"] == compute_portfolio_run_id(doc["run_inputs"])
    assert [(pool["venue"], pool["quote"], pool["timeframe"]) for pool in (kraken, coinbase)] == [
        ("kraken", "USD", "1h"),
        ("coinbase", "USDC", "4h"),
    ]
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


def test_rejects_ambiguous_pool_shape_overflow_duplicate_reserves_and_any_locked_dataset(home):
    request = _request(home)
    app, *auth = _session(home)
    a, _b = request["pools"]
    for bad in (
        {"profile": "pools_v2"},
        {"packs": a["packs"]},
        {"pools": [{**a, "fee_bps": 0}]},
        {"pools": [a, a]},
        {"pools": [{**a, "packs": a["packs"][:1]}, {**a, "packs": a["packs"][1:]}]},
    ):
        status, _ = _submit_job(app, *auth, {**request, **bad})
        assert status == 400
    record_holdout_lock(
        home,
        HoldoutLockKey(strategy_id="pack-j", venue="coinbase", pair="ETH-USDC", tf="4h"),
        holdout_from_ms=T0 + H,
        holdout_to_ms=T0 + 2 * H,
        locked_at="2026-12-01T00:00:00Z",
        job_id="earlier",
        run_id=None,
    )
    status, body = _submit_job(app, *auth, request)
    assert status == 400 and body["code"] == "holdout_overlap" and "Pool 2" in body["message"]
    assert not app.state.krellbot.jobs.list_jobs()


def test_reject_nested_or_unbound_ledger_in_unreadable_group(home):
    app, *auth = _session(home)
    key = _run(app, *auth, _request(home))
    path = home / "research-portfolios" / f"{key}.json"
    stored = _side_car(home, key)
    first, second = stored["result"]["pools"]
    for invalid in ({}, {"pools": [first, stored]}, {"pools": [first, {**second, "job_id": "other"}]}):
        path.write_text(json.dumps({**stored, "result": invalid}), encoding="utf8")
        assert app.state.krellbot.jobs.portfolio_for(key) is None
