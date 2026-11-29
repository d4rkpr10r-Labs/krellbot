"""Paper fills on screen: ``GET /api/v1/paper/fills`` for one run's fills.

Paper runs used to list a fill's time, pair, side and coid only. This read
adds what a person needs to check a fill: its side, quantity, price and fee,
and for a stop fill that it was a stop. It is its own route so the closed
history and ledger shapes keep fill amounts and owned cash off their wire.

The contract pinned here:

  1. Same gate as the other paper reads (``_gate_get``): no session is 403,
     a non-loopback Origin is 403.
  2. ``venue`` must be a known venue and ``pair`` a plain pair id. Anything
     else is a 400 ``{"schema_version", "code", "detail"}`` and no file is
     read.
  3. The body is closed: the run's venue, pair, base and quote, and one row
     per fill of that pair (``coid``, ``side``, ``kind``, ``qty``, ``price``,
     ``fee``, ``trigger``, ``ts_ms``), the same fills Paper runs lists. No
     balance and no other pair's fill is in it.
  4. Values are exact Decimal strings. ``qty`` and ``price`` are the wallet's
     own. ``fee`` is what the paper wallet charged: the venue's taker bps,
     rounded down to the instrument's price step, so cash moves by exactly
     notional plus or minus fee. It is null when the pair's rules are not
     known. ``trigger`` is a stop fill's trigger price when the wallet
     records one, and null otherwise; it is never guessed.
  5. Reading writes nothing.

Fills come from a real ``PaperVenue`` replay over fixture candles under an
isolated home. No exchange, key or network is touched, and the numbers are
fixture data, not market performance.
"""

from __future__ import annotations

import hashlib
import json
from decimal import Decimal
from pathlib import Path

import pytest

from krellbot.data.instruments import InstrumentRulesSnapshot, pairrules_from_instrument
from krellbot.pack.model import Candle
from krellbot.venues.paper import PaperVenue, default_rules
from tests.test_ns06_api import TEST_PORT, _bootstrap_and_get_csrf, _build_app, asgi_call

pytestmark = pytest.mark.usefixtures("fresh_keyring")

HOUR_MS = 3_600_000
FILL_KEYS = {"coid", "side", "kind", "qty", "price", "fee", "trigger", "ts_ms"}
BODY_KEYS = {"schema_version", "mode", "venue", "pair", "base", "quote", "fills"}


# ---- fixtures: instrument rules, a paper wallet, a session -----------------


def _seed_rules(home: Path, venue: str, pair: str, base: str, quote: str, *, price_increment: str = "0.01") -> None:
    """A labeled fixture instrument snapshot, as the engine reads it offline."""

    path = home / "run" / "instrument-rules.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    body = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"schema_version": "1", "records": {}}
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
        "price_increment": price_increment,
        "source": {
            "endpoint": "fixture://paper-run-fills",
            "retrieved_at": "2026-03-02T00:00:00Z",
            "source_version": "paper-run-fills-fixture",
            "payload_sha256": "0" * 64,
        },
        "usable_until": "2099-01-01T00:00:00Z",
    }
    path.write_text(json.dumps(body), encoding="utf-8")


def _snapshot_rules(home: Path, venue: str):
    """The rules provider a paper tick builds: the persisted snapshot, read offline."""

    snapshot = InstrumentRulesSnapshot(home=home)
    return lambda pair: pairrules_from_instrument(snapshot.read_pair(venue, pair, offline=True))


def _bar(index: int, open_: str, high: str, low: str, close: str) -> Candle:
    return Candle(index * HOUR_MS, Decimal(open_), Decimal(high), Decimal(low), Decimal(close), Decimal(100))


