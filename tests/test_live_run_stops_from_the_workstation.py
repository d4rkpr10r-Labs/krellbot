"""A live run stops from the workstation.

Run's Stop works on a live arm: the workstation's ``live.disarm`` command
(``application.paper.stop_live_run``) does what ``run.disarm_pack`` does for a
live record, through the same code (``run.remove_armed``):

* a build that cannot manage the home's live state (``storage.live_marker``)
  refuses it with the guard's words, and nothing changes;
* otherwise the armed record is removed, unless another writer armed that
  market again meanwhile, and the venue's live state is listed again, so the
  live-state marker keeps what still holds it and clears once nothing does.

The stored record decides: only a live record is stopped as live, whatever the
request says, never a paper run, a record of neither mode or a market that
also holds a paper record, and ``paper.disarm`` still refuses a live run. The
stop takes the venue's tick lock, as Close position does, so it never lands
while a check runs there (it is refused, and the check keeps everything it
wrote), and no check, close or second stop runs while it holds the venue; a
check in the moment between the stop and its settle finds no run. It sends
nothing to the exchange: the position and the stop resting there stay. Each
stop leaves one receipt in the journal, as a paper stop does, with the live
mode, so the paper ledger never reads it as a paper run's end. The
workstation's command passes the loopback API's host, origin, session and CSRF
checks like every other command.

What a stop leaves is pinned too: an unresolved live order and a held stop
sale stay for a live check or the operator and hold only live buys on the
venue, an unfinished stop cancel stays for the same strategy's next check, the
kill switch stays as it was, the same strategy armed live again takes back the
position its journal shows while another strategy does not, and the market
takes the new arm that the live run's record refused, so a live strategy can
be replaced.

Every venue here is an in-memory fake that records each call, the transport
is a fake, the keyring is the fake backend and the home is a temporary
directory. ``PAPER_ONLY_RELEASE`` stays True in source: a build that can
manage live state is simulated in-process by patching the flag and
``krellbot.__version__``.
"""

from __future__ import annotations

import json
import socket
import threading
from decimal import Decimal
from pathlib import Path

import pytest
from fakes.fake_kraken import FakeKrakenTransport
from fakes.live_grant import write_grant

import krellbot
from krellbot import config as kb_config
from krellbot import journal as kb_journal
from krellbot import release_policy, run
from krellbot.application import live_gate
from krellbot.application import paper as paper_app
from krellbot.config import ArmedPack, Config, load_config, save_config
from krellbot.execution.obligations import read_obligations
from krellbot.pack.model import Candle
from krellbot.run.lock import TickLock
from krellbot.run.reconcile import OwnershipIdentity
from krellbot.storage import live_marker
from krellbot.storage.database import OperationalStore
from krellbot.storage.outbox import Outbox
from krellbot.venues.base import Balance, KeyPerms, OpenOrder, OrderOutcome, OrderRef, PairRules, Truth
from tests.test_ns06_api import TEST_PORT, _build_app, _post_json, _session_from_cookies, asgi_call

VENUE = "kraken"
PAIR = "SUIUSD"
BASE = "SUI"
OTHER_PAIR = "ETHUSD"
PACK = "live-stop"
OTHER_PACK = "live-stop-other"
NEWER = "1.0.0-rc.1"
MARKER = "live-state-marker.json"
READ_ONLY = live_marker.CODE_LIVE_READ_ONLY
NOW = 1_772_500_000
ARMED_AT = 1_772_400_000

H = 3_600_000
T0 = 1_772_409_600_000  # 2026-03-02T00:00Z, the first fake bar
OWNED = Decimal(5)
ENTRY_STOP = Decimal(6)
# The pack enters when close crosses above sma2 and exits when it crosses below.
FLAT = ("10", "10", "10")
ENTRY = ("10", "10", "12")  # an entry on bar 2, its stop at 6 (12 x (1 - 50/100))
HOLD = (*ENTRY, "13")  # bar 3 neither enters nor exits
ENTRY_BAR = T0 + 2 * H
LOST_BAR = T0 + H

HOST = f"127.0.0.1:{TEST_PORT}"
ORIGIN = f"http://127.0.0.1:{TEST_PORT}"
BOOTSTRAP_TOKEN = "boot-live-run-stops"

TICK_RUNNING_WORDS = "A check is running for this market right now. Try again in a moment."


# ---- builds -----------------------------------------------------------------------------------


def _build(monkeypatch: pytest.MonkeyPatch, *, version: str | None, paper_only: bool) -> None:
    monkeypatch.setattr(release_policy, "PAPER_ONLY_RELEASE", paper_only)
    if version is not None:
        monkeypatch.setattr(krellbot, "__version__", version)


@pytest.fixture
def managing(monkeypatch):
    """A live-capable build at the version that records the marker."""
    _build(monkeypatch, version=NEWER, paper_only=False)


CANNOT_MANAGE = {
    # This build as shipped: paper-only, and older than the marker.
    "shipped": {"version": None, "paper_only": True},
    # A paper-only build newer than the marker still cannot manage live state.
    "paper_only": {"version": "1.0.0", "paper_only": True},
    # A live-capable build older than the marker.
    "older": {"version": "0.10.0", "paper_only": False},
}


