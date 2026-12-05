"""Each venue declares how its protective stop works, and the declaration is
what its adapter actually sends.

`domain.capabilities` declares one mechanism per venue beside the pinned
`stop_capability` table, which it leaves unchanged. Every entry is
`unqualified`. Here each adapter places an entry with a stop through the
fake transport its own tests use, the requests the fake receives are read
field by field into one common shape, and the mechanism those requests show
must equal the declared one. Paper sends nothing and is pinned by its bar-low
stop fill. Adapters that refuse orders, and venues with no adapter, must send
nothing at all.

The live guardrails snapshot (and its GET route) shows the venue's entry as
information: it adds no rail and blocks nothing.

Fake transports only. Live order code is reached through the
`live_capable_release` fixture, never through configuration.
"""

from __future__ import annotations

import base64
import importlib.util
import json
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric import ed25519
from fakes.fake_binance import FakeBinanceTransport
from fakes.fake_bitget import FakeBitgetTransport
from fakes.fake_bybit import FakeBybitTransport
from fakes.fake_coinbase import FakeCoinbaseTransport
from fakes.fake_cryptocom import FakeCryptocomTransport
from fakes.fake_deepcoin import FakeDeepcoinTransport
from fakes.fake_gate import FakeGateTransport
from fakes.fake_htx import FakeHtxTransport
from fakes.fake_kraken import FakeKrakenTransport
from fakes.fake_kucoin import FakeKucoinTransport
from fakes.fake_lbank import FakeLbankTransport
from fakes.fake_mexc import FakeMexcTransport
from fakes.fake_okx import FakeOkxTransport
from fakes.fake_ourbit import FakeOurbitTransport
from fakes.fake_pionex import FakePionexTransport
from fakes.fake_toobit import FakeToobitTransport
from fakes.fake_xt import FakeXtTransport

from krellbot import secrets as kb_secrets
from krellbot.application import live_guardrails
from krellbot.domain import capabilities
from krellbot.domain.capabilities import (
    MECHANISM_ATTACHED_STOP_LOSS,
    MECHANISM_EMULATED_BAR_LOW,
    MECHANISM_ORDERS_DISABLED,
    MECHANISM_RESTING_LIMIT_SELL,
    MECHANISM_STOP_LIMIT_WITH_BUFFER,
    MECHANISM_TRIGGER_ORDER,
    PROTECTIVE_STOP_MECHANISMS,
    protective_stop_mechanism,
    protective_stop_mechanisms,
    stop_capability,
)
from krellbot.pack.model import Candle
from krellbot.venues.base import PairRules

STOP = Decimal(90000)
QTY = Decimal("0.01")
TEST_PORT = 8080


@dataclass(frozen=True)
class OrderRequest:
    """One order request as the venue would receive it, in a common shape.

    ``trigger`` is the price that sets the order off, ``limit`` the limit
    price of a limit order, ``attached_stop`` the stop-loss price that an
    entry carries for the venue to place when it fills.
    """

    side: str
    kind: str
    trigger: Decimal | None = None
    limit: Decimal | None = None
    expiry_seconds: int | None = None
    attached_stop: Decimal | None = None


Observed = tuple[str, int | None, int | None]


def _bps_under_stop(limit: Decimal) -> int:
    bps = (STOP - limit) / STOP * Decimal(10_000)
    assert bps == bps.to_integral_value(), f"limit {limit} is not a whole number of bps under {STOP}"
    return int(bps)


