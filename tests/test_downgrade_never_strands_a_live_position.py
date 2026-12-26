"""A downgrade never strands a live position.

The home records, in ``live-state-marker.json``, the oldest build that can
manage the live state it holds. A build that can manage live trading raises
it before a live arm is saved, before a live intent is committed, and when a
live tick sees the arm's open position or resting stop. A live disarm lists
the venue's live state again, and the marker clears once nothing remains.
One writer changes the marker at a time, across threads and processes, and a
disarm keeps it while a tick still holds the venue.

A build that cannot manage the marker (older than it, or paper-only, or the
file cannot be read) is read-only for those venues: it never ticks, arms,
reconciles, cancels, edits or re-places a live order there, and never
rewrites their records: a save for a paper arm writes a record it did not
change back as stored, and keeps what it cannot read. Overlapping config
writers keep each other's changes. It says which build to
reinstall and that the stop resting at the venue stays there. Paper and
prediction runs carry on.

The installers read the marker and refuse to put an older build, or a
paper-only one, over the home. ``docs/getting-started.md`` says downgrading
below 0.10.0 is unsupported.

Every venue is a fake: a venue that fails on any attribute access proves the
read-only build makes no venue call. ``PAPER_ONLY_RELEASE`` stays True in
source; a build that can manage live state, or an older live-capable build,
is simulated in-process by patching the flag and ``krellbot.__version__``.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest
from fakes.fake_kraken import FakeKrakenTransport
from fakes.live_grant import write_grant

import krellbot
from krellbot import journal as kb_journal
from krellbot import release_policy, run
from krellbot.application import live_gate
from krellbot.config import ArmCountUntrusted, ArmedPack, Config, ConfigConflict, load_config, save_config
from krellbot.execution.obligations import read_obligations
from krellbot.pack.model import Candle
from krellbot.storage.database import OperationalStore
from krellbot.storage.outbox import Outbox
from krellbot.venues.base import Balance, KeyPerms, OpenOrder, OrderOutcome, OrderRef, PairRules, Truth

REPO_ROOT = Path(__file__).resolve().parent.parent
INSTALLERS = REPO_ROOT / "scripts" / "installers"
LINUX_INSTALLER = INSTALLERS / "install-krellbot.sh"
WINDOWS_PS1 = INSTALLERS / "Install-Krellbot.ps1"
GETTING_STARTED = REPO_ROOT / "docs" / "getting-started.md"

MARKER = "live-state-marker.json"
READ_ONLY = "live_state_needs_newer_build"
NEWER = "1.0.0-rc.1"

VENUE = "kraken"
PAIR = "SUIUSD"
BASE = "SUI"
PAPER_PAIR = "ETHUSD"
OTHER_VENUE = "coinbase"
PACK = "downgrade-guard"
PAPER_PACK = "downgrade-guard-paper"
H = 3_600_000
OWNED = Decimal(5)
ENTRY_STOP = Decimal(6)
NOW = 1_700_000_000

KRAKEN_KEY = "FAKE_KEY_FOR_KRAKEN_TESTS"
KRAKEN_SECRET = "kQH5HW/8p1uGOVjbgWA7FunAmGO8lsSUXNsu3eow76sz84Q18fWxnyRzBHCd3pd5nE9qa99HAZtuZuj6F1huXg=="
TRADE_ONLY = {"permissions": ["query-funds", "query-open-trades", "modify-trades", "close-trades"]}

# The pack enters when close crosses above sma2 and exits when it crosses below.
ENTRY = ("10", "10", "12")
HOLD = (*ENTRY, "13")
EXIT = (*HOLD, "10")
ENTRY_BAR = 2 * H
LOST_BAR = H

IS_LINUX = sys.platform.startswith("linux")


# ---- builds -------------------------------------------------------------------------------


def _build(monkeypatch: pytest.MonkeyPatch, *, version: str | None, paper_only: bool) -> None:
    monkeypatch.setattr(release_policy, "PAPER_ONLY_RELEASE", paper_only)
    if version is not None:
        monkeypatch.setattr(krellbot, "__version__", version)


@pytest.fixture
def managing(monkeypatch):
    """A live-capable build at the version that wrote the marker."""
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


# ---- home ---------------------------------------------------------------------------------


def _candle(i: int, close: str) -> Candle:
    c = Decimal(close)
    return Candle(ts_ms=i * H, open=c, high=c + 1, low=c - 1, close=c, volume=Decimal(100))


def _bars(closes: tuple[str, ...]) -> list[Candle]:
    return [_candle(i, close) for i, close in enumerate(closes)]


def _coid(intent: str, bar_ts: int, *, pack: str = PACK, venue: str = VENUE, pair: str = PAIR) -> str:
    return run.coid_for(pack_id=pack, pack_version="1.0.0", venue=venue, pair=pair, bar_ts=bar_ts, intent=intent)


def _write_pack(directory: Path, *, pack_id: str = PACK, pair: str = PAIR) -> Path:
    pack = {
        "schema_version": 1,
        "id": pack_id,
        "version": "1.0.0",
        "label": "Downgrade guard",
        "author": "krellbot tests",
        "timeframe": "1h",
        "indicators": {"sma2": {"fn": "sma", "src": "close", "len": 2}},
        "entry": ["close", "crosses_above", "sma2"],
        "exit": ["close", "crosses_below", "sma2"],
        "risk": {"max_account_pct": 100, "stop": {"type": "pct", "pct": 50}},
        "markets": [{"venue": VENUE, "pair": pair}, {"venue": OTHER_VENUE, "pair": PAPER_PAIR}],
    }
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{pack_id}.json"
    path.write_text(json.dumps(pack), encoding="utf-8")
    return path


def _armed(home: Path, *, mode: str, venue: str = VENUE, pair: str = PAIR, pack_id: str = PACK) -> ArmedPack:
    return ArmedPack(
        pack_path=str(_write_pack(home, pack_id=pack_id)),
        pack_sha256="0" * 64,
        pack_id=pack_id,
        pack_version="1.0.0",
        venue=venue,
        pair=pair,
        cap=Decimal(100),
        stop=Decimal(5),
        mode=mode,
        starting_cash=Decimal(1000) if mode == "paper" else None,
        requires_license=False,
        armed_at_ts=1,
    )


def _seed_owned(home: Path, *, mode: str = "live", pack: str = PACK, venue: str = VENUE, pair: str = PAIR) -> None:
    kb_journal.append(
        {
            "ts": 1,
            "kind": "tick",
            "venue": venue,
            "pack": pack,
            "bar_ts": ENTRY_BAR,
            "detail": {
                "pair": pair,
                "mode": mode,
                "reason": "entry",
                "entry_qty": str(OWNED),
                "exit_qty": "0",
                "stop_qty": "0",
                "entry_coid": _coid("entry", ENTRY_BAR, pack=pack, venue=venue, pair=pair),
            },
        }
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


def _authorize_live(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "1")
    write_grant(home, venue=VENUE, pair=PAIR)


def _newer_marker(home: Path, *, oldest: str = NEWER, venues: dict | None = None) -> bytes:
    """The marker as a newer, live-capable build writes it."""
    held = venues if venues is not None else {VENUE: ["arm", "position", "stop", "outbox_intent"]}
    payload = {
        "kind": "krellbot.live_state_marker",
        "note": "written by a newer build",
        "oldest_build": oldest,
        "schema_version": 1,
        "venues": held,
    }
    data = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
    (home / MARKER).write_bytes(data)
    return data


def _marker(home: Path) -> dict:
    return json.loads((home / MARKER).read_text(encoding="utf-8"))


def _live_home(home: Path, monkeypatch: pytest.MonkeyPatch, *, extra: list[ArmedPack] | None = None) -> str:
    """A home a newer build left: a live arm holding OWNED, its stop resting, a lost entry, the marker."""
    _authorize_live(home, monkeypatch)
    save_config(home, Config(armed=[_armed(home, mode="live"), *(extra or [])], live_first_armed=True))
    _seed_owned(home)
    lost = _commit_lost_live_entry(home)
    _newer_marker(home)
    return lost


def _ledger(home: Path) -> list[tuple]:
    return list(OperationalStore(home / "ops.sqlite").read_ledger())


def _files(home: Path) -> dict[str, bytes]:
    """Every file in the home but tick locks and the sqlite files (compared by ledger rows)."""
    out: dict[str, bytes] = {}
    for path in sorted(home.rglob("*")):
        if not path.is_file() or path.name.endswith(".lock") or path.name.startswith("ops.sqlite"):
            continue
        out[str(path.relative_to(home))] = path.read_bytes()
    return out


def _snapshot(home: Path) -> tuple[dict[str, bytes], list[tuple]]:
    return _files(home), _ledger(home)


def _live_record_bytes(home: Path) -> bytes:
    """The live arm's record exactly as ``config.json`` holds it."""
    raw = json.loads((home / "config.json").read_text(encoding="utf-8"))
    [entry] = [e for e in raw["armed"] if e["mode"] == "live"]
    text = json.dumps(entry, sort_keys=True).encode("utf-8")
    assert text in (home / "config.json").read_bytes()
    return text


class _Untouchable:
    """A venue that fails the test on any attribute access, and remembers it."""

    def __init__(self) -> None:
        object.__setattr__(self, "touched", [])

    def __getattribute__(self, name: str):
        if name == "touched":
            return object.__getattribute__(self, name)
        object.__getattribute__(self, "touched").append(name)
        raise AssertionError(f"read-only build touched the venue: {name}")


