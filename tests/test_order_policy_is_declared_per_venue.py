"""Each venue declares its order policy, and the declaration is what the code does.

`domain.capabilities` declares, beside the protective-stop mechanism (which
it reuses, never copies, and leaves unchanged with the pinned
`stop_capability` table), what each venue's adapter sends for an entry and
for an exit, what the engine does when a position has no resting stop, and
the slippage that simulated fills assume.

Here each adapter places an entry with a stop and then an exit through the
fake transport its own tests use. The order type is read from the venue's own
type field, and a market order must carry no key that names a price (one
that contains ``price`` or ends in ``px``, in any case) at any depth of the
request the adapter builds. Kraken's ``close[price]``, the trigger of the
stop-loss attached to its entry, is the one exception.
Adapters that refuse orders, and venues with no adapter, must send nothing.
What happens to a position with no resting stop follows the run tick's own
test, ``callable(getattr(venue, "place_stop", None))``: with ``place_stop``
the tick places a new stop when it can and sends a market sell only if the
venue refuses it; without it the tick sends a market sell. Those two
branches are pinned by ``tests/test_live_missing_stop_is_replaced_not_sold.py``.
The slippage is read back from the fills of the paper wallet and of a
research backtest on synthetic bars, never market data. A change to an
adapter, the paper wallet or the research engine fails here until the
declaration changes with it.

Fake transports only. Live order code is reached through the
`live_capable_release` fixture, never through configuration.
"""

from __future__ import annotations

import base64
import csv
import importlib.util
import json
from collections.abc import Callable, Mapping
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
from krellbot.application.research import ResearchRequest, ResearchService
from krellbot.domain import capabilities
from krellbot.domain.capabilities import (
    MISSING_STOP_ACTIONS,
    MISSING_STOP_NONE,
    MISSING_STOP_PLACED_AGAIN,
    MISSING_STOP_SOLD_AT_MARKET,
    ORDER_KINDS,
    ORDER_MARKET,
    ORDER_NONE,
    SIMULATED_SLIPPAGE_BPS,
    order_policies,
    order_policy,
    protective_stop_mechanism,
    protective_stop_mechanisms,
    stop_capability,
)
from krellbot.pack.model import Candle
from krellbot.venues.base import PairRules

STOP = Decimal(90000)
QTY = Decimal("0.01")
TEN_THOUSAND = Decimal(10_000)

Observed = tuple[str, str, str]


@dataclass(frozen=True)
class PlacedOrder:
    """One order request read from the venue's own fields.

    ``kind`` is ``market`` only when the venue's type field says market and
    no key of the request names a price, at any depth; otherwise it names
    what was sent.
    """

    side: str
    kind: str


# Kraken attaches the protective stop to its market entry, and
# ``close[price]`` is the trigger of that stop-loss (the M32.3 mechanism test
# pins it), not a price for the entry: the one key that names a price that a
# market order may carry.
_KRAKEN_ATTACHED_STOP_TRIGGER = "close[price]"


def _price_keys(request: object) -> list[str]:
    """Every key, at any depth of ``request``, that names a price.

    A key names a price when it contains ``price`` or ends in ``px``, in any
    case: a limit, a stop or a trigger price, whatever the venue calls it.
    """
    found: list[str] = []
    if isinstance(request, Mapping):
        for key, value in request.items():
            name = str(key).lower()
            if "price" in name or name.endswith("px"):
                found.append(str(key))
            found.extend(_price_keys(value))
    elif isinstance(request, list | tuple):
        for item in request:
            found.extend(_price_keys(item))
    return found


def _side(raw: str) -> str:
    side = raw.lower()
    assert side in {"buy", "sell"}, raw
    return side


def _placed(
    side: str,
    says_market: bool,
    request: Mapping[str, object],
    sent: str,
    *,
    exempt: frozenset[str] = frozenset(),
) -> PlacedOrder:
    """Read one order from ``request``, the whole request the adapter built."""
    if not says_market:
        return PlacedOrder(_side(side), sent)
    priced = sorted(key for key in _price_keys(request) if key not in exempt)
    return PlacedOrder(_side(side), ORDER_MARKET if not priced else f"market priced by {', '.join(priced)}")


def _path(url: str) -> str:
    return url.split("?", 1)[0]


