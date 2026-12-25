"""Checked ranges of one watched contract's archived public observations, as portable v1 recordings (ADR 0910).

Nothing is written to the home and no provider is called. Each archived row is read in its own short statement,
so a capture pass waits on an export for one row at most. Every refusal is a fixed code.
"""

from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

from krellbot.application.capture import INTERVAL_MS, _terms
from krellbot.application.forecast_scores import _interrupted
from krellbot.application.forecast_split import _groups, _identity, _read
from krellbot.application.forecasts import _records
from krellbot.application.markets import _MARKET_IDS
from krellbot.application.observation_store import ObservationStore
from krellbot.application.watchlist import saved_markets
from krellbot.domain.event_contract import EventContractMarket
from krellbot.execution.family_risk import saved_links
from krellbot.predictions.public_http import PredictionReadError
from krellbot.predictions.recording_stream import MAX_FRAMES, MAX_TOKEN, MAX_UPLOAD, FrameStore, _canonical
from krellbot.predictions.replay import _digest, recording_preview
from krellbot.storage.database import StoreBusy, _classify_operational_error
from krellbot.storage.home_backup import _detect_secret
from krellbot.storage.read_only import read_sqlite_snapshot

# Without a range, the review covers at most this many of the latest observations.
RECENT = 100
# An import reads 256 MiB, of which its options line can use 64 KiB, so every export fits one import.
MAX_EXPORT = MAX_UPLOAD - 65536
# Seconds one read waits for a capture pass's commit, which takes milliseconds, before answering busy.
ARCHIVE_WAIT_S = 5.0
_LAST = 2**53 - 1
_ID = frozenset({"provider", "market_id"})
_RANGE = _ID | {"first_sequence", "last_sequence"}
_SHA256 = re.compile("[0-9a-f]{64}")
_PRIVATE = re.compile(
    r"(?i)(?:\bbearer\s+|\b(?:password|api[_ -]?key|secret|private[_ -]?notes?|access[_ -]?token)\s*[:=]"
    r"|(?:^|[\s=(])(?:[a-z]:[\\/]|\\\\|~?/[^/\s]+/)|https?://[^\s/]+@)"
)
# Damage found while reading a stored observation.
_MALFORMED = (ValueError, TypeError, KeyError, IndexError, AttributeError, ArithmeticError, RecursionError)