class _Venue:
    """In-memory venue that records every call; ``order_outcome`` says absent for any order."""

    mode = "paper"

    def __init__(self, *, base: Decimal = Decimal(0), resting_stop: Decimal | None = None, pair: str = PAIR) -> None:
        self.base = base
        self.pair = pair
        self.orders = (
            []
            if resting_stop is None
            else [OpenOrder(id="OSTOP1", coid="stop-1", pair=pair, side="sell", qty=base, stop_price=resting_stop)]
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


def _tick(home: Path, venue_obj, closes: tuple[str, ...], *, venue: str = VENUE) -> int:
    return run.tick(venue=venue, venue_obj=venue_obj, reader=lambda v, p: _bars(closes), home=home)


def _says_reinstall(text: str, *, venue: str = VENUE) -> None:
    assert f"Reinstall Krellbot {NEWER} or later" in text, text
    assert f"any stop resting at {venue} stays there" in text, text
    assert "Paper and prediction runs carry on" in text, text


# ---- versions -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("older", "newer"),
    [
        ("0.9.7", "0.10.0"),
        ("0.10.0", "1.0.0-rc.1"),
        ("1.0.0-rc.1", "1.0.0-rc.2"),
        ("1.0.0rc2", "1.0.0-rc.10"),
        ("1.0.0b3", "1.0.0rc1"),
        ("1.0.0a9", "1.0.0-beta.1"),
        ("1.0.0-rc.9", "1.0.0"),
        ("1.0.0", "1.0.1"),
        ("1.9.0", "1.10.0"),
    ],
)
def test_versions_compare_as_release_numbers_then_pre_release(older, newer):
    from krellbot.storage.live_marker import version_key

    assert version_key(older) < version_key(newer)


def test_spellings_of_one_version_are_equal_and_other_forms_do_not_parse():
    from krellbot.storage.live_marker import version_key

    assert version_key("1.0.0-rc.1") == version_key("1.0.0rc1") == version_key("v1.0.0RC1")
    assert version_key("1.0") == version_key("1.0.0")
    for text in ("", "latest", "1.0.0.dev1", "1.0.0+local", None, 100):
        assert version_key(text) is None
    # This build must be able to read its own version, or it could never manage a marker.
    assert version_key(krellbot.__version__) is not None


@pytest.mark.parametrize(
    "first",
    ["krellbot.application.live_gate", "krellbot.storage.live_marker", "krellbot.run", "krellbot.storage"],
)
def test_the_live_grant_stays_out_of_backups_whichever_module_loads_first(first):
    """The live gate reads the marker, and the marker lives beside the backup code that excludes the live grant."""
    probe = (
        "import importlib, sys\n"
        f"importlib.import_module({first!r})\n"
        "from krellbot.application import live_gate\n"
        "from krellbot.storage import home_backup, live_marker\n"
        "assert live_gate.AUTH_FILE in home_backup.EXCLUDE, home_backup.EXCLUDE\n"
        "assert live_gate.CODE_LIVE_READ_ONLY == live_marker.CODE_LIVE_READ_ONLY\n"
    )
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(REPO_ROOT / "src"), os.environ.get("PYTHONPATH", "")])}
    proc = subprocess.run(
        [sys.executable, "-c", probe], capture_output=True, text=True, check=False, env=env, timeout=120
    )
    assert proc.returncode == 0, proc.stderr


# ---- the marker rises -----------------------------------------------------------------------


def test_a_fresh_home_has_no_marker_and_nothing_is_read_only(home):
    from krellbot.storage import live_marker

    assert live_marker.guard(home).blocked is False
    assert "downgrade_guard" not in live_gate.live_status(home, env={}, now=NOW)
    assert not (home / MARKER).exists()


def test_a_live_arm_raises_the_marker_before_the_arm_is_saved(home, fresh_keyring, managing, monkeypatch):
    from krellbot import config as kb_config
    from krellbot import secrets

    _authorize_live(home, monkeypatch)
    secrets.store(VENUE, KRAKEN_KEY, KRAKEN_SECRET)
    pack_path = _write_pack(home / "packs")
    marker_at_save: list[dict | None] = []
    real_save = kb_config.save_config

    def save_and_look(h, cfg):
        marker_at_save.append(_marker(home) if (home / MARKER).exists() else None)
        real_save(h, cfg)

    monkeypatch.setattr(kb_config, "save_config", save_and_look)
    rc = run.arm_pack(
        pack_path,
        venue=VENUE,
        mode="live",
        key_check=lambda _venue: KeyPerms(can_trade=True, can_withdraw=False),
        home=home,
        skip_confirm=True,
    )

    assert rc == 0
    assert [a.mode for a in load_config(home).armed] == ["live"]
    [seen] = marker_at_save
    assert seen is not None, "the marker exists before the live arm is saved"
    assert (seen["oldest_build"], seen["venues"]) == (NEWER, {VENUE: ["arm"]})


def test_a_live_intent_raises_the_marker_before_its_commit(home, managing, monkeypatch):
    _authorize_live(home, monkeypatch)
    save_config(home, Config(armed=[_armed(home, mode="live")]))  # an arm saved before the marker existed
    marker_at_commit: dict[str, dict | None] = {}
    real_commit = Outbox._commit

    def commit_and_look(self, coid, body, **kwargs):
        marker_at_commit[coid] = _marker(home) if (home / MARKER).exists() else None
        real_commit(self, coid, body, **kwargs)

    monkeypatch.setattr(Outbox, "_commit", commit_and_look)
    venue = _Venue()
    venue.mode = "live"

    assert _tick(home, venue, ENTRY) == 0

    entry = _coid("entry", ENTRY_BAR)
    assert [c[:2] for c in venue.placed()] == [("entry", entry)]
    seen = marker_at_commit[entry]
    assert seen is not None and "outbox_intent" in seen["venues"][VENUE]
    assert _marker(home)["venues"] == {VENUE: ["arm", "outbox_intent"]}


def test_a_live_tick_records_the_open_position_and_the_resting_stop(home, managing, monkeypatch):
    _authorize_live(home, monkeypatch)
    save_config(home, Config(armed=[_armed(home, mode="live")]))
    _seed_owned(home)
    venue = _Venue(base=OWNED, resting_stop=ENTRY_STOP)
    venue.mode = "live"

    assert _tick(home, venue, HOLD) == 0

    assert venue.placed() == [], "the stop rests and the bar holds"
    marker = _marker(home)
    assert marker["oldest_build"] == NEWER
    assert marker["venues"] == {VENUE: ["arm", "position", "stop"]}


def test_the_marker_is_small_deterministic_and_written_only_when_it_changes(tmp_path, managing):
    from krellbot.storage import live_marker

    first, second = tmp_path / "a", tmp_path / "b"
    first.mkdir()
    second.mkdir()
    live_marker.raise_marker(first, VENUE, {"stop", "arm"})
    live_marker.raise_marker(first, OTHER_VENUE, {"outbox_intent"})
    live_marker.raise_marker(second, OTHER_VENUE, {"outbox_intent"})
    live_marker.raise_marker(second, VENUE, {"arm"})
    live_marker.raise_marker(second, VENUE, {"stop"})
    assert (first / MARKER).read_bytes() == (second / MARKER).read_bytes()
    data = _marker(first)
    assert data["venues"] == {OTHER_VENUE: ["outbox_intent"], VENUE: ["arm", "stop"]}
    assert (data["kind"], data["schema_version"], data["oldest_build"]) == ("krellbot.live_state_marker", 1, NEWER)
    assert len((first / MARKER).read_bytes()) < 1024

    before = (first / MARKER).stat().st_mtime_ns
    os.utime(first / MARKER, ns=(before - 10_000_000_000, before - 10_000_000_000))
    stamped = (first / MARKER).stat().st_mtime_ns
    live_marker.raise_marker(first, VENUE, {"arm"})
    assert (first / MARKER).stat().st_mtime_ns == stamped, "nothing new: nothing written"


def test_the_marker_is_never_lowered(home, monkeypatch):
    from krellbot.storage import live_marker

    written = _newer_marker(home, oldest="1.0.0", venues={VENUE: ["arm"]})
    # An older live-capable build cannot manage it, so it records nothing.
    _build(monkeypatch, version=NEWER, paper_only=False)
    with pytest.raises(live_marker.LiveMarkerRefused):
        live_marker.raise_marker(home, OTHER_VENUE, {"arm"})
    with pytest.raises(live_marker.LiveMarkerRefused):
        live_marker.settle(home, VENUE, set())
    assert (home / MARKER).read_bytes() == written
    # The same build in another spelling keeps the stored one.
    _build(monkeypatch, version="1.0", paper_only=False)
    live_marker.raise_marker(home, VENUE, {"position"})
    assert _marker(home)["oldest_build"] == "1.0.0"
    # A newer build raises it to its own version.
    _build(monkeypatch, version="1.0.1", paper_only=False)
    live_marker.raise_marker(home, VENUE, {"arm"})
    assert _marker(home)["oldest_build"] == "1.0.1"
    assert _marker(home)["venues"] == {VENUE: ["arm", "position"]}


def test_an_entry_is_refused_before_any_venue_call_when_the_marker_cannot_be_written(home, managing, monkeypatch):
    from krellbot import paths

    _authorize_live(home, monkeypatch)
    save_config(home, Config(armed=[_armed(home, mode="live")]))
    real_write = paths.atomic_write

    def refuse_marker(path, data, mode=0o600):
        if Path(path).name == MARKER:
            raise OSError(28, "No space left on device")
        real_write(path, data, mode)

    monkeypatch.setattr(paths, "atomic_write", refuse_marker)
    venue = _Venue()
    venue.mode = "live"

    assert _tick(home, venue, ENTRY) == 1

    assert venue.placed() == []
    assert [o.coid for o in read_obligations(home).unresolved] == []
    [record] = [r for r in kb_journal.read_records_lenient(home) if r.get("bar_ts") == ENTRY_BAR]
    assert record["detail"]["intent_refused"] == "live_marker_unwritable"


