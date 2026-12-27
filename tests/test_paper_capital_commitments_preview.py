"""Committed versus available paper capital, in the order runs size from cash.

``project_capital_commitments(home)`` and ``GET /api/v1/paper/capital`` show,
for spot paper runs only:

  1. **Commitment.** Each paper run's commitment is its arm-time reservation,
     ``starting_cash * cap / 100``: the very term
     ``execution.reservations.reserved_cash`` adds for that run. The listed
     commitments add up to ``reserved_cash(home)``, the pool is
     ``paper_account_cash(home)``, and "left to reserve" is exactly the
     arm-time check's boundary, so the panel and the check cannot disagree
     without the panel saying so (``check: "mismatch"`` or ``"unavailable"``).
     "Left to reserve" holds for a new run starting with at most the pool; a
     larger deposit raises the pool for that arm. Unless the check matches,
     no left or over figure is sent.
  2. **Order.** Runs are listed in declared order: the config's insertion
     order, the order ``run.tick`` walks a venue's runs in. Not alphabetical,
     not by arm time.
  3. **Shortfall.** Per venue wallet (venue and quote asset): what the runs
     that can buy next reserved, minus the quote cash the wallet holds free,
     never below zero. A run that can buy next holds nothing by its journal and
     the wallet (read-only ``run.reconcile.project_ownership``) and has new
     buys on; a run in a position, paused, closed by the operator, or whose
     journal can't show it is flat is named and not counted. The tick sizes
     each buy as free cash left x cap / 100 in order, so a reservation never
     sizes a buy: a real arm and tick pin that a lone run in a position is not
     short and that a second 50% run buys about half its reservation. Free
     cash is never shown negative: a wallet balance that is not a usable
     amount reads as unknown, and so does its shortfall.
  4. **Scope.** Live runs are never listed, and their wallets are never
     opened. Open-order quantity (a resting stop) is never shown as holdings:
     no base balance or order quantity is on the wire at all.
  5. **Edges.** No runs, a stopped run, a wallet without the quote asset, a
     wallet not created yet, several venues, and corrupt config entries
     (skipped and said so; never a crash, never exception text).
  6. ``/api/v1/paper/details`` keeps its pinned shape. The route sits behind
     ``_gate_get`` and reading writes nothing.

Everything runs under an isolated home with no exchange, key or network.
The numbers are hand-worked fixtures, not market performance.
"""

from __future__ import annotations

import hashlib
import json
from decimal import Decimal
from pathlib import Path

import pytest

from krellbot import config as kb_config
from krellbot.application import paper as paper_app
from krellbot.application.paper import PaperService, project_capital_commitments
from krellbot.execution import reservations
from tests.test_ns06_api import TEST_PORT, _bootstrap_and_get_csrf, _build_app, asgi_call

pytestmark = pytest.mark.usefixtures("fresh_keyring")

ROUTE = "/api/v1/paper/capital"
ARM_KEYS = {
    "position",
    "venue_order",
    "venue",
    "pair",
    "pack_id",
    "quote",
    "cap_pct",
    "starting_cash",
    "commitment",
    "next_buy",
}
WALLET_KEYS = {"venue", "quote", "state", "free_cash", "committed", "shortfall", "positions", "counted"}
BODY_KEYS = {"schema_version", "mode", "scope", "config", "reservations", "arms", "wallets", "skipped"}


# ---- fixtures: packs, arms, wallets and the route ------------------------------


def _pack(pack_id: str, *, venue: str, pair: str, cap: int) -> dict:
    return {
        "schema_version": 1,
        "id": pack_id,
        "version": "1.0.0",
        "label": f"{pack_id} breakout",
        "author": "capital commitments tests",
        "timeframe": "1h",
        "indicators": {"top": {"fn": "sma", "src": "high", "len": 4}, "floor": {"fn": "sma", "src": "low", "len": 4}},
        "entry": {"all": [["close", ">", "top"], ["volume", ">", 150]]},
        "exit": {"any": [["close", "<", "floor"], ["volume", "<=", 150]]},
        "risk": {"max_account_pct": cap, "stop": {"type": "atr", "len": 4, "mult": 2}},
        "markets": [{"venue": venue, "pair": pair}],
    }


def _arm(home: Path, pack_id: str, *, venue: str, pair: str, cap: int, balance: str) -> str:
    """Arm through ``PaperService.arm``, the arm-time reservation check included; returns the result code."""

    path = home / f"{pack_id}.json"
    path.write_text(json.dumps(_pack(pack_id, venue=venue, pair=pair, cap=cap)), encoding="utf-8")
    result = PaperService(home=home).arm(
        path, venue=venue, mode="paper", paper_balance=Decimal(balance), correlation_id=pack_id
    )
    return result.code


def _armed(home: Path, pack_id: str, *, venue: str, pair: str, cap: int, balance: str) -> None:
    code = _arm(home, pack_id, venue=venue, pair=pair, cap=cap, balance=balance)
    assert code == "armed", code


def _entry(pack_id: str, *, venue: str, pair: str, cap: str = "25", cash: str | None = "1000", **extra: object) -> dict:
    """One raw config record, as ``config.save_config`` writes it."""

    entry: dict[str, object] = {
        "pack_path": f"/packs/{pack_id}.json",
        "pack_sha256": "0" * 64,
        "pack_id": pack_id,
        "pack_version": "1.0.0",
        "venue": venue,
        "pair": pair,
        "cap": cap,
        "stop": "0",
        "mode": "paper",
        "starting_cash": cash,
        "requires_license": False,
        "armed_at_ts": 1_772_470_800,
        "owned_qty": "0",
        "pending_version": None,
        "entries_paused": False,
    }
    entry.update(extra)
    return entry


