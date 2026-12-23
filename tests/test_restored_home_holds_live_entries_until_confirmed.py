"""A restored home holds live entries until the person confirms.

When a saved home is restored (``storage.home_backup.restore``, which the
workstation's Home restore and ``krellbot backup restore`` both call), the
restore fence records a restore hold for each venue with a live arm
(``live_gate.restore_hold``), which keeps where the restored records end.
Then:

* every live arm opens no new entry, and arming or promoting live on that
  venue is refused, until the person confirms the venue account and the
  restored records beside what the venue reports now; a live grant from the
  saved home never counts, a grant typed after the restore does;
* until the venue's answer agrees with the restored records, exits, stop
  repair and stop raises hold too, an Operations alert says why, and a close
  is refused: a stale record never sells or re-places a stop for a position
  the account no longer holds, and a stop resting at the venue stays;
* confirming clears the restore's pause on each live arm, so buys resume once
  the kill switch is released, and a later kill switch does not bring back
  the restore fence.

The hold never reaches paper arms, live arms in a home that was never
restored, or an arm after confirmation. It is durable: a restart keeps it in
the same form, an unreadable record holds every live arm, a restore that
stops part-way is finished before the kill switch releases, and restoring
again holds again. Only a restore records it: a kill switch engaged with the
same words does not. The restored records are only ever records the tick
reads too. Unknown outcomes in a restored outbox are reconciled from the
venue's record and never sent again; a restored buy that filled with no stop
is shown as unprotected, never as waiting for the venue. While a run is
held, nothing touches an order on its market that Krellbot did not place.

Venue reads come from fake transports behind the real Kraken and Coinbase
adapters, and from in-memory venues for the multi-tick runs.
``PAPER_ONLY_RELEASE`` stays True in source; the live release is simulated
in-process (``live_capable_release``).
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest
from fakes.fake_coinbase import FakeCoinbaseTransport, order_record
from fakes.fake_kraken import FakeKrakenTransport, order_info
from fakes.live_grant import write_grant

import krellbot
from krellbot import journal as kb_journal
from krellbot import release_policy, run
from krellbot.api.app import CSRF_HEADER, SESSION_COOKIE
from krellbot.application import alerts as alerts_app
from krellbot.application import live_gate
from krellbot.config import ArmedPack, Config, load_config, save_config
from krellbot.execution.obligations import Obligation
from krellbot.pack.model import Candle
from krellbot.run.lock import TickLock
from krellbot.run.reconcile import OwnershipIdentity
from krellbot.storage import home_backup
from krellbot.storage.database import OperationalStore
from krellbot.storage.outbox import Outbox
from krellbot.venues.base import (
    UNKNOWN_OUTCOME,
    Balance,
    Fill,
    KeyPerms,
    OpenOrder,
    OrderOutcome,
    OrderRef,
    PairRules,
    Truth,
)
from krellbot.venues.coinbase import STOP_COID_SUFFIX, CoinbaseVenue
from krellbot.venues.kraken import KrakenVenue

pytestmark = pytest.mark.usefixtures("live_capable_release", "home")

KRAKEN = "kraken"
KRAKEN_PAIR = "SUIUSD"
COINBASE = "coinbase"
COINBASE_PAIR = "BTC-USD"
BASES = {KRAKEN_PAIR: "SUI", COINBASE_PAIR: "BTC", "ETHUSD": "ETH"}
PAIRS = {KRAKEN: KRAKEN_PAIR, COINBASE: COINBASE_PAIR}
VENUES = pytest.mark.parametrize("venue", [KRAKEN, COINBASE])

PACK = "restored-hold"
H = 3_600_000
ENTRY_BAR = 2 * H
OWNED = Decimal(5)
SAVED_AT = 1_700_000_000
NOW = 1_700_100_000
NEWER = "1.0.0-rc.1"

KRAKEN_KEY = "FAKE_KEY_FOR_KRAKEN_TESTS"
KRAKEN_SECRET = "kQH5HW/8p1uGOVjbgWA7FunAmGO8lsSUXNsu3eow76sz84Q18fWxnyRzBHCd3pd5nE9qa99HAZtuZuj6F1huXg=="
COINBASE_KEY = "organizations/fake-org/apiKeys/fake-coinbase-key-001"
COINBASE_SECRET = "AQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQGKiOPddAnxlf1S2y08ul1yymcJvx2UEhvzdIgBtA9vXA=="
TRADE_ONLY = {
    "permissions": ["query-funds", "query-open-trades", "query-closed-trades", "modify-trades", "close-trades"]
}

# The pack enters when close crosses above sma2 and exits when it crosses below.
ENTRY = ("10", "10", "12")  # entry signal on bar 2
HOLD = (*ENTRY, "13")  # bar 3 neither enters nor exits
EXIT = (*HOLD, "10")  # exit signal on bar 4
REENTRY = (*EXIT, "13")  # entry signal on bar 5: a stop raise while the arm still owns

KRAKEN_SENDS = {"AddOrder", "AddOrderBatch", "AmendOrder", "EditOrder", "CancelOrder", "CancelOrderBatch", "CancelAll"}


# ---- packs, arms and records --------------------------------------------------------------


def _candle(i: int, close: str) -> Candle:
    c = Decimal(close)
    return Candle(ts_ms=i * H, open=c, high=c + 1, low=c - 1, close=c, volume=Decimal(100))


def _bars(closes: tuple[str, ...]) -> list[Candle]:
    return [_candle(i, close) for i, close in enumerate(closes)]


def _bar_ts(closes: tuple[str, ...]) -> int:
    return (len(closes) - 1) * H


def _coid(intent: str, bar_ts: int, *, venue: str, pair: str) -> str:
    return run.coid_for(pack_id=PACK, pack_version="1.0.0", venue=venue, pair=pair, bar_ts=bar_ts, intent=intent)


def _arm(directory: Path, *, venue: str, mode: str = "live", pair: str | None = None) -> ArmedPack:
    pair = pair or PAIRS[venue]
    pack = {
        "schema_version": 1,
        "id": PACK,
        "version": "1.0.0",
        "label": "Restored hold",
        "author": "krellbot tests",
        "timeframe": "1h",
        "indicators": {"sma2": {"fn": "sma", "src": "close", "len": 2}},
        "entry": ["close", "crosses_above", "sma2"],
        "exit": ["close", "crosses_below", "sma2"],
        "risk": {"max_account_pct": 100, "stop": {"type": "pct", "pct": 50}},
        "markets": [{"venue": venue, "pair": pair}],
    }
    packs = directory / "packs"
    packs.mkdir(parents=True, exist_ok=True)
    path = packs / f"{PACK}-{venue}-{pair}.json"
    path.write_text(json.dumps(pack), encoding="utf-8")
    return ArmedPack(
        pack_path=str(path),
        pack_sha256="0" * 64,
        pack_id=PACK,
        pack_version="1.0.0",
        venue=venue,
        pair=pair,
        cap=Decimal(100),
        stop=Decimal(5),
        mode=mode,
        starting_cash=Decimal(1000) if mode == "paper" else Decimal(100),
        requires_license=False,
        armed_at_ts=1,
    )


def _entry_record(*, venue: str, pair: str | None = None, qty: Decimal = OWNED, mode: str = "live") -> dict:
    """The arm's entry on ENTRY_BAR, journaled as the engine journals it."""
    pair = pair or PAIRS[venue]
    return {
        "ts": 1,
        "kind": "tick",
        "venue": venue,
        "pack": PACK,
        "bar_ts": ENTRY_BAR,
        "detail": {
            "pair": pair,
            "mode": mode,
            "reason": "entry",
            "entry_qty": str(qty),
            "exit_qty": "0",
            "stop_qty": "0",
            "entry_coid": _coid("entry", ENTRY_BAR, venue=venue, pair=pair),
        },
    }


def _saved_home(tmp_path_factory, monkeypatch, *, arms, records=(), setup=None) -> Path:
    """A home as it stood when it was saved: its arms, journal and outbox."""
    source = tmp_path_factory.mktemp("saved") / "home"
    source.mkdir()
    monkeypatch.setenv("KRELLBOT_HOME", str(source))
    save_config(source, Config(armed=[make(source) for make in arms]))
    for record in records:
        kb_journal.append(record)
    OperationalStore(source / "ops.sqlite").connect()
    if setup is not None:
        setup(source)
    return source


def _restore(source: Path, tmp_path_factory, monkeypatch) -> Path:
    """Save ``source`` and restore it into a new, empty home, as the workstation does."""
    archive = tmp_path_factory.mktemp("backup") / "home-backup.tar.gz"
    home_backup.create(source, archive, now=SAVED_AT)
    restored = tmp_path_factory.mktemp("restore") / "home"
    home_backup.restore(archive, restored)
    monkeypatch.setenv("KRELLBOT_HOME", str(restored))
    return restored


def _live(home: Path, monkeypatch, *, venue: str, pair: str | None = None) -> None:
    """Live turned on and a grant typed on this workstation, after the restore."""
    monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "1")
    write_grant(home, venue=venue, pair=pair or PAIRS[venue])


def _ticks(home: Path, *, bar_ts: int | None = None) -> list[dict]:
    return [
        r
        for r in kb_journal.read_records_lenient(home)
        if r.get("kind") == "tick" and r.get("pack") == PACK and (bar_ts is None or r.get("bar_ts") == bar_ts)
    ]


def _tick(home: Path, venue: str, venue_obj, closes: tuple[str, ...]) -> int:
    return run.tick(venue=venue, venue_obj=venue_obj, reader=lambda v, p: _bars(closes), home=home)


def _hold(home: Path, venue: str):
    return live_gate.restore_hold(home, venue)


def _restored_home():
    from krellbot.run import restored_home

    return restored_home


def _held(home: Path, *bars: tuple[str, ...]) -> list[tuple[str, str]]:
    """What the hold let the arm do on each of these bars' ticks, and the alert code each journaled."""
    details = [
        next(
            r["detail"]
            for r in _ticks(home, bar_ts=_bar_ts(closes))
            if r["detail"].get("reason") != run.RECONCILED_REASON
        )
        for closes in bars
    ]
    return [(d.get("restore_hold"), d.get("intent_refused")) for d in details]


def _lose(source: Path, coid: str, **body) -> None:
    """Commit ``coid`` to the saved outbox and lose the venue's reply, so its outcome is unknown.

    ``body`` is the intent as the engine commits it; a ``None`` value leaves that
    field out, as an older engine did.
    """
    fields = {"pair": KRAKEN_PAIR, "pack_id": PACK, "pack_version": "1.0.0", **body}
    payload = json.dumps({k: v for k, v in fields.items() if v is not None}, separators=(",", ":"), sort_keys=True)

    def reply_lost(_coid: str, _body: str) -> None:
        raise OSError("connection reset before the reply")

    with pytest.raises(OSError):
        Outbox(OperationalStore(source / "ops.sqlite")).dispatch(coid, payload, reply_lost, mode="live", venue=KRAKEN)


def _archive(source: Path, tmp_path_factory) -> tuple[Path, Path]:
    """``source`` saved as a backup, and the new, empty home it is restored into."""
    archive = tmp_path_factory.mktemp("backup") / "home-backup.tar.gz"
    home_backup.create(source, archive, now=SAVED_AT)
    return archive, tmp_path_factory.mktemp("restore") / "home"


def _refuse_writes(patched: pytest.MonkeyPatch, *names: str) -> None:
    """The file system refuses to write the named files of the live gate."""
    write = live_gate.atomic_write

    def refusing(path: Path, data: bytes, *args, **kwargs) -> None:
        if Path(path).name in names:
            raise PermissionError(f"{Path(path).name} could not be written")
        write(path, data, *args, **kwargs)

    patched.setattr(live_gate, "atomic_write", refusing)


# ---- venues -------------------------------------------------------------------------------


def _kraken_transport(*, base: str, stop: bool, manual_stop: bool = False) -> FakeKrakenTransport:
    """A Kraken account: the arm's entry (closed), its conditional-close stop and the person's own stop."""
    transport = FakeKrakenTransport(
        balances={"USD": "100", "SUI": base},
        api_key_info=TRADE_ONLY,
        asset_pairs={KRAKEN_PAIR: {"ordermin": "0.01", "costmin": "0.5", "lot_decimals": 5, "pair_decimals": 4}},
        ticker_last="13",
    )
    entry_coid = _coid("entry", ENTRY_BAR, venue=KRAKEN, pair=KRAKEN_PAIR)
    closed = {
        "OENTRY-AAAAA-11111": order_info(
            vol="5", vol_exec="5", status="closed", pair=KRAKEN_PAIR, side="buy", cl_ord_id=entry_coid
        )
    }
    open_rows: dict = {}
    if stop:
        open_rows["OSTOP-BBBBB-22222"] = order_info(
            vol="5",
            vol_exec="0",
            status="open",
            pair=KRAKEN_PAIR,
            side="sell",
            ordertype="stop-loss",
            refid="OENTRY-AAAAA-11111",
            stopprice="6.0000",
        )
    if manual_stop:
        open_rows["OMINE-CCCCC-33333"] = order_info(
            vol="2",
            vol_exec="0",
            status="open",
            pair=KRAKEN_PAIR,
            side="sell",
            ordertype="stop-loss",
            stopprice="5.0000",
        )
    transport.set_order_books(open_rows=open_rows, closed_rows=closed)
    return transport


def _coinbase_transport(*, base: str, stop: bool, manual_stop: bool = False) -> FakeCoinbaseTransport:
    """A Coinbase account: the arm's protective stop (entry coid + suffix) and the person's own stop."""
    entry_coid = _coid("entry", ENTRY_BAR, venue=COINBASE, pair=COINBASE_PAIR)
    orders = []
    if stop:
        orders.append(
            order_record(
                client_order_id=entry_coid + STOP_COID_SUFFIX,
                status="OPEN",
                filled_size="0",
                base_size="5",
                side="SELL",
                stop_price="6",
            )
        )
    if manual_stop:
        orders.append(
            order_record(
                client_order_id="my-own-stop",
                status="OPEN",
                filled_size="0",
                base_size="2",
                side="SELL",
                stop_price="5",
            )
        )
    return FakeCoinbaseTransport(
        key_permissions={"can_view": True, "can_trade": True, "can_transfer": False},
        accounts={
            "accounts": [
                {"currency": "USD", "available_balance": {"value": "100", "currency": "USD"}},
                {"currency": "BTC", "available_balance": {"value": base, "currency": "BTC"}},
            ]
        },
        orders={"orders": orders, "has_next": False},
        product={
            "product_id": COINBASE_PAIR,
            "base_increment": "0.00000001",
            "quote_increment": "0.01",
            "base_min_size": "0.00000001",
            "quote_min_size": "1",
            "price": "13",
        },
    )


def _transport(venue: str, *, base: str, stop: bool, manual_stop: bool = False):
    make = _kraken_transport if venue == KRAKEN else _coinbase_transport
    return make(base=base, stop=stop, manual_stop=manual_stop)


def _adapter(venue: str, home: Path, transport):
    if venue == KRAKEN:
        return KrakenVenue(KRAKEN_KEY, KRAKEN_SECRET, transport, min_interval_ms=0, home=home)
    return CoinbaseVenue(COINBASE_KEY, COINBASE_SECRET, transport, product_id=COINBASE_PAIR)


def _sends(venue: str, transport) -> list:
    """Every call that would place, change or cancel an order at the venue."""
    if venue == KRAKEN:
        return [c for c in transport.calls if c.url.rsplit("/", 1)[-1] in KRAKEN_SENDS]
    return [c for c in transport.calls if c.method == "POST"]


def _order_coids_sent(venue: str, transport) -> list[str]:
    if venue == KRAKEN:
        return [c.form.get("cl_ord_id", "") for c in _sends(venue, transport)]
    return [str((c.body or {}).get("client_order_id", "")) for c in _sends(venue, transport)]


