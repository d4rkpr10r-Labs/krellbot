"""Fetch public candle history for the web workstation (decision 19).

A ``data.fetch_history`` job (`api/jobs.py`, submitted at
``POST /api/v1/data/jobs``) stores the closed candles of one (venue, pair,
timeframe, bounded window) in the content-addressed dataset store
(`data/cache.store_dataset_version`) and names them in ``datasets.json`` by a
``dataset_id`` derived from their bytes, so research (and the paper replay
comparison) can run them by id.

Contracts:

  * No new egress. Only venues the scheduled tick already fetches public
    candles for (`data/scheduled_venues`) and research accepts
    (`research_batch.BATCH_VENUES`) are offered: kraken and coinbase. A
    request leaves only to that venue's public candle host, through the same
    fetch client the tick uses: Kraken through the tick's own dispatch
    (`fetch_public_candles`), Coinbase through its candle fetcher with the
    window's bounds, a page of at most `COINBASE_PAGE_BARS` bars at a time.
    The job runs only when the user starts it. Every URL is checked before
    it leaves: https, and a hostname exactly equal to the venue's host
    (`candle_url_allowed`), never a substring match.
  * No key, keyring entry or credential is read; public endpoints only.
  * The window and the bar count are bounded (`parse_history_request`);
    anything unbounded or absurd is refused before a job exists.
  * Only closed candles inside the window are stored, never the forming bar:
    the cutoff is the wall clock read before the first request.
  * Nothing is written until every page has arrived. The dataset file is
    stored and read back before ``datasets.json`` names it, so a failure part
    way through leaves no dataset that research could pick up.
  * Failures are typed codes with fixed words that name the host, never an
    exception's text.
"""

from __future__ import annotations

import json
import re
import ssl
import threading
import time
import urllib.error
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from krellbot.application.research_batch import BATCH_VENUES
from krellbot.data import coinbase_public, kraken_public
from krellbot.data.cache import (
    cache_path,
    dataset_version_manifest_path,
    dataset_version_path,
    parse_csv_with_counts,
    sha256_bytes,
    store_dataset_version,
)
from krellbot.data.candles import TF_MS, drop_forming
from krellbot.data.coinbase_public import COINBASE_GRANULARITY, TransportError, fetch_coinbase_candles
from krellbot.data.kraken_public import OHLC_CAP, OHLC_TF_MINUTES
from krellbot.data.scheduled_venues import PUBLIC_CANDLE_HOSTS, SCHEDULED_FETCH_VENUES, fetch_public_candles
from krellbot.pack.model import Candle
from krellbot.paths import atomic_write

SCHEMA_VERSION = "1"

# Venues the tick fetches public candles for and research accepts, in the tick's order.
HISTORY_FETCH_VENUES: tuple[str, ...] = tuple(v for v in SCHEDULED_FETCH_VENUES if v in BATCH_VENUES)
# Timeframes both venues' candle endpoints serve.
HISTORY_TIMEFRAMES: tuple[str, ...] = tuple(tf for tf in TF_MS if tf in OHLC_TF_MINUTES and tf in COINBASE_GRANULARITY)
# At most this many bars in one fetch.
MAX_HISTORY_BARS = 5000
# A window bound must be a whole millisecond the workstation screen can show exactly.
MAX_WINDOW_MS = 2**53 - 1
# Kraken's public OHLC endpoint serves only its latest 720 bars.
KRAKEN_REACH_BARS = OHLC_CAP
# Coinbase answers at most `PAGE_LIMIT` (350) bars a request; ask for fewer.
COINBASE_PAGE_BARS = 300

# The request a client sends; ``kind`` and ``correlation_id`` are the job envelope.
REQUEST_FIELDS = frozenset({"venue", "pair", "timeframe", "from_ms", "to_ms"})
ENVELOPE_FIELDS = frozenset({"kind", "correlation_id"})

