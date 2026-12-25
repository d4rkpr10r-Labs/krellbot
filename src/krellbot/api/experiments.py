"""Make, read and verify portable experiment drafts from Research (X-10; ADRs 0952 and 0953).

Three loopback routes behind the state-change gate call `experiment_verifier` and `experiment_transfer`. Each takes
one flat JSON object of text fields. The body's size is bounded while it arrives, its shape before it is parsed,
and each field's size before that field is parsed. A spot experiment's data can be the CSV Research saves instead
of JSON (ADR 0716). One command runs at a time, in a worker thread, and keeps its place until the thread ends,
whatever happens to its request. Answers use fixed words, never exception text or anything that was sent, and are
never cached.

Nothing is written to the home. Export records as `record` does: only a spot pack meets the home's holdout lock, and
only under the locked pack's id. A copy under another id and every event pack are not checked. Inspect runs nothing.
Verify reruns the experiment in memory, and only when asked.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.requests import ClientDisconnect

from krellbot.api.predictions import _until_set
from krellbot.application import experiment_transfer as transfer
from krellbot.application.experiment_verifier import ExperimentRefused, csv_attachment, record, verify
from krellbot.pack.formats import pack_format
from krellbot.research import experiment_manifest as manifest

_BASE = "/api/v1/experiments"
_NO_STORE = {"Cache-Control": "no-store"}
# An upload that sends nothing for this long gives back its place.
_UPLOAD_IDLE_SECONDS = 60
_SETTINGS = ("starting_cash", "fee_bps", "slippage_bps", "slippage_mult")
# Each field's limit in UTF-8 bytes, checked before the field is parsed. A draft keeps its reader's own limit. A
# pack's canonical form holds at most 256 KiB, and its file may be indented.
_LIMITS = {
    "document": manifest.MAX_BYTES,
    "pack": 1024 * 1024,
    "data": manifest.MAX_BYTES,
    "source": 64,
    **dict.fromkeys(_SETTINGS, 64),
}
# The fields of each body. An export's depend on its source.
_EXPORTS = {
    "rehearsal": frozenset({"source"}),
    "event": frozenset({"source", "pack", "data"}),
    "spot": frozenset({"source", "pack", "data", *_SETTINGS}),
}
# A pack of the other source's kind. The library reads one as settings it cannot use, so these words say which it is.
_OTHER_PACK = {
    "spot": ("event_contract", "This is a prediction pack, not a spot pack."),
    "event": ("spot", "This is a spot pack, not a prediction pack."),
}
# A Research CSV starts with its first column's name, which no JSON text can. A byte order mark before it still
# makes it a CSV, so the CSV's own check refuses it in its own words.
_CSV_STARTS = ("ts_ms", "\ufeffts_ms")
_SHAPES = {
    "export": tuple(_EXPORTS.values()),
    "inspect": (frozenset({"document"}),),
    "verify": (frozenset({"document"}), frozenset({"document", "pack", "data"})),
}
# Each field is one quoted key and one quoted text, so a body has at most this many quotes outside escapes.
_MAX_QUOTES = 4 * max(len(fields) for shapes in _SHAPES.values() for fields in shapes)
# The rehearsal's costs: research's own defaults for its venue (Kraken's paper taker fee, 5 bps of slippage at
# 1x) and the rehearsal's 10,000 starting cash.
_REHEARSAL_CASH = "10000"
_REHEARSAL_COSTS = {
    "fill_model": "next_open",
    "fee_model": "taker, per side",
    "fee_bps": 40,
    "slippage_bps": 5,
    "slippage_mult": "1",
}

_INVALID_REQUEST = (400, "invalid_request", "Send one JSON object of text fields, without query parameters.")
_TOO_LARGE = (413, "too_large", "Each experiment file can hold at most 24 MiB, and a pack at most 1 MiB.")
_BUSY = (409, "experiment_busy", "Another experiment command is still running. Try again when it ends.")
_UPLOAD_STOPPED = "The upload stopped before it finished. Try again."
_STOPPING = (503, "workstation_stopping", "The workstation is stopping. Start it again, then try again.")
_FAILED = (500, "experiment_failed", "The experiment command could not finish. Try again.")
_INVALID_FILE = (400, "invalid_file", "The pack and the data must each be one JSON file.")
_EXPORT_INVALID = "Krellbot could not record this experiment. Check the files and the settings."
_DRAFT_INVALID = "Invalid experiment draft."
_VERIFY_INVALID = "Krellbot could not check this draft with these files."
# Only these words from the libraries may leave: each is fixed text that names no input.
_PUBLIC_MESSAGES = frozenset(
    {
        # experiment_transfer
        "Invalid experiment draft bytes.",
        "Invalid experiment draft.",
        "Invalid experiment draft window.",
        "Experiment draft hash mismatch.",
        "Unrecognized embedded example.",
        "Choose the original pack and input data.",
        "The original pack or data hash does not match.",
        "Use the embedded example without extra attachments.",
        # experiment_verifier, and the manifest it seals and reads with
        "Unsupported experiment pack.",
        "Invalid experiment data.",
        "Invalid experiment candle.",
        (
            "Use the CSV exactly as Research saved it: its first line ts_ms,open,high,low,close,volume, then one row"
            " per bar, each ending in a line break."
        ),
        "A CSV names no market, so its pack must list exactly one. Use a krellbot.candles.v1 file with this pack.",
        "Invalid experiment settings.",
        "Invalid spot settings.",
        "Experiment needs more work than v1 allows.",
        "Experiment too large.",
        "Invalid experiment document.",
    }
)
# Why a home refuses a run. The library's own words name the pack's id, which can be the sender's text.
_REFUSALS = {
    "holdout_overlap": "This data overlaps a holdout locked on this workstation",
    "holdout_lock_changed": "This workstation locked this strategy's holdout to other dates",
    "holdout_locks_unreadable": "Krellbot cannot read this workstation's holdout locks",
    "numeric_out_of_range": "The run went past the supported number range",
}
_REFUSED = "This workstation refused the run"
# What the libraries raise for input they refuse. They promise ValueError; the rest is defence.
_REFUSED_INPUT = (ValueError, RecursionError, TypeError, LookupError, AttributeError, ArithmeticError)


class _Refusal(Exception):
    """A fixed answer, raised from a command's checks."""