class _Exchange:
    """In-memory live venue for multi-tick runs; records every call.

    ``stops`` are the arm's resting stops (their coid is the arm's); ``others``
    are orders the person placed. ``own_stops`` tells the arm's stops apart by
    coid, as the Kraken and Coinbase adapters do. ``outcomes`` answers
    ``order_outcome`` by coid. ``fills`` are the account's recent fills, and
    ``same_pair`` is the venue's answer when a fill names another pair
    (``None``: it cannot tell).
    """

    def __init__(
        self,
        *,
        pair: str,
        base: Decimal = Decimal(0),
        stops=(),
        others=(),
        outcomes=None,
        fills=(),
        same_pair: bool | None = True,
    ) -> None:
        self.pair = pair
        self.mode = "live"
        self.base = base
        self.stops = list(stops)
        self.others = list(others)
        self.outcomes = dict(outcomes or {})
        self.fills = list(fills)
        self.same = same_pair
        self.calls: list[tuple] = []

    def sent(self) -> list[tuple]:
        return [c for c in self.calls if c[0] in {"entry", "exit", "stop", "cancel_stops", "raise_stop"}]

    def rules(self, pair: str) -> PairRules:
        return PairRules(ordermin=Decimal("0.01"), costmin=Decimal("0.5"), lot_decimals=8, price_decimals=5)

    def snapshot(self) -> Truth:
        self.calls.append(("snapshot",))
        balances = [Balance(asset="USD", free=Decimal(1000)), Balance(asset=BASES[self.pair], free=self.base)]
        return Truth(balances=balances, open_orders=[*self.stops, *self.others], recent_fills=list(self.fills))

    def same_pair(self, reported: str, pair: str) -> bool | None:
        return self.same

    def own_stops(self, pair: str, own) -> list[OpenOrder]:
        self.calls.append(("own_stops",))
        return [o for o in self.stops if o.pair == pair and o.coid in set(own)]

    def place_entry_with_stop(self, coid: str, qty: Decimal, stop: Decimal, *, pair: str) -> OrderRef:
        self.calls.append(("entry", coid, qty))
        self.base += qty
        self.stops.append(OpenOrder(id=f"S-{coid}", coid=coid, pair=pair, side="sell", qty=qty, stop_price=stop))
        return OrderRef(id=coid, coid=coid, pair=pair, side="buy", qty=qty, filled_qty=qty, stop_price=stop)

    def place_exit(self, coid: str, qty: Decimal, *, pair: str) -> OrderRef:
        self.calls.append(("exit", coid, qty))
        self.base -= qty
        return OrderRef(id=coid, coid=coid, pair=pair, side="sell", qty=qty, filled_qty=qty)

    def place_stop(self, coid: str, qty: Decimal, stop: Decimal, *, pair: str) -> OrderRef:
        self.calls.append(("stop", coid, qty))
        return OrderRef(id=coid, coid=coid, pair=pair, side="sell", qty=qty, filled_qty=Decimal(0), stop_price=stop)

    def cancel_stops(self, pair: str, **_kwargs) -> None:
        self.calls.append(("cancel_stops",))
        self.stops = [o for o in self.stops if o.pair != pair]

    def raise_stop(self, pair: str, new_stop: Decimal) -> None:
        self.calls.append(("raise_stop", new_stop))

    def order_by_coid(self, coid: str) -> OpenOrder | None:
        return None

    def order_outcome(self, coid: str, *, pair: str) -> OrderOutcome:
        self.calls.append(("order_outcome", coid))
        return self.outcomes.get(coid, UNKNOWN_OUTCOME)

    def check_key(self) -> KeyPerms:
        return KeyPerms(can_trade=True, can_withdraw=False)


class _Untouchable:
    """A venue that fails on any attribute access: proves a path made no venue call."""

    def __getattr__(self, name: str):
        raise AssertionError(f"venue touched: {name}")


def _own_stop(*, venue: str = KRAKEN, qty: Decimal = OWNED) -> OpenOrder:
    pair = PAIRS[venue]
    return OpenOrder(
        id="OSTOP-1",
        coid=_coid("entry", ENTRY_BAR, venue=venue, pair=pair),
        pair=pair,
        side="sell",
        qty=qty,
        stop_price=Decimal(6),
        filled_qty=Decimal(0),
    )


def _now_bars(_venue: str, _pair: str) -> list[Candle]:
    """The pair's candles as the tick reads them now; the arm's own coids are derived from them."""
    return _bars(REENTRY)


def _compare(home: Path, venue: str, venue_obj) -> dict:
    """The comparison the person reads: the venue's answer, and the candles the tick reads."""
    return _restored_home().comparison(home, venue, venue_obj=venue_obj, reader=_now_bars)


def _confirm(home: Path, venue: str, venue_obj, *, token: str | None = None) -> object:
    """The person confirms what the comparison named by ``token`` showed; with none, reads it first."""
    if token is None:
        token = _compare(home, venue, venue_obj)["confirm_token"]
    return _restored_home().confirm(home, venue=venue, token=token, venue_obj=venue_obj, reader=_now_bars)


# ---- what a restore records ---------------------------------------------------------------


def test_restore_holds_each_live_venue_and_drops_the_saved_grant(tmp_path_factory, monkeypatch):
    # An archive that carries the saved grant, as an older build or a hand-made
    # archive could: the grant must not come back.
    monkeypatch.setattr(home_backup, "EXCLUDE", ())
    source = _saved_home(
        tmp_path_factory,
        monkeypatch,
        arms=[lambda d: _arm(d, venue=KRAKEN), lambda d: _arm(d, venue=COINBASE, mode="paper")],
        records=[_entry_record(venue=KRAKEN)],
        setup=lambda d: write_grant(d, venue=KRAKEN, pair=KRAKEN_PAIR),
    )
    assert live_gate.read_authorization(source, now=NOW) == [(KRAKEN, KRAKEN_PAIR)]

    restored = _restore(source, tmp_path_factory, monkeypatch)

    assert not live_gate.auth_path(restored).exists(), "a grant from the saved home never counts"
    monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "1")
    live_gate.release_kill(restored)
    refused = live_gate.check_live_send(restored, venue=KRAKEN, pair=KRAKEN_PAIR)
    assert refused.ok is False
    hold = _hold(restored, KRAKEN)
    assert hold is not None and hold.unreadable is False
    assert hold.agreed_at(PACK, KRAKEN_PAIR) is None
    assert _hold(restored, COINBASE) is None, "a venue with only paper arms is not held"
    assert {(a.venue, a.mode, a.entries_paused) for a in load_config(restored).armed} == {
        (KRAKEN, "live", True),
        (COINBASE, "paper", False),
    }


def test_restoring_a_home_without_a_live_arm_holds_nothing(tmp_path_factory, monkeypatch):
    source = _saved_home(tmp_path_factory, monkeypatch, arms=[lambda d: _arm(d, venue=COINBASE, mode="paper")])
    restored = _restore(source, tmp_path_factory, monkeypatch)

    assert live_gate.kill_state(restored).engaged is True, "the restore fence itself is unchanged"
    assert not list((restored / "run").glob("restore-hold*")), "no live arm: no restore hold"
    assert live_gate.restore_holds(restored) == []

    live_gate.release_kill(restored)
    venue = _Exchange(pair=COINBASE_PAIR)
    venue.mode = "paper"
    assert _tick(restored, COINBASE, venue, ENTRY) == 0
    assert [c[:2] for c in venue.sent()] == [("entry", _coid("entry", ENTRY_BAR, venue=COINBASE, pair=COINBASE_PAIR))]
    assert "restore_hold" not in _ticks(restored, bar_ts=ENTRY_BAR)[0]["detail"]

    # Live trading here later is gated as in any home: a grant typed now counts.
    _live(restored, monkeypatch, venue=KRAKEN)
    assert live_gate.check_live_send(restored, venue=KRAKEN, pair=KRAKEN_PAIR).ok is True


def test_a_restore_replaces_the_holds_the_archive_carried(tmp_path_factory, monkeypatch):
    def stale_holds(source: Path) -> None:
        # A hold of a venue whose live arm was disarmed since, and one that cannot be read.
        live_gate.write_restore_hold(source, live_gate.RestoreHold(venue=COINBASE, engaged_at=1, journal=()))
        (source / "run" / "restore-hold-~0123456789abcdef01234567.json").write_bytes(b"{not json")

    source = _saved_home(
        tmp_path_factory,
        monkeypatch,
        arms=[lambda d: _arm(d, venue=KRAKEN), lambda d: _arm(d, venue=COINBASE, mode="paper")],
        setup=stale_holds,
    )
    restored = _restore(source, tmp_path_factory, monkeypatch)

    assert [h.venue for h in live_gate.restore_holds(restored)] == [KRAKEN]
    assert sorted(p.name for p in (restored / "run").glob("restore-hold*")) == [f"restore-hold-{KRAKEN}.json"]
    live_gate.release_kill(restored)
    _live(restored, monkeypatch, venue=COINBASE)
    assert live_gate.check_live_send(restored, venue=COINBASE, pair=COINBASE_PAIR).ok is True


@pytest.mark.parametrize("restored", [False, True], ids=["home never restored", "restored home already confirmed"])
def test_a_kill_switch_engaged_with_the_restore_words_is_only_a_kill_switch(
    restored, home, tmp_path_factory, monkeypatch
):
    from krellbot.api.app import create_app

    if restored:
        source = _saved_home(tmp_path_factory, monkeypatch, arms=[lambda d: _arm(d, venue=KRAKEN)])
        target = _restore(source, tmp_path_factory, monkeypatch)
        assert _confirm(target, KRAKEN, _Exchange(pair=KRAKEN_PAIR)).ok is True
        live_gate.release_kill(target)
    else:
        target = home
        save_config(target, Config(armed=[_arm(target, venue=KRAKEN)]))
    _live(target, monkeypatch, venue=KRAKEN)
    assert live_gate.check_live_send(target, venue=KRAKEN, pair=KRAKEN_PAIR).ok is True
    app = create_app(home=target, port=TEST_PORT, bootstrap_token="boot-restored")
    command = {"command": "operations.kill", "payload": {"reason": live_gate.RESTORE_FENCE_REASON}}

    status, body, _cookies = _asgi(
        app,
        method="POST",
        path="/api/v1/commands",
        body=json.dumps(command).encode("utf-8"),
        headers=[("Content-Type", "application/json"), *_session(app)],
    )

    assert status == 200, body
    assert json.loads(body)["ok"] is True
    state = live_gate.kill_state(target)
    assert (state.engaged, state.reason) == (True, live_gate.RESTORE_FENCE_REASON)
    assert live_gate.auth_path(target).exists(), "the grant typed on this workstation stays"
    assert live_gate.restore_holds(target) == []
    assert not list((target / "run").glob("restore-*")), "no restore hold, and no restore fence under way"
    live_gate.release_kill(target)
    assert live_gate.check_live_send(target, venue=KRAKEN, pair=KRAKEN_PAIR).ok is True


def test_a_restore_that_stops_part_way_is_finished_before_the_kill_switch_releases(tmp_path_factory, monkeypatch):
    # The archive carries the saved grant, as an older build's could.
    monkeypatch.setattr(home_backup, "EXCLUDE", ())
    source = _saved_home(
        tmp_path_factory,
        monkeypatch,
        arms=[lambda d: _arm(d, venue=KRAKEN), lambda d: _arm(d, venue=COINBASE)],
        records=[_entry_record(venue=KRAKEN)],
        setup=lambda d: write_grant(d, venue=KRAKEN, pair=KRAKEN_PAIR),
    )
    archive, restored = _archive(source, tmp_path_factory)
    kraken_hold = live_gate.restore_hold_path(restored, KRAKEN).name

    with monkeypatch.context() as failing:
        _refuse_writes(failing, kraken_hold)
        with pytest.raises(OSError):
            home_backup.restore(archive, restored)
    monkeypatch.setenv("KRELLBOT_HOME", str(restored))
    monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "1")

    state = live_gate.kill_state(restored)
    assert (state.engaged, state.reason) == (True, live_gate.RESTORE_FENCE_REASON), "the kill switch comes first"
    refused = live_gate.check_live_send(restored, venue=KRAKEN, pair=KRAKEN_PAIR)
    assert (refused.ok, refused.code) == (False, live_gate.CODE_KILL_SWITCH)
    assert [h.venue for h in live_gate.restore_holds(restored)] == [COINBASE], "Kraken's hold was not written"
    assert live_gate.restore_fence_path(restored).exists(), "the fence is on record as unfinished"

    # While the hold still cannot be written, the kill switch stays engaged.
    with monkeypatch.context() as failing:
        _refuse_writes(failing, kraken_hold)
        with pytest.raises(OSError):
            live_gate.release_kill(restored)
    assert live_gate.kill_state(restored).engaged is True
    assert live_gate.restore_fence_path(restored).exists()

    assert live_gate.release_kill(restored).engaged is False

    assert not live_gate.restore_fence_path(restored).exists()
    assert not live_gate.auth_path(restored).exists(), "a grant from the saved home never counts"
    assert [(h.venue, h.unreadable, h.journal) for h in live_gate.restore_holds(restored)] == [
        (COINBASE, False, None),
        (KRAKEN, False, None),
    ], "every venue with a paused live arm is held, every record counted as restored"
    _live(restored, monkeypatch, venue=KRAKEN)
    refused = live_gate.check_live_send(restored, venue=KRAKEN, pair=KRAKEN_PAIR)
    assert (refused.ok, refused.code) == (False, live_gate.CODE_RESTORE_UNCONFIRMED)
    # After the save, the run's stop sold its position: the account holds 5 of the person's own coins.
    venue = _Exchange(pair=KRAKEN_PAIR, base=OWNED)
    for bars in (HOLD, EXIT):
        assert _tick(restored, KRAKEN, venue, bars) == 0
    assert venue.sent() == [], "the stale restored record never sells or re-places a stop"
    assert [state for state, _code in _held(restored, HOLD, EXIT)] == ["unmatched", "unmatched"]


def test_a_venue_confirmed_before_an_unfinished_restore_is_finished_is_not_held_again(tmp_path_factory, monkeypatch):
    source = _saved_home(
        tmp_path_factory,
        monkeypatch,
        arms=[lambda d: _arm(d, venue=KRAKEN), lambda d: _arm(d, venue=COINBASE)],
        records=[_entry_record(venue=KRAKEN)],
    )
    archive, restored = _archive(source, tmp_path_factory)
    with monkeypatch.context() as failing:
        _refuse_writes(failing, live_gate.restore_hold_path(restored, KRAKEN).name)
        with pytest.raises(OSError):
            home_backup.restore(archive, restored)
    monkeypatch.setenv("KRELLBOT_HOME", str(restored))
    # The restore did record Coinbase's hold: the person compares and confirms it, kill switch still on.
    assert _confirm(restored, COINBASE, _Exchange(pair=COINBASE_PAIR)).ok is True

    live_gate.release_kill(restored)

    assert [h.venue for h in live_gate.restore_holds(restored)] == [KRAKEN]
    assert [(a.venue, a.entries_paused) for a in load_config(restored).armed] == [(KRAKEN, True), (COINBASE, False)]
    _live(restored, monkeypatch, venue=COINBASE)
    assert live_gate.check_live_send(restored, venue=COINBASE, pair=COINBASE_PAIR).ok is True
    _live(restored, monkeypatch, venue=KRAKEN)
    refused = live_gate.check_live_send(restored, venue=KRAKEN, pair=KRAKEN_PAIR)
    assert (refused.ok, refused.code) == (False, live_gate.CODE_RESTORE_UNCONFIRMED)


def test_a_restore_that_cannot_record_its_progress_still_holds_and_drops_the_saved_grant(tmp_path_factory, monkeypatch):
    monkeypatch.setattr(home_backup, "EXCLUDE", ())
    source = _saved_home(
        tmp_path_factory,
        monkeypatch,
        arms=[lambda d: _arm(d, venue=KRAKEN)],
        records=[_entry_record(venue=KRAKEN)],
        setup=lambda d: write_grant(d, venue=KRAKEN, pair=KRAKEN_PAIR),
    )
    archive, restored = _archive(source, tmp_path_factory)

    with monkeypatch.context() as failing:
        _refuse_writes(failing, live_gate.RESTORE_FENCE_FILE)
        with pytest.raises(OSError):
            home_backup.restore(archive, restored)
    monkeypatch.setenv("KRELLBOT_HOME", str(restored))

    assert live_gate.kill_state(restored).reason == live_gate.RESTORE_FENCE_REASON
    assert not live_gate.auth_path(restored).exists()
    hold = _hold(restored, KRAKEN)
    assert hold is not None and hold.unreadable is False and hold.journal is not None
    live_gate.release_kill(restored)
    _live(restored, monkeypatch, venue=KRAKEN)
    refused = live_gate.check_live_send(restored, venue=KRAKEN, pair=KRAKEN_PAIR)
    assert (refused.ok, refused.code) == (False, live_gate.CODE_RESTORE_UNCONFIRMED)


def _add_a_run_this_build_cannot_read(directory: Path) -> None:
    config = directory / "config.json"
    data = json.loads(config.read_text(encoding="utf-8"))
    data["armed"].append(5)
    config.write_text(json.dumps(data), encoding="utf-8")


