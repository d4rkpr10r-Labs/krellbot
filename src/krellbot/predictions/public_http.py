"""Keyless JSON GETs to production prediction-market data providers."""

from __future__ import annotations

import hashlib
import http.client
import json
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
}
MAX_BODY = 4 * 1024 * 1024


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


class PublicPredictionTransport:
    """Per-observation transport. Books and all paper reads use uncached instances."""

    def __init__(self, provider: str, *, cache_dir: Path | None = None) -> None:
        self.provider = provider
        self.cache_dir = cache_dir
        self.oldest_receipt_ms: int | None = None

    def _cache_file(self, url: str) -> Path | None:
        if self.cache_dir is None:
            return None
        # A fixed number of slots per provider bounds disk use across cursors.
        return self.cache_dir / ("public-" + hashlib.sha256(url.encode()).hexdigest()[0] + ".cache")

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

    def get_json_with_metadata(self, url: str):
        _check_url(self.provider, url)
        cache = self._cache_file(url)
        record = self._cached(cache, url, time.time()) if cache else None
        if record is None:
            request = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "Krellbot"})
            opener = urllib.request.build_opener(_NoRedirect(), urllib.request.HTTPSHandler(context=ssl_context()))
            try:
                with opener.open(request, timeout=5) as response:
                    raw = response.read(MAX_BODY + 1)
                    if len(raw) > MAX_BODY:
                        raise _malformed()
                    receipt = time.time()
                    body = _parse(raw)
                    date = response.headers.get("Date")
                    lifetime = _ttl(response.headers, receipt)
            except urllib.error.HTTPError as exc:
                with exc:
                    if exc.code == 404:
                        raise PredictionReadError(
                            404, "prediction_not_found", "The market data was not found."
                        ) from None
                    if exc.code == 429:
                        delay = exc.headers.get("Retry-After", "")
                        wait = min(60, int(delay)) if re.fullmatch(r"[0-9]{1,8}", delay) else None
                        raise PredictionReadError(
                            429, "prediction_rate_limited", "The provider is busy. Try again shortly.", retry_after=wait
                        ) from None
                    raise PredictionReadError(
                        502, "prediction_upstream_error", "The provider could not complete the market data request."
                    ) from None
            except (OSError, http.client.HTTPException) as exc:
                raise PredictionReadError(503, "prediction_unavailable", "Public market data is unavailable.") from exc
            if cache and lifetime:
                self._save(cache, [url, receipt, receipt + lifetime, date], raw)
        else:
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