@pytest.fixture(params=sorted(CANNOT_MANAGE))
def cannot_manage(request, monkeypatch):
    _build(monkeypatch, **CANNOT_MANAGE[request.param])
    return request.param


@pytest.fixture
def no_network(monkeypatch):
    """Every outbound connection attempt, refused and remembered."""
    attempts: list[object] = []

    def connect(self, address):
        attempts.append(address)
        raise AssertionError(f"network connection attempted to {address!r}")

    def create_connection(address, *args, **kwargs):
        attempts.append(address)
        raise AssertionError(f"network connection attempted to {address!r}")

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket, "create_connection", create_connection)
    return attempts


# ---- home ---------------------------------------------------------------------------------------


def _candle(i: int, close: str) -> Candle:
    c = Decimal(close)
    return Candle(ts_ms=T0 + i * H, open=c, high=c + 1, low=c - 1, close=c, volume=Decimal(100))


def _bars(closes: tuple[str, ...]) -> list[Candle]:
    return [_candle(i, close) for i, close in enumerate(closes)]


def _write_pack(home: Path, *, pack_id: str = PACK, pair: str = PAIR) -> Path:
    pack = {
        "schema_version": 1,
        "id": pack_id,
        "version": "1.0.0",
        "label": "Live stop",
        "author": "krellbot tests",
        "timeframe": "1h",
        "indicators": {"sma2": {"fn": "sma", "src": "close", "len": 2}},
        "entry": ["close", "crosses_above", "sma2"],
        "exit": ["close", "crosses_below", "sma2"],
        "risk": {"max_account_pct": 100, "stop": {"type": "pct", "pct": 50}},
        "markets": [{"venue": VENUE, "pair": pair}],
    }
    directory = home / "packs"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{pack_id}.json"
    path.write_text(json.dumps(pack), encoding="utf-8")
    return path


def _record(
    home: Path,
    *,
    mode: str = "live",
    pack_id: str = PACK,
    pair: str = PAIR,
    armed_at_ts: int = ARMED_AT,
    **fields,
) -> ArmedPack:
    return ArmedPack(
        pack_path=str(_write_pack(home, pack_id=pack_id, pair=pair)),
        pack_sha256="0" * 64,
        pack_id=pack_id,
        pack_version="1.0.0",
        venue=VENUE,
        pair=pair,
        cap=Decimal(100),
        stop=Decimal(5),
        mode=mode,
        starting_cash=Decimal(1000) if mode == "paper" else None,
        requires_license=False,
        armed_at_ts=armed_at_ts,
        **fields,
    )


def _arm(home: Path, monkeypatch: pytest.MonkeyPatch, *records: ArmedPack) -> None:
    """Save ``records`` as arms; a live one is authorized and recorded in the marker, as a live arm does."""
    live = [r for r in records if r.mode == "live"]
    if live:
        monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "1")
        for r in live:
            write_grant(home, venue=r.venue, pair=r.pair)
    save_config(home, Config(armed=list(records), live_first_armed=bool(live)))
    if live and not live_marker.guard(home).blocked and not release_policy.paper_only_release_active():
        live_marker.raise_marker(home, VENUE, {live_marker.REASON_ARM})


def _coid(intent: str, bar_ts: int, *, pack: str = PACK, pair: str = PAIR) -> str:
    return run.coid_for(pack_id=pack, pack_version="1.0.0", venue=VENUE, pair=pair, bar_ts=bar_ts, intent=intent)


def _append_journal(home: Path, monkeypatch: pytest.MonkeyPatch, record: dict) -> None:
    with monkeypatch.context() as m:
        m.setenv("KRELLBOT_HOME", str(home))
        kb_journal.append(record)


def _seed_owned(home: Path, monkeypatch: pytest.MonkeyPatch, *, pack: str = PACK) -> None:
    """The journal shows the live strategy entered and owns ``OWNED``."""
    _append_journal(
        home,
        monkeypatch,
        {
            "ts": 1,
            "kind": "tick",
            "venue": VENUE,
            "pack": pack,
            "bar_ts": ENTRY_BAR,
            "detail": {
                "pair": PAIR,
                "mode": "live",
                "reason": "entry",
                "entry_qty": str(OWNED),
                "exit_qty": "0",
                "stop_qty": "0",
                "entry_coid": _coid("entry", ENTRY_BAR, pack=pack),
            },
        },
    )


def _commit_lost_live_entry(home: Path) -> str:
    """A live entry committed on an earlier bar whose reply was lost: unresolved."""
    lost = _coid("entry", LOST_BAR)
    body = json.dumps(
        {"kind": "entry", "qty": "5", "stop": "6", "pair": PAIR, "pack_id": PACK, "pack_version": "1.0.0"}
        | {"bar_ts": LOST_BAR},
        separators=(",", ":"),
        sort_keys=True,
    )
    store = OperationalStore(home / "ops.sqlite")
    store.connect()

    def reply_lost(_coid: str, _body: str) -> None:
        raise OSError("connection reset before the reply")

    with pytest.raises(OSError):
        Outbox(store).dispatch(lost, body, reply_lost, mode="live", venue=VENUE)
    assert lost in [o.coid for o in read_obligations(home).unresolved]
    return lost