@pytest.mark.parametrize("beside_unread", [False, True], ids=["every run reads", "beside a run this build cannot read"])
def test_a_restore_that_cannot_record_its_progress_drops_the_grant_first_and_tries_every_hold(
    beside_unread, tmp_path_factory, monkeypatch
):
    # The archive carries the saved grant, as an older build's could.
    monkeypatch.setattr(home_backup, "EXCLUDE", ())

    def setup(directory: Path) -> None:
        write_grant(directory, venue=KRAKEN, pair=KRAKEN_PAIR)
        if beside_unread:
            _add_a_run_this_build_cannot_read(directory)

    source = _saved_home(
        tmp_path_factory,
        monkeypatch,
        arms=[lambda d: _arm(d, venue=COINBASE), lambda d: _arm(d, venue=KRAKEN)],
        records=[_entry_record(venue=KRAKEN)],
        setup=setup,
    )
    archive, restored = _archive(source, tmp_path_factory)

    # Neither the fence's record nor Coinbase's hold, the first one tried, can be written.
    with monkeypatch.context() as failing:
        _refuse_writes(failing, live_gate.RESTORE_FENCE_FILE, live_gate.restore_hold_path(restored, COINBASE).name)
        with pytest.raises(OSError, match=live_gate.RESTORE_FENCE_FILE):
            home_backup.restore(archive, restored)
    monkeypatch.setenv("KRELLBOT_HOME", str(restored))
    monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "1")

    assert load_config(restored).unread == ([5] if beside_unread else [])
    assert live_gate.kill_state(restored).reason == live_gate.RESTORE_FENCE_REASON
    assert not live_gate.restore_fence_path(restored).exists(), "nothing records the fence, so nothing finishes it"
    assert not live_gate.auth_path(restored).exists(), "a grant from the saved home never counts"
    hold = _hold(restored, KRAKEN)
    assert hold is not None and hold.journal is not None, "the hold after the one that failed is written all the same"
    assert _hold(restored, COINBASE) is None

    live_gate.release_kill(restored)
    refused = live_gate.check_live_send(restored, venue=COINBASE, pair=COINBASE_PAIR)
    assert (refused.ok, refused.code) == (False, live_gate.CODE_LIVE_NOT_AUTHORIZED)
    _live(restored, monkeypatch, venue=KRAKEN)
    refused = live_gate.check_live_send(restored, venue=KRAKEN, pair=KRAKEN_PAIR)
    assert (refused.ok, refused.code) == (False, live_gate.CODE_RESTORE_UNCONFIRMED)
    # After the save, the run's stop sold its position: the account holds 5 of the person's own coins.
    venue = _Exchange(pair=KRAKEN_PAIR, base=OWNED)
    for bars in (HOLD, EXIT):
        assert _tick(restored, KRAKEN, venue, bars) == 0
    assert venue.sent() == [], "the stale restored record never sells or re-places a stop"


def test_a_restore_that_can_neither_record_its_progress_nor_drop_the_saved_grant_still_tries_every_hold(
    tmp_path_factory, monkeypatch
):
    # The archive carries the saved grant, as an older build's could.
    monkeypatch.setattr(home_backup, "EXCLUDE", ())
    source = _saved_home(
        tmp_path_factory,
        monkeypatch,
        arms=[lambda d: _arm(d, venue=KRAKEN)],
        records=[_entry_record(venue=KRAKEN)],
        setup=lambda d: write_grant(d, venue=KRAKEN, pair=KRAKEN_PAIR),
    )
    archive, restored = _archive(source, tmp_path_factory)
    unlink = Path.unlink

    def grant_stays(path: Path, *args, **kwargs) -> None:
        if path.name == live_gate.AUTH_FILE:
            raise PermissionError(f"{path.name} could not be removed")
        unlink(path, *args, **kwargs)

    # Neither can the fence's record be written nor the saved grant removed.
    with monkeypatch.context() as failing:
        _refuse_writes(failing, live_gate.RESTORE_FENCE_FILE)
        failing.setattr(Path, "unlink", grant_stays)
        with pytest.raises(OSError, match=live_gate.RESTORE_FENCE_FILE):
            home_backup.restore(archive, restored)
    monkeypatch.setenv("KRELLBOT_HOME", str(restored))

    assert live_gate.kill_state(restored).reason == live_gate.RESTORE_FENCE_REASON
    assert live_gate.auth_path(restored).exists(), "the saved grant could not be removed"
    hold = _hold(restored, KRAKEN)
    assert hold is not None and hold.journal is not None, "the holds are tried all the same"
    live_gate.release_kill(restored)
    _live(restored, monkeypatch, venue=KRAKEN)
    refused = live_gate.check_live_send(restored, venue=KRAKEN, pair=KRAKEN_PAIR)
    assert (refused.ok, refused.code) == (False, live_gate.CODE_RESTORE_UNCONFIRMED)
    # After the save, the run's stop sold its position: the account holds 5 of the person's own coins.
    venue = _Exchange(pair=KRAKEN_PAIR, base=OWNED)
    for bars in (HOLD, EXIT):
        assert _tick(restored, KRAKEN, venue, bars) == 0
    assert venue.sent() == [], "the stale restored record never sells or re-places a stop"


def test_a_restore_that_cannot_record_its_progress_keeps_the_archives_hold_where_its_own_cannot_be_written(
    tmp_path_factory, monkeypatch
):
    # The archive is itself a restored home, saved before the person confirmed it.
    carried = live_gate.RestoreHold(venue=KRAKEN, engaged_at=1, journal=None)
    source = _saved_home(
        tmp_path_factory,
        monkeypatch,
        arms=[lambda d: _arm(d, venue=KRAKEN)],
        records=[_entry_record(venue=KRAKEN)],
        setup=lambda d: live_gate.write_restore_hold(d, carried),
    )
    archive, restored = _archive(source, tmp_path_factory)

    # Neither the fence's record nor Kraken's new hold can be written.
    with monkeypatch.context() as failing:
        _refuse_writes(failing, live_gate.RESTORE_FENCE_FILE, live_gate.restore_hold_path(restored, KRAKEN).name)
        with pytest.raises(OSError, match=live_gate.RESTORE_FENCE_FILE):
            home_backup.restore(archive, restored)
    monkeypatch.setenv("KRELLBOT_HOME", str(restored))

    assert _hold(restored, KRAKEN) == carried, "nothing will finish this fence, so no hold is removed"
    live_gate.release_kill(restored)
    _live(restored, monkeypatch, venue=KRAKEN)
    refused = live_gate.check_live_send(restored, venue=KRAKEN, pair=KRAKEN_PAIR)
    assert (refused.ok, refused.code) == (False, live_gate.CODE_RESTORE_UNCONFIRMED)
    # After the save, the run's stop sold its position: the account holds 5 of the person's own coins.
    venue = _Exchange(pair=KRAKEN_PAIR, base=OWNED)
    for bars in (HOLD, EXIT):
        assert _tick(restored, KRAKEN, venue, bars) == 0
    assert venue.sent() == [], "the archive's hold keeps the stale restored record from selling"


@pytest.mark.parametrize(
    "damaged",
    [
        pytest.param(None, id="not a file"),
        pytest.param(b"\xff\xfe{}", id="not UTF-8"),
        pytest.param(b'{"armed": [{"cap": "lots"}]}', id="a number that is not one"),
        pytest.param(b'{"armed": ' + b"[" * 200_000 + b"]" * 200_000 + b"}", id="nested too deep to read"),
    ],
)
def test_a_restore_that_cannot_record_its_progress_or_then_read_its_config_raises_the_records_error(
    damaged, tmp_path_factory, monkeypatch
):
    carried = live_gate.RestoreHold(venue=KRAKEN, engaged_at=1, journal=None)
    source = _saved_home(
        tmp_path_factory,
        monkeypatch,
        arms=[lambda d: _arm(d, venue=KRAKEN), lambda d: _arm(d, venue=COINBASE)],
        records=[_entry_record(venue=KRAKEN)],
        setup=lambda d: live_gate.write_restore_hold(d, carried),
    )
    archive, restored = _archive(source, tmp_path_factory)
    write = live_gate.atomic_write

    def failing_disk(path: Path, data: bytes, *args, **kwargs) -> None:
        # The fence's record cannot be written, and by then the config cannot be read either.
        if Path(path).name == live_gate.RESTORE_FENCE_FILE:
            config = restored / "config.json"
            config.unlink()
            if damaged is None:
                config.mkdir()
            else:
                config.write_bytes(damaged)
            raise PermissionError(f"{live_gate.RESTORE_FENCE_FILE} could not be written")
        write(path, data, *args, **kwargs)

    with monkeypatch.context() as failing:
        failing.setattr(live_gate, "atomic_write", failing_disk)
        with pytest.raises(OSError, match=live_gate.RESTORE_FENCE_FILE):
            home_backup.restore(archive, restored)

    assert live_gate.kill_state(restored).reason == live_gate.RESTORE_FENCE_REASON
    assert not live_gate.restore_fence_path(restored).exists()
    assert live_gate.restore_holds(restored) == [carried], "every hold stays as the archive carried it"


@pytest.mark.parametrize(
    ("damaged", "error"),
    [
        pytest.param(b"{not json", ValueError, id="not JSON"),
        pytest.param(b"[]", ValueError, id="not an object"),
        pytest.param(b'{"armed": 5}', ValueError, id="its runs are not a list"),
        pytest.param(b'{"armed": [5]}', ValueError, id="a run that cannot be read"),
        pytest.param(b"\xff\xfe{}", ValueError, id="not UTF-8"),
        pytest.param(None, OSError, id="not a file"),
    ],
)
def test_an_unfinished_restore_is_finished_only_from_a_config_that_reads(damaged, error, tmp_path_factory, monkeypatch):
    source = _saved_home(
        tmp_path_factory, monkeypatch, arms=[lambda d: _arm(d, venue=KRAKEN)], records=[_entry_record(venue=KRAKEN)]
    )
    archive, restored = _archive(source, tmp_path_factory)
    with monkeypatch.context() as failing:
        _refuse_writes(failing, live_gate.restore_hold_path(restored, KRAKEN).name)
        with pytest.raises(OSError):
            home_backup.restore(archive, restored)
    monkeypatch.setenv("KRELLBOT_HOME", str(restored))
    config = restored / "config.json"
    saved = config.read_bytes()
    config.unlink()
    if damaged is None:
        config.mkdir()
    else:
        config.write_bytes(damaged)

    # The config cannot show which live runs the restore paused, so the fence is not finished from it.
    with pytest.raises(error):
        live_gate.release_kill(restored)

    assert live_gate.kill_state(restored).reason == live_gate.RESTORE_FENCE_REASON
    assert live_gate.restore_fence_path(restored).exists()
    if damaged is None:
        config.rmdir()
    config.write_bytes(saved)
    assert live_gate.release_kill(restored).engaged is False
    hold = _hold(restored, KRAKEN)
    assert hold is not None and hold.journal is None, "every record counts as restored"
    _live(restored, monkeypatch, venue=KRAKEN)
    # After the save, the run's stop sold its position: the account holds 5 of the person's own coins.
    venue = _Exchange(pair=KRAKEN_PAIR, base=OWNED)
    for bars in (HOLD, EXIT):
        assert _tick(restored, KRAKEN, venue, bars) == 0
    assert venue.sent() == [], "the stale restored record never sells or re-places a stop"


@pytest.mark.parametrize("damaged", [b"{not json", None], ids=["config not JSON", "config not a file"])
def test_a_home_never_restored_releases_its_kill_switch_whatever_its_config_holds(damaged, home):
    config = home / "config.json"
    if damaged is None:
        config.mkdir()
    else:
        config.write_bytes(damaged)
    live_gate.engage_kill(home, reason="operator stop", now=NOW)

    assert live_gate.release_kill(home).engaged is False

    assert live_gate.kill_state(home).engaged is False


def test_a_restore_record_that_cannot_be_read_keeps_the_kill_switch_engaged(tmp_path_factory, monkeypatch):
    source = _saved_home(
        tmp_path_factory, monkeypatch, arms=[lambda d: _arm(d, venue=KRAKEN)], records=[_entry_record(venue=KRAKEN)]
    )
    restored = _restore(source, tmp_path_factory, monkeypatch)
    # Where the fence's record would stand, something that cannot be read or removed as a file.
    live_gate.restore_fence_path(restored).mkdir()
    _live(restored, monkeypatch, venue=KRAKEN)

    with pytest.raises(OSError):
        live_gate.release_kill(restored)

    assert live_gate.kill_state(restored).reason == live_gate.RESTORE_FENCE_REASON
    refused = live_gate.check_live_send(restored, venue=KRAKEN, pair=KRAKEN_PAIR)
    assert (refused.ok, refused.code) == (False, live_gate.CODE_KILL_SWITCH)
    # Each step before the record's removal only makes the home stricter.
    assert not live_gate.auth_path(restored).exists()
    hold = _hold(restored, KRAKEN)
    assert hold is not None and hold.journal is None
    live_gate.restore_fence_path(restored).rmdir()
    assert live_gate.release_kill(restored).engaged is False
    _live(restored, monkeypatch, venue=KRAKEN)
    refused = live_gate.check_live_send(restored, venue=KRAKEN, pair=KRAKEN_PAIR)
    assert (refused.ok, refused.code) == (False, live_gate.CODE_RESTORE_UNCONFIRMED)


def test_a_journal_the_restore_cannot_list_counts_every_record_as_restored(tmp_path_factory, monkeypatch):
    source = _saved_home(
        tmp_path_factory, monkeypatch, arms=[lambda d: _arm(d, venue=KRAKEN)], records=[_entry_record(venue=KRAKEN)]
    )
    archive, restored = _archive(source, tmp_path_factory)
    glob = Path.glob

    def unlistable(self: Path, pattern: str, *args, **kwargs):
        if self.name == "journal":
            raise PermissionError("the journal folder could not be listed")
        return glob(self, pattern, *args, **kwargs)

    with monkeypatch.context() as failing:
        failing.setattr(Path, "glob", unlistable)
        home_backup.restore(archive, restored)
    monkeypatch.setenv("KRELLBOT_HOME", str(restored))
    hold = _hold(restored, KRAKEN)
    assert hold is not None and hold.unreadable is False
    assert hold.journal is None, "not an empty journal: what was restored is not known"
    live_gate.release_kill(restored)
    _live(restored, monkeypatch, venue=KRAKEN)
    # After the save, the run's stop sold its position: the account holds 5 of the person's own coins.
    venue = _Exchange(pair=KRAKEN_PAIR, base=OWNED)

    for bars in (HOLD, EXIT):
        assert _tick(restored, KRAKEN, venue, bars) == 0

    assert venue.sent() == [], "the restored entry still counts, so nothing is sold or re-protected"
    assert [state for state, _code in _held(restored, HOLD, EXIT)] == ["unmatched", "unmatched"]


PLAIN_VENUE_NAMES = ["kraken", "coinbase", "kraken-pro_2"]
UNUSUAL_VENUE_NAMES = [
    "Kraken Pro",
    "kräken",
    "../evil",
    "a/b",
    "a\\b",
    "/abs",
    ".",
    "..",
    "-x",
    "kraken.json",
    "x" * 65,
]


@pytest.mark.parametrize("venue", PLAIN_VENUE_NAMES + UNUSUAL_VENUE_NAMES)
def test_a_restore_hold_is_one_file_in_the_run_folder_whatever_the_venue_is_called(venue, home):
    path = live_gate.restore_hold_path(home, venue)

    if venue in PLAIN_VENUE_NAMES:
        assert path.name == f"restore-hold-{venue}.json"
    else:
        digest = hashlib.sha256(venue.encode("utf-8")).hexdigest()[:24]
        assert path.name == f"restore-hold-~{digest}.json"
    assert path.parent == Path(os.path.realpath(home / "run"))
    before = {p.relative_to(home).as_posix() for p in home.rglob("*")}
    live_gate.write_restore_hold(home, live_gate.RestoreHold(venue=venue, engaged_at=SAVED_AT, journal=()))
    written = {p.relative_to(home).as_posix() for p in home.rglob("*")} - before - {"run"}
    assert written == {f"run/{path.name}"}, "nothing is written outside the run folder"
    hold = live_gate.restore_hold(home, venue)
    assert hold is not None and (hold.venue, hold.unreadable) == (venue, False)
    assert [h.venue for h in live_gate.restore_holds(home)] == [venue]