# ---- one reader per venue: an order request into PlacedOrder -------------


def _kraken_order(path: str, form: dict[str, str]) -> PlacedOrder:
    del path
    attached_stop = form.get("close[ordertype]") == "stop-loss"
    exempt = frozenset({_KRAKEN_ATTACHED_STOP_TRIGGER}) if attached_stop else frozenset()
    return _placed(form["type"], form["ordertype"] == "market", form, form["ordertype"], exempt=exempt)


def _coinbase_order(path: str, body: dict) -> PlacedOrder:
    del path
    ((name, _config),) = body["order_configuration"].items()
    return _placed(body["side"], name == "market_market_ioc", body, name)


def _binance_order(path: str, body: dict) -> PlacedOrder:
    del path
    return _placed(body["side"], body["type"] == "MARKET", body, body["type"])


def _bybit_order(path: str, body: dict) -> PlacedOrder:
    del path
    says_market = body["orderType"] == "Market" and body["orderFilter"] == "Order"
    return _placed(body["side"], says_market, body, f"{body['orderType']} {body['orderFilter']}")


def _gate_order(path: str, body: dict) -> PlacedOrder:
    if path.endswith("/spot/orders"):
        return _placed(body["side"], body["type"] == "market", body, body["type"])
    assert path.endswith("/spot/price_orders"), path
    return _placed(body["put"]["side"], False, body, "price-triggered order")


def _okx_order(path: str, body: dict) -> PlacedOrder:
    if path.endswith("/api/v5/trade/order"):
        return _placed(body["side"], body["ordType"] == "market", body, body["ordType"])
    assert path.endswith("/api/v5/trade/order-algo"), path
    return _placed(body["side"], False, body, body["ordType"])


def _kucoin_order(path: str, body: dict) -> PlacedOrder:
    if path.endswith("/api/v1/hf/orders"):
        return _placed(body["side"], body["type"] == "market", body, body["type"])
    assert path.endswith("/api/v1/stop-order"), path
    return _placed(body["side"], False, body, "stop order")


def _htx_order(path: str, body: dict) -> PlacedOrder:
    if path.endswith("/v1/order/orders/place"):
        side, _, word = body["type"].partition("-")
        return _placed(side, word == "market", body, body["type"])
    assert path.endswith("/v2/algo-orders"), path
    return _placed(body["orderSide"], False, body, "algo order")


def _cryptocom_order(path: str, body: dict) -> PlacedOrder:
    params = body["params"]
    if path.endswith("/private/create-order"):
        return _placed(params["side"], params["type"] == "MARKET", body, params["type"])
    assert path.endswith("/private/advanced/create-order"), path
    return _placed(params["side"], False, params, params["type"])


def _plain_order(path: str, body: dict) -> PlacedOrder:
    """Pionex, Ourbit and Toobit: one order endpoint, MARKET or LIMIT."""
    del path
    return _placed(body["side"], body["type"] == "MARKET", body, body["type"])


# ---- one probe per venue: an entry with a stop, then an exit ---------------

Requests = Callable[[object], list[tuple[str, dict]]]


def _posts_to(*suffixes: str) -> Requests:
    def requests(transport: object) -> list[tuple[str, dict]]:
        return [
            (_path(c.url), c.body) for c in transport.calls if c.method == "POST" and _path(c.url).endswith(suffixes)
        ]

    return requests


def _recorded_posts(transport: object) -> list[tuple[str, dict]]:
    return [(_path(url), body) for url, body in transport.posts]


def _kraken_requests(transport: object) -> list[tuple[str, dict]]:
    return [(_path(call.url), call.form) for call in transport.calls if call.url.endswith("/AddOrder")]


def _missing_stop(adapter: type) -> str:
    """What the run tick does for a position with no resting stop on this adapter."""
    if callable(getattr(adapter, "place_stop", None)):
        return MISSING_STOP_PLACED_AGAIN
    return MISSING_STOP_SOLD_AT_MARKET


