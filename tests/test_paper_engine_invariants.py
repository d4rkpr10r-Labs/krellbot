"""The paper engine keeps its books straight on random price paths.

Fifty seeded paths (``tests/fakes/price_paths.py``: trends, gaps, flash crashes
and flat runs) drive the real paper engine: ``run.tick`` over a ``PaperVenue``
built fresh from its state file each hour, one venue after another, as the
scheduled ``krellbot tick`` does with ``--offline-candles``. Three strategies
run at once, each on its own venue and pair, with different logic: an SMA
cross with a percent stop, a breakout with an ATR stop, and the DCA mode with
a percent stop. The engine only ever raises a resting stop, on bars where the
entry signal holds, so every stop ratchets up; the DCA's entry holds on every
bar. Each arm has a 100% risk cap (``max_account_pct`` 100, the pack schema's
maximum; the operator policy's ``agents.max_risk_cap_pct`` limits only arms
an agent makes, and none is made here) and a 50% daily loss limit, and pays its
venue's taker fee and slippage on every fill. Each wallet also holds external
inventory of the pair's base asset, seeded before the first tick and topped
up once mid-path.

The arms are made with the engine's ``run.arm_pack`` and the limit with
``config.set_daily_loss_limit`` (what ``risk.set_daily_loss_limit`` writes).
``PaperService.arm`` would refuse the second and third 100% arm as
``over_reserved``: its reservation pools paper cash across venues.

After every tick, for every arm:

1. the equity the daily-loss gate reports equals the arm's cash plus its
   marked position, in Decimal, less exactly the fee remainder: the gate prices
   each fee exactly, while the venue charges it rounded down to the price step.
   So the gate is a little conservative, and the gap can pass a cent after a
   few fills;
2. cash never goes negative, no quantity goes below zero, and the wallet's cash
   is exactly its starting cash plus its fills;
3. the strategy owns exactly its own fills, the wallet's base balance is that
   plus the external inventory, which is never sold, and no stop covers more
   than the strategy owns;
4. once a UTC day's loss reaches the limit no buy happens that day, and below
   the limit the gate holds nothing;
5. a resting stop fills on the first bar that trades at or below its trigger,
   at a price no higher than the trigger or that bar's open, and never otherwise.

Every fifth seed is also replayed in a fresh home, as a task of its own (so
usually in another worker, with another hash seed), and its journal must be
byte-identical. A failure names the seed, the tick and the invariant; any
other error in a tick is raised again with the seed and the tick.

Seeds run in worker processes, each in its own homes, and each seed's test
reads its result: one engine tick is milliseconds of disk work on Linux and
far more on Windows. The workers skip ``os.fsync``; durability is not under
test here, and every byte still goes through the engine's own writers. These
are fixture paths, never market data or performance.
"""

from __future__ import annotations

import contextlib
import io
import json
import multiprocessing
import os
import random
from collections import Counter
from collections.abc import Iterator
from concurrent.futures import Future, ProcessPoolExecutor
from dataclasses import dataclass
from decimal import ROUND_DOWN, Decimal
from pathlib import Path

import pytest
from fakes.price_paths import REGIMES, PricePath, price_path

from krellbot import config as kb_config
from krellbot import run
from krellbot.application.paper import base_quote
from krellbot.run import daily_loss
from krellbot.run.reconcile import OwnershipIdentity, project_ownership
from krellbot.venues.base import PairRules
from krellbot.venues.paper import (
    BINANCE_TAKER_BPS,
    COINBASE_TAKER_BPS,
    KRAKEN_TAKER_BPS,
    PaperVenue,
    default_rules,
)

SEEDS = range(50)
REPLAYED = range(0, 50, 5)  # a fixed fifth of the seeds, to keep Windows CI near 90 s
BARS = 36  # hourly, across two UTC days
DAY0 = 1_699_920_000  # 2023-11-14T00:00:00Z
STARTING_CASH = Decimal(10_000)
LOSS_LIMIT_PCT = Decimal(50)
LOSS_LIMIT = STARTING_CASH * LOSS_LIMIT_PCT / 100
RISK_CAP = 100  # the pack schema's maximum max_account_pct
WORKERS = max(1, min(4, os.cpu_count() or 1))


