"""Paper and backtest entry locks consume the same attributed closed-trade evidence."""

import json
from pathlib import Path

import pytest

from krellbot.backtest.engine import Backtester
from krellbot.pack import lint
from tests import test_daily_loss_limit_holds_entries as fixture

RULES = {
    "cooldown": {"lock_bars": 2},
    "stoploss_guard": {"lock_bars": 2, "trades": 3, "stops": 1},
    "drawdown_lock": {"lock_bars": 2, "trades": 5, "max_drawdown_bps": 1000},
    "low_profit_lock": {"lock_bars": 2, "trades": 1, "min_profit_bps": 10},
}


def pack(**rules):
    data = fixture._pack()
    data["indicators"] = {"sma2": {"fn": "sma", "src": "close", "len": 2}}
    data["exit"] = ["sma2", "<", 1]
    data["risk"]["protections"] = {"version": 1, **rules}
    return data


def test_protections_are_bounded_pack_data():
    assert lint.check(pack(**RULES)) == []
    for invalid in (
        {},
        {"unknown": {}},
        {"cooldown": {"lock_bars": False}},
        {"cooldown": {"lock_bars": 1001}},
        {"stoploss_guard": {"lock_bars": 1, "trades": 2, "stops": 3}},
        {"low_profit_lock": {"lock_bars": 1, "trades": 0, "min_profit_bps": 5}},
        {"drawdown_lock": {"lock_bars": 5, "trades": 1, "max_drawdown_bps": -1}},
    ):
        assert lint.check(pack(**invalid)), invalid


@pytest.mark.parametrize("name", sorted(RULES))
def test_stop_blocks_reentry_then_unlocks_same_bar_in_paper_and_backtest(home, name):
    data = pack(**{name: RULES[name]})
    arm = fixture._arm(home)
    Path(arm.pack_path).write_text(json.dumps(data))
    # Enter at 12 on paper and on the next open in backtest, then stop out on bar 3.
    closes = ("10", "12", "12", "5", "12", "10", "12", "12")
    for i in range(1, len(closes)):
        paper = fixture._Paper(home)
        paper.tick(*closes[: i + 1], at=fixture.T0 + i * 3600)
    assert len(paper.buys()) == 2
    assert fixture._bar_record(home, 4)["intent_refused"] == name
    assert fixture._bar_record(home, 6)["intent_refused"] is None
    engine = Backtester(data, fixture._bars(*closes), starting_cash=fixture.STARTING_CASH, fee_bps=40)
    rows = engine.run()
    assert [row.t for row in rows if row.fill and row.fill["side"] == "buy"] == [2, 7]
    for i in (3, 4, 5, 6):
        assert fixture._bar_record(home, i)["protections"] == engine.protections[i]
    assert engine.protections[4]["locks"] == [{"rule": name, "resume_ms": 6 * fixture.H}]
    assert engine.protections[6]["status"] == "clear"


def test_research_bar_trace_distinguishes_signal_and_entry_protection(home):
    from tests import test_research_trace_fills as research

    bars = fixture._bars("10", "12", "12", "5", "12", "10", "12", "12")
    path, csv = research._write_inputs(home, [(b.ts_ms, b.open, b.high, b.low, b.close) for b in bars])
    path.write_text(json.dumps(pack(**RULES)))
    result = research.ResearchService(home=home).run(
        research.ResearchRequest(
            pack_path=path,
            dataset_csv=csv,
            venue="kraken",
            pair=fixture.PAIR,
            starting_cash=fixture.STARTING_CASH,
            fee_bps=40,
            slippage_bps=0,
            slippage_mult=1.0,
        )
    )
    assert result.ok, result.refusal
    row = result.detail["trace"][4]
    assert row["target"]["reason"] == "entry"
    assert {lock["rule"] for lock in row["protections"]["locks"]} == set(RULES)
    assert set(result.legacy_receipt) == research.RECEIPT_KEYS


