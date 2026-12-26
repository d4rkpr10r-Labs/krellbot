"""Create a frozen BTC study, inspect one made elsewhere, verify it, rerun one decision (ADR 1306), compare
your cases on one common sample (ADR 1308) and study a joint decision from its saved revision (ADR 1309).

The nine loopback routes of the Markets panels. Four call `study_transfer` as it is, `compare` calls
`study_comparison` as it is, and each answers with what its library returns. The four `joint/` routes do the same
for the one case of a joint decision, which they build from the saved revision and the inputs the decision was
replayed on, and they show nothing unless the study gives the joint receipt the request names. Each checks the
session, CSRF token, origin and host before it reads the body. Like the large recording import, the nine share one
place, taken before a body is read and held until its worker thread ends, and give up an upload that stops sending
or a workstation that is stopping. The body is one JSON object in UTF-8 with no repeated keys and no NaN or
Infinity, read a key and a value at a time and refused at the first key it should not hold, and each file in
it is a JSON string: the study file reaches the library as its own bytes, and each file has its own limit. The
objects and lists of a cases file, or of a joint decision's inputs, are counted before the file is parsed. Parsing
the body, the study and rendering the answer all happen in the worker thread. A refusal carries fixed words only.

Nothing is written to the home: a study reads only the forecast registry's masked list, the sealed holdout
with its family links and the holdout locks, and each replay runs in a temporary ledger outside the home.
Nothing is saved, armed or deployed, and a study file holds digests of the inputs, never the inputs. A study
cannot be interrupted: once its thread starts it runs to the end, even after its client leaves or the
workstation starts to stop, and only then gives back the place. A verified study is research evidence on
recorded data, never market performance.
"""

from __future__ import annotations

import asyncio
import json
import re
import sqlite3

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.requests import ClientDisconnect

from krellbot.api import joint, predictions
from krellbot.application import joint_paper, study_comparison, study_transfer
from krellbot.application.cross_market_study import REGISTRY_UNAVAILABLE
from krellbot.application.experiment_verifier import ExperimentRefused
from krellbot.application.strategy import StrategyDraftService
from krellbot.predictions import replay
from krellbot.predictions.public_http import PredictionReadError
from krellbot.storage.database import StoreError

_PATH = "/api/v1/prediction-study/"
# The most a study file can hold: the library's own limit, 24 MiB.
DRAFT_BYTES = study_transfer.MAX_BYTES
# The most a cases file can hold. The library sets no byte limit on cases, so this is the same 24 MiB.
CASES_BYTES = 24 * 1024 * 1024
# The request's own fields around the files.
_ENVELOPE = 256
# The most objects and lists a cases file can hold: one per 16 bytes of its limit. Parsed, each costs 64 bytes
# or more, so a cases file of nothing else could take over a gigabyte to read. They are counted by their brackets,
# and brackets inside the file's strings count too. The densest a real case gets is a recorded book level, 28 bytes
# even as `{"price":"1","quantity":"1"}`, so a real cases file of at most 24 MiB holds fewer than 900,000 objects
# and lists, and reaches the bound only if the text in its strings holds more than about 670,000 brackets.
CASES_CONTAINERS = CASES_BYTES // 16
# The most a joint decision's inputs file can hold: the joint replay's own limit, 2 MiB.
INPUTS_BYTES = replay.MAX_BYTES
# Its objects and lists, bounded and counted as a cases file's are. A real one at its densest, recorded book levels,
# holds fewer than 75,000 of them.
INPUTS_CONTAINERS = INPUTS_BYTES // 16
# JSON whitespace.
_SPACE = re.compile(r"[ \t\n\r]*")
# The fields of each request. A file is a JSON string, and a decision is its index in the study file.
_FIELDS = {
    "export": ("cases",),
    "inspect": ("draft",),
    "verify": ("draft", "cases"),
    "rerun": ("draft", "cases", "index"),
    # Cases only: a comparison is of this home's own study, so no study file can supply a score.
    "compare": ("cases",),
}
# A joint decision instead of a cases file: the saved revision, the receipt its replay gave and the inputs file.
_JOINT = ("revision_id", "receipt_sha256", "inputs")
_JOINT_FIELDS = {
    "joint/compare": _JOINT,
    "joint/export": _JOINT,
    "joint/verify": ("draft", *_JOINT),
    "joint/rerun": ("draft", *_JOINT, "index"),
}
_REQUESTS = {**_FIELDS, **_JOINT_FIELDS}
_DIGEST = re.compile("[0-9a-f]{64}")
# What the library says when a study file's own digest does not match the rest of it.
_HASH_MISMATCH = "Study draft hash mismatch."

