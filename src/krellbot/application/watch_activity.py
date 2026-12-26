"""Track large changes between consecutive public YES books of a watched contract."""

from __future__ import annotations

import hashlib
import json
import re
import time
from decimal import Decimal, localcontext
from pathlib import Path

from krellbot.domain.replay_arithmetic import replay_context
from krellbot.paths import atomic_write
from krellbot.run.lock import TickLock

KIND = "watchlist_unusual_activity"
# The watchlist's own lock (``watchlist.change_watchlist``). A capture writes a move only while holding it, and a
# removal deletes the move under it, so no move of a removed watch stays recorded.
_WATCHLIST_LOCK = "prediction-watchlist"
# A watchlist save or removal holds that lock for a few small file changes, a removal a moment longer while a reader
# has a move file open on Windows (``_waiting_out_readers``). A capture waits this long for it.
_LOCK_TRIES = 50
_LOCK_PAUSE_S = 0.01
# Windows refuses to delete or replace a file while another thread or process has it open without delete sharing, as
# every reader of these files opens them: a delete with ERROR_SHARING_VIOLATION (32), a replace with
# ERROR_ACCESS_DENIED (5) or 32. A reader holds one for well under a millisecond, so a delete or replace here tries
# again, 10 ms apart, ten tries in all, then fails as before. No error on another system carries these codes.
_IN_USE = (5, 32)
_IN_USE_TRIES = 10
_IN_USE_PAUSE_S = 0.01
# Beside each move record ``<identity>.json``, two notes about that move, each ``[time, names]``, with the move's time
# in seconds, as its alert carries it. ``.events`` names the events its readings named, written with the move under the
# watchlist lock. ``.sends`` names the destinations it reached, a chat destination from the moment its send starts,
# written under the alert delivery record's lock. A removal deletes all three. ``recent_activity`` reads only ``*.json``.
_EVENTS, _SENDS = ".events", ".sends"


def _identity(provider: str, market_id: str) -> str:
    if provider not in ("kalshi", "polymarket") or not re.fullmatch(r"[a-zA-Z0-9._:-]{1,256}", market_id):
        raise ValueError("Invalid watch")
    return hashlib.sha256(f"{provider}:{market_id}".encode()).hexdigest()[:16]


def _path(home: Path, provider: str, market_id: str, suffix: str = ".json") -> Path:
    return Path(home) / "run" / "watch-activity" / f"{_identity(provider, market_id)}{suffix}"


def _waiting_out_readers(change, *args, **kwargs) -> None:
    """``change(*args, **kwargs)``, a delete or a replace, tried again for a moment while Windows refuses it because a
    reader has the file open (``_IN_USE``). Raises the last refusal once the tries run out, as one refusal did."""
    for attempt in range(1, _IN_USE_TRIES + 1):
        try:
            change(*args, **kwargs)
            return
        except PermissionError as exc:
            if attempt == _IN_USE_TRIES or getattr(exc, "winerror", None) not in _IN_USE:
                raise
        time.sleep(_IN_USE_PAUSE_S)


def _midpoint(provider: str, market_id: str, book: dict) -> Decimal:
    if book["provider"] != provider or book["market_id"] != market_id or type(book["observed_at_ms"]) is not int:
        raise ValueError("Invalid observation")
    bid = max(Decimal(row["price"]) for row in book["yes_bids"] if Decimal(row["quantity"]) > 0)
    ask = min(Decimal(row["price"]) for row in book["yes_asks"] if Decimal(row["quantity"]) > 0)
    if not 0 <= bid <= ask <= 1:
        raise ValueError("Invalid book")
    return (bid + ask) / 2


def _moved(provider: str, market_id: str, prior_book: dict, latest_book: dict) -> bool:
    """Whether the YES midpoint moved ten points or more. Exact whatever the caller's decimal context."""
    with localcontext(replay_context()):
        delta = _midpoint(provider, market_id, latest_book) - _midpoint(provider, market_id, prior_book)
        return abs(delta) >= Decimal("0.10")


def record_watch_activity(home: Path, provider: str, market_id: str, prior_book: dict, latest_book: dict) -> bool:
    """The watch collector supplies consecutive observations. No market fetch or order here.

    Returns whether a new move was recorded.
    """
    try:
        key = _identity(provider, market_id)
        moved = _moved(provider, market_id, prior_book, latest_book)
        stamp = latest_book["observed_at_ms"]
        if not moved or not 0 <= prior_book["observed_at_ms"] < stamp:
            return False
        path = home / "run" / "watch-activity" / f"{key}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and json.loads(path.read_bytes())[2] >= stamp:
            return False
        _waiting_out_readers(atomic_write, path, json.dumps([provider, market_id, stamp]).encode())
        return True
    except (OSError, ValueError, ArithmeticError, TypeError, KeyError, IndexError):
        return False


def recent_activity(home: Path, now: int):
    for path in (home / "run" / "watch-activity").glob("*.json"):
        try:
            provider, market, stamp = json.loads(path.read_bytes())
            if path.stem == _identity(provider, market) and type(stamp) is int and 0 <= now - stamp // 1000 < 86400:
                yield provider, market, stamp // 1000
        except (OSError, ValueError, TypeError, RecursionError):
            continue


def _reading(provider: str, market_id: str, observation: dict) -> dict:
    return {**observation["book"], "provider": provider, "market_id": market_id}