_PAIR_PATTERNS = {
    # Kraken altnames: XBTUSD, SUIUSD.
    "kraken": re.compile(r"[A-Z0-9]{2,20}"),
    # Coinbase product ids: BTC-USD.
    "coinbase": re.compile(r"[A-Z0-9]{1,10}-[A-Z0-9]{1,10}"),
}
_PAIR_EXAMPLES = {
    "kraken": "Write the Kraken pair in capitals, like XBTUSD.",
    "coinbase": "Write the Coinbase product in capitals with a hyphen, like BTC-USD.",
}
_DIGEST = re.compile(r"[0-9a-f]{64}")

# The job's steps, for its progress: fetch, store, name in datasets.json.
FETCH_STEPS = 3

CODE_INVALID_REQUEST = "invalid_history_request"
CODE_VENUE_NOT_OFFERED = "history_venue_not_offered"
CODE_PAIR_INVALID = "history_pair_invalid"
CODE_TIMEFRAME_UNSUPPORTED = "history_timeframe_unsupported"
CODE_WINDOW_INVALID = "history_window_invalid"
CODE_WINDOW_TOO_LONG = "history_window_too_long"
CODE_WINDOW_OUT_OF_REACH = "history_window_out_of_reach"
CODE_HOST_NOT_ALLOWED = "history_host_not_allowed"
CODE_HOST_UNREACHABLE = "history_host_unreachable"
CODE_HOST_REFUSED = "history_host_refused"
CODE_BAD_RESPONSE = "history_bad_response"
CODE_FETCH_FAILED = "history_fetch_failed"
CODE_NO_CLOSED_CANDLES = "history_no_closed_candles"
CODE_NOT_STORED = "history_not_stored"
CODE_CATALOG_UNREADABLE = "history_catalog_unreadable"
CODE_CATALOG_CONFLICT = "history_catalog_conflict"
CODE_CATALOG_NOT_SAVED = "history_catalog_not_saved"
CODE_CANCELLED = "cancelled"

INVALID_REQUEST_MESSAGE = "Send a JSON object with venue, pair, timeframe, from_ms and to_ms, and nothing else."
TIMEFRAME_MESSAGE = f"Pick a timeframe of {', '.join(HISTORY_TIMEFRAMES[:-1])} or {HISTORY_TIMEFRAMES[-1]}."
WINDOW_INVALID_MESSAGE = "Send from_ms and to_ms as whole milliseconds, with from_ms before to_ms and before now."
WINDOW_TOO_LONG_MESSAGE = f"A fetch covers at most {MAX_HISTORY_BARS} bars. Shorten the window."
WINDOW_OUT_OF_REACH_MESSAGE = (
    f"Kraken's public endpoint serves only its latest {KRAKEN_REACH_BARS} bars, so this window starts "
    "too early. Move the start later, or use Coinbase."
)
NOT_STORED_MESSAGE = "Krellbot could not store the candles on this computer. Nothing was added to datasets.json."
CATALOG_UNREADABLE_MESSAGE = (
    "datasets.json in the Krellbot home cannot be read, so no dataset was added. "
    "Fix or move that file, then fetch again."
)
CATALOG_CONFLICT_MESSAGE = "datasets.json already names another file for this dataset id, so it was left as it is."
CATALOG_NOT_SAVED_MESSAGE = "Krellbot could not write datasets.json, so the dataset was not added."
# A cancel can land after the candle file is stored: it is never named in datasets.json then.
CANCELLED_MESSAGE = "Cancelled. Nothing was added to your datasets."

# One writer at a time per process; the job queue runs one job at a time anyway.
_CATALOG_LOCK = threading.Lock()


def history_hosts() -> dict[str, str]:
    """The public candle host of each offered venue."""

    return {venue: PUBLIC_CANDLE_HOSTS[venue] for venue in HISTORY_FETCH_VENUES}


def venue_not_offered_message() -> str:
    offered = " and ".join(f"{venue} ({host})" for venue, host in history_hosts().items())
    return f"Krellbot fetches public history only from {offered}, the hosts the scheduled tick already uses."


def now_ms() -> int:
    """The wall clock in epoch milliseconds (the same clock the Kraken fetch cuts off at)."""

    return time.time_ns() // 1_000_000


