"""What a stopped paper run leaves behind, read from its paper wallet.

Stop paper run disarms a strategy and leaves its open position and resting
stop in the paper wallet, unmanaged, as the stop note says. Paper status,
Paper runs and Portfolio show what was left, so "closed" no longer reads as
if the position was sold.

The contract pinned here:

  1. A stopped paper run that still holds its strategy-owned position reports
     ``left_in_place``: the asset, the quantity and the resting stop, as the
     wallet's exact Decimal strings. The stop is the run's own: the one
     resting under one of its journaled order coids. With none, ``stop`` is
     null. With nothing left, ``left_in_place`` is null.
  2. The quantity is what the strategy owns (its last tick that counted it,
     bounded by the wallet), never the wallet's whole balance: external
     inventory of the same asset is not counted. A later feed-failure tick
     carries no quantity and does not hide it. A stop of the run's own that
     fires after that tick is taken off what is left; one that filled before
     it is already in its count.
  3. A live run is never read or shown: its paper wallet is not opened, and
     live ticks under the same run never count.
  4. A run that is still armed, or a market armed again by another
     strategy, is managed, so it reports no leftover.
  5. Portfolio's deployment rows carry ``left_in_place``.
     ``GET /api/v1/paper/left-in-place`` lists every stopped run with
     something left, behind ``_gate_get``. Paper history keeps its closed
     shape: no quantity or stop on its wire.
  6. Reading writes nothing.

The engine-path test arms, ticks and stops a real paper run over J10's ETH
fixture candles under an isolated home. No exchange, key or network is
touched, and the numbers are fixture data, not market performance.
"""

from __future__ import annotations

import hashlib
import json
from decimal import Decimal
from pathlib import Path

import pytest

from krellbot.application import paper as paper_app
from krellbot.application.paper import PaperService, project_left_in_place, project_portfolio_history
from tests.test_ns06_api import TEST_PORT, _bootstrap_and_get_csrf, _build_app, asgi_call

pytestmark = pytest.mark.usefixtures("fresh_keyring")

ROUTE = "/api/v1/paper/left-in-place"
J10_ETH_CANDLES = (
    Path(__file__).parent / "fixtures" / "candles" / "j10_coinbase_ETH-USD_1h_rally_crash_chop_synthetic.csv"
)
ETH_BREAKOUT = {
    "schema_version": 1,
    "id": "j10-eth-breakout",
    "version": "1.0.0",
    "label": "ETH range breakout",
    "author": "stopped-run leftovers tests",
    "timeframe": "1h",
    "indicators": {"top": {"fn": "sma", "src": "high", "len": 4}, "floor": {"fn": "sma", "src": "low", "len": 4}},
    "entry": {"all": [["close", ">", "top"], ["volume", ">", 150]]},
    "exit": {"any": [["close", "<", "floor"], ["volume", "<=", 150]]},
    "risk": {"max_account_pct": 33, "stop": {"type": "atr", "len": 4, "mult": 2}},
    "markets": [{"venue": "coinbase", "pair": "ETH-USD"}],
}
TICK_TS = 1_772_470_800


# ---- fixtures: a session, instrument rules, a journal and a wallet ------------


def _session(app, token: str = "boot-test-token") -> str:
    _bootstrap_and_get_csrf(app, token)
    return next(iter(app.state.krellbot.sessions))


def _get(app, path: str, *, session: str | None, origin: str = f"http://127.0.0.1:{TEST_PORT}") -> tuple[int, dict]:
    headers = [("Host", f"127.0.0.1:{TEST_PORT}"), ("Origin", origin)]
    if session is not None:
        headers.append(("Cookie", f"krellbot_session={session}"))
    status, flat, raw, _cookies = asgi_call(app, method="GET", path=path, headers=headers)
    if status == 200:
        assert [v for k, v in flat if k.lower() == "cache-control"] == ["no-store"]
    return status, json.loads(raw)