def _pack(pack_id: str, label: str, venue: str, pair: str, *, stop: dict, **logic) -> dict:
    return {
        "schema_version": 1,
        "id": pack_id,
        "version": "1.0.0",
        "label": label,
        "author": "krellbot tests",
        "timeframe": "1h",
        **logic,
        "risk": {"max_account_pct": RISK_CAP, "stop": stop},
        "markets": [{"venue": venue, "pair": pair}],
    }


@dataclass(frozen=True)
class _Market:
    """One arm: its venue and pair, the venue's rules and fee, and the external units it never owns."""

    venue: str
    pair: str
    start: Decimal
    rules: PairRules
    fee_bps: int
    external: Decimal
    pack: dict

    @property
    def base(self) -> str:
        return base_quote(self.pair)[0]

    @property
    def quote(self) -> str:
        return base_quote(self.pair)[1]

    @property
    def step(self) -> Decimal:
        return Decimal(1).scaleb(-self.rules.price_decimals)

    @property
    def identity(self) -> OwnershipIdentity:
        return OwnershipIdentity(pack_id=self.pack["id"], venue=self.venue, pair=self.pair, mode="paper")


MARKETS = (
    _Market(
        "kraken",
        "SUIUSD",
        Decimal("1.6"),
        default_rules("SUIUSD"),
        KRAKEN_TAKER_BPS,
        Decimal(250),
        _pack(
            "stress-sma-cross",
            "SMA cross",
            "kraken",
            "SUIUSD",
            indicators={
                "fast": {"fn": "sma", "src": "close", "len": 2},
                "slow": {"fn": "sma", "src": "close", "len": 4},
            },
            entry=["fast", "crosses_above", "slow"],
            exit=["fast", "crosses_below", "slow"],
            stop={"type": "pct", "pct": 4},
        ),
    ),
    _Market(
        "coinbase",
        "BTC-USD",
        Decimal(37_000),
        PairRules(ordermin=Decimal("0.00000001"), costmin=Decimal(1), lot_decimals=8, price_decimals=2),
        COINBASE_TAKER_BPS,
        Decimal("0.05"),
        _pack(
            "stress-breakout",
            "Range breakout",
            "coinbase",
            "BTC-USD",
            indicators={
                "top": {"fn": "sma", "src": "high", "len": 6},
                "floor": {"fn": "sma", "src": "low", "len": 6},
            },
            entry={"all": [["close", ">", "top"], ["volume", ">", 150]]},
            exit={"any": [["close", "<", "floor"], ["volume", "<=", 150]]},
            stop={"type": "atr", "len": 6, "mult": 2},
        ),
    ),
    _Market(
        "binance",
        "BTCUSDT",
        Decimal(37_000),
        PairRules(ordermin=Decimal("0.00001"), costmin=Decimal(5), lot_decimals=5, price_decimals=2),
        BINANCE_TAKER_BPS,
        Decimal("0.08"),
        _pack(
            "mode-dca",
            "DCA",
            "binance",
            "BTCUSDT",
            origin="Test copy of the built-in DCA mode at a 100% cap. Not live performance.",
            indicators={"anchor": {"fn": "sma", "src": "close", "len": 2}},
            entry={"all": [["close", ">", 0], ["anchor", ">", 0]]},
            exit=["close", "<=", 0],
            stop={"type": "pct", "pct": 8},
            mode={"kind": "dca"},
        ),
    ),
)


def _plan(seed: int) -> tuple[dict[str, PricePath], int]:
    """The seed's price path for each pair, and the tick before which external units arrive again."""
    rng = random.Random(seed)
    paths = {
        m.pair: price_path(
            rng, bars=BARS, start=m.start, price_decimals=m.rules.price_decimals, start_ts_ms=DAY0 * 1000
        )
        for m in MARKETS
    }
    return paths, rng.randint(1, BARS - 1)


