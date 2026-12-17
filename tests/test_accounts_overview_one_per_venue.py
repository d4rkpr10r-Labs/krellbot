"""One account per venue: ``GET /api/v1/accounts``.

``application.accounts.build_accounts_overview`` answers one row per venue in
the venue capability matrix (``application.venue_capabilities``, the one list
of venues), in the matrix's order, because each venue has one account today.
A row says:

* ``key``: whether a key is stored, yes or no. It is read through the keys
  status path (``keys_onboarding.connection_status``) without its signed
  balance read, for the venues the workstation adds keys for; other venues
  read ``not_checked``. The keyring has no presence check, so that path reads
  the stored pair: each of the two slots once per read, and neither value
  ever reaches the answer.
* ``paper_wallet``: the paper wallet's free cash, Decimal in and an exact
  decimal string out, the figure ``GET /api/v1/paper/capital`` reads. Never a
  live balance.
* ``armed``: the runs armed on the venue in ``config.json``, each paper or
  live (any other stored mode reads ``unknown``, never paper).
* ``last_tick``: the last market check, overdue exactly when the
  ``scheduler_stale`` alert names the venue.

A damaged ``config.json`` answers a fixed 409, an unexpected failure a fixed
500, never their text. The route sits behind the session gate, refuses what
``GET /api/v1/paper/status`` refuses with the same answer, takes no state
change, is read by a read-only tailnet session, runs its reads off the event
loop and writes nothing.

Fake keyring, fake transports and an isolated home on a synthetic clock.
Nothing reaches the network, signs or arms anything. Planted values are
named CANARY. The figures are fixtures, not market performance.
"""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import threading
from collections.abc import Callable
from pathlib import Path

import keyring
import pytest
from fakes.fake_keyring import FakeKeyring
from keyring.errors import KeyringLocked

from krellbot import keys_onboarding, release_policy
from krellbot import secrets as kb_secrets
from krellbot.api.app import KEYS_VENUES
from krellbot.application import accounts as accounts_app
from krellbot.application import alerts as alerts_app
from krellbot.application import venue_capabilities
from krellbot.doctor import TICK_STALE_SECONDS
from tests.test_ns06_api import TEST_PORT, _build_app, _do_bootstrap, asgi_call

pytestmark = pytest.mark.usefixtures("fresh_keyring")

ROUTE = "/api/v1/accounts"
# A neighbouring session-gated read (``_gate_get``) that the route must refuse exactly like.
PAPER_STATUS = "/api/v1/paper/status"
REPO = Path(__file__).resolve().parents[1]
NOW = 1_772_409_600  # 2026-03-02T00:00:00Z, a synthetic clock
LOOPBACK_HOST = ("Host", f"127.0.0.1:{TEST_PORT}")
LOOPBACK_ORIGIN = ("Origin", f"http://127.0.0.1:{TEST_PORT}")

CONFIG_UNREADABLE = {
    "schema_version": "1",
    "code": "accounts_config_unreadable",
    "message": "Krellbot can't read config.json, the file that lists armed runs, so it can't show accounts.",
}
UNAVAILABLE = {
    "schema_version": "1",
    "code": "accounts_unavailable",
    "message": "Krellbot could not read the accounts overview.",
}


# ---- fixtures written as the engine writes them ------------------------------------


def _arm(venue: str, pair: str, pack_id: str, *, mode: str = "paper", **over) -> dict:
    """One armed record, with CANARY values where the answer must never look."""

    entry = {
        "pack_path": f"/CANARY-PACK-PATH/{pack_id}.json",
        "pack_sha256": "CANARYSHA" + "0" * 55,
        "pack_id": pack_id,
        "pack_version": "1.0.0",
        "venue": venue,
        "pair": pair,
        "cap": "50",
        "stop": "0",
        "mode": mode,
        "starting_cash": "1000",
        "requires_license": False,
        "armed_at_ts": NOW - 86_400,
        "owned_qty": "0",
        "arm_id": "CANARY-ARM-ID",
        # Keys this build does not read, kept by config saves: never echoed.
        "account_id": "CANARY-ACCOUNT-ID",
        "grant": "CANARY-GRANT",
    }
    entry.update(over)
    return entry


def _write_config(home: Path, entries: list) -> None:
    body = {"armed": entries, "live_first_armed": False}
    (home / "config.json").write_text(json.dumps(body), encoding="utf-8")


def _write_wallet(home: Path, venue: str, balances: dict | None = None, *, raw: str | bytes | None = None) -> None:
    run = home / "run"
    run.mkdir(exist_ok=True)
    path = run / f"paper-{venue}.json"
    if isinstance(raw, bytes):
        path.write_bytes(raw)
        return
    if raw is None:
        raw = json.dumps({"venue": venue, "balances": balances, "open_orders": [], "recent_fills": [], "seeded": True})
    path.write_text(raw, encoding="utf-8")


def _write_ticks(home: Path, *ticks: tuple[str, int], raw: bytes | None = None) -> None:
    journal = home / "journal"
    journal.mkdir(exist_ok=True)
    lines = [json.dumps({"kind": "tick", "venue": venue, "pair": "BTCUSD", "ts": ts}) for venue, ts in ticks]
    (journal / "ticks.jsonl").write_bytes(raw if raw is not None else ("\n".join(lines) + "\n").encode("utf-8"))