_TOO_LARGE = "The submitted data is too large."
_INVALID_REQUEST = "Send one JSON object with the study files as text."
_NO_DECISION = "Choose a decision in the study file."
_INVALID_DRAFT = "Choose a study file of at most 24 MiB that Krellbot wrote."
_DRAFT_CHANGED = "The study file does not match its own digest."
_INVALID_CASES = "Check the cases: a JSON list of 1 to 128 complete BTC study cases, one per contract."
_BUSY = "Another study request is still running."
_STOPPED = "The study upload stopped before it finished. Try again."
_CLOSING = "The workstation is stopping. Start it again to run the study."
_STORAGE = "Temporary storage for this study is unavailable."
_FORECASTS = "The local forecast records could not be read, so no study ran."
_LOCKS = "The local holdout locks could not be read, so no study ran."
_INVALID_INPUTS = "Check the event recording and the spot history."
_RECEIPT_CHANGED = "The decision no longer replays to the receipt sent. Replay it again."


class _Refusal(Exception):
    """Why a request is refused: its status, its code and fixed words."""

    def __init__(self, status: int, code: str, message: str):
        super().__init__(code)
        self.status, self.code, self.message = status, code, message


def _refused(status: int, code: str, message: str) -> JSONResponse:
    return predictions._error(PredictionReadError(status, code, message))


def _limit(action: str) -> int:
    """The most a request body can hold. JSON escaping at most doubles the UTF-8 bytes of JSON text."""
    sizes = {
        "draft": DRAFT_BYTES,
        "cases": CASES_BYTES,
        "inputs": INPUTS_BYTES,
        # An index and the two digests of a joint decision fit in the envelope.
        "index": 0,
        "revision_id": 0,
        "receipt_sha256": 0,
    }
    return _ENVELOPE + 2 * sum(sizes[field] for field in _REQUESTS[action])


def _constant(name):
    raise ValueError(f"Non-finite number {name}.")


def _json(text: str):
    return json.loads(text, object_pairs_hook=predictions._unique_keys, parse_constant=_constant)


def _object(text: str, fields: tuple[str, ...]) -> dict:
    """One JSON object of strings and numbers, read a key and a value at a time. A key that is not one of
    ``fields``, or that comes again, is refused as soon as it is read, before its value. Any other value, such as
    an object or a list, is refused where it starts, before any of it is built. Raises ValueError."""
    decoder = json.JSONDecoder(parse_constant=_constant)
    found: dict = {}

    def next_at(at: int, allowed: str) -> int:
        at = _SPACE.match(text, at).end()
        if at == len(text) or text[at] not in allowed:
            raise ValueError("Not one object of strings and numbers.")
        return at

    at = next_at(0, "{") + 1
    allowed = '"}'  # a key, or the end of an empty object
    while True:
        at = next_at(at, allowed)
        if text[at] == "}":
            break
        key, at = decoder.raw_decode(text, at)
        if key not in fields:
            raise ValueError("Not a field of this request.")
        if key in found:
            raise ValueError("Repeated key.")
        value, at = decoder.raw_decode(text, next_at(next_at(at, ":") + 1, '"-0123456789'))
        found[key] = value
        at = next_at(at, ",}")
        if text[at] == "}":
            break
        at, allowed = at + 1, '"'  # after a comma, only a key
    if _SPACE.match(text, at + 1).end() != len(text):
        raise ValueError("Extra data.")
    return found


