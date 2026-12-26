"""Optional local paper attribution, separate from the immutable journal and ledger."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from collections.abc import Callable, Iterable
from decimal import Decimal
from pathlib import Path

from krellbot import paths, sanitize

_DIR = "paper-ticks-v1"
# Version 2 names the numbered run that journaled a tick, in a record of its own beside version 1, so
# a build that reads only version 1 finds that record as it always was (ADR 1127).
_RUN_DIR = "paper-ticks-v2"
_ARM_ID = re.compile(r"[1-9][0-9]{0,19}")
_SHA256 = re.compile(r"[a-f0-9]{64}")
_DECIMAL = re.compile(r"[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]{1,3})?")
# A stop level in plain digits: at most 14 integer digits and 18 places, the bounds the expanded-spot rules
# accept for a market number. Every price a venue rule's price step gives fits; a damaged level may not.
_PRICE = re.compile(r"[0-9]{1,14}(?:\.[0-9]{1,18})?")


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


def _price(value: object) -> str | None:
    """A positive stop level in plain digits within ``_PRICE``, else ``None``.

    The exponent is checked before any digit is written, as the expanded-spot rules check a market
    number: a damaged level such as ``1E-999999999999999999`` would otherwise ask for a string no memory
    holds, and one with thousands of digits would push the record past the reader's 4 KiB cap.
    """
    if not isinstance(value, Decimal) or not value.is_finite() or abs(value.adjusted()) > 18 or value <= 0:
        return None
    text = format(value, "f")
    return text if _PRICE.fullmatch(text) else None


def stop_change(orders: Iterable[object], pair: str, order_by_coid: Callable[[str], object]) -> dict[str, str] | None:
    """The resting stop a raise moved, as the wallet holds it before and after; ``None`` unless it rose.

    ``orders`` is the tick's snapshot, taken before the raise. The paper venue checks only the first stop
    resting on ``pair``, and a stop fill records that stop as its trigger, so that order is read back by
    its client order id once the raise returns. ``order_by_coid`` is a read ADR 0001 allows outside
    ``_dispatch_place``. A level the wallet rounded down to the old one, a level outside ``_PRICE``, a
    missing order or any failed read gives ``None``: this is reporting only, and nothing it raises
    reaches the tick.
    """
    try:
        first = next(
            (o for o in orders if getattr(o, "pair", None) == pair and getattr(o, "stop_price", None) is not None),
            None,
        )
        coid = getattr(first, "coid", None)
        if not isinstance(coid, str) or not coid:
            return None
        before = _price(first.stop_price)
        if before is None:
            return None
        return _rise({"from": before, "to": _price(getattr(order_by_coid(coid), "stop_price", None))})
    except Exception:  # noqa: BLE001 — reporting only: no failure of the read-back may reach the tick
        return None


def _rise(value: object) -> dict[str, str] | None:
    """A stop change, only as two positive levels within ``_PRICE`` where the stop rose."""
    if not isinstance(value, dict):
        return None
    before, after = value.get("from"), value.get("to")
    if not all(isinstance(text, str) and _PRICE.fullmatch(text) for text in (before, after)):
        return None
    return {"from": before, "to": after} if Decimal(0) < Decimal(before) < Decimal(after) else None


def save(
    home: Path,
    tick: dict,
    pack_sha256: str,
    *,
    arm_id: str | None = None,
    blocked: bool,
    reference: str | None,
    stop_change: dict[str, str] | None = None,
) -> None:
    """Persist only after the original journal append. No evidence failure can hold a run.

    A stop change is an optional extra key in the same version 1 body, so a reader that does not
    know it still verifies the record and reads the other fields. One ``read`` would drop is never
    written, so the key cannot push the record past the reader's size cap.

    A numbered run's ``arm_id`` goes in a separate version 2 record that names only the tick, the
    pack and that number (``owner`` reads it). The version 1 record stays as it was, so a build that
    reads only version 1 reads every field it did before. An unnumbered run writes no version 2.
    """
    if tick["detail"].get("mode") != "paper":
        return
    try:
        key = _tick_key(sanitize.redact(tick))
        body = {"tick": key, "pack": pack_sha256, "reconcile_blocked": blocked, "modeled_px": reference}
        change = _rise(stop_change)
        if change is not None:
            body["stop_change"] = change
        path = home / "evidence" / _DIR / (key + ".json")
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        paths.atomic_write(path, _encode({"version": 1, "body": body, "sha256": _digest(body)}))
    except (OSError, TypeError, ValueError, RecursionError):
        return
    if isinstance(arm_id, str) and _ARM_ID.fullmatch(arm_id):
        _save_run(home, key, pack_sha256, arm_id)


def _save_run(home: Path, key: str, pack_sha256: str, arm_id: str) -> None:
    try:
        body = {"tick": key, "pack": pack_sha256, "arm_id": arm_id}
        path = home / "evidence" / _RUN_DIR / (key + ".json")
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        paths.atomic_write(path, _encode({"version": 2, "body": body, "sha256": _digest(body)}))
    except (OSError, TypeError, ValueError, RecursionError):
        return


def _record(home: Path, tick: dict, directory: str, version: int) -> dict | None:
    """The body of ``tick``'s record of ``version`` under ``directory`` when it is whole and names this tick."""
    key = _tick_key(tick)
    data = _read_small_regular_file(home / "evidence" / directory / (key + ".json"))
    if data is None:
        return None
    item = json.loads(data)
    body = item["body"]
    if item["version"] != version or item["sha256"] != _digest(body) or body["tick"] != key:
        return None
    return body