class InvariantBroken(AssertionError):
    """An invariant failed: the message names the seed, the tick and the invariant."""


@dataclass(frozen=True)
class _Wallet:
    """A paper venue's state file, parsed into Decimals."""

    balances: dict[str, Decimal]
    fills: list[dict]
    stops: list[dict]

    @classmethod
    def read(cls, home: Path, venue: str) -> _Wallet:
        state = json.loads((home / "run" / f"paper-{venue}.json").read_text(encoding="utf-8"))
        fills = [{**f, "qty": Decimal(str(f["qty"])), "price": Decimal(str(f["price"]))} for f in state["recent_fills"]]
        stops = [
            {**o, "qty": Decimal(str(o["qty"])), "stop_price": Decimal(str(o["stop_price"]))}
            for o in state["open_orders"]
            if o.get("stop_price") is not None
        ]
        return cls({k: Decimal(str(v)) for k, v in state["balances"].items()}, fills, stops)


def _fee(m: _Market, fill: dict) -> tuple[Decimal, Decimal]:
    """A fill's fee at the venue's taker rate, exactly and rounded down to the price step as the venue charges it."""
    exact = fill["qty"] * fill["price"] * Decimal(m.fee_bps) / Decimal(10_000)
    return exact, exact.quantize(m.step, rounding=ROUND_DOWN)


def _cash(m: _Market, fills: list[dict]) -> Decimal:
    """Starting cash plus ``fills``, at the fees the venue charges."""
    cash = STARTING_CASH
    for f in fills:
        notional, fee = f["qty"] * f["price"], _fee(m, f)[1]
        cash += notional - fee if f["side"] == "sell" else -(notional + fee)
    return cash


def _fee_remainder(m: _Market, fills: list[dict]) -> Decimal:
    """What the venue's rounding leaves uncharged on ``fills``: the exact fees less the fees charged."""
    return sum((exact - charged for exact, charged in (_fee(m, f) for f in fills)), Decimal(0))


def _held(fills: list[dict]) -> Decimal:
    return sum((f["qty"] if f["side"] == "buy" else -f["qty"] for f in fills), Decimal(0))


def _strategy_coids(m: _Market, candles: tuple) -> tuple[set[str], set[str]]:
    """The coids this arm's entries and exits may carry, and the coids of the stops it rests."""

    def coid(bar_ts: int, intent: str) -> str:
        return run.coid_for(
            pack_id=m.pack["id"], pack_version="1.0.0", venue=m.venue, pair=m.pair, bar_ts=bar_ts, intent=intent
        )

    orders = {coid(c.ts_ms, intent) for c in candles for intent in ("entry", "exit")}
    stops = {coid(c.ts_ms, intent) for c in candles for intent in ("entry", "stop")}
    return orders, stops


def _journal_bytes(home: Path) -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in sorted((home / "journal").glob("*.jsonl"))}


def _journal_difference(first: Path, replay: Path) -> str | None:
    """None when the two journals are byte-identical, else where they first differ."""
    a, b = _journal_bytes(first), _journal_bytes(replay)
    if a == b:
        return None
    for name in sorted(set(a) | set(b)):
        lines_a, lines_b = a.get(name, b"").splitlines(), b.get(name, b"").splitlines()
        for n, (line_a, line_b) in enumerate(zip(lines_a, lines_b)):
            if line_a != line_b:
                return f"{name} line {n + 1}: {line_a[:300]!r} then {line_b[:300]!r}"
        if lines_a != lines_b:
            return f"{name}: {len(lines_a)} lines then {len(lines_b)}"
    return f"files {sorted(a)} then {sorted(b)}"


