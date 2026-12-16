"""The saved revision an armed record runs, read on its own route.

``GET /api/v1/strategies/running-revision?venue=<venue>&pair=<pair>`` answers
for the one armed record on that venue and pair: the saved library revision
whose exact bytes it runs (``StrategyDraftService.running_revision_id``), or
``revision_id: null`` with ``reason: "not a saved revision"``. The strategy
comparison diffs a draft against that revision.

- Same session gate as the other read routes (``_gate_get``), with the
  app's loopback Host check: no session, an invented or revoked one, a
  foreign Origin or a foreign Host is refused before anything is read, as
  ``GET /api/v1/paper/fleet`` refuses it before it reads ``config.json`` or
  an armed file. Through Tailscale Serve a read-only tailnet session reads
  it, and a request without that session is refused as
  ``/api/v1/paper/fleet`` is.
- It answers only for the record named: exactly that venue and pair, each
  sent once. Another spelling names no record.
- Read-only: nothing under the home changes, whatever the home holds: no
  armed record, a record armed from a file that is not a saved revision, a
  draft store that cannot be read, or a damaged ``config.json``.
- Every failure is a chosen answer with a fixed message: a damaged
  ``config.json`` is 500 ``armed_records_unreadable``, an armed path no file
  can have is ``revision_id: null``. No exception text, no unchosen 500.
- The answer names only what the workstation already shows (venue, pair,
  mode, pack id, a library revision id). No pack path, hash, cash, cap or
  stop.
- ``GET /api/v1/paper/fleet`` names the same revision for the record as this
  route, case by case, and as it did before it shared ``running_revision_id``,
  apart from the files below that are not a regular file within the bound.
- ``GET /api/v1/paper/armed`` keeps its closed row shape.
- The armed file and the stored revision are read only when each is a
  regular file of at most ``MAX_REVISION_BYTES`` (1 MiB, the bound the agent
  reads an armed pack with), checked before it is opened and again once it
  is open: a named pipe, a device or a directory is never opened, read or
  waited on, even when it replaces the file after its check; a larger file,
  or one that grows past the bound, is never read whole; every descriptor is
  closed. Each of these, and a file that fails to close, is "not a saved
  revision". The armed path is read as ``Path(pack_path)``, as the tick and
  the agent read it, so a trailing ``/`` or ``/.`` names the same file. A
  hash that is not a lowercase sha256 reads no file. Both routes read
  ``config.json`` and those files in a worker thread, so a slow read never
  holds the event loop.
"""

from __future__ import annotations

import asyncio
import errno
import hashlib
import json
import os
import socket
import stat
import threading
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlencode

import pytest
from fakes.live_grant import write_grant

from krellbot import config as kb_config
from krellbot import secrets
from krellbot.agent.core import MAX_PACK_BYTES
from krellbot.application import live_gate
from krellbot.application import strategy as strategy_app
from krellbot.application.strategy import NOT_A_SAVED_REVISION, RevisionNotFound, StrategyDraftService
from krellbot.venues.coinbase import CoinbaseVenue
from krellbot.venues.kraken import KrakenVenue
from krellbot.venues.paper import PaperVenue
from tests import test_tailnet_session_read_only_scope as tailnet_scope
from tests.test_fleet_armed_list import (
    _arm,
    _bootstrap_session_cookie,
    _get_fleet,
    _read_json,
    _session_headers,
)
from tests.test_ns06_api import TEST_PORT, _ascii_headers, _build_app, asgi_call

VENUE = "kraken"
PAIR = "SUIUSD"
ROUTE = "/api/v1/strategies/running-revision"
ANSWER_KEYS = {"schema_version", "venue", "pair", "mode", "pack_id", "revision_id", "reason"}
# Fake credentials in the shape the Kraken key check accepts; never sent anywhere.
FAKE_KEY = "FAKE_KEY_FOR_KRAKEN_TESTS"
FAKE_SECRET = "kQH5HW/8p1uGOVjbgWA7FunAmGO8lsSUXNsu3eow76sz84Q18fWxnyRzBHCd3pd5nE9qa99HAZtuZuj6F1huXg=="


def _pack(*, pack_id: str = "trend-follow", sma_len: int = 20, pair: str = PAIR) -> dict:
    return {
        "schema_version": 1,
        "id": pack_id,
        "version": "1.0.0",
        "label": "Trend follow",
        "author": "krellbot running revision tests",
        "timeframe": "1h",
        "indicators": {"sma": {"fn": "sma", "src": "close", "len": sma_len}},
        "entry": ["close", ">", "sma"],
        "exit": ["close", "<", "sma"],
        "risk": {"max_account_pct": 25, "stop": {"type": "pct", "pct": 5}},
        "markets": [{"venue": VENUE, "pair": pair}],
    }


def _saved_revision(home: Path, pack: dict) -> str:
    service = StrategyDraftService(home=home)
    revision_id = service.create(pack)["revision_id"]
    service.validate(revision_id)
    return revision_id


def _arm_revision(home: Path, revision_id: str) -> None:
    path, _pack_body = StrategyDraftService(home=home).pack_for_arm(revision_id)
    _arm(home, path, venue=VENUE, pair=PAIR)


def _arm_file(home: Path, pack: dict, name: str = "by-path.json") -> Path:
    path = home / "packs" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(pack), encoding="utf-8")
    _arm(home, path, venue=VENUE, pair=PAIR)
    return path


def _session(home: Path):
    token = f"boot-running-revision-{home.name}"
    app = _build_app(home, bootstrap_token=token)
    return app, _bootstrap_session_cookie(app, token)


def _get(app, query: dict | None, headers: list[tuple[str, str]]) -> tuple[int, list[tuple[str, str]], bytes]:
    path = ROUTE if query is None else f"{ROUTE}?{urlencode(query)}"
    status, out_headers, body, _cookies = asgi_call(
        app,
        method="GET",
        path=path,
        headers=[("Host", f"127.0.0.1:{TEST_PORT}"), *headers],
    )
    return status, out_headers, body


def _ask(home: Path, venue: str = VENUE, pair: str = PAIR) -> tuple[int, dict]:
    app, session = _session(home)
    status, _headers, body = _get(app, {"venue": venue, "pair": pair}, _session_headers(session))
    return status, _read_json(body)