class Refused(Exception):
    """A refusal with a fixed code. Neither exception text nor a local path leaves with it."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def validate(body):
    """Refuse a malformed request before anything is read. Raises ValueError, KeyError or TypeError."""
    if body.keys() not in (_ID, _RANGE, _RANGE | {"sha256"}):
        raise ValueError
    if not isinstance(body["market_id"], str) or not _MARKET_IDS[body["provider"]].fullmatch(body["market_id"]):
        raise ValueError
    if "first_sequence" in body:
        first, last = body["first_sequence"], body["last_sequence"]
        if type(first) is not int or type(last) is not int or not 1 <= first <= last <= _LAST:
            raise ValueError
        if last - first >= MAX_FRAMES:
            raise ValueError
    if "sha256" in body and (type(body["sha256"]) is not str or not _SHA256.fullmatch(body["sha256"])):
        raise ValueError


def _safe(value):
    """No text looks like a credential, a local path or a URL with a user name."""
    if isinstance(value, dict):
        return all(_safe(item) for item in value.values())
    if isinstance(value, list):
        return all(_safe(item) for item in value)
    return not isinstance(value, str) or not _PRIVATE.search(value)


def _watched(home, key):
    try:
        items = saved_markets(home)["items"]
    except PredictionReadError as exc:
        raise Refused("watchlist_unreadable") from exc
    if all((item["provider"], item["market_id"]) != key for item in items):
        raise Refused("watch_not_found")


def _named(row):
    """The events a forecast record, or its sealed copy, joins, keyed as the split keys them.

    As in the split, a record joins events only once a reading named its event.
    """
    ticker, events = row.get("event_ticker"), row.get("events", [])
    if not (isinstance(ticker, str) and ticker):
        return []
    if not isinstance(events, list) or not all(isinstance(name, str) and name for name in events):
        raise ValueError("Invalid forecast record.")
    return [row["provider"] + ":" + name for name in (ticker, *events)]


def _held(db, key, events):
    """Whether the sealed holdout withholds this market, or groups one of these events with a record it withholds.

    The forecast list withholds every record outside training, so this does too, test or purged, declared
    before or after the lock. Records join every event they name, with every family link of any saved revision,
    as the split groups them (ADR 1202). Groups that grew since the lock only withhold more.
    """
    seal = _read(db)
    if seal is None or seal[2]:
        return False
    sealed = seal[0]
    visible = {_identity(row) for row in sealed["train"]}
    records = _records(db)
    held = [row for row in records if _identity(row) not in visible] + sealed["test"] + sealed["purged"]
    if any((row["provider"], row["market_id"]) == key for row in held):
        return True
    if not events:
        return False
    _, links = saved_links(db)
    root = _groups([*links, *map(_named, records), *map(_named, sealed["train"]), *map(_named, held)])
    withheld = {root(name) for row in held for name in _named(row)}
    return any(root(key[0] + ":" + name) in withheld for name in events)


def _released(home, key, events):
    """Refuse what the forecast holdout withholds. A registry, holdout or family link that cannot be read refuses."""
    try:
        held = read_sqlite_snapshot(Path(home) / "ops.sqlite", lambda db: _held(db, key, events), missing=False)
    except (sqlite3.Error, OSError, *_MALFORMED) as exc:
        raise Refused("forecasts_unavailable") from exc
    if held:
        raise Refused("forecast_withheld")


def _unreadable(home, exc):
    if isinstance(exc, sqlite3.OperationalError):
        if _interrupted(home, exc):
            return Refused("capture_interrupted")
        if isinstance(_classify_operational_error(exc), StoreBusy):
            return Refused("capture_busy")
    return Refused("capture_unavailable")


@contextmanager
def _archive(home):
    """A read-only archive connection whose faults become fixed refusals. It never writes."""
    try:
        db = ObservationStore(home, read_only=True, timeout=ARCHIVE_WAIT_S)._connect()
    except (sqlite3.Error, OSError) as exc:
        raise _unreadable(home, exc) from exc
    with closing(db):
        # Text that is not UTF-8 is a damaged row, not a damaged archive.
        db.text_factory = bytes.decode
        try:
            yield db
        except sqlite3.Error as exc:
            raise _unreadable(home, exc) from exc


def _range(db, key, body):
    """The inclusive sequences to read, the latest sequence, and why the range starts where it does."""
    try:
        rows = db.execute(
            """SELECT sequence,observed_ms,rules_digest,gap,sample IS NULL AS missing FROM observation_v1
               WHERE provider=? AND market_id=? ORDER BY sequence DESC LIMIT ?""",
            (*key, RECENT),
        ).fetchall()
        if not rows:
            raise Refused("observations_not_found")
        latest = rows[0]["sequence"]
        if type(latest) is not int or not 1 <= latest <= _LAST:
            raise ValueError("Invalid archive sequence.")
        if "first_sequence" in body:
            # An explicit range is never shortened. Every observation in it must be archived.
            if body["last_sequence"] > latest:
                raise Refused("capture_gap")
            return body["first_sequence"], body["last_sequence"], latest, "selected"
        # Walk back from the latest row and stop at the first break: a failed read, a gap, a missing row or new terms.
        earliest = rows[0]
        boundary = "archive_start" if latest <= RECENT else "recent_limit"
        for prior in rows[1:]:
            if (
                prior["missing"]
                or earliest["gap"]
                or earliest["sequence"] != prior["sequence"] + 1
                or earliest["observed_ms"] - prior["observed_ms"] >= 2 * INTERVAL_MS
            ):
                boundary = "capture_gap"
                break
            if prior["rules_digest"] != earliest["rules_digest"]:
                boundary = "terms_changed"
                break
            earliest = prior
        if earliest["sequence"] < 1:
            raise ValueError("Invalid archive sequence.")
        if earliest["sequence"] > 1 and len(rows) < RECENT and boundary in ("archive_start", "recent_limit"):
            # Earlier rows are gone, so this range is not the start of the archive.
            boundary = "capture_gap"
    except _MALFORMED as exc:
        raise Refused("observation_unverifiable") from exc
    return earliest["sequence"], latest, latest, boundary


def _row(db, key, sequence):
    """One archived row in its own statement. A sample too large for one observation of an import is not loaded."""
    rows = db.execute(
        """SELECT observed_ms,expires_ms,rules_digest,gap,length(CAST(sample AS BLOB)) AS size,
           CASE WHEN length(CAST(sample AS BLOB)) <= ? THEN sample END AS sample
           FROM observation_v1 WHERE provider=? AND market_id=? AND sequence=?""",
        (MAX_TOKEN, *key, sequence),
    ).fetchall()
    return rows[0] if rows else None


def _observation(found, key):
    """One capture exactly as a capture pass stored it: its wrapper, frame, time, terms, Polymarket condition and
    whether it looks private."""
    try:
        text = found["sample"]
        sample = json.loads(text)
        encoded = _canonical(sample)
        if encoded != text.encode():
            raise ValueError("The stored observation is not in its canonical form.")
        private = _detect_secret(encoded) or not _safe(sample)
        at, expiry, revision = _terms(sample, key)
        if (at, expiry, revision) != (found["observed_ms"], found["expires_ms"], found["rules_digest"]):
            raise ValueError("The archived time, close or terms do not match the observation.")
        (raw,) = sample.pop("observations")
        if _canonical(EventContractMarket.from_dict(raw["market"]).to_dict()) != _canonical(raw["market"]):
            raise ValueError("The archived market has fields a capture does not write.")
        native = _digest(raw["instrument"]) if key[0] == "polymarket" else None
    except _MALFORMED as exc:
        raise Refused("observation_unverifiable") from exc
    return sample, raw, at, revision, native, private


def _stage(home, key, body, stream, stop, events):
    """Check every observation of the range and stage its canonical bytes. Adds each event the range names."""
    if not ObservationStore.exists(home):
        raise Refused("observations_not_found")
    frames = FrameStore(stream, stop)
    recording = rules = native = previous = None
    with _archive(home) as db:
        first, last, latest, boundary = _range(db, key, body)
        for sequence in range(first, last + 1):
            try:
                found = _row(db, key, sequence)
            except _MALFORMED as exc:
                raise Refused("observation_unverifiable") from exc
            if found is None or found["size"] is None:
                # A row that is missing or holds a failed read.
                raise Refused("capture_gap")
            if found["sample"] is None:
                raise Refused("recording_too_large")
            if found["gap"] not in (None, "missed_interval"):
                raise Refused("observation_unverifiable")
            if sequence > first and found["gap"]:
                # The gap recorded before the first observation lies outside the range.
                raise Refused("capture_gap")
            sample, raw, at, revision, condition, private = _observation(found, key)
            events.add(raw["market"]["event_ticker"])
            if private:
                raise Refused("private_content")
            if recording is None:
                recording, rules, native = sample, revision, condition
            elif revision != rules or sample != recording:
                raise Refused("terms_changed")
            elif not 0 < at - previous < 2 * INTERVAL_MS:
                raise Refused("capture_gap")
            frames.append(raw)
            if stream.tell() > MAX_EXPORT:
                raise Refused("recording_too_large")
            previous = at
    recording["observations"] = frames
    try:
        # The checks a preview, an import and a replay make, on the same canonical bytes and digest.
        meta = recording_preview(recording)
    except _MALFORMED as exc:
        raise Refused("observation_unverifiable") from exc
    size = sum(len(chunk) for chunk in frames.chunks(recording))
    if size > MAX_EXPORT:
        raise Refused("recording_too_large")
    if body.get("sha256", meta["sha256"]) != meta["sha256"]:
        raise Refused("recording_changed")
    return {
        **meta,
        "bytes": size,
        "boundary": boundary,
        "latest_sequence": latest,
        "first_sequence": first,
        "last_sequence": last,
        "rules_sha256": rules,
        "native_sha256": native,
    }, frames.chunks(recording)


def prepare(home, body, stream, stop):
    """Check one range of a watched contract and stage it in ``stream``: its summary and its bytes, in order.

    Raises Refused with a fixed code, or Cancelled at the next observation once ``stop`` is set. The holdout
    is checked before the archive is read. A refusal can describe the range, so it is checked again first.
    """
    home = Path(home)
    key = body["provider"], body["market_id"]
    _watched(home, key)
    _released(home, key, ())
    events = set()
    try:
        result = _stage(home, key, body, stream, stop, events)
    except Refused:
        _released(home, key, events)
        raise
    # The watch, the holdout and its groups can change during the read.
    _watched(home, key)
    _released(home, key, events)
    return result
