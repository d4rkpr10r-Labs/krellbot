"""Each armed strategy's P&L and position chart is its own.

``GET /api/v1/paper/chart`` takes the strategy's ``venue`` and ``pair``:

* With both, the body is that armed record's series: its journal ticks,
  its pair's fills from its venue's paper wallet, its starting cash and its
  venue's taker fee. Another armed strategy's series never appear.
* Without either, the body is the first armed record, as before.
* A market that isn't armed, or only one of venue and pair, is a 400 in
  the house error shape (``schema_version``, ``code``, ``detail``).
* The route stays behind ``_gate_get``: the session and loopback checks
  run before the market is looked at.

All data lives under an isolated ``KRELLBOT_HOME``. Journal and paper
state files are seeded as the engine writes them; nothing ticks, fetches
or places an order. The numbers are fixture data, not market performance.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlencode

from krellbot.application.paper import PaperService
from krellbot.data.instruments import PAPER_WAVE_BINANCE_BTC_USDT
from tests.test_ns06_api import TEST_PORT, _bootstrap_and_get_csrf, _build_app, asgi_call

BTC = {"venue": "binance", "pair": PAPER_WAVE_BINANCE_BTC_USDT, "pack": "chart-btc", "cash": Decimal(2000)}
SUI = {"venue": "kraken", "pair": "SUIUSD", "pack": "chart-sui", "cash": Decimal(1000)}
# A second strategy on SUI's venue: one Kraken paper wallet holds both pairs' fills.
KBTC = {"venue": "kraken", "pair": "BTCUSD", "pack": "chart-kraken-btc", "cash": Decimal(1000)}


def _write_pack(home: Path, *, pack_id: str, venue: str, pair: str) -> Path:
    packs = home / "packs"
    packs.mkdir(parents=True, exist_ok=True)
    body = {
        "schema_version": 1,
        "id": pack_id,
        "version": "1.0.0",
        "label": pack_id,
        "author": "krellbot per-market chart tests",
        "timeframe": "1h",
        "indicators": {"sma20": {"fn": "sma", "src": "close", "len": 20}},
        "entry": ["close", ">", "sma20"],
        "exit": ["close", "<", "sma20"],
        "risk": {"max_account_pct": 25, "stop": {"type": "pct", "pct": 5}},
        "markets": [{"venue": venue, "pair": pair}],
    }
    target = packs / f"{pack_id}.json"
    target.write_text(json.dumps(body), encoding="utf-8")
    return target


def _arm(home: Path, market: dict) -> None:
    pack = _write_pack(home, pack_id=market["pack"], venue=market["venue"], pair=market["pair"])
    result = PaperService(home=home).arm(
        pack,
        venue=market["venue"],
        mode="paper",
        paper_balance=market["cash"],
        correlation_id=f"seed-chart-{market['pack']}",
    )
    assert result.ok, (result.code, result.message)


def _tick(*, ts: int, market: dict, owned_qty_after: str) -> dict:
    return {
        "ts": ts,
        "kind": "tick",
        "venue": market["venue"],
        "pack": market["pack"],
        "bar_ts": ts * 1000,
        "detail": {
            "pair": market["pair"],
            "reason": "flat",
            "owned_qty_after": owned_qty_after,
            "entry_qty": "0",
            "exit_qty": "0",
            "stop_qty": "0",
        },
    }


def _seed_journal(home: Path, records: list[dict]) -> None:
    journal_dir = home / "journal"
    journal_dir.mkdir(parents=True, exist_ok=True)
    (journal_dir / "2026-01.jsonl").write_text(
        "".join(json.dumps(record, separators=(",", ":")) + "\n" for record in records),
        encoding="utf-8",
    )


def _fill(*, coid: str, pair: str, side: str, qty: str, price: str, ts_ms: int) -> dict:
    return {"id": coid, "coid": coid, "pair": pair, "side": side, "qty": qty, "price": price, "ts_ms": ts_ms}


def _seed_wallet(home: Path, venue: str, fills: list[dict]) -> None:
    run_dir = home / "run"
    run_dir.mkdir(parents=True, exist_ok=True)
    body = {"venue": venue, "balances": {}, "open_orders": [], "recent_fills": fills, "seeded": True}
    (run_dir / f"paper-{venue}.json").write_text(json.dumps(body, sort_keys=True), encoding="utf-8")


def _seed_two_strategies(home: Path) -> None:
    """BTC on Binance and SUI on Kraken, each with its own ticks and fills."""
    _arm(home, BTC)
    _arm(home, SUI)
    _seed_journal(
        home,
        [
            _tick(ts=1_700_000_000, market=BTC, owned_qty_after="0"),
            _tick(ts=1_700_000_000, market=SUI, owned_qty_after="0"),
            _tick(ts=1_700_003_600, market=BTC, owned_qty_after="0.01"),
            _tick(ts=1_700_003_600, market=SUI, owned_qty_after="250"),
            _tick(ts=1_700_007_200, market=SUI, owned_qty_after="400"),
        ],
    )
    # BTC: buy 0.01 @ 50000 on Binance (10 bps): fee 0.5, equity 1999.5, P&L -0.5.
    _seed_wallet(
        home,
        BTC["venue"],
        [_fill(coid="btc-1", pair=BTC["pair"], side="buy", qty="0.01", price="50000", ts_ms=2_000)],
    )
    # SUI: buy 250 @ 1 then 150 @ 2 on Kraken (40 bps).
    #   Fill 1: notional 250, fee 1 → cash 749, equity 749 + 250 = 999 → P&L -1.
    #   Fill 2: notional 300, fee 1.2 → cash 447.8, equity 447.8 + 800 = 1247.8 → P&L 247.8.
    _seed_wallet(
        home,
        SUI["venue"],
        [
            _fill(coid="sui-1", pair=SUI["pair"], side="buy", qty="250", price="1", ts_ms=2_000),
            _fill(coid="sui-2", pair=SUI["pair"], side="buy", qty="150", price="2", ts_ms=3_000),
        ],
    )


def _session_headers(app, token: str) -> list[tuple[str, str]]:
    _bootstrap_and_get_csrf(app, token)
    session = next(iter(app.state.krellbot.sessions.keys()))
    return [("Origin", f"http://127.0.0.1:{TEST_PORT}"), ("Cookie", f"krellbot_session={session}")]


def _get_chart(app, headers: list[tuple[str, str]], **query: str) -> tuple[int, list[tuple[str, str]], dict]:
    path = "/api/v1/paper/chart" + (f"?{urlencode(query)}" if query else "")
    base = [("Host", f"127.0.0.1:{TEST_PORT}"), *headers]
    status, flat, body, _cookies = asgi_call(app, method="GET", path=path, headers=base)
    decoded = json.loads(body)
    assert isinstance(decoded, dict), decoded
    return status, flat, decoded


def _no_store(flat: list[tuple[str, str]]) -> bool:
    return ("cache-control", "no-store") in [(k.lower(), v.lower()) for k, v in flat]


def test_chart_for_the_second_strategy_draws_its_own_series(home: Path) -> None:
    """Selecting SUI returns SUI's position, P&L, marks and starting cash, never BTC's."""
    _seed_two_strategies(home)
    app = _build_app(home, bootstrap_token="boot-chart-sui")
    status, flat, body = _get_chart(app, _session_headers(app, "boot-chart-sui"), venue=SUI["venue"], pair=SUI["pair"])

    assert status == 200, body
    assert _no_store(flat)
    assert body == {
        "schema_version": "1",
        "armed": True,
        "venue": "kraken",
        "pair": "SUIUSD",
        "mode": "paper",
        "pack_id": "chart-sui",
        "starting_cash": "1000",
        "pnl": [{"ts_ms": 2_000, "value": "-1"}, {"ts_ms": 3_000, "value": "247.8"}],
        "position": [
            {"ts_ms": 1_700_000_000_000, "qty": "0"},
            {"ts_ms": 1_700_003_600_000, "qty": "250"},
            {"ts_ms": 1_700_007_200_000, "qty": "400"},
        ],
        "marks": [{"ts_ms": 2_000, "price": "1"}, {"ts_ms": 3_000, "price": "2"}],
    }


def test_chart_for_the_first_strategy_by_market_draws_its_own_series(home: Path) -> None:
    """Selecting BTC returns BTC's series at Binance's fee, with no SUI points."""
    _seed_two_strategies(home)
    app = _build_app(home, bootstrap_token="boot-chart-btc")
    status, _flat, body = _get_chart(app, _session_headers(app, "boot-chart-btc"), venue=BTC["venue"], pair=BTC["pair"])

    assert status == 200, body
    assert (body["venue"], body["pair"], body["pack_id"], body["starting_cash"]) == (
        "binance",
        PAPER_WAVE_BINANCE_BTC_USDT,
        "chart-btc",
        "2000",
    )
    assert body["pnl"] == [{"ts_ms": 2_000, "value": "-0.5"}]
    assert body["position"] == [
        {"ts_ms": 1_700_000_000_000, "qty": "0"},
        {"ts_ms": 1_700_003_600_000, "qty": "0.01"},
    ]
    assert body["marks"] == [{"ts_ms": 2_000, "price": "50000"}]


def test_chart_without_a_market_still_draws_the_first_armed_strategy(home: Path) -> None:
    """No venue or pair keeps the old default: the first armed record."""
    _seed_two_strategies(home)
    app = _build_app(home, bootstrap_token="boot-chart-default")
    headers = _session_headers(app, "boot-chart-default")
    status, _flat, default = _get_chart(app, headers)
    _status, _flat, first = _get_chart(app, headers, venue=BTC["venue"], pair=BTC["pair"])

    assert status == 200, default
    assert default == first
    assert "armed_count" not in default


def test_chart_with_one_strategy_armed_reads_the_same_with_or_without_its_market(home: Path) -> None:
    """With one strategy armed, naming its market changes nothing."""
    _arm(home, SUI)
    app = _build_app(home, bootstrap_token="boot-chart-one")
    headers = _session_headers(app, "boot-chart-one")
    status, _flat, default = _get_chart(app, headers)
    _status, _flat, named = _get_chart(app, headers, venue=SUI["venue"], pair=SUI["pair"])

    assert status == 200, default
    assert default["armed"] is True
    assert default == named


def test_chart_for_a_market_that_is_not_armed_is_a_400(home: Path) -> None:
    """A market with no armed strategy is refused, not answered with another one's series."""
    _seed_two_strategies(home)
    app = _build_app(home, bootstrap_token="boot-chart-unarmed")
    status, flat, body = _get_chart(
        app, _session_headers(app, "boot-chart-unarmed"), venue="kraken", pair=PAPER_WAVE_BINANCE_BTC_USDT
    )

    assert status == 400, body
    assert _no_store(flat)
    assert body == {
        "schema_version": "1",
        "code": "not_armed",
        "detail": "No strategy is armed on this venue and pair.",
    }


