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

import dataclasses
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
from krellbot.config import ArmedPack, Config, load_config, save_config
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
    "earlier_runs",
    "if_earlier_runs_buy",
}
# The tick's own sizing, kept before any test wraps it in a spy.
_TICK_SIZING = kb_run._fundable_entry_qty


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
    usable_until: str = "2099-01-01T00:00:00Z",
) -> None:
    """Add a fixture instrument snapshot record, as the tick's provider reads it offline."""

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
        usable_until=usable_until,
    )
    path = home / "run" / "instrument-rules.json"
    body = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"schema_version": "1", "records": {}}
    if not body["records"]:
        InstrumentRulesSnapshot(home).write({venue: {pair: record}})
        return
    body["records"].setdefault(venue, {})[pair] = dataclasses.asdict(record)
    path.write_text(json.dumps(body, sort_keys=True), encoding="utf-8")


def _sol_like_rules(home: Path, venue: str, pair: str, *, min_notional: str = "1") -> None:
    """The kraken SOLUSD fixture rules: a 0.001 lot, a 0.01 price step, minimum 0.01."""

    _rules(
        home,
        venue,
        pair,
        min_quantity="0.01",
        min_notional=min_notional,
        quantity_increment="0.001",
        price_increment="0.01",
    )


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


def _arm(home: Path, venue: str, pair: str, *, balance: str, cap: str, pack_id: str = "size-preview") -> None:
    packs = home / "packs"
    packs.mkdir(parents=True, exist_ok=True)
    path = packs / f"{pack_id}-{venue}-{pair}.json"
    path.write_text(json.dumps(_pack(venue, pair, cap=cap, pack_id=pack_id)), encoding="utf-8")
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


def _real_tick(home: Path, venue: str, csv: Path, monkeypatch, *, now: int = NOW_S) -> list[tuple]:
    """Run the CLI's offline paper tick over ``csv``; return each sizing call it made.

    Each call is ``(budget, close_price, rules, fee_bps, qty)``: the tick's own
    inputs to ``run._fundable_entry_qty`` and what it returned.
    """

    calls: list[tuple] = []

    def spy(budget, *, close_price, rules, fee_bps):
        qty = _TICK_SIZING(budget, close_price=close_price, rules=rules, fee_bps=fee_bps)
        calls.append((budget, close_price, rules, fee_bps, qty))
        return qty

    monkeypatch.setattr(kb_run, "_fundable_entry_qty", spy)
    monkeypatch.setattr(kb_run, "_now_seconds", lambda: float(now))
    rc = kb_cli._tick_one_venue(home, venue, offline=csv, fetch=_fail, transport=_FailingTransport())
    assert rc == 0
    return calls


def _armed_preview(home: Path, venue: str, pair: str, *, now: int = NOW_S) -> dict:
    return paper_app.project_armed_size_preview(home, venue=venue, pair=pair, now=now)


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


# ---- runs armed earlier on the same exchange size first (decision 21) -------------
#
# The tick sizes a venue's paper runs in arm (config) order, each from the cash
# the runs before it left on the same bar. The preview sizes a run both alone
# and as if every earlier run bought first. Same fixture bars for every pair:
# the offline tick replays one CSV for all of them.

LATER_S = NOW_S + 3600  # one bar later


def _two_runs_on_kraken(home: Path, *, first_min_notional: str = "1") -> Path:
    """kraken, one wallet: SOLUSD armed first with 1000 USD, then AVAXUSD with 600, each at cap 50.

    The tick seeds the venue's one wallet from the first paper arm only, so
    the wallet holds 1000 USD and the second arm's 600 is never seeded.
    """

    _sol_like_rules(home, "kraken", "SOLUSD", min_notional=first_min_notional)
    _sol_like_rules(home, "kraken", "AVAXUSD")
    _arm(home, "kraken", "SOLUSD", balance="1000", cap="50", pack_id="first-run")
    _arm(home, "kraken", "AVAXUSD", balance="600", cap="50", pack_id="second-run")
    _cache(home, "kraken", "AVAXUSD", "149", "151.77")
    return _cache(home, "kraken", "SOLUSD", "149", "151.77")


def _buys(home: Path, venue: str) -> dict[str, dict]:
    return {f["pair"]: f for f in _wallet(home, venue).get("recent_fills", []) if f["side"] == "buy"}