def test_a_venue_name_utf8_cannot_spell_still_has_its_own_restore_hold(home):
    venue = "\ud800"  # a lone surrogate: JSON can carry it, UTF-8 cannot
    # Its digest is of the surrogate's own UTF-8 form, as every other name's is of its UTF-8 bytes.
    digest = hashlib.sha256(b"\xed\xa0\x80").hexdigest()[:24]

    assert live_gate.restore_hold_path(home, venue).name == f"restore-hold-~{digest}.json"
    assert live_gate.restore_hold(home, venue) is None
    hold = live_gate.RestoreHold(venue=venue, engaged_at=SAVED_AT, journal=())
    live_gate.write_restore_hold(home, hold)
    assert live_gate.restore_hold(home, venue) == hold
    assert live_gate.restore_holds(home) == [hold]
    live_gate.clear_restore_hold(home, venue)
    assert live_gate.restore_hold(home, venue) is None


def test_a_home_reached_through_a_link_keeps_its_restore_holds_where_they_were(tmp_path):
    target = tmp_path / "target"
    (target / "run").mkdir(parents=True)
    linked_home = tmp_path / "linked-home"  # the home itself is a link
    linked_run = tmp_path / "linked-run"  # only its run folder is a link
    linked_run.mkdir()
    try:
        linked_home.symlink_to(target, target_is_directory=True)
        (linked_run / "run").symlink_to(target / "run", target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symlinks unsupported on this file system: {exc}")

    for home in (linked_home, linked_run):
        for venue in (KRAKEN, "Kraken Pro"):
            # Where the home's own path names the hold, as an earlier build read and wrote it.
            where = home / "run" / live_gate.restore_hold_path(home, venue).name
            first = live_gate.RestoreHold(venue=venue, engaged_at=SAVED_AT, journal=None)
            live_gate.write_restore_hold(target, first)
            assert where.is_file()
            assert live_gate.restore_hold(home, venue) == first
            assert live_gate.restore_holds(home) == [first]

            second = replace(first, journal=())
            live_gate.write_restore_hold(home, second)
            assert os.path.samefile(live_gate.restore_hold_path(home, venue), where)
            assert live_gate.restore_hold(target, venue) == second

            live_gate.clear_restore_hold(home, venue)
            assert not where.exists()
            assert live_gate.restore_hold(target, venue) is None


def test_a_run_folder_that_resolves_to_a_file_system_root_still_names_its_restore_holds(home, monkeypatch):
    root = os.path.abspath(os.sep)  # "/", or the drive's root on Windows
    # Only the paths are worked out, and only inside this block: nothing is read or written at the root.
    with monkeypatch.context() as resolved:
        resolved.setattr(os.path, "realpath", lambda path, *args, **kwargs: root)
        paths = [live_gate.restore_hold_path(home, venue) for venue in (KRAKEN, "Kraken Pro")]

    for path in paths:
        assert path.parent == Path(root)
        assert path.name.startswith("restore-hold-")


@pytest.mark.parametrize("error", [OSError, FileNotFoundError], ids=["an error", "not found"])
def test_a_run_folder_that_cannot_be_resolved_reads_each_restore_hold_as_held(error, home, monkeypatch):
    venues = (KRAKEN, "Kraken Pro")  # one hold named for its venue, one for the venue's digest
    for venue in venues:
        live_gate.write_restore_hold(home, live_gate.RestoreHold(venue=venue, engaged_at=SAVED_AT, journal=()))

    def unresolvable(path, *args, **kwargs):
        raise error("the run folder could not be resolved")

    # As on a network home the file system cannot resolve right now, or a relative home whose working folder is
    # gone, which says "not found" although the hold is there. Only the holds are touched inside this block.
    with monkeypatch.context() as failing:
        failing.setattr(os.path, "realpath", unresolvable)
        listed = live_gate.restore_holds(home)
        one_by_one = [live_gate.restore_hold(home, venue) for venue in venues]
        sends = [live_gate.check_live_send(home, venue=venue, pair=KRAKEN_PAIR).code for venue in venues]
        with pytest.raises(OSError):  # a hold is written only into the folder as resolved
            live_gate.write_restore_hold(home, live_gate.RestoreHold(venue=KRAKEN, engaged_at=NOW, journal=()))
        live_gate.clear_restore_holds(home)

    def unreadable(venue: str):
        return live_gate.RestoreHold(venue=venue, engaged_at=None, journal=None, unreadable=True)

    assert listed == [unreadable(venue) for venue in sorted(venues)], "held, never left out"
    assert one_by_one == [unreadable(venue) for venue in venues]
    assert sends == [live_gate.CODE_RESTORE_UNCONFIRMED] * len(venues), "nothing is sent while a hold may stand"
    assert not list((home / "run").glob("restore-hold-*")), "every hold is removed, readable or not"


def test_a_home_with_no_run_folder_has_no_restore_hold(tmp_path, monkeypatch):
    # Resolving a folder that is not there is not an error: only opening the hold finds nothing.
    with_grant = tmp_path / "home"
    with_grant.mkdir()
    write_grant(with_grant, venue=KRAKEN, pair=KRAKEN_PAIR)
    monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "1")
    not_there = tmp_path / "not-there"

    for home in (with_grant, not_there):
        assert not (home / "run").exists()
        assert [live_gate.restore_hold(home, venue) for venue in (KRAKEN, "Kraken Pro")] == [None, None]
        assert live_gate.restore_holds(home) == []
    assert live_gate.check_live_send(with_grant, venue=KRAKEN, pair=KRAKEN_PAIR).ok is True
    assert not not_there.exists(), "reading wrote nothing"


# ---- entries wait for the person ----------------------------------------------------------


@VENUES
def test_a_restored_live_arm_opens_no_entry_until_the_person_confirms(venue, tmp_path_factory, monkeypatch):
    pair = PAIRS[venue]
    source = _saved_home(tmp_path_factory, monkeypatch, arms=[lambda d: _arm(d, venue=venue)])
    restored = _restore(source, tmp_path_factory, monkeypatch)
    live_gate.release_kill(restored)
    _live(restored, monkeypatch, venue=venue)  # typed after the restore, before confirmation
    transport = _transport(venue, base="0", stop=False)

    assert _tick(restored, venue, _adapter(venue, restored, transport), ENTRY) == 0

    assert _sends(venue, transport) == [], "no entry before the person confirms"
    [record] = _ticks(restored, bar_ts=ENTRY_BAR)
    assert record["detail"]["reason"] == "entry", "the pack signalled an entry on this bar"
    assert record["detail"]["entry_qty"] == "0"
    assert record["detail"]["entries_paused"] is True
    assert record["detail"]["restore_hold"] == "unconfirmed"
    assert record["detail"]["intent_refused"] == "restore_unconfirmed"
    refused = live_gate.check_live_send(restored, venue=venue, pair=pair)
    assert (refused.ok, refused.code) == (False, live_gate.CODE_RESTORE_UNCONFIRMED), "no new live arm either"

    result = _confirm(restored, venue, _adapter(venue, restored, transport))

    assert result.ok is True, result
    assert _hold(restored, venue) is None
    assert [a.entries_paused for a in load_config(restored).armed] == [False]
    assert live_gate.check_live_send(restored, venue=venue, pair=pair).ok is True, "the grant typed earlier counts"
    assert _sends(venue, transport) == [], "confirming sends nothing"

    assert _tick(restored, venue, _adapter(venue, restored, transport), REENTRY) == 0
    entry = _coid("entry", _bar_ts(REENTRY), venue=venue, pair=pair)
    assert entry in _order_coids_sent(venue, transport), "buys resume once confirmed"
    assert "restore_hold" not in _ticks(restored, bar_ts=_bar_ts(REENTRY))[0]["detail"]


# ---- exits and stops wait for the venue ---------------------------------------------------


@VENUES
def test_a_stale_restored_record_never_sells_or_replaces_a_stop(venue, tmp_path_factory, monkeypatch):
    pair = PAIRS[venue]
    source = _saved_home(
        tmp_path_factory, monkeypatch, arms=[lambda d: _arm(d, venue=venue)], records=[_entry_record(venue=venue)]
    )
    restored = _restore(source, tmp_path_factory, monkeypatch)
    live_gate.release_kill(restored)
    _live(restored, monkeypatch, venue=venue)
    # After the save, the arm's stop sold its position; the account now holds
    # the same quantity of the person's own coins and no stop of the arm.
    transport = _transport(venue, base="5", stop=False)

    assert _tick(restored, venue, _adapter(venue, restored, transport), HOLD) == 0
    assert _tick(restored, venue, _adapter(venue, restored, transport), EXIT) == 0
    assert _tick(restored, venue, _adapter(venue, restored, transport), REENTRY) == 0

    assert _sends(venue, transport) == [], "no stop re-placed, nothing sold, nothing raised"
    for bar in (HOLD, EXIT):
        [record] = _ticks(restored, bar_ts=_bar_ts(bar))
        assert record["detail"]["restore_hold"] == "unmatched"
        assert record["detail"]["exit_qty"] == "0"
        assert record["detail"]["intent_refused"] == "restore_unmatched"
    alerts = [a for a in alerts_app.collect(restored, now=NOW) if a.code == "restore_unmatched"]
    assert [(a.kind, a.venue, a.pair) for a in alerts] == [("intent_refused", venue, pair)], "Operations says why"

    closed = run.close_position(
        venue=venue,
        pair=pair,
        confirmation=pair,
        open_venue=lambda _arms: (_Untouchable(), lambda v, p: _bars(EXIT)),
        home=restored,
    )
    assert (closed.ok, closed.code) == (False, "restore_unmatched")
    assert "restored" in closed.message

    view = _compare(restored, venue, _adapter(venue, restored, transport))
    assert view["can_confirm"] is False
    [row] = view["arms"]
    assert row["agrees"] is False
    assert row["restored"]["position"] == "5"
    assert row["venue"]["position"] == "5"
    assert row["venue"]["stops"] == []
    result = _confirm(restored, venue, _adapter(venue, restored, transport), token=view["confirm_token"])
    assert (result.ok, result.code) == (False, "restore_unmatched"), "a disagreement cannot be confirmed"
    assert _hold(restored, venue) is not None
    assert [a.entries_paused for a in load_config(restored).armed] == [True]
    assert _sends(venue, transport) == []


@VENUES
def test_a_resting_stop_stays_and_the_persons_orders_are_never_touched(venue, tmp_path_factory, monkeypatch):
    source = _saved_home(
        tmp_path_factory, monkeypatch, arms=[lambda d: _arm(d, venue=venue)], records=[_entry_record(venue=venue)]
    )
    restored = _restore(source, tmp_path_factory, monkeypatch)
    live_gate.release_kill(restored)
    _live(restored, monkeypatch, venue=venue)
    # The arm's stop still rests for 5, but the person sold 2 by hand: the
    # account no longer holds what the restored records say.
    transport = _transport(venue, base="3", stop=True, manual_stop=True)

    for bars in (HOLD, EXIT, REENTRY):
        assert _tick(restored, venue, _adapter(venue, restored, transport), bars) == 0

    assert _sends(venue, transport) == [], "no cancel, no raise, no sale while the venue disagrees"
    held = [_ticks(restored, bar_ts=_bar_ts(bars))[0]["detail"] for bars in (HOLD, EXIT, REENTRY)]
    assert [d["restore_hold"] for d in held] == ["unmatched"] * 3
    view = _compare(restored, venue, _adapter(venue, restored, transport))
    [row] = view["arms"]
    assert row["agrees"] is False
    assert [s["qty"] for s in row["venue"]["stops"]] == ["5"], "the arm's stop is shown resting"
    assert row["venue"]["other_orders"] == 1, "the person's stop is shown and left alone"


def test_exits_and_stops_resume_once_the_venue_agrees(tmp_path_factory, monkeypatch):
    source = _saved_home(
        tmp_path_factory, monkeypatch, arms=[lambda d: _arm(d, venue=KRAKEN)], records=[_entry_record(venue=KRAKEN)]
    )
    restored = _restore(source, tmp_path_factory, monkeypatch)
    live_gate.release_kill(restored)
    _live(restored, monkeypatch, venue=KRAKEN)
    venue = _Exchange(pair=KRAKEN_PAIR, base=OWNED, stops=[_own_stop()])

    assert _tick(restored, KRAKEN, venue, HOLD) == 0

    assert venue.sent() == []
    assert _hold(restored, KRAKEN).agreed_at(PACK, KRAKEN_PAIR) is not None, "the venue's agreement is recorded"
    [record] = _ticks(restored, bar_ts=_bar_ts(HOLD))
    assert record["detail"]["restore_hold"] == "unconfirmed"

    # A restart reads the same hold: the agreement is kept, entries still wait.
    restarted = _Exchange(pair=KRAKEN_PAIR, base=OWNED, stops=[_own_stop()])
    assert _tick(restored, KRAKEN, restarted, EXIT) == 0
    exit_coid = _coid("exit", _bar_ts(EXIT), venue=KRAKEN, pair=KRAKEN_PAIR)
    assert restarted.sent() == [("cancel_stops",), ("exit", exit_coid, OWNED)], "the exit runs before confirmation"
    assert ("own_stops",) not in restarted.calls, "an agreed arm is not compared again"
    restarted.outcomes[exit_coid] = OrderOutcome(status="filled", filled_qty=OWNED, authoritative=True)

    assert _tick(restored, KRAKEN, restarted, REENTRY) == 0
    assert [c for c in restarted.sent() if c[0] == "entry"] == [], "entries still wait for the person"
    assert _ticks(restored, bar_ts=_bar_ts(REENTRY))[0]["detail"]["restore_hold"] == "unconfirmed"


def test_a_restored_stop_that_fills_lets_the_records_catch_up(tmp_path_factory, monkeypatch):
    source = _saved_home(
        tmp_path_factory, monkeypatch, arms=[lambda d: _arm(d, venue=KRAKEN)], records=[_entry_record(venue=KRAKEN)]
    )
    restored = _restore(source, tmp_path_factory, monkeypatch)
    live_gate.release_kill(restored)
    _live(restored, monkeypatch, venue=KRAKEN)
    # The stop that rested at the venue sold the restored position: the
    # venue's own fill names it, and the account holds none of it.
    entry = _coid("entry", ENTRY_BAR, venue=KRAKEN, pair=KRAKEN_PAIR)
    stop_fill = Fill(
        id="T-STOP-1",
        coid="T-STOP-1",
        pair=KRAKEN_PAIR,
        side="sell",
        qty=OWNED,
        price=Decimal(6),
        ts_ms=3 * H,
        order_coid=entry,
    )
    venue = _Exchange(pair=KRAKEN_PAIR, base=Decimal(0), fills=[stop_fill])

    assert _tick(restored, KRAKEN, venue, HOLD) == 0

    assert venue.sent() == [], "nothing is re-placed for the sold position"
    [record] = _ticks(restored, bar_ts=_bar_ts(HOLD))
    assert record["detail"]["stop_fill_ids"] == ["T-STOP-1"], "the fill is recorded once"
    assert record["detail"]["restore_hold"] == "unconfirmed", "less the stop's fill, the records agree"
    view = _compare(restored, KRAKEN, venue)
    [row] = view["arms"]
    assert (row["restored"]["position"], row["venue"]["position"], row["agrees"]) == ("0", "0", True)
    assert _confirm(restored, KRAKEN, venue).ok is True


@pytest.mark.parametrize(
    ("base", "stop_qty"),
    [(Decimal(5), Decimal(2)), (Decimal(8), Decimal(8))],
    ids=["stop covers less than the records", "stop covers more than the records"],
)
def test_a_stop_that_does_not_cover_the_restored_position_holds_the_run(base, stop_qty, tmp_path_factory, monkeypatch):
    source = _saved_home(
        tmp_path_factory, monkeypatch, arms=[lambda d: _arm(d, venue=KRAKEN)], records=[_entry_record(venue=KRAKEN)]
    )
    restored = _restore(source, tmp_path_factory, monkeypatch)
    live_gate.release_kill(restored)
    _live(restored, monkeypatch, venue=KRAKEN)
    # The account holds enough coins, but the arm's own stop says the run
    # holds another quantity than the restored records: they are stale.
    venue = _Exchange(pair=KRAKEN_PAIR, base=base, stops=[_own_stop(qty=stop_qty)])

    for bars in (HOLD, EXIT):
        assert _tick(restored, KRAKEN, venue, bars) == 0

    assert venue.sent() == [], "nothing is sold or re-protected from stale records"
    assert [_ticks(restored, bar_ts=_bar_ts(bars))[0]["detail"]["restore_hold"] for bars in (HOLD, EXIT)] == [
        "unmatched",
        "unmatched",
    ]
    assert _hold(restored, KRAKEN).agreed_at(PACK, KRAKEN_PAIR) is None
    assert _compare(restored, KRAKEN, venue)["can_confirm"] is False