def _write_config(home: Path, *entries: object) -> None:
    body = {"armed": list(entries), "live_first_armed": False}
    (home / "config.json").write_text(json.dumps(body, sort_keys=True) + "\n", encoding="utf-8")


def _seed_wallet(home: Path, venue: str, balances: dict, *, orders: list[dict] | None = None) -> None:
    run = home / "run"
    run.mkdir(parents=True, exist_ok=True)
    body = {"venue": venue, "balances": balances, "open_orders": orders or [], "recent_fills": [], "seeded": True}
    (run / f"paper-{venue}.json").write_text(json.dumps(body), encoding="utf-8")


def _session(app) -> str:
    _bootstrap_and_get_csrf(app, "boot-test-token")
    return next(iter(app.state.krellbot.sessions))


def _get(app, path: str, *, session: str | None, origin: str = f"http://127.0.0.1:{TEST_PORT}") -> tuple[int, dict]:
    headers = [("Host", f"127.0.0.1:{TEST_PORT}"), ("Origin", origin)]
    if session is not None:
        headers.append(("Cookie", f"krellbot_session={session}"))
    status, flat, raw, _cookies = asgi_call(app, method="GET", path=path, headers=headers)
    if status == 200:
        assert [v for k, v in flat if k.lower() == "cache-control"] == ["no-store"]
    return status, json.loads(raw)


def _capital(home: Path) -> dict:
    app = _build_app(home)
    status, body = _get(app, ROUTE, session=_session(app))
    assert status == 200, body
    assert set(body) == BODY_KEYS
    assert (body["schema_version"], body["mode"], body["scope"]) == ("1", "paper", "spot_paper")
    for arm in body["arms"]:
        assert set(arm) == ARM_KEYS
    for wallet in body["wallets"]:
        assert set(wallet) == WALLET_KEYS
    return body


def _tree(home: Path) -> dict[str, str]:
    return {
        str(p.relative_to(home)): hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else "dir"
        for p in sorted(home.rglob("*"))
    }


def _three_runs(home: Path) -> None:
    """Two packs on Coinbase and one on Kraken, armed in this order through the arm-time check."""

    _armed(home, "eth-trend", venue="coinbase", pair="ETH-USD", cap=30, balance="1000")
    _armed(home, "btc-trend", venue="coinbase", pair="BTC-USD", cap=25, balance="1000")
    _armed(home, "sui-trend", venue="kraken", pair="SUIUSD", cap=20, balance="500")


# ---- 1: hand-worked commitments and shortfall ----------------------------------


def test_two_packs_on_one_venue_and_one_on_another_commit_and_fall_short_as_worked_by_hand(home: Path) -> None:
    _three_runs(home)
    _seed_wallet(home, "coinbase", {"USD": "412.50", "ETH": "0.1"})
    _seed_wallet(home, "kraken", {"USD": "500"})

    body = _capital(home)

    # By hand: 1000 x 30% = 300, 1000 x 25% = 250, 500 x 20% = 100.
    assert body["arms"] == [
        {
            "position": 1,
            "venue_order": 1,
            "venue": "coinbase",
            "pair": "ETH-USD",
            "pack_id": "eth-trend",
            "quote": "USD",
            "cap_pct": "30",
            "starting_cash": "1000",
            "commitment": "300",
            "next_buy": "can_buy",
        },
        {
            "position": 2,
            "venue_order": 2,
            "venue": "coinbase",
            "pair": "BTC-USD",
            "pack_id": "btc-trend",
            "quote": "USD",
            "cap_pct": "25",
            "starting_cash": "1000",
            "commitment": "250",
            "next_buy": "can_buy",
        },
        {
            "position": 3,
            "venue_order": 1,
            "venue": "kraken",
            "pair": "SUIUSD",
            "pack_id": "sui-trend",
            "quote": "USD",
            "cap_pct": "20",
            "starting_cash": "500",
            "commitment": "100",
            "next_buy": "can_buy",
        },
    ]
    # Coinbase: 300 + 250 = 550 committed against 412.50 free, so 137.50 short.
    # Kraken: 100 committed against 500 free, so not short.
    assert body["wallets"] == [
        {
            "venue": "coinbase",
            "quote": "USD",
            "state": "ok",
            "free_cash": "412.50",
            "committed": "550",
            "shortfall": "137.50",
            "positions": [1, 2],
            "counted": [1, 2],
        },
        {
            "venue": "kraken",
            "quote": "USD",
            "state": "ok",
            "free_cash": "500",
            "committed": "100",
            "shortfall": "0",
            "positions": [3],
            "counted": [3],
        },
    ]
    # The arm-time check: the largest paper starting cash (1000) is the pool, 650 is reserved, 350 is left.
    assert body["reservations"] == {
        "check": "matches",
        "pool": "1000",
        "reserved": "650",
        "listed": "650",
        "left_to_reserve": "350",
        "over_reserved": "0",
        "quotes": ["USD"],
    }
    assert (body["config"], body["skipped"]) == ("ok", [])
    assert project_capital_commitments(home) == body


def test_a_wallet_with_exactly_enough_free_cash_is_not_short_and_one_cent_less_is(home: Path) -> None:
    _three_runs(home)
    _seed_wallet(home, "kraken", {"USD": "100"})
    _seed_wallet(home, "coinbase", {"USD": "549.99"})

    wallets = {w["venue"]: w for w in project_capital_commitments(home)["wallets"]}

    assert (wallets["kraken"]["free_cash"], wallets["kraken"]["shortfall"]) == ("100", "0")
    assert (wallets["coinbase"]["free_cash"], wallets["coinbase"]["shortfall"]) == ("549.99", "0.01")


