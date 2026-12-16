"""A protected pack must survive both score-only cost scenarios on its actual CSV."""

import json
from dataclasses import replace

from tests import test_daily_loss_limit_holds_entries as fixture
from tests import test_research_trace_fills as research
from tests.test_spot_protections import RULES, pack


def test_protections_survive_score_only_cost_reruns(home):
    bars = fixture._bars("10", "12", "12", "5", "12", "10", "12", "12")
    path, csv = research._write_inputs(home, [(b.ts_ms, b.open, b.high, b.low, b.close) for b in bars])
    path.write_text(json.dumps(pack(**RULES)))
    request = research.ResearchRequest(
        pack_path=path,
        dataset_csv=csv,
        venue="kraken",
        pair=fixture.PAIR,
        starting_cash=fixture.STARTING_CASH,
        fee_bps=40,
        slippage_bps=10,
        slippage_mult=1.0,
    )
    service = research.ResearchService(home=home)
    result = service.run_with_cost_reruns(request)
    assert result.ok, result.refusal
    assert result.legacy_receipt == service.run(request).legacy_receipt
    row = result.detail["trace"][4]
    assert row["target"]["reason"] == "entry"
    assert {lock["rule"] for lock in row["protections"]["locks"]} == set(RULES)
    gross = service.run(replace(request, fee_bps=0, slippage_bps=0))
    stressed = service.run(replace(request, fee_bps=80, slippage_bps=20))
    assert gross.ok and stressed.ok
    assert result.costs["gross_return_pct"] == gross.costs["net_return_pct"] is not None
    assert result.costs["stressed"]["return_pct"] == stressed.costs["net_return_pct"] is not None
