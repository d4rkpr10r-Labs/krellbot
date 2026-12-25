"""Only prices made while the market was open, in the provider's own unit, feed discovery and wallet copies."""

import pytest

from krellbot.application import discovery
from krellbot.application.capture import CaptureService
from krellbot.predictions.replay import _digest
from tests import test_wallet_copy as wallet
from tests.test_observation_capture import NOW, sample, watch

setup = wallet.setup


def _pair(home, *, bad=None, index=1):
    """Two Kalshi captures 15 s apart of a market open from NOW to NOW + 16 s. Capture `index` carries `bad`."""
    watch(home)

    def read(_, provider, key):
        snapshot = sample(key, now, close=16_000)
        frame = snapshot["observations"][0]
        frame["market"]["open_ts_ms"] = NOW
        if bad == "unit":
            frame["market"]["payoff"]["currency"] = "pUSD"
        if now != NOW:
            for side, price in (("yes_bids", "0.28"), ("yes_asks", "0.30"), ("no_bids", "0.70"), ("no_asks", "0.72")):
                frame["book"][side][0]["price"] = price
        if now == NOW + index * 15_000:
            if bad in ("market", "book"):
                frame[bad]["observed_at_ms"] = NOW - 1
            elif bad == "label":
                frame["market"]["result"] = "yes"
        return snapshot

    service = CaptureService(home, reader=read, clock_ms=lambda: now)
    for now in (NOW, NOW + 15_000):
        assert service.run_once({"kalshi": 1})["captured"] == 1
    tape = service.recording("kalshi", "KX-0")
    # The window a trial would name if both captures counted.
    pin = {"provider": "kalshi", "market_id": "KX-0", "sequence": 2, "evidence_sha256": _digest(tape)}
    [row] = discovery.feed(home, now)["items"]
    return row, pin


@pytest.mark.parametrize(
    ("bad", "reason", "matches"),
    [
        ("market", "not_open", []),
        ("book", "depth_unknown", ["new", "closing_soon"]),
        ("unit", "not_open", []),
        ("label", "not_open", []),
    ],
)
def test_a_latest_price_read_before_opening_or_in_another_unit_offers_no_midpoint_or_trial(
    tmp_path, bad, reason, matches
):
    row, pin = _pair(tmp_path, bad=bad)
    assert row["midpoint"] is row["change_points"] is row["trial"] is None
    assert row["reason"] == reason and row["matches"] == matches
    with pytest.raises(ValueError, match="evidence_changed"):
        discovery.trial(tmp_path, NOW + 15_000, pin)


@pytest.mark.parametrize("bad", ["market", "book", "label"])
def test_an_earlier_price_read_before_opening_ends_the_window_but_keeps_the_latest_quote(tmp_path, bad):
    row, pin = _pair(tmp_path, bad=bad, index=0)
    assert row["midpoint"] == "0.29" and row["reason"] == "need_comparable_book"
    assert row["change_points"] is row["trial"] is None and "mover" not in row["matches"]
    with pytest.raises(ValueError, match="evidence_changed"):
        discovery.trial(tmp_path, NOW + 15_000, pin)


def test_a_price_read_at_the_opening_millisecond_counts_until_the_closing_millisecond(tmp_path):
    row, pin = _pair(tmp_path)
    assert row["trial"] == pin and row["change_points"] == "-12" and row["from_ms"] == NOW
    assert discovery.trial(tmp_path, NOW + 15_999, pin)["report"]["observation_count"] == 2
    [closed] = discovery.feed(tmp_path, NOW + 16_000)["items"]
    assert closed["reason"] == "not_open" and closed["trial"] is closed["midpoint"] is None
    with pytest.raises(ValueError, match="evidence_changed"):
        discovery.trial(tmp_path, NOW + 16_000, pin)


def _wallet_query(home, setup, monkeypatch, case):
    """One BUY copy. Observed timing decides at NOW + 4 s, historical 1 ms earlier. The capture after it is at NOW + 15 s."""
    capture = wallet.capture

    def read(*args, **kwargs):
        snapshot = capture(*args, **kwargs)
        frame = snapshot["observations"][0]
        market = frame["market"]
        market["open_ts_ms"] = NOW + {"book": 14_995, "intent": 4001}.get(case, 4000)
        if case in ("close", "at_open"):
            market["close_ts_ms"] = NOW + {"close": 15_000, "at_open": 15_001}[case]
        if case == "unit":
            market["payoff"]["currency"] = "USD"
        if frame["captured_at_ms"] == NOW + 15_000:
            if case == "market":
                market["observed_at_ms"] = NOW + 3999
            elif case == "missing":
                frame["book"] = None
            elif case == "stale":
                frame["book"]["observed_at_ms"] = NOW + 3999
        return snapshot

    monkeypatch.setattr(wallet, "capture", read)
    query = wallet.data(home, setup, monkeypatch)
    if case == "historical":
        query["timing"] = "historical"
    return query


@pytest.mark.parametrize(
    ("case", "reason", "eligible"),
    [
        ("book", "market_unavailable", NOW + 4000),
        ("market", "market_unavailable", NOW + 4000),
        ("intent", "market_unavailable", NOW + 4000),
        ("historical", "market_unavailable", NOW + 3999),
        ("close", "market_unavailable", NOW + 4000),
        ("unit", "market_unavailable", NOW + 4000),
        ("missing", "missing_depth", NOW + 4000),
        ("stale", "stale_book", NOW + 4000),
    ],
)
def test_a_copy_decided_or_priced_outside_the_session_is_skipped_without_paper_cash(
    tmp_path, setup, monkeypatch, case, reason, eligible
):
    query = _wallet_query(tmp_path, setup, monkeypatch, case)
    status, _, report = wallet.request(setup, query)
    assert status == 200 and report["cash"] == "100" and report["position"] is None
    [receipt] = report["receipts"]
    assert receipt["status"] == "skipped" and receipt["reason"] == reason
    assert receipt["filled"] == receipt["fee"] == "0" and receipt["eligible_ms"] == eligible
    if case == "unit":
        [row] = discovery.feed(tmp_path, NOW + 30_000)["items"]
        assert row["trial"] is row["midpoint"] is None and row["reason"] == "not_open"


def test_a_copy_decided_at_opening_fills_at_a_quote_captured_a_millisecond_before_close(tmp_path, setup, monkeypatch):
    query = _wallet_query(tmp_path, setup, monkeypatch, "at_open")
    status, _, report = wallet.request(setup, query)
    [receipt] = report["receipts"]
    assert status == 200 and receipt["status"] == "filled"
    assert receipt["eligible_ms"] == NOW + 4000 and receipt["book_ms"] == NOW + 14_990
