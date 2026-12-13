"""Bind exit-only ticks to the lifetime of an injected in-memory paper wallet."""

from __future__ import annotations

import copy
import threading
import weakref
from pathlib import Path

from krellbot import config
from krellbot.venues.paper import STATE_FILENAME_TEMPLATE, PaperVenue

_lock = threading.RLock()
# Index by object identity. Never touch venue attributes before the live guard.
_owners: dict[tuple[int, Path, str, str], tuple[weakref.ReferenceType, config.ArmedPack]] = {}


def _persistent(home: Path, venue: str) -> bool:
    return (home / "run" / STATE_FILENAME_TEMPLATE.format(venue=venue)).exists()


def remember(home: Path, engine: object, record: config.ArmedPack) -> None:
    if record.mode != "paper" or isinstance(engine, PaperVenue):
        return
    key = id(engine), home.resolve(), record.venue, record.pair

    def forget(ref: weakref.ReferenceType) -> None:
        with _lock:
            if key in _owners and _owners[key][0] is ref:
                del _owners[key]

    with _lock:
        if record.owned_qty <= 0:
            _owners.pop(key, None)
            return
        if _persistent(home, record.venue):
            return
        try:
            ref = weakref.ref(engine, forget)
        except TypeError:
            return  # No reliable lifetime, so use the durable manager.
        pinned = config._pin_pack(home, record)
        if pinned is not None:
            manager = copy.copy(record)
            manager.pack_path = str(pinned)
            manager.entries_paused = True
            _owners[key] = ref, manager


def bound(home: Path, record: config.ArmedPack) -> bool:
    """Only the low-level injected-engine disarm may transfer without a home wallet."""
    if record.arm_id is None or _persistent(home, record.venue):
        return False
    with _lock:
        return any(
            path == home.resolve() and ref() is not None and manager.arm_id == record.arm_id
            for (_, path, _, _), (ref, manager) in list(_owners.items())
        )


def for_engine(home: Path, venue: str, engine: object, records: list[config.ArmedPack]) -> list[config.ArmedPack]:
    if any(a.mode == "live" for a in records):
        return records
    overrides: dict[str, config.ArmedPack] = {}
    with _lock:
        for (_, path, name, pair), (ref, manager) in list(_owners.items()):
            if name != venue or ref() is not engine or path != home.resolve():
                continue
            if not any(a.pair == pair and a.pack_id == manager.pack_id for a in records):
                overrides[pair] = copy.copy(manager)
    return [a for a in records if a.pair not in overrides] + list(overrides.values())