class _Keychain(FakeKeyring):
    """The fake keyring, counting reads and writes and the thread each read ran on."""

    def __init__(self, fail: dict[str, BaseException] | None = None) -> None:
        super().__init__()
        self.fail = dict(fail or {})
        self.reads: list[tuple[str, str]] = []
        self.writes: list[tuple[str, str]] = []
        self.threads: list[threading.Thread] = []

    def get_password(self, service, username):
        self.reads.append((service, username))
        self.threads.append(threading.current_thread())
        if service in self.fail:
            raise self.fail[service]
        return super().get_password(service, username)

    def set_password(self, service, username, password):
        self.writes.append((service, username))
        super().set_password(service, username, password)

    def delete_password(self, service, username):
        self.writes.append((service, username))
        super().delete_password(service, username)


def _keychain(stored: dict[tuple[str, str], str] | None = None, **kwargs) -> _Keychain:
    """Install a counting keychain holding ``stored``, without counting the setup."""

    chain = _Keychain(**kwargs)
    chain._store.update(stored or {})
    keyring.set_keyring(chain)
    return chain


def _pair(venue: str) -> dict[tuple[str, str], str]:
    tag = venue.upper()
    return {(f"krellbot:{venue}", "key"): f"CANARY{tag}KEYID", (f"krellbot:{venue}", "secret"): f"CANARY{tag}SECRET"}


# ---- reading the route ----------------------------------------------------------------


def _matrix() -> dict:
    return venue_capabilities.build_venue_capability_matrix(keys_venues=KEYS_VENUES)


def _venues() -> list[str]:
    return [row["venue"] for row in _matrix()["venues"]]


def _app(home: Path):
    app = _build_app(home)
    app.state.krellbot.clock = lambda: NOW
    return app


def _start_session(app) -> tuple[str, str]:
    """Redeem the bootstrap token: ``(session cookie value, CSRF token)``."""

    _decoded, csrf = _do_bootstrap(app, token="boot-test-token")
    return next(iter(app.state.krellbot.sessions)), csrf


def _session(app) -> str:
    return _start_session(app)[0]


def _cookie(session: str) -> tuple[str, str]:
    return ("Cookie", f"krellbot_session={session}")


def _authed(session: str) -> list[tuple[str, str]]:
    return [LOOPBACK_HOST, _cookie(session)]


def _get(app, headers: list[tuple[str, str]], path: str = ROUTE):
    return asgi_call(app, method="GET", path=path, headers=headers)


def _no_floats(raw: bytes):
    """The body parsed, failing on any JSON number with a fraction or exponent."""

    def refuse(text: str):
        raise AssertionError(f"a binary float on the wire: {text}")

    return json.loads(raw, parse_float=refuse)


def _answer(app, session: str) -> tuple[dict, bytes]:
    status, headers, raw, cookies = _get(app, _authed(session))
    assert status == 200, raw
    assert [v for k, v in headers if k.lower() == "cache-control"] == ["no-store"]
    assert cookies == []
    return _no_floats(raw), raw


def _read(home: Path) -> tuple[dict, bytes]:
    app = _app(home)
    return _answer(app, _session(app))


def _rows(body: dict) -> dict[str, dict]:
    return {row["venue"]: row for row in body["venues"]}


def _tree(home: Path) -> dict[str, bytes]:
    """Every file under ``home`` with its bytes, but SQLite's ``-shm`` read marks (lock state, not data)."""

    return {
        str(p.relative_to(home)): p.read_bytes() if p.is_file() else b"dir"
        for p in sorted(home.rglob("*"))
        if not p.name.endswith("-shm")
    }


# ---- one row per venue, each with its one account ---------------------------------


def test_one_row_per_venue_in_the_matrix_with_nothing_stored_or_armed(home: Path) -> None:
    body, _raw = _read(home)
    matrix = _matrix()

    assert release_policy.PAPER_ONLY_RELEASE is True
    assert set(body) == {"schema_version", "venues", "unlisted_runs", "unreadable_runs"}
    assert body["schema_version"] == "1"
    assert body["unlisted_runs"] == [] and body["unreadable_runs"] == 0
    # The matrix's venues, in its order, once each: the one list of venues.
    assert [row["venue"] for row in body["venues"]] == [row["venue"] for row in matrix["venues"]]
    for row, venue in zip(body["venues"], matrix["venues"], strict=True):
        key = (
            {"state": "none", "stored": False}
            if venue["keys"]["web_onboarding"]
            else {
                "state": "not_checked",
                "stored": None,
            }
        )
        wallet = {"state": "none_yet", "cash": []} if venue["paper"] else {"state": "not_offered", "cash": []}
        assert row == {
            "venue": venue["venue"],
            "key": key,
            "paper_wallet": wallet,
            "armed": {"count": 0, "runs": []},
            "last_tick": {"state": "not_armed", "ts": None},
        }


