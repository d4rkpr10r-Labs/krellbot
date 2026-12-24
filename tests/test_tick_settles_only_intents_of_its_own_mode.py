"""A tick settles only the intents of its own mode.

A tick settles an unresolved intent from the evidence of the venue it talks
to, and that evidence is one mode's. A paper venue's ``order_outcome`` answers
an authoritative ``absent`` for any order it never saw, so a paper tick that
looked up a live order would settle it from paper truth: the live hold on new
entries would lift, and whatever the order executed at the exchange would never
be journaled. A live venue never saw a paper order either.

So a tick settles only the intents whose Outbox record stores the tick's mode,
the one mode its arms share. The scheduler refuses to tick a venue whose arms
mix modes; a tick over such arms settles nothing. Any other intent is left as
it is: no lookup, no write, nothing sent again. That holds for every kind: an
entry, an exit, a repaired stop, and the holds a run commits and never sends.
A stop hold of another mode is left even when the journal already explains it.
Such an intent keeps holding new entries of its own mode on its venue, and only
those, so this mode's runs there trade on. It stays listed in Operations until
a settle of its own mode or the operator retires it. ``reconcile_intents``
settles the same way, by the mode of the venue's runs. A config it cannot
decode names no run, so it settles nothing.

Every intent committed since v0.9.6 stores its mode and its venue. Rows from
v0.9.5 and earlier store neither (they were paper sends): naming no venue, no
tick has ever settled them, and they hold entries on every venue, as before.
An intent whose record names a venue but no readable mode (a damaged row) may
be either mode's: no tick settles it, it holds entries of both modes on its
venue, and only the operator resolves it, from Operations. A stored mode is
read as the Outbox writes it, never guessed: text that is neither ``paper``
nor ``live`` (``LIVE``, `` live``) is no tick's mode, so no tick settles that
intent either.

The read-only skip of a build that cannot manage the home's live state is
pinned in ``test_downgrade_never_strands_a_live_position.py``. It stays: such
a build leaves a venue's live arms out of its tick, so the paper arms left give
the tick its mode, and their orders are still settled. Through
``reconcile_intents`` it settles no live intent on any venue, even one its
marker does not list.

Every venue is a fake or the paper venue. ``live_capable_release`` patches
``PAPER_ONLY_RELEASE`` in-process; it stays True in source.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest
from fakes.live_grant import write_grant

from krellbot import journal as kb_journal
from krellbot import release_policy, run
from krellbot.application import alerts as kb_alerts
from krellbot.application import operations as kb_operations
from krellbot.config import ArmedPack, Config, config_path, save_config
from krellbot.execution import obligations as kb_obligations
from krellbot.execution.obligations import read_obligations
from krellbot.pack.model import Candle
from krellbot.run.reconcile import OwnershipIdentity, stop_fill_explained
from krellbot.storage import live_marker
from krellbot.storage.database import OperationalStore
from krellbot.storage.outbox import Outbox, audit_needs_reconcile
from krellbot.venues.base import Balance, OpenOrder, OrderOutcome, OrderRef, PairRules, Truth
from krellbot.venues.paper import PaperVenue

pytestmark = pytest.mark.usefixtures("live_capable_release")

VENUE = "kraken"
OTHER_VENUE = "coinbase"
PAIR = "SUIUSD"
OTHER_PAIR = "ETHUSD"
PAPER_PACK = "own-mode-paper"
LIVE_PACK = "own-mode-live"
UNKNOWN_PACK = "own-mode-unknown"
H = 3_600_000
NOW = 1_700_000_000
# The packs enter when close crosses above sma2: on the last of these bars.
CLOSES = ("10", "10", "12")
ENTRY_BAR = 2 * H
# The bar of an earlier entry whose reply was lost.
LOST_BAR = H
RULES = PairRules(ordermin=Decimal("0.01"), costmin=Decimal("0.5"), lot_decimals=8, price_decimals=5)
LIVE_IDENTITY = OwnershipIdentity(pack_id=LIVE_PACK, venue=VENUE, pair=PAIR, mode="live")


def _bars() -> list[Candle]:
    return [
        Candle(
            ts_ms=i * H, open=Decimal(c), high=Decimal(c) + 1, low=Decimal(c) - 1, close=Decimal(c), volume=Decimal(100)
        )
        for i, c in enumerate(CLOSES)
    ]


def _coid(pack: str, bar_ts: int, *, pair: str = PAIR, intent: str = "entry") -> str:
    return run.coid_for(pack_id=pack, pack_version="1.0.0", venue=VENUE, pair=pair, bar_ts=bar_ts, intent=intent)


# ---- home ---------------------------------------------------------------------------------


def _armed(home: Path, *, mode: str, pack: str, pair: str = PAIR, venue: str = VENUE) -> ArmedPack:
    path = home / f"{pack}.json"
    body = {
        "schema_version": 1,
        "id": pack,
        "version": "1.0.0",
        "label": "Own mode",
        "author": "krellbot tests",
        "timeframe": "1h",
        "indicators": {"sma2": {"fn": "sma", "src": "close", "len": 2}},
        "entry": ["close", "crosses_above", "sma2"],
        "exit": ["close", "crosses_below", "sma2"],
        "risk": {"max_account_pct": 100, "stop": {"type": "pct", "pct": 50}},
        "markets": [{"venue": venue, "pair": PAIR}, {"venue": venue, "pair": OTHER_PAIR}],
    }
    path.write_text(json.dumps(body), encoding="utf-8")
    return ArmedPack(
        pack_path=str(path),
        pack_sha256="0" * 64,
        pack_id=pack,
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


def _arm(home: Path, *arms: ArmedPack) -> None:
    save_config(home, Config(armed=list(arms)))


def _authorize_live(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "1")
    write_grant(home, venue=VENUE, pair=PAIR)


def _order(kind: str, pair: str) -> dict:
    """An order's own fields in its Outbox body, as the tick commits an entry, an exit or a repaired stop."""
    return {"kind": kind, "qty": "5", "pair": pair, **({} if kind == "exit" else {"stop": "6"})}


