"""A commercial lapse stops paid-pack entries and nothing else (decision 10).

Every entitlement read goes through one local service,
``krellbot.application.entitlements``: the tick's entry gate, paid install,
the Packs view's entitlement lists and Settings' Trust & billing. For a
refund, an expiry and a missing license cache:

* packs from the paid catalogue open no new position after the grace date;
* exits and protective stops keep firing;
* export and diagnostics keep working and read no entitlement;
* nothing is force-closed;
* packs you write and community packs are unaffected.

Paper venue, isolated ``KRELLBOT_HOME``, fake payment transport. No network,
no keys and no license server. The candles are fixtures, not market data,
and nothing here describes performance.
"""

from __future__ import annotations

import ast
import builtins
import json
import os
import sys
from decimal import Decimal
from pathlib import Path

import pytest

from krellbot import license as kb_license
from krellbot import run
from krellbot.application import checkout, pack_library
from krellbot.application import entitlements as kb_entitlements
from krellbot.pack.model import Candle
from krellbot.venues.base import PairRules
from krellbot.venues.paper import PaperVenue
from tests.test_community_pack_paper_arm import _auth, _bootstrap, _get
from tests.test_ns06_api import TEST_PORT, _build_app, asgi_call

H = 3_600_000
T0 = 1_800_000_000_000
PAIR = "SUIUSD"
VENUE = "kraken"
PAID = "paid-sma"
RULES = PairRules(ordermin=Decimal("0.0001"), costmin=Decimal("0.5"), lot_decimals=5, price_decimals=4)
FAR = 10**12
PAST = 1


def _candle(i: int, close: str, *, low: str | None = None) -> Candle:
    c = Decimal(close)
    return Candle(
        ts_ms=T0 + i * H,
        open=c,
        high=c + Decimal("0.1"),
        low=Decimal(low) if low is not None else c - Decimal("0.1"),
        close=c,
        volume=Decimal(100),
    )


# close crosses above sma2 on bar 2 (entry), holds on bar 3, crosses below on
# bar 4 (exit) and above again on bar 5 (entry). Bar 4's low stays above any
# stop the tick rests, so only the exit rule can sell there.
CROSS = [
    _candle(0, "10"),
    _candle(1, "9"),
    _candle(2, "10"),
    _candle(3, "10.5"),
    _candle(4, "9.5", low="9.5"),
    _candle(5, "10.2"),
]
ENTRY, HOLD, EXIT, REENTRY = 3, 4, 5, 6
# Bar 3 gaps through the 10% stop rested at entry.
CRASH = [*CROSS[:3], _candle(3, "8", low="7")]

# Each state: the license cache on this computer, and whether the pack's SKU
# was bought and then refunded.
LAPSES: dict[str, tuple[dict | None, bool]] = {
    "past_due_after_grace": ({"status": "past_due", "period_end": PAST, "grace_until": PAST}, False),
    "active_after_grace": ({"status": "active", "period_end": PAST, "grace_until": PAST}, False),
    "expired": ({"status": "lapsed", "period_end": PAST, "grace_until": PAST}, False),
    "revoked": ({"status": "revoked", "period_end": PAST, "grace_until": FAR}, False),
    "missing_cache": (None, False),
    "refunded_after_grace": ({"status": "past_due", "period_end": PAST, "grace_until": PAST}, True),
}
IN_GRACE: dict[str, tuple[dict | None, bool]] = {
    "active": ({"status": "active", "period_end": FAR, "grace_until": FAR}, False),
    "past_due_in_grace": ({"status": "past_due", "period_end": PAST, "grace_until": FAR}, False),
    # A refund removes the SKU entitlement only; new entries follow the
    # license cache's grace date like any paid catalogue pack.
    "refunded_in_grace": ({"status": "past_due", "period_end": PAST, "grace_until": FAR}, True),
}
ACTIVE = IN_GRACE["active"]


# ----------------------------------------------------------------- helpers


def _pack(pack_id: str, pair: str = PAIR, pct: int = 50) -> dict:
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
        "risk": {"max_account_pct": pct, "stop": {"type": "pct", "pct": 10}},
        "markets": [{"venue": VENUE, "pair": pair}],
    }