def _mechanism_shown_by(orders: list[OrderRequest]) -> Observed:
    """The mechanism the requests show: ``(mechanism, limit_buffer_bps, expiry_seconds)``.

    No request at all is ``orders_disabled``. Otherwise the first request is
    the market buy. A buy that carries a stop-loss and nothing after it is
    ``attached_stop_loss``. Otherwise exactly one sell follows: with no
    trigger it is a ``resting_limit_sell``; a triggered limit sell that does
    not expire is ``stop_limit_with_buffer``; a trigger that expires or
    sells at market is ``trigger_order``.
    """
    if not orders:
        return (MECHANISM_ORDERS_DISABLED, None, None)
    entry, *rest = orders
    assert (entry.side, entry.kind, entry.trigger, entry.limit) == ("buy", "market", None, None)
    if entry.attached_stop is not None:
        assert entry.attached_stop == STOP
        assert rest == [], "an attached stop-loss needs no second request"
        return (MECHANISM_ATTACHED_STOP_LOSS, None, None)
    assert len(rest) == 1, f"expected exactly one protective request after the buy, got {rest}"
    (stop,) = rest
    assert stop.side == "sell"
    assert stop.attached_stop is None
    buffer = None if stop.limit is None else _bps_under_stop(stop.limit)
    assert (stop.kind == "limit") == (stop.limit is not None)
    if stop.trigger is None:
        assert stop.kind == "limit"
        assert stop.expiry_seconds is None
        return (MECHANISM_RESTING_LIMIT_SELL, buffer, None)
    assert stop.trigger == STOP
    if stop.kind == "limit" and stop.expiry_seconds is None:
        return (MECHANISM_STOP_LIMIT_WITH_BUFFER, buffer, None)
    return (MECHANISM_TRIGGER_ORDER, buffer, stop.expiry_seconds)


def _side(raw: str) -> str:
    side = raw.lower()
    assert side in {"buy", "sell"}, raw
    return side


def _no_trigger_fields(body: dict) -> None:
    for key in ("stopPrice", "triggerPrice", "stop_price", "trigger", "ref_price", "slTriggerPx"):
        assert key not in body, f"a plain order carries {key!r}"


# ---- one reader per venue: its request fields into OrderRequest -----------


def _kraken_order(form: dict[str, str]) -> OrderRequest:
    ordertype = form["ordertype"]
    attached = None
    if "close[ordertype]" in form:
        assert form["close[ordertype]"] == "stop-loss", form
        attached = Decimal(form["close[price]"])
    if ordertype == "market":
        return OrderRequest(_side(form["type"]), "market", attached_stop=attached)
    if ordertype == "stop-loss":
        return OrderRequest(_side(form["type"]), "market", trigger=Decimal(form["price"]), attached_stop=attached)
    if ordertype == "limit":
        return OrderRequest(_side(form["type"]), "limit", limit=Decimal(form["price"]), attached_stop=attached)
    raise AssertionError(f"unread kraken ordertype {ordertype!r}")


def _coinbase_order(body: dict) -> OrderRequest:
    ((name, config),) = body["order_configuration"].items()
    side = _side(body["side"])
    if name == "market_market_ioc":
        return OrderRequest(side, "market")
    if name == "stop_limit_stop_limit_gtc":
        assert config["stop_direction"] == "STOP_DIRECTION_STOP_DOWN"
        return OrderRequest(side, "limit", trigger=Decimal(config["stop_price"]), limit=Decimal(config["limit_price"]))
    if name == "limit_limit_gtc":
        return OrderRequest(side, "limit", limit=Decimal(config["limit_price"]))
    raise AssertionError(f"unread coinbase order_configuration {name!r}")


def _binance_order(body: dict) -> OrderRequest:
    kind = body["type"]
    side = _side(body["side"])
    if kind == "MARKET":
        return OrderRequest(side, "market")
    if kind == "STOP_LOSS_LIMIT":
        return OrderRequest(side, "limit", trigger=Decimal(body["stopPrice"]), limit=Decimal(body["price"]))
    if kind == "LIMIT":
        _no_trigger_fields(body)
        return OrderRequest(side, "limit", limit=Decimal(body["price"]))
    raise AssertionError(f"unread binance type {kind!r}")


