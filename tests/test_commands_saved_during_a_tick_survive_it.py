"""A command saved while a tick runs survives that tick, on paper and live.

``run.tick`` ends by saving the armed records (the owned quantity it measured,
and a pending pack version once flat). ``save_config`` writes only the fields
the tick changed onto ``config.json`` as it stands, so a pause, resume,
daily-loss change or disarm saved while the tick runs is never overwritten by
the tick's older copy, whichever of the two saves lands first.
``PaperService.disarm`` takes the paper command lock, as the other paper
commands do. ``cli._tick_one_venue`` takes the venue's ``TickLock`` before it
loads the paper wallet, so a stop raise made during a tick is refused as a
running tick instead of being applied and then overwritten by the tick's older
copy of the wallet. The kill switch has a file of its own, which no tick writes.

Each race is staged at the moment that lost the change before: the command
runs on another thread right after the tick re-reads ``config.json`` for its
end-of-tick save (or right after the CLI builds the paper wallet), and the tick
then finishes. The other order is staged too: the command reads ``config.json``
and is held before its save while the tick saves. A live tick saves the whole
config, so a paper arm's command on another venue is in the same race as the
live arm's own.

Runs on an in-memory venue and fake candles, with the release gate patched
in-process (``live_capable_release``); ``PAPER_ONLY_RELEASE`` stays True in
source.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path

import pytest
from fakes.live_grant import write_grant

from krellbot import config as kb_config
from krellbot import run
from krellbot.application import live_gate
from krellbot.application.paper import CODE_INVALID_REQUEST, CODE_TICK_RUNNING, PaperService
from krellbot.config import ArmedPack, Config, load_config, save_config
from krellbot.pack.model import Candle
from krellbot.venues.base import UNKNOWN_OUTCOME, Balance, KeyPerms, OpenOrder, OrderOutcome, OrderRef, PairRules, Truth
from tests.test_paper_run_fills_route import _seed_rules

pytestmark = pytest.mark.usefixtures("live_capable_release")

VENUE = "kraken"
PAIR = "SUIUSD"
BASE = "SUI"
OTHER_VENUE = "coinbase"  # a paper arm on another venue, during a live tick
OTHER_PAIR = "ETH-USD"
PACK = "race-run"
H = 3_600_000
T0 = 1_772_409_600_000  # 2026-03-02T00:00Z, the first fake bar
RACE_WINDOW = 0.5  # seconds the tick waits for the command before it saves

# The pack enters when close crosses above sma2 and exits when it crosses below.
FLAT = ("10", "10", "10")  # no signal
ENTRY = ("10", "10", "12")  # entry on bar 2, stop 6 (12 x (1 - 50/100))
HOLD = (*ENTRY, "13")  # bar 3 neither enters nor exits
HOLD_AGAIN = (*HOLD, "14")
ENTRY_STOP = Decimal(6)
RAISED = Decimal(8)  # above the entry stop, below the last closes

MODES = pytest.mark.parametrize("mode", ["paper", "live"])


def _candle(i: int, close: str) -> Candle:
    c = Decimal(close)
    return Candle(ts_ms=T0 + i * H, open=c, high=c + 1, low=c - 1, close=c, volume=Decimal(100))


def _bars(closes: tuple[str, ...]) -> list[Candle]:
    return [_candle(i, close) for i, close in enumerate(closes)]


def _pack(directory: Path, *, pack_id: str = PACK, venue: str = VENUE, pair: str = PAIR) -> Path:
    pack = {
        "schema_version": 1,
        "id": pack_id,
        "version": "1.0.0",
        "label": "Commands during a tick",
        "author": "krellbot tests",
        "timeframe": "1h",
        "indicators": {"sma2": {"fn": "sma", "src": "close", "len": 2}},
        "entry": ["close", "crosses_above", "sma2"],
        "exit": ["close", "crosses_below", "sma2"],
        "risk": {"max_account_pct": 100, "stop": {"type": "pct", "pct": 50}},
        "markets": [{"venue": venue, "pair": pair}],
    }
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{pack_id}.json"
    path.write_text(json.dumps(pack), encoding="utf-8")
    return path


def _record(home: Path, *, mode: str, venue: str = VENUE, pair: str = PAIR, pack_id: str = PACK, **fields) -> ArmedPack:
    return ArmedPack(
        pack_path=str(_pack(home / "packs", pack_id=pack_id, venue=venue, pair=pair)),
        pack_sha256="0" * 64,
        pack_id=pack_id,
        pack_version="1.0.0",
        venue=venue,
        pair=pair,
        cap=Decimal(100),
        stop=Decimal(5),
        mode=mode,
        starting_cash=fields.pop("starting_cash", Decimal(1000) if mode == "paper" else None),
        requires_license=False,
        armed_at_ts=1,
        **fields,
    )


def _arm(home: Path, monkeypatch: pytest.MonkeyPatch, *records: ArmedPack) -> None:
    if any(r.mode == "live" for r in records):
        monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "1")
        for r in records:
            if r.mode == "live":
                write_grant(home, venue=r.venue, pair=r.pair)
    save_config(home, Config(armed=list(records)))


def _stored(home: Path, venue: str = VENUE, pair: str = PAIR) -> ArmedPack | None:
    return kb_config.find_armed(load_config(home), venue, pair)


class _Venue:
    """In-memory venue: the entry fills in full and rests its stop; nothing else moves."""

    def __init__(self, *, mode: str = "paper") -> None:
        self.mode = mode
        self.base = Decimal(0)
        self.orders: list[OpenOrder] = []
        self.entries: list[Decimal] = []

    def rules(self, pair: str) -> PairRules:
        return PairRules(ordermin=Decimal("0.01"), costmin=Decimal("0.5"), lot_decimals=8, price_decimals=5)

    def snapshot(self) -> Truth:
        balances = [Balance(asset="USD", free=Decimal(1000))]
        if self.base > 0:
            balances.append(Balance(asset=BASE, free=self.base))
        return Truth(balances=balances, open_orders=list(self.orders), recent_fills=[])

    def place_entry_with_stop(self, coid: str, qty: Decimal, stop: Decimal, *, pair: str) -> OrderRef:
        self.entries.append(qty)
        self.base += qty
        self.orders.append(OpenOrder(id="S-" + coid, coid=coid, pair=pair, side="sell", qty=qty, stop_price=stop))
        return OrderRef(id=coid, coid=coid, pair=pair, side="buy", qty=qty, filled_qty=qty, stop_price=stop)

    def place_exit(self, coid: str, qty: Decimal, *, pair: str) -> OrderRef:
        raise AssertionError("no exit in these ticks")

    def place_stop(self, coid: str, qty: Decimal, stop: Decimal, *, pair: str) -> OrderRef:
        raise AssertionError("the entry's stop rests")

    def cancel_stops(self, pair: str) -> None:
        raise AssertionError("no exit in these ticks")

    def raise_stop(self, pair: str, new_stop: Decimal) -> None:
        pass

    def order_by_coid(self, coid: str) -> OpenOrder | None:
        return None

    def order_outcome(self, coid: str, *, pair: str) -> OrderOutcome:
        return UNKNOWN_OUTCOME

    def check_key(self) -> KeyPerms:
        return KeyPerms(can_trade=True, can_withdraw=False)


class _DuringTheSave:
    """Run ``command`` on another thread right after the tick re-reads config.json to save it.

    The tick's pack loop reports each pack done (``on_pack_completed``); the
    next ``load_config`` on the tick's thread is its end-of-tick read. The
    command starts there and gets ``RACE_WINDOW`` to finish before the tick
    goes on to save. A command that waits on the paper command lock finishes
    once the tick has saved.
    """

    def __init__(self, monkeypatch: pytest.MonkeyPatch, command: Callable[[], object]) -> None:
        self.command = command
        self.result: object = None
        self.error: BaseException | None = None
        self.thread: threading.Thread | None = None
        self._loop_done = False
        real = kb_config.load_config
        tick_thread = threading.get_ident()

        def load_config(home, *args, **kwargs):
            config = real(home, *args, **kwargs)
            if self._loop_done and self.thread is None and threading.get_ident() == tick_thread:
                self.thread = threading.Thread(target=self._run, daemon=True)
                self.thread.start()
                self.thread.join(timeout=RACE_WINDOW)
            return config

        monkeypatch.setattr(kb_config, "load_config", load_config)

    def pack_completed(self, pack_id: str, pair: str) -> None:
        self._loop_done = True

    def _run(self) -> None:
        try:
            self.result = self.command()
        except BaseException as exc:  # noqa: BLE001 - re-raised on the test's thread
            self.error = exc

    def outcome(self) -> object:
        assert self.thread is not None, "the tick re-read config.json after its pack loop"
        self.thread.join(timeout=10)
        assert not self.thread.is_alive(), "the command finished once the tick saved"
        if self.error is not None:
            raise self.error
        return self.result


def _tick(home: Path, venue: _Venue, closes: tuple[str, ...], race: _DuringTheSave | None = None) -> int:
    return run.tick(
        venue=VENUE,
        venue_obj=venue,
        reader=lambda v, p: _bars(closes),
        home=home,
        on_pack_completed=None if race is None else race.pack_completed,
    )


def _ok(result) -> None:
    assert result.ok and result.effect == "changed", (result.code, result.message)


# ---- run.tick's end-of-tick save -------------------------------------------------------


def test_a_pause_saved_while_a_paper_tick_enters_survives_with_the_entry(home, monkeypatch):
    _arm(home, monkeypatch, _record(home, mode="paper"))
    venue = _Venue()
    race = _DuringTheSave(monkeypatch, lambda: PaperService(home=home).pause_entries(venue=VENUE, pair=PAIR))

    assert _tick(home, venue, ENTRY, race) == 0
    _ok(race.outcome())

    stored = _stored(home)
    assert stored.entries_paused is True, "the pause outlived the tick's save"
    assert venue.entries and stored.owned_qty == venue.entries[0], "and the tick's own owned quantity was saved"


def test_a_resume_saved_while_a_paper_tick_runs_survives_it(home, monkeypatch):
    _arm(home, monkeypatch, _record(home, mode="paper", entries_paused=True))
    race = _DuringTheSave(monkeypatch, lambda: PaperService(home=home).resume_entries(venue=VENUE, pair=PAIR))

    assert _tick(home, _Venue(), FLAT, race) == 0
    _ok(race.outcome())

    assert _stored(home).entries_paused is False


@MODES
def test_a_daily_loss_limit_saved_while_a_tick_runs_survives_it(home, monkeypatch, mode):
    # A live arm takes a limit too (it holds its entries); it needs a starting cash to be a percent of.
    _arm(home, monkeypatch, _record(home, mode=mode, starting_cash=Decimal(1000)))
    race = _DuringTheSave(
        monkeypatch, lambda: PaperService(home=home).set_daily_loss_limit(venue=VENUE, pair=PAIR, pct="2.5")
    )

    assert _tick(home, _Venue(mode=mode), FLAT, race) == 0
    assert race.outcome() == "changed"

    assert _stored(home).daily_loss_limit_pct == Decimal("2.5")


def test_a_disarm_saved_while_a_paper_tick_runs_survives_it(home, monkeypatch):
    _arm(home, monkeypatch, _record(home, mode="paper"))
    race = _DuringTheSave(monkeypatch, lambda: PaperService(home=home).disarm(venue=VENUE, pair=PAIR))

    assert _tick(home, _Venue(), FLAT, race) == 0
    assert race.outcome().ok

    assert _stored(home) is None, "the tick did not write the disarmed arm back"
    assert load_config(home).armed == []


@pytest.mark.parametrize("command", ["pause", "resume", "daily_loss", "disarm"])
def test_a_paper_arms_command_saved_while_a_live_tick_runs_on_another_venue_survives_it(home, monkeypatch, command):
    paper = _record(
        home, mode="paper", venue=OTHER_VENUE, pair=OTHER_PAIR, pack_id="paper-run", entries_paused=command == "resume"
    )
    _arm(home, monkeypatch, _record(home, mode="live"), paper)
    service = PaperService(home=home)
    commands = {
        "pause": lambda: service.pause_entries(venue=OTHER_VENUE, pair=OTHER_PAIR),
        "resume": lambda: service.resume_entries(venue=OTHER_VENUE, pair=OTHER_PAIR),
        "daily_loss": lambda: service.set_daily_loss_limit(venue=OTHER_VENUE, pair=OTHER_PAIR, pct="3"),
        "disarm": lambda: service.disarm(venue=OTHER_VENUE, pair=OTHER_PAIR),
    }
    race = _DuringTheSave(monkeypatch, commands[command])

    assert _tick(home, _Venue(mode="live"), FLAT, race) == 0
    result = race.outcome()
    assert result == "changed" if command == "daily_loss" else result.ok

    stored = _stored(home, OTHER_VENUE, OTHER_PAIR)
    if command == "disarm":
        assert stored is None
    elif command == "daily_loss":
        assert stored.daily_loss_limit_pct == Decimal(3)
    else:
        assert stored.entries_paused is (command == "pause")
    assert _stored(home).mode == "live", "the live arm is still there"


@MODES
def test_the_kill_switch_engaged_while_a_tick_runs_stays_engaged(home, monkeypatch, mode):
    _arm(home, monkeypatch, _record(home, mode=mode))
    race = _DuringTheSave(monkeypatch, lambda: live_gate.engage_kill(home, reason="operator halt", now=1_700_000_000))

    assert _tick(home, _Venue(mode=mode), FLAT, race) == 0
    assert race.outcome().engaged

    assert live_gate.kill_state(home).engaged
    venue = _Venue(mode=mode)
    assert _tick(home, venue, ENTRY) == 0
    assert venue.entries == [], "the next tick sends no entry"


# ---- the tick saves between a command's read and its save ---------------------------------


class _TickSavesInsideTheCommand:
    """Hold ``command`` between its read of config.json and its save while the tick saves.

    When the tick's thread makes its end-of-tick save, ``command`` starts on
    another thread. It reads config.json and is held at its own save until
    the tick has saved, then saves. ``order`` records whose save landed first.
    """

    def __init__(self, monkeypatch: pytest.MonkeyPatch, command: Callable[[], object]) -> None:
        self.command = command
        self.result: object = None
        self.error: BaseException | None = None
        self.thread: threading.Thread | None = None
        self.order: list[str] = []
        self._loop_done = False
        self._command_read = threading.Event()
        self._tick_saved = threading.Event()
        real = kb_config.save_config
        tick_thread = threading.get_ident()

        def save_config(home, config):
            me = threading.get_ident()
            if me == tick_thread and self._loop_done and self.thread is None:
                self.thread = threading.Thread(target=self._run, daemon=True)
                self.thread.start()
                self._command_read.wait(timeout=RACE_WINDOW)
                real(home, config)
                self.order.append("tick")
                self._tick_saved.set()
                return
            if self.thread is not None and me == self.thread.ident:
                self._command_read.set()
                self._tick_saved.wait(timeout=RACE_WINDOW)
                real(home, config)
                self.order.append("command")
                return
            real(home, config)

        monkeypatch.setattr(kb_config, "save_config", save_config)

    def pack_completed(self, pack_id: str, pair: str) -> None:
        self._loop_done = True

    def _run(self) -> None:
        try:
            self.result = self.command()
        except BaseException as exc:  # noqa: BLE001 - re-raised on the test's thread
            self.error = exc

    def outcome(self) -> object:
        assert self.thread is not None, "the tick made its end-of-tick save"
        self.thread.join(timeout=10)
        assert not self.thread.is_alive(), "the command finished"
        if self.error is not None:
            raise self.error
        assert self.order == ["tick", "command"], "the tick saved between the command's read and its save"
        return self.result


_COMMANDS = {
    "pause": (lambda s: s.pause_entries(venue=VENUE, pair=PAIR), {}, lambda a: a.entries_paused is True),
    "resume": (
        lambda s: s.resume_entries(venue=VENUE, pair=PAIR),
        {"entries_paused": True},
        lambda a: a.entries_paused is False,
    ),
    "daily_loss": (
        lambda s: s.set_daily_loss_limit(venue=VENUE, pair=PAIR, pct="2.5"),
        {},
        lambda a: a.daily_loss_limit_pct == Decimal("2.5"),
    ),
}


def _race_tick(home: Path, venue: _Venue, closes: tuple[str, ...], race: _TickSavesInsideTheCommand) -> int:
    return run.tick(
        venue=VENUE,
        venue_obj=venue,
        reader=lambda v, p: _bars(closes),
        home=home,
        on_pack_completed=race.pack_completed,
    )


@pytest.mark.parametrize("command", ["daily_loss", "pause"])  # a paused arm does not enter
def test_a_command_held_while_an_entering_tick_saves_keeps_its_change_and_the_entry(home, monkeypatch, command):
    run_command, fields, applied = _COMMANDS[command]
    _arm(home, monkeypatch, _record(home, mode="paper", **fields))
    venue = _Venue()
    race = _TickSavesInsideTheCommand(monkeypatch, lambda: run_command(PaperService(home=home)))

    assert _race_tick(home, venue, ENTRY, race) == 0
    race.outcome()

    stored = _stored(home)
    assert applied(stored), "the command's change survived the tick's save"
    assert venue.entries and stored.owned_qty == venue.entries[0], (
        "and the tick's owned quantity survived the command's"
    )


@pytest.mark.parametrize("command", sorted(_COMMANDS))
def test_a_command_held_while_a_flat_tick_adopts_a_pending_version_keeps_both(home, monkeypatch, command):
    run_command, fields, applied = _COMMANDS[command]
    _arm(home, monkeypatch, _record(home, mode="paper", pending_version="1.1.0", **fields))
    race = _TickSavesInsideTheCommand(monkeypatch, lambda: run_command(PaperService(home=home)))

    assert _race_tick(home, _Venue(), FLAT, race) == 0
    race.outcome()

    stored = _stored(home)
    assert applied(stored), "the command's change survived the tick's save"
    assert (stored.pack_version, stored.pending_version) == ("1.1.0", None), "and the tick's adoption survived"


def test_a_disarm_held_while_an_entering_tick_saves_leaves_the_arm_disarmed(home, monkeypatch):
    _arm(home, monkeypatch, _record(home, mode="paper"))
    venue = _Venue()
    race = _TickSavesInsideTheCommand(monkeypatch, lambda: PaperService(home=home).disarm(venue=VENUE, pair=PAIR))

    assert _race_tick(home, venue, ENTRY, race) == 0
    assert race.outcome().ok

    assert venue.entries, "the tick entered and saved first"
    assert _stored(home) is None, "the disarm saved after it still removed the arm"


# ---- PaperService.disarm and the paper command lock -----------------------------------


def test_a_disarm_waits_for_the_paper_command_lock(home, monkeypatch):
    _arm(home, monkeypatch, _record(home, mode="paper"))
    outcome: list = []

    with kb_config._paper_command_transaction(home) as acquired:
        assert acquired
        waiting = threading.Thread(
            target=lambda: outcome.append(PaperService(home=home).disarm(venue=VENUE, pair=PAIR)), daemon=True
        )
        waiting.start()
        waiting.join(timeout=RACE_WINDOW)
        assert waiting.is_alive(), "the disarm waits while another command holds the lock"
        assert _stored(home) is not None
    waiting.join(timeout=10)

    assert outcome and outcome[0].ok
    assert _stored(home) is None


def test_a_disarm_refuses_as_busy_and_changes_nothing_when_the_lock_stays_held(home, monkeypatch):
    _arm(home, monkeypatch, _record(home, mode="paper"))
    real = kb_config._paper_command_transaction
    monkeypatch.setattr(kb_config, "_paper_command_transaction", lambda h, timeout=5.0: real(h, timeout=0.2))
    before = kb_config.config_path(home).read_bytes()
    outcome: list = []

    with real(home) as acquired:
        assert acquired
        waiting = threading.Thread(
            target=lambda: outcome.append(PaperService(home=home).disarm(venue=VENUE, pair=PAIR)), daemon=True
        )
        waiting.start()
        waiting.join(timeout=10)

    [result] = outcome
    assert (result.ok, result.code) == (False, CODE_INVALID_REQUEST)
    assert "another paper command" in result.message
    assert kb_config.config_path(home).read_bytes() == before


# ---- cli._tick_one_venue and the paper wallet ------------------------------------------


def _no_fetch(*_args, **_kwargs):
    raise AssertionError("an offline tick never fetches")


def _cli_tick(home: Path, closes: tuple[str, ...]) -> int:
    from krellbot.cli import cmd_tick

    csv = home / "data" / f"bars-{len(closes)}.csv"
    csv.parent.mkdir(parents=True, exist_ok=True)
    rows = [f"{c.ts_ms},{c.open},{c.high},{c.low},{c.close},{c.volume}" for c in _bars(closes)]
    csv.write_text("\n".join(["ts_ms,open,high,low,close,volume", *rows]) + "\n", encoding="utf-8")
    return cmd_tick(["--venue", VENUE, "--offline-candles", str(csv)], fetch=_no_fetch, transport=object())


def _resting_stops(home: Path) -> list[Decimal]:
    """Stop prices of the sell stops the paper wallet rests on the pair."""
    wallet = json.loads((home / "run" / f"paper-{VENUE}.json").read_text(encoding="utf-8"))
    found: list[Decimal] = []

    def walk(node) -> None:
        if isinstance(node, dict):
            stop = node.get("stop_price")
            if stop not in (None, "") and node.get("pair") in (None, PAIR):
                found.append(Decimal(str(stop)))
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(wallet)
    return found


def _paper_arm(home: Path) -> None:
    _seed_rules(home, VENUE, PAIR, BASE, "USD")
    armed = PaperService(home=home).arm(
        _pack(home / "packs"), venue=VENUE, mode="paper", paper_balance=Decimal(1000), correlation_id=PACK
    )
    assert armed.ok, (armed.code, armed.message)


def _raise_when_the_cli_builds_the_wallet(monkeypatch: pytest.MonkeyPatch, home: Path) -> list:
    """Raise the stop right after the CLI's tick builds its paper wallet; returns where the result lands."""
    import krellbot.venues.paper as paper_venues

    real = paper_venues.PaperVenue
    results: list = []
    started: list[bool] = []

    class _Building(real):
        def __init__(self, *args, **kwargs) -> None:
            super().__init__(*args, **kwargs)
            if not started:  # the CLI's wallet; the raise builds one of its own
                started.append(True)
                results.append(PaperService(home=home).raise_stop(venue=VENUE, pair=PAIR, new_stop=RAISED))

    monkeypatch.setattr(paper_venues, "PaperVenue", _Building)
    return results


def test_a_stop_raise_during_a_paper_tick_is_refused_never_applied_then_lost(home, monkeypatch):
    _paper_arm(home)
    assert _cli_tick(home, ENTRY) == 0
    assert _resting_stops(home) == [ENTRY_STOP]
    raised = _raise_when_the_cli_builds_the_wallet(monkeypatch, home)

    assert _cli_tick(home, HOLD) == 0

    [result] = raised
    stops = _resting_stops(home)
    if result.ok:
        assert stops == [RAISED], "a raise reported as applied is still in the wallet after the tick"
    assert (result.ok, result.code) == (False, CODE_TICK_RUNNING), "the tick held the wallet: refused"
    assert stops == [ENTRY_STOP]


def test_a_stop_raise_between_ticks_survives_the_next_tick(home, monkeypatch):
    _paper_arm(home)
    assert _cli_tick(home, ENTRY) == 0
    assert _cli_tick(home, HOLD) == 0

    _ok(PaperService(home=home).raise_stop(venue=VENUE, pair=PAIR, new_stop=RAISED))
    assert _cli_tick(home, HOLD_AGAIN) == 0

    assert _resting_stops(home) == [RAISED]
