"""Public prediction-market discovery for the local workstation."""

from __future__ import annotations

import os
import re
import time
import unicodedata
from pathlib import Path

from krellbot.predictions.public_http import FixtureTransport, PredictionReadError, PublicPredictionTransport

PROVIDERS = {"kalshi": "Kalshi", "polymarket": "Polymarket"}
_MARKET_IDS = {
    "kalshi": re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}"),
    "polymarket": re.compile(r"[1-9][0-9]{0,19}"),
}
_CURSORS = {
    "kalshi": re.compile(r"[ -~]{1,4096}"),
    "polymarket": re.compile(r"[a-zA-Z0-9_.=\-]{1,2048}"),
}
MAX_PAGE = 100
STALE_AFTER_MS = 60_000


def prediction_offline() -> bool:
    return os.environ.get("KRELLBOT_PREDICTIONS_OFFLINE") == "1"


def _provider(provider: str, transport):
    clock = (lambda: transport.oldest_receipt_ms) if isinstance(transport, FixtureTransport) else None
    if provider == "kalshi":
        from krellbot.predictions.kalshi import KalshiPublic

        return KalshiPublic(transport, clock_ms=clock)
    if provider == "polymarket":
        from krellbot.predictions.polymarket import PolymarketPublic

        return PolymarketPublic(transport, now_ms=clock)
    raise PredictionReadError(400, "invalid_provider", "Choose Kalshi or Polymarket.")


def prediction_providers(*, transport=None):
    """Fresh production reads for server-side paper decisions, bypassing caches."""
    if prediction_offline():
        raise PredictionReadError(
            403, "prediction_offline", "Live market observations are unavailable in fixture mode."
        )
    return {p: _provider(p, transport or PublicPredictionTransport(p)) for p in PROVIDERS}


def _invalid(message: str) -> PredictionReadError:
    return PredictionReadError(400, "invalid_market_request", message)


def _clean(value):
    # Strip controls (including bidi overrides) from provider prose before it
    # reaches the browser. Identifiers and cursors are independently validated.
    if isinstance(value, str):
        return "".join(c for c in value[:16384] if unicodedata.category(c) not in ("Cc", "Cf", "Cs"))
    if isinstance(value, dict):
        return {key: _clean(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_clean(item) for item in value]
    return value


def read_market(
    home: Path,
    *,
    provider: str,
    market_id: str | None = None,
    book: bool = False,
    limit: str = "20",
    cursor: str | None = None,
    transport=None,
    use_cache: bool = True,
) -> dict:
    if provider not in PROVIDERS:
        raise _invalid("Choose Kalshi or Polymarket.")
    if market_id is not None and not _MARKET_IDS[provider].fullmatch(market_id):
        raise _invalid("Invalid market identifier.")
    if not re.fullmatch(r"[1-9][0-9]{0,2}", limit) or int(limit) > MAX_PAGE:
        raise _invalid(f"Page size must be between 1 and {MAX_PAGE}.")
    if cursor is not None and not _CURSORS[provider].fullmatch(cursor):
        raise _invalid("Invalid pagination cursor.")

    offline = prediction_offline()
    if offline:
        transport = FixtureTransport(home, provider)
    elif transport is None:
        transport = PublicPredictionTransport(
            provider, cache_dir=home / "markets" / provider if use_cache and not book else None
        )
    client = _provider(provider, transport)
    try:
        if market_id is None:
            body = client.list_markets(limit=int(limit), cursor=cursor)
            if len(body["markets"]) > int(limit) or any(
                not _MARKET_IDS[provider].fullmatch(row["market_id"]) or row["provider"] != provider
                for row in body["markets"]
            ):
                raise ValueError("unexpected market list")
            next_cursor = body.get("next_cursor")
            if next_cursor is not None and (
                not isinstance(next_cursor, str)
                or not _CURSORS[provider].fullmatch(next_cursor)
                or next_cursor == cursor
            ):
                raise ValueError("invalid next page")
        else:
            body = client.get_book(market_id) if book else client.get_market(market_id)
            if body["market_id"] != market_id or body["provider"] != provider:
                raise ValueError("unexpected market identity")
        now = int(time.time() * 1000)
        observed = body.get("observed_at_ms", now)
        if type(observed) is not int or observed < 0:
            raise ValueError("invalid observation time")
        received = getattr(transport, "oldest_receipt_ms", None)
        if received is not None:
            observed = min(observed, received)
        age = max(0, now - observed)
        # Only a list can be the last one a busy provider left: true while the
        # transport serves it in place of the provider's answer.
        busy = {"provider_busy": getattr(transport, "provider_busy", False) is True} if market_id is None else {}
        return {
            **_clean(body),
            "origin": "Fixture" if offline else f"{PROVIDERS[provider]} public data",
            "observed_at_ms": observed,
            "age_ms": age,
            "stale_after_ms": STALE_AFTER_MS,
            "stale": observed > now or age > STALE_AFTER_MS,
            **busy,
        }
    except (ValueError, TypeError, KeyError, OverflowError, ArithmeticError, RecursionError) as exc:
        raise PredictionReadError(502, "prediction_bad_response", "The provider returned invalid market data.") from exc
