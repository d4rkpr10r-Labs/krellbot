"""Opt-in snapshots of watched spot books. Public reads only, outside both operational ledgers (ADR 0705)."""

import json
import re
import time
from contextlib import ExitStack
from pathlib import Path

from krellbot import paths
from krellbot.application.capture import INTERVAL_MS
from krellbot.application.markets import prediction_offline
from krellbot.application.observation_store import ObservationStore
from krellbot.data import spot_books
from krellbot.predictions.public_http import PredictionReadError
from krellbot.run.lock import TickLock

PROVIDERS = ("spot-kraken", "spot-coinbase")
MAX_WATCHED = 64
# A gap row with no book. The reader reports the first two; this service decides the others.
_BOOKLESS = ("invalid_book", "provider_unavailable", "read_failed", "source_regression")
_SOURCE = re.compile("[0-9]{1,20}")


def _metadata(row):
    sample, gap = row["sample"], row["gap"]
    if type(row["sequence"]) is not int or type(row["observed_ms"]) is not int:
        raise ValueError
    source = None
    if sample is None:
        if gap not in _BOOKLESS:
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
        if source is not None and not _SOURCE.fullmatch(source):
            raise ValueError
    return {"sequence": row["sequence"], "observed_ms": row["observed_ms"], "gap": gap, "source_sequence": source}


def _reply_time(result, venue, pair):
    """Return the time of a well-formed reply about this pair. Anything else raises."""
    if not isinstance(result, dict) or result.get("venue") != venue or result.get("pair") != pair:
        raise ValueError("The reply names another market.")
    at = result.get("observed_ms")
    if type(at) is not int:
        raise ValueError("The reply has no capture time.")
    if result.get("status") == "gap":
        if result.get("gap") not in ("invalid_book", "provider_unavailable"):
            raise ValueError("Unknown gap.")
    else:
        # Coinbase numbers its books. Kraken's REST book carries no sequence.
        source = result.get("source_sequence")
        sequenced = type(source) is str and bool(_SOURCE.fullmatch(source))
        if result.get("status") != "observed" or "gap" in result or sequenced != (venue == "coinbase"):
            raise ValueError("Unknown reply.")
        if venue == "kraken" and source is not None:
            raise ValueError("Unknown reply.")
    return at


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
            if not isinstance(rows, list) or len(rows) > MAX_WATCHED:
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
        # Edits never wait for a capture pass. Passes read the file, which is replaced whole.
        with TickLock(self.home, "spot-watchlist") as acquired:
            if not acquired:
                raise BlockingIOError
            keys = self._keys()
            key = f"spot-{venue}", pair
            if enabled:
                keys.add(key)
            else:
                keys.discard(key)
            if len(keys) > MAX_WATCHED:
                raise ValueError
            self.path.parent.mkdir(parents=True, exist_ok=True)
            paths.atomic_write(self.path, json.dumps(sorted(keys)).encode())

    def run_once(self, budgets: dict[str, int]) -> dict:
        if set(budgets) - set(PROVIDERS) or any(type(n) is not int or n < 0 for n in budgets.values()):
            raise ValueError
        if prediction_offline():
            # Offline mode promises no public reads at all.
            raise PredictionReadError(403, "prediction_offline", "Capture requires public provider data.")
        attempts = dict.fromkeys(PROVIDERS, 0)
        backlog = dict.fromkeys(PROVIDERS, 0)
        busy = []
        captured = gaps = 0
        with ExitStack() as held:
            # One pass per exchange at a time, so a slow exchange holds up only its own pairs.
            providers = set()
            for provider in PROVIDERS:
                if budgets.get(provider, 0):
                    if held.enter_context(TickLock(self.home, f"spot-capture-{provider[5:]}")):
                        providers.add(provider)
                    else:
                        busy.append(provider[5:])
            keys = {key for key in self._keys() if key[0] in providers}
            store = ObservationStore(self.home)
            heads = store.heads(keys)
            now = self.clock()

            def due(key):
                return heads.get(key, {}).get("next_due_ms", 0)

            for key in sorted(keys, key=lambda k: (due(k), k)):
                provider, pair = key
                venue = provider[5:]
                previous = heads.get(key, {})
                if due(key) > now:
                    continue
                if attempts[provider] >= budgets[provider]:
                    backlog[provider] += 1
                    continue
                attempts[provider] += 1
                try:
                    result = self.reader(venue, pair)
                    at = _reply_time(result, venue, pair)
                    if at > self.clock() or at <= previous.get("observed_ms", -1):
                        raise ValueError("Non-monotonic or future observation.")
                except Exception:  # noqa: BLE001 - any unusable reply is this pair's gap
                    # Only a storage failure, below and outside this handler, ends the pass.
                    result, at = {"status": "gap", "gap": "read_failed"}, self.clock()
                sample = result if result["status"] == "observed" else None
                gap = None if sample is not None else result["gap"]
                if sample is not None and sample["source_sequence"] is not None:
                    prior = store.history(provider, pair, limit=1, samples_only=True)
                    if prior and int(prior[0]["sample"]["source_sequence"]) > int(sample["source_sequence"]):
                        sample, gap = None, "source_regression"
                # As for watched events, lateness and the next due time are judged when the read lands.
                observed = max(now, at)
                if gap is None and previous and observed >= due(key) + INTERVAL_MS:
                    gap = "missed_interval"
                if store.append(
                    provider,
                    pair,
                    sample=sample,
                    observed_ms=at,
                    rules_digest=None,
                    next_due_ms=observed + INTERVAL_MS,
                    expires_ms=None,
                    gap=gap,
                ):
                    captured += int(sample is not None)
                    gaps += int(gap is not None)
        return {"attempts": attempts, "backlog": backlog, "busy": busy, "captured": captured, "gaps": gaps}

    def coverage(self):
        store = ObservationStore(self.home, read_only=True) if ObservationStore.exists(self.home) else None
        items = []
        for provider, pair in sorted(self._keys()):
            try:
                recent = [_metadata(row) for row in store.history(provider, pair, limit=5)] if store else []
            except (ValueError, KeyError, TypeError, RecursionError):
                # Written by another version or damaged. The pair stays listed so it can be unwatched.
                recent = None
            items.append({"venue": provider[5:], "pair": pair, "recent": recent})
        return {"schema_version": "1", "items": items}
