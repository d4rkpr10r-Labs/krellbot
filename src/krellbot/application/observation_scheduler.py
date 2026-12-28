"""Opt-in, foreground public observation service. Uses the existing paper command boundary."""

from __future__ import annotations

import argparse
import json
import logging
import re
import sqlite3
import threading
import time
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path

from krellbot import notifications, paths
from krellbot.application import global_loss, live_gate, observation_summary
from krellbot.application.capture import CaptureService, observation_age
from krellbot.application.markets import PROVIDERS, _provider, prediction_offline
from krellbot.application.prediction_runs import PredictionRuns, _RunBusy
from krellbot.application.spot_capture import PROVIDERS as SPOT_PROVIDERS
from krellbot.application.spot_capture import SpotCaptureService
from krellbot.data import spot_books
from krellbot.predictions.public_http import PredictionReadError, PublicPredictionTransport
from krellbot.predictions.replay import capture
from krellbot.run.lock import TickLock
from krellbot.storage.database import StoreError

# Requests that start in any rolling second, per provider. At 1, the slowest check (15 Kalshi
# requests) and capture (14) still end well inside the 60 s freshness limit (ADR 0404).
MIN_READS, MAX_READS, DEFAULT_READS = 1, 100, 10
WAIT_S = 2.0  # The longest one request waits for a slot. A working clock frees one within a second.
BUSY_S = 0.05  # The pause before trying a busy request lock again.
MINUTE_MS = 60_000
HOUR_MS = 3_600_000  # The platform scheduler's pace, for a run that can never buy again and holds nothing.
OBSERVE_MS = 240_000  # The usual pace for a run that cannot buy.
MAX_PAUSE_S = 64  # The longest pause after provider failures, even for a longer Retry-After.
MAX_SPOT = 10  # The most due spot books one pass reads per exchange (ADR 0705).
SPOT_GAP_S = 1  # The least time between two spot read starts on one exchange, whatever the budget.
PASS_CAPTURES = 1  # The due watches one pass captures on each venue, from the terminal or the Markets page.
# While another process holds the alert delivery record, the scheduler's delivery of its watchlist moves tries again
# this often, then leaves them to a later pass: that process may have read its alerts before the move was recorded.
DELIVERY_TRIES, DELIVERY_PAUSE_S = 5, 1.0
_ENDED = ("not_open", "past_close_time")
# Held for a terminal worker's whole run (ADR 0918). Only terminal workers take this one, so a worker that cannot is
# the second in this home. A page pass looks at the second one, and only while it holds its own lock.
TERMINAL_LOCK = "observation-terminal"
TERMINAL_ON_LOCK = "observation-terminal-on"
PAGE_PASS_LOCK = "observation-page-pass"
PAGE_PASS_WAIT = "A pass from the Markets page is running in this home. This worker's first pass starts when it ends."


class WorkerBusy(RuntimeError):
    """Another observation worker runs in this home: it holds the worker lock or the terminal worker lock."""


class TerminalWorkerActive(RuntimeError):
    """A terminal observation worker runs in this home, so a page pass has nothing to start."""


class PagePassBusy(RuntimeError):
    """Another pass from the Markets page runs in this home."""


def _free(home, name):
    """Whether no one holds this home lock now. Looking holds it for a moment."""
    with TickLock(home, name) as acquired:
        return bool(acquired)


def _spot_work(budgets):
    budgets = {} if budgets is None else budgets
    if set(budgets) - set(SPOT_PROVIDERS) or any(
        type(n) is not int or not 0 <= n <= MAX_SPOT for n in budgets.values()
    ):
        raise ValueError("Invalid spot work budget.")
    return budgets


def _provider_failure(exc):
    """A rate limit, a provider error or a transport failure. Not a missing market or a malformed reply."""
    if isinstance(exc, PredictionReadError):
        return exc.status == 429 or (exc.status >= 500 and exc.code != "prediction_bad_response")
    return isinstance(exc, OSError)


