"""Offline license cache + entries-allowed gate.

The cache file lives at `$KRELLBOT_HOME/catalog/license-cache.json`.
`refresh` verifies a signed payload and writes `{status, period_end,
grace_until}` there: the signed status as it came, and both dates as whole
seconds of any size and sign. It does not open a socket; the caller injects
the transport. `tick` only reads the cache.

The gate is fail-closed. Entries are allowed only while the status is the
string `active` or `past_due` and the clock is not past `grace_until`. A
missing cache, any other status of any JSON type, and a broken cache file
refuse entries. Broken (`cache_broken`) means a file that cannot be read as
a cache: a path that is not a regular file or cannot be opened, a file over
`CACHE_MAX_BYTES`, bytes that are not UTF-8 JSON, JSON other than an object,
or an object whose `grace_until` is missing or not a JSON integer
(`well_formed`). The gate checks types only: every cache `refresh` writes
has that shape. Reading the cache never raises, never waits on a special
file and changes nothing on disk. Exits are not gated.

The gate applies ONLY to packs whose armed record says `requires_license:
true`. Fixture and community packs do not require a license.
"""

from __future__ import annotations

import base64
import binascii
import contextlib
import json
import os
import stat
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

_CACHE_FILENAME = "license-cache.json"
_CATALOGUE_CACHE_FILENAME = "catalogue.json"
_KEYS_DIR = Path(__file__).resolve().parent / "keys"
_REJECT_MSG = "license signature rejected"
_DEV_MARKER = "# DEV"
_VALID_CATALOGUE_TIERS = frozenset({"free", "paid"})

# The largest license cache file the gate reads, in bytes. `refresh` writes
# about 70. With a status that allows entries its largest cache is under
# 9 KB: two dates of 4,300 digits, the most Python parses into an integer.
# Only a signed status of tens of kilobytes, which allows no entries anyway,
# could take a cache it writes past this. A larger file is broken and is
# never read.
CACHE_MAX_BYTES = 64 * 1024

# Open the cache without waiting on a FIFO or taking a terminal, and read its
# bytes as they are on Windows. Flags a platform lacks are left out.
_CACHE_OPEN_FLAGS = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOCTTY", 0) | getattr(os, "O_BINARY", 0)

# The statuses under which the gate allows entries. A tuple, so a status of
# any JSON type, a list or an object included, is compared, never hashed.
_ENTRY_STATUSES = ("active", "past_due")


def cache_path(home: Path) -> Path:
    """Return the path to the license-cache.json file under <home>/catalog."""
    return Path(home) / "catalog" / _CACHE_FILENAME


def catalogue_cache_path(home: Path) -> Path:
    """Return the path to the verified catalogue cache under <home>/catalog."""
    return Path(home) / "catalog" / _CATALOGUE_CACHE_FILENAME


def well_formed(cache: object) -> bool:
    """True when ``cache`` is an object whose ``grace_until`` is a JSON integer.

    That is all the gate needs, and every cache ``refresh`` writes has it.
    The integer may have any size or sign; a boolean is not one, nor is a
    float (``Infinity`` and ``NaN`` included), a string, null, a list or an
    object. ``status`` and ``period_end`` are not checked and other keys are
    ignored: ``entries_allowed`` reads a status other than ``active`` or
    ``past_due``, whatever its type, as no license, not as a broken file.
    """
    if not isinstance(cache, dict):
        return False
    grace_until = cache.get("grace_until")
    return isinstance(grace_until, int) and not isinstance(grace_until, bool)


def _read_at_most(fd: int, limit: int) -> bytes:
    """Read from ``fd`` until end of file or ``limit`` bytes, whichever comes first."""
    chunks: list[bytes] = []
    size = 0
    while size < limit:
        chunk = os.read(fd, limit - size)
        if not chunk:
            break
        chunks.append(chunk)
        size += len(chunk)
    return b"".join(chunks)