class _Feed:
    """The tick's candle reader over the first ``n`` bars, and its clock."""

    def __init__(self, candles: list[Candle]) -> None:
        self.candles = list(candles)
        self.n = ENTRY

    def read(self, _venue: str, _pair: str) -> list[Candle]:
        return list(self.candles[: self.n])

    def now(self) -> float:
        return self.candles[self.n - 1].ts_ms / 1000 + 3600


def _seed_paid_catalogue(home: Path) -> None:
    kb_license.write_catalogue_cache(
        home, {"catalogue_version": "1", "packs": [{"id": PAID, "tier": "paid", "version": "1.0.0"}]}
    )


def _apply(home: Path, state: tuple[dict | None, bool]) -> None:
    """Put the license cache (and a bought-then-refunded SKU) into ``state``."""
    cache, refunded = state
    if refunded:
        _seed_paid_catalogue(home)
        payments = checkout.FakePaymentTransport()
        assert checkout.start_checkout(home, PAID, transport=payments, now=1).status == "paid"
        assert checkout.request_refund(home, PAID, transport=payments, now=2).status == "refunded"
        assert not kb_entitlements.has_sku_entitlement(home, PAID)
    path = kb_license.cache_path(home)
    if cache is None:
        path.unlink(missing_ok=True)
    else:
        kb_license.write_cache(home, **cache)


def _arm(home: Path, where: str = "catalog", *, pack_id: str | None = None, pair: str = PAIR, pct: int = 50) -> str:
    """Arm an SMA pack from ``packs/catalog/`` (paid), ``packs/`` or ``packs/community/``."""
    if pack_id is None:
        pack_id = PAID if where == "catalog" else f"{where}-sma"
    root = home / "packs" if where == "own" else home / "packs" / where
    root.mkdir(parents=True, exist_ok=True)
    path = root / f"{pack_id}.json"
    path.write_text(json.dumps(_pack(pack_id, pair, pct)), encoding="utf-8")
    # ``requires_license`` is left to ``catalog.requires_license_for``, as the
    # workstation's paper arm does.
    assert run.arm_pack(path, venue=VENUE, mode="paper", paper_balance=Decimal(1000), home=home) == 0
    return pack_id


def _venue(home: Path, feed: _Feed) -> PaperVenue:
    return PaperVenue(
        VENUE,
        rules_provider=lambda _pair: RULES,
        candle_reader=feed.read,
        home=home,
        starting_cash=Decimal(1000),
        clock=feed.now,
    )


def _tick_records(home: Path) -> list[dict]:
    records = [
        json.loads(line)
        for path in sorted((home / "journal").glob("*.jsonl"))
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    return [r for r in records if r.get("kind") == "tick"]


def _tick(home: Path, venue: PaperVenue, feed: _Feed, bars: int, *, clock=None, reader=None) -> dict:
    """Tick on the first ``bars`` bars and return this tick's last journal detail."""
    feed.n = bars
    rc = run.tick(
        venue=VENUE,
        venue_obj=venue,
        reader=reader if reader is not None else feed.read,
        clock=clock if clock is not None else feed.now,
        home=home,
    )
    assert rc == 0
    ticks = _tick_records(home)
    assert ticks and ticks[-1]["bar_ts"] == T0 + (bars - 1) * H
    return ticks[-1]["detail"]


def _detail(home: Path, pack_id: str) -> dict:
    return [r for r in _tick_records(home) if r["pack"] == pack_id][-1]["detail"]


class _SnapshotHookVenue(PaperVenue):
    """A paper venue that runs ``on_snapshot`` on its first snapshot."""

    on_snapshot = None
    snapshots = 0

    def snapshot(self):  # type: ignore[override]
        self.snapshots += 1
        if self.snapshots == 1 and self.on_snapshot is not None:
            self.on_snapshot()
        return super().snapshot()


def _hook_venue(home: Path, feed: _Feed) -> _SnapshotHookVenue:
    return _SnapshotHookVenue(
        VENUE,
        rules_provider=lambda _pair: RULES,
        candle_reader=feed.read,
        home=home,
        starting_cash=Decimal(1000),
        clock=feed.now,
    )


def _write_raw_cache(home: Path, raw: bytes) -> None:
    path = kb_license.cache_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)


def _sells(venue: PaperVenue) -> list:
    return [f for f in venue.snapshot().recent_fills if f.side == "sell"]


