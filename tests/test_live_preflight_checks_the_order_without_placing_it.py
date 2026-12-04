"""Live preflight asks the venue to check the first order, and places nothing.

After the key and balance reads, preflight builds the exact first order the
arm would send, from the code ``run.tick`` uses for a live entry. That means
the revision's pack and its market, the latest closed candles, the pack's
stop rule, the quote cash times the pack's cap through
``run._fundable_entry_qty``, and the entry coid. It then asks the venue to
check that order:

* **Kraken:** AddOrder with ``validate=true``, the form
  ``build_entry_with_stop_form`` builds. Every AddOrder preflight sends
  carries ``validate=true``.
* **Coinbase:** the Advanced Trade Preview Order
  (``POST /api/v3/brokerage/orders/preview``), the only Coinbase call that
  posts.

The answer reads "Kraken accepts this order", or the venue's own reason.
``PAPER_ONLY_RELEASE`` stays True: the check runs under it, and no order
path is reachable.

Fake venue transports, a fake keyring, an isolated ``KRELLBOT_HOME`` and
fixture candles. No network, no real key, and nothing describes market
performance.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from krellbot import release_policy
from krellbot import run as kb_run
from krellbot.api.app import _live_transport
from krellbot.application.live_preflight import (
    CODE_OK,
    CODE_ORDER_REFUSED,
    ORDER_ACCEPTED,
    ORDER_NOT_CHECKED,
    ORDER_REFUSED,
    VenueBackedPreflightTransport,
    build_venue_preflight_transport,
    evaluate,
)
from krellbot.application.strategy import StrategyDraftService
from krellbot.pack import evaluate as kb_evaluate
from krellbot.pack.model import Candle
from krellbot.venues import coinbase as kb_coinbase
from krellbot.venues import kraken as kb_kraken
from tests.test_coinbase_keys_onboarding import COINBASE_TEST_KEY, COINBASE_TEST_SECRET_PEM
from tests.test_live_preflight_real_transport import (
    KRAKEN_TEST_KEY,
    KRAKEN_TEST_SECRET_B64,
    _bootstrap,
    _build_app,
    _post_json,
)

pytestmark = pytest.mark.usefixtures("fresh_keyring")

H = 3_600_000
T0 = 1_800_000_000_000
PAIRS = {"kraken": "XBTUSD", "coinbase": "BTC-USD"}
LAST_CLOSE = Decimal(50000)
# Hand-worked from the tick's sizing rule (``run._fundable_entry_qty``): a
# 1000 USD balance at the pack's 50% cap is a 500 USD budget; the buy price is
# 50000 x 1.0005 slippage = 50025, and the taker fee is 0.40% on Kraken and
# 1.20% on Coinbase, so 500 / (50025 x 1.004) and 500 / (50025 x 1.012),
# rounded down to the 8-decimal lot.
HAND_QTY = {"kraken": Decimal("0.00995518"), "coinbase": Decimal("0.00987648")}
# The pack's 10% stop on the last close.
HAND_STOP = Decimal(45000)


def _candles() -> list[Candle]:
    closes = ["49000", "49500", "49800", "50000"]
    return [
        Candle(
            ts_ms=T0 + i * H,
            open=Decimal(c),
            high=Decimal(c) + 100,
            low=Decimal(c) - 100,
            close=Decimal(c),
            volume=Decimal(10),
        )
        for i, c in enumerate(closes)
    ]


def _pack(*, markets: list[dict] | None = None) -> dict:
    return {
        "schema_version": 1,
        "id": "preflight-sma",
        "version": "1.0.0",
        "label": "SMA cross",
        "author": "krellbot tests",
        "timeframe": "1h",
        "indicators": {"sma2": {"fn": "sma", "src": "close", "len": 2}},
        "entry": ["close", "crosses_above", "sma2"],
        "exit": ["close", "crosses_below", "sma2"],
        "risk": {"max_account_pct": 50, "stop": {"type": "pct", "pct": 10}},
        "markets": markets if markets is not None else [{"venue": v, "pair": p} for v, p in PAIRS.items()],
    }


def _revision(home: Path, pack: dict | None = None) -> str:
    drafts = StrategyDraftService(home=home)
    revision_id = drafts.create(pack or _pack())["revision_id"]
    drafts.validate(revision_id)
    assert drafts.is_runnable(revision_id)
    return revision_id


class _Kraken:
    """Kraken's public and private endpoints, recording every call."""

    venue = "kraken"

    def __init__(self, *, usd: str = "1000", validate_errors: list[str] | None = None) -> None:
        self.usd = usd
        self.validate_errors = validate_errors or []
        self.posts: list[tuple[str, dict[str, str]]] = []
        self.gets: list[str] = []
        self.add_order_raises: Exception | None = None

    def get(self, url: str, headers: dict[str, str] | None = None) -> dict:
        self.gets.append(url)
        pair = PAIRS["kraken"]
        if "/AssetPairs" in url:
            row = {"ordermin": "0.0001", "costmin": "0.5", "lot_decimals": 8, "pair_decimals": 1}
            return {"error": [], "result": {pair: row}}
        if "/Ticker" in url:
            return {"error": [], "result": {pair: {"c": [str(LAST_CLOSE), "1"]}}}
        raise AssertionError(f"unexpected Kraken GET {url}")

    def post(self, url: str, form: dict[str, str], headers: dict[str, str]) -> dict:
        endpoint = url.rsplit("/", 1)[-1]
        self.posts.append((endpoint, dict(form)))
        if endpoint == "GetApiKeyInfo":
            perms = ["query-funds", "query-open-trades", "modify-trades", "close-trades"]
            return {"error": [], "result": {"permissions": perms}}
        if endpoint == "Balance":
            return {"error": [], "result": {"USD": self.usd}}
        if endpoint == "OpenOrders":
            return {"error": [], "result": {"open": {}}}
        if endpoint == "TradesHistory":
            return {"error": [], "result": {"trades": {}}}
        if endpoint == "AddOrder":
            if self.add_order_raises is not None:
                raise self.add_order_raises
            if form.get("validate") != "true":
                return {"error": [], "result": {"txid": ["OPLACED-NEVER"]}}
            if self.validate_errors:
                return {"error": list(self.validate_errors), "result": {}}
            return {"error": [], "result": {"descr": {"order": "buy market with stop-loss"}}}
        raise AssertionError(f"unexpected Kraken POST {endpoint}")

    def add_orders(self) -> list[dict[str, str]]:
        return [form for endpoint, form in self.posts if endpoint == "AddOrder"]

    def order_calls(self) -> list[str]:
        """Every call that could place, change or cancel an order."""
        writes = {"AddOrder", "AddOrderBatch", "EditOrder", "AmendOrder", "CancelOrder", "CancelAll"}
        return [endpoint for endpoint, _form in self.posts if endpoint in writes]


