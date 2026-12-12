"""A stop cancel that cannot settle shows in Operations, and checking the stop settles it.

Before an exit or Close cancels an arm's stops it records them, one file per
identity under ``run.STOP_CANCEL_DIR``. Until the venue's own record of each
stop that left the book is read, and what no fill explains is held, the record
holds the run's exits, Close, stop repair, stop raises and new buys. One the
venue still shows resting holds its stop raises and new buys.

Operations lists each armed run a record holds (``alerts.stop_cancel_holds``,
``GET /api/v1/operations/stop-cancel-holds``) and raises one critical
``stop_cancel_held`` alert for it. An unreadable record is listed naming no
order, and costs no other alert.

``operations.settle_stop_cancel`` (``POST /api/v1/commands``) settles a hold
from the venue's answer only: under the venue's tick lock it runs the tick's
own read of the record (``run._reconcile_stop_cancel``). It never sends,
places, cancels or sells. A venue that does not answer, or an answer that does
not say what the stop did, leaves the hold.

Live paths run on fake Kraken and Coinbase transports with the release gate
patched in-process (``live_capable_release``) unless a test says otherwise;
``PAPER_ONLY_RELEASE`` stays True in source.
"""

# The imported ``live_env`` fixture is requested by parameter name.
# ruff: noqa: F811

from __future__ import annotations

import json
import os
import urllib.parse
from decimal import Decimal
from pathlib import Path

import pytest

from krellbot import release_policy, run
from krellbot.application import alerts, live_gate
from krellbot.config import ArmedPack, Config, save_config
from krellbot.release_policy import PaperOnlyReleaseError
from krellbot.run.lock import TickLock
from krellbot.run.reconcile import OwnershipIdentity
from krellbot.storage import live_marker
from krellbot.venues.paper import PaperVenue
from tests.test_live_exit_cancels_only_own_stop_and_confirms_it import (
    AFTER,
    C_PAIR,
    ENTRY_BAR,
    EXIT,
    K_PAIR,
    LATER,
    NOW,
    PACK,
    VENUES,
    VERSION,
    _bar_ts,
    _bars,
    _cancel_records,
    _coid,
    _held_for,
    _Live,
    _live,
    _record_at,
    _recorded_ids,
    _records,
    _sell_part_of_the_stop,
    _settled_by_its_listed_fill,
    _stop_holds,
    _write_pack,
    live_env,  # noqa: F401  (the fixture: a live-capable release with KRELLBOT_ENABLE_LIVE set)
)
from tests.test_operator_resolves_unknown_order_outcome import TEST_PORT, _app, _base_headers, _call, _session

COMMAND = "operations.settle_stop_cancel"
HOLDS_PATH = "/api/v1/operations/stop-cancel-holds"
CANARY = "CANARY-stop-cancel-secret"
HELD = "stop_cancel_held"

# Every private call the Kraken adapter makes that only reads; anything else it posts changes orders.
KRAKEN_READS = {"Balance", "OpenOrders", "ClosedOrders", "TradesHistory", "QueryOrders", "GetApiKeyInfo"}


# ---- the run, its record and the venue -----------------------------------------------------


def _identity(live: _Live) -> OwnershipIdentity:
    return OwnershipIdentity(pack_id=PACK, venue=live.venue, pair=live.pair, mode="live")


def _identity_of(armed: ArmedPack) -> OwnershipIdentity:
    return OwnershipIdentity(pack_id=armed.pack_id, venue=armed.venue, pair=armed.pair, mode=armed.mode)


def _armed(home: Path, *, venue: str, pair: str, mode: str) -> ArmedPack:
    return ArmedPack(
        pack_path=str(_write_pack(home, venue=venue, pair=pair)),
        pack_sha256="0" * 64,
        pack_id=PACK,
        pack_version=VERSION,
        venue=venue,
        pair=pair,
        cap=Decimal(100),
        stop=Decimal(5),
        mode=mode,
        starting_cash=Decimal(1000),
        requires_license=False,
        armed_at_ts=1,
    )


def _plant(home: Path, identity: OwnershipIdentity, order_ids: list[str]) -> Path:
    """The record an exit or Close writes before it cancels ``order_ids``."""
    path = run._commit_stop_cancel(home, identity, {oid: Decimal(1) for oid in order_ids}, bar_ts=ENTRY_BAR)
    assert path is not None
    return path


