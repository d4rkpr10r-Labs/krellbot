"""Refuse unrevealed forecast relatives and finality hidden in the decision window."""

from contextlib import closing
from copy import deepcopy
from dataclasses import replace

import pytest

from krellbot.application import study_transfer
from krellbot.application.cross_market_study import study
from krellbot.application.forecast_split import FrozenSplit
from krellbot.application.forecasts import ForecastRegistry
from krellbot.execution.family_risk import change, policy
from krellbot.storage.database import OperationalStore
from tests import test_prediction_run_recovery as recovery
from tests.test_btc_events import DECISION, NOW
from tests.test_cross_market_study import case
from tests.test_event_family_risk import limit
from tests.test_forecast_registry import declared

fixture = recovery.fixture


def _freeze(home, fixture, withheld):
    _, clock, client, _ = fixture
    client.final = True
    register = ForecastRegistry(home, clock_ms=clock)
    boundary = clock.ms + 150
    for key, family in (("TRAIN", "OTHER"), ("HELD", withheld)):
        register.declare(declared(market_id=key, as_of_ms=clock.ms))
        clock.ms += 100
        register.observe(replace(client.get_paper_market(key), event_ticker=family, close_ts_ms=clock.ms))
        clock.ms += 100
    return FrozenSplit(home).lock(boundary, embargo_ms=0)["sha256"]


def _link(home, *limits):
    store = OperationalStore(home / "ops.sqlite")
    with closing(store.connect()), store.transaction() as db:
        change(db, {"revision": policy(db)[0], "limits": list(limits)})
        return policy(db)[0]


def test_unrevealed_sibling_is_blocked_on_evaluation_export_and_local_verification(tmp_path, fixture):
    cases = [case()]
    original = study_transfer.export(tmp_path, cases)
    digest = _freeze(tmp_path, fixture, "KXBTC")
    for fn, args in (
        (study, (cases,)),
        (study_transfer.export, (cases,)),
        (study_transfer.verify, (original, cases)),
        (study_transfer.rerun, (original, cases, 0)),
    ):
        with pytest.raises(ValueError):
            fn(tmp_path, *args)
    FrozenSplit(tmp_path).reveal(digest)
    assert study_transfer.verify(tmp_path, original, cases)["status"] == "verified"


@pytest.mark.parametrize("when", ["frozen", "current"])
def test_family_links_apply_transitively_even_after_policy_changes(tmp_path, fixture, when):
    limits = [
        {"events": ["kalshi:UNSEEN", "polymarket:99"], "max_loss": {"USD": "1", "pUSD": "2"}, "max_markets": 2},
        {"events": ["polymarket:99", "kalshi:KXBTC"], "max_loss": {"USD": "1", "pUSD": "2"}, "max_markets": 2},
    ]
    if when == "frozen":
        _link(tmp_path, *limits)
    digest = _freeze(tmp_path, fixture, "UNSEEN")
    if when == "frozen":
        _link(tmp_path)
    else:
        assert study(tmp_path, [case()])["decisions"][0]["effect"] == "helped"
        _link(tmp_path, *limits)
    with pytest.raises(ValueError):
        study(tmp_path, [case()])
    FrozenSplit(tmp_path).reveal(digest)
    assert study(tmp_path, [case()])["decisions"][0]["effect"] == "helped"


def test_no_bypass_if_sealed_policy_has_disappeared(tmp_path, fixture):
    revision = _link(tmp_path, limit("kalshi:KXBTC", "kalshi:UNSEEN"))
    _freeze(tmp_path, fixture, "UNSEEN")
    _link(tmp_path)
    store = OperationalStore(tmp_path / "ops.sqlite")
    with closing(store.connect()), store.transaction() as db:
        db.execute("DELETE FROM ledger WHERE id=?", (revision,))
    with pytest.raises(ValueError):
        study(tmp_path, [case()])


@pytest.mark.parametrize("change", ["closed", "label", "rules"])
def test_an_ineligible_decision_tick_cannot_be_skipped_to_reach_a_favorable_fill(tmp_path, change):
    item = case()
    observations = item["recording"]["observations"]
    row = deepcopy(observations[0])
    row["captured_at_ms"] = row["market"]["observed_at_ms"] = DECISION
    if change == "rules":
        row["market"]["rules_primary"] = "revised before decision"
    elif change == "label":
        row["market"].update(lifecycle="finalized", provider_status="finalized", result="no", settled_ts_ms=DECISION)
    else:
        row["market"].update(lifecycle="closed", provider_status="closed")
    observations.insert(1, row)
    with pytest.raises(ValueError):
        study(tmp_path, [item])


def test_a_recording_with_an_earlier_final_label_cannot_look_open_again(tmp_path):
    item = case()
    observations = item["recording"]["observations"]
    original = deepcopy(observations[0])
    original["captured_at_ms"] = original["market"]["observed_at_ms"] = NOW + 50
    observations.insert(1, original)
    observations[0]["market"].update(lifecycle="finalized", provider_status="finalized", result="no", settled_ts_ms=NOW)
    with pytest.raises(ValueError):
        study(tmp_path, [item])


def test_fresh_quote_at_decision_never_replaces_the_bound_predecision_midpoint(tmp_path):
    item = case()
    rows = item["recording"]["observations"]
    row = deepcopy(rows[0])
    row["captured_at_ms"] = row["market"]["observed_at_ms"] = DECISION
    row["book"]["observed_at_ms"] = DECISION
    row["book"]["yes_asks"][0]["price"] = "0.70"
    row["book"]["no_bids"][0]["price"] = "0.30"
    rows.insert(1, row)
    assert study(tmp_path, [item])["decisions"][0]["baseline"]["midpoint"] == "0.45"


@pytest.mark.parametrize("condition", ["reopened", "interim_label"])
def test_inconsistent_postdecision_resolution_never_produces_a_score(tmp_path, condition):
    item = case()
    rows = item["recording"]["observations"]
    if condition == "reopened":
        row = deepcopy(rows[1])
        row["captured_at_ms"] = row["market"]["observed_at_ms"] = NOW + 2200
        rows.append(row)
    else:
        rows[1]["market"]["result"] = "yes"
    with pytest.raises(ValueError):
        study(tmp_path, [item])