def _body(pack: str, pair: str, kind: str = "entry") -> str:
    body = {**_order(kind, pair), "pack_id": pack, "pack_version": "1.0.0", "bar_ts": LOST_BAR}
    return json.dumps(body, separators=(",", ":"), sort_keys=True)


def _commit_lost(home: Path, coid: str, body: str, *, mode: str) -> str:
    """Commit ``body`` in ``mode`` on ``VENUE`` and lose the send: unresolved, unsent and unmarked."""

    def reply_lost(_coid: str, _body: str) -> None:
        raise OSError("connection reset before the reply")

    with pytest.raises(OSError):
        Outbox(OperationalStore(home / "ops.sqlite")).dispatch(coid, body, reply_lost, mode=mode, venue=VENUE)
    return coid


def _lose(home: Path, *, mode: str, pack: str, pair: str = PAIR, kind: str = "entry") -> str:
    """An order committed in ``mode`` on ``VENUE`` whose reply was lost: unresolved, its outcome unknown."""
    return _commit_lost(home, _coid(pack, LOST_BAR, pair=pair, intent=kind), _body(pack, pair, kind), mode=mode)


def _acknowledged_live_exit(home: Path) -> str:
    """A live exit the exchange acknowledged: tracked, it is an obligation until what it executed is read."""
    coid = _coid(LIVE_PACK, LOST_BAR, intent="exit")
    state, _ref = run._dispatch_place(
        home=home,
        mode="live",
        venue=VENUE,
        coid=coid,
        body=json.dumps(_order("exit", PAIR), separators=(",", ":"), sort_keys=True),
        venue_obj=_LiveVenue(),
        identity={"pack_id": LIVE_PACK, "pack_version": "1.0.0", "bar_ts": LOST_BAR},
        track=True,
    )
    assert state == "sent"
    return coid


def _unmarked_live_exit_hold(home: Path) -> str:
    """A live run's exit hold (a sell no order of the run explains), committed but never marked for reconcile.

    That is the hold's state when its process stops between the Outbox commit
    and the ``needs_reconcile`` marker (``run._commit_exit_hold``).
    """
    fill_id = "F-unlinked-sell"
    coid = run._unlinked_sell_coid(LIVE_IDENTITY, fill_id)
    body = {
        "kind": run.UNLINKED_SELL_KIND,
        "pair": PAIR,
        "qty": "5",
        "fill_id": fill_id,
        "pack_id": LIVE_PACK,
        "pack_version": "1.0.0",
        "bar_ts": LOST_BAR,
    }
    return _commit_lost(home, coid, json.dumps(body, separators=(",", ":"), sort_keys=True), mode="live")


def _lose_as_stored(home: Path, stored: dict) -> str:
    """The same lost entry, its Outbox row carrying ``stored`` besides its coid, body and sent flag."""
    coid = _coid(UNKNOWN_PACK, LOST_BAR)
    payload = json.dumps({"coid": coid, "body": _body(UNKNOWN_PACK, PAIR), "sent": False, **stored})
    with OperationalStore(home / "ops.sqlite").transaction() as conn:
        conn.execute("INSERT INTO ledger (kind, payload) VALUES ('outbox', ?)", (payload,))
    return coid


def _ledger(home: Path) -> list[tuple[int, str, object]]:
    return [
        (row_id, kind, json.loads(payload))
        for row_id, kind, payload in OperationalStore(home / "ops.sqlite").read_ledger()
    ]


def _rows_naming(home: Path, coid: str) -> list[tuple[int, str, object]]:
    """Every ledger row about ``coid``: its Outbox row, reconcile markers, lookups and resolution."""
    return [row for row in _ledger(home) if isinstance(row[2], dict) and row[2].get("coid") == coid]