def _held_unread(home: Path, venue: str) -> _Live:
    """The exit cancelled the arm's stop, then the venue did not show the stop's record: the run is held."""
    live = _live(home, venue)
    live.only_the_arms_stop_rests()
    live.hide_the_stops_record_after_the_cancel()
    assert live.tick(EXIT) == 0
    assert _recorded_ids(home) == live.arm_cancel_ids()
    assert not live.arm_stop_resting()
    assert (live.sells(), _stop_holds(home)) == ([], [])
    return live


def _cancel_at_the_venue(live: _Live) -> None:
    """The arm's stop leaves the book, cancelled, having sold nothing (no request is recorded)."""
    if live.venue == "kraken":
        live.book._cancel(live.arm_txid)
    else:
        live.book._cancel(live.arm_cancel_ids())


def _opener(live: _Live, *, closes: tuple[str, ...] = AFTER, opened: list | None = None):
    """``open_venue``: the run's fake venue and a candle reader, as ``cli.venue_for_tick`` returns them."""

    def open_venue(armed_list):
        if opened is not None:
            opened.append([(a.venue, a.pair, a.mode) for a in armed_list])
        return live.make_venue(), lambda _venue, _pair: _bars(closes)

    return open_venue


def _settle(live: _Live, *, opener=None) -> run.StopCancelSettleResult:
    return run.settle_stop_cancel_by_operator(
        venue=live.venue, pair=live.pair, open_venue=opener or _opener(live), home=live.home
    )


def _sends(live: _Live, since: int = 0) -> list:
    """Every request after ``since`` that places, changes or cancels an order."""
    calls = live.book.calls[since:]
    if live.venue == "kraken":
        return [c for c in calls if c.url.rsplit("/", 1)[-1] not in KRAKEN_READS]
    return [c for c in calls if c.method != "GET"]


def _stop_record_reads(live: _Live, since: int = 0) -> list:
    """Reads, after ``since``, of the arm's stop's own order record."""
    [order_id] = live.arm_cancel_ids()
    calls = live.book.calls[since:]
    if live.venue == "kraken":
        return [c for c in calls if c.url.endswith("/QueryOrders") and order_id in c.form["txid"].split(",")]
    return [
        c
        for c in calls
        if c.method == "GET"
        and order_id in urllib.parse.parse_qs(urllib.parse.urlsplit(c.url).query).get("order_ids", [])
    ]


def _held_alerts(home: Path, *, now: int) -> list[alerts.Alert]:
    return [a for a in alerts.collect(home, now=now) if a.kind == HELD]


def _tree(home: Path) -> dict[str, bytes | None]:
    return {p.relative_to(home).as_posix(): (p.read_bytes() if p.is_file() else None) for p in sorted(home.rglob("*"))}


class _Failing:
    """The run's venue, with one read raising."""

    def __init__(self, inner, failing: str) -> None:
        self._inner = inner
        self._failing = failing

    def __getattr__(self, name: str):
        if name == self._failing:

            def fail(*_args, **_kwargs):
                raise RuntimeError(CANARY)

            return fail
        return getattr(self._inner, name)


def _marker(home: Path, venue: str) -> None:
    """The live-state marker a newer, live-capable build leaves (``storage.live_marker``)."""
    payload = {
        "kind": "krellbot.live_state_marker",
        "note": "written by a newer build",
        "oldest_build": "1.0.0-rc.1",
        "schema_version": 1,
        "venues": {venue: ["arm", "stop"]},
    }
    (home / live_marker.MARKER_FILENAME).write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")


# ---- the loopback API ------------------------------------------------------------------------


def _client(home: Path, opener=None):
    app = _app(home)
    if opener is not None:
        app.state.krellbot.close_venue_opener = opener
    return app, _session(app)


def _post(app, session: dict[str, str] | None, payload: dict, **overrides: str) -> tuple[int, dict]:
    body = json.dumps({"schema_version": "1", "command": COMMAND, "payload": payload}).encode("utf-8")
    headers = dict(_base_headers(body))
    if session is not None:
        headers["Cookie"] = session["cookie"]
        headers["X-Krellbot-CSRF"] = session["csrf"]
    for name, value in overrides.items():
        headers[name.replace("_", "-")] = value
    status, _headers, raw = _call(
        app, method="POST", path="/api/v1/commands", body=body, headers=[(k, v) for k, v in headers.items() if v]
    )
    try:
        return status, json.loads(raw)
    except json.JSONDecodeError:
        return status, {"raw": raw.decode("utf-8", "replace")}