class _Coinbase:
    """Coinbase Advanced Trade endpoints, recording every call."""

    venue = "coinbase"

    def __init__(self, *, usd: str = "1000", preview_errs: list[str] | None = None) -> None:
        self.usd = usd
        self.preview_errs = preview_errs or []
        self.posts: list[tuple[str, dict]] = []
        self.gets: list[str] = []
        self.preview_raises: Exception | None = None

    def get(self, url: str, headers: dict[str, str] | None = None) -> dict:
        self.gets.append(url)
        if url.endswith("/api/v3/brokerage/key_permissions"):
            return {"can_view": True, "can_trade": True, "can_transfer": False}
        if url.endswith("/api/v3/brokerage/accounts"):
            return {"accounts": [{"currency": "USD", "available_balance": {"value": self.usd, "currency": "USD"}}]}
        if "/api/v3/brokerage/orders/historical/batch" in url:
            return {"orders": [], "has_next": False}
        if "/api/v3/brokerage/orders/historical/fills" in url:
            return {"fills": []}
        if url.endswith("/api/v3/brokerage/market/products/BTC-USD"):
            return {
                "product_id": "BTC-USD",
                "price": str(LAST_CLOSE),
                "base_min_size": "0.00000001",
                "quote_min_size": "1",
                "base_increment": "0.00000001",
                "quote_increment": "0.01",
            }
        raise AssertionError(f"unexpected Coinbase GET {url}")

    def post(self, url: str, body: dict, headers: dict[str, str]) -> dict:
        path = url.split("api.coinbase.com", 1)[-1]
        self.posts.append((path, json.loads(json.dumps(body))))
        if path == kb_coinbase.PREVIEW_ORDER_PATH:
            if self.preview_raises is not None:
                raise self.preview_raises
            return {
                "order_total": "502.00",
                "commission_total": "6.00",
                "errs": list(self.preview_errs),
                "warning": [],
                "quote_size": "496.00",
                "base_size": str(HAND_QTY["coinbase"]),
                "best_bid": "49999",
                "best_ask": "50001",
                "is_max": False,
                "preview_id": "preview-1",
            }
        return {"success": True, "success_response": {"order_id": "PLACED-NEVER"}}

    def previews(self) -> list[dict]:
        return [body for path, body in self.posts if path == kb_coinbase.PREVIEW_ORDER_PATH]

    def order_calls(self) -> list[str]:
        """Every post that is not the preview: each would place, change or cancel an order."""
        return [path for path, _body in self.posts if path != kb_coinbase.PREVIEW_ORDER_PATH]


