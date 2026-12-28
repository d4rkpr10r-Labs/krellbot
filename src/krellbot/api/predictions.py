"""Authenticated prediction-market discovery and local paper commands."""

from __future__ import annotations

import asyncio
import json
import logging
import tempfile
import threading

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

from krellbot.application import live_gate
from krellbot.application.markets import prediction_offline, prediction_providers, read_market
from krellbot.predictions.public_http import PredictionReadError

_BASE = "/api/v1/markets/prediction"
_PAPER = "/api/v1/prediction-paper"
_NO_STORE = {"Cache-Control": "no-store"}
# A large recording upload that sends nothing for this long gives back its place.
_UPLOAD_IDLE_SECONDS = 60
# A replay still running this long after every check passed answers 200 at once. JSON whitespace
# then follows at this interval until the result, so no idle browser or proxy ends the request.
_HEARTBEAT_SECONDS = 15
# How soon a stopping workstation ends an upload or a replay. Operations status streams wake as often.
_WAKE_SECONDS = 0.25
_STREAM_HEADERS = {"Cache-Control": "no-store", "X-Accel-Buffering": "no"}
_IMPORT_BUSY = "Another recording import is still running."
_UPLOAD_STOPPED = "The recording upload stopped before it finished. Try again."
_IMPORT_STORAGE = "Temporary storage for this recording is unavailable."
_IMPORT_ENDED = "The replay stopped because its request ended."
_IMPORT_CLOSING = "The workstation is stopping. Start it again to replay the recording."
_IMPORT_INVALID = "Invalid recording or replay strategy."
_PREVIEW_INVALID = "Invalid recording. Check its JSON, observation times and books."
_HISTORY_HOLDOUT = "The local forecast holdout blocks this replay."


# Only these operator-facing strings may leave the application boundary. JSON,
# database and provider exceptions can contain parts of the submitted data.
_PUBLIC_MESSAGES = (
    "The submitted data is too large.",
    "Expected a JSON object.",
    "Unknown or repeated query parameter.",
    "Choose Kalshi or Polymarket.",
    "Choose a valid prediction market.",
    "Supply a recording and strategy.",
    "Compare a saved strategy with its recording and scenario hashes.",
    "Check the forecast history: every field, time, outcome and reading.",
    "Scenario changed. Replay the recording again.",
    "Choose a decision in the recording.",
    "Paper history unavailable.",
    _HISTORY_HOLDOUT,
    "Invalid execution scenario.",
    "Queue and latency replay does not model bid-triggered exits.",
    "Supply 2 to 10000 observations.",
    "Supply 1 to 10000 observations.",
    _IMPORT_BUSY,
    _UPLOAD_STOPPED,
    _IMPORT_STORAGE,
    _IMPORT_ENDED,
    _IMPORT_CLOSING,
    _PREVIEW_INVALID,
    "Choose a valid version 2 prediction pack.",
    "The pack must match the recorded provider and market.",
    "This run ID already has a different prediction pack.",
    "Supply 2 to 100 observations.",
    "Order observations by strictly increasing capture time.",
    "Invalid recording or replay strategy.",
    "The strategy pack does not match its saved revision.",
    "The recording does not match the strategy pack market.",
    "Polymarket token identity unavailable. Capture a new recording.",
    "Polymarket condition or outcome token mismatch.",
    "Recorded settlement evidence contradicts the market state or observation time. Capture a new recording.",
    "Recorded settlement unit does not match the provider. Capture a new recording.",
    "A later observation moves the opening time past a book the replay could use. Capture a new recording.",
    "Market identity changed during the recording.",
    "Recording SHA-256 does not match. Check the selected file.",
    "Unknown paper action.",
    "New entries are frozen. Check Operations before starting or resuming a run.",
    "Paper commands require public provider data.",
    "Supply a bounded, unique request_id for this tick.",
    "Another prediction command is still running.",
    "This run ID already has a different strategy.",
    "Unknown prediction run.",
    "A stopped run cannot resume.",
    "This run's saved state is not recognized, so it cannot resume.",
    "Use a current forecast with an expiry within 30 days of its observation.",
    "Use the numeric Polymarket market ID.",
    "Supply a short, printable forecast source.",
    "Capital and order quantity must be positive and at most 1,000,000.",
    "Use at most two decimal places for the order quantity.",
    "The forecast and minimum edge must be probabilities; the minimum edge must be below one.",
    "Public market data is unavailable.",
    "The provider is busy. Try again shortly.",
    "The offline market fixture is unavailable.",
    "The offline fixture has no data for this request.",
    "Set a whole capture budget from 0 to 10 for Kalshi, Polymarket or both.",
    "Capture requires public provider data.",
    "Another capture pass is still running.",
    "The local capture archive could not be read or written.",
    "The local forecast records could not be read.",
    "The local forecast records could not be read or written.",
    "Check the contract, the counts, the source and both times.",
    "The estimate changed after review. Review it again.",
    "The local store is busy. Try again shortly.",
    "The saved event family limits could not be read. Restore them before freezing a split.",
    "The local capture archive could not be read. Repair or move it before freezing a split.",
    "The local capture archive is busy. Try again shortly.",
    "The local capture archive has an unfinished write. The next capture pass clears it. Then try again.",
    "Review both legs and check the paired observations.",
    # A frozen BTC study: create, inspect, verify or rerun one decision (api/studies.py).
    "Send one JSON object with the study files as text.",
    "Choose a decision in the study file.",
    "Choose a study file of at most 24 MiB that Krellbot wrote.",
    "The study file does not match its own digest.",
    "Check the cases: a JSON list of 1 to 128 complete BTC study cases, one per contract.",
    "Another study request is still running.",
    "The study upload stopped before it finished. Try again.",
    "The workstation is stopping. Start it again to run the study.",
    "Temporary storage for this study is unavailable.",
    "The local forecast records could not be read, so no study ran.",
    "The local holdout locks could not be read, so no study ran.",
    # The shared Polymarket request window, which a wallet refresh also uses.
    "The provider is paused after failures.",
    "No local provider request slot became free.",
    "Choose track, refresh or remove for one address.",
    "Use a public address: 0x and 40 hexadecimal characters.",
    "Track this address first.",
    "Track at most eight addresses.",
    "Another wallet change is still running.",
    "Wait 15 seconds between refreshes of one address.",
    "This computer's clock is out of step with the wallet history. Check the clock.",
    "Refresh requires public provider data.",
    "Polymarket returned trades that could not be checked. Nothing was saved.",
    "The saved wallet history could not be read.",
    "Cannot save wallet history.",
    # A paper copy experiment on a saved wallet history.
    "Check the copy experiment settings.",
    "The wallet history changed. Read it again.",
    "This address has no saved trades. Refresh it first.",
    "The paper copy experiment could not run.",
    "Another copy experiment is still running.",
    "Check both sets of contracts and exclusions.",
    # A joint pack 3 paper experiment (api/joint.py).
    "Choose a joint pack of at most 64 KiB that passes lint.",
    "This pack is not the revision you inspected. Inspect it again.",
    "This revision is not saved. Save it as a draft again.",
    (
        "The saved copy of this revision is damaged or incomplete, and saving again cannot replace it. "
        "If this answer stays the same a moment later, move <revision SHA-256>.json out of the drafts folder in the "
        "Krellbot home, then save it again as a new draft."
    ),
    "Check the event recording and the spot history.",
    "Supply exactly one event recording and one spot history.",
    "The recorded contract terms are not the ones this pack names.",
    "The local holdout locks could not be read.",
    "The local files for this experiment could not be read or written.",
    # A joint decision studied from its saved revision and inputs (api/studies.py).
    "The decision no longer replays to the receipt sent. Replay it again.",
)
_FALLBACK_MESSAGES = {
    400: "Check the market, strategy and request fields.",
    403: "This prediction operation is unavailable.",
    404: "The requested market or run could not be found.",
    409: "Refresh the run and try again.",
    502: "The provider returned unusable market data.",
    503: "Public market data is unavailable.",
}


