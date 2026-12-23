"""Apply a new saved revision to a paper run in one confirmed step.

The strategy comparison ("This revision and what runs") lets the person apply
the revision on screen to the paper run of the same strategy, after they have
seen the diff and confirmed. ``PaperService.apply_revision`` (behind ``POST
/api/v1/paper/apply-revision``) re-arms that run on the same venue and pair
with the new revision: the stop and the start of the run, made as one config
write under the paper command lock and the venue's tick lock, so no tick and no
reader ever finds the run not armed, or armed twice. Pinned here against the
real arm path, the real tick, an in-memory venue and the real paper wallet,
under an isolated home:

- The run keeps the position, the quantity it owns and the resting stop its
  journal records: they belong to the strategy, venue, pair and mode (the
  ownership identity), never to a version. When the tick record of an entry
  is lost after the entry was sent, the journal does not show that position
  and the bar it was bought on has no decision on record. The tick then
  finds the position only through its stop's order id, which hashes the
  version, so while the paper wallet holds it the apply is refused
  (``position_not_journaled``). Once the position is gone with still no
  decision of that bar on record (Close position records none), the next
  check decides that bar again while it is the latest of its candles, and
  under another version's order ids it could buy again, so the apply is
  refused until a check of the run is journaled on that bar or a later one
  (``entry_not_journaled``). Pinned here, through those steps: the entry is
  bought once. The switch itself sends, places and cancels nothing, and a
  resting stop is never lowered; the next tick does what a re-armed run does.
- The run keeps its own settings: its paper balance, a pause on new buys, an
  operator close's hold and its daily loss limit.
- Each refusal changes nothing (config, journal, paper wallet and Outbox stay
  as they were) and says why with a typed code. An order whose outcome is not
  known yet holds the apply until the person resolves it in Operations; the
  apply never resolves, retires or resends it.
- A change of markets or timeframe needs a stop and a start; a live run keeps
  its human arm. The apply replaces only the running revision the person
  compared with: a run switched to another revision since then is refused.
- A tick never sees half an apply: it skips while the apply holds the venue,
  and the apply refuses while a tick runs, or while another paper command
  holds the paper command lock. Under those locks it reads the running
  revision and the paper wallet only as regular files of bounded size, so a
  named pipe in their place never keeps another paper command waiting. A
  paper wallet it cannot read, or journal lines the tick cannot read either,
  refuse the apply with a typed code.
- The route is gated like the other paper commands: session, CSRF, origin,
  host, and the read-only tailnet scope.

Live runs use ``live_capable_release`` as the suite's other live tests do;
``PAPER_ONLY_RELEASE`` stays True in source. No credentials, no orders, no
network, and no number here is market performance.
"""

from __future__ import annotations

import concurrent.futures
import contextlib
import hashlib
import json
import os
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator
from decimal import Decimal
from pathlib import Path

import pytest

from krellbot import config as kb_config
from krellbot import journal as kb_journal
from krellbot import paths as kb_paths
from krellbot import run, secrets
from krellbot.application import live_gate, user_policy
from krellbot.application.paper import (
    PaperService,
    paper_run_stop_times,
    project_forward_paper_ledger,
)
from krellbot.application.strategy import MAX_REVISION_BYTES, StrategyDraftService
from krellbot.config import load_config
from krellbot.execution import obligations as kb_obligations
from krellbot.run.lock import TickLock
from krellbot.run.reconcile import OwnershipIdentity, project_ownership
from krellbot.storage.database import OperationalStore, StoreBusy
from krellbot.venues.paper import PaperVenue, default_rules
from tests.test_ns06_api import TEST_PORT, _bootstrap_and_get_csrf, _build_app, asgi_call
from tests.test_tailnet_session_read_only_scope import _code, _mutating_routes, _serve, _tailnet_session
from tests.test_when_a_revision_change_reaches_a_run import (
    CROSS_AGAIN,
    ENTRY,
    ENTRY_AGAIN,
    EXIT,
    HOLD,
    KRAKEN_KEY,
    KRAKEN_SECRET,
    OTHER_PAIR,
    PAIR,
    VENUE,
    H,
    _bars,
    _decisions,
    _grant,
    _pack,
    _save,
    _tick,
    _trade_only,
    _Venue,
)

ROUTE = "/api/v1/paper/apply-revision"
# The service's clock: later than any arm made with the real clock in these tests.
CLOCK = 1_900_000_000
IDENTITY = OwnershipIdentity(pack_id="rearm-timing", venue=VENUE, pair=PAIR, mode="paper")

pytestmark = pytest.mark.usefixtures("fresh_keyring")


# ---- helpers -----------------------------------------------------------------------


def _path(home: Path, revision_id: str) -> Path:
    path, _pack_body = StrategyDraftService(home=home).pack_for_arm(revision_id)
    return path


def _arm(home: Path, revision_id: str, *, balance: Decimal = Decimal(1000)) -> None:
    result = PaperService(home=home).arm(_path(home, revision_id), venue=VENUE, mode="paper", paper_balance=balance)
    assert result.ok, result


def _apply(home: Path, revision_id: str, *, venue: str = VENUE, pair: str = PAIR, compared_with: str | None = None):
    return _apply_path(home, _path(home, revision_id), venue=venue, pair=pair, compared_with=compared_with)


def _apply_path(home: Path, path: Path, *, venue: str = VENUE, pair: str = PAIR, compared_with: str | None = None):
    """``compared_with`` is the running revision whose changes the person saw; by default, the one that runs now."""
    if compared_with is None:
        armed = kb_config.find_armed(load_config(home), venue, pair)
        compared_with = armed.pack_sha256 if armed is not None else "0" * 64
    return PaperService(home=home, clock=lambda: CLOCK).apply_revision(
        path, venue=venue, pair=pair, running_revision_id=compared_with
    )


def _record(home: Path, pair: str = PAIR) -> kb_config.ArmedPack:
    found = kb_config.find_armed(load_config(home), VENUE, pair)
    assert found is not None
    return found


def _edit_record(home: Path, **fields: object) -> None:
    """Change fields of the armed record as another build or a hand edit would have left them."""
    config = load_config(home)
    record = kb_config.find_armed(config, VENUE, PAIR)
    assert record is not None
    for name, value in fields.items():
        setattr(record, name, value)
    kb_config.save_config(home, config)


def _receipts(home: Path) -> list[dict]:
    return [r["detail"] for r in kb_journal.read_records_lenient(home) if r.get("kind") == "paper_command"]


