"""Persisted pins of scored research windows, with the bytes they scored.

`windows.pin_window` keeps an in-memory `(venue, pair, from, to)` quad with
no dataset digest, and stays as it is. This store is the persisted one:
`<home>/research/window-pins.json` maps a request's `pin_id` to

    {venue, pair, tf, window_from_ms, window_to_ms, window_sha256}

where the window bounds are the first and last bar the window resolved to
and `window_sha256` hashes those window-filtered candles. A later run with
the same `pin_id` whose window resolves to anything else is refused
(`WindowPinChanged`, code `window_changed`), and the store is left
byte-identical.

The research service only reads the store (`check_window_pin`); the job
layer records a pin once a run completes (`record_window_pin`). A store
that cannot be read is never overwritten: pinned runs refuse with
`window_pins_unreadable` until it is fixed by hand.

The module does no network IO and reads no keyring and no clock.
"""

from __future__ import annotations

import json
import re
import threading
from dataclasses import asdict, dataclass
from pathlib import Path

from krellbot.paths import atomic_write

WINDOW_PINS_SCHEMA_VERSION = "1"
WINDOW_PINS_FILENAME = "window-pins.json"

CODE_WINDOW_CHANGED = "window_changed"
CODE_WINDOW_PINS_UNREADABLE = "window_pins_unreadable"
CODE_INVALID_PIN_ID = "invalid_pin_id"
INVALID_PIN_ID_MESSAGE = (
    "pin_id must be 1 to 128 letters, digits, '.', '_', ':' or '-', starting with a letter or digit"
)

WINDOW_PIN_KEYS: tuple[str, ...] = ("venue", "pair", "tf", "window_from_ms", "window_to_ms", "window_sha256")

# Letters, digits and ``. _ : -``, starting with a letter or digit, at most 128.
_PIN_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")
_SHA256 = re.compile(r"[0-9a-f]{64}")

# One writer at a time inside this process; the job worker runs one job at a time.
_WRITE_LOCK = threading.Lock()


class WindowPinChanged(Exception):
    """The pin id already names another window; nothing was written."""

    def __init__(self, pin_id: str, stored: WindowPin, requested: WindowPin) -> None:
        self.pin_id = pin_id
        self.stored = stored
        self.requested = requested
        self.changed = tuple(key for key in WINDOW_PIN_KEYS if getattr(stored, key) != getattr(requested, key))
        verb = "differs" if len(self.changed) == 1 else "differ"
        super().__init__(
            f"Pinned window {pin_id!r} changed: {', '.join(self.changed)} {verb} from the pin. "
            "Use a new pin id to pin this window."
        )


class WindowPinsUnreadable(Exception):
    """The pin store exists but is not a readable pin store; it is left as it is."""

    def __init__(self, path: Path) -> None:
        self.path = path
        super().__init__("The window pin store cannot be read, so pinned runs refuse until it is fixed.")


@dataclass(frozen=True)
class WindowPin:
    venue: str
    pair: str
    tf: str
    window_from_ms: int
    window_to_ms: int
    window_sha256: str

    def to_dict(self) -> dict:
        return asdict(self)


def is_valid_pin_id(value: object) -> bool:
    """True for a pin id a request may send: see `_PIN_ID`."""

    return isinstance(value, str) and _PIN_ID.fullmatch(value) is not None


def window_pins_path(home: Path) -> Path:
    """`<home>/research/window-pins.json`."""

    return Path(home) / "research" / WINDOW_PINS_FILENAME


def _pin_from(raw: object) -> WindowPin | None:
    if not isinstance(raw, dict) or set(raw) != set(WINDOW_PIN_KEYS):
        return None
    text_ok = all(isinstance(raw[key], str) and raw[key] for key in ("venue", "pair", "tf"))
    bounds_ok = all(type(raw[key]) is int for key in ("window_from_ms", "window_to_ms"))
    digest_ok = isinstance(raw["window_sha256"], str) and _SHA256.fullmatch(raw["window_sha256"]) is not None
    if not (text_ok and bounds_ok and digest_ok):
        return None
    return WindowPin(**raw)


def _read_pins(home: Path) -> dict[str, WindowPin]:
    """Every stored pin; empty when no store exists. Raises `WindowPinsUnreadable`."""

    path = window_pins_path(home)
    try:
        body = path.read_bytes()
    except FileNotFoundError:
        return {}
    except OSError as exc:
        raise WindowPinsUnreadable(path) from exc
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise WindowPinsUnreadable(path) from exc
    if not isinstance(payload, dict) or payload.get("schema_version") != WINDOW_PINS_SCHEMA_VERSION:
        raise WindowPinsUnreadable(path)
    pins = payload.get("pins")
    if not isinstance(pins, dict):
        raise WindowPinsUnreadable(path)
    out: dict[str, WindowPin] = {}
    for pin_id, raw in pins.items():
        pin = _pin_from(raw)
        if pin is None:
            raise WindowPinsUnreadable(path)
        out[pin_id] = pin
    return out


def check_window_pin(home: Path, pin_id: str, requested: WindowPin) -> WindowPin | None:
    """Return the stored pin for `pin_id` when `requested` matches it, `None` when unpinned.

    Read-only. Raises `WindowPinChanged` when the stored pin differs in any
    field, and `WindowPinsUnreadable` when the store cannot be read.
    """

    stored = _read_pins(home).get(pin_id)
    if stored is not None and stored != requested:
        raise WindowPinChanged(pin_id, stored, requested)
    return stored


def record_window_pin(home: Path, pin_id: str, pin: WindowPin) -> bool:
    """Record `pin` under `pin_id`; True when it was written, False when already pinned.

    A pin id already pinned to the same window leaves the store untouched;
    one pinned to another window raises `WindowPinChanged` and writes
    nothing. An unreadable store raises `WindowPinsUnreadable` and is never
    overwritten.
    """

    with _WRITE_LOCK:
        pins = _read_pins(home)
        stored = pins.get(pin_id)
        if stored is not None:
            if stored != pin:
                raise WindowPinChanged(pin_id, stored, pin)
            return False
        pins[pin_id] = pin
        path = window_pins_path(home)
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        payload = {
            "schema_version": WINDOW_PINS_SCHEMA_VERSION,
            "pins": {key: value.to_dict() for key, value in sorted(pins.items())},
        }
        atomic_write(path, json.dumps(payload, sort_keys=True, indent=2).encode("utf-8"))
        return True


__all__ = [
    "CODE_INVALID_PIN_ID",
    "CODE_WINDOW_CHANGED",
    "CODE_WINDOW_PINS_UNREADABLE",
    "INVALID_PIN_ID_MESSAGE",
    "WINDOW_PIN_KEYS",
    "WindowPin",
    "WindowPinChanged",
    "WindowPinsUnreadable",
    "check_window_pin",
    "is_valid_pin_id",
    "record_window_pin",
    "window_pins_path",
]