def _error(exc: PredictionReadError) -> JSONResponse:
    headers = _NO_STORE.copy()
    if exc.retry_after is not None:
        headers["Retry-After"] = str(exc.retry_after)
    message = next(
        (text for text in _PUBLIC_MESSAGES if text == str(exc)),
        _FALLBACK_MESSAGES.get(exc.status, "The prediction request could not be completed."),
    )
    return JSONResponse({"error": {"code": exc.code, "message": message}}, status_code=exc.status, headers=headers)


async def _until_set(flag: threading.Event):
    """Return once another thread sets the flag. The launcher sets `closing` from its own thread."""
    while not flag.is_set():
        await asyncio.sleep(_WAKE_SECONDS)


def _ending(response: JSONResponse) -> bytes:
    """The end of a streamed 200: the result, or a refusal that names the status it would have had."""
    if response.status_code == 200:
        return response.body
    error = json.loads(response.body)["error"]
    return json.dumps({"error": {**error, "status": response.status_code}}, separators=(",", ":")).encode()


async def _heartbeats(job: asyncio.Future, stop: threading.Event):
    """Whitespace until the replay ends, then its result or refusal. The status line already said 200."""
    try:
        while not job.done():
            await asyncio.wait({job}, timeout=_HEARTBEAT_SECONDS)
            if not job.done():
                yield b" "
        try:
            response = job.result()
        except Exception as exc:  # noqa: BLE001 — after the status line, any failure ends the body in fixed words.
            logging.getLogger("krellbot.api").warning("recording replay failed: %s", type(exc).__name__)
            response = _error(PredictionReadError(500, "replay_failed", ""))
        yield _ending(response)
    finally:
        # However the response ends, the replay stops at its next observation.
        stop.set()


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON property")
        result[key] = value
    return result


async def _payload(request: Request, limit: int):
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > limit:
            return _error(PredictionReadError(413, "payload_too_large", "The submitted data is too large."))
        raw.extend(chunk)
    try:
        body = json.loads(raw, object_pairs_hook=_unique_keys)
        if not isinstance(body, dict):
            raise TypeError
        return body
    except (TypeError, ValueError, RecursionError):
        return _error(PredictionReadError(400, "invalid_request", "Expected a JSON object with unique properties."))


