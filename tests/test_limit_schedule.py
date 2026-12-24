"""Closed-price limit triggers, deadlines and timed exits through the real paper outbox."""

import json
from decimal import ROUND_HALF_UP, Context, Decimal, localcontext
from pathlib import Path

import pytest

from krellbot import config, journal
from krellbot import run as kb_run
from krellbot.application import live_gate
from krellbot.application.paper import PaperService
from krellbot.data.cache import cache_path, write_cache
from krellbot.pack.lint import check_document
from krellbot.pack.model import Candle
from tests.test_recurring_spot_orders import apply, arm, check, fixture, plan, step

pytestmark = pytest.mark.usefixtures("fresh_keyring")
MARKET = {"venue": "kraken", "pair": "SUIUSD"}
# The installment receipt of a plan without a limit model or a holding time, key for key as before them.
PLAIN_RECEIPT = {
    "version",
    "arm_id",
    "stop_coid",
    "anchor_ms",
    "bar_ms",
    "period_ms",
    "missed_slots",
    "outcome",
    "reason",
    "budget",
    "cap",
    "allocated",
    "debit",
}


def scheduled(tif="gtd", timeout=2):
    strategy = plan(every=5)
    row = {"order_type": "limit", "time_in_force": tif, "weight_bps": 10000, "limit_price": "10"}
    if tif == "gtd":
        row["timeout_bars"] = timeout
    strategy["entry"] = ["close", ">", 10.5]
    strategy["execution"].update(entries=[row], limit_model="close_confirmed_v1")
    return strategy


def timed(bars, *, every=5, **execution):
    """A recurring market plan that sells ``bars`` bars after its first buy."""
    strategy = plan(every=every)
    strategy["execution"].update(time_exit_bars=bars, **execution)
    return strategy


def record(home):
    return fixture._tick_records(home)[-1]


def candles(home, monkeypatch, rows, *, now=None):
    """One offline tick over hourly bars given as ``{index: (open, high, low, close)}`` or ``{index: close}``.

    Missing indexes are gaps in the candles. Returns the last record's installment receipt.
    """
    bars = [
        Candle(fixture.T0_MS + i * fixture.HOUR_MS, *map(Decimal, row if isinstance(row, tuple) else (row,) * 4), 100)
        for i, row in sorted(rows.items())
    ]
    write_cache(home, "kraken", "SUIUSD", "1h", bars)
    last = max(rows)
    when = now if now is not None else fixture.NOW_S + (last - 1) * 3600
    fixture._real_tick(home, "kraken", cache_path(home, "kraken", "SUIUSD", "1h"), monkeypatch, now=when)
    return record(home)["detail"]["installment"]


def fills(home):
    return [fill["side"] for fill in fixture._wallet(home, "kraken")["recent_fills"]]


def edit_plan_file(home, change):
    """Rewrite the armed plan file in place, as Krellbot itself never does."""
    (armed,) = config.load_config(home).armed
    path = Path(armed.pack_path)
    pack = json.loads(path.read_text(encoding="utf-8"))
    change(pack)
    path.write_text(json.dumps(pack), encoding="utf-8")


# ---- the limit ------------------------------------------------------------------


def test_cross_on_last_eligible_bar_fills_once_after_restart_even_if_signal_flat(home, monkeypatch):
    arm(home, scheduled())
    first = step(home, monkeypatch, "11")
    assert first["reason"] == "limit_waiting" and first["allocated"] == "0"
    assert first["limit"]["expires_ms"] == first["bar_ms"] + 2 * fixture.HOUR_MS
    assert "limit" in journal.summarize_record(record(home))
    assert step(home, monkeypatch, "11", "10.1")["reason"] == "limit_waiting"
    final = step(home, monkeypatch, "11", "10.1", "9.99")
    assert final["outcome"] == "filled" and final["allocated"] == "25"
    assert final["limit"]["placed_ms"] == first["bar_ms"]
    assert final["limit"]["state"] == "filled" and final["signal"] == "flat"
    # The record keeps the pack's own decision: the run screen names no buy signal for this buy.
    assert record(home)["detail"]["reason"] == "flat"
    step(home, monkeypatch, "11", "10.1", "9.99")
    # Later bars under the limit, before the next scheduled slot, buy nothing more.
    for later in (["9.9"], ["9.9", "9.8"]):
        assert step(home, monkeypatch, "11", "10.1", "9.99", *later)["reason"] == "not_due"
    wallet = fixture._wallet(home, "kraken")
    (fill,) = wallet["recent_fills"]
    assert Decimal(fill["price"]) <= 10
    assert len(wallet["open_orders"]) == 1


