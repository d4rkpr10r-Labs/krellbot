"""Find Ollama on the computer running Krellbot (M42 decision 6).

Detection reads three fixed loopback URLs on Ollama's default port and nothing else
(Ollama's API reference, https://docs.ollama.com/api/introduction):

* ``GET http://127.0.0.1:11434/api/version`` (``{"version": "0.12.6"}``,
  https://docs.ollama.com/api-reference/get-version): whether Ollama is running, and
  whether it is older than 0.8.0, the release from which it streams tool calls
  (https://ollama.com/blog/streaming-tool).
* ``GET http://127.0.0.1:11434/api/tags`` (https://docs.ollama.com/api/tags): the
  models and their size on disk in bytes. The list also holds models "available in
  Ollama Cloud", marked by ``remote_model`` or ``remote_host``. Those run on Ollama's
  servers, so a conversation with one leaves the computer running Krellbot: they are
  not installed, and detection leaves them out. It also leaves out what the
  model-listing route drops as not a chat model (``krellbot.ai.models.is_chat_model_id``),
  such as an embedding model: Krell cannot chat with one.
* ``GET http://127.0.0.1:11434/api/ps`` (https://docs.ollama.com/api/ps): the models
  Ollama has loaded, each with the ``context_length`` it runs with. This is how
  Ollama's docs check the allocated window (``ollama ps``,
  https://docs.ollama.com/context-length). Only loaded chat models count, by the same
  test: an embedding model runs with a window of its own, which says nothing about
  Krell's turns. With no chat model loaded the window is unknown.

The address comes from the ``ollama`` preset and no caller can change it: there is
no host, port or URL parameter. The route reads through :class:`OllamaReader`, which
accepts these three URLs only, opens them through ``krellbot.ai.http``'s opener (it
follows no redirect, and a loopback request never goes through a proxy), stops
reading a body past ``MAX_BODY`` bytes or once the timeout has passed, and sends no
key.

Ollama's answers are untrusted: names, sizes and windows are bounded, and anything
unreadable becomes "unknown" (``None``), never an echo of the body. Nothing here
runs at startup or in the background: the only caller is the detection route,
reached when the person picks the local choice.

Total memory is read with the standard library on Windows
(``GlobalMemoryStatusEx``), macOS (``sysctlbyname("hw.memsize")``) and Linux or
other POSIX systems (``sysconf``). It decides the recommended model: the largest
guide model whose memory need the computer meets, else the smallest, which is
also the answer when memory is unknown.
"""

from __future__ import annotations

import ctypes
import http.client
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from krellbot.ai import http as ai_http
from krellbot.ai.brain_guide import LocalModelsGuide, load_guide
from krellbot.ai.http import TransportError
from krellbot.ai.models import is_chat_model_id
from krellbot.ai.providers import PRESETS

OLLAMA_ROOT = PRESETS["ollama"].base_url.removesuffix("/v1")
VERSION_URL = OLLAMA_ROOT + "/api/version"
TAGS_URL = OLLAMA_ROOT + "/api/tags"
PS_URL = OLLAMA_ROOT + "/api/ps"
# Ollama streams OpenAI-style tool calls from this release on.
MIN_VERSION = (0, 8, 0)
MAX_MODELS = 200
# The largest answer, in bytes, the route's reader accepts. Ollama's answers are small:
# /api/tags spends well under a kilobyte on each model.
MAX_BODY = 4 * 1024 * 1024

_URLS = frozenset({VERSION_URL, TAGS_URL, PS_URL})
_TIMEOUT = 5.0
_CHUNK = 64 * 1024
_MAX_ENTRIES = 5000
_MAX_NAME = 256  # a connection's model id may be this long
_MAX_SIZE = 10**15
_MAX_CONTEXT = 100_000_000
_MAX_MEMORY = 2**60
_BYTES_PER_GB = 10**9
_VERSION = re.compile(r"v?(\d{1,6})\.(\d{1,6})\.(\d{1,6})(?:[-+][0-9A-Za-z.+-]{1,40})?", re.ASCII)

if not OLLAMA_ROOT.startswith("http://127.0.0.1:"):  # pragma: no cover — a preset edit must keep this loopback
    raise RuntimeError("Ollama detection only reads the loopback address")

_monotonic = time.monotonic  # tests replace this


# ---- reading ------------------------------------------------------------------------------------


class JsonReader(Protocol):
    """What detection needs from a transport: one JSON read. ``HttpTransport`` and its fakes have it."""

    def get_json(self, url: str, headers: dict[str, str], timeout: float) -> dict: ...