def _enter_then(home: Path, state: tuple[dict | None, bool], candles: list[Candle]) -> tuple[PaperVenue, _Feed]:
    """A paid catalogue pack enters under an active license, then ``state`` applies."""
    _apply(home, ACTIVE)
    _arm(home)
    feed = _Feed(candles)
    venue = _venue(home, feed)
    detail = _tick(home, venue, feed, ENTRY)
    assert detail["entries_blocked"] is False
    assert Decimal(detail["entry_qty"]) > 0
    assert venue.owned_qty(PAIR) > 0
    assert venue.resting_stop(PAIR) is not None
    _apply(home, state)
    return venue, feed


def _app(home: Path, now: float):
    app = _build_app(home)
    app.state.krellbot.clock = lambda: now
    return app, _auth(*_bootstrap(app))


def _entitlements_route(home: Path, now: float) -> dict:
    app, headers = _app(home, now)
    status, body = _get(app, "/api/v1/entitlements", headers=headers)
    assert status == 200, body
    return json.loads(body)


def _install(home: Path) -> str:
    try:
        row = pack_library.install_from_catalogue(home, PAID)
    except pack_library.InstallRefused as exc:
        return exc.code
    assert row["pack_id"] == PAID
    return "installed"


def _files(home: Path) -> list[tuple[str, bytes]]:
    return sorted((p.relative_to(home).as_posix(), p.read_bytes()) for p in home.rglob("*") if p.is_file())


# ------------------------------------------------------------------- tests


@pytest.mark.parametrize("lapse", sorted(LAPSES))
def test_paid_pack_entries_stop_after_grace(lapse, home):
    _apply(home, LAPSES[lapse])
    _arm(home)
    feed = _Feed(CROSS)
    venue = _venue(home, feed)

    detail = _tick(home, venue, feed, ENTRY)

    assert detail["reason"] == "entry"
    assert detail["entries_blocked"] is True
    assert Decimal(detail["entry_qty"]) == 0
    assert venue.owned_qty(PAIR) == 0
    assert venue.snapshot().recent_fills == []
    assert kb_entitlements.entry_gate(home, now=feed.now()).blocks_entries(True) is True


@pytest.mark.parametrize("state", sorted(IN_GRACE))
def test_paid_pack_entries_continue_inside_grace(state, home):
    _apply(home, IN_GRACE[state])
    _arm(home)
    feed = _Feed(CROSS)
    venue = _venue(home, feed)

    detail = _tick(home, venue, feed, ENTRY)

    assert detail["entries_blocked"] is False
    assert Decimal(detail["entry_qty"]) > 0
    assert venue.owned_qty(PAIR) == Decimal(detail["entry_qty"])


@pytest.mark.parametrize(
    ("after_grace", "enters"),
    [(0, True), (0.5, True), (0.999, True), (1, False), (1.5, False)],
)
def test_grace_date_covers_its_whole_last_second(after_grace, enters, home):
    """The tick truncates its clock to whole seconds and allows ``now <= grace_until``."""
    feed = _Feed(CROSS)
    feed.n = ENTRY
    grace = int(feed.now())
    kb_license.write_cache(home, status="past_due", period_end=grace - 10, grace_until=grace)
    _arm(home)
    venue = _venue(home, feed)

    detail = _tick(home, venue, feed, ENTRY, clock=lambda: grace + after_grace)

    assert detail["reason"] == "entry"
    assert detail["entries_blocked"] is (not enters)
    assert (Decimal(detail["entry_qty"]) > 0) is enters
    assert (venue.owned_qty(PAIR) > 0) is enters


