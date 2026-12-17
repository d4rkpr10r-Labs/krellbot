"""One backend venue capability matrix, read from the engine's own venue registries.

``application.venue_capabilities`` composes one plain record per venue from
the registries the engine already keeps. It reads them and never edits them:

==========================  ====================================================
record field                registry it reads
==========================  ====================================================
``paper``                   ``secrets.VENUES``
``live.qualified``          ``distribution_venues.QUALIFIED_LIVE_VENUES``
``live.paper_only``         ``distribution_venues.PAPER_ONLY_VENUES``
``public_data.scheduled``   ``data.scheduled_venues.SCHEDULED_FETCH_VENUES``
``public_data.host``        ``data.scheduled_venues.PUBLIC_CANDLE_HOSTS``
``research.batch``          ``application.research_batch.BATCH_VENUES``
``research.load_candles``   ``agent.tools_research.LOAD_VENUES``
``keys.web_onboarding``     ``api.app.KEYS_VENUES``
``preflight.supported``     ``live_preflight.SUPPORTED_PREFLIGHT_VENUES``
``preflight.web_live_arm``  ``live_preflight.WEB_LIVE_ARM_PREFLIGHT_VENUES``
``stop``                    ``domain.capabilities`` stop capability and mechanism
==========================  ====================================================

``region`` reads "global endpoint only" for every venue. ``GET
/api/v1/venues/capabilities`` serves the matrix behind the session gate, and
refuses every request ``GET /api/v1/paper/status`` refuses, with the same
answer. Serving it reads no key, keyring, key variable, home file or network,
even on the first call, which imports the research tools.

Every field is read when the matrix is built, so a registry that gains,
loses or changes a venue changes the matrix with it: the tests check each
field against its registry, then change each registry and check that the
matrix follows. The workstation's build copies of the venue lists, which its
screens use until they read the matrix, are pinned to the same registries.

Fake keyring and an isolated home. Nothing here reaches the network, stores
a key the route could read, or arms anything.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pytest

from krellbot import secrets as kb_secrets
from krellbot.agent import tools_research
from krellbot.api.app import KEYS_VENUES
from krellbot.application import distribution_venues, live_preflight, research_batch, venue_capabilities
from krellbot.data import scheduled_venues
from krellbot.domain import capabilities as domain_capabilities
from tests.test_ns06_api import TEST_PORT, _build_app, _do_bootstrap, asgi_call

pytestmark = pytest.mark.usefixtures("fresh_keyring")

ROUTE = "/api/v1/venues/capabilities"
# A neighbouring session-gated read (``_gate_get``) that the route must refuse exactly like.
PAPER_STATUS = "/api/v1/paper/status"
REPO = Path(__file__).resolve().parents[1]
QUALIFIED_LIVE_TS = REPO / "frontend" / "src" / "markets" / "qualifiedLiveVenues.ts"
MARKET_AVAILABILITY_TS = REPO / "frontend" / "src" / "features" / "paper" / "marketAvailability.ts"
EXAMPLE = "examplex"

# Every record carries at least these fields; later tasks may add more.
ROW_KEYS = {"venue", "region", "paper", "live", "public_data", "research", "keys", "preflight", "stop"}
GROUP_KEYS = {
    "live": {"qualified", "paper_only"},
    "public_data": {"scheduled", "host"},
    "research": {"batch", "load_candles"},
    "keys": {"web_onboarding"},
    "preflight": {"supported", "web_live_arm"},
    "stop": {"capability", "mechanism", "qualification", "limit_buffer_bps", "expiry_seconds"},
}


def _build(keys_venues=KEYS_VENUES) -> dict:
    return venue_capabilities.build_venue_capability_matrix(keys_venues=keys_venues)


def _rows(matrix: dict) -> dict[str, dict]:
    return {row["venue"]: row for row in matrix["venues"]}


def _registry_venues() -> set[str]:
    return (
        set(kb_secrets.VENUES)
        | set(distribution_venues.QUALIFIED_LIVE_VENUES)
        | set(distribution_venues.PAPER_ONLY_VENUES)
        | set(scheduled_venues.SCHEDULED_FETCH_VENUES)
        | set(research_batch.BATCH_VENUES)
        | set(tools_research.LOAD_VENUES)
        | set(KEYS_VENUES)
        | set(live_preflight.SUPPORTED_PREFLIGHT_VENUES)
        | set(live_preflight.WEB_LIVE_ARM_PREFLIGHT_VENUES)
        | {entry.venue for entry in domain_capabilities.protective_stop_mechanisms()}
    ) - {domain_capabilities.PAPER}


def _where(matrix: dict, group: str | None, field: str) -> set[str]:
    rows = matrix["venues"]
    if group is None:
        return {row["venue"] for row in rows if row[field] is True}
    return {row["venue"] for row in rows if row[group][field] is True}


# ---- the matrix agrees with every registry it reads ----------------------------


def test_one_row_per_venue_any_registry_names_and_no_other() -> None:
    matrix = _build()
    venues = [row["venue"] for row in matrix["venues"]]

    assert matrix["schema_version"] == "1"
    assert venues == sorted(venues), "rows are sorted by venue id"
    assert len(venues) == len(set(venues)), "one row per venue"
    assert set(venues) == _registry_venues()
    # The paper simulator is not a venue, even though the stop tables name it.
    assert domain_capabilities.PAPER not in venues


def test_each_field_is_membership_in_the_registry_it_reads() -> None:
    matrix = _build()

    assert _where(matrix, None, "paper") == set(kb_secrets.VENUES)
    assert _where(matrix, "live", "qualified") == set(distribution_venues.QUALIFIED_LIVE_VENUES)
    assert _where(matrix, "live", "paper_only") == set(distribution_venues.PAPER_ONLY_VENUES)
    assert _where(matrix, "public_data", "scheduled") == set(scheduled_venues.SCHEDULED_FETCH_VENUES)
    assert _where(matrix, "research", "batch") == set(research_batch.BATCH_VENUES)
    assert _where(matrix, "research", "load_candles") == set(tools_research.LOAD_VENUES)
    assert _where(matrix, "keys", "web_onboarding") == set(KEYS_VENUES)
    assert _where(matrix, "preflight", "supported") == set(live_preflight.SUPPORTED_PREFLIGHT_VENUES)
    assert _where(matrix, "preflight", "web_live_arm") == set(live_preflight.WEB_LIVE_ARM_PREFLIGHT_VENUES)

    for venue, row in _rows(matrix).items():
        assert row["public_data"]["host"] == scheduled_venues.PUBLIC_CANDLE_HOSTS.get(venue), venue
        mechanism = domain_capabilities.protective_stop_mechanism(venue).to_dict()
        del mechanism["venue"]
        stop = {key: row["stop"][key] for key in GROUP_KEYS["stop"]}
        assert stop == {"capability": domain_capabilities.stop_capability(venue), **mechanism}, venue


def test_region_reads_global_endpoint_only_for_every_venue() -> None:
    assert {row["region"] for row in _build()["venues"]} == {"global endpoint only"}


def test_mexc_reads_as_scheduled_public_data_and_paper_only() -> None:
    mexc = _rows(_build())["mexc"]

    assert mexc["paper"] is True
    assert mexc["public_data"] == {"scheduled": True, "host": "api.mexc.com"}
    assert mexc["live"] == {"qualified": False, "paper_only": True}


def test_no_venue_is_promoted_by_the_matrix() -> None:
    rows = _rows(_build())

    assert {v for v, row in rows.items() if row["live"]["qualified"]} == {"kraken", "coinbase"}
    assert {row["stop"]["qualification"] for row in rows.values()} == {"unqualified"}
    # No live venue claims an exchange-side stop the engine has not proven.
    assert {row["stop"]["capability"] for row in rows.values()} == {"unsupported"}


def test_every_record_carries_the_documented_fields_as_plain_json() -> None:
    matrix = _build()

    assert {"schema_version", "venues"} <= set(matrix)
    for row in matrix["venues"]:
        assert ROW_KEYS <= set(row), row["venue"]
        assert isinstance(row["venue"], str) and isinstance(row["region"], str), row["venue"]
        assert isinstance(row["paper"], bool), row["venue"]
        for group, keys in GROUP_KEYS.items():
            assert keys <= set(row[group]), (row["venue"], group)
        for group in ("live", "research", "keys", "preflight"):
            assert all(isinstance(row[group][key], bool) for key in GROUP_KEYS[group]), (row["venue"], group)
        assert isinstance(row["public_data"]["scheduled"], bool), row["venue"]
        assert row["public_data"]["host"] is None or isinstance(row["public_data"]["host"], str), row["venue"]
        for key in ("capability", "mechanism", "qualification"):
            assert isinstance(row["stop"][key], str), (row["venue"], key)
        for key in ("limit_buffer_bps", "expiry_seconds"):
            value = row["stop"][key]
            assert value is None or (type(value) is int and value >= 0), (row["venue"], key)
    # Plain JSON, the same twice.
    assert json.loads(json.dumps(matrix)) == matrix == _build()


# ---- the matrix follows a registry that changes --------------------------------

Patch = Callable[[pytest.MonkeyPatch], None]
Check = Callable[[dict[str, dict]], None]


def _set(module, name: str, value) -> Patch:
    return lambda mp: mp.setattr(module, name, value)


def _scheduled_without_mexc(mp: pytest.MonkeyPatch) -> None:
    mp.setattr(
        scheduled_venues,
        "SCHEDULED_FETCH_VENUES",
        tuple(v for v in scheduled_venues.SCHEDULED_FETCH_VENUES if v != "mexc"),
    )
    mp.setattr(
        scheduled_venues,
        "PUBLIC_CANDLE_HOSTS",
        {v: h for v, h in scheduled_venues.PUBLIC_CANDLE_HOSTS.items() if v != "mexc"},
    )


def _scheduled_with_example(mp: pytest.MonkeyPatch) -> None:
    mp.setattr(scheduled_venues, "SCHEDULED_FETCH_VENUES", (*scheduled_venues.SCHEDULED_FETCH_VENUES, EXAMPLE))
    mp.setattr(
        scheduled_venues, "PUBLIC_CANDLE_HOSTS", {**scheduled_venues.PUBLIC_CANDLE_HOSTS, EXAMPLE: "candles.example"}
    )


def _mexc_host_changes(mp: pytest.MonkeyPatch) -> None:
    mp.setattr(
        scheduled_venues, "PUBLIC_CANDLE_HOSTS", {**scheduled_venues.PUBLIC_CANDLE_HOSTS, "mexc": "candles.example"}
    )


def _kraken_stop_native(mp: pytest.MonkeyPatch) -> None:
    original = domain_capabilities.stop_capability
    mp.setattr(domain_capabilities, "stop_capability", lambda venue: "native" if venue == "kraken" else original(venue))


def _example_stop_mechanism(mp: pytest.MonkeyPatch) -> None:
    entry = domain_capabilities.ProtectiveStopMechanism(
        EXAMPLE, domain_capabilities.MECHANISM_TRIGGER_ORDER, expiry_seconds=60
    )
    original_one = domain_capabilities.protective_stop_mechanism
    original_all = domain_capabilities.protective_stop_mechanisms
    mp.setattr(domain_capabilities, "protective_stop_mechanism", lambda v: entry if v == EXAMPLE else original_one(v))
    mp.setattr(domain_capabilities, "protective_stop_mechanisms", lambda: (*original_all(), entry))


FOLLOWS: list = [
    pytest.param(
        _set(kb_secrets, "VENUES", kb_secrets.VENUES | {EXAMPLE}),
        lambda rows: rows[EXAMPLE]["paper"] is True,
        id="paper-gains",
    ),
    pytest.param(
        _set(kb_secrets, "VENUES", kb_secrets.VENUES - {"mexc"}),
        lambda rows: rows["mexc"]["paper"] is False,
        id="paper-loses",
    ),
    pytest.param(
        _set(distribution_venues, "QUALIFIED_LIVE_VENUES", frozenset({"kraken"})),
        lambda rows: rows["coinbase"]["live"]["qualified"] is False and rows["kraken"]["live"]["qualified"] is True,
        id="live-qualified-loses",
    ),
    pytest.param(
        _set(distribution_venues, "QUALIFIED_LIVE_VENUES", frozenset({"kraken", "coinbase", EXAMPLE})),
        lambda rows: rows[EXAMPLE]["live"]["qualified"] is True,
        id="live-qualified-gains",
    ),
    pytest.param(
        _set(distribution_venues, "PAPER_ONLY_VENUES", distribution_venues.PAPER_ONLY_VENUES - {"mexc"}),
        lambda rows: rows["mexc"]["live"]["paper_only"] is False,
        id="paper-only-loses",
    ),
    pytest.param(
        _scheduled_without_mexc,
        lambda rows: rows["mexc"]["public_data"] == {"scheduled": False, "host": None},
        id="scheduled-loses",
    ),
    pytest.param(
        _scheduled_with_example,
        lambda rows: rows[EXAMPLE]["public_data"] == {"scheduled": True, "host": "candles.example"},
        id="scheduled-gains",
    ),
    pytest.param(
        _mexc_host_changes,
        lambda rows: rows["mexc"]["public_data"]["host"] == "candles.example",
        id="scheduled-host-changes",
    ),
    pytest.param(
        _set(research_batch, "BATCH_VENUES", ("kraken",)),
        lambda rows: rows["coinbase"]["research"]["batch"] is False,
        id="research-batch-loses",
    ),
    pytest.param(
        _set(tools_research, "LOAD_VENUES", (*tools_research.LOAD_VENUES, EXAMPLE)),
        lambda rows: rows[EXAMPLE]["research"]["load_candles"] is True,
        id="research-load-gains",
    ),
    pytest.param(
        _set(live_preflight, "SUPPORTED_PREFLIGHT_VENUES", frozenset({"kraken"})),
        lambda rows: rows["coinbase"]["preflight"]["supported"] is False,
        id="preflight-loses",
    ),
    pytest.param(
        _set(live_preflight, "WEB_LIVE_ARM_PREFLIGHT_VENUES", frozenset({"kraken", EXAMPLE})),
        lambda rows: (
            rows[EXAMPLE]["preflight"]["web_live_arm"] is True and not rows["coinbase"]["preflight"]["web_live_arm"]
        ),
        id="preflight-live-arm-changes",
    ),
    pytest.param(
        _kraken_stop_native,
        lambda rows: rows["kraken"]["stop"]["capability"] == "native",
        id="stop-capability-changes",
    ),
    pytest.param(
        _example_stop_mechanism,
        lambda rows: (
            rows[EXAMPLE]["stop"]["mechanism"] == "trigger_order" and rows[EXAMPLE]["stop"]["expiry_seconds"] == 60
        ),
        id="stop-mechanism-gains",
    ),
]


@pytest.mark.parametrize(("patch", "check"), FOLLOWS)
def test_matrix_follows_a_registry_that_gains_loses_or_changes_a_venue(
    monkeypatch: pytest.MonkeyPatch, patch: Patch, check: Check
) -> None:
    patch(monkeypatch)
    matrix = _build()

    assert check(_rows(matrix))
    assert {row["venue"] for row in matrix["venues"]} == _registry_venues()


def test_matrix_follows_the_key_onboarding_venues_it_is_given() -> None:
    assert _where(_build(frozenset({"kraken"})), "keys", "web_onboarding") == {"kraken"}
    assert _rows(_build(frozenset({"kraken", EXAMPLE})))[EXAMPLE]["keys"] == {"web_onboarding": True}


# ---- the route -----------------------------------------------------------------

LOOPBACK_HOST = ("Host", f"127.0.0.1:{TEST_PORT}")
LOOPBACK_ORIGIN = ("Origin", f"http://127.0.0.1:{TEST_PORT}")


def _start_session(app) -> tuple[str, str]:
    """Redeem the bootstrap token: ``(session cookie value, CSRF token)``."""

    _decoded, csrf = _do_bootstrap(app, token="boot-test-token")
    return next(iter(app.state.krellbot.sessions)), csrf


def _session(app) -> str:
    return _start_session(app)[0]


def _cookie(session: str) -> tuple[str, str]:
    return ("Cookie", f"krellbot_session={session}")


def _get(app, headers: list[tuple[str, str]], path: str = ROUTE):
    status, hdrs, raw, cookies = asgi_call(app, method="GET", path=path, headers=headers)
    return status, hdrs, raw, cookies


def _authed(session: str) -> list[tuple[str, str]]:
    return [LOOPBACK_HOST, _cookie(session)]


def test_route_serves_the_matrix_to_a_session(home: Path) -> None:
    app = _build_app(home)
    status, headers, raw, cookies = _get(app, _authed(_session(app)))

    assert status == 200, raw
    assert json.loads(raw) == _build()
    assert [v for k, v in headers if k.lower() == "cache-control"] == ["no-store"]
    assert cookies == []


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
    app = _build_app(home)
    session = _session(app)
    if case == "a session that has ended":
        app.state.krellbot.sessions.pop(session)
        headers = [LOOPBACK_HOST, LOOPBACK_ORIGIN, _cookie(session)]
    else:
        headers = REFUSED[case](session)

    status, _h, raw, cookies = _get(app, headers)
    reference_status, _rh, reference_raw, _rc = _get(app, headers, PAPER_STATUS)

    assert status == 403, raw
    # The same refusal, word for word: nothing of the matrix, and no new wording to tell the routes apart.
    assert (status, raw) == (reference_status, reference_raw)
    assert set(json.loads(raw)) == {"detail"}
    assert cookies == []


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
def test_route_serves_a_session_wherever_paper_status_does(home: Path, case: str) -> None:
    app = _build_app(home)
    headers = ANSWERED[case](_session(app))

    status, _h, raw, _c = _get(app, headers)

    assert _get(app, headers, PAPER_STATUS)[0] == 200
    assert status == 200, raw
    assert json.loads(raw) == _build()


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_route_takes_no_state_change_even_with_csrf(home: Path, method: str) -> None:
    app = _build_app(home)
    session, csrf = _start_session(app)
    headers = [LOOPBACK_HOST, LOOPBACK_ORIGIN, _cookie(session), ("X-Krellbot-CSRF", csrf)]

    status, response_headers, raw, cookies = asgi_call(app, method=method, path=ROUTE, headers=headers)

    assert (status, json.loads(raw)) == (405, {"detail": "Method Not Allowed"}), raw
    assert [v for k, v in response_headers if k.lower() == "allow"] == ["GET"]
    assert cookies == []


def test_route_answers_a_tailnet_request_as_paper_status_does(tmp_path: Path) -> None:
    from tests.test_tailnet_session_read_only_scope import ORIGIN, TAILNET_HOST, USER, _http, _serve, _tailnet_session

    def both(server, headers: dict[str, str]) -> tuple[tuple[int, bytes], tuple[int, bytes]]:
        route = _http(server, "GET", ROUTE, headers)
        reference = _http(server, "GET", PAPER_STATUS, headers)
        return (route[0], route[2]), (reference[0], reference[2])

    with _serve(tmp_path, tmp_path / "home", tailnet=True) as server:
        # Without the owner's Tailscale login, and with it but no session.
        route, reference = both(server, {"Host": TAILNET_HOST, "Origin": ORIGIN})
        assert route[0] == 403 and route == reference
        route, reference = both(server, {"Host": TAILNET_HOST, "Tailscale-User-Login": USER})
        assert route[0] == 401 and route == reference

        remote = _tailnet_session(server)
        route, reference = both(server, {**remote.headers, "Origin": "https://evil.example"})
        assert route[0] == 403 and route == reference
        # A read-only tailnet session reads the matrix, as it reads paper status.
        status, _headers, body = remote.get(ROUTE)
        assert status == 200, body
        assert json.loads(body) == _build()
        assert remote.get(PAPER_STATUS)[0] == 200


# The route, run once in a fresh interpreter, so its first call (which imports
# the research tools) is observed too. The keyring holds a canary key and every
# venue's key variables hold canaries. While the request runs, any use of the
# keyring or ``secrets``, any read of a key or home variable, any home lookup or
# file under the home, any write, any lookup or connection off loopback and any
# process start is recorded; keyring use is also refused.
_READ_ONLY_PROBE = r"""
import asyncio, json, os, pathlib, sys

