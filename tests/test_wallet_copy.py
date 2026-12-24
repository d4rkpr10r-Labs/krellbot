"""A public wallet observation is a counterfactual, with no order authority."""

import json
import sqlite3
from contextlib import closing
from decimal import Decimal, localcontext

import pytest

from krellbot.application import live_gate
from krellbot.application import wallet_research as research
from krellbot.application.capture import CaptureService
from krellbot.application.watchlist import change_watchlist
from krellbot.predictions.replay import capture
from tests import test_wallet_research as wallets
from tests.test_markets_read_api import call
from tests.test_polymarket_public_binary_markets import CONDITION, NOW, Transport

setup = wallets.setup


def read_book(home, clock, *, depth="5", broken=""):
    change_watchlist(home, {"action": "save", "provider": "polymarket", "market_id": "123", "title": "Example"})
    transport = Transport()
    for token in (transport.yes, transport.no):
        token["timestamp"] = str(clock - 10)
    transport.yes["asks"] = [{"price": "0.62", "size": depth}]
    transport.yes["bids"] = [{"price": "0.55", "size": "50"}]
    transport.no["asks"] = [{"price": "0.38", "size": "20"}]
    if broken == "rule_change":
        transport.row["description"] = "A different settlement rule."
    if broken == "disputed":
        transport.row["umaResolutionStatus"] = "disputed"

    def read(*args):
        if broken == "gap":
            raise TimeoutError()
        sample = capture(*args, transport=transport)
        frame = sample["observations"][0]
        if broken == "fees_unknown":
            frame["fees"] = None
        if broken == "stale_book":
            frame["book"]["observed_at_ms"] = NOW
        if broken == "stale_market":
            frame["market"]["observed_at_ms"] = clock - 61000
        if broken == "off_grid":
            frame["book"]["yes_asks"][0]["price"] = "0.619"
        if broken == "crossed":
            frame["book"]["yes_bids"][0]["price"] = "0.62"
        return sample

    return CaptureService(home, reader=read, clock_ms=lambda: clock).run_once({"polymarket": 1})


