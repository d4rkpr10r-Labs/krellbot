"""The model for each independently funded pool reports unknown executable size."""

from tests.test_portfolio_pools import _models, _request, _run, _session, _side_car


def test_each_interval_has_its_own_receipt_bound_assumptions(home):
    app, *auth = _session(home)
    job = _run(app, *auth, _request(home))
    pools = _side_car(home, job)["result"]["pools"]
    rows = _models(app, job, *auth)
    assert [row["run_id"] for row in rows] == [pool["run_id"] for pool in pools]
    assert [row["model"]["timeframe"] for row in rows] == ["1h", "4h"]
    assert all(row["model"]["id"] == "next_open" and row["model"]["size"] == "unknown" for row in rows)