homes = {os.path.normcase(os.path.abspath(sys.argv[1])), os.path.normcase(os.path.realpath(sys.argv[1]))}
records ={k: [] for k in ("keyring", "secrets", "environment", "home", "writes", "network", "processes")}
recording = False
FILE_EVENTS = ("os.listdir", "os.scandir", "os.mkdir", "os.rename", "os.remove", "os.rmdir", "os.chmod", "os.chown",
               "os.utime", "os.truncate", "os.link", "os.symlink", "shutil.", "glob.glob", "sqlite3.connect")
READ_EVENTS = ("os.listdir", "os.scandir", "glob.glob")
NETWORK_EVENTS = ("socket.connect", "socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyaddr",
                  "socket.sendto", "socket.sendmsg", "http.client.connect", "urllib.Request", "ftplib.", "smtplib.",
                  "poplib.", "imaplib.", "nntplib.", "webbrowser.open")
HOST_EVENTS = ("socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyaddr")
PROCESS_EVENTS = ("subprocess.Popen", "os.system", "os.exec", "os.posix_spawn", "os.spawn", "os.startfile", "os.fork",
                  "os.forkpty", "pty.spawn")
LOOPBACK = {"127.0.0.1", "::1", "localhost", None}
WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_TRUNC


def under_home(value):
    # abspath, not realpath: realpath would stat, and stat is watched below.
    try:
        full = os.path.normcase(os.path.abspath(os.fsdecode(value)))
    except (TypeError, ValueError):
        return False
    return any(full == home or full.startswith(home + os.sep) for home in homes)