def _entry_then_exit(
    venue: object, transport: object, requests: Requests, read: Callable[[str, dict], PlacedOrder], pair: str, qty
) -> Observed:
    """``(entry, exit, missing_stop)`` as the venue would receive them.

    The entry is the first order the entry call sends (the protective stop
    that may follow it is pinned by the mechanism test). The exit call must
    send exactly one order, a sell.
    """
    venue.place_entry_with_stop("entry-coid", qty, STOP, pair=pair)
    sent = requests(transport)
    assert sent, "the entry sent no order"
    entry = read(*sent[0])
    assert entry.side == "buy", entry
    venue.place_exit("exit-coid", qty, pair=pair)
    after = requests(transport)[len(sent) :]
    assert len(after) == 1, f"expected exactly one exit order, got {after}"
    exit_order = read(*after[0])
    assert exit_order.side == "sell", exit_order
    return (entry.kind, exit_order.kind, _missing_stop(type(venue)))


def _ed25519_secret() -> str:
    seed = b"\x01" * 32
    public = ed25519.Ed25519PrivateKey.from_private_bytes(seed).public_key().public_bytes_raw()
    return base64.b64encode(seed + public).decode("ascii")


def _kraken(tmp: Path) -> Observed:
    from krellbot.venues.kraken import KrakenVenue

    transport = FakeKrakenTransport(
        responses=[
            {"error": [], "result": {"txid": ["TXENTRY"]}},
            {"error": [], "result": {"txid": ["TXEXIT"]}},
        ]
    )
    venue = KrakenVenue(
        api_key="FAKE_KEY_FOR_KRAKEN_TESTS",
        secret_b64=base64.b64encode(b"k" * 64).decode("ascii"),
        transport=transport,
        now_ms=lambda: 1_700_000_000_000,
        min_interval_ms=0,
        home=tmp,
    )
    return _entry_then_exit(venue, transport, _kraken_requests, _kraken_order, "XBTUSD", QTY)


