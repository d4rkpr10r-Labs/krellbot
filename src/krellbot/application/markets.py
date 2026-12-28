"""Public prediction-market discovery for the local workstation."""

from __future__ import annotations

import hashlib
import os
import re
import time
import unicodedata
from datetime import datetime, timedelta, timezone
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


# Bound the number of public requests per explicit search, even for an
# empty match set. The provider's continuation stays a native cursor.
SEARCH_PAGE_CAP = 8
_CLOSE_WINDOWS = {"1h": 1, "24h": 24, "7d": 168}
_GROUP_FIELDS = ("category", "series_ticker", "event_ticker")
_SEARCH_FIELDS = ("title", "yes_label", "market_id", "condition_id", *_GROUP_FIELDS)


def _list_page(client, provider, limit, cursor):
    body = client.list_markets(limit=limit, cursor=cursor)
    if len(body["markets"]) > limit or any(
        not _MARKET_IDS[provider].fullmatch(row["market_id"]) or row["provider"] != provider for row in body["markets"]
    ):
        raise ValueError("unexpected market list")
    following = body.get("next_cursor")
    if following is not None and (
        not isinstance(following, str) or not _CURSORS[provider].fullmatch(following) or following == cursor
    ):
        raise ValueError("invalid next page")
    return body


def _cursor_tag(cursor):
    return hashlib.sha256(cursor.encode()).hexdigest()[:24]


def _search(client, transport, provider, limit, cursor, q, group, closes, prior):
    """Filter validated provider pages locally. Never send search text upstream."""
    q, group = q.strip().casefold(), group.strip().casefold()
    seen = {cursor}
    history = [prior[i : i + 24] for i in range(0, len(prior), 24)]
    cycle = False
    matches = {}
    checked = missing_close = 0
    groups = set()
    as_of = transport.oldest_receipt_ms if isinstance(transport, FixtureTransport) else int(time.time() * 1000)
    start = datetime.fromtimestamp(as_of / 1000, timezone.utc)
    end = start + timedelta(hours=_CLOSE_WINDOWS.get(closes, 0))
    times = []
    for count in range(1, SEARCH_PAGE_CAP + 1):
        # Request only as many additional rows as we can return. A cursor
        # always points beyond a fully examined page, even on broad queries.
        if cursor is not None:
            history.append(_cursor_tag(cursor))
        page = _list_page(client, provider, limit - len(matches), cursor)
        cursor = page.get("next_cursor")
        if cursor is not None and cursor in seen:
            raise ValueError("repeated market cursor")
        if cursor is not None and _cursor_tag(cursor) in history:
            cycle, cursor = True, None
        seen.add(cursor)
        stamp = page.get("observed_at_ms", as_of)
        if type(stamp) is not int or stamp < 0:
            raise ValueError("invalid observation time")
        times.append(stamp)
        for raw in page["markets"]:
            row = _clean(raw)
            checked += 1
            labels = [row[k] for k in _GROUP_FIELDS if row.get(k) and len(row[k]) <= 128]
            groups.update(labels)
            if group and all(group != label.casefold() for label in labels):
                continue
            if q and not any(q in (row.get(k) or "").casefold() for k in _SEARCH_FIELDS):
                continue
            if closes:
                if not row.get("close_time"):
                    missing_close += 1
                    continue
                close_at = datetime.fromisoformat(row["close_time"].replace("Z", "+00:00"))
                if not start < close_at <= end:
                    continue
            matches.setdefault(row["market_id"], row)
        busy = getattr(transport, "provider_busy", False) is True
        if busy or cursor is None or len(matches) == limit:
            break
    return {
        "markets": list(matches.values()),
        "next_cursor": cursor,
        "observed_at_ms": min(times),
        "search": {
            "as_of_ms": as_of,
            "contracts_checked": checked,
            "pages_checked": count,
            "complete": cursor is None and not busy and not cycle,
            "cycle": cycle,
            "prior": "".join(history[-96:]),
            "groups": sorted(groups),
            "missing_close": missing_close,
        },
    }


def read_market(
    home: Path,
    *,
    provider: str,
    market_id: str | None = None,
    book: bool = False,
    limit: str = "20",
    cursor: str | None = None,
    q: str = "",
    group: str = "",
    closes: str = "",
    prior: str = "",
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

    if any(not isinstance(term, str) or len(term) > 128 or _clean(term) != term for term in (q, group)):
        raise _invalid("Use at most 128 printable characters per search field.")
    if closes and closes not in _CLOSE_WINDOWS:
        raise _invalid("Choose a closing window of 1h, 24h or 7d.")
    searching = bool(q.strip() or group.strip() or closes)
    if prior and (
        not searching
        or not cursor
        or not re.fullmatch(r"(?:[a-f0-9]{24}){1,96}", prior)
        or _cursor_tag(cursor) in [prior[i : i + 24] for i in range(0, len(prior), 24)]
    ):
        raise _invalid("Invalid search continuation.")
    if searching and (market_id is not None or book):
        raise _invalid("Search is available on contract lists only.")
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
            if searching:
                body = _search(client, transport, provider, int(limit), cursor, q, group, closes, prior)
            else:
                body = _list_page(client, provider, int(limit), cursor)
        else:
            if book and provider == "polymarket":
                body, identity = client.get_recording_book(market_id)
            else:
                body = client.get_book(market_id) if book else client.get_market(market_id)
                identity = None
            if body["market_id"] != market_id or body["provider"] != provider:
                raise ValueError("unexpected market identity")
            if identity is not None:
                if identity["market_id"] != market_id or identity["provider"] != provider:
                    raise ValueError("unexpected native outcome identity")
                body = {**body, **identity}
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