def _tree(home: Path) -> dict[str, tuple[str, bytes | None]]:
    """Every path under ``home`` with its kind and bytes (files) — what a write would change."""

    found: dict[str, tuple[str, bytes | None]] = {}
    for root, dirs, files in os.walk(home):
        for name in dirs:
            path = Path(root) / name
            found[str(path.relative_to(home))] = ("dir", None)
        for name in files:
            path = Path(root) / name
            if stat.S_ISFIFO(path.lstat().st_mode):
                # Reading a named pipe would wait for a writer; that it is still there is what counts.
                found[str(path.relative_to(home))] = ("fifo", None)
                continue
            found[str(path.relative_to(home))] = ("file", path.read_bytes())
    return found


def _ask_writes_nothing(home: Path) -> tuple[int, dict]:
    app, session = _session(home)
    before = _tree(home)
    status, _headers, body = _get(app, {"venue": VENUE, "pair": PAIR}, _session_headers(session))
    assert _tree(home) == before, "the read changed something under the home"
    return status, _read_json(body)


# ---- the answer -------------------------------------------------------------


def test_a_record_armed_from_a_saved_revision_names_it(home: Path) -> None:
    revision_id = _saved_revision(home, _pack())
    _arm_revision(home, revision_id)

    status, body = _ask(home)

    assert status == 200, body
    assert body == {
        "schema_version": "1",
        "venue": VENUE,
        "pair": PAIR,
        "mode": "paper",
        "pack_id": "trend-follow",
        "revision_id": revision_id,
        "reason": None,
    }


def test_a_record_armed_from_a_file_that_is_not_a_saved_revision_is_null_with_the_reason(home: Path) -> None:
    _saved_revision(home, _pack(sma_len=20))
    _arm_file(home, _pack(sma_len=50))

    status, body = _ask_writes_nothing(home)

    assert status == 200, body
    assert (body["pack_id"], body["revision_id"], body["reason"]) == ("trend-follow", None, NOT_A_SAVED_REVISION)
    assert NOT_A_SAVED_REVISION == "not a saved revision"


def test_the_same_bytes_armed_from_a_copy_are_that_revision(home: Path) -> None:
    service = StrategyDraftService(home=home)
    revision_id = _saved_revision(home, _pack())
    copy = home / "packs" / "copied.json"
    copy.parent.mkdir(parents=True, exist_ok=True)
    copy.write_bytes(service.canonical_bytes(revision_id))
    _arm(home, copy, venue=VENUE, pair=PAIR)

    status, body = _ask(home)

    assert (status, body["revision_id"], body["reason"]) == (200, revision_id, None), body


def test_an_armed_file_changed_after_arming_is_not_a_saved_revision(home: Path) -> None:
    revision_id = _saved_revision(home, _pack())
    path, _pack_body = StrategyDraftService(home=home).pack_for_arm(revision_id)
    _arm(home, path, venue=VENUE, pair=PAIR)
    path.write_text(json.dumps(_pack(sma_len=50)), encoding="utf-8")

    status, body = _ask_writes_nothing(home)

    assert (status, body["revision_id"], body["reason"]) == (200, None, NOT_A_SAVED_REVISION), body


def test_an_unreadable_draft_store_is_not_a_saved_revision_and_is_left_as_it_is(home: Path) -> None:
    service = StrategyDraftService(home=home)
    revision_id = _saved_revision(home, _pack())
    copy = home / "packs" / "copied.json"
    copy.parent.mkdir(parents=True, exist_ok=True)
    copy.write_bytes(service.canonical_bytes(revision_id))
    _arm(home, copy, venue=VENUE, pair=PAIR)
    # The draft store is a file where its directory should be: nothing can be listed in it.
    (home / "drafts").rename(home / "drafts-moved")
    (home / "drafts").write_text("not a directory", encoding="utf-8")

    status, body = _ask_writes_nothing(home)

    assert (status, body["revision_id"], body["reason"]) == (200, None, NOT_A_SAVED_REVISION), body
    assert (home / "drafts").read_text(encoding="utf-8") == "not a directory"


def test_a_live_record_is_named_with_its_mode(home: Path) -> None:
    service = StrategyDraftService(home=home)
    revision_id = _saved_revision(home, _pack())
    path = service.revision_path(revision_id)
    record = {
        "pack_path": str(path),
        "pack_sha256": revision_id,
        "pack_id": "trend-follow",
        "pack_version": "1.0.0",
        "venue": VENUE,
        "pair": PAIR,
        "cap": "25",
        "stop": "5",
        "mode": "live",
        "starting_cash": None,
        "requires_license": False,
        "armed_at_ts": 1,
    }
    (home / "config.json").write_text(json.dumps({"armed": [record], "live_first_armed": True}), encoding="utf-8")

    status, body = _ask_writes_nothing(home)

    assert status == 200, body
    assert (body["mode"], body["revision_id"], body["reason"]) == ("live", revision_id, None), body


@pytest.mark.parametrize("mode", ["paper", "live"])
def test_the_route_reads_no_key_grant_network_or_venue(
    home: Path, fresh_keyring, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    revision_id = _saved_revision(home, _pack())
    if mode == "paper":
        _arm_revision(home, revision_id)
    else:
        record = {
            "pack_path": str(StrategyDraftService(home=home).revision_path(revision_id)),
            "pack_sha256": revision_id,
            "pack_id": "trend-follow",
            "pack_version": "1.0.0",
            "venue": VENUE,
            "pair": PAIR,
            "cap": "25",
            "stop": "5",
            "mode": "live",
            "starting_cash": None,
            "requires_license": False,
            "armed_at_ts": 1,
        }
        (home / "config.json").write_text(json.dumps({"armed": [record], "live_first_armed": True}), encoding="utf-8")
    # What a live run's home holds, so that any read of it would show.
    secrets.store(VENUE, FAKE_KEY, FAKE_SECRET)
    write_grant(home, venue=VENUE, pair=PAIR)
    app, session = _session(home)
    touched: list[str] = []

    def tripwire(name: str):
        def tripped(*_args, **_kwargs):
            touched.append(name)
            raise AssertionError(f"the running-revision read touched {name}")

        return tripped

    # The request runs on a fresh event loop. On Windows its self-pipe is ``socket.socketpair()``,
    # which there connects two loopback sockets of its own: only a connect made inside it goes through.
    real_socketpair = socket.socketpair
    real_connect = socket.socket.connect
    connect_tripwire = tripwire("socket.connect")
    pairing: set[int] = set()

    def socketpair(*args, **kwargs):
        pairing.add(threading.get_ident())
        try:
            return real_socketpair(*args, **kwargs)
        finally:
            pairing.discard(threading.get_ident())

    def connect(sock, *args, **kwargs):
        if threading.get_ident() in pairing:
            return real_connect(sock, *args, **kwargs)
        return connect_tripwire(sock, *args, **kwargs)

    for name in ("get_password", "set_password", "delete_password"):
        monkeypatch.setattr(fresh_keyring, name, tripwire(f"keyring.{name}"))
    monkeypatch.setattr(socket, "socketpair", socketpair)
    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket, "create_connection", tripwire("socket.create_connection"))
    monkeypatch.setattr(socket, "getaddrinfo", tripwire("socket.getaddrinfo"))
    for venue_class in (KrakenVenue, CoinbaseVenue, PaperVenue):
        monkeypatch.setattr(venue_class, "__init__", tripwire(f"{venue_class.__name__}()"))
    monkeypatch.setattr(live_gate, "read_authorization", tripwire("live_gate.read_authorization"))
    monkeypatch.setattr(live_gate, "check_live_send", tripwire("live_gate.check_live_send"))
    before = _tree(home)

    status, _headers, raw = _get(app, {"venue": VENUE, "pair": PAIR}, _session_headers(session))

    assert touched == []
    body = _read_json(raw)
    assert (status, body["mode"], body["revision_id"]) == (200, mode, revision_id), raw
    assert _tree(home) == before
    text = raw.decode("utf-8")
    for needle in (FAKE_KEY, "expires_at", "grant", "authoriz"):
        assert needle not in text, (needle, text)