def audit(event, args):
    if not recording:
        return
    if event == "open":
        path, mode, flags = (list(args) + [None, None, None])[:3]
        if (isinstance(mode, str) and any(c in mode for c in "wax+")) or (
            mode is None and isinstance(flags, int) and flags & WRITE_FLAGS
        ):
            records["writes"].append(repr(path))
        elif under_home(path):
            records["home"].append(repr(path))
    elif event.startswith(FILE_EVENTS):
        if any(under_home(a) for a in args if isinstance(a, (str, bytes, os.PathLike))):
            records["home"].append(event)
        if not event.startswith(READ_EVENTS):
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
_path_home, _expanduser = pathlib.Path.home.__func__, os.path.expanduser


def path_home(cls):
    if recording:
        records["home"].append("Path.home")
    return _path_home(cls)


def expanduser(path):
    if recording:
        records["home"].append("expanduser")
    return _expanduser(path)


pathlib.Path.home, os.path.expanduser = classmethod(path_home), expanduser


def watch_path(module, name):
    # A look at a home path (stat, exists, is_file) has no audit event of its own.
    original = getattr(module, name)

    def wrapper(path, *args, **kwargs):
        if recording and isinstance(path, (str, bytes, os.PathLike)) and under_home(path):
            records["home"].append(f"{name} {path!r}")
        return original(path, *args, **kwargs)

    setattr(module, name, wrapper)


