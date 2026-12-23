"""Paper and backtest entry locks consume the same attributed closed-trade evidence."""

import json
from decimal import Decimal
from pathlib import Path

import pytest
from fakes.live_grant import write_grant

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


def valid(venue="kraken", pair=fixture.PAIR):
    """The fixture pack, lint-valid and unprotected, deciding exactly as the fixture does on these bars."""
    data = fixture._pack(venue, pair)
    data["indicators"] = {"sma2": {"fn": "sma", "src": "close", "len": 2}}
    data["exit"] = {"any": [data["exit"], ["sma2", "<", 1]]}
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


@pytest.mark.parametrize("name", sorted(RULES))
def test_a_bar_close_backtest_and_paper_hold_the_same_bars_after_a_stop(home, name):
    data = pack(**{name: RULES[name]})
    arm = fixture._arm(home)
    Path(arm.pack_path).write_text(json.dumps(data))
    closes = ("10", "12", "12", "5", "12", "10", "12", "12")
    for i in range(1, len(closes)):
        fixture._Paper(home).tick(*closes[: i + 1], at=fixture.T0 + i * 3600)
    engine = Backtester(
        data, fixture._bars(*closes), starting_cash=fixture.STARTING_CASH, fee_bps=40, fill_model="bar_close"
    )
    rows = engine.run()
    paper_buys = [i for i in range(1, len(closes)) if Decimal(fixture._bar_record(home, i)["entry_qty"]) > 0]
    # Both buy on the signal bar's close, stop on bar 3 and wait out the same lock.
    assert [row.t for row in rows if row.fill and row.fill["side"] == "buy"] == paper_buys == [1, 6]
    for i in range(1, len(closes)):
        assert fixture._bar_record(home, i)["protections"] == engine.protections[i]
    assert engine.protections[4]["locks"] == [{"rule": name, "resume_ms": 6 * fixture.H}]


def test_a_pack_without_protections_never_reaches_the_protection_code(home, monkeypatch):
    from krellbot.backtest import engine as engine_module
    from krellbot.run import protections as paper_protections
    from tests import test_research_trace_fills as research

    def unreachable(*_args, **_kwargs):
        raise AssertionError("a pack without risk.protections reached the protection code")

    monkeypatch.setattr(paper_protections, "paper_status", unreachable)
    monkeypatch.setattr(engine_module, "assess", unreachable)
    monkeypatch.setattr(Backtester, "_record_protection_fills", unreachable)
    data = valid()
    assert "protections" not in data["risk"] and lint.check(data) == []
    arm = fixture._arm(home)
    Path(arm.pack_path).write_text(json.dumps(data))
    closes = ("10", "12", "12", "5", "12", "10", "12", "12")
    for i in range(1, len(closes)):
        fixture._Paper(home).tick(*closes[: i + 1], at=fixture.T0 + i * 3600)
    assert all("protections" not in record["detail"] for record in fixture._records(home))
    for model in ("next_open", "bar_close"):
        engine = Backtester(
            data, fixture._bars(*closes), starting_cash=fixture.STARTING_CASH, fee_bps=40, fill_model=model
        )
        engine.run()
        assert engine.protections == []
    bars = fixture._bars(*closes)
    path, csv = research._write_inputs(home, [(b.ts_ms, b.open, b.high, b.low, b.close) for b in bars])
    path.write_text(json.dumps(data))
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
    assert all("protections" not in row for row in result.detail["trace"])


def test_a_recurring_plan_carries_its_checked_protections_to_the_tick():
    from krellbot.pack.spot_plan import recurring_plan, signal_rules
    from tests import test_recurring_spot_orders as recurring

    data = recurring.plan()
    data["risk"]["protections"] = {"version": 1, **RULES}
    assert lint.check_document(data) == [] and recurring_plan(data)
    assert signal_rules(data)["risk"]["protections"] == data["risk"]["protections"]
    data["risk"]["protections"]["stoploss_guard"] = {"lock_bars": 1, "trades": 2, "stops": 3}
    assert lint.check_document(data)


