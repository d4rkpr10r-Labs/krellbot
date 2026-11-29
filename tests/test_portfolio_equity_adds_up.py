"""Portfolio equity adds up: one total per currency, counted from each run's starting cash.

Portfolio history's equity is what the paper wallets hold, cash plus each
held coin marked at its pair's last fill. The contract pinned here:

  1. Each run counts from its starting cash at its arm time. Before its first
     fill it is worth its starting cash, never 0, so three runs of 1,000
     armed before the first fill open at 3,000.
  2. Totals are kept per quote currency: ``equity_by_quote`` holds one series
     per currency (``{"USD": [...], "USDT": [...]}``), and ``equity`` stays
     only while exactly one currency exists. USD and USDT are never added.
  3. A losing day never shows a total above the starting cash plus the gains
     the runs have realized so far. Each point is the sum of every run's
     wallet at that moment.
  4. Stopping a run leaves every earlier point unchanged. After its stop the
     run contributes its last known equity, flat.

The runs are J10's strategies on J10's fixture candles (an SMA cross on BTC,
a range breakout on ETH and a DCA on SOL), armed through ``PaperService`` and
ticked offline by the CLI's own tick on a fake clock, one wallet per venue.
The expected totals are rebuilt here from the wallets' own fills, which
record the fee each one charged. No exchange, key or network is touched, and
the numbers are fixture data, not market performance.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

import pytest

from krellbot.application.paper import PaperService, project_portfolio_history
from tests.test_ns06_api import TEST_PORT, _bootstrap_and_get_csrf, _build_app, asgi_call

pytestmark = pytest.mark.usefixtures("fresh_keyring")

FIXTURES = Path(__file__).parent / "fixtures" / "candles"
DAY_OPEN = 1_772_409_600  # 2026-03-02T00:00:00Z, the J10 fixtures' first bar
HOUR = 3_600
BARS = 24
START = Decimal(1000)


@dataclass(frozen=True)
class Run:
    venue: str
    pair: str
    base: str
    quote: str
    pack_id: str
    fixture: str
    cap: int
    body: dict = field(compare=False)


def _btc_sma_cross(venue: str, pair: str, quote: str, cap: int) -> Run:
    body = {
        "indicators": {
            "fast": {"fn": "sma", "src": "close", "len": 2},
            "slow": {"fn": "sma", "src": "close", "len": 4},
        },
        "entry": ["fast", "crosses_above", "slow"],
        "exit": ["fast", "crosses_below", "slow"],
        "risk": {"max_account_pct": cap, "stop": {"type": "pct", "pct": 4}},
    }
    return Run(
        venue,
        pair,
        "BTC",
        quote,
        f"j10-btc-sma-cross-{venue}",
        "j10_binance_BTCUSDT_1h_rally_crash_chop_synthetic.csv",
        cap,
        body,
    )


BTC = _btc_sma_cross("binance", "BTCUSDT", "USDT", 33)
ETH = Run(
    "coinbase",
    "ETH-USD",
    "ETH",
    "USD",
    "j10-eth-breakout",
    "j10_coinbase_ETH-USD_1h_rally_crash_chop_synthetic.csv",
    33,
    {
        "indicators": {"top": {"fn": "sma", "src": "high", "len": 4}, "floor": {"fn": "sma", "src": "low", "len": 4}},
        "entry": {"all": [["close", ">", "top"], ["volume", ">", 150]]},
        "exit": {"any": [["close", "<", "floor"], ["volume", "<=", 150]]},
        "risk": {"max_account_pct": 33, "stop": {"type": "atr", "len": 4, "mult": 2}},
    },
)
SOL = Run(
    "kraken",
    "SOLUSD",
    "SOL",
    "USD",
    "mode-dca",
    "j10_kraken_SOLUSD_1h_rally_crash_chop_synthetic.csv",
    34,
    {
        "indicators": {"anchor": {"fn": "sma", "src": "close", "len": 2}},
        "entry": {"all": [["close", ">", 0], ["anchor", ">", 0]]},
        "exit": ["close", "<=", 0],
        "risk": {"max_account_pct": 34, "stop": {"type": "pct", "pct": 8}},
        "mode": {"kind": "dca"},
    },
)
J10_DAY = [BTC, ETH, SOL]
# Three USDT wallets, each its own venue, trading J10's BTC day.
USDT_TRIO = [
    BTC,
    _btc_sma_cross("gate", "BTC-USDT", "USDT", 33),
    _btc_sma_cross("okx", "BTC-USDT", "USDT", 34),
]


def _no_fetch(*_args, **_kwargs):
    raise AssertionError("an offline tick never fetches")


class Desk:
    """Arms runs and ticks their venues bar by bar, offline, on a fake clock a few seconds apart."""

    def __init__(self, home: Path, monkeypatch: pytest.MonkeyPatch, runs: list[Run]) -> None:
        self.home = home
        self.now = DAY_OPEN - 600
        # One clock for arming, the journal and every fill the paper venue writes.
        monkeypatch.setattr("krellbot.run._now_seconds", lambda: self.now)
        self.service = PaperService(home=home, clock=lambda: self.now)
        self._seed_rules()
        self.armed_ms: dict[Run, int] = {}
        for run in runs:
            self.arm(run)

    def _seed_rules(self) -> None:
        """A labeled fixture instrument snapshot for every pair these tests trade, as the offline tick reads it."""
        records: dict[str, dict] = {}
        for run in [*J10_DAY, *USDT_TRIO]:
            records.setdefault(run.venue, {})[run.pair] = {
                "schema_version": "1",
                "venue": run.venue,
                "canonical_pair": run.pair,
                "venue_symbol": run.pair,
                "base_asset": run.base,
                "quote_asset": run.quote,
                "min_quantity": "0.00001",
                "min_notional": "1",
                "quantity_increment": "0.00001",
                "price_increment": "0.01",
                "source": {
                    "endpoint": "fixture://portfolio-equity-adds-up",
                    "retrieved_at": "2026-03-02T00:00:00Z",
                    "source_version": "portfolio-equity-adds-up-fixture",
                    "payload_sha256": "0" * 64,
                },
                "usable_until": "2099-01-01T00:00:00Z",
            }
        path = self.home / "run" / "instrument-rules.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"schema_version": "1", "records": records}), encoding="utf-8")

    def arm(self, run: Run) -> None:
        self.now += 1
        packs = self.home / "packs"
        packs.mkdir(parents=True, exist_ok=True)
        body = {
            "schema_version": 1,
            "id": run.pack_id,
            "version": "1.0.0",
            "label": run.pack_id,
            "author": "portfolio equity tests",
            "origin": "A copy of J10's strategy, on J10's fixture day.",
            "timeframe": "1h",
            **run.body,
            "markets": [{"venue": run.venue, "pair": run.pair}],
        }
        path = packs / f"{run.pack_id}.json"
        path.write_text(json.dumps(body), encoding="utf-8")
        result = self.service.arm(
            path, venue=run.venue, mode="paper", paper_balance=START, correlation_id=f"arm-{run.pack_id}"
        )
        assert result.ok, (result.code, result.message)
        self.armed_ms[run] = int(self.now) * 1000

    def tick(self, bar: int, runs: list[Run]) -> None:
        """Each run's venue reads its day up to ``bar`` (inclusive), the way the hourly tick does."""
        from krellbot.cli import cmd_tick

        for offset, run in enumerate(runs):
            self.now = DAY_OPEN + (bar + 1) * HOUR + 30 + 10 * offset
            header, *rows = (FIXTURES / run.fixture).read_text(encoding="utf-8").strip().split("\n")
            csv = self.home / "data" / f"{run.venue}-{bar:02d}.csv"
            csv.parent.mkdir(exist_ok=True)
            csv.write_text("\n".join([header, *rows[: bar + 1]]) + "\n", encoding="utf-8")
            code = cmd_tick(["--venue", run.venue, "--offline-candles", str(csv)], fetch=_no_fetch, transport=object())
            assert code == 0, (run.venue, bar)

    def stop(self, run: Run) -> None:
        self.now += 5
        result = self.service.disarm(venue=run.venue, pair=run.pair, correlation_id=f"stop-{run.pack_id}")
        assert result.ok, (result.code, result.message)

    def fills(self, run: Run) -> list[dict]:
        state = json.loads((self.home / "run" / f"paper-{run.venue}.json").read_text(encoding="utf-8"))
        return [f for f in state["recent_fills"] if f["pair"] == run.pair]


