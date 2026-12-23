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
from krellbot.storage.database import OperationalStore
from krellbot.storage.outbox import dispatched_coids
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


def test_a_failed_price_read_writes_nothing(home):
    spot._arm(home, mode="paper")

    def unavailable(venue, pair):
        raise CandleFetchError("public candles unavailable")

    venue = PaperVenue(
        spot.VENUE, rules_provider=default_rules, candle_reader=unavailable, home=home, starting_cash=Decimal(1000)
    )
    wallet = home / "run" / f"paper-{spot.VENUE}.json"
    before = wallet.read_bytes()
    assert spot._tick(home, venue, spot.ENTRY) == 0
    assert wallet.read_bytes() == before
    assert ENTRY_COID not in _committed(home)
