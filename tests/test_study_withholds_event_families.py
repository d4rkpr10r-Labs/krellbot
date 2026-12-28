"""While the forecast split is sealed, a study withholds every contract whose readings join a withheld event family."""

import json
from dataclasses import replace

import pytest

from krellbot.application import cross_market_study, joint_paper, study_transfer, watch_recording
from krellbot.application.cross_market_study import study
from krellbot.application.experiment_verifier import ExperimentRefused
from krellbot.application.forecast_scores import frozen_scores
from krellbot.application.forecast_split import FrozenSplit
from krellbot.application.forecasts import ForecastRegistry
from krellbot.research.holdout_locks import HoldoutLockKey, record_holdout_lock
from tests.test_btc_events import DECISION, NOW, frame
from tests.test_cross_market_study import case, final, tape
from tests.test_forecast_registry import declared
from tests.test_forecast_split import FINAL, damage, locked_registry, resolve, save_family_limits
from tests.test_joint_paper_replay import example
from tests.test_joint_workstation import post as joint_post
from tests.test_joint_workstation import saved
from tests.test_markets_read_api import session
from tests.test_ns06_api import _build_app
from tests.test_prediction_run_recovery import fixture as recovery_fixture
from tests.test_study_transfer import blocked
from tests.test_study_workstation import answered, cases_text
from tests.test_study_workstation import post as study_post

fixture = recovery_fixture

# `locked_registry` withholds TEST, whose readings named the event TEST. Every `case()` reading names KXBTC.
LINKED = {"events": ["kalshi:TEST", "kalshi:KXBTC"], "max_loss": {"USD": "1"}, "max_markets": 1}
CHAIN = [
    {"events": ["kalshi:TEST", "polymarket:7"], "max_loss": {"USD": "1", "pUSD": "1"}, "max_markets": 1},
    {"events": ["polymarket:7", "kalshi:KXBTC"], "max_loss": {"USD": "1", "pUSD": "1"}, "max_markets": 1},
]


def named(event, market="KXBTC-SIBLING", **terms):
    """Another contract whose every reading names ``event``."""
    rows = (frame(NOW, event_ticker=event), frame(NOW + 1000, event_ticker=event))
    return case(recording=tape(*rows, final(frame(NOW + 2000, event_ticker=event))), market=market, **terms)


def lock(home, pack_id):
    """A holdout lock on the spot window every case reads."""
    record_holdout_lock(
        home,
        HoldoutLockKey(pack_id, "kraken", "BTCUSD", "1h"),
        holdout_from_ms=NOW - 10,
        holdout_to_ms=NOW + 1000,
        locked_at="2026-12-13T00:00:00Z",
        job_id="x",
        run_id=None,
    )


def judged(row):
    return row["effect"] in ("helped", "failed", "unchanged")


def closed(row):
    """The decision as a block writes it, without the fields that name the contract studied."""
    return {k: v for k, v in row.items() if k not in ("market_id", "input_sha256")}


def test_a_sibling_strike_of_a_withheld_event_is_blocked_exactly_as_the_withheld_contract(tmp_path, fixture):
    _, clock, client, _ = fixture
    # Siblings that a reading showing the result would make too late, that `bind` would skip, or that a holdout lock
    # would block, as a home without the split shows.
    shown = named("TEST", market="KXBTC-SHOWN")
    shown["recording"]["observations"][0]["market"]["result"] = "yes"
    locked = named("TEST", market="KXBTC-LOCKED")
    locked["pack"]["id"] = "locked-pack"
    siblings = [named("TEST"), shown, named("TEST", market="KXBTC-UNBOUND", reference="unknown"), locked]
    lock(tmp_path / "plain", "locked-pack")
    assert [(row["effect"], row["reason"]) for row in study(tmp_path / "plain", siblings)["decisions"]] == [
        ("helped", None),
        ("too_late", "outcome_known"),
        ("skipped", "unknown_reference"),
        ("blocked", "holdout_overlap"),
    ]
    locked_registry(tmp_path, client, clock)
    lock(tmp_path, "locked-pack")
    before = (tmp_path / "ops.sqlite").read_bytes()
    withheld, *rows, other = study(tmp_path, [case(market="TEST"), *siblings, case(market="TRAIN")])["decisions"]
    assert (withheld["effect"], withheld["reason"], withheld["outcome"], withheld["target_yes"]) == (
        "blocked",
        "forecast_withheld",
        None,
        None,
    )
    # Neither the code, the row nor the order of the checks tells a sibling from the contract the list withholds.
    assert [closed(row) for row in rows] == [closed(withheld)] * len(siblings)
    assert judged(other)
    assert (tmp_path / "ops.sqlite").read_bytes() == before
    assert frozen_scores(tmp_path)["state"] == "locked"