def test_a_stop_of_the_run_the_restored_records_do_not_know_holds_the_run(tmp_path_factory, monkeypatch):
    # Saved while flat. Afterwards the run bought, and its stop rests now.
    source = _saved_home(tmp_path_factory, monkeypatch, arms=[lambda d: _arm(d, venue=KRAKEN)])
    restored = _restore(source, tmp_path_factory, monkeypatch)
    live_gate.release_kill(restored)
    _live(restored, monkeypatch, venue=KRAKEN)
    venue = _Exchange(pair=KRAKEN_PAIR, base=OWNED, stops=[_own_stop()])

    for bars in (HOLD, EXIT):
        assert _tick(restored, KRAKEN, venue, bars) == 0

    assert venue.sent() == [], "a position the records do not hold is never sold from them"
    assert _ticks(restored, bar_ts=_bar_ts(EXIT))[0]["detail"]["restore_hold"] == "unmatched"
    view = _compare(restored, KRAKEN, venue)
    assert view["can_confirm"] is False
    [row] = view["arms"]
    assert row["restored"]["position"] == "0"
    assert [s["qty"] for s in row["venue"]["stops"]] == ["5"], "shown as this run's stop, not the person's"
    assert row["venue"]["other_orders"] == 0


def test_a_sale_still_being_checked_is_not_taken_as_agreement(tmp_path_factory, monkeypatch):
    source = _saved_home(
        tmp_path_factory, monkeypatch, arms=[lambda d: _arm(d, venue=KRAKEN)], records=[_entry_record(venue=KRAKEN)]
    )
    restored = _restore(source, tmp_path_factory, monkeypatch)
    live_gate.release_kill(restored)
    _live(restored, monkeypatch, venue=KRAKEN)
    # Balance and stop agree, but a sell names a pair the venue cannot match
    # to this run's right now: it may be this run's stop.
    odd = Fill(
        id="T-ODD-1", coid="T-ODD-1", pair="SUI/USD", side="sell", qty=Decimal(1), price=Decimal(12), ts_ms=3 * H
    )
    venue = _Exchange(pair=KRAKEN_PAIR, base=OWNED, stops=[_own_stop()], fills=[odd], same_pair=None)

    assert _tick(restored, KRAKEN, venue, HOLD) == 0

    assert venue.sent() == []
    assert _ticks(restored, bar_ts=_bar_ts(HOLD))[0]["detail"]["restore_hold"] == "unmatched"
    assert _hold(restored, KRAKEN).agreed_at(PACK, KRAKEN_PAIR) is None, "no agreement is recorded meanwhile"
    assert _compare(restored, KRAKEN, venue)["can_confirm"] is False


def test_without_a_candle_the_runs_stops_are_not_known_so_the_run_holds(tmp_path_factory, monkeypatch):
    source = _saved_home(
        tmp_path_factory, monkeypatch, arms=[lambda d: _arm(d, venue=KRAKEN)], records=[_entry_record(venue=KRAKEN)]
    )
    restored = _restore(source, tmp_path_factory, monkeypatch)
    live_gate.release_kill(restored)
    _live(restored, monkeypatch, venue=KRAKEN)
    # The account agrees with the records, but the feed gives no candle: the
    # coids that tell this run's stops from the person's are not all known.
    venue = _Exchange(pair=KRAKEN_PAIR, base=OWNED, stops=[_own_stop()])

    assert run.tick(venue=KRAKEN, venue_obj=venue, reader=lambda v, p: [], home=restored) == 0

    assert venue.sent() == []
    assert _hold(restored, KRAKEN).agreed_at(PACK, KRAKEN_PAIR) is None, "no agreement without a candle"

    def feed_down(_venue: str, _pair: str) -> list[Candle]:
        raise RuntimeError("the candle feed did not answer")

    for reader in (None, feed_down, lambda v, p: []):
        view = _restored_home().comparison(restored, KRAKEN, venue_obj=venue, reader=reader)
        assert view["can_confirm"] is False
        assert view["arms"][0]["venue"]["stops"] is None
    assert _compare(restored, KRAKEN, venue)["can_confirm"] is True, "with the tick's candles the records agree"


def test_unknown_outcomes_in_the_restored_outbox_are_reconciled_never_resent(tmp_path_factory, monkeypatch):
    lost = _coid("entry", H, venue=KRAKEN, pair=KRAKEN_PAIR)

    def lose_an_entry(source: Path) -> None:
        body = json.dumps(
            {
                "kind": "entry",
                "qty": "5",
                "stop": "6",
                "pair": KRAKEN_PAIR,
                "pack_id": PACK,
                "pack_version": "1.0.0",
                "bar_ts": H,
            },
            separators=(",", ":"),
            sort_keys=True,
        )

        def reply_lost(_coid: str, _body: str) -> None:
            raise OSError("connection reset before the reply")

        with pytest.raises(OSError):
            Outbox(OperationalStore(source / "ops.sqlite")).dispatch(lost, body, reply_lost, mode="live", venue=KRAKEN)

    source = _saved_home(tmp_path_factory, monkeypatch, arms=[lambda d: _arm(d, venue=KRAKEN)], setup=lose_an_entry)
    restored = _restore(source, tmp_path_factory, monkeypatch)
    live_gate.release_kill(restored)
    _live(restored, monkeypatch, venue=KRAKEN)
    stop = OpenOrder(id="OSTOP-L", coid=lost, pair=KRAKEN_PAIR, side="sell", qty=OWNED, stop_price=Decimal(6))

    # The venue cannot say yet what the lost entry did: everything holds.
    venue = _Exchange(pair=KRAKEN_PAIR, base=OWNED, stops=[stop])
    assert _tick(restored, KRAKEN, venue, HOLD) == 0
    assert ("order_outcome", lost) in venue.calls, "reconciled from the venue's record"
    assert venue.sent() == []
    assert _ticks(restored, bar_ts=_bar_ts(HOLD))[0]["detail"]["restore_hold"] == "unmatched"
    view = _compare(restored, KRAKEN, venue)
    assert view["can_confirm"] is False
    assert "unknown" in view["arms"][0]["message"]

    # The venue's record says it filled, and its stop rests: the records agree.
    venue = _Exchange(
        pair=KRAKEN_PAIR,
        base=OWNED,
        stops=[stop],
        outcomes={lost: OrderOutcome(status="filled", filled_qty=OWNED, authoritative=True)},
    )
    assert _tick(restored, KRAKEN, venue, EXIT) == 0
    assert not any(c[0] == "entry" for c in venue.calls), "never sent again"
    assert _hold(restored, KRAKEN).agreed_at(PACK, KRAKEN_PAIR) is not None
    exit_coid = _coid("exit", _bar_ts(EXIT), venue=KRAKEN, pair=KRAKEN_PAIR)
    assert ("exit", exit_coid, OWNED) in venue.sent()


LOST_BUY = _coid("entry", H, venue=KRAKEN, pair=KRAKEN_PAIR)
UNANSWERED_MESSAGE = (
    "An order in the restored records has an unknown outcome. Krellbot never sends it again. When the kill switch "
    "is released and live ticks run on this exchange again (they need a live grant for this market), each live "
    "tick asks the exchange for that order's own record, and the comparison runs again once the exchange answers."
)
UNPROTECTED_MESSAGE = (
    "The exchange has answered: this run's buy, not yet settled in the restored records, filled 5. "
    "Now the account holds 5, no stop from this run rests on this market, and Krellbot leaves the other order "
    "there alone. "
    "Krellbot does not place a stop or sell for this run, and never sends the buy again: the restored records "
    "cannot show these 5 are still this run's, because another copy of this home may have traded after the "
    "backup. "
    "So nothing from Krellbot protects these 5. "
    "You can place a stop or sell at the exchange yourself, and Krellbot leaves those orders alone while this run "
    "is held. "
    "This run's buys, sales and stop changes stay held, the account and records cannot be confirmed, and the hold "
    "does not clear by itself."
)
SETTLING_MESSAGE = (
    "The exchange has answered: this run's buy, not yet settled in the restored records, filled 5. "
    "A stop rests on this market now, so when the kill switch is released and live ticks run on this exchange "
    "again (they need a live grant for this market), the next live tick settles the buy from the exchange's "
    "record. Krellbot never sends it again, and the comparison runs again once it is settled."
)
# A run's message in a build that runs no live tick. Restored home's panel keys on this exact sentence
# (``frontend/src/features/operations/RestoredHomePanel.tsx``) to leave out when a live tick asks the exchange.
NOT_READ_IN_THIS_BUILD = "Krellbot does not read the exchange for this run in this build."


def _restored_with_a_lost_buy(tmp_path_factory, monkeypatch) -> Path:
    """Saved between a buy's send and its answer: the restored outbox does not know what it did."""
    source = _saved_home(
        tmp_path_factory,
        monkeypatch,
        arms=[lambda d: _arm(d, venue=KRAKEN)],
        setup=lambda d: _lose(d, LOST_BUY, kind="entry", qty="5", stop="6", bar_ts=H),
    )
    restored = _restore(source, tmp_path_factory, monkeypatch)
    live_gate.release_kill(restored)
    _live(restored, monkeypatch, venue=KRAKEN)
    return restored


def _their_order(*, stop: Decimal | None = None) -> OpenOrder:
    """An order the person placed on the run's market: a limit sell, or a stop."""
    return OpenOrder(id="OMINE-1", coid="", pair=KRAKEN_PAIR, side="sell", qty=Decimal(2), stop_price=stop)


def test_a_restored_buy_the_exchange_has_not_answered_for_waits_for_its_answer(tmp_path_factory, monkeypatch):
    restored = _restored_with_a_lost_buy(tmp_path_factory, monkeypatch)
    venue = _Exchange(pair=KRAKEN_PAIR, base=OWNED, others=[_their_order()])

    for bars in (HOLD, EXIT):
        assert _tick(restored, KRAKEN, venue, bars) == 0

    assert ("order_outcome", LOST_BUY) in venue.calls
    assert venue.sent() == []
    assert _held(restored, HOLD, EXIT) == [("unmatched", "restore_unmatched")] * 2
    view = _compare(restored, KRAKEN, venue)
    assert view["can_confirm"] is False
    [row] = view["arms"]
    assert row["message"] == UNANSWERED_MESSAGE
    assert row["restored"]["unknown_orders"] == 1
    assert row["venue"]["stops"] is None, "this run's stops are not read while an order's outcome is unknown"


def test_a_paper_only_build_counts_a_restored_unknown_outcome_and_asks_no_exchange(tmp_path_factory, monkeypatch):
    restored = _restored_with_a_lost_buy(tmp_path_factory, monkeypatch)
    # The build that ships: no live grant can be typed, and no live tick runs, so nothing asks the exchange.
    monkeypatch.setattr(release_policy, "PAPER_ONLY_RELEASE", True)
    grant = live_gate.grant_authorization(
        restored, venue=KRAKEN, pair=KRAKEN_PAIR, expires_at=NOW + H, confirmation="LIVE", now=NOW
    )
    assert (grant.ok, grant.code) == (False, live_gate.CODE_PAPER_ONLY_RELEASE)
    assert _tick(restored, KRAKEN, _Untouchable(), HOLD) == 1

    venue = _Exchange(pair=KRAKEN_PAIR, base=OWNED)
    view = _compare(restored, KRAKEN, venue)
    assert venue.calls == []
    assert view["can_confirm"] is False
    [row] = view["arms"]
    assert row["message"] == NOT_READ_IN_THIS_BUILD
    assert row["restored"]["unknown_orders"] == 1, "the restored records still say what they hold"
    assert row["venue"] == {"position": None, "stops": None, "other_orders": None}


def test_a_restored_buy_that_filled_with_nothing_protecting_it_is_shown_as_unprotected(tmp_path_factory, monkeypatch):
    restored = _restored_with_a_lost_buy(tmp_path_factory, monkeypatch)
    # The exchange's own record of the buy says it filled 5. No stop rests on the
    # market, so the buy is not settled, and the hold places no stop for it.
    filled = OrderOutcome(status="filled", filled_qty=OWNED, authoritative=True)
    venue = _Exchange(pair=KRAKEN_PAIR, base=OWNED, others=[_their_order()], outcomes={LOST_BUY: filled})

    for bars in (HOLD, EXIT, REENTRY):
        assert _tick(restored, KRAKEN, venue, bars) == 0

    assert venue.sent() == [], "no stop, no sale, and the buy is never sent again"
    assert ("order_outcome", LOST_BUY) in venue.calls
    assert _held(restored, HOLD, EXIT, REENTRY) == [("unmatched", "restore_unprotected")] * 3
    alerts = [a for a in alerts_app.collect(restored, now=NOW) if a.code == "restore_unprotected"]
    assert [(a.kind, a.venue, a.pair) for a in alerts] == [("intent_refused", KRAKEN, KRAKEN_PAIR)]

    view = _compare(restored, KRAKEN, venue)
    assert view["can_confirm"] is False
    [row] = view["arms"]
    assert row["message"] == UNPROTECTED_MESSAGE
    assert "once the exchange answers" not in row["message"]
    assert row["restored"]["unknown_orders"] == 0, "the exchange has answered for it"
    assert row["venue"] == {"position": "5", "stops": [], "other_orders": 1}
    assert all("_" not in text for text in _visible_text(view))

    closed = run.close_position(
        venue=KRAKEN,
        pair=KRAKEN_PAIR,
        confirmation=KRAKEN_PAIR,
        open_venue=lambda _arms: (_Untouchable(), lambda v, p: _bars(EXIT)),
        home=restored,
    )
    assert (closed.ok, closed.code) == (False, "restore_unmatched")
    result = _confirm(restored, KRAKEN, venue, token=view["confirm_token"])
    assert (result.ok, result.code) == (False, "restore_unmatched")
    assert _hold(restored, KRAKEN) is not None
    assert [a.entries_paused for a in load_config(restored).armed] == [True]
    assert venue.sent() == []


def test_a_stop_the_person_places_for_a_restored_buy_is_left_alone(tmp_path_factory, monkeypatch):
    restored = _restored_with_a_lost_buy(tmp_path_factory, monkeypatch)
    filled = OrderOutcome(status="filled", filled_qty=OWNED, authoritative=True)
    venue = _Exchange(pair=KRAKEN_PAIR, base=OWNED, outcomes={LOST_BUY: filled})
    assert _tick(restored, KRAKEN, venue, HOLD) == 0
    assert _held(restored, HOLD) == [("unmatched", "restore_unprotected")]

    # The person protects the coins with a stop of their own at the exchange.
    venue.others.append(_their_order(stop=Decimal(4)))
    assert _compare(restored, KRAKEN, venue)["arms"][0]["message"] == SETTLING_MESSAGE
    for bars in (EXIT, REENTRY):
        assert _tick(restored, KRAKEN, venue, bars) == 0

    assert venue.sent() == [], "their stop is never cancelled or moved, and nothing is sold"
    assert _held(restored, EXIT, REENTRY) == [("unmatched", "restore_unmatched")] * 2
    view = _compare(restored, KRAKEN, venue)
    assert view["can_confirm"] is False
    [row] = view["arms"]
    assert row["message"] == "The restored records say this run holds 5, but no stop of this run rests at the exchange."
    assert row["venue"] == {"position": "5", "stops": [], "other_orders": 1}


def _unsettled(**fields) -> Obligation:
    """An intent of the run the restored outbox did not know the outcome of, as the tick reads it."""
    intent = {
        "coid": LOST_BUY,
        "venue": KRAKEN,
        "mode": "live",
        "kind": "entry",
        "pair": KRAKEN_PAIR,
        "qty": OWNED,
        "pack_id": PACK,
        "pack_version": "1.0.0",
        "bar_ts": H,
    }
    return Obligation(**{**intent, **fields})


def _evidence(unsettled: tuple[Obligation, ...], **fields):
    """What the venue says now for a run whose records cannot be compared while ``unsettled`` stand."""
    evidence = {
        "current": Decimal(0),
        "venue_base": OWNED,
        "own_stops": None,
        "stop_on_pair": False,
        "obligations_readable": True,
        "unsettled": unsettled,
        "records_settled": True,
        "orders_on_pair": 0,
    }
    return _restored_home().Evidence(**{**evidence, **fields})