@pytest.mark.parametrize("rewrite_during", ["first_venue_snapshot", "first_arm_candle_read"])
def test_tick_reads_the_license_once_at_tick_start(rewrite_during, home, monkeypatch):
    """Two paid arms are judged by the cache as it was before the first venue call."""
    kb_license.write_cache(home, **ACTIVE[0])
    _arm(home, pack_id="paid-a", pair="SUIUSD", pct=30)
    _arm(home, pack_id="paid-b", pair="ADAUSD", pct=30)
    feed = _Feed(CROSS)
    venue = _hook_venue(home, feed)
    reads: list[int] = []
    real_read_cache = kb_license.read_cache

    def counting_read_cache(home_arg):
        reads.append(1)
        return real_read_cache(home_arg)

    monkeypatch.setattr(kb_license, "read_cache", counting_read_cache)
    fired: list[str] = []

    def lapse_now() -> None:
        fired.append(rewrite_during)
        kb_license.write_cache(home, **LAPSES["past_due_after_grace"][0])

    arm_reads: list[str] = []

    def reader(venue_name: str, pair: str) -> list[Candle]:
        arm_reads.append(pair)
        if rewrite_during == "first_arm_candle_read" and len(arm_reads) == 1:
            lapse_now()
        return feed.read(venue_name, pair)

    if rewrite_during == "first_venue_snapshot":
        venue.on_snapshot = lapse_now

    _tick(home, venue, feed, ENTRY, reader=reader)

    assert fired == [rewrite_during]
    assert len(reads) == 1
    for pack_id, pair in (("paid-a", "SUIUSD"), ("paid-b", "ADAUSD")):
        detail = _detail(home, pack_id)
        assert detail["entries_blocked"] is False, pack_id
        assert Decimal(detail["entry_qty"]) > 0, pack_id
        assert venue.owned_qty(pair) > 0, pack_id
    # The next tick reads the lapsed cache.
    assert kb_entitlements.entry_gate(home, now=feed.now()).blocks_entries(True) is True


def _holds_entries_and_keeps_exits(home: Path, venue: PaperVenue, feed: _Feed, held: Decimal) -> None:
    """With the cache broken, the paid pack's stop and exit run and it opens nothing new."""
    # The resting stop is gone at the venue. The tick still re-places it for
    # the whole held quantity.
    venue.cancel_stops(PAIR)
    detail = _tick(home, venue, feed, HOLD)
    assert detail["entries_blocked"] is True
    assert detail["ensure_stop_failed"] is False
    assert [o.qty for o in venue.snapshot().open_orders if o.stop_price is not None] == [held]
    assert _sells(venue) == []

    # The exit rule still sells everything the strategy owns.
    detail = _tick(home, venue, feed, EXIT)
    assert detail["reason"] == "exit"
    assert detail["entries_blocked"] is True
    assert Decimal(detail["exit_qty"]) == held
    assert venue.owned_qty(PAIR) == 0

    # The next entry signal opens nothing.
    detail = _tick(home, venue, feed, REENTRY)
    assert detail["reason"] == "entry"
    assert detail["entries_blocked"] is True
    assert Decimal(detail["entry_qty"]) == 0
    assert venue.owned_qty(PAIR) == 0


@pytest.mark.parametrize("broken", ["not_utf8", "directory"])
def test_unreadable_license_cache_holds_entries_and_keeps_exits(broken, home):
    """A cache the tick cannot read is read as no license: entries hold, stop repair and exits run."""
    venue, feed = _enter_then(home, ACTIVE, CROSS)
    held = venue.owned_qty(PAIR)
    path = kb_license.cache_path(home)
    path.unlink()
    if broken == "directory":
        path.mkdir()
    else:
        _write_raw_cache(home, b"\xff\xfe\x00not utf-8")

    _holds_entries_and_keeps_exits(home, venue, feed, held)


def test_infinite_grace_date_holds_entries_and_keeps_exits(home):
    """``grace_until: Infinity`` is read as no license, not as an endless grace or an error."""
    venue, feed = _enter_then(home, ACTIVE, CROSS)
    held = venue.owned_qty(PAIR)
    _write_raw_cache(home, b'{"status": "active", "period_end": 1, "grace_until": Infinity}')

    _holds_entries_and_keeps_exits(home, venue, feed, held)


@pytest.mark.parametrize("lapse", sorted(LAPSES))
def test_stop_repair_and_exit_rule_still_fire_after_lapse(lapse, home):
    venue, feed = _enter_then(home, LAPSES[lapse], CROSS)
    held = venue.owned_qty(PAIR)

    # The resting stop is gone at the venue. After the lapse the tick still
    # re-places it for the whole held quantity.
    venue.cancel_stops(PAIR)
    detail = _tick(home, venue, feed, HOLD)
    assert detail["entries_blocked"] is True
    assert detail["ensure_stop_failed"] is False
    assert venue.resting_stop(PAIR) is not None
    assert [o.qty for o in venue.snapshot().open_orders if o.stop_price is not None] == [held]
    assert _sells(venue) == []

    # The exit rule still sells everything the strategy owns.
    detail = _tick(home, venue, feed, EXIT)
    assert detail["reason"] == "exit"
    assert detail["entries_blocked"] is True
    assert Decimal(detail["exit_qty"]) == held
    assert venue.owned_qty(PAIR) == 0

    # The next entry signal opens nothing.
    detail = _tick(home, venue, feed, REENTRY)
    assert detail["reason"] == "entry"
    assert detail["entries_blocked"] is True
    assert Decimal(detail["entry_qty"]) == 0
    assert venue.owned_qty(PAIR) == 0