def test_chart_for_a_market_with_nothing_armed_is_a_400(home: Path) -> None:
    """Naming a market in a home with nothing armed is the same refusal."""
    app = _build_app(home, bootstrap_token="boot-chart-empty-market")
    status, _flat, body = _get_chart(
        app, _session_headers(app, "boot-chart-empty-market"), venue=SUI["venue"], pair=SUI["pair"]
    )

    assert status == 400, body
    assert body["code"] == "not_armed"


def test_chart_with_only_a_venue_or_only_a_pair_is_a_400(home: Path) -> None:
    """Half a market never guesses which strategy was meant."""
    _seed_two_strategies(home)
    app = _build_app(home, bootstrap_token="boot-chart-partial")
    headers = _session_headers(app, "boot-chart-partial")
    for query in ({"venue": SUI["venue"]}, {"pair": SUI["pair"]}):
        status, _flat, body = _get_chart(app, headers, **query)
        assert status == 400, (query, body)
        assert body == {
            "schema_version": "1",
            "code": "market_incomplete",
            "detail": "Send both venue and pair, or neither.",
        }, query


def test_chart_for_a_market_checks_the_session_before_the_market(home: Path) -> None:
    """Without a session, or from a non-loopback origin, a market request is 403, not 400."""
    _seed_two_strategies(home)
    app = _build_app(home, bootstrap_token="boot-chart-gate")
    headers = _session_headers(app, "boot-chart-gate")
    cookie = [h for h in headers if h[0] == "Cookie"]

    no_session, _flat, _body = _get_chart(
        app, [("Origin", f"http://127.0.0.1:{TEST_PORT}")], venue="nowhere", pair="NONE"
    )
    foreign, _flat, _body = _get_chart(
        app, [("Origin", "http://evil.example.com"), *cookie], venue=SUI["venue"], pair=SUI["pair"]
    )

    assert (no_session, foreign) == (403, 403)


