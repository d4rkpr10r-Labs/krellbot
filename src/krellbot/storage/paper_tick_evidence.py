"""Optional local paper attribution, separate from the immutable journal and ledger."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from krellbot import paths, sanitize

_DIR = "paper-ticks-v1"


def _encode(value: dict) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _digest(value: dict) -> str:
    return hashlib.sha256(_encode(value)).hexdigest()


def _tick_key(tick: dict) -> str:
    # Bind exactly the redacted journal record. The optional fill model lives
    # in its own digest-bound line, appended to detail only after reading.
    if tick.get("kind") == "tick" and "fill_model" in tick["detail"]:
        detail = {key: value for key, value in tick["detail"].items() if key != "fill_model"}
        tick = {**tick, "detail": detail}
    return _digest(tick)


def save(
    home: Path,
    tick: dict,
    pack_sha256: str,
    *,
    blocked: bool,
    reference: str | None,
    stop_change: dict[str, str] | None = None,
) -> None:
    """Persist only after the original journal append. No evidence failure can hold a run."""
    if tick["detail"].get("mode") != "paper":
        return
    try:
        key = _tick_key(sanitize.redact(tick))
        body = {"tick": key, "pack": pack_sha256, "reconcile_blocked": blocked, "modeled_px": reference}
        if stop_change:
            body["stop_change"] = stop_change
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
        with path.open("rb") as stream:
            data = stream.read(4097)
        if len(data) > 4096:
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
        fields = {"reconcile_blocked": blocked, "modeled_px": price}
        change = body.get("stop_change")
        if isinstance(change, dict) and all(
            isinstance(change.get(key), str)
            and re.fullmatch(r"[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]{1,3})?", change[key])
            for key in ("from", "to")
        ):
            fields["stop_change"] = {"from": change["from"], "to": change["to"]}
        return fields
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return {}