@pytest.mark.parametrize("lapse", sorted(LAPSES))
def test_protective_stop_still_fills_after_lapse(lapse, home):
    venue, feed = _enter_then(home, LAPSES[lapse], CRASH)
    held = venue.owned_qty(PAIR)

    detail = _tick(home, venue, feed, 4)

    assert detail["entries_blocked"] is True
    assert Decimal(detail["stop_qty"]) == held
    assert [f.qty for f in _sells(venue)] == [held]
    assert venue.owned_qty(PAIR) == 0


@pytest.mark.parametrize("lapse", sorted(LAPSES))
def test_lapse_never_force_closes(lapse, home):
    from krellbot.config import load_config

    venue, feed = _enter_then(home, LAPSES[lapse], CROSS)
    held = venue.owned_qty(PAIR)
    stop = venue.resting_stop(PAIR)

    # A bar where neither the exit rule nor the stop fires.
    detail = _tick(home, venue, feed, HOLD)

    assert detail["entries_blocked"] is True
    assert Decimal(detail["exit_qty"]) == 0
    assert Decimal(detail["owned_qty_after"]) == held
    assert _sells(venue) == []
    assert venue.owned_qty(PAIR) == held
    assert venue.resting_stop(PAIR) == stop
    armed = [a for a in load_config(home).armed if a.pack_id == PAID]
    assert len(armed) == 1 and armed[0].entries_paused is False


@pytest.mark.parametrize("lapse", sorted(LAPSES))
def test_export_and_diagnostics_work_without_reading_entitlements(lapse, home, monkeypatch):
    _apply(home, LAPSES[lapse])

    def refuse(*_args, **_kwargs):
        raise AssertionError("export and diagnostics must not read an entitlement")

    for name in ("entry_gate", "snapshot", "read_sku_entitlements", "has_sku_entitlement", "license_gated_packs"):
        monkeypatch.setattr(kb_entitlements, name, refuse)
    for name in ("read_cache", "load", "entries_allowed"):
        monkeypatch.setattr(kb_license, name, refuse)

    app, headers = _app(home, T0 / 1000)
    status, response_headers, body, _ = asgi_call(
        app,
        method="POST",
        path="/api/v1/home/export",
        body=b"",
        headers=[("Host", f"127.0.0.1:{TEST_PORT}"), ("Content-Length", "0"), *headers],
    )
    assert status == 200, body
    assert ("x-krellbot-home-export", "1") in response_headers
    assert body[:2] == b"\x1f\x8b"

    status, body = _get(app, "/api/v1/diagnostics/report", headers=headers)
    assert status == 200, body
    assert set(json.loads(body)) == {"schema_version", "build", "os", "scheduler", "events", "reproduction_steps"}

    status, body = _get(app, "/api/v1/journal?tail=5", headers=headers)
    assert status == 200, body


@pytest.mark.parametrize("where", ["own", "community"])
@pytest.mark.parametrize("state", sorted({**LAPSES, **IN_GRACE}))
def test_free_pack_is_unaffected(state, where, home, monkeypatch):
    _apply(home, {**LAPSES, **IN_GRACE}[state])
    pack_id = _arm(home, where)
    feed = _Feed(CROSS)
    venue = _venue(home, feed)

    def refuse(*_args, **_kwargs):
        raise AssertionError("a free pack never evaluates the license")

    # The gate judges only arms that require a license.
    monkeypatch.setattr(kb_license, "entries_allowed", refuse)

    detail = _tick(home, venue, feed, ENTRY)
    assert detail["entries_blocked"] is False
    assert Decimal(detail["entry_qty"]) > 0
    detail = _tick(home, venue, feed, HOLD)
    assert detail["entries_blocked"] is False
    detail = _tick(home, venue, feed, EXIT)
    assert detail["reason"] == "exit"
    assert venue.owned_qty(PAIR) == 0
    detail = _tick(home, venue, feed, REENTRY)
    assert Decimal(detail["entry_qty"]) > 0
    assert pack_id not in kb_entitlements.license_gated_packs(home)