class _Run:
    """One seed: three arms ticked hour by hour on their price paths, checked after every tick."""

    def __init__(self, home: Path, seed: int, *, check: bool = True) -> None:
        self.home = home
        self.seed = seed
        self.check = check
        self.paths, self.deposit_tick = _plan(seed)
        self.external = {m.pair: Decimal(0) for m in MARKETS}
        self.coids = {m.pair: _strategy_coids(m, self.paths[m.pair].candles) for m in MARKETS}
        self.days: dict[str, tuple[str, Decimal, Decimal]] = {}
        self.tripped: set[tuple[str, str]] = set()
        self.coverage: Counter[str] = Counter()
        self.journal_lines = 0
        self._arm()

    def _arm(self) -> None:
        for m in MARKETS:
            pack_path = self.home / f"{m.pack['id']}.json"
            pack_path.write_text(json.dumps(m.pack), encoding="utf-8")
            armed = run.arm_pack(
                pack_path,
                venue=m.venue,
                mode="paper",
                paper_balance=STARTING_CASH,
                requires_license=False,
                home=self.home,
            )
            assert armed == 0, f"{m.venue} {m.pair}: arm refused"
            limited = kb_config.set_daily_loss_limit(self.home, venue=m.venue, pair=m.pair, pct=LOSS_LIMIT_PCT)
            assert limited == "changed", f"{m.venue} {m.pair}: daily loss limit {limited}"
            # The first construction seeds the wallet with the arm's starting cash.
            PaperVenue(
                m.venue,
                rules_provider=lambda _pair, rules=m.rules: rules,
                candle_reader=lambda *_: [],
                home=self.home,
                starting_cash=STARTING_CASH,
            )
            self._deposit(m)

    def _deposit(self, m: _Market) -> None:
        """External units arrive in the wallet outside any strategy, written into its state file."""
        path = self.home / "run" / f"paper-{m.venue}.json"
        state = json.loads(path.read_text(encoding="utf-8"))
        state["balances"][m.base] = str(Decimal(str(state["balances"].get(m.base, "0"))) + m.external)
        path.write_bytes(json.dumps(state, sort_keys=True).encode("utf-8"))
        self.external[m.pair] += m.external

    def play(self) -> _Run:
        for i in range(BARS):
            try:
                self.step(i)
            except InvariantBroken:
                raise
            except Exception as exc:
                # Name the seed and tick of anything else that breaks, too.
                raise RuntimeError(f"seed {self.seed}, tick {i}: {type(exc).__name__}: {exc}") from exc
        return self

    def step(self, i: int) -> None:
        now = DAY0 + (i + 1) * 3600  # bar i has just closed
        if i == self.deposit_tick:
            for m in MARKETS:
                holding = _held(_Wallet.read(self.home, m.venue).fills) > 0
                self.coverage[f"{m.venue}:deposits_while_holding"] += int(holding)
                self._deposit(m)
        before = {m.venue: _Wallet.read(self.home, m.venue) for m in MARKETS} if self.check else {}
        for m in MARKETS:
            candles = list(self.paths[m.pair].candles[: i + 1])
            venue = PaperVenue(
                m.venue,
                rules_provider=lambda _pair, rules=m.rules: rules,
                candle_reader=lambda *_, bars=candles: bars,
                home=self.home,
                starting_cash=STARTING_CASH,
                clock=lambda: now,
                timeframe_for_pair=lambda _pair: "1h",
            )
            rc = run.tick(
                venue=m.venue, venue_obj=venue, reader=lambda *_, bars=candles: bars, home=self.home, clock=lambda: now
            )
            if rc != 0:
                self._broken(i, m, "tick", f"run.tick returned {rc}")
        if not self.check:
            return
        records = self._new_tick_records()
        config = kb_config.load_config(self.home)
        for m in MARKETS:
            mine = [r for r in records if r.get("pack") == m.pack["id"] and r.get("venue") == m.venue]
            if len(mine) != 1 or mine[0].get("bar_ts") != self.paths[m.pair].candles[i].ts_ms:
                self._broken(i, m, "tick", f"expected one tick record for the bar, got {mine}")
            [armed] = [a for a in config.armed if a.venue == m.venue and a.pair == m.pair]
            states = daily_loss.read_states(self.home, m.venue) or {}
            after = _Wallet.read(self.home, m.venue)
            self._check(i, m, now, before[m.venue], after, mine[0]["detail"], armed, states)

    def _new_tick_records(self) -> list[dict]:
        lines = [
            line
            for data in _journal_bytes(self.home).values()
            for line in data.decode("utf-8").splitlines()
            if line.strip()
        ]
        fresh, self.journal_lines = lines[self.journal_lines :], len(lines)
        return [r for r in (json.loads(line) for line in fresh) if r.get("kind") == "tick"]

    def _broken(self, i: int, m: _Market, invariant: str, detail: str) -> None:
        raise InvariantBroken(f"seed {self.seed}, tick {i} ({m.venue} {m.pair}): {invariant}: {detail}")

    def _check(
        self,
        i: int,
        m: _Market,
        now: int,
        before: _Wallet,
        after: _Wallet,
        detail: dict,
        armed: kb_config.ArmedPack,
        states: dict,
    ) -> None:
        bar = self.paths[m.pair].candles[i]
        if after.fills[: len(before.fills)] != before.fills:
            self._broken(i, m, "tick", "the venue rewrote earlier fills")
        new_fills = after.fills[len(before.fills) :]
        stop_fills = [f for f in new_fills if f.get("kind") == "stop"]
        self.coverage[f"{m.venue}:entries"] += sum(f["side"] == "buy" for f in new_fills)
        self.coverage[f"{m.venue}:exits"] += sum(f["side"] == "sell" for f in new_fills)

        # 1. Cash plus the marked position equals the equity the gate reports.
        name = "cash plus marked position equals reported equity"
        state = states.get(daily_loss.arm_key(m.identity)) or {}
        if state.get("equity_ts") != now or state.get("equity") is None:
            self._broken(i, m, name, f"no equity measured this tick: {state}")
        reported = Decimal(state["equity"])
        # The tick measures after the stop fills its snapshot applies, before it trades.
        # The gate prices each fill's fee exactly; the venue charges it rounded down to
        # the price step. Its equity sits below the wallet's by exactly that remainder.
        measured = before.fills + stop_fills
        cash, held = _cash(m, measured), _held(measured)
        gap, remainder = cash + held * bar.close - reported, _fee_remainder(m, measured)
        if gap != remainder:
            self._broken(
                i,
                m,
                name,
                f"cash {cash} + {held} x {bar.close} vs reported {reported}: gap {gap}, "
                f"the {len(measured)} fills' fee rounding is {remainder}",
            )
        self.coverage["fee_remainder_over_a_cent"] += int(remainder > Decimal("0.01"))

        # 2. Cash never goes negative, and no quantity goes below zero.
        name = "cash and quantities never negative"
        for asset, value in after.balances.items():
            if value < 0:
                self._broken(i, m, name, f"balance {asset} is {value}")
        for f in new_fills:
            if f["qty"] <= 0 or f["price"] <= 0:
                self._broken(i, m, name, f"fill {f}")
        for o in after.stops:
            if o["qty"] <= 0 or o["stop_price"] <= 0:
                self._broken(i, m, name, f"resting stop {o}")
        for field in ("entry_qty", "exit_qty", "stop_qty", "owned_qty_after"):
            if Decimal(detail[field]) < 0:
                self._broken(i, m, name, f"journal {field} is {detail[field]}")
        if after.balances.get(m.quote) != _cash(m, after.fills):
            self._broken(
                i, m, name, f"cash {after.balances.get(m.quote)} is not cash plus fills {_cash(m, after.fills)}"
            )

        # 3. Strategy-owned quantities never mix with external inventory.
        name = "strategy inventory never mixes with external"
        orders, stops = self.coids[m.pair]
        for f in new_fills:
            own = f.get("order_coid") in stops if f.get("kind") == "stop" else f["coid"] in orders
            if not own or f["pair"] != m.pair:
                self._broken(i, m, name, f"a fill of an order the strategy did not place: {f}")
        owned = _held(after.fills)
        base = after.balances.get(m.base, Decimal(0))
        if base != self.external[m.pair] + owned:
            self._broken(i, m, name, f"base {base} is not external {self.external[m.pair]} plus owned {owned}")
        recorded = {
            "journal owned_qty_after": Decimal(detail["owned_qty_after"]),
            "ownership projection": project_ownership(self.home, m.identity).attributable_qty,
            "config owned_qty": armed.owned_qty,
        }
        for source, qty in recorded.items():
            if qty != owned:
                self._broken(i, m, name, f"{source} is {qty}; the strategy's fills hold {owned}")
        if len(after.stops) > 1 or any(o["qty"] > owned or o["pair"] != m.pair for o in after.stops):
            self._broken(i, m, name, f"resting stops {after.stops} cover more than the strategy's {owned}")

        # 4. Once a day's loss reaches the limit, no new buy happens that day.
        name = "daily loss gate holds"
        day = daily_loss.utc_day(now)
        prior = self.days.get(m.pair)
        if prior is None or prior[0] != day:
            day_open, day_low = reported, reported
        else:
            day_open, day_low = prior[1], min(prior[2], reported)
        self.days[m.pair] = (day, day_open, day_low)
        if (state.get("day"), state.get("day_open"), state.get("day_low")) != (day, str(day_open), str(day_low)):
            self._broken(i, m, name, f"the gate's day {state} is not {day} open {day_open} low {day_low}")
        if day_open - day_low >= LOSS_LIMIT and (m.pair, day) not in self.tripped:
            self.tripped.add((m.pair, day))
            self.coverage[f"{m.venue}:days_at_the_loss_limit"] += 1
        tripped = (m.pair, day) in self.tripped
        buys = [f for f in new_fills if f["side"] == "buy"]
        if tripped and buys:
            self._broken(i, m, name, f"bought {buys} after the day's loss {day_open - day_low} reached {LOSS_LIMIT}")
        held_by_gate = detail.get("intent_refused") == daily_loss.CODE_DAILY_LOSS_LIMIT
        if held_by_gate and not tripped:
            self._broken(i, m, name, f"entry held while the day's loss {day_open - day_low} is under {LOSS_LIMIT}")
        self.coverage[f"{m.venue}:entries_held_by_the_loss_limit"] += int(held_by_gate)

        # 5. A stop never fills on the wrong side of its trigger.
        name = "stop never fills on the wrong side of its trigger"
        resting = [o for o in before.stops if o["pair"] == m.pair]
        for o in resting:
            trigger = o["stop_price"]
            fired = [f for f in stop_fills if f.get("order_coid") == o["coid"]]
            if bar.low > trigger:
                if fired:
                    self._broken(i, m, name, f"stop {trigger} filled {fired} on a bar whose low {bar.low} is above it")
                continue
            if len(fired) != 1:
                self._broken(i, m, name, f"stop {trigger} did not fill once on a bar whose low is {bar.low}: {fired}")
            [f] = fired
            if f["id"] != f"stop-{m.pair}-{bar.ts_ms}" or f["qty"] != o["qty"]:
                self._broken(i, m, name, f"stop {o} filled as {f} on bar {bar.ts_ms}")
            if f["price"] > trigger or f["price"] > bar.open:
                self._broken(i, m, name, f"stop {trigger} filled at {f['price']}, above it or the open {bar.open}")
            self.coverage[f"{m.venue}:stops_{'gapped_through' if bar.open < trigger else 'touched'}"] += 1
        if {f.get("order_coid") for f in stop_fills} - {o["coid"] for o in resting}:
            self._broken(i, m, name, f"stop fills {stop_fills} for stops not resting before the bar: {resting}")