def data(tmp_path, setup, monkeypatch, *, actions=None, broken="", depth="5", start=3):
    app, headers, public = setup
    if actions is None:
        actions = [{}]
    now = NOW
    monkeypatch.setattr("time.time_ns", lambda: now * 1_000_000)
    if broken != "no_history":
        for n in range(3):
            now = NOW + 15000 * n
            result = read_book(tmp_path, now, depth=depth, broken=broken if n == 1 else "")
            assert result["captured"] == (0 if n == 1 and broken == "gap" else 1)
    app.state.krellbot.clock = lambda: NOW // 1000 + start
    public.raw = json.dumps(
        [wallets.trade(**{"conditionId": CONDITION, "timestamp": NOW // 1000 + 2, **entry}) for entry in actions]
    ).encode()
    assert wallets.post(app, headers, "track")[0] == 200
    [wallet] = wallets.post(app, headers, "refresh")[2]["wallets"]
    app.state.krellbot.clock = lambda: NOW // 1000 + 60
    return {
        "address": wallets.ADDRESS,
        "history_sha256": wallet["history_sha256"],
        "market_id": "123",
        "timing": "observed",
        "delay_seconds": 1,
        "limit_cents": 1,
        "fraction_percent": 100,
        "capital": 100,
    }


def files(home):
    """Every file under the home with its size and modification time."""
    return {path: (path.stat().st_size, path.stat().st_mtime_ns) for path in home.rglob("*") if path.is_file()}


def request(setup, query, *, headers=None, path="/copy", body=None):
    app, session, _ = setup
    raw = json.dumps(query).encode() if body is None else body
    return call(
        app,
        wallets.BASE + path,
        [
            *(session if headers is None else headers),
            ("Content-Type", "application/json"),
            ("Content-Length", str(len(raw))),
        ],
        "POST",
        raw,
    )


def test_copy_uses_later_local_depth_without_mutating_a_frozen_workstation(tmp_path, setup, monkeypatch):
    query = data(tmp_path, setup, monkeypatch, depth="2")
    live_gate.engage_kill(tmp_path, reason="private", now=5)
    before = files(tmp_path)
    with localcontext() as ctx:
        ctx.prec = 2
        status, response, report = request(setup, query)
    assert status == 200 and response["cache-control"] == "no-store"
    assert report == request(setup, query)[2]
    assert report["basis"] == "paper_copy_v1" and report["cash_currency"] == "pUSD"
    assert report["visibility"] == "first_local_read" and "not market performance" in report["label"]
    assert len(report["result_sha256"]) == len(report["recording_sha256"]) == 64
    [row] = report["receipts"]
    assert row["status"] == "partial" and row["filled"] == "2" and Decimal(row["fee"]) > 0
    assert row["eligible_ms"] == NOW + 4000 and row["book_ms"] == NOW + 14990
    assert row["side"] == "BUY" and row["leg"] == "yes"
    assert Decimal(report["cash"]) == 100 - Decimal("1.24") - Decimal(row["fee"])
    assert "private" not in str(report) and wallets.ADDRESS not in str(report)
    # Offline sample mode changes nothing: the experiment reads only local evidence.
    monkeypatch.setenv("KRELLBOT_PREDICTIONS_OFFLINE", "1")
    assert request(setup, query)[2] == report
    # No workstation file changed: not the freeze, the paper ledger, the runs, the limits or the evidence.
    assert files(tmp_path) == before and live_gate.kill_state(tmp_path).engaged
    assert not (tmp_path / "ops.sqlite").exists() and len(setup[2].requests) == 1


def test_copy_refusals_name_a_stable_code_and_read_nothing(tmp_path, setup, monkeypatch):
    query = data(tmp_path, setup, monkeypatch)
    app, headers, public = setup
    assert request(setup, query, headers=headers[:-1])[0] == 403
    assert request(setup, query, headers=[headers[0], ("Origin", "http://example.invalid"), *headers[2:]])[0] == 403
    assert request(setup, query, headers=[("Host", "example.invalid"), *headers[1:]])[0] == 403
    for change in (
        {"live": True},
        {"capital": True},
        {"capital": 0},
        {"market_id": "../123"},
        {"market_id": 123},
        {"fraction_percent": 200},
        {"limit_cents": -1},
        {"delay_seconds": True},
        {"delay_seconds": 3601},
        {"timing": "private"},
        {"timing": ["observed"]},
        {"history_sha256": "B" * 64},
        {"history_sha256": 7},
    ):
        wallets.refused(request(setup, {**query, **change}), 400, "invalid_copy_request")
    wallets.refused(request(setup, {**query, "address": "0x" + "a" * 64}), 400, "invalid_wallet_address")
    wallets.refused(request(setup, query, path="/copy?private=1"), 400, "invalid_copy_request")
    wallets.refused(request(setup, query, body=b"[]"), 400, "invalid_request")
    wallets.refused(request(setup, {**query, "pad": "private" * 200}), 413, "payload_too_large")
    wallets.refused(request(setup, {**query, "address": "0x" + "d" * 40}), 409, "wallet_not_tracked")
    wallets.refused(request(setup, {**query, "history_sha256": "b" * 64}), 409, "wallet_history_changed")
    empty = "0x" + "c" * 40
    panel = wallets.post(app, headers, "track", empty)[2]
    [unread] = [item for item in panel["wallets"] if item["address"] == empty]
    unread_query = {**query, "address": empty, "history_sha256": unread["history_sha256"]}
    wallets.refused(request(setup, unread_query), 409, "wallet_history_empty")
    app.state.krellbot.clock = lambda: NOW // 1000
    wallets.refused(request(setup, query), 409, "wallet_clock_error")
    assert len(public.requests) == 1


@pytest.mark.parametrize(
    ("failure", "entry", "change", "reason"),
    [
        ("no_history", {}, {}, "no_history"),
        ("gap", {}, {}, "gap"),
        ("rule_change", {}, {}, "rule_change"),
        ("stale_book", {}, {}, "stale_book"),
        ("stale_market", {}, {}, "stale_book"),
        ("fees_unknown", {}, {}, "fees_unknown"),
        ("off_grid", {}, {}, "off_grid_depth"),
        ("crossed", {}, {}, "invalid_book"),
        ("disputed", {}, {}, "market_unavailable"),
        ("", {"conditionId": "0x" + "e" * 64}, {}, "different_condition"),
        ("", {"conditionId": "0x" + "e" * 64}, {"delay_seconds": 40}, "different_condition"),
        ("", {"asset": "4567"}, {}, "unknown_token"),
        ("", {"side": "SELL", "price": 0.55}, {}, "insufficient_owned_contracts"),
        ("", {"price": 0.50}, {}, "limit_exceeded"),
        ("", {}, {"fraction_percent": 50}, "below_minimum"),
        ("", {}, {"capital": 1}, "insufficient_available_cash"),
        ("", {}, {"delay_seconds": 40}, "no_later_book"),
    ],
)
def test_each_unsupported_trade_keeps_its_own_skip_receipt(
    tmp_path, setup, monkeypatch, failure, entry, change, reason
):
    query = data(tmp_path, setup, monkeypatch, actions=[entry], broken=failure)
    status, _, report = request(setup, {**query, **change})
    assert status == 200 and report["cash"] == str(change.get("capital", 100))
    [row] = report["receipts"]
    assert row["status"] == "skipped" and row["reason"] == reason and len(row["trade_sha256"]) == 64
    assert row["filled"] == "0" and row["fee"] == "0"


def test_a_trade_seen_late_fills_only_on_a_book_after_its_first_local_read(tmp_path, setup, monkeypatch):
    # Both trades are first seen 18 seconds after the first one, past the second capture.
    # The second trade's time is 2 seconds after that first read, within normal clock skew.
    actions = [{}, {"timestamp": NOW // 1000 + 22}]
    query = data(tmp_path, setup, monkeypatch, actions=actions, start=20)
    seen, skewed = request(setup, query)[2]["receipts"]
    assert seen["first_seen_ms"] == NOW + 20000 and seen["eligible_ms"] == NOW + 21000
    assert seen["status"] == "filled" and seen["book_ms"] == NOW + 29990
    # The source second ends after the first read, so the trade still waits for its end.
    assert skewed["first_seen_ms"] == NOW + 20000 and skewed["eligible_ms"] == NOW + 23999
    assumed = request(setup, {**query, "timing": "historical"})[2]
    assert assumed["visibility"] == "assumed_end_of_source_second"
    early = assumed["receipts"][0]
    assert early["eligible_ms"] == NOW + 3999 and early["book_ms"] == NOW + 14990


def test_a_refresh_that_lands_as_the_clock_is_read_is_not_a_clock_error(tmp_path, setup, monkeypatch):
    query = data(tmp_path, setup, monkeypatch)
    state = setup[0].state.krellbot

    def clock():
        # A refresh with no new trades saves a later read time just as the experiment reads the clock.
        body = {"action": "refresh", "address": wallets.ADDRESS}
        research.change(tmp_path, body, lambda: NOW + 50000, transport=state.prediction_transport)
        return (NOW + 45000) / 1000

    state.clock = clock
    status, _, report = request(setup, query)
    assert status == 200, report
    assert [row["status"] for row in report["receipts"]] == ["filled"]


def test_a_capture_at_the_eligible_moment_is_not_later_than_it(tmp_path, setup, monkeypatch):
    # First seen exactly when the second capture was taken, with no added delay.
    query = data(tmp_path, setup, monkeypatch, start=15)
    [row] = request(setup, {**query, "delay_seconds": 0})[2]["receipts"]
    assert row["eligible_ms"] == NOW + 15000
    assert row["status"] == "filled" and row["book_ms"] == NOW + 29990


def test_a_capture_after_the_request_clock_stays_out_of_the_experiment(tmp_path, setup, monkeypatch):
    query = data(tmp_path, setup, monkeypatch)
    everything = request(setup, query)[2]
    # A capture can land while the experiment starts. One stamped after its clock is not evidence for it.
    setup[0].state.krellbot.clock = lambda: NOW // 1000 + 20
    status, _, report = request(setup, query)
    assert status == 200 and report["recording_sha256"] != everything["recording_sha256"]
    [row] = report["receipts"]
    assert row["status"] == "filled" and row["book_ms"] == NOW + 14990
    assert row == everything["receipts"][0]


@pytest.mark.parametrize("damage", ["UPDATE observation_v1 SET gap=x'00' WHERE sequence=2", "not a database"])
def test_a_damaged_capture_archive_is_refused_as_unavailable(tmp_path, setup, monkeypatch, damage):
    query = data(tmp_path, setup, monkeypatch)
    archive = tmp_path / "markets" / "observations-v1.sqlite3"
    if damage.startswith("UPDATE"):
        with closing(sqlite3.connect(archive)) as db, db:
            db.execute(damage)
    else:
        archive.write_text(damage * 100)
    wallets.refused(request(setup, query), 503, "capture_unavailable")


def test_a_finer_source_size_rounds_down_to_the_contract_step(tmp_path, setup, monkeypatch):
    query = data(tmp_path, setup, monkeypatch, actions=[{"size": "5.1234567890123"}], depth="20")
    [row] = request(setup, {**query, "fraction_percent": 99})[2]["receipts"]
    assert row["status"] == "filled" and row["requested"] == row["filled"] == "5.07"


def test_native_no_roundtrip_spends_depth_once_and_never_sells_external_stock(tmp_path, setup, monkeypatch):
    actions = [
        {"asset": "456", "price": 0.38, "size": 20},
        {"asset": "456", "price": 0.38, "timestamp": NOW // 1000 + 3},
        {"asset": "456", "side": "SELL", "price": 0.31, "timestamp": NOW // 1000 + 17},
    ]
    query = data(tmp_path, setup, monkeypatch, actions=actions, start=50)
    assert {r["reason"] for r in request(setup, query)[2]["receipts"]} == {"no_later_book"}
    report = request(setup, {**query, "timing": "historical"})[2]
    buy, repeat, sell = report["receipts"]
    assert buy["leg"] == "no" and buy["filled"] == "20"
    assert repeat["status"] == "skipped" and repeat["reason"] == "depth_exhausted"
    assert sell["leg"] == "no" and sell["filled"] == "1" and sell["side"] == "SELL"
    assert sell["book_ms"] > sell["eligible_ms"] > buy["book_ms"]
    assert Decimal(report["position"]["quantity"]) == 19 and report["position"]["leg"] == "no"
    assert report["timing"] == "historical"


def test_same_second_legs_have_no_assumed_execution_order(tmp_path, setup, monkeypatch):
    query = data(tmp_path, setup, monkeypatch, actions=[{}, {"side": "SELL"}])
    rows = request(setup, query)[2]["receipts"]
    assert [row["reason"] for row in rows] == ["ambiguous_sequence", "ambiguous_sequence"]


@pytest.mark.parametrize("needs", ["inventory", "cash"])
def test_earlier_fills_cannot_fund_an_intent_before_book_arrival(tmp_path, setup, monkeypatch, needs):
    actions = [{}, {"side": "SELL", "price": 0.55, "timestamp": NOW // 1000 + (4 if needs == "inventory" else 17)}]
    if needs == "cash":
        actions.append({"timestamp": NOW // 1000 + 20})
    query = data(tmp_path, setup, monkeypatch, actions=actions, start=50, depth="10")
    rows = request(setup, {**query, "timing": "historical", "capital": 5})[2]["receipts"]
    assert all(row["status"] == "filled" for row in rows[:-1])
    assert rows[-1]["eligible_ms"] < rows[-2]["book_ms"]
    assert rows[-1]["status"] == "skipped" and rows[-1]["reason"] == "pending_fill"
