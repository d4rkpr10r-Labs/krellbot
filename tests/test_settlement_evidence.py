"""Only coherent public settlement evidence can change paper cash, admit an order or enter a replay."""

import json
import time
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from email.utils import formatdate
from unittest import mock

import pytest

from krellbot.application import discovery, live_gate
from krellbot.application.capture import CaptureService
from krellbot.application.prediction_runs import PredictionRuns
from krellbot.domain.event_contract import SETTLEMENT_CLOCK_TOLERANCE_MS as TOLERANCE
from krellbot.predictions.kalshi import KalshiPublic
from krellbot.predictions.replay import recording_preview, replay
from krellbot.storage import outbox
from tests import test_prediction_run_recovery as recovery
from tests.fakes.fake_kalshi import FakeKalshi, binary_market
from tests.test_event_paper_ledger import NOW as CLOCK
from tests.test_event_paper_ledger import OTHER, OWNER, execute, ledger, market
from tests.test_event_paper_settlement import observation as official
from tests.test_kalshi_public_markets import EVENT, SERIES
from tests.test_markets_read_api import call, session
from tests.test_ns06_api import _build_app
from tests.test_observation_capture import sample, watch
from tests.test_prediction_record_replay import NOW, PATH, TICKER, observation, recording, strategy
from tests.test_prediction_recording_preview import preview

fixture = recovery.fixture
CONTRADICTION = (
    "Recorded settlement evidence contradicts the market state or observation time. Capture a new recording."
)


def funded(home):
    wallet = ledger(home)
    wallet.fund(OWNER, D(10))
    assert execute(wallet)["filled"] == "1.75"
    return ledger(home)


UNVERIFIED = {
    "open_with_outcome": lambda stamp: market(result="no", observed_at_ms=stamp),
    "future_settlement": lambda stamp: replace(
        official("finalized", stamp, "yes"), settled_ts_ms=stamp + TOLERANCE + 1
    ),
}


def loss_limit(home, clock, monkeypatch):
    """A paper loss limit valued at the fixture's clock, as the workstation fixture values it."""
    monkeypatch.setattr(time, "time", lambda: clock.ms / 1000)
    monkeypatch.setattr(time, "time_ns", lambda: clock.ms * 1_000_000)
    live_gate.check_paper_loss(home, update={"revision": 0, "limits": {"USD": "100"}, "max_age_seconds": 3600})


def iso(ms):
    return (datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(milliseconds=ms)).isoformat().replace("+00:00", "Z")