def test_a_limit_after_a_market_entry_waits_for_its_own_price(home, monkeypatch):
    strategy = scheduled(timeout=4)
    strategy["entry"] = ["close", ">", 9]
    market = {"order_type": "market", "time_in_force": "ioc", "weight_bps": 6000}
    strategy["execution"]["entries"] = [market, {**strategy["execution"]["entries"][0], "weight_bps": 4000}]
    strategy["execution"]["budget_schedule"]["every_bars"] = 2
    arm(home, strategy)
    first = step(home, monkeypatch, "10.2")
    assert (first["outcome"], "limit" in first) == ("filled", False)  # The market entry buys at once.
    closes = ["10.2", "10.1", "10.3"]
    placed = step(home, monkeypatch, *closes)  # The next due bar places the limit entry above its price.
    assert (placed["reason"], placed["limit"]["price"]) == ("limit_waiting", "10")
    filled = step(home, monkeypatch, *closes, "10")
    assert (filled["outcome"], filled["limit"]["state"], filled["ladder"]["next_level"]) == ("filled", "filled", 0)
    assert fills(home) == ["buy", "buy"]


def test_a_stop_fill_cancels_the_waiting_limit_of_the_next_entry(home, monkeypatch):
    strategy = scheduled("gtc")
    market = {"order_type": "market", "time_in_force": "ioc", "weight_bps": 6000}
    strategy["execution"]["entries"] = [market, {**strategy["execution"]["entries"][0], "weight_bps": 4000}]
    strategy["execution"]["budget_schedule"]["every_bars"] = 2
    strategy["entry"] = ["close", ">", 9]
    arm(home, strategy)
    step(home, monkeypatch, "10.5")
    closes = ["10.5", "10.4", "10.6"]
    assert step(home, monkeypatch, *closes)["reason"] == "limit_waiting"  # Its stop rises to 10.07 on this bar.
    stopped = step(home, monkeypatch, *closes, "10")
    assert (stopped["reason"], stopped["limit"]["state"]) == ("protection", "cancelled")
    # Flat again, the next due bar buys from the first entry: the market one, with no limit carried over.
    again = step(home, monkeypatch, *closes, "10", "9.9")
    assert (again["outcome"], again["ladder"]["entry_filled"], "limit" in again) == ("filled", 1, False)
    assert fills(home) == ["buy", "sell", "buy"]


def test_a_due_bar_while_a_limit_waits_places_no_second_instruction(home, monkeypatch):
    strategy = scheduled("gtc")
    strategy["execution"]["budget_schedule"]["every_bars"] = 2
    arm(home, strategy)
    first = step(home, monkeypatch, "11")
    again = step(home, monkeypatch, "11", "10.6", "10.7")  # The next due bar, still above the limit.
    assert (again["reason"], again["limit"]["placed_ms"]) == ("limit_waiting", first["bar_ms"])
    filled = step(home, monkeypatch, "11", "10.6", "10.7", "9.9")
    assert (filled["outcome"], filled["allocated"]) == ("filled", "25")
    assert fills(home) == ["buy"]


def test_timeout_does_not_backfill_when_price_later_crosses(home, monkeypatch):
    arm(home, scheduled())
    step(home, monkeypatch, "11")
    step(home, monkeypatch, "11", "10.1")
    timeout = step(home, monkeypatch, "11", "10.1", "10.1")
    assert timeout["reason"] == "limit_expired"
    assert "expired" in journal.summarize_record(record(home))
    step(home, monkeypatch, "11", "10.1", "10.1", "9.9")
    assert not fixture._wallet(home, "kraken")["recent_fills"]