def _read_cache_file(home: Path) -> tuple[dict | None, bool]:
    """Read the cache file once: the object it holds (or None), and whether it is broken.

    No file is ``(None, False)``, and so is a path through a ``catalog`` that
    is not a directory. These are ``(None, True)``: a path that cannot be
    opened (no permission, a socket, a symlink loop, any other ``OSError``);
    one that is not a regular file (a directory, a FIFO, a device), which is
    never read; a file over ``CACHE_MAX_BYTES``, which is never read past
    that; bytes that are not UTF-8 JSON or that the JSON parser cannot hold;
    and JSON other than an object. Never raises, never waits on a FIFO, and
    changes nothing on disk.
    """
    try:
        fd = os.open(cache_path(home), _CACHE_OPEN_FLAGS)
    except (FileNotFoundError, NotADirectoryError):
        return None, False
    except (OSError, ValueError):
        return None, True
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > CACHE_MAX_BYTES:
            return None, True
        # One byte past the limit shows a file that grew after the check.
        raw = _read_at_most(fd, CACHE_MAX_BYTES + 1)
    except OSError:
        return None, True
    finally:
        with contextlib.suppress(OSError):
            os.close(fd)
    if len(raw) > CACHE_MAX_BYTES:
        return None, True
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):
        # ``UnicodeDecodeError`` and ``JSONDecodeError`` are ``ValueError``s,
        # as is an integer longer than Python's digit limit; nesting deeper
        # than the parser's stack is a ``RecursionError``.
        return None, True
    if not isinstance(data, dict):
        return None, True
    return data, False


def read_cache(home: Path) -> dict | None:
    """Return the parsed cache object, or None when there is none to read.

    None means no file, or a broken one that holds no JSON object (see
    ``_read_cache_file``). It never raises. An object comes back as parsed:
    ``entries_allowed`` reads one that is not ``well_formed`` as no license.
    """
    return _read_cache_file(home)[0]


def cache_broken(home: Path) -> bool:
    """True when a cache file exists that cannot be read as a license cache.

    That is a path ``_read_cache_file`` finds broken, or an object that is
    not ``well_formed``. No file at all is not broken, and neither is any
    status: an unknown one is no license. Never raises, and changes nothing
    on disk.
    """
    cache, unreadable = _read_cache_file(home)
    return unreadable or (cache is not None and not well_formed(cache))


def write_cache(home: Path, *, status: str, period_end: int, grace_until: int) -> Path:
    """Write the license cache atomically. Returns the file path."""
    from krellbot import paths

    path = cache_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    body = json.dumps(
        {"status": status, "period_end": period_end, "grace_until": grace_until},
        sort_keys=True,
    )
    paths.atomic_write(path, body.encode("utf-8"))
    return path


def entries_allowed(cache: dict | None, *, now: int) -> bool:
    """True iff entries are allowed right now.

    Rule:
      * `cache is None` => False (fail-closed).
      * a cache that is not `well_formed` => False: a broken cache is read
        as no license, never as more.
      * `status` other than the string `active` or `past_due`, or none at
        all => False.
      * `now > grace_until` => False.
      * else True.

    Exits are always allowed; this gate is entries only.
    """
    if not well_formed(cache):
        return False
    if cache.get("status") not in _ENTRY_STATUSES:
        return False
    return int(now) <= cache["grace_until"]


def load(home: Path) -> dict | None:
    """Alias for `read_cache`. Kept for the module's public surface."""
    return read_cache(home)


def _b64url_decode(data: str) -> bytes:
    """Decode unpadded base64url. Raises ValueError on malformed input."""
    pad = "=" * (-len(data) % 4)
    try:
        return base64.urlsafe_b64decode(data + pad)
    except (binascii.Error, ValueError, TypeError):
        raise ValueError(_REJECT_MSG) from None