def _left(home: Path) -> list[dict]:
    app = _build_app(home)
    status, body = _get(app, ROUTE, session=_session(app))
    assert status == 200, body
    assert set(body) == {"schema_version", "mode", "runs"}
    assert (body["schema_version"], body["mode"]) == ("1", "paper")
    return body["runs"]


def _portfolio_row(home: Path, pack_id: str, pair: str = "ETH-USD") -> dict:
    (row,) = [r for r in project_portfolio_history(home)["deployments"] if (r["pack_id"], r["pair"]) == (pack_id, pair)]
    return row


def _seed_rules(home: Path, venue: str, pair: str, base: str, quote: str) -> None:
    """A labeled fixture instrument snapshot, as the engine reads it offline."""

    path = home / "run" / "instrument-rules.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    body = {"schema_version": "1", "records": {}}
    body["records"].setdefault(venue, {})[pair] = {
        "schema_version": "1",
        "venue": venue,
        "canonical_pair": pair,
        "venue_symbol": pair,
        "base_asset": base,
        "quote_asset": quote,
        "min_quantity": "0.00001",
        "min_notional": "1",
        "quantity_increment": "0.00001",
        "price_increment": "0.01",
        "source": {
            "endpoint": "fixture://stopped-run-leftovers",
            "retrieved_at": "2026-03-02T00:00:00Z",
            "source_version": "stopped-run-leftovers-fixture",
            "payload_sha256": "0" * 64,
        },
        "usable_until": "2099-01-01T00:00:00Z",
    }
    path.write_text(json.dumps(body), encoding="utf-8")


def _tick(*, pack: str, owned: str, mode: str = "paper", ts: int = TICK_TS, **detail: object) -> dict:
    return {
        "ts": ts,
        "kind": "tick",
        "venue": "coinbase",
        "pack": pack,
        "bar_ts": 0,
        "detail": {"pair": "ETH-USD", "mode": mode, "owned_qty_after": owned, **detail},
    }


def _feed_failure_tick(*, pack: str, reason: str, ts: int) -> dict:
    """The tick ``cli._record_fetch_error`` writes when a candle fetch fails: no engine step, no quantity."""

    detail = {"reason": reason, "mode": "paper", "exception": "URLError", "pair": "ETH-USD"}
    return {"ts": ts, "kind": "tick", "venue": "coinbase", "pack": pack, "bar_ts": 0, "detail": detail}


def _seed_journal(home: Path, *records: dict) -> None:
    journal = home / "journal"
    journal.mkdir(parents=True, exist_ok=True)
    (journal / "2026-03.jsonl").write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")


def _seed_wallet(
    home: Path,
    *,
    eth: str,
    stops: list[str],
    fills: list[dict] | None = None,
    orders: list[tuple[str, str]] = (),
) -> None:
    """A coinbase wallet. ``stops`` rest under the bar-17 entry's coid; ``orders`` are ``(coid, stop)`` pairs."""

    run = home / "run"
    run.mkdir(parents=True, exist_ok=True)
    resting = [("entry-eth-17", s) for s in stops] + list(orders)
    body = {
        "venue": "coinbase",
        "balances": {"USD": "671.4250331", "ETH": eth},
        "open_orders": [
            {"coid": coid, "pair": "ETH-USD", "side": "sell", "qty": "0.1", "stop_price": stop, "ts_ms": 1}
            for coid, stop in resting
        ],
        "recent_fills": fills or [],
    }
    (run / "paper-coinbase.json").write_text(json.dumps(body), encoding="utf-8")


def _stopped_eth(home: Path, *, eth: str = "0.16856", stops: tuple[str, ...] = ("1634.10",), **wallet: object) -> None:
    """ETH bought 0.16856 with a resting stop, then its run was stopped (no armed record)."""

    _seed_journal(
        home,
        _tick(pack="eth-run", owned="0", ts=TICK_TS - 3600),
        _tick(pack="eth-run", owned="0.16856", entry_qty="0.16856", entry_coid="entry-eth-17"),
    )
    _seed_wallet(home, eth=eth, stops=list(stops), **wallet)