def test_a_later_run_is_sized_alone_and_after_every_earlier_run_buys_first_as_the_tick_sizes_it(
    home: Path, monkeypatch
) -> None:
    csv = _two_runs_on_kraken(home)
    first = _armed_preview(home, "kraken", "SOLUSD")
    second = _armed_preview(home, "kraken", "AVAXUSD")
    assert (first["earlier_runs"], first["if_earlier_runs_buy"]) == ([], None)
    assert (first["budget"], first["qty"], first["would_skip"]) == ("500", "3.279", None)
    # Alone, the second run would size from the whole wallet, like the first.
    assert (second["budget"], second["qty"], second["would_skip"]) == ("500", "3.279", None)
    assert second["earlier_runs"] == [
        {"pack_id": "first-run", "pair": "SOLUSD", "sizing": "buys", "spend": "499.87336"}
    ]
    after = second["if_earlier_runs_buy"]
    assert (after["free_cash"], after["budget"], after["qty"], after["would_skip"]) == (
        "500.12664",
        "250.06332",
        "1.640",
        None,
    )

    calls = _real_tick(home, "kraken", csv, monkeypatch)
    # Arm order: the first run sizes from the whole wallet, the second from what the first left.
    (budget_1, _c1, _r1, _f1, qty_1), (budget_2, close_2, _r2, _f2, qty_2) = calls
    assert (format(budget_1, "f"), format(qty_1, "f")) == (first["budget"], first["qty"])
    assert (format(budget_2, "f"), format(qty_2, "f")) == (after["budget"], after["qty"])
    assert Decimal(after["notional"]) == qty_2 * close_2
    buys = _buys(home, "kraken")
    assert Decimal(buys["SOLUSD"]["qty"]) == Decimal(first["qty"])
    assert Decimal(buys["AVAXUSD"]["qty"]) == Decimal(after["qty"])
    # The earlier run's spend is exactly what the wallet took for its fill.
    sol = buys["SOLUSD"]
    assert Decimal(sol["qty"]) * Decimal(sol["price"]) + Decimal(sol["fee"]) == Decimal(
        second["earlier_runs"][0]["spend"]
    )


def test_the_arm_form_counts_every_run_already_on_the_exchange_as_earlier(home: Path, monkeypatch) -> None:
    _sol_like_rules(home, "kraken", "SOLUSD")
    _sol_like_rules(home, "kraken", "AVAXUSD")
    _arm(home, "kraken", "SOLUSD", balance="1000", cap="50", pack_id="first-run")
    _cache(home, "kraken", "AVAXUSD", "149", "151.77")
    csv = _cache(home, "kraken", "SOLUSD", "149", "151.77")
    revision_id = _runnable_revision(home, "kraken", "AVAXUSD", cap="50")
    path, pack = StrategyDraftService(home=home).pack_for_arm(revision_id)

    shown = paper_app.project_pack_size_preview(home, venue="kraken", pack=pack, paper_balance=Decimal(1000), now=NOW_S)
    assert shown["earlier_runs"] == [{"pack_id": "first-run", "pair": "SOLUSD", "sizing": "buys", "spend": "499.87336"}]
    after = shown["if_earlier_runs_buy"]
    assert (after["budget"], after["qty"]) == ("250.06332", "1.640")

    assert PaperService(home=home).arm(path, venue="kraken", mode="paper", paper_balance=Decimal(1000)).ok
    calls = _real_tick(home, "kraken", csv, monkeypatch)
    budget, _close, _rules_used, _fee, qty = calls[-1]
    assert (format(budget, "f"), format(qty, "f")) == (after["budget"], after["qty"])
    assert Decimal(_buys(home, "kraken")["AVAXUSD"]["qty"]) == Decimal(after["qty"])


def test_an_earlier_run_the_tick_skips_spends_nothing(home: Path, monkeypatch) -> None:
    csv = _two_runs_on_kraken(home, first_min_notional="10000")
    second = _armed_preview(home, "kraken", "AVAXUSD")
    # It takes none of this run's cash, so it isn't named and there is no second figure.
    assert (second["earlier_runs"], second["if_earlier_runs_buy"], second["budget"]) == ([], None, "500")

    # The first run's budget is under its minimum notional: the tick never sizes it.
    ((budget, _close, _rules_used, _fee, qty),) = _real_tick(home, "kraken", csv, monkeypatch)
    assert (format(budget, "f"), format(qty, "f")) == (second["budget"], second["qty"])