def test_a_stop_repair_is_still_sent_when_the_marker_cannot_be_written(home, managing, monkeypatch):
    from krellbot import paths

    _authorize_live(home, monkeypatch)
    save_config(home, Config(armed=[_armed(home, mode="live")]))
    _seed_owned(home)
    monkeypatch.setattr(paths, "atomic_write", _refuse_marker_writes(paths.atomic_write))
    venue = _Venue(base=OWNED)  # owned, and no stop rests for it
    venue.mode = "live"

    assert _tick(home, venue, HOLD) == 0

    assert [c[:2] for c in venue.placed()] == [("stop", _coid("stop", 3 * H))], "protection goes out"


def _refuse_marker_writes(real_write):
    def write(path, data, mode=0o600):
        if Path(path).name == MARKER:
            raise OSError(13, "Permission denied")
        real_write(path, data, mode)

    return write


# ---- the marker clears ----------------------------------------------------------------------


def test_a_live_disarm_clears_the_marker_once_no_live_state_remains(home, managing):
    from krellbot.storage import live_marker

    save_config(home, Config(armed=[_armed(home, mode="live")]))
    live_marker.raise_marker(home, VENUE, {"arm"})

    assert run.disarm_pack(venue=VENUE, pair=PAIR, home=home) == 0

    assert not (home / MARKER).exists()


@pytest.mark.parametrize("left", ["position", "outbox_intent", "arm", "other_venue"])
def test_a_live_disarm_keeps_the_marker_while_live_state_remains(home, managing, left):
    from krellbot.storage import live_marker

    armed = [_armed(home, mode="live")]
    if left == "arm":
        armed.append(_armed(home, mode="live", pair="ETHUSD", pack_id="second-live"))
    save_config(home, Config(armed=armed))
    live_marker.raise_marker(home, VENUE, {"arm", "stop"})
    if left == "position":
        _seed_owned(home)
    elif left == "outbox_intent":
        _commit_lost_live_entry(home)
    elif left == "other_venue":
        live_marker.raise_marker(home, OTHER_VENUE, {"position"})

    assert run.disarm_pack(venue=VENUE, pair=PAIR, home=home) == 0

    expected = {
        # A held position keeps its recorded stop with it.
        "position": {VENUE: ["position", "stop"]},
        "outbox_intent": {VENUE: ["outbox_intent"]},
        "arm": {VENUE: ["arm"]},
        "other_venue": {OTHER_VENUE: ["position"]},
    }[left]
    assert _marker(home)["venues"] == expected
    assert _marker(home)["oldest_build"] == NEWER


# ---- one writer at a time -------------------------------------------------------------------


def test_a_live_disarm_never_drops_a_venue_another_writer_records_meanwhile(home, managing, monkeypatch):
    """Two venues: one is disarmed while a writer records the other between its read and its write."""
    from krellbot.storage import live_marker

    save_config(home, Config(armed=[_armed(home, mode="live")]))
    live_marker.raise_marker(home, VENUE, {"arm"})
    observing, resume = threading.Event(), threading.Event()
    real_observe = run._live_position_on

    def observe_slowly(h: Path, venue: str) -> bool:
        observing.set()
        assert resume.wait(10)
        return real_observe(h, venue)

    monkeypatch.setattr(run, "_live_position_on", observe_slowly)
    disarm = threading.Thread(target=run.disarm_pack, kwargs={"venue": VENUE, "pair": PAIR, "home": home})
    disarm.start()
    assert observing.wait(10), "the disarm is listing the venue again"
    writer = threading.Thread(target=live_marker.raise_marker, args=(home, OTHER_VENUE, {"position"}))
    writer.start()
    writer.join(1.0)
    writer_waited = writer.is_alive()
    resume.set()
    disarm.join(10)
    writer.join(10)

    assert writer_waited, "the other writer waits until the disarm has written"
    assert _marker(home)["venues"] == {OTHER_VENUE: ["position"]}