@pytest.mark.parametrize(
    "intent",
    [
        {"observed_status": None, "observed_qty": None},
        {"observed_status": "partial", "observed_qty": Decimal(2)},
        {"kind": "exit", "observed_status": "filled", "observed_qty": OWNED},
    ],
    ids=["a buy with no answer", "a buy that filled in part and may fill more", "a sale the exchange says filled"],
)
def test_only_a_buy_the_exchange_says_filled_is_told_apart_from_an_unknown_outcome(intent):
    restored_home = _restored_home()
    unsettled = (_unsettled(**intent),)

    verdict = restored_home.judge(Decimal(0), _evidence(unsettled))

    assert (verdict.agrees, verdict.message, verdict.code) == (False, UNANSWERED_MESSAGE, None)
    assert restored_home.unknown_count(unsettled) == 1


def test_restored_buys_that_filled_are_told_together():
    restored_home = _restored_home()
    later = _coid("entry", 2 * H, venue=KRAKEN, pair=KRAKEN_PAIR)
    buys = (
        _unsettled(observed_status="filled", observed_qty=Decimal(3)),
        _unsettled(coid=later, bar_ts=2 * H, observed_status="filled", observed_qty=Decimal(2)),
    )
    evidence = _evidence(buys, venue_base=Decimal(7))

    unprotected = restored_home.judge(Decimal(0), evidence)
    settling = restored_home.judge(Decimal(0), replace(evidence, stop_on_pair=True, orders_on_pair=1))

    assert restored_home.unknown_count(buys) == 0
    assert (unprotected.agrees, unprotected.code) == (False, restored_home.CODE_UNPROTECTED)
    assert unprotected.message == (
        "The exchange has answered: this run's 2 buys, not yet settled in the restored records, filled 5 in all. "
        "Now the account holds 7, and no stop from this run or any other order rests on this market. "
        "Krellbot does not place a stop or sell for this run, and never sends the buys again: the restored records "
        "cannot show these 5 are still this run's, because another copy of this home may have traded after the "
        "backup. "
        "So nothing from Krellbot protects these 5. "
        "You can place a stop or sell at the exchange yourself, and Krellbot leaves those orders alone while this run "
        "is held. "
        "This run's buys, sales and stop changes stay held, the account and records cannot be confirmed, and the hold "
        "does not clear by itself."
    )
    assert (settling.agrees, settling.code) == (False, None)
    assert settling.message == (
        "The exchange has answered: this run's 2 buys, not yet settled in the restored records, filled 5 in all. "
        "A stop rests on this market now, so when the kill switch is released and live ticks run on this exchange "
        "again (they need a live grant for this market), the next live tick settles the buys from the exchange's "
        "records. Krellbot never sends them again, and the comparison runs again once they are settled."
    )


def test_an_unknown_outcome_beside_a_filled_buy_is_told_as_unknown():
    restored_home = _restored_home()
    later = _coid("entry", 2 * H, venue=KRAKEN, pair=KRAKEN_PAIR)
    unsettled = (
        _unsettled(observed_status="filled", observed_qty=Decimal(3)),
        _unsettled(coid=later, bar_ts=2 * H),
    )

    for stop_on_pair in (False, True):
        verdict = restored_home.judge(Decimal(0), _evidence(unsettled, stop_on_pair=stop_on_pair))
        assert (verdict.agrees, verdict.message, verdict.code) == (False, UNANSWERED_MESSAGE, None)
    assert restored_home.unknown_count(unsettled) == 1


@pytest.mark.parametrize("unrecorded", ["venue", "mode", "pair", "pack_id"])
def test_a_filled_buy_whose_record_does_not_name_its_run_is_told_as_one_that_may_be_this_runs(unrecorded):
    restored_home = _restored_home()
    buy = _unsettled(**{unrecorded: None}, observed_status="filled", observed_qty=OWNED)
    later = _coid("entry", 2 * H, venue=KRAKEN, pair=KRAKEN_PAIR)
    named = _unsettled(coid=later, bar_ts=2 * H, observed_status="filled", observed_qty=Decimal(2))

    unprotected = restored_home.judge(Decimal(0), _evidence((buy,)))
    settling = restored_home.judge(Decimal(0), _evidence((buy,), stop_on_pair=True, orders_on_pair=1))
    together = restored_home.judge(Decimal(0), _evidence((named, buy), venue_base=Decimal(7)))

    one = "The exchange has answered: a buy that may be this run's, not yet settled in the restored records, filled 5. "
    assert unprotected.code == restored_home.CODE_UNPROTECTED
    assert unprotected.message.startswith(one)
    assert settling.message.startswith(one)
    assert together.message.startswith(
        "The exchange has answered: 2 buys that may be this run's, not yet settled in the restored records, "
        "filled 7 in all. "
    )


def test_an_unresolved_order_that_names_no_run_holds_the_comparison(tmp_path_factory, monkeypatch):
    # An outbox from an engine that did not record which run sent the order.
    source = _saved_home(
        tmp_path_factory,
        monkeypatch,
        arms=[lambda d: _arm(d, venue=KRAKEN)],
        records=[_entry_record(venue=KRAKEN)],
        setup=lambda d: _lose(d, LOST_BUY, kind="entry", qty="5", stop="6", bar_ts=H, pack_id=None, pack_version=None),
    )
    restored = _restore(source, tmp_path_factory, monkeypatch)
    venue = _Exchange(pair=KRAKEN_PAIR, base=OWNED, stops=[_own_stop()])

    view = _compare(restored, KRAKEN, venue)

    assert view["can_confirm"] is False, "the order may be this run's"
    [row] = view["arms"]
    assert (row["message"], row["restored"]["unknown_orders"]) == (UNANSWERED_MESSAGE, 1)


def test_a_sale_the_exchange_cannot_link_keeps_the_restored_home_from_being_confirmed(tmp_path_factory, monkeypatch):
    source = _saved_home(
        tmp_path_factory, monkeypatch, arms=[lambda d: _arm(d, venue=KRAKEN)], records=[_entry_record(venue=KRAKEN)]
    )
    restored = _restore(source, tmp_path_factory, monkeypatch)
    # The account and this run's stop agree with the records, but a sale on the market
    # names no order the exchange can find, so it may be this run's stop. No tick has
    # held it for the person yet.
    sale = Fill(
        id="T-UNLINKED-1",
        coid="T-UNLINKED-1",
        pair=KRAKEN_PAIR,
        side="sell",
        qty=Decimal(1),
        price=Decimal(12),
        ts_ms=3 * H,
        order_unknown=True,
    )
    venue = _Exchange(pair=KRAKEN_PAIR, base=OWNED, stops=[_own_stop()], fills=[sale])

    view = _compare(restored, KRAKEN, venue)

    assert view["can_confirm"] is False
    [row] = view["arms"]
    assert row["message"] == "Krellbot is still checking a sale or a stop of this run against the exchange's records."
    result = _confirm(restored, KRAKEN, venue, token=view["confirm_token"])
    assert (result.ok, result.code) == (False, "restore_unmatched")
    assert _hold(restored, KRAKEN) is not None


def test_a_stop_cancel_still_being_read_back_keeps_the_restored_home_from_being_confirmed(
    tmp_path_factory, monkeypatch
):
    # Saved after an exit cancelled this run's stop, before what the stop executed was read back.
    source = _saved_home(
        tmp_path_factory,
        monkeypatch,
        arms=[lambda d: _arm(d, venue=KRAKEN)],
        records=[_entry_record(venue=KRAKEN)],
        setup=lambda d: run._commit_stop_cancel(d, _identity(), {"OSTOP-1": OWNED}, bar_ts=_bar_ts(EXIT)),
    )
    restored = _restore(source, tmp_path_factory, monkeypatch)
    venue = _Exchange(pair=KRAKEN_PAIR, base=OWNED, stops=[_own_stop()])

    view = _compare(restored, KRAKEN, venue)

    assert view["can_confirm"] is False
    [row] = view["arms"]
    assert row["message"] == "Krellbot is still checking a sale or a stop of this run against the exchange's records."


def test_an_agreement_that_cannot_be_recorded_keeps_exits_and_stops_held(tmp_path_factory, monkeypatch):
    source = _saved_home(
        tmp_path_factory, monkeypatch, arms=[lambda d: _arm(d, venue=KRAKEN)], records=[_entry_record(venue=KRAKEN)]
    )
    restored = _restore(source, tmp_path_factory, monkeypatch)
    live_gate.release_kill(restored)
    _live(restored, monkeypatch, venue=KRAKEN)
    venue = _Exchange(pair=KRAKEN_PAIR, base=OWNED, stops=[_own_stop()])

    with monkeypatch.context() as failing:
        _refuse_writes(failing, live_gate.restore_hold_path(restored, KRAKEN).name)
        assert _tick(restored, KRAKEN, venue, EXIT) == 0

    assert venue.sent() == [], "the exit waits: the exchange's agreement is not on record"
    assert _held(restored, EXIT) == [("unmatched", "restore_unmatched")]
    assert _hold(restored, KRAKEN).agreed_at(PACK, KRAKEN_PAIR) is None

    assert _tick(restored, KRAKEN, venue, REENTRY) == 0
    assert _hold(restored, KRAKEN).agreed_at(PACK, KRAKEN_PAIR) is not None, "the next tick checks again"
    assert _held(restored, REENTRY) == [("unconfirmed", "restore_unconfirmed")]


@pytest.mark.parametrize("unknown", ["no candle", "its stops cannot be read"])
def test_a_flat_run_does_not_agree_while_a_stop_that_may_be_its_own_rests_on_its_market(
    unknown, tmp_path_factory, monkeypatch
):
    # Saved while flat. Now a stop rests on the run's market, and Krellbot cannot tell whose it is.
    source = _saved_home(tmp_path_factory, monkeypatch, arms=[lambda d: _arm(d, venue=KRAKEN)])
    restored = _restore(source, tmp_path_factory, monkeypatch)
    live_gate.release_kill(restored)
    _live(restored, monkeypatch, venue=KRAKEN)
    venue = _Exchange(pair=KRAKEN_PAIR, base=OWNED, stops=[_own_stop()])
    if unknown == "no candle":
        tick_reader, view_reader = (lambda v, p: []), None
    else:

        def unreadable(_pair, _own):
            raise RuntimeError("the open orders could not be read")

        venue.own_stops = unreadable
        tick_reader = view_reader = _now_bars

    assert run.tick(venue=KRAKEN, venue_obj=venue, reader=tick_reader, home=restored) == 0

    assert venue.sent() == []
    assert _hold(restored, KRAKEN).agreed_at(PACK, KRAKEN_PAIR) is None
    view = _restored_home().comparison(restored, KRAKEN, venue_obj=venue, reader=view_reader)
    assert view["can_confirm"] is False
    [row] = view["arms"]
    assert row["message"] == "A stop rests on this pair, and Krellbot could not tell whether it is this run's."
    assert row["venue"]["stops"] is None, "not read, so never shown as no stop"


def test_an_unreadable_restore_record_holds_every_live_arm(tmp_path_factory, monkeypatch):
    source = _saved_home(
        tmp_path_factory, monkeypatch, arms=[lambda d: _arm(d, venue=KRAKEN)], records=[_entry_record(venue=KRAKEN)]
    )
    restored = _restore(source, tmp_path_factory, monkeypatch)
    live_gate.release_kill(restored)
    _live(restored, monkeypatch, venue=KRAKEN)
    [path] = (restored / "run").glob("restore-hold*")
    path.write_bytes(b"{not json")

    venue = _Exchange(pair=KRAKEN_PAIR, base=OWNED, stops=[_own_stop()])
    assert _tick(restored, KRAKEN, venue, EXIT) == 0
    assert _tick(restored, KRAKEN, venue, REENTRY) == 0

    assert venue.sent() == [], "the venue agrees, but the record cannot say what was restored"
    assert _ticks(restored, bar_ts=_bar_ts(EXIT))[0]["detail"]["restore_hold"] == "unreadable"
    assert _hold(restored, KRAKEN).unreadable is True
    assert (
        live_gate.check_live_send(restored, venue=KRAKEN, pair=KRAKEN_PAIR).code == live_gate.CODE_RESTORE_UNCONFIRMED
    )
    assert path.read_bytes() == b"{not json", "an unreadable record is never rewritten by a tick"

    # The person can still compare the records with the venue and confirm.
    result = _confirm(restored, KRAKEN, venue)
    assert result.ok is True, result
    assert _hold(restored, KRAKEN) is None


def test_a_restore_hold_the_file_system_cannot_read_holds_every_live_arm(tmp_path_factory, monkeypatch):
    source = _saved_home(
        tmp_path_factory, monkeypatch, arms=[lambda d: _arm(d, venue=KRAKEN)], records=[_entry_record(venue=KRAKEN)]
    )
    restored = _restore(source, tmp_path_factory, monkeypatch)
    live_gate.release_kill(restored)
    _live(restored, monkeypatch, venue=KRAKEN)
    path = live_gate.restore_hold_path(restored, KRAKEN)
    path.unlink()
    path.mkdir()  # reading it fails on every system
    # After the save, the run's stop sold its position: the account holds 5 of the person's own coins.
    venue = _Exchange(pair=KRAKEN_PAIR, base=OWNED)

    for bars in (HOLD, EXIT):
        assert _tick(restored, KRAKEN, venue, bars) == 0

    assert venue.sent() == [], "a hold that cannot be read is still a hold"
    assert _held(restored, HOLD, EXIT) == [("unreadable", "restore_unreadable")] * 2
    refused = live_gate.check_live_send(restored, venue=KRAKEN, pair=KRAKEN_PAIR)
    assert (refused.ok, refused.code) == (False, live_gate.CODE_RESTORE_UNCONFIRMED)


def test_a_restore_hold_that_names_another_venue_holds_its_own_venue_as_unreadable(tmp_path_factory, monkeypatch):
    source = _saved_home(
        tmp_path_factory, monkeypatch, arms=[lambda d: _arm(d, venue=KRAKEN)], records=[_entry_record(venue=KRAKEN)]
    )
    restored = _restore(source, tmp_path_factory, monkeypatch)
    live_gate.release_kill(restored)
    _live(restored, monkeypatch, venue=KRAKEN)
    # Kraken's hold replaced by Coinbase's, which says the venue already agreed with this run.
    agreed = live_gate.AgreedArm(PACK, KRAKEN_PAIR, SAVED_AT)
    live_gate.write_restore_hold(
        restored, live_gate.RestoreHold(venue=COINBASE, engaged_at=SAVED_AT, journal=(), agreed=(agreed,))
    )
    coinbase_hold = live_gate.restore_hold_path(restored, COINBASE)
    live_gate.restore_hold_path(restored, KRAKEN).write_bytes(coinbase_hold.read_bytes())
    coinbase_hold.unlink()
    # After the save, the run's stop sold its position: the account holds 5 of the person's own coins.
    venue = _Exchange(pair=KRAKEN_PAIR, base=OWNED)

    for bars in (HOLD, EXIT):
        assert _tick(restored, KRAKEN, venue, bars) == 0

    assert venue.sent() == [], "another venue's agreement never releases this venue's exits"
    assert _held(restored, HOLD, EXIT) == [("unreadable", "restore_unreadable")] * 2
    assert _hold(restored, KRAKEN).unreadable is True


# ---- the restored records are records the tick reads too ----------------------------------

SETTLED_MONTH = "2023-11.jsonl"  # NOW's month: a tick clocked at NOW journals there


def _tick_at_now(home: Path, venue_obj, closes: tuple[str, ...]) -> int:
    return run.tick(venue=KRAKEN, venue_obj=venue_obj, reader=lambda v, p: _bars(closes), home=home, clock=lambda: NOW)