def _bybit_order(body: dict) -> OrderRequest:
    side = _side(body["side"])
    trigger = None
    if body["orderFilter"] == "StopOrder":
        assert body["triggerDirection"] == 2, "a sell stop triggers on a fall"
        trigger = Decimal(body["triggerPrice"])
    else:
        assert body["orderFilter"] == "Order"
        assert "triggerPrice" not in body
    if body["orderType"] == "Market":
        return OrderRequest(side, "market", trigger=trigger)
    if body["orderType"] == "Limit":
        return OrderRequest(side, "limit", trigger=trigger, limit=Decimal(body["price"]))
    raise AssertionError(f"unread bybit orderType {body['orderType']!r}")


def _gate_order(path: str, body: dict) -> OrderRequest:
    if path.endswith("/spot/orders"):
        assert body["type"] == "market"
        return OrderRequest(_side(body["side"]), "market")
    assert path.endswith("/spot/price_orders"), path
    put, trigger = body["put"], body["trigger"]
    assert trigger["rule"] == "<=", "a sell stop triggers on a fall"
    expiry = int(trigger["expiration"])
    if put["type"] == "limit":
        return OrderRequest(
            _side(put["side"]),
            "limit",
            trigger=Decimal(trigger["price"]),
            limit=Decimal(put["price"]),
            expiry_seconds=expiry,
        )
    return OrderRequest(_side(put["side"]), "market", trigger=Decimal(trigger["price"]), expiry_seconds=expiry)


def _okx_order(path: str, body: dict) -> OrderRequest:
    side = _side(body["side"])
    if path.endswith("/api/v5/trade/order"):
        assert body["ordType"] == "market"
        return OrderRequest(side, "market")
    assert path.endswith("/api/v5/trade/order-algo"), path
    assert body["ordType"] == "conditional"
    trigger = Decimal(body["slTriggerPx"])
    if body["slOrdPx"] == "-1":  # OKX's market-on-trigger value
        return OrderRequest(side, "market", trigger=trigger)
    return OrderRequest(side, "limit", trigger=trigger, limit=Decimal(body["slOrdPx"]))


def _kucoin_order(path: str, body: dict) -> OrderRequest:
    side = _side(body["side"])
    trigger = Decimal(body["stopPrice"]) if path.endswith("/api/v1/stop-order") else None
    if trigger is None:
        _no_trigger_fields(body)
    if body["type"] == "market":
        return OrderRequest(side, "market", trigger=trigger)
    assert body["type"] == "limit"
    return OrderRequest(side, "limit", trigger=trigger, limit=Decimal(body["price"]))


def _htx_order(path: str, body: dict) -> OrderRequest:
    if path.endswith("/v1/order/orders/place"):
        assert body["type"] == "buy-market"
        return OrderRequest("buy", "market")
    assert path.endswith("/v2/algo-orders"), path
    trigger = Decimal(body["stopPrice"])
    if body["orderType"] == "market":
        return OrderRequest(_side(body["orderSide"]), "market", trigger=trigger)
    assert body["orderType"] == "limit"
    return OrderRequest(_side(body["orderSide"]), "limit", trigger=trigger, limit=Decimal(body["orderPrice"]))


def _cryptocom_order(path: str, body: dict) -> OrderRequest:
    params = body["params"]
    side = _side(params["side"])
    if path.endswith("/private/create-order"):
        assert params["type"] == "MARKET"
        return OrderRequest(side, "market")
    assert path.endswith("/private/advanced/create-order"), path
    if params["type"] == "STOP_LOSS":
        return OrderRequest(side, "market", trigger=Decimal(params["ref_price"]))
    assert params["type"] == "STOP_LIMIT"
    return OrderRequest(side, "limit", trigger=Decimal(params["ref_price"]), limit=Decimal(params["price"]))


def _plain_order(body: dict) -> OrderRequest:
    """Pionex, Ourbit and Toobit: MARKET or LIMIT, never a trigger field."""
    _no_trigger_fields(body)
    side = _side(body["side"])
    if body["type"] == "MARKET":
        return OrderRequest(side, "market")
    assert body["type"] == "LIMIT"
    return OrderRequest(side, "limit", limit=Decimal(body["price"]))


