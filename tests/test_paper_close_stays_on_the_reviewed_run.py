"""A typed paper close acts only on the run the person reviewed.

The workstation shows the paper run's arm number (``X-Krellbot-Paper-Arm``)
and sends it with ``positions.close``. The engine refuses a close whose arm
number is not the run armed now, and binds every close to the run it first
read. A run stopped before the close takes the venue's tick lock is
answered ``not_armed``. A run armed again, or stopped once the close holds
that lock, before the close saves its marker and cancels the stop, is
refused with ``paper_run_changed`` and keeps its stop and position; one
that changed while the close read candles has no snapshot read. Once the
stop is cancelled, the sale completes whatever happens to the run, so a
``paper_run_changed`` refusal never leaves a stop cancelled.

Each test arms a real paper run through ``PaperService``, buys with the CLI's
offline tick and closes through the loopback API with the paper venue over
fixture candles. No exchange, key or network is touched, and nothing here is
market performance.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest

from krellbot import cli as kb_cli
from krellbot import config as kb_config
from krellbot import run as kb_run
from krellbot.application import live_gate
from krellbot.application.paper import PaperService, build_paper_rules_provider
from krellbot.venues.paper import PaperVenue
from tests import test_entry_size_preview_matches_tick_sizing as fixture
from tests.test_close_position_sells_only_owned_qty import PORT, _asgi, _loopback_app
from tests.test_ns06_api import asgi_call

pytestmark = pytest.mark.usefixtures("fresh_keyring")

MARKET = {"venue": "kraken", "pair": "SUIUSD"}
PACK = "close-run"
BOUGHT = "45.273"  # what the tick buys at 11 with half the paper balance; its stop rests at 10.45
LATER = fixture.NOW_S + 3600  # the close comes one bar after that tick
BARS = [fixture._bar(i, close) for i, close in enumerate(("10", "11", "11.2"))]


def _run_all(steps: list) -> None:
    while steps:
        steps.pop(0)()


class _Venue(PaperVenue):
    """The paper venue, doing what a test asks after it reads its snapshot or as it sells."""

    test_run: _Run | None = None

    def snapshot(self):
        truth = super().snapshot()
        if self.test_run is not None:
            _run_all(self.test_run.on_snapshot)
        return truth

    def place_exit(self, coid, qty, *, pair, order=None):
        if self.test_run is not None:
            _run_all(self.test_run.on_sale)
        return super().place_exit(coid, qty, pair=pair, order=order)


class _Run:
    """A paper run on kraken SUIUSD holding a position and its stop, closed through the loopback API."""

    def __init__(self, home: Path, monkeypatch) -> None:
        fixture._no_outbound_network(monkeypatch)
        fixture._sol_like_rules(home, "kraken", "SUIUSD")
        fixture._arm(home, "kraken", "SUIUSD", balance="1000", cap="50", pack_id=PACK)
        fixture._real_tick(home, "kraken", fixture._cache(home, "kraken", "SUIUSD", "10", "11"), monkeypatch)
        monkeypatch.setattr(kb_run, "_now_seconds", lambda: float(LATER))
        self.home = home
        self.pack_path = home / "packs" / f"{PACK}-kraken-SUIUSD.json"
        self.on_read: list = []
        self.on_snapshot: list = []
        self.on_sale: list = []
        self.app, self.auth = _loopback_app(home, self._open)
        wallet = fixture._wallet(home, "kraken")
        assert wallet["balances"]["SUI"] == BOUGHT and len(wallet["open_orders"]) == 1, wallet

    def _open(self, _armed):
        venue = _Venue(
            "kraken",
            rules_provider=build_paper_rules_provider(self.home, "kraken"),
            candle_reader=lambda _venue, _pair: list(BARS),
            home=self.home,
            starting_cash=Decimal(1000),
            clock=lambda: float(LATER),
            timeframe_for_pair=lambda _pair: "1h",
        )
        venue.test_run = self

        def read(_venue, _pair):
            _run_all(self.on_read)
            return list(BARS)

        return venue, read

    def shown_arm(self) -> str | None:
        """The arm number the workstation's status read shows for this market."""
        headers = [("Host", f"127.0.0.1:{PORT}"), *[h for h in self.auth if h[0] in ("Origin", "Cookie")]]
        status, response_headers, body, _ = asgi_call(
            self.app, method="GET", path="/api/v1/paper/status?venue=kraken&pair=SUIUSD", headers=headers
        )
        assert status == 200, body
        return {name.lower(): value for name, value in response_headers}.get("x-krellbot-paper-arm")

    def close(self, **named) -> dict:
        payload = {"schema_version": "1", "command": "positions.close", "payload": {**MARKET, "confirmation": "SUIUSD"}}
        payload["payload"].update(named)
        status, body, _ = _asgi(self.app, "/api/v1/commands", payload, self.auth)
        assert status == 200, body
        return json.loads(body)

    def stop(self) -> None:
        result = PaperService(home=self.home).disarm(**MARKET)
        assert result.ok, result.message

    def arm_again(self, path: Path | None = None) -> None:
        result = PaperService(home=self.home).arm(
            path or self.pack_path, venue="kraken", mode="paper", paper_balance=Decimal(1000)
        )
        assert result.ok, result.message

    def replace(self) -> None:
        """Stop the run and arm the same strategy again: another run of the same pack."""
        self.stop()
        self.arm_again()