# ---- one worker process per seed -------------------------------------------------------------


@dataclass(frozen=True)
class _Outcome:
    seed: int
    broken: str | None
    coverage: dict[str, int]


@dataclass(frozen=True)
class _Runs:
    """The pending work: one checked run per seed, and a replay of each ``REPLAYED`` seed."""

    base: str
    checked: dict[int, Future]
    replayed: dict[int, Future]


def _homes(base: str, seed: int) -> tuple[Path, Path]:
    """The seed's checked home and its replay home."""
    return Path(base) / f"seed-{seed}", Path(base) / f"seed-{seed}-replay"


@contextlib.contextmanager
def _isolated(home: Path) -> Iterator[None]:
    """Point the engine at ``home`` for this worker, as the ``home`` fixture does, and quiet its prints."""
    home.mkdir(parents=True)
    saved = {name: os.environ.get(name) for name in ("KRELLBOT_HOME", "HOME", "USERPROFILE")}
    os.environ.update({name: str(home) for name in saved})
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            yield
    finally:
        for name, value in saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def _worker_started() -> None:
    """Skip the disk flush in this worker only.

    Durability is not what this test checks, and every engine tick flushes
    the journal and each state file it rewrites: tens of milliseconds a flush
    on Windows CI disks. Every byte still goes through the engine's own writers.
    """
    os.fsync = lambda _fd: None


