"""A held fill of a resolved stop is listed with what the operator needs, and counted once.

When the operator resolves a repaired stop without fill ids, a fill naming
that stop listed later may be one the assertion already counted, so the
engine holds it instead of debiting it. Operations must show which fill it
is: the unresolved row of that hold carries ``held_fill`` (``fill_id``,
``stop_order_id``, ``qty``), and no other row has the key. The operator then
answers with the part of the fill the assertion did not count. That part is
taken off once: a replayed bar, a restart and later ticks take off nothing
more, and nothing is sold of the external units.

The engine runs on the fake exchanges of
``test_repaired_stop_with_lost_reply_is_counted_once`` with the release gate
patched in-process; ``PAPER_ONLY_RELEASE`` stays True in source.
"""

from __future__ import annotations

import json
import os
import pickle
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

import pytest
from fakes.live_grant import write_grant

from krellbot import run
from krellbot.application.operations import list_unresolved_orders
from krellbot.execution.obligations import read_obligations
from tests.test_live_missing_stop_is_replaced_not_sold import (
    EXTERNAL,
    _arm,
    _bars,
    _CoinbaseLive,
    _identity,
    _KrakenLive,
    _owned,
    _records,
    _seed_owned,
    _unresolved,
)
from tests.test_operations_unresolved_orders_api import _build_app, _get, _session
from tests.test_repaired_stop_with_lost_reply_is_counted_once import (
    _assert_held,
    _debited_ids,
    _execute_stop_part,
    _hold_alerts,
    _lose_the_stop_reply,
    _resolve_unseen_execution,
    _stop_qty_total,
    _tick,
    _venue_hiding,
)

NOW = 2_000_000_000
HELD_FILL_KEYS = {"fill_id", "stop_order_id", "qty"}


@pytest.fixture(params=["kraken", "coinbase"])
def live(request, home, monkeypatch, live_capable_release):
    """A live arm owning its entry on the fake exchange, whose protective stop is missing."""
    monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "1")
    cls = {"kraken": _KrakenLive, "coinbase": _CoinbaseLive}[request.param]
    write_grant(home, venue=cls.venue, pair=cls.pair)
    _arm(home, venue=cls.venue, pair=cls.pair)
    _seed_owned(home, venue=cls.venue, pair=cls.pair, qty=cls.qty)
    return cls(home)


def _overlapping_fill_held(live) -> tuple[str, str, Decimal, Decimal]:
    """One fill of the repaired stop, of which the operator's earlier assertion counted only part.

    The stop executes three fifths in a single fill the venue does not list
    yet. The operator resolves the stop as two fifths executed. The fill is
    then listed and held. Returns the stop coid, the hold coid, the fill's
    quantity and what the assertion counted.
    """
    stop_coid = _lose_the_stop_reply(live)
    fill_qty, counted = live.qty * 3 / 5, live.qty * 2 / 5
    _execute_stop_part(live, fill_qty, fill_id="FILL-ONE")
    bars = _bars("13", "14")
    assert _tick(live, bars, _venue_hiding(live, "FILL-ONE")) == 0
    _assert_held(live, bars, stop_coid)
    _resolve_unseen_execution(live, stop_coid, counted)
    assert _stop_qty_total(live) == counted

    assert _tick(live, _bars("13", "14", "15")) == 0
    hold = run._unlinked_sell_coid(_identity(live), "FILL-ONE")
    assert _unresolved(live.home) == {hold: run.UNLINKED_SELL_KIND}
    assert _stop_qty_total(live) == counted, "the held fill is not taken off"
    return stop_coid, hold, fill_qty, counted


def test_the_operations_list_names_the_held_fill_its_stop_and_its_quantity(live):
    stop_coid, hold, fill_qty, _counted = _overlapping_fill_held(live)

    [row] = list_unresolved_orders(live.home, now=NOW)
    assert row["client_order_id"] == hold
    assert set(row["held_fill"]) == HELD_FILL_KEYS
    assert row["held_fill"]["fill_id"] == "FILL-ONE"
    assert row["held_fill"]["stop_order_id"] == stop_coid
    assert Decimal(row["held_fill"]["qty"]) == fill_qty
    assert "E" not in row["held_fill"]["qty"], "the quantity is a plain decimal"

    app = _build_app(live.home)
    status, _headers, body, _cookies = _get(app, "/api/v1/operations/unresolved-orders", headers=_session(app))
    assert status == 200, body
    [served] = json.loads(body.decode("utf-8"))["orders"]
    assert served == row