def test_the_answer_names_only_what_the_workstation_already_shows(home: Path) -> None:
    revision_id = _saved_revision(home, _pack())
    _arm_revision(home, revision_id)

    app, session = _session(home)
    status, headers, raw = _get(app, {"venue": VENUE, "pair": PAIR}, _session_headers(session))

    assert status == 200, raw
    assert set(_read_json(raw)) == ANSWER_KEYS
    text = raw.decode("utf-8")
    for needle in ("pack_path", "pack_sha256", "starting_cash", "owned_qty", "cap", "stop", "drafts"):
        assert needle not in text, (needle, text)
    assert [value for (name, value) in headers if name.lower() == "cache-control"] == ["no-store"]


def test_another_pair_on_the_same_venue_answers_for_its_own_record_only(home: Path) -> None:
    revision_id = _saved_revision(home, _pack())
    _arm_revision(home, revision_id)

    status, body = _ask(home, pair="ETHUSD")

    assert status == 404, body
    assert body == {"schema_version": "1", "code": "not_armed", "message": "not armed: kraken ETHUSD"}


# ---- nothing armed, bad requests, the gate ---------------------------------


def test_a_home_with_no_armed_record_answers_not_armed_and_writes_nothing(home: Path) -> None:
    status, body = _ask_writes_nothing(home)

    assert status == 404, body
    assert body["code"] == "not_armed", body
    assert not (home / "config.json").exists()
    assert not (home / "drafts").exists()


@pytest.mark.parametrize("unreadable", ["a directory", "not utf-8"])
def test_armed_records_that_cannot_be_read_say_so_and_write_nothing(home: Path, unreadable: str) -> None:
    if unreadable == "a directory":
        # The config is a directory where its file should be.
        (home / "config.json").mkdir()
    else:
        (home / "config.json").write_bytes(b'{"armed": "\xff\xfe"}')

    status, body = _ask_writes_nothing(home)

    assert status == 500, body
    assert body == {
        "schema_version": "1",
        "code": "armed_records_unreadable",
        "message": "Krellbot could not read the armed records.",
    }


def test_venue_and_pair_are_required(home: Path) -> None:
    app, session = _session(home)
    for query in (None, {"venue": VENUE}, {"pair": PAIR}, {"venue": "", "pair": PAIR}, {"venue": VENUE, "pair": " "}):
        status, _headers, body = _get(app, query, _session_headers(session))
        assert status == 400, (query, body)
        assert _read_json(body)["code"] == "invalid_request", (query, body)


@pytest.mark.parametrize(
    "case, detail",
    [
        ("missing", "session required"),
        ("invented", "session required"),
        ("revoked", "session required"),
        ("foreign-origin", "origin not loopback"),
        ("wrong-origin-port", "origin not loopback"),
        ("foreign-host", "loopback only"),
        ("missing-host", "loopback only"),
        ("wrong-host-port", "loopback only"),
    ],
)
def test_the_route_uses_the_read_gate_and_writes_nothing(home: Path, case: str, detail: str) -> None:
    revision_id = _saved_revision(home, _pack())
    _arm_revision(home, revision_id)
    app, session = _session(home)
    headers = {"Host": f"127.0.0.1:{TEST_PORT}", "Cookie": f"krellbot_session={session}"}
    if case == "missing":
        del headers["Cookie"]
    elif case == "invented":
        headers["Cookie"] = "krellbot_session=invented"
    elif case == "revoked":
        app.state.krellbot.sessions.pop(session)
    elif case == "foreign-origin":
        headers["Origin"] = "http://evil.example"
    elif case == "wrong-origin-port":
        headers["Origin"] = "http://127.0.0.1:9999"
    elif case == "foreign-host":
        headers["Host"] = "evil.example"
    elif case == "missing-host":
        del headers["Host"]
    elif case == "wrong-host-port":
        headers["Host"] = "127.0.0.1:9999"
    before = _tree(home)

    status, _h, raw, _c = asgi_call(
        app, method="GET", path=f"{ROUTE}?{urlencode({'venue': VENUE, 'pair': PAIR})}", headers=list(headers.items())
    )

    assert status == 403, raw
    assert _read_json(raw) == {"detail": detail}
    assert _tree(home) == before