@pytest.mark.parametrize("torn", [False, True], ids=["journal intact", "journal ends part-way through a line"])
def test_a_restored_journal_that_ends_part_way_through_a_line_holds_the_run(torn, tmp_path_factory, monkeypatch):
    exit_coid = _coid("exit", 3 * H, venue=KRAKEN, pair=KRAKEN_PAIR)

    def setup(source: Path) -> None:
        _lose(source, exit_coid, kind="exit", qty="5", bar_ts=3 * H)
        if torn:
            # A write the backup caught half-way: the month's file ends without a newline.
            with open(source / "journal" / SETTLED_MONTH, "ab") as fh:
                fh.write(b'{"ts":1700000000,"kind":"tick","venue":"kraken","pack":"restored-hold","det')

    source = _saved_home(
        tmp_path_factory,
        monkeypatch,
        arms=[lambda d: _arm(d, venue=KRAKEN)],
        records=[_entry_record(venue=KRAKEN)],
        setup=setup,
    )
    restored = _restore(source, tmp_path_factory, monkeypatch)
    live_gate.release_kill(restored)
    _live(restored, monkeypatch, venue=KRAKEN)
    # After the save, the run's exit sold its 5: the account holds 5 of the person's own coins and no stop.
    sold = OrderOutcome(status="filled", filled_qty=OWNED, authoritative=True)
    venue = _Exchange(pair=KRAKEN_PAIR, base=OWNED, outcomes={exit_coid: sold})

    assert _tick_at_now(restored, venue, HOLD) == 0
    assert _tick_at_now(restored, venue, EXIT) == 0

    assert ("order_outcome", exit_coid) in venue.calls, "the lost exit is settled from the venue's record"
    assert venue.sent() == [], "no stop and no sale for coins that are not this run's"
    agreed = _hold(restored, KRAKEN).agreed_at(PACK, KRAKEN_PAIR)
    if torn:
        # The settlement was joined to the torn line, so the tick never reads it: by
        # the tick's records the run still holds 5, and so do the restored records.
        assert [state for state, _code in _held(restored, HOLD, EXIT)] == ["unmatched", "unmatched"]
        assert agreed is None
        assert _compare(restored, KRAKEN, venue)["can_confirm"] is False
    else:
        assert [state for state, _code in _held(restored, HOLD, EXIT)] == ["unconfirmed", "unconfirmed"]
        assert agreed is not None
        assert _compare(restored, KRAKEN, venue)["can_confirm"] is True


def test_a_restored_journal_file_rewritten_since_the_restore_holds_the_run(tmp_path_factory, monkeypatch):
    source = _saved_home(
        tmp_path_factory, monkeypatch, arms=[lambda d: _arm(d, venue=KRAKEN)], records=[_entry_record(venue=KRAKEN)]
    )
    restored = _restore(source, tmp_path_factory, monkeypatch)
    live_gate.release_kill(restored)
    _live(restored, monkeypatch, venue=KRAKEN)
    # Rewritten longer: the restored bytes are gone, and the entry the restore left
    # now sits past where the restore ended, as if it were written since.
    path = restored / "journal" / "1970-01.jsonl"
    data = path.read_bytes()
    path.write_bytes(b" " * (len(data) - 1) + b"\n" + data)
    # After the save, the run's stop sold its position: the account holds 5 of the person's own coins.
    venue = _Exchange(pair=KRAKEN_PAIR, base=OWNED)

    for bars in (HOLD, EXIT):
        assert _tick(restored, KRAKEN, venue, bars) == 0

    assert venue.sent() == [], "the entry still counts as restored, so nothing is sold or re-protected"
    assert [state for state, _code in _held(restored, HOLD, EXIT)] == ["unmatched", "unmatched"]
    assert _compare(restored, KRAKEN, venue)["can_confirm"] is False


def _line(record: dict) -> bytes:
    return json.dumps(record, separators=(",", ":")).encode("utf-8") + b"\n"


def _settlement_record() -> dict:
    return {
        "ts": NOW,
        "kind": "tick",
        "venue": KRAKEN,
        "pack": PACK,
        "bar_ts": 3 * H,
        "detail": {"pair": KRAKEN_PAIR, "mode": "live", "reason": run.RECONCILED_REASON, "exit_qty": "5"},
    }


@pytest.mark.parametrize("change", ["gone", "shorter", "same length, other bytes", "ends part-way through a line"])
def test_the_restored_records_are_not_read_from_a_journal_file_the_restore_did_not_leave(change, home):
    restored_home = _restored_home()
    entry, settlement = _entry_record(venue=KRAKEN), _settlement_record()
    later = {**settlement, "detail": {"pair": KRAKEN_PAIR, "mode": "live", "reason": "hold"}}
    journal = home / "journal"
    journal.mkdir()
    path = journal / "1970-01.jsonl"
    left = _line(entry)
    if change == "ends part-way through a line":
        left += b'{"ts":1,"kind":"tick","venue":"kraken","det'
    path.write_bytes(left)
    hold = live_gate.RestoreHold(
        venue=KRAKEN,
        engaged_at=SAVED_AT,
        journal=(live_gate.JournalFile(path.name, len(left), hashlib.sha256(left).hexdigest()),),
    )
    if change != "ends part-way through a line":
        # Whole lines written since: the settlement counts with the restored records, the rest does not.
        path.write_bytes(left + _line(settlement) + _line(later))
        assert restored_home.restored_records(home, hold) == [entry, settlement]

    if change == "gone":
        path.unlink()
    elif change == "shorter":
        path.write_bytes(left[:-1])
    elif change == "same length, other bytes":
        path.write_bytes(left.replace(b'"entry_qty":"5"', b'"entry_qty":"6"') + _line(settlement))
    else:
        path.write_bytes(left + _line(settlement))

    assert restored_home.restored_records(home, hold) is None
    assert restored_home.restored_baseline(home, hold, _identity()) is None, "every record counts as restored"


@pytest.mark.parametrize("left", ["empty", "lines ending in CRLF"])
def test_a_restored_journal_file_left_empty_or_with_crlf_endings_is_read_as_the_tick_reads_it(left, home):
    restored_home = _restored_home()
    entry, settlement = _entry_record(venue=KRAKEN), _settlement_record()
    later = {**settlement, "detail": {"pair": KRAKEN_PAIR, "mode": "live", "reason": "hold"}}
    journal = home / "journal"
    journal.mkdir()
    path = journal / "1970-01.jsonl"
    restored_bytes = b"" if left == "empty" else _line(entry)[:-1] + b"\r\n"
    path.write_bytes(restored_bytes)
    hold = live_gate.RestoreHold(
        venue=KRAKEN,
        engaged_at=SAVED_AT,
        journal=(live_gate.JournalFile(path.name, len(restored_bytes), hashlib.sha256(restored_bytes).hexdigest()),),
    )
    # Written since the restore: a record that is not a settlement, then a settlement.
    path.write_bytes(restored_bytes + _line(later) + _line(settlement))
    ticks = [r for r in kb_journal.read_records_lenient(home) if r.get("kind") == "tick"]

    records = restored_home.restored_records(home, hold)

    assert records == ([] if left == "empty" else [entry]) + [settlement]
    assert ticks == ([] if left == "empty" else [entry]) + [later, settlement], "the tick reads every line too"


def test_the_restored_records_are_the_tick_records_in_the_order_the_tick_reads_them(tmp_path_factory, monkeypatch):
    # Saved with the run's entry in one month's file and its sale in the next.
    sale = {
        **_entry_record(venue=KRAKEN),
        "ts": 40 * 86_400,
        "bar_ts": 3 * H,
        "detail": {"pair": KRAKEN_PAIR, "mode": "live", "reason": "exit", "exit_qty": str(OWNED)},
    }
    source = _saved_home(
        tmp_path_factory,
        monkeypatch,
        arms=[lambda d: _arm(d, venue=KRAKEN)],
        records=[_entry_record(venue=KRAKEN), sale],
    )
    restored = _restore(source, tmp_path_factory, monkeypatch)
    # Written since the restore, in a later month: a settlement, and a record that is not one.
    kb_journal.append(_settlement_record())
    kb_journal.append({**_settlement_record(), "detail": {"pair": KRAKEN_PAIR, "mode": "live", "reason": "hold"}})
    ticks = [r for r in kb_journal.read_records_lenient(restored) if r.get("kind") == "tick"]
    assert sorted(p.name for p in (restored / "journal").glob("*.jsonl")) == [
        "1970-01.jsonl",
        "1970-02.jsonl",
        SETTLED_MONTH,
    ]

    records = _restored_home().restored_records(restored, _hold(restored, KRAKEN))

    assert [r["detail"]["reason"] for r in records] == ["entry", "exit", run.RECONCILED_REASON]
    assert records == ticks[:3], "the records the tick reads, in its order"


def _identity() -> OwnershipIdentity:
    return OwnershipIdentity(pack_id=PACK, venue=KRAKEN, pair=KRAKEN_PAIR, mode="live")


# ---- confirming, and the kill switch ------------------------------------------------------


def test_confirming_clears_the_restore_pause_and_a_later_kill_switch_does_not_fence(tmp_path_factory, monkeypatch):
    source = _saved_home(tmp_path_factory, monkeypatch, arms=[lambda d: _arm(d, venue=KRAKEN)])
    restored = _restore(source, tmp_path_factory, monkeypatch)
    _live(restored, monkeypatch, venue=KRAKEN)
    venue = _Exchange(pair=KRAKEN_PAIR)

    # Confirmed while the restore's kill switch is still engaged.
    result = _confirm(restored, KRAKEN, venue)
    assert result.ok is True, result
    assert [a.entries_paused for a in load_config(restored).armed] == [False]
    assert venue.sent() == []

    fenced = _Untouchable()
    assert _tick(restored, KRAKEN, fenced, ENTRY) == 0, "the restore's kill switch still fences until released"

    live_gate.release_kill(restored)
    assert _tick(restored, KRAKEN, venue, ENTRY) == 0
    entry = _coid("entry", ENTRY_BAR, venue=KRAKEN, pair=KRAKEN_PAIR)
    [(kind, coid, entry_qty)] = venue.sent()
    assert (kind, coid) == ("entry", entry), "buys do not stay paused"

    live_gate.engage_kill(restored, reason="operator halt", now=NOW)
    venue.calls.clear()
    assert _tick(restored, KRAKEN, venue, EXIT) == 0
    exit_coid = _coid("exit", _bar_ts(EXIT), venue=KRAKEN, pair=KRAKEN_PAIR)
    assert venue.sent() == [("cancel_stops",), ("exit", exit_coid, entry_qty)], (
        "a later kill switch is no restore fence"
    )
    assert not any(r["detail"].get("reason") == "live_fenced" for r in _ticks(restored, bar_ts=0)[1:])
    assert _hold(restored, KRAKEN) is None
    venue.outcomes[exit_coid] = OrderOutcome(status="filled", filled_qty=entry_qty, authoritative=True)

    live_gate.release_kill(restored)
    venue.calls.clear()
    assert _tick(restored, KRAKEN, venue, REENTRY) == 0
    assert [c[:2] for c in venue.sent()] == [
        ("entry", _coid("entry", _bar_ts(REENTRY), venue=KRAKEN, pair=KRAKEN_PAIR))
    ]


def test_confirming_refuses_an_answer_that_changed_since_the_person_looked(tmp_path_factory, monkeypatch):
    source = _saved_home(
        tmp_path_factory, monkeypatch, arms=[lambda d: _arm(d, venue=KRAKEN)], records=[_entry_record(venue=KRAKEN)]
    )
    restored = _restore(source, tmp_path_factory, monkeypatch)
    venue = _Exchange(pair=KRAKEN_PAIR, base=OWNED, stops=[_own_stop()])
    view = _compare(restored, KRAKEN, venue)
    assert view["can_confirm"] is True

    # The person bought more by hand after looking: the venue still agrees,
    # but the account is not the one they confirmed.
    venue.base = Decimal(8)
    assert _compare(restored, KRAKEN, venue)["can_confirm"] is True
    result = _confirm(restored, KRAKEN, venue, token=view["confirm_token"])

    assert (result.ok, result.code) == (False, "restore_changed")
    assert "_" not in result.message
    assert _hold(restored, KRAKEN) is not None
    assert [a.entries_paused for a in load_config(restored).armed] == [True]

    # Read again, then confirmed as shown.
    result = _confirm(restored, KRAKEN, venue, token=_compare(restored, KRAKEN, venue)["confirm_token"])
    assert result.ok is True, result
    assert venue.sent() == []


def test_confirming_waits_while_a_tick_of_the_venue_runs(tmp_path_factory, monkeypatch):
    source = _saved_home(tmp_path_factory, monkeypatch, arms=[lambda d: _arm(d, venue=KRAKEN)])
    restored = _restore(source, tmp_path_factory, monkeypatch)
    venue = _Exchange(pair=KRAKEN_PAIR)
    token = _compare(restored, KRAKEN, venue)["confirm_token"]

    running = TickLock(restored, KRAKEN)
    assert running.acquire()
    try:
        result = _confirm(restored, KRAKEN, venue, token=token)
    finally:
        running.release()

    assert (result.ok, result.code) == (False, "tick_running")
    assert "_" not in result.message
    assert _hold(restored, KRAKEN) is not None
    assert [a.entries_paused for a in load_config(restored).armed] == [True]
    assert _confirm(restored, KRAKEN, venue, token=token).ok is True, "once the tick is done, the same view confirms"


def test_confirming_one_venue_leaves_another_venue_held(tmp_path_factory, monkeypatch):
    source = _saved_home(
        tmp_path_factory, monkeypatch, arms=[lambda d: _arm(d, venue=KRAKEN), lambda d: _arm(d, venue=COINBASE)]
    )
    restored = _restore(source, tmp_path_factory, monkeypatch)

    assert _confirm(restored, KRAKEN, _Exchange(pair=KRAKEN_PAIR)).ok is True

    assert {(a.venue, a.entries_paused) for a in load_config(restored).armed} == {(KRAKEN, False), (COINBASE, True)}
    assert _hold(restored, KRAKEN) is None
    assert _hold(restored, COINBASE) is not None
    live_gate.release_kill(restored)
    _live(restored, monkeypatch, venue=COINBASE)
    venue = _Exchange(pair=COINBASE_PAIR)
    assert _tick(restored, COINBASE, venue, ENTRY) == 0
    assert venue.sent() == [], "Coinbase's buys still wait for the person"
    assert _held(restored, ENTRY) == [("unconfirmed", "restore_unconfirmed")]


def test_confirmation_distinguishes_an_unresolvable_folder_from_an_absent_hold(tmp_path_factory, monkeypatch):
    source = _saved_home(tmp_path_factory, monkeypatch, arms=[lambda d: _arm(d, venue=KRAKEN)])
    restored = _restore(source, tmp_path_factory, monkeypatch)
    venue = _Exchange(pair=KRAKEN_PAIR)
    path = live_gate.restore_hold_path(restored, KRAKEN)
    original = path.read_bytes()
    clear = live_gate.clear_restore_hold

    def unresolvable(*args, **kwargs):
        raise FileNotFoundError("run folder unavailable")

    def fail_only_during_clear(home, venue):
        with monkeypatch.context() as failing:
            failing.setattr(os.path, "realpath", unresolvable)
            clear(home, venue)

    with monkeypatch.context() as patched:
        patched.setattr(live_gate, "clear_restore_hold", fail_only_during_clear)
        first = _confirm(restored, KRAKEN, venue)
        assert (first.ok, first.code) == (False, "restore_not_saved")
        assert "pause was cleared" in first.message
        assert [a.entries_paused for a in load_config(restored).armed] == [False]
        assert path.read_bytes() == original

        # A repeat failure must not claim to have saved the pause a second time.
        again = _confirm(restored, KRAKEN, venue)
        assert (again.ok, again.code) == (False, "restore_not_saved")
        assert "pause was cleared" not in again.message
        assert "new buys still wait" in again.message
        assert path.read_bytes() == original

    assert _confirm(restored, KRAKEN, venue).ok
    assert not path.exists()
    clear(restored, KRAKEN)  # An absent file at the resolved path is already clear.
    assert venue.sent() == []


def test_new_buys_wait_while_the_hold_stands_even_with_the_pause_cleared(tmp_path_factory, monkeypatch):
    source = _saved_home(tmp_path_factory, monkeypatch, arms=[lambda d: _arm(d, venue=KRAKEN)])
    restored = _restore(source, tmp_path_factory, monkeypatch)
    live_gate.release_kill(restored)
    _live(restored, monkeypatch, venue=KRAKEN)
    venue = _Exchange(pair=KRAKEN_PAIR)

    def cannot_remove(_home: Path, _venue: str) -> None:
        raise PermissionError("the hold could not be removed")

    with monkeypatch.context() as patched:
        patched.setattr(live_gate, "clear_restore_hold", cannot_remove)
        result = _confirm(restored, KRAKEN, venue)

    assert (result.ok, result.code) == (False, "restore_not_saved")
    assert "_" not in result.message
    assert [a.entries_paused for a in load_config(restored).armed] == [False], "the restore's pause was cleared"
    assert _hold(restored, KRAKEN) is not None

    assert _tick(restored, KRAKEN, venue, ENTRY) == 0
    assert venue.sent() == [], "the hold alone still holds new buys"
    assert _ticks(restored, bar_ts=ENTRY_BAR)[0]["detail"]["restore_hold"] == "unconfirmed"

    assert _confirm(restored, KRAKEN, venue).ok is True
    assert _tick(restored, KRAKEN, venue, REENTRY) == 0
    assert [c[:2] for c in venue.sent()] == [
        ("entry", _coid("entry", _bar_ts(REENTRY), venue=KRAKEN, pair=KRAKEN_PAIR))
    ]