def kalshi_final(received_ms, settled_ms, *, date_ms=None):
    """A final read through the Kalshi adapter, dated by its whole-second HTTP Date if it sends one, else on receipt."""
    row = binary_market(status="finalized", result="yes", settlement_value_dollars="1.0000")
    if settled_ms is not None:
        row["settlement_ts"] = iso(settled_ms)
    date = None if date_ms is None else formatdate(date_ms // 1000, usegmt=True)
    read = KalshiPublic(FakeKalshi({"market": row}, date=date), clock_ms=lambda: received_ms).get_paper_market(TICKER)
    return {"captured_at_ms": received_ms, "market": read.to_dict(), "fees": None, "book": None}


@pytest.mark.parametrize("previous", [False, True])
def test_future_final_never_pays_or_reverses_cash_before_review(tmp_path, previous):
    wallet = funded(tmp_path)
    if previous:
        assert wallet.observe(official("finalized", CLOCK + 2, "no"), owner=OWNER)["status"] == "settled"
    before = wallet.snapshot(OWNER)
    (held,) = before["positions"]
    future = replace(official("finalized", CLOCK + 3, "yes"), settled_ts_ms=CLOCK + 3 + TOLERANCE + 1)
    row = wallet.observe(future, owner=OWNER)
    assert row["status"] == "unresolved" and row["reason"] == "future_settlement"
    # Inventory, cost basis and any earlier payout stay. The report itself is kept for review.
    for key in ("quantity", "settled_quantity", "cost_basis", "payout", "realized_pnl"):
        assert row[key] == held[key]
    assert row["evidence"] == {
        "result": "yes",
        "value": None,
        "lifecycle": "finalized",
        "observed_ms": CLOCK + 3,
        "problem": "future_settlement",
        "settled_ts_ms": CLOCK + 3 + TOLERANCE + 1,
    }
    assert wallet.snapshot(OWNER)["cash"] == before["cash"]
    count = len(wallet.store.read_ledger())
    assert ledger(tmp_path).observe(future, owner=OWNER) == row
    assert len(wallet.store.read_ledger()) == count
    with pytest.raises(ValueError, match="strategy_settlement_unresolved"):
        execute(wallet, "new", market=market("OTHER"))
    # The same final, read once its clock is within the tolerance of the settlement, pays exactly once.
    verified = replace(future, observed_at_ms=CLOCK + 4)
    paid = ledger(tmp_path).observe(verified, owner=OWNER)
    assert paid["status"] == "settled" and paid["payout"] == "1.75"
    assert wallet.observe(verified, owner=OWNER) == paid
    assert wallet.observe(replace(verified, observed_at_ms=CLOCK + 5), owner=OWNER)["payout"] == "1.75"
    assert D(wallet.snapshot(OWNER)["cash"]) == D(before["cash"]) + D("1.75")


def test_conflicting_time_at_the_same_observation_cannot_disappear_as_a_duplicate(tmp_path):
    wallet = funded(tmp_path)
    final = official("finalized", CLOCK + 10, "yes")
    assert wallet.observe(final, owner=OWNER)["payout"] == "1.75"
    cash = wallet.snapshot(OWNER)["cash"]
    future = replace(final, settled_ts_ms=CLOCK + 10 + TOLERANCE + 1)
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
    pending = replace(official(state, CLOCK + 10, "yes"), settled_ts_ms=CLOCK + 10 + TOLERANCE + 1)
    assert wallet.observe(pending, owner=OWNER)["status"] == "pending"
    assert wallet.snapshot(OWNER)["cash"] == cash
    frame = observation(NOW + 2000, finalized=True)
    frame["market"].update(lifecycle=state, provider_status=state, settled_ts_ms=NOW + 2000 + TOLERANCE + 1)
    tape = recording(observation(NOW), observation(NOW + 1000), frame)
    assert recording_preview(tape)["observation_count"] == 3
    assert replay(tape, strategy())["events"][-1]["status"] == "pending"


@pytest.mark.parametrize("label", [{"result": "no"}, {"settlement_value": D(0)}, {"settled_ts_ms": CLOCK}])
def test_the_ledger_admits_no_order_on_an_open_contract_that_reports_an_outcome(tmp_path, label):
    wallet = ledger(tmp_path)
    wallet.fund(OWNER, D(10))
    with pytest.raises(ValueError, match="open_with_outcome"):
        execute(wallet, market=market(**label))
    account = wallet.snapshot(OWNER)
    assert account["orders"] == [] and D(account["cash"]) == D(10)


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
    # The position keeps the provider's own status and fields, not a corrected copy.
    assert seen["lifecycle"] == "open" and seen["quantity"] == "1.75"
    assert seen["evidence"]["lifecycle"] == "open" and seen["evidence"]["observed_ms"] == CLOCK + 2
    assert wallet.snapshot(OWNER)["cash"] == cash
    with pytest.raises(ValueError, match="market_observation_superseded"):
        execute(ledger(tmp_path), "3", OTHER)
    assert wallet.observe(official("finalized", CLOCK + 4, "yes"), owner=OWNER)["payout"] == "1.75"


@pytest.mark.parametrize("cause", sorted(UNVERIFIED))
@pytest.mark.parametrize("state, status", [("active", "open"), ("closed", "pending"), ("determined", "pending")])
def test_a_newer_coherent_read_returns_a_never_settled_position_to_its_ordinary_state(tmp_path, cause, state, status):
    wallet = funded(tmp_path)
    cash = wallet.snapshot(OWNER)["cash"]
    assert wallet.observe(UNVERIFIED[cause](CLOCK + 2), owner=OWNER)["reason"] == cause
    restored = ledger(tmp_path).observe(official(state, CLOCK + 3), owner=OWNER)
    assert (restored["status"], restored["reason"], restored["quantity"]) == (status, None, "1.75")
    assert restored["evidence"] == {
        "result": "",
        "value": None,
        "lifecycle": restored["lifecycle"],
        "observed_ms": CLOCK + 3,
    }
    assert wallet.snapshot(OWNER)["cash"] == cash
    # The strategy can buy again. Only a coherent final pays the position, once.
    assert execute(wallet, "new", market=market("OTHER"))["filled"] == "1.75"
    before = D(wallet.snapshot(OWNER)["cash"])
    assert ledger(tmp_path).observe(official("finalized", CLOCK + 5, "yes"), owner=OWNER)["payout"] == "1.75"
    assert ledger(tmp_path).observe(official("finalized", CLOCK + 6, "yes"), owner=OWNER)["payout"] == "1.75"
    assert D(wallet.snapshot(OWNER)["cash"]) == before + D("1.75")


def test_an_older_or_same_time_clean_read_does_not_restore_the_position(tmp_path):
    wallet = funded(tmp_path)
    assert wallet.observe(market(result="no", observed_at_ms=CLOCK + 5), owner=OWNER)["reason"] == "open_with_outcome"
    older = wallet.observe(official("active", CLOCK + 4), owner=OWNER)
    assert (older["status"], older["reason"]) == ("unresolved", "open_with_outcome")
    # Two different reports at one observation time stay disputed until the final, as before.
    same = wallet.observe(official("active", CLOCK + 5), owner=OWNER)
    assert (same["status"], same["reason"]) == ("unresolved", "conflicting_observations")
    later = ledger(tmp_path).observe(official("active", CLOCK + 6), owner=OWNER)
    assert (later["status"], later["reason"]) == ("unresolved", "awaiting_final_correction")


@pytest.mark.parametrize("cause", sorted(UNVERIFIED))
@pytest.mark.parametrize("first", ["yes", "no", "missing_result", "conflicting_observations"])
def test_a_position_once_settled_or_unresolved_for_another_reason_still_waits_for_the_final(tmp_path, first, cause):
    wallet = funded(tmp_path)
    if first == "missing_result":
        assert wallet.observe(official("finalized", CLOCK + 2), owner=OWNER)["reason"] == first
    elif first == "conflicting_observations":
        assert wallet.observe(official("active", CLOCK + 2), owner=OWNER)["status"] == "open"
        assert wallet.observe(UNVERIFIED["open_with_outcome"](CLOCK + 2), owner=OWNER)["reason"] == first
    else:
        assert wallet.observe(official("finalized", CLOCK + 2, first), owner=OWNER)["status"] == "settled"
    cash = wallet.snapshot(OWNER)["cash"]
    contradicted = ledger(tmp_path).observe(UNVERIFIED[cause](CLOCK + 3), owner=OWNER)
    # A contradiction never replaces another reason the position is already unresolved for.
    want = cause if first in ("yes", "no") else first
    assert (contradicted["status"], contradicted["reason"]) == ("unresolved", want)
    held = ledger(tmp_path).observe(official("active", CLOCK + 4), owner=OWNER)
    assert (held["status"], held["reason"]) == ("unresolved", "awaiting_final_correction")
    assert wallet.snapshot(OWNER)["cash"] == cash


def test_a_reservation_the_contradiction_cancelled_stays_cancelled_after_the_position_recovers(tmp_path):
    wallet = funded(tmp_path)
    with mock.patch.object(outbox.Outbox, "dispatch", lambda *a, **k: None):
        reserved = execute(
            wallet,
            "2",
            market=market(observed_at_ms=CLOCK + 1),
            created_ms=CLOCK + 1,
            book_observed_ms=CLOCK + 2,
            now_ms=CLOCK + 2,
        )
    assert reserved["status"] == "needs_reconcile"
    wallet.observe(UNVERIFIED["open_with_outcome"](CLOCK + 3), owner=OWNER)
    restored = ledger(tmp_path).observe(official("active", CLOCK + 4), owner=OWNER)
    account = ledger(tmp_path).snapshot(OWNER)
    assert (restored["status"], restored["quantity"]) == ("open", "1.75")
    assert [order["status"] for order in account["orders"]] == ["partial", "cancelled"]
    assert D(account["reserved"]) == 0


@pytest.mark.parametrize("action", [recording_preview, lambda tape: replay(tape, strategy())])
@pytest.mark.parametrize("invalid", ["future", "result", "value", "stamp"])
def test_every_frame_is_checked_at_the_market_read_clock(action, invalid):
    frames = [observation(NOW), observation(NOW + 1000), observation(NOW + 10_000, finalized=True)]
    if invalid == "future":
        # The capture finished after the claimed settlement. The market read did not.
        frames[-1]["market"].update(observed_at_ms=NOW + 2000, settled_ts_ms=NOW + 2000 + TOLERANCE + 1)
    elif invalid == "result":
        frames[0]["market"]["result"] = "yes"
    elif invalid == "value":
        frames[1]["market"]["settlement_value"] = "0"
    else:
        frames[1]["market"]["settled_ts_ms"] = NOW + 1000
    with pytest.raises(ValueError, match="settlement"):
        action(recording(*frames))


@pytest.mark.parametrize(
    "settled, date, accepted",
    [
        # Settled in the second its HTTP Date names. The header rounds the read down to NOW + 2000.
        (NOW + 2400, NOW + 2700, True),
        # The provider's clock leads this computer's receipt time by three seconds.
        (NOW + 5700, None, True),
        (NOW + 2700 + TOLERANCE, None, True),
        (NOW + 2700 + TOLERANCE + 1, None, False),
    ],
)
def test_a_kalshi_final_read_within_the_clock_tolerance_settles_a_replay_unchanged(settled, date, accepted):
    at = NOW + 2700
    final = kalshi_final(at, settled, date_ms=date)
    assert final["market"]["observed_at_ms"] < final["market"]["settled_ts_ms"]
    tape = recording(observation(NOW), observation(NOW + 1000), final)
    if not accepted:
        with pytest.raises(ValueError, match="settlement"):
            recording_preview(tape)
        return
    plain = recording(observation(NOW), observation(NOW + 1000), kalshi_final(at, None, date_ms=date))
    result, expected = replay(tape, strategy()), replay(plain, strategy())
    assert [e["status"] for e in result["events"]] == ["waiting", "filled", "settled"]
    # The settlement time changes the recording's digest, never a decision, the cash or their digests.
    assert (result["events"], result["account"]) == (expected["events"], expected["account"])
    for key in ("ordered_decisions_sha256", "cash_sha256"):
        assert result["evidence"][key] == expected["evidence"][key]


def test_preview_and_replay_name_contradictory_settlement_evidence(tmp_path):
    app = _build_app(tmp_path)
    headers = session(app)
    frames = [observation(NOW), observation(NOW + 1000)]
    frames[1]["market"]["result"] = "no"
    data = recording(*frames)
    status, _, body = call(app, PATH, headers, "POST", json.dumps({"recording": data, "strategy": strategy()}).encode())
    assert (status, body["error"]["message"]) == (400, CONTRADICTION)
    status, body = preview(app, headers, json.dumps(data).encode())
    assert (status, body["error"]) == (400, {"code": "invalid_recording", "message": CONTRADICTION})


@pytest.mark.parametrize("contradicted", [None, "latest", "older"])
def test_discovery_offers_no_trial_over_an_open_capture_that_reports_an_outcome(tmp_path, contradicted):
    watch(tmp_path)
    clock = {"ms": NOW}

    def read(_, provider, key):
        latest = clock["ms"] > NOW
        outcome = {"result": "no"} if contradicted == ("latest" if latest else "older") else {}
        return sample(key, clock["ms"], open_ts_ms=NOW - 1000, **outcome)

    service = CaptureService(tmp_path, reader=read, clock_ms=lambda: clock["ms"])
    for _ in range(2):
        service.run_once({"kalshi": 1})
        clock["ms"] += 15_000
    (item,) = discovery.feed(tmp_path, NOW + 16_000)["items"]
    if contradicted is None:
        assert item["reason"] is None and item["trial"] is not None
        return
    # A replay refuses that capture, so the feed never offers it as a trial.
    assert item["trial"] is None
    assert item["reason"] == ("not_open" if contradicted == "latest" else "need_comparable_book")


def test_the_contract_page_withholds_paper_setup_from_an_open_market_that_reports_an_outcome():
    fake = FakeKalshi({"market": binary_market(result="no")}, EVENT, SERIES, date="Tue, 01 Dec 2026 00:00:00 GMT")
    detail = KalshiPublic(fake, clock_ms=lambda: 1_796_083_200_225).get_market(TICKER)
    assert detail["status"] == "open"
    assert not detail["eligible"] and detail["eligibility_reasons"] == ["open_with_outcome"]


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


def test_a_paused_frozen_run_holds_a_future_final_until_its_clock_catches_up_then_pays_once(
    fixture, tmp_path, monkeypatch
):
    service, clock, client, config = fixture
    service.command("arm", config)
    request = {"run_id": config["run_id"]}
    fill = service.command("tick", {**request, "request_id": "buy"})
    cash = D(fill["account"]["cash"])
    service.command("pause", request)
    live_gate.engage_kill(tmp_path, reason="test", now=clock.ms // 1000)
    clock.ms += 100
    client.final = True
    settled = clock.ms + TOLERANCE + 1
    official_read = client.get_paper_market
    monkeypatch.setattr(client, "get_paper_market", lambda key: replace(official_read(key), settled_ts_ms=settled))
    early = service.command("tick", {**request, "request_id": "early"})
    assert early["last_decision"]["status"] == "unresolved"
    assert early["last_decision"]["position"]["reason"] == "future_settlement"
    assert D(early["account"]["cash"]) == cash
    # The provider keeps reporting the same settlement time. One millisecond later it is within the tolerance.
    clock.ms += 1
    restarted = PredictionRuns(tmp_path, service.providers, clock_ms=clock)
    confirmed = restarted.command("tick", {**request, "request_id": "confirmed"})
    assert confirmed["last_decision"]["status"] == "settled"
    assert D(confirmed["account"]["cash"]) == cash + D("2.31")
    clock.ms += 100
    again = restarted.command("tick", {**request, "request_id": "again"})
    assert D(again["account"]["cash"]) == cash + D("2.31")
    assert len(again["account"]["orders"]) == 1 and live_gate.freeze_state(tmp_path).engaged


def test_a_released_freeze_stays_released_once_a_newer_clean_read_restores_the_position(fixture, tmp_path, monkeypatch):
    service, clock, client, config = fixture
    loss_limit(tmp_path, clock, monkeypatch)
    service.command("arm", config)
    request = {"run_id": config["run_id"]}
    cash = D(service.command("tick", {**request, "request_id": "buy"})["account"]["cash"])
    official_read = client.get_paper_market
    with monkeypatch.context() as patch:
        patch.setattr(client, "get_paper_market", lambda key: replace(official_read(key), result="no"))
        clock.ms += 100
        held = service.command("tick", {**request, "request_id": "contradiction"})
    assert held["last_decision"]["position"]["reason"] == "open_with_outcome"
    # A position nobody can value freezes entries, as main does for any such position.
    assert live_gate.freeze_state(tmp_path).engaged
    live_gate.release_kill(tmp_path)
    for request_id in ("clean", "again"):
        clock.ms += 100
        restarted = PredictionRuns(tmp_path, service.providers, clock_ms=clock)
        clean = restarted.command("tick", {**request, "request_id": request_id})
        assert clean["last_decision"]["position"]["status"] == "open"
        assert not live_gate.freeze_state(tmp_path).engaged
    client.final = True
    for request_id in ("final", "repeat"):
        clock.ms += 100
        paid = service.command("tick", {**request, "request_id": request_id})
        assert D(paid["account"]["cash"]) == cash + D("2.31")


@pytest.mark.parametrize("cause", sorted(UNVERIFIED))
def test_a_paused_frozen_run_restores_its_position_on_a_newer_clean_read_and_pays_once(
    fixture, tmp_path, monkeypatch, cause
):
    service, clock, client, config = fixture
    service.command("arm", config)
    request = {"run_id": config["run_id"]}
    cash = D(service.command("tick", {**request, "request_id": "buy"})["account"]["cash"])
    service.command("pause", request)
    live_gate.engage_kill(tmp_path, reason="test", now=clock.ms // 1000)
    official_read = client.get_paper_market

    def unverified(key):
        clean = official_read(key)
        return replace(UNVERIFIED[cause](clean.observed_at_ms), id=clean.id)

    with monkeypatch.context() as patch:
        patch.setattr(client, "get_paper_market", unverified)
        clock.ms += 100
        held = service.command("tick", {**request, "request_id": "unverified"})
    assert held["last_decision"]["position"]["reason"] == cause
    clock.ms += 100
    restarted = PredictionRuns(tmp_path, service.providers, clock_ms=clock)
    restored = restarted.command("tick", {**request, "request_id": "clean"})
    assert restored["last_decision"]["position"]["status"] == "open"
    assert D(restored["account"]["cash"]) == cash
    client.final = True
    for request_id in ("final", "repeat"):
        clock.ms += 100
        paid = restarted.command("tick", {**request, "request_id": request_id})
        assert D(paid["account"]["cash"]) == cash + D("2.31")
    assert len(paid["account"]["orders"]) == 1 and live_gate.freeze_state(tmp_path).engaged


def test_a_future_final_keeps_entries_frozen_until_released_by_hand_after_it_pays(fixture, tmp_path, monkeypatch):
    service, clock, client, config = fixture
    loss_limit(tmp_path, clock, monkeypatch)
    service.command("arm", config)
    request = {"run_id": config["run_id"]}
    cash = D(service.command("tick", {**request, "request_id": "buy"})["account"]["cash"])
    client.final = True
    official_read = client.get_paper_market
    settled = clock.ms + 100 + TOLERANCE + 1
    monkeypatch.setattr(client, "get_paper_market", lambda key: replace(official_read(key), settled_ts_ms=settled))
    clock.ms += 100
    held = service.command("tick", {**request, "request_id": "future"})
    assert held["last_decision"]["position"]["reason"] == "future_settlement"
    assert live_gate.freeze_state(tmp_path).engaged
    clock.ms += 1
    paid = service.command("tick", {**request, "request_id": "final"})
    assert D(paid["account"]["cash"]) == cash + D("2.31")
    # Paying the final does not release the freeze. A person does.
    assert live_gate.freeze_state(tmp_path).engaged
    live_gate.release_kill(tmp_path)
    clock.ms += 100
    service.command("tick", {**request, "request_id": "after"})
    assert not live_gate.freeze_state(tmp_path).engaged


@pytest.mark.parametrize("newer", [True, False])
def test_another_runs_waiting_decision_fills_only_on_its_own_newer_coherent_read(fixture, monkeypatch, newer):
    service, clock, client, config = fixture
    service.command("arm", config)
    service.command("arm", {**config, "run_id": "second"})
    client.frozen = True

    def tick(run_id, key):
        clock.ms += 10
        return service.command("tick", {"run_id": run_id, "request_id": key})

    assert tick(config["run_id"], "decide")["last_decision"]["status"] == "waiting"
    official_read = client.get_paper_market
    with monkeypatch.context() as patch:
        patch.setattr(client, "get_paper_market", lambda key: replace(official_read(key), result="no"))
        assert tick("second", "contradiction")["last_decision"]["reason"] == "open_with_outcome"
    contradicted = clock.ms
    with monkeypatch.context() as patch:
        if not newer:
            patch.setattr(
                client, "get_paper_market", lambda key: replace(official_read(key), observed_at_ms=contradicted)
            )
        later = tick(config["run_id"], "fill")
    if newer:
        assert later["account"]["orders"][0]["provenance"]["decision_id"] == "decide"
    else:
        assert later["last_decision"]["reason"] == "market_observation_superseded"
        assert later["account"]["orders"] == []
