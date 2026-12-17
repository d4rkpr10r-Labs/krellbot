"""Measure synthetic depth replay and the ten-market paper and observation loop offline."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import re
import subprocess
import tempfile
from copy import deepcopy
from pathlib import Path
from time import perf_counter_ns

from krellbot.application.observation_scheduler import ObservationScheduler
from krellbot.application.watchlist import change_watchlist
from krellbot.domain.event_contract import PRODUCTION, EventContractId
from krellbot.predictions import tick_observations
from krellbot.predictions.replay import _frame, replay
from krellbot.storage.read_only import read_sqlite_snapshot

FIXTURES = Path(__file__).resolve().parent / "prediction-tapes"
NOW = 1796256000123
PROVIDERS = ("kalshi", "polymarket")
SPEC = "prediction-depth-and-rotation-v1"
SEPARATE = "prediction-rotation-separate-depth-v1"


def digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def strategy(provider):
    return {
        "source": "Synthetic fixture forecast",
        "capital": "100",
        "quantity": "5" if provider == "polymarket" else "2",
        "probability_yes": "0.9",
        "minimum_edge": "0.02",
        "as_of_ms": NOW - 1000,
        "expires_at_ms": NOW + 180000,
    }


def sample(seed, market, at):
    frame = deepcopy(seed["observations"][0])
    frame["captured_at_ms"] = frame["market"]["observed_at_ms"] = frame["book"]["observed_at_ms"] = at
    frame["market"]["id"]["market_ticker"] = market
    return frame


def tape(provider):
    return json.loads((FIXTURES / (provider + ".json")).read_bytes())


def replay_inputs(provider):
    seed = tape(provider)
    recording = {**seed, "observations": []}
    for index in range(100):
        frame = sample(seed, seed["market_id"], NOW + index * 1000)
        for side, start, stride in (
            ("yes_asks", 50, 1),
            ("yes_bids", 40, -1),
            ("no_asks", 60, 1),
            ("no_bids", 50, -1),
        ):
            frame["book"][side] = [
                {"price": f"0.{start + stride * n:02}", "quantity": str(10 + index % 4 + n)} for n in range(20)
            ]
        recording["observations"].append(frame)
    return recording, strategy(provider)


def observe_replay(provider, *, clock=perf_counter_ns):
    recording, config = replay_inputs(provider)
    start = clock()
    result = replay(recording, config)
    elapsed = clock() - start
    if len(result["events"]) != 100 or len(result["account"]["orders"]) != 1:
        raise ValueError("Missing replay or execution evidence")
    return {
        "name": provider,
        "elapsed_ns": elapsed,
        "workload_sha256": digest([SPEC, recording, config]),
        "ordered_event_sha256": digest(result["events"]),
        "final_ledger_sha256": digest(result["account"]),
        "events": len(result["events"]),
        "filled": result["account"]["orders"][0]["filled"],
        "fees": result["account"]["fees"],
    }


class FixtureFeed:
    """Only in-memory reads. Each dispatch reserves one real RequestWindow slot."""

    def __init__(self):
        self.seed = tape("kalshi")
        self.now, self.reads = NOW, 0

    def get_json(self, market):
        self.reads += 1
        self.now += 1
        return sample(self.seed, market, self.now)

    def get_paper_market(self, market):
        return self.read(market).get_paper_market(market)

    def get_paper_fees(self, market):
        return self.read(market).get_paper_fees(market)

    def get_book(self, market):
        return self.read(market).get_book(market)

    def read(self, market):
        return _frame(self.window.get_json(market), EventContractId("kalshi", PRODUCTION, market))


class CombinedFeed(FixtureFeed):
    """Each original logical dispatch already carries the full market and book frame."""

    def get_paper_market(self, market):
        self.latest = self.read(market)
        return self.latest.get_paper_market(market)

    def get_holding_book(self, market, observed_at):
        if self.latest.at_ms != observed_at:
            raise ValueError("market observation mismatch")
        return self.latest.get_recording_book(market)


class FixtureLoop(ObservationScheduler):
    def __init__(self, home, feed, *, combined):
        super().__init__(
            home,
            providers={"kalshi": feed},
            clock_ms=lambda: feed.now,
            comparison_storage=tick_observations.SIDECAR if combined else tick_observations.INLINE,
        )
        self.feed = feed
        feed.window = self.windows["kalshi"]
        feed.window.transport = feed

    def _capture(self, home, provider, market):
        if provider != "kalshi":
            raise ValueError("Unexpected provider")
        feed = self.feed
        frame = feed.window.get_json(market)
        frame["book"]["observed_at_ms"] -= 250
        return {**feed.seed, "market_id": market, "observations": [frame]}


def observe_loop(*, clock=perf_counter_ns):
    row, extras = rotation(clock, combined=True)
    supplement = json.loads((FIXTURES / "marks-reference.json").read_bytes())[SPEC]
    if digest(extras) != digest(supplement):
        raise ValueError("Changed comparison or holding-mark evidence")
    return row


def rotation(clock, *, combined):
    with tempfile.TemporaryDirectory() as isolated:
        home = Path(isolated)
        feed = CombinedFeed() if combined else FixtureFeed()
        runner = FixtureLoop(home, feed, combined=combined)
        contracts = [f"KXTEST-26DEC-T{n}" for n in range(10)]
        for n, market in enumerate(contracts):
            change_watchlist(home, {"action": "save", "provider": "kalshi", "market_id": market, "title": market})
            runner.runs.command(
                "arm", {**strategy("kalshi"), "run_id": f"fixture-{n}", "provider": "kalshi", "market_id": market}
            )
        ages = []
        snapshots = []
        feed.reads = 0
        start = clock()
        for n in range(90):
            feed.now = NOW + 1000 * n
            step = runner.step()
            if step.get("offline"):
                raise ValueError("Observation service disabled")
            snapshots.append(step)
            if n >= 9:
                ages.extend(step["age"]["ages_ms"])
        elapsed = clock() - start
        runs = sorted(runner.runs.status()["runs"], key=lambda r: r["run_id"])
        ledgers = [run["account"] for run in runs]
        decisions = read_sqlite_snapshot(
            runner.runs.path,
            lambda db: [json.loads(r[0]) for r in db.execute("SELECT decision FROM prediction_ticks ORDER BY rowid")],
            missing=[],
        )
        if len(ages) != 810 or len(runs) != 10 or len(decisions) != 20 or not all(decisions):
            raise ValueError("Incomplete rotation")

        def observations(db):
            rows = db.execute("SELECT run_id, request_id, decision FROM prediction_ticks ORDER BY rowid")
            return [tick_observations.read(db, run, rid, raw)["comparison"] for run, rid, raw in rows]

        evidence = read_sqlite_snapshot(runner.runs.path, observations, missing=[])
        marks = [json.loads(file.read_bytes()) for file in sorted((home / "run/observed-marks-v1").glob("*.json"))]
        if len(evidence) != 20 or len(marks) != 10 or any(mark["price"] is None for mark in marks):
            raise ValueError("Missing rotation evidence")
        extras = {
            "comparison_sha256": digest(evidence),
            "comparisons": len(evidence),
            "marks_sha256": digest(marks),
            "marks": len(marks),
        }
        spec = SPEC if combined else SEPARATE
        return {
            "name": "rotation",
            "elapsed_ns": elapsed,
            "markets": len(contracts),
            "passes": len(snapshots),
            "request_count": feed.reads,
            "captures": sum(r["capture"]["captured"] for r in snapshots),
            "order_count": sum(len(account["orders"]) for account in ledgers),
            "age_count": len(ages),
            "age_p95_ms": sorted(ages)[math.ceil(0.95 * len(ages)) - 1],
            "shortfall": max(r["age"]["shortfall"] for r in snapshots[9:]),
            "gaps": sum(r["capture"]["gaps"] for r in snapshots),
            "workload_sha256": digest([spec, contracts, feed.seed, strategy("kalshi"), NOW, 90, 250]),
            "ordered_event_sha256": digest([snapshots, decisions]),
            "final_ledger_sha256": digest(ledgers),
        }, extras


def validate(output):
    machine = digest(output["machine"])
    if output.get("format") != SPEC or not output["revision"] or not output["machine"]:
        raise ValueError("Missing workload identity")
    if [row.get("name") for row in output["runs"]] != [*PROVIDERS, "rotation"]:
        raise ValueError("Missing prediction workload")
    reference = json.loads((FIXTURES / "reference.json").read_bytes())
    for row in output["runs"]:
        if row.get("machine_sha256") != machine or type(row.get("elapsed_ns")) is not int or row["elapsed_ns"] < 0:
            raise ValueError("Invalid timing or machine")
        for key in ("workload_sha256", "ordered_event_sha256", "final_ledger_sha256"):
            if not isinstance(row.get(key), str) or not re.fullmatch("[0-9a-f]{64}", row[key]):
                raise ValueError("Missing " + key)
        facts = {k: v for k, v in row.items() if k not in {"machine_sha256", "elapsed_ns"}}
        if digest(facts) != digest(reference[row["name"]]):
            raise ValueError("Changed workload, event, ledger or coverage evidence")


def fingerprint():
    machine = {
        "system": platform.system(),
        "release": platform.release(),
        "arch": platform.machine(),
        "python": platform.python_version(),
        "cpus": os.cpu_count(),
    }
    cpu = Path("/proc/cpuinfo")
    machine["processor"] = (
        next(
            (s.partition(":")[2].strip() for s in cpu.read_text().splitlines() if s.startswith("model name")),
            platform.processor(),
        )
        if cpu.exists()
        else platform.processor()
    )
    for key in ("cpu.max", "memory.max"):
        path = Path("/sys/fs/cgroup") / key
        machine[key] = path.read_text().strip() if path.exists() else "unknown"
    return machine


def document(revision, *, clock=perf_counter_ns):
    machine = fingerprint()
    rows = [observe_replay(p, clock=clock) for p in PROVIDERS] + [observe_loop(clock=clock)]
    for row in rows:
        row["machine_sha256"] = digest(machine)
    result = {"format": SPEC, "revision": revision, "machine": machine, "runs": rows}
    validate(result)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    result = document(revision)
    with args.output.open("x", encoding="utf-8") as stream:
        stream.write(json.dumps(result, indent=2) + "\n")