class _Wallet:
    """A paper venue over a growing list of fixture bars, and the fee each fill charged.

    The fee is read off the wallet itself: cash moves by exactly the notional
    plus (buy) or minus (sell) the fee, so it is the cash change less the
    notional.
    """

    def __init__(self, home: Path, venue: str, quote: str, rules, *, cash: str = "1000") -> None:
        self.home = home
        self.venue = venue
        self.quote = quote
        self.bars: list[Candle] = []
        self.paper = PaperVenue(
            venue,
            rules_provider=rules,
            candle_reader=lambda _venue, _pair: list(self.bars),
            home=home,
            starting_cash=Decimal(cash),
            clock=lambda: 1_772_409_600.0,
        )
        self.fees: list[Decimal] = []

    def state(self) -> dict:
        return json.loads((self.home / "run" / f"paper-{self.venue}.json").read_text(encoding="utf-8"))

    def _cash(self) -> Decimal:
        return Decimal(self.state()["balances"][self.quote])

    def _charged(self, before: Decimal) -> None:
        fill = self.state()["recent_fills"][-1]
        notional = Decimal(fill["qty"]) * Decimal(fill["price"])
        after = self._cash()
        self.fees.append(before - after - notional if fill["side"] == "buy" else before + notional - after)

    def buy(self, coid: str, qty: str, stop: str, *, pair: str) -> None:
        before = self._cash()
        self.paper.place_entry_with_stop(coid, Decimal(qty), Decimal(stop), pair=pair)
        self._charged(before)

    def sell(self, coid: str, qty: str, *, pair: str) -> None:
        before = self._cash()
        self.paper.place_exit(coid, Decimal(qty), pair=pair)
        self._charged(before)

    def next_bar_fires_the_stop(self, bar: Candle) -> None:
        before = self._cash()
        self.bars.append(bar)
        self.paper.snapshot()  # a newer closed bar whose low reaches the stop fires it
        self._charged(before)


def _eth_day(home: Path) -> _Wallet:
    """ETH on Coinbase: a buy after a rally, then a gap down through its resting stop at 3350.55."""

    _seed_rules(home, "coinbase", "ETH-USD", "ETH", "USD")
    wallet = _Wallet(home, "coinbase", "USD", _snapshot_rules(home, "coinbase"))
    wallet.bars.extend([_bar(0, "3300", "3420", "3290", "3380"), _bar(1, "3380", "3410", "3370", "3401.11")])
    wallet.buy("entry-ETH-USD-1", "0.10696", "3350.55", pair="ETH-USD")
    wallet.next_bar_fires_the_stop(_bar(2, "3061.52", "3100", "2950", "3010"))
    return wallet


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


def _fills(app, session: str, venue: str, pair: str) -> dict:
    status, body = _get(app, f"/api/v1/paper/fills?venue={venue}&pair={pair}", session=session)
    assert status == 200, body
    return body


def _tree(home: Path) -> dict[str, str]:
    return {
        str(p.relative_to(home)): hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else "dir"
        for p in sorted(home.rglob("*"))
    }


# ---- 3 and 4: what a fill shows ----------------------------------------------


def test_each_fill_shows_side_quantity_price_and_the_fee_the_paper_wallet_charged(home: Path) -> None:
    wallet = _eth_day(home)
    state_fills = wallet.state()["recent_fills"]
    app = _build_app(home)

    body = _fills(app, _session(app), "coinbase", "ETH-USD")

    assert set(body) == BODY_KEYS
    assert {k: body[k] for k in ("schema_version", "mode", "venue", "pair", "base", "quote")} == {
        "schema_version": "1",
        "mode": "paper",
        "venue": "coinbase",
        "pair": "ETH-USD",
        "base": "ETH",
        "quote": "USD",
    }
    assert [set(fill) for fill in body["fills"]] == [FILL_KEYS, FILL_KEYS]
    buy, stop = body["fills"]
    # Quantity and price are the wallet's own exact strings.
    assert [(f["coid"], f["side"], f["qty"], f["price"], f["ts_ms"]) for f in body["fills"]] == [
        (f["coid"], f["side"], f["qty"], f["price"], f["ts_ms"]) for f in state_fills
    ]
    assert (buy["side"], buy["kind"], stop["side"], stop["kind"]) == ("buy", "market", "sell", "stop")
    assert stop["coid"] == f"stop-ETH-USD-{2 * HOUR_MS}"
    # The fee is exactly what the wallet charged, to the price step (fixture numbers).
    assert [Decimal(f["fee"]) for f in body["fills"]] == wallet.fees
    assert [f["fee"] for f in body["fills"]] == ["4.36", "3.92"]
    assert [buy["price"], stop["price"]] == ["3402.81", "3059.98"]
    assert Decimal(stop["price"]) <= Decimal("3350.55"), "the gap-down stop filled below its trigger"