for name in ("stat", "lstat", "access"):
    watch_path(os, name)
for name in ("exists", "lexists", "isfile", "isdir", "islink", "getsize", "getmtime"):
    watch_path(os.path, name)

import keyring
from keyring.backend import KeyringBackend


class CanaryKeyring(KeyringBackend):
    priority = 1

    def __init__(self):
        self.values = {}

    def trip(self, what):
        if recording:
            records["keyring"].append(what)
            raise RuntimeError("the venue capability read used the keyring")

    def get_password(self, service, username):
        self.trip(f"get_password {service}")
        return self.values.get((service, username))

    def set_password(self, service, username, password):
        self.trip(f"set_password {service}")
        self.values[(service, username)] = password

    def delete_password(self, service, username):
        self.trip(f"delete_password {service}")
        self.values.pop((service, username), None)

    def get_credential(self, service, username):
        self.trip(f"get_credential {service}")
        return super().get_credential(service, username)


keyring.set_keyring(CanaryKeyring())
_get_keyring = keyring.get_keyring


def get_keyring():
    if recording:
        records["keyring"].append("get_keyring")
    return _get_keyring()


keyring.get_keyring = get_keyring

from krellbot import paths as kb_paths
from krellbot import secrets as kb_secrets

kb_secrets.store("kraken", "CANARYKEYRINGKEY", "CANARYKEYRINGSECRET")
for venue in sorted(kb_secrets.CREDENTIAL_VENUES):
    os.environ[f"KRELLBOT_{venue.upper()}_KEY"] = "CANARYENVKEY"
    os.environ[f"KRELLBOT_{venue.upper()}_SECRET"] = "CANARYENVSECRET"


