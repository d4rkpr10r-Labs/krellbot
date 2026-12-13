"""Public, bounded websocket subscriptions. A socket belongs to one due watch only."""

from __future__ import annotations

import json
import time

from websockets.exceptions import WebSocketException
from websockets.sync.client import connect

from krellbot.application.markets import _MARKET_IDS
from krellbot.data import spot_books
from krellbot.data.kalshi_stream_auth import handshake
from krellbot.data.stream_snapshots import KRAKEN
from krellbot.predictions.polymarket import valid_recorded_identity
from krellbot.tls import ssl_context

_URLS = {
    "kalshi": "wss://external-api-ws.kalshi.com/trade-api/ws/v2",
    "polymarket": "wss://ws-subscriptions-clob.polymarket.com/ws/market",
    "kraken": "wss://ws.kraken.com/v2",
    "coinbase": "wss://ws-feed.exchange.coinbase.com",
}


def _subscription(provider, key, instrument):
    if provider == "polymarket" and valid_recorded_identity(instrument, key):
        return {"assets_ids": [instrument["yes_asset_id"], instrument["no_asset_id"]], "type": "market"}
    if provider == "kalshi" and _MARKET_IDS[provider].fullmatch(key):
        return {"id": 1, "cmd": "subscribe", "params": {"channels": ["orderbook_delta"], "market_tickers": [key]}}
    if provider == "coinbase" and spot_books.supported(provider, key):
        return {"type": "subscribe", "product_ids": [key], "channels": ["level2_batch"]}
    if provider == "kraken" and key in KRAKEN:
        return {
            "method": "subscribe",
            "params": {"channel": "book", "symbol": [KRAKEN[key]], "depth": 100, "snapshot": True},
        }
    raise ValueError("Unsupported public stream.")


def _open(url, **options):
    return connect(url, **options)


class SocketSnapshots:
    """Return the first non-control frame for strict snapshot validation. Never scan past a rejected candidate."""

    def __init__(self, *, connect=None, clock_ms=None, reserve=None):
        self.dial = connect or _open
        self.clock = clock_ms or (lambda: time.time_ns() // 1000000)
        self.reserve = reserve

    def __call__(self, provider, key, instrument):
        request = _subscription(provider, key, instrument)
        if self.reserve:
            self.reserve(provider)
        try:
            with self.dial(
                _URLS[provider],
                ssl=ssl_context(),
                proxy=None,
                compression=None,
                max_size=4 * 1024 * 1024,
                max_queue=4,
                open_timeout=1,
                close_timeout=0.2,
                ping_interval=None,
                **handshake(provider, _URLS[provider], self.clock),
            ) as ws:
                ws.send(json.dumps(request, separators=(",", ":")))
                stop = time.monotonic() + 1.5
                for _ in range(8):
                    timeout = stop - time.monotonic()
                    if timeout <= 0:
                        raise TimeoutError
                    frame = ws.recv(timeout=timeout, decode=False)
                    received = self.clock()
                    msg = json.loads(frame, object_pairs_hook=spot_books._unique)
                    if isinstance(msg, dict) and (
                        msg.get("type") in ("subscriptions", "subscribed", "heartbeat")
                        or msg.get("channel") in ("status", "heartbeat")
                        or (msg.get("method") == "subscribe" and msg.get("success") is True)
                    ):
                        continue
                    return frame, received
        except WebSocketException as exc:
            raise OSError("Public subscription failed.") from exc
        raise TimeoutError