# ---- 2: declared order ----------------------------------------------------------


def test_runs_are_listed_in_the_order_they_were_armed_not_alphabetically(home: Path) -> None:
    _armed(home, "zeta-trend", venue="coinbase", pair="SOL-USD", cap=10, balance="1000")
    _armed(home, "mid-trend", venue="kraken", pair="SUIUSD", cap=10, balance="1000")
    _armed(home, "alpha-trend", venue="coinbase", pair="BTC-USD", cap=10, balance="1000")
    _armed(home, "beta-trend", venue="coinbase", pair="ADA-USD", cap=10, balance="1000")

    body = _capital(home)

    assert [(a["pack_id"], a["position"], a["venue_order"]) for a in body["arms"]] == [
        ("zeta-trend", 1, 1),
        ("mid-trend", 2, 1),
        ("alpha-trend", 3, 2),
        ("beta-trend", 4, 3),
    ]
    assert [(w["venue"], w["positions"]) for w in body["wallets"]] == [("coinbase", [1, 3, 4]), ("kraken", [2])]
    # The order a tick walks a venue's runs in, read the way run.tick reads it.
    config = kb_config.load_config(home)
    tick_order = [a.pack_id for a in config.armed if a.venue == "coinbase"]
    assert [a["pack_id"] for a in body["arms"] if a["venue"] == "coinbase"] == tick_order


def test_declared_order_is_the_config_order_not_the_arm_time(home: Path) -> None:
    # The config lists them newest arm time first and out of alphabetical order.
    _write_config(
        home,
        _entry("pear-run", venue="coinbase", pair="ETH-USD", armed_at_ts=1_772_480_000),
        _entry("apple-run", venue="coinbase", pair="BTC-USD", armed_at_ts=1_772_470_000),
        _entry("fig-run", venue="coinbase", pair="SOL-USD", armed_at_ts=1_772_460_000),
    )

    arms = project_capital_commitments(home)["arms"]

    assert [(a["pack_id"], a["venue_order"]) for a in arms] == [("pear-run", 1), ("apple-run", 2), ("fig-run", 3)]


# ---- 1: the commitment is the arm-time reservation -----------------------------


def test_each_commitment_is_the_reservation_the_arm_time_check_counts(home: Path, tmp_path_factory) -> None:
    _three_runs(home)
    _armed(home, "odd-cash", venue="kraken", pair="XXBTZUSD", cap=7, balance="333.33")

    body = project_capital_commitments(home)

    commitments = [Decimal(a["commitment"]) for a in body["arms"]]
    assert sum(commitments, Decimal(0)) == reservations.reserved_cash(home)
    assert Decimal(body["reservations"]["reserved"]) == reservations.reserved_cash(home)
    assert Decimal(body["reservations"]["pool"]) == reservations.paper_account_cash(home)
    assert body["reservations"]["check"] == "matches"

    # Run by run: a home that holds only that run reserves exactly its commitment.
    raw = json.loads((home / "config.json").read_text(encoding="utf-8"))
    for entry, arm in zip(raw["armed"], body["arms"], strict=True):
        alone = tmp_path_factory.mktemp("alone")
        _write_config(alone, entry)
        assert reservations.reserved_cash(alone) == Decimal(arm["commitment"]), arm["pack_id"]


def test_left_to_reserve_is_exactly_where_the_arm_time_check_starts_refusing(home: Path) -> None:
    _three_runs(home)
    left = Decimal(project_capital_commitments(home)["reservations"]["left_to_reserve"])
    assert left == Decimal(350)

    # The arm-time check's own boundary, for a deposit inside the pool.
    assert not reservations.would_over_reserve(home, new_starting_cash=Decimal(1000), new_cap=Decimal(35))
    assert reservations.would_over_reserve(home, new_starting_cash=Decimal(1000), new_cap=Decimal("35.001"))

    # And through the arm itself: 1000 x 35% = 350 fits exactly; then nothing is left and 1% is refused.
    assert _arm(home, "fits-exactly", venue="kraken", pair="ETHUSD", cap=35, balance="1000") == "armed"
    after = project_capital_commitments(home)["reservations"]
    assert (after["reserved"], after["left_to_reserve"], after["check"]) == ("1000", "0", "matches")
    assert _arm(home, "one-too-many", venue="kraken", pair="XXBTZUSD", cap=1, balance="1000") == "over_reserved"
    assert [a["pack_id"] for a in project_capital_commitments(home)["arms"]][-1] == "fits-exactly"


def test_a_config_already_over_its_pool_says_by_how_much(home: Path) -> None:
    # Written before the check existed: 1000 x 80% + 1000 x 60% = 1400 against a 1000 pool.
    _write_config(
        home,
        _entry("first", venue="coinbase", pair="ETH-USD", cap="80"),
        _entry("second", venue="coinbase", pair="BTC-USD", cap="60"),
    )

    res = project_capital_commitments(home)["reservations"]

    assert (res["reserved"], res["pool"], res["left_to_reserve"], res["over_reserved"]) == ("1400", "1000", "0", "400")
    assert reservations.would_over_reserve(home, new_starting_cash=Decimal(1), new_cap=Decimal(1))


def test_reservations_added_across_quote_assets_name_every_quote(home: Path) -> None:
    _armed(home, "usd-run", venue="coinbase", pair="ETH-USD", cap=10, balance="1000")
    _armed(home, "usdt-run", venue="binance", pair="BTCUSDT", cap=10, balance="1000")

    res = project_capital_commitments(home)["reservations"]

    # The arm-time check adds both as plain numbers; the screen must be able to say so.
    assert (res["reserved"], res["quotes"]) == ("200", ["USD", "USDT"])


