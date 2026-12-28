"""Capture public evidence without arming, placing, resuming or settling any order."""

from __future__ import annotations

import logging
import math
import time
from pathlib import Path

from krellbot.application import watch_activity
from krellbot.application.markets import PROVIDERS, prediction_offline
from krellbot.application.observation_store import ObservationStore
from krellbot.application.watchlist import saved_markets
from krellbot.domain.event_contract import (
    AMENDED,
    CLOSED,
    DETERMINED,
    DISPUTED,
    FINALIZED,
    PRODUCTION,
    EventContractId,
)
from krellbot.predictions.edge import MAX_AGE_MS
from krellbot.predictions.public_http import PredictionReadError
from krellbot.predictions.recording_stream import MAX_TOKEN
from krellbot.predictions.replay import FORMAT, _check_tokens, _digest, _frame, capture
from krellbot.run.lock import TickLock

INTERVAL_MS = 15_000
# A contract this far past due goes ahead of contracts that close sooner, so none waits indefinitely.
OVERDUE_MS = 4 * INTERVAL_MS
# Trading has ended, so capture reads no book. These stay out of the age denominator.
_ENDED = frozenset({CLOSED, DETERMINED, DISPUTED, AMENDED, FINALIZED})
# The fields of every capture, from either provider.
_SAMPLE = frozenset({"format", "provider", "market_id", "source", "observations"})
# The gaps a row's observation can still count with: none, or a capture that landed late. A failed read holds none.
_LANDED = (None, "missed_interval")


def _terms(sample, key):
    provider, market_id = key
    if (sample["provider"], sample["market_id"]) != key:
        raise ValueError("Capture identity mismatch.")
    (raw,) = sample["observations"]
    frame = _frame(raw, EventContractId(provider, PRODUCTION, market_id))
    # Observations, resolutions and status updates do not change contract terms.
    rules = {
        k: v
        for k, v in raw["market"].items()
        if k not in {"observed_at_ms", "lifecycle", "provider_status", "settled_ts_ms", "result", "settlement_value"}
    }
    return frame.at_ms, frame.market.close_ts_ms, _digest([rules, raw.get("instrument")])


def _verified_terms(sample, key):
    """``_terms`` of a stored capture that is verifiably the watched market's own, by replay's checks (ADR 1172).

    It is one v1 observation in a list, labelled with its venue's public source or as Fixture. On Polymarket its
    condition and two distinct outcome tokens are valid for the market, and its book repeats them. A capture pass
    still stores what passes ``_terms``, as before, so these checks apply where the age report and coverage read it.
    """
    provider, market_id = key
    if (
        sample.keys() != _SAMPLE
        or sample["format"] != FORMAT
        or sample["source"] not in ("Fixture", PROVIDERS[provider] + " public data")
    ):
        raise ValueError("The capture is not a v1 recording from its venue.")
    terms = _terms(sample, key)
    if provider == "polymarket":
        _check_tokens(sample["observations"], market_id)
    return terms


def _verified_at(gap, sample, key):
    """The capture time of a stored row's observation that ``_verified_terms`` accepts, or None. Only a row with no
    gap, or a missed interval, can count, whatever else it holds."""
    if gap not in _LANDED or sample is None:
        return None
    try:
        return _verified_terms(sample, key)[0]
    except (KeyError, ValueError, TypeError, ArithmeticError, AttributeError, RecursionError):
        return None