def _newer_marker(home: Path) -> bytes:
    """The marker as a newer, live-capable build writes it."""
    payload = {
        "kind": "krellbot.live_state_marker",
        "note": "written by a newer build",
        "oldest_build": NEWER,
        "schema_version": 1,
        "venues": {VENUE: ["arm", "position", "stop", "outbox_intent"]},
    }
    data = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
    (home / MARKER).write_bytes(data)
    return data


def _marker(home: Path) -> dict | None:
    path = home / MARKER
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def _config_bytes(home: Path) -> bytes:
    return kb_config.config_path(home).read_bytes()


def _stored(home: Path, pair: str = PAIR) -> ArmedPack | None:
    return kb_config.find_armed(load_config(home), VENUE, pair)


def _receipts(home: Path) -> list[dict]:
    return [r for r in kb_journal.read_records_lenient(home) if r.get("kind") == paper_app.PAPER_COMMAND_KIND]


def _not_receipts(home: Path) -> list[dict]:
    return [r for r in kb_journal.read_records_lenient(home) if r.get("kind") != paper_app.PAPER_COMMAND_KIND]


def _unresolved(home: Path) -> list[str]:
    return sorted(o.coid for o in read_obligations(home).unresolved)


def _state(home: Path) -> tuple:
    """Everything a stop may change but its receipt: config, marker, obligations, the rest of the journal."""
    return (
        _config_bytes(home) if kb_config.config_path(home).exists() else None,
        (home / MARKER).read_bytes() if (home / MARKER).exists() else None,
        _unresolved(home),
        _not_receipts(home),
    )


def _stop(home: Path, *, venue: str = VENUE, pair: str = PAIR, correlation_id: str = ""):
    return paper_app.stop_live_run(home, venue=venue, pair=pair, correlation_id=correlation_id, clock=lambda: NOW)


def _refused(result, code: str) -> None:
    assert (result.ok, result.code, result.effect) == (False, code, "refused"), (result.code, result.message)
    assert result.revision_before == result.revision_after


def _receipt(home: Path) -> dict:
    [receipt] = _receipts(home)
    return receipt


class _Venue:
    """In-memory venue that records every call: an entry fills in full and rests its stop."""

    def __init__(self, *, base: Decimal = Decimal(0), resting_stop: Decimal | None = None) -> None:
        self.base = base
        self.orders: list[OpenOrder] = (
            []
            if resting_stop is None
            else [OpenOrder(id="OSTOP1", coid="stop-1", pair=PAIR, side="sell", qty=base, stop_price=resting_stop)]
        )
        self.calls: list[tuple] = []

    def placed(self) -> list[tuple]:
        return [c for c in self.calls if c[0] in {"entry", "exit", "stop", "cancel_stops", "raise_stop"}]

    def rules(self, pair: str) -> PairRules:
        self.calls.append(("rules", pair))
        return PairRules(ordermin=Decimal("0.01"), costmin=Decimal("0.5"), lot_decimals=8, price_decimals=5)

    def snapshot(self) -> Truth:
        self.calls.append(("snapshot",))
        balances = [Balance(asset="USD", free=Decimal(1000))]
        if self.base > 0:
            balances.append(Balance(asset=BASE, free=self.base))
        return Truth(balances=balances, open_orders=list(self.orders), recent_fills=[])

    def place_entry_with_stop(self, coid: str, qty: Decimal, stop: Decimal, *, pair: str) -> OrderRef:
        self.calls.append(("entry", coid, pair, qty))
        self.base += qty
        self.orders.append(OpenOrder(id="S-" + coid, coid=coid, pair=pair, side="sell", qty=qty, stop_price=stop))
        return OrderRef(id=coid, coid=coid, pair=pair, side="buy", qty=qty, filled_qty=qty, stop_price=stop)

    def place_exit(self, coid: str, qty: Decimal, *, pair: str) -> OrderRef:
        self.calls.append(("exit", coid, pair, qty))
        return OrderRef(id=coid, coid=coid, pair=pair, side="sell", qty=qty, filled_qty=qty)

    def place_stop(self, coid: str, qty: Decimal, stop: Decimal, *, pair: str) -> OrderRef:
        self.calls.append(("stop", coid, pair, qty))
        return OrderRef(id=coid, coid=coid, pair=pair, side="sell", qty=qty, filled_qty=Decimal(0), stop_price=stop)

    def cancel_stops(self, pair: str) -> None:
        self.calls.append(("cancel_stops", pair))

    def raise_stop(self, pair: str, new_stop: Decimal) -> None:
        self.calls.append(("raise_stop", pair, new_stop))

    def order_by_coid(self, coid: str) -> OpenOrder | None:
        self.calls.append(("order_by_coid", coid))
        return None

    def order_outcome(self, coid: str, *, pair: str) -> OrderOutcome:
        self.calls.append(("order_outcome", coid))
        return OrderOutcome(status="absent", authoritative=True)

    def check_key(self) -> KeyPerms:
        self.calls.append(("check_key",))
        return KeyPerms(can_trade=True, can_withdraw=False)


def _tick(home: Path, venue: _Venue, closes: tuple[str, ...], **kwargs) -> int:
    return run.tick(venue=VENUE, venue_obj=venue, reader=lambda v, p: _bars(closes), home=home, **kwargs)


