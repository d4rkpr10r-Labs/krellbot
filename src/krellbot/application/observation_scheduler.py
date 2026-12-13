"""Opt-in, foreground public observation service. Uses the existing paper command boundary."""

from __future__ import annotations

import argparse
import json
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from copy import copy
from decimal import Decimal
from pathlib import Path

from krellbot import paths
from krellbot.application.capture import CaptureService, observation_age
from krellbot.application.markets import PROVIDERS, _provider, prediction_offline
from krellbot.application.observation_measurements import MeasuredBooks
from krellbot.application.prediction_runs import PredictionRuns, _RunBusy
from krellbot.application.spot_capture import PROVIDERS as SPOT_PROVIDERS
from krellbot.application.spot_capture import SpotCaptureService
from krellbot.data import spot_books
from krellbot.data.stream_snapshots import StreamBooks
from krellbot.data.stream_worker import SocketSnapshots
from krellbot.predictions import tick_observations
from krellbot.predictions.public_http import PredictionReadError, PublicPredictionTransport
from krellbot.predictions.replay import capture
from krellbot.run.lock import TickLock
from krellbot.storage.database import StoreError


class RequestWindow:
    """Persist the reservation before dispatch. A crash or failed request still spends it."""

    def __init__(self, home, provider, transport, *, limit, clock_ms):
        if provider not in PROVIDERS or type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("Invalid provider or read budget.")
        self.path = Path(home) / "run" / f"observation-requests-{provider}.json"
        self.backoff = self.path.with_name(f"observation-backoff-{provider}.json")
        self.home, self.provider, self.limit = home, provider, limit
        self.transport, self.clock = transport, clock_ms

    def _recent(self, now):
        try:
            times = json.loads(self.path.read_bytes())
        except FileNotFoundError:
            return []
        if not isinstance(times, list) or not all(type(t) is int and t >= 0 for t in times):
            raise ValueError("Unreadable provider request budget.")
        return [t for t in times if t > now - 1000]

    def _pause(self):
        try:
            data = json.loads(self.backoff.read_bytes())
        except FileNotFoundError:
            return 0, 0
        if not isinstance(data, list) or len(data) != 2 or not all(type(t) is int and t >= 0 for t in data):
            raise ValueError("Unreadable provider retry state.")
        return data

    def remaining(self):
        now = self.clock()
        if self._pause()[1] > now:
            return 0
        return max(0, self.limit - len(self._recent(now)))

    def _reserve(self):
        with TickLock(self.home, "observation-requests-" + self.provider) as locked:
            now = self.clock()
            stamps = self._recent(now)
            if self._pause()[1] > now:
                raise PredictionReadError(429, "provider_backoff", "Provider retry budget is on hold.")
            if not locked or len(stamps) >= self.limit:
                raise PredictionReadError(
                    429, "local_read_budget", "Local provider read budget exhausted.", retry_after=1
                )
            paths.atomic_write(self.path, json.dumps([*stamps, now]).encode())

    def _read(self, method, url):
        self._reserve()
        try:
            data = method(url)
        except (PredictionReadError, OSError) as exc:
            count, _ = self._pause()
            retry = exc.retry_after if isinstance(exc, PredictionReadError) else None
            delay = max(2 ** min(count, 6), retry or 0)
            paths.atomic_write(self.backoff, json.dumps([count + 1, self.clock() + delay * 1000]).encode())
            raise
        self.backoff.unlink(missing_ok=True)
        return data

    def get_json(self, url):
        return self._read(self.transport.get_json, url)

    def get_json_with_metadata(self, url):
        return self._read(self.transport.get_json_with_metadata, url)