def test_an_earlier_run_holding_a_position_cannot_buy_and_spends_nothing(home: Path, monkeypatch) -> None:
    _sol_like_rules(home, "kraken", "SOLUSD")
    _sol_like_rules(home, "kraken", "AVAXUSD")
    _arm(home, "kraken", "SOLUSD", balance="1000", cap="10", pack_id="first-run")
    csv = _cache(home, "kraken", "SOLUSD", "149", "151.77")
    assert len(_real_tick(home, "kraken", csv, monkeypatch)) == 1  # the first run buys and now holds
    _arm(home, "kraken", "AVAXUSD", balance="1000", cap="50", pack_id="second-run")
    _cache(home, "kraken", "AVAXUSD", "149", "151.77", "152.5")
    csv = _cache(home, "kraken", "SOLUSD", "149", "151.77", "152.5")

    second = _armed_preview(home, "kraken", "AVAXUSD", now=LATER_S)
    # A run that holds buys nothing first (its exit or stop can only free cash): not named.
    assert (second["earlier_runs"], second["if_earlier_runs_buy"]) == ([], None)

    ((budget, _close, _rules_used, _fee, qty),) = _real_tick(home, "kraken", csv, monkeypatch, now=LATER_S)
    assert (format(budget, "f"), format(qty, "f")) == (second["budget"], second["qty"])


@pytest.mark.parametrize("held", ["paused", "closed_by_operator"])
def test_an_earlier_run_whose_new_buys_are_held_spends_nothing_like_the_tick(
    home: Path, monkeypatch, held: str
) -> None:
    """Pause new buys, or Close position, suppresses the run's entries in the tick: it takes no cash."""

    csv = _two_runs_on_kraken(home)
    if held == "paused":
        assert PaperService(home=home).pause_entries(venue="kraken", pair="SOLUSD").ok
    else:
        config = load_config(home)
        config.armed[0] = dataclasses.replace(config.armed[0], closed_by_operator_at=NOW_S - 100)
        save_config(home, config)

    second = _armed_preview(home, "kraken", "AVAXUSD")
    assert (second["earlier_runs"], second["if_earlier_runs_buy"]) == ([], None)
    assert (second["budget"], second["qty"]) == ("500", "3.279")

    # The tick sizes only the second run, from the whole wallet.
    ((budget, _close, _rules_used, _fee, qty),) = _real_tick(home, "kraken", csv, monkeypatch)
    assert (format(budget, "f"), format(qty, "f")) == (second["budget"], second["qty"])
    assert set(_buys(home, "kraken")) == {"AVAXUSD"}


def test_an_earlier_run_on_another_quote_takes_none_of_this_runs_cash(home: Path, monkeypatch) -> None:
    _sol_like_rules(home, "kraken", "SOLUSD")
    _sol_like_rules(home, "kraken", "SOLEUR")
    _arm(home, "kraken", "SOLUSD", balance="1000", cap="50", pack_id="first-run")
    _arm(home, "kraken", "SOLEUR", balance="1000", cap="50", pack_id="second-run")
    wallet = {"venue": "kraken", "balances": {"USD": "1000", "EUR": "1000"}, "open_orders": [], "recent_fills": []}
    (home / "run" / "paper-kraken.json").write_text(json.dumps(wallet), encoding="utf-8")
    _cache(home, "kraken", "SOLEUR", "149", "151.77")
    csv = _cache(home, "kraken", "SOLUSD", "149", "151.77")

    second = _armed_preview(home, "kraken", "SOLEUR")
    assert (second["quote"], second["budget"], second["earlier_runs"], second["if_earlier_runs_buy"]) == (
        "EUR",
        "500",
        [],
        None,
    )
    (_first, (budget, _close, _rules_used, _fee, qty)) = _real_tick(home, "kraken", csv, monkeypatch)
    assert (format(budget, "f"), format(qty, "f")) == (second["budget"], second["qty"])


def test_an_earlier_run_is_charged_at_the_forming_bar_the_wallet_fills_at(home: Path, monkeypatch) -> None:
    """The tick sizes from the last closed close; the wallet fills at the bar still forming."""

    _sol_like_rules(home, "kraken", "SOLUSD")
    _sol_like_rules(home, "kraken", "AVAXUSD")
    _arm(home, "kraken", "SOLUSD", balance="1000", cap="50", pack_id="first-run")
    _arm(home, "kraken", "AVAXUSD", balance="600", cap="50", pack_id="second-run")
    _cache(home, "kraken", "AVAXUSD", "149", "151.77", forming="155")
    csv = _cache(home, "kraken", "SOLUSD", "149", "151.77", forming="155")

    second = _armed_preview(home, "kraken", "AVAXUSD")
    calls = _real_tick(home, "kraken", csv, monkeypatch)
    sol = _buys(home, "kraken")["SOLUSD"]
    debit = Decimal(sol["qty"]) * Decimal(sol["price"]) + Decimal(sol["fee"])
    assert second["earlier_runs"] == [
        {"pack_id": "first-run", "pair": "SOLUSD", "sizing": "buys", "spend": format(debit, "f")}
    ]
    assert second["earlier_runs"][0]["spend"] == "510.50453"
    after = second["if_earlier_runs_buy"]
    assert (format(calls[1][0], "f"), format(calls[1][4], "f")) == (after["budget"], after["qty"])


