"""Only coherent public settlement evidence can change paper cash or enter a replay."""

from dataclasses import replace
from decimal import Decimal as D

import pytest

from krellbot.predictions.replay import recording_preview, replay
from tests import test_prediction_run_recovery as recovery
from tests.test_event_paper_ledger import NOW as CLOCK
from tests.test_event_paper_ledger import OTHER, OWNER, execute, ledger, market
from tests.test_event_paper_settlement import observation as official
from tests.test_prediction_record_replay import NOW, observation, recording, strategy

fixture = recovery.fixture


def funded(home):
    wallet = ledger(home)
    wallet.fund(OWNER, D(10))
    assert execute(wallet)["filled"] == "1.75"
    return ledger(home)


@pytest.mark.parametrize("previous", [False, True])
def test_future_final_never_pays_or_reverses_cash_before_review(tmp_path, previous):
    wallet = funded(tmp_path)
    if previous:
        assert wallet.observe(official("finalized", CLOCK + 2, "no"), owner=OWNER)["status"] == "settled"
    cash = D(wallet.snapshot(OWNER)["cash"])
    future = replace(official("finalized", CLOCK + 3, "yes"), settled_ts_ms=CLOCK + 4)
    row = wallet.observe(future, owner=OWNER)
    assert row["status"] == "unresolved" and row["reason"] == "future_settlement"
    assert row["payout"] == "0" and D(wallet.snapshot(OWNER)["cash"]) == cash
    count = len(wallet.store.read_ledger())
    assert ledger(tmp_path).observe(future, owner=OWNER) == row
    assert len(wallet.store.read_ledger()) == count
    with pytest.raises(ValueError, match="strategy_settlement_unresolved"):
        execute(wallet, "new", market=market("OTHER"))
    # A later, independently observed correction may pay exactly once, including at equality.
    verified = replace(future, observed_at_ms=CLOCK + 4)
    paid = ledger(tmp_path).observe(verified, owner=OWNER)
    assert paid["status"] == "settled" and paid["payout"] == "1.75"
    assert wallet.observe(verified, owner=OWNER) == paid
    assert D(wallet.snapshot(OWNER)["cash"]) == cash + D("1.75")


def test_conflicting_time_at_the_same_observation_cannot_disappear_as_a_duplicate(tmp_path):
    wallet = funded(tmp_path)
    final = official("finalized", CLOCK + 10, "yes")
    assert wallet.observe(final, owner=OWNER)["payout"] == "1.75"
    cash = wallet.snapshot(OWNER)["cash"]
    future = replace(final, settled_ts_ms=CLOCK + 11)
    assert wallet.observe(future, owner=OWNER)["status"] == "unresolved"
    assert ledger(tmp_path).observe(final, owner=OWNER)["status"] == "unresolved"
    assert wallet.snapshot(OWNER)["cash"] == cash
    later = official("finalized", CLOCK + 12, "no")
    corrected = wallet.observe(later, owner=OWNER)
    assert corrected["status"] == "settled" and corrected["payout"] == "0"


@pytest.mark.parametrize("state", ["closed", "determined", "disputed", "amended"])
def test_nonfinal_results_stay_pending_even_with_a_reported_settlement_time(tmp_path, state):
    wallet = funded(tmp_path)
    cash = wallet.snapshot(OWNER)["cash"]
    pending = replace(official(state, CLOCK + 10, "yes"), settled_ts_ms=CLOCK + 11)
    assert wallet.observe(pending, owner=OWNER)["status"] == "pending"
    assert wallet.snapshot(OWNER)["cash"] == cash
    frame = observation(NOW + 2000, finalized=True)
    frame["market"].update(lifecycle=state, provider_status=state, settled_ts_ms=NOW + 2001)
    tape = recording(observation(NOW), observation(NOW + 1000), frame)
    assert recording_preview(tape)["observation_count"] == 3
    assert replay(tape, strategy())["events"][-1]["status"] == "pending"


