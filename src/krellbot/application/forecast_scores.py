"""Binary forecast accuracy beside the market midpoint saved with each forecast (ADR 1203).

No fill, order, balance or simulated return is an input.
"""

from __future__ import annotations

import json
import math
import os
import random
import re
import sqlite3
from collections import defaultdict
from contextlib import closing
from decimal import ROUND_HALF_EVEN, Context, Decimal, DivisionByZero, InvalidOperation, Overflow, localcontext
from pathlib import Path

from krellbot.application.forecast_split import _identity, _read, past_inputs
from krellbot.application.forecasts import PROBABILITY
from krellbot.application.markets import PROVIDERS
from krellbot.application.observation_store import _ARCHIVE, ObservationStore
from krellbot.application.prediction_identity import _names
from krellbot.domain.event_contract import PRODUCTION, EventContractId, trading_eligibility
from krellbot.predictions.edge import MAX_AGE_MS
from krellbot.predictions.replay import FORMAT, _check_tokens, _digest, _frame, own_unit, read_before_open
from krellbot.storage.database import StoreBusy, _classify_operational_error
from krellbot.storage.read_only import read_sqlite_snapshot

SEED = 4703
DRAWS = 1000
# Spread ranges on a unit contract: at most 2 cents, over 2 up to 5 cents, over 5 cents.
_SPREAD_EDGES = (Decimal("0.02"), Decimal("0.05"))
# A late reading still holds a complete book. Any other gap has none to offer.
_USABLE_GAPS = (None, "missed_interval")
_SAVED = {"midpoint", "spread", "captured_at_ms", "frame_sha256"}
_SHA256 = re.compile("[0-9a-f]{64}")
# SQLite's message for any SQLITE_READONLY code. Python 3.10 gives no extended code, so the message is what every version has.
_READ_ONLY = "attempt to write a readonly database"

# Every field is set, so neither the caller's context nor decimal.DefaultContext
# can change a result. Probabilities have at most 18 places and midpoints at most
# 13, so each squared error is exact and so is every sum. Only means round.
_CONTEXT = Context(
    prec=48,
    rounding=ROUND_HALF_EVEN,
    Emin=-999999,
    Emax=999999,
    capitals=1,
    clamp=0,
    flags=[],
    traps=[InvalidOperation, DivisionByZero, Overflow],
)


class ObservationsUnavailable(RuntimeError):
    """The capture archive exists but could not be read, so nothing was locked."""


class ObservationsBusy(RuntimeError):
    """Another connection holds the capture archive, so nothing was locked. Trying again can succeed."""


class ObservationsInterrupted(RuntimeError):
    """A crash left an archive write unfinished, so nothing was locked. The next writable open rolls it back."""


def _text(value):
    return format(value.normalize(), "f") if value is not None else None


def _readings(store):
    """An archive connection on which text that is not UTF-8 raises ValueError, as a sample that is not JSON does."""
    db = store._connect()
    db.text_factory = bytes.decode
    return db


def _interrupted(home, exc):
    """A crash left a journal that a read-only connection cannot roll back, and the next capture pass can.

    A connection that only reads gets the read-only error when a journal needs rolling back. A capture
    pass can roll it back only where it can write the archive and remove the journal beside it.
    """
    if str(exc) != _READ_ONLY:
        return False
    archive = Path(home) / _ARCHIVE
    try:
        journal = os.stat(f"{archive}-journal").st_size
        return journal > 0 and all(os.access(p, os.W_OK) for p in (archive, archive.parent))
    except OSError:
        return False


def baseline(store, row):
    """The midpoint saved for ``row`` from the archive in ``store``, or None."""
    with closing(_readings(store)) as db, localcontext(_CONTEXT):
        return _baseline(db, row)


def _baseline(db, row, kept=None):
    """The latest recorded book before the forecast, never an earlier one past it.

    The reading must come at or before the forecast's source time, and before its
    registration and close. A failed read, or a reading that does not qualify or
    cannot be read, leaves the forecast unmatched. So does a reading of another
    pair than the one the forecast keeps, if it keeps one (ADR 0913). Archive
    errors are raised for the caller to handle.
    """
    provider, market, _ = _identity(row)
    through = min(row["as_of_ms"], row["declared_ms"] - 1, row["close_ms"] - 1)
    try:
        found = db.execute(
            """SELECT observed_ms,sample,gap FROM observation_v1 WHERE provider=? AND market_id=? AND observed_ms<=?
               ORDER BY observed_ms DESC LIMIT 1""",
            (provider, market, through),
        ).fetchone()
        if found is None or found["sample"] is None or found["gap"] not in _USABLE_GAPS:
            return None
        data = json.loads(found["sample"])
        (raw,) = data["observations"]
        if found["observed_ms"] != raw["captured_at_ms"]:
            return None
        if kept is not None and kept not in _names(raw["instrument"]):
            return None
    except (ValueError, KeyError, ArithmeticError, TypeError, RecursionError, AttributeError):
        return None
    return sample_baseline(row, data)


