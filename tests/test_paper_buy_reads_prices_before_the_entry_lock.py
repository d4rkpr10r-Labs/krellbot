"""A paper buy reads its prices before it takes the home's entry lock.

Pause, stop, freeze and an agent's undo of its own arm take that lock too, so
none of them waits on a price provider, whichever venue is buying. The buy
then decides under the lock with the prices it read: a pause or stop of its
own run still wins, and a failed read writes nothing.
"""

from __future__ import annotations

import functools
import json
import threading
from decimal import Decimal

import pytest

from krellbot import config
from krellbot.application import live_gate
from krellbot.application.paper import PaperService
from krellbot.cli import CandleFetchError
from krellbot.pack.model import Candle
from krellbot.storage.database import OperationalStore
from krellbot.storage.outbox import dispatched_coids
from krellbot.venues.base import PairRules
from krellbot.venues.paper import PaperVenue, default_rules
from tests import test_agent_paper_change_tools as changes
from tests import test_live_kill_switch_keeps_exits_and_stops as spot

OWN = {"venue": spot.VENUE, "pair": spot.PAIR}
OTHER = {"venue": "coinbase", "pair": "BTC-USD"}
ENTRY_COID = spot._coid("entry", spot._bar_ts(spot.ENTRY))
READ_PRICE = Decimal("12.0060")  # the close the buy read, 12, plus 5 bps of paper slippage
COMMANDS = {
    "pause": lambda home, market: PaperService(home).pause_entries(**market).ok,
    "stop": lambda home, market: PaperService(home).disarm(**market).ok,
    "agent undo": lambda home, market: PaperService(home).for_undoing_arm("agent_limit_risk_cap").disarm(**market).ok,
}
commands = pytest.mark.parametrize("command", sorted(COMMANDS))


class _StalledPrices:
    """A public candle API that stalls on the buy's own read until ``release`` is set.

    Later reads answer another close, so a price read again under the lock would show in the fill.
    """

    def __init__(self) -> None:
        self.sizing = threading.Event()
        self.reading = threading.Event()
        self.release = threading.Event()
        self.reads = 0

    def __call__(self, venue: str, pair: str) -> list:
        if not self.sizing.is_set():
            return spot._bars(spot.ENTRY)
        self.reads += 1
        if self.reads > 1:
            return spot._bars(("10", "10", "99"))
        self.reading.set()
        assert self.release.wait(10)
        return spot._bars(spot.ENTRY)


def _arm_another_venue(home) -> None:
    loaded = config.load_config(home)
    loaded.armed.append(changes._record(home, mode="paper", **OTHER))
    config.save_config(home, loaded)


def _while_the_buy_reads(home, monkeypatch, command):
    """Run one paper tick whose buy stalls on its price read, and ``command`` meanwhile. Returns its result."""
    prices = _StalledPrices()
    venue = PaperVenue(
        spot.VENUE, rules_provider=default_rules, candle_reader=prices, home=home, starting_cash=Decimal(1000)
    )
    held = venue.order_by_coid

    def sizing(coid):
        prices.sizing.set()  # the tick asks this just before it sizes its buy
        return held(coid)

    monkeypatch.setattr(venue, "order_by_coid", sizing)
    # A command that had to wait for the lock is refused in half a second instead of five.
    monkeypatch.setattr(live_gate, "home_file_lock", functools.partial(config.home_file_lock, timeout=0.5))
    outcome: dict = {}

    def tick() -> None:
        try:
            outcome["rc"] = spot._tick(home, venue, spot.ENTRY)
        except BaseException as exc:  # noqa: BLE001 - reported by the assertion below
            outcome["error"] = exc

    worker = threading.Thread(target=tick)
    worker.start()
    try:
        assert prices.reading.wait(10), "the buy never read its price"
        result = command()
    finally:
        prices.release.set()
        worker.join(30)
    assert outcome == {"rc": 0}
    return result


def _fills(home) -> list[dict]:
    return json.loads((home / "run" / f"paper-{spot.VENUE}.json").read_text(encoding="utf-8"))["recent_fills"]


def _committed(home) -> set[str]:
    return dispatched_coids(OperationalStore(home / "ops.sqlite"))


@commands
def test_a_command_on_another_venue_does_not_wait_for_a_buy_reading_its_price(home, monkeypatch, command):
    spot._arm(home, mode="paper")
    _arm_another_venue(home)
    assert _while_the_buy_reads(home, monkeypatch, lambda: COMMANDS[command](home, OTHER))
    (fill,) = _fills(home)
    assert (fill["coid"], fill["side"], Decimal(str(fill["price"]))) == (ENTRY_COID, "buy", READ_PRICE)


def test_a_freeze_does_not_wait_for_a_buy_reading_its_price_and_that_buy_does_not_go_in(home, monkeypatch):
    spot._arm(home, mode="paper")
    frozen = _while_the_buy_reads(home, monkeypatch, lambda: live_gate.engage_kill(home, reason="test", now=1))
    assert frozen.engaged
    assert not _fills(home)
    assert ENTRY_COID not in _committed(home)
    detail = spot._tick_records(home)[-1]["detail"]
    assert detail["kill_switch"] and not detail["entry_coid"]


