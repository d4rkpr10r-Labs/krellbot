"""A broken license cache reads as no license and never stops exits.

The tick reads ``catalog/license-cache.json`` once, before any venue call,
for one decision: whether packs from the paid catalogue may open new
positions. They may only while the status is ``active`` or ``past_due`` and
the clock is not past ``grace_until``.

A broken cache file is one the gate cannot read as a cache at all
(``BROKEN``): bytes that are not UTF-8 JSON or that the parser cannot hold, a
file larger than the gate reads, JSON that is not an object, an object
without a whole-number grace date, and a path that is not a regular file or
cannot be opened. The tick reads it as no license:

* a paid catalogue pack opens no new position;
* a free starter (saved as your own copy) and a community pack enter as they
  do with no license;
* exits and protective-stop repair run for every arm, the paid pack's
  included;
* the tick completes and journals what it did.

Each broken shape runs through the tick on paper and live side by side, and
each tick is compared with the same tick when no cache exists: a broken
cache grants no more than an absent one, and no less. The gate checks types
only: a status of any type and dates of any size are not broken (``VALID``),
every cache ``refresh`` writes reads as the gate read it before, and
Settings is never given a date it cannot print. Operations names the broken
file while it is broken, never for an absent or valid cache, and the file is
never deleted, moved or rewritten. Diagnostics never open it.

Fake venues, an isolated ``KRELLBOT_HOME``, a throwaway signing key, and the
release gate patched in-process (``live_capable_release``);
``PAPER_ONLY_RELEASE`` stays True in source. No network, real keys or
license server. The candles are fixtures, not market data, and nothing here
describes performance.
"""

from __future__ import annotations

import base64
import builtins
import contextlib
import errno
import io
import json
import os
import stat
import threading
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from krellbot import catalog as kb_catalog
from krellbot import journal as kb_journal
from krellbot import license as kb_license
from krellbot import notifications as kb_notifications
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
# The dates Settings can print, in epoch seconds: 0001-01-01 00:00:00 to
# 9999-12-31 23:59:59 UTC. Past the last, the card's date line printed
# "+033658-09 27T01 UTC" for FAR, and threw for anything after 8.64e12.
FIRST_PRINTABLE = -62_135_596_800
LAST_PRINTABLE = 253_402_300_799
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

# ``os.open`` as the file system gives it, before any test refuses a path.
_REAL_OS_OPEN = os.open


def _json(value: object) -> bytes:
    return json.dumps(value).encode("utf-8")


def _cache(**fields: object) -> dict:
    """An active license cache with ``fields`` replaced (``_DROP`` removes one)."""
    cache = {**ACTIVE, **fields}
    return {key: value for key, value in cache.items() if value is not _DROP}


def _active(**fields: object) -> bytes:
    return _json(_cache(**fields))


def _active_raw(grace_until: bytes) -> bytes:
    """An active license cache whose ``grace_until`` is written as ``grace_until``."""
    return b'{"status": "active", "period_end": 1, "grace_until": ' + grace_until + b"}"


DIRECTORY = "directory"
FIFO = "fifo"
UNREADABLE = "unreadable"

