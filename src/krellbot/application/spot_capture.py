"""Budgeted snapshots of watched spot books, isolated from trading activity."""

import json
import re
import time
from pathlib import Path

from krellbot import paths
from krellbot.application.observation_store import ObservationStore
from krellbot.data import spot_books
from krellbot.run.lock import TickLock

INTERVAL_MS = 15_000
PROVIDERS = ("spot-kraken", "spot-coinbase")
LOCK = "spot-capture"


def _metadata(row):
    sample, gap = row["sample"], row["gap"]
    if type(row["sequence"]) is not int or type(row["observed_ms"]) is not int:
        raise ValueError
    source = None
    if sample is None:
        if gap not in ("invalid_book", "provider_unavailable", "source_regression"):
            raise ValueError
    else:
        if (
            gap not in (None, "missed_interval")
            or sample["status"] != "observed"
            or sample["venue"] != row["provider"][5:]
            or sample["pair"] != row["market_id"]
            or sample["observed_ms"] != row["observed_ms"]
        ):
            raise ValueError
        source = sample["source_sequence"]
        if source is not None and not re.fullmatch("[0-9]{1,20}", source):
            raise ValueError
    return {"sequence": row["sequence"], "observed_ms": row["observed_ms"], "gap": gap, "source_sequence": source}


class SpotCaptureService:
    def __init__(self, home: Path, *, reader=spot_books.observe, clock_ms=None):
        self.home = home
        self.path = home / "markets" / "spot-watch-v1.json"
        self.reader = reader
        self.clock = clock_ms or (lambda: time.time_ns() // 1_000_000)

    def _keys(self):
        try:
            rows = json.loads(self.path.read_bytes())
        except FileNotFoundError:
            return set()
        try:
            if not isinstance(rows, list) or len(rows) > 64:
                raise ValueError
            keys = set()
            for row in rows:
                if not isinstance(row, list) or len(row) != 2:
                    raise ValueError
                provider, pair = row
                if provider not in PROVIDERS or not spot_books.supported(provider[5:], pair):
                    raise ValueError
                keys.add((provider, pair))
            if len(rows) == len(keys):
                return keys
        except TypeError as exc:
            raise ValueError from exc
        raise ValueError

    def watch(self, venue, pair, enabled):
        if not spot_books.supported(venue, pair) or type(enabled) is not bool:
            raise ValueError
        with TickLock(self.home, LOCK) as acquired:
            if not acquired:
                raise BlockingIOError
            keys = self._keys()
            key = f"spot-{venue}", pair
            if enabled:
                keys.add(key)
            else:
                keys.discard(key)
            if len(keys) > 64:
                raise ValueError
            self.path.parent.mkdir(parents=True, exist_ok=True)
            paths.atomic_write(self.path, json.dumps(sorted(keys)).encode())

    def run_once(self, budgets: dict[str, int]) -> dict:
        if set(budgets) - set(PROVIDERS) or any(type(n) is not int or n < 0 for n in budgets.values()):
            raise ValueError
        with TickLock(self.home, LOCK) as acquired:
            if not acquired:
                raise BlockingIOError
            keys = self._keys()
            store = ObservationStore(self.home)
            heads = store.heads(keys)
            now = self.clock()
            attempts = dict.fromkeys(PROVIDERS, 0)
            backlog = dict.fromkeys(PROVIDERS, 0)
            captured = gaps = 0

            def priority(key):
                return heads.get(key, {}).get("next_due_ms", 0), key

            for key in sorted(keys, key=priority):
                provider, pair = key
                due, _ = priority(key)
                if now < due:
                    continue
                if attempts[provider] >= budgets.get(provider, 0):
                    backlog[provider] += 1
                    continue
                attempts[provider] += 1
                sample = self.reader(provider[5:], pair)
                at = sample["observed_ms"]
                gap = sample.get("gap")
                if gap:
                    sample = None
                elif sample["source_sequence"] is not None:
                    prior = store.history(provider, pair, limit=1, samples_only=True)
                    if prior and int(prior[0]["sample"]["source_sequence"]) > int(sample["source_sequence"]):
                        gap, sample = "source_regression", None
                if not gap and due and at >= due + INTERVAL_MS:
                    gap = "missed_interval"
                if store.append(
                    provider,
                    pair,
                    sample=sample,
                    observed_ms=at,
                    rules_digest=None,
                    next_due_ms=at + INTERVAL_MS,
                    expires_ms=None,
                    gap=gap,
                ):
                    captured += int(sample is not None)
                    gaps += int(gap is not None)
            return {"attempts": attempts, "backlog": backlog, "captured": captured, "gaps": gaps}

    def coverage(self):
        store = ObservationStore(self.home, read_only=True) if ObservationStore.exists(self.home) else None
        items = []
        for provider, pair in sorted(self._keys()):
            rows = store.history(provider, pair, limit=5) if store else []
            recent = [_metadata(row) for row in rows]
            items.append({"venue": provider[5:], "pair": pair, "recent": recent})
        return {"schema_version": "1", "items": items}