@pytest.mark.usefixtures("fresh_keyring")
@pytest.mark.parametrize("protected", [True, False])
def test_a_lock_skips_each_due_installment_and_never_buys_it_later(home, monkeypatch, protected):
    from tests import test_recurring_spot_orders as recurring

    data = recurring.plan(every=1, cap="100")
    if protected:
        data["risk"]["protections"] = {"version": 1, "cooldown": {"lock_bars": 2}}
    recurring.arm(home, data)
    closes = ("10", "10", "9", "10", "10", "10")  # Bar 3's low reaches the stop under both installments.
    receipts = [recurring.step(home, monkeypatch, *closes[:n]) for n in range(1, len(closes) + 1)]
    after_stop = (
        [("skipped", "cooldown", "25"), ("skipped", "cooldown", "25"), ("filled", "filled", "25")]
        if protected
        else [("filled", "filled", "25"), ("filled", "filled", "25"), ("skipped", "cap_reached", "0")]
    )
    assert [(row["outcome"], row["reason"], row["budget"]) for row in receipts] == [
        ("filled", "filled", "25"),
        ("filled", "filled", "25"),
        ("skipped", "protection", "25"),
        *after_stop,
    ]
    assert receipts[-1]["missed_slots"] == 0
    sides = [fill["side"] for fill in recurring.fixture._wallet(home, "kraken")["recent_fills"]]
    assert sides == (["buy", "buy", "sell", "buy"] if protected else ["buy", "buy", "sell", "buy", "buy"])
    if protected:
        bar = recurring.fixture.T0_MS + 4 * recurring.fixture.HOUR_MS
        (locked,) = [r["detail"] for r in recurring.fixture._tick_records(home) if r["bar_ts"] == bar]
        assert locked["protections"] == {
            "version": 1,
            "status": "locked",
            "reason": "cooldown",
            "locks": [{"rule": "cooldown", "resume_ms": bar + 2 * recurring.fixture.HOUR_MS}],
        }


@pytest.mark.usefixtures("fresh_keyring")
def test_missing_evidence_skips_installments_while_the_stop_rises_and_the_exit_sells(home, monkeypatch):
    from tests import test_recurring_spot_orders as recurring

    data = {**recurring.plan(every=1, cap="100"), "exit": ["close", "<", "sma2"]}
    data["risk"]["protections"] = {"version": 1, "cooldown": {"lock_bars": 2}}
    recurring.arm(home, data)
    assert recurring.step(home, monkeypatch, "10")["outcome"] == "filled"
    monkeypatch.setattr(fixture.run.kb_daily_loss, "read_states", lambda *_: None)
    held = recurring.step(home, monkeypatch, "10", "11")
    assert (held["outcome"], held["reason"]) == ("skipped", "protection_unavailable")
    (stop,) = recurring.fixture._wallet(home, "kraken")["open_orders"]
    assert Decimal(stop["stop_price"]) == Decimal(11) * Decimal("0.95")  # Raised, although nothing was bought.
    exit_tick = recurring.check(home, monkeypatch, "10", "11", "10.5")  # Below its two-bar average: exit.
    assert (exit_tick["reason"], Decimal(exit_tick["exit_qty"])) == ("exit", Decimal(stop["qty"]))
    assert exit_tick["protections"]["status"] == "unknown"
    wallet = recurring.fixture._wallet(home, "kraken")
    assert Decimal(wallet["balances"]["SUI"]) == 0 and not wallet["open_orders"]


@pytest.mark.parametrize("damage", [b"{not json", b'{"arms": []}'])
def test_a_damaged_loss_ledger_holds_the_next_buy_and_never_the_exit(home, damage):
    arm = fixture._arm(home)
    data = pack(**RULES)
    data["exit"] = ["sma2", "<", 11]
    Path(arm.pack_path).write_text(json.dumps(data))
    paper = fixture._Paper(home)
    paper.tick("10", "13", at=fixture.T0)
    assert len(paper.buys()) == 1
    ledger = home / "run" / "daily-loss-kraken.json"
    ledger.write_bytes(damage)
    paper.tick("10", "13", "8", at=fixture.T0 + 3600)
    assert paper.fills()[-1]["side"] == "sell"
    paper.tick("10", "13", "8", "15", at=fixture.T0 + 7200)
    record = fixture._bar_record(home, 3)
    assert (record["intent_refused"], record["protections"]["status"]) == ("protection_unavailable", "unknown")
    assert len(paper.buys()) == 1
    assert ledger.read_bytes() == damage  # Left as it is, never rebuilt from what the tick could read.


