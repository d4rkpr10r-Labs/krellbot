"""Paper and backtest entry locks consume the same attributed closed-trade evidence."""

import json
from decimal import ROUND_FLOOR, Decimal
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
# The reason a closed trade whose result the run cannot establish holds entries under.
UNVERIFIED = "closed_trade_unverified"
# The reason entries are held while the evidence the rules read cannot be read at all.
UNREADABLE = "protection_state_unreadable"
# Bar 1 buys, bar 2 exits, then every bar signals an entry.
FLIP = ("10", "12", "8", "12", "12", "12", "12", "12")
# Bar 1 buys with its stop at 6, bar 3's low of 4 fills that stop, then every bar signals an entry.
STOP = ("10", "12", "12", "5", "12", "12", "12", "12")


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


def flipping(protected=True, **rules):
    """Enters on any close above 11 while flat, exits on any close below 9; a two-bar cooldown unless told."""
    data = pack(**(rules or {"cooldown": {"lock_bars": 2}}))
    data["entry"] = ["close", ">", 11]
    data["exit"] = {"any": [["close", "<", 9], ["sma2", "<", 1]]}
    if not protected:
        del data["risk"]["protections"]
    assert lint.check(data) == []
    return data


def _journal(home):
    (path,) = sorted((home / "journal").glob("*.jsonl"))
    return path, path.read_text(encoding="utf-8").splitlines(keepends=True)


def _of_bar(line, bar):
    record = json.loads(line)
    return record.get("pack") == fixture.PACK_ID and record.get("bar_ts") == bar * fixture.H


def _lose_record(home, bar):
    """The tick record of ``bar`` never reached the journal, although the wallet kept what that tick did."""
    path, lines = _journal(home)
    assert any(_of_bar(line, bar) for line in lines)
    path.write_text("".join(line for line in lines if not _of_bar(line, bar)), encoding="utf-8")