def sample_baseline(row, data):
    """The midpoint one reading gives ``row``, or None when it does not qualify or cannot be read.

    ``data`` holds one observation in the recording format, as the capture
    archive stores it. The archive and a historical document (ADR 1205) both
    apply this rule, so a midpoint is computed in one place only.
    """
    provider, market, _ = _identity(row)
    try:
        with localcontext(_CONTEXT):
            # Only public provider data can stand for the market. Fixture data never can.
            expected = (FORMAT, PROVIDERS[provider] + " public data", provider, market)
            if (data["format"], data["source"], data["provider"], data["market_id"]) != expected:
                return None
            (raw,) = data["observations"]
            if not list(past_inputs(row, [raw])):
                return None
            if provider == "polymarket":
                _check_tokens([raw], market)
            frame = _frame(raw, EventContractId(provider, PRODUCTION, market))
            if frame.market.event_ticker != row["event_ticker"]:
                return None
            if not trading_eligibility(frame.market, now_ms=frame.at_ms).eligible:
                return None
            # The replay's rules (ADR 1163), applied by ADR 1158: the venue's own unit, nothing read before the opening.
            if not own_unit(frame.market) or read_before_open(frame.market, frame.book):
                return None
            if row["declared_ms"] - min(frame.market.observed_at_ms, frame.book["observed_at_ms"]) > MAX_AGE_MS:
                return None
            bid = max(Decimal(level["price"]) for level in frame.book["yes_bids"])
            ask = min(Decimal(level["price"]) for level in frame.book["yes_asks"])
            grid = frame.market.price_grid
            if bid >= ask or not (grid.check(bid).ok and grid.check(ask).ok):
                return None
            return {
                "spread": _text(ask - bid),
                "midpoint": _text((ask + bid) / 2),
                "captured_at_ms": frame.at_ms,
                "frame_sha256": _digest(raw),
            }
    except (ValueError, KeyError, ArithmeticError, TypeError, RecursionError, AttributeError):
        return None


def bind_benchmarks(home, split, pairs=None):
    """Save each training and test forecast's midpoint in the split before it is sealed.

    ``pairs`` maps a forecast's provider, market and horizon to the pair it keeps.
    Without an archive every forecast is unmatched. An archive that exists but
    cannot be read refuses the lock, because no midpoint can be added after it.
    The lock holds the local store meanwhile, so the archive is read in one
    snapshot that never waits. An archive another connection holds refuses the
    lock as busy, and trying again can succeed.
    """
    rows = [row for part in ("train", "test") for row in split[part]]
    if not ObservationStore.exists(home):
        for row in rows:
            row["baseline"] = None
        return
    try:
        store = ObservationStore(home, read_only=True, timeout=0)
        with closing(_readings(store)) as db, localcontext(_CONTEXT):
            db.execute("BEGIN")
            for row in rows:
                row["baseline"] = _baseline(db, row, (pairs or {}).get(_identity(row)))
    except sqlite3.OperationalError as exc:
        if _interrupted(home, exc):
            raise ObservationsInterrupted("A crash left a capture archive write unfinished.") from exc
        if isinstance(_classify_operational_error(exc), StoreBusy):
            raise ObservationsBusy("Another connection holds the capture archive.") from exc
        raise ObservationsUnavailable("The capture archive could not be read.") from exc
    except (sqlite3.Error, OSError) as exc:
        raise ObservationsUnavailable("The capture archive could not be read.") from exc


def _probability(raw):
    """A stored probability in the registry's own format, so every square below is exact."""
    if not isinstance(raw, str) or not PROBABILITY.fullmatch(raw):
        raise ValueError("Unreadable forecast probability.")
    return Decimal(raw)


