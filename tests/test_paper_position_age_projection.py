"""How long the paper position has been held: ``GET /api/v1/paper/position-age``.

``project_position_age`` dates the position held by the paper run armed on a
(venue, pair). ``opened_bar_ts`` is the ``bar_ts`` of the first increase after
the strategy-owned quantity was last zero; ``age_bars`` counts the closed bars
of the pack's timeframe from that bar to the newest bar the run's journal saw.

The contract pinned here:

  1. An entry, adds, partial exits, an oversell, a full exit then a re-entry, a
     stop fill (alone, and with a re-entry on the same bar) and a journal that
     never reached zero each date the position to the right bar.
  2. Whether anything is held is the ownership projection's call
     (``run.reconcile.project_ownership``). A journal it calls ambiguous gives
     no opening bar and says why, and nothing held is ``flat``. Other runs'
     records and external inventory never date this position. When the run's
     newest tick counted another quantity as owned, or the paper wallet holds
     less of the coin than the journal credits, the age is not known: the
     journal is crediting a sale it never recorded.
  3. Age is closed bars of the pack's timeframe, never wall clock: bars the
     journal skipped still count, reads at two clock times agree, and a
     timeframe that can't be read or bar times off it are ``unknown``.
  4. A paused run still has its age, and so does the same pack armed again
     while it holds. A market with no paper run, a live arm and a stopped run
     are ``not_armed``.
  5. On the engine's own ticks over the J10 ETH fixture (buy, stop fill, buy,
     signal exit, buy), the age after every tick is what the paper wallet's
     own fills say. When two stops fill on one forming bar and the engine never
     journals the second sale, the age is never a number.
  6. The route: the session gate, a 400 in the house error shape, a closed
     body, the pinned paper reads unchanged, and reading writes nothing.

Fixture data on a synthetic clock, under an isolated home with no exchange,
key or network. Nothing here is market performance.
"""

from __future__ import annotations

import hashlib
import json
import time
from decimal import Decimal
from pathlib import Path

import pytest

from krellbot import config as kb_config
from krellbot.application.paper import PaperService, project_position_age
from krellbot.run.reconcile import OwnershipIdentity, project_ownership
from krellbot.venues.paper import PaperVenue
from tests.test_ns06_api import TEST_PORT, _bootstrap_and_get_csrf, _build_app, asgi_call
from tests.test_paper_run_fills_route import ETH_BREAKOUT, J10_ETH_CANDLES, _seed_rules

pytestmark = pytest.mark.usefixtures("fresh_keyring")

HOUR_MS = 3_600_000
FOUR_HOURS_MS = 4 * HOUR_MS
# 2026-03-02T00:00:00Z: on the 1h and 4h grids.
BASE_MS = 1_772_409_600_000
PACK = "age-sui"
AGE_KEYS = {
    "schema_version",
    "mode",
    "venue",
    "pair",
    "pack_id",
    "state",
    "opened_bar_ts",
    "latest_bar_ts",
    "timeframe",
    "age_bars",
    "reason",
}


# ---- fixtures ------------------------------------------------------------------


def _bar(index: int, step: int = HOUR_MS) -> int:
    return BASE_MS + index * step


def _sui_pack(home: Path, *, pack_id: str = PACK, timeframe: str = "1h") -> Path:
    body = {
        "schema_version": 1,
        "id": pack_id,
        "version": "1.0.0",
        "label": pack_id,
        "author": "paper position age tests",
        "timeframe": timeframe,
        "indicators": {"sma20": {"fn": "sma", "src": "close", "len": 20}},
        "entry": ["close", ">", "sma20"],
        "exit": ["close", "<", "sma20"],
        "risk": {"max_account_pct": 50, "stop": {"type": "pct", "pct": 5}},
        "markets": [{"venue": "kraken", "pair": "SUIUSD"}],
    }
    path = home / f"{pack_id}.json"
    path.write_text(json.dumps(body), encoding="utf-8")
    return path


def _arm(home: Path, *, timeframe: str = "1h") -> Path:
    """Arm SUIUSD on Kraken paper with a pack of ``timeframe``; returns the pack path."""
    path = _sui_pack(home, timeframe=timeframe)
    result = PaperService(home=home).arm(
        path, venue="kraken", mode="paper", paper_balance=Decimal(1000), correlation_id=PACK
    )
    assert result.ok, (result.code, result.message)
    return path