def _tear_last_record(home, bar):
    """The write of ``bar``'s record stopped part-way: the journal ends in half a line, with no newline."""
    path, lines = _journal(home)
    assert _of_bar(lines[-1], bar)
    path.write_text("".join(lines[:-1]) + lines[-1][: len(lines[-1]) // 2], encoding="utf-8")


def _double_stop(home, bar, how):
    """``bar``'s stop sale is in the journal twice: its record twice, or its record at twice the quantity."""
    path, lines = _journal(home)
    (index,) = [i for i, line in enumerate(lines) if _of_bar(line, bar)]
    if how == "line":
        lines.insert(index, lines[index])
    else:
        record = json.loads(lines[index])
        record["detail"]["stop_qty"] = str(Decimal(record["detail"]["stop_qty"]) * 2)
        lines[index] = json.dumps(record, separators=(",", ":"), ensure_ascii=False) + "\n"
    path.write_text("".join(lines), encoding="utf-8")


def _bought(home, bars):
    """The bars among ``bars`` whose tick record bought."""
    return [i for i in bars if Decimal(fixture._bar_record(home, i)["entry_qty"]) > 0]


def _unverified_until(resume_ms, rule="cooldown"):
    return {
        "version": 1,
        "status": "locked",
        "reason": UNVERIFIED,
        "locks": [{"rule": rule, "resume_ms": resume_ms, "reason": UNVERIFIED}],
    }


def _no_protection_code_ran(home):
    return all("protections" not in record["detail"] for record in fixture._records(home))


def _paper_run(where, monkeypatch, closes, packs, *, until=None):
    """Tick ``closes`` bar by bar, through bar ``until``, in a fresh home; ``packs(bar)`` is the pack then."""
    where.mkdir()
    monkeypatch.setenv("KRELLBOT_HOME", str(where))
    arm = fixture._arm(where)
    for i in range(1, (until or len(closes) - 1) + 1):
        Path(arm.pack_path).write_text(json.dumps(packs(i)))
        fixture._Paper(where).tick(*closes[: i + 1], at=fixture.T0 + i * 3600)
    return where


def _wallet_fills(where):
    return json.loads((where / "run" / "paper-kraken.json").read_text(encoding="utf-8"))["recent_fills"]


def _fee_inclusive(fills):
    """The quote a round trip made, each fill net of the venue's 40 bps fee."""
    net = Decimal(0)
    for fill in fills:
        notional = Decimal(str(fill["qty"])) * Decimal(str(fill["price"]))
        net += notional * (1 - fixture.KRAKEN_FEE) if fill["side"] == "sell" else -notional * (1 + fixture.KRAKEN_FEE)
    return net


def _bps_around(net):
    """The whole basis points of starting cash just below and just above ``net``."""
    exact = net * 10000 / fixture.STARTING_CASH
    below = exact.to_integral_value(rounding=ROUND_FLOOR)
    assert below < exact < below + 1, "the net is a whole basis point: these bars cannot tell the fees apart"
    return int(below), int(below) + 1


def _threshold(rule, bps):
    field = {"low_profit_lock": "min_profit_bps", "drawdown_lock": "max_drawdown_bps"}[rule]
    return {rule: {"lock_bars": 2, "trades": 1, field: bps}}


def _locking_bps(rule, net, locks):
    """A threshold that locks after a trade of ``net`` when ``locks``, and the nearest one that does not."""
    below, above = _bps_around(net)
    if rule == "low_profit_lock":  # Locks while the trade made less than the threshold.
        return above if locks else below
    return -above if locks else -below  # Locks at a drawdown of the threshold or more.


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
    assert fixture._bar_record(home, 3)["intent_refused"] == UNREADABLE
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
    assert (held["outcome"], held["reason"]) == ("skipped", UNREADABLE)
    (stop,) = recurring.fixture._wallet(home, "kraken")["open_orders"]
    assert Decimal(stop["stop_price"]) == Decimal(11) * Decimal("0.95")  # Raised, although nothing was bought.
    exit_tick = recurring.check(home, monkeypatch, "10", "11", "10.5")  # Below its two-bar average: exit.
    assert (exit_tick["reason"], Decimal(exit_tick["exit_qty"])) == ("exit", Decimal(stop["qty"]))
    assert exit_tick["protections"]["status"] == "unknown"
    wallet = recurring.fixture._wallet(home, "kraken")
    assert Decimal(wallet["balances"]["SUI"]) == 0 and not wallet["open_orders"]


@pytest.mark.parametrize("damage", [b"{not json", b'{"arms": []}'])
def test_a_damaged_loss_ledger_holds_new_buys_until_it_is_moved_aside_and_never_the_exit(home, damage):
    arm = fixture._arm(home)
    Path(arm.pack_path).write_text(json.dumps(flipping()))
    paper = fixture._Paper(home)
    paper.tick(*FLIP[:2], at=fixture.T0 + 3600)
    assert len(paper.buys()) == 1
    ledger = home / "run" / "daily-loss-kraken.json"
    ledger.write_bytes(damage)
    paper.tick(*FLIP[:3], at=fixture.T0 + 2 * 3600)
    assert paper.fills()[-1]["side"] == "sell"
    paper.tick(*FLIP[:4], at=fixture.T0 + 3 * 3600)
    record = fixture._bar_record(home, 3)
    assert (record["intent_refused"], record["protections"]) == (
        UNREADABLE,
        {"version": 1, "status": "unknown", "reason": UNREADABLE, "locks": []},
    )
    assert len(paper.buys()) == 1
    assert ledger.read_bytes() == damage  # Left as it is, never rebuilt from what the tick could read.
    # The recovery docs/pack-format.md gives: move the ledger aside. The next tick prices the journal again
    # from the wallet's fills, writes a new ledger and applies the rules from the trade's real close.
    aside = ledger.with_name("daily-loss-kraken.json.damaged")
    ledger.rename(aside)
    paper.tick(*FLIP[:5], at=fixture.T0 + 4 * 3600)
    assert fixture._bar_record(home, 4)["protections"]["locks"] == [{"rule": "cooldown", "resume_ms": 5 * fixture.H}]
    paper.tick(*FLIP[:6], at=fixture.T0 + 5 * 3600)
    assert _bought(home, (3, 4, 5)) == [5]
    assert aside.read_bytes() == damage
    assert fixture.PACK_ID in json.dumps(fixture._ledger(home))


@pytest.mark.parametrize("protected", [True, False])
def test_a_journal_file_that_cannot_be_read_holds_new_buys_until_it_can(home, protected):
    arm = fixture._arm(home)
    Path(arm.pack_path).write_text(json.dumps(flipping(protected)))
    for i in (1, 2):
        fixture._Paper(home).tick(*FLIP[: i + 1], at=fixture.T0 + i * 3600)
    unreadable = home / "journal" / "2023-10.jsonl"
    unreadable.mkdir()  # Read as a journal month, and no read of it succeeds.
    fixture._Paper(home).tick(*FLIP[:4], at=fixture.T0 + 3 * 3600)
    held = fixture._bar_record(home, 3)
    assert Decimal(held["entry_qty"]) == 0
    assert held["intent_refused"] == "ownership_ambiguous"
    if protected:
        assert held["protections"]["reason"] == UNREADABLE
    else:
        assert _no_protection_code_ran(home)
    unreadable.rmdir()
    if not protected:
        fixture._Paper(home).tick(*FLIP[:5], at=fixture.T0 + 4 * 3600)
        assert _bought(home, (3, 4)) == [4]
        assert _no_protection_code_ran(home)
        return
    for i in (4, 5):
        fixture._Paper(home).tick(*FLIP[: i + 1], at=fixture.T0 + i * 3600)
    assert fixture._bar_record(home, 4)["intent_refused"] == "cooldown"
    assert _bought(home, (3, 4, 5)) == [5]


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


# ---- closes the journal alone cannot establish ----------------------------------------------------------


def test_an_unverified_close_locks_every_rule_for_its_own_lock_bars_and_never_joins_a_window():
    from krellbot.domain.protections import Close, assess

    rules = {
        "cooldown": {"lock_bars": 1},
        "stoploss_guard": {"lock_bars": 3, "trades": 2, "stops": 1},
        "low_profit_lock": {"lock_bars": 2, "trades": 1, "min_profit_bps": 0},
    }

    def report(trades, unverified, bar):
        return assess(rules, trades, unverified=unverified, bar_ms=bar, period_ms=10, capital=Decimal(100))

    assert report([], [50], 50) == {
        "version": 1,
        "status": "locked",
        "reason": UNVERIFIED,
        "locks": [
            {"rule": "cooldown", "resume_ms": 70, "reason": UNVERIFIED},
            {"rule": "stoploss_guard", "resume_ms": 90, "reason": UNVERIFIED},
            {"rule": "low_profit_lock", "resume_ms": 80, "reason": UNVERIFIED},
        ],
    }
    assert [lock["rule"] for lock in report([], [50], 79)["locks"]] == ["stoploss_guard", "low_profit_lock"]
    assert report([], [30, 50], 90)["status"] == "clear"  # Aged out from the latest one.
    # A clean, profitable close after it counts alone: no window holds the unverified close as a stop or a loss.
    clean = [Close(100, Decimal(1), False)]
    assert report(clean, [50], 110)["locks"] == [{"rule": "cooldown", "resume_ms": 120}]
    assert report(clean, [50], 120)["status"] == "clear"
    # Both at once: the unverified reason leads, and each lock keeps its own end.
    both = report(clean, [105], 110)
    assert both["reason"] == UNVERIFIED
    assert both["locks"][0] == {"rule": "cooldown", "resume_ms": 125, "reason": UNVERIFIED}
    assert both["locks"][-1] == {"rule": "cooldown", "resume_ms": 120}
    # A close dated after the bar being decided is not evidence of anything yet.
    assert report([], [60], 50)["status"] == "unknown"


@pytest.mark.parametrize("restart", [False, True])
@pytest.mark.parametrize("protected", [True, False])
def test_a_lost_exit_record_holds_entries_from_the_tick_that_finds_the_position_gone(home, protected, restart):
    arm = fixture._arm(home)
    Path(arm.pack_path).write_text(json.dumps(flipping(protected)))
    paper = fixture._Paper(home)
    for i in range(1, len(FLIP)):
        if restart:
            paper = fixture._Paper(home)
        paper.tick(*FLIP[: i + 1], at=fixture.T0 + i * 3600)
        if i == 2:
            assert [fill["side"] for fill in paper.fills()] == ["buy", "sell"]
            _lose_record(home, 2)  # The wallet kept the exit; the journal lost its record.
    if not protected:
        assert _bought(home, range(3, len(FLIP))) == [3] and _no_protection_code_ran(home)
        return
    # No record dates the close, so the tick that finds the position gone (bar 3) does, and its own record
    # keeps that date for every later tick. Entries wait out the cooldown from it, then resume.
    assert fixture._bar_record(home, 3)["protections"] == _unverified_until(6 * fixture.H)
    assert fixture._bar_record(home, 5)["protections"] == _unverified_until(6 * fixture.H)
    assert [fixture._bar_record(home, i)["intent_refused"] for i in (3, 4, 5)] == [UNVERIFIED] * 3
    assert _bought(home, range(3, len(FLIP))) == [6]


@pytest.mark.parametrize("protected", [True, False])
def test_a_torn_last_journal_line_holds_entries_until_a_record_dates_the_close(home, protected):
    arm = fixture._arm(home)
    Path(arm.pack_path).write_text(json.dumps(flipping(protected)))
    buys = []
    for i in range(1, len(FLIP)):
        paper = fixture._Paper(home)
        paper.tick(*FLIP[: i + 1], at=fixture.T0 + i * 3600)
        buys.append(len(paper.buys()))
        if i == 2:
            _tear_last_record(home, 2)  # The exit's record was cut off part-way through its write.
    if not protected:
        assert buys[:3] == [1, 1, 2]  # Bar 3 buys, as before.
        return
    # Bar 3's record is written onto the torn line and is lost with it, so bar 4's record dates the close.
    assert buys == [1, 1, 1, 1, 1, 1, 2]
    assert fixture._bar_record(home, 4)["protections"] == _unverified_until(7 * fixture.H)
    assert [fixture._bar_record(home, i)["intent_refused"] for i in (4, 5, 6)] == [UNVERIFIED] * 3
    assert _bought(home, (4, 5, 6, 7)) == [7]


def _unstamp(home, bar, damage):
    """``bar``'s record no longer names the bar it was decided on: the field is gone, or names a far later bar."""
    path, lines = _journal(home)
    (index,) = [i for i, line in enumerate(lines) if _of_bar(line, bar)]
    record = json.loads(lines[index])
    if damage == "missing":
        del record["bar_ts"]
    else:
        record["bar_ts"] = 10**15
    lines[index] = json.dumps(record, separators=(",", ":"), ensure_ascii=False) + "\n"
    path.write_text("".join(lines), encoding="utf-8")


@pytest.mark.parametrize("damage", ["missing", "future"])
@pytest.mark.parametrize("protected", [True, False])
def test_a_close_record_that_names_no_bar_is_dated_by_the_next_record_and_never_holds_for_good(home, protected, damage):
    arm = fixture._arm(home)
    Path(arm.pack_path).write_text(json.dumps(flipping(protected)))
    for i in range(1, len(FLIP)):
        paper = fixture._Paper(home)
        paper.tick(*FLIP[: i + 1], at=fixture.T0 + i * 3600)
        if i == 2:
            _unstamp(home, 2, damage)  # The exit's record lost its bar; its quantities and ownership are intact.
    if not protected:
        assert _bought(home, range(3, len(FLIP))) == [3]
        return
    # The ledger finds an exit's order by its bar, so this exit's cash is gone and its close is unverified.
    # Bar 3, the first tick to see the close undated, dates it; bar 3's own record keeps that date afterwards.
    assert [fixture._bar_record(home, i)["protections"] for i in (3, 4, 5)] == [_unverified_until(6 * fixture.H)] * 3
    assert _bought(home, range(3, len(FLIP))) == [6]


def _report(home, *, flows, bar, owned="0", pack=None, **rules):
    """The fixture arm's paper report on ``bar`` from ``home``'s journal, with ``flows`` as the ledger's cash."""
    from krellbot.run.protections import paper_status
    from krellbot.run.reconcile import OwnershipIdentity

    identity = OwnershipIdentity(pack_id=fixture.PACK_ID, venue="kraken", pair=fixture.PAIR, mode="paper")
    return paper_status(
        home,
        identity,
        pack or flipping(**rules),
        flows=flows,
        starting_cash=Decimal(1000),
        bar_ms=bar * fixture.H,
        owned=Decimal(owned),
        stop_qty=Decimal(0),
        stop_fill_ids=[],
        fills=[],
        fee_bps=0,
    )


def _status(home, lines, *, bar, owned="0", **rules):
    """The report from a journal of ``lines``, in order: (bar or None, detail[, the ledger's cash for it])."""
    from krellbot.run import daily_loss
    from krellbot.run.reconcile import OwnershipIdentity

    records, cash = [], []
    for line in lines:
        if isinstance(line, str):  # A journal line written as is.
            records.append(line + "\n")
            continue
        at, detail, *priced = line
        detail = {"pair": fixture.PAIR, "mode": "paper", **detail}
        record = {"kind": "tick", "pack": detail.pop("pack", fixture.PACK_ID), "venue": "kraken"}
        record.update({"bar_ts": at * fixture.H} if at is not None else {})
        records.append(json.dumps({**record, "detail": detail}) + "\n")
        ours = (record["pack"], detail["pair"], detail["mode"]) == (fixture.PACK_ID, fixture.PAIR, "paper")
        if ours and any(detail.get(name, "0") != "0" for name in ("entry_qty", "exit_qty", "stop_qty")):
            cash.append(priced[0] if priced else "-10" if "entry_qty" in detail else "10")
    (home / "journal").mkdir(parents=True)
    (home / "journal" / "2023-11.jsonl").write_text("".join(records), encoding="utf-8")
    identity = OwnershipIdentity(pack_id=fixture.PACK_ID, venue="kraken", pair=fixture.PAIR, mode="paper")
    keyed = daily_loss.attributed_records(home, identity)
    assert len(keyed) == len(cash)
    flows = {key: value for (key, _record), value in zip(keyed, cash, strict=True)}
    return _report(home, flows=flows, bar=bar, owned=owned, **rules)


ENTRY = {"entry_qty": "1", "owned_qty_after": "1"}
EXIT = {"exit_qty": "1", "owned_qty_after": "0"}


@pytest.mark.parametrize("misplaced", ["exit", "entry"])
def test_a_record_out_of_date_order_never_makes_a_clean_trade_or_dates_a_close_before_the_records_ahead(
    tmp_path, misplaced
):
    """A clock set back across a month writes a later record into an earlier month's journal file, read first."""
    second = [(5, ENTRY), (2, EXIT)] if misplaced == "exit" else [(2, ENTRY), (5, EXIT)]
    # After a clean close at bar 3, the second trade's close is unverified and dated at bar 5 at the earliest.
    assert _status(tmp_path, [(1, ENTRY), (3, EXIT), *second], bar=6) == _unverified_until(8 * fixture.H)


def test_a_close_that_names_no_bar_is_never_dated_by_a_reconciled_record(tmp_path):
    """A reconciled record names its intent's bar, which can be long before the record was written."""
    lines = [(1, ENTRY), (None, EXIT), (2, {"reason": "reconciled", "entry_qty": "0"})]
    # No anchored record after the close names a bar, so the bar being decided dates it: held until bar 9.
    cooldown = {"rule": "cooldown", "resume_ms": 9 * fixture.H}
    assert _status(tmp_path, lines, bar=6) == {
        "version": 1,
        "status": "locked",
        "reason": "cooldown",
        "locks": [cooldown],
    }


def test_a_trade_that_reconciled_records_end_before_a_new_buy_is_unverified_from_the_next_record(tmp_path):
    """A stop and a buy reconciled later name their intents' bars, not when they happened."""
    lines = [
        (1, ENTRY),
        (1, {"reason": "reconciled", "stop_qty": "1"}),
        (2, {"reason": "reconciled", "entry_qty": "1"}),
        (4, {"owned_qty_after": "1"}),
    ]
    # The first trade balanced, but no record shows when it ended: bar 4's record dates it, unverified.
    assert _status(tmp_path, lines, bar=5, owned="1") == _unverified_until(7 * fixture.H)


def test_a_reconciled_sale_of_nothing_on_record_is_never_a_clean_trade(tmp_path):
    lines = [(1, {"reason": "reconciled", "stop_qty": "1"}), (1, {"reason": "reconciled", "entry_qty": "1"})]
    # Sold before anything was bought on record, then bought back: unverified, from bar 2's record on.
    assert _status(tmp_path, [*lines, (2, {"owned_qty_after": "0"})], bar=3) == _unverified_until(5 * fixture.H)


def test_a_reconciled_stop_counts_its_cash_and_its_stop_in_the_trade_it_closes(tmp_path):
    lines = [(1, ENTRY, "-10"), (1, {"reason": "reconciled", "stop_qty": "1"}, "12"), (2, {"owned_qty_after": "0"})]

    def floor(bps):
        return {"low_profit_lock": {"lock_bars": 2, "trades": 1, "min_profit_bps": bps}}

    # The trade made 2 on 1000, 20 bps: above a 10 bps floor, below a 30 bps one.
    assert _status(tmp_path / "10", lines, bar=3, **floor(10))["status"] == "clear"
    locked = _status(tmp_path / "30", lines, bar=3, **floor(30))
    assert locked["locks"] == [{"rule": "low_profit_lock", "resume_ms": 5 * fixture.H}]
    guard = _status(tmp_path / "stop", lines, bar=3, stoploss_guard={"lock_bars": 2, "trades": 1, "stops": 1})
    assert guard["locks"] == [{"rule": "stoploss_guard", "resume_ms": 5 * fixture.H}]


def test_a_reconciled_record_without_a_quantity_is_never_a_trade(tmp_path):
    lines = [(1, ENTRY), (3, EXIT), (4, {"reason": "reconciled", "entry_qty": "0"}), (5, {"owned_qty_after": "0"})]
    # Only bar 3's close counts, and its cooldown has ended by bar 6.
    assert _status(tmp_path, lines, bar=6)["status"] == "clear"


@pytest.mark.parametrize(
    "other", [{"pack": "another-pack"}, {"pair": "ETH/USD"}, {"mode": "live"}], ids=["pack", "pair", "mode"]
)
def test_a_record_of_another_arm_never_closes_this_arms_trade(tmp_path, other):
    lines = [(1, ENTRY), (2, {**EXIT, **other}), (3, {"owned_qty_after": "1"})]
    assert _status(tmp_path, lines, bar=4, owned="1")["status"] == "clear"


@pytest.mark.parametrize(("kind", "detail"), [("tick", None), ("note", {"pair": fixture.PAIR, "mode": "paper"})])
def test_a_line_that_is_no_tick_record_with_a_detail_is_skipped_like_a_torn_line(tmp_path, kind, detail):
    if detail is not None:
        detail["owned_qty_after"] = "0"
    line = {"kind": kind, "pack": fixture.PACK_ID, "venue": "kraken", "bar_ts": 2 * fixture.H, "detail": detail}
    lines = [(1, ENTRY), json.dumps(line), (3, EXIT)]
    assert _status(tmp_path, lines, bar=4)["locks"] == [{"rule": "cooldown", "resume_ms": 6 * fixture.H}]


def test_a_malformed_pack_never_stops_the_tick_and_holds_entries(tmp_path):
    report = _report(tmp_path, flows={}, bar=3, pack={**flipping(), "timeframe": "7m"})
    assert report == {"version": 1, "status": "unknown", "reason": "protection_unavailable", "locks": []}


@pytest.mark.parametrize(
    ("lines", "bar", "resume"),
    [
        ([(1, ENTRY), (2, {"stop_qty": "-1", "owned_qty_after": "1"}), (3, EXIT)], 4, 6),
        ([(1, ENTRY), (2, {"exit_qty": "-1", "owned_qty_after": "0"})], 3, 5),
        # After bar 3's clean close (its cooldown over by bar 6), bar 4's record may have sold again.
        ([(1, ENTRY), (3, EXIT), (4, {"stop_qty": "-1", "owned_qty_after": "0"})], 6, 7),
    ],
    ids=["mid-trade", "closing", "flat"],
)
def test_a_record_with_an_unreadable_quantity_leaves_its_trade_unverified_from_the_close(tmp_path, lines, bar, resume):
    assert _status(tmp_path, lines, bar=bar) == _unverified_until(resume * fixture.H)


def test_a_journal_file_that_cannot_be_decoded_holds_entries_as_unreadable(tmp_path):
    (tmp_path / "journal").mkdir()
    (tmp_path / "journal" / "2023-11.jsonl").write_bytes(b'{"kind": "tick", "note": "\xff"}\n')
    assert _report(tmp_path, flows={}, bar=3) == {"version": 1, "status": "unknown", "reason": UNREADABLE, "locks": []}


@pytest.mark.parametrize("protected", [True, False])
def test_a_lost_entry_record_then_its_stop_holds_entries_for_the_lock_and_never_the_stop(home, protected):
    arm = fixture._arm(home)
    Path(arm.pack_path).write_text(json.dumps(flipping(protected)))
    for i in range(1, len(STOP)):
        paper = fixture._Paper(home)
        paper.tick(*STOP[: i + 1], at=fixture.T0 + i * 3600)
        if i == 1:
            (bought,) = paper.buys()
            _lose_record(home, 1)  # The wallet bought and rested the stop; the journal lost the entry.
        if i == 2:  # The tick still owns the position, through its resting stop.
            assert Decimal(fixture._bar_record(home, 2)["owned_qty_after"]) == Decimal(str(bought["qty"]))
        if i == 3:  # The stop sold, protected or not.
            assert [(fill["side"], fill.get("kind")) for fill in paper.fills()] == [("buy", None), ("sell", "stop")]
    if not protected:
        assert _bought(home, range(4, len(STOP))) == [4] and _no_protection_code_ran(home)
        return
    assert fixture._bar_record(home, 4)["protections"] == _unverified_until(6 * fixture.H)
    assert [fixture._bar_record(home, i)["intent_refused"] for i in (4, 5)] == [UNVERIFIED] * 2
    assert _bought(home, range(4, len(STOP))) == [6]


@pytest.mark.parametrize("how", ["line", "quantity"])
@pytest.mark.parametrize("protected", [True, False])
def test_a_doubled_stop_sale_holds_entries_for_the_lock_and_never_for_good(home, protected, how):
    arm = fixture._arm(home)
    Path(arm.pack_path).write_text(json.dumps(flipping(protected)))
    for i in range(1, len(STOP)):
        paper = fixture._Paper(home)
        paper.tick(*STOP[: i + 1], at=fixture.T0 + i * 3600)
        if i == 3:
            assert Decimal(fixture._bar_record(home, 3)["stop_qty"]) == Decimal(str(paper.buys()[0]["qty"]))
            _double_stop(home, 3, how)
    if not protected:
        assert _bought(home, range(4, len(STOP))) == [4]
        return
    assert fixture._bar_record(home, 4)["protections"]["reason"] == UNVERIFIED
    assert [fixture._bar_record(home, i)["intent_refused"] for i in (4, 5)] == [UNVERIFIED] * 2
    assert _bought(home, range(4, len(STOP))) == [6]


def _stop_twice_under_one_id(home):
    """The venue reports the stop's sale as two fills of half the position that share one fill id."""
    wallet = home / "run" / "paper-kraken.json"
    state = json.loads(wallet.read_text(encoding="utf-8"))
    (stop,) = state["open_orders"]
    fill = {
        "coid": "stop-twice",
        "fee": "0",
        "fee_asset": "USD",
        "id": "stop-twice",
        "kind": "stop",
        "order_coid": stop["coid"],
        "pair": stop["pair"],
        "price": stop["stop_price"],
        "qty": str(Decimal(stop["qty"]) / 2),
        "side": "sell",
        "stop_price": stop["stop_price"],
        "ts_ms": stop["ts_ms"] + 1,
    }
    state["recent_fills"] += [fill, dict(fill)]
    state["open_orders"] = []
    state["balances"]["SUI"] = "0"
    state["balances"]["USD"] = str(
        Decimal(state["balances"]["USD"]) + Decimal(stop["qty"]) * Decimal(stop["stop_price"])
    )
    wallet.write_text(json.dumps(state), encoding="utf-8")
    return Decimal(stop["qty"]) / 2


@pytest.mark.parametrize("protected", [True, False])
def test_two_stop_fills_sharing_one_id_hold_entries_from_the_stop_bar(home, protected):
    arm = fixture._arm(home)
    Path(arm.pack_path).write_text(json.dumps(flipping(protected)))
    closes = ("10",) + ("12",) * 7
    for i in range(1, len(closes)):
        if i == 3:
            half = _stop_twice_under_one_id(home)
        fixture._Paper(home).tick(*closes[: i + 1], at=fixture.T0 + i * 3600)
    assert Decimal(fixture._bar_record(home, 3)["stop_qty"]) == half  # One fill id is debited once.
    if not protected:
        assert _bought(home, range(3, len(closes))) == [3]
        return
    assert fixture._bar_record(home, 3)["protections"] == _unverified_until(6 * fixture.H)
    assert [fixture._bar_record(home, i)["intent_refused"] for i in (3, 4, 5)] == [UNVERIFIED] * 3
    assert _bought(home, range(3, len(closes))) == [6]


def _stop_on_bar_three(monkeypatch):
    from dataclasses import replace

    original = fixture._bars

    def bars(*closes):
        candles = original(*closes)
        if len(candles) > 3:
            candles[3] = replace(candles[3], low=Decimal(4))
        return candles

    monkeypatch.setattr(fixture, "_bars", bars)


@pytest.mark.parametrize("protected", [True, False])
def test_an_old_stop_and_reentry_row_whose_buy_fill_is_gone_locks_for_a_while_and_never_holds_exits(
    home, monkeypatch, protected
):
    _stop_on_bar_three(monkeypatch)
    arm = fixture._arm(home)
    # Bar 3 stops out and buys again on one record, before any protection is in the pack; bar 4 raises the
    # new position's stop, bar 5 exits it, then every bar signals an entry.
    closes = ("10", "12", "12", "12", "14", "8.5", "12", "12", "12", "12")
    for i in range(1, len(closes)):
        Path(arm.pack_path).write_text(json.dumps(flipping(protected and i > 3)))
        paper = fixture._Paper(home)
        paper.tick(*closes[: i + 1], at=fixture.T0 + i * 3600)
        if i == 3:
            row = fixture._bar_record(home, 3)
            assert Decimal(row["stop_qty"]) > 0 and Decimal(row["entry_qty"]) > 0
            wallet = home / "run" / "paper-kraken.json"
            state = json.loads(wallet.read_text(encoding="utf-8"))
            # The wallet no longer lists that buy, so nothing can price it again.
            state["recent_fills"] = [fill for fill in state["recent_fills"] if fill["coid"] != row["entry_coid"]]
            wallet.write_text(json.dumps(state), encoding="utf-8")
        if i == 4:
            (stop,) = paper.open_orders()
            assert Decimal(stop["stop_price"]) == 7  # Raised from 6, locked or not.
        if i == 5:
            assert Decimal(fixture._bar_record(home, 5)["exit_qty"]) == Decimal(row["entry_qty"])  # Sold.
    if not protected:
        assert _bought(home, range(4, len(closes))) == [6]
        return
    assert fixture._bar_record(home, 4)["protections"] == _unverified_until(6 * fixture.H)
    assert fixture._bar_record(home, 5)["protections"]["status"] == "locked"
    # The re-entered trade's cost is that unpriced buy, so its close cannot be established either.
    assert fixture._bar_record(home, 6)["protections"] == _unverified_until(8 * fixture.H)
    assert [fixture._bar_record(home, i)["intent_refused"] for i in (6, 7)] == [UNVERIFIED] * 2
    assert _bought(home, range(4, len(closes))) == [8]


# ---- the fee-inclusive arithmetic, to the basis point ----------------------------------------------------


def test_a_drawdown_equal_to_its_limit_locks_and_a_profit_equal_to_its_floor_does_not():
    from krellbot.domain.protections import Close, assess

    def status(net, **rule):
        trades = [Close(0, Decimal(net), False)]
        return assess(rule, trades, bar_ms=0, period_ms=1, capital=Decimal(1000))["status"]

    def drawdown(bps):
        return {"drawdown_lock": {"lock_bars": 1, "trades": 1, "max_drawdown_bps": bps}}

    def low_profit(bps):
        return {"low_profit_lock": {"lock_bars": 1, "trades": 1, "min_profit_bps": bps}}

    # Exactly 50 bps of 1000, and 50 bps give or take 1e-30 of a unit of quote.
    assert status("-5", **drawdown(50)) == "locked"
    assert status("-4.999999999999999999999999999999", **drawdown(50)) == "clear"
    assert status("-5", **drawdown(51)) == "clear"
    assert status("-5", **low_profit(-50)) == "clear"
    assert status("-5.000000000000000000000000000001", **low_profit(-50)) == "locked"
    assert status("-5", **low_profit(-49)) == "locked"


@pytest.mark.parametrize("model", ["next_open", "bar_close"])
def test_a_backtest_lock_counts_both_fees_to_the_basis_point(model):
    closes = ("10", "12", "12", "8", "12", "12", "12")

    def run(rule):
        engine = Backtester(
            flipping(**rule), fixture._bars(*closes), starting_cash=fixture.STARTING_CASH, fee_bps=40, fill_model=model
        )
        rows = engine.run()
        return [row.fill for row in rows if row.fill], engine.protections

    fills, _ = run({"cooldown": {"lock_bars": 1}})
    buy, sell = fills[:2]
    assert (buy["side"], sell["side"]) == ("buy", "sell")
    net = sell["price"] * sell["qty"] - sell["fee"] - (buy["price"] * buy["qty"] + buy["fee"])
    for rule in ("low_profit_lock", "drawdown_lock"):
        for locks in (True, False):
            _fills, reports = run(_threshold(rule, _locking_bps(rule, net, locks)))
            assert any(report["status"] == "locked" for report in reports) is locks, (rule, locks)


@pytest.mark.parametrize("locks", [True, False])
@pytest.mark.parametrize("rule", ["low_profit_lock", "drawdown_lock"])
@pytest.mark.parametrize("closing", ["exit", "stop"])
def test_a_paper_lock_counts_both_fees_to_the_basis_point(home, monkeypatch, closing, rule, locks):
    closes = ("10", "12", "8", "12") if closing == "exit" else STOP[:5]
    # Through the bar that closes the trade, then its fee-inclusive net from the wallet's two fills.
    dry = _paper_run(home / "dry", monkeypatch, closes, lambda _bar: flipping(False), until=len(closes) - 2)
    net = _fee_inclusive(_wallet_fills(dry))
    bps = _locking_bps(rule, net, locks)
    real = _paper_run(home / "real", monkeypatch, closes, lambda _bar: flipping(**_threshold(rule, bps)))
    assert _wallet_fills(real)[:2] == _wallet_fills(dry)
    # The stop bar decides on the stop's own fill before any record of it; the next bar on its record.
    checked = (3,) if closing == "exit" else (3, 4)
    for bar in checked:
        assert (fixture._bar_record(real, bar)["protections"]["status"] == "locked") is locks, bar
    assert fixture._bar_record(real, checked[-1])["intent_refused"] == (rule if locks else None)


@pytest.mark.parametrize("locks", [True, False])
@pytest.mark.parametrize("trade", ["stopped", "reentered"])
def test_an_old_stop_and_reentry_row_splits_its_cash_to_the_basis_point(home, monkeypatch, trade, locks):
    _stop_on_bar_three(monkeypatch)
    closes = ("10", "12", "12", "12", "14", "8.5", "12")

    def packs(rule):
        return lambda bar: flipping(False) if bar <= 3 else flipping(**rule)

    dry = _paper_run(home / "dry", monkeypatch, closes, packs({"cooldown": {"lock_bars": 1}}))
    fills = _wallet_fills(dry)
    assert [(fill["side"], fill.get("kind")) for fill in fills] == [
        ("buy", None),
        ("sell", "stop"),
        ("buy", None),
        ("sell", None),
    ]
    net = _fee_inclusive(fills[:2] if trade == "stopped" else fills[2:])
    real = _paper_run(
        home / "real",
        monkeypatch,
        closes,
        packs(_threshold("low_profit_lock", _locking_bps("low_profit_lock", net, locks))),
    )
    bar = 4 if trade == "stopped" else 6  # The first bar each trade's close is decided from a record.
    assert (fixture._bar_record(real, bar)["protections"]["status"] == "locked") is locks


def test_the_draft_listing_shows_the_keys_of_each_protection_object(home):
    from tests import test_krell_draft_tool_format as draft

    schema = draft._pack_schema(home)
    # The root says every object takes only the keys shown, so this compact object shows its own and each rule's.
    assert "Every object takes only the keys shown." in schema["description"]
    said = schema["properties"]["risk"]["properties"]["protections"]["description"]
    source = draft._source_schema()["$defs"]["protections"]
    assert source["required"] == ["version"] and "{version: 1}" in said
    for name, rule in source["properties"].items():
        if name != "version":
            assert set(rule["required"]) == set(rule["properties"])  # Each rule takes exactly its listed keys.
            assert f"{name} {{{', '.join(rule['required'])}}}" in said, name
    leaf = draft._branch(schema["properties"]["entry"], "array")["description"]
    assert "price field" in leaf and "indicator name" in leaf