@dataclass(frozen=True)
class Moment:
    """One run's wallet after one of its fills: equity marked at the fill price, and gains realized so far."""

    ts_ms: int
    equity: Decimal
    realized: Decimal


def _moments(fills: list[dict]) -> list[Moment]:
    """Replay one run's own wallet fills, each with the fee the venue recorded when it filled."""
    cash, qty, realized = START, Decimal(0), Decimal(0)
    out: list[Moment] = []
    for fill in sorted(fills, key=lambda f: f["ts_ms"]):
        notional = Decimal(fill["qty"]) * Decimal(fill["price"])
        fee = Decimal(fill["fee"])  # every fill records its fee (M39.29)
        if fill["side"] == "buy":
            cash, qty = cash - notional - fee, qty + Decimal(fill["qty"])
        else:
            cash, qty = cash + notional - fee, qty - Decimal(fill["qty"])
        if qty == 0:
            realized = cash - START
        out.append(Moment(int(fill["ts_ms"]), cash + qty * Decimal(fill["price"]), realized))
    return out


def _at(moments: list[Moment], ts_ms: int) -> Moment:
    """The run's wallet as of ``ts_ms``: its last fill at or before it, else its starting cash."""
    seen = [m for m in moments if m.ts_ms <= ts_ms]
    return seen[-1] if seen else Moment(ts_ms, START, Decimal(0))