def _store_key(fresh_keyring, venue: str) -> None:
    key, secret = {
        "kraken": (KRAKEN_TEST_KEY, KRAKEN_TEST_SECRET_B64),
        "coinbase": (COINBASE_TEST_KEY, COINBASE_TEST_SECRET_PEM),
    }[venue]
    fresh_keyring.set_password(f"krellbot:{venue}", "key", key)
    fresh_keyring.set_password(f"krellbot:{venue}", "secret", secret)


def _exchange(venue: str, **options: Any):
    return {"kraken": _Kraken, "coinbase": _Coinbase}[venue](**options)


def _transport(home: Path, exchange, *, candles: list[Candle] | None = None) -> VenueBackedPreflightTransport:
    reads: list[tuple[str, str, str]] = []

    def reader(venue: str, pair: str, timeframe: str) -> list[Candle]:
        reads.append((venue, pair, timeframe))
        return list(_candles() if candles is None else candles)

    transport = build_venue_preflight_transport(
        venue=exchange.venue, http_transport=exchange, home=home, candle_reader=reader
    )
    assert isinstance(transport, VenueBackedPreflightTransport)
    transport.reads = reads  # type: ignore[attr-defined]
    return transport


def _preflight(home: Path, exchange, revision_id: str, **options: Any):
    return evaluate(
        account_id=exchange.venue,
        revision_id=revision_id,
        mode="sandbox",
        transport=_transport(home, exchange, **options),
    )


def _expected_order(venue: str) -> tuple[str, Decimal, Decimal]:
    """The coid, size and stop ``run.tick`` would send on the candles' last bar."""
    candles = _candles()
    pack = _pack()
    coid = kb_run.coid_for(
        pack_id=pack["id"],
        pack_version=pack["version"],
        venue=venue,
        pair=PAIRS[venue],
        bar_ts=candles[-1].ts_ms,
        intent="entry",
    )
    stop = kb_evaluate.stop_price(pack, candles)
    assert stop == HAND_STOP
    return coid, HAND_QTY[venue], stop


@pytest.fixture(autouse=True)
def _paper_only_release_and_no_order_path(monkeypatch):
    """The release flag stays True, and every order path raises if reached."""
    assert release_policy.PAPER_ONLY_RELEASE is True

    def _unreachable(*_args, **_kwargs):
        raise AssertionError("preflight reached an order path")

    for cls in (kb_kraken.KrakenVenue, kb_coinbase.CoinbaseVenue):
        for name in ("place_entry_with_stop", "place_exit", "place_stop", "cancel_stops", "raise_stop"):
            if hasattr(cls, name):
                monkeypatch.setattr(cls, name, _unreachable)


