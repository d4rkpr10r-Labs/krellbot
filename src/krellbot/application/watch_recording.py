"""Local, checked ranges of watched public observations, without labels or strategy data."""

from __future__ import annotations

import json
import re
import tempfile
from contextlib import closing

from krellbot.application.capture import INTERVAL_MS, _terms
from krellbot.application.forecast_holdout import withheld_events
from krellbot.application.markets import _MARKET_IDS
from krellbot.application.observation_store import ObservationStore
from krellbot.application.watchlist import saved_markets
from krellbot.domain.event_contract import EventContractMarket
from krellbot.predictions.recording_stream import MAX_FRAMES, MAX_TOKEN, MAX_UPLOAD, FrameStore, _canonical
from krellbot.predictions.replay import _digest, recording_preview
from krellbot.storage.home_backup import _detect_secret

_PRIVATE = re.compile(
    r"(?i)(?:\bbearer\s+|\b(?:password|api[_ -]?key|secret|private[_ -]?notes?|access[_ -]?token)\s*[:=]"
    r"|(?:^|[\s=(])(?:[a-z]:[\\/]|\\\\|~?/[^/\s]+/)|https?://[^\s/]+@)"
)
_ID = {"provider", "market_id"}
_RANGE = _ID | {"first_sequence", "last_sequence"}


def validate(body):
    if body.keys() not in (_ID, _RANGE, _RANGE | {"sha256"}):
        raise ValueError
    provider, ticker = body["provider"], body["market_id"]
    if not isinstance(ticker, str) or not _MARKET_IDS[provider].fullmatch(ticker):
        raise ValueError
    if "first_sequence" in body:
        start, end = body["first_sequence"], body["last_sequence"]
        if (
            type(start) is not int
            or type(end) is not int
            or not 1 <= start <= end <= 2**53 - 1
            or end - start >= MAX_FRAMES
        ):
            raise ValueError
    if "sha256" in body and not re.fullmatch("[a-f0-9]{64}", body["sha256"]):
        raise ValueError


def _safe(value):
    if isinstance(value, dict):
        return all(_safe(item) for item in value.values())
    if isinstance(value, list):
        return all(_safe(item) for item in value)
    return not isinstance(value, str) or not _PRIVATE.search(value)


def _range(db, key, body):
    rows = db.execute(
        """SELECT sequence,observed_ms,rules_digest,gap,sample IS NULL AS missing FROM observation_v1
           WHERE provider=? AND market_id=? ORDER BY sequence DESC LIMIT 100""",
        key,
    ).fetchall()
    if not rows:
        raise ValueError
    latest = rows[0]["sequence"]
    if type(latest) is not int or not 1 <= latest <= 2**53 - 1:
        raise ValueError
    if "first_sequence" in body:
        return body["first_sequence"], body["last_sequence"], latest, "selected"
    # An explicit range is never truncated. For the default, stop at the first break.
    earliest = rows[0]
    boundary = "archive_start" if latest <= 100 else "recent_limit"
    for prior in rows[1:]:
        if (
            prior["missing"]
            or earliest["gap"]
            or earliest["sequence"] != prior["sequence"] + 1
            or earliest["observed_ms"] - prior["observed_ms"] >= INTERVAL_MS * 2
        ):
            boundary = "capture_gap"
            break
        if prior["rules_digest"] != earliest["rules_digest"]:
            boundary = "terms_changed"
            break
        earliest = prior
    if earliest["sequence"] < 1:
        raise ValueError
    if earliest["sequence"] > 1 and len(rows) < 100 and boundary in ("archive_start", "recent_limit"):
        boundary = "capture_gap"
    return earliest["sequence"], latest, latest, boundary


def _available(home, key, event_ticker=""):
    if not any((r["provider"], r["market_id"]) == key for r in saved_markets(home)["items"]):
        raise ValueError
    blocked = withheld_events(home)
    if blocked({"provider": key[0], "market_id": key[1], "event_ticker": event_ticker}):
        raise ValueError
    return blocked


def _snapshot(store, key, body, snapshots):
    # Release the capture reader before validation or a potentially slow download.
    with closing(store._connect(read_only=True)) as db, closing(db.cursor()) as rows:
        db.execute("BEGIN")
        first, last, latest, boundary = _range(db, key, body)
        rows.execute(
            """SELECT sequence,observed_ms,expires_ms,rules_digest,gap,
               CASE WHEN length(CAST(sample AS BLOB)) <= ? THEN sample END AS sample
               FROM observation_v1 WHERE provider=? AND market_id=? AND sequence BETWEEN ? AND ?
               ORDER BY sequence""",
            (MAX_TOKEN, *key, first, last),
        )
        for row in rows:
            snapshots.write(_canonical(dict(row)) + b"\n")
            if snapshots.tell() > 2 * MAX_UPLOAD:
                raise ValueError
    return first, last, latest, boundary


def prepare(home, body, stream):
    """Stage one consistent read-only snapshot before releasing any bytes."""
    key = body["provider"], body["market_id"]
    blocked = _available(home, key)
    if not ObservationStore.exists(home):
        raise ValueError
    store = ObservationStore(home, read_only=True)
    frames = FrameStore(stream)
    previous = rules = recording = native = None
    with tempfile.TemporaryFile() as snapshots:
        first, last, latest, boundary = _snapshot(store, key, body, snapshots)
        snapshots.seek(0)
        for line in snapshots:
            row = json.loads(line)
            if row["sequence"] != first + len(frames) or not row["sample"]:
                raise ValueError
            sample = json.loads(row["sample"])
            encoded = _canonical(sample)
            if encoded != row["sample"].encode() or _detect_secret(encoded) or not _safe(sample):
                raise ValueError
            at, expiry, revision = _terms(sample, key)
            if (at, expiry, revision) != (row["observed_ms"], row["expires_ms"], row["rules_digest"]):
                raise ValueError
            (raw,) = sample.pop("observations")
            if _canonical(EventContractMarket.from_dict(raw["market"]).to_dict()) != _canonical(raw["market"]):
                raise ValueError
            if previous is None:
                # The revision includes the event ticker, so all remaining frames must match.
                event_ticker = raw["market"]["event_ticker"]
                if blocked({"provider": key[0], "market_id": key[1], "event_ticker": event_ticker}):
                    raise ValueError
                recording, rules = sample, revision
                native = _digest(raw["instrument"]) if key[0] == "polymarket" else None
                if row["gap"] not in (None, "missed_interval"):
                    raise ValueError
            elif row["gap"] or rules != revision or recording != sample or not 0 < at - previous < 2 * INTERVAL_MS:
                raise ValueError
            frames.append(raw)
            if stream.tell() > MAX_UPLOAD - 65536:
                raise ValueError
            previous = at
    if recording is None or len(frames) != last - first + 1:
        raise ValueError
    recording["observations"] = frames
    meta = recording_preview(recording)
    size = sum(len(chunk) for chunk in frames.chunks(recording))
    if size > MAX_UPLOAD - 65536 or body.get("sha256", meta["sha256"]) != meta["sha256"]:
        raise ValueError
    _available(home, key, event_ticker)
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
