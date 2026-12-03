"""The web 'fetch public history' job contacts only the scheduled tick's candle hosts.

Decision 19 (owner-approved): the workstation may fetch public candle
history, as a web job the user starts, limited to the public candle hosts
the scheduled tick already contacts and disclosed in ``docs/telemetry.md``.

Pinned here:

  * The scheduled tick's venue set lives in ``data/scheduled_venues`` and
    ``cli._default_fetch`` still dispatches through it unchanged.
  * The job offers only venues the tick fetches and research accepts
    (kraken, coinbase). Any other venue is a typed 400 before a job exists,
    and nothing is fetched.
  * Every request leaves through the TLS seam (``krellbot.tls.urlopen``) to
    ``api.kraken.com`` or ``api.coinbase.com`` and nowhere else; no key,
    keyring entry or credential is read.
  * The window and the bar count are bounded; unbounded or absurd requests
    are a typed 400.
  * Only closed candles inside the window are stored, in the
    content-addressed dataset store, and ``datasets.json`` names them by a
    ``dataset_id`` derived from their bytes, so research runs them by id.
  * Failures are typed job errors in fixed words. A network failure part
    way through leaves no dataset file and no catalog entry.

Every candle below is a synthetic fixture served by a fake TLS seam, never
market data. No real network is opened.
"""

from __future__ import annotations

import io
import ipaddress
import json
import socket
import threading
import time
import urllib.error
import urllib.request
from decimal import Decimal
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import keyring
import pytest

from krellbot import cli, tls
from krellbot.api import jobs as jobs_module
from krellbot.api.jobs import JobV1
from krellbot.application import history_fetch
from krellbot.application.research_batch import BATCH_VENUES
from krellbot.data import scheduled_venues
from krellbot.data.cache import dataset_version_path, sha256_bytes
from krellbot.data.coinbase_public import COINBASE_URL
from krellbot.data.kraken_public import OHLC_URL
from tests.test_ns06_api import TEST_PORT, _post_json, asgi_call
from tests.test_ns06_jobs import _auth_headers, _bootstrap_session, _build_app, _get_job, _submit_job

REPO = Path(__file__).resolve().parent.parent
HOUR_MS = 3_600_000
HOUR_S = 3_600
# 2026-11-20T12:30:00Z: the frozen wall clock. The 12:00 bar is still forming.
NOW_MS = 1_795_177_800_000
FORMING_MS = 1_795_176_000_000
KRAKEN_PAIR = "XBTUSD"
KRAKEN_PAIR_KEY = "XXBTZUSD"
COINBASE_PAIR = "BTC-USD"
SENTINEL = "SENTINEL-NOT-A-REAL-KEY"
JOB_KEYS = {
    "schema_version",
    "id",
    "kind",
    "state",
    "created_at",
    "started_at",
    "finished_at",
    "progress",
    "result_ref",
    "error",
    "correlation_id",
}
TERMINAL = {"succeeded", "failed", "cancelled", "interrupted"}


# ---------------------------------------------------------------------------
# The fake TLS seam: synthetic public candles, every request recorded
# ---------------------------------------------------------------------------


class _Response:
    def __init__(self, body: bytes) -> None:
        self._body = body

    def __enter__(self):
        return self

    def __exit__(self, *exc_info) -> bool:
        return False

    def read(self) -> bytes:
        return self._body


def _price(i: int) -> str:
    return f"{Decimal(100) + Decimal(i) / Decimal(100)}"


