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
    blocked: bool,
    reference: str | None,
    stop_change: dict[str, str] | None = None,
) -> None:
    """Persist only after the original journal append. No evidence failure can hold a run.

    A stop change is an optional extra key in the same version 1 body, so a reader that does not
    know it still verifies the record and reads the other fields. One ``read`` would drop is never
    written, so the key cannot push the record past the reader's size cap.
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