def _get(app, session: dict[str, str] | None, **overrides: str) -> tuple[int, bytes]:
    headers = {"Host": f"127.0.0.1:{TEST_PORT}"}
    if session is not None:
        headers["Cookie"] = session["cookie"]
    for name, value in overrides.items():
        headers[name.replace("_", "-")] = value
    status, _headers, raw = _call(app, method="GET", path=HOLDS_PATH, headers=list(headers.items()))
    return status, raw


def _holds_read(home: Path) -> tuple[int, bytes]:
    app, session = _client(home)
    return _get(app, session)


# ---- Operations lists each run a record holds --------------------------------------------------


@VENUES
def test_operations_lists_the_run_a_stop_cancel_record_holds_with_a_critical_alert(live_env, venue):
    live = _held_unread(live_env, venue)

    [hold] = alerts.stop_cancel_holds(live_env)
    assert (hold.venue, hold.pair, hold.mode, list(hold.order_ids)) == (
        venue,
        live.pair,
        "live",
        live.arm_cancel_ids(),
    )
    [alert] = _held_alerts(live_env, now=NOW + 120)
    assert (alert.severity, alert.code, alert.venue, alert.pair, alert.count, alert.acknowledged) == (
        alerts.SEVERITY_CRITICAL,
        run.STOP_CANCEL_UNRECONCILED,
        venue,
        live.pair,
        1,
        False,
    )
    status, raw = _holds_read(live_env)
    assert status == 200
    assert json.loads(raw) == {
        "schema_version": "1",
        "holds": [{"venue": venue, "pair": live.pair, "mode": "live", "order_ids": live.arm_cancel_ids()}],
    }
    for word in (run.STOP_CANCEL_DIR, ".json", str(live_env)):
        assert word.encode() not in raw


def test_a_run_without_a_record_and_a_record_without_its_run_are_not_listed(home):
    kraken = _armed(home, venue="kraken", pair=K_PAIR, mode="live")
    save_config(home, Config(armed=[kraken]))
    # A record no armed run owns: another venue, and the same market under the other mode.
    _plant(home, OwnershipIdentity(pack_id=PACK, venue="coinbase", pair=C_PAIR, mode="live"), ["order-orphan"])
    _plant(home, OwnershipIdentity(pack_id=PACK, venue="kraken", pair=K_PAIR, mode="paper"), ["OPAPER-ORPHAN"])

    assert alerts.stop_cancel_holds(home) == []
    assert _held_alerts(home, now=NOW) == []
    status, raw = _holds_read(home)
    assert (status, json.loads(raw)) == (200, {"schema_version": "1", "holds": []})


def test_paper_and_live_runs_held_by_a_record_are_listed_each_with_its_mode(home):
    live_arm = _armed(home, venue="kraken", pair=K_PAIR, mode="live")
    paper_arm = _armed(home, venue="coinbase", pair=C_PAIR, mode="paper")
    save_config(home, Config(armed=[live_arm, paper_arm]))
    _plant(home, _identity_of(live_arm), ["OSTOPA-AAAAA-BBBBBB"])
    _plant(home, _identity_of(paper_arm), ["paper-stop-1"])

    holds = alerts.stop_cancel_holds(home)

    assert [(h.venue, h.pair, h.mode, list(h.order_ids)) for h in holds] == [
        ("coinbase", C_PAIR, "paper", ["paper-stop-1"]),
        ("kraken", K_PAIR, "live", ["OSTOPA-AAAAA-BBBBBB"]),
    ]
    assert sorted((a.venue, a.pair, a.severity) for a in _held_alerts(home, now=NOW)) == [
        ("coinbase", C_PAIR, alerts.SEVERITY_CRITICAL),
        ("kraken", K_PAIR, alerts.SEVERITY_CRITICAL),
    ]


UNREADABLE = {
    "not_json": lambda path: path.write_text("{ " + CANARY),
    "not_an_object": lambda path: path.write_text(json.dumps([CANARY])),
    "names_no_stop": lambda path: path.write_text(json.dumps({"order_ids": [], "sizes": {}, "note": CANARY})),
    "a_folder": lambda path: path.mkdir(),
    "nested_too_deep": lambda path: path.write_text("[" * 100_000 + "]" * 100_000),
}


