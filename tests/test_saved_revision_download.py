"""One saved revision downloads as its exact stored bytes, and only through the read gate.

``GET /api/v1/strategies/drafts/{revision_id}/download`` answers with the bytes the draft store holds for that
revision, unchanged, so their SHA-256 is the revision id the browser asked for and checks again. A file that cannot
be read as a saved revision, a file that no longer hashes to its id, an id that names no saved revision, and a
revision that holds a local path, a credential, a private note, a private key or a license token are refused with
words that repeat neither the id nor the file; a refusal for private text names the pack format's own field that
holds it, when it can. Every pack below is a synthetic fixture or the documented joint example: no market data,
credentials or orders.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from krellbot.application import strategy_bundle
from krellbot.application.strategy import StrategyDraftService
from tests import test_tailnet_session_read_only_scope as tailnet_scope
from tests.test_joint_pack_format import example
from tests.test_ns06_api import TEST_PORT
from tests.test_ns06_jobs import _bootstrap_session, _build_app
from tests.test_recurring_spot_orders import plan
from tests.test_strategy_bundle_round_trip import EXPECTED_DETAIL, _call, _fixture_pack, _headers, _refused_headers

DOWNLOAD = "/api/v1/strategies/drafts/{}/download"
NOT_FOUND = "No saved revision has this id."
UNREADABLE = "This saved revision's file is too large or cannot be read, so it is not downloaded."
CHANGED = "This saved revision's file no longer matches its id, so it is not downloaded."


def _private(field: str | None = None) -> str:
    where = f" in its {field} field" if field else ""
    return (
        f"This saved revision holds a local path, credential or private note{where}, so it is not downloaded. "
        "Remove the path, credential or note in the editor, save, then export again."
    )


def _packs() -> dict[str, dict]:
    joint, _inputs = example()
    return {"spot": _fixture_pack(), "spot_plan": plan(), "event_contract": joint["event_contract"], "joint": joint}


def _refusal(code: str, message: str) -> dict:
    return {"schema_version": "1", "ok": False, "code": code, "message": message}


def _saved(home: Path, pack: dict) -> tuple[StrategyDraftService, str, object, tuple[str, str]]:
    store = StrategyDraftService(home)
    revision_id = store.create(pack)["revision_id"]
    app = _build_app(home)
    return store, revision_id, app, _bootstrap_session(app)


def _download(app, auth: tuple[str, str], revision_id: str):
    return _call(app, "GET", DOWNLOAD.format(revision_id), _headers(*auth))


@pytest.mark.parametrize("kind", ["spot", "spot_plan", "event_contract", "joint"])
def test_a_saved_revision_downloads_as_its_exact_stored_bytes(home: Path, kind: str) -> None:
    store, revision_id, app, auth = _saved(home, _packs()[kind])

    status, headers, body = _download(app, auth, revision_id)

    assert status == 200, body
    assert body == store.revision_path(revision_id).read_bytes()
    assert hashlib.sha256(body).hexdigest() == revision_id
    assert headers["content-type"] == "application/json"
    assert headers["cache-control"] == "no-store"
    assert headers["content-disposition"] == 'attachment; filename="pack.json"'
    # Validating changes what the store says about the revision, never its bytes.
    store.validate(revision_id)
    status, _headers_out, again = _download(app, auth, revision_id)
    assert (status, again) == (200, body)


@pytest.mark.parametrize("change", ["appended", "rewritten"])
def test_a_revision_file_that_no_longer_hashes_to_its_id_is_refused_and_never_sent(home: Path, change: str) -> None:
    store, revision_id, app, auth = _saved(home, _fixture_pack())
    path = store.revision_path(revision_id)
    original = path.read_bytes()
    if change == "appended":
        path.write_bytes(original + b" ")
    else:
        path.write_bytes(original.replace(b"SMA cross", b"SMA EDITED"))

    status, headers, body = _download(app, auth, revision_id)

    assert status == 409, body
    assert json.loads(body) == _refusal("revision_changed", CHANGED)
    assert headers["cache-control"] == "no-store"
    assert b"EDITED" not in body and b"sma" not in body.lower()


@pytest.mark.parametrize("change", ["folder", "too_large"])
def test_a_revision_file_too_large_or_not_a_file_is_refused_as_unreadable_not_as_changed(
    home: Path, change: str
) -> None:
    store, revision_id, app, auth = _saved(home, _fixture_pack())
    path = store.revision_path(revision_id)
    if change == "folder":
        path.unlink()
        path.mkdir()
    else:
        path.write_bytes(path.read_bytes() + b" " * (1024 * 1024))

    status, headers, body = _download(app, auth, revision_id)

    assert status == 409, body
    assert json.loads(body) == _refusal("revision_unreadable", UNREADABLE)
    assert headers["cache-control"] == "no-store"
    assert b"sma" not in body.lower()


def test_a_well_formed_id_that_names_no_saved_revision_is_not_found(home: Path) -> None:
    _store, _revision_id, app, auth = _saved(home, _fixture_pack())

    status, headers, body = _download(app, auth, "0" * 64)

    assert status == 404, body
    assert json.loads(body) == _refusal("revision_not_found", NOT_FOUND)
    assert headers["cache-control"] == "no-store"


@pytest.mark.parametrize("revision_id", ["A" * 64, "g" * 64, "0" * 63, "0" * 65, "..", "..\\drafts", "con"])
def test_an_id_that_is_not_a_revision_digest_is_refused_before_the_store_is_read(
    home: Path, monkeypatch, revision_id: str
) -> None:
    _store, _saved_id, app, auth = _saved(home, _fixture_pack())

    def unread(self, revision_id):  # Any call is the failure.
        raise AssertionError("the draft store was read")

    monkeypatch.setattr(StrategyDraftService, "revision_path", unread)

    status, _headers_out, body = _download(app, auth, revision_id)

    assert status == 404, body
    assert json.loads(body) == _refusal("revision_not_found", NOT_FOUND)


@pytest.mark.parametrize(
    "field, value, named",
    [
        ("origin", "/home/demo/notes.txt", "origin"),
        ("author", "C:\\Users\\demo", "author"),
        ("label", "SMA client_secret=demo", "label"),
        ("label", "Bearer demo0123456789abcdefghij", "label"),
        ("private_notes", "call the demo desk", None),
        ("api_key", "demo", None),
        ("kraken_api_secret", "demo", None),
    ],
)
def test_a_revision_holding_private_text_is_refused_without_repeating_it(
    home: Path, field: str, value: str, named: str | None
) -> None:
    _store, revision_id, app, auth = _saved(home, {**_fixture_pack(), field: value})

    status, headers, body = _download(app, auth, revision_id)

    assert status == 409, body
    assert json.loads(body) == _refusal("revision_holds_private_text", _private(named))
    assert headers["cache-control"] == "no-store"
    assert b"demo" not in body.lower()


@pytest.mark.parametrize("label", ["Pro kb_live_" + "demo" * 5, "-----BEGIN PRIVATE KEY-----demo"])
def test_a_revision_holding_a_license_token_or_private_key_is_refused_by_the_home_export_check(
    home: Path, label: str
) -> None:
    # Neither label has a path, a labelled credential or an address, so only the home export's own check refuses
    # it, and that check names no field.
    _store, revision_id, app, auth = _saved(home, {**_fixture_pack(), "label": label})

    status, headers, body = _download(app, auth, revision_id)

    assert status == 409, body
    assert json.loads(body) == _refusal("revision_holds_private_text", _private())
    assert headers["cache-control"] == "no-store"
    assert b"demo" not in body.lower() and b"kb_live" not in body and b"BEGIN" not in body


def test_stored_bytes_that_are_not_json_are_still_checked_for_private_text(home: Path) -> None:
    store, saved_id, app, auth = _saved(home, _fixture_pack())
    folder = store.revision_path(saved_id).parent
    readable = b'{"label": "SMA cross", unfinished'
    holding = b'{"origin": "/home/demo/x.csv", unfinished'
    for text in (readable, holding):
        (folder / f"{hashlib.sha256(text).hexdigest()}.json").write_bytes(text)

    status, _headers_out, body = _download(app, auth, hashlib.sha256(readable).hexdigest())
    assert (status, body) == (200, readable)
    status, _headers_out, body = _download(app, auth, hashlib.sha256(holding).hexdigest())
    assert status == 409, body
    assert json.loads(body) == _refusal("revision_holds_private_text", _private())


def test_a_draft_store_that_cannot_be_read_answers_with_fixed_words(home: Path, monkeypatch) -> None:
    _store, revision_id, app, auth = _saved(home, _fixture_pack())

    def unreadable(self, revision_id):
        raise PermissionError(f"/home/demo/drafts/{revision_id}.json")

    monkeypatch.setattr(StrategyDraftService, "revision_path", unreadable)

    status, headers, body = _download(app, auth, revision_id)

    assert status == 500, body
    answer = json.loads(body)
    assert (answer["ok"], answer["code"]) == (False, "revision_unavailable")
    assert answer["message"] == "Krellbot could not read this saved revision."
    assert headers["cache-control"] == "no-store"
    assert b"demo" not in body and revision_id.encode() not in body


@pytest.mark.parametrize("case", ["no_session", "invented_session", "wrong_origin", "wrong_host"])
def test_the_download_is_refused_without_a_session_or_from_another_origin_or_host(
    home: Path, monkeypatch, case: str
) -> None:
    _store, revision_id, app, (csrf, session) = _saved(home, _fixture_pack())
    assert _download(app, (csrf, session), revision_id)[0] == 200
    reads: list[tuple] = []
    monkeypatch.setattr(strategy_bundle, "revision_download", lambda *args, **kwargs: reads.append(args))

    status, _headers_out, body = _call(app, "GET", DOWNLOAD.format(revision_id), _refused_headers(case, csrf, session))

    assert status == 403, body
    assert json.loads(body)["detail"] == EXPECTED_DETAIL.get(case, "session required")
    assert reads == []


def test_a_same_origin_download_without_an_origin_header_is_answered(home: Path) -> None:
    store, revision_id, app, (_csrf, session) = _saved(home, _fixture_pack())
    headers = [("Host", f"127.0.0.1:{TEST_PORT}"), ("Cookie", f"krellbot_session={session}")]

    status, _headers_out, body = _call(app, "GET", DOWNLOAD.format(revision_id), headers)

    assert (status, body) == (200, store.revision_path(revision_id).read_bytes())


def test_a_read_only_tailnet_session_downloads_a_revision_as_it_exports_its_strategy(home: Path) -> None:
    """Through Tailscale Serve (real loopback HTTP): the download answers a read-only tailnet session, and a
    request without that session is refused exactly as ``GET /api/v1/strategies/bundles/{id}`` refuses it."""

    store = StrategyDraftService(home)
    revision_id = store.create(_fixture_pack())["revision_id"]
    path = DOWNLOAD.format(revision_id)
    export = "/api/v1/strategies/bundles/sma-cross"
    with tailnet_scope._serve(home, home, tailnet=True) as server:
        remote = tailnet_scope._tailnet_session(server)
        status, _h, raw = remote.get("/api/v1/trust")
        assert (status, json.loads(raw)["remote_scope"]) == (200, "read_only"), raw

        status, _h, body = remote.get(path)
        assert (status, body) == (200, store.revision_path(revision_id).read_bytes())
        assert remote.get(export)[0] == 200

        no_session = {
            "Host": tailnet_scope.TAILNET_HOST,
            "Tailscale-User-Login": tailnet_scope.USER,
            "Origin": tailnet_scope.ORIGIN,
        }
        refused = tailnet_scope._http(server, "GET", path, no_session)
        export_refused = tailnet_scope._http(server, "GET", export, no_session)
        assert (refused[0], refused[2]) == (export_refused[0], export_refused[2])
        assert (refused[0], json.loads(refused[2])) == (401, {"detail": "session required"}), refused