class OllamaReader:
    """The detection route's reader: the three fixed URLs only, a capped body, one deadline a read.

    It opens through ``krellbot.ai.http``'s opener, so redirects, proxies and the
    tests' socket-free handlers follow the same rules as every provider request.
    Every failure is a ``TransportError``: a URL that is not one of the three, a
    refused connection, a redirect or other non-2xx answer (its body is never
    read), a body over ``MAX_BODY`` bytes or still arriving after ``timeout``, or
    anything but a JSON object.
    """

    def get_json(self, url: str, headers: dict[str, str], timeout: float) -> dict:
        if url not in _URLS:
            raise TransportError(None, "not an Ollama detection URL")
        deadline = _monotonic() + timeout
        try:
            req = urllib.request.Request(url, headers={"user-agent": "krellbot/0.1", **headers}, method="GET")
            with ai_http._open(req, timeout) as res:
                body = bytearray()
                while chunk := res.read1(_CHUNK):
                    body += chunk
                    if len(body) > MAX_BODY:
                        raise TransportError(None, "reply too large")
                    if _monotonic() > deadline:
                        raise TransportError(None, "TimeoutError")
            parsed = json.loads(body.decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise TransportError(exc.code) from None
        except (OSError, ValueError, RecursionError, http.client.HTTPException) as exc:
            raise TransportError(None, type(exc).__name__) from None
        if not isinstance(parsed, dict):
            raise TransportError(None, "not an object")
        return parsed


@dataclass(frozen=True)
class InstalledModel:
    name: str
    size: int | None  # bytes; None when Ollama's answer gave no readable size

    def as_dict(self) -> dict[str, Any]:
        return {"name": self.name, "size": self.size}


@dataclass(frozen=True)
class OllamaDetection:
    """What detection found. ``None`` means unknown, never "no"."""

    running: bool
    version: str | None
    too_old: bool | None
    models: tuple[InstalledModel, ...] | None
    total_memory_bytes: int | None
    recommended: str
    context_length: int | None

    def as_dict(self) -> dict[str, Any]:
        return {
            "running": self.running,
            "version": self.version,
            "too_old": self.too_old,
            "models": None if self.models is None else [m.as_dict() for m in self.models],
            "total_memory_bytes": self.total_memory_bytes,
            "recommended": self.recommended,
            "context_length": self.context_length,
        }


# ---- Ollama's answers ---------------------------------------------------------------------------


def _clean_name(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value if value and len(value) <= _MAX_NAME and value.isprintable() else None


def _bounded_int(value: Any, low: int, high: int) -> int | None:
    return value if type(value) is int and low <= value <= high else None


def _get(transport: JsonReader, url: str) -> Any:
    """One read; None on any transport failure (refused, timeout, redirect, non-2xx, too large, not JSON).

    ``UrllibTransport`` lets ``json.loads``'s RecursionError (a deeply nested body) through, so it is
    caught here too: whatever answers on the port, and whichever reader asks, detection never raises.
    """

    try:
        return transport.get_json(url, {}, _TIMEOUT)
    except (TransportError, RecursionError):
        return None


def _version(payload: Any) -> tuple[bool, str | None, bool | None]:
    """(running, version, too_old) from ``/api/version``'s answer."""

    raw = payload.get("version") if isinstance(payload, dict) else None
    if not isinstance(raw, str):
        return False, None, None
    match = _VERSION.fullmatch(raw)
    if match is None:
        return True, None, None
    parts = tuple(int(group) for group in match.groups())
    return True, raw, parts < MIN_VERSION


def _chat_model_name(item: dict) -> str | None:
    """The entry's model name if it reads as a chat model's, as the model-listing route decides; else None."""

    name = _clean_name(item.get("name")) or _clean_name(item.get("model"))
    return name if name is not None and is_chat_model_id(name) else None


def _installed(payload: Any) -> tuple[InstalledModel, ...] | None:
    """The installed chat models, Ollama's order kept.

    A cloud model (``remote_model`` or ``remote_host``) is left out, and so is a model the
    model-listing route drops as not a chat model (an embedding model).
    """

    entries = payload.get("models") if isinstance(payload, dict) else None
    if not isinstance(entries, list):
        return None
    found: list[InstalledModel] = []
    seen: set[str] = set()
    for item in entries[:_MAX_ENTRIES]:
        if not isinstance(item, dict) or item.get("remote_model") or item.get("remote_host"):
            continue
        name = _chat_model_name(item)
        if name is None or name in seen:
            continue
        seen.add(name)
        found.append(InstalledModel(name, _bounded_int(item.get("size"), 0, _MAX_SIZE)))
        if len(found) >= MAX_MODELS:
            break
    return tuple(found)


def _context_length(payload: Any) -> int | None:
    """The smallest window among loaded chat models: the one Krell's turns could be cut to.

    An embedding model's window, or that of an entry whose name cannot be read, does not count.
    """

    entries = payload.get("models") if isinstance(payload, dict) else None
    if not isinstance(entries, list):
        return None
    smallest: int | None = None
    for item in entries[:_MAX_ENTRIES]:
        if not isinstance(item, dict) or _chat_model_name(item) is None:
            continue
        window = _bounded_int(item.get("context_length"), 1, _MAX_CONTEXT)
        if window is not None and (smallest is None or window < smallest):
            smallest = window
    return smallest


def recommended_tag(total_memory: int | None, guide: LocalModelsGuide) -> str:
    """The largest guide model whose memory need ``total_memory`` meets; the smallest otherwise or when unknown."""

    pick = guide.models[0]
    if total_memory is not None:
        for model in guide.models:
            if total_memory >= model.memory_gb * _BYTES_PER_GB:
                pick = model
    return pick.tag


def detect_ollama(
    transport: JsonReader,
    *,
    guide: LocalModelsGuide | None = None,
    memory: Callable[[], int | None] | None = None,
) -> OllamaDetection:
    """Ask Ollama on the loopback address what it runs. Never raises. Blocks: call from a worker thread.

    ``transport`` is the route's :class:`OllamaReader`, or a test's fake.
    """

    guide = guide or load_guide().local_models
    total = (memory or total_memory_bytes)()
    recommended = recommended_tag(total, guide)
    is_running, version, too_old = _version(_get(transport, VERSION_URL))
    if not is_running:
        return OllamaDetection(False, None, None, None, total, recommended, None)
    models = _installed(_get(transport, TAGS_URL))
    context = _context_length(_get(transport, PS_URL))
    return OllamaDetection(True, version, too_old, models, total, recommended, context)


# ---- total memory ---------------------------------------------------------------------------------


class _MemoryStatusEx(ctypes.Structure):
    """Windows' MEMORYSTATUSEX: DWORDs are 32-bit, the rest 64-bit (64 bytes in all)."""

    _fields_ = [
        ("dwLength", ctypes.c_uint32),
        ("dwMemoryLoad", ctypes.c_uint32),
        ("ullTotalPhys", ctypes.c_uint64),
        ("ullAvailPhys", ctypes.c_uint64),
        ("ullTotalPageFile", ctypes.c_uint64),
        ("ullAvailPageFile", ctypes.c_uint64),
        ("ullTotalVirtual", ctypes.c_uint64),
        ("ullAvailVirtual", ctypes.c_uint64),
        ("ullAvailExtendedVirtual", ctypes.c_uint64),
    ]


def _windows_kernel32() -> Any:
    return ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]


def _windows_total() -> int | None:
    status = _MemoryStatusEx()
    status.dwLength = ctypes.sizeof(_MemoryStatusEx)
    if not _windows_kernel32().GlobalMemoryStatusEx(ctypes.byref(status)):
        return None
    return int(status.ullTotalPhys)


def _macos_libc() -> Any:
    import ctypes.util

    return ctypes.CDLL(ctypes.util.find_library("c") or "/usr/lib/libSystem.B.dylib", use_errno=True)


def _macos_total() -> int | None:
    value = ctypes.c_uint64(0)
    length = ctypes.c_size_t(ctypes.sizeof(value))
    if _macos_libc().sysctlbyname(b"hw.memsize", ctypes.byref(value), ctypes.byref(length), None, ctypes.c_size_t(0)):
        return None
    return int(value.value)


def _sysconf_total() -> int | None:
    pages = os.sysconf("SC_PHYS_PAGES")
    page_size = os.sysconf("SC_PAGE_SIZE")
    if pages <= 0 or page_size <= 0:
        return None
    return pages * page_size


def total_memory_bytes(platform: str | None = None) -> int | None:
    """The computer's total physical memory in bytes, or None when it cannot be read. Never raises."""

    platform = sys.platform if platform is None else platform
    try:
        if platform == "win32":
            value = _windows_total()
        elif platform == "darwin":
            value = _macos_total()
        else:
            value = _sysconf_total()
    except Exception:  # noqa: BLE001 — a missing library or name means unknown, never a failed detection
        return None
    return _bounded_int(value, 1, _MAX_MEMORY)