def test_earlier_runs_are_sized_in_arm_order(home: Path, monkeypatch) -> None:
    """Three runs at cap 30: each sizes from what the runs armed before it left."""

    for pair in ("SOLUSD", "AVAXUSD", "DOTUSD"):
        _sol_like_rules(home, "kraken", pair)
    _arm(home, "kraken", "SOLUSD", balance="1000", cap="30", pack_id="a-run")
    _arm(home, "kraken", "AVAXUSD", balance="1000", cap="30", pack_id="b-run")
    _arm(home, "kraken", "DOTUSD", balance="1000", cap="30", pack_id="c-run")
    _cache(home, "kraken", "AVAXUSD", "149", "151.77")
    _cache(home, "kraken", "DOTUSD", "149", "151.77")
    csv = _cache(home, "kraken", "SOLUSD", "149", "151.77")
    shown = {pair: _armed_preview(home, "kraken", pair) for pair in ("SOLUSD", "AVAXUSD", "DOTUSD")}

    assert shown["SOLUSD"]["earlier_runs"] == []
    assert [r["pack_id"] for r in shown["AVAXUSD"]["earlier_runs"]] == ["a-run"]
    assert [r["pack_id"] for r in shown["DOTUSD"]["earlier_runs"]] == ["a-run", "b-run"]
    calls = _real_tick(home, "kraken", csv, monkeypatch)
    budgets = [format(call[0], "f") for call in calls]
    assert budgets == [
        shown["SOLUSD"]["budget"],
        shown["AVAXUSD"]["if_earlier_runs_buy"]["budget"],
        shown["DOTUSD"]["if_earlier_runs_buy"]["budget"],
    ]
    assert budgets == ["300", "210.042216", "147.068112"]
    assert format(calls[2][4], "f") == shown["DOTUSD"]["if_earlier_runs_buy"]["qty"]


def test_a_corrupt_forming_close_in_an_earlier_runs_cache_counts_it_unpriced(home: Path) -> None:
    _sol_like_rules(home, "kraken", "SOLUSD")
    _sol_like_rules(home, "kraken", "AVAXUSD")
    _arm(home, "kraken", "SOLUSD", balance="1000", cap="50", pack_id="first-run")
    _arm(home, "kraken", "AVAXUSD", balance="600", cap="50", pack_id="second-run")
    _cache(home, "kraken", "SOLUSD", "149", "151.77", forming="NaN")
    _cache(home, "kraken", "AVAXUSD", "149", "151.77")
    app = _app(home)
    session = _session(app)

    status, _h, raw, _c = _get(app, "venue=kraken&pair=AVAXUSD", session=session)

    assert status == 200
    body = json.loads(raw)
    assert body["earlier_runs"] == [{"pack_id": "first-run", "pair": "SOLUSD", "sizing": "unpriced", "spend": "500"}]
    assert body["if_earlier_runs_buy"]["budget"] == "250"


def test_a_corrupt_close_is_no_price(home: Path) -> None:
    _sol_like_rules(home, "kraken", "SOLUSD")
    _arm(home, "kraken", "SOLUSD", balance="1000", cap="10")
    _cache(home, "kraken", "SOLUSD", "149", "NaN")
    app = _app(home)
    session = _session(app)

    status, _h, raw, _c = _get(app, "venue=kraken&pair=SOLUSD", session=session)

    assert (status, json.loads(raw)["state"], json.loads(raw)["qty"]) == (200, "no_price", None)