def test_a_run_with_no_recorded_starting_cash_reserves_nothing_but_still_sizes_in_order(home: Path) -> None:
    _write_config(
        home,
        _entry("legacy", venue="coinbase", pair="ETH-USD", cash=None),
        _entry("current", venue="coinbase", pair="BTC-USD", cap="40"),
    )
    _seed_wallet(home, "coinbase", {"USD": "300"})

    body = project_capital_commitments(home)

    assert [(a["pack_id"], a["venue_order"], a["starting_cash"], a["commitment"]) for a in body["arms"]] == [
        ("legacy", 1, None, None),
        ("current", 2, "1000", "400"),
    ]
    (wallet,) = body["wallets"]
    assert (wallet["committed"], wallet["shortfall"], wallet["positions"]) == ("400", "100", [1, 2])
    assert (body["reservations"]["reserved"], body["reservations"]["check"]) == ("400", "matches")


# ---- 3: who can buy next, as a real arm and tick show it -----------------------

RISING_BARS = 12
FIRST_BAR_MS = 1_772_323_200_000  # 2026-03-01T00:00Z, long closed


def _always_long(pack_id: str, *, venue: str, pair: str, cap: int) -> dict:
    """Long whenever the close is above its 2-bar mean: every bar of a rising series."""

    return {
        "schema_version": 1,
        "id": pack_id,
        "version": "1.0.0",
        "label": f"{pack_id} rising",
        "author": "capital commitments tests",
        "timeframe": "1h",
        "indicators": {"mean": {"fn": "sma", "src": "close", "len": 2}},
        "entry": {"all": [["close", ">", "mean"]]},
        "exit": {"any": [["close", "<", "mean"]]},
        "risk": {"max_account_pct": cap, "stop": {"type": "pct", "pct": 10}},
        "markets": [{"venue": venue, "pair": pair}],
    }


def _arm_long(home: Path, pack_id: str, *, pair: str, cap: int, balance: str) -> None:
    path = home / f"{pack_id}.json"
    path.write_text(json.dumps(_always_long(pack_id, venue="coinbase", pair=pair, cap=cap)), encoding="utf-8")
    result = PaperService(home=home).arm(
        path, venue="coinbase", mode="paper", paper_balance=Decimal(balance), correlation_id=pack_id
    )
    assert result.code == "armed", result.code


def _seed_coinbase_rules(home: Path, *pairs: str) -> None:
    """Labeled fixture instrument rules for Coinbase USD pairs, as the engine reads them offline."""

    records = {}
    for pair in pairs:
        base, quote = pair.split("-")
        records[pair] = {
            "schema_version": "1",
            "venue": "coinbase",
            "canonical_pair": pair,
            "venue_symbol": pair,
            "base_asset": base,
            "quote_asset": quote,
            "min_quantity": "0.00001",
            "min_notional": "1",
            "quantity_increment": "0.00001",
            "price_increment": "0.01",
            "source": {
                "endpoint": "fixture://capital-commitments",
                "retrieved_at": "2026-03-01T00:00:00Z",
                "source_version": "capital-commitments-fixture",
                "payload_sha256": "0" * 64,
            },
            "usable_until": "2099-01-01T00:00:00Z",
        }
    path = home / "run" / "instrument-rules.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"schema_version": "1", "records": {"coinbase": records}}), encoding="utf-8")


def _no_fetch(*_args, **_kwargs):
    raise AssertionError("an offline tick never fetches")


def _tick_coinbase(home: Path) -> dict:
    """One engine tick over a rising hourly series; returns the paper wallet it wrote."""

    from krellbot.cli import cmd_tick

    rows = [f"{FIRST_BAR_MS + i * 3_600_000},{100 + i},{101 + i},{99 + i},{100 + i},1000" for i in range(RISING_BARS)]
    csv = home / "data" / "rising.csv"
    csv.parent.mkdir(exist_ok=True)
    csv.write_text("\n".join(["ts_ms,open,high,low,close,volume", *rows]) + "\n", encoding="utf-8")
    assert cmd_tick(["--venue", "coinbase", "--offline-candles", str(csv)], fetch=_no_fetch, transport=object()) == 0
    return json.loads((home / "run" / "paper-coinbase.json").read_text(encoding="utf-8"))


def _buy_notional(state: dict, pair: str) -> Decimal:
    (fill,) = [f for f in state["recent_fills"] if f["pair"] == pair and f["side"] == "buy"]
    return Decimal(str(fill["qty"])) * Decimal(str(fill["price"]))


def test_a_lone_run_holding_its_position_is_not_counted_and_not_short(home: Path) -> None:
    _seed_coinbase_rules(home, "BTC-USD")
    _arm_long(home, "btc-all-in", pair="BTC-USD", cap=100, balance="1000")
    _seed_wallet(home, "coinbase", {"USD": "1000"})

    (before,) = project_capital_commitments(home)["wallets"]
    assert (before["counted"], before["committed"], before["free_cash"], before["shortfall"]) == (
        [1],
        "1000",
        "1000",
        "0",
    )

    state = _tick_coinbase(home)
    # 100% of 1000, less Coinbase's 1.2% fee on top: about 988 of BTC.
    assert Decimal(980) < _buy_notional(state, "BTC-USD") <= Decimal(1000)

    body = _capital(home)
    assert [a["next_buy"] for a in body["arms"]] == ["in_position"]
    (wallet,) = body["wallets"]
    # Its reserved cash is in its own position: nothing can buy next, so nothing is short.
    assert (wallet["positions"], wallet["counted"], wallet["committed"], wallet["shortfall"]) == ([1], [], "0", "0")
    assert Decimal(wallet["free_cash"]) < Decimal(1)