@pytest.mark.parametrize("saved_when", ["before the lock", "after the lock", "before and removed after the lock"])
def test_an_event_linked_to_a_withheld_one_is_blocked_whenever_its_link_was_saved(tmp_path, fixture, saved_when):
    _, clock, client, _ = fixture
    revision = 0
    if saved_when != "after the lock":
        revision = save_family_limits(tmp_path, 0, [LINKED])
    locked_registry(tmp_path, client, clock)
    if saved_when == "after the lock":
        save_family_limits(tmp_path, 0, [LINKED])
    elif saved_when == "before and removed after the lock":
        # Every saved revision still links, as the split groups them.
        save_family_limits(tmp_path, revision, [])
    (row,) = study(tmp_path, [case()])["decisions"]
    assert (row["effect"], row["reason"]) == ("blocked", "forecast_withheld")


def test_an_event_linked_through_a_chain_across_providers_is_blocked(tmp_path, fixture):
    _, clock, client, _ = fixture
    save_family_limits(tmp_path, 0, CHAIN)
    locked_registry(tmp_path, client, clock)
    (row,) = study(tmp_path, [case()])["decisions"]
    assert (row["effect"], row["reason"]) == ("blocked", "forecast_withheld")


def earlier(rows):
    rows.insert(0, frame(NOW - 1000, event_ticker="TEST"))


def at_decision(rows):
    rows.insert(1, frame(DECISION, event_ticker="TEST"))


def later(rows):
    rows[1]["market"]["event_ticker"] = "TEST"


@pytest.mark.parametrize("names", [earlier, at_decision, later], ids=["earlier", "at the decision", "later"])
def test_any_reading_that_names_a_withheld_event_blocks_the_decision(tmp_path, fixture, names):
    _, clock, client, _ = fixture
    locked_registry(tmp_path, client, clock)
    rows = [frame(NOW), frame(NOW + 1000), final(frame(NOW + 2000))]
    names(rows)
    (row,) = study(tmp_path, [case(recording=tape(*rows))])["decisions"]
    assert (row["effect"], row["reason"]) == ("blocked", "forecast_withheld")


@pytest.mark.parametrize("split", ["sealed", "revealed", "never sealed"])
def test_a_family_link_that_cannot_be_read_refuses_every_study_only_while_the_split_is_sealed(tmp_path, fixture, split):
    _, clock, client, _ = fixture
    revision = save_family_limits(tmp_path, 0, [LINKED])
    if split != "never sealed":
        _, _, sealed = locked_registry(tmp_path, client, clock)
        if split == "revealed":
            FrozenSplit(tmp_path).reveal(sealed["sha256"])
    damage(tmp_path, f"UPDATE ledger SET payload='{{' WHERE id={revision}")
    # A contract in no family at all: a link may be missing, so no contract can be shown as not withheld.
    cases = [named("UNRELATED", market="KXBTC-UNRELATED")]
    if split != "sealed":
        assert judged(study(tmp_path, cases)["decisions"][0])
        return
    with pytest.raises(ExperimentRefused) as caught:
        study(tmp_path, cases)
    assert caught.value.code == "forecasts_unavailable"
    assert str(caught.value) == cross_market_study._REGISTRY_MESSAGE


def test_a_forecast_declared_after_the_lock_withholds_its_family_once_its_outcome_names_the_event(tmp_path, fixture):
    _, clock, client, _ = fixture
    locked_registry(tmp_path, client, clock)
    registry = ForecastRegistry(tmp_path, clock_ms=clock)
    registry.declare(declared(market_id="LATER", as_of_ms=clock.ms))
    cases = [case(market="LATER"), named("LATER")]
    # Pending, it joins no event yet, as the split groups records: only its own contract is withheld.
    assert [row["effect"] for row in study(tmp_path, cases)["decisions"]] == ["blocked", "helped"]
    clock.ms += 100
    registry.observe(replace(client.get_paper_market("LATER"), event_ticker="LATER", close_ts_ms=clock.ms, **FINAL))
    assert [row["effect"] for row in study(tmp_path, cases)["decisions"]] == ["blocked", "blocked"]