def test_an_earlier_run_with_no_saved_price_counts_at_its_whole_budget(home: Path) -> None:
    _sol_like_rules(home, "kraken", "SOLUSD")
    _sol_like_rules(home, "kraken", "AVAXUSD")
    _arm(home, "kraken", "SOLUSD", balance="1000", cap="50", pack_id="first-run")
    _arm(home, "kraken", "AVAXUSD", balance="1000", cap="50", pack_id="second-run")
    _cache(home, "kraken", "AVAXUSD", "149", "151.77")

    second = _armed_preview(home, "kraken", "AVAXUSD")
    # No close for SOLUSD: it counts as spending all it may, 50% of the wallet.
    assert second["earlier_runs"] == [{"pack_id": "first-run", "pair": "SOLUSD", "sizing": "unpriced", "spend": "500"}]
    assert (second["if_earlier_runs_buy"]["free_cash"], second["if_earlier_runs_buy"]["budget"]) == ("500", "250")


# ---- a run that holds a position --------------------------------------------------


def test_a_run_holding_a_position_says_so_and_the_tick_sizes_no_buy(home: Path, monkeypatch) -> None:
    _sol_like_rules(home, "kraken", "SOLUSD")
    _arm(home, "kraken", "SOLUSD", balance="1000", cap="10")
    csv = _cache(home, "kraken", "SOLUSD", "149", "151.77")
    assert len(_real_tick(home, "kraken", csv, monkeypatch)) == 1  # a real entry
    csv = _cache(home, "kraken", "SOLUSD", "149", "151.77", "152.5")

    preview = _armed_preview(home, "kraken", "SOLUSD", now=LATER_S)
    assert set(preview) == BODY_KEYS
    assert preview["state"] == "holding"
    # No size and no budget: its next buy comes after it sells, from the cash free then.
    assert (preview["free_cash"], preview["budget"], preview["qty"], preview["notional"], preview["would_skip"]) == (
        None,
        None,
        None,
        None,
        None,
    )
    assert (preview["close"], preview["min_quantity"]) == ("152.5", "0.01")

    assert _real_tick(home, "kraken", csv, monkeypatch, now=LATER_S) == []
    last = _tick_records(home)[-1]
    assert last["bar_ts"] == T0_MS + 2 * HOUR_MS
    assert Decimal(last["detail"]["entry_qty"]) == 0
    assert Decimal(last["detail"]["owned_qty_after"]) == Decimal("0.655")


def test_a_run_the_wallet_no_longer_holds_is_sized_like_the_tick(home: Path, monkeypatch) -> None:
    """The journal says 0.655 SOL, the wallet holds none: the tick counts what both support, and buys."""

    _sol_like_rules(home, "kraken", "SOLUSD")
    _arm(home, "kraken", "SOLUSD", balance="1000", cap="10")
    csv = _cache(home, "kraken", "SOLUSD", "149", "151.77")
    assert len(_real_tick(home, "kraken", csv, monkeypatch)) == 1
    wallet = _wallet(home, "kraken")
    wallet["balances"]["SOL"] = "0"
    wallet["open_orders"] = []
    (home / "run" / "paper-kraken.json").write_text(json.dumps(wallet), encoding="utf-8")
    csv = _cache(home, "kraken", "SOLUSD", "149", "151.77", "152.5")

    preview = _armed_preview(home, "kraken", "SOLUSD", now=LATER_S)
    assert preview["state"] == "sized"

    ((budget, _close, _rules_used, _fee, qty),) = _real_tick(home, "kraken", csv, monkeypatch, now=LATER_S)
    assert (format(budget, "f"), format(qty, "f")) == (preview["budget"], preview["qty"])


def test_the_arm_form_says_holding_when_the_strategys_stopped_run_left_a_position(home: Path, monkeypatch) -> None:
    """Armed again, a strategy owns what its stopped run left in place, so its first tick buys nothing."""

    _sol_like_rules(home, "kraken", "SOLUSD")
    revision_id = _runnable_revision(home, "kraken", "SOLUSD", cap="10")
    path, pack = StrategyDraftService(home=home).pack_for_arm(revision_id)
    assert PaperService(home=home).arm(path, venue="kraken", mode="paper", paper_balance=Decimal(1000)).ok
    csv = _cache(home, "kraken", "SOLUSD", "149", "151.77")
    assert len(_real_tick(home, "kraken", csv, monkeypatch)) == 1
    assert PaperService(home=home).disarm(venue="kraken", pair="SOLUSD").ok
    assert paper_app.project_left_in_place(home)[0]["left_in_place"]["qty"] == "0.655"
    csv = _cache(home, "kraken", "SOLUSD", "149", "151.77", "152.5")

    shown = paper_app.project_pack_size_preview(
        home, venue="kraken", pack=pack, paper_balance=Decimal(1000), now=LATER_S
    )
    assert (shown["state"], shown["budget"], shown["qty"]) == ("holding", None, None)

    assert PaperService(home=home).arm(path, venue="kraken", mode="paper", paper_balance=Decimal(1000)).ok
    assert _real_tick(home, "kraken", csv, monkeypatch, now=LATER_S) == []