def test_a_stop_fill_shows_its_trigger_only_when_the_wallet_records_one(home: Path) -> None:
    wallet = _eth_day(home)
    app = _build_app(home)
    session = _session(app)

    # Today the paper wallet does not keep a fired stop's trigger with its fill, so none is shown.
    assert [f["trigger"] for f in _fills(app, session, "coinbase", "ETH-USD")["fills"]] == [None, None]

    # A stop fill that carries its trigger shows it exactly; a market fill never has one.
    state = wallet.state()
    state["recent_fills"][1]["stop_price"] = "3350.55"
    state["recent_fills"][0]["stop_price"] = "3350.55"
    (home / "run" / "paper-coinbase.json").write_text(json.dumps(state), encoding="utf-8")
    assert [f["trigger"] for f in _fills(app, session, "coinbase", "ETH-USD")["fills"]] == [None, "3350.55"]


def test_the_fee_mirrors_the_wallets_built_in_suiusd_price_step_without_a_snapshot(home: Path) -> None:
    assert default_rules("SUIUSD").price_decimals == 4
    wallet = _Wallet(home, "kraken", "USD", default_rules)
    wallet.bars.append(_bar(0, "3.2", "3.4", "3.1", "3.3333"))
    wallet.buy("entry-SUIUSD-1", "7.12345", "3.0", pair="SUIUSD")
    wallet.bars.append(_bar(1, "3.3333", "3.5", "3.3", "3.4567"))
    wallet.sell("exit-SUIUSD-1", "7.12345", pair="SUIUSD")
    app = _build_app(home)

    fills = _fills(app, _session(app), "kraken", "SUIUSD")["fills"]

    assert [Decimal(f["fee"]) for f in fills] == wallet.fees
    assert [f["fee"] for f in fills] == ["0.0950", "0.0984"]


def test_the_fee_is_null_when_the_pairs_instrument_rules_are_unknown(home: Path) -> None:
    _eth_day(home)
    (home / "run" / "instrument-rules.json").unlink()
    app = _build_app(home)

    fills = _fills(app, _session(app), "coinbase", "ETH-USD")["fills"]

    assert [f["fee"] for f in fills] == [None, None]
    assert [f["price"] for f in fills] == ["3402.81", "3059.98"]


def test_only_the_requested_pairs_fills_and_no_balance_reach_the_wire(home: Path) -> None:
    _seed_rules(home, "coinbase", "ETH-USD", "ETH", "USD")
    _seed_rules(home, "coinbase", "BTC-USD", "BTC", "USD")
    wallet = _Wallet(home, "coinbase", "USD", _snapshot_rules(home, "coinbase"))
    wallet.bars.append(_bar(0, "100", "101", "99", "100"))
    wallet.buy("entry-BTC-USD-1", "0.5", "90", pair="BTC-USD")
    wallet.buy("entry-ETH-USD-1", "0.25", "90", pair="ETH-USD")
    balances = wallet.state()["balances"]
    app = _build_app(home)

    body = _fills(app, _session(app), "coinbase", "ETH-USD")

    assert [f["coid"] for f in body["fills"]] == ["entry-ETH-USD-1"]
    raw = json.dumps(body)
    assert "entry-BTC-USD-1" not in raw
    assert "balances" not in raw and balances["USD"] not in raw