def test_missed_deadline_and_immediate_order_are_never_filled_late(home, monkeypatch):
    arm(home, scheduled(timeout=1))
    step(home, monkeypatch, "11")
    # No tick ran for bar 2, its last eligible bar. Bar 3 is past it.
    assert step(home, monkeypatch, "11", "9", "9")["reason"] == "limit_expired"
    assert not fixture._wallet(home, "kraken")["recent_fills"]


@pytest.mark.parametrize("tif", ["ioc", "fok"])
def test_no_queue_for_immediate_limits(home, monkeypatch, tif):
    arm(home, scheduled(tif))
    assert step(home, monkeypatch, "11")["reason"] == "limit_cancelled"
    step(home, monkeypatch, "11", "9.5")
    assert not fixture._wallet(home, "kraken")["recent_fills"]


def test_a_low_under_the_limit_never_fills_while_the_close_stays_above(home, monkeypatch):
    arm(home, scheduled("gtc"))
    candles(home, monkeypatch, {0: "10", 1: "11"})
    held = candles(home, monkeypatch, {0: "10", 1: "11", 2: ("10.4", "10.4", "9", "10.4")})
    assert (held["reason"], held["limit"]["state"]) == ("limit_waiting", "waiting")
    assert not fixture._wallet(home, "kraken")["recent_fills"]


def test_a_close_above_the_limit_never_fills_though_its_buy_price_rounds_down_to_it(home, monkeypatch):
    # 10.001 with 5 bps of slippage is 10.006, which the 0.01 price step rounds down to the limit.
    arm(home, scheduled("gtc"))
    step(home, monkeypatch, "11")
    assert step(home, monkeypatch, "11", "10.001")["reason"] == "limit_waiting"
    assert not fixture._wallet(home, "kraken")["recent_fills"]


def test_a_gap_in_the_candles_expires_the_limit_by_bar_time(home, monkeypatch):
    arm(home, scheduled(timeout=2))
    candles(home, monkeypatch, {0: "10", 1: "11"})
    # Bars 2 to 4 are missing. Bar 5 is the first one after the gap, past the last eligible bar 3.
    gapped = candles(home, monkeypatch, {0: "10", 1: "11", 5: "9.9"})
    assert (gapped["reason"], gapped["limit"]["state"]) == ("limit_expired", "expired")
    assert not fixture._wallet(home, "kraken")["recent_fills"]


def test_the_last_eligible_bar_fills_however_late_the_clock_reads_it(home, monkeypatch):
    arm(home, scheduled(timeout=2))
    candles(home, monkeypatch, {0: "10", 1: "11"})
    late = fixture.NOW_S + 1000 * 3600
    filled = candles(home, monkeypatch, {0: "10", 1: "11", 2: "10.2", 3: "9.9"}, now=late)
    assert (filled["outcome"], filled["limit"]["state"]) == ("filled", "filled")
    assert fills(home) == ["buy"]


def test_freeze_cancels_resting_order_before_a_crossing(home, monkeypatch):
    arm(home, scheduled("gtc"))
    step(home, monkeypatch, "11")
    live_gate.engage_kill(home, reason="test", now=fixture.NOW_S)
    result = step(home, monkeypatch, "11", "9.9")
    assert result["reason"] == "frozen" and result["limit"]["state"] == "cancelled"
    assert not fixture._wallet(home, "kraken")["recent_fills"]


def test_freeze_release_before_next_tick_invalidates_the_pending_bid(home, monkeypatch):
    arm(home, scheduled("gtc"))
    first = step(home, monkeypatch, "11")
    repeated = step(home, monkeypatch, "11")
    assert repeated == first
    assert len(fixture._tick_records(home)) == 1
    live_gate.engage_kill(home, reason="between ticks", now=fixture.NOW_S)
    live_gate.release_kill(home)
    result = step(home, monkeypatch, "11", "9.9")
    assert result["reason"] == "freeze_changed"
    assert result["limit"]["state"] == "cancelled"
    assert journal.summarize_record(record(home)).endswith("installment skipped (freeze changed)")
    step(home, monkeypatch, "11", "9.9", "9.8")
    assert not fixture._wallet(home, "kraken")["recent_fills"]