@dataclass(frozen=True)
class HistoryRequest:
    """One validated fetch: a venue's own symbol, a timeframe and an inclusive window of bar opens."""

    venue: str
    pair: str
    timeframe: str
    from_ms: int
    to_ms: int

    @property
    def host(self) -> str:
        return PUBLIC_CANDLE_HOSTS[self.venue]

    def to_payload(self) -> dict:
        return {
            "venue": self.venue,
            "pair": self.pair,
            "timeframe": self.timeframe,
            "from_ms": self.from_ms,
            "to_ms": self.to_ms,
        }


def _refusal(code: str, message: str) -> tuple[None, dict]:
    return None, {"code": code, "message": message}


def _whole_ms(value: Any) -> bool:
    return type(value) is int and 0 <= value <= MAX_WINDOW_MS


def parse_history_request(
    payload: Any, *, now: int | None, envelope: frozenset[str] = ENVELOPE_FIELDS
) -> tuple[HistoryRequest | None, dict | None]:
    """Validate a fetch request; ``(request, None)`` or ``(None, {code, message})``.

    Checked in order: a JSON object with no field but the request's and the
    envelope's, an offered venue, the venue's own symbol shape, a timeframe
    both endpoints serve, a window of whole milliseconds that starts before
    it ends, at most `MAX_HISTORY_BARS` bars, and for Kraken a start inside
    the latest `KRAKEN_REACH_BARS` bars. With ``now`` set (the API's
    submit-time check) the window must also start before now, and Kraken's
    reach is measured from it; the job re-checks without the clock.
    """

    if not isinstance(payload, dict) or set(payload) - REQUEST_FIELDS - envelope:
        return _refusal(CODE_INVALID_REQUEST, INVALID_REQUEST_MESSAGE)
    correlation_id = payload.get("correlation_id")
    if correlation_id is not None and not isinstance(correlation_id, str):
        return _refusal(CODE_INVALID_REQUEST, INVALID_REQUEST_MESSAGE)

    venue = payload.get("venue")
    if not isinstance(venue, str) or venue not in HISTORY_FETCH_VENUES:
        return _refusal(CODE_VENUE_NOT_OFFERED, venue_not_offered_message())
    pair = payload.get("pair")
    if not isinstance(pair, str) or _PAIR_PATTERNS[venue].fullmatch(pair) is None:
        return _refusal(CODE_PAIR_INVALID, _PAIR_EXAMPLES[venue])
    timeframe = payload.get("timeframe")
    if not isinstance(timeframe, str) or timeframe not in HISTORY_TIMEFRAMES:
        return _refusal(CODE_TIMEFRAME_UNSUPPORTED, TIMEFRAME_MESSAGE)

    from_ms = payload.get("from_ms")
    to_ms = payload.get("to_ms")
    if not (_whole_ms(from_ms) and _whole_ms(to_ms)) or from_ms >= to_ms:
        return _refusal(CODE_WINDOW_INVALID, WINDOW_INVALID_MESSAGE)
    if now is not None and from_ms >= now:
        return _refusal(CODE_WINDOW_INVALID, WINDOW_INVALID_MESSAGE)
    tf_ms = TF_MS[timeframe]
    if (to_ms - from_ms) // tf_ms + 1 > MAX_HISTORY_BARS:
        return _refusal(CODE_WINDOW_TOO_LONG, WINDOW_TOO_LONG_MESSAGE)
    if venue == "kraken" and now is not None and from_ms < now - KRAKEN_REACH_BARS * tf_ms:
        return _refusal(CODE_WINDOW_OUT_OF_REACH, WINDOW_OUT_OF_REACH_MESSAGE)
    return HistoryRequest(venue=venue, pair=pair, timeframe=timeframe, from_ms=from_ms, to_ms=to_ms), None


# ---- the fetch ----------------------------------------------------------------


class _Stopped(Exception):
    """The job was cancelled between two requests."""


class _HostNotAllowed(Exception):
    """A request would have gone somewhere other than the venue's public candle host."""