# ---- Kraken: AddOrder with validate=true ------------------------------------------


def test_kraken_checks_the_exact_first_order_with_validate_true(home: Path, fresh_keyring) -> None:
    _store_key(fresh_keyring, "kraken")
    exchange = _Kraken()
    revision_id = _revision(home)

    result = _preflight(home, exchange, revision_id)

    assert (result.code, result.ok, result.effect) == (CODE_OK, True, "unchanged")
    assert result.order_check == {
        "status": ORDER_ACCEPTED,
        "words": "Kraken accepts this order",
        "venue": "kraken",
        "pair": "XBTUSD",
        "qty": str(HAND_QTY["kraken"]),
        "stop": "45000.0",
        "reasons": [],
    }
    coid, qty, stop = _expected_order("kraken")
    [form] = exchange.add_orders()
    expected = kb_kraken.build_entry_with_stop_form(coid, qty, stop, pair="XBTUSD", lot_decimals=8, price_decimals=1)
    assert {k: v for k, v in form.items() if k not in ("validate", "nonce")} == expected
    assert (form["validate"], form["volume"], form["close[price]"], form["ordertype"], form["type"]) == (
        "true",
        "0.00995518",
        "45000.0",
        "market",
        "buy",
    )
    assert exchange.order_calls() == ["AddOrder"]


def test_kraken_refusal_shows_krakens_reason_in_plain_words(home: Path, fresh_keyring) -> None:
    _store_key(fresh_keyring, "kraken")
    exchange = _Kraken(validate_errors=["EOrder:Insufficient funds"])

    result = _preflight(home, exchange, _revision(home))

    assert (result.code, result.ok, result.effect) == (CODE_ORDER_REFUSED, False, "refused")
    assert result.message == "Kraken refused this order: Insufficient funds"
    assert result.order_check is not None
    assert result.order_check["status"] == ORDER_REFUSED
    assert result.order_check["words"] == "Kraken refused this order: Insufficient funds"
    assert result.order_check["reasons"] == ["EOrder:Insufficient funds"]
    assert result.balances == {"USD": "1000"}
    assert [form["validate"] for form in exchange.add_orders()] == ["true"]


@pytest.mark.parametrize(
    ("errors", "words"),
    [
        (["EGeneral:Invalid arguments:volume minimum not met"], "Invalid arguments:volume minimum not met"),
        (["EOrder:Insufficient funds", "EOrder:Orders limit exceeded"], "Insufficient funds; Orders limit exceeded"),
    ],
)
def test_kraken_reasons_keep_krakens_text_without_its_category(home: Path, fresh_keyring, errors, words) -> None:
    _store_key(fresh_keyring, "kraken")
    exchange = _Kraken(validate_errors=errors)

    result = _preflight(home, exchange, _revision(home))

    assert result.code == CODE_ORDER_REFUSED
    assert result.message == f"Kraken refused this order: {words}"
    assert result.order_check["reasons"] == errors


def test_a_kraken_validate_form_without_validate_true_is_never_sent(home: Path, fresh_keyring, monkeypatch) -> None:
    """The guard ``require_validate_true`` refuses before send, so a broken form cannot place."""
    _store_key(fresh_keyring, "kraken")
    exchange = _Kraken()
    real = kb_kraken.require_validate_true

    def _without_validate(form: dict[str, str]) -> None:
        form.pop("validate", None)
        real(form)

    monkeypatch.setattr(kb_kraken, "require_validate_true", _without_validate)

    result = _preflight(home, exchange, _revision(home))

    assert result.order_check["status"] == ORDER_NOT_CHECKED
    assert result.order_check["words"] == "No order was checked: Krellbot did not send the check to Kraken."
    assert exchange.add_orders() == []


# ---- Coinbase: Preview Order ---------------------------------------------------------


