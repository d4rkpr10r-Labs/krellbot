"""Scripted, GET-only Kalshi public transport. No network fallback."""

from __future__ import annotations

from urllib.parse import parse_qsl, urlsplit

from krellbot.data.kalshi_public import BASE_URL


class FakeKalshi:
    def __init__(self, *responses, date=None):
        self.responses = list(responses)
        self.date = date
        self.calls = []

    def get_json(self, url):
        return self.get_json_with_metadata(url)[0]

    def get_json_with_metadata(self, url):
        assert url.startswith(BASE_URL + "/")
        parts = urlsplit(url)
        self.calls.append((parts.path.removeprefix("/trade-api/v2"), dict(parse_qsl(parts.query))))
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response, self.date


def binary_market(**changes):
    """Synthetic ordinary market with ordinary fractional quantity and price precision."""
    return {
        "ticker": "KXTEST-26DEC-T42",
        "event_ticker": "KXTEST-26DEC",
        "market_type": "binary",
        "yes_sub_title": "42 degrees or higher",
        "status": "active",
        "open_time": "2026-11-30T00:00:00Z",
        "close_time": "2026-12-04T00:00:00Z",
        "expected_expiration_time": None,
        "latest_expiration_time": "2026-12-05T00:00:00Z",
        "can_close_early": True,
        "notional_value_dollars": "1.0000",
        "price_ranges": [{"start": "0.0000", "end": "1.0000", "step": "0.0100"}],
        "result": "",
        "settlement_bounds_type": "default",
        "rules_primary": "Use the reported daily temperature.",
        "rules_secondary": "",
        **changes,
    }