def _checked_run(seed: int, base: str) -> _Outcome:
    """Run one seed with every check after every tick."""
    home = _homes(base, seed)[0]
    try:
        with _isolated(home):
            paper = _Run(home, seed).play()
    except InvariantBroken as exc:
        return _Outcome(seed, str(exc), {})
    return _Outcome(seed, None, dict(paper.coverage))


def _replay_run(seed: int, base: str) -> None:
    """Run one seed again in a fresh home, unchecked: its own task, so usually another worker and hash seed."""
    home = _homes(base, seed)[1]
    with _isolated(home):
        _Run(home, seed, check=False).play()


@pytest.fixture(scope="module")
def runs(tmp_path_factory) -> Iterator[_Runs]:
    """Every seed's runs, worked out in spawned processes while the tests read them in turn."""
    base = str(tmp_path_factory.mktemp("paper-engine-invariants"))
    spawn = multiprocessing.get_context("spawn")
    with ProcessPoolExecutor(max_workers=WORKERS, mp_context=spawn, initializer=_worker_started) as pool:
        pending = _Runs(
            base,
            checked={seed: pool.submit(_checked_run, seed, base) for seed in SEEDS},
            replayed={seed: pool.submit(_replay_run, seed, base) for seed in REPLAYED},
        )
        yield pending
        for future in [*pending.checked.values(), *pending.replayed.values()]:
            future.cancel()