def _rows_added(home: Path, coid: str, before: list[tuple[int, str, object]]) -> list[str]:
    """The kinds of the ledger rows about ``coid`` written since ``before``, whose rows stay as they were.

    A send marks the Outbox row sent in place, so it changes ``before``.
    """
    rows = _rows_naming(home, coid)
    assert rows[: len(before)] == before, "a row about the order was rewritten"
    return [kind for _id, kind, _payload in rows[len(before) :]]


def _resolution(home: Path, coid: str) -> tuple[str, str] | None:
    resolved = [p for _id, kind, p in _ledger(home) if kind == kb_obligations.RESOLVED_KIND and p.get("coid") == coid]
    return (resolved[0]["outcome"], resolved[0]["evidence"]) if resolved else None


def _unresolved(home: Path) -> dict[str, str | None]:
    """Each unresolved intent's coid, with the mode its Outbox record stores."""
    return {o.coid: o.mode for o in read_obligations(home).unresolved}


def _accounted(home: Path, coid: str) -> list[dict]:
    """Journal records that account what ``coid`` executed."""
    return [
        r
        for r in kb_journal.read_records_lenient(home)
        if isinstance(r.get("detail"), dict) and r["detail"].get("resolved_coid") == coid
    ]


def _listed(home: Path) -> list[str]:
    """The client order ids Operations lists as unresolved."""
    return [row["client_order_id"] for row in kb_operations.list_unresolved_orders(home, now=NOW)]


def _tick(home: Path, venue_obj) -> int:
    return run.tick(venue=VENUE, venue_obj=venue_obj, reader=lambda _v, _p: _bars(), home=home, clock=lambda: NOW)


# ---- venues -------------------------------------------------------------------------------


class _PaperVenue(PaperVenue):
    """The paper venue, remembering each order it is asked about."""

    def __init__(self, home: Path) -> None:
        self.calls: list[tuple] = []
        super().__init__(
            VENUE,
            rules_provider=lambda _pair: RULES,
            candle_reader=lambda *_: _bars(),
            home=home,
            starting_cash=Decimal(1000),
            clock=lambda: NOW,
            timeframe_for_pair=lambda _pair: "1h",
        )
        self._wallet = Path(home) / "run" / f"paper-{VENUE}.json"

    def order_outcome(self, coid: str, *, pair: str) -> OrderOutcome:
        self.calls.append(("order_outcome", coid, pair))
        return super().order_outcome(coid, pair=pair)

    def order_by_coid(self, coid: str) -> OpenOrder | None:
        self.calls.append(("order_by_coid", coid))
        return super().order_by_coid(coid)

    def about(self, coid: str) -> list[tuple]:
        return [call for call in self.calls if coid in call]

    def orders(self) -> set[str]:
        """Every coid the paper wallet holds an order or a fill for: what was sent to it."""
        state = json.loads(self._wallet.read_text(encoding="utf-8"))
        return {o.get("coid") for o in [*state["open_orders"], *state["recent_fills"]]}

    def bought(self) -> list[str]:
        state = json.loads(self._wallet.read_text(encoding="utf-8"))
        return [f["coid"] for f in state["recent_fills"] if f["side"] == "buy"]


class _LiveVenue:
    """A live venue that records every call and has no record of any order.

    ``order_outcome`` answers an authoritative ``absent`` for any order, the
    answer that retires whatever it is asked about.
    """

    mode = "live"

    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def about(self, coid: str) -> list[tuple]:
        return [call for call in self.calls if coid in call]

    def bought(self) -> list[str]:
        return [call[1] for call in self.calls if call[0] == "place_entry_with_stop"]

    def rules(self, pair: str) -> PairRules:
        self.calls.append(("rules", pair))
        return RULES

    def snapshot(self) -> Truth:
        self.calls.append(("snapshot",))
        return Truth(balances=[Balance(asset="USD", free=Decimal(1000))], open_orders=[], recent_fills=[])

    def order_by_coid(self, coid: str) -> OpenOrder | None:
        self.calls.append(("order_by_coid", coid))
        return None

    def order_outcome(self, coid: str, *, pair: str) -> OrderOutcome:
        self.calls.append(("order_outcome", coid, pair))
        return OrderOutcome(status="absent", authoritative=True)

    def place_entry_with_stop(self, coid: str, qty: Decimal, stop: Decimal, *, pair: str) -> OrderRef:
        self.calls.append(("place_entry_with_stop", coid, pair, qty))
        return OrderRef(id=f"O-{coid}", coid=coid, pair=pair, side="buy", qty=qty, filled_qty=qty, stop_price=stop)

    def place_exit(self, coid: str, qty: Decimal, *, pair: str) -> OrderRef:
        self.calls.append(("place_exit", coid, pair, qty))
        return OrderRef(id=f"O-{coid}", coid=coid, pair=pair, side="sell", qty=qty, filled_qty=qty)

    def place_stop(self, coid: str, qty: Decimal, stop: Decimal, *, pair: str) -> OrderRef:
        self.calls.append(("place_stop", coid, pair, qty))
        return OrderRef(
            id=f"O-{coid}", coid=coid, pair=pair, side="sell", qty=qty, filled_qty=Decimal(0), stop_price=stop
        )

    def cancel_stops(self, pair: str, *args, **kwargs) -> None:
        self.calls.append(("cancel_stops", pair))

    def raise_stop(self, pair: str, new_stop: Decimal) -> None:
        self.calls.append(("raise_stop", pair, new_stop))