def candle_url_allowed(url: Any, venue: str) -> bool:
    """True only for an https URL whose hostname is exactly ``venue``'s public candle host.

    The URL is parsed (`urlsplit`) and its parts compared for equality: the
    scheme must be ``https``, the hostname the host `PUBLIC_CANDLE_HOSTS`
    names, with no port and no user name or password. A look-alike such as
    ``api.kraken.com.evil.example``, ``evil.example/?api.kraken.com`` or
    ``api.kraken.com@evil.example`` is refused.
    """

    host = PUBLIC_CANDLE_HOSTS.get(venue)
    if host is None or not isinstance(url, str):
        return False
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    return (
        parts.scheme == "https"
        and parts.hostname == host
        and port is None
        and parts.username is None
        and parts.password is None
    )


def _planned_url(request: HistoryRequest) -> str:
    """The URL the venue's fetcher builds for this request, from its own URL constant."""

    if request.venue == "kraken":
        interval = OHLC_TF_MINUTES[request.timeframe]
        return f"{kraken_public.OHLC_URL}?pair={request.pair}&interval={interval}"
    return coinbase_public.COINBASE_URL.format(product_id=request.pair)


class _WindowPages:
    """Coinbase's transport for one window: checks the cancel flag before every request.

    The candle fetcher asks for the next page from just past the last bar it
    received; once that start is past the window's end, the window is done
    and nothing more is asked of the host.
    """

    def __init__(self, inner: Any, cancelled: Callable[[], bool], venue: str) -> None:
        self._inner = inner
        self._cancelled = cancelled
        self._venue = venue

    def get(self, url: str, params: dict[str, str]) -> dict:
        if self._cancelled():
            raise _Stopped
        if not candle_url_allowed(url, self._venue):
            raise _HostNotAllowed
        start, end = params.get("start"), params.get("end")
        if start is not None and end is not None and int(start) > int(end):
            return {"candles": []}
        return self._inner.get(url, params)


def _coinbase_transport() -> Any:
    from krellbot.data.coinbase_public import HttpTransport

    return HttpTransport()