def _refused(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status, headers=_NO_STORE)


def _public(exc: Exception, fallback: str) -> str:
    return str(exc) if str(exc) in _PUBLIC_MESSAGES else fallback


def _refusal(code: str, outcome: str) -> str:
    return f"{_REFUSALS.get(code, _REFUSED)}, so {outcome}."


def _body_limit(command: str) -> int:
    # A JSON string can take two bytes for each byte of its text, as a quote or a backslash does.
    largest = max(sum(_LIMITS[field] for field in fields) for fields in _SHAPES[command])
    return 2 * largest + 4096


def _flat(raw: bytes) -> bool:
    """Whether the body can only be one object of scalars, judged before parsing.

    Escapes go first, so every quote left opens or closes a string. Outside strings there must then be one brace
    pair and no bracket. The quotes are counted first, so splitting on them stays small.
    """
    text = raw.replace(b"\\\\", b"").replace(b'\\"', b"")
    if text.count(b'"') > _MAX_QUOTES:
        return False
    outside = b"".join(text.split(b'"')[::2])
    return outside.count(b"{") == 1 and outside.count(b"}") == 1 and b"[" not in outside


def _no_number(_text):
    raise ValueError("Unsupported number.")


def _fields(raw: bytes, command: str) -> dict[str, str]:
    """The body's text fields: one flat object with an expected set of fields, each within its own limit."""
    if not _flat(raw):
        raise _Refusal(*_INVALID_REQUEST)
    try:
        body = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=manifest._unique,
            parse_constant=_no_number,
            parse_float=_no_number,
            parse_int=_no_number,
        )
    except (ValueError, RecursionError):
        raise _Refusal(*_INVALID_REQUEST) from None
    if (
        not isinstance(body, dict)
        or frozenset(body) not in _SHAPES[command]
        or not all(isinstance(value, str) for value in body.values())
    ):
        raise _Refusal(*_INVALID_REQUEST)
    for field, value in body.items():
        try:
            size = len(value.encode("utf-8"))
        except UnicodeEncodeError:
            # A lone surrogate: no UTF-8 file holds one.
            raise _Refusal(*_INVALID_REQUEST) from None
        if size > _LIMITS[field]:
            raise _Refusal(*_TOO_LARGE)
    return body