def _tree(home: Path) -> dict[str, str]:
    return {
        str(p.relative_to(home)): hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else "dir"
        for p in sorted(home.rglob("*"))
    }


# ---- 1: a real run, armed, ticked and stopped ----------------------------------


def _no_fetch(*_args, **_kwargs):
    raise AssertionError("an offline tick never fetches")


def _engine_tick(home: Path, header: str, rows: list[str]) -> dict:
    """One engine tick over ``rows``, as the hourly tick reads the day so far; returns the wallet."""

    from krellbot.cli import cmd_tick

    csv = home / "data" / f"eth-{len(rows):02d}.csv"
    csv.parent.mkdir(exist_ok=True)
    csv.write_text("\n".join([header, *rows]) + "\n", encoding="utf-8")
    assert cmd_tick(["--venue", "coinbase", "--offline-candles", str(csv)], fetch=_no_fetch, transport=object()) == 0
    return json.loads((home / "run" / "paper-coinbase.json").read_text(encoding="utf-8"))


def test_a_stopped_run_reports_the_position_and_stop_it_left_exactly(home: Path) -> None:
    _seed_rules(home, "coinbase", "ETH-USD", "ETH", "USD")
    pack_path = home / "eth-breakout.json"
    pack_path.write_text(json.dumps(ETH_BREAKOUT), encoding="utf-8")
    service = PaperService(home=home)
    armed = service.arm(pack_path, venue="coinbase", mode="paper", paper_balance=Decimal(1000), correlation_id="left")
    assert armed.ok, (armed.code, armed.message)
    header, *rows = J10_ETH_CANDLES.read_text(encoding="utf-8").strip().split("\n")

    # The day to bar 17: a buy on the rally, the stop fires in the crash, and the breakout buys again.
    for bars in range(1, 19):
        wallet = _engine_tick(home, header, rows[:bars])
    (stop,) = [o["stop_price"] for o in wallet["open_orders"] if o.get("pair") == "ETH-USD" and o.get("stop_price")]
    held = wallet["balances"]["ETH"]
    # Fixture data, as J10 saw it.
    assert (held, stop) == ("0.16856", "1634.10")

    # While the run is armed, it manages its position: nothing is "left".
    assert _left(home) == []
    assert _portfolio_row(home, "j10-eth-breakout")["left_in_place"] is None

    stopped = service.disarm(venue="coinbase", pair="ETH-USD", correlation_id="stop")
    assert stopped.ok, (stopped.code, stopped.message)

    left = {"asset": "ETH", "qty": "0.16856", "stop": "1634.10"}
    assert _left(home) == [
        {"venue": "coinbase", "pair": "ETH-USD", "pack_id": "j10-eth-breakout", "left_in_place": left}
    ]
    row = _portfolio_row(home, "j10-eth-breakout")
    assert (row["status"], row["left_in_place"]) == ("closed", left)


# ---- 1: no stop, nothing left ---------------------------------------------------


def test_a_stopped_run_with_a_position_but_no_resting_stop_reports_stop_null(home: Path) -> None:
    _stopped_eth(home, stops=())

    left = {"asset": "ETH", "qty": "0.16856", "stop": None}
    assert project_left_in_place(home) == [
        {"venue": "coinbase", "pair": "ETH-USD", "pack_id": "eth-run", "left_in_place": left}
    ]
    assert _portfolio_row(home, "eth-run")["left_in_place"] == left


@pytest.mark.parametrize("why", ["sold_before_the_stop", "wallet_holds_none"])
def test_a_stopped_run_with_nothing_left_reports_null(home: Path, why: str) -> None:
    if why == "sold_before_the_stop":
        _seed_journal(
            home, _tick(pack="eth-run", owned="0.16856"), _tick(pack="eth-run", owned="0", exit_qty="0.16856")
        )
        _seed_wallet(home, eth="0", stops=[])
    else:
        _stopped_eth(home, eth="0", stops=())

    assert project_left_in_place(home) == []
    assert _left(home) == []
    assert _portfolio_row(home, "eth-run")["left_in_place"] is None