def _path(url: str) -> str:
    return url.split("?", 1)[0]


# ---- one probe per venue: place an entry with a stop, read what was sent --


def _ed25519_secret() -> str:
    seed = b"\x01" * 32
    public = ed25519.Ed25519PrivateKey.from_private_bytes(seed).public_key().public_bytes_raw()
    return base64.b64encode(seed + public).decode("ascii")


def _kraken(tmp: Path) -> Observed:
    from krellbot.venues.kraken import KrakenVenue

    transport = FakeKrakenTransport(responses=[{"error": [], "result": {"txid": ["TXENTRY"]}}])
    venue = KrakenVenue(
        api_key="FAKE_KEY_FOR_KRAKEN_TESTS",
        secret_b64=base64.b64encode(b"k" * 64).decode("ascii"),
        transport=transport,
        now_ms=lambda: 1_700_000_000_000,
        min_interval_ms=0,
        home=tmp,
    )
    venue.place_entry_with_stop("coid", QTY, STOP, pair="XBTUSD")
    forms = [call.form for call in transport.calls if call.url.endswith("/AddOrder")]
    return _mechanism_shown_by([_kraken_order(form) for form in forms])


def _coinbase(tmp: Path) -> Observed:
    from krellbot.venues.coinbase import CoinbaseVenue

    transport = FakeCoinbaseTransport(
        post_responses=[
            {"success": True, "success_response": {"order_id": "ENT", "status": "FILLED"}},
            {"success": True, "success_response": {"order_id": "STP"}},
        ],
    )
    venue = CoinbaseVenue(
        api_key_name="orgs/abc/keys/xyz",
        api_secret=_ed25519_secret(),
        transport=transport,
        product_id="BTC-USD",
        now_fn=lambda: 1_700_000_000,
        nonce_fn=lambda: "aa" * 16,
    )
    venue.place_entry_with_stop("coid", QTY, STOP, pair="BTC-USD")
    bodies = [c.body for c in transport.calls if c.method == "POST" and c.url.endswith("/api/v3/brokerage/orders")]
    return _mechanism_shown_by([_coinbase_order(body) for body in bodies])


def _binance(tmp: Path) -> Observed:
    from krellbot.venues.binance import BinanceVenue

    transport = FakeBinanceTransport()
    venue = BinanceVenue(api_key="k", api_secret="s", transport=transport, now_fn=lambda: 1_700_000_000_000)
    venue.place_entry_with_stop("coid", QTY, STOP, pair="BTCUSDT")
    bodies = [c.body for c in transport.calls if c.method == "POST" and _path(c.url).endswith("/api/v3/order")]
    return _mechanism_shown_by([_binance_order(body) for body in bodies])


def _bybit(tmp: Path) -> Observed:
    from krellbot.venues.bybit import BybitVenue

    transport = FakeBybitTransport()
    venue = BybitVenue(key_id="k", api_secret="s", transport=transport, now_fn=lambda: 1_658_384_314_791)
    venue.place_entry_with_stop("coid", QTY, STOP, pair="BTCUSDT")
    bodies = [c.body for c in transport.calls if c.method == "POST" and _path(c.url).endswith("/v5/order/create")]
    return _mechanism_shown_by([_bybit_order(body) for body in bodies])


def _gate(tmp: Path) -> Observed:
    from krellbot.venues.gate import GateVenue

    transport = FakeGateTransport()
    venue = GateVenue(api_key="k", api_secret="s", transport=transport, now_fn=lambda: 1_541_993_715_000)
    venue.place_entry_with_stop("coid", QTY, STOP, pair="BTC-USDT")
    posts = [c for c in transport.calls if c.method == "POST"]
    return _mechanism_shown_by([_gate_order(_path(c.url), c.body) for c in posts])


