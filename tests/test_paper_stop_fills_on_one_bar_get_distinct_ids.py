"""Every paper stop fill gets its own id, and the tick journals each one exactly once.

The paper venue names a stop fill after the pair and the bar that fired it
(``stop-<pair>-<bar_ts>``). One pair can be stopped twice on one bar: a stop
fills on the still-forming bar, the same tick buys again, and the new stop
fills on that bar too (at once, or once the bar closes). The second fill on
that pair and bar is named ``stop-<pair>-<bar_ts>-2``, a third ``-3``, so no
two fills share an id, and a pair and bar stopped once keeps its old id.

These drive the real engine tick (``cli.cmd_tick``) with offline candles, a
pinned tick clock, a fixture instrument snapshot and an isolated home; no
network, no keys, paper only.
"""

from __future__ import annotations

import json
from collections import Counter
from decimal import Decimal
from pathlib import Path

import pytest

from krellbot.application.paper import PaperService, project_paper_pnl_ledger
from krellbot.application.paper_replay_compare import _paper_stops
from krellbot.run.reconcile import OwnershipIdentity, _tick_records, project_ownership
from krellbot.venues.base import PairRules
from krellbot.venues.paper import PaperVenue
from tests.test_paper_run_fills_route import _seed_rules

HOUR_MS = 3_600_000
# 2026-03-02T00:00:00Z, on the 1h grid.
BASE_MS = 1_772_409_600_000
PACK_ID = "stop-ids-eth"
IDENTITY = OwnershipIdentity(PACK_ID, "coinbase", "ETH-USD", "paper")


def _bar(index: int) -> int:
    return BASE_MS + index * HOUR_MS


def _no_fetch(*_args, **_kwargs):
    raise AssertionError("an offline tick never fetches")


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

    def arm(self) -> None:
        pack = {
            "schema_version": 1,
            "id": PACK_ID,
            "version": "1.0.0",
            "label": PACK_ID,
            "author": "paper stop fill id tests",
            "timeframe": "1h",
            "indicators": {"floor": {"fn": "sma", "src": "low", "len": 2}},
            "entry": {"all": [["volume", ">", 150], ["close", ">", "floor"]]},
            "exit": ["volume", "<", 50],
            "risk": {"max_account_pct": 40, "stop": {"type": "pct", "pct": 5}},
            "markets": [{"venue": "coinbase", "pair": "ETH-USD"}],
        }
        path = self.home / f"{PACK_ID}.json"
        path.write_text(json.dumps(pack), encoding="utf-8")
        armed = PaperService(home=self.home).arm(
            path, venue="coinbase", mode="paper", paper_balance=Decimal(1000), correlation_id=PACK_ID
        )
        assert armed.ok, (armed.code, armed.message)

    def tick(self, closed: int, *, forming: int | None = None) -> None:
        """Tick on bars ``0..closed``; with ``forming``, half way through that bar, which is in the feed too."""
        import krellbot.run as kb_run
        from krellbot.cli import cmd_tick

        shown = [*range(closed + 1), *([] if forming is None else [forming])]
        lines = ["ts_ms,open,high,low,close,volume"] + [",".join([str(_bar(i)), *self.rows[i]]) for i in shown]
        self.csvs += 1
        csv = self.home / "data" / f"stop-ids-{self.csvs:03d}.csv"
        csv.parent.mkdir(exist_ok=True)
        csv.write_text("\n".join(lines) + "\n", encoding="utf-8")
        now_ms = _bar(forming) + HOUR_MS // 2 if forming is not None else _bar(closed + 1) + 60_000
        self.monkeypatch.setattr(kb_run, "_now_seconds", lambda: now_ms / 1000)
        assert (
            cmd_tick(["--venue", "coinbase", "--offline-candles", str(csv)], fetch=_no_fetch, transport=object()) == 0
        )

    def wallet(self) -> dict:
        return json.loads((self.home / "run" / "paper-coinbase.json").read_text(encoding="utf-8"))

    def stop_fills(self) -> list[dict]:
        return [f for f in self.wallet()["recent_fills"] if f.get("kind") == "stop"]

    def journaled_stops(self) -> tuple[Counter, Decimal]:
        """Every stop fill id this pack's ticks accounted (with its count) and the stop quantity they journaled."""
        ids: Counter = Counter()
        qty = Decimal(0)
        for record in _tick_records(self.home):
            detail = record.get("detail") or {}
            if record.get("pack") != PACK_ID or detail.get("pair") != "ETH-USD":
                continue
            ids.update(detail.get("stop_fill_ids") or [])
            qty += Decimal(str(detail.get("stop_qty", "0")))
        return ids, qty