def _tick(
    bar_ts: int,
    *,
    entry: str = "0",
    exit: str = "0",
    stop: str = "0",
    pack: str = PACK,
    venue: str = "kraken",
    pair: str = "SUIUSD",
    mode: str | None = "paper",
    **extra: object,
) -> dict:
    """A tick record as the engine journals one: quantities as strings, one per pack per bar."""
    detail: dict = {"pair": pair, "entry_qty": entry, "exit_qty": exit, "stop_qty": stop, **extra}
    if mode is not None:
        detail["mode"] = mode
    return {
        "ts": bar_ts // 1000 + 3600,
        "kind": "tick",
        "venue": venue,
        "pack": pack,
        "bar_ts": bar_ts,
        "detail": detail,
    }


def _journal(home: Path, *records: dict) -> None:
    path = home / "journal" / "2026-03.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        for record in records:
            fh.write(json.dumps(record) + "\n")


def _age(home: Path) -> dict:
    body = project_position_age(home, venue="kraken", pair="SUIUSD")
    assert set(body) == AGE_KEYS
    return body


def _held(opened: int, latest: int, bars: int, *, timeframe: str = "1h") -> dict:
    return {
        "schema_version": "1",
        "mode": "paper",
        "venue": "kraken",
        "pair": "SUIUSD",
        "pack_id": PACK,
        "state": "held",
        "opened_bar_ts": opened,
        "latest_bar_ts": latest,
        "timeframe": timeframe,
        "age_bars": bars,
        "reason": None,
    }


def _blank(state: str, *, pack_id: str | None = PACK, reason: str | None = None) -> dict:
    return {
        "schema_version": "1",
        "mode": "paper",
        "venue": "kraken",
        "pair": "SUIUSD",
        "pack_id": pack_id,
        "state": state,
        "opened_bar_ts": None,
        "latest_bar_ts": None,
        "timeframe": None,
        "age_bars": None,
        "reason": reason,
    }


def _tree(home: Path) -> dict[str, str]:
    return {
        str(p.relative_to(home)): hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else "dir"
        for p in sorted(home.rglob("*"))
    }


# ---- 1: which bar the position opened on ---------------------------------------


def test_an_entry_is_dated_to_its_bar_and_aged_in_closed_bars_since(home: Path) -> None:
    _arm(home)
    _journal(home, _tick(_bar(0)), _tick(_bar(1), entry="5"), _tick(_bar(2)), _tick(_bar(3)), _tick(_bar(4)))

    assert _age(home) == _held(_bar(1), _bar(4), 3)


def test_on_its_entry_bar_a_position_has_been_held_zero_bars(home: Path) -> None:
    _arm(home)
    _journal(home, _tick(_bar(0)), _tick(_bar(1), entry="5"))

    assert _age(home) == _held(_bar(1), _bar(1), 0)


def test_adds_and_partial_exits_keep_the_first_buy_bar(home: Path) -> None:
    _arm(home)
    _journal(
        home,
        _tick(_bar(1), entry="5"),
        _tick(_bar(2)),
        _tick(_bar(3), entry="2"),
        _tick(_bar(4), exit="4"),
        _tick(_bar(5), stop="1"),
        _tick(_bar(6)),
    )

    assert _age(home) == _held(_bar(1), _bar(6), 5)


def test_a_full_exit_then_a_re_entry_dates_from_the_re_entry(home: Path) -> None:
    _arm(home)
    _journal(
        home,
        _tick(_bar(1), entry="5"),
        _tick(_bar(3), exit="5"),
        _tick(_bar(4)),
        _tick(_bar(5), entry="3"),
        _tick(_bar(7)),
    )

    assert _age(home) == _held(_bar(5), _bar(7), 2)


def test_a_stop_fill_and_a_re_entry_on_the_same_bar_open_a_new_position_on_that_bar(home: Path) -> None:
    # The tick accounts the stop fill first, then buys again while the entry still holds.
    _arm(home)
    _journal(home, _tick(_bar(1), entry="5"), _tick(_bar(2)), _tick(_bar(4), stop="5", entry="4"), _tick(_bar(6)))

    assert project_ownership(home, OwnershipIdentity(PACK, "kraken", "SUIUSD", "paper")).attributable_qty == 4
    assert _age(home) == _held(_bar(4), _bar(6), 2)


def test_a_stop_fill_with_no_re_entry_leaves_nothing_held(home: Path) -> None:
    _arm(home)
    _journal(home, _tick(_bar(1), entry="5"), _tick(_bar(3), stop="5"), _tick(_bar(4)))

    assert _age(home) == _blank("flat")