def _no_venue(_armed):
    raise AssertionError("no venue is opened")


# ---- the stop ---------------------------------------------------------------------------------


def test_a_stop_removes_the_live_arm_and_leaves_a_live_receipt(home, managing, monkeypatch):
    _arm(home, monkeypatch, _record(home))
    _seed_owned(home, monkeypatch)
    before = _config_bytes(home)

    result = _stop(home, correlation_id="stop-1")

    assert (result.ok, result.code, result.effect) == (True, "disarmed", "changed"), result.message
    assert result.correlation_id == "stop-1"
    assert result.revision_before != result.revision_after
    assert result.message == (
        "Stopped the live run on kraken SUIUSD. Nothing was sent to the exchange: a position the run holds there "
        "stays open and its stop stays resting there, until you close the position and cancel the stop on the "
        "exchange."
    )
    assert _config_bytes(home) != before
    assert load_config(home).armed == []
    receipt = _receipt(home)
    assert (receipt["ts"], receipt["venue"], receipt["pack"]) == (NOW, VENUE, PACK)
    assert receipt["detail"] == {
        "command": "disarm",
        "actor": "person",
        "mode": "live",
        "venue": VENUE,
        "pair": PAIR,
        "pack_id": PACK,
        "armed_at_ts": ARMED_AT,
        "pack_version": "1.0.0",
        "outcome": "applied",
        "code": "disarmed",
    }
    # A live stop is never a paper run's end: the paper ledger and Paper runs read paper stops only.
    assert paper_app._paper_stops(kb_journal.read_records_lenient(home)) == []


def _left_behind(home: Path, monkeypatch: pytest.MonkeyPatch, left: str) -> None:
    """A live arm on the venue whose marker records it and its stop, and ``left`` behind it."""
    records = [_record(home)]
    if left == "another_live_arm":
        records.append(_record(home, pack_id=OTHER_PACK, pair=OTHER_PAIR))
    if left == "a_paper_arm":
        records.append(_record(home, mode="paper", pack_id=OTHER_PACK, pair=OTHER_PAIR))
    _arm(home, monkeypatch, *records)
    live_marker.raise_marker(home, VENUE, {live_marker.REASON_ARM, live_marker.REASON_STOP})
    if left == "a_position":
        _seed_owned(home, monkeypatch)
    elif left == "a_lost_order":
        _commit_lost_live_entry(home)


@pytest.mark.parametrize("left", ["nothing", "a_position", "a_lost_order", "another_live_arm", "a_paper_arm"])
def test_a_stop_leaves_the_home_exactly_as_a_live_disarm_does(tmp_path, managing, monkeypatch, left):
    """The same home, stopped from the workstation and disarmed by ``run.disarm_pack``: only the receipt differs."""
    stopped, disarmed = tmp_path / "stopped", tmp_path / "disarmed"
    for twin in (stopped, disarmed):
        twin.mkdir()
        _left_behind(twin, monkeypatch, left)

    assert _stop(stopped).ok
    assert run.disarm_pack(venue=VENUE, pair=PAIR, home=disarmed) == 0

    def anywhere(state: tuple, twin: Path) -> tuple:
        # Each twin's records name its own copy of the pack.
        config, *rest = state
        return (config.replace(json.dumps(str(twin))[1:-1].encode("utf-8"), b"<home>"), *rest)

    assert anywhere(_state(stopped), stopped) == anywhere(_state(disarmed), disarmed)
    expected = {
        "nothing": None,
        # A held position keeps its recorded stop with it.
        "a_position": {VENUE: ["position", "stop"]},
        "a_lost_order": {VENUE: ["outbox_intent"]},
        "another_live_arm": {VENUE: ["arm"]},
        "a_paper_arm": None,
    }[left]
    marker = _marker(stopped)
    assert (marker["venues"] if marker else None) == expected
    assert [r["detail"]["code"] for r in _receipts(stopped)] == ["disarmed"]
    assert _receipts(disarmed) == []


def test_a_build_that_cannot_manage_the_live_state_refuses_the_stop_and_changes_nothing(
    home, monkeypatch, cannot_manage
):
    monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "1")
    write_grant(home, venue=VENUE, pair=PAIR)
    save_config(home, Config(armed=[_record(home)], live_first_armed=True))
    _seed_owned(home, monkeypatch)
    lost = _commit_lost_live_entry(home)
    marker = _newer_marker(home)
    before = _state(home)

    result = _stop(home)

    _refused(result, READ_ONLY)
    assert f"Reinstall Krellbot {NEWER} or later" in result.message
    assert f"any stop resting at {VENUE} stays there" in result.message
    assert _state(home) == before
    assert (home / MARKER).read_bytes() == marker
    assert lost in _unresolved(home)
    receipt = _receipt(home)
    assert (receipt["detail"]["mode"], receipt["detail"]["outcome"], receipt["detail"]["code"]) == (
        "live",
        "refused",
        READ_ONLY,
    )
    assert (receipt["detail"]["armed_at_ts"], receipt["detail"]["pack_version"]) == (None, None)
    # ``run.disarm_pack`` refuses the same home the same way.
    assert run.disarm_pack(venue=VENUE, pair=PAIR, home=home) == 1
    assert _state(home) == before