def _armed(home: Path) -> kb_config.ArmedPack | None:
    return kb_config.find_armed(kb_config.load_config(home), "kraken", "SUIUSD")


def _effects(home: Path) -> dict:
    """What a close can change: the paper wallet's coins, resting stop and fills, and the journal's close records."""
    wallet = fixture._wallet(home, "kraken")
    return {
        "balances": wallet["balances"],
        "orders": wallet["open_orders"],
        "fills": wallet["recent_fills"],
        "closes": [r for r in fixture._tick_records(home) if r["detail"].get("reason") == "close"],
    }


def _config_bytes(home: Path) -> bytes:
    return kb_config.config_path(home).read_bytes()


def _pack_file(home: Path, name: str, *, pack_id: str = PACK, stop_pct: int = 5) -> Path:
    pack = fixture._pack("kraken", "SUIUSD", cap="50", pack_id=pack_id)
    pack["risk"]["stop"]["pct"] = stop_pct
    path = home / "packs" / name
    path.write_text(json.dumps(pack), encoding="utf-8")
    return path


def _assert_refused_as_changed(answer: dict) -> None:
    assert (answer["code"], answer["ok"], answer["effect"]) == ("paper_run_changed", False, "refused"), answer
    assert answer["client_order_id"] is None and answer["sold_qty"] is None, answer
    assert answer["message"] == (
        "The paper run you reviewed was stopped or armed again, so nothing was cancelled or sold. "
        "If a run is armed on this venue and pair now, review it, then confirm the close again."
    )


# ---- the arm number the screen showed ---------------------------------------------


def test_a_close_naming_the_arm_the_status_shows_closes_that_run(home, monkeypatch):
    run = _Run(home, monkeypatch)
    shown = run.shown_arm()
    assert shown == _armed(home).arm_id == "1"

    answer = run.close(arm_id=shown)

    assert (answer["code"], answer["ok"], answer["effect"], answer["sold_qty"]) == (
        "position_closed",
        True,
        "changed",
        BOUGHT,
    ), answer
    wallet = fixture._wallet(home, "kraken")
    assert (wallet["balances"]["SUI"], wallet["open_orders"]) == ("0.000", [])
    assert (_armed(home).arm_id, _armed(home).closed_by_operator_at) == ("1", LATER)


def test_a_close_for_an_arm_number_no_longer_armed_changes_nothing(home, monkeypatch):
    run = _Run(home, monkeypatch)
    shown = run.shown_arm()
    run.replace()  # while the person types the pair, the run is stopped and armed again
    before = (_config_bytes(home), _effects(home))

    _assert_refused_as_changed(run.close(arm_id=shown))

    assert (_config_bytes(home), _effects(home)) == before
    assert _armed(home).closed_by_operator_at is None
    # The screen reads the new run's number; a close confirmed for it sells.
    assert run.shown_arm() == "2"
    closed = run.close(arm_id="2")
    assert (closed["code"], closed["sold_qty"]) == ("position_closed", BOUGHT), closed


@pytest.mark.parametrize("arm_id", [1, "01", "", "1 ", "one", ["1"]], ids=repr)
def test_a_malformed_arm_number_is_refused_and_changes_nothing(home, monkeypatch, arm_id):
    run = _Run(home, monkeypatch)
    before = (_config_bytes(home), _effects(home))

    answer = run.close(arm_id=arm_id)

    assert (answer["code"], answer["ok"], answer["effect"]) == ("bad_input", False, "refused"), answer
    assert (_config_bytes(home), _effects(home)) == before


