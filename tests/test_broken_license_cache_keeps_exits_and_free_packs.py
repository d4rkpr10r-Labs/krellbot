"""A broken license cache reads as no license and never stops exits.

The tick reads ``catalog/license-cache.json`` once, before any venue call,
for one decision: whether packs from the paid catalogue may open new
positions. When that file cannot be read as a license cache, the tick reads
it as no license at all:

* a paid catalogue pack opens no new position;
* a free starter (saved as your own copy) and a community pack enter as they
  do with no license;
* exits and protective-stop repair run for every arm, the paid pack's
  included;
* the tick completes and journals what it did.

"Cannot be read" covers every shape in ``BROKEN``: bytes that are not UTF-8,
not JSON or JSON this parser cannot hold, JSON that is not an object, an
object with a missing or wrong-typed field, a directory, a file that cannot
be opened, and grace dates that are infinite, not a number, negative, a
string, or absurdly large. Each runs through the tick on paper and live side
by side, and each tick is compared with the same tick when no cache exists:
a broken cache grants no more than an absent one, and no less. A valid cache
answers exactly as before. Operations names the broken file while it is
broken, never for an absent or valid cache, and the file is never deleted,
moved or rewritten.

Fake venues, an isolated ``KRELLBOT_HOME``, and the release gate patched
in-process (``live_capable_release``); ``PAPER_ONLY_RELEASE`` stays True in
source. No network, keys, signing or license server. The candles are
fixtures, not market data, and nothing here describes performance.
"""

from __future__ import annotations

import builtins
import errno
import json
import os
import stat
from decimal import Decimal
from pathlib import Path

import pytest

from krellbot import catalog as kb_catalog
from krellbot import journal as kb_journal
from krellbot import license as kb_license
from krellbot import run
from krellbot.application import alerts, live_gate
from krellbot.application import entitlements as kb_entitlements
from krellbot.config import ArmedPack, Config, save_config
from krellbot.pack.model import Candle
from krellbot.venues.base import UNKNOWN_OUTCOME, Balance, KeyPerms, OpenOrder, OrderOutcome, OrderRef, PairRules, Truth
from tests.test_community_pack_paper_arm import _auth, _bootstrap, _get
from tests.test_ns06_api import _build_app

pytestmark = pytest.mark.usefixtures("live_capable_release")

VENUE = "kraken"
NOW = 1_800_000_000
H = 3_600_000
PAST = 1
FAR = 10**12
# The last second a JavaScript ``Date`` holds (275760-09-13): the latest grace
# date the workstation can show.
LAST_DATE = 8_640_000_000_000
OWNED = Decimal(5)
ENTRY_STOP = Decimal(6)
CACHE_FILE = "catalog/license-cache.json"
ALERT_KIND = "license_cache_broken"

# The pack enters when close crosses above sma2 and exits when it crosses below.
ENTRY = ("10", "10", "12")  # entry signal on bar 2
HOLD = (*ENTRY, "13")  # bar 3 neither enters nor exits
EXIT = (*HOLD, "10")  # exit signal on bar 4
ENTRY_BAR = 2 * H
PHASES = {"entry": ENTRY, "hold": HOLD, "exit": EXIT}

# One arm of each kind on one venue, each on its own pair: (where the pack is
# installed, pack id, pair). A free starter runs as the copy you saved.
ARMS = (
    ("catalog", "paid-sma", "SUIUSD"),
    ("own", "starter-sma", "ADAUSD"),
    ("community", "community-sma", "DOTUSD"),
)
PAID, STARTER, COMMUNITY = (pack_id for _where, pack_id, _pair in ARMS)
PAIR_OF = {pack_id: pair for _where, pack_id, pair in ARMS}
FREE = (STARTER, COMMUNITY)

MODES = pytest.mark.parametrize("mode", ["paper", "live"])

ACTIVE = {"status": "active", "period_end": PAST, "grace_until": FAR}
_DROP = object()


def _json(value: object) -> bytes:
    return json.dumps(value).encode("utf-8")


def _active(**fields: object) -> bytes:
    """An active license cache with ``fields`` replaced (``_DROP`` removes one)."""
    cache = {**ACTIVE, **fields}
    return _json({key: value for key, value in cache.items() if value is not _DROP})


def _active_raw(grace_until: bytes) -> bytes:
    """An active license cache whose ``grace_until`` is written as ``grace_until``."""
    return b'{"status": "active", "period_end": 1, "grace_until": ' + grace_until + b"}"