class CaptureService:
    """Each provider budget counts whole public capture attempts in this pass, including failures."""

    def __init__(self, home: Path, *, reader=capture, clock_ms=None):
        self.home = home
        self.store = ObservationStore(home)
        self.reader = reader
        self.clock = clock_ms or (lambda: time.time_ns() // 1_000_000)
        self.activity = 0  # The watchlist moves the last pass recorded (``watch_activity.record_capture``).

    def run_once(self, budgets, *, keys=None):
        self.activity = 0
        if set(budgets) - PROVIDERS.keys() or any(type(n) is not int or n < 0 for n in budgets.values()):
            raise ValueError("Use nonnegative whole capture budgets per provider.")
        if prediction_offline():
            # Offline reads return fixture data, which must never enter the public series.
            raise PredictionReadError(403, "prediction_offline", "Capture requires public provider data.")
        with TickLock(self.home, "observation-capture") as acquired:
            if not acquired:
                raise BlockingIOError("A capture pass is in progress.")
            if keys is None:
                keys = [(row["provider"], row["market_id"]) for row in saved_markets(self.home)["items"]]
            heads = self.store.heads(keys)
            now = self.clock()

            def priority(key):
                """Order the contracts due at the start of the pass (ADR 0403).

                First those never attempted or at least OVERDUE_MS past due, oldest due
                time first; then those whose known close is still ahead, earliest close
                first; then the rest, oldest due time first. Ties go by provider and ID.
                """
                last = heads.get(key)
                if last is None:
                    return 0, 0, 0, key
                due, close = last["next_due_ms"], last["expires_ms"]
                if now - due >= OVERDUE_MS:
                    return 0, due, 0, key
                if close is not None and close > now:
                    return 1, close, due, key
                return 2, due, 0, key

            attempts = dict.fromkeys(PROVIDERS, 0)
            backlog = dict.fromkeys(PROVIDERS, 0)
            captured = gaps = 0
            for key in sorted(keys, key=priority):
                provider, market = key
                previous = heads.get(key, {})
                due = previous.get("next_due_ms", 0)
                if due > now:
                    continue
                if attempts[provider] >= budgets.get(provider, 0):
                    backlog[provider] += 1
                    continue
                attempts[provider] += 1
                try:
                    sample = self.reader(self.home, provider, market)
                    at, expires, digest = _terms(sample, key)
                    if at > self.clock() or at <= previous.get("observed_ms", -1):
                        raise ValueError("Non-monotonic or future observation.")
                    gap = None
                except Exception:  # noqa: BLE001 — any unusable response is this contract's gap
                    # Only a storage failure, below and outside this handler, ends the pass.
                    sample, gap, at = None, "read_failed", self.clock()
                    digest, expires = previous.get("rules_digest"), previous.get("expires_ms")
                # Lateness and the next due time are both judged when the observation lands.
                observed = max(now, at)
                if gap is None and previous and observed >= due + INTERVAL_MS:
                    gap = "missed_interval"
                if self.store.append(
                    provider,
                    market,
                    sample=sample,
                    observed_ms=at,
                    rules_digest=digest,
                    next_due_ms=observed + INTERVAL_MS,
                    expires_ms=expires,
                    gap=gap,
                ):
                    captured += int(sample is not None)
                    gaps += int(gap is not None)
                    if gap is None:
                        self._record_move(provider, market)
            return {"attempts": attempts, "captured": captured, "gaps": gaps, "backlog": backlog}

    def _record_move(self, provider, market):
        """Record the watchlist move this saved capture shows. Advisory: a failure never fails the capture or the pass."""
        try:
            self.activity += watch_activity.record_capture(self.home, provider, market, self.clock())
        except Exception as exc:  # noqa: BLE001 - the capture is saved; the error's text can name a path or a market
            logging.getLogger(__name__).warning("watchlist move check failed: %s", type(exc).__name__)

    def recording(self, provider, market_id):
        """Return replay input only. Absences remain on the independent sequence timeline."""
        samples = [row["sample"] for row in self.store.history(provider, market_id) if row["sample"] is not None]
        if not samples:
            raise ValueError("No recorded observations.")
        first = samples[0]
        if any((s["source"], s["format"]) != (first["source"], first["format"]) for s in samples):
            raise ValueError("Cannot combine different capture sources or versions.")
        return {**first, "observations": [s["observations"][0] for s in samples]}


def capture_coverage(home):
    rows = saved_markets(home)["items"]
    keys = [(row["provider"], row["market_id"]) for row in rows]
    latest = dict.fromkeys(keys)
    if ObservationStore.exists(home):
        for key, row in ObservationStore(home, read_only=True).latest_rows(keys, limit=MAX_TOKEN):
            if row is not None:
                # Whether the row holds a verifiable capture of this market, taken at the row's time, with a gap the
                # age report accepts. Its freshness is the age report's to judge.
                row["verified"] = _verified_at(row["gap"], row.pop("sample"), key) == row["observed_ms"]
            latest[key] = row
    return {"items": [{"provider": p, "market_id": m, "latest": latest[p, m]} for p, m in keys]}


def observation_age(home, store, now_ms):
    """Snapshot p95 for all watched contracts still trading. No partial-denominator success.

    Only a latest row that holds a verifiable capture of its market counts. Any other reads unknown (ADR 1172).
    """
    keys = [(row["provider"], row["market_id"]) for row in saved_markets(home)["items"]]
    ages, closed = [], 0
    for key, captured, gap, sample in store.latest_samples(keys, limit=MAX_TOKEN):
        timestamp = _verified_at(gap, sample, key)
        if timestamp is None:
            continue
        raw = sample["observations"][0]
        if timestamp != captured or raw["captured_at_ms"] > now_ms:
            continue
        if raw["market"]["lifecycle"] in _ENDED:
            closed += 1
            continue
        book = raw["book"]
        # A book older than the engine's freshness limit cannot show a fresh observation.
        if book is None or raw["captured_at_ms"] - book["observed_at_ms"] > MAX_AGE_MS:
            continue
        # The recording check keeps both times at or before the capture, which is not after now.
        ages.append(now_ms - min(raw["market"]["observed_at_ms"], book["observed_at_ms"]))
    ages.sort()
    unknown = len(keys) - closed - len(ages)
    return {
        "watched": len(keys),
        "closed": closed,
        "ages_ms": ages,
        "unknown": unknown,
        "p95_ms": ages[math.ceil(0.95 * len(ages)) - 1] if ages and not unknown else None,
        "shortfall": unknown + sum(age >= 30_000 for age in ages),
    }
