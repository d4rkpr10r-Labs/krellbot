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
the same form, an unreadable record holds every live arm, and restoring again
holds again. Unknown outcomes in a restored outbox are reconciled from the
venue's record and never sent again. Nothing touches an order Krellbot did
not place.

Venue reads come from fake transports behind the real Kraken and Coinbase
adapters, and from in-memory venues for the multi-tick runs.
``PAPER_ONLY_RELEASE`` stays True in source; the live release is simulated
in-process (``live_capable_release``).
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest
from fakes.fake_coinbase import FakeCoinbaseTransport, order_record
from fakes.fake_kraken import FakeKrakenTransport, order_info
from fakes.live_grant import write_grant

import krellbot
from krellbot import journal as kb_journal
from krellbot import run
from krellbot.api.app import CSRF_HEADER, SESSION_COOKIE
from krellbot.application import alerts as alerts_app
from krellbot.application import live_gate
from krellbot.config import ArmedPack, Config, load_config, save_config
from krellbot.pack.model import Candle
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
TRADE_ONLY = {"permissions": ["query-funds", "query-open-trades", "modify-trades", "close-trades"]}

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
    assert _tick(restored, COINBASE, paper, ENTRY) == 0
    assert [c[:2] for c in paper.sent()] == [("entry", _coid("entry", ENTRY_BAR, venue=COINBASE, pair=COINBASE_PAIR))]
    assert _hold(restored, KRAKEN) is not None


def test_a_paper_arm_on_the_venue_of_a_held_live_arm_is_not_held(tmp_path_factory, monkeypatch):
    # The scheduler never ticks paper and live arms of one venue together;
    # the tick itself still keeps the hold to the live arm.
    source = _saved_home(
        tmp_path_factory,
        monkeypatch,
        arms=[lambda d: _arm(d, venue=KRAKEN), lambda d: _arm(d, venue=KRAKEN, mode="paper", pair="ETHUSD")],
    )
    restored = _restore(source, tmp_path_factory, monkeypatch)
    live_gate.release_kill(restored)
    _live(restored, monkeypatch, venue=KRAKEN)
    venue = _Exchange(pair=KRAKEN_PAIR)

    assert _tick(restored, KRAKEN, venue, ENTRY) == 0

    details = {r["detail"]["pair"]: r["detail"] for r in _ticks(restored, bar_ts=ENTRY_BAR)}
    assert details[KRAKEN_PAIR]["restore_hold"] == "unconfirmed"
    assert "restore_hold" not in details["ETHUSD"]
    assert [c[:2] for c in venue.sent()] == [("entry", _coid("entry", ENTRY_BAR, venue=KRAKEN, pair="ETHUSD"))]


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