def test_a_run_stopped_with_a_position_closes_once_its_strategy_is_armed_again(home, monkeypatch):
    run = _Run(home, monkeypatch)
    run.stop()
    before = (_config_bytes(home), _effects(home))

    assert run.close(arm_id="1")["code"] == "not_armed"
    assert (_config_bytes(home), _effects(home)) == before

    run.arm_again()
    closed = run.close(arm_id=run.shown_arm())

    assert (closed["code"], closed["sold_qty"]) == ("position_closed", BOUGHT), closed
    assert _armed(home).closed_by_operator_at == LATER


# ---- the run the close first read ----------------------------------------------------


def test_a_run_replaced_before_the_close_takes_the_venue_lock_is_left_untouched(home, monkeypatch):
    run = _Run(home, monkeypatch)
    before = _effects(home)
    replace = [run.replace]

    class _ReplacedFirst(kb_run.TickLock):
        def acquire(self):
            _run_all(replace)
            return super().acquire()

    monkeypatch.setattr(kb_run, "TickLock", _ReplacedFirst)

    _assert_refused_as_changed(run.close())

    assert replace == []
    assert _effects(home) == before
    assert (_armed(home).arm_id, _armed(home).closed_by_operator_at) == ("2", None)


def test_a_run_stopped_before_the_close_takes_the_venue_lock_is_answered_not_armed(home, monkeypatch):
    run = _Run(home, monkeypatch)
    stopped: list = []  # what the home holds once the run is stopped

    def stop() -> None:
        run.stop()
        stopped.append((_config_bytes(home), _effects(home)))

    stop_first = [stop]

    class _StoppedFirst(kb_run.TickLock):
        def acquire(self):
            _run_all(stop_first)
            return super().acquire()

    monkeypatch.setattr(kb_run, "TickLock", _StoppedFirst)

    answer = run.close(arm_id="1")

    assert stop_first == []
    assert (answer["code"], answer["ok"], answer["effect"]) == ("not_armed", False, "refused"), answer
    assert answer["message"] == "No strategy is armed on this venue and pair."
    assert stopped == [(_config_bytes(home), _effects(home))]


@pytest.mark.parametrize("change", ["stopped", "stopped and armed again"])
def test_a_close_reads_no_snapshot_once_its_run_changed_while_it_read_candles(home, monkeypatch, change):
    run = _Run(home, monkeypatch)
    before = _effects(home)
    run.on_read.append(run.stop if change == "stopped" else run.replace)
    snapshots: list[str] = []
    run.on_snapshot.append(lambda: snapshots.append("read"))

    _assert_refused_as_changed(run.close(arm_id="1"))

    assert run.on_read == []
    assert snapshots == [], "the close read the venue's snapshot after its run changed"
    assert _effects(home) == before


@pytest.mark.parametrize("named", [{}, {"arm_id": "1"}], ids=["no arm number", "arm number"])
def test_a_run_stopped_and_armed_again_while_the_close_reads_candles_is_left_untouched(home, monkeypatch, named):
    run = _Run(home, monkeypatch)
    before = _effects(home)
    run.on_read.append(run.replace)

    _assert_refused_as_changed(run.close(**named))

    assert run.on_read == []
    assert _effects(home) == before
    assert (_armed(home).arm_id, _armed(home).closed_by_operator_at) == ("2", None)


def test_a_run_armed_again_from_an_edited_strategy_while_the_close_reads_candles_is_left_untouched(home, monkeypatch):
    run = _Run(home, monkeypatch)
    first = _armed(home)
    before = _effects(home)
    edited = _pack_file(home, "close-run-edited.json", stop_pct=4)

    def edit_and_arm_again() -> None:
        run.stop()
        run.arm_again(edited)

    run.on_read.append(edit_and_arm_again)

    _assert_refused_as_changed(run.close(arm_id="1"))

    now = _armed(home)
    assert (now.pack_id, now.arm_id, now.closed_by_operator_at) == (PACK, "2", None)
    assert now.pack_sha256 != first.pack_sha256
    assert _effects(home) == before


def test_a_record_naming_other_armed_bytes_is_another_run(home, monkeypatch):
    run = _Run(home, monkeypatch)
    before = _effects(home)

    def other_bytes() -> None:
        config = kb_config.load_config(home)
        (record,) = config.armed
        record.pack_sha256 = "f" * 64
        kb_config.save_config(home, config)

    run.on_read.append(other_bytes)

    _assert_refused_as_changed(run.close())

    assert (_armed(home).arm_id, _armed(home).pack_sha256, _armed(home).closed_by_operator_at) == ("1", "f" * 64, None)
    assert _effects(home) == before