# ---- the other mode's order is left as it is ---------------------------------------------


def test_a_paper_tick_never_settles_a_live_order_on_its_venue(home):
    # A live run's entry lost its reply and was audited; the run was then
    # disarmed. The order and the marker of a build that manages it remain.
    lost_live = _lose(home, mode="live", pack=LIVE_PACK)
    audit_needs_reconcile(OperationalStore(home / "ops.sqlite"), coid=lost_live)
    live_marker.raise_marker(home, VENUE, {live_marker.REASON_OUTBOX_INTENT})
    assert not live_marker.guard(home).blocked, "this build manages the live state: no read-only skip"
    # A paper run on the same venue and pair, whose own earlier entry was lost.
    lost_paper = _lose(home, mode="paper", pack=PAPER_PACK)
    _arm(home, _armed(home, mode="paper", pack=PAPER_PACK))
    before = _rows_naming(home, lost_live)
    paper = _PaperVenue(home)

    assert _tick(home, paper) == 0

    # The live order is never looked up, settled, accounted or sent again.
    assert paper.about(lost_live) == []
    assert _rows_naming(home, lost_live) == before
    assert _accounted(home, lost_live) == []
    assert lost_live not in paper.orders()
    assert _unresolved(home) == {lost_live: "live"}
    # The paper tick settles its own order from paper evidence, as before.
    assert _resolution(home, lost_paper) == ("absent", "venue_record_complete")
    # The live order holds live entries on the venue, not paper ones: the paper run buys.
    view = read_obligations(home)
    assert view.blocks_entries(venue=VENUE, mode="live")
    assert not view.blocks_entries(venue=VENUE, mode="paper")
    assert paper.bought() == [_coid(PAPER_PACK, ENTRY_BAR)]
    # It stays in Operations, and its reconcile alert stays raised.
    assert _listed(home) == [lost_live]
    assert [a.code for a in kb_alerts.collect(home, now=NOW) if a.kind == "needs_reconcile"] == [lost_live]


def test_a_live_tick_never_settles_a_paper_order_on_its_venue(home, monkeypatch):
    # A paper run's entry lost its reply and was audited; the run was then disarmed.
    lost_paper = _lose(home, mode="paper", pack=PAPER_PACK)
    audit_needs_reconcile(OperationalStore(home / "ops.sqlite"), coid=lost_paper)
    # A live run on the same venue and pair, whose own earlier entry was lost.
    lost_live = _lose(home, mode="live", pack=LIVE_PACK)
    _arm(home, _armed(home, mode="live", pack=LIVE_PACK))
    _authorize_live(home, monkeypatch)
    before = _rows_naming(home, lost_paper)
    live = _LiveVenue()

    assert _tick(home, live) == 0

    # The exchange is never asked about the paper order; it is left as it was.
    assert live.about(lost_paper) == []
    assert _rows_naming(home, lost_paper) == before
    assert _accounted(home, lost_paper) == []
    assert _unresolved(home) == {lost_paper: "paper"}
    # The live tick settles its own order from the venue's record, as before.
    assert ("order_outcome", lost_live, PAIR) in live.calls
    assert _resolution(home, lost_live) == ("absent", "venue_record_complete")
    # The paper order holds paper entries on the venue, not live ones: the live run buys.
    view = read_obligations(home)
    assert view.blocks_entries(venue=VENUE, mode="paper")
    assert not view.blocks_entries(venue=VENUE, mode="live")
    assert live.bought() == [_coid(LIVE_PACK, ENTRY_BAR)]
    assert _listed(home) == [lost_paper]


def test_a_paper_tick_never_settles_a_live_exit_the_exchange_acknowledged(home):
    # A live run's exit was acknowledged, so what it executed is still to be read;
    # the run was then disarmed.
    live_exit = _acknowledged_live_exit(home)
    assert not live_marker.guard(home).blocked, "this build manages the live state: no read-only skip"
    _arm(home, _armed(home, mode="paper", pack=PAPER_PACK))
    before = _rows_naming(home, live_exit)
    paper = _PaperVenue(home)

    assert _tick(home, paper) == 0

    assert paper.about(live_exit) == []
    assert _rows_naming(home, live_exit) == before
    assert _accounted(home, live_exit) == []
    assert live_exit not in paper.orders()
    assert _unresolved(home) == {live_exit: "live"}
    assert _listed(home) == [live_exit]
    assert [a.code for a in kb_alerts.collect(home, now=NOW) if a.kind == "needs_reconcile"] == [live_exit]


