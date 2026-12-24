"""Opt-in snapshots of watched spot books. Public reads only, outside both operational ledgers (ADR 0705)."""

import json
import os
import re
import threading
import time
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
# How far a sequence check looks back past gaps that hold no book: 1,000 rows, about four hours of reads.
LOOK_BACK = 1_000


class WatchlistUnreadable(ValueError):
    """This version cannot read the watch list file. It is left as it is."""


class WatchlistUnavailable(OSError):
    """The watch list path cannot be opened. It is left as it is.

    The cause may last, as with a folder in its place, or pass, as with too many open files.
    """


class WatchlistFull(ValueError):
    """The watch list already holds MAX_WATCHED pairs."""


class WatchlistBusy(BlockingIOError):
    """Another change to the watch list is being saved."""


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


def _regressed(store, key, source):
    """Whether a numbered book is older than the newest earlier book.

    The check looks back past gaps that hold no book, at most LOOK_BACK rows. If it meets a
    source_regression gap first, the exchange may have restarted its numbering, so the book is
    kept, and a sequence reset leaves one gap. So is a book with nothing to compare with, as
    when the earlier book is one this version cannot read.
    """
    if source is None:
        return False
    try:
        row = store.latest_sample_or_gap(*key, "source_regression", within=LOOK_BACK)
        known = row["sample"]["source_sequence"] if row is not None and row["sample"] is not None else None
    except (ValueError, KeyError, TypeError, RecursionError):
        return False
    return type(known) is str and bool(_SOURCE.fullmatch(known)) and int(known) > int(source)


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
        except OSError as exc:
            raise WatchlistUnavailable from exc
        except (ValueError, RecursionError) as exc:
            raise WatchlistUnreadable from exc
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
        except (TypeError, ValueError) as exc:
            raise WatchlistUnreadable from exc
        raise WatchlistUnreadable

    def watch(self, venue, pair, enabled):
        if not spot_books.supported(venue, pair) or type(enabled) is not bool:
            raise ValueError
        # Edits never wait for a capture pass. Passes read the file, which is replaced whole.
        with TickLock(self.home, "spot-watchlist") as acquired:
            if not acquired:
                raise WatchlistBusy
            keys = self._keys()
            key = f"spot-{venue}", pair
            if enabled:
                keys.add(key)
            else:
                keys.discard(key)
            if len(keys) > MAX_WATCHED:
                raise WatchlistFull
            self.path.parent.mkdir(parents=True, exist_ok=True)
            paths.atomic_write(self.path, json.dumps(sorted(keys)).encode())

    def start_new_list(self):
        """Set an unreadable watch list aside, in the same folder, and start an empty one.

        A readable list is left as it is. Recordings are never touched. A path that cannot be opened
        raises WatchlistUnavailable: the same fault can stop the move, so the page says what to do instead.
        """
        with TickLock(self.home, "spot-watchlist") as acquired:
            if not acquired:
                raise WatchlistBusy
            try:
                self._keys()
            except WatchlistUnreadable:
                os.replace(self.path, self.path.with_name(f"spot-watch-v1.unreadable-{self.clock()}.json"))

    def run_once(self, budgets: dict[str, int], *, ready=None) -> dict:
        """Read each exchange's due pairs, oldest due first, up to its budget.

        With ``ready``, each read first asks ``ready(provider)``. False ends that exchange's pass,
        and the pairs it did not read stay due.
        """
        if set(budgets) - set(PROVIDERS) or any(type(n) is not int or n < 0 for n in budgets.values()):
            raise ValueError
        if prediction_offline():
            # Offline mode promises no public reads at all.
            raise PredictionReadError(403, "prediction_offline", "Capture requires public provider data.")
        providers = [p for p in PROVIDERS if budgets.get(p, 0)]
        if not providers:
            return {**_report({}), "busy": []}
        keys = self._keys()
        # Opening the archive for writing also rolls back a write that was interrupted.
        store = ObservationStore(self.home)
        passes = {}

        def run(provider):
            try:
                passes[provider] = self._pass(store, provider, budgets[provider], keys, ready)
            except BaseException as exc:  # noqa: BLE001 - raised again on the calling thread
                passes[provider] = exc

        if len(providers) == 1:
            run(providers[0])
        else:
            # Each exchange reads on its own thread and holds only its own lock,
            # so a slow exchange holds up only its own pairs.
            threads = [
                threading.Thread(target=run, args=(p,), name=f"spot-capture-{p[5:]}", daemon=True) for p in providers
            ]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        for provider in providers:
            if isinstance(passes[provider], BaseException):
                raise passes[provider]
        return {**_report(passes), "busy": [p[5:] for p in providers if passes[p] is None]}

    def _pass(self, store, provider, budget, keys, ready=None):
        """One exchange's due pairs, oldest due first. None when another pass holds the exchange."""
        venue = provider[5:]
        done = {"attempts": 0, "backlog": 0, "captured": 0, "gaps": 0}
        with TickLock(self.home, f"spot-capture-{venue}") as acquired:
            if not acquired:
                return None
            keys = [key for key in keys if key[0] == provider]
            heads = store.heads(keys)
            now = self.clock()

            def due(key):
                at = heads.get(key, {}).get("next_due_ms", 0)
                # A due time more than one interval away comes from a clock that has since stepped back.
                return at if at <= now + INTERVAL_MS else now

            stopped = False
            for key in sorted(keys, key=lambda k: (due(k), k)):
                pair = key[1]
                previous = heads.get(key, {})
                if due(key) > now:
                    continue
                if stopped or done["attempts"] >= budget:
                    done["backlog"] += 1
                    continue
                if ready is not None and not ready(provider):
                    stopped = True  # This pair and the rest stay due.
                    done["backlog"] += 1
                    continue
                done["attempts"] += 1
                # A last observation stamped after now comes from such a clock too. It bounds nothing,
                # and the next row follows it in sequence.
                last = previous.get("observed_ms", -1)
                stepped_back = last > now
                try:
                    result = self.reader(venue, pair)
                    at = _reply_time(result, venue, pair)
                    if at > self.clock() or (at <= last and not stepped_back):
                        raise ValueError("Non-monotonic or future observation.")
                    if result["status"] == "observed" and _regressed(store, key, result["source_sequence"]):
                        result = {"status": "gap", "gap": "source_regression"}
                except Exception:  # noqa: BLE001 - any unusable reply is this pair's gap
                    # Only a storage failure, below and outside this handler, ends the pass.
                    result, at = {"status": "gap", "gap": "read_failed"}, self.clock()
                sample = result if result["status"] == "observed" else None
                gap = None if sample is not None else result["gap"]
                # As for watched events, lateness and the next due time are judged when the read lands.
                observed = max(now, at)
                planned = previous.get("next_due_ms", 0)
                if gap is None and previous and planned <= now + INTERVAL_MS and observed >= planned + INTERVAL_MS:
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
                    now_ms=now,
                ):
                    done["captured"] += int(sample is not None)
                    done["gaps"] += int(gap is not None)
        return done

    def coverage(self):
        keys = sorted(self._keys())
        # With nothing watched, the archive is not opened, so its state cannot refuse the list.
        store = ObservationStore(self.home, read_only=True) if keys and ObservationStore.exists(self.home) else None
        items = []
        for provider, pair in keys:
            try:
                recent = [_metadata(row) for row in store.history(provider, pair, limit=5)] if store else []
            except (ValueError, KeyError, TypeError, RecursionError):
                # Written by another version or damaged. The pair stays listed so it can be unwatched.
                recent = None
            items.append({"venue": provider[5:], "pair": pair, "recent": recent})
        return {"schema_version": "1", "items": items}


def _report(passes):
    """Totals over the exchanges' passes. A busy exchange is None and counts nothing."""
    done = [p for p in passes.values() if p is not None]
    return {
        "attempts": {p: passes[p]["attempts"] if passes.get(p) else 0 for p in PROVIDERS},
        "backlog": {p: passes[p]["backlog"] if passes.get(p) else 0 for p in PROVIDERS},
        "captured": sum(p["captured"] for p in done),
        "gaps": sum(p["gaps"] for p in done),
    }