def test_a_journal_that_never_reached_zero_is_dated_from_its_first_buy(home: Path) -> None:
    _arm(home)
    _journal(
        home,
        _tick(_bar(2), entry="10"),
        _tick(_bar(4), exit="3"),
        _tick(_bar(6), entry="1"),
        _tick(_bar(8), stop="7"),
        _tick(_bar(9)),
    )

    assert _age(home) == _held(_bar(2), _bar(9), 7)


def test_a_reconciled_entry_is_dated_to_the_bar_of_its_intent(home: Path) -> None:
    # An entry whose outcome was unknown journals 0, and its reconcile record later
    # credits what executed under the bar the intent was made on.
    _arm(home)
    _journal(
        home,
        _tick(_bar(1)),
        _tick(_bar(2)),
        _tick(_bar(3)),
        _tick(_bar(1), entry="2", reason="reconciled", resolved_coid="c-1", entry_coid="c-1"),
        _tick(_bar(4)),
    )

    assert _age(home) == _held(_bar(1), _bar(4), 3)


def test_a_reconciled_entry_recorded_last_still_ages_to_the_newest_bar(home: Path) -> None:
    # The bar's own tick was already journaled, so the reconcile record is the run's last record.
    _arm(home)
    _journal(
        home,
        _tick(_bar(1)),
        _tick(_bar(2)),
        _tick(_bar(3)),
        _tick(_bar(1), entry="2", reason="reconciled", resolved_coid="c-1", entry_coid="c-1"),
    )

    assert _age(home) == _held(_bar(1), _bar(3), 2)


def test_a_sale_of_more_than_was_held_leaves_nothing_and_a_later_buy_opens_anew(home: Path) -> None:
    # The ownership projection floors at zero after an oversell, and so does the walk.
    _arm(home)
    _journal(home, _tick(_bar(1), entry="5"), _tick(_bar(2), exit="7"), _tick(_bar(4), entry="3"), _tick(_bar(5)))

    assert project_ownership(home, OwnershipIdentity(PACK, "kraken", "SUIUSD", "paper")).attributable_qty == 3
    assert _age(home) == _held(_bar(4), _bar(5), 1)


# ---- 2: ownership is the projection's; ambiguity and other identities ----------


@pytest.mark.parametrize(
    "record",
    [
        _tick(_bar(2), entry="1", mode=None),  # this pack and market, but no mode
        _tick(_bar(2), entry="NaN"),
        _tick(_bar(2), exit="-1"),
        _tick(_bar(2), stop="lots"),
    ],
    ids=["no-mode", "nan-entry", "negative-exit", "unreadable-stop"],
)
def test_a_journal_the_ownership_projection_calls_ambiguous_has_no_opening_bar(home: Path, record: dict) -> None:
    _arm(home)
    _journal(home, _tick(_bar(1), entry="5"), record, _tick(_bar(3)))

    assert project_ownership(home, OwnershipIdentity(PACK, "kraken", "SUIUSD", "paper")).ambiguous
    assert _age(home) == _blank("unknown", reason="ownership_ambiguous")


def test_a_buy_with_no_bar_time_is_not_dated(home: Path) -> None:
    _arm(home)
    _journal(home, _tick(_bar(1)), _tick(0, entry="5"), _tick(_bar(2)))

    body = _age(home)

    assert body == {**_blank("unknown", reason="entry_bar_unknown"), "latest_bar_ts": _bar(2), "timeframe": "1h"}


def test_other_runs_and_external_inventory_never_date_this_position(home: Path) -> None:
    _arm(home)
    # Another pack on the same market, this pack elsewhere or live, and coins the strategy never bought.
    _journal(
        home,
        _tick(_bar(1), entry="9", pack="someone-else"),
        _tick(_bar(1), entry="9", venue="coinbase", pair="SUI-USD"),
        _tick(_bar(1), entry="9", mode="live"),
        _tick(_bar(9), pack="someone-else"),
    )
    wallet = home / "run" / "paper-kraken.json"
    wallet.parent.mkdir(parents=True, exist_ok=True)
    wallet.write_text(
        json.dumps(
            {
                "venue": "kraken",
                "balances": {"USD": "500", "SUI": "100"},
                "open_orders": [],
                "recent_fills": [
                    {"coid": "manual", "pair": "SUIUSD", "side": "buy", "qty": "100", "price": "1", "ts_ms": _bar(1)}
                ],
            }
        ),
        encoding="utf-8",
    )

    assert _age(home) == _blank("flat")

    _journal(home, _tick(_bar(5), entry="2"), _tick(_bar(6)))

    assert _age(home) == _held(_bar(5), _bar(6), 1)


