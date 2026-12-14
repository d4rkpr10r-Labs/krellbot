"""Explicitly pinned local replay inputs. Open only after a fresh, matching simulation."""

import hashlib
import os
import re
import tempfile
from decimal import Decimal
from pathlib import Path

from krellbot.application.watch_recording import refuse_withheld
from krellbot.domain.event_prices import exact, intent_outcome
from krellbot.predictions.recording_stream import MAX_UPLOAD, Cancelled, FrameStore, _canonical, read_import
from krellbot.predictions.replay import _digest, replay

_REFERENCE = re.compile("[0-9a-f]{64}")
_VERSION = "krellbot.local-event-replay.v1"


def _directory(home):
    folder = Path(home) / "event-replays"
    if folder.is_symlink() or folder.resolve() != Path(home).resolve() / folder.name:
        raise ValueError("History unavailable.")
    return folder


def history(home):
    folder = _directory(home)
    if not folder.exists():
        return []
    rows = [
        (p.stat().st_mtime_ns, p.stem)
        for p in folder.glob("*.replay")
        if _REFERENCE.fullmatch(p.stem) and not p.is_symlink() and p.is_file()
    ]
    return [ref for _, ref in sorted(rows, reverse=True)]


def _check(home, recording):
    event = recording["observations"][0]["market"]["event_ticker"]
    # The completed replay already validated that every observation names the same event.
    refuse_withheld(home, (recording["provider"], recording["market_id"]), {event})


def _currency(recording):
    currency = recording["observations"][0]["market"]["payoff"]["currency"]
    if currency != {"kalshi": "USD", "polymarket": "pUSD"}[recording["provider"]]:
        raise ValueError("Unverified currency.")
    return currency


def save_replay(home, recording, strategy, *, recording_sha256=None, execution=None):
    report, _, fingerprint = _simulate(home, recording, strategy, recording_sha256, execution)
    _currency(recording)
    # Store the inputs and a digest only. No saved account, decisions or provider credentials.
    header = (
        _canonical(
            {
                "format": _VERSION,
                "strategy": strategy,
                "execution": execution,
                "recording_sha256": report["sha256"],
                "evidence_sha256": fingerprint,
            }
        )
        + b"\n"
    )
    if len(header) > 65536:
        raise ValueError("Replay header too large.")
    rows = recording["observations"]
    chunks = rows.chunks(recording) if isinstance(rows, FrameStore) else (_canonical(recording),)
    folder = _directory(home)
    folder.mkdir(mode=0o700, exist_ok=True)
    digest = hashlib.sha256(header)
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        path = Path(temp) / "recording"
        with path.open("xb") as stream:
            if os.name != "nt":
                os.fchmod(stream.fileno(), 0o600)
            stream.write(header)
            for chunk in chunks:
                if isinstance(rows, FrameStore):
                    rows.check()
                if stream.tell() + len(chunk) > MAX_UPLOAD:
                    raise ValueError("Replay too large.")
                digest.update(chunk)
                stream.write(chunk)
            stream.flush()
            os.fsync(stream.fileno())
        _check(home, recording)
        reference = digest.hexdigest()
        path.replace(folder / (reference + ".replay"))
    return {**report, "reference": reference}


@exact
def _step(at, decision, account, frame):
    order = decision.get("order") or {}
    intent = decision.get("intent")
    book = frame.get("book")
    asks = book[intent_outcome(intent) + "_asks"] if book and intent else []
    best = min(asks, key=lambda level: Decimal(level["price"]), default={})
    position = next(iter(account["positions"]), {})
    cost = -Decimal(order["cash_change"]) - Decimal(order["fee"]) if order else None
    return {
        "at_ms": at,
        "status": decision["status"],
        "reason": decision["reason"],
        "intent": intent,
        "limit": order.get("limit_price", decision.get("limit_price")),
        "requested": order.get("requested", decision.get("quantity")),
        "ask": best.get("price"),
        "size": best.get("quantity"),
        "filled": order.get("filled"),
        "cost": format(cost.normalize(), "f") if cost is not None else None,
        "fee": order.get("fee"),
        "cash": account["cash"],
        "position": position.get("status"),
    }


def _simulate(home, recording, strategy, recording_sha256, execution):
    steps = []

    def collect(at, decision, account):
        frame = recording["observations"][len(steps)]
        steps.append(_step(at, decision, account, frame))

    report = replay(
        recording, strategy, home=home, recording_sha256=recording_sha256, execution=execution, _step=collect
    )
    # Portable evidence deliberately omits waiting limits and intermediate balances.
    return report, steps, _digest({"manifest": report["evidence"], "steps": steps})


def _unique(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("Duplicate field.")
    return data


def reopen_replay(home, reference, *, stop=None, announce=None):
    if not _REFERENCE.fullmatch(reference):
        raise ValueError("Invalid reference.")
    path = _directory(home) / (reference + ".replay")
    if path.is_symlink() or not path.is_file():
        raise ValueError("Missing recording.")
    # Verify exactly the bytes we will use, even if the local file is replaced meanwhile.
    with tempfile.TemporaryFile() as snapshot:
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            while chunk := stream.read(65536):
                if stop is not None and stop.is_set():
                    raise Cancelled
                if snapshot.tell() + len(chunk) > MAX_UPLOAD:
                    raise ValueError("Replay too large.")
                digest.update(chunk)
                snapshot.write(chunk)
        if digest.hexdigest() != reference:
            raise ValueError("Recording changed.")
        with read_import(snapshot, _unique, stop, announce) as body:
            if (
                set(body) != {"format", "strategy", "execution", "recording_sha256", "evidence_sha256", "recording"}
                or body.pop("format") != _VERSION
            ):
                raise ValueError("Unsupported history format.")
            expected = body.pop("evidence_sha256")
            recording = body["recording"]
            report, steps, fingerprint = _simulate(home, **body)
            if fingerprint != expected:
                raise ValueError("Replay no longer matches.")
            _check(home, recording)
            return {
                "reference": reference,
                "provider": report["provider"],
                "market_id": report["market_id"],
                "steps": steps,
                "evidence": report["evidence"],
                "funding": report["account"]["funding"],
                "currency": _currency(recording),
            }