@pytest.mark.parametrize("shape", sorted(UNREADABLE))
def test_an_unreadable_record_is_listed_naming_nothing_and_costs_no_other_alert(home, shape):
    kraken = _armed(home, venue="kraken", pair=K_PAIR, mode="live")
    coinbase = _armed(home, venue="coinbase", pair=C_PAIR, mode="live")
    save_config(home, Config(armed=[kraken, coinbase]))
    _plant(home, _identity_of(coinbase), ["order-coinbase-stop"])
    path = run._stop_cancel_path(home, _identity_of(kraken))
    UNREADABLE[shape](path)
    live_gate.engage_kill(home, reason="operator stop", now=NOW)

    holds = {(h.venue, h.pair): list(h.order_ids) for h in alerts.stop_cancel_holds(home)}

    assert holds == {("kraken", K_PAIR): [], ("coinbase", C_PAIR): ["order-coinbase-stop"]}
    kinds = {(a.kind, a.venue) for a in alerts.collect(home, now=NOW + 60)}
    assert {(HELD, "kraken"), (HELD, "coinbase"), ("kill_switch", None)} <= kinds
    status, raw = _holds_read(home)
    assert status == 200
    assert CANARY.encode() not in raw


def test_a_file_where_the_record_folder_goes_lists_nothing_and_raises_nothing(home):
    save_config(home, Config(armed=[_armed(home, venue="kraken", pair=K_PAIR, mode="live")]))
    (home / run.STOP_CANCEL_DIR).write_text(CANARY)

    assert alerts.stop_cancel_holds(home) == []
    assert _held_alerts(home, now=NOW) == []


def test_listing_the_holds_and_the_alert_pass_write_nothing(home):
    kraken = _armed(home, venue="kraken", pair=K_PAIR, mode="live")
    save_config(home, Config(armed=[kraken]))
    _plant(home, _identity_of(kraken), ["OSTOPA-AAAAA-BBBBBB"])
    before = _tree(home)

    alerts.stop_cancel_holds(home)
    alerts.collect(home, now=NOW)

    assert _tree(home) == before


def test_an_ack_holds_while_the_record_stays_and_a_rewritten_record_raises_the_alert_again(home):
    kraken = _armed(home, venue="kraken", pair=K_PAIR, mode="live")
    save_config(home, Config(armed=[kraken]))
    path = _plant(home, _identity_of(kraken), ["OSTOPA-AAAAA-BBBBBB"])
    os.utime(path, (NOW, NOW))

    [alert] = _held_alerts(home, now=NOW + 60)
    assert (alert.first_ts, alert.acknowledged) == (NOW, False)
    alerts.acknowledge(home, alert.id, now=NOW + 70)
    [later] = _held_alerts(home, now=NOW + 600)
    assert (later.first_ts, later.acknowledged) == (NOW, True), "every poll is the same occurrence"

    os.utime(path, (NOW + 700, NOW + 700))  # a later exit or Close rewrote the record
    [again] = _held_alerts(home, now=NOW + 800)
    assert (again.first_ts, again.acknowledged) == (NOW + 700, False)


# ---- checking the stop settles the hold from the venue's answer only -------------------------


@VENUES
def test_checking_the_stop_settles_the_hold_from_the_venues_record_and_sends_nothing(live_env, venue):
    live = _held_unread(live_env, venue)
    live.book.hide_records = False  # the venue shows the cancelled stop's record again
    owned, base = live.owned(), live.base()
    sent = len(live.book.calls)

    result = _settle(live)

    assert (result.code, result.ok, result.effect, result.mode) == ("stop_cancel_settled", True, "changed", "live")
    assert "Nothing was sent" in result.message
    assert _cancel_records(live_env) == []
    assert _stop_record_reads(live, sent), "the stop's own record was read"
    assert _sends(live, sent) == [], "nothing was placed, cancelled or sold"
    assert (live.owned(), live.base(), _stop_holds(live_env)) == (owned, base, [])
    assert alerts.stop_cancel_holds(live_env) == []
    assert _held_alerts(live_env, now=NOW + 120) == []

    assert live.tick(AFTER) == 0  # the run is no longer held: it re-protects what it owns
    assert "stop_cancel_pending" not in _record_at(live_env, _bar_ts(AFTER))["detail"]
    assert (live.stops_placed(), live.sells()) == ([live.qty], [])