@pytest.mark.parametrize(
    "refusal, detail",
    [
        ("no session", "session required"),
        ("a foreign origin", "origin not loopback"),
        ("a foreign host", "loopback only"),
    ],
)
@pytest.mark.parametrize("route", ["running-revision", "paper/fleet"])
def test_a_refused_read_reads_no_armed_record_or_file(
    home: Path, monkeypatch: pytest.MonkeyPatch, route: str, refusal: str, detail: str
) -> None:
    revision_id = _saved_revision(home, _pack())
    _arm_revision(home, revision_id)
    app, session = _session(home)
    path = (
        f"{ROUTE}?{urlencode({'venue': VENUE, 'pair': PAIR})}" if route == "running-revision" else "/api/v1/paper/fleet"
    )
    headers = {"Host": f"127.0.0.1:{TEST_PORT}", "Cookie": f"krellbot_session={session}"}
    if refusal == "no session":
        del headers["Cookie"]
    elif refusal == "a foreign origin":
        headers["Origin"] = "http://evil.example"
    else:
        headers["Host"] = "evil.example"
    reads: list[str] = []
    real_load_config = kb_config.load_config
    real_compare = StrategyDraftService.running_revision_id

    def load_config(*args: object, **kwargs: object) -> object:
        reads.append("config.json")
        return real_load_config(*args, **kwargs)

    def compare(self: StrategyDraftService, *args: object, **kwargs: object) -> str | None:
        reads.append("the armed file")
        return real_compare(self, *args, **kwargs)

    monkeypatch.setattr(kb_config, "load_config", load_config)
    monkeypatch.setattr(StrategyDraftService, "running_revision_id", compare)

    status, _h, raw, _c = asgi_call(app, method="GET", path=path, headers=list(headers.items()))

    assert (status, _read_json(raw)) == (403, {"detail": detail}), raw
    assert reads == [], "the gate ran after the armed records were read"
    # The same read with the session reaches both, so the tripwires are live.
    status, _h, raw, _c = asgi_call(
        app, method="GET", path=path, headers=[("Host", f"127.0.0.1:{TEST_PORT}"), *_session_headers(session)]
    )
    assert status == 200, raw
    assert {"config.json", "the armed file"} <= set(reads), reads


def test_a_same_origin_read_without_an_origin_header_is_answered(home: Path) -> None:
    revision_id = _saved_revision(home, _pack())
    _arm_revision(home, revision_id)
    app, session = _session(home)

    status, _h, raw = _get(app, {"venue": VENUE, "pair": PAIR}, [("Cookie", f"krellbot_session={session}")])

    assert (status, _read_json(raw)["revision_id"]) == (200, revision_id), raw


def test_a_tailnet_session_reads_the_route_as_it_reads_the_fleet(home: Path) -> None:
    """Through Tailscale Serve (real loopback HTTP): a read-only tailnet session reads it, and a
    request without that session is refused exactly as ``GET /api/v1/paper/fleet`` refuses it."""

    revision_id = _saved_revision(home, _pack())
    _arm_revision(home, revision_id)
    path = f"{ROUTE}?{urlencode({'venue': VENUE, 'pair': PAIR})}"
    with tailnet_scope._serve(home, home, tailnet=True) as server:
        remote = tailnet_scope._tailnet_session(server)
        status, _h, raw = remote.get("/api/v1/trust")
        assert (status, json.loads(raw)["remote_scope"]) == (200, "read_only"), raw

        status, _h, raw = remote.get(path)
        assert (status, json.loads(raw)["revision_id"]) == (200, revision_id), raw
        assert remote.get("/api/v1/paper/fleet")[0] == 200

        before = _tree(home)
        no_session = {
            "Host": tailnet_scope.TAILNET_HOST,
            "Tailscale-User-Login": tailnet_scope.USER,
            "Origin": tailnet_scope.ORIGIN,
        }
        refused = tailnet_scope._http(server, "GET", path, no_session)
        fleet_refused = tailnet_scope._http(server, "GET", "/api/v1/paper/fleet", no_session)
        assert (refused[0], refused[2]) == (fleet_refused[0], fleet_refused[2])
        assert (refused[0], json.loads(refused[2])) == (401, {"detail": "session required"}), refused
        assert _tree(home) == before


@pytest.mark.parametrize(
    "venue, pair",
    [
        (VENUE, "SUI/USD"),
        (VENUE, "suiusd"),
        (VENUE, "SUI-USD"),
        ("KRAKEN", PAIR),
        ("krakén", PAIR),
        (VENUE, PAIR + "\x00"),
        (VENUE, "\x1b[31m" + PAIR),
        (VENUE, PAIR * 1000),
    ],
)
def test_a_venue_or_pair_spelled_another_way_names_no_record(home: Path, venue: str, pair: str) -> None:
    revision_id = _saved_revision(home, _pack())
    _arm_revision(home, revision_id)

    status, body = _ask(home, venue=venue, pair=pair)

    assert status == 404, body
    assert body["code"] == "not_armed", body
    assert set(body) == {"schema_version", "code", "message"}, body
    assert revision_id not in json.dumps(body)


def test_a_venue_or_pair_sent_twice_is_refused(home: Path) -> None:
    revision_id = _saved_revision(home, _pack())
    _arm_revision(home, revision_id)
    app, session = _session(home)

    for query in (
        f"venue={VENUE}&pair=ETHUSD&pair={PAIR}",
        f"venue={VENUE}&pair={PAIR}&pair=ETHUSD",
        f"venue=binance&venue={VENUE}&pair={PAIR}",
    ):
        status, _h, raw, _c = asgi_call(
            app,
            method="GET",
            path=f"{ROUTE}?{query}",
            headers=[("Host", f"127.0.0.1:{TEST_PORT}"), *_session_headers(session)],
        )
        assert status == 400, (query, raw)
        assert _read_json(raw) == {
            "schema_version": "1",
            "code": "invalid_request",
            "message": "send venue and pair once",
        }


# ---- damaged armed records ----------------------------------------------------


def _record(**fields: object) -> dict:
    record: dict = {
        "pack_path": "/nowhere/trend-follow.json",
        "pack_sha256": "0" * 64,
        "pack_id": "trend-follow",
        "pack_version": "1.0.0",
        "venue": VENUE,
        "pair": PAIR,
        "cap": "25",
        "stop": "5",
        "mode": "paper",
        "starting_cash": "1000",
        "requires_license": False,
        "armed_at_ts": 1,
    }
    record.update(fields)
    return record


def _config_text(records: list[dict], **top: object) -> str:
    return json.dumps({"armed": records, "live_first_armed": False, **top})