def test_records_the_walk_cannot_square_with_the_ownership_projection_are_not_dated(home: Path) -> None:
    # Selling more than was held and buying on the same bar: the ownership projection nets
    # the two (5 + 1 - 7 floors at 0), so its count is not what a sale-then-buy walk holds.
    _arm(home)
    _journal(home, _tick(_bar(1), entry="5"), _tick(_bar(2), exit="7", entry="1"), _tick(_bar(3), entry="2"))

    assert project_ownership(home, OwnershipIdentity(PACK, "kraken", "SUIUSD", "paper")).attributable_qty == 2
    assert _age(home) == _blank("unknown", reason="history_unclear")


def _wallet(home: Path, **balances: str) -> None:
    path = home / "run" / "paper-kraken.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    state = {"venue": "kraken", "balances": {"USD": "500", **balances}, "open_orders": [], "recent_fills": []}
    path.write_text(json.dumps(state), encoding="utf-8")


@pytest.mark.parametrize(
    ("counted", "held"),
    [("0", False), ("3", False), ("lots", False), ("5", True), ("5.000", True)],
    ids=["tick-sold-it", "tick-counted-less", "unreadable", "agrees", "agrees-other-spelling"],
)
def test_a_newest_tick_that_counted_another_quantity_leaves_the_age_unknown(
    home: Path, counted: str, held: bool
) -> None:
    # The journal credits 5; the run's newest tick says what it counted as owned after it ran.
    _arm(home)
    _journal(home, _tick(_bar(1), entry="5", owned_qty_after="5"), _tick(_bar(2), owned_qty_after=counted))

    expected = _held(_bar(1), _bar(2), 1) if held else _blank("unknown", reason="history_unclear")
    assert _age(home) == expected


def test_a_tick_that_counted_coins_the_journal_never_bought_is_not_shown_as_flat(home: Path) -> None:
    # The journal credits nothing, but the run's tick counted 2 as owned (its resting stop shows them).
    _arm(home)
    _journal(home, _tick(_bar(1), owned_qty_after="0"), _tick(_bar(2), owned_qty_after="2"))

    assert _age(home) == _blank("unknown", reason="history_unclear")


def test_only_ticks_that_count_ownership_are_checked(home: Path) -> None:
    # A feed failure or a reconcile record carries no owned_qty_after: the newest tick that does is the one read.
    _arm(home)
    _journal(
        home,
        _tick(_bar(1), entry="5", owned_qty_after="5"),
        _tick(_bar(2), owned_qty_after="5"),
        _tick(_bar(3), reason="fetch_error"),
    )

    assert _age(home) == _held(_bar(1), _bar(3), 2)


@pytest.mark.parametrize(
    ("coins", "held"),
    [({"SUI": "2"}, False), ({}, False), ({"SUI": "5"}, True), ({"SUI": "105"}, True)],
    ids=["wallet-holds-less", "wallet-holds-none", "wallet-agrees", "wallet-holds-external-too"],
)
def test_a_wallet_holding_less_than_the_journal_credits_leaves_the_age_unknown(
    home: Path, coins: dict, held: bool
) -> None:
    # A sale the journal never recorded: the paper wallet sold the coins, the journal still credits 5.
    _arm(home)
    _journal(home, _tick(_bar(1), entry="5"), _tick(_bar(2)))
    _wallet(home, **coins)

    expected = _held(_bar(1), _bar(2), 1) if held else _blank("unknown", reason="history_unclear")
    assert _age(home) == expected


def test_a_wallet_that_cannot_be_read_leaves_the_journal_and_its_ticks_to_say(home: Path) -> None:
    _arm(home)
    _journal(home, _tick(_bar(1), entry="5", owned_qty_after="5"), _tick(_bar(2), owned_qty_after="5"))
    wallet = home / "run" / "paper-kraken.json"
    wallet.parent.mkdir(parents=True, exist_ok=True)
    wallet.write_text("{not json", encoding="utf-8")

    assert _age(home) == _held(_bar(1), _bar(2), 1)


# ---- 3: closed bars of the pack's timeframe, never the clock --------------------


def test_age_counts_closed_bars_of_the_packs_timeframe_not_journal_records(home: Path) -> None:
    # A 4h pack whose scheduler missed three bars: the age still counts them.
    _arm(home, timeframe="4h")
    _journal(
        home, _tick(_bar(0, FOUR_HOURS_MS)), _tick(_bar(1, FOUR_HOURS_MS), entry="5"), _tick(_bar(5, FOUR_HOURS_MS))
    )

    assert _age(home) == _held(_bar(1, FOUR_HOURS_MS), _bar(5, FOUR_HOURS_MS), 4, timeframe="4h")