def _reference(saved):
    """The saved midpoint and spread, None for an unmatched forecast, or ValueError when damaged."""
    if saved is None:
        return None
    if not isinstance(saved, dict) or set(saved) != _SAVED:
        raise ValueError("Unreadable saved midpoint.")
    at, digest = saved["captured_at_ms"], saved["frame_sha256"]
    if type(at) is not int or at < 0 or not isinstance(digest, str) or not _SHA256.fullmatch(digest):
        raise ValueError("Unreadable saved midpoint.")
    midpoint, spread = _probability(saved["midpoint"]), _probability(saved["spread"])
    if not (0 < midpoint < 1 and 0 < spread < 1):
        raise ValueError("Unreadable saved midpoint.")
    return midpoint, spread


def _mean(values):
    return sum(values, Decimal(0)) / len(values) if values else None


def _interval(groups, seed):
    """Nearest-rank 2.5 and 97.5 percent of the paired difference over whole-group resamples.

    Draws use only random(), whose sequence Python keeps for a given seed, so the
    same groups and seed give the same interval on every Python version.
    """
    if len(groups) < 2:
        return None
    families = [(sum(groups[key], Decimal(0)), len(groups[key])) for key in sorted(groups)]
    count = len(families)
    draw = random.Random(seed).random
    means = []
    for _ in range(DRAWS):
        picked = [families[math.floor(draw() * count)] for _ in range(count)]
        means.append(sum((total for total, _ in picked), Decimal(0)) / sum(n for _, n in picked))
    means.sort()
    return [_text(means[(DRAWS * rank + 999) // 1000 - 1]) for rank in (25, 975)]


def score(rows, *, seed=SEED):
    """Scores for sealed forecasts. A row that is not a settled, sealed forecast raises ValueError."""
    with localcontext(_CONTEXT):
        return _score(rows, seed)


def _score(rows, seed):
    seen = set()
    deciles = [[] for _ in range(10)]
    spreads = [[] for _ in range(len(_SPREAD_EDGES) + 1)]
    groups = defaultdict(list)
    losses, paired, reference, differences = [], [], [], []
    for row in sorted(rows, key=_identity):
        key = _identity(row)
        if key in seen:
            raise ValueError("Duplicate forecast.")
        seen.add(key)
        # The split seals only settled forecasts with a binary target, each in an event group.
        group = row.get("group")
        if row.get("outcome") != "settled" or row.get("target_yes") not in ("0", "1"):
            raise ValueError("A sealed forecast without a binary outcome.")
        if not isinstance(group, str) or not group:
            raise ValueError("A sealed forecast without an event group.")
        p, y = _probability(row.get("probability_yes")), Decimal(row["target_yes"])
        error = (p - y) ** 2
        losses.append(error)
        deciles[min(9, int(p * 10))].append((p, y))
        saved = _reference(row.get("baseline"))
        if saved is None:
            continue
        midpoint, spread = saved
        loss = (midpoint - y) ** 2
        paired.append(error)
        reference.append(loss)
        differences.append(loss - error)
        groups[group].append(loss - error)
        spreads[sum(spread > edge for edge in _SPREAD_EDGES)].append((error, loss))
    return {
        "n": len(losses),
        "brier": _text(_mean(losses)),
        "paired": len(paired),
        "unmatched": len(losses) - len(paired),
        "paired_brier": _text(_mean(paired)),
        "midpoint_brier": _text(_mean(reference)),
        # The mean of each pair's exact difference, so it rounds once, as the other means do.
        "difference": _text(_mean(differences)),
        "clusters": len(groups),
        "seed": seed,
        "interval": _interval(groups, seed),
        "deciles": [
            {"n": len(b), "forecast": _text(_mean([p for p, _ in b])), "observed": _text(_mean([y for _, y in b]))}
            for b in deciles
        ],
        "spreads": [
            {"n": len(b), "brier": _text(_mean([x for x, _ in b])), "midpoint_brier": _text(_mean([m for _, m in b]))}
            for b in spreads
        ],
    }


def frozen_scores(home):
    """Training scores while the split is sealed. Test scores and counts only after the reveal."""
    saved = read_sqlite_snapshot(Path(home) / "ops.sqlite", _read, missing=None)
    if not saved:
        return {"state": "unlocked"}
    data, digest, revealed = saved
    # As in the lock response, only the held-back total is shown before the reveal.
    counts = {"train": len(data["train"]), "held": len(data["test"]) + len(data["purged"])}
    result = {
        "state": "locked",
        "sha256": digest,
        "cutoff_ms": data["cutoff_ms"],
        "embargo_ms": data["embargo_ms"],
        "counts": counts,
        "train": score(data["train"]),
    }
    if revealed:
        counts.update(test=len(data["test"]), purged=len(data["purged"]))
        result.update(state="revealed", test=score(data["test"]))
    return result