@VENUES
def test_a_stop_that_sold_before_its_cancel_is_held_for_the_operator_as_the_record_settles(live_env, venue):
    live = _live(live_env, venue)
    sold = _sell_part_of_the_stop(live)
    live.hide_the_stops_record_after_the_cancel()
    assert live.tick(EXIT) == 0
    assert _recorded_ids(live_env) == live.arm_cancel_ids()
    assert (live.sells(), _stop_holds(live_env)) == ([], [])
    live.book.hide_records = False
    owned, base = live.owned(), live.base()
    sent = len(live.book.calls)

    result = _settle(live)

    assert (result.code, result.ok, result.effect) == ("stop_sale_held", True, "changed")
    assert "Unresolved orders" in result.message
    hold = _held_for(live_env, sold)
    assert _cancel_records(live_env) == []
    assert _sends(live, sent) == []
    assert (live.owned(), live.base()) == (owned, base), "only the venue's record moves what the run owns"

    assert live.tick(AFTER) == 0
    assert (live.sells(), live.stops_placed()) == ([], []), "nothing is sold or re-protected for what the stop sold"
    resolved = run.resolve_order_by_operator(
        coid=hold, outcome=run.OPERATOR_EXECUTED, executed_qty=str(sold), confirmation=hold, home=live_env
    )
    assert resolved.code == "order_resolved"
    assert live.tick(LATER) == 0
    assert live.stops_placed() == [live.qty - sold], "only what the run still owns is re-protected"
    assert live.sells() == []


@VENUES
def test_a_stop_that_filled_in_full_is_held_until_its_listed_fill_settles_it(live_env, venue):
    """The stop executed in full and left the book after its record was written; its fill is listed.

    Checking the stop reads its record and holds what the journal has not debited yet, as the
    tick's own read does: the tick then debits the listed fill, and the next tick settles the hold
    by it. Nothing is sent, sold or re-protected.
    """
    live = _live(live_env, venue)
    live.only_the_arms_stop_rests()
    _plant(live_env, _identity(live), live.arm_cancel_ids())
    live.book._fill_the_arms_stop()  # the venue executes the whole stop; its fill is listed
    owned, base = live.owned(), live.base()
    sent = len(live.book.calls)

    result = _settle(live)

    assert (result.code, result.ok, result.effect) == ("stop_sale_held", True, "changed")
    assert _stop_record_reads(live, sent), "the stop's own record was read"
    hold = _held_for(live_env, live.qty)
    assert _cancel_records(live_env) == []
    assert _sends(live, sent) == []
    assert (live.owned(), live.base()) == (owned, base), "the check journals nothing"

    assert live.tick(AFTER) == 0  # the tick debits the stop's listed fill
    assert live.owned() == 0
    _settled_by_its_listed_fill(live, live_env, hold, live.qty)
    assert (live.sells(), live.stops_placed()) == ([], [])


@VENUES
def test_a_stop_the_venue_still_shows_resting_keeps_the_hold_and_is_not_cancelled_again(live_env, venue):
    live = _live(live_env, venue)
    sold = _sell_part_of_the_stop(live)
    live.accept_the_cancel_but_leave_the_stop_open()
    assert live.tick(EXIT) == 0
    [path] = _cancel_records(live_env)
    recorded = path.read_bytes()
    cancels = live.cancelled()
    sent = len(live.book.calls)

    result = _settle(live)

    assert (result.code, result.ok, result.effect) == ("stop_still_resting", False, "unchanged")
    assert "hold stays" in result.message
    assert path.read_bytes() == recorded
    assert (live.cancelled(), _sends(live, sent)) == (cancels, [])
    assert live.arm_stop_resting()

    live.apply_the_accepted_cancel()  # the venue applies the cancel; the stop leaves the book having sold `sold`
    result = _settle(live)

    assert (result.code, result.ok) == ("stop_sale_held", True)
    _held_for(live_env, sold)
    assert _cancel_records(live_env) == []
    assert (live.cancelled(), _sends(live, sent)) == (cancels, [])