def test_rows_follow_the_matrix_when_its_venues_change(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real = venue_capabilities.build_venue_capability_matrix

    def fewer(*, keys_venues):
        matrix = real(keys_venues=keys_venues)
        return {**matrix, "venues": [row for row in matrix["venues"] if row["venue"] in {"coinbase", "okx"}]}

    monkeypatch.setattr(venue_capabilities, "build_venue_capability_matrix", fewer)
    _write_config(home, [_arm("kraken", "XXBTZUSD", "btc-usd")])
    body, _raw = _read(home)

    assert [row["venue"] for row in body["venues"]] == ["coinbase", "okx"]
    # A run on a venue the matrix no longer lists is still named, never dropped.
    assert body["unlisted_runs"] == [{"venue": "kraken", "pack_id": "btc-usd", "pair": "XXBTZUSD", "mode": "paper"}]


# ---- key stored: yes or no, never the key ---------------------------------------------


def test_key_stored_reads_yes_or_no_and_the_answer_never_holds_the_key(home: Path) -> None:
    app = _app(home)
    session = _session(app)
    chain = _keychain(_pair("kraken"))

    body, raw = _answer(app, session)
    rows = _rows(body)

    assert rows["kraken"]["key"] == {"state": "stored", "stored": True}
    assert rows["coinbase"]["key"] == {"state": "none", "stored": False}
    for venue, row in rows.items():
        if venue not in KEYS_VENUES:
            assert row["key"] == {"state": "not_checked", "stored": None}, venue
    assert b"CANARY" not in raw
    assert b"keychain" not in raw.lower() and b"backend" not in raw.lower()
    # Presence can only be had by reading the pair: each slot once, in matrix order, nothing else, no write.
    assert chain.reads == [(f"krellbot:{v}", slot) for v in _venues() if v in KEYS_VENUES for slot in ("key", "secret")]
    assert chain.writes == []


def test_a_half_stored_key_is_incomplete_and_an_unreadable_keychain_is_unknown(home: Path) -> None:
    app = _app(home)
    session = _session(app)

    # Only the key slot of Kraken's pair; Coinbase's keychain entry is locked.
    locked = KeyringLocked("CANARY keychain locked")
    _keychain({("krellbot:kraken", "key"): "CANARYKRAKENKEYID"}, fail={"krellbot:coinbase": locked})
    body, raw = _answer(app, session)
    assert _rows(body)["kraken"]["key"] == {"state": "incomplete", "stored": False}
    assert _rows(body)["coinbase"]["key"] == {"state": "unknown", "stored": None}
    assert b"CANARY" not in raw

    # A keychain failing in a way the keys path does not expect is still unknown, never a failure.
    _keychain(_pair("kraken"), fail={"krellbot:coinbase": KeyError("CANARY odd failure")})
    body, raw = _answer(app, session)
    assert _rows(body)["kraken"]["key"] == {"state": "stored", "stored": True}
    assert _rows(body)["coinbase"]["key"] == {"state": "unknown", "stored": None}
    assert b"CANARY" not in raw


def test_a_keychain_that_cannot_be_opened_reads_unknown(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app = _app(home)
    session = _session(app)

    def no_keychain():
        raise RuntimeError("CANARY no keychain")

    monkeypatch.setattr(keyring, "get_keyring", no_keychain)
    body, raw = _answer(app, session)

    for venue in KEYS_VENUES:
        assert _rows(body)[venue]["key"] == {"state": "unknown", "stored": None}
    assert b"CANARY" not in raw


class _TripwireTransport:
    """A keys transport that records any use: the overview must never touch it."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def __getattr__(self, name: str):
        self.calls.append(name)
        raise AssertionError(f"the accounts overview used the keys transport: {name}")


def test_key_presence_builds_no_venue_signs_nothing_and_opens_no_socket(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from krellbot.venues import coinbase as coinbase_venue
    from krellbot.venues import kraken as kraken_venue

    _write_config(home, [_arm("kraken", "XXBTZUSD", "btc-usd", mode="live"), _arm("coinbase", "BTC-USD", "dip")])
    _write_wallet(home, "kraken", {"USD": "25"})
    app = _app(home)
    transport = _TripwireTransport()
    app.state.krellbot.keys_transport = transport
    app.state.krellbot.keys_allow_fake_backend = True
    session = _session(app)
    _keychain({**_pair("kraken"), **_pair("coinbase")})
    tripped: list[str] = []

    def tripwire(name: str) -> Callable:
        def trip(*_args, **_kwargs):
            tripped.append(name)
            raise AssertionError(f"the accounts overview reached {name}")

        return trip

    # Windows creates a loopback socket pair when asyncio.run builds the
    # event loop. Install every tripwire after that setup but before the
    # first line of application code, including session checks.
    async def guarded_app(scope, receive, send):
        for target, name in [
            (socket.socket, "connect"),
            (socket.socket, "connect_ex"),
            (socket, "create_connection"),
            (socket, "getaddrinfo"),
            (kraken_venue, "KrakenVenue"),
            (kraken_venue, "HttpTransport"),
            (coinbase_venue, "CoinbaseVenue"),
            (coinbase_venue, "HttpTransport"),
            (keys_onboarding, "_read_balances"),
            (kb_secrets, "get"),
        ]:
            monkeypatch.setattr(target, name, tripwire(f"{getattr(target, '__name__', target)}.{name}"))
        await app(scope, receive, send)

    body, raw = _answer(guarded_app, session)

    assert tripped == []
    assert transport.calls == []
    assert _rows(body)["kraken"]["key"] == {"state": "stored", "stored": True}
    assert _rows(body)["coinbase"]["key"] == {"state": "stored", "stored": True}
    # Paper cash only: a live balance needs a signed read, so none is read or shown.
    assert _rows(body)["kraken"]["paper_wallet"] == {"state": "ok", "cash": [{"asset": "USD", "free": "25"}]}
    assert b"balance" not in raw.lower()
    assert b"CANARY" not in raw


# The route, run once in a fresh interpreter, so its first call is observed too.
# The keyring holds a canary pair for Kraken and every venue's key variables
# hold canaries. While the request runs, every keyring call, any use of
# ``secrets``, any read of a key variable, any write, any lookup or connection
# off loopback and any process start is recorded.
_NO_NETWORK_PROBE = r"""
import asyncio, json, os, pathlib, sys

records = {k: [] for k in ("keyring", "secrets", "environment", "writes", "network", "processes")}
recording = False
WRITE_EVENTS = ("os.mkdir", "os.rename", "os.remove", "os.rmdir", "os.chmod", "os.chown", "os.utime",
                "os.truncate", "os.link", "os.symlink", "shutil.", "sqlite3.connect")
NETWORK_EVENTS = ("socket.connect", "socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyaddr",
                  "socket.sendto", "socket.sendmsg", "http.client.connect", "urllib.Request", "ftplib.", "smtplib.",
                  "poplib.", "imaplib.", "nntplib.", "webbrowser.open")
HOST_EVENTS = ("socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyaddr")
PROCESS_EVENTS = ("subprocess.Popen", "os.system", "os.exec", "os.posix_spawn", "os.spawn", "os.startfile", "os.fork",
                  "os.forkpty", "pty.spawn")
LOOPBACK = {"127.0.0.1", "::1", "localhost", None}
WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_TRUNC


def audit(event, args):
    if not recording:
        return
    if event == "open":
        path, mode, flags = (list(args) + [None, None, None])[:3]
        if (isinstance(mode, str) and any(c in mode for c in "wax+")) or (
            mode is None and isinstance(flags, int) and flags & WRITE_FLAGS
        ):
            records["writes"].append(repr(path))
    elif event.startswith(WRITE_EVENTS):
        records["writes"].append(event)
    elif event.startswith(NETWORK_EVENTS):
        host = "?"
        if event == "socket.connect" and isinstance(args[1], tuple):
            host = args[1][0]
        elif event in HOST_EVENTS:
            host = args[0]
        host = host.decode("ascii", "replace") if isinstance(host, bytes) else host
        if host not in LOOPBACK:
            records["network"].append(f"{event} {host}")
    elif event.startswith(PROCESS_EVENTS):
        records["processes"].append(event)


sys.addaudithook(audit)
Environ = type(os.environ)
_getitem, _iter = Environ.__getitem__, Environ.__iter__


def getitem(self, key):
    if recording:
        records["environment"].append(str(key))
    return _getitem(self, key)


def iterate(self):
    if recording:
        records["environment"].append("<every variable>")
    return _iter(self)


Environ.__getitem__, Environ.__iter__ = getitem, iterate

import keyring
from keyring.backend import KeyringBackend


class CanaryKeyring(KeyringBackend):
    priority = 1

    def __init__(self):
        self.values = {}

    def note(self, what):
        if recording:
            records["keyring"].append(what)

    def get_password(self, service, username):
        self.note(f"get_password {service} {username}")
        return self.values.get((service, username))

    def set_password(self, service, username, password):
        self.note(f"set_password {service} {username}")
        self.values[(service, username)] = password

    def delete_password(self, service, username):
        self.note(f"delete_password {service} {username}")
        self.values.pop((service, username), None)

    def get_credential(self, service, username):
        self.note(f"get_credential {service} {username}")
        return super().get_credential(service, username)


canary = CanaryKeyring()
canary.values[("krellbot:kraken", "key")] = "CANARYKEYRINGKEY"
canary.values[("krellbot:kraken", "secret")] = "CANARYKEYRINGSECRET"
keyring.set_keyring(canary)

from krellbot import secrets as kb_secrets

for venue in sorted(kb_secrets.CREDENTIAL_VENUES):
    os.environ[f"KRELLBOT_{venue.upper()}_KEY"] = "CANARYENVKEY"
    os.environ[f"KRELLBOT_{venue.upper()}_SECRET"] = "CANARYENVSECRET"
    os.environ[f"KRELLBOT_{venue.upper()}_KEYFILE"] = "/CANARY/keyfile"


def watch(module, name, group):
    original = getattr(module, name)

    def wrapper(*args, **kwargs):
        if recording:
            records[group].append(f"{module.__name__}.{name}")
        return original(*args, **kwargs)

    setattr(module, name, wrapper)


for name in ("get", "store", "migrate_legacy", "_read_keyfile_lines", "_check_file_mode"):
    watch(kb_secrets, name, "secrets")

from krellbot.api.app import create_app

PORT = 8080
app = create_app(pathlib.Path(sys.argv[1]), port=PORT, bootstrap_token="probe-token")
loop = asyncio.new_event_loop()


def call(method, path, headers, body=b""):
    delivered, out = False, {"status": 0, "headers": [], "body": b""}

    async def receive():
        nonlocal delivered
        if delivered:
            return {"type": "http.disconnect"}
        delivered = True
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(message):
        if message["type"] == "http.response.start":
            out["status"], out["headers"] = message["status"], message.get("headers", [])
        elif message["type"] == "http.response.body":
            out["body"] += message.get("body", b"")

    scope = {
        "type": "http", "asgi": {"version": "3.0", "spec_version": "2.0"}, "http_version": "1.1",
        "method": method, "scheme": "http", "path": path, "raw_path": path.encode("ascii"), "query_string": b"",
        "root_path": "", "server": ("127.0.0.1", PORT), "client": ("127.0.0.1", 50000),
        "headers": [(name.lower().encode("latin-1"), value.encode("latin-1")) for name, value in headers],
    }
    loop.run_until_complete(app(scope, receive, send))
    return out


host = ("Host", f"127.0.0.1:{PORT}")
started = call(
    "POST", "/api/v1/session/bootstrap",
    [host, ("Origin", f"http://127.0.0.1:{PORT}"), ("Content-Type", "application/json")],
    json.dumps({"token": "probe-token"}).encode("utf-8"),
)
cookie = next(v.decode("latin-1").split(";", 1)[0] for k, v in started["headers"] if k.lower() == b"set-cookie")
recording = True
try:
    answer = call("GET", "/api/v1/accounts", [host, ("Cookie", cookie)])
finally:
    recording = False
print(json.dumps({"status": answer["status"], "body": answer["body"].decode("utf-8"), "records": records}))
"""

# Environment variables that hold key material.
_KEY_VARIABLE = re.compile(r"KEY|SECRET|TOKEN|PASS|CREDENTIAL", re.IGNORECASE)


def test_the_read_reaches_no_network_starts_no_process_and_writes_nothing_even_on_its_first_call(
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    _write_config(home, [_arm("kraken", "XXBTZUSD", "btc-usd"), _arm("coinbase", "BTC-USD", "dip", mode="live")])
    _write_wallet(home, "kraken", {"USD": "1000"})
    _write_ticks(home, ("kraken", NOW))
    env = {
        **os.environ,
        "KRELLBOT_HOME": str(home),
        "HOME": str(home),
        "USERPROFILE": str(home),
        "PYTHON_KEYRING_BACKEND": "keyring.backends.fail.Keyring",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONPATH": os.pathsep.join(filter(None, [str(REPO / "src"), str(REPO), os.environ.get("PYTHONPATH")])),
    }

    done = subprocess.run(
        [sys.executable, "-c", _NO_NETWORK_PROBE, str(home)],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )

    assert done.returncode == 0, done.stderr
    report = json.loads(done.stdout.strip().splitlines()[-1])
    records = report["records"]
    records["environment"] = [
        name for name in records["environment"] if name == "<every variable>" or _KEY_VARIABLE.search(name)
    ]
    # The keychain is read only through the keys status path: each stored-key venue's two slots, once.
    assert records.pop("keyring") == [
        f"get_password krellbot:{venue} {slot}"
        for venue in _venues()
        if venue in KEYS_VENUES
        for slot in ("key", "secret")
    ]
    assert records == {key: [] for key in records}, report
    assert report["status"] == 200, report
    assert "CANARY" not in report["body"]
    rows = _rows(json.loads(report["body"]))
    assert rows["kraken"]["key"] == {"state": "stored", "stored": True}
    # Key variables and key files are not the keychain: the keys status path does not read them.
    assert rows["coinbase"]["key"] == {"state": "none", "stored": False}


# ---- paper wallet free cash: exact, never a float, never live --------------------------


def test_paper_cash_is_an_exact_decimal_string_never_a_float(home: Path) -> None:
    _write_wallet(
        home,
        "kraken",
        raw='{"venue": "kraken", "balances": {"USD": "0.10000000000000000001", "XXBT": "0.5"}, "seeded": true}',
    )
    # A balance stored as a JSON number is read as a Decimal, every digit kept.
    _write_wallet(home, "coinbase", raw='{"venue": "coinbase", "balances": {"USD": 1234.5678901234567890123}}')
    _write_wallet(home, "binance", {"USDT": "1E+3"})
    _write_wallet(home, "okx", {"USDT": 7})

    body, raw = _read(home)
    rows = _rows(body)

    assert rows["kraken"]["paper_wallet"] == {
        "state": "ok",
        "cash": [{"asset": "USD", "free": "0.10000000000000000001"}],
    }
    assert rows["coinbase"]["paper_wallet"] == {
        "state": "ok",
        "cash": [{"asset": "USD", "free": "1234.5678901234567890123"}],
    }
    assert rows["binance"]["paper_wallet"] == {"state": "ok", "cash": [{"asset": "USDT", "free": "1000"}]}
    assert rows["okx"]["paper_wallet"] == {"state": "ok", "cash": [{"asset": "USDT", "free": "7"}]}
    assert b'"0.10000000000000000001"' in raw


def test_cash_is_listed_for_the_starting_asset_and_each_paper_runs_quote(home: Path) -> None:
    _write_config(
        home,
        [
            _arm("kraken", "ETHUSDT", "eth-usdt"),
            _arm("kraken", "BTCUSDC", "btc-usdc"),
            _arm("kraken", "SOLEUR", "sol-eur", mode="live"),
            _arm("kraken", "ADAGBP", "ada-gbp", mode="shadow"),
            _arm("kraken", "XXBTZUSD", "btc-usd"),
        ],
    )
    _write_wallet(home, "kraken", {"USD": "500", "USDT": "7.25", "EUR": "9", "GBP": "3", "XXBT": "0.1"})

    body, _raw = _read(home)

    # The asset the wallet started with, then each paper run's quote in config order; a missing one is 0, as the
    # tick reads it. A live run's cash is on the exchange, and a run of unknown mode is not paper: neither is listed.
    assert _rows(body)["kraken"]["paper_wallet"] == {
        "state": "ok",
        "cash": [{"asset": "USD", "free": "500"}, {"asset": "USDT", "free": "7.25"}, {"asset": "USDC", "free": "0"}],
    }


@pytest.mark.parametrize("value", [True, "NaN", "-Infinity", "-5", "lots", None, [], {}])
def test_a_balance_that_is_not_an_amount_is_never_shown(home: Path, value) -> None:
    _write_wallet(home, "kraken", {"USD": value})

    body, _raw = _read(home)

    assert _rows(body)["kraken"]["paper_wallet"] == {"state": "ok", "cash": [{"asset": "USD", "free": None}]}


UNREADABLE_WALLETS: dict[str, bytes] = {
    "not JSON": b"{",
    "a list, not an object": b"[]",
    "an empty object": b"{}",
    "balances not an object": b'{"venue": "kraken", "balances": ["USD", "500"]}',
    "not UTF-8": b'{"venue": "kraken", "balances": {"USD": "\xff"}}',
    "nested too deep": b"[" * 100_000 + b"]" * 100_000,
}


@pytest.mark.parametrize("case", UNREADABLE_WALLETS)
def test_a_wallet_that_cannot_be_read_says_so(home: Path, case: str) -> None:
    raw = UNREADABLE_WALLETS[case]
    _write_wallet(home, "kraken", raw=raw)

    body, _raw = _read(home)

    assert _rows(body)["kraken"]["paper_wallet"] == {"state": "unreadable", "cash": []}
    assert _rows(body)["coinbase"]["paper_wallet"] == {"state": "none_yet", "cash": []}


def test_a_venue_without_paper_trading_shows_no_wallet_even_with_a_stray_file(home: Path) -> None:
    offline = [row["venue"] for row in _matrix()["venues"] if not row["paper"]]
    assert offline, "the matrix lists a venue without paper trading"
    for venue in offline:
        _write_wallet(home, venue, {"USDT": "99"})

    body, _raw = _read(home)

    for venue in offline:
        assert _rows(body)[venue]["paper_wallet"] == {"state": "not_offered", "cash": []}, venue


def test_paper_cash_is_the_figure_paper_capital_reads(home: Path) -> None:
    _write_config(home, [_arm("kraken", "XXBTZUSD", "btc-usd"), _arm("binance", "ETHUSDT", "eth-usdt")])
    _write_wallet(home, "kraken", {"USD": "1234.5600", "XXBT": "0.01"})
    _write_wallet(home, "binance", {"USDT": "0.000000000000000000001"})
    app = _app(home)
    session = _session(app)

    body, _raw = _answer(app, session)
    status, _h, raw, _c = _get(app, _authed(session), "/api/v1/paper/capital")
    capital = json.loads(raw)

    assert status == 200, raw
    assert {(w["venue"], w["quote"]) for w in capital["wallets"]} == {("kraken", "USD"), ("binance", "USDT")}
    for wallet in capital["wallets"]:
        cash = {c["asset"]: c["free"] for c in _rows(body)[wallet["venue"]]["paper_wallet"]["cash"]}
        assert cash[wallet["quote"]] == wallet["free_cash"], wallet


# ---- armed runs per venue: paper or live ------------------------------------------------


def test_armed_runs_are_counted_and_named_per_venue_as_paper_or_live(home: Path) -> None:
    _write_config(
        home,
        [
            _arm("kraken", "XXBTZUSD", "trend-follow"),
            _arm("coinbase", "BTC-USD", "dip-buyer", mode="live"),
            _arm("kraken", "SOLUSD", "sol-swing", mode="live"),
            _arm("binance", "ETHUSDT", "odd-mode", mode="LIVE"),
            _arm("examplex", "BTCUSD", "elsewhere"),
            "not a record",
            _arm("kraken", "ETHUSD", "broken", armed_at_ts="soon"),
        ],
    )

    body, raw = _read(home)
    rows = _rows(body)

    assert rows["kraken"]["armed"] == {
        "count": 2,
        "runs": [
            {"pack_id": "trend-follow", "pair": "XXBTZUSD", "mode": "paper"},
            {"pack_id": "sol-swing", "pair": "SOLUSD", "mode": "live"},
        ],
    }
    assert rows["coinbase"]["armed"] == {
        "count": 1,
        "runs": [{"pack_id": "dip-buyer", "pair": "BTC-USD", "mode": "live"}],
    }
    # A stored mode that is neither paper nor live is never counted as paper.
    assert rows["binance"]["armed"] == {
        "count": 1,
        "runs": [{"pack_id": "odd-mode", "pair": "ETHUSDT", "mode": "unknown"}],
    }
    assert rows["okx"]["armed"] == {"count": 0, "runs": []}
    assert body["unlisted_runs"] == [{"venue": "examplex", "pack_id": "elsewhere", "pair": "BTCUSD", "mode": "paper"}]
    # Entries config.load_config cannot read (no tick or arm-time check sees them either) are counted, not named.
    assert body["unreadable_runs"] == 2
    # No pack path, hash, arm id, account id or grant.
    assert b"CANARY" not in raw


def test_a_config_without_an_armed_list_key_arms_nothing(home: Path) -> None:
    (home / "config.json").write_text(json.dumps({"live_first_armed": True}), encoding="utf-8")

    body, _raw = _read(home)

    assert all(row["armed"] == {"count": 0, "runs": []} for row in body["venues"])
    assert body["unreadable_runs"] == 0


DAMAGED_CONFIGS: dict[str, bytes | None] = {
    "not JSON": b'{"armed": [CANARY',
    "a list, not an object": b'["CANARY"]',
    "armed is not a list": json.dumps({"armed": {"kraken": "CANARY"}}).encode("utf-8"),
    "armed is null": b'{"armed": null}',
    "an amount that is not a number": json.dumps({"armed": [_arm("kraken", "XXBTZUSD", "p", cap="CANARY")]}).encode(
        "utf-8"
    ),
    "not UTF-8": b'{"armed": [], "note": "CANARY \xff\xfe"}',
    "nested too deep": b"[" * 100_000 + b"]" * 100_000,
    "a directory": None,
}


@pytest.mark.parametrize("case", DAMAGED_CONFIGS)
def test_a_damaged_config_answers_a_fixed_conflict_and_reads_no_key(home: Path, case: str) -> None:
    app = _app(home)
    session = _session(app)
    raw_config = DAMAGED_CONFIGS[case]
    if raw_config is None:
        (home / "config.json").mkdir()
    else:
        (home / "config.json").write_bytes(raw_config)
    chain = _keychain(_pair("kraken"))

    status, headers, raw, cookies = _get(app, _authed(session))

    assert status == 409, raw
    assert json.loads(raw) == CONFIG_UNREADABLE
    assert [v for k, v in headers if k.lower() == "cache-control"] == ["no-store"]
    assert cookies == []
    assert b"CANARY" not in raw and str(home).encode() not in raw and b"Error" not in raw
    # Nothing else is read for an answer that will not be given.
    assert chain.reads == []


def test_an_unexpected_failure_answers_a_fixed_500_without_its_text(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fails(*, keys_venues):
        raise RuntimeError(f"CANARY {home}/config.json")

    monkeypatch.setattr(venue_capabilities, "build_venue_capability_matrix", fails)
    app = _app(home)

    status, headers, raw, _c = _get(app, _authed(_session(app)))

    assert status == 500, raw
    assert json.loads(raw) == UNAVAILABLE
    assert [v for k, v in headers if k.lower() == "cache-control"] == ["no-store"]
    assert b"CANARY" not in raw and str(home).encode() not in raw


# ---- last market check: scheduler_stale as it is ---------------------------------------


def test_the_last_market_check_is_overdue_exactly_when_scheduler_stale_says_so(home: Path) -> None:
    _write_config(
        home,
        [
            _arm("kraken", "XXBTZUSD", "btc-usd"),
            _arm("coinbase", "BTC-USD", "dip", mode="live"),
            _arm("binance", "BTCUSDT", "b"),
        ],
    )
    overdue = NOW - TICK_STALE_SECONDS
    _write_ticks(home, ("kraken", overdue - 100), ("kraken", overdue), ("coinbase", NOW - 60), ("okx", NOW - 60))

    body, _raw = _read(home)
    rows = _rows(body)

    assert rows["kraken"]["last_tick"] == {"state": "stale", "ts": overdue}
    assert rows["coinbase"]["last_tick"] == {"state": "ok", "ts": NOW - 60}
    # Armed but not checked yet is not overdue, as scheduler_stale reads it.
    assert rows["binance"]["last_tick"] == {"state": "no_tick_yet", "ts": None}
    # Nothing armed: the scheduler checks nothing there, whatever the journal holds.
    assert rows["okx"]["last_tick"] == {"state": "not_armed", "ts": None}
    stale = [
        (alert.venue, alert.first_ts)
        for alert in alerts_app.collect_scheduler(home, now=NOW)
        if alert.kind == alerts_app.KIND_SCHEDULER_STALE
    ]
    assert stale == [("kraken", overdue)]


def test_the_last_market_check_follows_the_scheduler_stale_threshold(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_config(home, [_arm("coinbase", "BTC-USD", "dip")])
    _write_ticks(home, ("coinbase", NOW - 60))
    monkeypatch.setattr(alerts_app, "TICK_STALE_SECONDS", 30)

    body, _raw = _read(home)

    assert _rows(body)["coinbase"]["last_tick"] == {"state": "stale", "ts": NOW - 60}


@pytest.mark.parametrize("journal", [b'[1, "CANARY"]\n', b"\xff\xfe CANARY\n"])
def test_a_journal_that_cannot_be_read_leaves_the_last_check_unknown_and_the_rest_whole(
    home: Path, journal: bytes
) -> None:
    _write_config(home, [_arm("kraken", "XXBTZUSD", "btc-usd")])
    _write_wallet(home, "kraken", {"USD": "10"})
    _write_ticks(home, raw=journal)

    body, raw = _read(home)
    rows = _rows(body)

    assert rows["kraken"]["last_tick"] == {"state": "unknown", "ts": None}
    assert rows["kraken"]["armed"]["count"] == 1
    assert rows["kraken"]["paper_wallet"] == {"state": "ok", "cash": [{"asset": "USD", "free": "10"}]}
    assert rows["okx"]["last_tick"] == {"state": "not_armed", "ts": None}
    assert b"CANARY" not in raw


# ---- the route: the session gate, no state change, the tailnet --------------------------


# Requests the session gate refuses, given a live session's cookie value.
REFUSED: dict[str, Callable[[str], list[tuple[str, str]]]] = {
    "no session cookie": lambda s: [LOOPBACK_HOST, LOOPBACK_ORIGIN],
    "an empty session cookie": lambda s: [LOOPBACK_HOST, LOOPBACK_ORIGIN, ("Cookie", "krellbot_session=")],
    "an invented session": lambda s: [LOOPBACK_HOST, LOOPBACK_ORIGIN, ("Cookie", "krellbot_session=CANARY")],
    "a foreign Origin": lambda s: [LOOPBACK_HOST, ("Origin", "http://evil.example"), _cookie(s)],
    "a null Origin": lambda s: [LOOPBACK_HOST, ("Origin", "null"), _cookie(s)],
    "another port as Origin": lambda s: [LOOPBACK_HOST, ("Origin", f"http://127.0.0.1:{TEST_PORT + 1}"), _cookie(s)],
    "a foreign Host": lambda s: [("Host", "evil.example"), _cookie(s)],
    "another port as Host": lambda s: [("Host", f"127.0.0.1:{TEST_PORT + 1}"), _cookie(s)],
    "no Host": lambda s: [_cookie(s)],
}


@pytest.mark.parametrize("case", [*REFUSED, "a session that has ended"])
def test_route_refuses_exactly_what_paper_status_refuses(home: Path, case: str) -> None:
    _write_config(home, [_arm("kraken", "XXBTZUSD", "btc-usd")])
    app = _app(home)
    session = _session(app)
    chain = _keychain(_pair("kraken"))
    if case == "a session that has ended":
        app.state.krellbot.sessions.pop(session)
        headers = [LOOPBACK_HOST, LOOPBACK_ORIGIN, _cookie(session)]
    else:
        headers = REFUSED[case](session)

    status, _h, raw, cookies = _get(app, headers)
    reference_status, _rh, reference_raw, _rc = _get(app, headers, PAPER_STATUS)

    assert status == 403, raw
    # The same refusal, word for word: nothing of the accounts, and no new wording to tell the routes apart.
    assert (status, raw) == (reference_status, reference_raw)
    assert set(json.loads(raw)) == {"detail"}
    assert cookies == []
    assert chain.reads == []


# Requests the session gate lets through, given a live session's cookie value.
ANSWERED: dict[str, Callable[[str], list[tuple[str, str]]]] = {
    "a same-origin read without Origin": lambda s: [LOOPBACK_HOST, _cookie(s)],
    "a loopback Origin": lambda s: [LOOPBACK_HOST, LOOPBACK_ORIGIN, _cookie(s)],
    "localhost": lambda s: [
        ("Host", f"localhost:{TEST_PORT}"),
        ("Origin", f"http://localhost:{TEST_PORT}"),
        _cookie(s),
    ],
}


@pytest.mark.parametrize("case", ANSWERED)
def test_route_answers_a_session_wherever_paper_status_does(home: Path, case: str) -> None:
    app = _app(home)
    headers = ANSWERED[case](_session(app))

    status, _h, raw, _c = _get(app, headers)

    assert _get(app, headers, PAPER_STATUS)[0] == 200
    assert status == 200, raw
    assert [row["venue"] for row in json.loads(raw)["venues"]] == _venues()


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_route_takes_no_state_change_even_with_csrf(home: Path, method: str) -> None:
    app = _app(home)
    session, csrf = _start_session(app)
    headers = [LOOPBACK_HOST, LOOPBACK_ORIGIN, _cookie(session), ("X-Krellbot-CSRF", csrf)]

    status, response_headers, raw, cookies = asgi_call(app, method=method, path=ROUTE, headers=headers)

    assert (status, json.loads(raw)) == (405, {"detail": "Method Not Allowed"}), raw
    assert [v for k, v in response_headers if k.lower() == "allow"] == ["GET"]
    assert cookies == []


def test_route_answers_a_tailnet_request_as_paper_status_does(tmp_path: Path) -> None:
    from tests.test_tailnet_session_read_only_scope import ORIGIN, TAILNET_HOST, USER, _http, _serve, _tailnet_session

    home = tmp_path / "home"
    home.mkdir()
    _write_config(home, [_arm("kraken", "XXBTZUSD", "btc-usd")])
    _write_wallet(home, "kraken", {"USD": "10"})

    def both(server, headers: dict[str, str]) -> tuple[tuple[int, bytes], tuple[int, bytes]]:
        route = _http(server, "GET", ROUTE, headers)
        reference = _http(server, "GET", PAPER_STATUS, headers)
        return (route[0], route[2]), (reference[0], reference[2])

    with _serve(tmp_path, home, tailnet=True) as server:
        # Without the owner's Tailscale login, and with it but no session.
        route, reference = both(server, {"Host": TAILNET_HOST, "Origin": ORIGIN})
        assert route[0] == 403 and route == reference
        route, reference = both(server, {"Host": TAILNET_HOST, "Tailscale-User-Login": USER})
        assert route[0] == 401 and route == reference

        remote = _tailnet_session(server)
        route, reference = both(server, {**remote.headers, "Origin": "https://evil.example"})
        assert route[0] == 403 and route == reference
        before = _tree(home)
        # A read-only tailnet session reads the accounts, as it reads paper status, and changes nothing.
        status, _headers, body = remote.get(ROUTE)
        assert status == 200, body
        rows = _rows(json.loads(body))
        assert rows["kraken"]["armed"]["count"] == 1
        assert rows["kraken"]["paper_wallet"] == {"state": "ok", "cash": [{"asset": "USD", "free": "10"}]}
        assert remote.get(PAPER_STATUS)[0] == 200
        assert _tree(home) == before


def test_every_read_runs_off_the_event_loop(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _write_config(home, [_arm("kraken", "XXBTZUSD", "btc-usd")])
    _write_wallet(home, "kraken", {"USD": "10"})
    _write_ticks(home, ("kraken", NOW - 60))
    app = _app(home)
    session = _session(app)
    chain = _keychain(_pair("kraken"))
    reads: list[tuple[str, bool]] = []
    recording = False

    def spy(name: str):
        real = getattr(Path, name)

        def read(self, *args, **kwargs):
            if recording and str(self).startswith(str(home)):
                reads.append((self.name, threading.current_thread() is threading.main_thread()))
            return real(self, *args, **kwargs)

        monkeypatch.setattr(Path, name, read)

    spy("read_text")
    spy("read_bytes")
    recording = True
    body, _raw = _answer(app, session)
    recording = False

    assert _rows(body)["kraken"]["last_tick"]["state"] == "ok"
    # The config, the wallet and the journal were read, and the keychain: none of it on the event loop's thread.
    names = {name for name, _on_loop in reads}
    assert {"config.json", "paper-kraken.json", "ticks.jsonl"} <= names
    assert [read for read in reads if read[1]] == []
    assert chain.threads and all(thread is not threading.main_thread() for thread in chain.threads)


def test_reading_the_accounts_writes_nothing_under_home(home: Path) -> None:
    _write_config(home, [_arm("kraken", "XXBTZUSD", "btc-usd"), _arm("coinbase", "BTC-USD", "dip", mode="live")])
    _write_wallet(home, "kraken", {"USD": "10"})
    _write_ticks(home, ("kraken", NOW - TICK_STALE_SECONDS))
    app = _app(home)
    session = _session(app)
    chain = _keychain(_pair("kraken"))
    before = _tree(home)

    for _ in range(2):
        _answer(app, session)
    accounts_app.build_accounts_overview(home, keys_venues=KEYS_VENUES, get_keyring=keyring.get_keyring, now=NOW)

    assert _tree(home) == before
    assert chain.writes == []