DIRECTORY = "directory"
UNREADABLE = "unreadable"

# Every broken shape: the file's bytes, or how the path is broken.
BROKEN: dict[str, bytes | str] = {
    # Bytes that are not UTF-8 JSON, or JSON this parser cannot hold.
    "not_utf8": b"\xff\xfe\x00not utf-8",
    "not_json": b'{"status": "active", "period_end": 1, "grace_until": ',
    "empty": b"",
    "integer_too_long_to_parse": _active_raw(b"1" + b"0" * 5000),
    "nested_too_deep_to_parse": _active_raw(b"[" * 100_000 + b"]" * 100_000),
    # JSON of the wrong type.
    "array": _json([ACTIVE]),
    "string": _json("active"),
    "null": b"null",
    # An object with a missing or wrong-typed field.
    "empty_object": b"{}",
    "status_missing": _active(status=_DROP),
    "status_list": _active(status=["active"]),
    "status_object": _active(status={"active": True}),
    "status_number": _active(status=1),
    "status_empty": _active(status=""),
    "period_end_missing": _active(period_end=_DROP),
    "period_end_string": _active(period_end="1"),
    "grace_missing": _active(grace_until=_DROP),
    # A cache that claims "active" with a grace date that is not a whole
    # number of seconds from 0 to the last date the workstation can show.
    "grace_infinity": _active_raw(b"Infinity"),
    "grace_minus_infinity": _active_raw(b"-Infinity"),
    "grace_nan": _active_raw(b"NaN"),
    "grace_overflowing_float": _active_raw(b"1e400"),
    "grace_negative": _active(grace_until=-1),
    "grace_string": _active(grace_until=str(FAR)),
    "grace_float": _active(grace_until=float(FAR)),
    "grace_boolean": _active(grace_until=True),
    "grace_null": _active(grace_until=None),
    "grace_absurdly_large": _active(grace_until=10**30),
    "grace_after_the_last_date": _active(grace_until=LAST_DATE + 1),
    # The path is not a file the tick can read.
    "directory": DIRECTORY,
    "unreadable": UNREADABLE,
}
SHAPES = pytest.mark.parametrize("shape", sorted(BROKEN))

# Valid caches, each with the answer the gate gave before broken caches were
# handled: whether packs from the paid catalogue may open positions at NOW.
VALID: dict[str, tuple[dict | None, bool]] = {
    "absent": (None, False),
    "active": (ACTIVE, True),
    "active_at_grace_date": ({"status": "active", "period_end": PAST, "grace_until": NOW}, True),
    "active_after_grace": ({"status": "active", "period_end": PAST, "grace_until": NOW - 1}, False),
    "past_due_in_grace": ({"status": "past_due", "period_end": PAST, "grace_until": FAR}, True),
    "past_due_after_grace": ({"status": "past_due", "period_end": PAST, "grace_until": PAST}, False),
    "lapsed": ({"status": "lapsed", "period_end": PAST, "grace_until": FAR}, False),
    "dead": ({"status": "dead", "period_end": PAST, "grace_until": FAR}, False),
    "revoked": ({"status": "revoked", "period_end": PAST, "grace_until": FAR}, False),
    "unknown_status": ({"status": "cancelled", "period_end": PAST, "grace_until": FAR}, False),
    "epoch_dates": ({"status": "active", "period_end": 0, "grace_until": 0}, False),
    "grace_at_the_last_date": ({"status": "active", "period_end": PAST, "grace_until": LAST_DATE}, True),
    "extra_field": ({**ACTIVE, "plan": "maintained"}, True),
}


# ----------------------------------------------------------------- helpers


def _candle(i: int, close: str) -> Candle:
    c = Decimal(close)
    return Candle(ts_ms=i * H, open=c, high=c + 1, low=c - 1, close=c, volume=Decimal(100))


def _bars(closes: tuple[str, ...]) -> list[Candle]:
    return [_candle(i, close) for i, close in enumerate(closes)]


def _pack(pack_id: str, pair: str) -> dict:
    return {
        "schema_version": 1,
        "id": pack_id,
        "version": "1.0.0",
        "label": "SMA cross",
        "author": "krellbot tests",
        "timeframe": "1h",
        "indicators": {"sma2": {"fn": "sma", "src": "close", "len": 2}},
        "entry": ["close", "crosses_above", "sma2"],
        "exit": ["close", "crosses_below", "sma2"],
        "risk": {"max_account_pct": 30, "stop": {"type": "pct", "pct": 50}},
        "markets": [{"venue": VENUE, "pair": pair}],
    }