def test_missing_cash_evidence_never_blocks_exit_and_holds_next_buy(home, monkeypatch):
    arm = fixture._arm(home)
    data = pack(**RULES)
    data["exit"] = ["sma2", "<", 11]
    Path(arm.pack_path).write_text(json.dumps(data))
    paper = fixture._Paper(home)
    paper.tick("10", "13", at=fixture.T0)
    assert len(paper.buys()) == 1
    monkeypatch.setattr(fixture.run.kb_daily_loss, "read_states", lambda *_: None)
    paper.tick("10", "13", "8", at=fixture.T0 + 3600)
    assert paper.fills()[-1]["side"] == "sell"
    paper.tick("10", "13", "8", "15", at=fixture.T0 + 7200)
    assert fixture._bar_record(home, 3)["intent_refused"] == "protection_unavailable"
    assert len(paper.buys()) == 1


def test_rolling_trade_windows_count_only_stops_and_include_fee_losses():
    from decimal import Decimal

    from krellbot.domain.protections import Close, assess

    rules = pack(
        stoploss_guard={"trades": 2, "stops": 2, "lock_bars": 3},
        low_profit_lock={"trades": 2, "min_profit_bps": 0, "lock_bars": 1},
        drawdown_lock={"trades": 2, "max_drawdown_bps": 100, "lock_bars": 1},
    )["risk"]["protections"]

    def locks(*rows):
        trades = [Close(i, Decimal(net), stop) for i, (net, stop) in enumerate(rows)]
        return [
            item["rule"]
            for item in assess(rules, trades, capital=Decimal(100), bar_ms=len(rows) - 1, period_ms=1)["locks"]
        ]

    assert locks(("-0.2", True)) == []
    assert locks(("0.1", False), ("-0.11", True)) == ["low_profit_lock"]
    assert locks(("1", True), ("-1", True)) == ["stoploss_guard", "drawdown_lock"]
    assert locks(("-100", True), ("3", False), ("4", False)) == []


def test_bar_close_timing_prevents_same_model_refill_on_cooldown(home):
    data = pack(cooldown={"lock_bars": 2})
    data["exit"] = ["sma2", "<", 11]
    arm = fixture._arm(home)
    Path(arm.pack_path).write_text(json.dumps(data))
    prices = ("10", "13", "8", "15", "10", "14")
    paper = fixture._Paper(home)
    for i in range(1, len(prices)):
        paper.tick(*prices[: i + 1], at=fixture.T0 + i * 3600)
    engine = Backtester(
        data, fixture._bars(*prices), starting_cash=fixture.STARTING_CASH, fee_bps=40, fill_model="bar_close"
    )
    records = engine.run()
    assert [row.t for row in records if row.fill and row.fill["side"] == "buy"] == [1, 5]
    assert len(paper.buys()) == 2
    assert fixture._bar_record(home, 3)["protections"] == engine.protections[3]


@pytest.mark.parametrize("already_protected", [True, False])
def test_stop_and_reentry_never_create_permanent_protection_holds(home, monkeypatch, already_protected):
    from dataclasses import replace
    from decimal import Decimal

    data = pack(stoploss_guard={"trades": 3, "stops": 2, "lock_bars": 2})
    arm = fixture._arm(home)
    paper = fixture._Paper(home)
    original = fixture._bars

    def stop_bar(*closes):
        bars = original(*closes)
        if len(bars) > 3:
            bars[3] = replace(bars[3], low=Decimal(4))
        return bars

    monkeypatch.setattr(fixture, "_bars", stop_bar)
    prices = ("10", "12", "10", "12", "10", "13")
    for i in range(1, len(prices)):
        if i == 1 and already_protected or i == 4:
            Path(arm.pack_path).write_text(json.dumps(data))
        paper.tick(*prices[: i + 1], at=fixture.T0 + i * 3600)
    stopped = fixture._bar_record(home, 3)
    assert Decimal(stopped["stop_qty"]) > 0
    if already_protected:
        assert Decimal(stopped["entry_qty"]) == 0
        assert stopped["intent_refused"] == "same_bar_stop"
    else:
        assert Decimal(stopped["entry_qty"]) > 0
    assert fixture._bar_record(home, 5)["protections"]["status"] == "clear"