def test_the_stored_record_decides_so_a_paper_run_is_never_stopped_as_live(home, managing, monkeypatch):
    _arm(home, monkeypatch, _record(home, mode="paper"))
    before = _state(home)

    result = _stop(home)

    _refused(result, "stored_mode_not_live")
    assert result.message == "This run is a paper run, not a live one. Nothing was changed."
    assert _state(home) == before
    assert _stored(home).mode == "paper"
    detail = _receipt(home)["detail"]
    assert (detail["mode"], detail["outcome"], detail["code"]) == ("paper", "refused", "stored_mode_not_live")


def test_a_record_that_is_neither_paper_nor_live_is_not_stopped_and_not_called_paper(home, managing, monkeypatch):
    """A damaged mode (only a hand edit writes one) is not live: refused, in words that do not call it paper."""
    _arm(home, monkeypatch, _record(home, mode="LIVE"))
    before = _state(home)

    result = _stop(home)

    _refused(result, "stored_mode_not_live")
    assert result.message == "This run is not a live run. Nothing was changed."
    assert _state(home) == before
    detail = _receipt(home)["detail"]
    assert (detail["mode"], detail["outcome"], detail["code"]) == ("LIVE", "refused", "stored_mode_not_live")


def test_a_market_that_also_holds_a_paper_record_is_never_stopped_as_live(home, managing, monkeypatch):
    """Two records on one market (only a hand edit makes them): the live one first, a paper one after it."""
    _arm(home, monkeypatch, _record(home), _record(home, mode="paper", pack_id=OTHER_PACK))
    assert [a.mode for a in load_config(home).armed] == ["live", "paper"]
    before = _state(home)

    result = _stop(home)

    _refused(result, "stored_mode_not_live")
    assert _state(home) == before
    detail = _receipt(home)["detail"]
    assert (detail["mode"], detail["pack_id"]) == ("paper", OTHER_PACK)


def test_paper_stop_still_refuses_a_live_run(home, managing, monkeypatch):
    _arm(home, monkeypatch, _record(home))
    before = _state(home)

    result = paper_app.PaperService(home=home).disarm(venue=VENUE, pair=PAIR)

    _refused(result, paper_app.CODE_STORED_MODE_NOT_PAPER)
    assert _state(home) == before


def test_nothing_armed_is_refused_with_a_live_receipt_and_an_unknown_venue_without_one(home, managing, monkeypatch):
    _arm(home, monkeypatch, _record(home))
    before = _state(home)

    nothing = _stop(home, pair=OTHER_PAIR)
    unknown = _stop(home, venue="../nowhere")

    _refused(nothing, "not_armed")
    assert nothing.message == "No run is armed on this market, so there was nothing to stop."
    _refused(unknown, "unknown_venue")
    assert _state(home) == before
    detail = _receipt(home)["detail"]
    assert (detail["mode"], detail["pair"], detail["pack_id"], detail["code"]) == (
        "live",
        OTHER_PAIR,
        None,
        "not_armed",
    )
    assert not [path for path in home.rglob("*") if "nowhere" in path.name], "nothing is named after it"


def test_a_stop_is_refused_while_a_check_holds_the_venue_and_changes_nothing(home, managing, monkeypatch):
    _arm(home, monkeypatch, _record(home))
    before = _state(home)
    tick = TickLock(home, VENUE)
    assert tick.acquire()
    try:
        result = _stop(home)
    finally:
        tick.release()

    _refused(result, "tick_running")
    assert result.message == TICK_RUNNING_WORDS
    assert _state(home) == before
    detail = _receipt(home)["detail"]
    assert (detail["mode"], detail["pack_id"], detail["code"]) == ("live", PACK, "tick_running")

    assert _stop(home).ok, "once the check is done the stop goes through"
    assert _stored(home) is None


def test_a_stop_refuses_as_busy_and_changes_nothing_while_another_command_holds_the_run(home, managing, monkeypatch):
    _arm(home, monkeypatch, _record(home))
    real = kb_config._paper_command_transaction
    monkeypatch.setattr(kb_config, "_paper_command_transaction", lambda h, timeout=5.0: real(h, timeout=0.2))
    before = _state(home)

    with real(home) as acquired:
        assert acquired
        result = _stop(home)

    _refused(result, "config_busy")
    assert result.message == "Another command is changing this run right now. Try again in a moment."
    assert _state(home) == before
    assert _receipt(home)["detail"]["code"] == "config_busy"
    tick = TickLock(home, VENUE)
    assert tick.acquire(), "the refused stop let go of the venue"
    tick.release()


def test_a_run_armed_again_meanwhile_is_not_stopped(home, managing, monkeypatch):
    _arm(home, monkeypatch, _record(home))
    real_save = kb_config.save_config
    again = _record(home, armed_at_ts=ARMED_AT + 60)

    def armed_again_first(h, config):
        other = load_config(h)
        other.armed = [again]
        real_save(h, other)
        monkeypatch.setattr(kb_config, "save_config", real_save)
        real_save(h, config)

    monkeypatch.setattr(kb_config, "save_config", armed_again_first)
    marker_before = (home / MARKER).read_bytes()

    result = _stop(home)

    _refused(result, "armed_again")
    assert result.message == "This run was armed again while it was being stopped. Nothing was changed."
    assert _stored(home).armed_at_ts == ARMED_AT + 60, "the run armed meanwhile stays"
    assert (home / MARKER).read_bytes() == marker_before
    assert _receipt(home)["detail"]["code"] == "armed_again"