def test_charts_for_two_pairs_on_one_venue_each_carry_only_their_own_fills_and_ticks(home: Path) -> None:
    """One Kraken wallet holds SUI's and BTC's fills; each chart reads only its own pair."""
    _arm(home, SUI)
    _arm(home, KBTC)
    _seed_journal(
        home,
        [
            _tick(ts=1_700_000_000, market=SUI, owned_qty_after="0"),
            _tick(ts=1_700_000_000, market=KBTC, owned_qty_after="0"),
            _tick(ts=1_700_003_600, market=SUI, owned_qty_after="100"),
            _tick(ts=1_700_003_600, market=KBTC, owned_qty_after="0.01"),
            _tick(ts=1_700_007_200, market=KBTC, owned_qty_after="0"),
        ],
    )
    # Kraken charges 40 bps.
    #   SUI: buy 100 @ 2 → fee 0.8, cash 799.2, equity 999.2 → P&L -0.8.
    #   BTC: buy 0.01 @ 60000 → fee 2.4, cash 397.6, equity 997.6 → P&L -2.4;
    #        sell 0.01 @ 61000 → fee 2.44, cash 1005.16 → P&L 5.16.
    _seed_wallet(
        home,
        "kraken",
        [
            _fill(coid="kbtc-1", pair=KBTC["pair"], side="buy", qty="0.01", price="60000", ts_ms=2_000),
            _fill(coid="sui-1", pair=SUI["pair"], side="buy", qty="100", price="2", ts_ms=2_500),
            _fill(coid="kbtc-2", pair=KBTC["pair"], side="sell", qty="0.01", price="61000", ts_ms=3_000),
        ],
    )
    app = _build_app(home, bootstrap_token="boot-chart-one-venue")
    headers = _session_headers(app, "boot-chart-one-venue")
    _s1, _f1, sui = _get_chart(app, headers, venue=SUI["venue"], pair=SUI["pair"])
    _s2, _f2, btc = _get_chart(app, headers, venue=KBTC["venue"], pair=KBTC["pair"])

    assert (_s1, _s2) == (200, 200), (sui, btc)
    assert (sui["pair"], sui["pack_id"]) == ("SUIUSD", "chart-sui")
    assert sui["pnl"] == [{"ts_ms": 2_500, "value": "-0.8"}]
    assert sui["marks"] == [{"ts_ms": 2_500, "price": "2"}]
    assert sui["position"] == [
        {"ts_ms": 1_700_000_000_000, "qty": "0"},
        {"ts_ms": 1_700_003_600_000, "qty": "100"},
    ]
    assert (btc["pair"], btc["pack_id"]) == ("BTCUSD", "chart-kraken-btc")
    assert btc["pnl"] == [{"ts_ms": 2_000, "value": "-2.4"}, {"ts_ms": 3_000, "value": "5.16"}]
    assert btc["marks"] == [{"ts_ms": 2_000, "price": "60000"}, {"ts_ms": 3_000, "price": "61000"}]
    assert btc["position"] == [
        {"ts_ms": 1_700_000_000_000, "qty": "0"},
        {"ts_ms": 1_700_003_600_000, "qty": "0.01"},
        {"ts_ms": 1_700_007_200_000, "qty": "0"},
    ]


def test_chart_for_a_disarmed_strategy_is_a_400_not_its_old_series(home: Path) -> None:
    """After SUI's run is stopped, its market is refused; BTC still draws its own."""
    _seed_two_strategies(home)
    assert PaperService(home=home).disarm(venue=SUI["venue"], pair=SUI["pair"]).ok is True
    app = _build_app(home, bootstrap_token="boot-chart-disarmed")
    headers = _session_headers(app, "boot-chart-disarmed")
    status, flat, body = _get_chart(app, headers, venue=SUI["venue"], pair=SUI["pair"])
    btc_status, _flat, btc = _get_chart(app, headers, venue=BTC["venue"], pair=BTC["pair"])

    assert status == 400, body
    assert _no_store(flat)
    assert body == {
        "schema_version": "1",
        "code": "not_armed",
        "detail": "No strategy is armed on this venue and pair.",
    }
    assert btc_status == 200, btc
    assert btc["pair"] == BTC["pair"]
    assert btc["pnl"] == [{"ts_ms": 2_000, "value": "-0.5"}]