@VENUES
def test_a_venue_that_does_not_show_the_stops_record_leaves_the_hold(live_env, venue):
    live = _held_unread(live_env, venue)
    [path] = _cancel_records(live_env)
    recorded = path.read_bytes()
    sent = len(live.book.calls)

    result = _settle(live)

    assert (result.code, result.ok, result.effect) == ("stop_record_unavailable", False, "unchanged")
    assert "hold stays" in result.message
    assert path.read_bytes() == recorded
    assert _stop_record_reads(live, sent), "the venue was asked"
    assert _sends(live, sent) == []
    assert live.tick(AFTER) == 0
    detail = _record_at(live_env, _bar_ts(AFTER))["detail"]
    assert (detail["intent_refused"], detail["stop_cancel_pending"]) == (run.STOP_CANCEL_UNRECONCILED, True)
    assert (live.sells(), live.stops_placed()) == ([], [])


def _opener_raising(live: _Live):
    def open_venue(_armed_list):
        raise RuntimeError(CANARY)

    return open_venue


def _opener_refusing(live: _Live):
    return lambda _armed_list: f"live refused: {CANARY}"


def _opener_without_candles(live: _Live):
    return lambda _armed_list: (live.make_venue(), lambda _venue, _pair: [])


def _opener_failing_candles(live: _Live):
    def read(_venue, _pair):
        raise RuntimeError(CANARY)

    return lambda _armed_list: (live.make_venue(), read)


def _opener_failing(read: str):
    return lambda live: lambda _armed_list: (_Failing(live.make_venue(), read), lambda _v, _p: _bars(AFTER))


NO_ANSWER = {
    "the_venue_cannot_be_opened": (_opener_raising, "venue_unavailable"),
    "the_venue_is_refused": (_opener_refusing, "venue_unavailable"),
    "no_candle": (_opener_without_candles, "candles_unavailable"),
    "the_candle_read_fails": (_opener_failing_candles, "candles_unavailable"),
    "the_snapshot_fails": (_opener_failing("snapshot"), "venue_unavailable"),
    "the_record_read_fails": (_opener_failing("stop_records"), "stop_record_unavailable"),
}


@VENUES
@pytest.mark.parametrize("case", sorted(NO_ANSWER))
def test_without_an_answer_from_the_venue_the_hold_stays(live_env, venue, case):
    live = _held_unread(live_env, venue)
    live.book.hide_records = False  # only the failure under test keeps the answer away
    [path] = _cancel_records(live_env)
    recorded = path.read_bytes()
    make_opener, code = NO_ANSWER[case]
    sent = len(live.book.calls)

    result = _settle(live, opener=make_opener(live))

    assert (result.code, result.ok) == (code, False)
    assert "hold stays" in result.message
    assert CANARY not in result.message
    assert path.read_bytes() == recorded
    assert (_sends(live, sent), _stop_holds(live_env)) == ([], [])


@VENUES
def test_checking_the_stop_waits_while_a_tick_runs(live_env, venue):
    live = _held_unread(live_env, venue)
    live.book.hide_records = False
    opened: list = []
    lock = TickLock(live_env, venue)
    assert lock.acquire()
    try:
        result = _settle(live, opener=_opener(live, opened=opened))
    finally:
        lock.release()

    assert (result.code, result.ok, result.effect) == ("tick_running", False, "refused")
    assert opened == [], "the venue is not opened while a tick holds the lock"
    assert len(_cancel_records(live_env)) == 1

    assert _settle(live, opener=_opener(live, opened=opened)).code == "stop_cancel_settled"
    assert opened == [[(venue, live.pair, "live")]], "the venue is opened for this run only"


def test_checking_a_run_no_record_holds_changes_nothing(live_env):
    live = _live(live_env, "kraken")
    opened: list = []

    result = _settle(live, opener=_opener(live, opened=opened))

    assert (result.code, result.ok, result.effect) == ("nothing_held", True, "unchanged")
    assert (opened, live.book.calls) == ([], [])


@pytest.mark.parametrize(
    ("venue", "pair", "code"),
    [
        ("kraken", "ETHUSD", "not_armed"),
        ("", K_PAIR, "bad_input"),
        ("kraken", "", "bad_input"),
        ("kraken", None, "bad_input"),
        (7, K_PAIR, "bad_input"),
    ],
)
def test_a_request_for_no_armed_run_changes_nothing(live_env, venue, pair, code):
    live = _live(live_env, "kraken")
    path = _plant(live_env, _identity(live), live.arm_cancel_ids())

    result = run.settle_stop_cancel_by_operator(venue=venue, pair=pair, open_venue=_opener(live), home=live_env)

    assert (result.code, result.ok, result.effect) == (code, False, "refused")
    assert path.exists() and live.book.calls == []