@pytest.mark.parametrize("reason", ["fetch_error", "check_incomplete"])
def test_a_feed_failure_tick_after_the_last_tick_still_reports_what_was_left(home: Path, reason: str) -> None:
    # A failed candle fetch writes a tick with no quantity (``check_incomplete`` for the venue's other pairs). It ran
    # no engine step, so the last tick that counted the position still says what is held.
    _stopped_eth(home)
    journal = home / "journal" / "2026-03.jsonl"
    with journal.open("a", encoding="utf-8") as out:
        out.write(json.dumps(_feed_failure_tick(pack="eth-run", reason=reason, ts=TICK_TS + 3600)) + "\n")

    left = {"asset": "ETH", "qty": "0.16856", "stop": "1634.10"}
    assert project_left_in_place(home) == [
        {"venue": "coinbase", "pair": "ETH-USD", "pack_id": "eth-run", "left_in_place": left}
    ]
    assert _portfolio_row(home, "eth-run")["left_in_place"] == left


# ---- 1: the stop is the run's own -----------------------------------------------


def test_two_stopped_runs_on_one_pair_each_show_their_own_stop(home: Path) -> None:
    # Run A bought 0.1 under coid-a and rests a stop at 1500.00; run B later bought 0.2 under coid-b, stop 1700.00.
    # Both were stopped. B's stop rests first in the wallet, so neither "first" nor "last" stop is right for both.
    _seed_journal(
        home,
        _tick(pack="run-a", owned="0.1", entry_qty="0.1", entry_coid="coid-a"),
        _tick(pack="run-b", owned="0.2", entry_qty="0.2", entry_coid="coid-b", ts=TICK_TS + 3600),
    )
    _seed_wallet(home, eth="0.3", stops=[], orders=[("coid-b", "1700.00"), ("coid-a", "1500.00")])

    assert project_left_in_place(home) == [
        {
            "venue": "coinbase",
            "pair": "ETH-USD",
            "pack_id": "run-a",
            "left_in_place": {"asset": "ETH", "qty": "0.1", "stop": "1500.00"},
        },
        {
            "venue": "coinbase",
            "pair": "ETH-USD",
            "pack_id": "run-b",
            "left_in_place": {"asset": "ETH", "qty": "0.2", "stop": "1700.00"},
        },
    ]

    # A stop resting under another order's coid is not this run's: it reports no stop rather than borrow one.
    _seed_wallet(home, eth="0.3", stops=[], orders=[("someone-else", "1600.00")])
    assert [run["left_in_place"]["stop"] for run in project_left_in_place(home)] == [None, None]


# ---- 2: strategy-owned only ------------------------------------------------------


def test_external_inventory_of_the_same_asset_is_not_counted(home: Path) -> None:
    # The wallet holds 0.5 ETH, of which the stopped strategy owns 0.16856.
    _stopped_eth(home, eth="0.50000")

    (run,) = project_left_in_place(home)
    assert run["left_in_place"] == {"asset": "ETH", "qty": "0.16856", "stop": "1634.10"}

    # A strategy that owns nothing reports nothing, whatever else the wallet holds.
    _seed_journal(home, _tick(pack="eth-run", owned="0"))
    assert project_left_in_place(home) == []