def key_of(tick: dict) -> str | None:
    """The key a journaled tick's evidence is filed under, or ``None`` when it cannot have one.

    Two ticks journaled alike, as two runs in one second can, share a key and so one record of each
    version: the last run that wrote it.
    """
    try:
        return _tick_key(tick)
    except (ValueError, TypeError, RecursionError):
        return None


def owner(home: Path, tick: dict) -> tuple[str, str | None] | None:
    """The pack and run number verified evidence names for ``tick``: ``(pack, arm_id)`` from its version 2
    record, ``(pack, None)`` from its version 1 record alone, which names no run, or ``None``.

    A digest shows that a record is whole, not who wrote it, and a shared ``key_of`` names only its last writer.
    """
    if tick["detail"].get("mode") != "paper":
        return None
    try:
        body = _record(home, tick, _RUN_DIR, 2)
        if body is not None and _SHA256.fullmatch(body["pack"]) and _ARM_ID.fullmatch(body["arm_id"]):
            return body["pack"], body["arm_id"]
    except (OSError, ValueError, KeyError, TypeError, RecursionError, ArithmeticError):
        pass
    try:
        body = _record(home, tick, _DIR, 1)
        if body is not None and _SHA256.fullmatch(body["pack"]):
            return body["pack"], None
    except (OSError, ValueError, KeyError, TypeError, RecursionError, ArithmeticError):
        pass
    return None


def read(home: Path, tick: dict, pack_sha256: str) -> dict:
    """Only verified, allowlisted fields can supplement an existing paper tick."""
    if tick["detail"].get("mode") != "paper":
        return {}
    try:
        body = _record(home, tick, _DIR, 1)
        if body is None or body["pack"] != pack_sha256:
            return {}
        blocked, price = body["reconcile_blocked"], body["modeled_px"]
        if type(blocked) is not bool or (
            price is not None and (not isinstance(price, str) or not _DECIMAL.fullmatch(price))
        ):
            return {}
        fields = {"reconcile_blocked": blocked, "modeled_px": price}
        # Optional, and absent from records written before stop changes were kept.
        change = _rise(body.get("stop_change"))
        if change is not None:
            fields["stop_change"] = change
        return fields
    except (OSError, ValueError, KeyError, TypeError, RecursionError, ArithmeticError):
        return {}