@pytest.mark.parametrize("entitled", [True, False])
@pytest.mark.parametrize("state", sorted({**LAPSES, **IN_GRACE}))
def test_tick_install_and_entitlement_views_agree_through_the_facade(state, entitled, home):
    _apply(home, {**LAPSES, **IN_GRACE}[state])
    _seed_paid_catalogue(home)
    if entitled:
        assert checkout.start_checkout(home, PAID, transport=checkout.FakePaymentTransport(), now=3).status == "paid"
    _arm(home)
    feed = _Feed(CROSS)
    feed.n = ENTRY
    now = feed.now()

    snap = kb_entitlements.snapshot(home, now=now)
    allowed = snap.license.paid_catalogue_entries_allowed
    assert snap.license_gated_packs == (PAID,)
    assert (PAID in snap.sku_entitlements) is entitled

    # The tick gate.
    detail = _tick(home, _venue(home, feed), feed, ENTRY)
    assert detail["entries_blocked"] is (not allowed)
    assert (Decimal(detail["entry_qty"]) > 0) is allowed

    # Settings' Trust & billing.
    body = _entitlements_route(home, now)
    assert body["license"] == {
        "status": snap.license.status,
        "period_end": snap.license.period_end,
        "grace_until": snap.license.grace_until,
        "paid_catalogue_entries_allowed": allowed,
    }
    assert body["license_gated_packs"] == list(snap.license_gated_packs)
    assert body["sku_entitlements"] == list(snap.sku_entitlements)

    # The Packs view's entitlement list, from a checkout outcome that
    # changes nothing.
    refused = checkout.start_checkout(home, "not-in-catalogue", transport=checkout.FakePaymentTransport(), now=4)
    assert refused.status == "refused"
    assert list(refused.entitlements) == list(snap.sku_entitlements) == checkout.read_entitlements(home)

    # Paid install.
    assert _install(home) == ("installed" if entitled else "activation_required")


_FACADE = "krellbot.application.entitlements"


def _first_caller_outside_pathlib(frame) -> str | None:
    """The module that asked for a file, skipping ``pathlib``'s own frames."""
    while frame is not None and str(frame.f_globals.get("__name__", "")).startswith(("pathlib", "io")):
        frame = frame.f_back
    return None if frame is None else frame.f_globals.get("__name__")