@pytest.mark.parametrize("shape", sorted(UNREADABLE))
def test_a_record_krellbot_cannot_read_stays_and_the_venue_is_not_asked(live_env, shape):
    live = _live(live_env, "kraken")
    path = run._stop_cancel_path(live_env, _identity(live))
    path.parent.mkdir(parents=True, exist_ok=True)
    UNREADABLE[shape](path)
    opened: list = []

    result = _settle(live, opener=_opener(live, opened=opened))

    assert (result.code, result.ok, result.effect) == ("record_unreadable", False, "refused")
    assert "hold stays" in result.message
    assert CANARY not in result.message
    assert (opened, live.book.calls) == ([], [])
    assert path.exists()


def test_a_paper_run_is_answered_in_the_paper_venues_words(home):
    paper = _armed(home, venue="kraken", pair=K_PAIR, mode="paper")
    save_config(home, Config(armed=[paper]))
    path = _plant(home, _identity_of(paper), ["paper-stop-1"])
    assert not hasattr(PaperVenue, "stop_records"), "the paper venue keeps no stop record to read"

    class _PaperBook:
        def snapshot(self):
            return {"balances": {}, "open_orders": []}

    result = run.settle_stop_cancel_by_operator(
        venue="kraken", pair=K_PAIR, open_venue=lambda _armed: (_PaperBook(), lambda _v, _p: _bars(AFTER)), home=home
    )

    assert (result.code, result.ok, result.mode) == ("stop_record_unavailable", False, "paper")
    assert "paper venue" in result.message
    assert "exchange" not in result.message
    assert path.exists()


@VENUES
def test_on_this_paper_only_build_live_sends_stay_refused_and_checking_the_stop_needs_none(home, monkeypatch, venue):
    monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "1")
    assert release_policy.PAPER_ONLY_RELEASE is True
    live = _live(home, venue)

    assert live.tick(EXIT) == 1
    refused = [r["detail"] for r in _records(home) if r["detail"].get("reason") == "live_refused"]
    assert [d["code"] for d in refused] == [release_policy.CODE_PAPER_ONLY_RELEASE]
    with pytest.raises(PaperOnlyReleaseError):
        live.make_venue().cancel_stops(live.pair, own={_coid(venue, live.pair, "entry", ENTRY_BAR)})
    assert (_sends(live), live.arm_stop_resting()) == ([], True)

    # A record a live-capable build left before its cancel; the stop then left the book.
    _plant(home, _identity(live), live.arm_cancel_ids())
    _cancel_at_the_venue(live)
    sent = len(live.book.calls)

    result = _settle(live)

    assert (result.code, result.ok) == ("stop_cancel_settled", True)
    assert _stop_record_reads(live, sent)
    assert _sends(live) == [], "settling needed no live send"
    assert _cancel_records(home) == []


def test_a_build_that_cannot_manage_the_homes_live_state_leaves_its_live_records(home):
    live = _live(home, "kraken")
    path = _plant(home, _identity(live), live.arm_cancel_ids())
    recorded = path.read_bytes()
    _marker(home, "kraken")
    opened: list = []

    result = _settle(live, opener=_opener(live, opened=opened))

    assert (result.code, result.ok, result.effect) == (live_marker.CODE_LIVE_READ_ONLY, False, "refused")
    assert (opened, live.book.calls) == ([], [])
    assert path.read_bytes() == recorded
    assert ".json" not in result.message


# ---- the command keeps the loopback API's gates -----------------------------------------------


@VENUES
def test_the_settle_command_answers_in_plain_words_naming_no_order_or_path(live_env, venue):
    live = _held_unread(live_env, venue)
    live.book.hide_records = False
    app, session = _client(live_env, _opener(live))
    sent = len(live.book.calls)

    status, body = _post(app, session, {"venue": venue, "pair": live.pair})

    assert status == 200
    assert set(body) == {"schema_version", "correlation_id", "code", "ok", "effect", "message", "venue", "pair", "mode"}
    assert (body["code"], body["ok"], body["effect"], body["mode"]) == ("stop_cancel_settled", True, "changed", "live")
    assert (body["venue"], body["pair"]) == (venue, live.pair)
    raw = json.dumps(body)
    for word in (*live.arm_cancel_ids(), run.STOP_CANCEL_DIR, ".json", str(live_env)):
        assert word not in raw
    assert _cancel_records(live_env) == []
    assert _sends(live, sent) == []


