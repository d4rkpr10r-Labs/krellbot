"""A strategy that names one field twice is refused, never saved with one of its values (ADR 0720).

``POST /api/v1/strategies/drafts`` and ``PUT /api/v1/strategies/drafts/{revision_id}`` read the
body as before, then read the same bytes again with the forecast pack routes' check for
repeated keys. A field named twice in one object, at any depth and in any spelling, is refused
in plain words that repeat nothing from the body. The session, CSRF, origin and host checks run
first, as before, and every other body keeps the answer it had.
"""

from __future__ import annotations

import json
import traceback
from pathlib import Path

import pytest

from krellbot.api import predictions
from krellbot.application.strategy import StrategyDraftService
from tests.test_ns06_api import TEST_PORT, asgi_call
from tests.test_ns06_jobs import _bootstrap_session, _build_app

ROOT = Path(__file__).resolve().parents[1]
DRAFTS = "/api/v1/strategies/drafts"
REPEATED = "The same field appears twice. Keep one value for each field, then save."
TOO_DEEP = "This text is nested too deeply to check. Use fewer nested levels, then save."
OWNER_TEXT = "OWNER-TEXT-91"


def _spot() -> dict:
    return json.loads((ROOT / "tests" / "fixtures" / "packs" / "valid.json").read_bytes())


def _plan() -> dict:
    pack = _spot()
    pack["schema_version"] = 1.1
    pack["execution"] = {
        "entries": [{"order_type": "market", "time_in_force": "ioc", "weight_bps": 10000}],
        "budget_schedule": {"every_bars": 6, "installment_quote": "12.50", "cap_quote": "100"},
    }
    return pack


def _event() -> dict:
    return json.loads((ROOT / "tests" / "fixtures" / "predictions" / "probability-edge-v2.json").read_bytes())


def _joint() -> dict:
    return json.loads((ROOT / "docs" / "examples" / "joint" / "pack.json").read_bytes())


def _repeat(text: str, field: str, spelling: str | None = None) -> bytes:
    """``text`` with ``field`` (``"name": value``) written twice, the first time holding the owner's own text."""

    first = field.split(":", 1)[0] if spelling is None else spelling
    assert text.count(field) == 1, field
    return text.replace(field, f'{first}: "{OWNER_TEXT}", {field}').encode("utf-8")


def _call(app, auth: tuple[str, str], method: str, path: str, body: bytes, **change: str | None):
    csrf, session = auth
    headers = {
        "Host": f"127.0.0.1:{TEST_PORT}",
        "Origin": f"http://127.0.0.1:{TEST_PORT}",
        "X-Krellbot-CSRF": csrf,
        "Cookie": f"krellbot_session={session}",
        "Content-Type": "application/json",
        "Content-Length": str(len(body)),
    }
    headers.update(change)
    status, _headers, reply, _cookies = asgi_call(
        app,
        method=method,
        path=path,
        body=body,
        headers=[(name, value) for name, value in headers.items() if value is not None],
    )
    return status, reply


def _send(home: Path, method: str, pack: dict, body: bytes, **change: str | None):
    """Send ``body`` to the create route, or to the edit route of a revision of ``pack`` saved first.

    Returns the status, the reply, and what the store held just before the request.
    """

    store = StrategyDraftService(home)
    parent = store.create(pack)["revision_id"] if method == "PUT" else None
    held = (store.list_owned_summaries(), parent, store.canonical_bytes(parent) if parent else None)
    app = _build_app(home)
    path = DRAFTS if parent is None else f"{DRAFTS}/{parent}"
    status, reply = _call(app, _bootstrap_session(app), method, path, body, **change)
    return status, reply, held


def _nothing_written(home: Path, held) -> bool:
    before, parent, parent_bytes = held
    store = StrategyDraftService(home)
    unchanged = parent is None or store.canonical_bytes(parent) == parent_bytes
    return store.list_owned_summaries() == before and unchanged and not (home / "config.json").exists()


# Each format's own loss limit, written a second time before the value the text ends with.
FORMATS = {
    "spot 1": (_spot, '"max_account_pct": 25'),
    "plan 1.1": (_plan, '"max_account_pct": 25'),
    "event 2": (_event, '"max_loss": "12"'),
    "joint 3": (_joint, '"max_loss": "4.20"'),
}


@pytest.mark.parametrize("method", ["POST", "PUT"])
@pytest.mark.parametrize("kind", list(FORMATS))
def test_a_loss_limit_written_twice_never_becomes_a_revision(home: Path, kind: str, method: str) -> None:
    make, field = FORMATS[kind]
    pack = make()

    status, reply, held = _send(home, method, pack, _repeat(json.dumps({"pack": pack}), field))

    assert (status, json.loads(reply)) == (400, {"detail": REPEATED})
    assert OWNER_TEXT.encode() not in reply
    assert _nothing_written(home, held)


SPELLINGS = {
    # The same name escaped, which every JSON reader decodes to the same field.
    "escaped": lambda text: _repeat(text, '"max_account_pct": 25', '"max_\\u0061ccount_pct"'),
    # A field of an object inside a list.
    "in a list item": lambda text: _repeat(text, '"pair": "SUIUSD"'),
    # Two packs in one body.
    "the pack itself": lambda text: ('{"pack": {"id": "' + OWNER_TEXT + '"}, ' + text[1:]).encode("utf-8"),
    # A field of the request beside the pack.
    "beside the pack": lambda text: (text[:-1] + ', "note": {"a": "' + OWNER_TEXT + '", "a": 1}}').encode("utf-8"),
}


