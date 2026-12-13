"""Capture public evidence without arming, placing, resuming or settling any order."""

from __future__ import annotations

import time
from pathlib import Path

from krellbot.application.markets import PROVIDERS
from krellbot.application.observation_store import ObservationStore
from krellbot.application.watchlist import saved_markets
from krellbot.domain.event_contract import PRODUCTION, EventContractId
from krellbot.predictions.public_http import PredictionReadError
from krellbot.predictions.replay import _digest, _frame, capture
from krellbot.run.lock import TickLock

INTERVAL_MS = 15_000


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


class CaptureService:
    """Each provider budget counts whole public capture attempts in this pass, including failures."""

    def __init__(self, home: Path, *, reader=capture, clock_ms=None):
        self.home = home
        self.store = ObservationStore(home)
        self.reader = reader
        self.clock = clock_ms or (lambda: time.time_ns() // 1_000_000)

    def run_once(self, budgets, *, keys=None):
        if set(budgets) - PROVIDERS.keys() or any(type(n) is not int or n < 0 for n in budgets.values()):
            raise ValueError("Use nonnegative whole capture budgets per provider.")
        with TickLock(self.home, "observation-capture") as acquired:
            if not acquired:
                raise BlockingIOError("A capture pass is in progress.")
            if keys is None:
                keys = [(row["provider"], row["market_id"]) for row in saved_markets(self.home)["items"]]
            heads = self.store.heads(keys)
            now = self.clock()

            def priority(key):
                last = heads.get(key, {})
                return last.get("next_due_ms", 0), last.get("expires_ms") or float("inf"), key

            attempts = dict.fromkeys(PROVIDERS, 0)
            backlog = dict.fromkeys(PROVIDERS, 0)
            captured = gaps = 0
            for key in sorted(keys, key=priority):
                provider, market = key
                due, _, _ = priority(key)
                if due > now:
                    continue
                if attempts[provider] >= budgets.get(provider, 0):
                    backlog[provider] += 1
                    continue
                attempts[provider] += 1
                previous = heads.get(key, {})
                gap = "missed_interval" if previous and now >= due + INTERVAL_MS else None
                try:
                    sample = self.reader(self.home, provider, market)
                    at, expires, digest = _terms(sample, key)
                    if at > self.clock() or at <= previous.get("observed_ms", -1):
                        raise ValueError("Non-monotonic or future observation.")
                except (ValueError, TypeError, KeyError, ArithmeticError, OSError, PredictionReadError):
                    sample, gap, at = None, "read_failed", self.clock()
                    digest, expires = previous.get("rules_digest"), previous.get("expires_ms")
                if self.store.append(
                    provider,
                    market,
                    sample=sample,
                    observed_ms=at,
                    rules_digest=digest,
                    next_due_ms=max(now, at) + INTERVAL_MS,
                    expires_ms=expires,
                    gap=gap,
                ):
                    captured += int(sample is not None)
                    gaps += int(gap is not None)
            return {"attempts": attempts, "captured": captured, "gaps": gaps, "backlog": backlog}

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
    heads = ObservationStore(home, read_only=True).heads(keys) if ObservationStore.exists(home) else {}
    return {"items": [{"provider": p, "market_id": m, "latest": heads.get((p, m))} for p, m in keys]}