def _run_source_reads_no_license_directly() -> None:
    """No module under ``run/`` imports ``krellbot.license`` or names its readers."""
    run_dir = Path(run.__file__).resolve().parent
    sources = sorted(run_dir.glob("*.py"))
    assert sources
    for source in sources:
        tree = ast.parse(source.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                assert all(alias.name != "krellbot.license" for alias in node.names), source
            elif isinstance(node, ast.ImportFrom):
                assert not (node.module or "").endswith("license"), source
                assert all(alias.name != "license" for alias in node.names), source
            elif isinstance(node, ast.Attribute):
                assert node.attr not in {"read_cache", "entries_allowed"}, (source, node.lineno)
            elif isinstance(node, ast.Name):
                assert node.id not in {"kb_license", "read_cache", "entries_allowed"}, (source, node.lineno)
    assert not hasattr(run, "kb_license")


def test_every_reader_reads_the_records_through_the_facade(home, monkeypatch):
    """The tick, install, the Packs view and Settings read both records only through one service."""
    _run_source_reads_no_license_directly()
    calls: list[str] = []

    def guarded(name: str, real):
        def wrapper(*args, **kwargs):
            caller = sys._getframe(1).f_globals.get("__name__")
            assert caller == _FACADE, f"{name} read directly by {caller}"
            calls.append(name)
            return real(*args, **kwargs)

        return wrapper

    def spy(name: str, real):
        def wrapper(*args, **kwargs):
            calls.append(name)
            return real(*args, **kwargs)

        return wrapper

    # The license cache is read only by the facade.
    for name in ("read_cache", "entries_allowed"):
        monkeypatch.setattr(kb_license, name, guarded(f"license.{name}", getattr(kb_license, name)))
    for name in ("entry_gate", "snapshot", "read_sku_entitlements", "has_sku_entitlement"):
        monkeypatch.setattr(kb_entitlements, name, spy(name, getattr(kb_entitlements, name)))

    # The SKU record is opened for reading only by the facade.
    sku_path = kb_entitlements.sku_entitlements_path(home)
    real_path_open = Path.open
    real_open = builtins.open

    def check_sku_read(target: object, mode: str) -> None:
        if not isinstance(target, (str, os.PathLike)) or Path(target) != sku_path:
            return
        if any(flag in mode for flag in "wax+"):
            return
        # Frame 0 is this check, frame 1 the patched open, frame 2 its caller.
        caller = _first_caller_outside_pathlib(sys._getframe(2))
        assert caller == _FACADE, f"sku-entitlements.json read directly by {caller}"
        calls.append("sku.read")

    def guarded_path_open(self, mode="r", *args, **kwargs):
        check_sku_read(self, mode)
        return real_path_open(self, mode, *args, **kwargs)

    def guarded_open(file, mode="r", *args, **kwargs):
        check_sku_read(file, mode)
        return real_open(file, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", guarded_path_open)
    monkeypatch.setattr(builtins, "open", guarded_open)

    _apply(home, ACTIVE)
    _seed_paid_catalogue(home)
    payments = checkout.FakePaymentTransport()

    calls.clear()
    outcome = checkout.start_checkout(home, PAID, transport=payments, now=3)
    assert outcome.entitlements == (PAID,)
    assert "read_sku_entitlements" in calls and "sku.read" in calls

    calls.clear()
    assert _install(home) == "installed"
    assert "has_sku_entitlement" in calls and "sku.read" in calls

    # Two paid arms in one tick: the cache is read once, and judged once per arm.
    _arm(home, pack_id="paid-a", pair="SUIUSD", pct=30)
    _arm(home, pack_id="paid-b", pair="ADAUSD", pct=30)
    feed = _Feed(CROSS)
    calls.clear()
    _tick(home, _venue(home, feed), feed, ENTRY)
    assert _detail(home, "paid-a")["entries_blocked"] is False
    assert _detail(home, "paid-b")["entries_blocked"] is False
    assert calls.count("entry_gate") == 1
    assert calls.count("license.read_cache") == 1
    assert calls.count("license.entries_allowed") == 2

    calls.clear()
    body = _entitlements_route(home, feed.now())
    assert body["sku_entitlements"] == [PAID]
    assert body["license_gated_packs"] == ["paid-a", "paid-b"]
    assert "snapshot" in calls and "license.read_cache" in calls and "sku.read" in calls

    calls.clear()
    outcome = checkout.request_refund(home, PAID, transport=payments, now=5)
    assert outcome.entitlements == ()
    assert "read_sku_entitlements" in calls and "sku.read" in calls


def test_facade_writes_nothing(home):
    assert kb_entitlements.snapshot(home, now=1).license.status == "missing"
    assert _files(home) == []

    _apply(home, LAPSES["refunded_after_grace"])
    checkout.grant_entitlement(home, "other-pack")
    _arm(home)
    before = _files(home)

    kb_entitlements.entry_gate(home, now=1).blocks_entries(True)
    kb_entitlements.snapshot(home, now=1)
    kb_entitlements.read_sku_entitlements(home)
    kb_entitlements.has_sku_entitlement(home, "other-pack")
    kb_entitlements.license_gated_packs(home)
    _entitlements_route(home, 1)

    after = _files(home)
    assert [f for f in after if not f[0].startswith(("journal/", "ops.sqlite"))] == [
        f for f in before if not f[0].startswith(("journal/", "ops.sqlite"))
    ]


def test_settings_disclosure_says_a_refund_does_not_stop_entries(home):
    rules = {rule["key"]: rule["text"] for rule in _entitlements_route(home, 1)["rules"]}
    install = rules["paid_install_needs_sku_entitlement"]
    assert "Paid packs are not sold individually." in install
    assert "requires a SKU entitlement on this computer" in install
    assert "Checkout" not in install
    text = rules["records_can_disagree"]
    assert "The license status decides new entries. The SKU entitlements decide paid installs." in text
    assert "separate records on this computer and can disagree" in text
    assert "A refund removes the SKU entitlement but does not change the license status" in text
    assert "keeps opening new positions until the license lapses" in text
    assert "today" not in text