def test_the_fills_match_paper_runs_fill_for_fill(home: Path) -> None:
    _seed_rules(home, "coinbase", "ETH-USD", "ETH", "USD")
    wallet = _Wallet(home, "coinbase", "USD", _snapshot_rules(home, "coinbase"), cash="100000")
    wallet.bars.append(_bar(0, "100", "101", "99", "100"))
    for n in range(30):
        wallet.buy(f"entry-{n}", "1", "90", pair="ETH-USD")
        wallet.sell(f"exit-{n}", "1", pair="ETH-USD")
    journal = home / "journal"
    journal.mkdir()
    tick = {"ts": 1_772_409_600, "kind": "tick", "venue": "coinbase", "pack": "eth-run", "bar_ts": 0}
    (journal / "2026-03.jsonl").write_text(json.dumps({**tick, "detail": {"pair": "ETH-USD"}}) + "\n", encoding="utf-8")
    app = _build_app(home)
    session = _session(app)

    fills = _fills(app, session, "coinbase", "ETH-USD")["fills"]
    status, history = _get(app, "/api/v1/paper/history", session=session)

    assert status == 200
    (run,) = history["runs"]
    # Paper runs lists the newest 50 fills; this read carries the same 50, in the same order.
    assert len(fills) == 50
    assert [(f["coid"], f["side"], f["ts_ms"]) for f in fills] == [
        (f["coid"], f["side"], f["ts_ms"]) for f in run["recent_fills"]
    ]
    assert [f["coid"] for f in fills][:2] == ["entry-5", "exit-5"]
    # History keeps its closed shape: no fill amount there.
    assert {key for f in run["recent_fills"] for key in f} == {"coid", "side", "ts_ms"}


def test_a_pair_with_no_paper_wallet_has_no_fills(home: Path) -> None:
    app = _build_app(home)

    body = _fills(app, _session(app), "binance", "BTCUSDT")

    assert body["fills"] == []
    assert (body["base"], body["quote"]) == ("BTC", "USDT")


# ---- 1, 2 and 5: gate, input checks, read-only ------------------------------


def test_the_fills_read_needs_a_session_and_a_loopback_origin(home: Path) -> None:
    _eth_day(home)
    app = _build_app(home)
    session = _session(app)
    path = "/api/v1/paper/fills?venue=coinbase&pair=ETH-USD"

    assert _get(app, path, session=None) == (403, {"detail": "session required"})
    assert _get(app, path, session="invented") == (403, {"detail": "session required"})
    assert _get(app, path, session=session, origin="http://evil.example") == (403, {"detail": "origin not loopback"})


@pytest.mark.parametrize(
    ("query", "code"),
    [
        ("pair=ETH-USD", "invalid_venue"),
        ("venue=&pair=ETH-USD", "invalid_venue"),
        ("venue=nowhere&pair=ETH-USD", "invalid_venue"),
        ("venue=..%2Fcoinbase&pair=ETH-USD", "invalid_venue"),
        ("venue=Coinbase&pair=ETH-USD", "invalid_venue"),
        ("venue=coinbase", "invalid_pair"),
        ("venue=coinbase&pair=", "invalid_pair"),
        ("venue=coinbase&pair=eth-usd", "invalid_pair"),
        ("venue=coinbase&pair=ETH%2FUSD", "invalid_pair"),
        ("venue=coinbase&pair=ETH-USD%0A", "invalid_pair"),
        ("venue=coinbase&pair=" + "A" * 25, "invalid_pair"),
    ],
)
def test_a_bad_venue_or_pair_gets_a_400_in_the_house_error_shape(home: Path, query: str, code: str) -> None:
    _eth_day(home)
    app = _build_app(home)

    status, body = _get(app, f"/api/v1/paper/fills?{query}", session=_session(app))

    assert status == 400
    assert set(body) == {"schema_version", "code", "detail"}
    assert (body["schema_version"], body["code"]) == ("1", code)
    assert isinstance(body["detail"], str) and body["detail"]


def test_reading_fills_writes_nothing(home: Path) -> None:
    _eth_day(home)
    app = _build_app(home)
    session = _session(app)
    before = _tree(home)

    for _ in range(3):
        _fills(app, session, "coinbase", "ETH-USD")
    _get(app, "/api/v1/paper/fills?venue=kraken&pair=SUIUSD", session=session)
    _get(app, "/api/v1/paper/fills?venue=nowhere&pair=SUIUSD", session=session)

    assert _tree(home) == before