@pytest.mark.parametrize("label", [{"result": "no"}, {"settlement_value": D(0)}, {"settled_ts_ms": CLOCK}])
def test_an_open_contract_with_a_result_is_unverifiable_and_blocks_stale_sibling_entry(tmp_path, label):
    wallet = funded(tmp_path)
    wallet.fund(OTHER, D(10))
    cash = wallet.snapshot(OWNER)["cash"]
    invalid = market(**label, observed_at_ms=CLOCK + 2)
    with pytest.raises(ValueError, match="open_with_outcome"):
        execute(wallet, "2", OTHER, market=invalid, book_observed_ms=CLOCK + 3, now_ms=CLOCK + 3)
    seen = wallet.observe(invalid, owner=OWNER)
    assert seen["status"] == "unresolved" and seen["reason"] == "open_with_outcome"
    assert wallet.snapshot(OWNER)["cash"] == cash
    with pytest.raises(ValueError, match="market_observation_superseded"):
        execute(ledger(tmp_path), "3", OTHER)
    assert wallet.observe(official("finalized", CLOCK + 4, "yes"), owner=OWNER)["payout"] == "1.75"


@pytest.mark.parametrize("action", [recording_preview, lambda tape: replay(tape, strategy())])
@pytest.mark.parametrize("invalid", ["future", "result", "value", "stamp"])
def test_every_frame_is_checked_at_the_market_read_clock(action, invalid):
    frames = [observation(NOW), observation(NOW + 1000), observation(NOW + 2000, finalized=True)]
    if invalid == "future":
        # The transport finished after the claimed settlement, the market read did not.
        frames[-1]["market"].update(observed_at_ms=NOW + 1900, settled_ts_ms=NOW + 1901)
    elif invalid == "result":
        frames[0]["market"]["result"] = "yes"
    elif invalid == "value":
        frames[1]["market"]["settlement_value"] = "0"
    else:
        frames[1]["market"]["settled_ts_ms"] = NOW + 1000
    with pytest.raises(ValueError, match="settlement"):
        action(recording(*frames))


def test_a_contradiction_cancels_a_retained_signal_before_another_public_read(fixture, monkeypatch):
    service, clock, client, config = fixture
    service.command("arm", config)
    client.frozen = True

    def tick(key):
        clock.ms += 10
        return service.command("tick", {"run_id": config["run_id"], "request_id": key})

    assert tick("initial")["last_decision"]["status"] == "waiting"
    official_read = client.get_paper_market
    with monkeypatch.context() as patch:
        patch.setattr(client, "get_paper_market", lambda key: replace(official_read(key), result="no"))
        blocked = tick("contradiction")
    assert blocked["last_decision"]["reason"] == "open_with_outcome"
    assert not blocked.get("signal") and blocked["account"]["orders"] == []
    assert tick("new-intent")["last_decision"]["status"] == "waiting"
    filled = tick("new-book")
    assert filled["account"]["orders"][0]["provenance"]["decision_id"] == "new-intent"


def test_a_paused_held_run_recovers_under_freeze_after_a_future_final(fixture, tmp_path, monkeypatch):
    from krellbot.application import live_gate

    service, clock, client, config = fixture
    service.command("arm", config)
    request = {"run_id": config["run_id"]}
    fill = service.command("tick", {**request, "request_id": "buy"})
    cash = D(fill["account"]["cash"])
    service.command("pause", request)
    live_gate.engage_kill(tmp_path, reason="test", now=clock.ms // 1000)
    clock.ms += 100
    client.final = True
    official_read = client.get_paper_market
    with monkeypatch.context() as patch:
        patch.setattr(client, "get_paper_market", lambda key: replace(official_read(key), settled_ts_ms=clock.ms + 1))
        invalid = service.command("tick", {**request, "request_id": "future"})
    assert invalid["last_decision"]["status"] == "unresolved"
    assert D(invalid["account"]["cash"]) == cash
    clock.ms += 100
    confirmed = service.command("tick", {**request, "request_id": "confirmed"})
    assert confirmed["last_decision"]["status"] == "settled"
    assert D(confirmed["account"]["cash"]) == cash + D("2.31")
    assert len(confirmed["account"]["orders"]) == 1