def _request(raw: bytearray, fields: tuple[str, ...]) -> dict:
    """The body as one JSON object with exactly ``fields``. Raises `_Refusal`."""
    try:
        # Text takes 1, 2 or 4 bytes a character, and each value is read into text again, briefly at up to 6 while
        # it widens, so a body can take about nine times its own size while it is read (docs/btc-event-study.md).
        text = raw.decode("utf-8")
        # The thread owns the body from here. Clearing it gives back its memory before the study runs.
        raw.clear()
        body = _object(text, fields)
    except (ValueError, RecursionError):
        raise _Refusal(400, "invalid_study_request", _INVALID_REQUEST) from None
    if (
        set(body) != set(fields)
        or any(not isinstance(body[field], str) for field in fields if field != "index")
        or ("index" in body and type(body["index"]) is not int)
    ):
        raise _Refusal(400, "invalid_study_request", _INVALID_REQUEST)
    return body


def _sized(text: str, limit: int, code: str, message: str) -> bytes:
    """A file's own UTF-8 bytes, at most ``limit`` of them. A lone surrogate is in no file."""
    try:
        raw = text.encode("utf-8")
    except UnicodeEncodeError:
        raise _Refusal(400, code, message) from None
    if len(raw) > limit:
        raise _Refusal(413, "payload_too_large", _TOO_LARGE)
    return raw


def _draft(text: str) -> tuple[bytes, dict]:
    """The study file's bytes and what it claims, checked as the library checks it. Nothing runs."""
    raw = _sized(text, DRAFT_BYTES, "invalid_study_draft", _INVALID_DRAFT)
    try:
        return raw, study_transfer.inspect(raw)
    except ValueError as exc:
        if str(exc) == _HASH_MISMATCH:
            raise _Refusal(400, "study_draft_changed", _DRAFT_CHANGED) from None
        raise _Refusal(400, "invalid_study_draft", _INVALID_DRAFT) from None


def _parsed(text: str, limit: int, containers: int, code: str, message: str):
    """A file as JSON, its UTF-8 bytes and its objects and lists counted before it is parsed."""
    _sized(text, limit, code, message)
    # Each object and list starts with a bracket, so counting every bracket, in strings too, counts at least as many.
    if text.count("{") + text.count("[") > containers:
        raise _Refusal(400, code, message)
    try:
        return _json(text)
    except (ValueError, RecursionError):
        raise _Refusal(400, code, message) from None


def _cases(text: str):
    """The cases file as JSON. The library checks every case."""
    return _parsed(text, CASES_BYTES, CASES_CONTAINERS, "invalid_study_cases", _INVALID_CASES)


def _studied(run, home, body: dict):
    """What ``run`` makes of the request's cases in this home, or the refusal a study gives, in fixed words."""
    cases = _cases(body["cases"])
    try:
        return run(home, cases)
    except ExperimentRefused as exc:
        # The forecast records, a sealed holdout's family links or the holdout locks could not be read, so no study
        # shows what they hold back.
        raise _Refusal(503, exc.code, _FORECASTS if exc.code == REGISTRY_UNAVAILABLE else _LOCKS) from None
    except ValueError:
        raise _Refusal(400, "invalid_study_cases", _INVALID_CASES) from None


def _export(home, body: dict) -> dict:
    """A new study file of these cases, what it claims and its text. Decisions this home blocks carry nothing."""
    raw = _studied(study_transfer.export, home, body)
    return {**study_transfer.inspect(raw), "document": raw.decode("ascii")}


def _compare(home, body: dict) -> dict:
    """These cases compared on one common sample. Decisions this home blocks carry only their block."""
    return _studied(study_comparison.compare, home, body)


def _inspect(home, body: dict) -> dict:
    return _draft(body["draft"])[1]


def _verify(home, body: dict) -> dict:
    raw, _ = _draft(body["draft"])
    cases = _cases(body["cases"])
    try:
        return study_transfer.verify(home, raw, cases)
    except ValueError:
        # The study file has passed its checks, so only the cases are left.
        raise _Refusal(400, "invalid_study_cases", _INVALID_CASES) from None