def test_a_stop_of_the_run_that_fires_after_it_stopped_is_taken_off_what_is_left(home: Path) -> None:
    fired = {
        "id": "stop-ETH-USD-1",
        "coid": "stop-ETH-USD-1",
        "order_coid": "entry-eth-17",
        "pair": "ETH-USD",
        "side": "sell",
        "qty": "0.16856",
        "price": "1630.11",
        "kind": "stop",
        "ts_ms": (TICK_TS + 3600) * 1000,
    }
    # External ETH stays in the wallet; the run's own stop has sold all it held.
    _stopped_eth(home, eth="0.33144", stops=(), fills=[fired])
    assert project_left_in_place(home) == []

    # A stop fill the journal already accounted (here in the run's last tick, which bought again) is not
    # taken off twice.
    _seed_journal(
        home,
        _tick(pack="eth-run", owned="0.16856", entry_qty="0.16856", entry_coid="entry-eth-17"),
        _tick(pack="eth-run", owned="0.16856", ts=TICK_TS + 3600, stop_fill_ids=["stop-ETH-USD-1"]),
    )
    (run,) = project_left_in_place(home)
    assert run["left_in_place"]["qty"] == "0.16856"


def test_an_own_stop_fill_before_the_last_counted_tick_is_already_in_its_quantity(home: Path) -> None:
    # The run's earlier stop (bar 4's entry) filled before its last tick, and no tick listed it in stop_fill_ids
    # (as when an operator resolved it). That tick's owned_qty_after was computed against the wallet after the
    # fill, so taking the fill off again would count it twice.
    earlier = {
        "id": "stop-ETH-USD-4",
        "coid": "stop-ETH-USD-4",
        "order_coid": "entry-eth-4",
        "pair": "ETH-USD",
        "side": "sell",
        "qty": "0.1",
        "price": "3059.98",
        "kind": "stop",
        "ts_ms": (TICK_TS - 3600) * 1000,
    }
    _seed_journal(
        home,
        _tick(pack="eth-run", owned="0.1", entry_qty="0.1", entry_coid="entry-eth-4", ts=TICK_TS - 7200),
        _tick(pack="eth-run", owned="0.16856", entry_qty="0.16856", entry_coid="entry-eth-17"),
    )
    _seed_wallet(home, eth="0.16856", stops=["1634.10"], fills=[earlier])

    (run,) = project_left_in_place(home)
    assert run["left_in_place"] == {"asset": "ETH", "qty": "0.16856", "stop": "1634.10"}


# ---- 3 and 4: live is never read; managed runs report nothing --------------------