def test_unknown_evidence_never_holds_the_stop_repair(home, monkeypatch):
    arm = fixture._arm(home)
    Path(arm.pack_path).write_text(json.dumps(pack(**RULES)))
    fixture._Paper(home).tick("10", "12", at=fixture.T0)
    wallet = home / "run" / "paper-kraken.json"
    state = json.loads(wallet.read_text(encoding="utf-8"))
    (bought,) = [fill for fill in state["recent_fills"] if fill["side"] == "buy"]
    state["open_orders"] = []  # The position is owned with no stop resting.
    wallet.write_text(json.dumps(state), encoding="utf-8")
    monkeypatch.setattr(fixture.run.kb_daily_loss, "read_states", lambda *_: None)
    paper = fixture._Paper(home)
    paper.tick("10", "12", "12", at=fixture.T0 + 3600)
    assert fixture._bar_record(home, 2)["protections"]["status"] == "unknown"
    (stop,) = paper.open_orders()
    assert Decimal(stop["qty"]) == Decimal(str(bought["qty"]))


@pytest.fixture(params=["kraken", "coinbase"])
def live(request, home, monkeypatch, live_capable_release):
    """A live arm of a protected pack, without a loss limit, on a fake exchange holding external units."""
    monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "1")
    cls = fixture.LIVE[request.param]
    write_grant(home, venue=cls.venue, pair=cls.pair)
    arm = fixture._arm(home, venue=cls.venue, pair=cls.pair, mode="live", starting_cash=fixture.LIVE_CASH)
    data = valid(cls.venue, cls.pair)
    data["risk"]["protections"] = {"version": 1, "cooldown": {"lock_bars": 2}}
    assert lint.check(data) == []
    Path(arm.pack_path).write_text(json.dumps(data))
    return cls(home)


def test_a_live_arm_never_buys_past_protections_it_cannot_evaluate(live):
    assert fixture._live_tick(live, "10", "12", at=fixture.T0) == 0  # An entry signal on a flat arm.
    record = fixture._bar_record(live.home, 1)
    assert record["intent_refused"] == "protection_unavailable"
    assert record["protections"]["status"] == "unknown"
    assert live.buys() == []


def test_a_protected_live_arm_still_exits_and_reconciles_its_exit(live):
    fixture._seed_live_buy(live)
    exit_coid = fixture._coid(2, "exit", venue=live.venue, pair=live.pair)
    assert fixture._live_tick(live, "10", "12", "8.5", at=fixture.T0) == 0  # An exit signal: the exit sells.
    assert live.exits() == [(exit_coid, live.qty)]
    assert fixture._live_tick(live, "10", "12", "8.5", "8", at=fixture.T0 + 3_600) == 0  # Its outcome settles.
    settled = [r["detail"] for r in fixture._records(live.home) if r["detail"].get("resolved_coid")]
    assert [Decimal(detail["exit_qty"]) for detail in settled] == [live.qty]
    assert fixture._live_tick(live, "10", "12", "8.5", "8", "12", at=fixture.T0 + 7_200) == 0  # An entry signal.
    assert fixture._bar_record(live.home, 4)["intent_refused"] == "protection_unavailable"
    assert live.buys() == []
    assert live.base_balance() == 100  # External units untouched.


@pytest.mark.usefixtures("fresh_keyring")
def test_a_stopped_protected_run_keeps_its_managed_stop_and_exit_without_evidence(home, monkeypatch):
    from krellbot.application.paper import PaperService
    from tests import test_recurring_spot_orders as recurring

    data = {**recurring.plan(every=1, cap="100"), "exit": ["close", "<", "sma2"]}
    data["risk"]["protections"] = {"version": 1, "cooldown": {"lock_bars": 2}}
    recurring.arm(home, data)
    assert recurring.step(home, monkeypatch, "10")["outcome"] == "filled"
    assert PaperService(home=home).disarm(venue="kraken", pair="SUIUSD").ok
    monkeypatch.setattr(fixture.run.kb_daily_loss, "read_states", lambda *_: None)
    managed = recurring.check(home, monkeypatch, "10", "11")
    assert (managed["installment"]["reason"], managed["protections"]["status"]) == ("paused", "unknown")
    (stop,) = recurring.fixture._wallet(home, "kraken")["open_orders"]
    assert Decimal(stop["stop_price"]) == Decimal(11) * Decimal("0.95")
    exit_tick = recurring.check(home, monkeypatch, "10", "11", "10.5")  # Below its two-bar average: exit.
    assert (exit_tick["reason"], Decimal(exit_tick["exit_qty"])) == ("exit", Decimal(stop["qty"]))
    wallet = recurring.fixture._wallet(home, "kraken")
    assert Decimal(wallet["balances"]["SUI"]) == 0 and not wallet["open_orders"]