# Every broken shape: the file's bytes, or how the path is broken.
BROKEN: dict[str, bytes | str] = {
    # Bytes that are not UTF-8 JSON, or JSON this parser cannot hold.
    "not_utf8": b"\xff\xfe\x00not utf-8",
    "not_json": b'{"status": "active", "period_end": 1, "grace_until": ',
    "empty": b"",
    "integer_too_long_to_parse": _active_raw(b"1" + b"0" * 5000),
    "nested_too_deep_to_parse": _active_raw(b"[" * 30_000 + b"]" * 30_000),
    # A valid active cache padded past the most the gate reads.
    "larger_than_the_gate_reads": _active() + b" " * kb_license.CACHE_MAX_BYTES,
    # JSON of the wrong type.
    "array": _json([ACTIVE]),
    "string": _json("active"),
    "null": b"null",
    # An object without a whole-number grace date.
    "empty_object": b"{}",
    "grace_missing": _active(grace_until=_DROP),
    "grace_infinity": _active_raw(b"Infinity"),
    "grace_minus_infinity": _active_raw(b"-Infinity"),
    "grace_nan": _active_raw(b"NaN"),
    "grace_overflowing_float": _active_raw(b"1e400"),
    "grace_string": _active(grace_until=str(FAR)),
    "grace_float": _active(grace_until=float(FAR)),
    "grace_boolean": _active(grace_until=True),
    "grace_null": _active(grace_until=None),
    "grace_list": _active(grace_until=[FAR]),
    "grace_object": _active(grace_until={"seconds": FAR}),
    # The path is not a regular file the tick can read.
    "directory": DIRECTORY,
    "fifo": FIFO,
    "unreadable": UNREADABLE,
}
SHAPES = pytest.mark.parametrize("shape", sorted(BROKEN))

# Caches that are not broken, each with the answer the gate gave before
# broken caches were handled (``_main_rule``) for paid catalogue entries at
# NOW. The gate still gives it.
VALID: dict[str, tuple[dict | None, bool]] = {
    "absent": (None, False),
    "active": (ACTIVE, True),
    "active_at_grace_date": (_cache(grace_until=NOW), True),
    "active_after_grace": (_cache(grace_until=NOW - 1), False),
    "past_due_in_grace": (_cache(status="past_due"), True),
    "past_due_after_grace": (_cache(status="past_due", grace_until=PAST), False),
    "lapsed": (_cache(status="lapsed"), False),
    "dead": (_cache(status="dead"), False),
    "revoked": (_cache(status="revoked"), False),
    "unknown_status": (_cache(status="cancelled"), False),
    "epoch_dates": (_cache(period_end=0, grace_until=0), False),
    "extra_field": ({**ACTIVE, "plan": "maintained"}, True),
    # Any other status, of any type, is no license.
    "status_missing": (_cache(status=_DROP), False),
    "status_null": (_cache(status=None), False),
    "status_empty": (_cache(status=""), False),
    "status_number": (_cache(status=5), False),
    "status_boolean": (_cache(status=True), False),
    "status_list": (_cache(status=["active"]), False),
    "status_object": (_cache(status={"active": True}), False),
    # ``period_end`` decides nothing.
    "period_end_missing": (_cache(period_end=_DROP), True),
    "period_end_string": (_cache(period_end="1"), True),
    "period_end_negative": (_cache(period_end=-1), True),
    # A whole-number grace date of any size or sign.
    "grace_negative": (_cache(grace_until=-1), False),
    "grace_last_printable_date": (_cache(grace_until=LAST_PRINTABLE), True),
    "grace_after_the_last_printable_date": (_cache(grace_until=LAST_PRINTABLE + 1), True),
    "grace_after_the_last_javascript_date": (_cache(grace_until=8_640_000_000_001), True),
    "grace_largest_exact_double": (_cache(grace_until=2**53 - 1), True),
    "grace_largest_signed_64_bit": (_cache(grace_until=2**63 - 1), True),
    "grace_beyond_any_date": (_cache(grace_until=10**30), True),
}

