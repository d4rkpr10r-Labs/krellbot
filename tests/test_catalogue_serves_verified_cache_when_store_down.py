"""The catalogue serves its verified copy when the store's answer can't be used, and only that copy.

``GET /api/v1/catalogue`` asks the store for a signed envelope
(``{"payload": "<json>", "sig": "<base64url>"}``). A verified answer rewrites
the closed catalogue cache (``catalog/catalogue.json``) as before, the
envelope itself is kept beside it in ``catalog/catalogue-envelope.json`` with
the time it was verified, and the answer is served fresh, without ``stale``.

Pins:

* One rule for every other answer: the store cannot be reached, times out,
  answers an error status, a body that is not JSON, JSON that is not an
  object with a string ``payload`` and a string ``sig``, an envelope that
  fails verification, or a verified answer the cache cannot hold. The route
  serves the kept copy, with ``"stale": true`` and ``verified_at`` (when this
  computer verified it), only when both hold: the kept envelope verifies
  again now, with the keys and release mode in force, and its catalogue
  equals what ``catalogue.json`` holds, which is what Install, the evidence
  view and the agent ``catalogue`` tool act on.
* Otherwise the answer is 502: ``catalogue signature rejected`` when the store
  sent an envelope that failed verification, ``catalogue unreachable``
  otherwise. A kept copy that was tampered with, truncated, signed by a key
  the engine does not trust now, older than ``catalogue.json``, or whose
  ``catalogue.json`` is missing or unreadable is never served, and the
  unsigned ``catalogue.json`` alone is never served as a verified copy.
* "Equals" compares the two documents after the same normalisation
  (``license.verify_catalogue`` on the kept payload,
  ``license.read_catalogue_cache`` on the cache), as values: key order,
  spacing, escapes, unknown fields, malformed optional fields and a null in
  place of an absent field make no difference; every field the normaliser
  keeps does, and so does the order of the packs and of their permissions.
* Serving the kept copy, or refusing to, never rewrites or deletes it, or the
  cache: a refused answer is never shown and never written. A later verified
  answer replaces both and is served fresh. A kept copy that is damaged never
  stops a verified answer from being served fresh.
* The kept envelope holds the store's payload string exactly as it was
  signed, so a payload that is not canonical ASCII JSON still verifies later,
  and the kept copy is served with the same closed rows as a fresh answer.
* A kept envelope that cannot be written leaves one log line that names only
  the error's class; the verified answer is served fresh all the same.
* The route's session, origin and host checks are unchanged. Its funnel
  ``view`` is sent after the response, never holds it up, and is sent only
  with consent; a 502 sends none.

Fake signing keys, fake transports and a faked ``urlopen`` only: nothing
leaves this computer.
"""

from __future__ import annotations

import asyncio
import base64
import http.client
import io
import json
import logging
import ssl
import threading
import time
import urllib.error
from datetime import datetime, timezone
from email.message import Message
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from krellbot import license as kb_license
from krellbot import paths as kb_paths
from krellbot import telemetry as kb_telemetry
from krellbot.application import license_activation, pack_library
from tests.test_ns06_api import TEST_PORT, _ascii_headers, _build_app, _post_json, asgi_call

CATALOGUE_PATH = "/api/v1/catalogue"
LOOPBACK_ORIGIN = f"http://127.0.0.1:{TEST_PORT}"
KEPT_ENVELOPE = Path("catalog") / "catalogue-envelope.json"

CATALOGUE_V1 = {
    "catalogue_version": "1",
    "updated": "2026-11-15T00:00:00Z",
    "packs": [
        {
            "id": "free-dual-ma",
            "label": "Free Dual MA",
            "description": "Educational free pack",
            "version": "1.0.0",
            "tier": "free",
            "permissions": [],
        },
        {
            "id": "paid-triple-stack",
            "label": "Triple Stack",
            "description": "Paid catalogue pack",
            "version": "2.1.0",
            "tier": "paid",
            "permissions": ["catalog"],
        },
    ],
}

CATALOGUE_V2 = {
    "catalogue_version": "2",
    "updated": "2026-12-01T00:00:00Z",
    "packs": [
        {
            "id": "free-dual-ma",
            "label": "Free Dual MA",
            "description": "Educational free pack",
            "version": "1.1.0",
            "tier": "free",
            "permissions": [],
        },
    ],
}

# A field for each reader of ``catalogue.json``: Install (id, tier, version,
# permissions), the evidence view (the two digests) and the agent ``catalogue``
# tool (labels, descriptions, order). Packs shows the kept copy, which must
# list the same.
CATALOGUE_WITH_DIGESTS = {
    "catalogue_version": "3",
    "updated": "2026-12-05T00:00:00Z",
    "packs": [
        {
            "id": "free-dual-ma",
            "label": "Free Dual MA",
            "description": "Educational free pack",
            "version": "1.2.0",
            "tier": "free",
            "permissions": ["read", "chart"],
            "pack_sha256": "a" * 64,
            "evidence_sha256": "b" * 64,
        },
        {
            "id": "paid-triple-stack",
            "label": "Triple Stack — paid",
            "version": "2.1.0",
            "tier": "paid",
            "permissions": ["catalog"],
        },
        {
            "id": "free-grid",
            "version": "0.3.0",
            "tier": "free",
            "permissions": [],
        },
    ],
}

# Labels outside ASCII, for a payload the store signs as raw UTF-8.
CATALOGUE_IN_OTHER_WORDS = {
    "updated": "2026-12-05T00:00:00Z",
    "catalogue_version": "5",
    "packs": [
        {
            "tier": "free",
            "id": "free-dual-ma",
            "label": "Moyenne mobile double — prête à l’emploi",
            "version": "1.0.0",
            "permissions": [],
        },
        {
            "tier": "paid",
            "id": "paid-triple-stack",
            "label": "三重スタック",
            "version": "2.1.0",
            "permissions": ["catalog"],
        },
    ],
}


# ---- signing keys -----------------------------------------------------------


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


class _Signer:
    """An ed25519 key that signs catalogue payloads like the store."""

    def __init__(self) -> None:
        self._private = Ed25519PrivateKey.generate()

    def pub_file_text(self, *, dev: bool = True) -> str:
        line = _b64url(self._private.public_key().public_bytes_raw())
        return f"# DEV\n{line}\n" if dev else f"# store\n{line}\n"

    def envelope(self, document: object) -> dict:
        """An envelope over ``document`` as canonical ASCII JSON."""
        return self.envelope_of(json.dumps(document, sort_keys=True, separators=(",", ":")))

    def envelope_of(self, payload: str) -> dict:
        """An envelope over ``payload`` exactly as given, the way a store may write it."""
        return {"payload": payload, "sig": _b64url(self._private.sign(payload.encode("utf-8")))}


def _trust_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, signer: _Signer, *, dev: bool = True) -> None:
    """Make ``signer`` the only key the engine trusts."""

    keys = tmp_path / f"keys-{id(signer)}-{int(dev)}"
    keys.mkdir(exist_ok=True)
    (keys / "catalogue.pub").write_text(signer.pub_file_text(dev=dev), encoding="utf-8")
    monkeypatch.setattr(kb_license, "_KEYS_DIR", keys)


@pytest.fixture
def trusted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Signer:
    monkeypatch.delenv("KRELLBOT_RELEASE", raising=False)
    monkeypatch.delenv("KRELLBOT_API", raising=False)
    signer = _Signer()
    _trust_only(tmp_path, monkeypatch, signer)
    return signer