class RequestWindow:
    """Persist the reservation before dispatch. A crash or failed request still spends it."""

    def __init__(self, home, provider, transport, *, limit, clock_ms, sleep=time.sleep, pause_key=None):
        if provider not in PROVIDERS:
            raise ValueError("Unknown provider.")
        if type(limit) is not int or not MIN_READS <= limit <= MAX_READS:
            raise ValueError(f"Use {MIN_READS} to {MAX_READS} public requests per second for each provider.")
        if pause_key is not None and not re.fullmatch(r"[a-z]+(?:-[a-z]+)+", pause_key):
            raise ValueError("Unknown provider pause record.")
        self.path = Path(home) / "run" / f"observation-requests-{provider}.json"
        # Failures pause the reads that share a record. The worker's reads of every host of a provider share
        # the provider's record. A reader of another host passes its own key, so its successes and failures
        # never shorten or extend the worker's pause (ADR 0613).
        self.backoff = self.path.with_name(f"observation-backoff-{pause_key or provider}.json")
        self.home, self.provider, self.limit = home, provider, limit
        self.transport, self.clock, self.sleep = transport, clock_ms, sleep

    def _window(self, now):
        """Starts in the last second, oldest first. The caller holds the request lock."""
        try:
            with open(self.path, "rb") as f:
                times = json.loads(f.read(65_536))
            if not isinstance(times, list) or not all(type(t) is int and t >= 0 for t in times):
                raise ValueError("Unreadable provider request budget.")
        except FileNotFoundError:
            times = []
        except (OSError, ValueError, RecursionError):
            times = None
        if times is None:
            # An unreadable file counts as a full window for one second, then it is replaced.
            stamps = [now] * self.limit
        else:
            # After the clock steps back, a later start counts as now, so its slot frees within a second.
            stamps = sorted(min(t, now) for t in times if t > now - 1000)
            if all(t <= now for t in times):
                return stamps
        paths.atomic_write(self.path, json.dumps(stamps).encode())
        return stamps

    def _pause(self, now):
        """Provider failures in a row and the end of their pause."""
        try:
            with open(self.backoff, "rb") as f:
                count, until = json.loads(f.read(256))
            if type(count) is not int or type(until) is not int or count < 0 or until < 0:
                raise ValueError("Unreadable provider retry state.")
        except FileNotFoundError:
            return 0, 0
        except (OSError, ValueError, TypeError, RecursionError):
            count, until = 1, now + 1000  # An unreadable record pauses one second once it is replaced.
        else:
            if until <= now + MAX_PAUSE_S * 1000:
                return count, until
            until = now + MAX_PAUSE_S * 1000  # A deadline from before the clock stepped back.
        # A replacement that cannot be saved would pause again at every read, so it pauses nothing.
        return (count, until) if self._save_pause(count, until) else (0, 0)

    def _save_pause(self, count, until):
        """Whether the record was saved. A scanner can hold the file: a pause that cannot be written is skipped."""
        try:
            paths.atomic_write(self.backoff, json.dumps([count, until]).encode())
        except OSError:
            return False
        return True

    def paused(self):
        """Whether recent provider failures hold new requests now."""
        with TickLock(self.home, "observation-requests-" + self.provider) as locked:
            now = self.clock()
            return bool(locked) and self._pause(now)[1] > now

    def _reserve(self):
        """Wait for a free slot and the end of a short pause, without holding the lock. Refuse after WAIT_S."""
        waited = 0.0
        while True:
            delay, now, until = BUSY_S, 0, 0
            with TickLock(self.home, "observation-requests-" + self.provider) as locked:
                if locked:
                    now = self.clock()
                    stamps = self._window(now)
                    until = self._pause(now)[1]
                    if len(stamps) < self.limit and until <= now:
                        paths.atomic_write(self.path, json.dumps([*stamps, now]).encode())
                        return
                    free = stamps[-self.limit] + 1000 if len(stamps) >= self.limit else now
                    delay = (max(free, until) - now) / 1000
            if waited + delay > WAIT_S:
                if until > now:
                    raise PredictionReadError(429, "provider_backoff", "The provider is paused after failures.")
                raise PredictionReadError(
                    429, "local_read_budget", "No local provider request slot became free.", retry_after=1
                )
            self.sleep(delay)
            waited += delay

    def _read(self, method, url):
        self._reserve()  # A local refusal is not a provider failure.
        try:
            data = method(url)
        except (PredictionReadError, OSError) as exc:
            if _provider_failure(exc):
                # One worker per home sends these requests one at a time, and wallet refreshes run one at a time
                # with a record of their own, so this update needs no lock.
                now = self.clock()
                count, _ = self._pause(now)
                retry = exc.retry_after if isinstance(exc, PredictionReadError) else None
                # Double from one second to 2**6 = MAX_PAUSE_S per failure in a row, or wait out a longer Retry-After.
                delay = max(2 ** min(count, 6), min(retry or 0, MAX_PAUSE_S))
                self._save_pause(count + 1, now + int(delay * 1000))
            raise
        try:
            self.backoff.unlink(missing_ok=True)
        except OSError:
            pass  # Keep the reply. A record a scanner holds is removed after a later success.
        return data

    def get_json(self, url):
        return self._read(self.transport.get_json, url)

    def get_json_with_metadata(self, url):
        return self._read(self.transport.get_json_with_metadata, url)