def test_the_unaccounted_part_of_a_held_fill_is_taken_off_once(live):
    stop_coid, hold, fill_qty, counted = _overlapping_fill_held(live)

    above = run.resolve_order_by_operator(
        coid=hold,
        outcome=run.OPERATOR_EXECUTED,
        executed_qty=str(fill_qty + Decimal("0.00000001")),
        confirmation=hold,
        home=live.home,
    )
    assert above.code == "executed_qty_above_requested", "the answer is bounded by the whole fill"
    assert _stop_qty_total(live) == counted

    remainder = fill_qty - counted
    resolved = run.resolve_order_by_operator(
        coid=hold, outcome=run.OPERATOR_EXECUTED, executed_qty=str(remainder), confirmation=hold, home=live.home
    )
    assert resolved.code == "order_resolved"
    assert _stop_qty_total(live) == fill_qty, "only the remainder is taken off"
    assert _owned(live) == live.qty - fill_qty
    assert list_unresolved_orders(live.home, now=NOW) == []

    # The same bar again (a restart replays it), then later bars.
    for closes in (("13", "14", "15"), ("13", "14", "15"), ("13", "14", "15", "15"), ("13", "14", "15", "15", "15")):
        assert _tick(live, _bars(*closes)) == 0
    assert _stop_qty_total(live) == fill_qty, "the held fill is taken off once"
    assert _debited_ids(live) == [], "the fill is never debited by id"
    assert _owned(live) == live.qty - fill_qty
    assert _hold_alerts(live, hold) == 1, "a resolved hold is never committed again"
    assert _unresolved(live.home) == {}
    assert list_unresolved_orders(live.home, now=NOW) == []
    assert not read_obligations(live.home).blocks_entries(venue=live.venue, mode="live")
    assert live.sells() == []
    assert live.stop_coids() == [stop_coid], "no stop is re-placed"
    assert live.base_balance() == EXTERNAL + live.qty - fill_qty, "nothing is sold"


def test_a_held_fill_that_the_assertion_counted_whole_takes_nothing_off(live):
    stop_coid, hold, _fill_qty, counted = _overlapping_fill_held(live)

    resolved = run.resolve_order_by_operator(
        coid=hold, outcome=run.OPERATOR_NOT_EXECUTED, confirmation=hold, home=live.home
    )
    assert resolved.code == "order_resolved"
    for closes in (("13", "14", "15"), ("13", "14", "15", "15")):
        assert _tick(live, _bars(*closes)) == 0
    assert _stop_qty_total(live) == counted, "already accounted for takes nothing off"
    assert _debited_ids(live) == []
    assert _unresolved(live.home) == {}
    assert live.sells() == []
    assert live.stop_coids() == [stop_coid]


# ---- a fresh process on the same home --------------------------------------------------------

ROOT = Path(__file__).resolve().parents[1]

# Later ticks in a new interpreter: nothing of this process's memory reaches them, only the
# home on disk and the fake exchange's own state. The release gate is lifted in that process
# exactly as the ``live_capable_release`` fixture lifts it here; the source stays paper-only.
FRESH_PROCESS_TICKS = """
import pickle
import sys
from pathlib import Path

from krellbot import release_policy

release_policy.PAPER_ONLY_RELEASE = False
from tests.test_live_missing_stop_is_replaced_not_sold import _bars
from tests.test_repaired_stop_with_lost_reply_is_counted_once import _tick

state = Path(sys.argv[1])
live = pickle.loads(state.read_bytes())
codes = [_tick(live, _bars(*closes.split(","))) for closes in sys.argv[2:]]
state.write_bytes(pickle.dumps(live))
print(codes)
"""