def _first_fill_ms(runs: list[list[Moment]]) -> int:
    return min(m[0].ts_ms for m in runs if m)


def _series(body: dict, quote: str) -> list[tuple[int, Decimal]]:
    return [(p["ts_ms"], Decimal(p["value"])) for p in body["equity_by_quote"][quote]]


def _last_at_each_time(series: list[tuple[int, Decimal]]) -> list[tuple[int, Decimal]]:
    """The last point at each timestamp: a tick that fills twice at once ends where its second fill leaves it."""
    return [p for i, p in enumerate(series) if i + 1 == len(series) or series[i + 1][0] != p[0]]


# ---- 1: each run counts from its starting cash -----------------------------------


def test_three_runs_of_1000_start_at_3000(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    desk = Desk(home, monkeypatch, USDT_TRIO)
    for bar in range(BARS):
        desk.tick(bar, USDT_TRIO)

    body = project_portfolio_history(home)
    moments = [_moments(desk.fills(run)) for run in USDT_TRIO]
    assert all(len(m) >= 4 for m in moments), [len(m) for m in moments]
    # Armed before any fill, each run counts its 1,000: the total opens at 3,000, just before the first fill.
    assert body["equity"][0] == {"ts_ms": _first_fill_ms(moments), "value": "3000"}
    # One currency, so the single series stays and is that currency's.
    assert set(body["equity_by_quote"]) == {"USDT"}
    assert body["equity_by_quote"]["USDT"] == body["equity"]

    # Every later point is the three wallets at that moment, each from its own 1,000 until its first fill.
    points = _series(body, "USDT")
    assert len(points) == 1 + sum(len(m) for m in moments)
    for ts_ms, total in _last_at_each_time(points[1:]):
        assert total == sum(_at(m, ts_ms).equity for m in moments), ts_ms


def test_a_run_armed_later_counts_from_its_arm_time(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    desk = Desk(home, monkeypatch, [SOL])
    for bar in range(3):
        desk.tick(bar, [SOL])
    desk.arm(ETH)
    for bar in range(3, BARS):
        desk.tick(bar, [SOL, ETH])

    points = _series(project_portfolio_history(home), "USD")
    eth_armed = desk.armed_ms[ETH]
    sol, eth = _moments(desk.fills(SOL)), _moments(desk.fills(ETH))
    assert eth and sol[0].ts_ms < eth_armed < eth[0].ts_ms
    assert points[0] == (sol[0].ts_ms, START)
    # Before ETH was armed, only SOL's wallet counts; from its arm time ETH adds its 1,000.
    assert (eth_armed, _at(sol, eth_armed).equity + START) in points
    for ts_ms, total in _last_at_each_time(points[1:]):
        expected = _at(sol, ts_ms).equity + (_at(eth, ts_ms).equity if ts_ms >= eth_armed else 0)
        assert total == expected, ts_ms


# ---- 2: one total per currency -----------------------------------------------------


def test_usd_and_usdt_are_kept_apart(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    desk = Desk(home, monkeypatch, J10_DAY)
    for bar in range(BARS):
        desk.tick(bar, J10_DAY)

    app = _build_app(home)
    _bootstrap_and_get_csrf(app, "boot-test-token")
    session = next(iter(app.state.krellbot.sessions))
    status, _headers, raw, _cookies = asgi_call(
        app,
        method="GET",
        path="/api/v1/portfolio/history",
        headers=[
            ("Host", f"127.0.0.1:{TEST_PORT}"),
            ("Origin", f"http://127.0.0.1:{TEST_PORT}"),
            ("Cookie", f"krellbot_session={session}"),
        ],
    )
    assert status == 200, raw
    body = json.loads(raw)

    # Two currencies: no single "equity" line that would add USDT to USD.
    assert "equity" not in body
    assert set(body["equity_by_quote"]) == {"USD", "USDT"}
    usd, usdt = _series(body, "USD"), _series(body, "USDT")
    btc, eth, sol = (_moments(desk.fills(run)) for run in J10_DAY)
    assert btc and eth and sol
    assert usd[0] == (_first_fill_ms([eth, sol]), 2 * START)
    assert usdt[0] == (_first_fill_ms([btc]), START)
    # Values are exact Decimal strings: the screen rounds, the API does not.
    assert usdt[-1][1] == btc[-1].equity
    assert usd[-1][1] == eth[-1].equity + sol[-1].equity
    assert len(usd) == 1 + len(eth) + len(sol) and len(usdt) == 1 + len(btc)


# ---- 3: a losing day ----------------------------------------------------------------


def test_a_losing_day_never_shows_a_total_above_starting_cash_plus_realized_gains(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    desk = Desk(home, monkeypatch, J10_DAY)
    for bar in range(BARS):
        desk.tick(bar, J10_DAY)

    body = project_portfolio_history(home)
    for quote, runs in (("USD", [ETH, SOL]), ("USDT", [BTC])):
        moments = [_moments(desk.fills(run)) for run in runs]
        opening = START * len(runs)
        points = _series(body, quote)
        assert points[0][1] == opening, quote
        for ts_ms, total in points:
            realized = sum(_at(m, ts_ms).realized for m in moments)
            assert total <= opening + realized, (quote, ts_ms, total, realized)
    # Fixture data: the USD runs lose on this day, and the line ends below where it opened.
    assert _series(body, "USD")[-1][1] < 2 * START


# ---- 4: a stopped run's past stays ---------------------------------------------------


def test_stopping_a_run_leaves_earlier_points_unchanged(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    runs = [ETH, SOL]  # both USD, so they share one total
    desk = Desk(home, monkeypatch, runs)
    for bar in range(12):
        desk.tick(bar, runs)
    before = project_portfolio_history(home)
    assert len(before["equity"]) > 4
    assert desk.fills(ETH) and desk.fills(SOL)

    desk.stop(ETH)
    after_stop = project_portfolio_history(home)
    assert after_stop["equity"] == before["equity"]
    assert after_stop["equity_by_quote"] == {"USD": before["equity"]}

    for bar in range(12, BARS):
        desk.tick(bar, [SOL])
    later = project_portfolio_history(home)["equity"]
    assert later[: len(before["equity"])] == before["equity"]

    # After its stop, ETH counts its last known equity, flat: every later point is SOL's wallet plus that.
    eth_last = _moments(desk.fills(ETH))[-1].equity
    sol = _moments(desk.fills(SOL))
    new_points = [(p["ts_ms"], Decimal(p["value"])) for p in later[len(before["equity"]) :]]
    assert new_points, "SOL kept trading after ETH stopped"
    for ts_ms, total in _last_at_each_time(new_points):
        assert total == _at(sol, ts_ms).equity + eth_last, ts_ms