@pytest.fixture
def home(tmp_path: Path) -> Path:
    """A Krellbot home in its own folder, so the signing keys live outside it.

    Replaces the shared ``home`` fixture on purpose: the app is built with this
    path and no environment variable is read.
    """

    path = tmp_path / "home"
    path.mkdir()
    return path


# ---- the store --------------------------------------------------------------


class _FakeStore:
    """A store transport with a ``get``: answers ``answer``, or raises it."""

    def __init__(self, answer: object) -> None:
        self.answer = answer
        self.calls = 0

    def get(self, url: str, headers: dict | None = None) -> object:
        self.calls += 1
        if isinstance(self.answer, BaseException):
            raise self.answer
        return self.answer


class _FakeHttpResponse:
    """What ``urlopen`` hands back: a context manager with ``read``."""

    def __init__(self, body: bytes | BaseException) -> None:
        self._body = body

    def read(self) -> bytes:
        if isinstance(self._body, BaseException):
            raise self._body
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *_exc: object) -> bool:
        return False


class _FakeHttps:
    """Stands in for ``urlopen`` under the real ``UrllibJsonTransport``.

    ``answer`` is called with the request and returns a response or raises,
    exactly where the network would.
    """

    def __init__(self) -> None:
        self.answer = None
        self.urls: list[str] = []

    def __call__(self, req, timeout):
        self.urls.append(req.full_url)
        return self.answer(req)


def _ok(body: bytes | BaseException):
    """A response whose ``read`` returns ``body``, or raises it mid-read."""

    return lambda _req: _FakeHttpResponse(body)


def _raise(exc: BaseException):
    def answer(_req):
        raise exc

    return answer


def _http_error(code: int, body: bytes):
    def answer(req):
        raise urllib.error.HTTPError(req.full_url, code, "error", Message(), io.BytesIO(body))

    return answer


@pytest.fixture
def https(monkeypatch: pytest.MonkeyPatch) -> _FakeHttps:
    fake = _FakeHttps()
    monkeypatch.setattr(license_activation, "urlopen", fake)
    return fake


# ---- HTTP helpers -------------------------------------------------------------


def _session(app) -> list[tuple[str, str]]:
    token = app.state.krellbot.bootstrap_token
    status, _h, body, cookies = _post_json(
        app,
        "/api/v1/session/bootstrap",
        {"token": token},
        headers=[("Origin", LOOPBACK_ORIGIN)],
    )
    assert status == 200, (status, body)
    session = next(c for c in cookies if c.startswith("krellbot_session=")).split("=", 1)[1]
    return [("Origin", LOOPBACK_ORIGIN), ("Cookie", f"krellbot_session={session}")]


def _get(app, headers: list[tuple[str, str]], *, host: str = f"127.0.0.1:{TEST_PORT}") -> tuple[int, dict]:
    status, _h, body, _c = asgi_call(app, method="GET", path=CATALOGUE_PATH, headers=[("Host", host), *headers])
    return status, json.loads(body)


def _app_with(home: Path, transport: object):
    app = _build_app(home)
    app.state.krellbot.catalogue_transport = transport
    return app, _session(app)


def _envelope_file(home: Path) -> Path:
    return home / KEPT_ENVELOPE


def _kept_files(home: Path) -> list[Path]:
    return [_envelope_file(home), kb_license.catalogue_cache_path(home)]


def _snapshot(paths: list[Path]) -> dict[Path, object]:
    """Bytes, inode and mtime of each file, so a rewrite with the same bytes still shows."""

    state: dict[Path, object] = {}
    for path in paths:
        if path.is_dir():
            state[path] = "directory"
        elif path.exists():
            info = path.stat()
            state[path] = (path.read_bytes(), info.st_ino, info.st_mtime_ns)
        else:
            state[path] = None
    return state