# ---- restore again, builds, paper and homes never restored --------------------------------


def test_restoring_again_holds_again(tmp_path_factory, monkeypatch):
    source = _saved_home(
        tmp_path_factory, monkeypatch, arms=[lambda d: _arm(d, venue=KRAKEN)], records=[_entry_record(venue=KRAKEN)]
    )
    first = _restore(source, tmp_path_factory, monkeypatch)
    live_gate.release_kill(first)
    _live(first, monkeypatch, venue=KRAKEN)
    venue = _Exchange(pair=KRAKEN_PAIR, base=OWNED, stops=[_own_stop()])
    assert _tick(first, KRAKEN, venue, HOLD) == 0
    assert _hold(first, KRAKEN).agreed_at(PACK, KRAKEN_PAIR) is not None

    # Saved while agreed but not confirmed: the restored copy starts over.
    second = _restore(first, tmp_path_factory, monkeypatch)
    assert _hold(second, KRAKEN).agreed_at(PACK, KRAKEN_PAIR) is None
    assert live_gate.auth_path(second).exists() is False

    # Saved after confirming: the restored copy is held again.
    monkeypatch.setenv("KRELLBOT_HOME", str(first))
    assert _confirm(first, KRAKEN, venue).ok is True
    assert _hold(first, KRAKEN) is None
    third = _restore(first, tmp_path_factory, monkeypatch)
    hold = _hold(third, KRAKEN)
    assert hold is not None and hold.agreed_at(PACK, KRAKEN_PAIR) is None
    assert [a.entries_paused for a in load_config(third).armed] == [True]


def test_restore_then_a_build_that_cannot_manage_it_then_one_that_can(tmp_path_factory, monkeypatch):
    def newer_marker(source: Path) -> None:
        payload = {
            "kind": "krellbot.live_state_marker",
            "note": "written by a newer build",
            "oldest_build": NEWER,
            "schema_version": 1,
            "venues": {KRAKEN: ["arm", "position", "stop"]},
        }
        (source / "live-state-marker.json").write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")

    source = _saved_home(tmp_path_factory, monkeypatch, arms=[lambda d: _arm(d, venue=KRAKEN)], setup=newer_marker)
    restored = _restore(source, tmp_path_factory, monkeypatch)
    live_gate.release_kill(restored)
    _live(restored, monkeypatch, venue=KRAKEN)
    held = (restored / "run" / f"restore-hold-{KRAKEN}.json").read_bytes()

    # This build is older than the marker: live state is read-only here.
    assert _tick(restored, KRAKEN, _Untouchable(), ENTRY) == 1
    venue = _Exchange(pair=KRAKEN_PAIR)
    result = _confirm(restored, KRAKEN, venue)
    assert (result.ok, result.code) == (False, live_gate.CODE_LIVE_READ_ONLY)
    assert venue.calls == [], "a build that cannot manage the home does not read the venue"
    assert (restored / "run" / f"restore-hold-{KRAKEN}.json").read_bytes() == held
    assert [a.entries_paused for a in load_config(restored).armed] == [True]

    # Upgraded to a build that can manage it: the restore still holds.
    monkeypatch.setattr(krellbot, "__version__", NEWER)
    assert _tick(restored, KRAKEN, venue, ENTRY) == 0
    assert venue.sent() == [], "entries still wait for the person"
    assert _ticks(restored, bar_ts=ENTRY_BAR)[-1]["detail"]["restore_hold"] == "unconfirmed"
    assert _hold(restored, KRAKEN) is not None
    assert _confirm(restored, KRAKEN, venue).ok is True


def test_paper_arms_and_homes_never_restored_are_not_held(home, tmp_path_factory, monkeypatch):
    # A live arm in a home that was never restored trades as before.
    save_config(home, Config(armed=[_arm(home, venue=KRAKEN)]))
    _live(home, monkeypatch, venue=KRAKEN)
    venue = _Exchange(pair=KRAKEN_PAIR)
    assert _tick(home, KRAKEN, venue, ENTRY) == 0
    assert [c[:2] for c in venue.sent()] == [("entry", _coid("entry", ENTRY_BAR, venue=KRAKEN, pair=KRAKEN_PAIR))]
    assert "restore_hold" not in _ticks(home, bar_ts=ENTRY_BAR)[0]["detail"]
    assert live_gate.restore_holds(home) == []

    # A paper arm restored beside a held live arm trades once the kill switch is released.
    source = _saved_home(
        tmp_path_factory,
        monkeypatch,
        arms=[lambda d: _arm(d, venue=KRAKEN), lambda d: _arm(d, venue=COINBASE, mode="paper")],
    )
    restored = _restore(source, tmp_path_factory, monkeypatch)
    live_gate.release_kill(restored)
    paper = _Exchange(pair=COINBASE_PAIR)
    paper.mode = "paper"
    assert _tick(restored, COINBASE, paper, ENTRY) == 0
    assert [c[:2] for c in paper.sent()] == [("entry", _coid("entry", ENTRY_BAR, venue=COINBASE, pair=COINBASE_PAIR))]
    assert _hold(restored, KRAKEN) is not None


def test_a_paper_arm_on_the_venue_of_a_held_live_arm_is_not_held(tmp_path_factory, monkeypatch):
    # A legacy restore can still contain both modes on the same venue.
    source = _saved_home(
        tmp_path_factory,
        monkeypatch,
        arms=[lambda d: _arm(d, venue=KRAKEN), lambda d: _arm(d, venue=KRAKEN, mode="paper", pair="ETHUSD")],
    )
    restored = _restore(source, tmp_path_factory, monkeypatch)
    live_gate.release_kill(restored)
    _live(restored, monkeypatch, venue=KRAKEN)
    live = _Exchange(pair=KRAKEN_PAIR)
    paper = _Exchange(pair="ETHUSD")
    paper.mode = "paper"

    # A direct mixed tick returns a no-op before any venue evidence or send.
    for adapter in (live, paper):
        assert _tick(restored, KRAKEN, adapter, ENTRY) == 0
        assert adapter.calls == []
        assert _ticks(restored, bar_ts=ENTRY_BAR) == []
        assert _hold(restored, KRAKEN) is not None

    # Exercise each mode separately in the same home with the hold still present.
    config = load_config(restored)
    live_arm, paper_arm = config.armed
    save_config(restored, replace(config, armed=[live_arm]))
    assert _tick(restored, KRAKEN, live, ENTRY) == 0
    assert live.sent() == []
    save_config(restored, replace(load_config(restored), armed=[paper_arm]))
    assert _tick(restored, KRAKEN, paper, ENTRY) == 0
    assert _hold(restored, KRAKEN) is not None

    details = {r["detail"]["pair"]: r["detail"] for r in _ticks(restored, bar_ts=ENTRY_BAR)}
    assert details[KRAKEN_PAIR]["restore_hold"] == "unconfirmed"
    assert "restore_hold" not in details["ETHUSD"]
    assert [c[:2] for c in paper.sent()] == [("entry", _coid("entry", ENTRY_BAR, venue=KRAKEN, pair="ETHUSD"))]


# ---- the workstation ----------------------------------------------------------------------


TEST_PORT = 8080


def _asgi(app, *, method: str, path: str, body: bytes = b"", headers: list[tuple[str, str]] | None = None):
    import asyncio

    sent = {"done": False}
    captured: dict = {"status": 500, "body": b"", "cookies": []}

    async def receive():
        if sent["done"]:
            return {"type": "http.disconnect"}
        sent["done"] = True
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(message):
        if message["type"] == "http.response.start":
            captured["status"] = int(message["status"])
            captured["cookies"] = [
                v.decode("latin-1")
                for k, v in message.get("headers", [])
                if k.decode("latin-1").lower() == "set-cookie"
            ]
        elif message["type"] == "http.response.body":
            captured["body"] = captured["body"] + message.get("body", b"")

    raw = [("Host", f"127.0.0.1:{TEST_PORT}"), *(headers or [])]
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("latin-1"),
        "query_string": b"",
        "server": ("127.0.0.1", 0),
        "client": ("127.0.0.1", 12345),
        "headers": [(k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in raw],
        "root_path": "",
    }
    asyncio.run(app(scope, receive, send))
    return captured["status"], captured["body"], captured["cookies"]


def _session(app) -> list[tuple[str, str]]:
    body = json.dumps({"token": "boot-restored"}).encode("utf-8")
    status, raw, cookies = _asgi(
        app,
        method="POST",
        path="/api/v1/session/bootstrap",
        body=body,
        headers=[("Content-Type", "application/json"), ("Origin", f"http://127.0.0.1:{TEST_PORT}")],
    )
    assert status == 200, raw
    cookie = next(c for c in cookies if c.startswith(f"{SESSION_COOKIE}="))
    return [
        ("Origin", f"http://127.0.0.1:{TEST_PORT}"),
        (CSRF_HEADER, json.loads(raw)["csrf_token"]),
        ("Cookie", cookie.split(";", 1)[0]),
    ]


def _visible_text(node) -> list[str]:
    """Every sentence the read gives the person to show."""
    if isinstance(node, dict):
        out = []
        for key, value in node.items():
            if key in {"message", "summary", "label"} and isinstance(value, str):
                out.append(value)
            else:
                out.extend(_visible_text(value))
        return out
    if isinstance(node, list):
        return [text for item in node for text in _visible_text(item)]
    return []


@VENUES
def test_the_workstation_shows_the_account_beside_the_records_and_confirms_through_the_gates(
    venue, fresh_keyring, tmp_path_factory, monkeypatch
):
    from krellbot import cli
    from krellbot.api.app import create_app

    pair = PAIRS[venue]
    source = _saved_home(
        tmp_path_factory, monkeypatch, arms=[lambda d: _arm(d, venue=venue)], records=[_entry_record(venue=venue)]
    )
    restored = _restore(source, tmp_path_factory, monkeypatch)
    key, secret = (KRAKEN_KEY, KRAKEN_SECRET) if venue == KRAKEN else (COINBASE_KEY, COINBASE_SECRET)
    fresh_keyring.set_password(f"krellbot:{venue}", "key", key)
    fresh_keyring.set_password(f"krellbot:{venue}", "secret", secret)
    transport = _transport(venue, base="5", stop=True, manual_stop=True)
    # The tick's own candle fetch, which the comparison reads too.
    fetched: list[tuple] = []

    def fetch(fetch_venue, fetch_pair, timeframe, _transport):
        fetched.append((fetch_venue, fetch_pair, timeframe))
        return _bars(REENTRY)

    monkeypatch.setattr(cli, "_default_fetch", fetch)
    monkeypatch.setattr(cli, "_default_transport", lambda: None)
    app = create_app(home=restored, port=TEST_PORT, bootstrap_token="boot-restored")
    app.state.krellbot.keys_transport = transport
    read = "/api/v1/operations/restored-home"
    confirm = "/api/v1/operations/restored-home/confirm"

    status, _body, _cookies = _asgi(app, method="GET", path=read)
    assert status == 403, "the read needs a session"
    session = _session(app)
    foreign = [("Origin", "http://evil.example"), *session[1:]]
    status, body, _cookies = _asgi(app, method="GET", path=read, headers=foreign)
    assert status == 403, "a foreign origin is refused"

    status, body, _cookies = _asgi(app, method="GET", path=read, headers=session)
    assert status == 200, body
    payload = json.loads(body)
    [block] = payload["venues"]
    assert block["venue"] == venue
    assert block["account"]["key_source"] == "keychain"
    assert {"asset": BASES[pair], "amount": "5"} in block["account"]["balances"]
    [row] = block["arms"]
    assert (row["pack_id"], row["pair"], row["agrees"]) == (PACK, pair, True)
    assert row["restored"]["position"] == "5"
    assert row["restored"]["stop_qty"] == "5", "the stop cover the restored records need"
    assert row["venue"]["position"] == "5"
    assert [s["qty"] for s in row["venue"]["stops"]] == ["5"]
    assert row["venue"]["other_orders"] == 1
    assert block["can_confirm"] is True
    assert fetched == [(venue, pair, "1h")], "the pair's candles, as the tick reads them"
    texts = _visible_text(payload)
    assert texts and all("_" not in text for text in texts), texts
    assert key not in body.decode("utf-8") and secret not in body.decode("utf-8")

    token = block["confirm_token"]
    request = json.dumps({"venue": venue, "token": token}).encode("utf-8")
    content = [("Content-Type", "application/json")]
    no_csrf = [h for h in session if h[0] != CSRF_HEADER]
    status, _body, _cookies = _asgi(app, method="POST", path=confirm, body=request, headers=[*content, *no_csrf])
    assert status == 403, "confirming needs the CSRF token"
    status, _body, _cookies = _asgi(app, method="POST", path=confirm, body=request, headers=[*content, *foreign])
    assert status == 403, "confirming needs a loopback origin"
    no_cookie = [h for h in session if h[0] != "Cookie"]
    status, _body, _cookies = _asgi(app, method="POST", path=confirm, body=request, headers=[*content, *no_cookie])
    assert status == 403, "confirming needs a session"
    assert _hold(restored, venue) is not None

    status, body, _cookies = _asgi(app, method="POST", path=confirm, body=request, headers=[*content, *session])
    assert status == 200, body
    result = json.loads(body)
    assert result["ok"] is True
    assert "_" not in result["message"]
    assert _hold(restored, venue) is None
    assert [a.entries_paused for a in load_config(restored).armed] == [False]
    assert _sends(venue, transport) == [], "reading and confirming send no order"

    status, body, _cookies = _asgi(app, method="GET", path=read, headers=session)
    assert status == 200
    assert json.loads(body)["venues"] == []


def test_a_confirmation_naming_a_venue_utf8_cannot_spell_is_refused_as_malformed(home):
    from krellbot.api.app import create_app

    restored_home = _restored_home()
    save_config(home, Config(armed=[_arm(home, venue=KRAKEN)]))
    saved = (home / "config.json").read_bytes()
    app = create_app(home=home, port=TEST_PORT, bootstrap_token="boot-restored")
    # JSON can carry a lone surrogate; UTF-8, and so the answer, cannot.
    body = b'{"venue": "\\ud800", "token": "x"}'

    status, raw, _cookies = _asgi(
        app,
        method="POST",
        path="/api/v1/operations/restored-home/confirm",
        body=body,
        headers=[("Content-Type", "application/json"), *_session(app)],
    )

    assert status == 200, raw
    answer = json.loads(raw)
    assert (answer["code"], answer["ok"], answer["effect"]) == (restored_home.CODE_BAD_INPUT, False, "refused")
    assert answer["message"] == "The confirmation is not well formed. Nothing changed."
    confirmed = restored_home.confirm(
        home, venue="\ud800", token="x", venue_obj=_Exchange(pair=KRAKEN_PAIR), reader=None
    )
    assert confirmed.code == restored_home.CODE_BAD_INPUT
    assert (home / "config.json").read_bytes() == saved


def test_release_cannot_overtake_restore_holds(home, monkeypatch):
    save_config(home, Config(armed=[_arm(home, venue=KRAKEN)]))
    before = live_gate.freeze_state(home)
    lock = live_gate.home_file_lock
    record = live_gate._record_restore_holds
    monkeypatch.setattr(live_gate, "home_file_lock", lambda path, name: lock(path, name, timeout=0))

    def during_restore(path, *, now):
        assert live_gate.restore_fence_path(path).exists()
        with pytest.raises(live_gate.EntryFrozen, match="freeze_lock_busy"):
            live_gate.release_kill(path)
        assert live_gate.freeze_state(path).engaged
        assert live_gate.restore_fence_path(path).exists()
        record(path, now=now)

    monkeypatch.setattr(live_gate, "_record_restore_holds", during_restore)
    live_gate.engage_restore_fence(home, now=NOW)
    held = _hold(home, KRAKEN)
    assert held is not None
    live_gate.release_kill(home)
    assert _hold(home, KRAKEN) == held
    assert live_gate.freeze_state(home) == live_gate.FreezeState(before.generation + 2, False)