# Each one makes ``kb_config.load_config`` raise, or leaves a record whose own
# fields no JSON answer can carry. The route answers the same closed refusal.
_DAMAGED_CONFIGS = {
    # decimal.InvalidOperation, an ArithmeticError rather than a ValueError.
    "a cap that is not a number": _config_text([_record(cap="abc")]),
    "a stop that is not a number": _config_text([_record(stop="abc")]),
    # OverflowError: JSON's 1e400 reads as float infinity.
    "an arm time too large for an integer": _config_text([_record()]).replace(
        '"armed_at_ts": 1', '"armed_at_ts": 1e400'
    ),
    # ValueError: more digits than Python converts.
    "an integer too long to read": _config_text([_record()]).replace(
        '"live_first_armed": false', '"note": ' + "1" * 5000
    ),
    # RecursionError while decoding.
    "nesting too deep to read": '{"armed": ' + "[" * 100_000 + "]" * 100_000 + "}",
    # A lone surrogate reads, but no UTF-8 answer can carry it.
    "a pack id no answer can carry": _config_text([_record()]).replace('"trend-follow"', '"\\ud800"'),
    "a mode no answer can carry": _config_text([_record()]).replace('"paper"', '"\\udfff"'),
}


@pytest.mark.parametrize("damage", sorted(_DAMAGED_CONFIGS))
def test_a_damaged_armed_record_gets_the_closed_refusal_and_nothing_is_written(home: Path, damage: str) -> None:
    (home / "config.json").write_text(_DAMAGED_CONFIGS[damage], encoding="utf-8")

    status, body = _ask_writes_nothing(home)

    assert status == 500, body
    assert body == {
        "schema_version": "1",
        "code": "armed_records_unreadable",
        "message": "Krellbot could not read the armed records.",
    }


@pytest.mark.parametrize("path", ["an embedded NUL", "a lone surrogate", "a directory", "empty"])
def test_an_armed_path_that_names_no_readable_file_is_not_a_saved_revision(home: Path, path: str) -> None:
    revision_id = _saved_revision(home, _pack())
    pack_path = {
        "an embedded NUL": str(home / "packs" / "a\x00b.json"),
        "a lone surrogate": str(home / "packs") + "/\ud800.json",
        "a directory": str(home / "drafts"),
        "empty": "",
    }[path]
    text = _config_text([_record(pack_path=pack_path, pack_sha256=revision_id)])
    (home / "config.json").write_text(text, encoding="utf-8", errors="surrogatepass")

    status, body = _ask_writes_nothing(home)

    assert status == 200, body
    assert (body["pack_id"], body["revision_id"], body["reason"]) == ("trend-follow", None, NOT_A_SAVED_REVISION)


@pytest.mark.parametrize("ending", ["/", "/."], ids=["a trailing slash", "a trailing slash and dot"])
def test_an_armed_path_with_a_trailing_separator_names_what_the_path_without_it_names(home: Path, ending: str) -> None:
    # A hand-edited config.json. The tick and the agent read the armed file as Path(pack_path), which drops the ending.
    revision_id = _saved_revision(home, _pack())
    copy = home / "packs" / "copied.json"
    copy.parent.mkdir(parents=True, exist_ok=True)
    copy.write_bytes(StrategyDraftService(home=home).canonical_bytes(revision_id))
    answers = []
    for pack_path in (str(copy), str(copy) + ending):
        _arm_path(home, pack_path, revision_id)
        answers.append((_ask(home), _fleet_revision_ids(home)))

    assert answers[1] == answers[0]
    (status, body), fleet = answers[0]
    assert (status, body["revision_id"], body["reason"], fleet) == (200, revision_id, None, [revision_id]), answers


# ---- the fleet row and this route agree ------------------------------------


@pytest.mark.parametrize("sha", ["", "../../config", "A" * 64, "0" * 65, "g" * 64, "None", None, 64])
def test_a_hash_that_is_not_a_sha256_reads_no_file(home: Path, monkeypatch: pytest.MonkeyPatch, sha: object) -> None:
    service = StrategyDraftService(home=home)
    # A regular file at the armed path, so a read the hash's shape did not stop reaches the tripwires below.
    armed = home / "packs" / "any.json"
    armed.parent.mkdir(parents=True, exist_ok=True)
    armed.write_text(json.dumps(_pack()), encoding="utf-8")
    read: list[object] = []
    monkeypatch.setattr(Path, "read_bytes", lambda path: read.append(path) or b"")
    real_open = os.open
    monkeypatch.setattr(os, "open", lambda path, *args, **kwargs: read.append(path) or real_open(path, *args, **kwargs))
    monkeypatch.setattr(
        StrategyDraftService, "revision_path", lambda _self, revision_id: read.append(revision_id) or home
    )

    assert service.running_revision_id(armed, sha) is None
    assert read == []


def test_a_missing_revision_is_a_file_not_found(home: Path) -> None:
    # ``running_revision_id`` answers None for it through ``except OSError``.
    assert issubclass(RevisionNotFound, FileNotFoundError)
    with pytest.raises(FileNotFoundError):
        StrategyDraftService(home=home).revision_path("0" * 64)


def _fleet_revision_ids(home: Path) -> list[str | None]:
    app, session = _session(home)
    status, _h, body, _c = _get_fleet(app, headers=_session_headers(session))
    assert status == 200, body
    return [row["revision_id"] for row in _read_json(body)["deployments"]]


def _arm_copy(home: Path, revision_id: str) -> Path:
    copy = home / "packs" / "copied.json"
    copy.parent.mkdir(parents=True, exist_ok=True)
    copy.write_bytes(StrategyDraftService(home=home).canonical_bytes(revision_id))
    _arm(home, copy, venue=VENUE, pair=PAIR)
    return copy


def _set_armed_hash(home: Path, value: object) -> None:
    raw = json.loads((home / "config.json").read_text(encoding="utf-8"))
    raw["armed"][0]["pack_sha256"] = value
    (home / "config.json").write_text(json.dumps(raw), encoding="utf-8")


@pytest.mark.parametrize(
    "case",
    [
        "the saved revision",
        "its stored revision removed",
        "its stored revision changed",
        "the armed file removed",
        "the armed file changed",
        "a hash in capitals",
        "a hash that is not text",
    ],
)
def test_the_fleet_row_and_this_route_name_the_same_revision(home: Path, case: str) -> None:
    service = StrategyDraftService(home=home)
    revision_id = _saved_revision(home, _pack())
    copy = _arm_copy(home, revision_id)
    expected: str | None = None
    if case == "the saved revision":
        expected = revision_id
    elif case == "its stored revision removed":
        service.revision_path(revision_id).unlink()
    elif case == "its stored revision changed":
        service.revision_path(revision_id).write_text(json.dumps(_pack(sma_len=50)), encoding="utf-8")
    elif case == "the armed file removed":
        copy.unlink()
    elif case == "the armed file changed":
        copy.write_text(json.dumps(_pack(sma_len=50)), encoding="utf-8")
    elif case == "a hash in capitals":
        _set_armed_hash(home, revision_id.upper())
    elif case == "a hash that is not text":
        _set_armed_hash(home, None)

    status, body = _ask(home)

    assert status == 200, body
    assert body["revision_id"] == expected, body
    assert body["reason"] == (None if expected is not None else NOT_A_SAVED_REVISION), body
    assert _fleet_revision_ids(home) == [expected]