def register(app: FastAPI) -> None:
    from krellbot.api.app import _gate_get, _gate_state_change

    def scope(request: Request, native: bool) -> bool:
        """Exactly one version 2 review header on a native route, and none on a declaration route."""
        from krellbot.application.rule_mapping import NATIVE

        return request.headers.getlist("x-krellbot-pair-review") == ([NATIVE] if native else [])

    async def candidates(request: Request, native: bool):
        from krellbot.application.cross_venue import scan

        state = request.app.state.krellbot
        denied = _gate_state_change(request, state)
        if denied is not None:
            return denied
        body = await _payload(request, 2 * 1024 * 1024)
        if isinstance(body, JSONResponse):
            return body
        try:
            if not scope(request, native) or set(body) != {"kalshi", "polymarket", "exclude", "at_ms"}:
                raise ValueError
            result = await run_in_threadpool(scan, state.home, native=native, **body)
            return JSONResponse(result, headers=_NO_STORE)
        except (TypeError, ValueError, KeyError, ArithmeticError, RecursionError):
            return _error(
                PredictionReadError(400, "invalid_candidates", "Check both sets of contracts and exclusions.")
            )

    async def study(request: Request, native: bool):
        from krellbot.application.paired_simulation import simulate

        state = request.app.state.krellbot
        denied = _gate_state_change(request, state)
        if denied is not None:
            return denied
        body = await _payload(request, 256 * 1024)
        if isinstance(body, JSONResponse):
            return body
        try:
            fields = {"contracts", "observations", "at_ms", "quantity", "kalshi_side"}
            # A version 2 study names the approval it reproduces.
            if not scope(request, native) or set(body) != (fields | {"sha256"} if native else fields):
                raise ValueError
            result = await run_in_threadpool(simulate, state.home, native=native, **body)
            return JSONResponse(result, headers=_NO_STORE)
        except (TypeError, ValueError, KeyError, ArithmeticError, RecursionError):
            return _error(
                PredictionReadError(400, "invalid_pair", "Review both legs and check the paired observations.")
            )

    async def review(request: Request, native: bool):
        from krellbot.application.cross_venue import native_review
        from krellbot.application.rule_mapping import RuleReview

        state = request.app.state.krellbot
        denied = _gate_state_change(request, state)
        if denied is not None:
            return denied
        # A version 2 review carries both captures, as the study it approves does.
        body = await _payload(request, (256 if native else 128) * 1024)
        if isinstance(body, JSONResponse):
            return body
        try:
            # A native review also carries both captures and the reference time.
            extra = {"observations", "at_ms"} if native else set()
            shapes = ({"contracts", *extra}, {"contracts", "sha256", "decision", *extra})
            if not scope(request, native) or set(body) not in shapes:
                raise ValueError
            observed = [body.pop(key) for key in ("observations", "at_ms") if native]
            if native:
                reviewer = await run_in_threadpool(native_review, state.home, body["contracts"], *observed)
                if "sha256" in body:
                    # A decision answers with both declarations. Text that answer cannot carry, such as a lone
                    # surrogate, is refused here, before anything is saved, rather than after.
                    JSONResponse(await run_in_threadpool(reviewer.inspect, body["contracts"]))
            else:
                reviewer = RuleReview(state.home)
            data = await run_in_threadpool(reviewer.decide if "sha256" in body else reviewer.inspect, **body)
            return JSONResponse(data, headers=_NO_STORE)
        except (ValueError, OSError, RecursionError):
            return _error(
                PredictionReadError(400, "invalid_pair", "Check both contracts and review their exact terms.")
            )

    # The declaration routes review and study the supplied terms alone. The native-v2 routes also bind what both
    # captures are, under the review header. A decision made on one never counts on the other.
    @app.post("/api/v1/research/candidates")
    async def venue_candidates(request: Request):
        return await candidates(request, False)

    @app.post("/api/v1/research/paired-simulation")
    async def paired_simulation(request: Request):
        return await study(request, False)

    @app.post("/api/v1/research/rule-review")
    async def rule_review(request: Request):
        return await review(request, False)

    @app.post("/api/v1/research/native-v2/candidates")
    async def native_venue_candidates(request: Request):
        return await candidates(request, True)

    @app.post("/api/v1/research/native-v2/paired-simulation")
    async def native_paired_simulation(request: Request):
        return await study(request, True)

    @app.post("/api/v1/research/native-v2/rule-review")
    async def native_rule_review(request: Request):
        return await review(request, True)

    def read(request: Request, market_id: str | None = None, *, book: bool = False):
        state = request.app.state.krellbot
        denied = _gate_get(request, state)
        if denied is not None:
            return denied
        query = request.query_params
        allowed = (
            {"provider", "limit", "cursor", "q", "group", "closes", "prior"} if market_id is None else {"provider"}
        )
        if any(k not in allowed or len(query.getlist(k)) != 1 for k in query):
            return _error(PredictionReadError(400, "invalid_market_request", "Unknown or repeated query parameter."))
        try:
            body = read_market(
                state.home,
                provider=query.get("provider", "kalshi"),
                market_id=market_id,
                book=book,
                limit=query.get("limit", "20"),
                cursor=query.get("cursor"),
                q=query.get("q", ""),
                group=query.get("group", ""),
                closes=query.get("closes", ""),
                prior=query.get("prior", ""),
                transport=state.prediction_transport,
            )
        except PredictionReadError as exc:
            return _error(exc)
        return JSONResponse(body, headers=_NO_STORE)

    @app.get(_BASE)
    def markets(request: Request):
        return read(request)

    @app.get(_BASE + "/{market_id}")
    def market(request: Request, market_id: str):
        return read(request, market_id)

    @app.get(_BASE + "/{market_id}/book")
    def book(request: Request, market_id: str):
        return read(request, market_id, book=True)

    @app.get(_BASE + "/{market_id}/history")
    def market_history(request: Request, market_id: str):
        state = request.app.state.krellbot
        denied = _gate_get(request, state)
        if denied is not None:
            return denied
        query = request.query_params
        if query.get("provider") == "polymarket":
            from krellbot.data.polymarket_history import read_history
        else:
            from krellbot.data.kalshi_history import read_history

        if any(len(query.getlist(key)) != 1 for key in query):
            return _error(PredictionReadError(400, "invalid_history_request", "Use each history parameter once."))
        try:
            result = read_history(
                state.home, market_id, dict(query), offline=prediction_offline(), transport=state.prediction_transport
            )
        except PredictionReadError as exc:
            return _error(exc)
        return JSONResponse(result, headers=_NO_STORE)

    from krellbot.api import history_windows

    history_windows.register(app, _BASE)

    @app.get(_BASE + "/{market_id}/observation")
    def observation(request: Request, market_id: str):
        state = request.app.state.krellbot
        denied = _gate_get(request, state)
        if denied is not None:
            return denied
        from krellbot.predictions.replay import capture

        if set(request.query_params) - {"provider"} or len(request.query_params.getlist("provider")) > 1:
            return _error(PredictionReadError(400, "invalid_market_request", "Unknown or repeated query parameter."))
        try:
            recording = capture(
                state.home, request.query_params.get("provider", "kalshi"), market_id, state.prediction_transport
            )
        except PredictionReadError as exc:
            return _error(exc)
        return JSONResponse(recording, headers=_NO_STORE)

    from krellbot.api import discovery as _discovery
    from krellbot.api import studies as _studies
    from krellbot.api import wallets as _wallets

    _discovery.register(app)
    _studies.register(app)
    _wallets.register(app)

    @app.post("/api/v1/prediction-replay")
    async def prediction_replay(request: Request):
        denied = _gate_state_change(request, request.app.state.krellbot)
        if denied is not None:
            return denied
        from krellbot.predictions.replay import MAX_BYTES

        body = await _payload(request, MAX_BYTES)
        if isinstance(body, JSONResponse):
            return body
        return await run_in_threadpool(replay_response, request.app.state.krellbot.home, body)

    def replay_response(home, body):
        from krellbot.api.watch_recording import _refused
        from krellbot.application.watch_recording import Refused
        from krellbot.predictions.replay import replay

        if (
            set(body) - {"recording_sha256", "comparison", "execution"} != {"recording", "strategy"}
            or not isinstance(body.get("recording_sha256", ""), str)
            or not isinstance(body.get("comparison", {}), dict)
        ):
            return _error(PredictionReadError(400, "invalid_replay", "Supply a recording and strategy."))
        if not isinstance(body.get("execution", {}), dict):
            return _error(PredictionReadError(400, "invalid_replay", "Invalid execution scenario."))
        try:
            result = replay(home=home, **body)
        except Refused as exc:
            # The sealed holdout's refusal, in watch export's words and status (ADR 0829).
            return _refused(exc.code)
        except (KeyError, TypeError, ValueError, ArithmeticError, RecursionError, OverflowError) as exc:
            return _error(PredictionReadError(400, "invalid_replay", str(exc)))
        return JSONResponse(result, headers=_NO_STORE)

    # One large import, preview or history replay at a time per app, until its thread ends.
    # Read and set only on the event loop.
    importing = {"busy": False}

    async def disconnected(request: Request):
        """Return once the client has left. After the body, a server sends nothing else."""
        while (await request.receive())["type"] != "http.disconnect":
            pass

    @app.post("/api/v1/prediction-replay/import")
    async def prediction_import(request: Request):
        return await recording_upload(request, preview=False)

    @app.post("/api/v1/prediction-replay/preview")
    async def prediction_preview(request: Request):
        # The recording file alone, checked as a replay checks it. It holds the import's place, but nothing runs.
        return await recording_upload(request, preview=True)

    history_path = "/api/v1/prediction-replay/history"

    @app.post(history_path)
    async def remember(request: Request):
        return await recording_upload(request, preview=False, save=True)

    @app.get(history_path)
    def list_history(request: Request):
        from krellbot.predictions.replay_history import history

        state = request.app.state.krellbot
        denied = _gate_get(request, state)
        if denied is not None:
            return denied
        try:
            return JSONResponse(history(state.home), headers=_NO_STORE)
        except (OSError, ValueError):
            return _error(PredictionReadError(503, "history_error", "Paper history unavailable."))

    @app.post(history_path + "/{reference}")
    async def reopen(request: Request, reference: str):
        return await recording_upload(request, preview=False, reference=reference)

    async def recording_upload(request: Request, *, preview: bool, save: bool = False, reference: str | None = None):
        state = request.app.state.krellbot
        denied = _gate_state_change(request, state)
        if denied is not None:
            return denied
        from krellbot.predictions.recording_stream import MAX_UPLOAD, Cancelled, read_import

        declared = request.headers.get("content-length", "")
        if declared.isascii() and declared.isdigit():
            digits = declared.lstrip("0")
            # Counted before int(): a length of thousands of digits is too large, never a crash.
            if len(digits) > len(str(MAX_UPLOAD)) or int(digits or "0") > MAX_UPLOAD:
                return _error(PredictionReadError(413, "payload_too_large", "The submitted data is too large."))
        if importing["busy"]:
            return _error(PredictionReadError(409, "import_busy", _IMPORT_BUSY))

        loop = asyncio.get_running_loop()
        stop = threading.Event()
        checked = loop.create_future()

        def announce():
            # From the replay thread: every check of the recording passed and its first observation is next.
            loop.call_soon_threadsafe(lambda: checked.done() or checked.set_result(None))

        def recover_history(reference):
            from krellbot.application.watch_recording import Refused
            from krellbot.predictions.replay_history import reopen_replay

            try:
                return JSONResponse(
                    reopen_replay(state.home, reference, stop=stop, announce=announce), headers=_NO_STORE
                )
            except Refused:
                return _error(PredictionReadError(409, "holdout_refused", _HISTORY_HOLDOUT))
            except (OSError, KeyError, TypeError, ValueError, ArithmeticError, RecursionError, AttributeError):
                return _error(PredictionReadError(409, "unverified_history", "Paper history unavailable."))

        def run(upload, size):
            # The thread owns the spool file from here and closes it, whatever happens to the request.
            try:
                if reference is not None:
                    return recover_history(reference)
                if preview:
                    from krellbot.predictions.replay import recording_preview

                    with read_import(upload, _unique_keys, stop, preview=True) as body:
                        return JSONResponse({"bytes": size, **recording_preview(body["recording"])}, headers=_NO_STORE)
                with read_import(upload, _unique_keys, stop, announce) as body:
                    if save:
                        from krellbot.application.watch_recording import Refused
                        from krellbot.predictions.replay_history import save_replay

                        if (
                            set(body) - {"recording_sha256", "execution"} != {"recording", "strategy"}
                            or not isinstance(body.get("recording_sha256", ""), str)
                            or not isinstance(body.get("execution", {}), dict)
                        ):
                            return _error(PredictionReadError(400, "invalid_replay", _IMPORT_INVALID))
                        try:
                            result = save_replay(state.home, **body)
                        except Refused:
                            return _error(PredictionReadError(409, "holdout_refused", _HISTORY_HOLDOUT))
                        return JSONResponse(result, headers=_NO_STORE)
                    return replay_response(state.home, body)
            except Cancelled:
                if state.closing.is_set():
                    return _error(PredictionReadError(503, "workstation_stopping", _IMPORT_CLOSING))
                return _error(PredictionReadError(409, "replay_stopped", _IMPORT_ENDED))
            except (KeyError, TypeError, ValueError, ArithmeticError, RecursionError, OverflowError) as exc:
                if preview:
                    text = str(exc) if str(exc) in _PUBLIC_MESSAGES else _PREVIEW_INVALID
                    return _error(PredictionReadError(400, "invalid_recording", text))
                text = str(exc) if str(exc) in _PUBLIC_MESSAGES else _IMPORT_INVALID
                return _error(PredictionReadError(400, "invalid_replay", text))
            except OSError:
                return _error(PredictionReadError(503, "storage_error", _IMPORT_STORAGE))
            finally:
                if upload is not None:
                    upload.close()

        importing["busy"] = True
        closing = asyncio.ensure_future(_until_set(state.closing))
        upload = chunk = job = None
        try:
            # An unnamed file on POSIX and delete-on-close on Windows, so a crash leaves nothing behind.
            if reference is None:
                upload = tempfile.TemporaryFile()  # noqa: SIM115 - the replay thread closes it once it starts
            chunks = request.stream()
            size = 0
            while True:
                chunk = asyncio.ensure_future(chunks.__anext__())
                # asyncio.wait never cancels the read, so the wait restarts with each chunk.
                await asyncio.wait({chunk, closing}, timeout=_UPLOAD_IDLE_SECONDS, return_when=asyncio.FIRST_COMPLETED)
                if closing.done():
                    return _error(PredictionReadError(503, "workstation_stopping", _IMPORT_CLOSING))
                if not chunk.done():
                    return _error(PredictionReadError(408, "upload_stopped", _UPLOAD_STOPPED))
                try:
                    data = chunk.result()
                except StopAsyncIteration:
                    break
                size += len(data)
                if size > MAX_UPLOAD:
                    return _error(PredictionReadError(413, "payload_too_large", "The submitted data is too large."))
                if data and upload is not None:
                    await asyncio.to_thread(upload.write, data)
            job = asyncio.ensure_future(asyncio.to_thread(run, upload, size))
        except ClientDisconnect:
            return _error(PredictionReadError(400, "upload_stopped", _UPLOAD_STOPPED))
        except OSError:
            return _error(PredictionReadError(503, "storage_error", _IMPORT_STORAGE))
        finally:
            if chunk is not None and not chunk.cancel() and not chunk.cancelled():
                # Retrieved, so a read that failed as the workstation stopped logs nothing.
                chunk.exception()
            if job is None:
                closing.cancel()
                importing["busy"] = False
                if upload is not None:
                    upload.close()
        listener = asyncio.ensure_future(disconnected(request))
        for watcher in (listener, closing):
            # Once the client leaves or the workstation stops, the replay stops at its next observation.
            watcher.add_done_callback(lambda _: stop.set())

        def ended(_):
            # The place is given back when the thread ends, not when this request does.
            importing["busy"] = False
            listener.cancel()
            closing.cancel()

        job.add_done_callback(ended)
        try:
            # Waits never cancel the job, so a cancelled request cannot free the place while the thread runs.
            await asyncio.wait({job, checked}, return_when=asyncio.FIRST_COMPLETED)
            if not job.done():
                # Every check passed. A replay that ends within one interval still answers with its own status.
                await asyncio.wait({job}, timeout=_HEARTBEAT_SECONDS)
        except asyncio.CancelledError:
            stop.set()
            raise
        if job.done():
            return job.result()
        return StreamingResponse(_heartbeats(job, stop), media_type="application/json", headers=_STREAM_HEADERS)

    @app.get(_PAPER + "/runs")
    def paper_status(request: Request):
        state = request.app.state.krellbot
        denied = _gate_get(request, state)
        if denied is not None:
            return denied
        from krellbot.application.prediction_runs import PredictionRuns

        # Reading local paper history must work when the provider is offline.
        result = PredictionRuns(state.home, {}).status()
        return JSONResponse(result, headers=_NO_STORE)

    @app.get(_PAPER + "/runs/{run_id}")
    def paper_detail(request: Request, run_id: str):
        state = request.app.state.krellbot
        denied = _gate_get(request, state)
        if denied is not None:
            return denied
        from krellbot.application.prediction_runs import PredictionRuns

        try:
            result = PredictionRuns(state.home, {}).detail(run_id)
        except ValueError:
            return _error(PredictionReadError(400, "invalid_prediction_run", "Invalid prediction run."))
        if result is None:
            return _error(PredictionReadError(404, "prediction_run_not_found", "The paper run was not found."))
        return JSONResponse(result, headers=_NO_STORE)

    @app.post(_PAPER + "/validate")
    async def validate_pack(request: Request):
        # Validation also works offline and for expired research inputs. Only
        # the arm command checks currency, creates a run and funds its ledger.
        denied = _gate_state_change(request, request.app.state.krellbot)
        if denied is not None:
            return denied
        body = await _payload(request, 16384)
        if isinstance(body, JSONResponse):
            return body
        from krellbot.pack.event_contract import check_event, run_from_pack

        if set(body) != {"pack"}:
            return _error(PredictionReadError(400, "invalid_pack", "Choose a valid version 2 prediction pack."))
        errors = check_event(body["pack"])
        if errors:
            # check_event only returns closed schema paths and fixed messages.
            first = errors[0]
            message = f"{first['field']}: {first['message']}"
            return JSONResponse(
                {"error": {"code": "invalid_pack", "message": message}}, status_code=400, headers=_NO_STORE
            )
        config = run_from_pack(body["pack"])
        return JSONResponse({"valid": True, "capital": config["capital"]}, headers=_NO_STORE)

    @app.post(_PAPER + "/{action}")
    async def paper_command(request: Request, action: str):
        state = request.app.state.krellbot
        denied = _gate_state_change(request, state)
        if denied is not None:
            return denied
        if action not in ("arm", "pause", "resume", "tick", "stop"):
            return _error(PredictionReadError(404, "unknown_prediction_action", "Unknown paper action."))
        if prediction_offline() and action not in ("pause", "stop"):
            return _error(
                PredictionReadError(403, "prediction_offline", "Paper commands require public provider data.")
            )
        body = await _payload(request, 16384)
        if isinstance(body, JSONResponse):
            return body

        from krellbot.application.prediction_runs import PredictionRuns

        try:
            providers = (
                {} if action in ("pause", "stop") else prediction_providers(transport=state.prediction_transport)
            )
            service = PredictionRuns(state.home, providers)
            reply = await run_in_threadpool(service.command, action, body)
        except PredictionReadError as exc:
            return _error(exc)
        except live_gate.EntryFrozen as exc:
            return _error(
                PredictionReadError(
                    409, str(exc), "New entries are frozen. Check Operations before starting or resuming a run."
                )
            )
        except ValueError as exc:
            return _error(PredictionReadError(400, "prediction_paper_refused", str(exc)))
        return JSONResponse(reply, headers=_NO_STORE)

    @app.get("/api/v1/prediction-watchlist")
    def watchlist(request: Request):
        from krellbot.application.watchlist import saved_markets

        state = request.app.state.krellbot
        denied = _gate_get(request, state)
        if denied is not None:
            return denied
        try:
            return JSONResponse(saved_markets(state.home), headers=_NO_STORE)
        except PredictionReadError as exc:
            return _error(exc)

    @app.post("/api/v1/prediction-watchlist")
    async def update_watchlist(request: Request):
        from krellbot.application.watchlist import change_watchlist

        state = request.app.state.krellbot
        denied = _gate_state_change(request, state)
        if denied is not None:
            return denied
        body = await _payload(request, 8192)
        if isinstance(body, JSONResponse):
            return body
        try:
            return JSONResponse(await run_in_threadpool(change_watchlist, state.home, body), headers=_NO_STORE)
        except PredictionReadError as exc:
            return _error(exc)
        except OSError:
            return _error(PredictionReadError(503, "watchlist_write_error", "Cannot save watchlist."))

    @app.get("/api/v1/prediction-watchlist/capture")
    def capture_status(request: Request):
        import sqlite3

        from krellbot.application.capture import capture_coverage

        state = request.app.state.krellbot
        denied = _gate_get(request, state)
        if denied is not None:
            return denied
        if request.query_params:
            return _error(PredictionReadError(400, "invalid_capture_request", "Unknown or repeated query parameter."))
        try:
            return JSONResponse(capture_coverage(state.home), headers=_NO_STORE)
        except PredictionReadError as exc:
            return _error(exc)
        except (OSError, sqlite3.Error):
            return _error(
                PredictionReadError(
                    503, "capture_unavailable", "The local capture archive could not be read or written."
                )
            )

    @app.post("/api/v1/prediction-watchlist/capture")
    async def capture_watched(request: Request):
        import sqlite3

        from krellbot.application.capture import CaptureService
        from krellbot.predictions.replay import capture

        state = request.app.state.krellbot
        denied = _gate_state_change(request, state)
        if denied is not None:
            return denied
        if prediction_offline():
            return _error(PredictionReadError(403, "prediction_offline", "Capture requires public provider data."))
        body = await _payload(request, 256)
        if isinstance(body, JSONResponse) and body.status_code != 400:
            return body
        # A capture body holds only budgets, so any malformed one gets the budget message.
        if (
            not isinstance(body, dict)
            or not body
            or any(k not in ("kalshi", "polymarket") or type(n) is not int or not 0 <= n <= 10 for k, n in body.items())
        ):
            return _error(
                PredictionReadError(
                    400,
                    "invalid_capture_budget",
                    "Set a whole capture budget from 0 to 10 for Kalshi, Polymarket or both.",
                )
            )

        def run():
            def read(home, provider, market):
                return capture(home, provider, market, transport=state.prediction_transport)

            return CaptureService(state.home, reader=read).run_once(body)

        try:
            return JSONResponse(await run_in_threadpool(run), headers=_NO_STORE)
        except PredictionReadError as exc:
            return _error(exc)
        except BlockingIOError:
            return _error(PredictionReadError(409, "capture_busy", "Another capture pass is still running."))
        except (OSError, sqlite3.Error):
            return _error(
                PredictionReadError(
                    503, "capture_unavailable", "The local capture archive could not be read or written."
                )
            )

    from krellbot.api import observation_pass, watch_recording

    watch_recording.register(app)
    observation_pass.register(app)

    @app.get("/api/v1/prediction-forecasts")
    def forecast_registry(request: Request):
        import sqlite3

        from krellbot.application.forecasts import ForecastRegistry

        state = request.app.state.krellbot
        denied = _gate_get(request, state)
        if denied is not None:
            return denied
        try:
            return JSONResponse({"forecasts": ForecastRegistry(state.home).rows()}, headers=_NO_STORE)
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError, sqlite3.Error, OSError):
            # A damaged registry or holdout record shows no records at all, never unmasked ones.
            return _error(
                PredictionReadError(503, "forecasts_unavailable", "The local forecast records could not be read.")
            )

    @app.post("/api/v1/prediction-forecasts")
    async def declare_forecast(request: Request):
        from krellbot.application.forecasts import ForecastRegistry

        state = request.app.state.krellbot
        denied = _gate_state_change(request, state)
        if denied is not None:
            return denied
        body = await _payload(request, 8192)
        if isinstance(body, JSONResponse):
            return body
        try:
            saved = await run_in_threadpool(ForecastRegistry(state.home).declare, body)
            return JSONResponse({"registered": saved}, headers=_NO_STORE)
        except PredictionReadError as exc:
            return _error(exc)
        except ValueError:
            return _error(PredictionReadError(400, "invalid_forecast", "Invalid forecast declaration."))

    @app.post("/api/v1/prediction-forecasts/estimate")
    async def estimate_forecast(request: Request):
        """Preview a forecast worked out locally from typed counts, or declare the one that was reviewed.

        It reads no provider. A preview writes nothing. A confirmation is declared through the registry.
        """
        from krellbot.application.forecast_estimate import EstimateChanged, estimate
        from krellbot.application.forecasts import ForecastRegistry
        from krellbot.storage.database import StoreBusy, StoreError

        state = request.app.state.krellbot
        denied = _gate_state_change(request, state)
        if denied is not None:
            return denied
        body = await _payload(request, 8192)
        if isinstance(body, JSONResponse):
            return body
        try:
            data = await run_in_threadpool(estimate, ForecastRegistry(state.home), body)
            return JSONResponse(data, headers=_NO_STORE)
        except PredictionReadError as exc:
            return _error(exc)
        except EstimateChanged:
            return _error(
                PredictionReadError(409, "estimate_changed", "The estimate changed after review. Review it again.")
            )
        except StoreBusy:
            # Another writer holds the store. Nothing was registered, so it can be retried.
            return _error(
                PredictionReadError(409, "forecasts_busy", "The local store is busy. Try again shortly.", retry_after=1)
            )
        except (StoreError, OSError):
            # The transaction rolled back, so nothing was registered.
            return _error(
                PredictionReadError(
                    503, "forecasts_unavailable", "The local forecast records could not be read or written."
                )
            )
        except ValueError:
            return _error(
                PredictionReadError(
                    400, "invalid_estimate", "Check the contract, the counts, the source and both times."
                )
            )

    @app.post("/api/v1/prediction-forecasts/observe")
    async def observe_forecast(request: Request):
        from krellbot.application.forecasts import ForecastRegistry

        state = request.app.state.krellbot
        denied = _gate_state_change(request, state)
        if denied is not None:
            return denied
        body = await _payload(request, 1024)
        if isinstance(body, JSONResponse):
            return body
        try:
            providers = prediction_providers(transport=state.prediction_transport)
            await run_in_threadpool(ForecastRegistry(state.home).refresh, providers, body)
            return JSONResponse({"checked": True}, headers=_NO_STORE)
        except PredictionReadError as exc:
            return _error(exc)
        except ValueError:
            return _error(PredictionReadError(400, "invalid_observation", "Invalid observation."))

    @app.post("/api/v1/prediction-forecasts/split")
    async def forecast_split(request: Request):
        from krellbot.application.forecast_scores import (
            ObservationsBusy,
            ObservationsInterrupted,
            ObservationsUnavailable,
        )
        from krellbot.application.forecast_split import FrozenSplit
        from krellbot.execution.family_risk import FamilyRefused
        from krellbot.storage.database import StoreBusy, StoreError

        state = request.app.state.krellbot
        denied = _gate_state_change(request, state)
        if denied is not None:
            return denied
        body = await _payload(request, 1024)
        if isinstance(body, JSONResponse):
            return body
        try:
            holdout = FrozenSplit(state.home)
            if set(body) == {"reveal"}:
                data = await run_in_threadpool(holdout.reveal, body["reveal"])
            elif set(body) == {"cutoff_ms", "embargo_ms"}:
                data = await run_in_threadpool(holdout.lock, **body)
            else:
                return _error(PredictionReadError(400, "invalid_split", "Invalid holdout request."))
            return JSONResponse(data, headers=_NO_STORE)
        except StoreBusy:
            # Another writer holds the store. Nothing was locked or revealed, so it can be retried.
            return _error(
                PredictionReadError(409, "holdout_busy", "The local store is busy. Try again shortly.", retry_after=1)
            )
        except FamilyRefused:
            # Read before any forecast record, so it says nothing about outcomes. A missing link could leak.
            return _error(
                PredictionReadError(
                    503,
                    "family_risk_unknown",
                    "The saved event family limits could not be read. Restore them before freezing a split.",
                )
            )
        except ObservationsBusy:
            # Another connection holds the archive. Nothing was locked, so it can be retried.
            return _error(
                PredictionReadError(
                    409, "capture_busy", "The local capture archive is busy. Try again shortly.", retry_after=1
                )
            )
        except ObservationsInterrupted:
            # The lock reads the archive without writing, so it cannot roll back a crashed write. A capture pass does.
            return _error(
                PredictionReadError(
                    409,
                    "capture_interrupted",
                    "The local capture archive has an unfinished write. The next capture pass clears it. Then try again.",
                    retry_after=1,
                )
            )
        except ObservationsUnavailable:
            # Midpoints are saved only at the lock, so an unreadable archive locks nothing.
            return _error(
                PredictionReadError(
                    503,
                    "capture_unavailable",
                    "The local capture archive could not be read. Repair or move it before freezing a split.",
                )
            )
        except (ValueError, StoreError):
            # One answer for every other refusal, a damaged store included.
            return JSONResponse(
                {
                    "error": {
                        "code": "holdout_unavailable",
                        "message": "Check the frozen split or eligible event coverage.",
                    }
                },
                status_code=409,
                headers=_NO_STORE,
            )

    @app.post("/api/v1/prediction-forecasts/history")
    async def historical_forecasts(request: Request):
        # Every figure, for checking the arithmetic. It makes no claim about forecast skill.
        return await history(request, lambda answer: answer)

    @app.post("/api/v1/prediction-forecasts/assessment/history")
    async def historical_assessment(request: Request):
        from krellbot.application.forecast_assessment import assess_history

        # Below a coverage floor this gives counts and the missed floors. It never gives a comparison (ADR 1207).
        return await history(request, assess_history)

    async def history(request: Request, view):
        from krellbot.application.historical_forecasts import MAX_BYTES, historical_scores

        denied = _gate_state_change(request, request.app.state.krellbot)
        if denied is not None:
            return denied
        body = await _payload(request, MAX_BYTES)
        if isinstance(body, JSONResponse):
            return body
        try:
            # Computed from the document alone: no record in the home is read or written, and no lock is held.
            result = await run_in_threadpool(lambda: view(historical_scores(body)))
        except (ValueError, TypeError, LookupError, AttributeError, ArithmeticError, RecursionError):
            return _error(
                PredictionReadError(
                    400, "invalid_history", "Check the forecast history: every field, time, outcome and reading."
                )
            )
        return JSONResponse(result, headers=_NO_STORE)

    @app.get("/api/v1/prediction-forecasts/scores")
    def forecast_scores(request: Request):
        # Every figure, for checking the arithmetic. It makes no claim about forecast skill.
        return frozen(request, lambda scores: scores)

    @app.get("/api/v1/prediction-forecasts/assessment/scores")
    def forecast_assessment(request: Request):
        from krellbot.application.forecast_assessment import assess

        # Below a coverage floor this gives counts and the missed floors, never a comparison (ADR 1206).
        return frozen(request, assess)

    def frozen(request: Request, view):
        import sqlite3

        from krellbot.application.forecast_scores import frozen_scores

        state = request.app.state.krellbot
        denied = _gate_get(request, state)
        if denied is not None:
            return denied
        try:
            return JSONResponse(view(frozen_scores(state.home)), headers=_NO_STORE)
        except (
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
            ArithmeticError,
            RecursionError,
            sqlite3.Error,
            OSError,
        ):
            # A damaged holdout or sealed record gives no scores at all, never a partial or zero score.
            return _error(
                PredictionReadError(503, "forecasts_unavailable", "The local forecast records could not be read.")
            )

    from krellbot.api import joint

    joint.register(app)
