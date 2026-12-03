"""HyperCore spot reads resolve bridged UBTC and never substitute the BTC perpetual."""

import io
import json

import pytest

from krellbot import tls
from krellbot.data import hyperliquid_public as hl
from krellbot.data.cache import read_cache
from krellbot.data.candles import TF_MS
from tests.test_krell_load_candles import _load

NOW = 1_728_000_000_000
META = {
    "tokens": [{"name": "USDC", "index": 3}, {"name": "UBTC", "index": 7}, {"name": "BTC", "index": 9}],
    "universe": [
        {"index": 891, "name": "@891", "tokens": [7, 3]},
        {"index": 18, "name": "@18", "tokens": [9, 3]},
    ],
}


def bars(tf):
    step = TF_MS[tf]
    return [
        {
            "t": NOW + n * step,
            "T": NOW + (n + 1) * step - 1,
            "s": "@891",
            "i": tf,
            "o": "92000",
            "h": "93000",
            "l": "90000",
            "c": "91800",
            "v": "10.456789",
        }
        for n in range(1, -51, -1)
    ]


def patch_info(monkeypatch, metadata=META, candles=None):
    monkeypatch.setattr(hl.time, "time_ns", lambda: (NOW + 5) * 1_000_000)
    calls = []

    def urlopen(req, timeout):
        assert req.full_url == "https://api.hyperliquid.xyz/info" and req.get_method() == "POST"
        assert req.get_header("Content-type") == "application/json" and req.get_header("Authorization") is None
        call = json.loads(req.data)
        calls.append(call)
        data = metadata if call == {"type": "spotMeta"} else candles
        return io.BytesIO(json.dumps(data).encode())

    monkeypatch.setattr(tls, "urlopen", urlopen)
    return calls


@pytest.mark.parametrize("tf", TF_MS)
def test_krell_uses_metadata_indices_and_writes_only_closed_bridged_asset_bars(home, monkeypatch, tf):
    calls = patch_info(monkeypatch, candles=bars(tf))
    result = _load(home, venue="hyperliquid", pair="UBTC/USDC", timeframe=tf, bars=50)
    assert result["ok"] and result["bars_loaded"] == 50, result
    assert result["pair"] == "UBTC/USDC"
    assert calls == [
        {"type": "spotMeta"},
        {
            "type": "candleSnapshot",
            "req": {"coin": "@891", "interval": tf, "startTime": NOW - 500 * TF_MS[tf], "endTime": NOW + 5},
        },
    ]
    cached, _ = read_cache(home, "hyperliquid", "UBTC-USDC", tf)
    assert [c.ts_ms for c in cached] == [NOW + n * TF_MS[tf] for n in range(-50, 0)]
    assert read_cache(home, "hyperliquid", "BTC-USDC", tf) is None


@pytest.mark.parametrize("pair", ["BTC/USDC", "UBTC/USD", "BTC"])
def test_unsupported_native_or_perpetual_asset_refused_before_transport(home, monkeypatch, pair):
    calls = patch_info(monkeypatch)
    result = _load(home, venue="hyperliquid", pair=pair)
    assert not result["ok"] and calls == []


@pytest.mark.parametrize(
    "meta",
    [
        {},
        {**META, "tokens": [*META["tokens"], {"name": "UBTC", "index": 99}]},
        {**META, "universe": [*META["universe"], META["universe"][0]]},
        {**META, "universe": [{"index": 891, "name": "BTC", "tokens": [7, 3]}]},
    ],
)
def test_missing_or_ambiguous_spot_metadata_refuses_before_requesting_candles(monkeypatch, meta):
    calls = patch_info(monkeypatch, meta)
    with pytest.raises(ValueError):
        hl.fetch_ubtc_usdc("UBTC-USDC", "1h", hl.SpotInfoTransport())
    assert calls == [{"type": "spotMeta"}]


@pytest.mark.parametrize("changed", [{"s": "BTC"}, {"i": "5m"}, {"T": 0}, {"c": "NaN"}])
def test_malformed_or_wrong_asset_snapshot_is_refused(monkeypatch, changed):
    rows = bars("4h")
    rows[2].update(changed)
    patch_info(monkeypatch, candles=rows)
    with pytest.raises(ValueError):
        hl.fetch_ubtc_usdc("UBTC-USDC", "4h", hl.SpotInfoTransport())