@pytest.mark.parametrize("seed", SEEDS)
def test_paper_books_hold_after_every_tick_of_a_random_price_path(runs, seed):
    outcome = runs.checked[seed].result()

    assert outcome.broken is None, outcome.broken


@pytest.mark.parametrize("seed", REPLAYED)
def test_replaying_a_seed_in_a_fresh_home_gives_a_byte_identical_journal(runs, seed):
    outcome = runs.checked[seed].result()
    runs.replayed[seed].result()

    assert outcome.broken is None, outcome.broken
    difference = _journal_difference(*_homes(runs.base, seed))
    assert difference is None, f"seed {seed}: the replay's journal differs: {difference}"


def test_every_path_has_each_regime_and_the_runs_reach_what_the_invariants_guard(runs):
    for seed in SEEDS:
        for pair, path in _plan(seed)[0].items():
            assert set(path.regimes) == set(REGIMES), f"seed {seed}: the {pair} path lacks a regime"
    coverage: Counter[str] = Counter()
    for seed in SEEDS:
        coverage.update(runs.checked[seed].result().coverage)

    for m in MARKETS:
        # Several entries and exits (signal or stop) a path, on average, for every strategy.
        assert coverage[f"{m.venue}:entries"] >= 2 * len(SEEDS), coverage
        assert coverage[f"{m.venue}:exits"] >= 2 * len(SEEDS), coverage
        assert coverage[f"{m.venue}:deposits_while_holding"] > 0, coverage
    assert sum(coverage[f"{m.venue}:entries_held_by_the_loss_limit"] for m in MARKETS) > 0, coverage
    assert sum(coverage[f"{m.venue}:stops_gapped_through"] for m in MARKETS) > 0, coverage
    assert sum(coverage[f"{m.venue}:stops_touched"] for m in MARKETS) > 0, coverage
    # The gate's equity trails the wallet's by more than a cent on some ticks, so only
    # the exact fee remainder, not a cent's tolerance, checks it.
    assert coverage["fee_remainder_over_a_cent"] > 0, coverage