@commands
def test_a_pause_or_stop_of_the_buying_run_while_it_reads_its_price_keeps_that_buy_out(home, monkeypatch, command):
    spot._arm(home, mode="paper")
    assert _while_the_buy_reads(home, monkeypatch, lambda: COMMANDS[command](home, OWN))
    assert not _fills(home)
    assert ENTRY_COID not in _committed(home)
    detail = spot._tick_records(home)[-1]["detail"]
    assert detail["entries_paused"] and not detail["kill_switch"] and not detail["entry_coid"]


@pytest.mark.parametrize("candles", [None, []], ids=["unavailable", "no candle"])
def test_a_failed_price_read_writes_nothing(home, candles):
    spot._arm(home, mode="paper")

    def read(venue, pair):
        if candles is None:
            raise CandleFetchError("public candles unavailable")
        return candles

    venue = PaperVenue(
        spot.VENUE, rules_provider=default_rules, candle_reader=read, home=home, starting_cash=Decimal(1000)
    )
    wallet = home / "run" / f"paper-{spot.VENUE}.json"
    before = wallet.read_bytes()
    assert spot._tick(home, venue, spot.ENTRY) == 0
    assert wallet.read_bytes() == before
    assert ENTRY_COID not in _committed(home)


H = 3_600_000
READ_AT = 2 * H - 1_000  # a SOL buy reads its prices a second before bar 1 closes
LOCKED_AT = 2 * H + 1_000  # and gets the entry lock a second after it closed
RULES = PairRules(ordermin=Decimal("0.001"), costmin=Decimal("0.5"), lot_decimals=5, price_decimals=4)


def _candle(ts_ms: int, low: str, close: str = "100") -> Candle:
    c = Decimal(close)
    return Candle(ts_ms=ts_ms, open=c, high=c + 1, low=Decimal(low), close=c, volume=Decimal(1))


class _Held(Exception):
    """What the buy's check under the lock raises when a pause or stop of its run saved first."""


def _buy_sol_as_bar_1_closes(
    home, eth_lows: tuple[str, str], *, held: bool = False
) -> tuple[list[dict], list[tuple[str, bool]]]:
    """Buy SOL beside a resting ETH stop at 95, then check the wallet again once bar 1 has closed.

    ETH's bar 1 low is ``eth_lows[0]`` when the buy reads it and ``eth_lows[1]`` once that bar has closed.
    With ``held``, the buy is refused under the lock. Returns the wallet's fills and each price read, with
    whether the buy held the entry lock then.
    """
    (home / "run").mkdir(parents=True, exist_ok=True)
    stop = {"coid": "eth-entry", "pair": "ETHUSD", "side": "sell", "qty": "1", "stop_price": "95"}
    wallet = {
        "balances": {"USD": "1000", "ETH": "1"},
        "open_orders": [stop],
        "recent_fills": [],
        "last_applied_ts_by_pair": {"ETHUSD": 0},
    }
    (home / "run" / "paper-kraken.json").write_text(json.dumps(wallet), encoding="utf-8")
    now = {"ms": READ_AT}
    bars = {
        "ETHUSD": [_candle(0, "99"), _candle(H, eth_lows[0])],
        "SOLUSD": [_candle(0, "10", "10"), _candle(H, "10", "10")],
    }
    reads: list[tuple[str, bool]] = []
    locked = False

    def read(venue, pair):
        reads.append((pair, locked))
        return list(bars[pair])

    venue = PaperVenue(
        "kraken",
        rules_provider=lambda pair: RULES,
        candle_reader=read,
        home=home,
        clock=lambda: now["ms"] / 1000,
        timeframe_for_pair=lambda pair: "1h",
    )
    try:
        with venue.entry_prices("sol-entry", "SOLUSD"):
            locked = True  # the caller takes the entry lock here, and it stays busy until bar 1 has closed
            now["ms"] = LOCKED_AT
            bars["ETHUSD"] = [_candle(0, "99"), _candle(H, eth_lows[1]), _candle(2 * H, "99")]
            bars["SOLUSD"].append(_candle(2 * H, "10", "10"))
            if held:
                raise _Held
            venue.place_entry_with_stop("sol-entry", Decimal(1), Decimal(5), pair="SOLUSD")
    except _Held:
        pass
    locked = False
    venue.snapshot()  # the next check reads afresh
    return json.loads((home / "run" / "paper-kraken.json").read_text(encoding="utf-8"))["recent_fills"], reads


def test_a_buy_reads_every_pair_with_a_resting_stop_before_it_takes_the_lock(home):
    _, reads = _buy_sol_as_bar_1_closes(home, ("99", "99"))
    assert reads[:2] == [("ETHUSD", False), ("SOLUSD", False)]
    assert all(not locked for _, locked in reads)


@pytest.mark.parametrize("held", [False, True], ids=["bought", "refused under the lock"])
def test_a_bar_that_closes_while_a_buy_waits_for_the_lock_is_checked_later_with_its_final_low(home, held):
    fills, _ = _buy_sol_as_bar_1_closes(home, ("99", "90"), held=held)
    bought = [] if held else [("SOLUSD", "buy", None)]
    assert [(f["pair"], f["side"], f.get("order_coid")) for f in fills] == [*bought, ("ETHUSD", "sell", "eth-entry")]


def test_a_buy_dates_its_fill_and_any_stop_its_prices_fill_when_it_read_them(home):
    fills, _ = _buy_sol_as_bar_1_closes(home, ("90", "90"))
    assert [(f["pair"], f["side"], f["ts_ms"]) for f in fills] == [
        ("ETHUSD", "sell", READ_AT),
        ("SOLUSD", "buy", READ_AT),
    ]