def _on_disk(home: Path) -> dict[str, object]:
    """Every file under ``home`` by digest, and the Outbox by its rows.

    Lock files (the venue's tick lock, the paper command and config save
    locks) are left out: a command opens them, and they hold no state. The
    Outbox is compared by its rows, since SQLite's own side files change with a
    read.
    """
    files: dict[str, object] = {
        str(p.relative_to(home)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(home.rglob("*"))
        if p.is_file()
        and not p.name.endswith(".lock")
        and p.name != kb_config.SAVE_LOCK_FILENAME
        and not p.name.startswith("ops.sqlite")
    }
    store = home / "ops.sqlite"
    if store.exists():
        try:
            files["ops.sqlite rows"] = OperationalStore(store).read_ledger()
        except Exception:  # noqa: BLE001 - an unreadable store is compared by its bytes
            files["ops.sqlite bytes"] = hashlib.sha256(store.read_bytes()).hexdigest()
    return files


def _unsettled_order(home: Path, coid: str = "lost-reply", *, venue: str | None = VENUE, mode: str = "paper") -> None:
    """An order intent committed to the Outbox whose outcome is not known: its reply was lost."""
    record: dict = {"coid": coid, "body": json.dumps({"kind": "entry", "pair": PAIR}), "sent": False, "mode": mode}
    if venue is not None:
        record["venue"] = venue
    store = OperationalStore(home / "ops.sqlite")
    store.connect()
    with store.transaction() as conn:
        conn.execute("INSERT INTO ledger (kind, payload) VALUES ('outbox', ?)", (json.dumps(record, sort_keys=True),))
        conn.execute("INSERT INTO ledger (kind, payload) VALUES ('needs_reconcile', ?)", (json.dumps({"coid": coid}),))


def _resolve(home: Path, coid: str = "lost-reply") -> None:
    store = OperationalStore(home / "ops.sqlite")
    store.connect()
    with store.transaction() as conn:
        conn.execute("INSERT INTO ledger (kind, payload) VALUES ('intent_resolved', ?)", (json.dumps({"coid": coid}),))


def _armed_and_holding(home: Path) -> tuple[str, _Venue]:
    """A paper run that bought on bar 2 and rests its stop at 6."""
    running = _save(home, _pack(stop_pct=50))
    _arm(home, running)
    venue = _Venue(mode="paper")
    _tick(home, venue, ENTRY)
    assert venue.resting() == [Decimal(6)]
    return running, venue


def _paper_venue(home: Path, closes: tuple[str, ...]) -> PaperVenue:
    return PaperVenue(
        VENUE,
        rules_provider=default_rules,
        candle_reader=lambda _v, _p: _bars(closes),
        home=home,
        starting_cash=Decimal(1000),
    )


def _paper_tick(home: Path, closes: tuple[str, ...]) -> None:
    assert (
        run.tick(venue=VENUE, venue_obj=_paper_venue(home, closes), reader=lambda _v, _p: _bars(closes), home=home) == 0
    )


def _resting(venue: PaperVenue) -> dict[str, Decimal]:
    return {o.coid: o.stop_price for o in venue.snapshot().open_orders if o.stop_price is not None}


# ---- the run keeps its position ---------------------------------------------------


def test_applying_a_revision_switches_the_run_and_keeps_its_position_owned_quantity_and_stop(home: Path) -> None:
    running, venue = _armed_and_holding(home)
    # Sells on any bar that closes above its average: bar 3 does.
    revision = _save(home, _pack(stop_pct=40, exit_rule=["close", ">", "sma"], version="1.1.0"), parent=running)
    [entry] = venue.placed()
    before = _record(home)
    owned = project_ownership(home, IDENTITY)
    assert owned.attributable_qty == entry[2] > 0
    assert before.owned_qty == entry[2]
    calls = list(venue.calls)

    result = _apply(home, revision)

    assert (result.ok, result.code, result.effect) == (True, "revision_applied", "changed")
    assert result.revision_before != result.revision_after
    assert venue.calls == calls, "the switch sends, places and cancels nothing"
    [after] = load_config(home).armed
    assert (after.pack_path, after.pack_sha256, after.pack_version) == (str(_path(home, revision)), revision, "1.1.0")
    assert (after.pack_id, after.venue, after.pair, after.mode) == (before.pack_id, VENUE, PAIR, "paper")
    assert (after.owned_qty, after.starting_cash) == (before.owned_qty, before.starting_cash)
    assert (after.cap, after.stop) == (Decimal(100), Decimal(40))
    # Another run of the same strategy, venue and pair: a new arm time and arm number.
    assert after.armed_at_ts == CLOCK
    assert after.arm_id is not None and int(after.arm_id) == int(before.arm_id or 0) + 1
    assert after.pending_version is None
    assert project_ownership(home, IDENTITY) == owned
    assert venue.resting() == [Decimal(6)]

    # Bar 2 again: decided already, by the revision that ran then.
    _tick(home, venue, ENTRY)
    assert venue.calls == calls
    # Bar 3: the new exit rule sells exactly what the run owned.
    _tick(home, venue, HOLD)
    assert [c[0] for c in venue.placed()] == ["entry", "exit"]
    assert venue.placed()[1][2] == entry[2]
    assert _decisions(home) == [(2, "entry"), (3, "exit")]


def test_applying_a_lower_stop_never_lowers_a_stop_resting_in_the_paper_wallet(home: Path) -> None:
    running = _save(home, _pack(stop_pct=50))
    lower = _save(home, _pack(stop_pct=60, version="1.1.0"), parent=running)
    _arm(home, running)
    # A stop another run left on the pair, lower than this run's and listed before it.
    _paper_venue(home, ENTRY).place_stop("left-on-the-pair", Decimal(10), Decimal(3), pair=PAIR)
    for closes in (ENTRY, HOLD):
        _paper_tick(home, closes)
    before = _resting(_paper_venue(home, HOLD))
    [own] = [coid for coid in before if coid != "left-on-the-pair"]
    assert before[own] == Decimal(6)
    wallet = home / "run" / f"paper-{VENUE}.json"
    held = wallet.read_bytes()

    assert _apply(home, lower).ok
    assert wallet.read_bytes() == held, "the switch touches no order and no balance"

    # The entry rule holds on bar 5, and the new stop would be 14 x 40% = 5.6.
    _paper_tick(home, CROSS_AGAIN)
    after = _resting(_paper_venue(home, CROSS_AGAIN))
    assert _decisions(home)[-1] == (5, "entry")
    assert after[own] == Decimal(6)
    assert set(after) == set(before)
    assert all(after[coid] >= before[coid] for coid in before)


def test_after_an_apply_the_run_raises_its_own_resting_stop_by_the_new_revision(home: Path) -> None:
    running, venue = _armed_and_holding(home)
    higher = _save(home, _pack(stop_pct=40, version="1.1.0"), parent=running)

    assert _apply(home, higher).ok
    # No entry rule on bar 3: the new stop (13 x 60% = 7.8) does not move it.
    _tick(home, venue, HOLD)
    assert venue.resting() == [Decimal(6)]
    # The entry rule holds on bar 5: 14 x 60% = 8.4, on the stop the earlier revision placed.
    _tick(home, venue, CROSS_AGAIN)

    assert [c for c in venue.sent() if c[0] == "raise_stop"] == [("raise_stop", Decimal("8.4"))]
    assert venue.resting() == [Decimal("8.4")]
    assert [c[0] for c in venue.placed()] == ["entry"]


def test_a_second_apply_switches_again_and_the_run_still_keeps_its_position(home: Path) -> None:
    running, venue = _armed_and_holding(home)
    first = _save(home, _pack(stop_pct=40, version="1.1.0"), parent=running)
    second = _save(home, _pack(stop_pct=30, version="1.2.0"), parent=first)
    owned = project_ownership(home, IDENTITY)
    calls = list(venue.calls)

    assert _apply(home, first).ok
    middle = _record(home)
    assert _apply(home, second).ok
    after = _record(home)
    # Back to the revision that ran first.
    assert _apply(home, running).ok
    last = _record(home)

    assert (middle.pack_sha256, after.pack_sha256, last.pack_sha256) == (first, second, running)
    # Within one second, each apply is still another run: the arm number tells them apart.
    assert [int(r.arm_id or 0) for r in (middle, after, last)] == [2, 3, 4]
    assert last.owned_qty == middle.owned_qty == owned.attributable_qty
    assert project_ownership(home, IDENTITY) == owned
    assert venue.calls == calls
    assert [(r["command"], r["outcome"], r["code"]) for r in _receipts(home)] == [
        ("apply_revision", "applied", "revision_applied")
    ] * 3


def test_the_run_keeps_its_balance_pause_close_hold_and_daily_loss_limit(home: Path) -> None:
    running, venue = _armed_and_holding(home)
    revision = _save(home, _pack(stop_pct=40, version="1.1.0"), parent=running)
    service = PaperService(home=home)
    assert service.pause_entries(venue=VENUE, pair=PAIR).ok
    assert service.set_daily_loss_limit(venue=VENUE, pair=PAIR, pct="2.5") == "changed"
    _edit_record(home, closed_by_operator_at=1_700_000_000)
    before = _record(home)

    assert _apply(home, revision).ok

    after = _record(home)
    assert (after.starting_cash, after.entries_paused, after.closed_by_operator_at, after.daily_loss_limit_pct) == (
        before.starting_cash,
        True,
        1_700_000_000,
        Decimal("2.5"),
    )
    # New buys stay held: the entry rule holds on bar 5 and nothing is bought.
    _tick(home, venue, HOLD)
    _tick(home, venue, CROSS_AGAIN)
    assert [c[0] for c in venue.placed()] == ["entry"]


def test_a_version_waiting_on_the_old_record_never_replaces_the_applied_one(home: Path) -> None:
    running, venue = _armed_and_holding(home)
    revision = _save(home, _pack(stop_pct=40, version="1.1.0"), parent=running)
    _edit_record(home, pending_version="0.9.0")

    assert _apply(home, revision).ok
    assert _record(home).pending_version is None
    _tick(home, venue, HOLD)
    assert _record(home).pack_version == "1.1.0"


def test_the_apply_leaves_one_receipt_and_the_ledger_keeps_the_replaced_arm(home: Path) -> None:
    running, _venue = _armed_and_holding(home)
    revision = _save(home, _pack(stop_pct=40, version="1.1.0"), parent=running)
    before = _record(home)

    assert _apply(home, revision).ok

    assert _receipts(home) == [
        {
            "command": "apply_revision",
            "actor": "person",
            "mode": "paper",
            "venue": VENUE,
            "pair": PAIR,
            "pack_id": "rearm-timing",
            "armed_at_ts": before.armed_at_ts,
            "pack_version": "1.0.0",
            "to_armed_at_ts": CLOCK,
            "to_pack_version": "1.1.0",
            "outcome": "applied",
            "code": "revision_applied",
        }
    ]
    arms = [e for e in project_forward_paper_ledger(home)["events"] if e["kind"] == "arm"]
    assert sorted((e["ts"], e["pack"], e["pair"], e["detail"].get("pack_version")) for e in arms) == [
        (before.armed_at_ts, "rearm-timing", PAIR, "1.0.0"),
        (CLOCK, "rearm-timing", PAIR, "1.1.0"),
    ]
    # The run did not stop: Paper runs gives it no end.
    assert paper_run_stop_times(kb_journal.read_records_lenient(home)) == {}


def test_the_apply_writes_config_once_and_a_tick_meanwhile_skips_without_seeing_it(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    running, venue = _armed_and_holding(home)
    revision = _save(home, _pack(stop_pct=40, exit_rule=["close", ">", "sma"], version="1.1.0"), parent=running)
    calls = list(venue.calls)
    journal = [r for r in kb_journal.read_records_lenient(home)]
    written: list[dict] = []
    ticks: list[int] = []
    real_write = kb_paths.atomic_write
    real_save = kb_config.save_config

    def write(path, data, *args, **kwargs):
        if Path(path).name == kb_config.CONFIG_FILENAME:
            written.append(json.loads(data))
        return real_write(path, data, *args, **kwargs)

    def save_between_two_ticks(save_home, config):
        # A tick on the venue right before and right after the apply's write.
        ticks.append(run.tick(venue=VENUE, venue_obj=venue, reader=lambda _v, _p: _bars(HOLD), home=home))
        real_save(save_home, config)
        ticks.append(run.tick(venue=VENUE, venue_obj=venue, reader=lambda _v, _p: _bars(HOLD), home=home))

    monkeypatch.setattr(kb_paths, "atomic_write", write)
    monkeypatch.setattr(kb_config, "save_config", save_between_two_ticks)
    capsys.readouterr()

    assert _apply(home, revision).ok

    monkeypatch.setattr(kb_paths, "atomic_write", real_write)
    monkeypatch.setattr(kb_config, "save_config", real_save)
    assert ticks == [0, 0]
    assert capsys.readouterr().out.count("another tick running") == 2
    assert venue.calls == calls and kb_journal.read_records_lenient(home)[: len(journal)] == journal
    assert [r["kind"] for r in kb_journal.read_records_lenient(home)[len(journal) :]] == ["paper_command"]
    # One write: the record on the venue and pair goes from the run that was to the new one, never none or two.
    [payload] = written
    [record] = [e for e in payload["armed"] if (e["venue"], e["pair"]) == (VENUE, PAIR)]
    assert record["pack_sha256"] == revision
    # Once the apply is done, the next tick runs the new revision.
    _tick(home, venue, HOLD)
    assert [c[0] for c in venue.placed()] == ["entry", "exit"]


# ---- each refusal changes nothing ---------------------------------------------------


def _hold_the_venue(home: Path) -> contextlib.AbstractContextManager:
    @contextlib.contextmanager
    def held() -> Iterator[None]:
        lock = TickLock(home, VENUE)
        assert lock.acquire()
        try:
            yield
        finally:
            lock.release()

    return held()


@contextlib.contextmanager
def _nothing() -> Iterator[None]:
    yield


def _another_paper_command(monkeypatch: pytest.MonkeyPatch) -> None:
    @contextlib.contextmanager
    def busy(_home: Path, *, timeout: float = 5.0) -> Iterator[bool]:
        yield False

    monkeypatch.setattr(kb_config, "_paper_command_transaction", busy)


def _write_pack_file(home: Path, name: str, pack: dict) -> Path:
    path = home / "packs" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(pack), encoding="utf-8")
    return path


REFUSALS = {
    # case: (code, what the home holds besides the run, what to apply)
    "a venue Krellbot does not know": "unknown_venue",
    "nothing armed on that pair": "not_armed",
    "a run that uses another revision than the one compared": "running_revision_changed",
    "a tick running on the venue": "tick_running",
    "another paper command changing the run": "config_busy",
    "an order whose outcome is not known on the venue": "unresolved_order",
    "an order whose outcome and venue are not known": "unresolved_order",
    "an Outbox that cannot be read": "obligations_unavailable",
    "the kill switch engaged": "kill_switch_engaged",
    "another pair": "markets_changed",
    "another venue added to the markets": "markets_changed",
    "another timeframe": "timeframe_changed",
    "another strategy": "different_strategy",
    "the revision that runs now": "revision_already_running",
    "a pack that fails the arm checks": "invalid_pack",
    "a legacy pack": "legacy_pack_not_runnable",
    "a pack file that is not there": "invalid_request",
    "a run with no paper balance": "invalid_balance",
    "a run whose revision cannot be read": "running_pack_unreadable",
    "a run whose revision path no file can have": "running_pack_unreadable",
}


@pytest.mark.parametrize("case", list(REFUSALS))
def test_each_refusal_changes_nothing_and_says_why(home: Path, monkeypatch: pytest.MonkeyPatch, case: str) -> None:
    running, venue = _armed_and_holding(home)
    revision = _save(home, _pack(stop_pct=40, version="1.1.0"), parent=running)
    target = _path(home, revision)
    where = {"venue": VENUE, "pair": PAIR}
    around: contextlib.AbstractContextManager = _nothing()
    if case == "a venue Krellbot does not know":
        where["venue"] = "nowhere"
    elif case == "nothing armed on that pair":
        where["pair"] = OTHER_PAIR
    elif case == "a run that uses another revision than the one compared":
        where["compared_with"] = _save(home, _pack(stop_pct=45, version="1.0.1"), parent=running)
    elif case == "a tick running on the venue":
        around = _hold_the_venue(home)
    elif case == "another paper command changing the run":
        _another_paper_command(monkeypatch)
    elif case == "an order whose outcome is not known on the venue":
        _unsettled_order(home)
    elif case == "an order whose outcome and venue are not known":
        _unsettled_order(home, venue=None)
    elif case == "an Outbox that cannot be read":
        # A late SQLite connection close could otherwise replay the WAL over the damage.
        with contextlib.closing(sqlite3.connect(home / "ops.sqlite")) as db:
            checkpoint = db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
            assert checkpoint == (0, 0, 0)
        (home / "ops.sqlite").write_bytes(b"not a database")
    elif case == "the kill switch engaged":
        live_gate.engage_kill(home, reason="operator stop", now=1_700_000_000)
    elif case == "another pair":
        target = _path(home, _save(home, _pack(pair=OTHER_PAIR), parent=running))
    elif case == "another venue added to the markets":
        markets = [{"venue": VENUE, "pair": PAIR}, {"venue": "coinbase", "pair": "SUI-USD"}]
        target = _path(home, _save(home, _pack(markets=markets), parent=running))
    elif case == "another timeframe":
        target = _path(home, _save(home, _pack(timeframe="4h"), parent=running))
    elif case == "another strategy":
        target = _path(home, _save(home, _pack(id="another-strategy")))
    elif case == "the revision that runs now":
        target = _path(home, running)
    elif case == "a pack that fails the arm checks":
        target = _write_pack_file(home, "broken.json", _pack(entry=["close", "crosses_above", "no_such_indicator"]))
    elif case == "a legacy pack":
        target = _write_pack_file(home, "legacy.json", {"id": "rearm-timing", "public_label": "Old"})
    elif case == "a pack file that is not there":
        target = home / "packs" / "missing.json"
    elif case == "a run with no paper balance":
        _edit_record(home, starting_cash=None)
    elif case == "a run whose revision cannot be read":
        _edit_record(home, pack_path=str(home / "packs" / "gone.json"))
    elif case == "a run whose revision path no file can have":
        _edit_record(home, pack_path=str(_path(home, running)) + "\x00")
    before = _on_disk(home)
    calls = list(venue.calls)

    with around:
        result = _apply_path(home, target, **where)

    assert (result.ok, result.effect, result.code) == (False, "refused", REFUSALS[case])
    assert result.revision_before == result.revision_after
    assert _on_disk(home) == before
    assert venue.calls == calls


def test_an_apply_never_replaces_a_revision_other_than_the_one_compared(home: Path) -> None:
    running, venue = _armed_and_holding(home)
    elsewhere = _save(home, _pack(stop_pct=45, version="1.0.1"), parent=running)
    revision = _save(home, _pack(stop_pct=40, version="1.1.0"), parent=running)
    # Another tab switches the run after this comparison was shown.
    assert _apply(home, elsewhere, compared_with=running).ok
    before = _on_disk(home)
    calls = list(venue.calls)

    stale = _apply(home, revision, compared_with=running)

    assert (stale.ok, stale.effect, stale.code) == (False, "refused", "running_revision_changed")
    assert _on_disk(home) == before
    assert venue.calls == calls
    assert _record(home).pack_sha256 == elsewhere
    # Compared with the revision that runs now, the same revision applies.
    assert _apply(home, revision, compared_with=elsewhere).ok
    assert _record(home).pack_sha256 == revision


def test_an_order_with_no_known_outcome_holds_the_apply_and_is_never_resolved_or_resent(home: Path) -> None:
    running, venue = _armed_and_holding(home)
    revision = _save(home, _pack(stop_pct=40, version="1.1.0"), parent=running)
    _unsettled_order(home)
    outbox = OperationalStore(home / "ops.sqlite").read_ledger()
    calls = list(venue.calls)

    refused = _apply(home, revision)

    assert refused.code == "unresolved_order"
    assert OperationalStore(home / "ops.sqlite").read_ledger() == outbox
    assert venue.calls == calls
    assert _record(home).pack_sha256 == running
    # Once the person resolves it in Operations, the same apply goes through.
    _resolve(home)
    assert _apply(home, revision).ok
    assert OperationalStore(home / "ops.sqlite").read_ledger()[: len(outbox)] == outbox
    assert venue.calls == calls


def test_an_order_held_on_another_venue_or_live_does_not_hold_this_paper_run(home: Path) -> None:
    running, _venue = _armed_and_holding(home)
    revision = _save(home, _pack(stop_pct=40, version="1.1.0"), parent=running)
    _unsettled_order(home, "on-coinbase", venue="coinbase")
    _unsettled_order(home, "live-on-kraken", mode="live")
    outbox = OperationalStore(home / "ops.sqlite").read_ledger()

    assert _apply(home, revision).ok
    assert OperationalStore(home / "ops.sqlite").read_ledger() == outbox


def test_the_apply_counts_the_replaced_runs_reservation_once(home: Path) -> None:
    # Two runs that each reserve half of the paper balance.
    running = _save(home, _pack(cap=50))
    other_pair = _save(home, _pack(cap=50, pair=OTHER_PAIR), parent=running)
    _arm(home, running)
    _arm(home, other_pair)
    same_cap = _save(home, _pack(cap=50, stop_pct=40, version="1.1.0"), parent=running)
    larger = _save(home, _pack(cap=60, version="1.2.0"), parent=running)
    before = _on_disk(home)

    refused = _apply(home, larger)

    assert (refused.ok, refused.code) == (False, "over_reserved")
    assert _on_disk(home) == before
    # The run's own half is replaced, not counted twice.
    assert _apply(home, same_cap).ok
    assert _record(home).pack_sha256 == same_cap


def test_a_cap_that_cannot_meet_the_pair_minimum_is_refused(home: Path) -> None:
    running = _save(home, _pack(cap=100))
    tiny = _save(home, _pack(cap=1, version="1.1.0"), parent=running)
    # 40 x 1% = 0.4: under the 0.5 an order needs.
    _arm(home, running, balance=Decimal(40))
    before = _on_disk(home)

    result = _apply(home, tiny)

    assert (result.ok, result.code) == (False, "minimum_not_met")
    assert _on_disk(home) == before


def test_a_policy_that_denies_paper_arms_refuses_and_journals_only_its_own_record(home: Path) -> None:
    running, _venue = _armed_and_holding(home)
    revision = _save(home, _pack(stop_pct=40, version="1.1.0"), parent=running)
    user_policy.save_policy(
        home, {"schema_version": "1", "allow_paper_arm": False, "allow_live": False, "allow_key_export": False}
    )
    config = kb_config.config_path(home).read_bytes()
    journal = kb_journal.read_records_lenient(home)

    result = _apply(home, revision)

    assert (result.ok, result.code) == (False, "user_policy_denied")
    assert kb_config.config_path(home).read_bytes() == config
    records = kb_journal.read_records_lenient(home)
    assert records[: len(journal)] == journal
    [added] = records[len(journal) :]
    assert added["kind"] == "user_policy"
    assert (added["detail"]["action"], added["detail"]["code"]) == ("paper_arm", "user_policy_denied")


def test_a_live_run_keeps_its_human_arm(home: Path, live_capable_release, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "1")
    _grant(home, PAIR)
    secrets.store(VENUE, KRAKEN_KEY, KRAKEN_SECRET)
    running = _save(home, _pack())
    revision = _save(home, _pack(stop_pct=40, version="1.1.0"), parent=running)
    assert (
        run.arm_pack(
            _path(home, running), venue=VENUE, mode="live", key_check=_trade_only, home=home, skip_confirm=True
        )
        == 0
    )
    before = _on_disk(home)

    result = _apply(home, revision)

    assert (result.ok, result.code) == (False, "stored_mode_not_paper")
    assert _on_disk(home) == before
    assert _record(home).mode == "live"


# ---- a position only the running revision's resting stop shows ----------------------


def _a_check_whose_record_is_lost(home: Path, closes: tuple[str, ...], *, prices: tuple[str, ...] = ()) -> None:
    """A check of the bars ``closes`` (the paper wallet's candles: ``prices``) whose tick record is lost: the disk is full."""
    real = kb_journal.append

    def sink(record: dict) -> Path:
        if record.get("kind") == "tick":
            raise OSError(28, "No space left on device")
        return real(record)

    with pytest.raises(OSError):
        run.tick(
            venue=VENUE,
            venue_obj=_paper_venue(home, prices or closes),
            reader=lambda _v, _p: _bars(closes),
            home=home,
            journal_sink=sink,
        )


def _lose_the_entry_record(home: Path) -> None:
    """Bar 2 buys into the paper wallet and rests its stop, then its tick record is lost (the disk is full)."""
    _a_check_whose_record_is_lost(home, ENTRY)


def _wallet(home: Path) -> dict:
    return json.loads((home / "run" / f"paper-{VENUE}.json").read_text(encoding="utf-8"))


def _buys(home: Path) -> list[dict]:
    return [f for f in _wallet(home)["recent_fills"] if f["side"] == "buy"]


@pytest.mark.parametrize("applies", [False, True], ids=["the run keeps its revision", "the person applies one"])
def test_a_position_whose_tick_record_was_lost_is_bought_once(home: Path, applies: bool) -> None:
    running = _save(home, _pack(cap=40))
    newer = _save(home, _pack(cap=40, stop_pct=40, version="1.1.0"), parent=running)
    _arm(home, running)
    _lose_the_entry_record(home)
    [bought] = _buys(home)
    # The journal shows nothing; only the stop resting under the running revision's order id shows the position.
    assert project_ownership(home, IDENTITY).attributable_qty == 0
    result = None
    if applies:
        before = _on_disk(home)
        result = _apply(home, newer)
        unchanged = _on_disk(home) == before

    for closes in (ENTRY, HOLD):
        _paper_tick(home, closes)

    assert _buys(home) == [bought], "one entry, bought once"
    if result is not None:
        assert (result.ok, result.effect, result.code) == (False, "refused", "position_not_journaled")
        assert unchanged
        assert _record(home).pack_sha256 == running


def _sells(home: Path) -> list[Decimal]:
    return [Decimal(f["qty"]) for f in _wallet(home)["recent_fills"] if f["side"] == "sell"]


def _closed_by_the_person(home: Path, closes: tuple[str, ...] = HOLD) -> None:
    """Close position, while the latest closed bar is the last of ``closes``: its record names that bar."""
    closed = run.close_position(
        venue=VENUE,
        pair=PAIR,
        confirmation=PAIR,
        open_venue=lambda _armed: (_paper_venue(home, closes), lambda _v, _p: _bars(closes)),
        home=home,
    )
    assert (closed.ok, closed.code) == (True, "position_closed")


# Each way a run that holds a position only its resting stop shows ends up holding nothing.
FLAT = {
    "the exit rule sells it": lambda home: _paper_tick(home, EXIT),
    "its stop fills": lambda home: _paper_tick(home, (*HOLD, "5")),
    "the person closes the position": _closed_by_the_person,
}


@pytest.mark.parametrize("how", list(FLAT))
def test_after_that_refusal_no_tick_journals_the_position_and_the_apply_waits_until_the_run_holds_nothing(
    home: Path, how: str
) -> None:
    running = _save(home, _pack(cap=40))
    newer = _save(home, _pack(cap=40, stop_pct=40, version="1.1.0"), parent=running)
    _arm(home, running)
    _lose_the_entry_record(home)
    [bought] = _buys(home)

    # Each tick of the running revision finds the position by its stop again, and none journals it.
    for closes in (ENTRY, HOLD):
        assert _apply(home, newer).code == "position_not_journaled"
        _paper_tick(home, closes)
        assert project_ownership(home, IDENTITY).attributable_qty == 0
    assert _apply(home, newer).code == "position_not_journaled"

    FLAT[how](home)

    assert _sells(home) == [Decimal(bought["qty"])], "what was bought is sold, once"
    result = _apply(home, newer)
    assert (result.ok, result.code) == (True, "revision_applied")
    assert _buys(home) == [bought]


def test_a_revision_of_the_same_version_finds_the_same_stop_and_applies(home: Path) -> None:
    # The client order ids hash the version, not the cap: the new record finds the stop the old one rested.
    running = _save(home, _pack(cap=40))
    same_version = _save(home, _pack(cap=30, stop_pct=40), parent=running)
    _arm(home, running)
    _lose_the_entry_record(home)
    [bought] = _buys(home)

    result = _apply(home, same_version)

    assert (result.ok, result.code) == (True, "revision_applied")
    assert (_record(home).pack_version, _record(home).cap) == ("1.0.0", Decimal(30))
    for closes in (ENTRY, HOLD):
        _paper_tick(home, closes)
    assert _buys(home) == [bought]


# ---- an entry whose bar has no decision on record ------------------------------------


def _resumed(home: Path) -> None:
    assert PaperService(home=home).resume_entries(venue=VENUE, pair=PAIR).code == "entries_resumed"


# The bar Close position's record names: the entry's own bar, or a later one.
CLOSED_ON = {"the entry's bar": ENTRY, "a later bar": HOLD}


@pytest.mark.parametrize("closed_on", list(CLOSED_ON))
def test_once_close_position_sold_a_position_whose_tick_record_was_lost_the_apply_waits_for_the_runs_next_check(
    home: Path, closed_on: str
) -> None:
    running = _save(home, _pack(cap=40))
    newer = _save(home, _pack(cap=40, stop_pct=40, version="1.1.0"), parent=running)
    _arm(home, running)
    _lose_the_entry_record(home)
    [bought] = _buys(home)
    assert _apply(home, newer).code == "position_not_journaled"
    _closed_by_the_person(home, CLOSED_ON[closed_on])
    assert _sells(home) == [Decimal(bought["qty"])]
    before = _on_disk(home)

    result = _apply(home, newer)

    # Bar 2 has no decision on record (a close is not one), so the next check decides it again.
    assert (result.ok, result.effect, result.code) == (False, "refused", "entry_not_journaled")
    assert _on_disk(home) == before
    assert _record(home).pack_sha256 == running
    _resumed(home)
    # Under the version that bought, the Outbox finds bar 2's entry already sent: nothing is bought.
    _paper_tick(home, ENTRY)
    assert _buys(home) == [bought]
    result = _apply(home, newer)
    assert (result.ok, result.code) == (True, "revision_applied")
    for closes in (ENTRY, HOLD):
        _paper_tick(home, closes)
    assert _buys(home) == [bought], "one entry on bar 2, bought once"


def test_once_a_second_lost_check_filled_the_stop_the_apply_waits_for_the_runs_next_check(home: Path) -> None:
    running = _save(home, _pack(cap=40))
    newer = _save(home, _pack(cap=40, stop_pct=40, version="1.1.0"), parent=running)
    _arm(home, running)
    _lose_the_entry_record(home)
    [bought] = _buys(home)
    # The disk is still full: the next check, of bar 2 again, fills the stop on the newer bar the
    # paper wallet reads (its low reaches 6), and its record is lost too.
    _a_check_whose_record_is_lost(home, ENTRY, prices=(*ENTRY, "5"))
    assert _sells(home) == [Decimal(bought["qty"])]
    before = _on_disk(home)

    result = _apply(home, newer)

    assert (result.ok, result.effect, result.code) == (False, "refused", "entry_not_journaled")
    assert _on_disk(home) == before
    _paper_tick(home, ENTRY)
    result = _apply(home, newer)
    assert (result.ok, result.code) == (True, "revision_applied")
    for closes in (ENTRY, HOLD):
        _paper_tick(home, closes)
    assert _buys(home) == [bought], "one entry on bar 2, bought once"


# The run's next check after Close position: of the entry's bar again, or of a later one.
NEXT_CHECK = {"of the entry's bar": ENTRY, "of a later bar": HOLD}


@pytest.mark.parametrize("next_check", list(NEXT_CHECK))
def test_that_refusal_ends_once_a_check_of_the_run_is_journaled(home: Path, next_check: str) -> None:
    running = _save(home, _pack(cap=40))
    newer = _save(home, _pack(cap=40, stop_pct=40, version="1.1.0"), parent=running)
    _arm(home, running)
    _lose_the_entry_record(home)
    [bought] = _buys(home)
    _closed_by_the_person(home, ENTRY)
    assert _apply(home, newer).code == "entry_not_journaled"

    # Close position's hold keeps new buys off; the check still decides its bar and journals it.
    _paper_tick(home, NEXT_CHECK[next_check])

    result = _apply(home, newer)
    assert (result.ok, result.code) == (True, "revision_applied")
    _resumed(home)
    for closes in (HOLD, EXIT):
        _paper_tick(home, closes)
    assert _buys(home) == [bought]


# Tick records on bar 3 that are not a decision of this run: what each names.
NOT_THE_RUNS_CHECK = {
    "a check on another pair": {"venue": VENUE, "pack": "rearm-timing", "pair": OTHER_PAIR, "reason": "flat"},
    "a check on another venue": {"venue": "coinbase", "pack": "rearm-timing", "pair": PAIR, "reason": "flat"},
    "a check of another strategy": {"venue": VENUE, "pack": "another-strategy", "pair": PAIR, "reason": "flat"},
    "an order outcome reconciled": {"venue": VENUE, "pack": "rearm-timing", "pair": PAIR, "reason": "reconciled"},
}


@pytest.mark.parametrize("names", list(NOT_THE_RUNS_CHECK))
def test_only_a_later_check_of_the_run_itself_ends_that_refusal(home: Path, names: str) -> None:
    running = _save(home, _pack(cap=40))
    newer = _save(home, _pack(cap=40, stop_pct=40, version="1.1.0"), parent=running)
    _arm(home, running)
    _lose_the_entry_record(home)
    _closed_by_the_person(home, ENTRY)
    record = NOT_THE_RUNS_CHECK[names]
    line = {
        "ts": 1,
        "kind": "tick",
        "venue": record["venue"],
        "pack": record["pack"],
        "bar_ts": 3 * H,
        "detail": {"pair": record["pair"], "reason": record["reason"]},
    }
    _an_earlier_journal_file(home, json.dumps(line).encode() + b"\n")

    result = _apply(home, newer)

    assert (result.ok, result.code) == (False, "entry_not_journaled")


def test_the_refusal_follows_the_runs_last_entry(home: Path) -> None:
    running = _save(home, _pack(cap=40))
    newer = _save(home, _pack(cap=40, stop_pct=40, version="1.1.0"), parent=running)
    _arm(home, running)
    # Bought on bar 2 and sold on bar 4, both on record; bar 5 buys again and its record is lost.
    for closes in (ENTRY, HOLD, EXIT):
        _paper_tick(home, closes)
    _a_check_whose_record_is_lost(home, ENTRY_AGAIN)
    _closed_by_the_person(home, ENTRY_AGAIN)
    assert len(_buys(home)) == 2

    result = _apply(home, newer)

    assert (result.ok, result.code) == (False, "entry_not_journaled")
    _resumed(home)
    _paper_tick(home, ENTRY_AGAIN)
    assert len(_buys(home)) == 2


@pytest.mark.parametrize("closed", [False, True], ids=["while the run holds it", "after Close position"])
def test_an_entry_whose_tick_record_was_journaled_never_holds_the_apply(home: Path, closed: bool) -> None:
    running = _save(home, _pack(cap=40))
    newer = _save(home, _pack(cap=40, stop_pct=40, version="1.1.0"), parent=running)
    _arm(home, running)
    _paper_tick(home, ENTRY)
    [bought] = _buys(home)
    if closed:
        _closed_by_the_person(home, ENTRY)

    result = _apply(home, newer)

    assert (result.ok, result.code) == (True, "revision_applied")
    if closed:
        _resumed(home)
    for closes in (ENTRY, HOLD):
        _paper_tick(home, closes)
    assert _buys(home) == [bought]


def test_once_close_position_sold_it_a_revision_of_the_same_version_applies_and_buys_nothing_again(
    home: Path,
) -> None:
    running = _save(home, _pack(cap=40))
    same_version = _save(home, _pack(cap=30, stop_pct=40), parent=running)
    _arm(home, running)
    _lose_the_entry_record(home)
    [bought] = _buys(home)
    _closed_by_the_person(home, ENTRY)

    result = _apply(home, same_version)

    # Its order ids hash the same version: deciding bar 2 again, the Outbox finds its entry already sent.
    assert (result.ok, result.code) == (True, "revision_applied")
    _resumed(home)
    for closes in (ENTRY, HOLD):
        _paper_tick(home, closes)
    assert _buys(home) == [bought]


def _a_check_of_bars_from(home: Path, first_bar: int, closes: tuple[str, ...]) -> None:
    """A check whose candles start at ``first_bar``; the paper wallet reads every bar of ``closes``."""
    window = _bars(closes)[first_bar:]
    assert run.tick(venue=VENUE, venue_obj=_paper_venue(home, closes), reader=lambda _v, _p: window, home=home) == 0


def test_a_position_whose_bar_left_the_ticks_candles_holds_the_apply_until_its_stop_fills(home: Path) -> None:
    running = _save(home, _pack(cap=40))
    newer = _save(home, _pack(cap=40, stop_pct=40, version="1.1.0"), parent=running)
    _arm(home, running)
    _lose_the_entry_record(home)
    [bought] = _buys(home)
    later = (*HOLD, "13", "13", "13")
    # A check of bars 3 to 6 only: bar 2, the entry's, is no longer among the candles the tick reads,
    # and the stop still rests in the paper wallet under the running version's order id.
    _a_check_of_bars_from(home, 3, later)
    assert _apply(home, newer).code == "position_not_journaled"

    # Bar 7 falls to the stop.
    _a_check_of_bars_from(home, 4, (*later, "5"))
    assert _sells(home) == [Decimal(bought["qty"])]

    result = _apply(home, newer)
    assert (result.ok, result.code) == (True, "revision_applied")
    assert _buys(home) == [bought]


def test_the_position_check_reads_the_pairs_base_asset_in_the_paper_wallet(home: Path) -> None:
    running = _save(home, _pack(cap=40))
    newer = _save(home, _pack(cap=40, stop_pct=40, version="1.1.0"), parent=running)
    _arm(home, running)
    _lose_the_entry_record(home)
    # The wallet holds no SUI any more, though the stop still rests: the tick owns nothing there.
    _wallet_edit(lambda state: state["balances"].update(SUI="0"))(home / "run" / f"paper-{VENUE}.json")

    result = _apply(home, newer)

    # No position to lose; bar 2 still has no decision on record.
    assert (result.ok, result.code) == (False, "entry_not_journaled")


def _finished(future: concurrent.futures.Future, *, pipe: Path, seconds: float) -> object:
    """``future``'s answer. Past ``seconds``, ``pipe`` is opened for writing and closed until it is done.

    A thread that opened the named pipe to read waits for a writer for ever;
    the writer's close gives it the end of the file, so the thread ends and
    the test fails on its timing instead of hanging.
    """
    concurrent.futures.wait([future], timeout=seconds)
    while not future.done():
        with contextlib.suppress(OSError):
            os.close(os.open(pipe, os.O_WRONLY | os.O_NONBLOCK))
        concurrent.futures.wait([future], timeout=0.1)
    return future.result()


def _a_named_pipe(path: Path) -> None:
    if not hasattr(os, "mkfifo"):
        pytest.skip("named pipes are a POSIX file type")
    path.unlink(missing_ok=True)
    os.mkfifo(path)


def _wallet_edit(change: Callable[[dict], None]) -> Callable[[Path], None]:
    def edit(path: Path) -> None:
        state = json.loads(path.read_text(encoding="utf-8"))
        change(state)
        path.write_text(json.dumps(state), encoding="utf-8")

    return edit


def _its_stop_filled_for_nan(state: dict) -> None:
    """The run's resting stop filled, and the fill's quantity reads NaN."""
    [stop] = state["open_orders"]
    state["open_orders"] = []
    state["recent_fills"].append(
        {
            "id": "stop-SUIUSD-10800000",
            "coid": "stop-SUIUSD-10800000",
            "order_coid": stop["coid"],
            "pair": PAIR,
            "side": "sell",
            "qty": "NaN",
            "price": "6",
            "ts_ms": 1,
        }
    )


# How the paper wallet is left, and what the apply answers.
WALLETS: dict[str, tuple[Callable[[Path], None], str]] = {
    "a directory": (lambda path: (path.unlink(), path.mkdir()), "paper_wallet_unreadable"),
    "a named pipe": (_a_named_pipe, "paper_wallet_unreadable"),
    "an order quantity that is not a number": (
        _wallet_edit(lambda state: state["open_orders"][0].update(qty="a lot")),
        "paper_wallet_unreadable",
    ),
    "orders that are not a list": (
        _wallet_edit(lambda state: state.update(open_orders=None)),
        "paper_wallet_unreadable",
    ),
    "bytes that are not UTF-8": (lambda path: path.write_bytes(b"\xff" + path.read_bytes()), "paper_wallet_unreadable"),
    "a fill quantity that is NaN": (
        _wallet_edit(lambda state: state["recent_fills"][0].update(qty="NaN")),
        "paper_wallet_unreadable",
    ),
    "the run's stop filled for a quantity that is NaN": (
        _wallet_edit(_its_stop_filled_for_nan),
        "paper_wallet_unreadable",
    ),
    "a fill price that is not finite": (
        _wallet_edit(lambda state: state["recent_fills"][0].update(price="Infinity")),
        "paper_wallet_unreadable",
    ),
    "an order quantity that is NaN": (
        _wallet_edit(lambda state: state["open_orders"][0].update(qty="NaN")),
        "paper_wallet_unreadable",
    ),
    "a stop price that is not finite": (
        _wallet_edit(lambda state: state["open_orders"][0].update(stop_price="-Infinity")),
        "paper_wallet_unreadable",
    ),
    "a balance that is not finite": (
        _wallet_edit(lambda state: state["balances"].update(SUI="Infinity")),
        "paper_wallet_unreadable",
    ),
    # 64 MiB is the bound; the file is sparse, so the test writes no 64 MiB.
    "a file one byte over the size bound": (
        lambda path: os.truncate(path, 64 * 1024 * 1024 + 1),
        "paper_wallet_unreadable",
    ),
    # The venue loads a wallet that is not JSON as an empty one: no order id to find, so nothing is lost.
    "text that is not JSON": (lambda path: path.write_text("{", encoding="utf-8"), "revision_applied"),
}


@pytest.mark.parametrize("case", list(WALLETS))
def test_a_paper_wallet_the_check_cannot_read_refuses_the_apply_and_changes_nothing(home: Path, case: str) -> None:
    running = _save(home, _pack(cap=40))
    newer = _save(home, _pack(cap=40, stop_pct=40, version="1.1.0"), parent=running)
    _arm(home, running)
    _paper_tick(home, ENTRY)
    leave, code = WALLETS[case]
    wallet = home / "run" / f"paper-{VENUE}.json"
    leave(wallet)
    before = _on_disk(home)

    pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    try:
        result = _finished(pool.submit(_apply, home, newer), pipe=wallet, seconds=10)
    finally:
        pool.shutdown(wait=True)

    assert result.code == code
    if code != "revision_applied":
        assert (result.ok, result.effect) == (False, "refused")
        assert _on_disk(home) == before
        assert _record(home).pack_sha256 == running


def test_an_outbox_that_cannot_be_read_for_the_position_check_refuses_the_apply(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    running = _save(home, _pack(cap=40))
    newer = _save(home, _pack(cap=40, stop_pct=40, version="1.1.0"), parent=running)
    _arm(home, running)
    _paper_tick(home, ENTRY)
    before = _on_disk(home)
    # The Outbox is read for unresolved orders, then cannot be read again.
    read_obligations = kb_obligations.read_obligations
    read_ledger = OperationalStore.read_ledger
    obligations_read: list[bool] = []

    def obligations_then_busy(at: Path) -> kb_obligations.ObligationsView:
        view = read_obligations(at)
        obligations_read.append(True)
        return view

    def ledger(store: OperationalStore) -> list[tuple[int, str, str]]:
        if obligations_read:
            raise StoreBusy("store busy: database is locked")
        return read_ledger(store)

    monkeypatch.setattr(kb_obligations, "read_obligations", obligations_then_busy)
    monkeypatch.setattr(OperationalStore, "read_ledger", ledger)

    result = _apply(home, newer)

    monkeypatch.undo()
    assert obligations_read == [True]
    assert (result.ok, result.effect, result.code) == (False, "refused", "obligations_unavailable")
    assert _on_disk(home) == before


def _an_earlier_journal_file(home: Path, data: bytes) -> None:
    """A journal file read before the run's own records (journal files are read in name order)."""
    (home / "journal" / "2000-01.jsonl").write_bytes(data)


# How the journal is left: what the tick cannot read either.
JOURNALS: dict[str, Callable[[Path], None]] = {
    "a journal file that is not UTF-8": lambda home: _an_earlier_journal_file(home, b"\xff\n"),
    "a tick record of the run that names no bar": lambda home: _an_earlier_journal_file(
        home,
        json.dumps(
            {"ts": 1, "kind": "tick", "venue": VENUE, "pack": "rearm-timing", "bar_ts": None, "detail": {"pair": PAIR}}
        ).encode()
        + b"\n",
    ),
}


@pytest.mark.parametrize("case", list(JOURNALS))
def test_a_journal_the_check_cannot_read_refuses_the_apply_and_changes_nothing(home: Path, case: str) -> None:
    running = _save(home, _pack(cap=40))
    newer = _save(home, _pack(cap=40, stop_pct=40, version="1.1.0"), parent=running)
    _arm(home, running)
    _paper_tick(home, ENTRY)
    JOURNALS[case](home)
    before = _on_disk(home)

    result = _apply(home, newer)

    assert (result.ok, result.effect, result.code) == (False, "refused", "journal_unreadable")
    assert _on_disk(home) == before
    assert _record(home).pack_sha256 == running


# ---- the locks it holds, and what it reads under them --------------------------------


def test_a_named_pipe_in_place_of_the_running_revision_is_refused_without_holding_other_paper_commands(
    home: Path,
) -> None:
    running = _save(home, _pack(cap=50))
    other = _save(home, _pack(cap=50, pair=OTHER_PAIR), parent=running)
    revision = _save(home, _pack(cap=50, stop_pct=40, version="1.1.0"), parent=running)
    _arm(home, running)
    _arm(home, other)
    pipe = home / "packs" / "running.json"
    pipe.parent.mkdir(parents=True, exist_ok=True)
    _a_named_pipe(pipe)
    _edit_record(home, pack_path=str(pipe))

    pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    started = time.monotonic()
    try:
        applying = pool.submit(_apply, home, revision)
        # Another paper command, on another run, while the apply runs.
        paused = PaperService(home=home).pause_entries(venue=VENUE, pair=OTHER_PAIR)
        result = _finished(applying, pipe=pipe, seconds=10)
        waited = time.monotonic() - started
    finally:
        pool.shutdown(wait=True)

    assert (result.ok, result.effect, result.code) == (False, "refused", "running_pack_unreadable")
    assert waited < 5, "neither waited on the pipe, nor on the other for the paper command lock"
    assert (paused.ok, paused.code) == (True, "entries_paused")
    assert (_record(home).pack_path, _record(home).pack_sha256) == (str(pipe), running)


def test_a_running_revision_file_over_the_revision_size_bound_is_refused_as_unreadable(home: Path) -> None:
    running, venue = _armed_and_holding(home)
    revision = _save(home, _pack(stop_pct=40, version="1.1.0"), parent=running)
    # The running revision padded past the bound with spaces, which JSON allows: read whole, it would parse.
    text = _path(home, running).read_bytes()
    large = home / "packs" / "running.json"
    large.parent.mkdir(parents=True, exist_ok=True)
    large.write_bytes(text + b" " * (MAX_REVISION_BYTES + 1 - len(text)))
    _edit_record(home, pack_path=str(large))
    before = _on_disk(home)
    calls = list(venue.calls)

    result = _apply(home, revision)

    assert (result.ok, result.effect, result.code) == (False, "refused", "running_pack_unreadable")
    assert _on_disk(home) == before
    assert venue.calls == calls
    assert _record(home).pack_sha256 == running


def test_the_running_revision_is_read_at_its_path_as_the_tick_reads_it(home: Path) -> None:
    # Its exit rule holds on any bar that closes above its average, as bars 2 and 3 do; the
    # other revision's exit rule holds on neither.
    running = _save(home, _pack(stop_pct=50, exit_rule=["close", ">", "sma"]))
    revision = _save(home, _pack(stop_pct=40, version="1.1.0"), parent=running)
    _arm(home, running)
    venue = _Venue(mode="paper")
    _tick(home, venue, ENTRY)
    # A hand edit left a trailing slash: the tick still reads the running revision's rules there.
    _edit_record(home, pack_path=str(_path(home, running)) + "/")
    _tick(home, venue, HOLD)
    assert _decisions(home) == [(2, "exit"), (3, "exit")]

    result = _apply(home, revision)

    assert (result.ok, result.code) == (True, "revision_applied")


@contextlib.contextmanager
def _another_paper_command_holding_its_lock(home: Path) -> Iterator[None]:
    """Another paper command, on another thread, holds the real paper command lock until the block ends."""
    holding = threading.Event()
    done = threading.Event()

    def hold() -> None:
        with kb_config._paper_command_transaction(home) as acquired:
            if acquired:
                holding.set()
                done.wait(timeout=60)

    thread = threading.Thread(target=hold)
    thread.start()
    try:
        assert holding.wait(timeout=10), "the other command never took the lock"
        yield
    finally:
        done.set()
        thread.join(timeout=60)


def test_another_paper_command_holding_its_lock_refuses_the_apply_and_changes_nothing(home: Path) -> None:
    running, venue = _armed_and_holding(home)
    revision = _save(home, _pack(stop_pct=40, version="1.1.0"), parent=running)
    before = _on_disk(home)
    calls = list(venue.calls)

    with _another_paper_command_holding_its_lock(home):
        result = _apply(home, revision)

    assert (result.ok, result.effect, result.code) == (False, "refused", "config_busy")
    assert _on_disk(home) == before
    assert venue.calls == calls
    # Once the other command lets go, the same apply goes through.
    assert _apply(home, revision).ok


def test_a_save_another_writer_conflicts_with_is_config_busy_and_changes_nothing(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    running, _venue = _armed_and_holding(home)
    revision = _save(home, _pack(stop_pct=40, version="1.1.0"), parent=running)
    before = _on_disk(home)

    def armed_meanwhile(_home: Path, _config: kb_config.Config) -> None:
        raise kb_config.ConfigConflict(VENUE, PAIR, "armed again by another writer")

    monkeypatch.setattr(kb_config, "save_config", armed_meanwhile)
    result = _apply(home, revision)
    monkeypatch.undo()

    assert (result.ok, result.effect, result.code) == (False, "refused", "config_busy")
    assert _on_disk(home) == before
    assert _receipts(home) == []


# ---- what the new record takes from the revision, and what from the run --------------


@pytest.mark.parametrize(("running_cap", "applied_cap"), [(40, 20), (20, 40)], ids=["lowered", "raised"])
def test_the_applied_revisions_cap_sizes_the_next_entry_and_the_run_keeps_its_own_balance(
    home: Path, tmp_path_factory: pytest.TempPathFactory, running_cap: int, applied_cap: int
) -> None:
    running = _save(home, _pack(cap=running_cap))
    applied = _save(home, _pack(cap=applied_cap, version="1.1.0"), parent=running)
    _arm(home, running, balance=Decimal(2500))

    assert _apply(home, applied).ok
    assert (_record(home).cap, _record(home).starting_cash) == (Decimal(applied_cap), Decimal(2500))
    _paper_tick(home, ENTRY)

    # What a run armed with that revision from the start buys on the same bar from the same wallet.
    fresh = tmp_path_factory.mktemp("armed-from-the-start")
    _arm(fresh, _save(fresh, _pack(cap=applied_cap, version="1.1.0")))
    _paper_tick(fresh, ENTRY)
    [bought] = _buys(home)
    [expected] = _buys(fresh)
    assert (bought["qty"], bought["price"]) == (expected["qty"], expected["price"])
    # The applied cap's share of the wallet's 1000, lowered or raised: never the replaced revision's.
    spent = Decimal(bought["qty"]) * Decimal(bought["price"])
    assert spent <= Decimal(10) * applied_cap
    assert (spent > Decimal(10) * running_cap) == (applied_cap > running_cap)


def test_the_licence_flag_is_decided_by_the_applied_revision_as_an_arm_decides_it(home: Path) -> None:
    running = _save(home, _pack(cap=40))
    _arm(home, running)
    # A pack installed from the paid catalog needs a licence; one you wrote does not.
    paid = _write_pack_file(home, "catalog/rearm-timing.json", _pack(cap=40, stop_pct=40, version="1.1.0"))
    assert _record(home).requires_license is False

    assert _apply_path(home, paid).ok
    assert _record(home).requires_license is True
    assert _apply(home, running).ok
    assert _record(home).requires_license is False


@pytest.mark.parametrize("applied_to", [PAIR, OTHER_PAIR], ids=["the first run", "the second run"])
def test_the_applied_record_keeps_its_place_and_its_own_balance_among_the_runs(home: Path, applied_to: str) -> None:
    # Config order is the order the tick sizes runs in and the P&L reads their starting cash in.
    running = _save(home, _pack(cap=40))
    other = _save(home, _pack(cap=40, pair=OTHER_PAIR), parent=running)
    revisions = {
        PAIR: _save(home, _pack(cap=40, stop_pct=40, version="1.1.0"), parent=running),
        OTHER_PAIR: _save(home, _pack(cap=40, stop_pct=40, version="1.1.0", pair=OTHER_PAIR), parent=other),
    }
    # The runs' paper balances differ: the paper account's cash is the larger, never the first run's own.
    _arm(home, running)
    _arm(home, other, balance=Decimal(2500))
    assert [r.pair for r in load_config(home).armed] == [PAIR, OTHER_PAIR]

    assert _apply(home, revisions[applied_to], pair=applied_to).ok

    runs = {PAIR: running, OTHER_PAIR: other, applied_to: revisions[applied_to]}
    assert [(r.pair, r.pack_sha256, r.starting_cash) for r in load_config(home).armed] == [
        (PAIR, runs[PAIR], Decimal(1000)),
        (OTHER_PAIR, runs[OTHER_PAIR], Decimal(2500)),
    ]


@pytest.mark.parametrize("balance", ["0", "-5", "NaN", "Infinity"])
def test_a_run_whose_paper_balance_is_not_a_positive_number_is_refused(home: Path, balance: str) -> None:
    running, _venue = _armed_and_holding(home)
    revision = _save(home, _pack(stop_pct=40, version="1.1.0"), parent=running)
    _edit_record(home, starting_cash=Decimal(balance))
    before = _on_disk(home)

    result = _apply(home, revision)

    assert (result.ok, result.effect, result.code) == (False, "refused", "invalid_balance")
    assert _on_disk(home) == before


# ---- the route --------------------------------------------------------------------


def _session(app) -> tuple[str, str]:
    csrf = _bootstrap_and_get_csrf(app, "boot-test-token")
    return next(iter(app.state.krellbot.sessions)), csrf


def _post(
    app,
    path: str,
    *,
    session: str | None,
    csrf: str | None,
    origin: str | None = f"http://127.0.0.1:{TEST_PORT}",
    host: str = f"127.0.0.1:{TEST_PORT}",
    body: bytes = b"{}",
    method: str = "POST",
) -> tuple[int, dict[str, str], bytes]:
    headers = [("Host", host), ("Content-Type", "application/json"), ("Content-Length", str(len(body)))]
    if origin is not None:
        headers.append(("Origin", origin))
    if session is not None:
        headers.append(("Cookie", f"krellbot_session={session}"))
    if csrf is not None:
        headers.append(("X-Krellbot-CSRF", csrf))
    status, flat, raw, _cookies = asgi_call(app, method=method, path=path, headers=headers, body=body)
    return status, {key.lower(): value for key, value in flat}, raw


def _ask(revision_id: str, running: str, *, venue: str = VENUE, pair: str = PAIR) -> bytes:
    """The body the comparison sends: the run, the revision to apply and the running revision it was compared with."""
    body = {"venue": venue, "pair": pair, "revision_id": revision_id, "running_revision_id": running}
    return json.dumps(body).encode("utf-8")


def test_the_route_applies_the_saved_revision_and_marks_it_deployed(home: Path) -> None:
    running, venue = _armed_and_holding(home)
    revision = _save(home, _pack(stop_pct=40, version="1.1.0"), parent=running)
    app = _build_app(home)
    session, csrf = _session(app)
    calls = list(venue.calls)

    status, headers, raw = _post(app, ROUTE, session=session, csrf=csrf, body=_ask(revision, running))

    assert status == 200 and headers["cache-control"] == "no-store"
    body = json.loads(raw)
    assert (body["ok"], body["code"], body["effect"]) == (True, "revision_applied", "changed")
    assert _record(home).pack_sha256 == revision
    assert StrategyDraftService(home=home).get(revision)["state"] == "deployed"
    assert venue.calls == calls


@pytest.mark.parametrize("changed", ["running", "target", "after_lookup", "during_checks", "running_during_checks"])
def test_apply_refuses_if_either_compared_file_has_changed(home: Path, monkeypatch, changed: str) -> None:
    running, venue = _armed_and_holding(home)
    revision = _save(home, _pack(stop_pct=40, version="1.1.0"), parent=running)
    app = _build_app(home)
    session, csrf = _session(app)
    # The replacement still passes arm checks and has the same markets and
    # timeframe. Its different risk cap was never in the confirmed diff.
    replacement = json.dumps(_pack(cap=10, version="1.1.0")).encode()
    path = _path(home, running if changed.startswith("running") else revision)
    if changed == "after_lookup":
        lookup = StrategyDraftService.pack_for_arm

        def replace_after_lookup(self, revision_id):
            answer = lookup(self, revision_id)
            path.write_bytes(replacement)
            return answer

        monkeypatch.setattr(StrategyDraftService, "pack_for_arm", replace_after_lookup)
    elif changed.endswith("during_checks"):
        check = run.paper_cash_refusal

        def replace_during_checks(*args, **kwargs):
            path.write_bytes(replacement)
            return check(*args, **kwargs)

        monkeypatch.setattr(run, "paper_cash_refusal", replace_during_checks)
    else:
        path.write_bytes(replacement)
    before = _record(home), _receipts(home), list(venue.calls)

    status, _, raw = _post(app, ROUTE, session=session, csrf=csrf, body=_ask(revision, running))

    assert json.loads(raw)["ok"] is False
    assert (status, json.loads(raw)["code"]) == {
        "running": (200, "running_pack_unreadable"),
        "target": (403, "draft_not_runnable"),
        "after_lookup": (200, "invalid_pack"),
        "during_checks": (200, "invalid_pack"),
        "running_during_checks": (200, "running_pack_unreadable"),
    }[changed]
    assert (_record(home), _receipts(home), venue.calls) == before
    assert StrategyDraftService(home=home).get(revision)["state"] == "validated"


def test_the_route_answers_a_refusal_with_its_typed_code_and_changes_nothing(home: Path) -> None:
    running, _venue = _armed_and_holding(home)
    four_hours = _save(home, _pack(timeframe="4h"), parent=running)
    app = _build_app(home)
    session, csrf = _session(app)
    before = _on_disk(home)

    status, _headers, raw = _post(app, ROUTE, session=session, csrf=csrf, body=_ask(four_hours, running))

    body = json.loads(raw)
    assert status == 200
    assert (body["ok"], body["code"], body["effect"]) == (False, "timeframe_changed", "refused")
    assert _on_disk(home) == before


def test_the_route_passes_on_the_running_revision_the_person_compared_with(home: Path) -> None:
    running, _venue = _armed_and_holding(home)
    elsewhere = _save(home, _pack(stop_pct=45, version="1.0.1"), parent=running)
    revision = _save(home, _pack(stop_pct=40, version="1.1.0"), parent=running)
    app = _build_app(home)
    session, csrf = _session(app)
    before = _on_disk(home)

    status, _headers, raw = _post(app, ROUTE, session=session, csrf=csrf, body=_ask(revision, elsewhere))

    body = json.loads(raw)
    assert status == 200
    assert (body["ok"], body["code"], body["effect"]) == (False, "running_revision_changed", "refused")
    assert _on_disk(home) == before
    assert StrategyDraftService(home=home).get(revision)["state"] == "validated"


@pytest.mark.parametrize(
    "case, status, code",
    [
        ("not JSON", 400, "invalid_request"),
        ("not an object", 400, "invalid_request"),
        ("no revision", 400, "invalid_request"),
        ("a revision id that is a path", 400, "invalid_request"),
        ("no running revision", 400, "invalid_request"),
        ("a running revision id that is a path", 400, "invalid_request"),
        ("a venue that is not text", 400, "invalid_request"),
        ("a pair that is not a pair id", 400, "invalid_request"),
        ("a revision that is not saved", 404, "draft_not_found"),
        ("a revision that is not validated", 403, "draft_not_runnable"),
    ],
)
def test_the_route_refuses_a_bad_request_before_anything_is_read_or_written(
    home: Path, case: str, status: int, code: str
) -> None:
    running, _venue = _armed_and_holding(home)
    revision = _save(home, _pack(stop_pct=40, version="1.1.0"), parent=running)
    unvalidated = StrategyDraftService(home=home).edit(running, _pack(stop_pct=30, version="1.2.0"))["revision_id"]
    body = {
        "not JSON": b"{",
        "not an object": b"[]",
        "no revision": json.dumps({"venue": VENUE, "pair": PAIR, "running_revision_id": running}).encode(),
        "a revision id that is a path": _ask("../../config", running),
        "no running revision": json.dumps({"venue": VENUE, "pair": PAIR, "revision_id": revision}).encode(),
        "a running revision id that is a path": _ask(revision, "../../config"),
        "a venue that is not text": json.dumps(
            {"venue": 1, "pair": PAIR, "revision_id": revision, "running_revision_id": running}
        ).encode(),
        "a pair that is not a pair id": _ask(revision, running, pair="SUI/USD; rm"),
        "a revision that is not saved": _ask("f" * 64, running),
        "a revision that is not validated": _ask(unvalidated, running),
    }[case]
    app = _build_app(home)
    session, csrf = _session(app)
    before = _on_disk(home)

    got, headers, raw = _post(app, ROUTE, session=session, csrf=csrf, body=body)

    assert (got, json.loads(raw)["code"]) == (status, code)
    assert json.loads(raw)["ok"] is False and headers["cache-control"] == "no-store"
    assert _on_disk(home) == before


def _saved_with_a_leading_zero(home: Path, parent: str) -> str:
    """A saved revision of the running strategy whose id starts with a 0 digit; only its label differs."""
    for n in range(256):
        revision = _save(home, _pack(stop_pct=40, version="1.1.0", label=f"Leading zero {n}"), parent=parent)
        if revision.startswith("0"):
            return revision
    raise AssertionError("no label gave a revision id that starts with 0")


def test_the_route_applies_a_revision_whose_id_starts_with_a_zero(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    running, venue = _armed_and_holding(home)
    revision = _saved_with_a_leading_zero(home, running)
    app = _build_app(home)
    session, csrf = _session(app)
    calls = list(venue.calls)
    asked: list[tuple[str, str]] = []
    for name in ("pack_for_arm", "mark_deployed"):
        real = getattr(StrategyDraftService, name)

        def recording(self, revision_id, *args, _name=name, _real=real, **kwargs):
            asked.append((_name, revision_id))
            return _real(self, revision_id, *args, **kwargs)

        monkeypatch.setattr(StrategyDraftService, name, recording)

    status, _headers, raw = _post(app, ROUTE, session=session, csrf=csrf, body=_ask(revision, running))

    body = json.loads(raw)
    assert (status, body["ok"], body["code"]) == (200, True, "revision_applied")
    # The store was asked for the whole id, its leading zero included.
    assert asked == [("pack_for_arm", revision), ("mark_deployed", revision)]
    assert _record(home).pack_sha256 == revision
    assert _record(home).pack_path == str(_path(home, revision))
    assert StrategyDraftService(home=home).get(revision)["state"] == "deployed"
    assert venue.calls == calls


@pytest.mark.parametrize(
    "spelled",
    [
        "in upper case",
        "with a 0x prefix",
        "with a plus sign",
        "with spaces around it",
        "with an underscore inside",
        "with full-width digits",
    ],
)
def test_the_route_takes_a_revision_id_only_as_64_lowercase_hex_digits(home: Path, spelled: str) -> None:
    # Each spelling reads as the saved revision's number to int(text, 16), yet none is its id.
    running, _venue = _armed_and_holding(home)
    revision = _save(home, _pack(stop_pct=40, version="1.1.0"), parent=running)
    revision_id = {
        "in upper case": revision.upper(),
        "with a 0x prefix": "0x" + revision,
        "with a plus sign": "+" + revision,
        "with spaces around it": f" {revision} ",
        "with an underscore inside": revision[:32] + "_" + revision[32:],
        "with full-width digits": revision.translate({ord(str(d)): chr(0xFF10 + d) for d in range(10)}),
    }[spelled]
    assert revision_id != revision and int(revision_id, 16) == int(revision, 16)
    app = _build_app(home)
    session, csrf = _session(app)
    before = _on_disk(home)

    status, _headers, raw = _post(app, ROUTE, session=session, csrf=csrf, body=_ask(revision_id, running))

    assert (status, json.loads(raw)["code"]) == (400, "invalid_request")
    assert _on_disk(home) == before
    assert StrategyDraftService(home=home).get(revision)["state"] == "validated"


@pytest.mark.parametrize(
    "case",
    ["no-session", "invented-session", "no-csrf", "wrong-csrf", "no-origin", "foreign-origin", "foreign-host", "get"],
)
def test_the_route_is_gated_exactly_like_the_other_paper_commands(home: Path, case: str) -> None:
    running, _venue = _armed_and_holding(home)
    revision = _save(home, _pack(stop_pct=40, version="1.1.0"), parent=running)
    app = _build_app(home)
    session, csrf = _session(app)
    request: dict = {"session": session, "csrf": csrf}
    request.update(
        {
            "no-session": {"session": None},
            "invented-session": {"session": "invented"},
            "no-csrf": {"csrf": None},
            "wrong-csrf": {"csrf": "not-the-token"},
            "no-origin": {"origin": None},
            "foreign-origin": {"origin": "http://evil.example"},
            "foreign-host": {"host": "evil.example"},
            "get": {"method": "GET"},
        }[case]
    )
    command = json.dumps({"command": "paper.disarm", "payload": {"venue": VENUE, "pair": PAIR}}).encode("utf-8")
    before = _on_disk(home)

    status, _headers, raw = _post(app, ROUTE, body=_ask(revision, running), **request)
    paper_status, _paper_headers, paper_raw = _post(app, "/api/v1/commands", body=command, **request)

    assert status in (403, 405)
    assert (status, json.loads(raw)) == (paper_status, json.loads(paper_raw))
    assert _on_disk(home) == before


def test_a_read_only_tailnet_session_cannot_apply_a_revision(tmp_path: Path, home: Path) -> None:
    assert ("POST", ROUTE) in _mutating_routes(tmp_path / "routes-home")
    running, _venue = _armed_and_holding(home)
    revision = _save(home, _pack(stop_pct=40, version="1.1.0"), parent=running)
    config = kb_config.config_path(home).read_bytes()

    with _serve(tmp_path, home, tailnet=True) as server:
        status, _headers, body = _tailnet_session(server).send(
            "POST", ROUTE, {"venue": VENUE, "pair": PAIR, "revision_id": revision, "running_revision_id": running}
        )

    assert status == 403 and _code(body) == "remote_read_only"
    assert kb_config.config_path(home).read_bytes() == config
    assert _record(home).pack_sha256 == running
    assert _receipts(home) == []
    assert StrategyDraftService(home=home).get(revision)["state"] == "validated"