def _coinbase(tmp: Path) -> Observed:
    from krellbot.venues.coinbase import CoinbaseVenue

    transport = FakeCoinbaseTransport(
        post_responses=[
            {"success": True, "success_response": {"order_id": "ENT", "status": "FILLED"}},
            {"success": True, "success_response": {"order_id": "STP"}},
            {"success": True, "success_response": {"order_id": "EXT", "status": "FILLED"}},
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
    requests = _posts_to("/api/v3/brokerage/orders")
    return _entry_then_exit(venue, transport, requests, _coinbase_order, "BTC-USD", QTY)


def _binance(tmp: Path) -> Observed:
    from krellbot.venues.binance import BinanceVenue

    transport = FakeBinanceTransport()
    venue = BinanceVenue(api_key="k", api_secret="s", transport=transport, now_fn=lambda: 1_700_000_000_000)
    return _entry_then_exit(venue, transport, _posts_to("/api/v3/order"), _binance_order, "BTCUSDT", QTY)


def _bybit(tmp: Path) -> Observed:
    from krellbot.venues.bybit import BybitVenue

    transport = FakeBybitTransport()
    venue = BybitVenue(key_id="k", api_secret="s", transport=transport, now_fn=lambda: 1_658_384_314_791)
    return _entry_then_exit(venue, transport, _posts_to("/v5/order/create"), _bybit_order, "BTCUSDT", QTY)


def _gate(tmp: Path) -> Observed:
    from krellbot.venues.gate import GateVenue

    transport = FakeGateTransport()
    venue = GateVenue(api_key="k", api_secret="s", transport=transport, now_fn=lambda: 1_541_993_715_000)
    requests = _posts_to("/spot/orders", "/spot/price_orders")
    return _entry_then_exit(venue, transport, requests, _gate_order, "BTC-USDT", QTY)


def _okx(tmp: Path) -> Observed:
    from krellbot.venues.okx import OkxVenue

    transport = FakeOkxTransport()
    venue = OkxVenue(api_key="k", api_secret="s", passphrase="p", transport=transport, now_fn=lambda: 1_700_000_000_000)
    requests = _posts_to("/api/v5/trade/order", "/api/v5/trade/order-algo")
    return _entry_then_exit(venue, transport, requests, _okx_order, "BTC-USDT", QTY)


def _kucoin(tmp: Path) -> Observed:
    from krellbot.venues.kucoin import KucoinVenue

    transport = FakeKucoinTransport()
    venue = KucoinVenue(key_id="k", api_secret="s", sign_tag="t", transport=transport, now_fn=lambda: 1_541_993_715_000)
    requests = _posts_to("/api/v1/hf/orders", "/api/v1/stop-order")
    return _entry_then_exit(venue, transport, requests, _kucoin_order, "BTC-USDT", QTY)


def _htx(tmp: Path) -> Observed:
    from krellbot.venues.htx import HtxVenue

    transport = FakeHtxTransport()
    venue = HtxVenue("key", "HTX-SYNTHETIC-SECRET", transport, now_fn=lambda: "2026-01-01T00:00:00")
    return _entry_then_exit(venue, transport, _recorded_posts, _htx_order, "BTCUSDT", Decimal("0.0001"))


def _cryptocom(tmp: Path) -> Observed:
    from krellbot.venues.cryptocom import CryptocomVenue

    transport = FakeCryptocomTransport()
    venue = CryptocomVenue("key", "CRYPTOCOM-SYNTHETIC-SECRET", transport, now_fn=lambda: "1610905028000")
    return _entry_then_exit(venue, transport, _recorded_posts, _cryptocom_order, "BTC-USDT", Decimal("0.001"))


def _pionex(tmp: Path) -> Observed:
    from krellbot.venues.pionex import PionexVenue

    transport = FakePionexTransport()
    venue = PionexVenue(key_id="k", api_secret="s", transport=transport, now_fn=lambda: 1_541_993_715_000)
    return _entry_then_exit(venue, transport, _posts_to("/api/v1/trade/order"), _plain_order, "BTC-USDT", QTY)


def _ourbit(tmp: Path) -> Observed:
    from krellbot.venues.ourbit import OurbitVenue

    transport = FakeOurbitTransport()
    venue = OurbitVenue(key_id="k", api_secret="s", transport=transport, now_fn=lambda: 1_680_885_532_722)
    return _entry_then_exit(venue, transport, _posts_to("/api/v3/order"), _plain_order, "BTCUSDT", QTY)


def _toobit(tmp: Path) -> Observed:
    from krellbot.venues.toobit import ToobitVenue

    transport = FakeToobitTransport()
    venue = ToobitVenue(key_id="k", api_secret="s", transport=transport, now_fn=lambda: 1_680_885_532_722)
    return _entry_then_exit(venue, transport, _posts_to("/api/v1/spot/order"), _plain_order, "BTCUSDT", QTY)


def _requests_recorded(transport: object) -> list[object]:
    recorded: list[object] = []
    for name in ("calls", "gets", "posts"):
        recorded.extend(getattr(transport, name, []) or [])
    return recorded


def _refuses_every_order(build: Callable[[], tuple[object, object]], pair: str) -> Observed:
    """The adapter refuses the entry and the exit before any request."""
    venue, transport = build()
    with pytest.raises(NotImplementedError, match="order mutations are disabled"):
        venue.place_entry_with_stop("entry-coid", QTY, STOP, pair=pair)
    with pytest.raises(NotImplementedError, match="order mutations are disabled"):
        venue.place_exit("exit-coid", QTY, pair=pair)
    assert _requests_recorded(transport) == []
    # No entry can fill there, so no position can be left without its stop.
    return (ORDER_NONE, ORDER_NONE, MISSING_STOP_NONE)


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
        return (ORDER_NONE, ORDER_NONE, MISSING_STOP_NONE)

    return probe


# ---- the paper wallet ----------------------------------------------------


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


PAPER_CLOSE = Decimal(10)
PAPER_STOP = Decimal("8.5")
PAPER_QTY = Decimal(5)


def _paper_wallet(venue: str, home: Path, reader: _GrowingReader):
    from krellbot.venues.paper import PaperVenue

    rules = PairRules(ordermin=Decimal("0.0001"), costmin=Decimal("0.5"), lot_decimals=8, price_decimals=5)
    return PaperVenue(
        venue, rules_provider=lambda pair: rules, candle_reader=reader, home=home, starting_cash=Decimal(1000)
    )


def _paper_pair(venue: str) -> str:
    """A pair quoted in the asset the paper wallet seeds its cash in for ``venue``."""
    from krellbot.venues.paper import _seed_quote_asset

    return f"SUI{_seed_quote_asset(venue)}"


def _paper(tmp: Path) -> Observed:
    """Paper sends nothing: an entry and an exit fill at once, with no price asked."""
    from krellbot.venues.paper import PaperVenue

    venue = _paper_wallet("kraken", tmp, _GrowingReader([_bar(0, low="9")]))
    venue.place_entry_with_stop("entry-coid", PAPER_QTY, PAPER_STOP, pair="SUIUSD")
    truth = venue.snapshot()
    assert [f.side for f in truth.recent_fills] == ["buy"]
    assert [o for o in truth.open_orders if o.stop_price is None] == [], "a market buy leaves nothing resting"
    venue.place_exit("exit-coid", PAPER_QTY, pair="SUIUSD")
    assert [f.side for f in venue.snapshot().recent_fills] == ["buy", "sell"]
    return (ORDER_MARKET, ORDER_MARKET, _missing_stop(PaperVenue))


def _paper_slippage_bps(venue: str, tmp: Path) -> set[Decimal]:
    """Basis points each paper fill moved against the trade, read from its fill prices.

    A buy and a sell fill at the latest close, a stop at the stop (the bar
    opens above it), each moved by the slippage.
    """
    pair = _paper_pair(venue)
    wallet = _paper_wallet(venue, tmp / "round-trip", _GrowingReader([_bar(0, low="9")]))
    wallet.place_entry_with_stop("entry-coid", PAPER_QTY, PAPER_STOP, pair=pair)
    wallet.place_exit("exit-coid", PAPER_QTY, pair=pair)
    buy, sell = wallet.snapshot().recent_fills
    assert (buy.side, sell.side) == ("buy", "sell")

    reader = _GrowingReader([_bar(0, low="9")])
    stopped = _paper_wallet(venue, tmp / "stopped", reader)
    stopped.place_entry_with_stop("entry-coid", PAPER_QTY, PAPER_STOP, pair=pair)
    reader.candles.append(_bar(3_600_000, low="8.4"))  # the low reaches the stop
    fills = stopped.snapshot().recent_fills
    assert [f.side for f in fills] == ["buy", "sell"]
    stop_fill = fills[-1]
    stop_base = min(PAPER_STOP, Decimal(10))

    return {
        (buy.price / PAPER_CLOSE - 1) * TEN_THOUSAND,
        (1 - sell.price / PAPER_CLOSE) * TEN_THOUSAND,
        (1 - stop_fill.price / stop_base) * TEN_THOUSAND,
    }


# ---- a research backtest ---------------------------------------------------

# Synthetic bars, not market data (the round trip then entry-candle stop of
# tests/test_research_cost_assumptions.py): bar 3 buys at its open of 100,
# bar 5 sells at 100, bar 8 buys at 120 and its low of 100 reaches the stop of
# 108 (10% under the signal close of 120), which sells at min(108, 120).
RESEARCH_BARS = (
    (0, "90", "90", "90", "90"),
    (3_600_000, "90", "90", "90", "90"),
    (7_200_000, "90", "100", "90", "100"),
    (10_800_000, "100", "110", "95", "110"),
    (14_400_000, "110", "110", "100", "100"),
    (18_000_000, "100", "100", "100", "100"),
    (21_600_000, "100", "100", "100", "100"),
    (25_200_000, "100", "120", "100", "120"),
    (28_800_000, "120", "120", "100", "100"),
)
RESEARCH_OPEN = {ts: Decimal(o) for ts, o, _h, _low, _c in RESEARCH_BARS}
RESEARCH_STOP = Decimal(108)


def _research_pack(venue: str) -> dict:
    return {
        "schema_version": 1,
        "id": "synthetic-order-policy",
        "version": "1.0.0",
        "label": "Synthetic order policy",
        "author": "krellbot tests",
        "origin": "Synthetic regression data for the declared order policy; not market data.",
        "timeframe": "1h",
        "indicators": {"sma2": {"fn": "sma", "src": "close", "len": 2}},
        "entry": ["close", "crosses_above", "sma2"],
        "exit": ["close", "crosses_below", "sma2"],
        "risk": {"max_account_pct": 100, "stop": {"type": "pct", "pct": 10}},
        "markets": [{"venue": venue, "pair": "SUIUSD"}],
    }


def _research_slippage_bps(venue: str, home: Path) -> tuple[set[Decimal], dict]:
    """Basis points each backtest fill moved against the trade, and the run's receipt.

    The request sets no fee and no slippage of its own.
    """
    pack_path = home / "synthetic-order-policy-pack.json"
    pack_path.write_text(json.dumps(_research_pack(venue)), encoding="utf-8")
    csv_path = home / "synthetic-order-policy-candles.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["ts_ms", "open", "high", "low", "close", "volume"])
        for ts, o, h, low, c in RESEARCH_BARS:
            writer.writerow([ts, o, h, low, c, "100"])
    request = ResearchRequest(pack_path=pack_path, dataset_csv=csv_path, venue=venue)
    result = ResearchService(home=home).run(request)
    assert result.ok is True, result.refusal
    assert result.fills is not None
    legs = [(bar_ts, leg) for bar_ts, bar_legs in sorted(result.fills.items()) for leg in bar_legs]
    assert [(bar_ts, leg["side"], leg["is_stop"]) for bar_ts, leg in legs] == [
        (10_800_000, "buy", False),
        (18_000_000, "sell", False),
        (28_800_000, "buy", False),
        (28_800_000, "sell", True),
    ]
    moved: set[Decimal] = set()
    for bar_ts, leg in legs:
        price = Decimal(str(leg["price"]))
        bar_open = RESEARCH_OPEN[bar_ts]
        if leg["is_stop"]:
            moved.add((1 - price / min(RESEARCH_STOP, bar_open)) * TEN_THOUSAND)
        elif leg["side"] == "buy":
            moved.add((price / bar_open - 1) * TEN_THOUSAND)
        else:
            moved.add((1 - price / bar_open) * TEN_THOUSAND)
    return moved, result.legacy_receipt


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

# Research backtests a pack on a venue it names, never on "paper".
_RESEARCH_VENUES = sorted(set(_PROBES) - {"paper"})


# ---- the declaration -----------------------------------------------------


@pytest.mark.usefixtures("live_capable_release")
@pytest.mark.parametrize("venue", sorted(_PROBES))
def test_declared_entry_exit_and_missing_stop_are_what_the_code_does(venue: str, tmp_path: Path) -> None:
    declared = order_policy(venue)
    assert (declared.entry, declared.exit, declared.missing_stop) == _PROBES[venue](tmp_path)


@pytest.mark.parametrize("venue", sorted(_PROBES))
def test_declared_slippage_is_what_the_paper_wallet_fills_at(venue: str, tmp_path: Path) -> None:
    moved = _paper_slippage_bps("kraken" if venue == "paper" else venue, tmp_path)
    assert moved == {Decimal(order_policy(venue).simulated_slippage_bps)}


@pytest.mark.parametrize("venue", _RESEARCH_VENUES)
def test_declared_slippage_is_what_a_research_backtest_assumes_when_its_run_sets_none(venue: str, home: Path) -> None:
    moved, receipt = _research_slippage_bps(venue, home)
    declared = order_policy(venue).simulated_slippage_bps
    assert moved == {Decimal(declared)}
    assert (receipt["venue"], receipt["slippage_bps"], receipt["slippage_mult"]) == (venue, declared, 1.0)


@pytest.mark.parametrize("venue", sorted(_PROBES))
def test_declared_stop_is_the_venue_protective_stop_mechanism(venue: str) -> None:
    declared = order_policy(venue)
    assert declared.stop == protective_stop_mechanism(venue)
    assert declared.to_dict()["stop"] == protective_stop_mechanism(venue).to_dict()


def test_declared_order_policies_name_the_expected_venues() -> None:
    """The venue groups, spelled out once: who places a stop again, who sends a market sell, who takes no orders."""
    by_policy: dict[tuple[str, str, str], set[str]] = {}
    for entry in order_policies():
        by_policy.setdefault((entry.entry, entry.exit, entry.missing_stop), set()).add(entry.venue)
    assert by_policy == {
        (ORDER_MARKET, ORDER_MARKET, MISSING_STOP_PLACED_AGAIN): {"paper", "kraken", "coinbase"},
        (ORDER_MARKET, ORDER_MARKET, MISSING_STOP_SOLD_AT_MARKET): {
            "binance",
            "bybit",
            "gate",
            "okx",
            "kucoin",
            "htx",
            "cryptocom",
            "pionex",
            "ourbit",
            "toobit",
        },
        (ORDER_NONE, ORDER_NONE, MISSING_STOP_NONE): {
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
    assert {entry.simulated_slippage_bps for entry in order_policies()} == {SIMULATED_SLIPPAGE_BPS}


def test_a_venue_that_takes_no_orders_declares_none_where_its_stop_is_disabled() -> None:
    for entry in order_policies():
        takes_orders = entry.entry != ORDER_NONE
        assert (entry.exit != ORDER_NONE) == takes_orders, entry
        assert (entry.missing_stop != MISSING_STOP_NONE) == takes_orders, entry
        assert (entry.stop.mechanism != "orders_disabled") == takes_orders, entry


def test_every_venue_declares_one_order_policy_and_every_one_is_probed() -> None:
    declared = [entry.venue for entry in order_policies()]
    assert declared == sorted(set(declared))
    assert set(declared) == set(kb_secrets.VENUES) | {"paper"}
    assert set(declared) == set(_PROBES)
    assert set(declared) == {entry.venue for entry in protective_stop_mechanisms()}


def test_every_declared_order_policy_has_one_shape() -> None:
    for entry in order_policies():
        assert entry.entry in ORDER_KINDS, entry
        assert entry.exit in ORDER_KINDS, entry
        assert entry.missing_stop in MISSING_STOP_ACTIONS, entry
        assert type(entry.simulated_slippage_bps) is int, entry
        assert entry.to_dict() == {
            "venue": entry.venue,
            "entry": entry.entry,
            "exit": entry.exit,
            "stop": protective_stop_mechanism(entry.venue).to_dict(),
            "missing_stop": entry.missing_stop,
            "simulated_slippage_bps": entry.simulated_slippage_bps,
        }


def test_an_unknown_venue_declares_no_orders() -> None:
    for venue in ("nonesuch", "", "Kraken"):
        entry = order_policy(venue)
        assert entry.venue == venue
        assert (entry.entry, entry.exit, entry.missing_stop) == (ORDER_NONE, ORDER_NONE, MISSING_STOP_NONE)
        assert entry.stop == protective_stop_mechanism(venue)
        assert entry.stop.mechanism == "orders_disabled"
        assert entry.simulated_slippage_bps == SIMULATED_SLIPPAGE_BPS


def test_stop_capability_table_is_unchanged_beside_the_order_policy() -> None:
    assert capabilities._CAPABILITY_BY_VENUE == {"paper": "emulated"}
    for entry in order_policies():
        expected = "emulated" if entry.venue == "paper" else "unsupported"
        assert stop_capability(entry.venue) == expected, entry.venue


@pytest.mark.parametrize(
    ("fields", "kind"),
    [
        ({"quantity": "1"}, ORDER_MARKET),
        ({"price": "1"}, "market priced by price"),
        ({"limitPrice": "1"}, "market priced by limitPrice"),
        ({"triggerPx": "1"}, "market priced by triggerPx"),
        ({"TRIGGER_PX": "1"}, "market priced by TRIGGER_PX"),
        ({"attach": {"slOrdPx": "1"}}, "market priced by slOrdPx"),
        ({"attachAlgoOrds": [{"stopPrice": "1"}]}, "market priced by stopPrice"),
    ],
)
def test_a_market_order_is_priced_by_any_key_that_names_a_price_at_any_depth(fields: dict, kind: str) -> None:
    body = {"side": "BUY", "type": "MARKET", **fields}
    assert _plain_order("/api/v3/order", body).kind == kind


def test_a_kraken_market_order_may_carry_only_the_trigger_of_its_attached_stop() -> None:
    def kind(form: dict[str, str]) -> str:
        return _kraken_order("/0/private/AddOrder", form).kind

    entry = {"ordertype": "market", "type": "buy", "volume": "1", "close[ordertype]": "stop-loss", "close[price]": "9"}
    assert kind(entry) == ORDER_MARKET
    assert kind({**entry, "close[price2]": "8"}) == "market priced by close[price2]"
    assert kind({**entry, "price": "10"}) == "market priced by price"
    unattached = {key: value for key, value in entry.items() if key != "close[ordertype]"}
    assert kind(unattached) == "market priced by close[price]"