# ---- a stop and a check on the venue ------------------------------------------------------------


def test_a_stop_during_a_live_check_is_refused_and_the_check_keeps_its_entry(home, managing, monkeypatch):
    """The stop is tried when the check re-reads config.json for its end-of-tick save: the moment a change was lost."""
    _arm(home, monkeypatch, _record(home))
    venue = _Venue()
    outcome: list = []
    real_load = kb_config.load_config
    tick_thread = threading.get_ident()
    loop_done = threading.Event()

    def load_config_then_stop(h, *args, **kwargs):
        config = real_load(h, *args, **kwargs)
        if loop_done.is_set() and not outcome and threading.get_ident() == tick_thread:
            stopper = threading.Thread(target=lambda: outcome.append(_stop(home)), daemon=True)
            stopper.start()
            stopper.join(timeout=10)
        return config

    monkeypatch.setattr(kb_config, "load_config", load_config_then_stop)

    assert _tick(home, venue, ENTRY, on_pack_completed=lambda pack, pair: loop_done.set()) == 0

    [during] = outcome
    _refused(during, "tick_running")
    [entry] = [c for c in venue.placed() if c[0] == "entry"]
    assert _stored(home).owned_qty == entry[3], "the check saved what it entered"
    entered = [r for r in _not_receipts(home) if r.get("bar_ts") == ENTRY_BAR]
    assert entered and entered[0]["detail"]["reason"] == "entry"

    monkeypatch.setattr(kb_config, "load_config", real_load)
    assert _stop(home).ok
    assert _stored(home) is None, "the stop after the check is saved and stays"
    assert [r for r in _not_receipts(home) if r.get("bar_ts") == ENTRY_BAR] == entered, "the check's journal stays"
    assert [c[0] for c in venue.placed()] == ["entry"], "the stop sent nothing"


def test_no_check_close_or_second_stop_runs_while_a_stop_holds_the_venue(home, managing, monkeypatch, capsys):
    _arm(home, monkeypatch, _record(home))
    _seed_owned(home, monkeypatch)
    venue = _Venue(base=OWNED, resting_stop=ENTRY_STOP)
    inside: dict[str, object] = {}
    real_save = kb_config.save_config

    def save_while_others_try(h, config):
        monkeypatch.setattr(kb_config, "save_config", real_save)
        inside["tick"] = _tick(home, venue, HOLD)
        inside["close"] = run.close_position(venue=VENUE, pair=PAIR, confirmation=PAIR, open_venue=_no_venue, home=home)
        inside["stop"] = _stop(home)
        real_save(h, config)

    monkeypatch.setattr(kb_config, "save_config", save_while_others_try)

    result = _stop(home)

    assert result.ok, result.message
    assert inside["tick"] == 0
    assert "another tick running" in capsys.readouterr().out
    assert (inside["close"].ok, inside["close"].code) == (False, "tick_running")
    _refused(inside["stop"], "tick_running")
    assert venue.calls == [], "no check reached the venue"
    assert _stored(home) is None


def test_a_check_between_the_stop_and_its_settle_finds_no_run_and_the_marker_still_settles(
    home, managing, monkeypatch, capsys
):
    """The stop lets go of the venue before it lists its live state again: a check in that gap finds nothing."""
    _arm(home, monkeypatch, _record(home))
    venue = _Venue()
    real_settle = run._settle_live_state
    ticked: list[int] = []

    def check_first(h, v):
        ticked.append(_tick(home, venue, ENTRY))
        real_settle(h, v)

    monkeypatch.setattr(run, "_settle_live_state", check_first)

    assert _stop(home).ok

    assert ticked == [0]
    assert f"no armed packs for {VENUE}" in capsys.readouterr().out
    assert venue.calls == []
    assert _marker(home) is None, "nothing live is left on the venue, so the marker clears"


# ---- what a stop leaves -----------------------------------------------------------------------


def test_after_a_stop_nothing_touches_the_position_or_the_stop_resting_at_the_venue(
    home, managing, monkeypatch, capsys
):
    _arm(home, monkeypatch, _record(home))
    _seed_owned(home, monkeypatch)
    venue = _Venue(base=OWNED, resting_stop=ENTRY_STOP)

    assert _stop(home).ok

    assert _tick(home, venue, HOLD) == 0
    assert f"no armed packs for {VENUE}" in capsys.readouterr().out
    closed = run.close_position(venue=VENUE, pair=PAIR, confirmation=PAIR, open_venue=_no_venue, home=home)
    assert (closed.ok, closed.code) == (False, "not_armed")
    assert venue.calls == [], "the next check and Close make no venue call"
    assert _marker(home)["venues"] == {VENUE: ["position"]}, "the journal still shows the live position"