def _okx(tmp: Path) -> Observed:
    from krellbot.venues.okx import OkxVenue

    transport = FakeOkxTransport()
    venue = OkxVenue(api_key="k", api_secret="s", passphrase="p", transport=transport, now_fn=lambda: 1_700_000_000_000)
    venue.place_entry_with_stop("coid", QTY, STOP, pair="BTC-USDT")
    posts = [c for c in transport.calls if c.method == "POST"]
    return _mechanism_shown_by([_okx_order(_path(c.url), c.body) for c in posts])


def _kucoin(tmp: Path) -> Observed:
    from krellbot.venues.kucoin import KucoinVenue

    transport = FakeKucoinTransport()
    venue = KucoinVenue(key_id="k", api_secret="s", sign_tag="t", transport=transport, now_fn=lambda: 1_541_993_715_000)
    venue.place_entry_with_stop("coid", QTY, STOP, pair="BTC-USDT")
    posts = [c for c in transport.calls if c.method == "POST"]
    return _mechanism_shown_by([_kucoin_order(_path(c.url), c.body) for c in posts])


def _htx(tmp: Path) -> Observed:
    from krellbot.venues.htx import HtxVenue

    transport = FakeHtxTransport()
    venue = HtxVenue("key", "HTX-SYNTHETIC-SECRET", transport, now_fn=lambda: "2026-01-01T00:00:00")
    venue.place_entry_with_stop("coid", Decimal("0.0001"), STOP, pair="BTCUSDT")
    return _mechanism_shown_by([_htx_order(_path(url), body) for url, body in transport.posts])


def _cryptocom(tmp: Path) -> Observed:
    from krellbot.venues.cryptocom import CryptocomVenue

    transport = FakeCryptocomTransport()
    venue = CryptocomVenue("key", "CRYPTOCOM-SYNTHETIC-SECRET", transport, now_fn=lambda: "1610905028000")
    venue.place_entry_with_stop("coid", Decimal("0.001"), STOP, pair="BTC-USDT")
    return _mechanism_shown_by([_cryptocom_order(_path(url), body) for url, body in transport.posts])


def _pionex(tmp: Path) -> Observed:
    from krellbot.venues.pionex import PionexVenue

    transport = FakePionexTransport()
    venue = PionexVenue(key_id="k", api_secret="s", transport=transport, now_fn=lambda: 1_541_993_715_000)
    venue.place_entry_with_stop("coid", QTY, STOP, pair="BTC-USDT")
    bodies = [c.body for c in transport.calls if c.method == "POST" and _path(c.url).endswith("/api/v1/trade/order")]
    return _mechanism_shown_by([_plain_order(body) for body in bodies])


def _ourbit(tmp: Path) -> Observed:
    from krellbot.venues.ourbit import OurbitVenue

    transport = FakeOurbitTransport()
    venue = OurbitVenue(key_id="k", api_secret="s", transport=transport, now_fn=lambda: 1_680_885_532_722)
    venue.place_entry_with_stop("coid", QTY, STOP, pair="BTCUSDT")
    bodies = [c.body for c in transport.calls if c.method == "POST" and _path(c.url).endswith("/api/v3/order")]
    return _mechanism_shown_by([_plain_order(body) for body in bodies])


def _toobit(tmp: Path) -> Observed:
    from krellbot.venues.toobit import ToobitVenue

    transport = FakeToobitTransport()
    venue = ToobitVenue(key_id="k", api_secret="s", transport=transport, now_fn=lambda: 1_680_885_532_722)
    venue.place_entry_with_stop("coid", QTY, STOP, pair="BTCUSDT")
    bodies = [c.body for c in transport.calls if c.method == "POST" and _path(c.url).endswith("/api/v1/spot/order")]
    return _mechanism_shown_by([_plain_order(body) for body in bodies])