def test_a_paper_tick_never_settles_a_live_repaired_stop(home):
    # A live run's repaired stop lost its reply and was audited; the run was then disarmed.
    # The paper venue has no ``stop_outcome``, so its ``order_outcome`` would answer for it.
    lost_stop = _lose(home, mode="live", pack=LIVE_PACK, kind="stop")
    audit_needs_reconcile(OperationalStore(home / "ops.sqlite"), coid=lost_stop)
    _arm(home, _armed(home, mode="paper", pack=PAPER_PACK))
    before = _rows_naming(home, lost_stop)
    paper = _PaperVenue(home)

    assert _tick(home, paper) == 0

    assert paper.about(lost_stop) == []
    assert _rows_naming(home, lost_stop) == before
    assert _accounted(home, lost_stop) == []
    assert lost_stop not in paper.orders()
    assert _unresolved(home) == {lost_stop: "live"}
    assert _listed(home) == [lost_stop]


def test_a_live_exit_hold_is_marked_for_the_operator_only_by_a_settle_of_its_own_mode(home):
    # A live run's exit hold, never marked for reconcile; the run was then disarmed.
    hold = _unmarked_live_exit_hold(home)
    _arm(home, _armed(home, mode="paper", pack=PAPER_PACK))
    before = _rows_naming(home, hold)
    paper = _PaperVenue(home)

    assert _tick(home, paper) == 0

    # A paper tick leaves it as it is: no marker is written for it.
    assert paper.about(hold) == []
    assert _rows_naming(home, hold) == before
    assert _unresolved(home) == {hold: "live"}

    # A settle of its own mode marks it for the operator, once. No venue order
    # carries a hold's coid, so nothing is looked up, and only the operator settles it.
    _arm(home, _armed(home, mode="live", pack=LIVE_PACK))
    live = _LiveVenue()
    for _ in range(2):
        assert run.reconcile_intents(venue=VENUE, venue_obj=live, home=home, clock=lambda: NOW) == "done"

    assert live.about(hold) == []
    assert _rows_added(home, hold, before) == ["needs_reconcile"]
    assert _unresolved(home) == {hold: "live"}
    assert [a.code for a in kb_alerts.collect(home, now=NOW) if a.kind == "needs_reconcile"] == [hold]


def test_a_live_stop_hold_the_journal_explains_waits_for_a_settle_of_its_own_mode(home):
    """The mode filter comes first: a paper tick leaves another mode's stop hold, even one the journal explains."""
    stop_coid = _coid(LIVE_PACK, LOST_BAR, intent="stop")
    # A live run's stop executed by its order record only, so a stop hold was committed and marked.
    [hold] = run._commit_unlisted_stop_holds(
        home,
        _armed(home, mode="live", pack=LIVE_PACK),
        LIVE_IDENTITY,
        (run._UnlistedStop(coid=stop_coid, order_ids=("O-stop",), qty=Decimal(5), explained=Decimal(0)),),
        bar_ts=LOST_BAR,
    )
    # A later live tick debited the stop's fill by id; the run was then disarmed.
    kb_journal.append(
        {
            "ts": NOW - 60,
            "kind": "tick",
            "venue": VENUE,
            "pack": LIVE_PACK,
            "bar_ts": LOST_BAR,
            "detail": {"pair": PAIR, "mode": "live", "stop_fills": [{"id": "F-stop", "coid": stop_coid, "qty": "5"}]},
        }
    )
    assert stop_fill_explained(home, LIVE_IDENTITY) == {stop_coid: Decimal(5)}, "the journal explains all it holds"
    _arm(home, _armed(home, mode="paper", pack=PAPER_PACK))
    before = _rows_naming(home, hold)
    paper = _PaperVenue(home)

    assert _tick(home, paper) == 0

    # It stays unresolved, listed and alerted until a settle of its own mode or the operator.
    assert _rows_naming(home, hold) == before
    assert _resolution(home, hold) is None
    assert _unresolved(home) == {hold: "live"}
    assert _listed(home) == [hold]
    assert [a.code for a in kb_alerts.collect(home, now=NOW) if a.kind == "needs_reconcile"] == [hold]

    # A settle of its own mode retires it from the journal, with no lookup.
    _arm(home, _armed(home, mode="live", pack=LIVE_PACK))
    live = _LiveVenue()

    assert run.reconcile_intents(venue=VENUE, venue_obj=live, home=home, clock=lambda: NOW) == "done"

    assert live.about(hold) == []
    assert _rows_added(home, hold, before) == [kb_obligations.RESOLVED_KIND]
    assert _resolution(home, hold) == ("filled", "stop_fill_listed")
    assert _unresolved(home) == {}
    assert [a for a in kb_alerts.collect(home, now=NOW) if a.kind == "needs_reconcile"] == []


