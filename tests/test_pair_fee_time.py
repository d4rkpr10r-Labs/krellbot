"""Quoted costs and paired fills need a fee observation valid at the study clock."""

from decimal import Decimal

import pytest

from krellbot.application.cross_venue import scan
from krellbot.application.paired_simulation import simulate
from krellbot.predictions.fees import WAIVER_MODEL
from tests import test_prediction_market_workflow as events
from tests.test_cross_venue_candidates import sample
from tests.test_paired_simulation import approve

workstation = events.workstation


@pytest.mark.parametrize("deadline", ["waiver_until_ms", "valid_until_ms"])
@pytest.mark.parametrize("offset", [-1, 0, 1])
@pytest.mark.parametrize("view", ["quote", "pair"])
def test_fee_terms_expire_between_capture_and_use(tmp_path, workstation, deadline, offset, view):
    _, _, venues = workstation
    query, data = sample(tmp_path, venues)
    approve(tmp_path, data)
    terms = data["observations"]["kalshi"]["fees"]
    assert terms["model_version"] == WAIVER_MODEL
    terms[deadline] = data["at_ms"] + 1
    query["at_ms"] = data["at_ms"] = terms[deadline] + offset

    if view == "quote":
        [item] = scan(tmp_path, **query)["candidates"]
        assert item["equivalent"]  # Fee availability is separate from settlement review.
        for side in ("yes", "no"):
            quote = item["quotes"]["kalshi"][side]
            assert quote["ask"] and item["quotes"]["polymarket"][side]["cost"]
            if offset < 0:
                assert (Decimal(quote["fee"]) == 0) == (deadline == "waiver_until_ms")
                assert quote["cost"] is not None
            else:
                assert quote["fee"] is None and quote["cost"] is None
    else:
        report = simulate(tmp_path, **data)
        leg = report["legs"]["kalshi"]
        if offset < 0:
            assert report["matched"] == "5"
            assert (Decimal(leg["fee"]) == 0) == (deadline == "waiver_until_ms")
        else:
            assert leg["status"] == "fees_unknown" and leg["filled"] == "0"
            assert leg["fee"] is None and leg["debit"] is None
            assert report["matched"] == "0" and report["unmatched"] == {"kalshi": "0", "polymarket": "5"}