# ---- live arms, old wallets, out-of-date rules -----------------------------------


def _live_arm(home: Path, pair: str, *, starting_cash: Decimal | None) -> ArmedPack:
    return ArmedPack(
        pack_path=str(home / "packs" / "live-never-read.json"),
        pack_sha256="0" * 64,
        pack_id="live-run",
        pack_version="1.0.0",
        venue="kraken",
        pair=pair,
        cap=Decimal(50),
        stop=Decimal(5),
        mode="live",
        starting_cash=starting_cash,
        requires_license=False,
        armed_at_ts=1,
    )


def _never(*_args, **_kwargs):
    pytest.fail("the size preview read a live arm's market")


def test_a_live_arm_on_the_market_is_not_armed_and_nothing_of_it_is_read(home: Path, monkeypatch) -> None:
    save_config(home, Config(armed=[_live_arm(home, "SOLUSD", starting_cash=None)]))
    for name in ("_paper_wallet", "_held_qty", "_pair_rules", "_cached_bars", "_preview_run"):
        monkeypatch.setattr(paper_app, name, _never)
    monkeypatch.setattr("krellbot.secrets.get", _never)

    preview = _armed_preview(home, "kraken", "SOLUSD")

    assert set(preview) == BODY_KEYS
    assert (preview["state"], preview["pack_id"], preview["budget"], preview["earlier_runs"]) == (
        "not_armed",
        None,
        None,
        [],
    )


def test_a_live_arm_first_on_the_exchange_neither_seeds_the_wallet_nor_sizes_first(home: Path) -> None:
    _sol_like_rules(home, "kraken", "SOLUSD")
    _arm(home, "kraken", "SOLUSD", balance="1000", cap="10")
    # Recreate a legacy mixed home. New arms cannot introduce this combination.
    config = load_config(home)
    config.armed.insert(0, _live_arm(home, "XXBTZUSD", starting_cash=Decimal(77)))
    save_config(home, config)
    _cache(home, "kraken", "SOLUSD", "149", "151.77")
    assert not (home / "run" / "paper-kraken.json").exists()

    preview = _armed_preview(home, "kraken", "SOLUSD")

    # The tick seeds the paper wallet from the first paper arm, never a live one.
    assert (preview["free_cash"], preview["budget"], preview["earlier_runs"]) == ("1000", "100", [])


def test_a_wallet_without_a_seeded_key_counts_as_seeded_like_the_venue(home: Path, monkeypatch) -> None:
    """An older wallet file has no ``seeded`` key; the venue treats it as seeded and never re-seeds it."""

    _sol_like_rules(home, "kraken", "SOLUSD")
    _arm(home, "kraken", "SOLUSD", balance="1000", cap="10")
    wallet = {"venue": "kraken", "balances": {"USD": "500"}, "open_orders": [], "recent_fills": []}
    (home / "run" / "paper-kraken.json").write_text(json.dumps(wallet), encoding="utf-8")
    csv = _cache(home, "kraken", "SOLUSD", "149", "151.77")

    preview = _armed_preview(home, "kraken", "SOLUSD")
    assert (preview["free_cash"], preview["budget"]) == ("500", "50")

    _assert_preview_is_the_tick(home, "kraken", preview, _real_tick(home, "kraken", csv, monkeypatch))


def test_out_of_date_rules_say_so_and_are_never_refreshed(home: Path, monkeypatch) -> None:
    monkeypatch.setattr("krellbot.data.instruments.ensure_instrument_rules", _fail)
    _rules(
        home,
        "kraken",
        "SOLUSD",
        min_quantity="0.01",
        min_notional="1",
        quantity_increment="0.001",
        price_increment="0.01",
        usable_until="2020-01-01T00:00:00Z",
    )
    _arm(home, "kraken", "SOLUSD", balance="1000", cap="10")
    _cache(home, "kraken", "SOLUSD", "149", "151.77")

    preview = _armed_preview(home, "kraken", "SOLUSD")

    assert preview["state"] == "rules_stale"
    assert (preview["close"], preview["budget"]) == ("151.77", "100")
    assert (preview["qty"], preview["min_quantity"], preview["would_skip"]) == (None, None, None)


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