# ---- an order whose mode cannot be read ---------------------------------------------------

NO_READABLE_MODE = {
    # v0.9.5 and earlier committed paper sends with neither a mode nor a venue.
    "older_home": {},
    # A damaged row: it names the venue, but its mode cannot be read.
    "mode_missing": {"venue": VENUE},
    "mode_null": {"venue": VENUE, "mode": None},
    "mode_blank": {"venue": VENUE, "mode": ""},
    "mode_not_text": {"venue": VENUE, "mode": 7},
}


@pytest.mark.parametrize("stored", sorted(NO_READABLE_MODE))
@pytest.mark.parametrize("mode", ["paper", "live"])
def test_an_order_without_a_readable_mode_is_settled_by_no_tick_and_holds_both_modes(home, monkeypatch, mode, stored):
    unknown = _lose_as_stored(home, NO_READABLE_MODE[stored])
    _arm(home, _armed(home, mode=mode, pack=PAPER_PACK if mode == "paper" else LIVE_PACK))
    if mode == "live":
        _authorize_live(home, monkeypatch)
    before = _rows_naming(home, unknown)
    venue_obj = _PaperVenue(home) if mode == "paper" else _LiveVenue()

    assert _tick(home, venue_obj) == 0

    # It may be either mode's order, so no venue's evidence settles it.
    assert venue_obj.about(unknown) == []
    assert _rows_naming(home, unknown) == before
    assert _unresolved(home) == {unknown: None}
    # Until it is settled it holds both modes' entries on its venue: this run buys nothing.
    view = read_obligations(home)
    assert view.blocks_entries(venue=VENUE, mode="paper")
    assert view.blocks_entries(venue=VENUE, mode="live")
    assert venue_obj.bought() == []
    # The operator settles it from Operations; nothing is sent for it.
    resolved = run.resolve_order_by_operator(
        coid=unknown, outcome=run.OPERATOR_NOT_EXECUTED, confirmation=unknown, home=home, clock=lambda: NOW
    )
    assert resolved.code == "order_resolved"
    assert not read_obligations(home).blocks_entries(venue=VENUE, mode=mode)
    assert _rows_added(home, unknown, before) == [kb_obligations.OPERATOR_ASSERTION_KIND, kb_obligations.RESOLVED_KIND]


# A damaged row whose stored mode is text, but neither "paper" nor "live" as the Outbox writes them.
NEITHER_MODE = {"upper_case": "LIVE", "padded": " live", "title_case": "Paper"}


@pytest.mark.parametrize("stored", sorted(NEITHER_MODE))
@pytest.mark.parametrize("mode", ["paper", "live"])
def test_an_order_whose_stored_mode_is_neither_paper_nor_live_is_settled_by_no_tick(home, monkeypatch, mode, stored):
    unknown = _lose_as_stored(home, {"venue": VENUE, "mode": NEITHER_MODE[stored]})
    _arm(home, _armed(home, mode=mode, pack=PAPER_PACK if mode == "paper" else LIVE_PACK))
    if mode == "live":
        _authorize_live(home, monkeypatch)
    before = _rows_naming(home, unknown)
    venue_obj = _PaperVenue(home) if mode == "paper" else _LiveVenue()

    assert _tick(home, venue_obj) == 0

    # A mode is read as written, never guessed: no venue's evidence settles it.
    assert venue_obj.about(unknown) == []
    assert _rows_naming(home, unknown) == before
    assert _unresolved(home) == {unknown: NEITHER_MODE[stored]}
    assert _listed(home) == [unknown]
    # The operator settles it from Operations; nothing is sent for it.
    resolved = run.resolve_order_by_operator(
        coid=unknown, outcome=run.OPERATOR_NOT_EXECUTED, confirmation=unknown, home=home, clock=lambda: NOW
    )
    assert resolved.code == "order_resolved"
    assert _unresolved(home) == {}
    assert _rows_added(home, unknown, before) == [kb_obligations.OPERATOR_ASSERTION_KIND, kb_obligations.RESOLVED_KIND]


# ---- a tick or a reconcile with no one mode ------------------------------------------------


def test_a_tick_over_arms_of_both_modes_settles_no_order(home, monkeypatch):
    """One venue's evidence cannot be both modes'. The scheduler refuses to tick such a venue."""
    lost_paper = _lose(home, mode="paper", pack=PAPER_PACK, pair=OTHER_PAIR)
    lost_live = _lose(home, mode="live", pack=LIVE_PACK)
    _arm(
        home,
        _armed(home, mode="live", pack=LIVE_PACK),
        _armed(home, mode="paper", pack=PAPER_PACK, pair=OTHER_PAIR),
    )
    _authorize_live(home, monkeypatch)
    before = {coid: _rows_naming(home, coid) for coid in (lost_paper, lost_live)}
    venue_obj = _LiveVenue()

    assert _tick(home, venue_obj) == 0

    assert venue_obj.about(lost_paper) == []
    assert venue_obj.about(lost_live) == []
    assert {coid: _rows_naming(home, coid) for coid in before} == before
    assert _unresolved(home) == {lost_paper: "paper", lost_live: "live"}