def test_every_study_path_blocks_a_contract_linked_to_a_withheld_event(tmp_path, fixture):
    _, clock, client, _ = fixture
    cases = [named("UNRELATED", market="KXBTC-UNRELATED"), case()]
    elsewhere = study_transfer.export(tmp_path / "elsewhere", cases)
    save_family_limits(tmp_path, 0, [LINKED])
    locked_registry(tmp_path, client, clock)
    # Study, export, verify and a selected rerun.
    rows = json.loads(study_transfer.export(tmp_path, cases))["decisions"]
    assert [(row["effect"], row["reason"]) for row in rows] == [("helped", None), ("blocked", "forecast_withheld")]
    assert study_transfer.verify(tmp_path, elsewhere, cases) == blocked(1, "forecast_withheld")
    assert study_transfer.rerun(tmp_path, elsewhere, cases, 1) == blocked(1, "forecast_withheld")
    assert study_transfer.rerun(tmp_path, elsewhere, cases, 0)["status"] == "decision_reproduced"
    # The joint paper replay, in the library and through its route.
    pack, inputs = example()
    receipt = joint_paper.replay(tmp_path, pack, inputs)
    assert receipt["label"] == {"effect": "blocked", "reason": "forecast_withheld"}
    assert (receipt["paper"]["status"], receipt["paper"]["sequence"]) == ("blocked", [])
    app = _build_app(tmp_path)
    headers = session(app)
    status, _, answer = joint_post(app, headers, "replay", {"revision_id": saved(app, headers, pack), "inputs": inputs})
    assert status == 200 and answer["label"] == receipt["label"]
    # The studies route.
    created = answered(study_post(app, headers, "export", {"cases": cases_text(cases)}))
    assert created["blocked"] == [1]


def test_a_study_outside_every_withheld_family_keeps_its_bytes(tmp_path, fixture):
    _, clock, client, _ = fixture
    # Two linked events, neither of them withheld, and a contract the split trained on.
    save_family_limits(tmp_path, 0, [{**LINKED, "events": ["kalshi:KXBTC", "kalshi:UNRELATED"]}])
    locked_registry(tmp_path, client, clock)
    cases = [case(market="TRAIN"), named("UNRELATED", market="KXBTC-UNRELATED")]
    assert study_transfer.export(tmp_path, cases) == study_transfer.export(tmp_path / "fresh", cases)


@pytest.mark.parametrize("between", ["sealed", "revealed"])
def test_one_state_of_the_split_decides_when_it_changes_between_the_two_reads(tmp_path, fixture, monkeypatch, between):
    _, clock, client, _ = fixture
    registry = ForecastRegistry(tmp_path, clock_ms=clock)
    resolve(registry, client, clock, "TRAIN")
    cutoff = clock.ms
    resolve(registry, client, clock, "TEST")
    if between == "revealed":
        digest = FrozenSplit(tmp_path).lock(cutoff, embargo_ms=0)["sha256"]
    read = ForecastRegistry.rows
    calls = []

    def rows_then_change(self):
        listed = read(self)
        if between == "sealed":
            FrozenSplit(tmp_path).lock(cutoff, embargo_ms=0)
        else:
            FrozenSplit(tmp_path).reveal(digest)
        calls.append("rows")
        return listed

    holdout = watch_recording._holdout
    monkeypatch.setattr(ForecastRegistry, "rows", rows_then_change)
    monkeypatch.setattr(watch_recording, "_holdout", lambda home: calls.append("holdout") or holdout(home))
    rows = study(tmp_path, [case(market="TEST"), named("TEST"), case(market="TRAIN")])["decisions"]
    # The holdout read alone decides: sealed, the whole family is withheld; revealed, nothing is.
    expected = ["blocked", "blocked", "helped"] if between == "sealed" else ["helped"] * 3
    assert [row["effect"] for row in rows] == expected
    # One read of each per study, the holdout after the masked list.
    assert calls == ["rows", "holdout"]