def _tick_in_a_fresh_process(live, state: Path, *closes: str):
    """Run one tick per ``closes`` (comma-separated, as ``_bars`` takes them) in a new Python process.

    Returns ``live`` as that process left it: the exchange's orders, balances and calls.
    """
    state.write_bytes(pickle.dumps(live))
    paths = [str(ROOT), str(ROOT / "tests"), *filter(None, [os.environ.get("PYTHONPATH")])]
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(paths)}
    assert env["KRELLBOT_HOME"] == str(live.home), "the new process uses the same home"
    proc = subprocess.run(
        [sys.executable, "-c", FRESH_PROCESS_TICKS, str(state), *closes],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.split() == ["[" + ", ".join(["0"] * len(closes)) + "]"], proc.stdout
    return pickle.loads(state.read_bytes())


def test_a_fresh_process_on_the_same_home_takes_off_nothing_more_of_a_held_fill(live, tmp_path_factory):
    stop_coid, hold, fill_qty, counted = _overlapping_fill_held(live)
    remainder = fill_qty - counted
    assert Decimal(0) < remainder < fill_qty, "the earlier answer overlaps the fill in part"

    resolved = run.resolve_order_by_operator(
        coid=hold, outcome=run.OPERATOR_EXECUTED, executed_qty=str(remainder), confirmation=hold, home=live.home
    )
    assert resolved.code == "order_resolved"
    assert _stop_qty_total(live) == fill_qty, "only the remainder is taken off"
    records, calls = len(_records(live.home)), len(live.exchange.calls)

    # The resolved bar replayed, then two later bars: each tick in its own new process, as the
    # scheduler runs them.
    state = tmp_path_factory.mktemp("fresh-process") / "live.pickle"
    for closes in ("13,14,15", "13,14,15,15", "13,14,15,15,15"):
        live = _tick_in_a_fresh_process(live, state, closes)
        assert len(live.exchange.calls) > calls, "the new process read the exchange"
        calls = len(live.exchange.calls)
    assert len(_records(live.home)) > records, "the new processes ticked on this home"
    assert _stop_qty_total(live) == fill_qty, "a fresh process takes off nothing more"
    assert _debited_ids(live) == [], "the fill is never debited by id"
    assert _owned(live) == live.qty - fill_qty
    assert _hold_alerts(live, hold) == 1, "a resolved hold is never committed again"
    assert _unresolved(live.home) == {}
    assert list_unresolved_orders(live.home, now=NOW) == []
    assert not read_obligations(live.home).blocks_entries(venue=live.venue, mode="live")
    assert live.sells() == []
    assert live.stop_coids() == [stop_coid], "no stop is re-placed"
    assert live.base_balance() == EXTERNAL + live.qty - fill_qty, "nothing is sold of the external units"


# ---- only that hold carries held_fill --------------------------------------------------------


def _seed(home: Path, rows: list[tuple[str, dict]]) -> None:
    from krellbot.storage.database import OperationalStore

    store = OperationalStore(home / "ops.sqlite")
    store.connect()
    with store.transaction() as conn:
        for kind, payload in rows:
            conn.execute(
                "INSERT INTO ledger (kind, payload) VALUES (?, ?)",
                (kind, json.dumps(payload, sort_keys=True, separators=(",", ":"))),
            )


def _held(coid: str, body: dict, *, ts: int) -> list[tuple[str, dict]]:
    return [
        ("outbox", {"coid": coid, "body": json.dumps(body), "sent": False, "ts": ts}),
        ("needs_reconcile", {"coid": coid, "ts": ts}),
    ]


def test_no_other_unresolved_order_carries_a_held_fill(home: Path):
    hold_body = {"kind": run.UNLINKED_SELL_KIND, "pair": "BTC/USD", "fill_id": "F-1", "qty": "0.25"}
    _seed(
        home,
        [
            *_held("held", {**hold_body, "order_coid": "stop-1"}, ts=NOW - 50),
            # An unlinkable sell names no stop: it is not a fill of a resolved stop.
            *_held("unlinked", hold_body, ts=NOW - 40),
            *_held("stop", {"kind": "stop", "pair": "BTC/USD", "qty": "0.25"}, ts=NOW - 30),
            *_held("no-fill-id", {**hold_body, "order_coid": "stop-1", "fill_id": ""}, ts=NOW - 20),
            *_held("zero", {**hold_body, "order_coid": "stop-1", "qty": "0"}, ts=NOW - 10),
            *_held("bad-qty", {**hold_body, "order_coid": "stop-1", "qty": "NaN"}, ts=NOW - 9),
            *_held("unreadable", {}, ts=NOW - 8),
            ("outbox", {"coid": "raw", "body": "not json", "sent": False, "ts": NOW - 7}),
        ],
    )
    rows = {row["client_order_id"]: row for row in list_unresolved_orders(home, now=NOW)}
    assert set(rows) == {"held", "unlinked", "stop", "no-fill-id", "zero", "bad-qty", "unreadable", "raw"}
    assert rows["held"]["held_fill"] == {"fill_id": "F-1", "stop_order_id": "stop-1", "qty": "0.25"}
    for coid, row in rows.items():
        if coid != "held":
            assert set(row) == {"client_order_id", "age_seconds", "last_lookup_result"}, row


def test_a_resolved_held_fill_leaves_the_list(home: Path):
    body = {"kind": run.UNLINKED_SELL_KIND, "fill_id": "F-1", "qty": "0.25", "order_coid": "stop-1"}
    _seed(home, [*_held("held", body, ts=NOW - 50), ("intent_resolved", {"coid": "held", "outcome": "absent"})])
    assert list_unresolved_orders(home, now=NOW) == []


def test_the_operations_list_knows_the_engines_exit_hold_kind():
    from krellbot.application import operations

    assert operations._EXIT_HOLD_KIND == run.UNLINKED_SELL_KIND