def test_a_live_run_is_never_read_or_shown(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _seed_journal(home, _tick(pack="eth-live", owned="0.16856", mode="live", entry_coid="entry-eth-17"))
    _seed_wallet(home, eth="0.16856", stops=["1634.10"])
    opened: list[str] = []
    real = paper_app._read_paper_wallet
    monkeypatch.setattr(paper_app, "_read_paper_wallet", lambda h, venue: opened.append(venue) or real(h, venue))

    assert project_left_in_place(home) == []
    assert _portfolio_row(home, "eth-live")["left_in_place"] is None
    assert opened == []
    assert _left(home) == []
    assert opened == []


@pytest.mark.parametrize("last", ["paper", "live"])
def test_mixed_paper_and_live_ticks_under_one_run_never_read_or_show_live(
    home: Path, monkeypatch: pytest.MonkeyPatch, last: str
) -> None:
    # One (venue, pack, pair) traded live (0.5 under live-eth-1), then on paper (0.16856 under entry-eth-17), then a
    # feed failure. Only the paper ticks count: never the live quantity or the live order's stop.
    records = [
        _tick(pack="eth-run", owned="0.5", mode="live", entry_qty="0.5", entry_coid="live-eth-1", ts=TICK_TS - 7200),
        _tick(pack="eth-run", owned="0.16856", entry_qty="0.16856", entry_coid="entry-eth-17"),
        _feed_failure_tick(pack="eth-run", reason="fetch_error", ts=TICK_TS + 3600),
    ]
    if last == "live":
        records.append(_tick(pack="eth-run", owned="0.5", mode="live", ts=TICK_TS + 7200))
    _seed_journal(home, *records)
    _seed_wallet(home, eth="0.66856", stops=[], orders=[("live-eth-1", "1500.00"), ("entry-eth-17", "1634.10")])
    opened: list[str] = []
    real = paper_app._read_paper_wallet
    monkeypatch.setattr(paper_app, "_read_paper_wallet", lambda h, venue: opened.append(venue) or real(h, venue))

    if last == "paper":
        (run,) = project_left_in_place(home)
        assert run["left_in_place"] == {"asset": "ETH", "qty": "0.16856", "stop": "1634.10"}
    else:
        # The run's latest tick is live, so its wallet is never opened.
        assert project_left_in_place(home) == []
        assert _portfolio_row(home, "eth-run")["left_in_place"] is None
        assert opened == []


def test_a_market_armed_again_by_another_strategy_shows_no_leftover_for_the_old_run(home: Path) -> None:
    _seed_rules(home, "coinbase", "ETH-USD", "ETH", "USD")
    pack_path = home / "eth-breakout.json"
    pack_path.write_text(json.dumps(ETH_BREAKOUT), encoding="utf-8")
    armed = PaperService(home=home).arm(
        pack_path, venue="coinbase", mode="paper", paper_balance=Decimal(1000), correlation_id="again"
    )
    assert armed.ok, (armed.code, armed.message)
    _stopped_eth(home)

    # The pair is managed again, so the old run's sentence would not be true.
    assert project_left_in_place(home) == []
    assert _portfolio_row(home, "eth-run")["left_in_place"] is None


def test_corrupt_journal_or_wallet_values_never_break_the_read(home: Path) -> None:
    odd = {"id": ["x"], "order_coid": ["entry-eth-17"], "pair": "ETH-USD", "side": "sell", "qty": "1", "ts_ms": 0}
    _seed_journal(
        home,
        _tick(pack="eth-run", owned="0.16856", entry_coid="entry-eth-17", ts=TICK_TS - 3600),
        _tick(pack="eth-run", owned="0.16856", entry_coid=["not", "a", "coid"], stop_fill_ids="stop-1"),
        _tick(pack="eth-other", owned="not a number"),
    )
    _seed_wallet(home, eth="0.16856", stops=["1634.10"], fills=[odd])

    # The unreadable quantity reports nothing; the odd fill and coids are ignored, never guessed at.
    assert project_left_in_place(home) == [
        {
            "venue": "coinbase",
            "pair": "ETH-USD",
            "pack_id": "eth-run",
            "left_in_place": {"asset": "ETH", "qty": "0.16856", "stop": "1634.10"},
        }
    ]

    (home / "run" / "paper-coinbase.json").write_text("{not json", encoding="utf-8")
    assert _left(home) == []


# ---- 5 and 6: the gate, history's closed shape, read-only ----------------------


def test_the_leftovers_read_needs_a_session_and_a_loopback_origin(home: Path) -> None:
    _stopped_eth(home)
    app = _build_app(home)
    session = _session(app)

    assert _get(app, ROUTE, session=None) == (403, {"detail": "session required"})
    assert _get(app, ROUTE, session="invented") == (403, {"detail": "session required"})
    assert _get(app, ROUTE, session=session, origin="http://evil.example") == (403, {"detail": "origin not loopback"})


def test_paper_history_keeps_its_closed_shape_with_no_quantity_or_stop(home: Path) -> None:
    _stopped_eth(home, eth="0.50000")
    app = _build_app(home)

    status, body = _get(app, "/api/v1/paper/history", session=_session(app))

    assert status == 200
    (run,) = body["runs"]
    assert "left_in_place" not in run and run["status"] == "closed"
    raw = json.dumps(body)
    assert "0.16856" not in raw and "1634.10" not in raw


def test_reading_leftovers_writes_nothing(home: Path) -> None:
    _stopped_eth(home)
    app = _build_app(home)
    session = _session(app)
    before = _tree(home)

    for _ in range(3):
        _get(app, ROUTE, session=session)
        _get(app, "/api/v1/portfolio/history", session=session)

    assert _tree(home) == before