def _fetch_window(
    request: HistoryRequest, cutoff_ms: int, cancelled: Callable[[], bool], transport: Any
) -> list[Candle]:
    if request.venue == "kraken":
        # Exactly the tick's request: the latest closed bars Kraken serves.
        return list(fetch_public_candles("kraken", request.pair, request.timeframe, None))
    tf_s = TF_MS[request.timeframe] // 1000
    start = request.from_ms // 1000
    end = max(start, min(request.to_ms, cutoff_ms) // 1000)
    pages = _WindowPages(transport if transport is not None else _coinbase_transport(), cancelled, request.venue)
    out: list[Candle] = []
    cursor = start
    while True:
        page_end = min(cursor + COINBASE_PAGE_BARS * tf_s, end)
        out.extend(
            fetch_coinbase_candles(request.pair, request.timeframe, pages, start_unix_s=cursor, end_unix_s=page_end)
        )
        if page_end >= end:
            return out
        cursor = page_end


def _closed_in_window(candles: list[Candle], request: HistoryRequest, cutoff_ms: int) -> list[Candle]:
    """The closed bars inside the window, oldest first, one per timestamp."""

    closed = drop_forming(candles, request.timeframe, cutoff_ms)
    by_ts: dict[int, Candle] = {}
    for candle in closed:
        if request.from_ms <= candle.ts_ms <= request.to_ms:
            by_ts.setdefault(candle.ts_ms, candle)
    return [by_ts[ts] for ts in sorted(by_ts)]


def _failed(code: str, message: str) -> dict:
    return {"ok": False, "code": code, "message": message}


def _host_not_allowed(request: HistoryRequest) -> dict:
    return _failed(
        CODE_HOST_NOT_ALLOWED,
        f"Krellbot asks only {request.host} for {request.venue} candles, and this request would have gone "
        "to another host. Nothing was fetched.",
    )


def _fetch_failure(exc: BaseException, host: str) -> dict:
    """A typed failure for a fetch that raised; the exception's text is never read."""

    if isinstance(exc, urllib.error.HTTPError):
        return _failed(CODE_HOST_REFUSED, f"{host} refused the request. Nothing was stored.")
    if isinstance(exc, (ValueError, TypeError, KeyError, ArithmeticError, TransportError)):
        return _failed(
            CODE_BAD_RESPONSE, f"{host} did not send candles for this pair. Check the pair. Nothing was stored."
        )
    if isinstance(exc, (OSError, TimeoutError, ssl.SSLError)):
        return _failed(CODE_HOST_UNREACHABLE, f"{host} could not be reached. Nothing was stored.")
    return _failed(CODE_FETCH_FAILED, f"The fetch from {host} failed. Nothing was stored.")


# ---- datasets.json -------------------------------------------------------------


def _read_catalog(path: Path) -> dict | None:
    """The catalog as a dict (empty when there is none), or ``None`` when it cannot be read as one."""

    if not path.exists():
        return {}
    try:
        catalog = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return catalog if isinstance(catalog, dict) else None


def _register(catalog_path: Path, dataset_id: str, csv_path: str) -> dict | None:
    """Name ``csv_path`` under ``dataset_id`` in ``datasets.json``, keeping every other entry."""

    with _CATALOG_LOCK:
        catalog = _read_catalog(catalog_path)
        if catalog is None:
            return _failed(CODE_CATALOG_UNREADABLE, CATALOG_UNREADABLE_MESSAGE)
        existing = catalog.get(dataset_id)
        if existing == csv_path:
            return None
        if existing is not None:
            return _failed(CODE_CATALOG_CONFLICT, CATALOG_CONFLICT_MESSAGE)
        catalog[dataset_id] = csv_path
        try:
            atomic_write(catalog_path, (json.dumps(catalog, indent=2, sort_keys=True) + "\n").encode("utf-8"))
        except OSError:
            return _failed(CODE_CATALOG_NOT_SAVED, CATALOG_NOT_SAVED_MESSAGE)
    return None


def dataset_id_for(home: Path, venue: str, pair: str, timeframe: str, digest: str) -> str:
    """``<venue>__<pair>__<timeframe>__<sha256 of the CSV bytes>``: the store's folder and file names."""

    return f"{cache_path(home, venue, pair, timeframe).stem}__{digest}"


def describe_dataset(home: Path, catalog_path: Path, dataset_id: str) -> dict | None:
    """What a fetched dataset is, read back from the store; ``None`` when it is not on record.

    The id must name an offered venue's market and a digest; ``datasets.json``
    must still map it to that market's content-addressed file, and the file
    and its manifest must still be there. Only the store is read.
    """

    home = Path(home).absolute()
    parts = dataset_id.split("__") if isinstance(dataset_id, str) else []
    if len(parts) != 4:
        return None
    venue, pair, timeframe, digest = parts
    if (
        venue not in HISTORY_FETCH_VENUES
        or _PAIR_PATTERNS[venue].fullmatch(pair) is None
        or timeframe not in HISTORY_TIMEFRAMES
        or _DIGEST.fullmatch(digest) is None
    ):
        return None
    csv_path = dataset_version_path(home, venue, pair, timeframe, digest)
    catalog = _read_catalog(catalog_path)
    if catalog is None or catalog.get(dataset_id) != str(csv_path):
        return None
    try:
        manifest = json.loads(dataset_version_manifest_path(home, venue, pair, timeframe, digest).read_text("utf-8"))
        present = csv_path.is_file()
    except (OSError, ValueError):
        return None
    if not present or not isinstance(manifest, dict) or manifest.get("sha256") != digest:
        return None
    rows = manifest.get("rows")
    return {
        "dataset_id": dataset_id,
        "dataset_csv": str(csv_path),
        "venue": venue,
        "pair": pair,
        "timeframe": timeframe,
        "host": PUBLIC_CANDLE_HOSTS[venue],
        "rows": rows if type(rows) is int else None,
        "data_manifest_sha256": digest,
    }


# ---- the job -------------------------------------------------------------------


def run_history_fetch(
    home: Path,
    request: HistoryRequest,
    *,
    catalog_path: Path,
    cancelled: Callable[[], bool] = lambda: False,
    report: Callable[[int], Any] | None = None,
    transport: Any = None,
) -> dict:
    """Fetch, store and name one window's closed candles; the job's outcome.

    Success is ``{"ok": True, "result_ref": dataset_id, "coverage": ...}``,
    where ``coverage`` is the M29.2 coverage manifest of the stored candles.
    Anything else is ``{"ok": False, "code", "message"}`` and adds nothing to
    ``datasets.json``. ``cancelled`` is checked before the fetch, before every
    request and before each write. ``transport`` replaces Coinbase's public
    transport (tests); Kraken's fetch has none, as in the tick.
    """

    from krellbot.application.research import coverage_manifest

    home = Path(home).absolute()
    host = request.host
    step = report if report is not None else (lambda _done: None)
    # A catalog that cannot be read refuses before the host is asked anything.
    if _read_catalog(catalog_path) is None:
        return _failed(CODE_CATALOG_UNREADABLE, CATALOG_UNREADABLE_MESSAGE)
    # The URL must go to exactly the venue's host, checked before anything is asked.
    if not candle_url_allowed(_planned_url(request), request.venue):
        return _host_not_allowed(request)
    if cancelled():
        return _failed(CODE_CANCELLED, CANCELLED_MESSAGE)
    step(0)
    # The cutoff is read before the first request: a bar that closes while the pages arrive is not stored.
    cutoff = now_ms()
    try:
        fetched = _fetch_window(request, cutoff, cancelled, transport)
    except _Stopped:
        return _failed(CODE_CANCELLED, CANCELLED_MESSAGE)
    except _HostNotAllowed:
        return _host_not_allowed(request)
    except Exception as exc:  # noqa: BLE001 - only a fixed, typed message leaves
        return _fetch_failure(exc, host)
    candles = _closed_in_window(fetched, request, cutoff)
    if not candles:
        return _failed(CODE_NO_CLOSED_CANDLES, f"{host} sent no closed bars inside this window. Nothing was stored.")
    if cancelled():
        return _failed(CODE_CANCELLED, CANCELLED_MESSAGE)
    step(1)

    # Store the complete dataset, then read it back, before anything names it.
    try:
        csv_path, digest = store_dataset_version(home, request.venue, request.pair, request.timeframe, candles)
        body = csv_path.read_bytes()
        parsed = parse_csv_with_counts(body)
    except (OSError, ValueError):
        return _failed(CODE_NOT_STORED, NOT_STORED_MESSAGE)
    if sha256_bytes(body) != digest or parsed.candles != candles:
        return _failed(CODE_NOT_STORED, NOT_STORED_MESSAGE)
    if cancelled():
        return _failed(CODE_CANCELLED, CANCELLED_MESSAGE)
    step(2)

    dataset_id = dataset_id_for(home, request.venue, request.pair, request.timeframe, digest)
    refusal = _register(catalog_path, dataset_id, str(csv_path))
    if refusal is not None:
        return refusal
    coverage = coverage_manifest(
        candles,
        tf=request.timeframe,
        venue=request.venue,
        pair=request.pair,
        data_manifest_sha256=digest,
        source_kind=f"content-addressed cache {request.venue}/{request.pair}/{request.timeframe}",
        dropped_rows=parsed.dropped_rows,
    )
    return {"ok": True, "result_ref": dataset_id, "coverage": coverage}


__all__ = [
    "COINBASE_PAGE_BARS",
    "FETCH_STEPS",
    "HISTORY_FETCH_VENUES",
    "HISTORY_TIMEFRAMES",
    "KRAKEN_REACH_BARS",
    "MAX_HISTORY_BARS",
    "HistoryRequest",
    "candle_url_allowed",
    "dataset_id_for",
    "describe_dataset",
    "history_hosts",
    "now_ms",
    "parse_history_request",
    "run_history_fetch",
]