def test_two_half_cap_runs_size_from_what_is_left_and_are_not_short_once_both_bought(home: Path) -> None:
    _seed_coinbase_rules(home, "BTC-USD", "ETH-USD")
    _arm_long(home, "btc-half", pair="BTC-USD", cap=50, balance="1000")
    _arm_long(home, "eth-half", pair="ETH-USD", cap=50, balance="1000")
    _seed_wallet(home, "coinbase", {"USD": "1000"})

    before = project_capital_commitments(home)
    assert [(a["pack_id"], a["commitment"], a["next_buy"]) for a in before["arms"]] == [
        ("btc-half", "500", "can_buy"),
        ("eth-half", "500", "can_buy"),
    ]
    (wallet,) = before["wallets"]
    assert (wallet["counted"], wallet["committed"], wallet["free_cash"], wallet["shortfall"]) == (
        [1, 2],
        "1000",
        "1000",
        "0",
    )

    state = _tick_coinbase(home)

    # Free cash covered both reservations, yet only the first run bought about its 500:
    # the second sized 50% of what the first left, about half its reservation.
    assert Decimal(490) < _buy_notional(state, "BTC-USD") <= Decimal(500)
    assert Decimal(240) < _buy_notional(state, "ETH-USD") <= Decimal(250)
    after = _capital(home)
    assert [a["next_buy"] for a in after["arms"]] == ["in_position", "in_position"]
    (wallet,) = after["wallets"]
    # Both bought and hold their positions: no run can buy next, so nothing reads short.
    assert (wallet["counted"], wallet["committed"], wallet["shortfall"]) == ([], "0", "0")
    assert Decimal(240) < Decimal(wallet["free_cash"]) < Decimal(260)
    # The arm-time reservations still count both: that check ignores positions.
    assert (after["reservations"]["reserved"], after["reservations"]["check"]) == ("1000", "matches")


def test_paused_closed_and_unclear_runs_are_named_and_not_counted(home: Path) -> None:
    _write_config(
        home,
        _entry("paused-run", venue="coinbase", pair="ETH-USD", cap="30", entries_paused=True),
        _entry("closed-run", venue="coinbase", pair="BTC-USD", cap="20", closed_by_operator_at=1_772_470_900),
        _entry("unclear-run", venue="coinbase", pair="SOL-USD", cap="10"),
        _entry("ready-run", venue="coinbase", pair="ADA-USD", cap="25"),
    )
    # A tick record with no mode: the journal can't show whether unclear-run holds SOL.
    _seed_journal(
        home,
        {
            "ts": 1,
            "kind": "tick",
            "venue": "coinbase",
            "pack": "unclear-run",
            "bar_ts": 0,
            "detail": {"pair": "SOL-USD", "entry_qty": "2"},
        },
    )
    _seed_wallet(home, "coinbase", {"USD": "200", "SOL": "2"})

    body = _capital(home)

    assert [(a["pack_id"], a["next_buy"]) for a in body["arms"]] == [
        ("paused-run", "paused"),
        ("closed-run", "closed"),
        ("unclear-run", "ownership_unknown"),
        ("ready-run", "can_buy"),
    ]
    (wallet,) = body["wallets"]
    assert (wallet["positions"], wallet["counted"], wallet["committed"], wallet["shortfall"]) == (
        [1, 2, 3, 4],
        [4],
        "250",
        "50",
    )
    assert body["reservations"]["reserved"] == "850"


def test_with_the_kill_switch_on_no_run_is_counted_and_the_tick_buys_nothing(home: Path) -> None:
    from krellbot.application import live_gate

    _seed_coinbase_rules(home, "BTC-USD")
    _arm_long(home, "btc-all-in", pair="BTC-USD", cap=100, balance="1000")
    _seed_wallet(home, "coinbase", {"USD": "500"})
    live_gate.engage_kill(home, reason="capital panel test", now=1_772_470_800)

    body = _capital(home)
    assert [a["next_buy"] for a in body["arms"]] == ["kill_switch"]
    (wallet,) = body["wallets"]
    # Nothing is counted, so the 500 the wallet lacks against the 1000 reserved is no shortfall here.
    assert (wallet["counted"], wallet["committed"], wallet["free_cash"], wallet["shortfall"]) == ([], "0", "500", "0")

    state = _tick_coinbase(home)

    # The tick agrees: with the kill switch on it buys nothing, and the wallet keeps its 500.
    assert [f for f in state["recent_fills"] if f["side"] == "buy"] == []
    assert Decimal(str(state["balances"]["USD"])) == Decimal(500)
    assert [a["next_buy"] for a in _capital(home)["arms"]] == ["kill_switch"]


def test_an_unsettled_order_holds_every_run_it_covers_and_none_is_counted(home: Path) -> None:
    from krellbot.storage.database import OperationalStore
    from krellbot.storage.outbox import audit_needs_reconcile

    _three_runs(home)
    _seed_wallet(home, "coinbase", {"USD": "412.50"})
    _seed_wallet(home, "kraken", {"USD": "500"})
    # An order whose outcome is unknown and names no venue: the tick holds new buys everywhere until it is settled.
    audit_needs_reconcile(OperationalStore(home / "ops.sqlite"), coid="stuck-coid")

    body = _capital(home)

    assert [a["next_buy"] for a in body["arms"]] == ["unresolved_order"] * 3
    assert [(w["counted"], w["committed"], w["shortfall"]) for w in body["wallets"]] == [([], "0", "0"), ([], "0", "0")]