def _requests_recorded(transport: object) -> list[object]:
    recorded: list[object] = []
    for name in ("calls", "gets", "posts"):
        recorded.extend(getattr(transport, name, []) or [])
    return recorded


def _refuses_every_order(build: Callable[[], tuple[object, object]], pair: str) -> Observed:
    """The adapter refuses the entry and every stop change before any request."""
    venue, transport = build()
    with pytest.raises(NotImplementedError, match="order mutations are disabled"):
        venue.place_entry_with_stop("coid", QTY, STOP, pair=pair)
    with pytest.raises(NotImplementedError, match="order mutations are disabled"):
        venue.raise_stop(pair, STOP)
    assert not hasattr(venue, "place_stop"), "an adapter that places no orders must not offer to rest a stop"
    assert _requests_recorded(transport) == []
    return _mechanism_shown_by([])


def _bitget(tmp: Path) -> Observed:
    from krellbot.venues.bitget import BitgetVenue

    def build():
        transport = FakeBitgetTransport()
        return BitgetVenue("k", "s", "p", transport, now_fn=lambda: 1_700_000_000_000), transport

    return _refuses_every_order(build, "BTCUSDT")


def _deepcoin(tmp: Path) -> Observed:
    from krellbot.venues.deepcoin import DeepcoinVenue

    def build():
        transport = FakeDeepcoinTransport()
        venue = DeepcoinVenue(
            key_id="k", api_secret="s", passphrase="p", transport=transport, now_fn=lambda: 1_700_000_000_000
        )
        return venue, transport

    return _refuses_every_order(build, "BTC-USDT")


def _lbank(tmp: Path) -> Observed:
    from krellbot.venues.lbank import LbankVenue

    def build():
        transport = FakeLbankTransport()
        venue = LbankVenue(
            key_id="k",
            api_secret="s",
            transport=transport,
            now_fn=lambda: 1_700_000_000_000,
            echo_fn=lambda: "LBANKECHOSTR0123456789ABCDEF01",
        )
        return venue, transport

    return _refuses_every_order(build, "BTC-USDT")


def _mexc(tmp: Path) -> Observed:
    from krellbot.venues.mexc import MexcVenue

    def build():
        transport = FakeMexcTransport()
        return MexcVenue(key_id="k", api_secret="s", transport=transport, now_fn=lambda: 1_680_885_532_722), transport

    return _refuses_every_order(build, "BTCUSDT")


def _xt(tmp: Path) -> Observed:
    from krellbot.venues.xt import XtVenue

    def build():
        transport = FakeXtTransport()
        return XtVenue(key_id="k", api_secret="s", transport=transport, now_fn=lambda: 1_680_885_532_722), transport

    return _refuses_every_order(build, "BTCUSDT")


def _no_adapter(venue: str) -> Callable[[Path], Observed]:
    def probe(tmp: Path) -> Observed:
        del tmp
        assert importlib.util.find_spec(f"krellbot.venues.{venue}") is None, f"{venue} now has an adapter"
        return _mechanism_shown_by([])

    return probe


class _GrowingReader:
    """Candle reader whose bars the test appends, like a feed between ticks."""

    def __init__(self, candles: list[Candle]) -> None:
        self.candles = list(candles)

    def __call__(self, venue: str, pair: str) -> list[Candle]:
        del venue, pair
        return list(self.candles)


def _bar(ts_ms: int, *, low: str) -> Candle:
    return Candle(
        ts_ms=ts_ms,
        open=Decimal(10),
        high=Decimal(11),
        low=Decimal(low),
        close=Decimal(10),
        volume=Decimal(100),
    )