@pytest.mark.parametrize(("resumed", "reason"), [(False, "paused"), (True, "pause_changed")])
def test_a_pause_of_new_buys_between_ticks_cancels_the_waiting_limit(home, monkeypatch, resumed, reason):
    arm(home, scheduled("gtc"))
    step(home, monkeypatch, "11")
    service = PaperService(home=home)
    assert service.pause_entries(**MARKET).ok
    if resumed:
        assert service.resume_entries(**MARKET).ok
    result = step(home, monkeypatch, "11", "9.9")
    assert (result["reason"], result["limit"]["state"]) == (reason, "cancelled")
    if not resumed:
        assert service.resume_entries(**MARKET).ok
    step(home, monkeypatch, "11", "9.9", "9.8")
    assert not fixture._wallet(home, "kraken")["recent_fills"]


def test_a_loss_limit_on_a_flat_bar_cancels_the_waiting_limit(home, monkeypatch):
    arm(home, scheduled("gtc"))
    step(home, monkeypatch, "11")
    measure = kb_run._daily_loss_refusal
    monkeypatch.setattr(kb_run, "_daily_loss_refusal", lambda *_args, **_kwargs: "daily_loss_limit")
    held = step(home, monkeypatch, "11", "10.2")
    assert (held["signal"], held["reason"], held["limit"]["state"]) == ("flat", "daily_loss_limit", "cancelled")
    monkeypatch.setattr(kb_run, "_daily_loss_refusal", measure)
    step(home, monkeypatch, "11", "10.2", "9.9")
    assert not fixture._wallet(home, "kraken")["recent_fills"]


@pytest.mark.parametrize("switch", ["stop_and_start", "apply"])
def test_a_new_arm_never_fills_the_last_arms_limit(home, monkeypatch, switch):
    arm(home, scheduled("gtc"))
    step(home, monkeypatch, "11")
    if switch == "apply":
        apply(home, {**scheduled("gtc"), "label": "Timed SUI, renamed"})
    else:
        assert PaperService(home=home).disarm(**MARKET).ok
        arm(home, scheduled("gtc"))
    after = step(home, monkeypatch, "11", "9.9")
    assert (after["reason"], "limit" in after) == ("flat", False)
    assert not fixture._wallet(home, "kraken")["recent_fills"]


def test_a_plan_changed_under_the_run_cancels_the_waiting_limit(home, monkeypatch):
    arm(home, scheduled(timeout=1))
    first = step(home, monkeypatch, "11")
    edit_plan_file(home, lambda pack: pack["execution"]["entries"][0].update(timeout_bars=5))
    changed = step(home, monkeypatch, "11", "10.2")
    assert (changed["reason"], changed["limit"]["state"]) == ("plan_changed", "cancelled")
    assert changed["limit"]["expires_ms"] == first["bar_ms"] + fixture.HOUR_MS
    step(home, monkeypatch, "11", "10.2", "9.9")
    assert not fixture._wallet(home, "kraken")["recent_fills"]


def test_quote_above_the_limit_never_fills_even_when_budget_allows(home, monkeypatch):
    from krellbot.venues.paper import PaperVenue

    arm(home, scheduled())
    step(home, monkeypatch, "11")
    monkeypatch.setattr(PaperVenue, "_last_close_for", lambda self, pair: Decimal("10.01"))
    refused = step(home, monkeypatch, "11", "9.99")
    assert (refused["reason"], refused["limit"]["state"]) == ("limit_price_exceeded", "cancelled")
    # The pack's own decision, not the limit's: the run screen claims no buy signal.
    assert record(home)["detail"]["reason"] == "flat"
    # The refused intent settles as never executed; the cancelled limit is not tried again.
    later = step(home, monkeypatch, "11", "9.99", "9.9")
    assert (later["reason"], "limit" in later) == ("not_due", False)
    assert not fixture._wallet(home, "kraken")["recent_fills"]


