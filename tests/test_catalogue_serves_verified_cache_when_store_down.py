"""The catalogue serves its verified copy when the store is down, and only that.

``GET /api/v1/catalogue`` asks the store for a signed envelope
(``{"payload": "<canonical json>", "sig": "<base64url>"}``). A verified
answer rewrites the closed catalogue cache (``catalog/catalogue.json``) as
before, and the envelope itself is kept beside it in
``catalog/catalogue-envelope.json``, with the time it was verified.

Pins:

* The store gives no signed envelope: it cannot be reached, times out,
  answers an error status, a body that is not JSON, or JSON that is not an
  object with a string ``payload`` and a string ``sig``. The route then serves
  the kept copy with ``"stale": true`` and ``verified_at``, the time this
  computer verified it. It returns 502 ``catalogue unreachable`` only when no
  verified copy is kept.
* The kept copy is served only when its signature verifies again, now, with
  the keys the engine trusts now. A kept copy that was tampered with,
  truncated, signed by another key, of the wrong schema, unreadable, or
  signed by a key the engine no longer trusts is never served: the answer is
  the same 502 as with no copy. The unsigned ``catalogue.json`` alone is never
  served as a verified copy.
* The store answers a signed envelope that fails verification (a bad
  signature, a key the engine does not trust, a signed payload that is not a
  catalogue). That is not an outage: the route refuses it with 502
  ``catalogue signature rejected`` even when a verified copy is kept, so a
  refused answer is never hidden behind an older list.
* Serving the kept copy never rewrites or deletes it, or the cache. A later
  verified answer replaces both and is served fresh, without ``stale``. A
  kept copy that is damaged, or that cannot be replaced, never stops a
  verified answer from being served fresh; a verified answer the cache cannot
  hold is not served, as before, and the kept copy is served in its place.
* The route's session, origin and host checks are unchanged, and a stale view
  sends no telemetry without consent.

Fake signing keys, fake transports and a faked ``urlopen`` only: nothing
leaves this computer.
"""

from __future__ import annotations

import base64
import http.client
import io
import json
import ssl
import time
import urllib.error
from datetime import datetime, timezone
from email.message import Message
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from krellbot import license as kb_license
from krellbot import telemetry as kb_telemetry
from krellbot.application import license_activation, pack_library
from tests.test_ns06_api import TEST_PORT, _build_app, _post_json, asgi_call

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


# ---- signing keys -----------------------------------------------------------


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


class _Signer:
    """An ed25519 key that signs canonical catalogue payloads like the store."""

    def __init__(self) -> None:
        self._private = Ed25519PrivateKey.generate()

    def pub_file_text(self, *, dev: bool = True) -> str:
        line = _b64url(self._private.public_key().public_bytes_raw())
        return f"# DEV\n{line}\n" if dev else f"# store\n{line}\n"

    def envelope(self, document: object) -> dict:
        payload = json.dumps(document, sort_keys=True, separators=(",", ":"))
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
    assert _get(app, headers) == (502, {"detail": "catalogue signature rejected"})


def test_a_verified_answer_the_cache_cannot_hold_serves_the_kept_copy(home, trusted, monkeypatch) -> None:
    from krellbot import paths as kb_paths

    store = _FakeStore(None)
    app, headers = _app_with(home, store)
    window = _keep_a_verified_copy(app, headers, store, trusted, CATALOGUE_V1)
    files = _snapshot(_kept_files(home))
    write = kb_paths.atomic_write

    def cache_disk_full(path, data, mode=0o600):
        if Path(path).name == kb_license.catalogue_cache_path(home).name:
            raise OSError(28, "No space left on device")
        write(path, data, mode)

    monkeypatch.setattr(kb_paths, "atomic_write", cache_disk_full)
    store.answer = trusted.envelope(CATALOGUE_V2)
    status, body = _get(app, headers)

    assert status == 200, body
    assert (body["stale"], body["catalogue_version"]) == (True, "1")
    assert _verified_within(body, window)
    assert _snapshot(_kept_files(home)) == files


def test_a_verified_answer_is_served_fresh_when_only_its_envelope_cannot_be_kept(home, trusted, monkeypatch) -> None:
    from krellbot import paths as kb_paths

    store = _FakeStore(None)
    app, headers = _app_with(home, store)
    first = _keep_a_verified_copy(app, headers, store, trusted, CATALOGUE_V1)
    kept = _snapshot([_envelope_file(home)])
    write = kb_paths.atomic_write

    def envelope_disk_full(path, data, mode=0o600):
        if Path(path).name == KEPT_ENVELOPE.name:
            raise OSError(28, "No space left on device")
        write(path, data, mode)

    monkeypatch.setattr(kb_paths, "atomic_write", envelope_disk_full)
    _keep_a_verified_copy(app, headers, store, trusted, CATALOGUE_V2)

    assert kb_license.read_catalogue_cache(home)["catalogue_version"] == "2"
    assert _snapshot([_envelope_file(home)]) == kept

    store.answer = ConnectionRefusedError(111, "Connection refused")
    status, body = _get(app, headers)
    assert status == 200, body
    assert (body["stale"], body["catalogue_version"]) == (True, "1")
    assert _verified_within(body, first)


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
def test_a_signed_envelope_that_fails_verification_is_refused_even_with_a_kept_copy(refused, home, trusted) -> None:
    store = _FakeStore(None)
    app, headers = _app_with(home, store)
    _keep_a_verified_copy(app, headers, store, trusted)
    files = _snapshot(_kept_files(home))

    store.answer = REFUSED_ENVELOPES[refused](trusted, _Signer())
    status, body = _get(app, headers)

    assert status == 502, body
    assert body == {"detail": "catalogue signature rejected"}
    assert _snapshot(_kept_files(home)) == files


@pytest.mark.parametrize("refused", sorted(REFUSED_ENVELOPES))
def test_a_refused_envelope_with_no_kept_copy_is_502_rejected(refused, home, trusted) -> None:
    app, headers = _app_with(home, _FakeStore(REFUSED_ENVELOPES[refused](trusted, _Signer())))

    status, body = _get(app, headers)

    assert status == 502, body
    assert body == {"detail": "catalogue signature rejected"}
    assert _snapshot(_kept_files(home)) == {path: None for path in _kept_files(home)}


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

    stale = pack_library.browse_catalogue(home, transport=_FakeStore(TimeoutError()), now=1_800_000_500)
    assert (stale.stale, stale.verified_at) == (True, "2027-01-15T08:00:00Z")
    assert stale.document == fresh.document

    with pytest.raises(pack_library.CatalogueUnavailable) as refused:
        pack_library.browse_catalogue(home, transport=_FakeStore(_tampered(trusted)), now=1_800_000_900)
    assert refused.value.code == "rejected"

    empty = home.parent / "empty-home"
    empty.mkdir()
    with pytest.raises(pack_library.CatalogueUnavailable) as unreachable:
        pack_library.browse_catalogue(empty, transport=_FakeStore(TimeoutError()))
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
    assert _get(app, headers)[0] == 502
    assert installed() == listed