def _rerun(home, body: dict) -> dict:
    raw, claims = _draft(body["draft"])
    index = body["index"]
    if not 0 <= index < claims["count"]:
        raise _Refusal(400, "invalid_study_request", _NO_DECISION)
    cases = _cases(body["cases"])
    try:
        return study_transfer.rerun(home, raw, cases, index)
    except ValueError:
        raise _Refusal(400, "invalid_study_cases", _INVALID_CASES) from None


def _inputs_refused(exc: ValueError) -> _Refusal:
    """Inputs the joint replay would refuse, in its own fixed words."""
    text = str(exc)
    return _Refusal(400, "invalid_joint_inputs", text if text in predictions._PUBLIC_MESSAGES else _INVALID_INPUTS)


def _joint(home, body: dict):
    """The one case of the joint decision a request names, and the check of the receipt its study must give.

    The digests are checked first, then the inputs file is read as a cases file is, then the revision is read as the
    joint replay reads it: saved, bound to its bytes and never armed. Nothing runs before the case is built.
    """
    revision, expected = body["revision_id"], body["receipt_sha256"]
    if not (_DIGEST.fullmatch(revision) and _DIGEST.fullmatch(expected)):
        raise _Refusal(400, "invalid_study_request", _INVALID_REQUEST)
    inputs = _parsed(body["inputs"], INPUTS_BYTES, INPUTS_CONTAINERS, "invalid_joint_inputs", _INVALID_INPUTS)
    try:
        pack, _ = joint._saved(StrategyDraftService(home), revision)
    except joint._Refusal as refusal:
        raise _Refusal(*refusal.refusal) from None
    try:
        case = joint_paper.study_case(pack, inputs)
    except ValueError as exc:
        raise _inputs_refused(exc) from None

    def check(report):
        # The receipt this study gives the decision. Unless it is the one the request names, nothing is shown.
        if joint_paper.receipt_of(pack, inputs, report)["receipt_sha256"] != expected:
            raise _Refusal(409, "joint_receipt_changed", _RECEIPT_CHANGED)

    return [case], check


def _joint_run(home, body: dict, run):
    """What ``run`` makes of the joint decision's case and receipt check, or the refusal it gives, in fixed words."""
    cases, check = _joint(home, body)
    try:
        return run(cases, check)
    except ExperimentRefused as exc:
        raise _Refusal(503, exc.code, _FORECASTS if exc.code == REGISTRY_UNAVAILABLE else _LOCKS) from None
    except ValueError as exc:
        raise _inputs_refused(exc) from None


def _joint_compare(home, body: dict) -> dict:
    """The joint decision compared on its own. A decision this home blocks carries only its block."""
    return _joint_run(home, body, lambda cases, check: study_comparison.compare(home, cases, check=check))


def _joint_export(home, body: dict) -> dict:
    """A new study file of the joint decision, what it claims and its text."""
    raw = _joint_run(home, body, lambda cases, check: study_transfer.export(home, cases, check=check))
    return {**study_transfer.inspect(raw), "document": raw.decode("ascii")}


def _joint_verify(home, body: dict) -> dict:
    raw, _ = _draft(body["draft"])
    return _joint_run(home, body, lambda cases, check: study_transfer.verify(home, raw, cases, check=check))


def _joint_rerun(home, body: dict) -> dict:
    raw, claims = _draft(body["draft"])
    index = body["index"]
    if not 0 <= index < claims["count"]:
        raise _Refusal(400, "invalid_study_request", _NO_DECISION)
    return _joint_run(home, body, lambda cases, check: study_transfer.rerun(home, raw, cases, index, check=check))


_ACTIONS = {
    "export": _export,
    "inspect": _inspect,
    "verify": _verify,
    "rerun": _rerun,
    "compare": _compare,
    "joint/compare": _joint_compare,
    "joint/export": _joint_export,
    "joint/verify": _joint_verify,
    "joint/rerun": _joint_rerun,
}