@pytest.mark.parametrize(
    "damage",
    [
        {"price": "ten"},
        {"price": "NaN"},
        {"price": "-1"},
        {"price": 9},
        {"placed_ms": "0"},
        {"duration": "day"},
        {"expires_ms": None},
        {"expires_ms": "later"},
        "waiting",
        None,
    ],
)
def test_a_damaged_waiting_limit_in_the_journal_never_fills_nor_stops_the_tick(home, monkeypatch, damage):
    arm(home, scheduled(timeout=3))
    step(home, monkeypatch, "11")
    (path,) = (home / "journal").glob("*.jsonl")
    lines = path.read_text(encoding="utf-8").splitlines()
    last = max(i for i, line in enumerate(lines) if json.loads(line)["kind"] == "tick")
    entry = json.loads(lines[last])  # Bar 1: the limit's only record is in the journal.
    limit = entry["detail"]["installment"]["limit"]
    entry["detail"]["installment"]["limit"] = {**limit, **damage} if isinstance(damage, dict) else damage
    lines[last] = json.dumps(entry)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    after = step(home, monkeypatch, "11", "9.9")
    assert (after["reason"], "limit" in after) == ("not_due", False)
    assert not fixture._wallet(home, "kraken")["recent_fills"]


@pytest.mark.parametrize("interrupted", ["before_marked_sent", "before_its_record"])
def test_a_limit_fill_interrupted_before_its_record_buys_once(home, monkeypatch, interrupted):
    from krellbot.storage.outbox import Outbox

    arm(home, scheduled("gtc"))
    step(home, monkeypatch, "11")
    mark, append = Outbox._mark_sent, journal.append
    if interrupted == "before_marked_sent":

        def stop_after_the_wallet(self, coid):
            raise OSError("process stopped")

        monkeypatch.setattr(Outbox, "_mark_sent", stop_after_the_wallet)
    else:

        def lose_filled_records(entry):
            slot = entry["detail"].get("installment")
            if isinstance(slot, dict) and slot.get("outcome") == "filled":
                raise OSError("journal write failed after the send")
            return append(entry)

        monkeypatch.setattr(journal, "append", lose_filled_records)
    with pytest.raises(OSError):
        step(home, monkeypatch, "11", "9.9")
    monkeypatch.setattr(Outbox, "_mark_sent", mark)
    monkeypatch.setattr(journal, "append", append)
    (bought,) = fixture._wallet(home, "kraken")["recent_fills"]
    for closes in (["11", "9.9"], ["11", "9.9", "9.8"], ["11", "9.9", "9.8", "9.7"]):  # The same bar, then later.
        check(home, monkeypatch, *closes)
    assert fills(home) == ["buy"]
    named = [row["detail"] for row in fixture._tick_records(home) if Decimal(row["detail"]["entry_qty"])]
    assert [Decimal(detail["entry_qty"]) for detail in named] == [Decimal(bought["qty"])]


# ---- the holding time -----------------------------------------------------------


@pytest.mark.parametrize("hold", ["frozen", "paused", "loss_limit"])
def test_timed_exit_uses_first_fill_and_stays_available_when_frozen_or_paused(home, monkeypatch, hold):
    strategy = plan(every=1)
    strategy["execution"]["time_exit_bars"] = 2
    arm(home, strategy)
    step(home, monkeypatch, "10")
    assert step(home, monkeypatch, "10", "10")["outcome"] == "filled"
    if hold == "frozen":
        live_gate.engage_kill(home, reason="test", now=fixture.NOW_S)
    elif hold == "paused":
        assert PaperService(home=home).pause_entries(**MARKET).ok
    else:
        monkeypatch.setattr(kb_run, "_daily_loss_refusal", lambda *_args, **_kwargs: "daily_loss_limit")
    exit_row = step(home, monkeypatch, "10", "10", "10")
    assert exit_row["reason"] == "time_exit"
    assert "time exit" in journal.summarize_record(record(home))
    # The pack still signals a buy on this bar: the run screen claims no sell signal.
    assert record(home)["detail"]["reason"] == "entry"
    wallet = fixture._wallet(home, "kraken")
    assert [r["side"] for r in wallet["recent_fills"]] == ["buy", "buy", "sell"]
    assert not wallet["open_orders"] and Decimal(wallet["balances"]["SUI"]) == 0