def watch(module, name, group):
    original = getattr(module, name)

    def wrapper(*args, **kwargs):
        if recording:
            records[group].append(f"{module.__name__}.{name}")
        return original(*args, **kwargs)

    setattr(module, name, wrapper)


for name in ("get", "store", "migrate_legacy", "_read_keyfile_lines", "_check_file_mode"):
    watch(kb_secrets, name, "secrets")
for name in ("home", "ensure_layout", "atomic_write"):
    watch(kb_paths, name, "home")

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
before = set(sys.modules)
recording = True
try:
    answer = call("GET", "/api/v1/venues/capabilities", [host, ("Cookie", cookie)])
finally:
    recording = False
report = {"status": answer["status"], "body": answer["body"].decode("utf-8"), "records": records}
print(json.dumps({**report, "imported_by_the_call": sorted(set(sys.modules) - before)}))
"""

# Environment variables that hold key material or locate the home.
_KEY_OR_HOME_VARIABLE = re.compile(r"KEY|SECRET|TOKEN|PASS|CREDENTIAL|HOME|PROFILE|APPDATA|XDG_", re.IGNORECASE)


def test_route_reads_no_key_keyring_key_variable_home_or_network_even_on_its_first_call(tmp_path: Path) -> None:
    home = tmp_path / "home"
    home.mkdir()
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
        [sys.executable, "-c", _READ_ONLY_PROBE, str(home)],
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
        name for name in records["environment"] if name == "<every variable>" or _KEY_OR_HOME_VARIABLE.search(name)
    ]
    assert records == {key: [] for key in records}, report
    assert report["status"] == 200, report
    assert "CANARY" not in report["body"]
    assert json.loads(report["body"]) == _build()


# The keys routes, each with the venue in its path.
KEYS_ROUTES = [
    ("GET", "/api/v1/keys/{venue}"),
    ("POST", "/api/v1/keys/{venue}"),
    ("DELETE", "/api/v1/keys/{venue}"),
    ("POST", "/api/v1/keys/{venue}/export"),
]


def test_keys_field_names_exactly_the_venues_the_keys_routes_accept(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from krellbot import keys_onboarding

    # The read answers without the keyring or a venue; the fake keyring holds nothing either way.
    def status_without_keyring(venue: str, **_kwargs) -> SimpleNamespace:
        return SimpleNamespace(
            venue=venue,
            present=False,
            corrupt=False,
            message="no key stored",
            backend_label=None,
            balances=None,
            balances_available=False,
        )

    monkeypatch.setattr(keys_onboarding, "connection_status", status_without_keyring)
    app = _build_app(home)
    session, csrf = _start_session(app)
    headers = [
        LOOPBACK_HOST,
        LOOPBACK_ORIGIN,
        _cookie(session),
        ("X-Krellbot-CSRF", csrf),
        ("Content-Type", "application/json"),
    ]
    rows = _rows(_build())
    onboarding = {venue for venue, row in rows.items() if row["keys"]["web_onboarding"]}

    assert onboarding == set(KEYS_VENUES)
    for venue in rows:
        if venue in onboarding:
            # Only the read: the other keys routes would store, remove or export a key.
            status, _h, raw, _c = _get(app, headers, f"/api/v1/keys/{venue}")
            assert status == 200, (venue, raw)
            continue
        for method, template in KEYS_ROUTES:
            path = template.format(venue=venue)
            status, _h, raw, _c = asgi_call(app, method=method, path=path, body=b"{}", headers=headers)
            assert (status, json.loads(raw)) == (404, {"detail": "not found"}), (method, path, raw)


# ---- the workstation's build copies hold only what the engine lists ------------


def _ts_block(path: Path, declaration: str, opener: str, closer: str) -> str:
    text = path.read_text(encoding="utf-8")
    start = text.index(declaration) + len(declaration)
    open_at = text.index(opener, start)
    return text[open_at : text.index(closer, open_at)]


def test_workstation_live_list_is_the_engines_qualified_list() -> None:
    block = _ts_block(QUALIFIED_LIVE_TS, "export const QUALIFIED_LIVE_VENUES", "[", "]")
    build_copy = re.findall(r'"([a-z0-9]+)"', block)

    assert len(build_copy) == len(set(build_copy))
    assert set(build_copy) == set(distribution_venues.QUALIFIED_LIVE_VENUES)
    assert set(build_copy) == _where(_build(), "live", "qualified")


def test_workstation_paper_lists_are_the_engines_paper_and_scheduled_venues() -> None:
    pairs_block = _ts_block(MARKET_AVAILABILITY_TS, "const VERIFIED_PAIRS", "= {", "};")
    paper_copy = re.findall(r"\b([a-z0-9]+):\s*\[", pairs_block)
    scheduled_block = _ts_block(MARKET_AVAILABILITY_TS, "const BUILD_SCHEDULED_VENUES", "= [", "];")
    scheduled_copy = re.findall(r'"([a-z0-9]+)"', scheduled_block)
    matrix = _build()

    assert len(paper_copy) == len(set(paper_copy))
    assert set(paper_copy) == set(kb_secrets.VENUES) == _where(matrix, None, "paper")
    assert scheduled_copy == list(scheduled_venues.SCHEDULED_FETCH_VENUES)
    assert set(scheduled_copy) == _where(matrix, "public_data", "scheduled")
    assert "mexc" in scheduled_copy