def test_a_run_whose_journal_holds_more_than_its_wallet_counts_what_the_wallet_holds(home: Path) -> None:
    # The journal says 0.5 ETH was bought; whether the run still holds it is what the wallet holds.
    _write_config(home, _entry("eth-run", venue="coinbase", pair="ETH-USD", cap="30"))
    _seed_journal(
        home,
        {
            "ts": 1,
            "kind": "tick",
            "venue": "coinbase",
            "pack": "eth-run",
            "bar_ts": 0,
            "detail": {"pair": "ETH-USD", "mode": "paper", "entry_qty": "0.5"},
        },
    )

    _seed_wallet(home, "coinbase", {"USD": "500", "ETH": "0.5"})
    assert project_capital_commitments(home)["arms"][0]["next_buy"] == "in_position"

    # A stop sold it and the journal has not recorded that yet: the wallet holds no ETH.
    _seed_wallet(home, "coinbase", {"USD": "950"})
    assert project_capital_commitments(home)["arms"][0]["next_buy"] == "can_buy"


def _seed_journal(home: Path, *records: dict) -> None:
    journal = home / "journal"
    journal.mkdir(parents=True, exist_ok=True)
    (journal / "2026-03.jsonl").write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")


def test_left_to_reserve_is_for_a_run_starting_with_at_most_the_pool_and_a_larger_deposit_raises_it(
    home: Path,
) -> None:
    _armed(home, "eth-half", venue="coinbase", pair="ETH-USD", cap=50, balance="1000")
    res = project_capital_commitments(home)["reservations"]
    assert (res["pool"], res["reserved"], res["left_to_reserve"]) == ("1000", "500", "500")

    # A new run that brings 5000 raises the limit to its own deposit: it reserves 4000, eight times "left".
    assert _arm(home, "btc-big", venue="coinbase", pair="BTC-USD", cap=80, balance="5000") == "armed"

    res = project_capital_commitments(home)["reservations"]
    assert (res["pool"], res["reserved"], res["left_to_reserve"], res["check"]) == ("5000", "4500", "500", "matches")


def test_a_mismatch_sends_no_left_or_over_figure_whatever_the_totals_say(home: Path) -> None:
    # Hand-edited: a negative cap the arm would refuse. The check adds it in; this list skips it.
    _write_config(
        home,
        _entry("good", venue="coinbase", pair="ETH-USD", cap="50"),
        _entry("neg-cap", venue="coinbase", pair="BTC-USD", cap="-200"),
    )

    body = _capital(home)

    assert body["reservations"] == {
        "check": "mismatch",
        "pool": "1000",
        "reserved": "-1500",
        "listed": "500",
        "left_to_reserve": None,
        "over_reserved": None,
        "quotes": ["USD"],
    }
    assert body["skipped"] == [{"pack_id": "neg-cap", "reason": "cap_not_usable"}]


# ---- 4: open orders, live runs, scope ------------------------------------------


def test_open_order_quantity_is_never_shown_as_holdings(home: Path) -> None:
    _armed(home, "eth-trend", venue="coinbase", pair="ETH-USD", cap=30, balance="1000")
    stop = {"coid": "entry-eth-17", "pair": "ETH-USD", "side": "sell", "qty": "0.16856", "stop_price": "1634.10"}
    _seed_wallet(home, "coinbase", {"USD": "671.4250331", "ETH": "0.16856"}, orders=[stop])

    body = _capital(home)

    (wallet,) = body["wallets"]
    assert (wallet["quote"], wallet["free_cash"]) == ("USD", "671.4250331")
    raw = json.dumps(body)
    # Neither the resting stop's quantity (which equals the ETH balance) nor its price is on the wire.
    assert "0.16856" not in raw and "1634.10" not in raw
    assert not {"open_orders", "holdings", "balances", "qty", "owned_qty", "base"} & set(_keys(body))


def _keys(node: object) -> list[str]:
    if isinstance(node, dict):
        return [k for k, v in node.items() for k in [k, *_keys(v)]]
    if isinstance(node, list):
        return [k for item in node for k in _keys(item)]
    return []


