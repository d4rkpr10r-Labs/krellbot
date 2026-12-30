"""When a change between two saved revisions reaches a run.

The strategy comparison's running mode (``RevisionCompare``, "This revision
and what runs") lists each change between the revision a run uses and a saved
one, and says when it takes effect on that run. Each of those sentences is
pinned here against the real arm path and the real tick (``run.tick``), on
paper and live side by side, with an in-memory venue, a fake keyring and an
isolated home. A re-arm is a disarm, then an arm of the saved revision:
``PaperService`` for paper (the workstation's commands), ``run.disarm_pack``
and ``run.arm_pack`` for live (``arm_pack`` is what the web ``live.arm``
calls).

- A saved revision that is not armed never reaches a run: the tick reads only
  the file the record armed.
- Rules (``indicators``, ``entry``, ``exit``): after a re-arm the tick decides
  from the next closed bar it checks, and never decides again a bar the
  earlier revision decided.
- ``risk.stop``: the run moves a resting stop only on a bar where the new
  revision's entry rule holds, and only to that revision's stop. A lower stop
  sends nothing for the stop resting alone on the pair, and on paper no stop
  resting on the pair is lowered, even when a lower one is listed first (the
  real ``PaperVenue`` only ever raises). A live venue may set every stop on
  the pair to the new price (``CoinbaseVenue.raise_stop``), so the comparison
  claims no direction for a live run.
- ``risk.max_account_pct``: an open position keeps its size; the new cap sizes
  the next entry.
- ``markets`` and ``timeframe``: a venue and pair keep one armed record until
  it is disarmed, and the run keeps its pair and the timeframe of the file it
  armed. A revision for another pair arms as a run of its own.
- ``label``, ``author``, ``origin`` and ``parameters`` change no venue call and
  no decision. ``version`` names the orders (their client ids), so the
  comparison does not call it unused.
- Live: arming a revision live needs an unexpired operator grant for that
  venue and pair. An arm does not use the grant up, and the shipped
  paper-only release arms nothing live.

Live runs use ``live_capable_release`` as the suite's other live tests do;
``PAPER_ONLY_RELEASE`` stays True in source and paper runs here use the
shipped release. No credentials, no orders, no network.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest
from fakes.live_grant import DEFAULT_EXPIRES_AT, write_grant

from krellbot import cli, release_policy, run, secrets
from krellbot import journal as kb_journal
from krellbot.application import live_gate
from krellbot.application.paper import PaperService
from krellbot.application.strategy import StrategyDraftService
from krellbot.config import load_config
from krellbot.pack.model import Candle
from krellbot.venues.base import UNKNOWN_OUTCOME, Balance, KeyPerms, OpenOrder, OrderOutcome, OrderRef, PairRules, Truth
from krellbot.venues.paper import PaperVenue, default_rules

VENUE = "kraken"
PAIR = "SUIUSD"
OTHER_PAIR = "ETHUSD"
BASE = "SUI"
H = 3_600_000

KRAKEN_KEY = "FAKE_KEY_FOR_KRAKEN_TESTS"
KRAKEN_SECRET = "kQH5HW/8p1uGOVjbgWA7FunAmGO8lsSUXNsu3eow76sz84Q18fWxnyRzBHCd3pd5nE9qa99HAZtuZuj6F1huXg=="

# Closes, oldest first. The first revision enters when close crosses above its
# 2-bar average and exits when it crosses below. The tick decides only the
# latest closed bar it is given.
ENTRY = ("10", "10", "12")  # bar 2: entry, its stop 50% below 12 = 6
HOLD = (*ENTRY, "13")  # bar 3: no signal
EXIT = (*HOLD, "10")  # bar 4: the exit rule
ENTRY_AGAIN = (*EXIT, "12")  # bar 5: the entry rule, flat after the exit
CROSS_AGAIN = (*HOLD, "11", "14")  # bar 5: the entry rule while the position is still held (bar 4 never checked)

MODES = pytest.mark.parametrize("mode", ["paper", "live"])
# The revision armed in a re-arm keeps the running version, or carries a new one.
NEXT_VERSIONS = pytest.mark.parametrize("next_version", ["1.0.0", "1.1.0"])


def _pack(
    *,
    exit_rule: list | None = None,
    stop_pct: int = 50,
    cap: int = 100,
    pair: str = PAIR,
    timeframe: str = "1h",
    **fields: object,
) -> dict:
    pack = {
        "schema_version": 1,
        "id": "rearm-timing",
        "version": "1.0.0",
        "label": "Re-arm timing",
        "author": "krellbot tests",
        "timeframe": timeframe,
        "indicators": {"sma": {"fn": "sma", "src": "close", "len": 2}},
        "entry": ["close", "crosses_above", "sma"],
        "exit": exit_rule or ["close", "crosses_below", "sma"],
        "risk": {"max_account_pct": cap, "stop": {"type": "pct", "pct": stop_pct}},
        "markets": [{"venue": VENUE, "pair": pair}],
    }
    pack.update(fields)
    return pack


def _save(home: Path, pack: dict, *, parent: str | None = None) -> str:
    """A saved, runnable library revision of ``pack``."""
    service = StrategyDraftService(home=home)
    summary = service.create(pack) if parent is None else service.edit(parent, pack)
    revision_id = summary["revision_id"]
    service.validate(revision_id)
    assert service.is_runnable(revision_id), summary
    return revision_id


def _trade_only(_venue: str) -> KeyPerms:
    return KeyPerms(can_trade=True, can_withdraw=False)


def _arm(home: Path, revision_id: str, *, mode: str) -> bool:
    path, _pack_body = StrategyDraftService(home=home).pack_for_arm(revision_id)
    if mode == "paper":
        result = PaperService(home=home).arm(path, venue=VENUE, mode="paper", paper_balance=Decimal(1000))
        return result.ok
    return (
        run.arm_pack(
            path,
            venue=VENUE,
            mode="live",
            key_check=_trade_only,
            home=home,
            skip_confirm=True,
            read_loss_basis=lambda _venue, _pair: Decimal(1000),
        )
        == 0
    )


def _disarm(home: Path, *, mode: str) -> None:
    if mode == "paper":
        assert PaperService(home=home).disarm(venue=VENUE, pair=PAIR).ok
    else:
        assert run.disarm_pack(venue=VENUE, pair=PAIR, home=home) == 0


def _rearm(home: Path, revision_id: str, *, mode: str) -> None:
    _disarm(home, mode=mode)
    assert _arm(home, revision_id, mode=mode)


def _grant(home: Path, *pairs: str, expires_at: int = DEFAULT_EXPIRES_AT) -> None:
    """An operator grant for ``pairs`` on the venue, in ``write_grant``'s format."""
    payload = {
        "schema_version": "1",
        "granted_by": "operator",
        "expires_at": int(expires_at),
        "grants": [{"venue": VENUE, "pair": pair} for pair in pairs],
    }
    live_gate.auth_path(home).write_text(json.dumps(payload, sort_keys=True, separators=(",", ":")), encoding="utf-8")