@pytest.mark.parametrize("invalid", [0, -1, False, 1.5, 1000001])
def test_invalid_time_windows_fail_lint(invalid):
    strategy = scheduled()
    strategy["execution"]["time_exit_bars"] = invalid
    assert check_document(strategy)


def test_pack_exit_cancels_waiting_limit_without_replacing_it(home, monkeypatch):
    strategy = scheduled("gtc")
    strategy["exit"] = ["sma2", "<", 10]
    arm(home, strategy)
    step(home, monkeypatch, "11")
    cleared = step(home, monkeypatch, "11", "8")
    assert cleared["limit"]["state"] == "cancelled"
    assert not fixture._wallet(home, "kraken")["recent_fills"]


def test_timed_position_starts_its_horizon_at_the_fill(home, monkeypatch):
    strategy = scheduled("gtc")
    strategy["execution"]["time_exit_bars"] = 1
    arm(home, strategy)
    step(home, monkeypatch, "11")
    step(home, monkeypatch, "11", "10.2")
    fill = step(home, monkeypatch, "11", "10.2", "9.9")
    assert fill["first_buy_ms"] == fill["bar_ms"]
    assert fill["time_exit_ms"] - fill["first_buy_ms"] == 3600000
    assert step(home, monkeypatch, "11", "10.2", "9.9", "10")["reason"] == "time_exit"
    assert record(home)["detail"]["reason"] == "flat"
    assert Decimal(fixture._wallet(home, "kraken")["balances"]["SUI"]) == 0


def test_a_partial_profit_sale_keeps_the_first_buys_deadline(home, monkeypatch):
    arm(home, timed(4, take_profits=[{"gain_bps": 500, "weight_bps": 5000}, {"gain_bps": 1000, "weight_bps": 5000}]))
    first = step(home, monkeypatch, "10")
    assert first["outcome"] == "filled"
    sale = step(home, monkeypatch, "10", "10.6")
    assert (sale["reason"], sale["first_buy_ms"]) == ("take_profit", first["bar_ms"])
    kept = step(home, monkeypatch, "10", "10.6", "10.6", "10.6")
    assert (kept["reason"], kept["time_exit_ms"]) == ("not_due", first["bar_ms"] + 4 * fixture.HOUR_MS)
    assert step(home, monkeypatch, "10", "10.6", "10.6", "10.6", "10.6")["reason"] == "time_exit"
    wallet = fixture._wallet(home, "kraken")
    assert [fill["side"] for fill in wallet["recent_fills"]] == ["buy", "sell", "sell"]
    assert Decimal(wallet["balances"]["SUI"]) == 0 and not wallet["open_orders"]


def test_a_position_the_stop_closed_is_never_sold_again_by_its_time_exit(home, monkeypatch):
    arm(home, timed(1))
    assert step(home, monkeypatch, "10")["outcome"] == "filled"
    bought = Decimal(fixture._wallet(home, "kraken")["balances"]["SUI"])
    # Bar 2 is the time exit's bar, and its low reaches the stop first.
    stopped = step(home, monkeypatch, "10", "9")
    assert stopped["reason"] != "time_exit"
    detail = record(home)["detail"]
    assert (Decimal(detail["stop_qty"]), Decimal(detail["exit_qty"])) == (bought, 0)
    step(home, monkeypatch, "10", "9", "9")
    assert fills(home) == ["buy", "sell"]
    assert Decimal(fixture._wallet(home, "kraken")["balances"]["SUI"]) == 0