def _paper(tmp: Path) -> Observed:
    """Paper sends nothing: the stop rests in the wallet and a bar's low fills it."""
    from krellbot.venues.paper import PaperVenue

    rules = PairRules(ordermin=Decimal("0.0001"), costmin=Decimal("0.5"), lot_decimals=8, price_decimals=5)
    reader = _GrowingReader([_bar(0, low="9")])
    venue = PaperVenue(
        "kraken", rules_provider=lambda pair: rules, candle_reader=reader, home=tmp, starting_cash=Decimal(1000)
    )
    stop = Decimal("8.5")
    venue.place_entry_with_stop("coid", Decimal(5), stop, pair="SUIUSD")
    resting = [o for o in venue.snapshot().open_orders if o.stop_price is not None]
    assert [(o.side, o.stop_price) for o in resting] == [("sell", stop)]

    reader.candles.append(_bar(3_600_000, low="8.6"))  # above the stop: nothing fills
    assert [o.stop_price for o in venue.snapshot().open_orders if o.stop_price is not None] == [stop]

    reader.candles.append(_bar(7_200_000, low="8.4"))  # the low reaches the stop
    truth = venue.snapshot()
    assert [o for o in truth.open_orders if o.stop_price is not None] == []
    assert [f.side for f in truth.recent_fills] == ["buy", "sell"]
    return (MECHANISM_EMULATED_BAR_LOW, None, None)


_PROBES: dict[str, Callable[[Path], Observed]] = {
    "paper": _paper,
    "kraken": _kraken,
    "coinbase": _coinbase,
    "binance": _binance,
    "bybit": _bybit,
    "gate": _gate,
    "okx": _okx,
    "kucoin": _kucoin,
    "htx": _htx,
    "cryptocom": _cryptocom,
    "pionex": _pionex,
    "ourbit": _ourbit,
    "toobit": _toobit,
    "bitget": _bitget,
    "deepcoin": _deepcoin,
    "lbank": _lbank,
    "mexc": _mexc,
    "xt": _xt,
    **{venue: _no_adapter(venue) for venue in ("binanceus", "bingx", "bitmart", "btcc", "coinex", "phemex", "weex")},
}


# ---- the declaration -----------------------------------------------------


@pytest.mark.usefixtures("live_capable_release")
@pytest.mark.parametrize("venue", sorted(_PROBES))
def test_declared_mechanism_is_what_the_adapter_sends(venue: str, tmp_path: Path) -> None:
    declared = protective_stop_mechanism(venue)
    observed = _PROBES[venue](tmp_path)
    assert (declared.mechanism, declared.limit_buffer_bps, declared.expiry_seconds) == observed


def test_declared_mechanisms_name_the_expected_venues() -> None:
    """The venue groups the adapters' own docs describe, spelled out once."""
    by_mechanism: dict[str, set[str]] = {}
    for entry in protective_stop_mechanisms():
        by_mechanism.setdefault(entry.mechanism, set()).add(entry.venue)
    assert by_mechanism == {
        MECHANISM_EMULATED_BAR_LOW: {"paper"},
        MECHANISM_ATTACHED_STOP_LOSS: {"kraken"},
        MECHANISM_STOP_LIMIT_WITH_BUFFER: {"coinbase", "binance", "bybit", "okx", "kucoin"},
        MECHANISM_TRIGGER_ORDER: {"gate", "htx", "cryptocom"},
        MECHANISM_RESTING_LIMIT_SELL: {"pionex", "ourbit", "toobit"},
        MECHANISM_ORDERS_DISABLED: {
            "bitget",
            "deepcoin",
            "lbank",
            "mexc",
            "xt",
            "binanceus",
            "bingx",
            "bitmart",
            "btcc",
            "coinex",
            "phemex",
            "weex",
        },
    }
    gate = protective_stop_mechanism("gate")
    assert (gate.limit_buffer_bps, gate.expiry_seconds) == (50, 30 * 86_400)


def test_every_venue_declares_one_mechanism_and_every_one_is_probed() -> None:
    declared = [entry.venue for entry in protective_stop_mechanisms()]
    assert declared == sorted(set(declared))
    assert set(declared) == set(kb_secrets.VENUES) | {"paper"}
    assert set(declared) == set(_PROBES)