def test_the_settle_command_refuses_a_request_that_is_not_well_formed(live_env):
    live = _live(live_env, "kraken")
    path = _plant(live_env, _identity(live), live.arm_cancel_ids())
    app, session = _client(live_env, _opener(live))

    status, body = _post(app, session, {"venue": ["kraken"], "pair": live.pair})

    assert (status, body["code"], body["ok"], body["effect"]) == (200, "bad_input", False, "refused")
    assert path.exists() and live.book.calls == []


@pytest.mark.parametrize("gate", ["no-session", "no-csrf", "wrong-csrf", "foreign-origin", "foreign-host"])
def test_the_settle_command_keeps_the_session_csrf_origin_and_host_gate(live_env, gate):
    live = _held_unread(live_env, "kraken")
    live.book.hide_records = False
    [path] = _cancel_records(live_env)
    recorded = path.read_bytes()
    opened: list = []
    app, session = _client(live_env, _opener(live, opened=opened))
    overrides: dict[str, str] = {}
    if gate == "no-session":
        session = None
    elif gate == "no-csrf":
        overrides["X_Krellbot_CSRF"] = ""
    elif gate == "wrong-csrf":
        overrides["X_Krellbot_CSRF"] = CANARY
    elif gate == "foreign-origin":
        overrides["Origin"] = "http://evil.example"
    else:
        overrides["Host"] = "evil.example:8080"

    status, _body = _post(app, session, {"venue": "kraken", "pair": live.pair}, **overrides)

    assert status == 403
    assert opened == []
    assert path.read_bytes() == recorded


@pytest.mark.parametrize("gate", ["no-session", "foreign-origin", "foreign-host"])
def test_the_holds_read_keeps_the_session_origin_and_host_gate(home, gate):
    kraken = _armed(home, venue="kraken", pair=K_PAIR, mode="live")
    save_config(home, Config(armed=[kraken]))
    _plant(home, _identity_of(kraken), ["OSTOPA-AAAAA-BBBBBB"])
    app, session = _client(home)
    presented: dict[str, str] | None = session
    overrides: dict[str, str] = {}
    if gate == "no-session":
        presented = None
    elif gate == "foreign-origin":
        overrides["Origin"] = "http://evil.example"
    else:
        overrides["Host"] = "evil.example:8080"

    status, raw = _get(app, presented, **overrides)

    assert status == 403
    assert b"OSTOPA" not in raw
    assert _get(app, session)[0] == 200


def test_a_read_only_tailnet_session_sees_the_holds_and_cannot_settle_them(live_env):
    from krellbot.api.tailnet import write_remote_scope
    from tests.test_tailnet_session_read_only_scope import _serve, _tailnet_session

    live = _live(live_env, "kraken")
    path = _plant(live_env, _identity(live), live.arm_cancel_ids())
    recorded = path.read_bytes()
    command = {"command": COMMAND, "payload": {"venue": "kraken", "pair": live.pair}}
    served = live_env / "served"
    served.mkdir()

    with _serve(served, live_env, tailnet=True) as server:
        remote = _tailnet_session(server)
        status, _headers, raw = remote.send("POST", "/api/v1/commands", command)
        assert (status, json.loads(raw)["code"]) == (403, "remote_read_only")
        assert path.read_bytes() == recorded
        status, _headers, raw = remote.get(HOLDS_PATH)
        assert status == 200
        assert [(h["venue"], h["pair"]) for h in json.loads(raw)["holds"]] == [("kraken", live.pair)]

        # With scope ``full`` the same request reaches the command, which still waits for the tick lock.
        write_remote_scope(live_env, "full")
        lock = TickLock(live_env, "kraken")
        assert lock.acquire()
        try:
            status, _headers, raw = _tailnet_session(server).send("POST", "/api/v1/commands", command)
        finally:
            lock.release()

    assert (status, json.loads(raw)["code"]) == (200, "tick_running")
    assert path.read_bytes() == recorded
    assert live.book.calls == []