@pytest.mark.parametrize("method", ["POST", "PUT"])
@pytest.mark.parametrize("spelling", list(SPELLINGS))
def test_a_field_written_twice_is_refused_in_any_spelling_and_at_any_depth(
    home: Path, spelling: str, method: str
) -> None:
    pack = _spot()

    status, reply, held = _send(home, method, pack, SPELLINGS[spelling](json.dumps({"pack": pack})))

    assert (status, json.loads(reply)) == (400, {"detail": REPEATED})
    assert OWNER_TEXT.encode() not in reply
    assert _nothing_written(home, held)


GATES = {
    "no session": ({"Cookie": None}, "session required"),
    "wrong CSRF token": ({"X-Krellbot-CSRF": "wrong"}, "csrf required"),
    "foreign origin": ({"Origin": "http://evil.example.com"}, "origin not loopback"),
    "foreign host": ({"Host": "evil.example.com"}, "loopback only"),
}


@pytest.mark.parametrize("method", ["POST", "PUT"])
@pytest.mark.parametrize("gate", list(GATES))
def test_the_request_checks_still_answer_before_the_body_is_read(home: Path, gate: str, method: str) -> None:
    change, detail = GATES[gate]
    pack = _spot()

    status, reply, held = _send(
        home, method, pack, _repeat(json.dumps({"pack": pack}), '"max_account_pct": 25'), **change
    )

    assert (status, json.loads(reply)) == (403, {"detail": detail})
    assert _nothing_written(home, held)


INVALID = {
    "not JSON": b"{nope",
    "a list": b'["not", "a", "dict"]',
    "no pack": b"{}",
    "a pack that is a list": b'{"pack": []}',
    # A body refused for its shape keeps that answer, whatever else it repeats.
    "a list repeating a field": b'[{"a": 1, "a": 2}]',
    "a pack that is a number beside a repeated field": b'{"pack": 5, "x": {"a": 1, "a": 2}}',
    "invalid UTF-8 repeating a field": b'{"pack": {"id": "\xff", "id": "x"}}',
}


@pytest.mark.parametrize("method", ["POST", "PUT"])
@pytest.mark.parametrize("case", list(INVALID))
def test_every_other_invalid_body_keeps_its_answer(home: Path, case: str, method: str) -> None:
    status, reply, held = _send(home, method, _spot(), INVALID[case])

    assert (status, json.loads(reply)) == (400, {"detail": "invalid body"})
    assert _nothing_written(home, held)


def _two_markets() -> dict:
    pack = _spot()
    pack["markets"] = [{"venue": "kraken", "pair": "SUIUSD"}, {"venue": "coinbase", "pair": "SUI-USD"}]
    return pack


ACCEPTED = {
    "UTF-8 with a byte order mark": b"\xef\xbb\xbf" + json.dumps({"pack": _spot()}).encode("utf-8"),
    "UTF-16": json.dumps({"pack": _spot()}).encode("utf-16"),
    "UTF-32": json.dumps({"pack": _spot()}).encode("utf-32"),
    # The same name in separate objects, and at different levels, names separate fields.
    "names shared by separate objects": json.dumps({"pack": _two_markets()}).encode("utf-8"),
    "names shared by nested levels": json.dumps({"pack": _joint()}).encode("utf-8"),
}


@pytest.mark.parametrize("case", list(ACCEPTED))
def test_a_body_with_each_field_once_is_still_saved(home: Path, case: str) -> None:
    status, reply, _held = _send(home, "POST", _spot(), ACCEPTED[case])

    assert status == 200, reply
    saved = StrategyDraftService(home).get(json.loads(reply)["revision_id"])
    assert saved is not None and saved["state"] == "draft"


@pytest.mark.parametrize("method", ["POST", "PUT"])
def test_text_the_check_cannot_finish_is_refused_and_never_saved(home: Path, method: str, monkeypatch) -> None:
    def too_deep(_pairs):
        raise RecursionError("maximum recursion depth exceeded")

    monkeypatch.setattr(predictions, "_unique_keys", too_deep)
    pack = _spot()

    status, reply, held = _send(home, method, pack, json.dumps({"pack": pack}).encode("utf-8"))

    assert (status, json.loads(reply)) == (400, {"detail": TOO_DEEP})
    assert _nothing_written(home, held)


def _nested(depth: int) -> bytes:
    """A pack without an id whose one object sits ``depth`` lists down."""

    return b'{"pack": {"x": ' + b"[" * depth + b"{}" + b"]" * depth + b"}}"


def test_nesting_just_short_of_the_first_reads_limit_is_refused_unchecked_and_never_saved(home: Path) -> None:
    """Where an object sits deepest, the check needs a level or two more than the first read. Text the first read
    still hands on but the check cannot finish is refused, never saved, and the check itself never fails."""

    app = _build_app(home)
    auth = _bootstrap_session(app)
    service = (400, "pack must have a non-empty id")

    def answer(depth: int):
        try:
            status, reply = _call(app, auth, "POST", DRAFTS, _nested(depth))
        except RecursionError as exc:
            frames = {frame.name for frame in traceback.extract_tb(exc.__traceback__)}
            return "the check failed" if "_resolve_pack_field" in frames else "the first read failed"
        return status, json.loads(reply)["detail"]

    # Every call runs from this frame: on Python 3.10 each frame of the caller moves the limit by one level.
    shallow, deep = 0, 50_000
    assert answer(shallow) == service and answer(deep) == "the first read failed"
    while deep - shallow > 1:
        middle = (shallow + deep) // 2
        if answer(middle) == service:
            shallow = middle
        else:
            deep = middle
    answers = {}
    for depth in range(deep - 2, deep + 3):
        answers[depth] = answer(depth)

    assert answers[deep] == (400, TOO_DEEP), answers
    assert set(answers.values()) <= {service, (400, TOO_DEEP), "the first read failed"}, answers
    assert StrategyDraftService(home).list_owned_summaries() == []