def test_coinbase_previews_the_exact_first_buy_and_posts_nothing_else(home: Path, fresh_keyring) -> None:
    _store_key(fresh_keyring, "coinbase")
    exchange = _Coinbase()

    result = _preflight(home, exchange, _revision(home))

    assert (result.code, result.ok, result.effect) == (CODE_OK, True, "unchanged")
    assert result.order_check == {
        "status": ORDER_ACCEPTED,
        "words": "Coinbase accepts this order",
        "venue": "coinbase",
        "pair": "BTC-USD",
        "qty": str(HAND_QTY["coinbase"]),
        "stop": "45000.0",
        "reasons": [],
    }
    _coid, qty, _stop = _expected_order("coinbase")
    assert exchange.previews() == [
        {
            "product_id": "BTC-USD",
            "side": "BUY",
            "order_configuration": {"market_market_ioc": {"base_size": format(qty, "f")}},
        }
    ]
    assert exchange.order_calls() == []


def test_coinbase_refusal_shows_its_reason_in_plain_words(home: Path, fresh_keyring) -> None:
    _store_key(fresh_keyring, "coinbase")
    exchange = _Coinbase(preview_errs=["PREVIEW_INSUFFICIENT_FUND"])

    result = _preflight(home, exchange, _revision(home))

    assert (result.code, result.ok, result.effect) == (CODE_ORDER_REFUSED, False, "refused")
    assert result.message == "Coinbase refused this order: Insufficient fund"
    assert result.order_check["reasons"] == ["PREVIEW_INSUFFICIENT_FUND"]
    assert exchange.order_calls() == []


# ---- the order is the tick's -----------------------------------------------------------


@pytest.mark.parametrize("venue", sorted(PAIRS))
def test_the_order_is_built_from_the_revisions_pack_candles_and_balance(home: Path, fresh_keyring, venue) -> None:
    _store_key(fresh_keyring, venue)
    exchange = _exchange(venue, usd="2000")
    transport = _transport(home, exchange)

    result = evaluate(account_id=venue, revision_id=_revision(home), mode="sandbox", transport=transport)

    # The pack's market on this venue, at the pack's timeframe.
    assert transport.reads == [(venue, PAIRS[venue], "1h")]  # type: ignore[attr-defined]
    # Twice the balance, twice the size: the cap applies to the quote cash, as the tick's does.
    budget = Decimal(2000) * Decimal(50) / Decimal(100)
    rules = transport._venue.rules(PAIRS[venue])
    expected = kb_run._fundable_entry_qty(
        budget, close_price=LAST_CLOSE, rules=rules, fee_bps=kb_run._fee_bps_for_venue(venue)
    )
    assert Decimal(result.order_check["qty"]) == expected
    assert expected > HAND_QTY[venue] * 2 - Decimal("0.00000002")


@pytest.mark.parametrize("venue", sorted(PAIRS))
def test_a_strategy_with_no_market_on_the_venue_checks_nothing(home: Path, fresh_keyring, venue) -> None:
    _store_key(fresh_keyring, venue)
    exchange = _exchange(venue)
    other = {"venue": "binance", "pair": "BTCUSDT"}

    result = _preflight(home, exchange, _revision(home, _pack(markets=[other])))

    assert result.code == CODE_OK
    assert result.order_check["status"] == ORDER_NOT_CHECKED
    name = {"kraken": "Kraken", "coinbase": "Coinbase"}[venue]
    assert result.order_check["words"] == f"No order was checked: this strategy has no market on {name}."
    assert exchange.order_calls() == []
    assert exchange.add_orders() == [] if venue == "kraken" else exchange.previews() == []


