"""Independently funded pools need independently bound model declarations."""

from tests.test_portfolio_pools import _request
from tests.test_research_portfolio_job_records_refusals import _run, _session, _side_car
from tests.test_spot_fill_model_receipts import _models


def test_each_interval_has_its_own_receipt_bound_assumptions(home):
    app, *auth = _session(home)
    key = _run(app, *auth, _request(home))
    children = _side_car(home, key)["result"]["pools"]
    rows = _models(app, f"/api/v1/jobs/{key}/portfolio", *auth)
    assert [r["run_id"] for r in rows] == [pool["run_id"] for pool in children]
    assert [r["model"]["timeframe"] for r in rows] == ["1h", "4h"]
    assert all(r["model"]["id"] == "next_open" and r["model"]["size"] == "unknown" for r in rows)