def test_paper_armed_keeps_its_closed_row_shape(home: Path) -> None:
    revision_id = _saved_revision(home, _pack())
    _arm_revision(home, revision_id)
    app, session = _session(home)

    status, _h, body, _c = asgi_call(
        app,
        method="GET",
        path="/api/v1/paper/armed",
        headers=[("Host", f"127.0.0.1:{TEST_PORT}"), *_session_headers(session)],
    )

    assert status == 200, body
    rows = _read_json(body)["records"]
    assert [sorted(row) for row in rows] == [["entries_paused", "mode", "pack_id", "pair", "venue"]], rows


def test_the_route_appears_in_openapi(home: Path) -> None:
    app = _build_app(home)
    status, _h, body, _c = asgi_call(
        app, method="GET", path="/openapi.json", headers=[("Host", f"127.0.0.1:{TEST_PORT}")]
    )
    assert status == 200, status
    assert ROUTE in (_read_json(body).get("paths") or {})


# ---- files the read will not use, and the event loop --------------------------

# Long enough for a loaded machine to answer; a read that waits on a file never answers at all.
PROMPT_S = 10.0

needs_named_pipes = pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="named pipes (os.mkfifo) are POSIX only")


def _release_pipe_readers(pipe: Path) -> None:
    """Open ``pipe`` for writing and close it at once, so a reader stuck opening it reads end-of-file."""

    try:
        fd = os.open(pipe, os.O_WRONLY | getattr(os, "O_NONBLOCK", 0))
    except OSError:
        # No reader is waiting (ENXIO), or it is not a pipe.
        return
    os.close(fd)


def _answered_within(seconds: float, call: Callable[[], object], *, unblock: Callable[[], None] | None = None):
    """``call()``'s answer, run in a thread; fails, instead of hanging the suite, when it takes longer.

    ``unblock`` frees a call that is still waiting, so a failed run leaves no thread stuck behind it.
    """

    outcome: list[tuple[str, object]] = []

    def run() -> None:
        try:
            outcome.append(("answer", call()))
        except BaseException as exc:  # noqa: BLE001 — handed back to the test thread below.
            outcome.append(("error", exc))

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    worker.join(seconds)
    if worker.is_alive():
        if unblock is not None:
            unblock()
            worker.join(seconds)
        pytest.fail(f"no answer within {seconds} s: the read waited on a file")
    kind, value = outcome[0]
    if kind == "error":
        assert isinstance(value, BaseException)
        raise value
    return value


def _os_reads(monkeypatch: pytest.MonkeyPatch) -> list[list]:
    """Every ``os.read`` from now on, as ``[thread id, bytes returned]`` (``None`` while or when it fails)."""

    real_read = os.read
    reads: list[list] = []

    def read(fd: int, size: int) -> bytes:
        entry: list = [threading.get_ident(), None]
        reads.append(entry)
        data = real_read(fd, size)
        entry[1] = len(data)
        return data

    monkeypatch.setattr(os, "read", read)
    return reads


def _os_opens(monkeypatch: pytest.MonkeyPatch) -> list[list]:
    """Every ``os.open`` from now on, as ``[thread id, path, descriptor (None when it fails), closed]``."""

    real_open = os.open
    real_close = os.close
    opens: list[list] = []

    def open_(path: object, flags: int, *args: object, **kwargs: object) -> int:
        entry: list = [threading.get_ident(), path, None, False]
        opens.append(entry)
        entry[2] = real_open(path, flags, *args, **kwargs)
        return entry[2]

    def close(fd: int) -> None:
        for entry in opens:
            if entry[2] == fd and not entry[3]:
                entry[3] = True
                break
        real_close(fd)

    monkeypatch.setattr(os, "open", open_)
    monkeypatch.setattr(os, "close", close)
    return opens


def _bytes_read_by_path(monkeypatch: pytest.MonkeyPatch) -> dict[str, int]:
    """The bytes ``os.read`` returns from now on, by the path its descriptor was opened with."""

    real_open = os.open
    real_read = os.read
    real_close = os.close
    opened: dict[int, str] = {}
    totals: dict[str, int] = {}

    def open_(path: object, flags: int, *args: object, **kwargs: object) -> int:
        fd = real_open(path, flags, *args, **kwargs)
        opened[fd] = os.fspath(path)
        return fd

    def read(fd: int, size: int) -> bytes:
        data = real_read(fd, size)
        name = opened.get(fd, "")
        totals[name] = totals.get(name, 0) + len(data)
        return data

    def close(fd: int) -> None:
        opened.pop(fd, None)
        real_close(fd)

    monkeypatch.setattr(os, "open", open_)
    monkeypatch.setattr(os, "read", read)
    monkeypatch.setattr(os, "close", close)
    return totals