def test_after_a_stop_a_lost_live_order_stays_unresolved_and_holds_only_live_buys_on_the_venue(
    home, managing, monkeypatch
):
    _arm(home, monkeypatch, _record(home))
    lost = _commit_lost_live_entry(home)

    assert _stop(home).ok

    view = read_obligations(home)
    assert lost in [o.coid for o in view.unresolved], "it waits for a live check or the operator"
    assert view.blocks_entries(venue=VENUE, mode="live") is True
    assert view.blocks_entries(venue=VENUE, mode="paper") is False
    assert _marker(home)["venues"] == {VENUE: ["outbox_intent"]}


def test_after_a_stop_a_held_stop_sale_stays_open_and_holds_only_live_buys_on_the_venue(home, managing, monkeypatch):
    """A stop hold (``run.UNLISTED_STOP_KIND``): the stop's own record showed a sale no fill explains."""
    armed = _record(home)
    _arm(home, monkeypatch, armed)
    identity = OwnershipIdentity(pack_id=PACK, venue=VENUE, pair=PAIR, mode="live")
    sold = run._UnlistedStop(coid="stop-1", order_ids=("OSTOP1",), qty=Decimal(2), explained=Decimal(0))
    [hold] = run._commit_unlisted_stop_holds(home, armed, identity, (sold,), bar_ts=ENTRY_BAR)

    assert _stop(home).ok

    view = read_obligations(home)
    assert hold in [o.coid for o in view.unresolved], "it waits for the same strategy's fills or the operator"
    assert view.blocks_entries(venue=VENUE, mode="live") is True
    assert view.blocks_entries(venue=VENUE, mode="paper") is False
    assert _marker(home)["venues"] == {VENUE: ["outbox_intent"]}


def test_a_stop_leaves_an_unfinished_stop_cancel_for_the_same_strategy(home, managing, monkeypatch):
    _arm(home, monkeypatch, _record(home))
    identity = OwnershipIdentity(pack_id=PACK, venue=VENUE, pair=PAIR, mode="live")
    path = run._commit_stop_cancel(home, identity, {"OSTOP1": OWNED}, bar_ts=ENTRY_BAR)
    written = path.read_bytes()

    assert _stop(home).ok

    assert path.read_bytes() == written


@pytest.mark.parametrize("reason", ["operator stop", f"{live_gate.RESTORE_FENCE_REASON_PREFIX} from a backup"])
def test_the_kill_switch_does_not_hold_a_stop_back(home, managing, monkeypatch, reason):
    _arm(home, monkeypatch, _record(home, entries_paused=True))
    live_gate.engage_kill(home, reason=reason, now=NOW)

    assert _stop(home).ok

    assert _stored(home) is None
    assert live_gate.kill_state(home).engaged, "the stop leaves the kill switch as it was"


def test_the_same_strategy_armed_live_again_takes_back_its_position_and_another_does_not(home, managing, monkeypatch):
    _arm(home, monkeypatch, _record(home))
    _seed_owned(home, monkeypatch)
    assert _stop(home).ok

    _arm(home, monkeypatch, _record(home, armed_at_ts=ARMED_AT + 3600))
    venue = _Venue(base=OWNED, resting_stop=ENTRY_STOP)
    assert _tick(home, venue, HOLD) == 0
    assert venue.placed() == [], "its stop rests and the bar holds"
    assert _stored(home).owned_qty == OWNED

    assert _stop(home).ok
    _arm(home, monkeypatch, _record(home, pack_id=OTHER_PACK, armed_at_ts=ARMED_AT + 7200))
    other = _Venue(base=OWNED, resting_stop=ENTRY_STOP)
    assert _tick(home, other, HOLD) == 0
    assert other.placed() == []
    assert _stored(home).owned_qty == Decimal(0), "another strategy never takes it as its own"


def test_a_stopped_market_takes_the_new_arm_it_refused_while_the_live_run_was_armed(
    home, managing, monkeypatch, no_network
):
    """Replacing a live strategy: the second arm its record refused is accepted once the live run is stopped."""
    _arm(home, monkeypatch, _record(home))
    service = paper_app.PaperService(home=home, clock=lambda: NOW)
    other = _write_pack(home, pack_id=OTHER_PACK)

    refused = service.arm(other, venue=VENUE, mode="paper", paper_balance=Decimal(1000))
    assert (refused.ok, refused.code) == (False, "already_armed"), refused.message

    assert _stop(home).ok

    replaced = service.arm(other, venue=VENUE, mode="paper", paper_balance=Decimal(1000))
    assert (replaced.ok, replaced.code) == (True, "armed"), replaced.message
    assert (_stored(home).mode, _stored(home).pack_id) == ("paper", OTHER_PACK)
    assert no_network == []


# ---- the workstation's command ------------------------------------------------------------------


def _session(app) -> dict[str, str]:
    status, _headers, body, cookies = _post_json(
        app, "/api/v1/session/bootstrap", {"token": BOOTSTRAP_TOKEN}, headers=[("Origin", ORIGIN)]
    )
    assert status == 200, body
    return {
        "Origin": ORIGIN,
        "X-Krellbot-CSRF": json.loads(body)["csrf_token"],
        "Cookie": f"krellbot_session={_session_from_cookies(cookies)}",
    }