def test_a_writer_in_another_process_holds_the_marker_until_it_is_done(home, managing, monkeypatch):
    from krellbot.storage import live_marker

    hold = (
        "import sys\n"
        "from krellbot.storage import live_marker\n"
        "with live_marker.locked(sys.argv[1]):\n"
        "    print('held', flush=True)\n"
        "    sys.stdin.read()\n"
    )
    holder = subprocess.Popen(
        [sys.executable, "-c", hold, str(home)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True
    )
    try:
        assert holder.stdout.readline().strip() == "held"
        monkeypatch.setattr(live_marker, "LOCK_TIMEOUT_S", 0.3)
        with pytest.raises(live_marker.LiveMarkerError):
            live_marker.raise_marker(home, VENUE, {"arm"})
        with pytest.raises(live_marker.LiveMarkerError):
            live_marker.settle(home, VENUE, set())
        assert not (home / MARKER).exists(), "nothing is recorded without the lock"
    finally:
        holder.stdin.close()
        assert holder.wait(10) == 0

    live_marker.raise_marker(home, VENUE, {"arm"})
    assert _marker(home)["venues"] == {VENUE: ["arm"]}


def test_a_live_arm_holds_the_marker_lock_until_the_arm_is_saved(home, fresh_keyring, managing, monkeypatch):
    """A disarm listing the venue again sees the new arm and its marker together, or neither."""
    from krellbot import config as kb_config
    from krellbot import secrets
    from krellbot.storage import live_marker

    _authorize_live(home, monkeypatch)
    secrets.store(VENUE, KRAKEN_KEY, KRAKEN_SECRET)
    pack_path = _write_pack(home / "packs")
    monkeypatch.setattr(live_marker, "LOCK_TIMEOUT_S", 0.2)
    other_writer: list[str] = []
    real_save = kb_config.save_config

    def save_while_another_writer_tries(h, cfg):
        def try_the_lock() -> None:
            try:
                with live_marker.locked(home):
                    other_writer.append("took the lock")
            except live_marker.LiveMarkerError:
                other_writer.append("waited")

        probe = threading.Thread(target=try_the_lock)
        probe.start()
        probe.join(10)
        real_save(h, cfg)

    monkeypatch.setattr(kb_config, "save_config", save_while_another_writer_tries)
    rc = run.arm_pack(
        pack_path,
        venue=VENUE,
        mode="live",
        key_check=lambda _venue: KeyPerms(can_trade=True, can_withdraw=False),
        home=home,
        skip_confirm=True,
    )

    assert rc == 0
    assert other_writer == ["waited"]
    assert _marker(home)["venues"] == {VENUE: ["arm"]}


def test_a_live_disarm_keeps_the_marker_while_a_tick_holds_the_venue(home, managing, monkeypatch, capsys):
    """A tick may be between recording a live intent and committing it: the marker stays as recorded."""
    from krellbot.run.lock import TickLock
    from krellbot.storage import live_marker

    save_config(home, Config(armed=[_armed(home, mode="live")]))
    live_marker.raise_marker(home, VENUE, {"arm", "outbox_intent"})
    monkeypatch.setattr(run, "SETTLE_TICK_WAIT_S", 0.2)
    tick = TickLock(home, VENUE)
    assert tick.acquire()
    try:
        assert run.disarm_pack(venue=VENUE, pair=PAIR, home=home) == 0
    finally:
        tick.release()

    assert f"live-state marker kept: a tick on {VENUE} is still running" in capsys.readouterr().out
    assert _marker(home)["venues"] == {VENUE: ["arm", "outbox_intent"]}
    assert load_config(home).armed == [], "the disarm itself is saved"


def test_a_live_disarm_lists_the_venue_again_once_the_tick_is_done(home, managing):
    from krellbot.run.lock import TickLock
    from krellbot.storage import live_marker

    save_config(home, Config(armed=[_armed(home, mode="live")]))
    live_marker.raise_marker(home, VENUE, {"arm"})
    tick = TickLock(home, VENUE)
    assert tick.acquire()
    done = threading.Timer(0.3, tick.release)
    done.start()
    try:
        assert run.disarm_pack(venue=VENUE, pair=PAIR, home=home) == 0
    finally:
        done.join(10)

    assert not (home / MARKER).exists()


# ---- a build that cannot manage it is read-only for those venues -------------------------------


def test_a_read_only_build_never_touches_the_live_venue_and_names_the_build(home, monkeypatch, capsys, cannot_manage):
    _live_home(home, monkeypatch)
    before = _snapshot(home)
    venue = _Untouchable()

    rc = _tick(home, venue, EXIT)

    assert venue.touched == [], "no venue call"
    assert rc == 1
    _says_reinstall(capsys.readouterr().out)
    assert _snapshot(home) == before, "no config, journal, ledger or marker write"


def test_a_scheduled_tick_on_a_read_only_build_touches_no_transport(
    home, fresh_keyring, monkeypatch, capsys, cannot_manage
):
    from krellbot import sanitize
    from krellbot.cli import cmd_tick

    _live_home(home, monkeypatch)
    sanitize.register_secret(KRAKEN_KEY, KRAKEN_SECRET)
    fresh_keyring.set_password("krellbot:kraken", "key", KRAKEN_KEY)
    fresh_keyring.set_password("krellbot:kraken", "secret", KRAKEN_SECRET)
    transport = FakeKrakenTransport(
        responses=[],
        balances={"USD": "1000", BASE: str(OWNED)},
        asset_pairs={PAIR: {"ordermin": "0.01", "costmin": "0.5", "lot_decimals": 5, "pair_decimals": 4}},
        api_key_info=TRADE_ONLY,
        ticker_last="10",
    )
    config_before = (home / "config.json").read_bytes()
    ledger_before = _ledger(home)

    rc = cmd_tick(["--venue", VENUE], fetch=lambda v, p, tf, t: _bars(EXIT), transport=transport)

    assert rc == 1
    assert f"live refused: {READ_ONLY}" in capsys.readouterr().out
    assert transport.calls == [], "no key check and no order"
    assert (home / "config.json").read_bytes() == config_before
    assert _ledger(home) == ledger_before


def test_a_read_only_build_refuses_live_arm_and_says_which_build(
    home, fresh_keyring, monkeypatch, capsys, cannot_manage
):
    from krellbot import secrets

    _live_home(home, monkeypatch)
    secrets.store(VENUE, KRAKEN_KEY, KRAKEN_SECRET)
    pack_path = _write_pack(home / "packs", pack_id="another-live", pair="XRPUSD")  # a market not yet armed
    before = _snapshot(home)

    def key_check(_venue: str) -> KeyPerms:
        raise AssertionError("refused before any key check")

    for venue in (VENUE, OTHER_VENUE):
        rc = run.arm_pack(pack_path, venue=venue, mode="live", key_check=key_check, home=home, skip_confirm=True)
        assert rc == 1
        out = capsys.readouterr().out
        assert out.startswith("live refused: Live trading on "), out
        assert f"Reinstall Krellbot {NEWER} or later" in out

    for result in (
        live_gate.check_live_send(home, venue=VENUE, pair=PAIR),
        live_gate.check_web_live_arm(home, venue=VENUE, pair=PAIR),
        live_gate.check_live_tick(home, venue=VENUE, pair=PAIR, entries_paused=False),
        live_gate.check_promotion(home, venue=VENUE, pair=PAIR, revision_id="rev-1"),
    ):
        assert (result.ok, result.code) == (False, READ_ONLY)
        _says_reinstall(result.message)
    assert _snapshot(home)[0] == before[0]


def test_a_read_only_build_refuses_reconcile_close_resolve_and_disarm(home, monkeypatch, capsys, cannot_manage):
    lost = _live_home(home, monkeypatch)
    before = _snapshot(home)
    venue = _Untouchable()

    def open_venue(_armed):
        raise AssertionError("a read-only close opens no venue")

    assert run.reconcile_intents(venue=VENUE, venue_obj=venue, home=home) == "read_only"

    closed = run.close_position(venue=VENUE, pair=PAIR, confirmation=PAIR, open_venue=open_venue, home=home)
    assert (closed.ok, closed.code, closed.effect) == (False, READ_ONLY, "refused")
    _says_reinstall(closed.message)

    resolved = run.resolve_order_by_operator(coid=lost, outcome="not_executed", confirmation=lost, home=home)
    assert (resolved.ok, resolved.code, resolved.effect) == (False, READ_ONLY, "refused")
    _says_reinstall(resolved.message)

    assert run.disarm_pack(venue=VENUE, pair=PAIR, home=home) == 1
    _says_reinstall(capsys.readouterr().out)

    assert venue.touched == []
    assert _snapshot(home) == before
    assert lost in [o.coid for o in read_obligations(home).unresolved]


def test_live_status_carries_the_read_only_message(home, monkeypatch, cannot_manage):
    _live_home(home, monkeypatch)

    status = live_gate.live_status(home, env={"KRELLBOT_ENABLE_LIVE": "1"}, now=NOW)

    guard = status["downgrade_guard"]
    assert (guard["code"], guard["oldest_build"], guard["marker_unreadable"]) == (READ_ONLY, NEWER, False)
    assert guard["venues"] == {VENUE: ["arm", "position", "stop", "outbox_intent"]}
    assert guard["build"] == krellbot.__version__
    _says_reinstall(guard["message"])


def test_paper_runs_on_other_venues_tick_on_and_leave_the_live_records_alone(home, monkeypatch, cannot_manage):
    _live_home(home, monkeypatch, extra=[_armed(home, mode="paper", venue=OTHER_VENUE, pair=PAPER_PAIR)])
    live_record = _live_record_bytes(home)
    ledger_before = _ledger(home)
    paper = _Venue(pair=PAPER_PAIR)

    assert _tick(home, paper, ENTRY, venue=OTHER_VENUE) == 0

    entry = _coid("entry", ENTRY_BAR, venue=OTHER_VENUE, pair=PAPER_PAIR)
    assert [c[:3] for c in paper.placed()] == [("entry", entry, PAPER_PAIR)]
    assert _live_record_bytes(home) == live_record
    assert [r for r in _ledger(home) if r in ledger_before] == ledger_before


def test_paper_runs_on_a_read_only_venue_tick_on_and_settle_no_live_order(home, monkeypatch, capsys, cannot_manage):
    paper_arm = _armed(home, mode="paper", pair=PAPER_PAIR, pack_id=PAPER_PACK)
    lost = _live_home(home, monkeypatch, extra=[paper_arm])
    live_record = _live_record_bytes(home)
    paper = _Venue(pair=PAPER_PAIR)

    rc = _tick(home, paper, ENTRY)

    assert rc == 1, "the live arm was not ticked"
    _says_reinstall(capsys.readouterr().out)
    entry = _coid("entry", ENTRY_BAR, pack=PAPER_PACK, pair=PAPER_PAIR)
    assert [c[:3] for c in paper.placed()] == [("entry", entry, PAPER_PAIR)]
    assert ("order_outcome", lost) not in paper.calls, "the live order is not looked up"
    assert lost in [o.coid for o in read_obligations(home).unresolved]
    assert _live_record_bytes(home) == live_record
    records = [r for r in kb_journal.read_records_lenient(home) if r.get("kind") == "tick"]
    assert {r["pack"] for r in records if r["ts"] != 1} == {PAPER_PACK}, "no record for the live arm"


def test_a_paper_run_beside_live_state_without_a_live_arm_never_settles_the_live_order(
    home, monkeypatch, capsys, cannot_manage
):
    """The live arm is gone, but its position and lost order are not: a paper tick must not settle the order."""
    lost = _live_home(home, monkeypatch)
    save_config(home, Config(armed=[_armed(home, mode="paper", pair=PAPER_PAIR, pack_id=PAPER_PACK)]))
    paper = _Venue(pair=PAPER_PAIR)

    assert _tick(home, paper, ENTRY) == 0

    _says_reinstall(capsys.readouterr().out)
    assert ("order_outcome", lost) not in paper.calls
    assert lost in [o.coid for o in read_obligations(home).unresolved]
    assert [c[0] for c in paper.placed()] == ["entry"]


# A newer build's live record: a field this build does not know, nested, and
# one it reads differently (a newer shape of a field it knows).
UNKNOWN_FIELDS = {
    "venue_guard": {"max_slippage_bps": "5", "ladder": [{"at": "1.5", "qty": "0.25"}]},
    "requires_license": {"tier": "pro", "seats": 2},
}
# A newer build's top-level setting this build does not read.
UNKNOWN_SETTING = {"live_guard": {"max_open_positions": 2, "since": "1.1.0"}}
# A newer build's record this build cannot read at all.
UNREADABLE_RECORD = {"venue": "bybit", "pair": "SOLUSD", "mode": "live", "armed_at_ts": "next build"}


def _newer_live_records(home: Path) -> tuple[dict, dict]:
    """Give the home's live record fields this build does not read, add a record it cannot read and a setting it does not read."""
    raw = json.loads((home / "config.json").read_text(encoding="utf-8"))
    [live] = [e for e in raw["armed"] if e["mode"] == "live"]
    live.update(json.loads(json.dumps(UNKNOWN_FIELDS)))
    raw["armed"].append(dict(UNREADABLE_RECORD))
    raw.update(json.loads(json.dumps(UNKNOWN_SETTING)))
    (home / "config.json").write_text(json.dumps(raw, sort_keys=True) + "\n", encoding="utf-8")
    return live, dict(UNREADABLE_RECORD)


def _stored_records(home: Path) -> list[dict]:
    return json.loads((home / "config.json").read_text(encoding="utf-8"))["armed"]


def _stored_setting(home: Path) -> object:
    return json.loads((home / "config.json").read_text(encoding="utf-8")).get("live_guard")


def test_paper_writes_keep_a_newer_builds_live_records_as_stored(home, monkeypatch, cannot_manage):
    from krellbot import config as kb_config

    paper_arm = _armed(home, mode="paper", venue=OTHER_VENUE, pair=PAPER_PAIR, pack_id=PAPER_PACK)
    _live_home(home, monkeypatch, extra=[paper_arm])
    live, unreadable = _newer_live_records(home)
    assert [a.mode for a in load_config(home).armed] == ["live", "paper"], "the unreadable record is not armed here"

    def kept() -> None:
        stored = _stored_records(home)
        assert live in stored and unreadable in stored, stored
        assert _stored_setting(home) == UNKNOWN_SETTING["live_guard"]

    assert _tick(home, _Venue(pair=PAPER_PAIR), ENTRY, venue=OTHER_VENUE) == 0
    kept()
    paper_record = [e for e in _stored_records(home) if e["mode"] == "paper"]
    assert paper_record[0]["owned_qty"] != "0", "the paper tick saved its own record"
    assert kb_config.set_daily_loss_limit(home, venue=OTHER_VENUE, pair=PAPER_PAIR, pct=Decimal(5)) == "changed"
    kept()
    assert run.disarm_pack(venue=OTHER_VENUE, pair=PAPER_PAIR, home=home) == 0
    kept()
    assert [e["mode"] for e in _stored_records(home)] == ["live", "live"]


def test_a_record_this_build_changes_keeps_the_fields_it_does_not_read(home):
    save_config(home, Config(armed=[_armed(home, mode="live")]))
    live, _unreadable = _newer_live_records(home)

    config = load_config(home)
    config.armed[0].entries_paused = True
    save_config(home, config)

    [changed] = [e for e in _stored_records(home) if e.get("pack_id") == PACK]
    assert changed["entries_paused"] is True
    assert changed["venue_guard"] == UNKNOWN_FIELDS["venue_guard"]
    assert changed["requires_license"] is True, "a field this build reads is written as this build reads it"
    assert {k: v for k, v in changed.items() if k not in {"entries_paused", "requires_license"}} == {
        k: v for k, v in live.items() if k not in {"entries_paused", "requires_license"}
    }
    assert UNREADABLE_RECORD in _stored_records(home)
    assert _stored_setting(home) == UNKNOWN_SETTING["live_guard"]


# ---- writers that overlap keep each other's changes ------------------------------------------


def _pause_first_save_on(thread_name: str, monkeypatch: pytest.MonkeyPatch) -> tuple[threading.Event, threading.Event]:
    """Pause the first config save made on ``thread_name`` until ``resume`` is set."""
    from krellbot import config as kb_config

    paused, resume = threading.Event(), threading.Event()
    real_save = kb_config.save_config

    def save(h, cfg):
        if threading.current_thread().name == thread_name and not paused.is_set():
            paused.set()
            assert resume.wait(10)
        real_save(h, cfg)

    monkeypatch.setattr(kb_config, "save_config", save)
    return paused, resume


def _arm_live(home: Path) -> int:
    return run.arm_pack(
        _write_pack(home / "packs"),
        venue=VENUE,
        mode="live",
        key_check=lambda _venue: KeyPerms(can_trade=True, can_withdraw=False),
        home=home,
        skip_confirm=True,
    )


def _arms(home: Path) -> dict[tuple[str, str], ArmedPack]:
    return {(a.venue, a.mode): a for a in load_config(home).armed}


def test_a_paper_tick_saving_last_keeps_a_live_arm_saved_meanwhile(home, fresh_keyring, managing, monkeypatch):
    from krellbot import secrets

    _authorize_live(home, monkeypatch)
    secrets.store(VENUE, KRAKEN_KEY, KRAKEN_SECRET)
    save_config(home, Config(armed=[_armed(home, mode="paper", venue=OTHER_VENUE, pair=PAPER_PAIR)]))
    paused, resume = _pause_first_save_on("paper-tick", monkeypatch)
    rc: list[int] = []
    tick = threading.Thread(
        name="paper-tick",
        target=lambda: rc.append(_tick(home, _Venue(pair=PAPER_PAIR), ENTRY, venue=OTHER_VENUE)),
    )
    tick.start()
    assert paused.wait(10), "the paper tick read the config and is about to save it"

    assert _arm_live(home) == 0
    resume.set()
    tick.join(10)

    assert rc == [0]
    arms = _arms(home)
    assert (VENUE, "live") in arms, "the live arm saved meanwhile survives the paper tick's save"
    assert arms[(OTHER_VENUE, "paper")].owned_qty > 0, "and the paper tick's own change is saved"
    assert _marker(home)["venues"] == {VENUE: ["arm"]}


def test_a_live_arm_saving_last_keeps_a_paper_ticks_changes(home, fresh_keyring, managing, monkeypatch):
    from krellbot import secrets

    _authorize_live(home, monkeypatch)
    secrets.store(VENUE, KRAKEN_KEY, KRAKEN_SECRET)
    save_config(home, Config(armed=[_armed(home, mode="paper", venue=OTHER_VENUE, pair=PAPER_PAIR)]))
    paused, resume = _pause_first_save_on("live-arm", monkeypatch)
    rc: list[int] = []
    arm = threading.Thread(name="live-arm", target=lambda: rc.append(_arm_live(home)))
    arm.start()
    assert paused.wait(10), "the live arm read the config long ago and is about to save it"

    assert _tick(home, _Venue(pair=PAPER_PAIR), ENTRY, venue=OTHER_VENUE) == 0
    resume.set()
    arm.join(10)

    assert rc == [0]
    arms = _arms(home)
    assert (VENUE, "live") in arms
    assert arms[(OTHER_VENUE, "paper")].owned_qty > 0, "the paper tick's change survives the live arm's save"


def test_two_writers_changing_different_fields_of_one_live_record_keep_both(home):
    save_config(home, Config(armed=[_armed(home, mode="live"), _armed(home, mode="paper", venue=OTHER_VENUE)]))
    ticking, operator = load_config(home), load_config(home)

    operator.armed[0].entries_paused = True
    save_config(home, operator)
    ticking.armed[0].owned_qty = OWNED
    save_config(home, ticking)

    live = _arms(home)[(VENUE, "live")]
    assert (live.entries_paused, live.owned_qty) == (True, OWNED)


def test_a_record_another_writer_removed_is_not_brought_back(home):
    save_config(home, Config(armed=[_armed(home, mode="live"), _armed(home, mode="paper", venue=OTHER_VENUE)]))
    ticking, disarming = load_config(home), load_config(home)

    disarming.armed = [a for a in disarming.armed if a.mode != "live"]
    save_config(home, disarming)
    ticking.armed[0].owned_qty = OWNED
    save_config(home, ticking)

    assert list(_arms(home)) == [(OTHER_VENUE, "paper")]


def _arm_paper(home: Path) -> int:
    return run.arm_pack(_write_pack(home / "packs"), venue=VENUE, mode="paper", paper_balance=Decimal(1000), home=home)


def _config_bytes(home: Path) -> bytes:
    return (home / "config.json").read_bytes()


def test_a_stale_paper_arm_never_replaces_a_live_arm_saved_meanwhile(
    home, fresh_keyring, managing, monkeypatch, capsys
):
    from krellbot import secrets

    _authorize_live(home, monkeypatch)
    secrets.store(VENUE, KRAKEN_KEY, KRAKEN_SECRET)
    paused, resume = _pause_first_save_on("paper-arm", monkeypatch)
    rc: list[int] = []
    arm = threading.Thread(name="paper-arm", target=lambda: rc.append(_arm_paper(home)))
    arm.start()
    assert paused.wait(10), "the paper arm found the venue and pair free and is about to save"

    assert _arm_live(home) == 0
    live = _config_bytes(home)
    resume.set()
    arm.join(10)

    assert rc == [1], "the stale paper arm is refused"
    assert f"already armed: {VENUE} {PAIR}" in capsys.readouterr().out
    assert _config_bytes(home) == live, "the live arm is kept exactly as saved"
    assert _marker(home)["venues"] == {VENUE: ["arm"]}


def test_a_stale_live_arm_never_replaces_a_paper_arm_saved_meanwhile(
    home, fresh_keyring, managing, monkeypatch, capsys
):
    from krellbot import secrets

    _authorize_live(home, monkeypatch)
    secrets.store(VENUE, KRAKEN_KEY, KRAKEN_SECRET)
    paused, resume = _pause_first_save_on("live-arm", monkeypatch)
    rc: list[int] = []
    arm = threading.Thread(name="live-arm", target=lambda: rc.append(_arm_live(home)))
    arm.start()
    assert paused.wait(10), "the live arm raised the marker and is about to save"

    assert _arm_paper(home) == 0
    paper = _config_bytes(home)
    resume.set()
    arm.join(10)

    assert rc == [1], "the stale live arm is refused"
    assert f"already armed: {VENUE} {PAIR}" in capsys.readouterr().out
    assert _config_bytes(home) == paper
    assert not (home / MARKER).exists(), "the refused arm leaves no live state listed"


def test_a_paper_disarm_never_removes_a_live_run_armed_again_meanwhile(home, monkeypatch, capsys):
    save_config(home, Config(armed=[_armed(home, mode="paper")]))
    paused, resume = _pause_first_save_on("disarm", monkeypatch)
    rc: list[int] = []
    disarm = threading.Thread(
        name="disarm", target=lambda: rc.append(run.disarm_pack(venue=VENUE, pair=PAIR, home=home))
    )
    disarm.start()
    assert paused.wait(10), "the disarm read the paper run and is about to save"

    save_config(home, Config(armed=[replace(_armed(home, mode="live"), armed_at_ts=2)]))
    armed_again = _config_bytes(home)
    resume.set()
    disarm.join(10)

    assert rc == [1]
    assert f"not disarmed: {VENUE} {PAIR} was armed again meanwhile" in capsys.readouterr().out
    assert _config_bytes(home) == armed_again


def test_a_stale_edit_never_lands_on_a_run_armed_again(home):
    other = _armed(home, mode="paper", venue=OTHER_VENUE, pair=PAPER_PAIR, pack_id=PAPER_PACK)
    save_config(home, Config(armed=[_armed(home, mode="paper"), other]))
    stale, untouched, rearming = load_config(home), load_config(home), load_config(home)

    rearming.armed[0] = replace(_armed(home, mode="live"), armed_at_ts=2)
    save_config(home, rearming)
    armed_again = _config_bytes(home)

    stale.armed[0].entries_paused = True
    with pytest.raises(ConfigConflict) as refused:
        save_config(home, stale)
    assert (refused.value.venue, refused.value.pair) == (VENUE, PAIR)
    assert _config_bytes(home) == armed_again, "nothing is written"

    untouched.armed[1].entries_paused = True
    save_config(home, untouched)
    arms = _arms(home)
    assert (arms[(VENUE, "live")].armed_at_ts, arms[(VENUE, "live")].entries_paused) == (2, False)
    assert arms[(OTHER_VENUE, "paper")].entries_paused is True, "a change to another run still saves"


class _ArmedAgainDuringEntry(_Venue):
    """A venue during whose entry another writer arms the tick's venue and pair again."""

    def __init__(self, arm_again, **kwargs) -> None:
        super().__init__(**kwargs)
        self.arm_again = arm_again
        self.done = False

    def place_entry_with_stop(self, coid: str, qty: Decimal, stop: Decimal, *, pair: str) -> OrderRef:
        self.arm_again()
        self.done = True
        return super().place_entry_with_stop(coid, qty, stop, pair=pair)


def test_a_tick_never_gives_its_holdings_to_a_run_armed_again_during_it(home):
    paper = _armed(home, mode="paper", venue=OTHER_VENUE, pair=PAPER_PAIR)
    save_config(home, Config(armed=[paper]))
    armed_again = replace(paper, armed_at_ts=2)
    venue = _ArmedAgainDuringEntry(lambda: save_config(home, Config(armed=[armed_again])), pair=PAPER_PAIR)

    assert _tick(home, venue, ENTRY, venue=OTHER_VENUE) == 0

    assert venue.done, "the tick entered, and the run was armed again meanwhile"
    [record] = load_config(home).armed
    assert (record.armed_at_ts, record.owned_qty) == (2, Decimal(0))


def test_a_tick_never_saves_onto_a_run_armed_again_before_its_save(home, monkeypatch, capsys):
    paper = _armed(home, mode="paper", venue=OTHER_VENUE, pair=PAPER_PAIR)
    save_config(home, Config(armed=[paper]))
    paused, resume = _pause_first_save_on("paper-tick", monkeypatch)
    rc: list[int] = []
    tick = threading.Thread(
        name="paper-tick",
        target=lambda: rc.append(_tick(home, _Venue(pair=PAPER_PAIR), ENTRY, venue=OTHER_VENUE)),
    )
    tick.start()
    assert paused.wait(10), "the tick read the config again and is about to save it"

    save_config(home, Config(armed=[replace(paper, armed_at_ts=2)]))
    armed_again = _config_bytes(home)
    resume.set()
    tick.join(10)

    assert rc == [0]
    assert f"config not saved: {OTHER_VENUE} {PAPER_PAIR} was armed again meanwhile" in capsys.readouterr().out
    assert _config_bytes(home) == armed_again


# ---- the same pack armed again within one second is another run ----------------------------

SAME_SECOND = 1_800_000_000


@pytest.fixture
def one_second(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every arm happens in the same second."""
    monkeypatch.setattr(run, "_now_seconds", lambda: float(SAME_SECOND))


def _arm_again(home: Path) -> None:
    """Disarm the paper run on VENUE and PAIR and arm the same pack there again."""
    assert run.disarm_pack(venue=VENUE, pair=PAIR, home=home) == 0
    assert _arm_paper(home) == 0


def test_each_arm_is_another_run_even_within_one_second(home, one_second):
    assert _arm_paper(home) == 0
    [first] = load_config(home).armed
    _arm_again(home)
    [second] = load_config(home).armed

    assert first.armed_at_ts == second.armed_at_ts == SAME_SECOND
    assert (first.mode, first.pack_id) == (second.mode, second.pack_id)
    assert (first.arm_id, second.arm_id) == ("1", "2"), "numbered in this home, the same way on every replay"
    assert (home / "last-arm-id").read_text(encoding="ascii") == "2\n"


def test_arms_saved_in_either_order_get_their_own_numbers(home, one_second, monkeypatch):
    paused, resume = _pause_first_save_on("first-arm", monkeypatch)
    rc: list[int] = []
    first = threading.Thread(name="first-arm", target=lambda: rc.append(_arm_paper(home)))
    first.start()
    assert paused.wait(10), "the first arm read the config and is about to save"

    assert (
        run.arm_pack(
            _write_pack(home / "packs"), venue=OTHER_VENUE, mode="paper", paper_balance=Decimal(500), home=home
        )
        == 0
    )
    resume.set()
    first.join(10)

    assert rc == [0]
    numbers = {a.venue: a.arm_id for a in load_config(home).armed}
    assert numbers == {OTHER_VENUE: "1", VENUE: "2"}, "the arm that saves last counts after the one saved meanwhile"
    assert (home / "last-arm-id").read_text(encoding="ascii") == "2\n"


def test_an_arm_rolled_back_leaves_the_config_as_it_was_and_its_number_used(home, one_second):
    assert _arm_paper(home) == 0
    before = _config_bytes(home)
    rollback = load_config(home)
    rollback.armed.append(replace(_armed(home, mode="paper", venue=OTHER_VENUE, pair=PAPER_PAIR), arm_id=""))
    save_config(home, rollback)
    assert [a.arm_id for a in load_config(home).armed] == ["1", "2"]

    rollback.armed.pop()
    save_config(home, rollback)
    assert _config_bytes(home) == before, "config.json holds no count, so a rollback restores its bytes"
    (home / "config.json").unlink()
    assert _arm_paper(home) == 0
    assert [a.arm_id for a in load_config(home).armed] == ["3"], "no number is given twice"


def _arm_other(home: Path) -> int:
    return run.arm_pack(
        _write_pack(home / "packs"), venue=OTHER_VENUE, mode="paper", paper_balance=Decimal(500), home=home
    )


def _unreadable(count: Path) -> None:
    count.unlink()
    count.mkdir()


ARM_COUNT_DAMAGE = {
    "missing while config.json holds an arm number": lambda count: count.unlink(),
    "not a number": lambda count: count.write_bytes(b"one\n"),
    "empty": lambda count: count.write_bytes(b""),
    "negative": lambda count: count.write_bytes(b"-1\n"),
    "not ascii": lambda count: count.write_bytes(b"\xff\n"),
    "behind an arm number in config.json": lambda count: count.write_bytes(b"0\n"),
    "unreadable": _unreadable,
}


@pytest.mark.parametrize("damage", ARM_COUNT_DAMAGE.values(), ids=ARM_COUNT_DAMAGE.keys())
def test_an_arm_count_that_cannot_be_trusted_refuses_the_arm_and_writes_nothing(home, one_second, damage):
    assert _arm_paper(home) == 0
    count = home / "last-arm-id"
    damage(count)
    config_before = _config_bytes(home)
    count_before = count.read_bytes() if count.is_file() else None

    with pytest.raises(ArmCountUntrusted, match="last-arm-id"):
        _arm_other(home)

    assert _config_bytes(home) == config_before, "the removed arms' numbers are unknown, so none is given"
    assert (count.read_bytes() if count.is_file() else None) == count_before


def test_a_count_never_kept_starts_at_one_beside_arms_saved_before_arm_ids(home, one_second):
    save_config(home, Config(armed=[_armed(home, mode="paper")]))

    assert _arm_other(home) == 0

    assert sorted((a.venue, a.arm_id) for a in load_config(home).armed) == [(OTHER_VENUE, "1"), (VENUE, None)]
    assert (home / "last-arm-id").read_text(encoding="ascii") == "1\n"


def test_an_arm_count_that_cannot_be_trusted_never_blocks_a_disarm_or_an_edit(home, one_second):
    assert _arm_paper(home) == 0
    assert _arm_other(home) == 0
    (home / "last-arm-id").write_bytes(b"one\n")

    assert run.disarm_pack(venue=OTHER_VENUE, pair=PAPER_PAIR, home=home) == 0
    config = load_config(home)
    config.armed[0].entries_paused = True
    save_config(home, config)

    [record] = load_config(home).armed
    assert (record.venue, record.arm_id, record.entries_paused) == (VENUE, "1", True)


def test_a_live_arm_refused_by_an_untrusted_count_leaves_no_live_state_listed(
    home, fresh_keyring, managing, monkeypatch
):
    from krellbot import secrets

    _authorize_live(home, monkeypatch)
    secrets.store(VENUE, KRAKEN_KEY, KRAKEN_SECRET)
    (home / "last-arm-id").write_bytes(b"one\n")

    with pytest.raises(ArmCountUntrusted):
        _arm_live(home)

    assert not (home / "config.json").exists()
    assert not (home / MARKER).exists(), "the refused arm lowers the marker it raised"


def test_a_stale_disarm_never_removes_the_same_pack_armed_again_within_one_second(
    home, one_second, monkeypatch, capsys
):
    assert _arm_paper(home) == 0
    paused, resume = _pause_first_save_on("disarm", monkeypatch)
    rc: list[int] = []
    disarm = threading.Thread(
        name="disarm", target=lambda: rc.append(run.disarm_pack(venue=VENUE, pair=PAIR, home=home))
    )
    disarm.start()
    assert paused.wait(10), "the disarm read the first run and is about to save"

    _arm_again(home)
    armed_again = _config_bytes(home)
    resume.set()
    disarm.join(10)

    assert rc == [1]
    assert f"not disarmed: {VENUE} {PAIR} was armed again meanwhile" in capsys.readouterr().out
    assert _config_bytes(home) == armed_again


def test_a_tick_never_saves_onto_the_same_pack_armed_again_within_one_second(home, one_second, monkeypatch, capsys):
    assert _arm_paper(home) == 0
    paused, resume = _pause_first_save_on("tick", monkeypatch)
    rc: list[int] = []
    tick = threading.Thread(name="tick", target=lambda: rc.append(_tick(home, _Venue(), ENTRY)))
    tick.start()
    assert paused.wait(10), "the tick read the config again and is about to save it"

    _arm_again(home)
    armed_again = _config_bytes(home)
    resume.set()
    tick.join(10)

    assert rc == [0]
    assert f"config not saved: {VENUE} {PAIR} was armed again meanwhile" in capsys.readouterr().out
    assert _config_bytes(home) == armed_again


def test_a_tick_never_gives_its_holdings_to_the_same_pack_armed_again_within_one_second(home, one_second):
    assert _arm_paper(home) == 0
    venue = _ArmedAgainDuringEntry(lambda: _arm_again(home))

    assert _tick(home, venue, ENTRY) == 0

    assert venue.done, "the tick entered, and the pack was armed again meanwhile"
    [record] = load_config(home).armed
    assert (record.armed_at_ts, record.owned_qty) == (SAME_SECOND, Decimal(0))


def test_a_run_saved_before_arm_ids_is_never_taken_for_the_same_pack_armed_again(home, one_second):
    legacy = replace(_armed(home, mode="paper"), armed_at_ts=SAME_SECOND)
    save_config(home, Config(armed=[legacy]))
    assert "arm_id" not in _stored_records(home)[0], "an arm saved before arm ids has none"
    stale = load_config(home)

    _arm_again(home)
    armed_again = _config_bytes(home)
    stale.armed[0].entries_paused = True

    with pytest.raises(ConfigConflict):
        save_config(home, stale)
    assert _config_bytes(home) == armed_again


def test_a_config_save_in_another_process_holds_the_file_until_it_is_done(home, monkeypatch):
    from krellbot import config as kb_config

    save_config(home, Config(armed=[_armed(home, mode="live")]))
    before = (home / "config.json").read_bytes()
    hold = (
        "import sys\n"
        "from krellbot import config\n"
        "with config._save_lock(sys.argv[1]):\n"
        "    print('held', flush=True)\n"
        "    sys.stdin.read()\n"
    )
    holder = subprocess.Popen(
        [sys.executable, "-c", hold, str(home)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True
    )
    try:
        assert holder.stdout.readline().strip() == "held"
        monkeypatch.setattr(kb_config, "SAVE_LOCK_TIMEOUT_S", 0.3)
        changed = load_config(home)
        changed.armed[0].entries_paused = True
        with pytest.raises(TimeoutError):
            save_config(home, changed)
        assert (home / "config.json").read_bytes() == before
    finally:
        holder.stdin.close()
        assert holder.wait(10) == 0

    save_config(home, changed)
    assert _arms(home)[(VENUE, "live")].entries_paused is True


def test_prediction_runs_carry_on_beside_read_only_live_state(home, monkeypatch, cannot_manage):
    from dataclasses import replace

    from krellbot.application.prediction_runs import PredictionRuns, tick_scheduled_predictions
    from tests.test_event_paper_ledger import FEES, market
    from tests.test_event_paper_ledger import NOW as MARKET_NOW

    _live_home(home, monkeypatch)
    monkeypatch.delenv("KRELLBOT_PREDICTIONS_OFFLINE", raising=False)
    (home / "run").mkdir(exist_ok=True)
    (home / "run" / "prediction-runs.enabled").write_text("", encoding="utf-8")
    clock = {"ms": MARKET_NOW + 17}

    class PublicData:
        def get_paper_market(self, market_id):
            return replace(market(ticker=market_id, observed_at_ms=clock["ms"]))

        def get_paper_fees(self, market_id):
            return FEES

        def get_book(self, market_id):
            clock["ms"] += 2
            return {
                "provider": "kalshi",
                "market_id": market_id,
                "observed_at_ms": clock["ms"],
                "yes_bids": [{"price": "0.30", "quantity": "9"}],
                "yes_asks": [{"price": "0.41", "quantity": "3"}],
                "no_bids": [],
                "no_asks": [],
            }

    providers = {"kalshi": PublicData()}
    service = PredictionRuns(home, providers, clock_ms=lambda: clock["ms"])
    service.command(
        "arm",
        {
            "run_id": "forecast",
            "provider": "kalshi",
            "market_id": "BINARY",
            "capital": "10.00",
            "quantity": "2.31",
            "minimum_edge": "0.02",
            "probability_yes": "0.77",
            "source": "Synthetic forecast",
            "as_of_ms": MARKET_NOW,
            "expires_at_ms": MARKET_NOW + 1000000,
        },
    )

    assert tick_scheduled_predictions(home, providers=providers, clock_ms=lambda: clock["ms"]) == 0

    [run_row] = service.status()["runs"]
    assert run_row["last_decision"]["status"] == "filled"
    assert live_gate.check_live_send(home, venue=VENUE, pair=PAIR).code == READ_ONLY


def test_an_unreadable_marker_keeps_every_live_venue_read_only(home, monkeypatch, capsys):
    _build(monkeypatch, version=NEWER, paper_only=False)  # even the build that wrote it
    _live_home(home, monkeypatch)
    (home / MARKER).write_bytes(b"{not json")
    before = _snapshot(home)
    venue = _Untouchable()

    assert _tick(home, venue, EXIT) == 1

    out = capsys.readouterr().out
    assert f"live-state marker ({MARKER}) cannot be read" in out
    assert "Any stop resting at your exchange stays there" in out
    assert venue.touched == []
    assert _snapshot(home) == before
    assert live_gate.check_live_send(home, venue=OTHER_VENUE, pair=PAIR).code == READ_ONLY


def test_without_a_marker_a_live_tick_is_gated_as_before(home, monkeypatch, capsys):
    _authorize_live(home, monkeypatch)
    save_config(home, Config(armed=[_armed(home, mode="live")]))
    venue = _Untouchable()

    assert _tick(home, venue, EXIT) == 1

    assert f"live refused: {live_gate.CODE_PAPER_ONLY_RELEASE}" in capsys.readouterr().out
    assert venue.touched == []
    assert not (home / MARKER).exists(), "a build that cannot manage live state writes no marker"


def test_a_build_that_can_manage_the_marker_ticks_live_as_before(home, managing, monkeypatch):
    _live_home(home, monkeypatch)
    venue = _Venue(base=OWNED, resting_stop=ENTRY_STOP)
    venue.mode = "live"

    assert _tick(home, venue, EXIT) == 0

    assert ("order_outcome", _coid("entry", LOST_BAR)) in venue.calls, "the lost order is reconciled"
    assert [c[:2] for c in venue.placed() if c[0] == "exit"] == [("exit", _coid("exit", 4 * H))]
    assert _marker(home)["oldest_build"] == NEWER


# ---- installers -----------------------------------------------------------------------------


def _bash() -> str:
    exe = shutil.which("bash")
    if exe is None:
        pytest.skip("bash is required to exercise the Linux installer")
    return exe


def _linux_host() -> None:
    """The installer reads live state only on Linux.

    Anywhere else it refuses at its platform check before it reads the data
    home, so nothing can be copied over live state there. That refusal is
    pinned in test_signing_claims_are_per_platform.py.
    """
    _bash()
    if not IS_LINUX:
        pytest.skip("the Linux installer refuses other hosts at its platform check, before it reads live state")


def _payload(
    dest: Path,
    *,
    version: str,
    capability: str | None = "live",
    version_exit: int = 0,
    capability_exit: int = 0,
) -> Path:
    """A one-dir payload whose launcher answers ``--version`` and ``--live-capability``.

    With ``capability`` None the launcher does not know the probe, as a build
    from before it would not. Each answer exits with its ``*_exit`` status.
    """
    dest.mkdir(parents=True, exist_ok=True)
    launcher = dest / "krellbot"
    script = f"#!/bin/sh\nif [ \"$1\" = \"--version\" ]; then printf '%s\\n' '{version}'; exit {version_exit}; fi\n"
    if capability is not None:
        script += (
            f"if [ \"$1\" = \"--live-capability\" ]; then printf '%s\\n' '{capability}'; exit {capability_exit}; fi\n"
        )
    launcher.write_text(script + "exit 0\n", encoding="utf-8")
    launcher.chmod(0o755)
    (dest / "_internal").mkdir(exist_ok=True)
    (dest / "_internal" / "runtime.marker").write_text("payload\n", encoding="utf-8")
    helper = dest / "install-krellbot.sh"
    shutil.copyfile(LINUX_INSTALLER, helper)
    helper.chmod(0o755)
    return dest


def _install(payload: Path, user: Path, *, krellbot_home: Path | None = None) -> subprocess.CompletedProcess:
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(user),
        "XDG_DATA_HOME": str(user / ".local" / "share"),
        "XDG_CONFIG_HOME": str(user / ".config"),
        "LANG": "C.UTF-8",
        "TMPDIR": str(user),
    }
    if krellbot_home is not None:
        env["KRELLBOT_HOME"] = str(krellbot_home)
    return subprocess.run(
        [_bash(), str(payload / "install-krellbot.sh")],
        capture_output=True,
        text=True,
        check=False,
        cwd=str(payload),
        env=env,
        timeout=120,
    )


@pytest.mark.parametrize("where", ["default", "krellbot_home"])
def test_the_linux_installer_refuses_an_older_build_over_live_state(tmp_path, where):
    _linux_host()
    user = tmp_path / "user"
    user.mkdir()
    data = user / ".krellbot" if where == "default" else tmp_path / "elsewhere" / "data home"
    data.mkdir(parents=True)
    written = _newer_marker(data, venues={VENUE: ["arm", "position", "stop"], OTHER_VENUE: ["outbox_intent"]})
    payload = _payload(tmp_path / "archive" / "krellbot", version="0.10.0")

    proc = _install(payload, user, krellbot_home=data if where == "krellbot_home" else None)

    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "Install refused:" in proc.stderr
    assert f"only Krellbot {NEWER} or later can manage" in proc.stderr
    assert "this archive is Krellbot 0.10.0" in proc.stderr
    assert f"on {OTHER_VENUE}, {VENUE}" in proc.stderr
    assert "stays there" in proc.stderr
    assert not (user / ".local" / "share" / "Krellbot").exists(), "nothing was copied"
    assert not (user / ".local" / "share" / "applications").exists()
    assert (data / MARKER).read_bytes() == written, "the marker is only read"


@pytest.mark.parametrize("version", ["1.0.0rc1", NEWER, "1.0.0"])
def test_the_linux_installer_installs_a_build_that_can_manage_the_marker(tmp_path, version):
    _linux_host()
    user = tmp_path / "user"
    data = user / ".krellbot"
    data.mkdir(parents=True)
    written = _newer_marker(data)
    payload = _payload(tmp_path / "archive" / "krellbot", version=version)

    proc = _install(payload, user)

    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert (user / ".local" / "share" / "Krellbot" / "krellbot").is_file()
    assert (data / MARKER).read_bytes() == written


@pytest.mark.parametrize(
    ("marker", "version", "words"),
    [
        (b"{not json", "1.0.0", "cannot be read"),
        (None, "not-a-version", "this archive's version (not-a-version) could not be read"),
        (None, "", "this archive's version (unknown) could not be read"),
    ],
)
def test_the_linux_installer_refuses_what_it_cannot_read(tmp_path, marker, version, words):
    _linux_host()
    user = tmp_path / "user"
    data = user / ".krellbot"
    data.mkdir(parents=True)
    if marker is None:
        _newer_marker(data)
    else:
        (data / MARKER).write_bytes(marker)
    payload = _payload(tmp_path / "archive" / "krellbot", version=version)

    proc = _install(payload, user)

    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert words in proc.stderr
    assert "stays there" in proc.stderr
    assert not (user / ".local" / "share" / "Krellbot").exists()


def _tree(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


@pytest.mark.parametrize("version", [NEWER, "1.0.0"])
def test_a_paper_only_build_at_the_required_version_leaves_the_install_untouched(tmp_path, version):
    _linux_host()
    user = tmp_path / "user"
    data = user / ".krellbot"
    data.mkdir(parents=True)
    written = _newer_marker(data)
    assert _install(_payload(tmp_path / "live" / "krellbot", version=NEWER), user).returncode == 0
    installed = _tree(user)
    payload = _payload(tmp_path / "archive" / "krellbot", version=version, capability="paper")

    proc = _install(payload, user)

    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "Install refused:" in proc.stderr
    assert f"this archive is Krellbot {version}, a build that cannot trade live" in proc.stderr
    assert f"only Krellbot {NEWER} or later, with live trading on, can manage" in proc.stderr
    assert "stays there" in proc.stderr
    assert _tree(user) == installed, "nothing was copied, moved or written"
    assert (data / MARKER).read_bytes() == written


@pytest.mark.parametrize("answer", [None, "", "Live", "paper-only"])
def test_the_linux_installer_refuses_a_build_that_cannot_say_it_manages_live_trading(tmp_path, answer):
    _linux_host()
    user = tmp_path / "user"
    data = user / ".krellbot"
    data.mkdir(parents=True)
    _newer_marker(data)
    payload = _payload(tmp_path / "archive" / "krellbot", version="1.0.0", capability=answer)

    proc = _install(payload, user)

    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "this archive (Krellbot 1.0.0) could not say whether it manages live trading" in proc.stderr
    assert "stays there" in proc.stderr
    assert not (user / ".local" / "share" / "Krellbot").exists()


@pytest.mark.parametrize(
    ("probe", "words"),
    [
        ({"capability_exit": 1}, "could not say whether it manages live trading"),
        ({"capability_exit": 124}, "could not say whether it manages live trading"),
        ({"version_exit": 1}, "this archive's version (unknown) could not be read"),
    ],
)
def test_an_answer_counts_only_when_the_launcher_exits_cleanly(tmp_path, probe, words):
    """A launcher that prints the right answer and then fails, or times out, never replaces the install."""
    _linux_host()
    user = tmp_path / "user"
    data = user / ".krellbot"
    data.mkdir(parents=True)
    _newer_marker(data)
    assert _install(_payload(tmp_path / "live" / "krellbot", version=NEWER), user).returncode == 0
    installed = _tree(user)
    payload = _payload(tmp_path / "archive" / "krellbot", version="1.0.0", **probe)

    proc = _install(payload, user)

    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert words in proc.stderr
    assert _tree(user) == installed, "nothing was copied, moved or written"


@pytest.mark.parametrize(("paper_only", "answer"), [(True, "paper"), (False, "live")])
def test_krellbot_answers_the_installers_live_capability_probe_from_its_release_flag(
    tmp_path, monkeypatch, capsys, paper_only, answer
):
    from krellbot import cli
    from krellbot import secrets as kb_secrets

    monkeypatch.setattr(release_policy, "PAPER_ONLY_RELEASE", paper_only)
    monkeypatch.setenv("KRELLBOT_HOME", str(tmp_path / "data home"))
    monkeypatch.setattr(kb_secrets, "migrate_legacy", lambda: pytest.fail("the probe touches no keyring"))

    assert cli.main(["krellbot", "--live-capability"]) == 0

    assert capsys.readouterr().out == f"{answer}\n"
    assert not (tmp_path / "data home").exists(), "the probe reads and writes nothing"


def test_the_linux_installer_compares_versions_as_the_engine_does(tmp_path):
    from krellbot.storage.live_marker import version_key

    script = LINUX_INSTALLER.read_text(encoding="utf-8")
    functions = []
    for name in ("kb_version_split", "kb_version_older"):
        start = script.index(f"{name}() {{")
        functions.append(script[start : script.index("\n}\n", start) + 3])
    versions = ["0.9.7", "0.10.0", "1.0", "1.0.0", "1.0.0-rc.1", "1.0.0rc2", "1.0.0-rc.10", "1.0.0b1", "1.0.1"]
    versions += ["1.0.0a3", "1.0.0-alpha.4", "2", "01.002.0", "nope", "1.0.0.dev1"]
    probe = tmp_path / "probe.sh"
    probe.write_text(
        "set -u\n"
        + "".join(functions)
        + 'for a in "$@"; do for b in "$@"; do kb_version_older "$a" "$b"; printf "%s %s %s\\n" "$a" "$b" "$?"; '
        + "done; done\n",
        encoding="utf-8",
    )
    proc = subprocess.run([_bash(), str(probe), *versions], capture_output=True, text=True, check=True, timeout=60)

    for line in proc.stdout.splitlines():
        a, b, code = line.split(" ")
        ka, kb = version_key(a), version_key(b)
        expected = "2" if ka is None or kb is None else ("0" if ka < kb else "1")
        assert code == expected, line


def test_the_windows_installer_reads_the_marker_and_refuses_an_older_build():
    """Content review only: Windows-native execution is NOT RUN on this host."""
    text = WINDOWS_PS1.read_text(encoding="utf-8")
    low = text.lower()
    guard = low.index("live-state-marker.json")
    assert guard < low.index("robocopy"), "the guard runs before anything is copied"
    assert "'krellbot_home'" in low and "userprofile" in low
    assert "convertfrom-json" in low and ".oldest_build" in low
    assert "& $exe --version" in low
    assert "test-krellbotversionolder $thisbuild $neededbuild" in low
    assert "only krellbot $neededbuild or later can manage" in low and "stays there" in low
    # The data home is only read.
    for line in low.splitlines():
        if "$dataroot" in line or "$livemarker" in line:
            for writer in ("set-content", "out-file", "new-item", "remove-item", "copy-item", "move-item", ">"):
                assert writer not in line.replace("-gt", ""), line


def test_the_windows_installer_refuses_a_paper_only_build():
    """Content review only: Windows-native execution is NOT RUN on this host."""
    low = WINDOWS_PS1.read_text(encoding="utf-8").lower()
    probe = low.index("& $exe --live-capability")
    assert low.index("& $exe --version") < probe < low.index("robocopy"), "probed after the version, before copying"
    assert "$capability -ceq 'paper'" in low and "$capability -cne 'live'" in low
    assert low.count("$lastexitcode -eq 0") == 2, "both answers count only on a clean exit"
    assert "a build that cannot trade live" in low and "could not say whether it manages live trading" in low


def test_the_installers_read_the_file_the_engine_writes():
    from krellbot.storage import live_marker

    assert live_marker.MARKER_FILENAME == MARKER
    for script in (LINUX_INSTALLER, WINDOWS_PS1):
        text = script.read_text(encoding="utf-8")
        assert MARKER in text and "oldest_build" in text, script.name


def test_getting_started_says_downgrading_below_0_10_0_is_unsupported():
    text = " ".join(GETTING_STARTED.read_text(encoding="utf-8").split())
    assert "Builds before `0.10.0` lack this guard, so downgrading below `0.10.0` is unsupported." in text
    assert "`live-state-marker.json`" in text
