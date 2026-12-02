"""The next-entry size preview equals what the paper tick sizes on the next bar.

``GET /api/v1/paper/size-preview`` tells a person, before a bar comes, how
much the next paper entry would buy and whether the tick would skip it. It
calls ``run._fundable_entry_qty`` (a read-only import from the tick) with:

  * the budget the tick uses for a paper arm: free quote cash in the paper
    wallet times the arm's cap / 100 (for a wallet the tick has not seeded
    yet, the starting cash it seeds);
  * pair rules from the tick's own offline provider,
    ``application.paper.build_paper_rules_provider`` (moved from ``cli``,
    which re-exports it);
  * the newest closed bar in the local candle cache, never a fetch;

and applies the tick's two entry gates in order: a budget below
``min_notional`` is ``insufficient_cash`` (the tick never sizes it), and a
sized quantity below ``min_quantity`` or quantity x close below
``min_notional`` is ``minimum_not_met``.

The equality is pinned against the real tick, not a copy of it: each case
arms a strategy through ``PaperService.arm``, saves fixture candles in the
candle cache, reads the preview, then runs the CLI's own offline tick
(``krellbot tick --offline-candles`` over that same cache file) with a spy on
``run._fundable_entry_qty``. The spy's inputs and result, the journal's
``entry_qty`` and the paper wallet's fill must equal the preview in Decimal.

Candles and instrument rules are fixture data under an isolated home; no
exchange, key or network is touched, and nothing here is market performance.
"""

from __future__ import annotations

import ipaddress
import json
import socket
from decimal import Decimal
from pathlib import Path

import pytest

from krellbot import cli as kb_cli
from krellbot import run as kb_run
from krellbot.application import paper as paper_app
from krellbot.application.paper import PaperService, build_paper_rules_provider
from krellbot.application.strategy import StrategyDraftService
from krellbot.data.cache import cache_path, write_cache
from krellbot.data.instruments import InstrumentMetadataError, InstrumentRulesSnapshot, InstrumentRulesV1
from krellbot.pack.model import Candle
from krellbot.venues.paper import default_rules
from tests.test_ns06_api import TEST_PORT, _build_app, _do_bootstrap, asgi_call

pytestmark = pytest.mark.usefixtures("fresh_keyring")

ROUTE = "/api/v1/paper/size-preview"
HOUR_MS = 3_600_000
T0_MS = 1_704_067_200_000  # 2024-01-01T00:00:00Z, the fixture bars' first open
# One minute after the second fixture bar closed: both bars are closed, none forming.
NOW_S = (T0_MS + 2 * HOUR_MS) // 1000 + 60
BODY_KEYS = {
    "schema_version",
    "mode",
    "venue",
    "pair",
    "pack_id",
    "base",
    "quote",
    "state",
    "cap_pct",
    "free_cash",
    "budget",
    "close",
    "close_ts_ms",
    "qty",
    "notional",
    "min_quantity",
    "min_notional",
    "quantity_increment",
    "price_increment",
    "would_skip",
}


# ---- fixtures: rules, candles, an arm ------------------------------------------


def _rules(
    home: Path,
    venue: str,
    pair: str,
    *,
    min_quantity: str,
    min_notional: str,
    quantity_increment: str,
    price_increment: str,
) -> None:
    """A fixture instrument snapshot record, as the tick's provider reads it offline."""

    base, quote = paper_app.base_quote(pair)
    record = InstrumentRulesV1(
        schema_version="1",
        venue=venue,
        canonical_pair=pair,
        venue_symbol=pair,
        base_asset=base,
        quote_asset=quote,
        min_quantity=min_quantity,
        min_notional=min_notional,
        quantity_increment=quantity_increment,
        price_increment=price_increment,
        source={
            "endpoint": "fixture://entry-size-preview",
            "retrieved_at": "2024-01-01T00:00:00Z",
            "source_version": "fixture",
            "payload_sha256": "0" * 64,
        },
        usable_until="2099-01-01T00:00:00Z",
    )
    InstrumentRulesSnapshot(home).write({venue: {pair: record}})