class ObservationScheduler:
    """Service eligible runs, including paused/stopped holdings, then use remaining requests for research."""

    def __init__(self, home, *, limits=None, providers=None, clock_ms=None, sleep=time.sleep, transport=None):
        self.home = Path(home)
        self.clock = clock_ms or (lambda: time.time_ns() // 1_000_000)
        limits = limits if limits is not None else dict.fromkeys(PROVIDERS, DEFAULT_READS)
        if set(limits) != set(PROVIDERS):
            raise ValueError("Supply both provider request limits.")
        # A workstation built with a test transport passes it, so its passes read the fixtures, never a provider.
        self.windows = {
            p: RequestWindow(
                home,
                p,
                PublicPredictionTransport(p) if transport is None else transport,
                limit=limits[p],
                clock_ms=self.clock,
                sleep=sleep,
            )
            for p in PROVIDERS
        }
        clients = providers if providers is not None else {p: _provider(p, w) for p, w in self.windows.items()}
        self.runs = PredictionRuns(home, clients, clock_ms=self.clock, wait=sleep)
        self._raised = {}  # Run ID to the minute and error class of a check that raised. Never stored.
        # Spot books use their own exchanges, locks and series. Never a prediction request window.
        self.spot = SpotCaptureService(self.home, reader=self._read_spot_book, clock_ms=self.clock)
        self._spot_reports = {}  # The spot passes that ended since the last report, per exchange.
        self._spot_lock = threading.Lock()
        # Per exchange, kept in memory only. Each exchange's own thread alone reads and writes its entries.
        self._spot_failures = {}  # Failed reads in a row, and when the pause they set ends, in ms.
        self._spot_started = {}  # When the last read started, on the monotonic clock.
        self._delivery_lock = threading.Lock()
        # None while no delivery thread runs. False while one runs, True when it must then pass once more.
        self._delivery = None

    def _pace(self):
        """How often to check a run that cannot buy, and how long a held price stays fresh, in ms."""
        try:
            policy = global_loss._policy(self.home)
        except (OSError, ValueError):
            return MINUTE_MS, None
        age = policy["max_age_seconds"] * 1000
        if not policy["limits"]:
            return OBSERVE_MS, age
        # A loss limit needs fresh prices: check again a minute before the last one expires.
        return max(MINUTE_MS, min(OBSERVE_MS, age - MINUTE_MS)), age

    def _due(self, run, now, minute, pace, frozen):
        """Whether a stored run needs a check in this pass. A malformed run raises."""
        if type(run["last_check_ms"]) is not int or type(run["expires_at_ms"]) is not int:
            raise ValueError("Invalid stored run times.")
        decision = run["last_decision"] or {}
        if decision.get("request_id") == minute:
            return False
        account = run["account"]
        positions = account["positions"]
        held = any(Decimal(pos["quantity"]) or pos["status"] == "unresolved" for pos in positions)
        if run["state"] != "armed" and not held and not Decimal(account["reserved"]):
            return False
        if (
            run["state"] == "armed"
            and not frozen
            and not positions
            and now < run["expires_at_ms"]
            and decision.get("reason") not in _ENDED
        ):
            return True  # It can still buy.
        # Only an armed run gets here holding and reserving nothing. Once its position has settled or its
        # forecast has expired it can never buy again, so check it hourly to still see a later correction.
        settled = any(pos["status"] == "settled" for pos in positions)
        if not held and not Decimal(account["reserved"]) and (settled or now >= run["expires_at_ms"]):
            return now - run["last_check_ms"] >= HOUR_MS
        # It can only observe. A check of a position or of a market that is not open adds a ledger row.
        observe_ms, age = pace
        if now - run["last_check_ms"] >= observe_ms:
            return True
        # A held price that the last check could not refresh would expire before the next one. Retry now.
        for pos in positions if age else ():
            if pos["status"] == "open" and Decimal(pos["quantity"]):
                state, _, stamp = global_loss.read_mark(
                    self.home, run["provider"], run["market_id"], pos["leg"], now_ms=now, age=age // 1000
                )
                if state == "fresh" and stamp + age < run["last_check_ms"] + observe_ms:
                    return True
        return False

    def _check(self, budgets, report):
        now = self.clock()
        minute = f"scheduled-{now // MINUTE_MS}"
        # A run whose check raised waits for the next minute, so it cannot take every slot of its provider.
        self._raised = {run_id: seen for run_id, seen in self._raised.items() if seen[0] == minute}
        pace = self._pace()
        frozen = live_gate.freeze_state(self.home).engaged
        runs, failed = self.runs.status_each()
        report["failed"].update(failed)
        due = []
        for run in runs:
            if run["run_id"] in self._raised:  # Still reported, so the pass does not look healthy.
                report["failed"][run["run_id"]] = self._raised[run["run_id"]][1]
                continue
            try:
                if self._due(run, now, minute, pace, frozen):
                    due.append(run)
            except Exception as exc:  # noqa: BLE001 - one malformed run never stops the others
                report["failed"][run["run_id"]] = type(exc).__name__
        used = dict.fromkeys(PROVIDERS, 0)
        for run in sorted(due, key=lambda r: (r["last_check_ms"], r["expires_at_ms"], r["run_id"])):
            provider = run["provider"]
            # A paused provider's check would only record a refusal. It stays due for a later pass.
            if used[provider] >= budgets.get(provider, 0) or self.windows[provider].paused():
                continue
            try:
                self.runs.command("tick", {"run_id": run["run_id"], "request_id": minute})
            except _RunBusy:
                continue
            except Exception as exc:  # noqa: BLE001 - one run's failure never stops the others or captures
                report["failed"][run["run_id"]] = type(exc).__name__
                self._raised[run["run_id"]] = (minute, type(exc).__name__)
            else:
                report["runs"].append(run["run_id"])
            used[provider] += 1

    def _capture(self, home, provider, market):
        return capture(home, provider, market, transport=self.windows[provider])

    def _deliver_moves(self):
        """Send the watchlist moves a pass recorded on a thread of its own, so a chat host never holds up a pass.

        One thread at a time. A move recorded while it runs makes it pass once more, since the pass under way may
        have read the moves before that one. It is not a daemon: an exit waits for the sends under way, which the
        chat timeouts bound, and at most DELIVERY_TRIES pauses. A send recorded as started is never repeated.
        """
        with self._delivery_lock:
            if self._delivery is not None:
                self._delivery = True
                return
            self._delivery = False
        try:
            threading.Thread(target=self._deliver, name="watch-activity-alerts").start()
        except RuntimeError:
            with self._delivery_lock:
                self._delivery = None

    def _deliver(self):
        again = True
        try:
            while again:
                for _ in range(DELIVERY_TRIES):
                    if notifications.notify_watch_activity(self.home, now=self.clock() // 1000) is not None:
                        break
                    time.sleep(DELIVERY_PAUSE_S)
                with self._delivery_lock:
                    again = self._delivery
                    self._delivery = False if again else None
        except Exception as exc:  # noqa: BLE001 - delivery is advisory; the error's text can name a path or a market
            logging.getLogger(__name__).warning("watchlist move delivery failed: %s", type(exc).__name__)
            with self._delivery_lock:
                self._delivery = None

    def _read_spot_book(self, venue, pair):
        """Read one book, and count the exchange's failed reads in a row as a request window does."""
        provider = "spot-" + venue
        limited = []
        row = spot_books.observe(venue, pair, refused=limited.append)
        if row.get("gap") != "provider_unavailable":
            self._spot_failures.pop(provider, None)  # The exchange answered.
            return row
        count, _ = self._spot_failures.get(provider, (0, 0))
        retry = limited[-1].retry_after if limited else None
        # Double from one second to 2**6 = MAX_PAUSE_S per failure in a row, or wait out a longer Retry-After.
        delay = max(2 ** min(count, 6), min(retry or 0, MAX_PAUSE_S))
        self._spot_failures[provider] = (count + 1, self.clock() + int(delay * 1000))
        return row

    def _spot_paused_ms(self, provider):
        """How much longer failed reads pause this exchange, in ms. 0 when they do not."""
        _, until = self._spot_failures.get(provider, (0, 0))
        # Never longer than MAX_PAUSE_S, even for a pause set before the clock stepped back.
        return max(0, min(until - self.clock(), MAX_PAUSE_S * 1000))

    def _spot_ready(self, provider, stop):
        """Whether the next read on this exchange may start, at least SPOT_GAP_S after the last one.

        False once ``stop`` is set or while failed reads pause the exchange.
        """
        while not stop.is_set() and not self._spot_paused_ms(provider):
            last = self._spot_started.get(provider)
            wait = 0 if last is None else last + SPOT_GAP_S - time.monotonic()
            if wait <= 0:
                self._spot_started[provider] = time.monotonic()
                return True
            stop.wait(wait)
        return False

    def _spot_pass(self, provider, budget, stop):
        """One spot pass for one exchange. Its failure is reported and never reaches other work."""
        paused = self._spot_paused_ms(provider)
        if paused:
            return {"paused_ms": paused}
        try:
            return self.spot.run_once({provider: budget}, ready=lambda p: self._spot_ready(p, stop))
        except PredictionReadError as exc:
            return {"error": exc.code}
        except Exception as exc:  # noqa: BLE001 - a spot failure never stops prediction work or the other exchange
            return {"error": type(exc).__name__}

    def _spot_loop(self, provider, budget, stop):
        while not stop.is_set():
            result = self._spot_pass(provider, budget, stop)
            with self._spot_lock:
                self._spot_reports.setdefault(provider, []).append(result)
            stop.wait(1)

    def step(self, *, check_budgets=None, capture_budgets=None, spot_budgets=None):
        checks = dict.fromkeys(PROVIDERS, 2) if check_budgets is None else check_budgets
        captures = dict.fromkeys(PROVIDERS, PASS_CAPTURES) if capture_budgets is None else capture_budgets
        for limits in (checks, captures):
            if set(limits) - PROVIDERS.keys() or any(type(n) is not int or n < 0 for n in limits.values()):
                raise ValueError("Invalid provider work budget.")
        spots = {p: n for p, n in _spot_work(spot_budgets).items() if n}
        if prediction_offline():
            return {"runs": [], "offline": True}
        with TickLock(self.home, "observation-worker") as locked:
            if not locked:
                raise WorkerBusy("Another observation worker is running in this home.")
            report = {"runs": [], "failed": {}}
            try:
                self._check(checks, report)
            except Exception as exc:  # noqa: BLE001 - runs that cannot be listed never stop captures
                report["runs_error"] = type(exc).__name__
            service = None
            try:
                # A paused provider's captures would only record gaps. The other provider still captures.
                paused = report["paused"] = [p for p in PROVIDERS if self.windows[p].paused()]
                service = CaptureService(self.home, reader=self._capture, clock_ms=self.clock)
                report["capture"] = service.run_once({p: 0 if p in paused else n for p, n in captures.items()})
                report["age"] = observation_age(self.home, service.store, self.clock())
            except Exception as exc:  # noqa: BLE001 - the checks above stay reported
                report["capture_error"] = type(exc).__name__
            if service is not None and service.activity:
                self._deliver_moves()  # After the capture lock is released.
            if spots:
                # After the prediction work of this pass. Each exchange reads on its own thread.
                done = report["spot"] = {}
                stop = threading.Event()

                def once(provider, budget):
                    done[provider] = [self._spot_pass(provider, budget, stop)]

                threads = [
                    threading.Thread(target=once, args=(p, n), name="observation-spot-" + p[5:], daemon=True)
                    for p, n in spots.items()
                ]
                try:
                    for thread in threads:
                        thread.start()
                    for thread in threads:
                        while thread.is_alive():
                            thread.join(0.1)  # Short waits, so an interrupt is handled at once.
                finally:
                    # After an interrupt no read starts. One under way may end, and exit need not wait for it.
                    stop.set()
            return report

    @contextmanager
    def terminal(self, emit=None):
        """Hold this home's terminal worker locks for a whole run. A second terminal worker raises WorkerBusy.

        A page pass looks at the second lock only while it holds its own, and this worker looks at that one only once
        it holds the second, so one of them always sees the other (ADR 0918). A page pass that began first ends before
        this worker's first pass, none starts while it runs, and none makes it exit. A crash frees both locks.
        While it waits for a page pass, it says so once through emit.
        """
        only, on = TickLock(self.home, TERMINAL_LOCK), TickLock(self.home, TERMINAL_ON_LOCK)
        if not only.acquire():
            raise WorkerBusy("Another observation worker is running in this home.")
        try:
            while not on.acquire():
                time.sleep(BUSY_S)  # A page pass looking at it, for a moment only.
            looks = 0
            while not _free(self.home, PAGE_PASS_LOCK):
                # A page pass that began before this worker. It ends on its own. A page that is refused holds the
                # lock for a moment only, so a wait is reported at the second look in a row.
                looks += 1
                if looks == 2 and emit:
                    emit({"waiting": "observation_page_pass", "message": PAGE_PASS_WAIT})
                time.sleep(BUSY_S)
            yield
        finally:
            on.release()
            only.release()

    def page_pass(self):
        """One pass for the Markets page: the due watches a pass of this worker captures, and nothing else.

        It checks no paper run, reads no spot book and works out no observation age. It raises TerminalWorkerActive
        while a terminal worker runs in this home, PagePassBusy while another page pass runs, and BlockingIOError
        while another capture holds the capture lock. It never takes the worker lock, so it never stops a worker.
        """
        with TickLock(self.home, PAGE_PASS_LOCK) as mine:
            if not _free(self.home, TERMINAL_ON_LOCK):
                raise TerminalWorkerActive("The terminal observation worker is running in this home.")
            if not mine:
                raise PagePassBusy("Another page pass is running in this home.")
            # As in step, with its default capture budget: a paused provider is asked nothing.
            paused = [p for p in PROVIDERS if self.windows[p].paused()]
            service = CaptureService(self.home, reader=self._capture, clock_ms=self.clock)
            report = service.run_once({p: 0 if p in paused else PASS_CAPTURES for p in PROVIDERS})
            return {**report, "paused": paused}

    def summary(self, report, *, source, once=False, spot_budget=0):
        """The record of this pass for Operations, with this worker's request limits, or None (ADR 0627)."""
        return observation_summary.record(
            report,
            source=source,
            at_ms=self.clock(),
            limits={p: window.limit for p, window in self.windows.items()},
            budget=dict.fromkeys(PROVIDERS, PASS_CAPTURES),
            once=once,
            spot_budget=spot_budget,
        )

    def serve(self, *, wait, emit=None, spot_budgets=None, **options):
        """Run passes one second apart until wait() returns True, holding the terminal worker locks throughout.

        Another active worker raises WorkerBusy.

        Spot passes never run inside a prediction pass. Each exchange has its own thread, started after
        a pass that held this home's worker lock. Its passes are one second apart and its reads start
        at least SPOT_GAP_S apart, so a slow exchange holds up only its own pairs. A report lists each
        spot pass that ended since the one before.
        """
        spots = {p: n for p, n in _spot_work(spot_budgets).items() if n}
        stop = threading.Event()
        started = False
        with self.terminal(emit):
            try:
                while True:
                    try:
                        report = self.step(**options)
                    except (StoreError, sqlite3.Error, ValueError, OSError, PredictionReadError) as exc:
                        report = {"error": "observation_pass_unavailable", "error_class": type(exc).__name__}
                    else:
                        if not started and not report.get("offline"):
                            # Only after a pass that held this home's worker lock. Offline reads nothing.
                            started = True
                            for provider, budget in spots.items():
                                threading.Thread(
                                    target=self._spot_loop,
                                    args=(provider, budget, stop),
                                    name="observation-spot-" + provider[5:],
                                    daemon=True,
                                ).start()
                    with self._spot_lock:
                        if self._spot_reports:
                            report["spot"], self._spot_reports = self._spot_reports, {}
                    if emit:
                        emit(report)
                    if wait(1):
                        return
            finally:
                stop.set()


def _reads(text):
    if not re.fullmatch(r"[0-9]{1,3}", text) or not MIN_READS <= int(text) <= MAX_READS:
        raise argparse.ArgumentTypeError(f"use a whole number from {MIN_READS} to {MAX_READS}")
    return int(text)


def _spot_budget(text):
    if not re.fullmatch(r"[0-9]{1,2}", text) or int(text) > MAX_SPOT:
        raise argparse.ArgumentTypeError(f"use a whole number from 0 to {MAX_SPOT}")
    return int(text)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Watch public books and check existing paper runs. No live orders.")
    parser.add_argument("--once", action="store_true", help="run a single bounded pass")
    for p in PROVIDERS:
        parser.add_argument(
            "--" + p + "-reads",
            type=_reads,
            default=DEFAULT_READS,
            metavar="N",
            help=f"most public requests to start in any rolling second, {MIN_READS} to {MAX_READS}",
        )
    parser.add_argument(
        "--spot-budget",
        type=_spot_budget,
        default=0,
        metavar="N",
        help=f"also record up to N due spot books per exchange each pass, 0 to {MAX_SPOT}; 0 reads none. "
        "Reads on one exchange start at least a second apart and pause after failures",
    )
    args = parser.parse_args(argv)
    worker = ObservationScheduler(paths.home(), limits={p: getattr(args, p + "_reads") for p in PROVIDERS})
    spot_budgets = dict.fromkeys(SPOT_PROVIDERS, args.spot_budget) if args.spot_budget else None

    # Operations reads the last pass from a small record (ADR 0627). Only a pass's report, with "runs", writes it,
    # once printed and before the next pass: one small write, dropped if it fails or meets another write. A refused
    # start, an error or a wait writes nothing.
    def emit(result):
        row = None
        if "runs" in result:
            row = worker.summary(result, source="terminal", once=args.once, spot_budget=args.spot_budget)
        print(json.dumps(result, sort_keys=True), flush=True)
        if row is not None:
            observation_summary.publish(worker.home, row)

    try:
        if args.once:
            with worker.terminal(emit):
                emit(worker.step(spot_budgets=spot_budgets))
        else:
            worker.serve(wait=threading.Event().wait, emit=emit, spot_budgets=spot_budgets)
    except KeyboardInterrupt:
        return 0
    except WorkerBusy as exc:
        emit({"error": "observation_worker_active", "message": str(exc)})
        return 1
    except (StoreError, sqlite3.Error, ValueError, OSError, PredictionReadError) as exc:
        emit({"error": "observation_pass_unavailable", "error_class": type(exc).__name__})
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