@pytest.mark.parametrize("venue", sorted(PAIRS))
def test_an_unknown_revision_checks_nothing_and_reads_no_candles(home: Path, fresh_keyring, venue) -> None:
    _store_key(fresh_keyring, venue)
    exchange = _exchange(venue)
    transport = _transport(home, exchange)

    result = evaluate(account_id=venue, revision_id="rev-unknown", mode="sandbox", transport=transport)

    assert (result.code, result.ok) == (CODE_OK, True)
    assert result.order_check["status"] == ORDER_NOT_CHECKED
    assert result.order_check["words"] == (
        "No order was checked: Krellbot found no runnable strategy revision with this id."
    )
    assert transport.reads == []  # type: ignore[attr-defined]
    assert exchange.order_calls() == []


@pytest.mark.parametrize("venue", sorted(PAIRS))
def test_a_size_under_the_minimum_is_named_and_never_sent(home: Path, fresh_keyring, venue) -> None:
    _store_key(fresh_keyring, venue)
    exchange = _exchange(venue, usd="0.40")

    result = _preflight(home, exchange, _revision(home))

    assert result.code == CODE_OK
    assert result.order_check["status"] == ORDER_NOT_CHECKED
    assert "under" in result.order_check["words"] and "minimum" in result.order_check["words"]
    assert exchange.order_calls() == []
    if venue == "coinbase":
        assert exchange.previews() == []


@pytest.mark.parametrize("venue", sorted(PAIRS))
def test_no_candles_checks_nothing(home: Path, fresh_keyring, venue) -> None:
    _store_key(fresh_keyring, venue)
    exchange = _exchange(venue)

    result = _preflight(home, exchange, _revision(home), candles=[])

    assert result.order_check["status"] == ORDER_NOT_CHECKED
    assert result.order_check["words"].startswith("No order was checked: Krellbot could not read")
    assert exchange.order_calls() == []


@pytest.mark.parametrize("venue", sorted(PAIRS))
def test_a_check_the_venue_does_not_answer_is_named_and_the_rest_of_preflight_stands(
    home: Path, fresh_keyring, venue
) -> None:
    _store_key(fresh_keyring, venue)
    exchange = _exchange(venue)
    if venue == "kraken":
        exchange.add_order_raises = OSError("connection reset")
    else:
        exchange.preview_raises = OSError("connection reset")

    result = _preflight(home, exchange, _revision(home))

    assert (result.code, result.ok) == (CODE_OK, True)
    name = {"kraken": "Kraken", "coinbase": "Coinbase"}[venue]
    assert result.order_check["words"] == f"No order was checked: Krellbot could not get an answer from {name}."


# ---- through the workstation's route ------------------------------------------------------


@pytest.mark.parametrize("venue", sorted(PAIRS))
def test_the_preflight_route_returns_the_venues_answer(home: Path, fresh_keyring, venue) -> None:
    _store_key(fresh_keyring, venue)
    exchange = _exchange(venue)
    revision_id = _revision(home)
    app = _build_app(home)
    state = app.state.krellbot
    state.keys_transport = exchange
    state.keys_allow_fake_backend = True
    # The app builds its preflight transport over its own home.
    built = _live_transport(state, venue=venue)
    assert isinstance(built, VenueBackedPreflightTransport)
    assert built.home == home
    state.live_transport = _transport(home, exchange)
    headers = _bootstrap(app)

    status, _h, body, _c = _post_json(
        app,
        "/api/v1/commands",
        {
            "schema_version": "1",
            "command": "live.preflight",
            "correlation_id": f"preflight-{venue}",
            "payload": {"account_id": venue, "revision_id": revision_id, "mode": "sandbox", "venue": venue},
        },
        headers=headers,
    )

    assert status == 200, body
    decoded = json.loads(body)
    assert decoded["code"] == CODE_OK, decoded
    name = {"kraken": "Kraken", "coinbase": "Coinbase"}[venue]
    assert decoded["order_check"]["words"] == f"{name} accepts this order"
    assert decoded["order_check"]["pair"] == PAIRS[venue]
    if venue == "kraken":
        assert [form["validate"] for form in exchange.add_orders()] == ["true"]
        assert exchange.order_calls() == ["AddOrder"]
    else:
        assert len(exchange.previews()) == 1
        assert exchange.order_calls() == []
