"""Paper entry signals remain visible when a hold or a sizing gate prevents a buy."""

import pytest

from krellbot import cli, journal
from krellbot.application.paper import PaperService, project_forward_paper_ledger
from tests.test_entry_size_preview_matches_tick_sizing import _arm, _cache, _real_tick, _sol_like_rules, _tick_records

pytestmark = pytest.mark.usefixtures("fresh_keyring")


@pytest.mark.parametrize(("venue", "pair"), [("kraken", "SOLUSD"), ("coinbase", "ETH-USD")])
@pytest.mark.parametrize("paused", [False, True])
def test_zero_buy_tick_explains_the_signal_in_the_command_and_journal(home, monkeypatch, capsys, venue, pair, paused):
    _sol_like_rules(home, venue, pair, min_notional="100.01")
    _arm(home, venue, pair, balance="1000", cap="10")
    if paused:
        assert PaperService(home=home).pause_entries(venue=venue, pair=pair).ok
    bars = _cache(home, venue, pair, "149", "151.77")
    assert _real_tick(home, venue, bars, monkeypatch) == []
    (record,) = _tick_records(home)
    detail = record["detail"]
    assert detail["reason"] == "entry" and detail["entry_qty"] == "0"
    assert detail["entries_paused"] is paused
    if not paused:
        assert detail["entry_skipped"] == "insufficient_cash"
        (event,) = [e for e in project_forward_paper_ledger(home)["events"] if e["kind"] == "tick"]
        assert event["detail"]["entry_skipped"] == "insufficient_cash"
    why = "new buys were paused" if paused else "not enough cash within the spending limit"
    for line in (capsys.readouterr().out, journal.summarize_record(record)):
        assert f"entry signal, no simulated buy: {why}" in line
        assert "no signal" not in line


@pytest.mark.parametrize(
    ("flags", "message"),
    [
        ({"entries_paused": True, "kill_switch": True}, "kill switch"),
        ({"entry_skipped": "minimum_not_met"}, "below the market minimum"),
        ({"entries_paused": True, "owned_qty_after": "3"}, "new buys were paused, holding 3"),
        ({"entries_paused": True, "stop_qty": "2"}, "stop filled, sold 2"),
        ({"entry_skipped": "minimum_not_met", "entry_qty": "1"}, "bought 1"),
    ],
)
def test_receipts_keep_fills_and_distinguish_the_kill_switch(flags, message):
    record = {"kind": "tick", "detail": {"mode": "paper", "reason": "entry", "entry_qty": "0", **flags}}
    for line in (cli._tick_summary_line(record, "paper"), journal.summarize_record(record)):
        assert message in line
    assert "no simulated buy" not in cli._tick_summary_line(record, "live")