def test_a_time_exit_sells_only_what_the_strategy_owns(home, monkeypatch):
    arm(home, timed(2))
    step(home, monkeypatch, "10")
    path = home / "run" / "paper-kraken.json"
    wallet = json.loads(path.read_text(encoding="utf-8"))
    bought = Decimal(wallet["balances"]["SUI"])
    wallet["balances"]["SUI"] = str(bought + 7)  # Units the person holds outside the run.
    path.write_text(json.dumps(wallet), encoding="utf-8")
    step(home, monkeypatch, "10", "10")
    assert step(home, monkeypatch, "10", "10", "10")["reason"] == "time_exit"
    detail = record(home)["detail"]
    assert Decimal(detail["exit_qty"]) == bought
    assert Decimal(fixture._wallet(home, "kraken")["balances"]["SUI"]) == 7


def test_a_plan_changed_under_a_timed_position_buys_nothing_and_still_sells_on_time(home, monkeypatch):
    two = [
        {"weight_bps": 5000, "order_type": "market", "time_in_force": "ioc"},
        {"weight_bps": 5000, "order_type": "market", "time_in_force": "ioc"},
    ]
    far = [{"gain_bps": 5000, "weight_bps": 10000}]  # A target that keeps the plan's progress on record.
    arm(home, timed(2, every=1, entries=two, take_profits=far))
    first = step(home, monkeypatch, "10")
    assert (first["outcome"], first["ladder"]["next_level"]) == ("filled", 1)
    one = [{"weight_bps": 10000, "order_type": "market", "time_in_force": "ioc"}]
    edit_plan_file(home, lambda pack: pack["execution"].update(entries=one))
    held = step(home, monkeypatch, "10", "10")  # Saved progress points past the plan's only entry.
    assert (held["outcome"], held["reason"]) == ("skipped", "plan_changed")
    assert step(home, monkeypatch, "10", "10", "10")["reason"] == "time_exit"
    assert fills(home) == ["buy", "sell"]


def test_a_held_time_exit_sells_on_the_next_bar(home, monkeypatch):
    arm(home, timed(1))
    assert step(home, monkeypatch, "10")["outcome"] == "filled"
    unsettled = kb_run._unsettled_exits
    monkeypatch.setattr(kb_run, "_unsettled_exits", lambda _view, _identity: ["an-earlier-exit"])
    held = step(home, monkeypatch, "10", "10")  # Due, while an earlier exit is unsettled.
    assert Decimal(record(home)["detail"]["exit_qty"]) == 0
    assert held["reason"] == "time_exit"
    assert journal.summarize_record(record(home)).endswith("time exit due, holding 2.490")
    monkeypatch.setattr(kb_run, "_unsettled_exits", unsettled)
    assert step(home, monkeypatch, "10", "10", "10")["reason"] == "time_exit"
    assert journal.summarize_record(record(home)).endswith("time exit, sold 2.490, remaining 0")
    assert fills(home) == ["buy", "sell"]
    assert Decimal(fixture._wallet(home, "kraken")["balances"]["SUI"]) == 0


def test_a_gap_in_the_candles_still_times_the_exit_from_the_first_buy(home, monkeypatch):
    arm(home, timed(2))
    first = candles(home, monkeypatch, {0: "10", 1: "10"})
    assert first["time_exit_ms"] == first["bar_ms"] + 2 * fixture.HOUR_MS
    # Bars 2 to 4 are missing: the first bar after the deadline sells.
    assert candles(home, monkeypatch, {0: "10", 1: "10", 5: "10"})["reason"] == "time_exit"
    assert fills(home) == ["buy", "sell"]


# ---- what stays as it was ---------------------------------------------------------