def verify_signed(payload: bytes, sig: str, *, release: bool = False) -> dict:
    """Verify an ed25519 signature over canonical JSON; return the parsed object.

    `payload` is canonical JSON (sorted keys, no spaces). `sig` is unpadded
    base64url of a 64-byte ed25519 signature. Every `*.pub` under
    `src/krellbot/keys/` is tried in sorted order. A file whose first line
    is `# DEV` is refused when `release` is true or `KRELLBOT_RELEASE=1`.

    Raises `ValueError("license signature rejected")` on a bad signature,
    a malformed key file, a DEV key encountered in release, a malformed
    signature string, or a non-dict payload. The fixed message never
    includes the payload bytes, so a payload that contains a key-shaped
    string never leaks through the exception text.
    """
    release = release or os.environ.get("KRELLBOT_RELEASE") == "1"

    sig_bytes = _b64url_decode(sig)
    if len(sig_bytes) != 64:
        raise ValueError(_REJECT_MSG)

    try:
        payload_text = payload.decode("utf-8")
    except (UnicodeDecodeError, AttributeError):
        raise ValueError(_REJECT_MSG) from None
    try:
        parsed = json.loads(payload_text)
    except json.JSONDecodeError:
        raise ValueError(_REJECT_MSG) from None
    if not isinstance(parsed, dict):
        raise TypeError(_REJECT_MSG)

    if not _KEYS_DIR.is_dir():
        raise ValueError(_REJECT_MSG)
    pub_files = sorted(p for p in _KEYS_DIR.glob("*.pub") if p.is_file())
    if not pub_files:
        raise ValueError(_REJECT_MSG)

    for pub_path in pub_files:
        try:
            raw = pub_path.read_text(encoding="utf-8")
        except OSError:
            raise ValueError(_REJECT_MSG) from None
        lines = raw.splitlines()
        if lines and lines[0].strip() == _DEV_MARKER and release:
            continue
        if len(lines) < 2:
            raise ValueError(_REJECT_MSG)
        pub_bytes = _b64url_decode(lines[1].strip())
        if len(pub_bytes) != 32:
            raise ValueError(_REJECT_MSG)
        try:
            key = Ed25519PublicKey.from_public_bytes(pub_bytes)
        except ValueError:
            raise ValueError(_REJECT_MSG) from None
        try:
            key.verify(sig_bytes, payload)
            return parsed
        except InvalidSignature:
            continue

    raise ValueError(_REJECT_MSG)


def refresh(
    home: Path,
    *,
    key: str,
    url: str,
    transport,
    now: int,
) -> dict:
    """POST `key` to `url`, verify the response, write the cache.

    The key goes in the JSON body; the URL must not already contain the
    key (we refuse before calling `transport`). `transport.post` is the
    injected network call — this module never opens a socket itself.

    Response shape: `{"payload": "<canonical json string>", "sig": "<base64url>"}`.
    The payload is verified with `verify_signed`. The verified object's
    `status`, `period_end`, and `grace_until` are written to the cache via
    `write_cache` regardless of `status` — `entries_allowed` is the gate
    that decides what `status` means. `revoked` is never remapped.

    The key never appears in any exception message or journal line we emit.
    """
    if not isinstance(key, str) or not key:
        raise ValueError(_REJECT_MSG)
    if not isinstance(url, str) or not url:
        raise ValueError(_REJECT_MSG)
    if key in url:
        raise ValueError(_REJECT_MSG)

    body = {"key": key}
    headers = {"Content-Type": "application/json"}

    response = transport.post(url, body, headers)
    if not isinstance(response, dict):
        raise TypeError(_REJECT_MSG)
    payload_str = response.get("payload")
    sig = response.get("sig")
    if not isinstance(payload_str, str) or not isinstance(sig, str):
        raise TypeError(_REJECT_MSG)

    payload_bytes = payload_str.encode("utf-8")
    verified = verify_signed(payload_bytes, sig)

    try:
        status = verified["status"]
        period_end = int(verified["period_end"])
        grace_until = int(verified["grace_until"])
    except (KeyError, TypeError, ValueError, OverflowError):
        raise ValueError(_REJECT_MSG) from None

    write_cache(home, status=status, period_end=period_end, grace_until=grace_until)
    return verified