def _kraken_row(ts_ms: int, i: int) -> list:
    p = _price(i)
    return [ts_ms // 1000, p, p, p, p, p, "1.50000000", 7]


def _coinbase_row(ts_ms: int, i: int) -> dict:
    p = _price(i)
    return {"start": str(ts_ms // 1000), "low": p, "high": p, "open": p, "close": p, "volume": "2.5"}


class FakeHosts:
    """Answers the two public candle endpoints like their hosts do; records every request."""

    def __init__(self) -> None:
        self.requests: list[dict] = []
        # 60 hourly Kraken bars ending with the forming 12:00 bar.
        self.kraken_bars = [FORMING_MS - (59 - i) * HOUR_MS for i in range(60)]
        # 800 hourly Coinbase bars ending with the forming 12:00 bar.
        self.coinbase_bars = [FORMING_MS - (799 - i) * HOUR_MS for i in range(800)]
        self.kraken_body: bytes | None = None
        self.fail_at: int | None = None
        self.fail_with: BaseException | None = None
        self.hold: threading.Event | None = None
        self.held = threading.Event()
        # Outbound connections and lookups the network guard refused (none, ever).
        self.network_attempts: list = []

    def __call__(self, req, timeout, *args, **kwargs):
        url = req.full_url
        parts = urlsplit(url)
        self.requests.append(
            {
                "url": url,
                "scheme": parts.scheme,
                "host": parts.hostname,
                "path": parts.path,
                "query": parse_qs(parts.query),
                "headers": {k.lower(): v for k, v in req.header_items()},
                "method": req.get_method(),
                "data": req.data,
            }
        )
        if self.hold is not None:
            self.held.set()
            self.hold.wait(10)
        if self.fail_at is not None and len(self.requests) >= self.fail_at:
            raise self.fail_with or urllib.error.URLError(f"synthetic outage {SENTINEL}")
        if parts.hostname == "api.kraken.com" and parts.path == "/0/public/OHLC":
            if self.kraken_body is not None:
                return _Response(self.kraken_body)
            rows = [_kraken_row(ts, i) for i, ts in enumerate(self.kraken_bars)]
            body = {"error": [], "result": {KRAKEN_PAIR_KEY: rows, "last": rows[-1][0]}}
            return _Response(json.dumps(body).encode("utf-8"))
        if parts.hostname == "api.coinbase.com" and parts.path.startswith("/api/v3/brokerage/market/products/"):
            query = parse_qs(parts.query)
            if "start" not in query:
                return _Response(json.dumps({"candles": []}).encode("utf-8"))
            start = int(query["start"][0])
            end = int(query["end"][0])
            limit = int(query["limit"][0])
            if start > end or (end - start) // HOUR_S > 350 or query["granularity"] != ["ONE_HOUR"]:
                raise urllib.error.HTTPError(url, 400, "Bad Request", {}, io.BytesIO(b"{}"))
            rows = [_coinbase_row(ts, i) for i, ts in enumerate(self.coinbase_bars) if start <= ts // 1000 <= end]
            # Coinbase answers newest first, at most `limit` rows.
            rows = list(reversed(rows))[:limit]
            return _Response(json.dumps({"candles": rows}).encode("utf-8"))
        if parts.hostname in {"data-api.binance.vision", "api.mexc.com"}:
            return _Response(b"[]")
        raise AssertionError(f"unexpected host {parts.hostname}")

    def hosts(self) -> set[str]:
        return {r["host"] for r in self.requests}


def _is_local(sock: socket.socket | None, address) -> bool:
    """True for a Unix socket or a loopback IP literal: this computer, never the network."""

    if sock is not None and getattr(socket, "AF_UNIX", None) is not None and sock.family == socket.AF_UNIX:
        return True
    host = address[0] if isinstance(address, tuple) and address else address
    if isinstance(host, bytes):
        host = host.decode("ascii", "replace")
    if not isinstance(host, str):
        return False
    try:
        return ipaddress.ip_address(host.split("%", 1)[0]).is_loopback
    except ValueError:
        return False


def _guard_network(monkeypatch) -> list:
    """Refuse every outbound connection and name lookup; let local sockets through.

    asyncio builds its event loop's self-pipe from a socket pair, and on
    Windows Python makes that pair by connecting to a loopback listener
    (``socket._fallback_socketpair``), so a loopback address is allowed.
    Any other address, or any lookup of a name that is not a loopback
    literal, records the attempt and fails the test.
    """

    attempts: list = []
    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex
    real_getaddrinfo = socket.getaddrinfo

    def connect(self, address):
        if _is_local(self, address):
            return real_connect(self, address)
        attempts.append(address)
        pytest.fail("real socket")

    def connect_ex(self, address):
        if _is_local(self, address):
            return real_connect_ex(self, address)
        attempts.append(address)
        pytest.fail("real socket")

    def getaddrinfo(host, *args, **kwargs):
        if host is None or _is_local(None, (host,)):
            return real_getaddrinfo(host, *args, **kwargs)
        attempts.append(host)
        pytest.fail("real name lookup")

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", connect_ex)
    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    return attempts


@pytest.fixture
def hosts(monkeypatch) -> FakeHosts:
    fake = FakeHosts()
    # The TLS seam is the one place a request leaves the process; every
    # deeper HTTP entry point refuses, so a request that bypassed it fails.
    monkeypatch.setattr(tls, "urlopen", fake)
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: pytest.fail("real HTTP"))
    fake.network_attempts = _guard_network(monkeypatch)
    monkeypatch.setattr(time, "time", lambda: NOW_MS / 1000.0)
    monkeypatch.setattr(time, "time_ns", lambda: NOW_MS * 1_000_000)
    return fake


def _loopback_pair() -> tuple[socket.socket, socket.socket]:
    """The socket pair Windows builds for asyncio: a loopback listener and a connect to it."""

    fallback = getattr(socket, "_fallback_socketpair", None)
    if fallback is not None:
        return fallback()
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        client = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        client.connect(listener.getsockname())
        server, _addr = listener.accept()
        return server, client


def test_the_network_guard_lets_local_socket_pairs_through_and_refuses_real_hosts(monkeypatch) -> None:
    attempts = _guard_network(monkeypatch)
    # The platform's own pair, and the loopback pair Windows' asyncio uses.
    for pair in (socket.socketpair(), _loopback_pair()):
        left, right = pair
        with left, right:
            left.sendall(b"x")
            assert right.recv(1) == b"x"
    assert attempts == []
    # A real host is refused before any packet leaves: by address and by name.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        # Bounded, so a guard that let it through could not hang the run.
        sock.settimeout(1)
        with pytest.raises(pytest.fail.Exception, match="real socket"):
            sock.connect(("192.0.2.1", 443))
        with pytest.raises(pytest.fail.Exception, match="real socket"):
            sock.connect_ex(("192.0.2.1", 443))
    with pytest.raises(pytest.fail.Exception, match="real name lookup"):
        socket.getaddrinfo("api.kraken.com", 443)
    with pytest.raises(pytest.fail.Exception, match="real name lookup"):
        socket.create_connection(("api.coinbase.com", 443), timeout=1)
    assert attempts == [("192.0.2.1", 443), ("192.0.2.1", 443), "api.kraken.com", "api.coinbase.com"]


@pytest.fixture
def key_reads(monkeypatch) -> list[str]:
    """Every attempt to read a key, keyring entry or credential."""

    reads: list[str] = []
    from krellbot import secrets as kb_secrets

    def read_secret(venue, *a, **k):
        reads.append(f"secrets.get:{venue}")
        raise FileNotFoundError("no keys in this test")

    def read_keyring(*args, **kwargs):
        reads.append("keyring")

    monkeypatch.setattr(kb_secrets, "get", read_secret)
    monkeypatch.setattr(keyring, "get_password", read_keyring)
    monkeypatch.setattr(keyring, "get_credential", read_keyring)
    for venue in ("KRAKEN", "COINBASE"):
        monkeypatch.setenv(f"KRELLBOT_{venue}_KEY", SENTINEL)
        monkeypatch.setenv(f"KRELLBOT_{venue}_SECRET", SENTINEL)
    return reads


# ---------------------------------------------------------------------------
# API helpers
# ---------------------------------------------------------------------------


def _read_headers(csrf: str, session: str) -> list[tuple[str, str]]:
    return [("Host", f"127.0.0.1:{TEST_PORT}"), *_auth_headers(csrf, session)]


def _get(app, path: str, headers: list[tuple[str, str]]) -> tuple[int, dict | None]:
    status, _h, body, _c = asgi_call(app, method="GET", path=path, headers=headers)
    return status, (json.loads(body) if body else None)


def _submit_fetch(app, csrf: str, session: str, payload) -> tuple[int, dict]:
    status, _h, body, _c = _post_json(app, "/api/v1/data/jobs", payload, headers=_auth_headers(csrf, session))
    return status, json.loads(body)


def _wait(app, csrf: str, session: str, job_id: str) -> dict:
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        _status, snap = _get_job(app, csrf, session, job_id)
        if snap["state"] in TERMINAL:
            return snap
        time.sleep(0.01)
    raise AssertionError(f"job {job_id} never finished")


def _kraken_request(**overrides) -> dict:
    body = {
        "venue": "kraken",
        "pair": KRAKEN_PAIR,
        "timeframe": "1h",
        "from_ms": FORMING_MS - 47 * HOUR_MS,
        # Past the forming bar: only closed bars are stored.
        "to_ms": FORMING_MS + HOUR_MS,
    }
    body.update(overrides)
    return body


def _coinbase_request(**overrides) -> dict:
    body = {
        "venue": "coinbase",
        "pair": COINBASE_PAIR,
        "timeframe": "1h",
        "from_ms": FORMING_MS - 699 * HOUR_MS,
        "to_ms": FORMING_MS + 2 * HOUR_MS,
    }
    body.update(overrides)
    return body


def _fetch(app, csrf, session, payload) -> dict:
    status, job = _submit_fetch(app, csrf, session, payload)
    assert status == 200, job
    return _wait(app, csrf, session, job["id"])


def _catalog(home: Path) -> dict:
    return json.loads((home / "datasets.json").read_text(encoding="utf-8"))


def _stored_rows(path: Path) -> list[list[str]]:
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "ts_ms,open,high,low,close,volume"
    return [line.split(",") for line in lines[1:]]


def _no_dataset_written(home: Path) -> None:
    imported = home / "datasets" / "imported"
    assert not imported.exists() or [p for p in imported.rglob("*") if p.is_file()] == []


def _no_secret_sent(fake: FakeHosts) -> None:
    assert fake.network_attempts == []
    offered = set(history_fetch.history_hosts().values())
    for request in fake.requests:
        assert request["scheme"] == "https" and request["host"] in offered, request["url"]
    for request in fake.requests:
        assert SENTINEL not in request["url"]
        assert all(SENTINEL not in str(v) for v in request["headers"].values())
        assert request["method"] == "GET" and request["data"] is None


# ---------------------------------------------------------------------------
# 1. The venue set and the hosts
# ---------------------------------------------------------------------------


def test_the_scheduled_tick_venue_set_lives_in_a_data_module() -> None:
    from krellbot import secrets as kb_secrets
    from krellbot.data.spot_public import SPOT_FEEDS

    # The venues with their own fetcher, then the public spot feeds that are paper or live venues.
    spot = tuple(v for v in SPOT_FEEDS if v in kb_secrets.VENUES)
    assert spot and "hollaex" not in spot
    assert scheduled_venues.SCHEDULED_FETCH_VENUES == ("kraken", "coinbase", "binance", "mexc", *spot)
    assert scheduled_venues.PUBLIC_CANDLE_HOSTS == {
        "kraken": "api.kraken.com",
        "coinbase": "api.coinbase.com",
        "binance": "data-api.binance.vision",
        "mexc": "api.mexc.com",
        **{venue: urlsplit(SPOT_FEEDS[venue].url).hostname for venue in spot},
    }


def test_history_fetch_offers_only_venues_the_tick_fetches_and_research_accepts() -> None:
    assert history_fetch.HISTORY_FETCH_VENUES == ("kraken", "coinbase")
    for venue in history_fetch.HISTORY_FETCH_VENUES:
        assert venue in scheduled_venues.SCHEDULED_FETCH_VENUES
        assert venue in BATCH_VENUES
    assert history_fetch.history_hosts() == {"kraken": "api.kraken.com", "coinbase": "api.coinbase.com"}


def test_the_cli_tick_fetch_still_dispatches_through_the_moved_venue_set(hosts: FakeHosts, monkeypatch) -> None:
    seen: list[tuple] = []
    real = scheduled_venues.fetch_public_candles

    def spy(venue, pair, tf, transport, *, include_forming=False):
        seen.append((venue, pair, tf, include_forming))
        return real(venue, pair, tf, transport, include_forming=include_forming)

    monkeypatch.setattr(scheduled_venues, "fetch_public_candles", spy)
    transport = cli._default_transport()
    for venue, pair in (
        ("kraken", KRAKEN_PAIR),
        ("coinbase", COINBASE_PAIR),
        ("binance", "BTCUSDT"),
        ("mexc", "BTCUSDT"),
    ):
        hosts.requests.clear()
        cli._default_fetch(venue, pair, "1h", transport)
        assert hosts.hosts() == {scheduled_venues.PUBLIC_CANDLE_HOSTS[venue]}, venue
    assert [s[0] for s in seen] == ["kraken", "coinbase", "binance", "mexc"]
    # The forming-bar flag the paper tick passes reaches the same dispatch.
    cli._default_fetch("kraken", KRAKEN_PAIR, "1h", transport, include_forming=True)
    assert seen[-1] == ("kraken", KRAKEN_PAIR, "1h", True)
    # A public spot feed venue goes to the spot fetcher, as on main; one outside the venues does not.
    from krellbot.data import spot_public

    spot_calls: list[tuple] = []
    monkeypatch.setattr(spot_public, "fetch_spot_candles", lambda *a, **k: spot_calls.append(a) or [])
    assert cli._default_fetch("okx", "BTC-USDT", "1h", transport) == []
    assert spot_calls == [("okx", "BTC-USDT", "1h", transport)]
    # An unknown venue still raises the same words.
    for venue in ("hollaex", "not-a-venue"):
        with pytest.raises(ValueError, match=rf"^unsupported venue for fetch: '{venue}'$"):
            cli._default_fetch(venue, "BTCUSD", "1h", transport)


def test_the_store_only_writer_keeps_write_cache_bytes_and_leaves_the_stable_cache(tmp_path: Path) -> None:
    from krellbot.data.cache import store_dataset_version, write_cache
    from krellbot.pack.model import Candle

    candles = [
        Candle(
            ts_ms=FORMING_MS - (3 - i) * HOUR_MS,
            open=Decimal(_price(i)),
            high=Decimal(_price(i)),
            low=Decimal(_price(i)),
            close=Decimal(_price(i)),
            volume=Decimal("1.50000000"),
        )
        for i in range(3)
    ]
    cached_home, stored_home = tmp_path / "cached", tmp_path / "stored"
    _csv, digest = write_cache(cached_home, "kraken", KRAKEN_PAIR, "1h", candles)
    path, stored_digest = store_dataset_version(stored_home, "kraken", KRAKEN_PAIR, "1h", candles)
    assert stored_digest == digest
    cached = dataset_version_path(cached_home, "kraken", KRAKEN_PAIR, "1h", digest)
    assert path == dataset_version_path(stored_home, "kraken", KRAKEN_PAIR, "1h", digest)
    assert path.read_bytes() == cached.read_bytes()
    # The manifest bytes are the ones write_cache has always written.
    manifest = {"pair": KRAKEN_PAIR, "rows": 3, "sha256": digest, "tf": "1h", "venue": "kraken"}
    expected = json.dumps(manifest, sort_keys=True).encode("utf-8")
    assert cached.with_suffix(".manifest.json").read_bytes() == expected
    assert path.with_suffix(".manifest.json").read_bytes() == expected
    assert (cached_home / "cache").is_dir() and not (stored_home / "cache").exists()
    # Either writer reuses the other's version of the same candles.
    write_cache(stored_home, "kraken", KRAKEN_PAIR, "1h", candles)
    assert path.read_bytes() == cached.read_bytes()


def test_the_cli_gains_no_history_command() -> None:
    source = Path(cli.__file__).read_text(encoding="utf-8")
    assert "history_fetch" not in source
    assert "data/jobs" not in source


# ---------------------------------------------------------------------------
# 2. A fetch contacts only the tick's host and stores closed candles by id
# ---------------------------------------------------------------------------


def test_a_kraken_fetch_contacts_only_api_kraken_com_and_stores_closed_bars_by_dataset_id(
    home: Path, hosts: FakeHosts, key_reads: list[str]
) -> None:
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    status, job = _submit_fetch(app, csrf, session, {"kind": "data.fetch_history", **_kraken_request()})
    assert status == 200, job
    assert set(job) == JOB_KEYS and job["kind"] == "data.fetch_history"
    snap = _wait(app, csrf, session, job["id"])
    assert snap["state"] == "succeeded", snap
    assert set(snap) == JOB_KEYS and snap["error"] is None

    # Exactly the request the scheduled tick sends, to its host, and nothing else.
    assert hosts.hosts() == {"api.kraken.com"}
    assert [r["url"] for r in hosts.requests] == [f"{OHLC_URL}?pair={KRAKEN_PAIR}&interval=60"]
    _no_secret_sent(hosts)
    assert key_reads == []

    # The dataset id names the stored bytes; datasets.json resolves it to the content-addressed file.
    dataset_id = snap["result_ref"]
    catalog = _catalog(home)
    csv_path = Path(catalog[dataset_id])
    digest = sha256_bytes(csv_path.read_bytes())
    assert csv_path == dataset_version_path(home, "kraken", KRAKEN_PAIR, "1h", digest)
    assert dataset_id == f"kraken__{KRAKEN_PAIR}__1h__{digest}"

    # Closed bars inside the window only: never the forming 12:00 bar.
    rows = _stored_rows(csv_path)
    assert [int(r[0]) for r in rows] == [FORMING_MS - (47 - i) * HOUR_MS for i in range(47)]
    assert all(int(r[0]) + HOUR_MS <= NOW_MS for r in rows)
    assert rows[0][1:] == [_price(12)] * 4 + ["1.50000000"]

    # The stable cache the CLI backtest reads is not touched.
    assert not (home / "cache").exists()

    # The coverage manifest (M29.2) describes what was stored.
    status, body = _get(app, f"/api/v1/jobs/{job['id']}/coverage", _read_headers(csrf, session))
    assert status == 200, body
    coverage = body["coverage"]
    assert coverage["source_kind"] == f"content-addressed cache kraken/{KRAKEN_PAIR}/1h"
    assert coverage["data_manifest_sha256"] == digest
    assert (coverage["bar_count"], coverage["missing_count"], coverage["dropped_rows"]) == (47, 0, 0)
    assert (coverage["first_bar_ms"], coverage["last_bar_ms"]) == (FORMING_MS - 47 * HOUR_MS, FORMING_MS - HOUR_MS)

    # The dataset route names the file and the host it came from.
    status, body = _get(app, f"/api/v1/jobs/{job['id']}/dataset", _read_headers(csrf, session))
    assert status == 200, body
    assert body == {
        "schema_version": "1",
        "job_id": job["id"],
        "dataset_id": dataset_id,
        "dataset_csv": str(csv_path),
        "venue": "kraken",
        "pair": KRAKEN_PAIR,
        "timeframe": "1h",
        "host": "api.kraken.com",
        "rows": 47,
        "data_manifest_sha256": digest,
    }

    # A fetch is no research run: no stored result, no run record.
    status, body = _get(app, f"/api/v1/jobs/{job['id']}/result", _read_headers(csrf, session))
    assert (status, body["code"]) == (404, "result_unavailable")
    status, _body = _get(app, f"/api/v1/jobs/{job['id']}/run", _read_headers(csrf, session))
    assert status == 404
    assert app.state.krellbot.jobs.run_evidence() == []


def test_a_coinbase_fetch_pages_its_window_from_api_coinbase_com_only(
    home: Path, hosts: FakeHosts, key_reads: list[str]
) -> None:
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    snap = _fetch(app, csrf, session, _coinbase_request())
    assert snap["state"] == "succeeded", snap

    assert hosts.hosts() == {"api.coinbase.com"}
    tick_path = urlsplit(COINBASE_URL.format(product_id=COINBASE_PAIR)).path
    for request in hosts.requests:
        assert request["path"] == tick_path
        start, end = int(request["query"]["start"][0]), int(request["query"]["end"][0])
        # Every page asks for a window the host can answer in one page.
        assert start <= end and (end - start) // HOUR_S <= 350
        assert request["query"]["granularity"] == ["ONE_HOUR"]
    # Three pages of at most 300 bars cover 700 hours.
    assert len(hosts.requests) == 3
    _no_secret_sent(hosts)
    assert key_reads == []

    rows = _stored_rows(Path(_catalog(home)[snap["result_ref"]]))
    stamps = [int(r[0]) for r in rows]
    assert stamps == [FORMING_MS - (699 - i) * HOUR_MS for i in range(699)]
    assert FORMING_MS not in stamps


def test_research_runs_the_fetched_candles_by_dataset_id(home: Path, hosts: FakeHosts) -> None:
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    fetched = _fetch(app, csrf, session, _kraken_request())
    dataset_id = fetched["result_ref"]
    pack = {
        "schema_version": 1,
        "id": "synthetic-history-fetch",
        "version": "1.0.0",
        "label": "Synthetic history fetch",
        "author": "krellbot tests",
        "origin": "Synthetic regression data; not market data.",
        "timeframe": "1h",
        "indicators": {"sma": {"fn": "sma", "src": "close", "len": 2}},
        "entry": ["close", "crosses_above", "sma"],
        "exit": ["close", "crosses_below", "sma"],
        "risk": {"max_account_pct": 100, "stop": {"type": "pct", "pct": 10}},
        "markets": [{"venue": "kraken", "pair": KRAKEN_PAIR}],
    }
    pack_path = home / "inputs" / "pack.json"
    pack_path.parent.mkdir(parents=True)
    pack_path.write_text(json.dumps(pack), encoding="utf-8")
    requests_before = len(hosts.requests)

    status, job = _submit_job(
        app,
        csrf,
        session,
        {"pack_path": str(pack_path), "dataset_id": dataset_id, "venue": "kraken", "fee_bps": 40},
    )
    assert status == 200, job
    snap = _wait(app, csrf, session, job["id"])
    assert snap["state"] == "succeeded", snap
    # Research read the stored file; it fetched nothing.
    assert len(hosts.requests) == requests_before
    status, body = _get(app, f"/api/v1/jobs/{job['id']}/coverage", _read_headers(csrf, session))
    assert status == 200, body
    assert body["coverage"]["source_kind"] == f"content-addressed cache kraken/{KRAKEN_PAIR}/1h"
    assert body["coverage"]["data_manifest_sha256"] == dataset_id.rsplit("__", 1)[1]


def test_the_same_candles_give_the_same_dataset_id(home: Path, hosts: FakeHosts) -> None:
    (home / "datasets.json").write_text(json.dumps({"fixture": "/elsewhere/fixture.csv"}), encoding="utf-8")
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    first = _fetch(app, csrf, session, _kraken_request())
    path = Path(_catalog(home)[first["result_ref"]])
    stat = path.stat()
    second = _fetch(app, csrf, session, _kraken_request())
    assert first["state"] == second["state"] == "succeeded"
    assert first["result_ref"] == second["result_ref"]
    # The stored version is reused untouched; the catalog keeps the user's entries.
    assert path.stat().st_mtime_ns == stat.st_mtime_ns
    assert _catalog(home) == {"fixture": "/elsewhere/fixture.csv", first["result_ref"]: str(path)}

    # Other candles are another dataset.
    third = _fetch(app, csrf, session, _kraken_request(from_ms=FORMING_MS - 10 * HOUR_MS))
    assert third["state"] == "succeeded"
    assert third["result_ref"] != first["result_ref"]
    assert set(_catalog(home)) == {"fixture", first["result_ref"], third["result_ref"]}


# ---------------------------------------------------------------------------
# 3. Every other venue, and every unbounded or absurd request, is a typed 400
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "venue",
    ["binance", "mexc", "gate", "okx", "Kraken", "kraken ", "", "api.kraken.com", "../kraken", None, 123, ["kraken"]],
)
def test_every_other_venue_is_refused_with_a_typed_400_and_never_fetched(
    home: Path, hosts: FakeHosts, key_reads: list[str], venue
) -> None:
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    status, body = _submit_fetch(app, csrf, session, _kraken_request(venue=venue))
    assert status == 400, body
    assert set(body) == {"schema_version", "code", "message"}
    assert body["code"] == "history_venue_not_offered"
    assert body["message"] == (
        "Krellbot fetches public history only from kraken (api.kraken.com) and coinbase (api.coinbase.com), "
        "the hosts the scheduled tick already uses."
    )
    assert hosts.requests == []
    assert app.state.krellbot.jobs.list_jobs() == []
    assert key_reads == []
    _no_dataset_written(home)


DAY_MS = 24 * HOUR_MS


@pytest.mark.parametrize(
    "overrides,code",
    [
        ({"from_ms": None}, "history_window_invalid"),
        ({"to_ms": None}, "history_window_invalid"),
        ({"from_ms": "1795000000000"}, "history_window_invalid"),
        ({"from_ms": 1.5e12}, "history_window_invalid"),
        ({"from_ms": True}, "history_window_invalid"),
        ({"from_ms": -1}, "history_window_invalid"),
        ({"to_ms": 2**53}, "history_window_invalid"),
        ({"from_ms": FORMING_MS - HOUR_MS, "to_ms": FORMING_MS - HOUR_MS}, "history_window_invalid"),
        ({"from_ms": FORMING_MS - HOUR_MS, "to_ms": FORMING_MS - 2 * HOUR_MS}, "history_window_invalid"),
        # A window that starts after now holds no closed bar.
        ({"from_ms": NOW_MS + HOUR_MS, "to_ms": NOW_MS + 5 * HOUR_MS}, "history_window_invalid"),
        # Kraken's public endpoint serves only its latest 720 bars.
        ({"from_ms": FORMING_MS - 800 * HOUR_MS}, "history_window_out_of_reach"),
        # More than 5000 bars.
        ({"venue": "coinbase", "pair": COINBASE_PAIR, "from_ms": 0, "to_ms": FORMING_MS}, "history_window_too_long"),
        (
            {"venue": "coinbase", "pair": COINBASE_PAIR, "from_ms": FORMING_MS - 5000 * HOUR_MS},
            "history_window_too_long",
        ),
        ({"pair": "xbtusd"}, "history_pair_invalid"),
        ({"pair": "XBT/USD"}, "history_pair_invalid"),
        ({"pair": "../XBTUSD"}, "history_pair_invalid"),
        ({"pair": "XBT USD"}, "history_pair_invalid"),
        ({"pair": "x@evil.example/"}, "history_pair_invalid"),
        ({"pair": "A" * 40}, "history_pair_invalid"),
        ({"pair": ""}, "history_pair_invalid"),
        ({"pair": None}, "history_pair_invalid"),
        ({"pair": "BTC-USD"}, "history_pair_invalid"),
        # Look-alike hosts smuggled into the symbol never reach a URL.
        ({"pair": "XBTUSD.evil.example"}, "history_pair_invalid"),
        ({"pair": "XBTUSD@evil.example"}, "history_pair_invalid"),
        ({"pair": "XBTUSD&host=api.kraken.com.evil.example"}, "history_pair_invalid"),
        ({"venue": "coinbase", "pair": "BTC-USD.evil.example"}, "history_pair_invalid"),
        ({"venue": "coinbase", "pair": "BTC-USD/../../evil.example"}, "history_pair_invalid"),
        ({"venue": "coinbase", "pair": "BTC-USD?x=api.coinbase.com"}, "history_pair_invalid"),
        ({"venue": "coinbase", "pair": "BTCUSD"}, "history_pair_invalid"),
        ({"timeframe": "1m"}, "history_timeframe_unsupported"),
        ({"timeframe": "15m"}, "history_timeframe_unsupported"),
        ({"timeframe": ""}, "history_timeframe_unsupported"),
        ({"timeframe": 60}, "history_timeframe_unsupported"),
        ({"timeframe": None}, "history_timeframe_unsupported"),
        ({"dataset_csv": "/etc/passwd"}, "invalid_history_request"),
        ({"host": "evil.example"}, "invalid_history_request"),
        ({"correlation_id": 7}, "invalid_history_request"),
        ({"kind": "research.backtest"}, "unsupported_kind"),
        ({"kind": "data.not_a_kind"}, "unsupported_kind"),
        ({"kind": None}, "invalid_history_request"),
    ],
)
def test_unbounded_or_absurd_requests_are_a_typed_400_before_any_job(
    home: Path, hosts: FakeHosts, overrides: dict, code: str
) -> None:
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    payload = _kraken_request(**overrides)
    for key, value in overrides.items():
        if value is None and key in {"from_ms", "to_ms", "pair", "timeframe"}:
            del payload[key]
    status, body = _submit_fetch(app, csrf, session, payload)
    assert (status, body.get("code")) == (400, code), body
    assert set(body) == {"schema_version", "code", "message"}
    assert body["message"] and "Traceback" not in body["message"]
    assert hosts.requests == []
    assert app.state.krellbot.jobs.list_jobs() == []
    _no_dataset_written(home)


@pytest.mark.parametrize("raw", [b"[]", b'"kraken"', b"not json", b""])
def test_a_body_that_is_not_an_object_is_a_typed_400(home: Path, hosts: FakeHosts, raw: bytes) -> None:
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    headers = [
        ("Host", f"127.0.0.1:{TEST_PORT}"),
        ("Content-Type", "application/json"),
        ("Content-Length", str(len(raw))),
        *_auth_headers(csrf, session),
    ]
    status, _h, body, _c = asgi_call(app, method="POST", path="/api/v1/data/jobs", body=raw, headers=headers)
    assert status == 400
    assert json.loads(body)["code"] == "invalid_history_request"
    assert hosts.requests == []


def test_the_research_route_never_runs_a_fetch_and_the_job_shape_is_unchanged(home: Path, hosts: FakeHosts) -> None:
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    status, body = _submit_job(app, csrf, session, {"kind": "data.fetch_history", **_kraken_request()})
    assert (status, body["code"]) == (400, "unsupported_kind")
    assert "data.fetch_history" not in jobs_module.SUPPORTED_JOB_KINDS
    assert jobs_module.JOB_KIND_DATA_FETCH_HISTORY == "data.fetch_history"
    assert set(JobV1().to_dict()) == JOB_KEYS
    assert hosts.requests == []


def test_the_fetch_needs_the_session_csrf_and_a_loopback_origin(home: Path, hosts: FakeHosts) -> None:
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    for headers in (
        [("Origin", f"http://127.0.0.1:{TEST_PORT}"), ("Cookie", f"krellbot_session={session}")],
        [("Origin", "https://evil.example"), ("X-Krellbot-CSRF", csrf), ("Cookie", f"krellbot_session={session}")],
        [("Origin", f"http://127.0.0.1:{TEST_PORT}"), ("X-Krellbot-CSRF", csrf)],
    ):
        status, _h, _b, _c = _post_json(app, "/api/v1/data/jobs", _kraken_request(), headers=headers)
        assert status == 403
    status, _body = _get(app, "/api/v1/jobs/whatever/dataset", [("Host", f"127.0.0.1:{TEST_PORT}")])
    assert status == 403
    assert hosts.requests == []
    assert app.state.krellbot.jobs.list_jobs() == []


# ---------------------------------------------------------------------------
# 4. Failures are typed job errors and leave no half dataset
# ---------------------------------------------------------------------------


def test_a_network_failure_midway_leaves_no_dataset_research_could_pick_up(home: Path, hosts: FakeHosts) -> None:
    catalog_bytes = json.dumps({"fixture": "/elsewhere/fixture.csv"}).encode("utf-8")
    (home / "datasets.json").write_bytes(catalog_bytes)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    hosts.fail_at = 2
    snap = _fetch(app, csrf, session, _coinbase_request())
    assert snap["state"] == "failed", snap
    assert snap["error"] == {
        "code": "history_host_unreachable",
        "message": "api.coinbase.com could not be reached. Nothing was stored.",
    }
    assert snap["result_ref"] is None
    assert len(hosts.requests) == 2
    _no_dataset_written(home)
    assert (home / "datasets.json").read_bytes() == catalog_bytes
    status, _body = _get(app, f"/api/v1/jobs/{snap['id']}/dataset", _read_headers(csrf, session))
    assert status == 404


@pytest.mark.parametrize(
    "failure,code,message",
    [
        (
            urllib.error.HTTPError("https://api.kraken.com/x", 503, f"down {SENTINEL}", {}, io.BytesIO(b"")),
            "history_host_refused",
            "api.kraken.com refused the request. Nothing was stored.",
        ),
        (
            TimeoutError(SENTINEL),
            "history_host_unreachable",
            "api.kraken.com could not be reached. Nothing was stored.",
        ),
        (
            b"<html>not json</html>",
            "history_bad_response",
            "api.kraken.com did not send candles for this pair. Check the pair. Nothing was stored.",
        ),
        (
            json.dumps({"error": ["EQuery:Unknown asset pair"], "result": {}}).encode("utf-8"),
            "history_bad_response",
            "api.kraken.com did not send candles for this pair. Check the pair. Nothing was stored.",
        ),
    ],
)
def test_host_failures_land_as_typed_job_errors_never_exception_text(
    home: Path, hosts: FakeHosts, failure, code: str, message: str
) -> None:
    if isinstance(failure, bytes):
        hosts.kraken_body = failure
    else:
        hosts.fail_at = 1
        hosts.fail_with = failure
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    snap = _fetch(app, csrf, session, _kraken_request())
    assert snap["state"] == "failed"
    assert snap["error"] == {"code": code, "message": message}
    assert SENTINEL not in json.dumps(snap)
    _no_dataset_written(home)
    assert not (home / "datasets.json").exists()


def test_a_window_with_no_closed_bar_from_the_host_stores_nothing(home: Path, hosts: FakeHosts) -> None:
    hosts.kraken_bars = [FORMING_MS]
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    snap = _fetch(app, csrf, session, _kraken_request())
    assert snap["state"] == "failed"
    assert snap["error"]["code"] == "history_no_closed_candles"
    assert snap["error"]["message"] == "api.kraken.com sent no closed bars inside this window. Nothing was stored."
    _no_dataset_written(home)
    assert not (home / "datasets.json").exists()


def test_an_unreadable_catalog_is_refused_and_left_as_it_was(home: Path, hosts: FakeHosts) -> None:
    (home / "datasets.json").write_bytes(b"{not json")
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    snap = _fetch(app, csrf, session, _kraken_request())
    assert snap["state"] == "failed"
    assert snap["error"]["code"] == "history_catalog_unreadable"
    assert (home / "datasets.json").read_bytes() == b"{not json"
    # Checked before the fetch: the host is never asked.
    assert hosts.requests == []
    _no_dataset_written(home)


def test_a_fetch_cancelled_before_it_stores_leaves_nothing(home: Path, hosts: FakeHosts) -> None:
    hosts.hold = threading.Event()
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    status, job = _submit_fetch(app, csrf, session, _coinbase_request())
    assert status == 200, job
    assert hosts.held.wait(10)
    status, _h, _b, _c = _post_json(app, f"/api/v1/jobs/{job['id']}/cancel", {}, headers=_auth_headers(csrf, session))
    assert status == 200
    hosts.hold.set()
    snap = _wait(app, csrf, session, job["id"])
    assert snap["state"] == "cancelled", snap
    # The cancel stops the paging: the first page was the last request.
    assert len(hosts.requests) == 1
    _no_dataset_written(home)
    assert not (home / "datasets.json").exists()


def test_a_cancel_after_the_file_is_stored_names_nothing_and_says_so(home: Path, hosts: FakeHosts) -> None:
    """The stored file stays on disk, unnamed; the words promise only that no dataset was added."""

    imported = home / "datasets" / "imported"

    def cancelled() -> bool:
        # The cancel lands once the complete file is on disk, before datasets.json names it.
        return imported.exists() and any(imported.rglob("*.csv"))

    request, refusal = history_fetch.parse_history_request(_kraken_request(), now=NOW_MS)
    assert refusal is None and request is not None
    outcome = history_fetch.run_history_fetch(home, request, catalog_path=home / "datasets.json", cancelled=cancelled)
    assert outcome == {"ok": False, "code": "cancelled", "message": "Cancelled. Nothing was added to your datasets."}
    assert len(list(imported.rglob("*.csv"))) == 1
    assert not (home / "datasets.json").exists()


# ---------------------------------------------------------------------------
# 5. The hosts are disclosed
# ---------------------------------------------------------------------------


def test_the_telemetry_doc_lists_the_hosts_and_says_the_user_starts_the_fetch() -> None:
    text = (REPO / "docs" / "telemetry.md").read_text(encoding="utf-8")
    section = text.split("## Public candle history", 1)[1].split("\n## ", 1)[0]
    # The table's venue and host cells, compared exactly.
    rows = [line.strip("|").split("|") for line in section.splitlines() if line.startswith("| `")]
    listed = {cells[0].strip().strip("`"): cells[1].strip().strip("`") for cells in rows}
    assert listed == history_fetch.history_hosts()
    assert "only when you start it" in section
    assert "not telemetry" in section


# ---------------------------------------------------------------------------
# 6. Hosts are compared exactly, never as substrings
# ---------------------------------------------------------------------------

KRAKEN_PATH = "/0/public/OHLC"
COINBASE_PATH = "/api/v3/brokerage/market/products/BTC-USD/candles"


@pytest.mark.parametrize(
    "url,venue,allowed",
    [
        (f"https://api.kraken.com{KRAKEN_PATH}?pair=XBTUSD&interval=60", "kraken", True),
        (f"https://API.Kraken.com{KRAKEN_PATH}", "kraken", True),
        (f"https://api.coinbase.com{COINBASE_PATH}", "coinbase", True),
        (f"https://api.kraken.com.evil.example{KRAKEN_PATH}", "kraken", False),
        (f"https://evil.example{KRAKEN_PATH}?api.kraken.com", "kraken", False),
        (f"https://evil.example/api.kraken.com{KRAKEN_PATH}", "kraken", False),
        (f"https://api.kraken.com@evil.example{KRAKEN_PATH}", "kraken", False),
        (f"https://user:pw@api.kraken.com{KRAKEN_PATH}", "kraken", False),
        (f"http://api.kraken.com{KRAKEN_PATH}", "kraken", False),
        (f"https://api.kraken.com:8443{KRAKEN_PATH}", "kraken", False),
        (f"https://api.kraken.com:notaport{KRAKEN_PATH}", "kraken", False),
        (f"https://api.kraken.com.{KRAKEN_PATH}", "kraken", False),
        (f"https://xapi.kraken.com{KRAKEN_PATH}", "kraken", False),
        (f"https://api.coinbase.com{COINBASE_PATH}", "kraken", False),
        (f"https://api.kraken.com{KRAKEN_PATH}", "coinbase", False),
        (f"https://api.coinbase.com.evil.example{COINBASE_PATH}", "coinbase", False),
        (f"https://evil.example{COINBASE_PATH}?host=api.coinbase.com", "coinbase", False),
        (f"https://data-api.binance.vision{KRAKEN_PATH}", "binance", True),
        (f"https://api.kraken.com{KRAKEN_PATH}", "gate", False),
        (None, "kraken", False),
    ],
)
def test_only_an_exact_https_candle_host_is_allowed(url, venue: str, allowed: bool) -> None:
    assert history_fetch.candle_url_allowed(url, venue) is allowed


LOOK_ALIKES = [
    "https://api.{host}.com.evil.example{path}",
    "https://evil.example{path}?api.{host}.com",
    "https://evil.example/api.{host}.com{path}",
    "https://api.{host}.com@evil.example{path}",
    "http://api.{host}.com{path}",
    "https://api.{host}.com:8443{path}",
]


@pytest.mark.parametrize("template", LOOK_ALIKES)
@pytest.mark.parametrize("venue", ["kraken", "coinbase"])
def test_a_look_alike_candle_url_is_refused_before_any_request(
    home: Path, hosts: FakeHosts, monkeypatch, venue: str, template: str
) -> None:
    from krellbot.data import coinbase_public, kraken_public

    if venue == "kraken":
        monkeypatch.setattr(kraken_public, "OHLC_URL", template.format(host="kraken", path=KRAKEN_PATH))
        payload = _kraken_request()
    else:
        path = "/api/v3/brokerage/market/products/{product_id}/candles"
        monkeypatch.setattr(coinbase_public, "COINBASE_URL", template.format(host="coinbase", path=path))
        payload = _coinbase_request()
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    snap = _fetch(app, csrf, session, payload)
    host = history_fetch.history_hosts()[venue]
    assert snap["state"] == "failed"
    assert snap["error"] == {
        "code": "history_host_not_allowed",
        "message": f"Krellbot asks only {host} for {venue} candles, and this request would have gone "
        "to another host. Nothing was fetched.",
    }
    assert hosts.requests == []
    _no_dataset_written(home)
    assert not (home / "datasets.json").exists()


def test_every_coinbase_page_is_checked_for_the_exact_host_before_it_leaves() -> None:
    sent: list[str] = []

    class Inner:
        def get(self, url, params):
            sent.append(url)
            return {"candles": []}

    pages = history_fetch._WindowPages(Inner(), lambda: False, "coinbase")
    for url in (
        f"https://api.coinbase.com.evil.example{COINBASE_PATH}",
        f"https://evil.example{COINBASE_PATH}?api.coinbase.com",
        f"https://api.coinbase.com@evil.example{COINBASE_PATH}",
        f"http://api.coinbase.com{COINBASE_PATH}",
    ):
        with pytest.raises(history_fetch._HostNotAllowed):
            pages.get(url, {"start": "1", "end": "2"})
    assert sent == []
    pages.get(f"https://api.coinbase.com{COINBASE_PATH}", {"start": "1", "end": "2"})
    assert sent == [f"https://api.coinbase.com{COINBASE_PATH}"]