@pytest.mark.parametrize("other_pack", [False, True], ids=["stopped", "another strategy refused"])
def test_a_run_stopped_while_the_close_reads_candles_keeps_its_stop_and_position(home, monkeypatch, other_pack):
    run = _Run(home, monkeypatch)
    before = _effects(home)
    tried: list = []

    def stop() -> None:
        run.stop()
        if other_pack:
            path = _pack_file(home, "other-run.json", pack_id="other-run")
            tried.append(PaperService(home=home).arm(path, venue="kraken", mode="paper", paper_balance=Decimal(1000)))

    run.on_read.append(stop)

    _assert_refused_as_changed(run.close(arm_id="1"))

    assert _armed(home) is None
    assert _effects(home) == before
    # The stopped run's kept exits still manage the position and its stop.
    assert [(r.pack_id, r.arm_id) for r in kb_config.tick_records(home)] == [(PACK, "1")]
    if other_pack:
        (result,) = tried
        assert not result.ok and "managed paper exits" in result.message, result


def test_a_run_replaced_after_the_close_read_its_snapshot_is_left_untouched(home, monkeypatch):
    run = _Run(home, monkeypatch)
    before = _effects(home)
    run.on_snapshot.append(run.replace)

    _assert_refused_as_changed(run.close(arm_id="1"))

    assert run.on_snapshot == []
    assert _effects(home) == before
    assert (_armed(home).arm_id, _armed(home).closed_by_operator_at) == ("2", None)


def test_a_run_replaced_once_its_stop_was_cancelled_still_has_its_position_sold(home, monkeypatch):
    run = _Run(home, monkeypatch)
    run.on_sale.append(run.replace)

    answer = run.close(arm_id="1")

    assert run.on_sale == []
    assert (answer["code"], answer["ok"], answer["sold_qty"]) == ("position_closed", True, BOUGHT), answer
    wallet = fixture._wallet(home, "kraken")
    assert (wallet["balances"]["SUI"], wallet["open_orders"]) == ("0.000", [])
    # The sale keeps its record, and the strategy owns nothing more.
    (record,) = _effects(home)["closes"]
    assert (record["pack"], record["detail"]["exit_qty"]) == (PACK, BOUGHT)
    assert Decimal(record["detail"]["owned_qty_after"]) == 0
    # The close acted on the run it was confirmed for: the new run's buys are its own.
    assert (_armed(home).arm_id, _armed(home).closed_by_operator_at) == ("2", None)


# ---- changes that keep the run the same ------------------------------------------


@pytest.mark.parametrize("when", ["before", "during"])
@pytest.mark.parametrize("change", ["pause", "freeze"])
def test_a_paused_or_frozen_run_still_closes(home, monkeypatch, change, when):
    run = _Run(home, monkeypatch)

    def act() -> None:
        if change == "pause":
            result = PaperService(home=home).pause_entries(**MARKET)
            assert result.ok, result.message
        else:
            live_gate.engage_kill(home, reason="operator halt", now=fixture.NOW_S)

    if when == "before":
        act()
    else:
        run.on_read.append(act)

    answer = run.close(arm_id="1")

    assert (answer["code"], answer["sold_qty"]) == ("position_closed", BOUGHT), answer
    assert (_armed(home).arm_id, _armed(home).closed_by_operator_at) == ("1", LATER)


def test_a_scheduled_tick_while_the_close_runs_does_nothing(home, monkeypatch, capsys):
    run = _Run(home, monkeypatch)
    csv = fixture._cache(home, "kraken", "SUIUSD", "10", "11", "11.2")
    ticked: list[int] = []

    def tick() -> None:
        transport = fixture._FailingTransport()
        ticked.append(kb_cli._tick_one_venue(home, "kraken", offline=csv, fetch=fixture._fail, transport=transport))

    run.on_read.append(tick)
    records = len(fixture._tick_records(home))
    capsys.readouterr()

    answer = run.close(arm_id="1")

    assert ticked == [0] and "another tick running" in capsys.readouterr().out
    assert (answer["code"], answer["sold_qty"]) == ("position_closed", BOUGHT), answer
    assert [r["detail"].get("reason") for r in fixture._tick_records(home)[records:]] == ["close"]