def test_live_runs_are_never_listed_and_their_wallets_are_never_opened(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_config(
        home,
        _entry("live-btc", venue="kraken", pair="XXBTZUSD", cap="50", cash="800", mode="live"),
        _entry("paper-eth", venue="coinbase", pair="ETH-USD", cap="30"),
    )
    _seed_wallet(home, "kraken", {"USD": "999.99"})
    _seed_wallet(home, "coinbase", {"USD": "1000"})
    opened: list[str] = []
    real = paper_app._read_paper_wallet
    monkeypatch.setattr(paper_app, "_read_paper_wallet", lambda h, venue: opened.append(venue) or real(h, venue))

    body = _capital(home)

    assert [a["pack_id"] for a in body["arms"]] == ["paper-eth"]
    assert [w["venue"] for w in body["wallets"]] == ["coinbase"]
    assert opened == ["coinbase"]
    raw = json.dumps(body)
    assert "live-btc" not in raw and "kraken" not in raw and "999.99" not in raw and "800" not in raw
    # Live reservations are not paper reservations, for the check or for this panel.
    assert (body["reservations"]["reserved"], body["reservations"]["check"]) == ("300", "matches")
    assert body["skipped"] == []


# ---- 5: edge cases --------------------------------------------------------------


def test_no_runs_reads_as_nothing_committed(home: Path) -> None:
    body = _capital(home)
    assert (body["config"], body["arms"], body["wallets"], body["skipped"]) == ("missing", [], [], [])
    assert body["reservations"] == {
        "check": "matches",
        "pool": "0",
        "reserved": "0",
        "listed": "0",
        "left_to_reserve": "0",
        "over_reserved": "0",
        "quotes": [],
    }

    _write_config(home)
    assert (project_capital_commitments(home)["config"], project_capital_commitments(home)["arms"]) == ("ok", [])


def test_a_stopped_run_commits_nothing_and_its_lone_wallet_drops_out(home: Path) -> None:
    _three_runs(home)
    _seed_wallet(home, "coinbase", {"USD": "412.50"})
    _seed_wallet(home, "kraken", {"USD": "500"})

    assert PaperService(home=home).disarm(venue="coinbase", pair="ETH-USD").ok
    assert PaperService(home=home).disarm(venue="kraken", pair="SUIUSD").ok
    body = _capital(home)

    assert [(a["pack_id"], a["position"], a["venue_order"]) for a in body["arms"]] == [("btc-trend", 1, 1)]
    assert body["wallets"] == [
        {
            "venue": "coinbase",
            "quote": "USD",
            "state": "ok",
            "free_cash": "412.50",
            "committed": "250",
            "shortfall": "0",
            "positions": [1],
            "counted": [1],
        }
    ]
    assert (body["reservations"]["reserved"], body["reservations"]["pool"]) == ("250", "1000")
    assert "eth-trend" not in json.dumps(body) and "sui-trend" not in json.dumps(body)


def test_a_wallet_without_the_quote_asset_has_no_free_cash_for_it(home: Path) -> None:
    _armed(home, "usdc-run", venue="binance", pair="BTCUSDC", cap=20, balance="1000")
    _seed_wallet(home, "binance", {"USDT": "1000", "BTC": "0.5"})

    (wallet,) = _capital(home)["wallets"]

    # The tick reads a missing quote balance as zero, so the whole commitment is short.
    assert wallet == {
        "venue": "binance",
        "quote": "USDC",
        "state": "no_quote",
        "free_cash": "0",
        "committed": "200",
        "shortfall": "200",
        "positions": [1],
        "counted": [1],
    }


def test_a_venue_with_two_quote_assets_has_one_wallet_line_per_quote(home: Path) -> None:
    _armed(home, "usdt-run", venue="binance", pair="BTCUSDT", cap=20, balance="1000")
    _armed(home, "usdc-run", venue="binance", pair="ETHUSDC", cap=10, balance="1000")
    _seed_wallet(home, "binance", {"USDT": "150", "USDC": "100"})

    body = project_capital_commitments(home)

    assert [(w["quote"], w["free_cash"], w["committed"], w["shortfall"], w["positions"]) for w in body["wallets"]] == [
        ("USDT", "150", "200", "50", [1]),
        ("USDC", "100", "100", "0", [2]),
    ]
    assert [a["venue_order"] for a in body["arms"]] == [1, 2]


def test_a_wallet_not_created_yet_has_unknown_free_cash_and_shortfall(home: Path) -> None:
    _armed(home, "eth-trend", venue="coinbase", pair="ETH-USD", cap=30, balance="1000")

    (wallet,) = project_capital_commitments(home)["wallets"]

    assert (wallet["state"], wallet["free_cash"], wallet["committed"], wallet["shortfall"]) == (
        "no_wallet",
        None,
        "300",
        None,
    )


@pytest.mark.parametrize(
    ("wallet_text", "state"),
    [
        ("{not json", "unreadable"),
        ('["a", "list"]', "unreadable"),
        ('{"balances": ["USD", "1000"]}', "unreadable"),
        ('{"balances": {"USD": "-25.00"}}', "invalid_balance"),
        ('{"balances": {"USD": "NaN"}}', "invalid_balance"),
        ('{"balances": {"USD": "lots"}}', "invalid_balance"),
        ('{"balances": {"USD": true}}', "invalid_balance"),
    ],
)
def test_a_wallet_that_cannot_be_read_never_shows_a_negative_or_guessed_free_cash(
    home: Path, wallet_text: str, state: str
) -> None:
    _armed(home, "eth-trend", venue="coinbase", pair="ETH-USD", cap=30, balance="1000")
    (home / "run").mkdir(exist_ok=True)
    (home / "run" / "paper-coinbase.json").write_text(wallet_text, encoding="utf-8")

    (wallet,) = _capital(home)["wallets"]

    assert (wallet["state"], wallet["free_cash"], wallet["committed"], wallet["shortfall"]) == (
        state,
        None,
        "300",
        None,
    )
    assert "-25" not in json.dumps(wallet)


def test_config_entries_the_engine_cannot_read_are_skipped_and_counted(home: Path) -> None:
    # A non-object entry and one whose arm time is not a number: config.load_config drops both,
    # so neither a tick nor the arm-time check sees them.
    _write_config(
        home,
        _entry("first", venue="coinbase", pair="ETH-USD", cap="30"),
        "not a run record",
        _entry("bad-time", venue="coinbase", pair="SOL-USD", armed_at_ts="soon"),
        _entry("second", venue="coinbase", pair="BTC-USD", cap="25"),
    )

    body = _capital(home)

    assert [(a["pack_id"], a["venue_order"]) for a in body["arms"]] == [("first", 1), ("second", 2)]
    assert body["skipped"] == [
        {"pack_id": None, "reason": "unreadable_entry"},
        {"pack_id": None, "reason": "unreadable_entry"},
    ]
    assert (body["reservations"]["check"], body["reservations"]["reserved"]) == ("matches", "550")


@pytest.mark.parametrize(
    ("entry", "reason", "check"),
    [
        (_entry("nan-cap", venue="coinbase", pair="SOL-USD", cap="NaN"), "unreadable_entry", "matches"),
        (_entry("big-cap", venue="coinbase", pair="SOL-USD", cap="150"), "cap_not_usable", "mismatch"),
        (
            _entry("inf-cash", venue="coinbase", pair="SOL-USD", cash="Infinity"),
            "unreadable_entry",
            "matches",
        ),
        (_entry("no-cash", venue="coinbase", pair="SOL-USD", cash="-5"), "starting_cash_not_usable", "mismatch"),
        (_entry("nowhere", venue="../nowhere", pair="SOL-USD"), "unknown_venue", "mismatch"),
        (_entry("no-quote", venue="coinbase", pair="SOL"), "no_quote_asset", "mismatch"),
        (_entry("odd-mode", venue="coinbase", pair="SOL-USD", mode="shadow"), "unknown_mode", "matches"),
    ],
)
def test_a_config_entry_with_unusable_values_is_skipped_by_name_and_the_check_says_if_it_disagrees(
    home: Path, entry: dict, reason: str, check: str
) -> None:
    _write_config(home, _entry("good", venue="coinbase", pair="ETH-USD", cap="30"), entry)
    _seed_wallet(home, "coinbase", {"USD": "1000"})

    body = _capital(home)

    assert [a["pack_id"] for a in body["arms"]] == ["good"]
    pack_id = None if reason == "unreadable_entry" else entry["pack_id"]
    assert body["skipped"] == [{"pack_id": pack_id, "reason": reason}]
    res = body["reservations"]
    assert (res["check"], res["listed"]) == (check, "300")
    if check == "unavailable":
        # The arm-time check cannot add up a NaN or an infinity: the panel never prints one.
        assert (res["reserved"], res["pool"], res["left_to_reserve"], res["over_reserved"]) == (None, None, None, None)
    if check == "mismatch":
        # Both totals are shown, so the disagreement is visible.
        assert res["reserved"] is not None and res["reserved"] != res["listed"]
    assert body["wallets"][0]["committed"] == "300"
    raw = json.dumps(body)
    assert "NaN" not in raw and "Infinity" not in raw and "../" not in raw


@pytest.mark.parametrize(
    "config_text",
    [
        '{"armed": [{"pack_id": "x", "venue": "coinbase", "pair": "ETH-USD", "cap": "abc", "mode": "paper"}]}',
        "{not json",
        '["armed"]',
        '{"armed": "not a list"}',
    ],
)
def test_a_config_the_engine_cannot_read_never_crashes_and_returns_no_exception_text(
    home: Path, config_text: str
) -> None:
    (home / "config.json").write_text(config_text, encoding="utf-8")

    body = _capital(home)

    if '"cap": "abc"' in config_text:
        assert (body["config"], body["arms"], body["wallets"]) == ("ok", [], [])
        assert body["skipped"] == [{"pack_id": None, "reason": "unreadable_entry"}]
    else:
        assert (body["config"], body["arms"], body["wallets"]) == ("unreadable", [], [])
    raw = json.dumps(body)
    for leak in ("InvalidOperation", "ConversionSyntax", "Traceback", "decimal", "JSONDecodeError", "Expecting"):
        assert leak not in raw


# ---- 6: pinned shapes, the gate, read-only ------------------------------------


def test_paper_details_keeps_its_pinned_shape_and_values(home: Path) -> None:
    _three_runs(home)
    _seed_wallet(home, "coinbase", {"USD": "412.50"})
    app = _build_app(home)
    session = _session(app)

    status, before = _get(app, "/api/v1/paper/details", session=session)
    assert status == 200
    _get(app, ROUTE, session=session)
    status, after = _get(app, "/api/v1/paper/details", session=session)

    assert after == before
    assert set(after) == {
        "schema_version",
        "armed",
        "venue",
        "pair",
        "pack_id",
        "starting_cash",
        "risk_cap_pct",
        "resting_stop",
    }
    assert (after["pack_id"], after["starting_cash"], after["risk_cap_pct"]) == ("eth-trend", "1000", "30")


def test_the_capital_read_needs_a_session_and_a_loopback_origin(home: Path) -> None:
    _three_runs(home)
    app = _build_app(home)
    session = _session(app)

    assert _get(app, ROUTE, session=None) == (403, {"detail": "session required"})
    assert _get(app, ROUTE, session="invented") == (403, {"detail": "session required"})
    assert _get(app, ROUTE, session=session, origin="http://evil.example") == (403, {"detail": "origin not loopback"})
    assert _get(app, ROUTE, session=session)[0] == 200


def test_a_failed_read_answers_a_fixed_message_never_the_exception_text(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from krellbot.api import app as app_module

    def boom(_home: Path) -> dict:
        raise RuntimeError(f"secret detail at {home}/config.json")

    monkeypatch.setattr(app_module, "project_capital_commitments", boom)
    app = _build_app(home)

    status, body = _get(app, ROUTE, session=_session(app))

    assert status == 500
    assert body == {
        "schema_version": "1",
        "code": "capital_unavailable",
        "message": "Krellbot could not read paper capital.",
    }


def test_reading_capital_writes_nothing_and_never_builds_a_venue(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _three_runs(home)
    _seed_wallet(home, "coinbase", {"USD": "412.50"})
    from krellbot.venues import paper as venues_paper

    def no_venue(*_args, **_kwargs):
        raise AssertionError("reading capital never constructs a paper venue")

    monkeypatch.setattr(venues_paper.PaperVenue, "__init__", no_venue)
    app = _build_app(home)
    session = _session(app)
    before = _tree(home)

    bodies = [_get(app, ROUTE, session=session)[1] for _ in range(3)]

    assert _tree(home) == before
    assert bodies[0] == bodies[1] == bodies[2]