def test_reads_at_two_clock_times_say_the_same(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _arm(home)
    _journal(home, _tick(_bar(1), entry="5"), _tick(_bar(3)))

    monkeypatch.setattr(time, "time", lambda: 1_772_420_000.0)
    first = _age(home)
    monkeypatch.setattr(time, "time", lambda: 1_900_000_000.0)

    assert _age(home) == first == _held(_bar(1), _bar(3), 2)


@pytest.mark.parametrize("damage", ["deleted", "unknown_timeframe", "not_json"])
def test_a_timeframe_that_cannot_be_read_is_not_known(home: Path, damage: str) -> None:
    pack = _arm(home)
    _journal(home, _tick(_bar(1), entry="5"), _tick(_bar(3)))
    if damage == "deleted":
        pack.unlink()
    elif damage == "unknown_timeframe":
        pack.write_text(
            json.dumps({**json.loads(pack.read_text(encoding="utf-8")), "timeframe": "7m"}), encoding="utf-8"
        )
    else:
        pack.write_text("{not json", encoding="utf-8")

    body = _age(home)

    assert body == {
        **_blank("unknown", reason="timeframe_unknown"),
        "opened_bar_ts": _bar(1),
        "latest_bar_ts": _bar(3),
    }


def test_bar_times_off_the_packs_timeframe_are_not_counted(home: Path) -> None:
    _arm(home)
    half_hour = HOUR_MS // 2
    _journal(home, _tick(_bar(1) + half_hour, entry="5"), _tick(_bar(3)))

    body = _age(home)

    assert body == {
        **_blank("unknown", reason="bars_off_timeframe"),
        "opened_bar_ts": _bar(1) + half_hour,
        "latest_bar_ts": _bar(3),
        "timeframe": "1h",
    }


# ---- 4: paused, stopped, live and unarmed markets --------------------------------


def test_a_paused_run_still_shows_its_age(home: Path) -> None:
    _arm(home)
    _journal(home, _tick(_bar(1), entry="5"), _tick(_bar(2)))
    before = _age(home)

    paused = PaperService(home=home).pause_entries(venue="kraken", pair="SUIUSD")
    assert paused.ok, paused.code
    _journal(home, _tick(_bar(3), entries_paused=True))

    assert before == _held(_bar(1), _bar(2), 1)
    assert _age(home) == _held(_bar(1), _bar(3), 2)


def test_a_market_with_no_paper_run_is_not_armed(home: Path) -> None:
    assert _age(home) == _blank("not_armed", pack_id=None)

    _arm(home)
    _journal(home, _tick(_bar(1), entry="5"), _tick(_bar(2)))
    stopped = PaperService(home=home).disarm(venue="kraken", pair="SUIUSD")
    assert stopped.ok, stopped.code

    assert _age(home) == _blank("not_armed", pack_id=None)


def test_a_live_arm_is_never_read(home: Path) -> None:
    _arm(home)
    _journal(home, _tick(_bar(1), entry="5"), _tick(_bar(2)))
    config = kb_config.load_config(home)
    config.armed[0].mode = "live"
    kb_config.save_config(home, config)

    assert _age(home) == _blank("not_armed", pack_id=None)


# ---- 5: the engine's own ticks ---------------------------------------------------


def _no_fetch(*_args, **_kwargs):
    raise AssertionError("an offline tick never fetches")


def test_engine_ticks_over_the_j10_fixture_age_as_the_wallets_own_fills_say(home: Path) -> None:
    """Buy, stop fill, buy, signal exit, buy: after every tick the age is what the wallet's fills say.

    The oracle is the paper wallet, never the journal: one strategy trades this
    wallet, so its ETH is what the fills since the last flat moment bought.
    """
    from krellbot.cli import cmd_tick

    _seed_rules(home, "coinbase", "ETH-USD", "ETH", "USD")
    path = home / "eth-breakout.json"
    path.write_text(json.dumps(ETH_BREAKOUT), encoding="utf-8")
    armed = PaperService(home=home).arm(
        path, venue="coinbase", mode="paper", paper_balance=Decimal(1000), correlation_id="age-engine"
    )
    assert armed.ok, (armed.code, armed.message)
    header, *rows = J10_ETH_CANDLES.read_text(encoding="utf-8").strip().split("\n")

    held = Decimal(0)
    opened: int | None = None
    seen_fills = 0
    events: list[str] = []
    for bars in range(1, len(rows) + 1):
        csv = home / "data" / f"eth-{bars:02d}.csv"
        csv.parent.mkdir(exist_ok=True)
        csv.write_text("\n".join([header, *rows[:bars]]) + "\n", encoding="utf-8")
        assert (
            cmd_tick(["--venue", "coinbase", "--offline-candles", str(csv)], fetch=_no_fetch, transport=object()) == 0
        )
        bar_ts = int(rows[bars - 1].split(",")[0])
        wallet = json.loads((home / "run" / "paper-coinbase.json").read_text(encoding="utf-8"))
        # Wallet order: a stop that fired on this bar comes before a buy on it.
        for fill in wallet["recent_fills"][seen_fills:]:
            if fill["side"] == "buy":
                if held == 0:
                    opened = bar_ts
                held += Decimal(fill["qty"])
                events.append("buy")
            else:
                held -= Decimal(fill["qty"])
                events.append("stop" if fill.get("kind") == "stop" else "exit")
        seen_fills = len(wallet["recent_fills"])
        assert Decimal(wallet["balances"].get("ETH", "0")) == held

        body = project_position_age(home, venue="coinbase", pair="ETH-USD")

        if held == 0:
            assert (body["state"], body["opened_bar_ts"], body["age_bars"]) == ("flat", None, None), bars
        else:
            assert opened is not None
            assert body == {
                "schema_version": "1",
                "mode": "paper",
                "venue": "coinbase",
                "pair": "ETH-USD",
                "pack_id": "j10-eth-breakout",
                "state": "held",
                "opened_bar_ts": opened,
                "latest_bar_ts": bar_ts,
                "timeframe": "1h",
                "age_bars": (bar_ts - opened) // HOUR_MS,
                "reason": None,
            }, bars

    # The fixture really walks the five steps, and ends holding.
    assert events == ["buy", "stop", "buy", "exit", "buy"], events
    assert held > 0


class _EthDesk:
    """Coinbase ETH-USD paper ticks over hand-made 1h bars, on a pinned tick clock.

    A bar is ``open 100, high 101, low 99.5, close 100, volume 100`` unless set.
    The pack buys on ``volume > 150`` while the close is above the 2-bar mean
    low, sells on ``volume < 50`` and rests a 5% stop.
    """

    def __init__(self, home: Path, monkeypatch: pytest.MonkeyPatch, *, bars: int) -> None:
        self.home = home
        self.monkeypatch = monkeypatch
        self.rows = {i: ("100", "101", "99.5", "100", "100") for i in range(bars)}
        self.csvs = 0
        _seed_rules(home, "coinbase", "ETH-USD", "ETH", "USD")

    @staticmethod
    def pack(version: str = "1.0.0") -> dict:
        return {
            "schema_version": 1,
            "id": "age-eth",
            "version": version,
            "label": "age-eth",
            "author": "paper position age tests",
            "timeframe": "1h",
            "indicators": {"floor": {"fn": "sma", "src": "low", "len": 2}},
            "entry": {"all": [["volume", ">", 150], ["close", ">", "floor"]]},
            "exit": ["volume", "<", 50],
            "risk": {"max_account_pct": 40, "stop": {"type": "pct", "pct": 5}},
            "markets": [{"venue": "coinbase", "pair": "ETH-USD"}],
        }

    def arm(self, version: str = "1.0.0") -> None:
        path = self.home / f"age-eth-{version}.json"
        path.write_text(json.dumps(self.pack(version)), encoding="utf-8")
        armed = PaperService(home=self.home).arm(
            path, venue="coinbase", mode="paper", paper_balance=Decimal(1000), correlation_id="age-eth"
        )
        assert armed.ok, (armed.code, armed.message)

    def tick(self, closed: int, *, forming: int | None = None) -> None:
        """Tick on bars ``0..closed``; with ``forming``, half way through that bar, which is in the feed too."""
        import krellbot.run as kb_run
        from krellbot.cli import cmd_tick

        shown = [*range(closed + 1), *([] if forming is None else [forming])]
        lines = ["ts_ms,open,high,low,close,volume"] + [",".join([str(_bar(i)), *self.rows[i]]) for i in shown]
        self.csvs += 1
        csv = self.home / "data" / f"age-eth-{self.csvs:03d}.csv"
        csv.parent.mkdir(exist_ok=True)
        csv.write_text("\n".join(lines) + "\n", encoding="utf-8")
        now_ms = _bar(forming) + HOUR_MS // 2 if forming is not None else _bar(closed + 1) + 60_000
        self.monkeypatch.setattr(kb_run, "_now_seconds", lambda: now_ms / 1000)
        assert (
            cmd_tick(["--venue", "coinbase", "--offline-candles", str(csv)], fetch=_no_fetch, transport=object()) == 0
        )

    def age(self) -> dict:
        return project_position_age(self.home, venue="coinbase", pair="ETH-USD")

    def wallet(self) -> dict:
        return json.loads((self.home / "run" / "paper-coinbase.json").read_text(encoding="utf-8"))


def _short(body: dict) -> tuple:
    return body["state"], body["opened_bar_ts"], body["latest_bar_ts"], body["age_bars"], body["reason"]


def test_two_stops_on_one_forming_bar_never_show_a_number_for_a_sale_the_journal_missed(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stop fills on a forming bar, the same tick buys again, and the new stop fills on that bar too.

    A home written before the paper venue gave each stop fill its own id names
    both ``stop-ETH-USD-<forming bar>``, so the tick takes the second as already
    counted and never journals that sale. The journal then credits ETH the
    wallet sold. From that tick on, the age is not known, never a number.
    """
    desk = _EthDesk(home, monkeypatch, bars=12)
    desk.arm()
    desk.rows[3] = ("100", "101", "99.5", "100", "200")  # buy on bar 3
    desk.rows[5] = ("100", "101", "99.5", "100", "200")  # still long on bar 5
    desk.rows[6] = ("100", "101", "90", "100", "100")  # forming bar 6 falls through both stops
    desk.rows[9] = ("100", "101", "99.5", "100", "200")  # buy again on bar 9
    for closed in range(5):
        desk.tick(closed)
    assert _short(desk.age()) == ("held", _bar(3), _bar(4), 1, None)

    with monkeypatch.context() as older_engine:  # the venue before stop fill ids were unique
        older_engine.setattr(PaperVenue, "_unique_stop_fill_id", lambda _venue, bar_id: bar_id)
        desk.tick(5, forming=6)

    stops = [f for f in desk.wallet()["recent_fills"] if f.get("kind") == "stop"]
    assert len(stops) == 2 and stops[0]["id"] == stops[1]["id"], stops  # the older engine's duplicate id
    identity = OwnershipIdentity("age-eth", "coinbase", "ETH-USD", "paper")
    assert Decimal(desk.wallet()["balances"]["ETH"]) == 0 < project_ownership(home, identity).attributable_qty
    assert _short(desk.age()) == ("unknown", None, None, None, "history_unclear")

    for closed in range(6, 11):
        desk.tick(closed)
        assert _short(desk.age()) == ("unknown", None, None, None, "history_unclear"), closed
    # Bar 9 bought again: the wallet holds ETH, but the journal still credits the sale it missed.
    assert Decimal(desk.wallet()["balances"]["ETH"]) > 0


def test_the_same_pack_armed_again_while_it_holds_keeps_the_age(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Stop paper run leaves the position in place; arming the same pack again (a new version)
    # manages it again, and the ownership identity excludes the version, so the age carries on.
    desk = _EthDesk(home, monkeypatch, bars=10)
    desk.arm()
    desk.rows[3] = ("100", "101", "99.5", "100", "200")  # buy on bar 3
    for closed in range(5):
        desk.tick(closed)
    assert _short(desk.age()) == ("held", _bar(3), _bar(4), 1, None)

    assert PaperService(home=home).disarm(venue="coinbase", pair="ETH-USD").ok
    assert desk.age()["state"] == "not_armed"
    desk.arm("1.1.0")
    assert _short(desk.age()) == ("held", _bar(3), _bar(4), 1, None)

    desk.tick(6)

    assert _short(desk.age()) == ("held", _bar(3), _bar(6), 3, None)
    assert Decimal(desk.wallet()["balances"]["ETH"]) > 0


# ---- 6: the route --------------------------------------------------------------


def _session(app) -> str:
    _bootstrap_and_get_csrf(app, "boot-test-token")
    return next(iter(app.state.krellbot.sessions))


def _get(
    app, path: str, *, session: str | None, origin: str = f"http://127.0.0.1:{TEST_PORT}", no_store: bool = True
) -> tuple[int, dict]:
    headers = [("Host", f"127.0.0.1:{TEST_PORT}"), ("Origin", origin)]
    if session is not None:
        headers.append(("Cookie", f"krellbot_session={session}"))
    status, flat, raw, _cookies = asgi_call(app, method="GET", path=path, headers=headers)
    if status == 200 and no_store:
        assert [v for k, v in flat if k.lower() == "cache-control"] == ["no-store"]
    return status, json.loads(raw)


def test_the_route_serves_the_projection_for_the_armed_market(home: Path) -> None:
    _arm(home)
    _journal(home, _tick(_bar(1), entry="5"), _tick(_bar(3)))
    app = _build_app(home)
    session = _session(app)

    status, body = _get(app, "/api/v1/paper/position-age?venue=kraken&pair=SUIUSD", session=session)
    assert (status, body) == (200, _held(_bar(1), _bar(3), 2))

    status, body = _get(app, "/api/v1/paper/position-age?venue=coinbase&pair=ETH-USD", session=session)
    assert status == 200
    assert (body["venue"], body["pair"], body["state"], body["pack_id"]) == ("coinbase", "ETH-USD", "not_armed", None)


def test_the_route_needs_a_session_and_a_loopback_origin(home: Path) -> None:
    _arm(home)
    app = _build_app(home)
    session = _session(app)
    path = "/api/v1/paper/position-age?venue=kraken&pair=SUIUSD"

    assert _get(app, path, session=None) == (403, {"detail": "session required"})
    assert _get(app, path, session="invented") == (403, {"detail": "session required"})
    assert _get(app, path, session=session, origin="http://evil.example") == (403, {"detail": "origin not loopback"})


@pytest.mark.parametrize(
    ("query", "code"),
    [
        ("pair=SUIUSD", "invalid_venue"),
        ("venue=&pair=SUIUSD", "invalid_venue"),
        ("venue=nowhere&pair=SUIUSD", "invalid_venue"),
        ("venue=..%2Fkraken&pair=SUIUSD", "invalid_venue"),
        ("venue=Kraken&pair=SUIUSD", "invalid_venue"),
        ("venue=kraken", "invalid_pair"),
        ("venue=kraken&pair=", "invalid_pair"),
        ("venue=kraken&pair=suiusd", "invalid_pair"),
        ("venue=kraken&pair=SUI%2FUSD", "invalid_pair"),
        ("venue=kraken&pair=..%2F..%2Fconfig", "invalid_pair"),
        ("venue=kraken&pair=SUIUSD%0A", "invalid_pair"),
        ("venue=kraken&pair=" + "A" * 25, "invalid_pair"),
    ],
)
def test_a_bad_venue_or_pair_gets_a_400_in_the_house_error_shape(home: Path, query: str, code: str) -> None:
    _arm(home)
    app = _build_app(home)

    status, body = _get(app, f"/api/v1/paper/position-age?{query}", session=_session(app))

    assert status == 400
    assert set(body) == {"schema_version", "code", "message"}
    assert (body["schema_version"], body["code"]) == ("1", code)
    assert isinstance(body["message"], str) and body["message"]
    assert "Traceback" not in body["message"] and "Error" not in body["message"]


def test_the_pinned_paper_reads_carry_none_of_the_age(home: Path) -> None:
    _arm(home)
    _journal(home, _tick(_bar(1), entry="5"), _tick(_bar(3)))
    app = _build_app(home)
    session = _session(app)
    age_only = AGE_KEYS - {"schema_version", "mode", "venue", "pair", "pack_id", "state", "reason", "timeframe"}

    for path in ("/api/v1/paper/armed", "/api/v1/paper/details?venue=kraken&pair=SUIUSD", "/api/v1/paper/status"):
        status, body = _get(app, path, session=session, no_store=False)
        assert status == 200, (path, body)
        text = json.dumps(body)
        assert not any(key in text for key in age_only), (path, body)


def test_reading_the_age_writes_nothing(home: Path) -> None:
    app = _build_app(home)
    session = _session(app)
    before_arm = _tree(home)
    for _ in range(2):
        assert _age(home)["state"] == "not_armed"
        _get(app, "/api/v1/paper/position-age?venue=kraken&pair=SUIUSD", session=session)
    assert _tree(home) == before_arm

    _arm(home)
    _journal(home, _tick(_bar(1), entry="5"), _tick(_bar(2), entry="NaN"), _tick(_bar(3)))
    before = _tree(home)
    for _ in range(3):
        _age(home)
        _get(app, "/api/v1/paper/position-age?venue=kraken&pair=SUIUSD", session=session)
        _get(app, "/api/v1/paper/position-age?venue=coinbase&pair=ETH-USD", session=session)
        _get(app, "/api/v1/paper/position-age?venue=nowhere&pair=SUIUSD", session=session)

    assert _tree(home) == before