def test_every_declared_mechanism_is_unqualified() -> None:
    for entry in protective_stop_mechanisms():
        assert entry.mechanism in PROTECTIVE_STOP_MECHANISMS, entry
        assert entry.qualification == "unqualified", entry
        assert entry.to_dict() == {
            "venue": entry.venue,
            "mechanism": entry.mechanism,
            "qualification": "unqualified",
            "limit_buffer_bps": entry.limit_buffer_bps,
            "expiry_seconds": entry.expiry_seconds,
        }


def test_an_unknown_venue_declares_orders_disabled() -> None:
    for venue in ("nonesuch", "", "Kraken"):
        entry = protective_stop_mechanism(venue)
        assert entry.venue == venue
        assert entry.mechanism == MECHANISM_ORDERS_DISABLED
        assert entry.qualification == "unqualified"
        assert (entry.limit_buffer_bps, entry.expiry_seconds) == (None, None)


def test_stop_capability_table_is_unchanged_beside_the_mechanisms() -> None:
    assert capabilities._CAPABILITY_BY_VENUE == {"paper": "emulated"}
    for entry in protective_stop_mechanisms():
        expected = "emulated" if entry.venue == "paper" else "unsupported"
        assert stop_capability(entry.venue) == expected, entry.venue


# ---- shown beside the live guardrails ------------------------------------


def test_guardrails_snapshot_shows_the_venue_mechanism_without_a_new_rail(home: Path) -> None:
    kraken = live_guardrails.snapshot(home, venue="kraken", now=1_700_000_000).to_dict()
    assert kraken["protective_stop"] == {
        "venue": "kraken",
        "mechanism": "attached_stop_loss",
        "qualification": "unqualified",
        "limit_buffer_bps": None,
        "expiry_seconds": None,
    }
    assert [rail["id"] for rail in kraken["rails"]] == [
        "paper_only_rail",
        "kill_switch",
        "grant_expiry",
        "stop_required",
        "max_account_pct",
    ]

    # Informational: a venue whose stop would rest as a plain limit sell
    # blocks exactly what Kraken blocks, and nothing is journaled.
    pionex = live_guardrails.evaluate(home, venue=" Pionex ", journal=False, now=1_700_000_000)
    assert pionex["protective_stop"] == protective_stop_mechanism("pionex").to_dict()
    assert pionex["blocking_codes"] == kraken["blocking_codes"]
    assert pionex["journaled_codes"] == []

    # A snapshot built without the field still reports its venue's entry.
    bare = live_guardrails.GuardrailsSnapshot(
        venue="gate", pair=None, pack=None, rails=(), blocking_codes=(), ok=True
    ).to_dict()
    assert bare["protective_stop"] == protective_stop_mechanism("gate").to_dict()


def test_live_guardrails_route_serves_the_venue_mechanism(home: Path) -> None:
    from starlette.testclient import TestClient

    from krellbot.api.app import create_app

    token = "boot-protective-stop"
    origin = f"http://127.0.0.1:{TEST_PORT}"
    app = create_app(home=home, port=TEST_PORT, bootstrap_token=token)
    client = TestClient(app, base_url=origin)
    boot = client.post(
        "/api/v1/session/bootstrap",
        content=json.dumps({"token": token}),
        headers={"Origin": origin, "Content-Type": "application/json"},
    )
    assert boot.status_code == 200, boot.text
    session = boot.cookies.get("krellbot_session") or client.cookies.get("krellbot_session")
    assert session
    response = client.get(
        "/api/v1/operations/live-guardrails?venue=gate",
        headers={"Origin": origin, "Cookie": f"krellbot_session={session}"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["protective_stop"] == {
        "venue": "gate",
        "mechanism": "trigger_order",
        "qualification": "unqualified",
        "limit_buffer_bps": 50,
        "expiry_seconds": 2_592_000,
    }