class ObservationScheduler:
    """Service eligible runs, including paused/stopped holdings, then use remaining requests for research."""

    def __init__(
        self,
        home,
        *,
        limits=None,
        providers=None,
        clock_ms=None,
        spot=None,
        book_mode="rest",
        measure_books=False,
        comparison_storage=tick_observations.INLINE,
    ):
        self.home = Path(home)
        self.clock = clock_ms or (lambda: time.time_ns() // 1_000_000)
        self.spot = spot
        limits = limits if limits is not None else dict.fromkeys(PROVIDERS, 10)
        if set(limits) != set(PROVIDERS):
            raise ValueError("Supply both provider request limits.")
        self.windows = {
            p: RequestWindow(home, p, PublicPredictionTransport(p), limit=limits[p], clock_ms=self.clock)
            for p in PROVIDERS
        }
        clients = providers if providers is not None else {p: _provider(p, w) for p, w in self.windows.items()}
        self.runs = PredictionRuns(home, clients, clock_ms=self.clock, comparison_storage=comparison_storage)

        def reserve(provider):
            if provider in self.windows:
                self.windows[provider]._reserve()

        self.streams = StreamBooks(
            SocketSnapshots(clock_ms=self.clock, reserve=reserve),
            clock_ms=self.clock,
            mode="stream" if measure_books else book_mode,
        )
        if measure_books:
            injected = (
                providers is not None
                or clock_ms is not None
                or self.spot is not None
                and (not isinstance(self.spot, SpotCaptureService) or self.spot.reader is not spot_books.observe)
            )
            self.streams = MeasuredBooks(self.home, book_mode, self.streams, fixture=injected)
        if isinstance(self.spot, SpotCaptureService) and (measure_books or book_mode == "stream"):
            self.spot = copy(self.spot)
            rest = self.spot.reader
            self.spot.reader = lambda venue, pair: self.streams.read(venue, pair, lambda: rest(venue, pair))

    def _check(self, budgets):
        used = dict.fromkeys(PROVIDERS, 0)
        visited = []
        request_id = f"scheduled-{self.clock() // 60000}"
        runs = self.runs.status()["runs"]
        for run in sorted(runs, key=lambda r: (r["last_check_ms"], r["expires_at_ms"], r["run_id"])):
            provider = run["provider"]
            if used[provider] >= budgets.get(provider, 0) or not self.windows[provider].remaining():
                continue
            if (run["last_decision"] or {}).get("request_id") == request_id:
                continue
            account = run["account"]
            held = any(Decimal(pos["quantity"]) or pos["status"] == "unresolved" for pos in account["positions"])
            if run["state"] != "armed" and not held and not Decimal(account["reserved"]):
                continue
            try:
                self.runs.command("tick", {"run_id": run["run_id"], "request_id": request_id})
            except _RunBusy:
                continue
            used[provider] += 1
            visited.append(run["run_id"])
        return visited

    def _capture(self, home, provider, market):
        if self.streams.mode == "stream" or isinstance(self.streams, MeasuredBooks):
            return capture(home, provider, market, transport=self.windows[provider], streams=self.streams)
        return capture(home, provider, market, transport=self.windows[provider])

    def step(self, *, check_budgets=None, capture_budgets=None, spot_budgets=None):
        checks = dict.fromkeys(PROVIDERS, 2) if check_budgets is None else check_budgets
        captures = dict.fromkeys(PROVIDERS, 1) if capture_budgets is None else capture_budgets
        for limits in (checks, captures):
            if set(limits) - PROVIDERS.keys() or any(type(n) is not int or n < 0 for n in limits.values()):
                raise ValueError("Invalid provider work budget.")
        if prediction_offline():
            return {"runs": [], "offline": True}
        with TickLock(self.home, "observation-worker") as locked:
            if not locked:
                raise BlockingIOError("An observation worker is already active.")
            report = {"runs": self._check(checks)}
            available = {p: min(n, self.windows[p].remaining()) for p, n in captures.items()}
            service = CaptureService(self.home, reader=self._capture, clock_ms=self.clock)
            report["capture"] = service.run_once(available)
            report["age"] = observation_age(self.home, service.store, self.clock())
            if self.spot is not None and spot_budgets:
                report["spot"] = self.spot.run_once(spot_budgets)
            if self.streams.mode != "rest":
                report["transport"] = self.streams.counts.copy()
            return report

    def serve(self, *, wait, emit=None, **options):
        while True:
            try:
                report = self.step(**options)
            except (StoreError, sqlite3.Error, ValueError, OSError, PredictionReadError):
                report = {"error": "observation_pass_unavailable"}
            if emit:
                emit(report)
            if wait(1):
                return


def main(argv=None):
    parser = argparse.ArgumentParser(description="Watch public books and check existing paper runs. No live orders.")
    parser.add_argument("--once", action="store_true", help="run a single bounded pass")
    parser.add_argument(
        "--spot-budget",
        type=int,
        choices=range(11),
        default=0,
        metavar="0..10",
        help="also record this many due spot books per exchange per pass (0 disables spot reads)",
    )
    for p in PROVIDERS:
        parser.add_argument(
            "--" + p + "-reads",
            type=int,
            default=10,
            choices=range(1, 101),
            metavar="1..100",
            help="maximum public requests each rolling second",
        )
    parser.add_argument(
        "--book-mode",
        choices=("rest", "stream", "compare", "auto"),
        default="rest",
        help="compare probes both transports, auto uses measured pairs, rest is the default",
    )
    args = parser.parse_args(argv)
    home = paths.home()
    worker = ObservationScheduler(
        home,
        limits={p: getattr(args, p + "_reads") for p in PROVIDERS},
        book_mode=args.book_mode,
        measure_books=True,
        spot=SpotCaptureService(home) if args.spot_budget else None,
    )
    spot_budgets = dict.fromkeys(SPOT_PROVIDERS, args.spot_budget) if args.spot_budget else None

    from krellbot import notifications
    from krellbot.application import alerts, observation_status, watch_activity

    def deliver():
        now = int(time.time())
        if notifications.delivery_enabled(home):
            notifications.maybe_notify(home, alerts.collect(home, now=now), now=now, kinds={watch_activity.KIND})

    pending = None
    sender = ThreadPoolExecutor(max_workers=1)

    def emit(result):
        nonlocal pending
        observation_status.publish(
            home,
            result,
            once=args.once,
            limits={p: getattr(args, p + "_reads") for p in PROVIDERS},
            spot_budget=args.spot_budget,
        )
        if "capture" in result and (pending is None or pending.done()):
            pending = sender.submit(deliver)
        print(json.dumps(result, sort_keys=True), flush=True)

    try:
        if args.once:
            emit(worker.step(spot_budgets=spot_budgets))
        else:
            worker.serve(wait=threading.Event().wait, emit=emit, spot_budgets=spot_budgets)
    except KeyboardInterrupt:
        return 0
    except (StoreError, sqlite3.Error, ValueError, OSError, PredictionReadError):
        emit({"error": "observation_pass_unavailable"})
        return 1
    finally:
        sender.shutdown(wait=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