def _seconds(iso: str) -> int:
    return int(datetime.strptime(iso, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp())


def _keep_a_verified_copy(
    app, headers, store: _FakeStore, signer: _Signer, document: dict = CATALOGUE_V1
) -> tuple[int, int]:
    """One good answer from the store; returns the seconds it was verified between."""

    store.answer = signer.envelope(document)
    before = int(time.time())
    status, body = _get(app, headers)
    after = int(time.time())
    assert status == 200, body
    assert body["catalogue_version"] == document["catalogue_version"]
    assert body.get("stale", False) is False
    assert "verified_at" not in body
    return before, after


def _verified_within(body: dict, window: tuple[int, int]) -> bool:
    return window[0] <= _seconds(body["verified_at"]) <= window[1]


def _fail_writes_to(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    """Make every atomic write to a file called ``name`` fail as a full disk would."""

    write = kb_paths.atomic_write

    def disk_full(path, data, mode=0o600):
        if Path(path).name == name:
            raise OSError(28, "No space left on device")
        write(path, data, mode)

    monkeypatch.setattr(kb_paths, "atomic_write", disk_full)


def _get_recording(app, headers, log: list[str], on_body_sent=None) -> tuple[int, dict]:
    """GET the catalogue, appending ``response_sent`` to ``log`` once the last body part goes out."""

    received = {"done": False}
    captured: dict = {"status": 500, "body": bytearray()}

    async def receive():
        if received["done"]:
            await asyncio.sleep(3600)
        received["done"] = True
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        if message["type"] == "http.response.start":
            captured["status"] = int(message["status"])
        elif message["type"] == "http.response.body":
            captured["body"] += message.get("body", b"")
            if not message.get("more_body", False):
                log.append("response_sent")
                if on_body_sent is not None:
                    on_body_sent()

    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": CATALOGUE_PATH,
        "raw_path": CATALOGUE_PATH.encode("ascii"),
        "query_string": b"",
        "server": ("127.0.0.1", 0),
        "client": ("127.0.0.1", 12345),
        "headers": _ascii_headers([("Host", f"127.0.0.1:{TEST_PORT}"), *headers]),
        "root_path": "",
    }
    asyncio.run(app(scope, receive, send))
    return captured["status"], json.loads(bytes(captured["body"]))


# ---- fresh answers --------------------------------------------------------------


def test_a_fresh_answer_is_verified_kept_beside_the_cache_and_not_marked_stale(home, trusted) -> None:
    store = _FakeStore(trusted.envelope(CATALOGUE_V1))
    app, headers = _app_with(home, store)

    before = int(time.time())
    status, body = _get(app, headers)
    after = int(time.time())

    assert status == 200, body
    assert set(body) == {"schema_version", "catalogue_version", "updated", "packs"}  # as before: no marker
    assert body["catalogue_version"] == "1"
    assert body["updated"] == "2026-11-15T00:00:00Z"
    assert [row["id"] for row in body["packs"]] == ["free-dual-ma", "paid-triple-stack"]

    assert pack_library.catalogue_envelope_path(home) == _envelope_file(home)
    kept = json.loads(_envelope_file(home).read_text(encoding="utf-8"))
    assert set(kept) == {"schema_version", "payload", "sig", "verified_at"}
    assert kept["schema_version"] == "1"
    assert (kept["payload"], kept["sig"]) == (store.answer["payload"], store.answer["sig"])
    assert before <= kept["verified_at"] <= after
    assert kb_license.read_catalogue_cache(home)["catalogue_version"] == "1"


def test_refresh_keeps_the_signed_envelope_it_verified(home, trusted) -> None:
    envelope = trusted.envelope(CATALOGUE_V1)

    document = pack_library.refresh_catalogue(home, transport=_FakeStore(envelope))

    assert document["catalogue_version"] == "1"
    kept = json.loads(_envelope_file(home).read_text(encoding="utf-8"))
    assert (kept["payload"], kept["sig"]) == (envelope["payload"], envelope["sig"])
    assert kb_license.verify_catalogue(kept["payload"].encode("utf-8"), kept["sig"]) == document
    assert kb_license.read_catalogue_cache(home) == document


def test_refresh_that_is_refused_leaves_the_kept_envelope_alone(home, trusted) -> None:
    pack_library.refresh_catalogue(home, transport=_FakeStore(trusted.envelope(CATALOGUE_V1)))
    files = _snapshot(_kept_files(home))

    with pytest.raises(ValueError, match="license signature rejected"):
        pack_library.refresh_catalogue(home, transport=_FakeStore(_tampered(trusted)))
    with pytest.raises(TypeError, match="license signature rejected"):
        pack_library.refresh_catalogue(home, transport=_FakeStore({"error": "maintenance"}))
    with pytest.raises(OSError, match="refused"):
        pack_library.refresh_catalogue(home, transport=_FakeStore(ConnectionRefusedError(111, "refused")))

    assert _snapshot(_kept_files(home)) == files


# ---- the store gives no signed envelope ---------------------------------------------

_HOMEPAGE = b"<!doctype html><html><head><title>Krellbot</title></head><body>Welcome</body></html>"

STORE_GIVES_NO_ENVELOPE_OVER_HTTPS = {
    "connection refused": _raise(urllib.error.URLError(ConnectionRefusedError(111, "Connection refused"))),
    "name does not resolve": _raise(urllib.error.URLError(OSError(-2, "Name or service not known"))),
    "certificate does not verify": _raise(
        urllib.error.URLError(ssl.SSLCertVerificationError(1, "certificate verify failed"))
    ),
    "timeout before an answer": _raise(TimeoutError("timed out")),
    "timeout while reading": _ok(TimeoutError("The read operation timed out")),
    "connection cut while reading": _ok(http.client.IncompleteRead(b'{"payload":"{\\"cat')),
    "HTTP 503 with an HTML page": _http_error(503, b"<html><body>Service Unavailable</body></html>"),
    "HTTP 500 with a JSON error": _http_error(500, b'{"error":"internal"}'),
    "HTTP 404 with no body": _http_error(404, b""),
    "HTTP 200 with the homepage HTML": _ok(_HOMEPAGE),
    "HTTP 200 with bytes that are not UTF-8": _ok(b"\xff\xfe\xfd"),
    "HTTP 200 with a JSON list": _ok(b'[{"payload":"{}","sig":"AA"}]'),
    "HTTP 200 with an unsigned catalogue": _ok(json.dumps(CATALOGUE_V2).encode("utf-8")),
    "HTTP 200 with a payload that is an object": _ok(
        json.dumps({"payload": CATALOGUE_V2, "sig": "A" * 86}).encode("utf-8")
    ),
    "HTTP 200 with no signature": _ok(json.dumps({"payload": json.dumps(CATALOGUE_V2)}).encode("utf-8")),
    "HTTP 200 with a null signature": _ok(
        json.dumps({"payload": json.dumps(CATALOGUE_V2), "sig": None}).encode("utf-8")
    ),
}


@pytest.mark.parametrize("failure", sorted(STORE_GIVES_NO_ENVELOPE_OVER_HTTPS))
def test_a_store_that_gives_no_signed_envelope_serves_the_kept_copy_marked_stale(failure, home, trusted, https) -> None:
    app, headers = _app_with(home, license_activation.UrllibJsonTransport())
    https.answer = _ok(json.dumps(trusted.envelope(CATALOGUE_V1)).encode("utf-8"))
    before = int(time.time())
    status, fresh = _get(app, headers)
    after = int(time.time())
    assert status == 200, fresh
    assert fresh.get("stale", False) is False
    files = _snapshot(_kept_files(home))

    https.answer = STORE_GIVES_NO_ENVELOPE_OVER_HTTPS[failure]
    status, body = _get(app, headers)

    assert status == 200, body
    assert body["stale"] is True
    assert before <= _seconds(body["verified_at"]) <= after
    assert {key: body[key] for key in ("schema_version", "catalogue_version", "updated", "packs")} == {
        key: fresh[key] for key in ("schema_version", "catalogue_version", "updated", "packs")
    }
    assert set(body) == set(fresh) | {"stale", "verified_at"}
    assert _snapshot(_kept_files(home)) == files
    assert https.urls == [license_activation.catalogue_list_url()] * 2


STORE_ANSWERS_THAT_ARE_NOT_ENVELOPES = {
    "nothing": None,
    "a list": [{"payload": "{}", "sig": "AA"}],
    "a string": "<html></html>",
    "an empty object": {},
    "a payload with no signature": {"payload": json.dumps(CATALOGUE_V2)},
    "a signature with no payload": {"sig": "A" * 86},
    "a payload that is bytes": {"payload": b"{}", "sig": "A" * 86},
    "a signature that is a number": {"payload": json.dumps(CATALOGUE_V2), "sig": 7},
}


@pytest.mark.parametrize("answer", sorted(STORE_ANSWERS_THAT_ARE_NOT_ENVELOPES))
def test_any_answer_that_is_not_a_signed_envelope_serves_the_kept_copy(answer, home, trusted) -> None:
    store = _FakeStore(None)
    app, headers = _app_with(home, store)
    window = _keep_a_verified_copy(app, headers, store, trusted)
    files = _snapshot(_kept_files(home))

    store.answer = STORE_ANSWERS_THAT_ARE_NOT_ENVELOPES[answer]
    status, body = _get(app, headers)

    assert status == 200, body
    assert body["stale"] is True
    assert _verified_within(body, window)
    assert body["catalogue_version"] == "1"
    assert [row["id"] for row in body["packs"]] == ["free-dual-ma", "paid-triple-stack"]
    assert _snapshot(_kept_files(home)) == files


@pytest.mark.parametrize(
    "raised",
    [
        ConnectionResetError(104, "Connection reset by peer"),
        TimeoutError("timed out"),
        http.client.RemoteDisconnected("Remote end closed connection without response"),
        http.client.BadStatusLine("garbage"),
    ],
    ids=lambda exc: type(exc).__name__,
)
def test_a_transport_that_raises_serves_the_kept_copy(raised, home, trusted) -> None:
    store = _FakeStore(None)
    app, headers = _app_with(home, store)
    _keep_a_verified_copy(app, headers, store, trusted)

    store.answer = raised
    status, body = _get(app, headers)

    assert status == 200, body
    assert body["stale"] is True
    assert body["catalogue_version"] == "1"


def test_with_no_transport_set_the_https_transport_is_asked_and_its_failures_serve_the_kept_copy(
    home, trusted, https
) -> None:
    app, headers = _app_with(home, None)
    https.answer = _ok(json.dumps(trusted.envelope(CATALOGUE_V1)).encode("utf-8"))
    assert _get(app, headers)[1].get("stale", False) is False

    https.answer = _ok(_HOMEPAGE)
    status, body = _get(app, headers)

    assert status == 200, body
    assert (body["stale"], body["catalogue_version"]) == (True, "1")
    assert https.urls == [license_activation.catalogue_list_url()] * 2


class _PostOnlyStore:
    """A store transport with ``post`` and no ``get``, which ``fetch_catalogue`` also accepts."""

    def __init__(self, answer: object) -> None:
        self.answer = answer
        self.posts: list[tuple[str, dict, dict]] = []

    def post(self, url: str, body: dict, headers: dict) -> object:
        self.posts.append((url, body, headers))
        if isinstance(self.answer, BaseException):
            raise self.answer
        return self.answer


def test_a_transport_with_only_post_is_asked_with_post_and_its_failures_serve_the_kept_copy(home, trusted) -> None:
    store = _PostOnlyStore(trusted.envelope(CATALOGUE_V1))
    app, headers = _app_with(home, store)
    status, body = _get(app, headers)
    assert status == 200 and body.get("stale", False) is False

    store.answer = ConnectionRefusedError(111, "Connection refused")
    status, body = _get(app, headers)

    assert status == 200, body
    assert (body["stale"], body["catalogue_version"]) == (True, "1")
    assert [post[1] for post in store.posts] == [{}, {}]

    store.answer = _tampered(trusted)
    status, body = _get(app, headers)
    assert status == 200, body
    assert (body["stale"], body["catalogue_version"]) == (True, "1")
    assert len(store.posts) == 3


def test_a_verified_answer_the_cache_cannot_hold_serves_the_kept_copy(home, trusted, monkeypatch) -> None:
    store = _FakeStore(None)
    app, headers = _app_with(home, store)
    window = _keep_a_verified_copy(app, headers, store, trusted, CATALOGUE_V1)
    files = _snapshot(_kept_files(home))

    _fail_writes_to(monkeypatch, kb_license.catalogue_cache_path(home).name)
    store.answer = trusted.envelope(CATALOGUE_V2)
    status, body = _get(app, headers)

    assert status == 200, body
    assert (body["stale"], body["catalogue_version"]) == (True, "1")
    assert _verified_within(body, window)
    assert _snapshot(_kept_files(home)) == files


def test_a_verified_answer_with_no_copy_and_a_full_disk_is_unreachable(home, trusted, monkeypatch) -> None:
    store = _FakeStore(trusted.envelope(CATALOGUE_V1))
    app, headers = _app_with(home, store)
    cache = kb_license.catalogue_cache_path(home)
    _fail_writes_to(monkeypatch, cache.name)

    assert _get(app, headers) == (502, {"detail": "catalogue unreachable"})
    assert store.calls == 1
    assert not cache.exists()
    assert not _envelope_file(home).exists()


def test_a_verified_answer_is_served_fresh_when_only_its_envelope_cannot_be_kept(
    home, trusted, monkeypatch, caplog
) -> None:
    store = _FakeStore(None)
    app, headers = _app_with(home, store)
    _keep_a_verified_copy(app, headers, store, trusted, CATALOGUE_V1)
    kept = _snapshot([_envelope_file(home)])

    _fail_writes_to(monkeypatch, KEPT_ENVELOPE.name)
    with caplog.at_level(logging.DEBUG):
        _keep_a_verified_copy(app, headers, store, trusted, CATALOGUE_V2)

    assert kb_license.read_catalogue_cache(home)["catalogue_version"] == "2"
    assert _snapshot([_envelope_file(home)]) == kept
    # One line, naming the error's class and nothing else it carried: no path,
    # no payload or signature, no error text, no traceback.
    lines = [record for record in caplog.records if record.name.startswith("krellbot")]
    assert len(lines) == 1, [record.getMessage() for record in lines]
    assert lines[0].levelno == logging.WARNING
    assert lines[0].exc_info is None
    message = lines[0].getMessage()
    assert "OSError" in message
    for withheld in (str(home), KEPT_ENVELOPE.name, store.answer["payload"], store.answer["sig"], "No space left"):
        assert withheld not in message


FAILING_ANSWERS = {
    "the store cannot be reached": (lambda _signer: ConnectionRefusedError(111, "Connection refused"), "unreachable"),
    "an answer that is not an envelope": (lambda _signer: {"error": "maintenance"}, "unreachable"),
    "an envelope that fails verification": (lambda signer: _tampered(signer), "signature rejected"),
}


@pytest.mark.parametrize("answer", sorted(FAILING_ANSWERS))
def test_a_kept_copy_older_than_the_cache_is_never_served(answer, home, trusted, monkeypatch) -> None:
    """The last verified answer rewrote ``catalogue.json`` but its envelope could not be kept.

    The kept copy then lists what Install no longer acts on (another version,
    a pack it would refuse), so it is not served.
    """

    store = _FakeStore(None)
    app, headers = _app_with(home, store)
    _keep_a_verified_copy(app, headers, store, trusted, CATALOGUE_V1)
    with monkeypatch.context() as patch:
        _fail_writes_to(patch, KEPT_ENVELOPE.name)
        _keep_a_verified_copy(app, headers, store, trusted, CATALOGUE_V2)
    files = _snapshot(_kept_files(home))
    make, detail = FAILING_ANSWERS[answer]

    store.answer = make(trusted)
    status, body = _get(app, headers)

    assert (status, body) == (502, {"detail": f"catalogue {detail}"})
    assert _snapshot(_kept_files(home)) == files


def test_an_error_before_the_store_is_asked_is_not_taken_for_an_outage(home, trusted, monkeypatch) -> None:
    pack_library.refresh_catalogue(home, transport=_FakeStore(trusted.envelope(CATALOGUE_V1)))
    store = _FakeStore(ConnectionRefusedError(111, "Connection refused"))

    def broken_fetch(home, *, transport=None, url=None):
        raise RuntimeError("not the store")

    monkeypatch.setattr(license_activation, "fetch_catalogue", broken_fetch)

    with pytest.raises(RuntimeError, match="not the store"):
        pack_library.browse_catalogue(home, transport=store)
    assert store.calls == 0


@pytest.mark.parametrize("failure", sorted(STORE_GIVES_NO_ENVELOPE_OVER_HTTPS))
def test_with_no_verified_copy_the_same_failures_are_502_unreachable(failure, home, trusted, https) -> None:
    app, headers = _app_with(home, license_activation.UrllibJsonTransport())
    https.answer = STORE_GIVES_NO_ENVELOPE_OVER_HTTPS[failure]

    status, body = _get(app, headers)

    assert status == 502, body
    assert body == {"detail": "catalogue unreachable"}
    assert _snapshot(_kept_files(home)) == {path: None for path in _kept_files(home)}


# ---- the store answers a signed envelope that fails verification ----------------------


def _tampered(signer: _Signer) -> dict:
    envelope = signer.envelope(CATALOGUE_V2)
    envelope["payload"] = envelope["payload"].replace("free-dual-ma", "evil-dual-ma", 1)
    return envelope


REFUSED_ENVELOPES = {
    "a payload changed after signing": lambda signer, _other: _tampered(signer),
    "a zeroed signature": lambda signer, _other: {**signer.envelope(CATALOGUE_V2), "sig": "AA" * 43},
    "a signature that is not base64url": lambda signer, _other: {**signer.envelope(CATALOGUE_V2), "sig": "!!"},
    "an empty signature": lambda signer, _other: {**signer.envelope(CATALOGUE_V2), "sig": ""},
    "a key the engine does not trust": lambda _signer, other: other.envelope(CATALOGUE_V2),
    "a signed tier that is neither free nor paid": lambda signer, _other: signer.envelope(
        {"catalogue_version": "2", "packs": [{"id": "free-dual-ma", "tier": "trial"}]}
    ),
    "a signed payload with no catalogue version": lambda signer, _other: signer.envelope({"packs": []}),
    "a signed payload that is a list": lambda signer, _other: signer.envelope([CATALOGUE_V2]),
    "a payload that is not JSON": lambda signer, _other: {"payload": "not json", "sig": "AA" * 43},
}


@pytest.mark.parametrize("refused", sorted(REFUSED_ENVELOPES))
def test_a_signed_envelope_that_fails_verification_serves_the_kept_copy_and_writes_nothing(
    refused, home, trusted
) -> None:
    store = _FakeStore(None)
    app, headers = _app_with(home, store)
    window = _keep_a_verified_copy(app, headers, store, trusted)
    files = _snapshot(_kept_files(home))

    store.answer = REFUSED_ENVELOPES[refused](trusted, _Signer())
    status, body = _get(app, headers)

    assert status == 200, body
    assert body["stale"] is True
    assert _verified_within(body, window)
    # The kept list, not the refused one (which is catalogue 2, or names evil-dual-ma).
    assert body["catalogue_version"] == "1"
    assert [row["id"] for row in body["packs"]] == ["free-dual-ma", "paid-triple-stack"]
    assert _snapshot(_kept_files(home)) == files


@pytest.mark.parametrize("refused", sorted(REFUSED_ENVELOPES))
def test_a_refused_envelope_with_no_kept_copy_is_502_rejected(refused, home, trusted) -> None:
    app, headers = _app_with(home, _FakeStore(REFUSED_ENVELOPES[refused](trusted, _Signer())))

    status, body = _get(app, headers)

    assert status == 502, body
    assert body == {"detail": "catalogue signature rejected"}
    assert _snapshot(_kept_files(home)) == {path: None for path in _kept_files(home)}


KEPT_COPY_THAT_CANNOT_BE_SERVED = {
    "a kept copy that does not verify": lambda home: _rewrite(_envelope_file(home), _set("sig", "AA" * 43)),
    "a cache that lists something else": lambda home: kb_license.write_catalogue_cache(home, CATALOGUE_V2),
    "no cache": lambda home: kb_license.catalogue_cache_path(home).unlink(),
}


@pytest.mark.parametrize("refused", sorted(REFUSED_ENVELOPES))
@pytest.mark.parametrize("kept", sorted(KEPT_COPY_THAT_CANNOT_BE_SERVED))
def test_a_refused_envelope_with_a_kept_copy_that_cannot_be_served_is_502_rejected(
    kept, refused, home, trusted
) -> None:
    store = _FakeStore(None)
    app, headers = _app_with(home, store)
    _keep_a_verified_copy(app, headers, store, trusted)
    KEPT_COPY_THAT_CANNOT_BE_SERVED[kept](home)
    files = _snapshot(_kept_files(home))

    store.answer = REFUSED_ENVELOPES[refused](trusted, _Signer())
    status, body = _get(app, headers)

    assert (status, body) == (502, {"detail": "catalogue signature rejected"})
    assert _snapshot(_kept_files(home)) == files


# ---- the kept copy must verify again before it is served --------------------------------


def _rewrite(path: Path, change) -> None:
    kept = json.loads(path.read_text(encoding="utf-8"))
    change(kept)
    path.write_text(json.dumps(kept), encoding="utf-8")


def _set(key: str, value: object):
    return lambda kept: kept.__setitem__(key, value)


def _resigned(signer: _Signer, document: object):
    def change(kept: dict) -> None:
        kept.update(signer.envelope(document))

    return change


def _replace_with_directory(path: Path) -> None:
    path.unlink()
    path.mkdir()


KEPT_COPY_DAMAGE = {
    "a paid tier edited to free": lambda path, _t, _o: _rewrite(
        path, lambda kept: kept.__setitem__("payload", kept["payload"].replace('"paid"', '"free"'))
    ),
    "a pack added to the payload": lambda path, _t, _o: _rewrite(
        path,
        lambda kept: kept.__setitem__(
            "payload", kept["payload"].replace('"packs":[', '"packs":[{"id":"evil","tier":"free"},', 1)
        ),
    ),
    "a signature from another key": lambda path, _t, other: _rewrite(path, _resigned(other, CATALOGUE_V1)),
    "a zeroed signature": lambda path, _t, _o: _rewrite(path, _set("sig", "AA" * 43)),
    "a signed payload of the wrong schema": lambda path, trusted, _o: _rewrite(
        path, _resigned(trusted, {"catalogue_version": "1", "packs": [{"id": "free-dual-ma", "tier": "trial"}]})
    ),
    "a signed payload that is a list": lambda path, trusted, _o: _rewrite(path, _resigned(trusted, [CATALOGUE_V1])),
    "truncated": lambda path, _t, _o: path.write_bytes(path.read_bytes()[: len(path.read_bytes()) // 2]),
    "emptied": lambda path, _t, _o: path.write_bytes(b""),
    "bytes that are not UTF-8": lambda path, _t, _o: path.write_bytes(b"\xff\xfe" + path.read_bytes()),
    "not JSON": lambda path, _t, _o: path.write_text("{not json", encoding="utf-8"),
    "JSON that is a list": lambda path, _t, _o: path.write_text("[]", encoding="utf-8"),
    "deeply nested JSON": lambda path, _t, _o: path.write_text("[" * 100_000 + "]" * 100_000, encoding="utf-8"),
    "no signature": lambda path, _t, _o: _rewrite(path, lambda kept: kept.pop("sig")),
    "no payload": lambda path, _t, _o: _rewrite(path, lambda kept: kept.pop("payload")),
    "a signature that is a number": lambda path, _t, _o: _rewrite(path, _set("sig", 7)),
    "an unknown schema version": lambda path, _t, _o: _rewrite(path, _set("schema_version", "2")),
    "no verified time": lambda path, _t, _o: _rewrite(path, lambda kept: kept.pop("verified_at")),
    "a verified time that is text": lambda path, _t, _o: _rewrite(path, _set("verified_at", "yesterday")),
    "a verified time that is true": lambda path, _t, _o: _rewrite(path, _set("verified_at", True)),
    "a verified time before 1970": lambda path, _t, _o: _rewrite(path, _set("verified_at", -1)),
    "a verified time past year 9999": lambda path, _t, _o: _rewrite(path, _set("verified_at", 10**12)),
    "a directory in its place": lambda path, _t, _o: _replace_with_directory(path),
    "removed, leaving only the unsigned cache": lambda path, _t, _o: path.unlink(),
}


@pytest.mark.parametrize("damage", sorted(KEPT_COPY_DAMAGE))
def test_a_kept_copy_that_does_not_verify_now_is_never_served(damage, home, trusted) -> None:
    store = _FakeStore(None)
    app, headers = _app_with(home, store)
    _keep_a_verified_copy(app, headers, store, trusted)
    KEPT_COPY_DAMAGE[damage](_envelope_file(home), trusted, _Signer())
    files = _snapshot(_kept_files(home))

    store.answer = ConnectionRefusedError(111, "Connection refused")
    status, body = _get(app, headers)

    assert status == 502, body
    assert body == {"detail": "catalogue unreachable"}
    assert _snapshot(_kept_files(home)) == files


@pytest.mark.parametrize("damage", sorted(KEPT_COPY_DAMAGE))
def test_a_damaged_kept_copy_never_stops_a_verified_answer(damage, home, trusted) -> None:
    store = _FakeStore(None)
    app, headers = _app_with(home, store)
    _keep_a_verified_copy(app, headers, store, trusted, CATALOGUE_V1)
    KEPT_COPY_DAMAGE[damage](_envelope_file(home), trusted, _Signer())

    window = _keep_a_verified_copy(app, headers, store, trusted, CATALOGUE_V2)
    assert kb_license.read_catalogue_cache(home)["catalogue_version"] == "2"

    store.answer = ConnectionRefusedError(111, "Connection refused")
    status, body = _get(app, headers)
    if _envelope_file(home).is_dir():  # nothing can be kept there while the directory stays
        assert (status, body) == (502, {"detail": "catalogue unreachable"})
    else:  # the verified answer replaced the damaged copy
        assert status == 200, body
        assert (body["stale"], body["catalogue_version"]) == (True, "2")
        assert _verified_within(body, window)


def test_a_kept_copy_signed_by_a_key_the_engine_no_longer_trusts_is_never_served(
    home, trusted, tmp_path, monkeypatch
) -> None:
    store = _FakeStore(None)
    app, headers = _app_with(home, store)
    _keep_a_verified_copy(app, headers, store, trusted)
    files = _snapshot(_kept_files(home))

    _trust_only(tmp_path, monkeypatch, _Signer())  # the key was rotated
    store.answer = ConnectionRefusedError(111, "Connection refused")
    status, body = _get(app, headers)

    assert status == 502, body
    assert body == {"detail": "catalogue unreachable"}
    assert _snapshot(_kept_files(home)) == files

    _trust_only(tmp_path, monkeypatch, trusted)  # the same copy verifies again under its key
    status, body = _get(app, headers)
    assert status == 200, body
    assert body["stale"] is True


def test_a_kept_copy_signed_with_a_development_key_is_not_served_in_release_mode(
    home, trusted, tmp_path, monkeypatch
) -> None:
    store = _FakeStore(None)
    app, headers = _app_with(home, store)
    _keep_a_verified_copy(app, headers, store, trusted)
    files = _snapshot(_kept_files(home))

    monkeypatch.setenv("KRELLBOT_RELEASE", "1")
    store.answer = ConnectionRefusedError(111, "Connection refused")
    status, body = _get(app, headers)

    assert status == 502, body
    assert body == {"detail": "catalogue unreachable"}
    assert _snapshot(_kept_files(home)) == files

    _trust_only(tmp_path, monkeypatch, trusted, dev=False)  # the same key, not marked DEV
    status, body = _get(app, headers)
    assert status == 200, body
    assert body["stale"] is True


def test_the_unsigned_catalogue_cache_alone_is_never_served_as_a_verified_copy(home, trusted) -> None:
    kb_license.write_catalogue_cache(home, CATALOGUE_V1)  # what an earlier build left: no signature
    files = _snapshot(_kept_files(home))
    app, headers = _app_with(home, _FakeStore(ConnectionRefusedError(111, "Connection refused")))

    status, body = _get(app, headers)

    assert status == 502, body
    assert body == {"detail": "catalogue unreachable"}
    assert _snapshot(_kept_files(home)) == files


# ---- the kept copy must list what catalogue.json lists --------------------------------------

# Each edit changes the catalogue that ``read_catalogue_cache`` gives the
# readers of ``catalogue.json``. Install looks a pack up by its exact id,
# refuses a paid one, records its version and permissions in order, and takes
# the first entry with an id; the evidence view reads the digests; the agent
# ``catalogue`` tool lists the rows in order. Packs would show the kept copy
# instead: a list on screen other than the one acted on.
CACHE_LISTS_SOMETHING_ELSE = {
    "a paid pack's tier": lambda doc: doc["packs"][1].__setitem__("tier", "free"),
    "a free pack's tier": lambda doc: doc["packs"][0].__setitem__("tier", "paid"),
    "a version": lambda doc: doc["packs"][0].__setitem__("version", "9.9.9"),
    "a version removed": lambda doc: doc["packs"][2].pop("version"),
    "a permission added": lambda doc: doc["packs"][0]["permissions"].append("trade"),
    "a permission removed": lambda doc: doc["packs"][1]["permissions"].clear(),
    "the permissions in another order": lambda doc: doc["packs"][0]["permissions"].reverse(),
    "a pack_sha256": lambda doc: doc["packs"][0].__setitem__("pack_sha256", "c" * 64),
    "an evidence_sha256": lambda doc: doc["packs"][0].__setitem__("evidence_sha256", "c" * 64),
    "a pack_sha256 removed": lambda doc: doc["packs"][0].pop("pack_sha256"),
    "a pack_sha256 added": lambda doc: doc["packs"][1].__setitem__("pack_sha256", "d" * 64),
    "an id's letter case": lambda doc: doc["packs"][0].__setitem__("id", "Free-Dual-MA"),
    "a pack removed": lambda doc: doc["packs"].pop(1),
    "a pack added": lambda doc: doc["packs"].append({"id": "free-extra", "tier": "free", "permissions": []}),
    # Install would now take the paid pack's first entry, which says free.
    "the same pack listed twice": lambda doc: doc["packs"].insert(1, {**doc["packs"][1], "tier": "free"}),
    "the packs in another order": lambda doc: doc["packs"].reverse(),
    "the catalogue version": lambda doc: doc.__setitem__("catalogue_version", "4"),
    "the updated date": lambda doc: doc.__setitem__("updated", "2026-12-06T00:00:00Z"),
    "the updated date removed": lambda doc: doc.pop("updated"),
    "a label": lambda doc: doc["packs"][1].__setitem__("label", "Triple Stack Pro"),
    "a description added": lambda doc: doc["packs"][2].__setitem__("description", "A grid"),
}


@pytest.mark.parametrize("edit", sorted(CACHE_LISTS_SOMETHING_ELSE))
def test_a_kept_copy_whose_catalogue_differs_from_the_cache_is_never_served(edit, home, trusted) -> None:
    store = _FakeStore(None)
    app, headers = _app_with(home, store)
    _keep_a_verified_copy(app, headers, store, trusted, CATALOGUE_WITH_DIGESTS)
    cached = kb_license.read_catalogue_cache(home)
    edited = json.loads(json.dumps(cached))
    CACHE_LISTS_SOMETHING_ELSE[edit](edited)
    kb_license.write_catalogue_cache(home, edited)
    assert kb_license.read_catalogue_cache(home) == edited != cached  # the edit is what readers now see
    files = _snapshot(_kept_files(home))

    store.answer = ConnectionRefusedError(111, "Connection refused")
    status, body = _get(app, headers)

    assert (status, body) == (502, {"detail": "catalogue unreachable"})
    assert _snapshot(_kept_files(home)) == files


def _the_same_catalogue_in_another_form(document: dict) -> str:
    """``document`` as an earlier build or a text editor might leave it.

    Other key order, indents, raw UTF-8 instead of escapes, unknown fields,
    null for an absent field, a digest that is not 64 lowercase hex, and no
    ``permissions`` where they were empty: none of it reaches a reader.
    """

    packs = []
    for row in document["packs"]:
        other = {key: row[key] for key in reversed(list(row))}
        if other.get("permissions") == []:
            del other["permissions"]
        other.setdefault("description", None)
        other.setdefault("pack_sha256", "NOT-A-DIGEST")
        other["rating"] = 5
        packs.append(other)
    other_form = {"packs": packs, "signed_by": "nobody", **{k: v for k, v in document.items() if k != "packs"}}
    return json.dumps(other_form, indent=2, ensure_ascii=False)


def test_a_cache_that_lists_the_same_in_another_form_still_serves_the_kept_copy(home, trusted) -> None:
    store = _FakeStore(None)
    app, headers = _app_with(home, store)
    window = _keep_a_verified_copy(app, headers, store, trusted, CATALOGUE_WITH_DIGESTS)
    cached = kb_license.read_catalogue_cache(home)
    other_form = _the_same_catalogue_in_another_form(cached)
    kb_license.catalogue_cache_path(home).write_text(other_form, encoding="utf-8")
    assert json.loads(other_form) != cached
    assert kb_license.read_catalogue_cache(home) == cached  # every reader acts on the same catalogue
    files = _snapshot(_kept_files(home))

    for answer in (ConnectionRefusedError(111, "Connection refused"), {"error": "maintenance"}, _tampered(trusted)):
        store.answer = answer
        status, body = _get(app, headers)

        assert status == 200, body
        assert body["stale"] is True
        assert _verified_within(body, window)
        assert body["packs"] == cached["packs"]
    assert _snapshot(_kept_files(home)) == files  # served as it is: neither file is rewritten


CACHE_THAT_CANNOT_BE_READ = {
    "missing": lambda path: path.unlink(),
    "a directory in its place": _replace_with_directory,
    "emptied": lambda path: path.write_bytes(b""),
    "not JSON": lambda path: path.write_text("{not json", encoding="utf-8"),
    "bytes that are not UTF-8": lambda path: path.write_bytes(b"\xff\xfe" + path.read_bytes()),
    "JSON that is a list": lambda path: path.write_text("[]", encoding="utf-8"),
    "packs that are not a list": lambda path: path.write_text('{"catalogue_version":"1","packs":{}}', encoding="utf-8"),
    "a pack that is not an object": lambda path: path.write_text(
        '{"catalogue_version":"1","packs":[7]}', encoding="utf-8"
    ),
    "a tier that is neither free nor paid": lambda path: path.write_text(
        '{"catalogue_version":"1","packs":[{"id":"free-dual-ma","tier":"trial"}]}', encoding="utf-8"
    ),
    "deeply nested JSON": lambda path: path.write_text("[" * 100_000 + "]" * 100_000, encoding="utf-8"),
}


@pytest.mark.parametrize("damage", sorted(CACHE_THAT_CANNOT_BE_READ))
@pytest.mark.parametrize(
    ("answer", "detail"),
    [("the store cannot be reached", "catalogue unreachable"), ("a refused envelope", "catalogue signature rejected")],
)
def test_a_kept_copy_is_never_served_without_a_cache_that_lists_the_same(answer, detail, damage, home, trusted) -> None:
    store = _FakeStore(None)
    app, headers = _app_with(home, store)
    _keep_a_verified_copy(app, headers, store, trusted)
    kept = json.loads(_envelope_file(home).read_text(encoding="utf-8"))
    assert kb_license.verify_catalogue(kept["payload"].encode("utf-8"), kept["sig"]) == CATALOGUE_V1  # it verifies
    CACHE_THAT_CANNOT_BE_READ[damage](kb_license.catalogue_cache_path(home))
    files = _snapshot(_kept_files(home))

    store.answer = (
        ConnectionRefusedError(111, "Connection refused") if answer.startswith("the store") else _tampered(trusted)
    )
    status, body = _get(app, headers)

    assert (status, body) == (502, {"detail": detail})
    assert _snapshot(_kept_files(home)) == files


# ---- the kept envelope is the payload as the store signed it -------------------------------


def test_the_kept_envelope_is_the_payload_exactly_as_the_store_signed_it(home, trusted, https) -> None:
    # Raw UTF-8, two-space indents and the store's own key order: not the
    # canonical ASCII form, and still validly signed over its UTF-8 bytes.
    payload = json.dumps(CATALOGUE_IN_OTHER_WORDS, ensure_ascii=False, indent=2)
    assert payload != json.dumps(json.loads(payload), sort_keys=True, separators=(",", ":"))
    envelope = trusted.envelope_of(payload)
    app, headers = _app_with(home, license_activation.UrllibJsonTransport())
    https.answer = _ok(json.dumps(envelope, ensure_ascii=False).encode("utf-8"))
    status, fresh = _get(app, headers)
    assert status == 200, fresh
    kept = json.loads(_envelope_file(home).read_text(encoding="utf-8"))
    assert (kept["payload"], kept["sig"]) == (payload, envelope["sig"])

    https.answer = _raise(urllib.error.URLError(ConnectionRefusedError(111, "Connection refused")))
    status, body = _get(app, headers)

    assert status == 200, body
    assert body["stale"] is True
    assert body["packs"] == fresh["packs"]
    assert [row["label"] for row in body["packs"]] == ["Moyenne mobile double — prête à l’emploi", "三重スタック"]


def test_a_stale_answer_carries_the_same_closed_rows_as_a_fresh_one(home, trusted) -> None:
    # Fields the normaliser drops (unknown keys, nulls, a digest that is not
    # lowercase hex, permissions that are not a list) and the one it fills in
    # (permissions it lacks): what the store signed is not what is served.
    signed = {
        "catalogue_version": "6",
        "updated": None,
        "signed_by": "store",
        "packs": [
            {"id": "free-dual-ma", "tier": "free", "label": None, "rating": 5, "disclosures": {"advice": False}},
            {
                "id": "paid-triple-stack",
                "tier": "paid",
                "version": "2.1.0",
                "permissions": "catalog",
                "pack_sha256": "A" * 64,
                "evidence_sha256": "b" * 64,
            },
        ],
    }
    store = _FakeStore(trusted.envelope(signed))
    app, headers = _app_with(home, store)
    status, fresh = _get(app, headers)
    assert status == 200, fresh
    closed_rows = [
        {"id": "free-dual-ma", "tier": "free", "permissions": []},
        {"id": "paid-triple-stack", "tier": "paid", "version": "2.1.0", "permissions": [], "evidence_sha256": "b" * 64},
    ]
    assert fresh["packs"] == closed_rows
    assert set(fresh) == {"schema_version", "catalogue_version", "packs"}

    store.answer = TimeoutError("timed out")
    status, body = _get(app, headers)

    assert status == 200, body
    assert body["stale"] is True
    assert body["packs"] == closed_rows
    assert set(body) == {"schema_version", "catalogue_version", "packs", "stale", "verified_at"}


# ---- a later verified answer replaces the kept copy ---------------------------------------


def test_a_later_verified_answer_replaces_the_kept_copy_and_is_served_fresh(home, trusted) -> None:
    store = _FakeStore(None)
    app, headers = _app_with(home, store)
    first = _keep_a_verified_copy(app, headers, store, trusted, CATALOGUE_V1)

    store.answer = OSError("license check unreachable")
    status, body = _get(app, headers)
    assert status == 200, body
    assert (body["stale"], body["catalogue_version"]) == (True, "1")
    assert _verified_within(body, first)

    second = _keep_a_verified_copy(app, headers, store, trusted, CATALOGUE_V2)
    assert second[0] >= first[0]
    assert kb_license.read_catalogue_cache(home)["catalogue_version"] == "2"

    store.answer = OSError("license check unreachable")
    status, body = _get(app, headers)
    assert status == 200, body
    assert (body["stale"], body["catalogue_version"]) == (True, "2")
    assert _verified_within(body, second)
    assert [row["version"] for row in body["packs"]] == ["1.1.0"]


@pytest.fixture
def local_time_far_from_utc():
    """Sets this process's local time zone to UTC+05:45 where the platform allows it.

    A time that must be UTC then cannot pass by being local time on a computer
    whose zone is UTC. Windows cannot change the zone in-process; there the
    computer's own zone stays.
    """

    if not hasattr(time, "tzset"):
        yield
        return
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("TZ", "KRL-05:45")  # POSIX form: no time zone database needed
        time.tzset()
        yield
    time.tzset()


def test_browse_reports_fresh_and_stale_answers_with_the_time_the_copy_was_verified(
    home, trusted, local_time_far_from_utc
) -> None:
    fresh = pack_library.browse_catalogue(home, transport=_FakeStore(trusted.envelope(CATALOGUE_V1)), now=1_800_000_000)
    assert (fresh.stale, fresh.verified_at) == (False, None)
    assert fresh.document["catalogue_version"] == "1"

    for answer in (TimeoutError(), {"error": "maintenance"}, _tampered(trusted)):
        stale = pack_library.browse_catalogue(home, transport=_FakeStore(answer), now=1_800_000_500)
        assert (stale.stale, stale.verified_at) == (True, "2027-01-15T08:00:00Z")
        assert stale.document == fresh.document == kb_license.read_catalogue_cache(home)

    empty = home.parent / "empty-home"
    empty.mkdir()
    with pytest.raises(pack_library.CatalogueUnavailable) as refused:
        pack_library.browse_catalogue(empty, transport=_FakeStore(_tampered(trusted)), now=1_800_000_900)
    assert refused.value.code == "rejected"
    for answer in (TimeoutError(), {"error": "maintenance"}):
        with pytest.raises(pack_library.CatalogueUnavailable) as unreachable:
            pack_library.browse_catalogue(empty, transport=_FakeStore(answer))
        assert unreachable.value.code == "unreachable"


# ---- the gate, telemetry and installed packs ----------------------------------------------


def test_the_kept_copy_is_behind_the_same_session_origin_and_host_checks(home, trusted) -> None:
    store = _FakeStore(None)
    app, headers = _app_with(home, store)
    _keep_a_verified_copy(app, headers, store, trusted)
    store.answer = ConnectionRefusedError(111, "Connection refused")
    calls = store.calls

    assert _get(app, []) == (403, {"detail": "session required"})
    assert _get(app, [("Origin", LOOPBACK_ORIGIN), ("Cookie", "krellbot_session=invented")]) == (
        403,
        {"detail": "session required"},
    )
    cookie = [header for header in headers if header[0] == "Cookie"]
    assert _get(app, [("Origin", "https://evil.example"), *cookie]) == (403, {"detail": "origin not loopback"})
    assert _get(app, headers, host="evil.example") == (403, {"detail": "loopback only"})
    assert store.calls == calls

    status, body = _get(app, headers)
    assert status == 200 and body["stale"] is True


class _SpyTelemetry:
    def __init__(self) -> None:
        self.bodies: list[bytes] = []

    def post(self, url: str, body: bytes, headers: dict) -> bytes:
        self.bodies.append(body)
        return b"{}"


def test_a_stale_view_sends_no_telemetry_without_consent(home, trusted) -> None:
    store = _FakeStore(None)
    app, headers = _app_with(home, store)
    spy = _SpyTelemetry()
    app.state.krellbot.telemetry_transport = spy
    _keep_a_verified_copy(app, headers, store, trusted)
    assert kb_telemetry.is_enabled(home) is False

    store.answer = ConnectionRefusedError(111, "Connection refused")
    status, body = _get(app, headers)

    assert status == 200 and body["stale"] is True
    assert spy.bodies == []


class _OrderedTelemetry:
    """Appends each funnel event to the shared log as it is posted."""

    def __init__(self, log: list[str]) -> None:
        self.log = log

    def post(self, url: str, body: bytes, headers: dict) -> bytes:
        self.log.append(json.loads(body.decode("utf-8"))["event"])
        return b"{}"


VIEWS = {
    "the store's list": (lambda signer: signer.envelope(CATALOGUE_V1), ["response_sent", "view"]),
    "the kept copy": (lambda _signer: ConnectionRefusedError(111, "Connection refused"), ["response_sent", "view"]),
    "a 502": (lambda _signer: {"error": "maintenance"}, ["response_sent"]),
}


@pytest.mark.parametrize("view", sorted(VIEWS))
def test_a_catalogue_view_is_sent_after_the_response_and_only_with_consent(view, home, trusted, monkeypatch) -> None:
    monkeypatch.setenv("KRELLBOT_HOME", str(home))
    store = _FakeStore(None)
    app, headers = _app_with(home, store)
    log: list[str] = []
    app.state.krellbot.telemetry_transport = _OrderedTelemetry(log)
    make, sent = VIEWS[view]
    if view != "a 502":
        _keep_a_verified_copy(app, headers, store, trusted)
    store.answer = make(trusted)

    status, _body = _get_recording(app, headers, log)  # consent is off
    assert log == ["response_sent"]

    kb_telemetry.set_enabled(home, True)
    log.clear()
    status, body = _get_recording(app, headers, log)

    assert status == (502 if view == "a 502" else 200), body
    assert body.get("stale", False) is (view == "the kept copy")
    assert log == sent


def test_a_slow_telemetry_host_does_not_hold_up_the_kept_copy(home, trusted, monkeypatch) -> None:
    monkeypatch.setenv("KRELLBOT_HOME", str(home))
    store = _FakeStore(None)
    app, headers = _app_with(home, store)
    _keep_a_verified_copy(app, headers, store, trusted)
    kb_telemetry.set_enabled(home, True)
    release = threading.Event()
    answered = threading.Event()
    posted: list[str] = []

    class _Slow:
        def post(self, url: str, body: bytes, headers: dict) -> bytes:
            posted.append(json.loads(body.decode("utf-8"))["event"])
            release.wait(10)
            return b"{}"

    app.state.krellbot.telemetry_transport = _Slow()
    store.answer = ConnectionRefusedError(111, "Connection refused")
    result: dict = {}

    def call() -> None:
        result["answer"] = _get_recording(app, headers, [], on_body_sent=answered.set)

    worker = threading.Thread(target=call, daemon=True)
    worker.start()
    try:
        # The person has the whole answer while the post still hangs.
        assert answered.wait(5) is True
        assert release.is_set() is False
    finally:
        release.set()
        worker.join(10)
    assert worker.is_alive() is False
    status, body = result["answer"]
    assert status == 200 and body["stale"] is True
    assert posted == ["view"]


def test_installed_packs_are_listed_the_same_whatever_the_store_does(home, trusted) -> None:
    packs_dir = home / "packs"
    packs_dir.mkdir()
    (packs_dir / "my-pack.json").write_text(
        json.dumps({"schema_version": 1, "id": "my-pack", "version": "1.0.0"}), encoding="utf-8"
    )
    store = _FakeStore(ConnectionRefusedError(111, "Connection refused"))
    app, headers = _app_with(home, store)

    def installed() -> tuple[int, bytes]:
        status, _h, body, _c = asgi_call(
            app, method="GET", path="/api/v1/packs", headers=[("Host", f"127.0.0.1:{TEST_PORT}"), *headers]
        )
        return status, body

    listed = installed()
    assert listed[0] == 200
    assert [row["pack_id"] for row in json.loads(listed[1])] == ["my-pack"]
    assert _get(app, headers)[0] == 502  # no verified copy yet
    assert installed() == listed
    _keep_a_verified_copy(app, headers, store, trusted)
    store.answer = TimeoutError()
    assert _get(app, headers)[1]["stale"] is True
    assert installed() == listed
    store.answer = _tampered(trusted)
    assert _get(app, headers)[1]["stale"] is True
    assert installed() == listed
    kb_license.catalogue_cache_path(home).unlink()  # the kept copy can no longer be served
    assert _get(app, headers) == (502, {"detail": "catalogue signature rejected"})
    assert installed() == listed