def _arm_all(home: Path, *, mode: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Arm a paid catalogue pack, a free starter and a community pack in ``mode``."""
    armed = []
    for where, pack_id, pair in ARMS:
        root = home / "packs" if where == "own" else home / "packs" / where
        root.mkdir(parents=True, exist_ok=True)
        path = root / f"{pack_id}.json"
        path.write_text(json.dumps(_pack(pack_id, pair)), encoding="utf-8")
        armed.append(
            ArmedPack(
                pack_path=str(path),
                pack_sha256="0" * 64,
                pack_id=pack_id,
                pack_version="1.0.0",
                venue=VENUE,
                pair=pair,
                cap=Decimal(30),
                stop=Decimal(5),
                mode=mode,
                starting_cash=Decimal(1000) if mode == "paper" else None,
                # As the workstation's arm decides it: by where the pack lives.
                requires_license=kb_catalog.requires_license_for(path, home),
                armed_at_ts=1,
            )
        )
    assert [a.requires_license for a in armed] == [True, False, False]
    save_config(home, Config(armed=armed))
    if mode == "live":
        monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "1")
        grant = {
            "schema_version": "1",
            "granted_by": "operator",
            "expires_at": 4_102_444_800,
            "grants": [{"venue": VENUE, "pair": pair} for _where, _pack_id, pair in ARMS],
        }
        live_gate.auth_path(home).write_text(json.dumps(grant, sort_keys=True), encoding="utf-8")


def _seed_owned(home: Path, *, mode: str) -> None:
    """Each arm's entry on ENTRY_BAR, journaled as the engine journals it."""
    for _where, pack_id, pair in ARMS:
        coid = run.coid_for(
            pack_id=pack_id, pack_version="1.0.0", venue=VENUE, pair=pair, bar_ts=ENTRY_BAR, intent="entry"
        )
        kb_journal.append(
            {
                "ts": 1,
                "kind": "tick",
                "venue": VENUE,
                "pack": pack_id,
                "bar_ts": ENTRY_BAR,
                "detail": {
                    "pair": pair,
                    "mode": mode,
                    "reason": "entry",
                    "entry_qty": str(OWNED),
                    "exit_qty": "0",
                    "stop_qty": "0",
                    "entry_coid": coid,
                },
            }
        )


class _Venue:
    """In-memory venue that records every call a tick makes on it.

    ``held`` maps a pair to the base the account holds for it, and ``stops`` a
    pair to the sell stop resting for it. Nothing moves between calls: a test
    reads what one tick sent.
    """

    SENDS = frozenset({"entry", "exit", "stop", "cancel_stops", "raise_stop"})

    def __init__(self, *, held: dict[str, Decimal] | None = None, stops: dict[str, Decimal] | None = None) -> None:
        self.held = dict(held or {})
        self.stops = dict(stops or {})
        self.calls: list[tuple] = []

    def sent(self, pair: str) -> list[tuple]:
        """What the tick sent or changed at the venue for ``pair``, without the pair."""
        return [(c[0], *c[2:]) for c in self.calls if c[0] in self.SENDS and c[1] == pair]

    def rules(self, pair: str) -> PairRules:
        self.calls.append(("rules", pair))
        return PairRules(ordermin=Decimal("0.01"), costmin=Decimal("0.5"), lot_decimals=8, price_decimals=5)

    def snapshot(self) -> Truth:
        self.calls.append(("snapshot",))
        balances = [Balance(asset="USD", free=Decimal(1000))]
        balances += [Balance(asset=pair.removesuffix("USD"), free=qty) for pair, qty in self.held.items()]
        orders = [
            OpenOrder(id=f"O{pair}", coid=f"stop-{pair}", pair=pair, side="sell", qty=self.held[pair], stop_price=price)
            for pair, price in self.stops.items()
        ]
        return Truth(balances=balances, open_orders=orders, recent_fills=[])

    def place_entry_with_stop(self, coid: str, qty: Decimal, stop: Decimal, *, pair: str) -> OrderRef:
        self.calls.append(("entry", pair, coid, qty, stop))
        return OrderRef(id=coid, coid=coid, pair=pair, side="buy", qty=qty, filled_qty=qty, stop_price=stop)

    def place_exit(self, coid: str, qty: Decimal, *, pair: str) -> OrderRef:
        self.calls.append(("exit", pair, coid, qty))
        return OrderRef(id=coid, coid=coid, pair=pair, side="sell", qty=qty, filled_qty=qty)

    def place_stop(self, coid: str, qty: Decimal, stop: Decimal, *, pair: str) -> OrderRef:
        self.calls.append(("stop", pair, coid, qty, stop))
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
        return UNKNOWN_OUTCOME

    def check_key(self) -> KeyPerms:
        self.calls.append(("check_key",))
        return KeyPerms(can_trade=True, can_withdraw=False)


def _deny_reads(path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Refuse to open ``path`` for anyone, as the file system does for a mode-0 file.

    The file is also made mode 0. Root still opens such a file, so opening it
    through ``pathlib`` or ``open`` is refused here as the kernel refuses
    everyone else.
    """
    path.chmod(0)
    denied = os.path.abspath(path)
    real_path_open = Path.open
    real_open = builtins.open

    def refuse(target: object) -> None:
        if isinstance(target, (str, os.PathLike)) and os.path.abspath(os.fspath(target)) == denied:
            raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), os.fspath(target))

    def path_open(self, *args, **kwargs):
        refuse(self)
        return real_path_open(self, *args, **kwargs)

    def builtin_open(file, *args, **kwargs):
        refuse(file)
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(Path, "open", path_open)
    monkeypatch.setattr(builtins, "open", builtin_open)


def _break(home: Path, shape: str, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Leave the license cache in ``shape`` and return its path."""
    path = kb_license.cache_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = BROKEN[shape]
    if raw == DIRECTORY:
        path.mkdir()
    elif raw == UNREADABLE:
        # An active license that nobody can read.
        path.write_bytes(_json(ACTIVE))
        _deny_reads(path, monkeypatch)
    else:
        assert isinstance(raw, bytes)
        path.write_bytes(raw)
    return path


def _write_valid(home: Path, cache: dict | None) -> None:
    path = kb_license.cache_path(home)
    if cache is None:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_json(cache))


def _fingerprint(path: Path) -> tuple:
    """What the file system holds at ``path``: its type, identity, size, times, mode and bytes."""
    st = os.lstat(path)
    content = None
    if stat.S_ISREG(st.st_mode) and st.st_mode & 0o444:
        fd = os.open(path, os.O_RDONLY)
        try:
            content = os.read(fd, st.st_size + 1)
        finally:
            os.close(fd)
    return (stat.S_IFMT(st.st_mode), st.st_ino, st.st_size, st.st_mtime_ns, stat.S_IMODE(st.st_mode), content)


def _ticks(home: Path) -> list[tuple]:
    """Every tick record this home journaled: (pack, bar, detail)."""
    return [
        (r["pack"], r["bar_ts"], r["detail"])
        for r in kb_journal.read_records_lenient(home)
        if r.get("kind") == "tick" and r.get("ts") != 1
    ]


def _detail(home: Path, pack_id: str) -> dict:
    [detail] = [detail for pack, _bar, detail in _ticks(home) if pack == pack_id]
    return detail


def _run_phase(
    home: Path,
    *,
    mode: str,
    phase: str,
    shape: str | None,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[_Venue, list[tuple]]:
    """One tick of ``phase`` in a fresh ``home``, the license cache broken as ``shape`` (None: no cache).

    ``entry``: every arm is flat on an entry signal. ``hold``: every arm owns
    OWNED and no stop rests for it, on a bar with no signal. ``exit``: every
    arm owns OWNED under its resting stop, on an exit signal.
    """
    home.mkdir(parents=True)
    monkeypatch.setenv("KRELLBOT_HOME", str(home))
    _arm_all(home, mode=mode, monkeypatch=monkeypatch)
    if phase == "entry":
        venue = _Venue()
    else:
        _seed_owned(home, mode=mode)
        held = {pair: OWNED for _where, _pack_id, pair in ARMS}
        venue = _Venue(held=held, stops={pair: ENTRY_STOP for pair in held} if phase == "exit" else None)
    path = None if shape is None else _break(home, shape, monkeypatch)
    before = None if path is None else _fingerprint(path)
    closes = PHASES[phase]

    rc = run.tick(venue=VENUE, venue_obj=venue, reader=lambda _v, _p: _bars(closes), clock=lambda: NOW, home=home)

    # The tick completed, journaled each arm on this bar, and left the cache as it was.
    assert rc == 0
    assert sorted(pack for pack, bar, _detail in _ticks(home) if bar == (len(closes) - 1) * H) == sorted(PAIR_OF)
    if path is not None:
        assert _fingerprint(path) == before
    return venue, _ticks(home)


def _broken_against_absent(home: Path, *, mode: str, phase: str, shape: str, monkeypatch) -> tuple[_Venue, Path]:
    """Run ``phase`` with the cache broken as ``shape`` and with no cache; both ticks must match."""
    absent_venue, absent_ticks = _run_phase(
        home / "absent", mode=mode, phase=phase, shape=None, monkeypatch=monkeypatch
    )
    broken_home = home / "broken"
    venue, ticks = _run_phase(broken_home, mode=mode, phase=phase, shape=shape, monkeypatch=monkeypatch)
    # Read as no license: the same venue calls and the same journal, field for field.
    assert venue.calls == absent_venue.calls
    assert ticks == absent_ticks
    return venue, broken_home


def _operations_alerts(home: Path) -> list[dict]:
    app = _build_app(home)
    status, body = _get(app, "/api/v1/operations", headers=_auth(*_bootstrap(app)))
    assert status == 200, body
    return [a for a in json.loads(body)["alerts"] if a["kind"] == ALERT_KIND]


def _cache_alerts(home: Path, *, now: int = NOW) -> list[alerts.Alert]:
    return [a for a in alerts.collect(home, now=now) if a.kind == ALERT_KIND]


# ------------------------------------------------- the tick, paper and live


@MODES
@SHAPES
def test_broken_cache_holds_paid_entries_and_lets_free_packs_enter(mode, shape, home, monkeypatch):
    venue, broken_home = _broken_against_absent(home, mode=mode, phase="entry", shape=shape, monkeypatch=monkeypatch)

    # The paid pack signalled an entry and opened nothing.
    paid = _detail(broken_home, PAID)
    assert paid["reason"] == "entry"
    assert paid["entries_blocked"] is True
    assert Decimal(paid["entry_qty"]) == 0
    assert venue.sent(PAIR_OF[PAID]) == []
    # The free starter and the community pack entered, as with no license.
    for pack_id in FREE:
        detail = _detail(broken_home, pack_id)
        assert detail["entries_blocked"] is False, pack_id
        assert Decimal(detail["entry_qty"]) > 0, pack_id
        assert [call[0] for call in venue.sent(PAIR_OF[pack_id])] == ["entry"], pack_id


@MODES
@SHAPES
def test_broken_cache_keeps_stop_repair_for_every_arm(mode, shape, home, monkeypatch):
    venue, broken_home = _broken_against_absent(home, mode=mode, phase="hold", shape=shape, monkeypatch=monkeypatch)

    for pack_id, pair in PAIR_OF.items():
        [(kind, _coid, qty, price)] = venue.sent(pair)
        assert (kind, qty) == ("stop", OWNED), pack_id
        assert price > 0, pack_id
        assert _detail(broken_home, pack_id)["ensure_stop_failed"] is False, pack_id
    assert _detail(broken_home, PAID)["entries_blocked"] is True


@MODES
@SHAPES
def test_broken_cache_keeps_exits_for_every_arm(mode, shape, home, monkeypatch):
    venue, broken_home = _broken_against_absent(home, mode=mode, phase="exit", shape=shape, monkeypatch=monkeypatch)

    for pack_id, pair in PAIR_OF.items():
        sent = venue.sent(pair)
        assert ("cancel_stops",) in sent, pack_id
        assert [call[0::2] for call in sent if call[0] == "exit"] == [("exit", OWNED)], pack_id
        assert _detail(broken_home, pack_id)["reason"] == "exit", pack_id
    assert _detail(broken_home, PAID)["entries_blocked"] is True


@MODES
@pytest.mark.parametrize("state", sorted(VALID))
def test_valid_cache_decides_paid_entries_as_before(mode, state, home, monkeypatch):
    cache, allowed = VALID[state]
    _arm_all(home, mode=mode, monkeypatch=monkeypatch)
    _write_valid(home, cache)
    venue = _Venue()

    rc = run.tick(venue=VENUE, venue_obj=venue, reader=lambda _v, _p: _bars(ENTRY), clock=lambda: NOW, home=home)

    assert rc == 0
    paid = _detail(home, PAID)
    assert paid["entries_blocked"] is (not allowed)
    assert [call[0] for call in venue.sent(PAIR_OF[PAID])] == (["entry"] if allowed else [])
    for pack_id in FREE:
        assert [call[0] for call in venue.sent(PAIR_OF[pack_id])] == ["entry"], pack_id


# ------------------------------------------------------- the gate and views


@SHAPES
def test_broken_cache_never_reads_as_a_license(shape, home, monkeypatch):
    _break(home, shape, monkeypatch)

    for now in (0, PAST, NOW, FAR, LAST_DATE, 10**30):
        gate = kb_entitlements.entry_gate(home, now=now)
        assert gate.blocks_entries(True) is True, now
        assert gate.blocks_entries(False) is False, now
        snap = kb_entitlements.snapshot(home, now=now)
        assert snap.license.paid_catalogue_entries_allowed is False, now
        # Settings shows no license it cannot read: no status the gate would honour, and no dates.
        assert snap.license.status in {"missing", "other"}, snap.license
        assert (snap.license.period_end, snap.license.grace_until) == (None, None)
    cache = kb_license.read_cache(home)
    assert cache is None or kb_license.entries_allowed(cache, now=NOW) is False


@pytest.mark.parametrize("state", sorted(VALID))
def test_valid_cache_reads_as_before(state, home):
    cache, allowed = VALID[state]
    _write_valid(home, cache)

    assert kb_license.read_cache(home) == cache
    assert kb_license.entries_allowed(kb_license.read_cache(home), now=NOW) is allowed
    assert kb_entitlements.entry_gate(home, now=NOW).blocks_entries(True) is (not allowed)
    license_state = kb_entitlements.snapshot(home, now=NOW).license
    assert license_state.paid_catalogue_entries_allowed is allowed
    if cache is None:
        assert (license_state.status, license_state.period_end, license_state.grace_until) == ("missing", None, None)
    else:
        known = cache["status"] in kb_entitlements.LICENSE_STATUSES
        assert license_state.status == (cache["status"] if known else "other")
        assert (license_state.period_end, license_state.grace_until) == (cache["period_end"], cache["grace_until"])


# ------------------------------------------------------- the Operations alert


@SHAPES
def test_operations_alert_names_the_broken_cache_file(shape, home, monkeypatch):
    path = _break(home, shape, monkeypatch)
    before = _fingerprint(path)

    [alert] = _operations_alerts(home)

    assert alert["code"] == CACHE_FILE
    assert (alert["severity"], alert["venue"], alert["pair"], alert["acknowledged"]) == ("warning", None, None, False)
    assert _fingerprint(path) == before


@pytest.mark.parametrize("state", sorted(VALID))
def test_no_alert_for_an_absent_or_valid_cache(state, home):
    _write_valid(home, VALID[state][0])

    assert _operations_alerts(home) == []
    assert _cache_alerts(home) == []


def test_alert_clears_once_the_cache_reads_again(home, monkeypatch):
    _break(home, "not_json", monkeypatch)
    assert [a.code for a in _cache_alerts(home)] == [CACHE_FILE]

    kb_license.write_cache(home, **ACTIVE)
    assert _cache_alerts(home) == []

    kb_license.cache_path(home).unlink()
    assert _cache_alerts(home) == []

    kb_license.cache_path(home).mkdir()
    assert [a.code for a in _cache_alerts(home)] == [CACHE_FILE]

    kb_license.cache_path(home).rmdir()
    assert _cache_alerts(home) == []


def test_acknowledged_alert_returns_when_the_file_is_broken_again(home, monkeypatch):
    path = _break(home, "not_utf8", monkeypatch)
    os.utime(path, (NOW - 100, NOW - 100))
    [alert] = _cache_alerts(home)
    assert (alert.first_ts, alert.last_ts) == (NOW - 100, NOW - 100)

    alerts.acknowledge(home, alert.id, now=NOW)
    [held] = _cache_alerts(home, now=NOW + 60)
    assert (held.id, held.acknowledged) == (alert.id, True)

    # Broken again by a later write: a new occurrence.
    path.write_bytes(BROKEN["grace_infinity"])
    os.utime(path, (NOW + 30, NOW + 30))
    [again] = _cache_alerts(home, now=NOW + 60)
    assert (again.id, again.acknowledged, again.first_ts) == (alert.id, False, NOW + 30)