def test_a_build_read_only_for_live_state_settles_the_orders_of_the_paper_runs_it_ticks(home, monkeypatch):
    """The read-only skip stays: it leaves the live arm out, and the paper arms left give the tick its mode."""
    lost_live = _lose(home, mode="live", pack=LIVE_PACK)
    lost_paper = _lose(home, mode="paper", pack=PAPER_PACK, pair=OTHER_PAIR)
    _arm(
        home,
        _armed(home, mode="live", pack=LIVE_PACK),
        _armed(home, mode="paper", pack=PAPER_PACK, pair=OTHER_PAIR),
    )
    live_marker.raise_marker(home, VENUE, {live_marker.REASON_OUTBOX_INTENT})
    # This build ships paper-only, so it cannot manage the venue's live state.
    monkeypatch.setattr(release_policy, "PAPER_ONLY_RELEASE", True)
    assert live_marker.guard(home).blocked
    before = _rows_naming(home, lost_live)
    paper = _PaperVenue(home)

    assert _tick(home, paper) == 1, "the live arm is not ticked"

    assert _resolution(home, lost_paper) == ("absent", "venue_record_complete")
    assert paper.about(lost_live) == []
    assert _rows_naming(home, lost_live) == before
    assert _unresolved(home) == {lost_live: "live"}


def test_reconcile_now_settles_only_the_orders_of_its_runs_mode(home):
    lost_paper = _lose(home, mode="paper", pack=PAPER_PACK)
    lost_live = _lose(home, mode="live", pack=LIVE_PACK)
    _arm(home, _armed(home, mode="paper", pack=PAPER_PACK))
    before = _rows_naming(home, lost_live)
    paper = _PaperVenue(home)

    assert run.reconcile_intents(venue=VENUE, venue_obj=paper, home=home, clock=lambda: NOW) == "done"

    assert _resolution(home, lost_paper) == ("absent", "venue_record_complete")
    assert paper.about(lost_live) == []
    assert _rows_naming(home, lost_live) == before
    assert _unresolved(home) == {lost_live: "live"}


def test_reconcile_now_takes_its_mode_from_the_runs_on_its_own_venue(home):
    """A live run on another venue does not stop a reconcile here settling this venue's paper orders."""
    lost_paper = _lose(home, mode="paper", pack=PAPER_PACK)
    lost_live = _lose(home, mode="live", pack=LIVE_PACK)
    _arm(
        home,
        _armed(home, mode="paper", pack=PAPER_PACK),
        _armed(home, mode="live", pack=LIVE_PACK, venue=OTHER_VENUE),
    )
    before = _rows_naming(home, lost_live)
    paper = _PaperVenue(home)

    assert run.reconcile_intents(venue=VENUE, venue_obj=paper, home=home, clock=lambda: NOW) == "done"

    assert _resolution(home, lost_paper) == ("absent", "venue_record_complete")
    assert paper.about(lost_live) == []
    assert _rows_naming(home, lost_live) == before


def test_reconcile_now_on_a_venue_with_no_run_settles_no_order(home):
    lost_paper = _lose(home, mode="paper", pack=PAPER_PACK)
    lost_live = _lose(home, mode="live", pack=LIVE_PACK)
    before = {coid: _rows_naming(home, coid) for coid in (lost_paper, lost_live)}
    venue_obj = _LiveVenue()

    assert run.reconcile_intents(venue=VENUE, venue_obj=venue_obj, home=home, clock=lambda: NOW) == "done"

    assert venue_obj.about(lost_paper) == []
    assert venue_obj.about(lost_live) == []
    assert {coid: _rows_naming(home, coid) for coid in before} == before


def test_reconcile_now_in_a_build_read_only_for_live_state_settles_no_live_order_on_any_venue(home, monkeypatch):
    """Not even on a venue its marker does not list, whose runs are live and give the settle its mode."""
    lost_live = _lose(home, mode="live", pack=LIVE_PACK)
    _arm(home, _armed(home, mode="live", pack=LIVE_PACK))
    live_marker.raise_marker(home, OTHER_VENUE, {live_marker.REASON_OUTBOX_INTENT})
    # This build ships paper-only, so it cannot manage the live state the marker records.
    monkeypatch.setattr(release_policy, "PAPER_ONLY_RELEASE", True)
    guard = live_marker.guard(home)
    assert guard.blocked and not guard.covers(VENUE), "the marker does not list this venue: no read-only refusal"
    before = _rows_naming(home, lost_live)
    live = _LiveVenue()

    assert run.reconcile_intents(venue=VENUE, venue_obj=live, home=home, clock=lambda: NOW) == "done"

    assert live.about(lost_live) == []
    assert _rows_naming(home, lost_live) == before
    assert _unresolved(home) == {lost_live: "live"}


