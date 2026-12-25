"""A registered public paper market whose tick fails never stops another venue's tick.

HollaEx and Hyperliquid paper runs price, size and charge with the public
terms their last refresh saved, which serve for one day. Older, and with no
refresh, such a run neither buys nor sells. An entry or exit that comes due
is refused with the metadata refusal. A resting stop that a bar crossed cannot
settle, so that venue's tick exits 1 with a fixed line and each of its
unfinished runs journals an incomplete check carrying the refusal, while the
venues after it (Kraken here) still tick and sell. A refresh that breaks off
part way never fails a tick by itself. Once the terms can be read again, the
stop fills on the bar that crossed it, at that bar's price, dated when the
tick settles it; a refused exit is not replayed, and the next exit signal
sells.

The tick, wallets, journal and Outbox are the real ones. Candles come from a
fake fetch and public terms from a fake transport; the home is isolated and
the clock fixed. Nothing here is market performance.
"""

from __future__ import annotations

import http.client
import json
import time
from decimal import Decimal as D

import pytest

from krellbot import cli, run, tls
from krellbot import journal as kb_journal
from krellbot.application import alerts as kb_alerts
from krellbot.config import tick_records
from krellbot.data import expanded_spot
from krellbot.pack import Candle
from krellbot.venues.paper import SLIPPAGE_BPS
from tests.test_expanded_spot_rules import MARKETS, mocked

