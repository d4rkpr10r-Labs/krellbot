"""Optional local paper attribution, separate from the immutable journal and ledger."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from pathlib import Path

from krellbot import paths, sanitize

_DIR = "paper-ticks-v1"


def _encode(value: dict) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False, sort_keys=True).encode("utf-8")


def _digest(value: dict) -> str:
    return hashlib.sha256(_encode(value)).hexdigest()


def _tick_key(tick: dict) -> str:
    """Digest of a journaled tick, stable across the fill-model sidecar.

    The journal stores a paper tick without ``detail.fill_model`` and the lenient reader appends it again
    only when its sidecar verifies, at a different position. That field is bound by its own digest, so it
    is left out here and key order never matters.
    """
    detail = tick.get("detail")
    if isinstance(detail, dict):
        tick = {**tick, "detail": {key: value for key, value in detail.items() if key != "fill_model"}}
    return _digest(tick)


def _read_small_regular_file(path: Path) -> bytes | None:
    """At most 4096 bytes of a regular file. A named pipe, device or directory is never opened for waiting."""
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0))
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > 4096:
            return None
        data = os.read(fd, 4097)
    finally:
        os.close(fd)
    return data if len(data) <= 4096 else None


def save(home: Path, tick: dict, pack_sha256: str, *, blocked: bool, reference: str | None) -> None:
    """Persist only after the original journal append. No evidence failure can hold a run."""
    if tick["detail"].get("mode") != "paper":
        return
    try:
        key = _tick_key(sanitize.redact(tick))
        body = {"tick": key, "pack": pack_sha256, "reconcile_blocked": blocked, "modeled_px": reference}
        path = home / "evidence" / _DIR / (key + ".json")
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        paths.atomic_write(path, _encode({"version": 1, "body": body, "sha256": _digest(body)}))
    except (OSError, TypeError, ValueError, RecursionError):
        return


def read(home: Path, tick: dict, pack_sha256: str) -> dict:
    """Only verified, allowlisted fields can supplement an existing paper tick."""
    if tick["detail"].get("mode") != "paper":
        return {}
    try:
        key = _tick_key(tick)
        path = home / "evidence" / _DIR / (key + ".json")
        data = _read_small_regular_file(path)
        if data is None:
            return {}
        item = json.loads(data)
        body = item["body"]
        if (
            item["version"] != 1
            or item["sha256"] != _digest(body)
            or body["tick"] != key
            or body["pack"] != pack_sha256
        ):
            return {}
        blocked, price = body["reconcile_blocked"], body["modeled_px"]
        if type(blocked) is not bool or (
            price is not None
            and (not isinstance(price, str) or not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]{1,3})?", price))
        ):
            return {}
        return {"reconcile_blocked": blocked, "modeled_px": price}
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return {}