def _assert_journal_and_wallet_reconcile(desk: _EthDesk) -> None:
    stops = desk.stop_fills()
    ids, journaled_qty = desk.journaled_stops()
    # Every stop fill reaches the journal, exactly once, with the quantity it sold.
    assert ids == Counter(f["id"] for f in stops), (ids, stops)
    assert journaled_qty == sum((Decimal(f["qty"]) for f in stops), Decimal(0))
    # What the journal says the strategy owns is what the wallet holds of the coin.
    wallet_eth = Decimal(desk.wallet()["balances"].get("ETH", "0"))
    assert project_ownership(desk.home, IDENTITY).attributable_qty == wallet_eth
    ledger = project_paper_pnl_ledger(desk.home, venue="coinbase", pair="ETH-USD")
    assert ledger is not None
    (run,) = ledger["runs"]
    assert run["quantity_check"]["status"] == "matches", run["quantity_check"]
    assert run["wallet_check"]["status"] == "matches", run["wallet_check"]
    assert Decimal(run["owned_qty"]) == wallet_eth


def test_a_stop_and_the_rebuys_stop_on_one_forming_bar_get_distinct_ids_and_both_reach_the_journal(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stop fills on the forming bar, the tick buys again, and that bar fills the new stop at once."""
    desk = _EthDesk(home, monkeypatch, bars=10)
    desk.arm()
    desk.rows[3] = ("100", "101", "99.5", "100", "200")  # buy on bar 3
    desk.rows[5] = ("100", "101", "99.5", "100", "200")  # still long on bar 5, entry signal again
    desk.rows[6] = ("100", "101", "90", "100", "100")  # forming bar 6 falls through both stops
    for closed in range(5):
        desk.tick(closed)

    desk.tick(5, forming=6)

    stops = desk.stop_fills()
    assert [f["id"] for f in stops] == [f"stop-ETH-USD-{_bar(6)}", f"stop-ETH-USD-{_bar(6)}-2"], stops
    assert [f["coid"] for f in stops] == [f["id"] for f in stops]
    assert len({f["order_coid"] for f in stops}) == 2  # two positions, two resting stops
    assert Decimal(desk.wallet()["balances"]["ETH"]) == 0

    for closed in range(6, 9):
        desk.tick(closed)

    assert len(desk.stop_fills()) == 2
    _assert_journal_and_wallet_reconcile(desk)


def test_a_rebuys_stop_that_fires_when_the_forming_bar_closes_gets_its_own_id_and_reaches_the_journal(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first stop fills on the forming bar; the new stop fills on that same bar once it closes lower."""
    desk = _EthDesk(home, monkeypatch, bars=10)
    desk.arm()
    desk.rows[3] = ("100", "101", "99.5", "100", "200")  # buy on bar 3; stop 95.00
    desk.rows[4] = ("100", "101", "96", "100", "100")
    desk.rows[5] = ("97", "97.5", "96", "97", "200")  # entry signal again on bar 5; its stop would be 92.15
    desk.rows[6] = ("97", "97.5", "94", "96", "100")  # half way: under the first stop, above the next
    for closed in range(5):
        desk.tick(closed)

    desk.tick(5, forming=6)

    stops = desk.stop_fills()
    assert [f["id"] for f in stops] == [f"stop-ETH-USD-{_bar(6)}"], stops
    assert Decimal(desk.wallet()["balances"]["ETH"]) > 0  # bought again; its stop still rests

    desk.rows[6] = ("97", "97.5", "85", "88", "100")  # bar 6 closes far lower
    for closed in range(6, 9):
        desk.tick(closed)

    stops = desk.stop_fills()
    assert [f["id"] for f in stops] == [f"stop-ETH-USD-{_bar(6)}", f"stop-ETH-USD-{_bar(6)}-2"], stops
    assert len({f["order_coid"] for f in stops}) == 2
    assert Decimal(desk.wallet()["balances"]["ETH"]) == 0
    _assert_journal_and_wallet_reconcile(desk)


def test_two_desks_ticking_the_same_bars_write_the_same_wallet_and_stop_ids(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The suffix comes only from the wallet's own fills, so replaying the ticks names the fills the same way."""
    wallets = []
    journaled = []
    for name in ("first", "second"):
        home = tmp_path / name
        home.mkdir()
        monkeypatch.setenv("KRELLBOT_HOME", str(home))
        desk = _EthDesk(home, monkeypatch, bars=10)
        desk.arm()
        desk.rows[3] = ("100", "101", "99.5", "100", "200")
        desk.rows[5] = ("100", "101", "99.5", "100", "200")
        desk.rows[6] = ("100", "101", "90", "100", "100")
        for closed in range(5):
            desk.tick(closed)
        desk.tick(5, forming=6)
        desk.tick(6)
        wallets.append((home / "run" / "paper-coinbase.json").read_bytes())
        journaled.append(desk.journaled_stops())

    assert wallets[0] == wallets[1]
    assert journaled[0] == journaled[1]
    assert sorted(journaled[0][0]) == [f"stop-ETH-USD-{_bar(6)}", f"stop-ETH-USD-{_bar(6)}-2"]


def test_a_lone_stop_on_a_pair_and_bar_keeps_the_bar_named_id(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A pair and bar stopped once keeps ``stop-<pair>-<bar_ts>``, with no suffix: existing ids never change."""
    desk = _EthDesk(home, monkeypatch, bars=10)
    desk.arm()
    desk.rows[3] = ("100", "101", "99.5", "100", "200")  # buy on bar 3
    desk.rows[5] = ("100", "101", "90", "100", "100")  # bar 5 falls through the stop; no entry signal
    for closed in range(7):
        desk.tick(closed)

    stops = desk.stop_fills()
    assert [f["id"] for f in stops] == [f"stop-ETH-USD-{_bar(5)}"], stops
    assert set(stops[0]) == {
        "id",
        "coid",
        "pair",
        "side",
        "qty",
        "price",
        "ts_ms",
        "kind",
        "order_coid",
        "fee",
        "stop_price",
        "fee_asset",
    }
    _assert_journal_and_wallet_reconcile(desk)


class _Candle:
    def __init__(self, ts_ms: int, low: str) -> None:
        self.ts_ms, self.open, self.high, self.low, self.close, self.volume = ts_ms, "100", "101", low, "100", "1"


def test_a_third_stop_on_one_pair_and_bar_takes_the_next_free_suffix(tmp_path: Path) -> None:
    """The venue counts what the wallet already holds: ``-2`` then ``-3``, never a repeat."""
    forming = [_Candle(_bar(0), "99.5"), _Candle(_bar(1), "50")]
    now = (_bar(1) + HOUR_MS // 2) / 1000
    rules = PairRules(ordermin=Decimal("0.0001"), costmin=Decimal(1), lot_decimals=5, price_decimals=2)
    venue = PaperVenue(
        "coinbase",
        rules_provider=lambda _pair: rules,
        candle_reader=lambda _venue, _pair: forming,
        home=tmp_path,
        starting_cash=Decimal(10_000),
        clock=lambda: now,
        timeframe_for_pair=lambda _pair: "1h",
    )
    for n in range(3):
        venue.place_entry_with_stop(f"entry-{n}", Decimal(1), Decimal(95), pair="ETH-USD")
        venue.snapshot()  # the forming bar's low is under the stop: it fills

    stops = [(f.id, f.order_coid) for f in venue.snapshot().recent_fills if f.coid.startswith("stop-")]
    base = f"stop-ETH-USD-{_bar(1)}"
    assert stops == [(base, "entry-0"), (f"{base}-2", "entry-1"), (f"{base}-3", "entry-2")]
    assert venue.balances()["ETH"] == 0


def test_a_double_stop_on_a_later_bar_takes_the_lowest_free_suffix_for_that_bar(tmp_path: Path) -> None:
    """An earlier bar's stop fill does not count toward a later bar's suffix: that bar's second fill is ``-2``."""
    clock = {"now": (_bar(1) + HOUR_MS // 2) / 1000}
    feed = {"candles": [_Candle(_bar(0), "99.5"), _Candle(_bar(1), "50")]}
    rules = PairRules(ordermin=Decimal("0.0001"), costmin=Decimal(1), lot_decimals=5, price_decimals=2)
    venue = PaperVenue(
        "coinbase",
        rules_provider=lambda _pair: rules,
        candle_reader=lambda _venue, _pair: feed["candles"],
        home=tmp_path,
        starting_cash=Decimal(10_000),
        clock=lambda: clock["now"],
        timeframe_for_pair=lambda _pair: "1h",
    )
    venue.place_entry_with_stop("entry-0", Decimal(1), Decimal(95), pair="ETH-USD")
    venue.snapshot()  # forming bar 1 fills it

    clock["now"] = (_bar(2) + HOUR_MS // 2) / 1000
    feed["candles"] = [*feed["candles"], _Candle(_bar(2), "50")]
    for n in (1, 2):
        venue.place_entry_with_stop(f"entry-{n}", Decimal(1), Decimal(95), pair="ETH-USD")
        venue.snapshot()  # forming bar 2 fills it

    stops = [(f.id, f.order_coid) for f in venue.snapshot().recent_fills if f.coid.startswith("stop-")]
    assert stops == [
        (f"stop-ETH-USD-{_bar(1)}", "entry-0"),
        (f"stop-ETH-USD-{_bar(2)}", "entry-1"),
        (f"stop-ETH-USD-{_bar(2)}-2", "entry-2"),
    ]


def test_the_replay_comparison_reads_the_bar_of_a_suffixed_stop_fill_id() -> None:
    """M31.8 reads the trigger bar from the fill id; a second or third stop on that bar names the same bar."""
    first, second, third = (f"stop-ETH-USD-{_bar(6)}{suffix}" for suffix in ("", "-2", "-3"))
    stops = {
        first: {"price": "94.52", "qty": "4.0", "stop_price": "95.00"},
        second: {"price": "94.52", "qty": "3.9", "stop_price": "95.04"},
        third: {"price": "94.50", "qty": "3.8", "stop_price": "95.06"},
    }
    out = _paper_stops({"stop_fill_ids": [first, second, third]}, Decimal("11.7"), "ETH-USD", stops)
    assert [(s["trigger_bar_ts"], s["qty"]) for s in out] == [(_bar(6), "4.0"), (_bar(6), "3.9"), (_bar(6), "3.8")]