# A config.json that names no run, because it cannot be decoded.
UNDECODABLE_CONFIG = {"not_json": b'{"armed": [', "not_utf8": b'{"armed": [\xff]}'}


@pytest.mark.parametrize("raw", sorted(UNDECODABLE_CONFIG))
def test_reconcile_now_with_a_config_it_cannot_decode_settles_no_order(home, raw):
    lost_paper = _lose(home, mode="paper", pack=PAPER_PACK)
    config_path(home).write_bytes(UNDECODABLE_CONFIG[raw])
    before = _rows_naming(home, lost_paper)
    paper = _PaperVenue(home)

    assert run.reconcile_intents(venue=VENUE, venue_obj=paper, home=home, clock=lambda: NOW) == "done"

    assert paper.about(lost_paper) == []
    assert _rows_naming(home, lost_paper) == before
    assert _unresolved(home) == {lost_paper: "paper"}


@pytest.mark.parametrize("adapter", ["paper", "kraken", "coinbase", "unknown"])
def test_scheduler_checks_the_adapter_against_the_arms_read_under_lock(home, monkeypatch, adapter):
    from krellbot import cli
    from krellbot.venues.coinbase import CoinbaseVenue
    from krellbot.venues.kraken import KrakenVenue

    class OfflineKraken(_LiveVenue, KrakenVenue):
        pass

    class OfflineCoinbase(_LiveVenue, CoinbaseVenue):
        pass

    paper = _armed(home, mode="paper", pack=PAPER_PACK)
    live = _armed(home, mode="live", pack=LIVE_PACK)
    _authorize_live(home, monkeypatch)
    first, second = (paper, live) if adapter == "paper" else (live, paper)
    _arm(home, first)
    lost = _lose(home, mode=second.mode, pack=second.pack_id)
    before = _rows_naming(home, lost)
    obj = {
        "paper": lambda: _PaperVenue(home),
        "kraken": OfflineKraken,
        "coinbase": OfflineCoinbase,
        "unknown": _LiveVenue,
    }[adapter]()
    monkeypatch.setattr(obj, "snapshot", lambda: pytest.fail("read evidence before checking mode"))
    monkeypatch.setattr(run, "_now_seconds", lambda: NOW)

    def build(*, armed_list, **kwargs):
        assert [a.mode for a in armed_list] == [first.mode]
        _arm(home, second)
        return obj, lambda *_: pytest.fail("read candles for the wrong mode")

    monkeypatch.setattr(cli, "venue_for_tick", build)
    assert cli._tick_one_venue(home, VENUE, offline=None, fetch=None, transport=None) == 1
    assert obj.calls == []
    assert _unresolved(home) == {lost: second.mode}
    assert _rows_naming(home, lost) == before


@pytest.mark.parametrize("mode", ["live", "unknown", None])
def test_direct_calls_refuse_disagreeing_or_invalid_adapter_modes(home, mode):
    _arm(home, _armed(home, mode="paper", pack=PAPER_PACK))
    lost = _lose(home, mode="paper", pack=PAPER_PACK)
    before = _rows_naming(home, lost)
    obj = _LiveVenue()
    obj.mode = mode
    assert run.reconcile_intents(venue=VENUE, venue_obj=obj, home=home, clock=lambda: NOW) == "done"
    assert _tick(home, obj) == 1
    assert obj.calls == []
    assert _rows_naming(home, lost) == before
    assert _unresolved(home) == {lost: "paper"}


@pytest.mark.parametrize("mode,pack", [("paper", PAPER_PACK), ("live", LIVE_PACK)])
@pytest.mark.parametrize("operation", ["tick", "reconcile"])
@pytest.mark.parametrize("declared", [False, True], ids=["untyped", "matching"])
def test_direct_adapter_must_declare_its_own_mode(home, monkeypatch, mode, pack, operation, declared):
    _arm(home, _armed(home, mode=mode, pack=pack))
    if mode == "live":
        _authorize_live(home, monkeypatch)
    lost = _lose(home, mode=mode, pack=pack)
    before = _rows_naming(home, lost)
    monkeypatch.delattr(_LiveVenue, "mode")
    obj = _LiveVenue()
    if declared:
        obj.mode = mode
    else:
        monkeypatch.setattr(obj, "snapshot", lambda: pytest.fail("read evidence from an untyped adapter"))

    if operation == "tick":
        assert _tick(home, obj) == (0 if declared else 1)
    else:
        assert run.reconcile_intents(venue=VENUE, venue_obj=obj, home=home, clock=lambda: NOW) == "done"

    if declared:
        assert ("snapshot",) in obj.calls
        assert ("order_outcome", lost, PAIR) in obj.calls
        assert _resolution(home, lost) == ("absent", "venue_record_complete")
    else:
        assert obj.calls == []
        assert _rows_naming(home, lost) == before
        assert _unresolved(home) == {lost: mode}
