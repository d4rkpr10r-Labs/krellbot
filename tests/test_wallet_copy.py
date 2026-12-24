"""A public wallet observation is a counterfactual, with no order authority."""

import json
import sqlite3
import threading
from contextlib import closing
from decimal import Decimal, localcontext

import pytest

from krellbot.application import live_gate, wallet_copy
from krellbot.application import wallet_research as research
from krellbot.application.capture import CaptureService
from krellbot.application.watchlist import change_watchlist
from krellbot.predictions.public_http import PredictionReadError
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


def record(home, monkeypatch, clock, at, **book):
    """One capture pass that reads its clock at `clock` and stamps its observation `at`, at most 10 ms earlier.

    Tests that call this pass `broken="no_history"` to `data`, which then records no captures itself.
    """
    monkeypatch.setattr("time.time_ns", lambda: at * 1_000_000)
    assert read_book(home, clock, **book)["captured"] == 1


NO = {"asset": "456", "price": 0.38}
SALE = {"side": "SELL", "price": 0.55}
NO_SALE = {"asset": "456", "side": "SELL", "price": 0.31}


def at(second, **entry):
    """A saved trade dated `second` seconds after the first capture."""
    return {**entry, "timestamp": NOW // 1000 + second}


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


def test_one_copy_experiment_runs_at_a_time_and_every_ending_frees_the_route(tmp_path, setup, monkeypatch):
    query = data(tmp_path, setup, monkeypatch)
    real = wallet_copy.experiment
    started, finish = threading.Event(), threading.Event()

    def slow(*args):
        started.set()
        assert finish.wait(10)
        return real(*args)

    def fail(error):
        def run(*args):
            raise error

        return run

    replies = []
    monkeypatch.setattr(wallet_copy, "experiment", slow)
    running = threading.Thread(target=lambda: replies.append(request(setup, query)))
    running.start()
    try:
        assert started.wait(10)
        # Another experiment is refused at once, and the refusal leaves the running one's hold in place.
        wallets.refused(request(setup, query), 409, "wallet_copy_busy")
        wallets.refused(request(setup, query), 409, "wallet_copy_busy")
    finally:
        finish.set()
        running.join(10)
    assert replies[0][0] == 200 and replies[0][2]["receipts"]
    changed = PredictionReadError(409, "wallet_history_changed", "The wallet history changed. Read it again.")
    for error, status, code in ((changed, 409, "wallet_history_changed"), (OSError(), 503, "wallet_copy_unavailable")):
        monkeypatch.setattr(wallet_copy, "experiment", fail(error))
        wallets.refused(request(setup, query), status, code)
    monkeypatch.setattr(wallet_copy, "experiment", fail(RuntimeError("unexpected")))
    with pytest.raises(RuntimeError, match="unexpected"):
        request(setup, query)
    monkeypatch.setattr(wallet_copy, "experiment", real)
    assert request(setup, query)[2] == replies[0][2]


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


@pytest.mark.parametrize(
    ("size", "percent"),
    [
        ("5.1234567890123", 99),
        # Just short of the next step, the rounding to the ledger's decimals never lifts the size onto it.
        ("5.0799999999999999", 100),
    ],
)
def test_a_finer_source_size_rounds_down_to_the_contract_step(tmp_path, setup, monkeypatch, size, percent):
    query = data(tmp_path, setup, monkeypatch, actions=[{"size": size}], depth="20")
    [row] = request(setup, {**query, "fraction_percent": percent})[2]["receipts"]
    assert row["status"] == "filled" and row["requested"] == row["filled"] == "5.07"


@pytest.mark.parametrize(
    ("side", "price", "limit_cents", "reason", "limit"),
    [
        # A saved price can have 18 decimals, more than the ledger takes. The book is valid, so the copy fills.
        ("BUY", "0.6200000000001", 1, None, "0.63"),
        ("SELL", "0.5500000000001", 1, None, "0.55"),
        # Just short of a grid price, a buy's limit rounds down and a sale's rounds up, never past the rule.
        ("BUY", "0.6199999999999999", 0, "limit_exceeded", None),
        ("SELL", "0.5500000000000001", 0, "limit_exceeded", None),
        ("BUY", "0.625", 0, None, "0.62"),
        ("SELL", "0.545", 0, None, "0.55"),
        # The widest limit stops at the last grid price: below 1 for a buy and above 0 for a sale.
        ("BUY", "0.999999999999999999", 25, None, "0.99"),
        ("SELL", "0.000000000000000001", 25, None, "0.01"),
    ],
)
def test_a_source_price_finer_than_the_grid_never_loosens_the_limit(
    tmp_path, setup, monkeypatch, side, price, limit_cents, reason, limit
):
    trade = {"side": side, "price": price}
    # A sale needs contracts, so a buy fills on the book before it.
    actions = [trade] if side == "BUY" else [{}, at(17, **trade)]
    query = data(tmp_path, setup, monkeypatch, actions=actions, start=50, depth="20")
    receipts = request(setup, {**query, "timing": "historical", "limit_cents": limit_cents})[2]["receipts"]
    assert [row["status"] for row in receipts[:-1]] == ["filled"] * (len(receipts) - 1)
    row = receipts[-1]
    assert row["side"] == side and row["source_price"] == price
    assert row["status"] == ("filled" if reason is None else "skipped")
    assert row["reason"] == reason and row.get("limit_price") == limit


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


@pytest.mark.parametrize(
    ("actions", "depth", "capital", "earlier"),
    [
        # Two 100-contract buys on one book. The first still holds its worst cost, so the second cannot afford it.
        pytest.param([{"size": "100"}, at(3, size="100")], "300", 128, ["filled"], id="buy_holds_cost"),
        # A trade in the other token waits for a pending buy or sale, whichever way that order ends.
        pytest.param([{}, at(4, **NO)], "20", 100, ["filled"], id="other_token_buy"),
        pytest.param([{}, at(17, **SALE), at(19, **NO)], "20", 100, ["filled"] * 2, id="other_token_sale"),
        # A pending sale holds every contract it asked for, though the book has one contract for it.
        pytest.param(
            [{**NO, "size": 20}, at(17, **NO_SALE), at(19, **NO_SALE, size=16)],
            "20",
            100,
            ["filled", "partial"],
            id="sale_holds_request",
        ),
        # A settled buy that filled 2 of 10 contracts lets a sale count on 2 only, while another buy is pending.
        pytest.param(
            [{"size": "10"}, at(17), at(19, **SALE)], "2", 100, ["partial", "skipped"], id="settled_fill_only"
        ),
        # A buy that finds the depth already spent still holds its worst cost until its book arrives.
        pytest.param([{}, at(17), at(19)], "5", 9, ["filled", "skipped"], id="empty_buy"),
    ],
)
def test_a_pending_copy_holds_its_worst_case_until_its_book_arrives(
    tmp_path, setup, monkeypatch, actions, depth, capital, earlier
):
    query = data(tmp_path, setup, monkeypatch, actions=actions, start=50, depth=depth)
    *before, row = request(setup, {**query, "timing": "historical", "capital": capital})[2]["receipts"]
    assert [item["status"] for item in before] == earlier
    assert row["eligible_ms"] < before[-1]["book_ms"] == row["book_ms"]
    assert row["status"] == "skipped" and row["reason"] == "pending_fill"


def test_an_earlier_copy_is_settled_from_the_moment_its_book_arrives(tmp_path, setup, monkeypatch):
    # The first buy is read at once and fills on the second capture. The rest are first read as that book arrives.
    query = data(tmp_path, setup, monkeypatch, start=0, depth="10")
    app, headers, public = setup
    actions = [at(2), at(5, **SALE, size="6"), at(6), at(7, **SALE)]
    public.raw = json.dumps([wallets.trade(conditionId=CONDITION, **entry) for entry in actions]).encode()
    app.state.krellbot.clock = lambda: NOW // 1000 + 15
    [wallet] = wallets.post(app, headers, "refresh")[2]["wallets"]
    app.state.krellbot.clock = lambda: NOW // 1000 + 60
    query.update(history_sha256=wallet["history_sha256"], delay_seconds=0)
    bought, oversold, again, sold = request(setup, query)[2]["receipts"]
    assert bought["status"] == "filled" and bought["book_ms"] == NOW + 14990
    assert oversold["eligible_ms"] == again["eligible_ms"] == sold["eligible_ms"] == NOW + 15000
    # The settled 5 contracts are known, so the ledger itself refuses a sale of 6.
    assert oversold["reason"] == "insufficient_owned_contracts"
    # The second buy is still pending, but the settled 5 are enough for this sale.
    assert again["status"] == "filled" and sold["status"] == "filled" and sold["filled"] == "5"


@pytest.mark.parametrize(("apart", "reason"), [(29999, None), (30000, "gap")])
def test_a_book_at_least_30_seconds_after_the_one_before_it_is_a_gap(tmp_path, setup, monkeypatch, apart, reason):
    # The pass clock runs a little ahead of each observation's own stamp, so the archive records no gap itself.
    query = data(tmp_path, setup, monkeypatch, broken="no_history")
    record(tmp_path, monkeypatch, NOW + 10, NOW)
    record(tmp_path, monkeypatch, NOW + 30005, NOW + apart)
    [row] = request(setup, query)[2]["receipts"]
    assert row["reason"] == reason and row["status"] == ("filled" if reason is None else "skipped")


def test_one_experiment_never_mixes_fills_under_different_contract_rules(tmp_path, setup, monkeypatch):
    query = data(tmp_path, setup, monkeypatch, actions=[{}, at(29)], broken="no_history", start=50)
    for n in range(4):
        stamp = NOW + 15000 * n
        record(tmp_path, monkeypatch, stamp, stamp, depth="20", broken="rule_change" if n >= 2 else "")
    first, later = request(setup, {**query, "timing": "historical"})[2]["receipts"]
    assert first["status"] == "filled" and first["book_ms"] == NOW + 14990
    # Both captures around the later trade carry the new rules. Only the earlier fill tells them apart.
    assert NOW + 30000 < later["eligible_ms"] < NOW + 45000
    assert later["status"] == "skipped" and later["reason"] == "rule_change"


@pytest.mark.parametrize(
    ("clock", "stamp", "reason"),
    [
        # A book stamped at the eligible moment is not later than the trade.
        (NOW + 15010, NOW + 15010, "stale_book"),
        (NOW + 15011, NOW + 15011, None),
        # A book stamped at its own capture time is fresh.
        (NOW + 15020, NOW + 15010, None),
    ],
)
def test_the_book_must_be_later_than_the_trade_and_no_later_than_its_capture(
    tmp_path, setup, monkeypatch, clock, stamp, reason
):
    # First read at the second capture, with no added delay.
    query = data(tmp_path, setup, monkeypatch, broken="no_history", start=15)
    record(tmp_path, monkeypatch, NOW, NOW)
    record(tmp_path, monkeypatch, clock, stamp)
    [row] = request(setup, {**query, "delay_seconds": 0})[2]["receipts"]
    assert row["eligible_ms"] == NOW + 15000 and row["book_ms"] == clock - 10
    assert row["reason"] == reason and row["status"] == ("filled" if reason is None else "skipped")