def _hashed_sizes(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """The length of every input ``hashlib.sha256`` is given from now on."""

    real_sha256 = hashlib.sha256
    sizes: list[int] = []

    def sha256(data: bytes = b"", **kwargs: object):
        sizes.append(len(data))
        return real_sha256(data, **kwargs)

    monkeypatch.setattr(hashlib, "sha256", sha256)
    return sizes


def _arm_path(home: Path, pack_path: Path | str, revision_id: str) -> None:
    (home / "config.json").write_text(
        _config_text([_record(pack_path=str(pack_path), pack_sha256=revision_id)]), encoding="utf-8"
    )


@needs_named_pipes
def test_an_armed_pack_path_that_is_a_named_pipe_is_not_a_saved_revision_and_answers_promptly(home: Path) -> None:
    revision_id = _saved_revision(home, _pack())
    pipe = home / "packs" / "pipe.json"
    pipe.parent.mkdir(parents=True, exist_ok=True)
    os.mkfifo(pipe)
    _arm_path(home, pipe, revision_id)

    status, body = _answered_within(
        PROMPT_S, lambda: _ask_writes_nothing(home), unblock=lambda: _release_pipe_readers(pipe)
    )

    assert status == 200, body
    assert (body["pack_id"], body["revision_id"], body["reason"]) == ("trend-follow", None, NOT_A_SAVED_REVISION)
    fleet = _answered_within(PROMPT_S, lambda: _fleet_revision_ids(home), unblock=lambda: _release_pipe_readers(pipe))
    assert fleet == [None]


@needs_named_pipes
def test_a_stored_revision_that_is_a_named_pipe_is_not_a_saved_revision_and_answers_promptly(home: Path) -> None:
    revision_id = _saved_revision(home, _pack())
    _arm_copy(home, revision_id)
    stored = StrategyDraftService(home=home).revision_path(revision_id)
    stored.unlink()
    os.mkfifo(stored)

    status, body = _answered_within(
        PROMPT_S, lambda: _ask_writes_nothing(home), unblock=lambda: _release_pipe_readers(stored)
    )

    assert (status, body["revision_id"], body["reason"]) == (200, None, NOT_A_SAVED_REVISION), body
    fleet = _answered_within(PROMPT_S, lambda: _fleet_revision_ids(home), unblock=lambda: _release_pipe_readers(stored))
    assert fleet == [None]


@pytest.mark.parametrize("kind", ["a named pipe", "a directory", "a device"])
def test_a_pack_path_that_is_not_a_regular_file_is_never_read(
    home: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    revision_id = _saved_revision(home, _pack())
    if kind == "a named pipe":
        if not hasattr(os, "mkfifo"):
            pytest.skip("named pipes (os.mkfifo) are POSIX only")
        path = home / "pipe.json"
        os.mkfifo(path)
    elif kind == "a directory":
        path = home / "drafts"
    else:
        path = Path("/dev/null")
        if os.name == "nt" or not path.exists():
            pytest.skip("/dev/null is a POSIX device")
    service = StrategyDraftService(home=home)
    reads = _os_reads(monkeypatch)
    opens = _os_opens(monkeypatch)
    callers: list[int] = []

    def compare() -> str | None:
        callers.append(threading.get_ident())
        return service.running_revision_id(path, revision_id)

    assert _answered_within(PROMPT_S, compare, unblock=lambda: _release_pipe_readers(path)) is None
    assert [entry for entry in reads if entry[0] in callers] == []
    # Nor opened: it is checked before it is opened, and opening some devices already does something.
    assert [entry[1] for entry in opens if entry[0] in callers] == []


@pytest.mark.parametrize("over", [0, 1], ids=["at the bound", "one byte over"])
def test_files_up_to_the_size_bound_are_compared_and_a_larger_one_is_not_a_saved_revision(
    home: Path, over: int
) -> None:
    size = strategy_app.MAX_REVISION_BYTES + over
    digest = hashlib.sha256(bytes(size)).hexdigest()
    armed = home / "packs" / "large.json"
    stored = home / "drafts" / "trend-follow" / f"{digest}.json"
    for path in (armed, stored):
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("wb") as handle:
            # Zeros, sparse where the file system allows it: nothing large is written.
            handle.truncate(size)
    _arm_path(home, armed, digest)

    status, body = _ask_writes_nothing(home)

    assert status == 200, body
    expected = digest if over == 0 else None
    assert (body["revision_id"], body["reason"]) == (expected, None if expected else NOT_A_SAVED_REVISION), body
    assert _fleet_revision_ids(home) == [expected]


def test_a_stored_revision_larger_than_the_bound_is_not_a_saved_revision_and_is_never_hashed_whole(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = StrategyDraftService(home=home)
    revision_id = _saved_revision(home, _pack())
    copy = _arm_copy(home, revision_id)
    stored = service.revision_path(revision_id)
    with stored.open("r+b") as handle:
        # The revision's own bytes, then zeros (sparse where the file system allows it).
        handle.truncate(8 * strategy_app.MAX_REVISION_BYTES)

    status, body = _ask_writes_nothing(home)

    assert (status, body["revision_id"], body["reason"]) == (200, None, NOT_A_SAVED_REVISION), body
    hashed = _hashed_sizes(monkeypatch)
    assert service.running_revision_id(copy, revision_id) is None
    assert hashed, "the armed copy was not compared"
    assert max(hashed) <= strategy_app.MAX_REVISION_BYTES, hashed


def test_an_armed_file_larger_than_the_bound_is_not_a_saved_revision_and_is_never_read_whole(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = StrategyDraftService(home=home)
    revision_id = _saved_revision(home, _pack())
    copy = _arm_copy(home, revision_id)
    assert service.running_revision_id(copy, revision_id) == revision_id
    with copy.open("r+b") as handle:
        # The revision's own bytes, then zeros (sparse where the file system allows it).
        handle.truncate(8 * strategy_app.MAX_REVISION_BYTES)

    status, body = _ask_writes_nothing(home)

    assert (status, body["revision_id"], body["reason"]) == (200, None, NOT_A_SAVED_REVISION), body
    read_from = _bytes_read_by_path(monkeypatch)
    hashed = _hashed_sizes(monkeypatch)
    assert service.running_revision_id(copy, revision_id) is None
    assert read_from.get(os.fspath(copy), 0) <= strategy_app.MAX_REVISION_BYTES + 1, read_from
    assert all(size <= strategy_app.MAX_REVISION_BYTES for size in hashed), hashed


def test_the_size_bound_is_the_one_the_agent_reads_an_armed_pack_with() -> None:
    # One MiB on both sides, so the workstation and the agent read the same armed packs.
    assert strategy_app.MAX_REVISION_BYTES == 1024 * 1024 == MAX_PACK_BYTES


@pytest.mark.parametrize("swapped_for", ["a named pipe", "a directory"])
def test_an_armed_file_swapped_after_its_check_is_never_waited_on_or_read(
    home: Path, monkeypatch: pytest.MonkeyPatch, swapped_for: str
) -> None:
    if swapped_for == "a named pipe" and not hasattr(os, "mkfifo"):
        pytest.skip("named pipes (os.mkfifo) are POSIX only")
    revision_id = _saved_revision(home, _pack())
    copy = _arm_copy(home, revision_id)
    real_stat = os.stat
    swapped: list[str] = []

    def stat_then_swap(path: object, *args: object, **kwargs: object) -> os.stat_result:
        found = real_stat(path, *args, **kwargs)
        if not swapped and os.fspath(path) == os.fspath(copy):
            # Something replaces the armed file between its check and its open.
            swapped.append(swapped_for)
            copy.unlink()
            if swapped_for == "a named pipe":
                os.mkfifo(copy)
            else:
                copy.mkdir()
        return found

    monkeypatch.setattr(os, "stat", stat_then_swap)
    reads = _os_reads(monkeypatch)
    opens = _os_opens(monkeypatch)
    callers: list[int] = []

    def compare() -> str | None:
        callers.append(threading.get_ident())
        return StrategyDraftService(home=home).running_revision_id(copy, revision_id)

    assert _answered_within(PROMPT_S, compare, unblock=lambda: _release_pipe_readers(copy)) is None
    assert swapped == [swapped_for], "the armed file was not checked before it was opened"
    assert [entry for entry in reads if entry[0] in callers] == []
    assert all(entry[3] for entry in opens if entry[0] in callers and entry[2] is not None), opens


def test_an_armed_file_that_grows_past_the_bound_after_its_check_is_not_a_saved_revision(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    size = strategy_app.MAX_REVISION_BYTES
    digest = hashlib.sha256(bytes(size)).hexdigest()
    armed = home / "packs" / "large.json"
    stored = home / "drafts" / "trend-follow" / f"{digest}.json"
    for path in (armed, stored):
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("wb") as handle:
            # Zeros, sparse where the file system allows it: nothing large is written.
            handle.truncate(size)
    real_fstat = os.fstat
    grown: list[int] = []

    def fstat_then_grow(fd: int) -> os.stat_result:
        found = real_fstat(fd)
        if not grown:
            # The armed file is read first; something appends a byte to it after its check.
            os.truncate(armed, size + 1)
            grown.append(fd)
        return found

    monkeypatch.setattr(os, "fstat", fstat_then_grow)
    reads = _os_reads(monkeypatch)
    opens = _os_opens(monkeypatch)

    # Its first MAX_REVISION_BYTES bytes are still the revision's: only reading one byte more tells them apart.
    assert StrategyDraftService(home=home).running_revision_id(armed, digest) is None
    assert grown, "the armed file was not checked on its open descriptor"
    assert sum(entry[1] or 0 for entry in reads) <= size + 1, reads
    assert opens and all(entry[3] for entry in opens if entry[2] is not None), opens


async def _asgi_get(app, path: str, headers: list[tuple[str, str]]) -> tuple[int, bytes]:
    """One GET to ``app`` on the running event loop (``asgi_call`` runs a loop of its own)."""

    raw_path, _, query = path.encode("latin-1").partition(b"?")
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": raw_path.decode("latin-1"),
        "raw_path": raw_path,
        "query_string": query,
        "server": ("127.0.0.1", 0),
        "client": ("127.0.0.1", 12345),
        "headers": _ascii_headers([("Host", f"127.0.0.1:{TEST_PORT}"), *headers]),
        "root_path": "",
    }
    received = False
    answer: dict = {"status": 500, "body": b""}

    async def receive() -> dict:
        nonlocal received
        if received:
            return {"type": "http.disconnect"}
        received = True
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: dict) -> None:
        if message["type"] == "http.response.start":
            answer["status"] = int(message["status"])
        elif message["type"] == "http.response.body":
            answer["body"] += message.get("body", b"")

    await app(scope, receive, send)
    return answer["status"], answer["body"]


@pytest.mark.parametrize("held", ["the armed records", "the armed pack"])
@pytest.mark.parametrize("route", ["running-revision", "paper/fleet"])
def test_a_slow_read_of_the_armed_files_does_not_hold_other_requests(
    home: Path, monkeypatch: pytest.MonkeyPatch, route: str, held: str
) -> None:
    revision_id = _saved_revision(home, _pack())
    _arm_revision(home, revision_id)
    path = (
        f"{ROUTE}?{urlencode({'venue': VENUE, 'pair': PAIR})}" if route == "running-revision" else "/api/v1/paper/fleet"
    )
    app, session = _session(home)
    entered = threading.Event()
    release = threading.Event()
    waits: list[bool] = []
    # config.json, or the armed file and its stored revision.
    owner, name = (
        (kb_config, "load_config") if held == "the armed records" else (StrategyDraftService, "running_revision_id")
    )
    real_read = getattr(owner, name)

    def slow_read(*args: object, **kwargs: object) -> object:
        # The read in progress: the first one waits until another request has answered, or gives up after PROMPT_S.
        if not entered.is_set():
            entered.set()
            waits.append(release.wait(PROMPT_S))
        return real_read(*args, **kwargs)

    monkeypatch.setattr(owner, name, slow_read)

    async def both() -> tuple[bool, tuple[int, bytes], tuple[int, bytes]]:
        first = asyncio.ensure_future(_asgi_get(app, path, _session_headers(session)))
        started = await asyncio.to_thread(entered.wait, PROMPT_S)
        other = await asyncio.wait_for(_asgi_get(app, "/api/v1/capabilities", []), PROMPT_S)
        answered_while_reading = started and not first.done()
        release.set()
        return answered_while_reading, other, await asyncio.wait_for(first, PROMPT_S)

    try:
        answered_while_reading, other, (status, raw) = asyncio.run(both())
    finally:
        release.set()

    assert other[0] == 200, other
    assert answered_while_reading, f"another request waited for the read of {held} to finish"
    assert waits == [True], f"the read of {held} held the event loop"
    assert status == 200, raw
    body = _read_json(raw)
    if route == "running-revision":
        assert (body["revision_id"], body["reason"]) == (revision_id, None), body
    else:
        assert [row["revision_id"] for row in body["deployments"]] == [revision_id], body


def test_an_armed_file_that_fails_to_close_is_not_a_saved_revision(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    revision_id = _saved_revision(home, _pack())
    copy = _arm_copy(home, revision_id)
    app, session = _session(home)
    real_close = os.close

    def close(fd: int) -> None:
        # A file system that reports an error when a file read is closed (a network file system's flush).
        real_close(fd)
        raise OSError(errno.EIO, "close failed")

    monkeypatch.setattr(os, "close", close)

    assert StrategyDraftService(home=home).running_revision_id(copy, revision_id) is None
    status, _headers, raw = _get(app, {"venue": VENUE, "pair": PAIR}, _session_headers(session))
    body = _read_json(raw)
    assert (status, body["revision_id"], body["reason"]) == (200, None, NOT_A_SAVED_REVISION), body
    status, _headers, raw, _cookies = _get_fleet(app, headers=_session_headers(session))
    assert status == 200, raw
    assert [row["revision_id"] for row in _read_json(raw)["deployments"]] == [None], raw