H = 3_600_000
# The clock of the first tick, in seconds: the terms it saves are fresh until a day later.
T1 = 1_750_000_000
# Bar 0. Bar 1, the newest closed bar at T1, buys on every run.
FIRST = (T1 * 1000 // H - 2) * H
# Past the terms' day of use: bar 26 is the newest closed bar.
LATER = T1 + 25 * 3600
PAIRS = {**MARKETS, "kraken": "SUIUSD"}


def _at(monkeypatch, seconds):
    monkeypatch.setattr(time, "time", lambda: seconds)
    monkeypatch.setattr(time, "time_ns", lambda: int(seconds * 1_000_000_000))


def _bar(index, open_, high, low, close):
    return Candle(FIRST + index * H, D(open_), D(high), D(low), D(close), D(100))


def _history(venue, index):
    """Bar ``index`` of ``venue``.

    Bar 2 crashes through a public market's stop. Kraken stays above its stop
    and closes under its two-bar mean on bar 26, so its exit is due then.
    """
    if venue == "kraken":
        if index < 2:
            return _bar(index, "1.00", "1.21", "0.99", ("1.00", "1.20")[index])
        if index == 26:
            return _bar(index, "1.25", "1.26", "1.19", "1.20")
        return _bar(index, "1.25", "1.26", "1.24", "1.25")
    if index < 2:
        return _bar(index, "80000", "90100", "79900", ("80000", "90000")[index])
    if index == 2:
        return _bar(index, "80000", "80100", "70000", "79500")
    return _bar(index, "79500", "79600", "79400", "79500")


def _fading(venue, index):
    """Bar 26 closes under its two-bar mean and bar 27 lower still, both above the stop."""
    if index == 26:
        return _bar(index, "89000", "89100", "88000", "88000")
    if index == 27:
        return _bar(index, "88000", "88100", "87400", "87500")
    return _history(venue, index) if index < 2 else _bar(index, "90000", "90100", "89900", "90000")


def _fetch_from(history):
    def fetch(venue, pair, tf, transport, *, include_forming=False):
        assert (pair, tf) == (PAIRS[venue], "1h")
        return [history(venue, i) for i in range((time.time_ns() // 1_000_000 - FIRST) // H)]

    return fetch


class _Unreachable:
    """Every call fails as an offline network does: Kraken's SUIUSD keeps its labelled default rules."""

    def __getattr__(self, name):
        def call(*args, **kwargs):
            raise OSError("offline")

        return call


def _terms_break_off(request, timeout):
    raise http.client.IncompleteRead(b"")


def _arm(home, venue):
    doc = {
        "schema_version": 1,
        "id": f"isolated-{venue}",
        "version": "1.0.0",
        "label": "Isolated",
        "author": "krellbot tests",
        "timeframe": "1h",
        "indicators": {"sma2": {"fn": "sma", "src": "close", "len": 2}},
        "entry": ["close", ">", "sma2"],
        "exit": ["close", "<", "sma2"],
        "risk": {"max_account_pct": 25, "stop": {"type": "pct", "pct": 5}},
        "markets": [{"venue": venue, "pair": PAIRS[venue]}],
        **({"venue_registry_version": 2} if venue in MARKETS else {}),
    }
    pack = home / f"{venue}.json"
    pack.write_text(json.dumps(doc), encoding="utf-8")
    assert run.arm_pack(pack, venue=venue, mode="paper", paper_balance=D(1000), home=home) == 0


def _tick(*args, history=_history):
    return cli.cmd_tick(list(args), fetch=_fetch_from(history), transport=_Unreachable())


def _wallet(home, venue):
    return json.loads((home / "run" / f"paper-{venue}.json").read_bytes())


def _sides(home, venue):
    return [fill["side"] for fill in _wallet(home, venue)["recent_fills"]]


def _ticks(home, venue):
    return [
        r["detail"] for r in kb_journal.read_records_lenient(home) if r.get("kind") == "tick" and r["venue"] == venue
    ]


def _bought(home, monkeypatch, venues, history=_history):
    """Every run buys on bar 1, its public market terms fresh."""
    mocked(monkeypatch)
    _at(monkeypatch, T1)
    for venue in venues:
        _arm(home, venue)
    assert _tick(history=history) == 0
    for venue in venues:
        assert _sides(home, venue) == ["buy"]


def test_a_public_market_whose_stop_cannot_settle_never_stops_the_venues_after_it(
    home, fresh_keyring, monkeypatch, capsys
):
    _bought(home, monkeypatch, ["hollaex", "hyperliquid", "kraken"])
    stops = {venue: _wallet(home, venue)["open_orders"] for venue in MARKETS}
    _at(monkeypatch, LATER)
    monkeypatch.setattr(tls, "urlopen", _terms_break_off)
    capsys.readouterr()

    assert _tick() == 1

    # Kraken, ticked after both, still sells on its exit signal.
    assert _sides(home, "kraken") == ["buy", "sell"]
    out = capsys.readouterr().out
    for venue in MARKETS:
        assert f"tick failed: {venue} paper check did not complete" in out
        # It neither bought nor sold: its stop still rests.
        assert _sides(home, venue) == ["buy"] and _wallet(home, venue)["open_orders"] == stops[venue]
        [check] = [detail for detail in _ticks(home, venue) if detail.get("reason") == "check_incomplete"]
        assert check["metadata_refusal"] == "metadata_unavailable" and check["pair"] == MARKETS[venue]
    for text in ("Traceback", "Refresh public paper market terms", "IncompleteRead", str(home)):
        assert text not in out
    # Operations raises the refusal, as it does for a refused entry, and delivers it when notifications are on.
    raised = {(alert.kind, alert.code, alert.venue, alert.pair) for alert in kb_alerts.collect(home, now=LATER)}
    for venue in MARKETS:
        assert ("metadata_refusal", "metadata_unavailable", venue, MARKETS[venue]) in raised


@pytest.mark.parametrize("venue", MARKETS)
def test_a_stop_held_by_stale_terms_fills_on_the_bar_that_crossed_it_once_they_return(
    home, fresh_keyring, monkeypatch, capsys, venue
):
    _bought(home, monkeypatch, [venue])
    [stop] = _wallet(home, venue)["open_orders"]
    _at(monkeypatch, LATER)
    monkeypatch.setattr(tls, "urlopen", _terms_break_off)
    assert _tick("--venue", venue) == 1
    out = capsys.readouterr().out
    assert f"tick failed: {venue} paper check did not complete" in out
    assert "Traceback" not in out and "Refresh public paper market terms" not in out
    assert _wallet(home, venue)["open_orders"] == [stop]

    mocked(monkeypatch)
    _at(monkeypatch, LATER + 3600)
    assert _tick("--venue", venue) == 0
    wallet = _wallet(home, venue)
    [buy, sale] = wallet["recent_fills"]
    assert not wallet["open_orders"] and D(sale["qty"]) == D(buy["managed_qty"])
    # Bar 2 crossed it: the stop, or that bar's lower open, less slippage, on the market's own step.
    crossed = _history(venue, 2)
    rules = expanded_spot.load(home, venue, MARKETS[venue])
    slipped = min(D(stop["stop_price"]), crossed.open) * (1 - D(SLIPPAGE_BPS) / D(10_000))
    assert sale["id"] == f"stop-{MARKETS[venue]}-{crossed.ts_ms}"
    assert D(sale["price"]) == rules.price(slipped)
    # It is dated when the tick settled it, not when bar 2 closed.
    assert sale["ts_ms"] == (LATER + 3600) * 1000


@pytest.mark.parametrize("venue", MARKETS)
def test_a_terms_refresh_that_breaks_off_holds_the_entry_without_failing_the_tick(
    home, fresh_keyring, monkeypatch, capsys, venue
):
    _at(monkeypatch, T1)
    _arm(home, venue)
    monkeypatch.setattr(tls, "urlopen", _terms_break_off)
    assert _tick("--venue", venue) == 0
    [held] = [detail for detail in _ticks(home, venue) if detail.get("metadata_refusal")]
    assert held["metadata_refusal"] == "metadata_unavailable" and held.get("reason") != "check_incomplete"
    assert "tick failed" not in capsys.readouterr().out
    assert not (home / "run" / f"paper-{venue}.json").exists() or not _wallet(home, venue)["recent_fills"]


@pytest.mark.parametrize("venue", MARKETS)
def test_an_exit_refused_while_terms_are_stale_waits_for_the_next_exit_signal(home, fresh_keyring, monkeypatch, venue):
    _bought(home, monkeypatch, [venue], history=_fading)
    _at(monkeypatch, LATER)
    monkeypatch.setattr(tls, "urlopen", _terms_break_off)
    assert _tick("--venue", venue, history=_fading) == 0
    refused = _ticks(home, venue)[-1]
    assert (refused["reason"], refused["exit_qty"], refused["metadata_refusal"]) == (
        "exit",
        "0",
        "metadata_unavailable",
    )
    assert _sides(home, venue) == ["buy"]

    mocked(monkeypatch)
    _at(monkeypatch, LATER + 3600)
    assert _tick("--venue", venue, history=_fading) == 0
    [buy, sale] = _wallet(home, venue)["recent_fills"]
    rules = expanded_spot.load(home, venue, MARKETS[venue])
    # Bar 27's close less slippage, on the market's own step: bar 26's refused exit is not replayed.
    assert sale["side"] == "sell" and D(sale["qty"]) == D(buy["managed_qty"])
    assert D(sale["price"]) == rules.price(_fading(venue, 27).close * (1 - D(SLIPPAGE_BPS) / D(10_000)))


@pytest.mark.parametrize("finished", [True, False])
def test_only_packs_a_failed_public_market_tick_left_unfinished_journal_an_incomplete_check(
    home, fresh_keyring, monkeypatch, capsys, finished
):
    mocked(monkeypatch)
    _at(monkeypatch, T1)
    _arm(home, "hyperliquid")
    [armed] = tick_records(home)

    def fail(home_, venue, venue_obj, reader, mode, *, on_pack_completed=None, tick_lock=None):
        if finished:
            on_pack_completed(armed.pack_id, armed.pair)
        raise RuntimeError(f"broken under {home}")

    monkeypatch.setattr(cli, "_tick_and_summarize", fail)
    assert _tick("--venue", "hyperliquid") == 1
    out = capsys.readouterr().out
    assert "tick failed: hyperliquid paper check did not complete" in out and "broken" not in out
    checks = [detail for detail in _ticks(home, "hyperliquid") if detail.get("reason") == "check_incomplete"]
    unfinished = {"reason": "check_incomplete", "mode": "paper", "exception": "RuntimeError", "pair": "UBTC-USDC"}
    assert checks == ([] if finished else [unfinished])
