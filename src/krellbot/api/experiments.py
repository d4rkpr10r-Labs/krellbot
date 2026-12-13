"""Explicit local experiment commands behind the workstation write gate."""

from __future__ import annotations

import json
import threading

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from krellbot.application import experiment_transfer as transfer
from krellbot.application.experiment_causality import diagnose
from krellbot.application.experiment_verifier import csv_attachment, record, verify
from krellbot.application.forecast_holdout import ForecastHoldoutRefusal
from krellbot.research import experiment_manifest as manifest
from krellbot.research.holdout_locks import HoldoutLockRefusal


def _json(text, limit=manifest.MAX_BYTES):
    if not isinstance(text, str) or len(text.encode()) > limit:
        raise ValueError("Invalid local document.")
    return json.loads(text, object_pairs_hook=manifest._unique)


def _run(home, action, body):
    if action == "inspect" and set(body) == {"document"}:
        return transfer.inspect(body["document"].encode())
    pair = {}
    if "pack" in body or "data" in body:
        pack = _json(body.pop("pack"), 256 * 1024)
        raw = body.pop("data")
        data = csv_attachment(pack, body.pop("csv_market"), raw) if "csv_market" in body else _json(raw)
        pair = {"pack": pack, "data": data}
    if action == "export":
        if not pair and set(body) == {"sample"} and body["sample"] is True:
            pack, data = transfer.sample()
            result = record(
                home,
                pack,
                data,
                starting_cash="10000",
                costs={
                    "fill_model": "next_open",
                    "fee_model": "spot-taker-bps-v1",
                    "fee_bps": 40,
                    "slippage_bps": 5,
                    "slippage_mult": "1",
                },
            )
        elif pair and set(body) in ({"execution"}, {"starting_cash", "costs"}):
            result = record(home, **pair, **body)
        else:
            raise ValueError("Invalid export.")
        raw = transfer.export(result)
        return {"document": raw.decode(), "draft": transfer.inspect(raw)}
    if action in ("verify", "diagnose") and set(body) == {"document"}:
        restored, source = transfer.attach(body["document"].encode(), **pair)
        return (verify if action == "verify" else diagnose)(home, restored, source)
    raise ValueError("Unknown experiment command.")


def register(app: FastAPI):
    from krellbot.api.app import _gate_state_change

    busy = threading.Lock()

    def response(payload, code=200):
        return JSONResponse(payload, status_code=code, headers={"Cache-Control": "no-store"})

    @app.post("/api/v1/experiments/{action}")
    async def command(request: Request, action: str):
        state = request.app.state.krellbot
        denied = _gate_state_change(request, state)
        if denied is not None:
            return denied
        if request.query_params:
            return response({"code": "unknown_parameter"}, 400)
        if not busy.acquire(blocking=False):
            return response({"code": "busy"}, 409)
        try:
            buf = bytearray()
            async for chunk in request.stream():
                if len(buf) + len(chunk) > 144 * 1024 * 1024:
                    return response({"code": "too_large"}, 413)
                buf.extend(chunk)
            body = json.loads(buf.decode(), object_pairs_hook=manifest._unique)
            if not isinstance(body, dict):
                return response({"code": "invalid_experiment"}, 400)
            return response(await run_in_threadpool(_run, state.home, action, body))
        except (HoldoutLockRefusal, ForecastHoldoutRefusal):
            return response({"code": "holdout_refused"}, 409)
        except (OSError, ValueError, TypeError, AttributeError, LookupError, ArithmeticError, RecursionError):
            return response({"code": "invalid_experiment"}, 400)
        finally:
            busy.release()