# Signed payloads ``refresh`` accepts, as a license server could send them.
# ``refresh`` writes the status as it came and ``int`` of both dates.
SIGNED: dict[str, str] = {
    "ordinary": json.dumps({"status": "active", "period_end": NOW, "grace_until": NOW + 86_400}),
    "grace_after_the_last_javascript_date": (
        '{"grace_until":9007199254740991,"period_end":1800000000,"status":"active"}'
    ),
    "grace_ten_trillion": json.dumps({"status": "active", "period_end": NOW, "grace_until": 10**13}),
    "grace_largest_signed_64_bit": json.dumps({"status": "active", "period_end": NOW, "grace_until": 2**63 - 1}),
    "grace_never_expires": json.dumps({"status": "active", "period_end": NOW, "grace_until": 10**30}),
    # The longest integers Python parses (4,300 digits): the largest cache
    # ``refresh`` writes for a status that allows entries.
    "longest_dates_python_parses": (
        '{"grace_until":' + "9" * 4300 + ',"period_end":-' + "9" * 4300 + ',"status":"past_due"}'
    ),
    "period_end_negative": json.dumps({"status": "active", "period_end": -1, "grace_until": FAR}),
    "grace_negative": json.dumps({"status": "active", "period_end": NOW, "grace_until": -1}),
    "past_due_at_the_grace_date": json.dumps({"status": "past_due", "period_end": NOW, "grace_until": NOW}),
    "past_due_after_grace": json.dumps({"status": "past_due", "period_end": NOW, "grace_until": NOW - 1}),
    "dates_as_floats": '{"grace_until":1900000000.9,"period_end":1.8e9,"status":"active"}',
    "grace_largest_float": '{"grace_until":1.7976931348623157e308,"period_end":0,"status":"active"}',
    "dates_as_strings": '{"grace_until":"1900000000","period_end":"-5","status":"active"}',
    "grace_true": '{"grace_until":true,"period_end":false,"status":"active"}',
    "status_null": json.dumps({"status": None, "period_end": NOW, "grace_until": FAR}),
    "status_empty": json.dumps({"status": "", "period_end": NOW, "grace_until": FAR}),
    "status_number": json.dumps({"status": 5, "period_end": NOW, "grace_until": FAR}),
    "status_canceled": json.dumps({"status": "canceled", "period_end": NOW, "grace_until": FAR}),
    "status_boolean": json.dumps({"status": True, "period_end": NOW, "grace_until": FAR}),
    "status_list": json.dumps({"status": ["active"], "period_end": NOW, "grace_until": FAR}),
    "status_object": json.dumps({"status": {"active": True}, "period_end": NOW, "grace_until": FAR}),
    "status_nan": '{"grace_until":1000000000000,"period_end":0,"status":NaN}',
    "status_long": json.dumps({"status": "active " * 1000, "period_end": NOW, "grace_until": FAR}),
    "extra_fields": json.dumps({"status": "active", "period_end": NOW, "grace_until": FAR, "issued_at": 10}),
}


def _main_rule(cache: dict | None, now: int) -> bool:
    """The gate's answer before broken caches were handled.

    An active or past-due status and ``now <= int(grace_until)``. Where that
    gate raised (a list or object status, an infinite grace date), its rule
    gives no license, and so does this.
    """
    if not isinstance(cache, dict) or cache.get("status") not in ("active", "past_due"):
        return False
    try:
        return int(now) <= int(cache.get("grace_until", 0))
    except (TypeError, ValueError, OverflowError):
        return False


def _printable(value: object) -> int | None:
    """``value`` when Settings can print it as a date, else None."""
    return value if type(value) is int and FIRST_PRINTABLE <= value <= LAST_PRINTABLE else None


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


def _same_path(target: object, path: Path) -> bool:
    if not isinstance(target, (str, os.PathLike)):
        return False
    name = os.fspath(target)
    return isinstance(name, str) and os.path.normcase(os.path.abspath(name)) == os.path.normcase(os.path.abspath(path))