def _bar(index: int, close: str) -> Candle:
    c = Decimal(close)
    return Candle(T0_MS + index * HOUR_MS, c, c, c, c, Decimal(100))


def _cache(home: Path, venue: str, pair: str, *closes: str, forming: str | None = None) -> Path:
    """Save fixture bars in the candle cache; ``forming`` adds a bar still open at ``NOW_S``."""

    bars = [_bar(i, close) for i, close in enumerate(closes)]
    if forming is not None:
        bars.append(_bar(len(closes), forming))
    write_cache(home, venue, pair, "1h", bars)
    return cache_path(home, venue, pair, "1h")


def _pack(venue: str, pair: str, *, cap: str, pack_id: str = "size-preview") -> dict:
    """Buys when the close is above its two-bar average: every fixture series ends on a rise."""

    return {
        "schema_version": 1,
        "id": pack_id,
        "version": "1.0.0",
        "label": "Size preview",
        "author": "krellbot tests",
        "timeframe": "1h",
        "indicators": {"sma2": {"fn": "sma", "src": "close", "len": 2}},
        "entry": ["close", ">", "sma2"],
        "exit": ["close", "<", "sma2"],
        "risk": {"max_account_pct": int(cap) if cap.isdigit() else float(cap), "stop": {"type": "pct", "pct": 5}},
        "markets": [{"venue": venue, "pair": pair}],
    }


def _arm(home: Path, venue: str, pair: str, *, balance: str, cap: str) -> None:
    packs = home / "packs"
    packs.mkdir(parents=True, exist_ok=True)
    path = packs / f"size-preview-{venue}.json"
    path.write_text(json.dumps(_pack(venue, pair, cap=cap)), encoding="utf-8")
    result = PaperService(home=home).arm(path, venue=venue, mode="paper", paper_balance=Decimal(balance))
    assert result.ok, result.message