def _parsed(text: str):
    """A pack or data file, read as the manifest reads JSON: object count first, then unique keys."""
    raw = text.encode("utf-8")
    if raw.count(b"{") + raw.count(b"[") > manifest._MAX_CONTAINERS:
        raise _Refusal(*_INVALID_FILE)
    try:
        return json.loads(text, object_pairs_hook=manifest._unique, parse_constant=_no_number)
    except (ValueError, RecursionError):
        raise _Refusal(*_INVALID_FILE) from None


def _data(pack, text: str):
    """The data for ``pack``: a spot pack's Research CSV, read as the attachment it stands for, or one JSON file."""
    if pack_format(pack) == "spot" and text.startswith(_CSV_STARTS):
        return csv_attachment(pack, text)
    return _parsed(text)


def _basis_points(text: str) -> int:
    if not (text.isascii() and text.isdigit() and len(text) <= 5):
        raise ValueError("Invalid spot settings.")
    return int(text)


def _answer(payload: dict) -> JSONResponse:
    return JSONResponse(payload, headers=_NO_STORE)


def _sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _export(home, raw: bytes) -> JSONResponse:
    """A draft of the rehearsal or of local files, recorded on this home and never saved."""
    try:
        fields = _fields(raw, "export")
        source = fields["source"]
        if frozenset(fields) != _EXPORTS.get(source):
            raise _Refusal(*_INVALID_REQUEST)
        if source == "rehearsal":
            pack, data = transfer.sample()
            body = record(home, pack, data, starting_cash=_REHEARSAL_CASH, costs=dict(_REHEARSAL_COSTS))
        else:
            pack = _parsed(fields["pack"])
            data = _data(pack, fields["data"]) if source == "spot" else _parsed(fields["data"])
            if pack_format(pack) == _OTHER_PACK[source][0]:
                raise _Refusal(400, "invalid_experiment", _OTHER_PACK[source][1])
            if source == "event":
                body = record(home, pack, data)
            else:
                costs = {
                    "fill_model": "next_open",
                    "fee_model": "taker, per side",
                    "fee_bps": _basis_points(fields["fee_bps"]),
                    "slippage_bps": _basis_points(fields["slippage_bps"]),
                    "slippage_mult": fields["slippage_mult"],
                }
                body = record(home, pack, data, starting_cash=fields["starting_cash"], costs=costs)
        document = transfer.export(body)
        draft = transfer.inspect(document)
    except _Refusal as refusal:
        return _refused(*refusal.args)
    except ExperimentRefused as exc:
        return _refused(409, "experiment_refused", _refusal(exc.code, "no draft was made"))
    except _REFUSED_INPUT as exc:
        return _refused(400, "invalid_experiment", _public(exc, _EXPORT_INVALID))
    # Canonical JSON is ASCII, so the text is the draft's exact bytes.
    return _answer({"document": document.decode("ascii"), "sha256": _sha256(document), "draft": draft})


def _inspect(_home, raw: bytes) -> JSONResponse:
    """What a draft claims. Nothing runs and nothing is attached."""
    try:
        document = _fields(raw, "inspect")["document"].encode("utf-8")
        draft = transfer.inspect(document)
    except _Refusal as refusal:
        return _refused(*refusal.args)
    except _REFUSED_INPUT as exc:
        return _refused(400, "invalid_draft", _public(exc, _DRAFT_INVALID))
    return _answer({"sha256": _sha256(document), "draft": draft})


def _verify(home, raw: bytes) -> JSONResponse:
    """The draft rerun on this home with the files it names by digest, or with the rehearsal it carries."""
    try:
        fields = _fields(raw, "verify")
        document = fields["document"].encode("utf-8")
        files = {}
        if "pack" in fields:
            pack = _parsed(fields["pack"])
            files = {"pack": pack, "data": _data(pack, fields["data"])}
        body, data = transfer.attach(document, **files)
        result = verify(home, body, data)
    except _Refusal as refusal:
        return _refused(*refusal.args)
    except _REFUSED_INPUT as exc:
        return _refused(400, "invalid_draft", _public(exc, _VERIFY_INVALID))
    if result["status"] == "refused":
        code = result["reason"]
        result = {
            **result,
            "reason": code if code in _REFUSALS else "refused",
            "message": _refusal(code, "it was not verified"),
        }
    return _answer({"sha256": _sha256(document), "result": result})