def record_capture(home: Path, provider: str, market_id: str, now_ms: int) -> bool:
    """After a capture is saved, record a move between the newest two readings Discovery compares of a watched market.

    Discovery's projection (``discovery._project``) decides which readings are comparable: consecutive captures of the
    same terms, condition and token pair, with two-sided books that are neither crossed nor off the grid, read while
    the market trades and within its age limits, with no gap between them. Both readings must be the provider's public
    data, captured at or after the watch was saved. As in Discovery, a market the sealed forecast split withholds, or
    any market while that split cannot be read, has no mover, so it records no move (ADR 0829). The split is read only
    once the readings show a move. The events the readings named are noted beside the move, so a split sealed later
    can still judge it (``held_back``). Returns whether a move was recorded.

    The watch is checked again and the move written under the watchlist lock, so a removal either comes first and
    stops it, or comes after and deletes it. A watchlist change that holds the lock past the wait records nothing.
    """
    from krellbot.application import discovery, watchlist
    from krellbot.application.markets import PROVIDERS

    home, key = Path(home), (provider, market_id)
    if key not in watchlist._read(home):
        return False
    named = []

    def note(_key, events):
        # Discovery's projection asks this once whether the market is withheld, naming its window's events. None, for
        # now: the sealed split is read below, only once the readings show a move.
        named.append(events)

    with discovery._archive(home) as db, localcontext(discovery._discovery_context()):
        _, recording = discovery._project(db, key, now_ms, note)
    if recording is None or recording["source"] != PROVIDERS[provider] + " public data":
        return False
    older, newer = recording["observations"][-2:]
    prior, latest = _reading(provider, market_id, older), _reading(provider, market_id, newer)
    if not _moved(provider, market_id, prior, latest) or discovery._withheld(home)(key, named[-1]) is not None:
        return False
    for _ in range(_LOCK_TRIES):
        with TickLock(home, _WATCHLIST_LOCK) as locked:
            if locked:
                saved = watchlist._read(home).get(key)
                if saved is None or older["captured_at_ms"] < saved["saved_at_ms"]:
                    return False
                if not record_watch_activity(home, provider, market_id, prior, latest):
                    return False
                # Until this note is written the move's events are unknown, which holds it back while a split is sealed.
                _note(home, provider, market_id, _EVENTS, latest["observed_at_ms"] // 1000, named[-1])
                return True
        time.sleep(_LOCK_PAUSE_S)
    return False


def discard(home: Path, provider: str, market_id: str) -> None:
    """Forget the market's recorded move and the notes beside it. The caller holds the watchlist lock and is removing
    the watch. The move goes first, so no note is deleted while its move is still recorded. A file a reader still holds
    open once the tries run out stops the removal there, with the error Windows gave."""
    for suffix in (".json", _EVENTS, _SENDS):
        _waiting_out_readers(_path(home, provider, market_id, suffix).unlink, missing_ok=True)


def deliverable(home: Path, provider: object, market_id: object, first_ts: int) -> bool:
    """Whether a collected move may still be sent: it is still the market's recorded move.

    Removing the watch deletes the record (``discard``) and a later move replaces it, so either one, made before this
    read, stops the send.
    """
    try:
        venue, market, stamp = json.loads(_path(home, provider, market_id).read_bytes())
        return (venue, market) == (provider, market_id) and type(stamp) is int and stamp // 1000 == first_ts
    except (OSError, ValueError, TypeError, RecursionError):
        return False


def _note(home: Path, provider: str, market_id: str, suffix: str, first_ts: int, names) -> None:
    """Write a note beside the move at ``first_ts``. Raises OSError when it cannot be written."""
    note = json.dumps([first_ts, sorted(names)]).encode()
    _waiting_out_readers(atomic_write, _path(home, provider, market_id, suffix), note)


def _noted(home: Path, provider: object, market_id: object, suffix: str, first_ts: int, *, missing):
    """The names a note holds for the move at ``first_ts``: ``missing`` when there is none or it is about another
    move, and None when it cannot be read."""
    try:
        noted, names = json.loads(_path(home, provider, market_id, suffix).read_bytes())
    except FileNotFoundError:
        return missing
    except (OSError, ValueError, TypeError, RecursionError):
        return None
    if type(noted) is not int or type(names) is not list or not all(type(name) is str for name in names):
        return None
    return names if noted == first_ts else missing


def sends(home: Path, provider: object, market_id: object, first_ts: int) -> list[str] | None:
    """The destinations the move at ``first_ts`` reached, a chat destination from the moment its send started. None
    when that cannot be read."""
    return _noted(home, provider, market_id, _SENDS, first_ts, missing=[])


def note_sends(home: Path, provider: str, market_id: str, first_ts: int, channels: list[str]) -> None:
    """Note that the move at ``first_ts`` reached ``channels``. Raises OSError when it cannot be written.

    The caller holds the alert delivery record's lock, so no other pass notes a send at the same time.
    """
    _note(home, provider, market_id, _SENDS, first_ts, channels)


def held_back(home: Path):
    """Read the sealed forecast split once. Returns whether it holds back the move a provider, market and time name.

    The rule is Discovery's (ADR 0829): the market, or an event its readings named, is withheld, and while the split
    cannot be read every move is held back. The events are those noted when the move was recorded, so a move whose
    events are not known is held back while a split is sealed. Nothing is held back while no split is sealed, or once
    it is revealed.
    """
    from krellbot.application import watch_recording

    try:
        withholding = watch_recording._holdout(home)
    except watch_recording.Refused:
        return lambda provider, market_id, first_ts: True
    if withholding is None:
        return lambda provider, market_id, first_ts: False

    def held(provider, market_id, first_ts):
        events = _noted(home, provider, market_id, _EVENTS, first_ts, missing=None)
        return events is None or watch_recording.withholds(withholding, (provider, market_id), events)

    return held