def _post_stop(app, session: dict[str, str], payload: dict | None = None, *, host: str = HOST) -> tuple[int, dict]:
    envelope = {
        "schema_version": "1",
        "command": "live.disarm",
        "correlation_id": "web-live-stop",
        "payload": {"venue": VENUE, "pair": PAIR} if payload is None else payload,
    }
    body = json.dumps(envelope).encode("utf-8")
    headers = [("Host", host), ("Content-Type", "application/json"), ("Content-Length", str(len(body)))]
    status, _headers, raw, _cookies = asgi_call(
        app, method="POST", path="/api/v1/commands", body=body, headers=[*headers, *session.items()]
    )
    return status, json.loads(raw)


def _workstation(home: Path, monkeypatch: pytest.MonkeyPatch):
    """The API with every venue it could open replaced by a recorder."""
    from krellbot import cli

    app = _build_app(home, bootstrap_token=BOOTSTRAP_TOKEN)
    transport = FakeKrakenTransport()
    opened: list[object] = []
    app.state.krellbot.keys_transport = transport
    app.state.krellbot.close_venue_opener = lambda armed: opened.append(armed) or "no venue"
    monkeypatch.setattr(cli, "venue_for_tick", lambda **kwargs: opened.append(kwargs) or "no venue")
    return app, transport, opened


def test_the_workstation_stops_a_live_run_and_reaches_no_venue(home, fresh_keyring, managing, monkeypatch, no_network):
    _arm(home, monkeypatch, _record(home))
    _seed_owned(home, monkeypatch)
    app, transport, opened = _workstation(home, monkeypatch)

    status, body = _post_stop(app, _session(app))

    assert status == 200, body
    assert (body["ok"], body["code"], body["effect"], body["correlation_id"]) == (
        True,
        "disarmed",
        "changed",
        "web-live-stop",
    )
    assert _stored(home) is None
    assert (transport.calls, transport.gets, opened, no_network) == ([], [], [], [])
    assert _receipt(home)["detail"]["mode"] == "live"


def _without(session: dict[str, str], name: str) -> dict[str, str]:
    return {key: value for key, value in session.items() if key != name}


LOOPBACK_CHECKS = {
    "host_not_loopback": (lambda session: session, "evil.example.com", "loopback only"),
    "origin_not_loopback": (
        lambda session: {**session, "Origin": "http://evil.example.com"},
        HOST,
        "origin not loopback",
    ),
    "no_session_cookie": (lambda session: _without(session, "Cookie"), HOST, "session required"),
    "no_csrf_header": (lambda session: _without(session, "X-Krellbot-CSRF"), HOST, "csrf required"),
    "wrong_csrf": (lambda session: {**session, "X-Krellbot-CSRF": "not-the-token"}, HOST, "csrf required"),
}


@pytest.mark.parametrize("check", sorted(LOOPBACK_CHECKS))
def test_the_loopback_checks_refuse_a_stop(home, managing, monkeypatch, check):
    alter_session, host, detail = LOOPBACK_CHECKS[check]
    _arm(home, monkeypatch, _record(home))
    app, transport, opened = _workstation(home, monkeypatch)
    session = _session(app)
    before = _state(home)

    status, body = _post_stop(app, alter_session(session), host=host)

    assert status == 403, body
    assert body == {"detail": detail}
    assert _state(home) == before
    assert _receipts(home) == [], "a refused request leaves no receipt"
    assert (transport.calls, opened) == ([], [])

    status, body = _post_stop(app, session)
    assert (status, body["code"]) == (200, "disarmed"), body


def test_the_requests_mode_never_decides(home, managing, monkeypatch):
    _arm(home, monkeypatch, _record(home), _record(home, mode="paper", pack_id=OTHER_PACK, pair=OTHER_PAIR))
    app, _transport, _opened = _workstation(home, monkeypatch)
    session = _session(app)

    status, paper_said = _post_stop(app, session, {"venue": VENUE, "pair": PAIR, "mode": "paper"})
    assert (status, paper_said["code"]) == (200, "disarmed"), "the stored live record is stopped as live"
    assert _stored(home) is None

    paper_before = _config_bytes(home)
    status, live_said = _post_stop(app, session, {"venue": VENUE, "pair": OTHER_PAIR, "mode": "live"})
    assert (status, live_said["ok"], live_said["code"]) == (200, False, "stored_mode_not_live")
    assert _config_bytes(home) == paper_before
    assert _stored(home, OTHER_PAIR).mode == "paper"


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"venue": VENUE},
        {"pair": PAIR},
        {"venue": VENUE, "pair": 5},
        {"venue": None, "pair": PAIR},
        {"venue": "", "pair": PAIR},
    ],
    ids=["empty", "no_pair", "no_venue", "pair_not_text", "venue_null", "venue_empty"],
)
def test_a_malformed_stop_is_refused_before_anything_is_read(home, managing, monkeypatch, payload):
    _arm(home, monkeypatch, _record(home))
    app, _transport, _opened = _workstation(home, monkeypatch)
    before = _state(home)

    status, body = _post_stop(app, _session(app), payload)

    assert (status, body) == (400, {"detail": "invalid body"})
    assert _state(home) == before
    assert _receipts(home) == []