def _wallet(home: Path, venue: str) -> dict:
    path = home / "run" / f"paper-{venue}.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def _tick_records(home: Path) -> list[dict]:
    records: list[dict] = []
    for path in sorted((home / "journal").glob("*.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                record = json.loads(line)
                if record.get("kind") == "tick":
                    records.append(record)
    return records


def _fail(*_args, **_kwargs):
    pytest.fail("the size preview or the offline tick reached for the network")


class _FailingTransport:
    """A transport that fails the test if anything calls it."""

    def get(self, *args, **kwargs):
        _fail()

    def post(self, *args, **kwargs):
        _fail()


def _is_loopback(host: object) -> bool:
    """Whether ``host`` is a loopback IP literal (``127.0.0.1``, ``::1``)."""

    if not isinstance(host, str):
        return False
    try:
        return ipaddress.ip_address(host.split("%", 1)[0]).is_loopback
    except ValueError:
        return False


def _no_outbound_network(monkeypatch) -> None:
    """Fail the test on any name lookup, HTTP request or connection that leaves the machine.

    A connection to a loopback IP literal is the one exception. The test's
    ASGI helper (``tests/test_ns06_api.asgi_call``) runs each request under
    ``asyncio.run``, and the event loop builds its self-pipe with
    ``socket.socketpair()``. Where the OS has no native socketpair (Windows,
    as on CI), Python's fallback connects a TCP socket to its own listener on
    127.0.0.1. That is the loop's plumbing, not the preview reaching out, so
    it stays allowed. Everything the preview could use to reach a venue still
    fails: DNS, ``socket.create_connection``, ``http.client``, ``urllib`` and
    any connect to a non-loopback address.
    """

    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex

    def connect(sock, address):
        if not (isinstance(address, tuple) and _is_loopback(address[0])):
            _fail()
        return real_connect(sock, address)

    def connect_ex(sock, address):
        if not (isinstance(address, tuple) and _is_loopback(address[0])):
            _fail()
        return real_connect_ex(sock, address)

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", connect_ex)
    monkeypatch.setattr(socket, "getaddrinfo", _fail)
    monkeypatch.setattr(socket, "create_connection", _fail)
    monkeypatch.setattr("http.client.HTTPConnection.connect", _fail)
    monkeypatch.setattr("urllib.request.urlopen", _fail)


def _real_tick(home: Path, venue: str, csv: Path, monkeypatch) -> list[tuple]:
    """Run the CLI's offline paper tick over ``csv``; return each sizing call it made.

    Each call is ``(budget, close_price, rules, fee_bps, qty)``: the tick's own
    inputs to ``run._fundable_entry_qty`` and what it returned.
    """

    calls: list[tuple] = []
    sizing = kb_run._fundable_entry_qty

    def spy(budget, *, close_price, rules, fee_bps):
        qty = sizing(budget, close_price=close_price, rules=rules, fee_bps=fee_bps)
        calls.append((budget, close_price, rules, fee_bps, qty))
        return qty

    monkeypatch.setattr(kb_run, "_fundable_entry_qty", spy)
    monkeypatch.setattr(kb_run, "_now_seconds", lambda: float(NOW_S))
    rc = kb_cli._tick_one_venue(home, venue, offline=csv, fetch=_fail, transport=_FailingTransport())
    assert rc == 0
    return calls


def _armed_preview(home: Path, venue: str, pair: str) -> dict:
    return paper_app.project_armed_size_preview(home, venue=venue, pair=pair, now=NOW_S)


def _assert_preview_is_the_tick(home: Path, venue: str, preview: dict, calls: list[tuple]) -> None:
    """The preview's figures are the tick's own, digit for digit."""

    assert set(preview) == BODY_KEYS
    assert preview["state"] == "sized"
    entries = [f for f in _wallet(home, venue).get("recent_fills", []) if f["side"] == "buy"]
    (tick,) = _tick_records(home)
    if preview["would_skip"] == "insufficient_cash":
        # The tick's first gate: it never sizes, and nothing is bought.
        assert calls == []
        assert preview["qty"] is None and preview["notional"] is None
        assert Decimal(preview["budget"]) < Decimal(preview["min_notional"])
        assert entries == [] and Decimal(tick["detail"]["entry_qty"]) == 0
        return

    ((budget, close, rules, fee_bps, qty),) = calls
    assert fee_bps == kb_run._fee_bps_for_venue(venue)
    assert preview["budget"] == format(budget, "f")
    assert preview["close"] == format(close, "f")
    assert preview["close_ts_ms"] == T0_MS + HOUR_MS
    assert preview["min_quantity"] == format(rules.ordermin, "f")
    assert preview["min_notional"] == format(rules.costmin, "f")
    assert preview["quantity_increment"] == format(Decimal(1).scaleb(-rules.lot_decimals), "f")
    assert preview["price_increment"] == format(Decimal(1).scaleb(-rules.price_decimals), "f")
    assert preview["qty"] == format(qty, "f")
    # The notional the tick checks against min_notional: quantity x the close it sized from.
    assert Decimal(preview["notional"]) == qty * close

    if preview["would_skip"] == "minimum_not_met":
        assert entries == [] and Decimal(tick["detail"]["entry_qty"]) == 0
        return
    assert preview["would_skip"] is None
    (fill,) = entries
    assert Decimal(fill["qty"]) == Decimal(preview["qty"])
    assert Decimal(tick["detail"]["entry_qty"]) == Decimal(preview["qty"])
    # The wallet paid what the budget allows: fill notional plus its fee.
    spent = Decimal(fill["qty"]) * Decimal(fill["price"]) + Decimal(fill["fee"])
    assert spent <= Decimal(preview["budget"])


# ---- the preview equals the tick on fixture bars --------------------------------

# SOLUSD on kraken (40 bps), budget 1000 x 10% = 100, close 151.77. The buy price
# is 151.77 x 1.0005 rounded down to the 0.01 price step, 151.84; 100 / (151.84 x
# 1.004) rounds down to the 0.001 lot, 0.655, whose notional x close is 99.40935.
SOL = {"venue": "kraken", "pair": "SOLUSD", "quantity_increment": "0.001", "price_increment": "0.01"}
SOL_CASES = [
    pytest.param("0.01", "1", None, id="increment-rounding"),
    pytest.param("1", "1", "minimum_not_met", id="qty-below-min-quantity"),
    pytest.param("0.655", "1", None, id="qty-exactly-at-min-quantity"),
    pytest.param("0.656", "1", "minimum_not_met", id="qty-one-lot-below-min-quantity"),
    pytest.param("0.01", "99.40935", None, id="notional-exactly-at-min-notional"),
    pytest.param("0.01", "99.40936", "minimum_not_met", id="notional-just-below-min-notional"),
    pytest.param("0.01", "100", "minimum_not_met", id="budget-exactly-at-min-notional"),
    pytest.param("0.01", "100.01", "insufficient_cash", id="budget-below-min-notional"),
]


@pytest.mark.parametrize(("min_quantity", "min_notional", "would_skip"), SOL_CASES)
def test_preview_equals_the_tick_sizing_and_skips_exactly_when_the_tick_does(
    home: Path, monkeypatch, min_quantity: str, min_notional: str, would_skip: str | None
) -> None:
    _rules(
        home,
        SOL["venue"],
        SOL["pair"],
        min_quantity=min_quantity,
        min_notional=min_notional,
        quantity_increment=SOL["quantity_increment"],
        price_increment=SOL["price_increment"],
    )
    _arm(home, "kraken", "SOLUSD", balance="1000", cap="10")
    csv = _cache(home, "kraken", "SOLUSD", "149", "151.77")

    preview = _armed_preview(home, "kraken", "SOLUSD")
    assert preview["would_skip"] == would_skip
    assert preview["budget"] == "100"
    if would_skip != "insufficient_cash":
        assert preview["qty"] == "0.655"
        assert preview["notional"] == "99.40935"

    calls = _real_tick(home, "kraken", csv, monkeypatch)
    _assert_preview_is_the_tick(home, "kraken", preview, calls)


def test_preview_with_the_built_in_suiusd_rules_equals_the_tick(home: Path, monkeypatch) -> None:
    """No snapshot record: SUIUSD takes the venue's built-in rules, in the preview as in the tick."""

    _arm(home, "kraken", "SUIUSD", balance="250", cap="25")
    csv = _cache(home, "kraken", "SUIUSD", "1.1", "1.2345")

    preview = _armed_preview(home, "kraken", "SUIUSD")
    rules = default_rules("SUIUSD")
    assert (preview["min_quantity"], preview["min_notional"]) == (format(rules.ordermin, "f"), "0.5")
    assert (preview["quantity_increment"], preview["price_increment"]) == ("0.00001", "0.0001")
    assert preview["would_skip"] is None

    _assert_preview_is_the_tick(home, "kraken", preview, _real_tick(home, "kraken", csv, monkeypatch))


def test_preview_seeds_a_usdt_wallet_and_uses_the_venue_fee_like_the_tick(home: Path, monkeypatch) -> None:
    """Binance seeds USDT and charges 10 bps; BTC sizes to the 0.00001 lot."""

    _rules(
        home,
        "binance",
        "BTCUSDT",
        min_quantity="0.00001",
        min_notional="5",
        quantity_increment="0.00001",
        price_increment="0.01",
    )
    _arm(home, "binance", "BTCUSDT", balance="1000", cap="10")
    csv = _cache(home, "binance", "BTCUSDT", "66990.5", "67012.37")
    assert not (home / "run" / "paper-binance.json").exists()

    preview = _armed_preview(home, "binance", "BTCUSDT")
    assert (preview["quote"], preview["free_cash"], preview["budget"]) == ("USDT", "1000", "100")
    assert preview["would_skip"] is None

    _assert_preview_is_the_tick(home, "binance", preview, _real_tick(home, "binance", csv, monkeypatch))


def test_preview_sizes_from_the_wallets_free_cash_not_the_starting_cash(home: Path, monkeypatch) -> None:
    """A wallet the tick already seeded is read as it stands: its free quote cash, times the cap."""

    _rules(
        home,
        "kraken",
        "SOLUSD",
        min_quantity="0.01",
        min_notional="1",
        quantity_increment="0.001",
        price_increment="0.01",
    )
    _arm(home, "kraken", "SOLUSD", balance="1000", cap="10")
    wallet = {
        "venue": "kraken",
        "balances": {"USD": "987.6543", "SOL": "0"},
        "open_orders": [],
        "recent_fills": [],
        "seeded": True,
    }
    (home / "run" / "paper-kraken.json").write_text(json.dumps(wallet), encoding="utf-8")
    csv = _cache(home, "kraken", "SOLUSD", "149", "151.77")

    preview = _armed_preview(home, "kraken", "SOLUSD")
    assert (preview["free_cash"], preview["budget"]) == ("987.6543", "98.76543")

    _assert_preview_is_the_tick(home, "kraken", preview, _real_tick(home, "kraken", csv, monkeypatch))


def test_preview_drops_a_forming_bar_like_the_tick_signal_reader(home: Path, monkeypatch) -> None:
    """A bar still open at the preview's clock is not the close; the last closed bar is, as for the tick."""

    _rules(
        home,
        "kraken",
        "SOLUSD",
        min_quantity="0.01",
        min_notional="1",
        quantity_increment="0.001",
        price_increment="0.01",
    )
    _arm(home, "kraken", "SOLUSD", balance="1000", cap="10")
    # The forming bar repeats the close so the wallet's forming-bar fill price stays the sized one.
    csv = _cache(home, "kraken", "SOLUSD", "149", "151.77", forming="151.77")
    preview = _armed_preview(home, "kraken", "SOLUSD")
    assert preview["close_ts_ms"] == T0_MS + HOUR_MS

    _assert_preview_is_the_tick(home, "kraken", preview, _real_tick(home, "kraken", csv, monkeypatch))


# ---- states that cannot size -----------------------------------------------------


def test_no_cached_close_is_a_plain_no_price_state_and_nothing_is_fetched(home: Path, monkeypatch) -> None:
    _arm(home, "kraken", "SUIUSD", balance="250", cap="25")
    _no_outbound_network(monkeypatch)

    preview = _armed_preview(home, "kraken", "SUIUSD")

    assert preview["state"] == "no_price"
    assert (preview["close"], preview["qty"], preview["notional"], preview["would_skip"]) == (None,) * 4
    # What is known without a price still shows: the budget and the venue minimums.
    assert (preview["budget"], preview["min_quantity"], preview["min_notional"]) == ("62.5", "5", "0.5")
    assert not (home / "cache").joinpath("kraken__SUIUSD__1h.csv").exists()


def test_rules_not_on_file_is_no_rules_and_the_snapshot_is_never_refreshed(home: Path, monkeypatch) -> None:
    monkeypatch.setattr("krellbot.data.instruments.ensure_instrument_rules", _fail)
    _arm(home, "kraken", "SOLUSD", balance="1000", cap="10")
    _cache(home, "kraken", "SOLUSD", "149", "151.77")

    preview = _armed_preview(home, "kraken", "SOLUSD")

    assert preview["state"] == "no_rules"
    assert preview["close"] == "151.77"
    assert (preview["qty"], preview["min_quantity"], preview["would_skip"]) == (None, None, None)


def test_a_market_with_no_paper_arm_is_not_armed(home: Path) -> None:
    preview = _armed_preview(home, "kraken", "SOLUSD")
    assert set(preview) == BODY_KEYS
    assert (preview["state"], preview["pack_id"], preview["budget"]) == ("not_armed", None, None)


# ---- the moved rules provider and its cli re-export -------------------------------


def test_cli_re_exports_the_application_rules_provider(home: Path) -> None:
    """``krellbot.cli._build_paper_rules_provider`` is the application helper itself."""

    assert kb_cli._build_paper_rules_provider is build_paper_rules_provider
    provider = kb_cli._build_paper_rules_provider(home, "kraken")
    assert provider("SUIUSD") == default_rules("SUIUSD")
    with pytest.raises(InstrumentMetadataError) as refused:
        provider("SOLUSD")
    assert refused.value.code == "metadata_unavailable"
    _rules(
        home,
        "kraken",
        "SOLUSD",
        min_quantity="0.01",
        min_notional="1",
        quantity_increment="0.001",
        price_increment="0.01",
    )
    rules = kb_cli._build_paper_rules_provider(home, "kraken")("SOLUSD")
    assert (rules.ordermin, rules.costmin, rules.lot_decimals, rules.price_decimals) == (
        Decimal("0.01"),
        Decimal(1),
        3,
        2,
    )


# ---- the route: gate, request shapes, no arm, no network ---------------------------


def _session(app) -> str:
    _do_bootstrap(app, token="boot-test-token")
    return next(iter(app.state.krellbot.sessions))


def _get(app, query: str, *, session: str | None, origin: str | None = None):
    headers = [("Host", f"127.0.0.1:{TEST_PORT}")]
    if session is not None:
        headers.append(("Cookie", f"krellbot_session={session}"))
    if origin is not None:
        headers.append(("Origin", origin))
    return asgi_call(app, method="GET", path=f"{ROUTE}?{query}" if query else ROUTE, headers=headers)


def _home_files(home: Path) -> dict:
    """Bytes and nanosecond mtimes of everything under the home, directories included."""

    return {
        str(path.relative_to(home)): (path.read_bytes() if path.is_file() else None, path.stat().st_mtime_ns)
        for path in [home, *sorted(home.rglob("*"))]
    }


def _app(home: Path):
    app = _build_app(home)
    app.state.krellbot.clock = lambda: NOW_S
    return app


def _runnable_revision(home: Path, venue: str, pair: str, *, cap: str = "10") -> str:
    drafts = StrategyDraftService(home=home)
    revision_id = drafts.create(_pack(venue, pair, cap=cap, pack_id="draft-preview"))["revision_id"]
    assert drafts.validate(revision_id)["runnable"] is True
    return revision_id


def test_route_is_gated_like_the_other_paper_reads(home: Path) -> None:
    app = _app(home)
    status, _h, raw, _c = _get(app, "venue=kraken&pair=SOLUSD", session=None)
    assert (status, json.loads(raw)) == (403, {"detail": "session required"})
    status, _h, raw, _c = _get(app, "venue=kraken&pair=SOLUSD", session="invented")
    assert (status, json.loads(raw)) == (403, {"detail": "session required"})
    session = _session(app)
    status, _h, raw, _c = _get(app, "venue=kraken&pair=SOLUSD", session=session, origin="https://evil.example")
    assert (status, json.loads(raw)) == (403, {"detail": "origin not loopback"})
    status, headers, raw, _c = _get(app, "venue=kraken&pair=SOLUSD", session=session)
    assert status == 200 and json.loads(raw)["state"] == "not_armed"
    assert [v for k, v in headers if k.lower() == "cache-control"] == ["no-store"]


BAD_REQUESTS = [
    pytest.param("", "invalid_venue", id="nothing"),
    pytest.param("pair=SOLUSD", "invalid_venue", id="no-venue"),
    pytest.param("venue=nowhere&pair=SOLUSD", "invalid_venue", id="unknown-venue"),
    pytest.param("venue=..%2Fkraken&pair=SOLUSD", "invalid_venue", id="venue-path"),
    pytest.param("venue=kraken", "invalid_request", id="venue-only"),
    pytest.param("venue=kraken&pair=..%2F..%2Fconfig", "invalid_pair", id="pair-path"),
    pytest.param("venue=kraken&pair=sol%20usd", "invalid_pair", id="pair-space"),
    pytest.param(f"venue=kraken&pair=SOLUSD&revision_id={'a' * 64}", "invalid_request", id="pair-and-revision"),
    pytest.param("venue=kraken&pair=SOLUSD&paper_balance=10", "invalid_request", id="pair-and-balance"),
    pytest.param(f"venue=kraken&revision_id={'a' * 64}", "invalid_request", id="revision-without-balance"),
    pytest.param("venue=kraken&paper_balance=10", "invalid_request", id="balance-without-revision"),
    pytest.param("venue=kraken&revision_id=..%2Fx&paper_balance=10", "invalid_revision", id="revision-path"),
    pytest.param(f"venue=kraken&revision_id={'A' * 64}&paper_balance=10", "invalid_revision", id="revision-case"),
    pytest.param(f"venue=kraken&revision_id={'a' * 64}&paper_balance=1e3", "invalid_balance", id="balance-exponent"),
    pytest.param(f"venue=kraken&revision_id={'a' * 64}&paper_balance=-5", "invalid_balance", id="balance-negative"),
    pytest.param(f"venue=kraken&revision_id={'a' * 64}&paper_balance=0", "invalid_balance", id="balance-zero"),
    pytest.param(f"venue=kraken&revision_id={'a' * 64}&paper_balance=NaN", "invalid_balance", id="balance-nan"),
    pytest.param(f"venue=kraken&revision_id={'a' * 64}&paper_balance={'9' * 40}", "invalid_balance", id="balance-huge"),
    pytest.param(f"venue=kraken&revision_id={'a' * 64}&paper_balance=10", "draft_not_found", id="revision-unknown"),
]


@pytest.mark.parametrize(("query", "code"), BAD_REQUESTS)
def test_bad_requests_are_400_in_the_house_shape_with_no_exception_text(home: Path, query: str, code: str) -> None:
    app = _app(home)
    session = _session(app)
    before = _home_files(home)
    status, headers, raw, _c = _get(app, query, session=session)
    body = json.loads(raw)
    assert status == 400
    assert set(body) == {"schema_version", "code", "detail"}
    assert body["code"] == code
    assert "Traceback" not in body["detail"] and "Error" not in body["detail"]
    assert [v for k, v in headers if k.lower() == "cache-control"] == ["no-store"]
    assert _home_files(home) == before


def test_a_revision_not_validated_or_without_a_market_on_the_venue_is_a_400(home: Path) -> None:
    drafts = StrategyDraftService(home=home)
    draft = drafts.create(_pack("kraken", "SOLUSD", cap="10", pack_id="unvalidated"))["revision_id"]
    runnable = _runnable_revision(home, "kraken", "SOLUSD")
    app = _app(home)
    session = _session(app)
    status, _h, raw, _c = _get(app, f"venue=kraken&revision_id={draft}&paper_balance=10", session=session)
    assert (status, json.loads(raw)["code"]) == (400, "draft_not_runnable")
    status, _h, raw, _c = _get(app, f"venue=coinbase&revision_id={runnable}&paper_balance=10", session=session)
    assert (status, json.loads(raw)["code"]) == (400, "pack_has_no_market")


def _tripwires(monkeypatch) -> None:
    """Anything that would arm, build a venue or reach the network fails the test.

    The event loop takes the fallback socketpair, as it does on Windows, so
    every OS runs the loopback connect ``_no_outbound_network`` must allow.
    """

    fallback = getattr(socket, "_fallback_socketpair", None)
    if fallback is not None:
        monkeypatch.setattr(socket, "socketpair", fallback)
    _no_outbound_network(monkeypatch)
    monkeypatch.setattr(kb_cli, "_default_transport", lambda: _FailingTransport())
    monkeypatch.setattr("krellbot.data.instruments.ensure_instrument_rules", _fail)
    monkeypatch.setattr("krellbot.venues.paper.PaperVenue.__init__", _fail)
    monkeypatch.setattr("krellbot.run.arm_pack", _fail)
    monkeypatch.setattr("krellbot.application.paper.PaperService.arm", _fail)


def test_armed_run_preview_over_the_route_arms_nothing_writes_nothing_and_never_fetches(
    home: Path, monkeypatch
) -> None:
    _rules(
        home,
        "kraken",
        "SOLUSD",
        min_quantity="0.01",
        min_notional="1",
        quantity_increment="0.001",
        price_increment="0.01",
    )
    _arm(home, "kraken", "SOLUSD", balance="1000", cap="10")
    _cache(home, "kraken", "SOLUSD", "149", "151.77")
    app = _app(home)
    session = _session(app)
    _tripwires(monkeypatch)
    before = _home_files(home)

    for _ in range(2):
        status, _h, raw, _c = _get(app, "venue=kraken&pair=SOLUSD", session=session)
        assert status == 200
        body = json.loads(raw)
        assert body == _armed_preview(home, "kraken", "SOLUSD")
        assert (body["state"], body["qty"], body["notional"], body["would_skip"]) == (
            "sized",
            "0.655",
            "99.40935",
            None,
        )
        assert (body["mode"], body["pack_id"], body["base"], body["quote"]) == ("paper", "size-preview", "SOL", "USD")
        assert _home_files(home) == before
    assert not (home / "run" / "paper-kraken.json").exists()


def test_unarmed_strategy_preview_sizes_the_first_entry_and_arms_nothing(home: Path, monkeypatch) -> None:
    """The arm form's preview: a saved strategy and a typed balance, sized as its first tick would."""

    _rules(
        home,
        "kraken",
        "SOLUSD",
        min_quantity="0.01",
        min_notional="1",
        quantity_increment="0.001",
        price_increment="0.01",
    )
    _cache(home, "kraken", "SOLUSD", "149", "151.77")
    revision_id = _runnable_revision(home, "kraken", "SOLUSD")
    app = _app(home)
    session = _session(app)
    _tripwires(monkeypatch)
    before = _home_files(home)

    status, _h, raw, _c = _get(app, f"venue=kraken&revision_id={revision_id}&paper_balance=1000", session=session)
    assert status == 200
    body = json.loads(raw)
    assert set(body) == BODY_KEYS
    assert (body["pair"], body["pack_id"], body["cap_pct"]) == ("SOLUSD", "draft-preview", "10")
    assert (body["free_cash"], body["budget"], body["qty"], body["would_skip"]) == ("1000", "100", "0.655", None)
    assert _home_files(home) == before
    assert not (home / "config.json").exists() or json.loads((home / "config.json").read_text())["armed"] == []


def test_unarmed_strategy_preview_equals_its_first_tick_once_armed(home: Path, monkeypatch) -> None:
    """Arming afterwards with the same balance, the first tick sizes exactly what the arm form showed."""

    _rules(
        home,
        "kraken",
        "SOLUSD",
        min_quantity="0.01",
        min_notional="1",
        quantity_increment="0.001",
        price_increment="0.01",
    )
    csv = _cache(home, "kraken", "SOLUSD", "149", "151.77")
    revision_id = _runnable_revision(home, "kraken", "SOLUSD")
    _path, pack = StrategyDraftService(home=home).pack_for_arm(revision_id)
    shown = paper_app.project_pack_size_preview(home, venue="kraken", pack=pack, paper_balance=Decimal(1000), now=NOW_S)

    result = PaperService(home=home).arm(_path, venue="kraken", mode="paper", paper_balance=Decimal(1000))
    assert result.ok, result.message
    armed = _armed_preview(home, "kraken", "SOLUSD")
    assert {k: v for k, v in shown.items() if k != "pack_id"} == {k: v for k, v in armed.items() if k != "pack_id"}
    _assert_preview_is_the_tick(home, "kraken", shown, _real_tick(home, "kraken", csv, monkeypatch))


def test_unarmed_strategy_on_a_market_already_armed_says_so(home: Path) -> None:
    _arm(home, "kraken", "SOLUSD", balance="1000", cap="10")
    revision_id = _runnable_revision(home, "kraken", "SOLUSD")
    app = _app(home)
    session = _session(app)
    status, _h, raw, _c = _get(app, f"venue=kraken&revision_id={revision_id}&paper_balance=500", session=session)
    assert status == 200
    body = json.loads(raw)
    assert (body["state"], body["budget"], body["qty"]) == ("already_armed", None, None)


def test_paper_details_keeps_its_pinned_shape(home: Path) -> None:
    """The preview is its own route: ``/api/v1/paper/details`` gains no field."""

    _arm(home, "kraken", "SUIUSD", balance="250", cap="25")
    app = _app(home)
    session = _session(app)
    status, _h, raw, _c = asgi_call(
        app,
        method="GET",
        path="/api/v1/paper/details",
        headers=[("Host", f"127.0.0.1:{TEST_PORT}"), ("Cookie", f"krellbot_session={session}")],
    )
    assert status == 200
    assert set(json.loads(raw)) == {
        "schema_version",
        "armed",
        "venue",
        "pair",
        "pack_id",
        "starting_cash",
        "risk_cap_pct",
        "resting_stop",
    }