def _deny_reads(path: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Refuse to open ``path`` for anyone, as the file system does for a mode-0 file.

    The file is also made mode 0. Root still opens such a file and Windows
    only marks it read-only, so every way to open it (``os.open``, ``open``,
    ``Path.open``) is refused here as the kernel refuses everyone else.
    Returns the list that records each refusal.
    """
    path.chmod(0)
    refused: list[str] = []

    def refusing(name: str, real: Callable) -> Callable:
        def wrapper(target, *args, **kwargs):
            if _same_path(target, path):
                refused.append(name)
                raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), os.fspath(target))
            return real(target, *args, **kwargs)

        return wrapper

    monkeypatch.setattr(os, "open", refusing("os.open", os.open))
    monkeypatch.setattr(Path, "open", refusing("Path.open", Path.open))
    monkeypatch.setattr(builtins, "open", refusing("open", builtins.open))
    return refused


def _promptly(fifo: Path, call: Callable[[], object], *, seconds: float = 10.0) -> object:
    """Return ``call()``, or fail if it has not returned in ``seconds`` rather than hang.

    ``fifo`` is the FIFO a blocked reader would be waiting on: it is opened
    for writing once, which releases such a reader, before the test fails.
    """
    outcome: list[tuple[str, object]] = []

    def target() -> None:
        try:
            outcome.append(("returned", call()))
        except BaseException as exc:  # noqa: BLE001 — re-raised in the test's own thread.
            outcome.append(("raised", exc))

    worker = threading.Thread(target=target, daemon=True)
    worker.start()
    worker.join(seconds)
    if worker.is_alive():
        with contextlib.suppress(OSError):
            os.close(_REAL_OS_OPEN(fifo, os.O_WRONLY | os.O_NONBLOCK))
        worker.join(5)
        pytest.fail(f"reading a FIFO at the license cache path did not return in {seconds} s")
    [(how, value)] = outcome
    if how == "raised":
        raise value  # type: ignore[misc]
    return value


def _break(home: Path, shape: str, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Leave the license cache in ``shape`` and return its path."""
    path = kb_license.cache_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = BROKEN[shape]
    if raw == DIRECTORY:
        path.mkdir()
    elif raw == FIFO:
        if not hasattr(os, "mkfifo"):
            pytest.skip("this platform has no FIFOs")
        os.mkfifo(path)
        # Fail here, not hang in a tick, if reading the FIFO waits for a writer.
        assert _promptly(path, lambda: kb_license.cache_broken(home)) is True
    elif raw == UNREADABLE:
        # An active license that nobody can read.
        path.write_bytes(_json(ACTIVE))
        refused = _deny_reads(path, monkeypatch)
        # The reader meets the refusal on every platform, as root too.
        assert kb_license.cache_broken(home) is True
        assert refused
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
        fd = _REAL_OS_OPEN(path, os.O_RDONLY | getattr(os, "O_BINARY", 0))
        try:
            content = os.read(fd, st.st_size + 1)
        finally:
            os.close(fd)
    return (stat.S_IFMT(st.st_mode), st.st_ino, st.st_size, st.st_mtime_ns, stat.S_IMODE(st.st_mode), content)


def _watch_cache(home: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record, from here on, every open or stat of the license cache path."""
    path = kb_license.cache_path(home)
    seen: list[str] = []

    def watching(name: str, real: Callable) -> Callable:
        def wrapper(target, *args, **kwargs):
            if _same_path(target, path):
                seen.append(name)
            return real(target, *args, **kwargs)

        return wrapper

    for module, name in ((os, "open"), (os, "stat"), (os, "lstat"), (io, "open"), (builtins, "open")):
        monkeypatch.setattr(module, name, watching(f"{module.__name__}.{name}", getattr(module, name)))
    # ``Path`` methods too: before Python 3.11 they reach the file system without ``os.stat``.
    for name in ("open", "stat", "lstat"):
        monkeypatch.setattr(Path, name, watching(f"Path.{name}", getattr(Path, name)))
    return seen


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

    venue.mode = mode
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


class _Transport:
    """The license server's reply, handed to ``refresh`` without a network."""

    def __init__(self, response: dict) -> None:
        self.response = response

    def post(self, url: str, body: dict, headers: dict) -> dict:
        return self.response


@pytest.fixture
def sign(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> Callable[[str], str]:
    """Trust a throwaway DEV key for license payloads, and sign with it."""
    private = Ed25519PrivateKey.generate()
    public = private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    keys = tmp_path_factory.mktemp("license-keys")
    pub_line = base64.urlsafe_b64encode(public).rstrip(b"=").decode("ascii")
    (keys / "license-test.pub").write_text(f"# DEV\n{pub_line}\n", encoding="utf-8")
    monkeypatch.setattr(kb_license, "_KEYS_DIR", keys)
    monkeypatch.delenv("KRELLBOT_RELEASE", raising=False)

    def signature(payload: str) -> str:
        return base64.urlsafe_b64encode(private.sign(payload.encode("utf-8"))).rstrip(b"=").decode("ascii")

    return signature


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

    venue.mode = mode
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

    assert kb_license.cache_broken(home) is True
    for now in (0, PAST, NOW, FAR, 2**63, 10**30):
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

    assert allowed is _main_rule(cache, NOW)
    assert kb_license.cache_broken(home) is False
    assert kb_license.read_cache(home) == cache
    assert kb_license.entries_allowed(kb_license.read_cache(home), now=NOW) is allowed
    assert kb_entitlements.entry_gate(home, now=NOW).blocks_entries(True) is (not allowed)
    license_state = kb_entitlements.snapshot(home, now=NOW).license
    assert license_state.paid_catalogue_entries_allowed is allowed
    if cache is None:
        assert (license_state.status, license_state.period_end, license_state.grace_until) == ("missing", None, None)
    else:
        status = cache.get("status")
        known = isinstance(status, str) and status in kb_entitlements.LICENSE_STATUSES
        assert license_state.status == (status if known else "other")
        assert (license_state.period_end, license_state.grace_until) == (
            _printable(cache.get("period_end")),
            _printable(cache["grace_until"]),
        )


@pytest.mark.parametrize("payload", sorted(SIGNED))
def test_every_cache_refresh_writes_reads_as_the_gate_read_it_before(payload, sign, home):
    """Nothing ``refresh`` writes is broken, and the gate answers as it did before for each."""
    text = SIGNED[payload]
    verified = json.loads(text)
    transport = _Transport({"payload": text, "sig": sign(text)})

    returned = kb_license.refresh(
        home, key="kb_test_activation", url="https://license.invalid/api/license", transport=transport, now=NOW
    )

    assert json.dumps(returned, sort_keys=True) == json.dumps(verified, sort_keys=True)
    written = {
        "status": verified["status"],
        "period_end": int(verified["period_end"]),
        "grace_until": int(verified["grace_until"]),
    }
    assert json.dumps(kb_license.read_cache(home), sort_keys=True) == json.dumps(written, sort_keys=True)
    assert kb_license.cache_broken(home) is False
    assert _cache_alerts(home) == []
    for now in (0, NOW - 1, NOW, NOW + 1, FAR, 2**63, 10**30):
        expected = _main_rule(written, now)
        assert kb_license.entries_allowed(kb_license.read_cache(home), now=now) is expected, now
        assert kb_entitlements.entry_gate(home, now=now).blocks_entries(True) is (not expected), now
        license_state = kb_entitlements.snapshot(home, now=now).license
        assert license_state.paid_catalogue_entries_allowed is expected, now
        assert (license_state.period_end, license_state.grace_until) == (
            _printable(written["period_end"]),
            _printable(written["grace_until"]),
        )


def test_settings_is_never_given_a_date_it_cannot_print(home):
    """A grace or period date Settings cannot print as a date is reported as none; the gate still honours it."""
    shown = {
        0: 0,
        -1: -1,
        NOW: NOW,
        FIRST_PRINTABLE: FIRST_PRINTABLE,
        FIRST_PRINTABLE - 1: None,
        LAST_PRINTABLE: LAST_PRINTABLE,
        LAST_PRINTABLE + 1: None,
        FAR: None,
        8_640_000_000_001: None,
        2**53 - 1: None,
        2**63 - 1: None,
        10**30: None,
        -(10**30): None,
    }
    for date, expected in shown.items():
        _write_valid(home, {"status": "past_due", "period_end": date, "grace_until": date})
        license_state = kb_entitlements.snapshot(home, now=NOW).license
        assert (license_state.period_end, license_state.grace_until) == (expected, expected), date
        assert license_state.status == "past_due", date
        assert license_state.paid_catalogue_entries_allowed is (NOW <= date), date

    # The route hands the workstation what the snapshot reports.
    _write_valid(home, {"status": "active", "period_end": NOW, "grace_until": 2**53 - 1})
    app = _build_app(home)
    status, body = _get(app, "/api/v1/entitlements", headers=_auth(*_bootstrap(app)))
    assert status == 200, body
    assert json.loads(body)["license"] == {
        "status": "active",
        "period_end": NOW,
        "grace_until": None,
        "paid_catalogue_entries_allowed": True,
    }


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="this platform has no FIFOs")
def test_a_fifo_at_the_cache_path_reads_as_broken_without_waiting(home):
    path = kb_license.cache_path(home)
    path.parent.mkdir(parents=True)
    os.mkfifo(path)

    checks: dict[str, Callable[[], object]] = {
        "read_cache": lambda: kb_license.read_cache(home),
        "cache_broken": lambda: kb_license.cache_broken(home),
        "fault": lambda: kb_entitlements.license_cache_fault(home).file,
        "paid_entries_blocked": lambda: kb_entitlements.entry_gate(home, now=NOW).blocks_entries(True),
        "settings": lambda: kb_entitlements.snapshot(home, now=NOW).license.status,
        "alerts": lambda: [a.code for a in _cache_alerts(home)],
    }

    answers = {name: _promptly(path, check) for name, check in checks.items()}

    assert answers == {
        "read_cache": None,
        "cache_broken": True,
        "fault": CACHE_FILE,
        "paid_entries_blocked": True,
        "settings": "missing",
        "alerts": [CACHE_FILE],
    }

    # A FIFO is never read, even with a valid active cache waiting in it.
    reader_end = _REAL_OS_OPEN(path, os.O_RDONLY | os.O_NONBLOCK)
    writer_end = _REAL_OS_OPEN(path, os.O_WRONLY | os.O_NONBLOCK)
    try:
        os.write(writer_end, _active())
        assert _promptly(path, lambda: kb_license.read_cache(home)) is None
        assert _promptly(path, lambda: kb_entitlements.entry_gate(home, now=NOW).blocks_entries(True)) is True
        assert json.loads(os.read(reader_end, 4096)) == ACTIVE
    finally:
        os.close(writer_end)
        os.close(reader_end)
    assert stat.S_ISFIFO(os.lstat(path).st_mode)


def test_an_oversized_cache_is_broken_and_never_read_whole(home, monkeypatch):
    limit = kb_license.CACHE_MAX_BYTES
    # Above the largest cache ``refresh`` writes for a status that allows entries, and small.
    assert len(SIGNED["longest_dates_python_parses"]) < limit <= 1 << 20
    path = kb_license.cache_path(home)
    path.parent.mkdir(parents=True)
    # An active cache that would allow entries if it were read whole.
    path.write_bytes(_active() + b" " * (16 * limit))
    assert _main_rule(json.loads(path.read_bytes()), NOW) is True
    cache_file = os.stat(path)
    read: list[int] = []
    real_read = os.read

    def counting_read(fd: int, size: int) -> bytes:
        data = real_read(fd, size)
        with contextlib.suppress(OSError):
            if os.path.samestat(os.fstat(fd), cache_file):
                read.append(len(data))
        return data

    monkeypatch.setattr(os, "read", counting_read)

    for check, expected in (
        (kb_license.read_cache, None),
        (kb_license.cache_broken, True),
        (lambda h: kb_entitlements.entry_gate(h, now=NOW).blocks_entries(True), True),
        (lambda h: [a.code for a in _cache_alerts(h)], [CACHE_FILE]),
    ):
        read.clear()
        assert check(home) == expected
        assert sum(read) <= limit + 1


def test_a_catalog_that_is_a_file_holds_no_cache(home):
    """A ``catalog`` path that is a regular file is no cache: no license and no alert."""
    catalog_dir = kb_license.cache_path(home).parent
    catalog_dir.parent.mkdir(parents=True, exist_ok=True)
    catalog_dir.write_bytes(b"not a directory")

    assert kb_license.read_cache(home) is None
    assert kb_license.cache_broken(home) is False
    assert kb_entitlements.license_cache_fault(home) is None
    assert _cache_alerts(home) == []
    assert kb_entitlements.entry_gate(home, now=NOW).blocks_entries(True) is True
    assert kb_entitlements.snapshot(home, now=NOW).license.status == "missing"
    assert catalog_dir.read_bytes() == b"not a directory"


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


def test_alert_for_a_file_changed_ahead_of_the_clock_keeps_one_date(home, monkeypatch):
    """A broken file stamped an hour ahead: one date across polls, an ack holds, one notification."""
    path = _break(home, "not_json", monkeypatch)
    os.utime(path, (NOW + 3_600, NOW + 3_600))
    kb_notifications.update_settings(home, {"desktop_enabled": True})
    notifier = kb_notifications.FakeNotifier()
    seen = set()

    # Operations polls every 5 seconds for a minute; the alert is acknowledged on the third poll.
    for now in range(NOW, NOW + 60, 5):
        [alert] = _cache_alerts(home, now=now)
        seen.add((alert.id, alert.first_ts, alert.last_ts))
        assert alert.acknowledged is (now > NOW + 10), now
        if now == NOW + 10:
            alerts.acknowledge(home, alert.id, now=now)
        kb_notifications.maybe_notify(home, alerts.collect(home, now=now), notifier=notifier, now=now)

    [(alert_id, first_ts, last_ts)] = seen
    assert (first_ts, last_ts) == (0, 0)
    assert [row["alert_id"] for row in notifier.sent] == [alert_id]


def test_a_broken_cache_whose_change_time_cannot_be_read_is_dated_0(home, monkeypatch):
    path = _break(home, "not_json", monkeypatch)
    real_stat = os.stat

    def stat_refused(target, *args, **kwargs):
        if _same_path(target, path):
            raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), os.fspath(target))
        return real_stat(target, *args, **kwargs)

    monkeypatch.setattr(os, "stat", stat_refused)

    assert kb_entitlements.license_cache_fault(home) == kb_entitlements.LicenseCacheFault(
        file=CACHE_FILE, changed_at=None
    )
    [alert] = _cache_alerts(home)
    assert (alert.code, alert.first_ts, alert.last_ts) == (CACHE_FILE, 0, 0)


def test_diagnostics_never_open_the_license_cache(home, monkeypatch):
    """Diagnostics do not read the license, while Operations names the broken cache."""
    _break(home, "not_json", monkeypatch)
    app = _build_app(home)
    headers = _auth(*_bootstrap(app))
    touched = _watch_cache(home, monkeypatch)

    # The diagnostic Operations section collects the other alerts without the cache.
    status, body = _get(app, "/api/v1/diagnostics/operations", headers=headers)
    assert status == 200, body
    assert isinstance(json.loads(body)["alerts"], list)
    status, body = _get(app, "/api/v1/diagnostics/report", headers=headers)
    assert status == 200, body
    assert touched == []

    status, body = _get(app, "/api/v1/operations", headers=headers)
    assert status == 200, body
    assert [a["code"] for a in json.loads(body)["alerts"] if a["kind"] == ALERT_KIND] == [CACHE_FILE]
    # The same watch sees the reads Operations makes.
    assert touched