def _work(action: str, home, raw: bytearray) -> JSONResponse:
    """Parse the body, run the action and render its answer, all in the worker thread."""
    try:
        return JSONResponse(_ACTIONS[action](home, _request(raw, _REQUESTS[action])), headers=predictions._NO_STORE)
    except _Refusal as refusal:
        return _refused(refusal.status, refusal.code, refusal.message)
    except (OSError, StoreError, sqlite3.Error):
        # A replay's temporary ledger could not be made or used. Nothing in the home is touched.
        return _refused(503, "study_storage_unavailable", _STORAGE)


def register(app: FastAPI) -> None:
    from krellbot.api.app import _gate_state_change

    # One study request at a time per app, from the first byte of its body until its thread ends.
    # Read and set only on the event loop.
    place = {"busy": False}

    async def handle(request: Request, action: str):
        state = request.app.state.krellbot
        denied = _gate_state_change(request, state)
        if denied is not None:
            return denied
        limit = _limit(action)
        declared = request.headers.get("content-length", "")
        if declared.isascii() and declared.isdigit():
            digits = declared.lstrip("0")
            # Counted before int(): a length of thousands of digits is too large, never a crash.
            if len(digits) > len(str(limit)) or int(digits or "0") > limit:
                return _refused(413, "payload_too_large", _TOO_LARGE)
        if place["busy"]:
            return _refused(409, "study_busy", _BUSY)

        place["busy"] = True
        closing = asyncio.ensure_future(predictions._until_set(state.closing))
        raw, chunk, job = bytearray(), None, None
        try:
            chunks = request.stream()
            while True:
                chunk = asyncio.ensure_future(chunks.__anext__())
                # asyncio.wait never cancels the read, so the wait restarts with each chunk.
                await asyncio.wait(
                    {chunk, closing}, timeout=predictions._UPLOAD_IDLE_SECONDS, return_when=asyncio.FIRST_COMPLETED
                )
                if closing.done():
                    return _refused(503, "workstation_stopping", _CLOSING)
                if not chunk.done():
                    return _refused(408, "upload_stopped", _STOPPED)
                try:
                    data = chunk.result()
                except StopAsyncIteration:
                    break
                if len(raw) + len(data) > limit:
                    return _refused(413, "payload_too_large", _TOO_LARGE)
                raw.extend(data)
            job = asyncio.ensure_future(asyncio.to_thread(_work, action, state.home, raw))
        except ClientDisconnect:
            return _refused(400, "upload_stopped", _STOPPED)
        finally:
            if chunk is not None and not chunk.cancel() and not chunk.cancelled():
                # Retrieved, so a read that failed as the workstation stopped logs nothing.
                chunk.exception()
            if job is None:
                closing.cancel()
                place["busy"] = False

        def ended(_):
            # The place is given back when the thread ends, not when this request does.
            place["busy"] = False
            closing.cancel()

        job.add_done_callback(ended)
        # Waits never cancel the job, so a request that ends early cannot free the place while the study runs.
        await asyncio.wait({job, closing}, return_when=asyncio.FIRST_COMPLETED)
        if job.done():
            return job.result()
        # The study runs on in its thread, writing nothing to the home, and gives back the place when it ends.
        return _refused(503, "workstation_stopping", _CLOSING)

    @app.post(_PATH + "export")
    async def study_export(request: Request):
        return await handle(request, "export")

    @app.post(_PATH + "inspect")
    async def study_inspect(request: Request):
        return await handle(request, "inspect")

    @app.post(_PATH + "verify")
    async def study_verify(request: Request):
        return await handle(request, "verify")

    @app.post(_PATH + "rerun")
    async def study_rerun(request: Request):
        return await handle(request, "rerun")

    @app.post(_PATH + "compare")
    async def study_compare(request: Request):
        return await handle(request, "compare")

    @app.post(_PATH + "joint/compare")
    async def study_joint_compare(request: Request):
        return await handle(request, "joint/compare")

    @app.post(_PATH + "joint/export")
    async def study_joint_export(request: Request):
        return await handle(request, "joint/export")

    @app.post(_PATH + "joint/verify")
    async def study_joint_verify(request: Request):
        return await handle(request, "joint/verify")

    @app.post(_PATH + "joint/rerun")
    async def study_joint_rerun(request: Request):
        return await handle(request, "joint/rerun")