_COMMANDS = {"export": _export, "inspect": _inspect, "verify": _verify}


async def _body(request: Request, closing: asyncio.Future, limit: int):
    """The whole body, or the refusal that ended its upload."""
    chunks = request.stream()
    raw = bytearray()
    chunk = None
    try:
        while True:
            chunk = asyncio.ensure_future(chunks.__anext__())
            # asyncio.wait never cancels the read, so the wait restarts with each chunk.
            await asyncio.wait({chunk, closing}, timeout=_UPLOAD_IDLE_SECONDS, return_when=asyncio.FIRST_COMPLETED)
            if closing.done():
                return _STOPPING
            if not chunk.done():
                return (408, "upload_stopped", _UPLOAD_STOPPED)
            try:
                data = chunk.result()
            except StopAsyncIteration:
                return bytes(raw)
            if len(raw) + len(data) > limit:
                return _TOO_LARGE
            raw.extend(data)
    except ClientDisconnect:
        return (400, "upload_stopped", _UPLOAD_STOPPED)
    finally:
        if chunk is not None and not chunk.cancel() and not chunk.cancelled():
            # Retrieved, so a read that failed as the workstation stopped logs nothing.
            chunk.exception()


def register(app: FastAPI) -> None:
    from krellbot.api.app import _gate_state_change

    # One command at a time in this app, from its request until its thread ends.
    running = {"busy": False}

    async def run(request: Request, command: str):
        state = request.app.state.krellbot
        denied = _gate_state_change(request, state)
        if denied is not None:
            return denied
        if request.query_params or request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
            return _refused(*_INVALID_REQUEST)
        limit = _body_limit(command)
        declared = request.headers.get("content-length", "")
        if declared.isascii() and declared.isdigit():
            digits = declared.lstrip("0")
            # Counted before int(): a length of thousands of digits is too large, never a crash.
            if len(digits) > len(str(limit)) or int(digits or "0") > limit:
                return _refused(*_TOO_LARGE)
        if running["busy"]:
            return _refused(*_BUSY)
        running["busy"] = True
        closing = asyncio.ensure_future(_until_set(state.closing))
        job = None
        try:
            raw = await _body(request, closing, limit)
            if isinstance(raw, tuple):
                return _refused(*raw)
            # Parsing and every check run in the thread, off the event loop.
            job = asyncio.ensure_future(asyncio.to_thread(_COMMANDS[command], state.home, raw))
        finally:
            if job is None:
                closing.cancel()
                running["busy"] = False

        def ended(done: asyncio.Future) -> None:
            # The place is given back when the thread ends, not when this request does.
            running["busy"] = False
            closing.cancel()
            if not done.cancelled():
                # Retrieved, so a thread that failed after its request ended logs nothing more.
                done.exception()

        job.add_done_callback(ended)
        # The wait never cancels the job, so a cancelled request cannot free the place while the thread runs.
        await asyncio.wait({job, closing}, return_when=asyncio.FIRST_COMPLETED)
        if not job.done():
            # The thread cannot be stopped part way. It runs to its end, then gives back the place.
            return _refused(*_STOPPING)
        try:
            return job.result()
        except Exception as exc:  # noqa: BLE001 - any other failure reads "could not finish", never its text.
            logging.getLogger("krellbot.api").warning("experiment %s failed: %s", command, type(exc).__name__)
            return _refused(*_FAILED)

    @app.post(_BASE + "/export")
    async def export_experiment(request: Request):
        """Record the rehearsal, or a spot or event pack on local data, and answer with its draft."""
        return await run(request, "export")

    @app.post(_BASE + "/inspect")
    async def inspect_experiment(request: Request):
        """Read what a draft claims. Nothing runs."""
        return await run(request, "inspect")

    @app.post(_BASE + "/verify")
    async def verify_experiment(request: Request):
        """Rerun a draft here and answer with the first mismatch, a refusal or a match."""
        return await run(request, "verify")
