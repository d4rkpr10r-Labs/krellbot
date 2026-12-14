"""A public wallet observation is a counterfactual, with no order authority."""

import json
from decimal import Decimal, localcontext

import pytest

from krellbot.application import live_gate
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

    def read(*args):
        if broken == "gap":
            raise TimeoutError()
        sample = capture(*args, transport=transport)
        frame = sample["observations"][0]
        if broken == "fees_unknown":
            frame["fees"] = None
        if broken == "stale_book":
            frame["book"]["observed_at_ms"] = NOW
        if broken == "off_grid":
            frame["book"]["yes_asks"][0]["price"] = "0.619"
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


def request(setup, query, *, auth=True):
    app, headers, _ = setup
    body = json.dumps(query).encode()
    return call(
        app,
        wallets.BASE + "/copy",
        [
            *(headers if auth else headers[:-1]),
            ("Content-Type", "application/json"),
            ("Content-Length", str(len(body))),
        ],
        "POST",
        body,
    )


def test_copy_uses_later_local_depth_without_mutating_a_frozen_workstation(tmp_path, setup, monkeypatch):
    query = data(tmp_path, setup, monkeypatch, depth="2")
    live_gate.engage_kill(tmp_path, reason="private", now=5)
    assert request(setup, query, auth=False)[0] == 403
    for change in (
        {"live": True},
        {"capital": True},
        {"market_id": "../123"},
        {"fraction_percent": 200},
        {"limit_cents": -1},
        {"delay_seconds": True},
        {"timing": "private"},
    ):
        assert request(setup, {**query, **change})[0] == 400
    assert request(setup, {**query, "history_sha256": "b" * 64})[0] == 409
    with localcontext() as ctx:
        ctx.prec = 2
        status, response, report = request(setup, query)
    assert status == 200 and "no-store" in str(response)
    assert report == request(setup, query)[2]
    assert report["basis"] == "paper_copy_v1" and report["cash_currency"] == "pUSD"
    assert len(report["result_sha256"]) == len(report["recording_sha256"]) == 64
    [row] = report["receipts"]
    assert row["status"] == "partial" and row["filled"] == "2" and Decimal(row["fee"]) > 0
    assert row["eligible_ms"] == NOW + 4000 and row["book_ms"] == NOW + 14990
    assert row["side"] == "BUY" and row["leg"] == "yes"
    assert Decimal(report["cash"]) == 100 - Decimal("1.24") - Decimal(row["fee"])
    assert "private" not in str(report) and wallets.ADDRESS not in str(report)
    assert live_gate.kill_state(tmp_path).engaged and not (tmp_path / "ops.sqlite").exists()
    assert len(setup[2].requests) == 1


@pytest.mark.parametrize(
    ("failure", "entry", "change", "reason"),
    [
        ("no_history", {}, {}, "no_history"),
        ("gap", {}, {}, "gap"),
        ("rule_change", {}, {}, "rule_change"),
        ("stale_book", {}, {}, "stale_book"),
        ("fees_unknown", {}, {}, "fees_unknown"),
        ("off_grid", {}, {}, "invalid_book"),
        ("", {"conditionId": "0x" + "e" * 64}, {}, "different_condition"),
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