def test_a_plan_with_limits_or_a_time_exit_is_refused_for_live_exactly_as_a_recurring_plan(home, capsys):
    from krellbot.run import arm_terms_from_pack

    fixture._sol_like_rules(home, "kraken", "SUIUSD")
    assert arm_terms_from_pack(plan(), venue="kraken", mode="live") == 2
    refused = capsys.readouterr().out
    both = scheduled("gtc")
    both["execution"]["time_exit_bars"] = 3
    for pack in (scheduled(), timed(3), both):
        assert arm_terms_from_pack(pack, venue="kraken", mode="live") == 2
        assert capsys.readouterr().out == refused
        assert arm_terms_from_pack(pack, venue="kraken", mode="paper").pack == pack


def test_a_plan_without_limits_or_a_time_exit_keeps_its_receipts_and_reasons(home, monkeypatch):
    arm(home, plan(every=1))
    measure = kb_run._daily_loss_refusal
    monkeypatch.setattr(kb_run, "_daily_loss_refusal", lambda *_args, **_kwargs: "daily_loss_limit")
    flat = step(home, monkeypatch, "8")
    # A flat bar records the signal, as before, even while a loss limit holds entries.
    assert (set(flat), flat["outcome"], flat["reason"]) == (PLAIN_RECEIPT, "skipped", "flat")
    assert record(home)["detail"]["reason"] == "flat"
    monkeypatch.setattr(kb_run, "_daily_loss_refusal", measure)
    filled = step(home, monkeypatch, "8", "10")
    assert (set(filled), filled["outcome"]) == (PLAIN_RECEIPT | {"coid"}, "filled")


def test_the_limit_decision_never_depends_on_the_callers_decimal_context():
    from krellbot.execution.recurring import Installment
    from krellbot.execution.timing import Timing, modeled_buy_price
    from krellbot.pack.model import Target

    def decide():
        order = Installment("1", "SUIUSD", Decimal(0), 0, 0, 1, 0, Decimal(60), Decimal(0), Decimal(25), "due")
        clock = Timing(0, 1, None, None, "", None, None, "plan")
        target = clock.evaluate(
            order,
            {"order_type": "limit", "time_in_force": "gtc", "limit_price": "10", "weight_bps": 10000},
            Target(True, Decimal("9.5"), "entry"),
            close=Decimal("10.00"),
            price_decimals=2,
            slippage_bps=5,
            stop=Decimal("9.5"),
            held=None,
            freeze_generation=0,
            hold_generation=0,
        )
        return order.reason, target.long, modeled_buy_price(Decimal("10.00"), price_decimals=2, slippage_bps=5)

    expected = decide()
    assert expected == ("due", True, Decimal("10.00"))
    with localcontext(Context(prec=4, rounding=ROUND_HALF_UP)):
        assert decide() == expected


def test_limit_model_and_holding_time_combinations_are_explained_in_plain_words():
    no_limit = timed(3)
    no_limit["execution"]["limit_model"] = "close_confirmed_v1"
    assert check_document(no_limit) == [
        {"field": "execution.limit_model", "message": "limit_model needs at least one limit entry"}
    ]
    unscheduled = scheduled()
    del unscheduled["execution"]["budget_schedule"]
    assert check_document(unscheduled) == [
        {"field": "execution.limit_model", "message": "limit_model and time_exit_bars need a budget_schedule"}
    ]
    grid = scheduled("gtc")
    grid["execution"] = {
        "entries": [
            {"order_type": "limit", "time_in_force": "gtc", "limit_price": "9", "weight_bps": 5000},
            {"order_type": "limit", "time_in_force": "gtc", "limit_price": "8", "weight_bps": 5000},
        ],
        "grid": {"sell_limits": ["10", "9"], "model": "grid_cross"},
        "time_exit_bars": 3,
    }
    assert check_document(grid) == [
        {
            "field": "execution.time_exit_bars",
            "message": "grid replay has its own fill model: remove limit_model and time_exit_bars",
        }
    ]
    # A scheduled limit without the model still validates and stays inspection-only, as before.
    unmodeled = scheduled()
    del unmodeled["execution"]["limit_model"]
    assert check_document(unmodeled) == []
    from krellbot.pack.spot_plan import recurring_plan

    assert not recurring_plan(unmodeled) and recurring_plan(scheduled()) and recurring_plan(timed(3))