@pytest.fixture
def ready(request, fresh_keyring, monkeypatch):
    """Ready a home to arm in a mode: live gets a live-capable build, the switch, a grant and a key."""

    def ready_home(mode: str, home: Path, *pairs: str) -> None:
        if mode != "live":
            return
        request.getfixturevalue("live_capable_release")
        monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "1")
        _grant(home, *(pairs or (PAIR,)))
        secrets.store(VENUE, KRAKEN_KEY, KRAKEN_SECRET)

    return ready_home


def _bars(closes: tuple[str, ...]) -> list[Candle]:
    return [
        Candle(
            ts_ms=i * H, open=Decimal(c), high=Decimal(c) + 1, low=Decimal(c) - 1, close=Decimal(c), volume=Decimal(100)
        )
        for i, c in enumerate(closes)
    ]


def _tick(home: Path, venue: _Venue, closes: tuple[str, ...]) -> None:
    assert run.tick(venue=VENUE, venue_obj=venue, reader=lambda _v, _p: _bars(closes), home=home) == 0


def _decisions(home: Path) -> list[tuple[int, str]]:
    """``(bar, reason)`` for every bar the tick decided, in order."""
    return [
        (int(record["bar_ts"]) // H, record["detail"]["reason"])
        for record in kb_journal.read_records_lenient(home)
        if record.get("kind") == "tick"
    ]


class _Venue:
    """In-memory venue that holds what the tick sent: the base bought, one resting sell stop.

    Entries and exits fill at once, and ``order_outcome`` says so, as a venue's
    own record would.
    """

    def __init__(self, *, mode: str) -> None:
        self.mode = mode
        self.base = Decimal(0)
        self.orders: list[OpenOrder] = []
        self.calls: list[tuple] = []
        self.filled: dict[str, Decimal] = {}

    def sent(self) -> list[tuple]:
        """Calls that send or change an order at the venue."""
        return [c for c in self.calls if c[0] in {"entry", "exit", "stop", "cancel_stops", "raise_stop"}]

    def placed(self) -> list[tuple]:
        return [c for c in self.calls if c[0] in {"entry", "exit", "stop"}]

    def resting(self) -> list[Decimal]:
        return [o.stop_price for o in self.orders]

    def rules(self, pair: str) -> PairRules:
        return PairRules(ordermin=Decimal("0.01"), costmin=Decimal("0.5"), lot_decimals=8, price_decimals=5)

    def snapshot(self) -> Truth:
        balances = [Balance(asset="USD", free=Decimal(1000))]
        if self.base > 0:
            balances.append(Balance(asset=BASE, free=self.base))
        return Truth(balances=balances, open_orders=list(self.orders), recent_fills=[])

    def place_entry_with_stop(self, coid: str, qty: Decimal, stop: Decimal, *, pair: str) -> OrderRef:
        self.calls.append(("entry", coid, qty, stop))
        self.base += qty
        self.filled[coid] = qty
        self.orders = [
            OpenOrder(id=f"S{coid}", coid=f"S{coid}", pair=pair, side="sell", qty=self.base, stop_price=stop)
        ]
        return OrderRef(id=coid, coid=coid, pair=pair, side="buy", qty=qty, filled_qty=qty, stop_price=stop)

    def place_exit(self, coid: str, qty: Decimal, *, pair: str) -> OrderRef:
        self.calls.append(("exit", coid, qty))
        self.base -= qty
        self.filled[coid] = qty
        return OrderRef(id=coid, coid=coid, pair=pair, side="sell", qty=qty, filled_qty=qty)

    def place_stop(self, coid: str, qty: Decimal, stop: Decimal, *, pair: str) -> OrderRef:
        self.calls.append(("stop", coid, qty, stop))
        self.orders.append(OpenOrder(id=coid, coid=coid, pair=pair, side="sell", qty=qty, stop_price=stop))
        return OrderRef(id=coid, coid=coid, pair=pair, side="sell", qty=qty, filled_qty=Decimal(0), stop_price=stop)

    def cancel_stops(self, pair: str) -> None:
        self.calls.append(("cancel_stops",))
        self.orders = []

    def raise_stop(self, pair: str, new_stop: Decimal) -> None:
        self.calls.append(("raise_stop", new_stop))
        self.orders = [
            OpenOrder(id=o.id, coid=o.coid, pair=o.pair, side=o.side, qty=o.qty, stop_price=new_stop)
            for o in self.orders
        ]

    def order_by_coid(self, coid: str) -> OpenOrder | None:
        return None

    def order_outcome(self, coid: str, *, pair: str) -> OrderOutcome:
        if coid in self.filled:
            return OrderOutcome(
                status="filled", filled_qty=self.filled[coid], fill_ids=(f"F{coid}",), authoritative=True
            )
        return UNKNOWN_OUTCOME

    def check_key(self) -> KeyPerms:
        return KeyPerms(can_trade=True, can_withdraw=False)


# ---- only an arm brings a revision to a run ------------------------------------


@MODES
def test_a_saved_revision_that_is_not_armed_never_reaches_the_run(home, ready, mode):
    ready(mode, home)
    running = _save(home, _pack())
    # Would sell on any bar that closes above its average, bar 3 included.
    _save(home, _pack(exit_rule=["close", ">", "sma"]), parent=running)
    assert _arm(home, running, mode=mode)
    venue = _Venue(mode=mode)

    _tick(home, venue, ENTRY)
    _tick(home, venue, HOLD)

    assert [c[0] for c in venue.placed()] == ["entry"]
    assert _decisions(home) == [(2, "entry"), (3, "flat")]
    assert [a.pack_sha256 for a in load_config(home).armed] == [running]


# ---- rules ----------------------------------------------------------------------


@MODES
@NEXT_VERSIONS
def test_new_rules_decide_from_the_next_closed_bar_after_a_rearm(home, ready, mode, next_version):
    ready(mode, home)
    running = _save(home, _pack())
    revision = _save(home, _pack(exit_rule=["close", ">", "sma"], version=next_version), parent=running)
    assert _arm(home, running, mode=mode)
    venue = _Venue(mode=mode)
    _tick(home, venue, ENTRY)
    [entry] = venue.placed()

    _rearm(home, revision, mode=mode)
    # Bar 2 again: its new exit rule holds there, but the bar is decided.
    _tick(home, venue, ENTRY)
    assert venue.placed() == [entry]
    # Bar 3: the running rules hold the position; the new exit rule sells it.
    _tick(home, venue, HOLD)

    assert [c[0] for c in venue.placed()] == ["entry", "exit"]
    assert venue.placed()[1][2] == entry[2]
    assert _decisions(home) == [(2, "entry"), (3, "exit")]


# ---- risk.stop ------------------------------------------------------------------


@MODES
@NEXT_VERSIONS
def test_a_lower_stop_after_a_rearm_sends_nothing_for_a_stop_resting_alone(home, ready, mode, next_version):
    ready(mode, home)
    running = _save(home, _pack(stop_pct=50))
    lower = _save(home, _pack(stop_pct=60, version=next_version), parent=running)
    assert _arm(home, running, mode=mode)
    venue = _Venue(mode=mode)
    _tick(home, venue, ENTRY)
    assert venue.resting() == [Decimal(6)]

    _rearm(home, lower, mode=mode)
    _tick(home, venue, HOLD)
    # The entry rule holds again, and the new stop would be 14 x 40% = 5.6.
    _tick(home, venue, CROSS_AGAIN)

    assert [c[0] for c in venue.sent()] == ["entry"]
    assert venue.resting() == [Decimal(6)]
    assert _decisions(home)[-1] == (5, "entry")


@MODES
@NEXT_VERSIONS
def test_a_rearm_raises_a_resting_stop_only_on_a_bar_its_entry_rule_holds(home, ready, mode, next_version):
    ready(mode, home)
    running = _save(home, _pack(stop_pct=50))
    higher = _save(home, _pack(stop_pct=40, version=next_version), parent=running)
    assert _arm(home, running, mode=mode)
    venue = _Venue(mode=mode)
    _tick(home, venue, ENTRY)

    _rearm(home, higher, mode=mode)
    # No entry rule on bar 3: the new stop (13 x 60% = 7.8) does not move it.
    _tick(home, venue, HOLD)
    assert venue.resting() == [Decimal(6)]
    # The entry rule holds on bar 5: 14 x 60% = 8.4.
    _tick(home, venue, CROSS_AGAIN)

    assert [c for c in venue.sent() if c[0] == "raise_stop"] == [("raise_stop", Decimal("8.4"))]
    assert venue.resting() == [Decimal("8.4")]
    assert [c[0] for c in venue.placed()] == ["entry"]


def test_a_paper_run_never_lowers_a_stop_resting_on_its_pair(home):
    running = _save(home, _pack(stop_pct=50))
    lower = _save(home, _pack(stop_pct=60, version="1.1.0"), parent=running)
    assert _arm(home, running, mode="paper")

    def paper_venue(closes: tuple[str, ...]) -> PaperVenue:
        return PaperVenue(
            VENUE,
            rules_provider=default_rules,
            candle_reader=lambda _v, _p: _bars(closes),
            home=home,
            starting_cash=Decimal(1000),
        )

    def stops(venue: PaperVenue) -> dict[str, Decimal]:
        return {o.coid: o.stop_price for o in venue.snapshot().open_orders if o.stop_price is not None}

    # A stop another run left on the pair, lower than this run's and listed before it.
    paper_venue(ENTRY).place_stop("left-on-the-pair", Decimal(10), Decimal(3), pair=PAIR)
    for closes in (ENTRY, HOLD):
        assert (
            run.tick(venue=VENUE, venue_obj=paper_venue(closes), reader=lambda _v, _p, c=closes: _bars(c), home=home)
            == 0
        )
    before = stops(paper_venue(HOLD))
    assert next(iter(before)) == "left-on-the-pair"
    [own] = [coid for coid in before if coid != "left-on-the-pair"]
    assert before[own] == Decimal(6)

    _rearm(home, lower, mode="paper")
    # The entry rule holds on bar 5, and the new stop would be 14 x 40% = 5.6.
    assert (
        run.tick(venue=VENUE, venue_obj=paper_venue(CROSS_AGAIN), reader=lambda _v, _p: _bars(CROSS_AGAIN), home=home)
        == 0
    )

    after = stops(paper_venue(CROSS_AGAIN))
    assert _decisions(home)[-1] == (5, "entry")
    assert after[own] == Decimal(6)
    assert set(after) == set(before)
    assert all(after[coid] >= before[coid] for coid in before)


# ---- risk.max_account_pct ---------------------------------------------------------


@MODES
@NEXT_VERSIONS
def test_an_open_position_keeps_its_size_and_the_new_cap_sizes_the_next_entry(home, ready, mode, next_version):
    ready(mode, home)
    running = _save(home, _pack(cap=100))
    half = _save(home, _pack(cap=50, version=next_version), parent=running)
    assert _arm(home, running, mode=mode)
    venue = _Venue(mode=mode)
    _tick(home, venue, ENTRY)
    [entry] = venue.placed()
    held = entry[2]

    _rearm(home, half, mode=mode)
    _tick(home, venue, HOLD)
    assert venue.placed() == [entry], "nothing is bought or sold to resize the open position"
    _tick(home, venue, EXIT)
    _tick(home, venue, ENTRY_AGAIN)

    _first, sold, bought = venue.placed()
    assert (sold[0], sold[2]) == ("exit", held)
    assert bought[0] == "entry"
    # The same price (12) as the first entry, half the cap: half the size.
    assert abs(bought[2] * 2 - held) <= Decimal("0.00000002"), (bought, held)


# ---- markets and timeframe -----------------------------------------------------


@MODES
def test_a_venue_and_pair_keep_their_armed_record_until_it_is_disarmed(home, ready, mode):
    ready(mode, home)
    running = _save(home, _pack(timeframe="1h"))
    four_hours = _save(home, _pack(timeframe="4h"), parent=running)
    assert _arm(home, running, mode=mode)

    assert not _arm(home, four_hours, mode=mode)

    [record] = load_config(home).armed
    assert (record.pair, record.mode, record.pack_sha256) == (PAIR, mode, running)
    # The scheduler fetches candles at the timeframe of the file the record armed.
    asked: list[str] = []
    reader = cli._build_fetch_reader(
        [record], fetch=lambda _v, _p, timeframe, _t: asked.append(timeframe) or [], transport=None
    )
    reader(VENUE, PAIR)
    assert asked == ["1h"]

    _rearm(home, four_hours, mode=mode)
    [record] = load_config(home).armed
    asked.clear()
    cli._build_fetch_reader(
        [record], fetch=lambda _v, _p, timeframe, _t: asked.append(timeframe) or [], transport=None
    )(VENUE, PAIR)
    assert (record.pack_sha256, asked) == (four_hours, ["4h"])


@MODES
def test_a_revision_for_another_pair_arms_as_a_run_of_its_own(home, ready, mode):
    ready(mode, home, PAIR, OTHER_PAIR)
    # Half the account each, so the paper reservations of both runs fit.
    running = _save(home, _pack(cap=50))
    other_pair = _save(home, _pack(cap=50, pair=OTHER_PAIR), parent=running)
    assert _arm(home, running, mode=mode)

    assert _arm(home, other_pair, mode=mode)

    runs = sorted((a.pair, a.mode, a.pack_sha256) for a in load_config(home).armed)
    assert runs == sorted([(PAIR, mode, running), (OTHER_PAIR, mode, other_pair)])


# ---- fields no decision reads ---------------------------------------------------


def _run_through_an_entry_and_an_exit(home: Path, pack: dict, *, mode: str) -> tuple[list[tuple], list[tuple]]:
    """The venue calls and the decisions of ``pack`` armed alone over ENTRY, HOLD and EXIT."""
    revision_id = _save(home, pack)
    assert _arm(home, revision_id, mode=mode)
    venue = _Venue(mode=mode)
    for closes in (ENTRY, HOLD, EXIT):
        _tick(home, venue, closes)
    decided = [
        (
            int(record["bar_ts"]) // H,
            record["detail"]["reason"],
            record["detail"]["entry_qty"],
            record["detail"]["exit_qty"],
        )
        for record in kb_journal.read_records_lenient(home)
        if record.get("kind") == "tick"
    ]
    return venue.sent(), decided


@MODES
def test_descriptive_fields_change_no_venue_call_and_version_names_the_orders(home, ready, mode, monkeypatch):
    variants = {
        "as saved": _pack(),
        "described otherwise": _pack(
            label="Another label",
            author="someone else",
            origin="a note on where it came from",
            parameters=[{"path": "indicators.sma.len", "type": "integer", "values": [2, 3]}],
        ),
        "renumbered": _pack(version="2.0.0"),
    }
    runs = {}
    for name, pack in variants.items():
        variant_home = home / name.replace(" ", "-")
        variant_home.mkdir()
        monkeypatch.setenv("KRELLBOT_HOME", str(variant_home))
        ready(mode, variant_home)
        runs[name] = _run_through_an_entry_and_an_exit(variant_home, pack, mode=mode)

    calls, decided = runs["as saved"]
    assert [c[0] for c in calls if c[0] in {"entry", "exit"}] == ["entry", "exit"]
    assert runs["described otherwise"] == (calls, decided)
    renumbered_calls, renumbered_decided = runs["renumbered"]
    assert renumbered_decided == decided
    # Same orders, same sizes and prices: only their client ids differ.
    assert [c[:1] + c[2:] for c in renumbered_calls] == [c[:1] + c[2:] for c in calls]
    assert [c[1] for c in renumbered_calls if c[0] == "entry"] != [c[1] for c in calls if c[0] == "entry"]


# ---- what a live arm needs -----------------------------------------------------


def test_arming_live_needs_an_unexpired_grant_for_that_venue_and_pair(home, ready):
    ready("live", home)
    revision = _save(home, _pack())

    live_gate.auth_path(home).unlink()
    assert not _arm(home, revision, mode="live"), "no grant"
    write_grant(home, venue=VENUE, pair=OTHER_PAIR)
    assert not _arm(home, revision, mode="live"), "a grant for another pair"
    write_grant(home, venue=VENUE, pair=PAIR, expires_at=1)
    assert not _arm(home, revision, mode="live"), "an expired grant"
    assert load_config(home).armed == []

    write_grant(home, venue=VENUE, pair=PAIR)
    assert _arm(home, revision, mode="live")


def test_one_unexpired_grant_serves_a_live_rearm(home, ready):
    ready("live", home)
    running = _save(home, _pack())
    revision = _save(home, _pack(stop_pct=40), parent=running)
    grant = live_gate.auth_path(home).read_bytes()
    assert _arm(home, running, mode="live")

    _rearm(home, revision, mode="live")

    assert live_gate.auth_path(home).read_bytes() == grant
    [record] = load_config(home).armed
    assert (record.mode, record.pack_sha256) == ("live", revision)


def test_the_shipped_release_arms_no_revision_live(home, fresh_keyring, monkeypatch):
    assert release_policy.paper_only_release_active()
    monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "1")
    write_grant(home, venue=VENUE, pair=PAIR)
    secrets.store(VENUE, KRAKEN_KEY, KRAKEN_SECRET)
    revision = _save(home, _pack())

    assert not _arm(home, revision, mode="live")

    assert load_config(home).armed == []