def _normalize_catalogue(verified: dict) -> dict:
    """Return the closed catalogue metadata document, or raise ValueError.

    Required shape after signature verification:

      * ``catalogue_version`` — non-empty string
      * ``packs`` — list of objects, each with non-empty ``id`` and
        ``tier`` in ``{"free", "paid"}``

    Optional per-entry fields kept when present and well-typed:
    ``label``, ``description``, ``version``, ``permissions`` (list of
    strings), and the evidence binding (M29.11): ``pack_sha256`` (the
    pack's receipt identity) and ``evidence_sha256`` (its evidence
    record's digest), each kept only as 64 lowercase hex characters.
    Optional top-level ``updated`` (string). Unknown fields are dropped
    so a verified but hostile payload cannot widen the wire contract.
    The reject message never includes payload bytes.
    """
    if not isinstance(verified, dict):
        raise TypeError(_REJECT_MSG)
    catalogue_version = verified.get("catalogue_version")
    if not isinstance(catalogue_version, str) or not catalogue_version:
        raise ValueError(_REJECT_MSG)
    packs_raw = verified.get("packs")
    if not isinstance(packs_raw, list):
        raise TypeError(_REJECT_MSG)

    packs: list[dict] = []
    for entry in packs_raw:
        if not isinstance(entry, dict):
            raise TypeError(_REJECT_MSG)
        pack_id = entry.get("id")
        tier = entry.get("tier")
        if not isinstance(pack_id, str) or not pack_id:
            raise ValueError(_REJECT_MSG)
        if tier not in _VALID_CATALOGUE_TIERS:
            raise ValueError(_REJECT_MSG)
        row: dict = {"id": pack_id, "tier": tier}
        label = entry.get("label")
        if isinstance(label, str):
            row["label"] = label
        description = entry.get("description")
        if isinstance(description, str):
            row["description"] = description
        version = entry.get("version")
        if isinstance(version, str):
            row["version"] = version
        permissions = entry.get("permissions")
        if isinstance(permissions, list) and all(isinstance(p, str) for p in permissions):
            row["permissions"] = list(permissions)
        else:
            row["permissions"] = []
        for digest_key in ("pack_sha256", "evidence_sha256"):
            digest = entry.get(digest_key)
            if isinstance(digest, str) and len(digest) == 64 and all(c in "0123456789abcdef" for c in digest):
                row[digest_key] = digest
        packs.append(row)

    out: dict = {
        "catalogue_version": catalogue_version,
        "packs": packs,
    }
    updated = verified.get("updated")
    if isinstance(updated, str):
        out["updated"] = updated
    return out


def verify_catalogue(payload: bytes, sig: str, *, release: bool = False) -> dict:
    """Verify an ed25519-signed catalogue and return closed metadata.

    ``payload`` is canonical JSON; ``sig`` is unpadded base64url of the
    64-byte signature. Verification reuses :func:`verify_signed`, then
    the payload is normalized to free+paid catalogue metadata. Raises
    ``ValueError("license signature rejected")`` on a bad signature or
    a payload that is not a free+paid catalogue document.
    """
    verified = verify_signed(payload, sig, release=release)
    return _normalize_catalogue(verified)


def read_catalogue_cache(home: Path) -> dict | None:
    """Return the cached verified catalogue, or None if absent/unreadable."""
    path = catalogue_cache_path(home)
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    try:
        return _normalize_catalogue(data)
    except ValueError:
        return None


def write_catalogue_cache(home: Path, document: dict) -> Path:
    """Write a verified catalogue document atomically. Returns the path."""
    from krellbot import paths

    normalized = _normalize_catalogue(document)
    path = catalogue_cache_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    body = json.dumps(normalized, sort_keys=True, separators=(",", ":"))
    paths.atomic_write(path, body.encode("utf-8"))
    return path
