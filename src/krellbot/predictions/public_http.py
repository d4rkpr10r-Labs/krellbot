"""Keyless JSON GETs to production prediction-market data providers."""

from __future__ import annotations

import hashlib
import http.client
import json
import math
import os
import re
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from decimal import Decimal
from email.utils import parsedate_to_datetime
from pathlib import Path

from krellbot.tls import ssl_context

_ALLOWED_HOSTS = {
    "kalshi": frozenset({"external-api.kalshi.com"}),
    "polymarket": frozenset({"gamma-api.polymarket.com", "clob.polymarket.com"}),
    # Public wallet trades (ADR 0613). A separate entry, so market reads cannot reach this host
    # and wallet reads cannot reach the market hosts.
    "polymarket-trades": frozenset({"data-api.polymarket.com"}),
}
MAX_BODY = 4 * 1024 * 1024
# The Markets screen's contract lists. A caching transport keeps the last good
# page it read from each, to show while the provider is rate limiting.
_MARKET_LISTS = frozenset(
    {"https://external-api.kalshi.com/trade-api/v2/markets", "https://gamma-api.polymarket.com/markets/keyset"}
)
# When the provider's retry_after ends, beside the last lists in the cache directory.
_RETRY_FILE = "retry-after.cache"


class PredictionReadError(Exception):
    """User-safe public-data refusal. Never include the provider body or URL."""

    def __init__(self, status: int, code: str, message: str, *, retry_after: int | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.retry_after = retry_after


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _malformed() -> PredictionReadError:
    return PredictionReadError(502, "prediction_bad_response", "The provider returned unreadable market data.")


def _rate_limited(wait: int | None) -> PredictionReadError:
    return PredictionReadError(
        429, "prediction_rate_limited", "The provider is busy. Try again shortly.", retry_after=wait
    )


def _reject_constant(value: str):
    raise ValueError("Non-finite JSON number")


def _parse(raw: bytes):
    try:
        result = json.loads(raw.decode("utf-8"), parse_float=Decimal, parse_constant=_reject_constant)
    except (ValueError, RecursionError) as exc:
        raise _malformed() from exc
    if not isinstance(result, (dict, list)):
        raise _malformed()
    return result


def _check_url(provider: str, url: str) -> None:
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or parts.netloc not in _ALLOWED_HOSTS[provider] or parts.fragment:
        raise ValueError("Invalid prediction provider endpoint")


def _ttl(headers, now: float) -> int:
    directives = [s.strip().lower() for s in ",".join(headers.get_all("Cache-Control", [])).split(",")]
    if any(s.split("=")[0] in ("no-cache", "no-store", "private") for s in directives) or headers.get("Vary"):
        return 0
    ages = [s[8:] for s in directives if s.startswith("max-age=")]
    if len(ages) != 1 or not re.fullmatch(r"[0-9]{1,10}", ages[0]):
        return 0
    try:
        age = max(0, int(headers.get("Age", "0")))
        if headers.get("Date"):
            age = max(age, int(now - parsedate_to_datetime(headers["Date"]).timestamp()))
    except (ValueError, TypeError, OverflowError, OSError):
        return 0
    return max(0, min(60, int(ages[0]) - age))


class _Replay:
    """Hands a page already read back to the provider's own parser."""

    def __init__(self, body, date) -> None:
        self._record = body, date

    def get_json_with_metadata(self, url: str):
        return self._record

    def get_json(self, url: str):
        return self._record[0]


def _accepted_list(provider: str, url: str, body, date) -> bool:
    """Whether the provider's adapter accepts this market list page as it was read.

    Only an accepted page is cached or becomes the last list, so neither the
    cache nor a 429 ever replays a page that failed validation.
    """
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
    try:
        (limit,) = query["limit"]
        if provider == "kalshi":
            from krellbot.predictions.kalshi import KalshiPublic

            adapter = KalshiPublic(_Replay(body, date))
            adapter.list_markets(limit=int(limit), cursor=query.get("cursor", [None])[0])
        else:
            from krellbot.predictions.polymarket import PolymarketPublic

            adapter = PolymarketPublic(_Replay(body, date))
            adapter.list_markets(limit=int(limit), cursor=query.get("after_cursor", [None])[0])
    except (ValueError, TypeError, KeyError, ArithmeticError, RecursionError):
        return False
    return True


class PublicPredictionTransport:
    """Per-observation transport. Books and all paper reads use uncached instances.

    A caching instance also keeps the last good market list it read. When the
    provider rate limits, it serves that list with its own receipt time, so the
    reader sees its age, and asks the provider again only after its retry_after.
    ``provider_busy`` is True once it has served such a list.
    """

    def __init__(self, provider: str, *, cache_dir: Path | None = None) -> None:
        self.provider = provider
        self.cache_dir = cache_dir
        self.oldest_receipt_ms: int | None = None
        self.provider_busy = False

    def _cache_file(self, url: str) -> Path | None:
        if self.cache_dir is None:
            return None
        # A fixed number of slots per provider bounds disk use across cursors.
        return self.cache_dir / ("public-" + hashlib.sha256(url.encode()).hexdigest()[0] + ".cache")

    def _last_list_file(self, url: str) -> Path | None:
        parts = urllib.parse.urlsplit(url)
        if self.cache_dir is None or f"{parts.scheme}://{parts.netloc}{parts.path}" not in _MARKET_LISTS:
            return None
        return self.cache_dir / ("last-list-" + hashlib.sha256(url.encode()).hexdigest()[0] + ".cache")

    def _cached(self, path: Path, url: str, now: float):
        try:
            with path.open("rb") as f:
                key, receipt, expires, date = json.loads(f.readline(16384))
                if key != url or not (0 <= receipt <= now < expires <= receipt + 60):
                    return None
                raw = f.read(MAX_BODY + 1)
            if len(raw) <= MAX_BODY:
                return _parse(raw), date, receipt
        except (OSError, TypeError, ValueError, PredictionReadError):
            pass
        return None

    def _last_list(self, path: Path, url: str, now: float):
        try:
            with path.open("rb") as f:
                key, receipt, date = json.loads(f.readline(16384))
                if key != url or not 0 <= receipt <= now or not (date is None or isinstance(date, str)):
                    return None
                raw = f.read(MAX_BODY + 1)
            if len(raw) <= MAX_BODY:
                return _parse(raw), date, receipt
        except (OSError, TypeError, ValueError, PredictionReadError):
            pass
        return None

    def _retry_wait(self, path: Path, now: float) -> int | None:
        """Whole seconds left of the provider's last retry_after; None once it has passed."""
        try:
            with path.open("rb") as f:
                (until,) = json.loads(f.readline(256))
            if now < until <= now + 60:
                return math.ceil(until - now)
        except (OSError, TypeError, ValueError):
            pass
        return None

    def _save(self, path: Path, metadata: list, raw: bytes) -> None:
        # Cache availability never determines whether a public read succeeds.
        tmp: Path | None = None
        try:
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
                tmp = Path(f.name)
                f.write(json.dumps(metadata).encode() + b"\n")
                f.write(raw)
            os.replace(tmp, path)
        except OSError:
            pass
        finally:
            if tmp is not None:
                tmp.unlink(missing_ok=True)

    def _fetch(self, url: str):
        request = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "Krellbot"})
        opener = urllib.request.build_opener(_NoRedirect(), urllib.request.HTTPSHandler(context=ssl_context()))
        try:
            with opener.open(request, timeout=5) as response:
                raw = response.read(MAX_BODY + 1)
                if len(raw) > MAX_BODY:
                    raise _malformed()
                receipt = time.time()
                return raw, _parse(raw), response.headers.get("Date"), receipt, _ttl(response.headers, receipt)
        except urllib.error.HTTPError as exc:
            with exc:
                if exc.code == 404:
                    raise PredictionReadError(404, "prediction_not_found", "The market data was not found.") from None
                if exc.code == 429:
                    delay = exc.headers.get("Retry-After", "")
                    raise _rate_limited(min(60, int(delay)) if re.fullmatch(r"[0-9]{1,8}", delay) else None) from None
                raise PredictionReadError(
                    502, "prediction_upstream_error", "The provider could not complete the market data request."
                ) from None
        except (OSError, http.client.HTTPException) as exc:
            raise PredictionReadError(503, "prediction_unavailable", "Public market data is unavailable.") from exc

    def get_json_with_metadata(self, url: str):
        _check_url(self.provider, url)
        cache = self._cache_file(url)
        last = self._last_list_file(url)
        now = time.time()
        record = self._cached(cache, url, now) if cache else None
        if record is None and last is not None:
            wait = self._retry_wait(last.with_name(_RETRY_FILE), now)
            if wait is not None:
                # Ask the provider nothing until its retry_after has passed.
                record = self._last_list(last, url, now)
                if record is None:
                    raise _rate_limited(wait)
                self.provider_busy = True
        if record is None:
            try:
                raw, body, date, receipt, lifetime = self._fetch(url)
            except PredictionReadError as exc:
                if exc.status != 429 or last is None:
                    raise
                if exc.retry_after:
                    self._save(last.with_name(_RETRY_FILE), [time.time() + exc.retry_after], b"")
                record = self._last_list(last, url, time.time())
                if record is None:
                    raise
                self.provider_busy = True
            else:
                # A list page is kept, in either cache, only once its adapter accepts it.
                accepted = last is None or _accepted_list(self.provider, url, body, date)
                if cache and lifetime and accepted:
                    self._save(cache, [url, receipt, receipt + lifetime, date], raw)
                if last is not None and accepted:
                    self._save(last, [url, receipt, date], raw)
                record = body, date, receipt
        body, date, receipt = record
        timestamp = int(receipt * 1000)
        self.oldest_receipt_ms = (
            min(timestamp, self.oldest_receipt_ms) if self.oldest_receipt_ms is not None else timestamp
        )
        return body, date

    def get_json(self, url: str):
        return self.get_json_with_metadata(url)[0]


class FixtureTransport:
    """A local recording, read only when the operator selects offline mode."""

    def __init__(self, home: Path, provider: str) -> None:
        self.provider = provider
        try:
            with (home / "markets" / provider / "fixture.json").open("rb") as f:
                raw = f.read(MAX_BODY + 1)
            if len(raw) > MAX_BODY:
                raise _malformed()
            snapshot = _parse(raw)
            self.responses = snapshot["responses"]
            self.oldest_receipt_ms = snapshot["observed_at_ms"]
            if (
                not isinstance(self.responses, dict)
                or type(self.oldest_receipt_ms) is not int
                or self.oldest_receipt_ms < 0
            ):
                raise ValueError
        except (OSError, TypeError, KeyError, ValueError, PredictionReadError) as exc:
            raise PredictionReadError(
                503, "prediction_fixture_unavailable", "The offline market fixture is unavailable."
            ) from exc

    def get_json_with_metadata(self, url: str):
        _check_url(self.provider, url)
        if url not in self.responses:
            raise PredictionReadError(
                404, "prediction_fixture_missing", "The offline fixture has no data for this request."
            )
        return self.responses[url], None

    def get_json(self, url: str):
        return self.get_json_with_metadata(url)[0]
