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
from krellbot.predictions.replay import _frame, replay
from krellbot.storage.read_only import read_sqlite_snapshot

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "bench" / "prediction-tapes"
NOW = 1796256000123
PROVIDERS = ("kalshi", "polymarket")
SPEC = "prediction-depth-and-rotation-v1"
TIMING = {"machine_sha256", "elapsed_ns"}
# The ledger and decision fields the claims rest on. A field added later leaves the digests alone.
ACCOUNT = ("owner", "funding", "cash", "reserved", "available", "fees", "realized_pnl")
POSITION = ("market", "leg", "status", "lifecycle", "quantity", "settled_quantity", "cost_basis", "fees")
POSITION += ("realized_pnl", "payout", "observed_ms")
# The replay's own event fields, then the fee terms and identity of the order.
ORDER = ("intent", "requested", "filled", "fee", "cash_change", "fee_model", "fee_schedule", "coid", "provenance")
FILL = ("price", "native_price", "quantity", "fee")
DECISION = ("request_id", "status", "reason", "pack_revision", "intent", "quantity", "limit_price")
DECISION += ("fee_model", "fee_schedule", "edge_per_contract", "estimated_cost")


def digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def pick(row, keys):
    return {key: row[key] for key in keys}


def ledger_facts(account):
    """Cash, fees, positions and fills of one strategy allocation."""
    return {
        **pick(account, ACCOUNT),
        "positions": [pick(p, POSITION) for p in account["positions"]],
        "external_positions": [pick(p, POSITION) for p in account["external_positions"]],
        "orders": [
            {**pick(o, ("market", "status", *ORDER)), "fills": [pick(f, FILL) for f in o["fills"]]}
            for o in account["orders"]
        ],
    }


def decision_facts(run_id, decision):
    """One stored paper decision and the order it placed."""
    return {"run_id": run_id, **pick(decision, DECISION), "order": pick(decision["order"], ORDER)}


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
        "final_ledger_sha256": digest(ledger_facts(result["account"])),
        "events": len(result["events"]),
        "filled": result["account"]["orders"][0]["filled"],
        "fees": result["account"]["fees"],
    }


class FixtureFeed:
    """Only in-memory reads. Each dispatch reserves one real RequestWindow slot."""

    def __init__(self):
        self.seed = tape("kalshi")
        self.now, self.reads, self.reservations = NOW, 0, 0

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


def no_wait(seconds):
    raise RuntimeError(f"The fixture loop would wait {seconds} s.")


class FixtureLoop(ObservationScheduler):
    def __init__(self, home, feed):
        super().__init__(home, providers={"kalshi": feed}, clock_ms=lambda: feed.now, sleep=no_wait)
        self.feed = feed
        window = feed.window = self.windows["kalshi"]
        window.transport = feed
        reserve = window._reserve

        def counted():
            reserve()
            # Count only a slot the window really persisted: its newest start is this read's time.
            try:
                stamps = json.loads(window.path.read_bytes())
            except FileNotFoundError:
                stamps = []
            if stamps and stamps[-1] == feed.now:
                feed.reservations += 1

        window._reserve = counted

    def _capture(self, home, provider, market):
        """The fixture's capture reads once. The real capture makes several reads."""
        if provider != "kalshi":
            raise ValueError("Unexpected provider")
        feed = self.feed
        frame = feed.window.get_json(market)
        frame["book"]["observed_at_ms"] -= 250
        return {**feed.seed, "market_id": market, "observations": [frame]}


def observe_loop(*, clock=perf_counter_ns):
    with tempfile.TemporaryDirectory() as isolated:
        home = Path(isolated)
        feed = FixtureFeed()
        runner = FixtureLoop(home, feed)
        contracts = [f"KXTEST-26DEC-T{n}" for n in range(10)]
        run_ids = [f"fixture-{n}" for n in range(10)]
        for run_id, market in zip(run_ids, contracts, strict=True):
            change_watchlist(home, {"action": "save", "provider": "kalshi", "market_id": market, "title": market})
            runner.runs.command(
                "arm", {**strategy("kalshi"), "run_id": run_id, "provider": "kalshi", "market_id": market}
            )
        ages = []
        snapshots = []
        passes = []
        feed.reads = feed.reservations = 0
        start = clock()
        for n in range(90):
            feed.now = NOW + 1000 * n
            reads, reservations = feed.reads, feed.reservations
            step = runner.step()
            if step.get("offline"):
                raise ValueError("Observation service disabled")
            # The scheduler names a failed check, listing or capture, or a paused provider, and carries on.
            if step["failed"] or step.get("paused") or "runs_error" in step or "capture_error" in step:
                raise ValueError("Failed observation pass")
            snapshots.append(step)
            passes.append(
                {
                    "runs": step["runs"],
                    "captured": step["capture"]["captured"],
                    "gaps": step["capture"]["gaps"],
                    "ages_ms": step["age"]["ages_ms"],
                    "unknown": step["age"]["unknown"],
                    "shortfall": step["age"]["shortfall"],
                    "reads": feed.reads - reads,
                    "reservations": feed.reservations - reservations,
                }
            )
            if n >= 9:
                ages.extend(step["age"]["ages_ms"])
        elapsed = clock() - start
        runs = sorted(runner.runs.status()["runs"], key=lambda r: r["run_id"])
        ledgers = [run["account"] for run in runs]
        decisions = read_sqlite_snapshot(
            runner.runs.path,
            lambda db: [
                [r[0], r[1] and json.loads(r[1])]
                for r in db.execute("SELECT run_id, decision FROM prediction_ticks ORDER BY rowid")
            ],
            missing=[],
        )
        # Every contract has a fresh capture, under 30 s old, in every snapshot after the first sweep.
        captured = len(ages) == 810 and all(
            s["age"]["watched"] == 10 and not s["age"]["unknown"] and s["age"]["shortfall"] == 0 for s in snapshots[9:]
        )
        # Each run has exactly one stored decision, and it filled. A holding is next due after four minutes.
        checked = sorted(run_id for run_id, _ in decisions) == run_ids and all(
            (d or {}).get("status") == "filled" for _, d in decisions
        )
        quantity = strategy("kalshi")["quantity"]
        filled = [r["run_id"] for r in runs] == run_ids and all(
            [order["filled"] for order in ledger["orders"]] == [quantity] for ledger in ledgers
        )
        if not (captured and checked and filled):
            raise ValueError("Incomplete rotation")
        return {
            "name": "rotation",
            "elapsed_ns": elapsed,
            "markets": len(contracts),
            "passes": len(snapshots),
            "request_count": feed.reads,
            "reservations": feed.reservations,
            "checks": len(decisions),
            "captures": sum(r["capture"]["captured"] for r in snapshots),
            "order_count": sum(len(account["orders"]) for account in ledgers),
            "age_count": len(ages),
            "age_p95_ms": sorted(ages)[math.ceil(0.95 * len(ages)) - 1],
            "shortfall": max(r["age"]["shortfall"] for r in snapshots[9:]),
            "gaps": sum(r["capture"]["gaps"] for r in snapshots),
            "workload_sha256": digest([SPEC, contracts, feed.seed, strategy("kalshi"), NOW, 90, 250]),
            "ordered_event_sha256": digest([passes, [decision_facts(r, d) for r, d in decisions]]),
            "final_ledger_sha256": digest([ledger_facts(account) for account in ledgers]),
        }


def facts(row):
    """A row without its timing: what the reference pins."""
    return {key: value for key, value in row.items() if key not in TIMING}


def validate(output):
    machine = digest(output["machine"])
    if output.get("format") != SPEC or not output["revision"] or not output["machine"]:
        raise ValueError("Missing workload identity")
    if [row.get("name") for row in output["runs"]] != [*PROVIDERS, "rotation"]:
        raise ValueError("Missing prediction workload")
    reference = json.loads((FIXTURES / "reference.json").read_bytes())
    for row in output["runs"]:
        name = row["name"]
        if row.get("machine_sha256") != machine or type(row.get("elapsed_ns")) is not int or row["elapsed_ns"] < 0:
            raise ValueError(f"Invalid timing or machine for {name}")
        for key in ("workload_sha256", "ordered_event_sha256", "final_ledger_sha256"):
            if not isinstance(row.get(key), str) or not re.fullmatch("[0-9a-f]{64}", row[key]):
                raise ValueError(f"Missing {key} for {name}")
        found, expected = facts(row), reference[name]
        changed = sorted(
            key
            for key in found.keys() | expected.keys()
            if key not in found or key not in expected or digest(found[key]) != digest(expected[key])
        )
        if changed:
            raise ValueError(f"Missing or changed {', '.join(changed)} for {name}")


def observe_all(*, clock=perf_counter_ns):
    return [observe_replay(p, clock=clock) for p in PROVIDERS] + [observe_loop(clock=clock)]


def document(revision, *, clock=perf_counter_ns, uncommitted=()):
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
    rows = observe_all(clock=clock)
    for row in rows:
        row["machine_sha256"] = digest(machine)
    result = {"format": SPEC, "revision": revision, "uncommitted": list(uncommitted), "machine": machine, "runs": rows}
    validate(result)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, nargs="?", help="an unused path for the measured report")
    parser.add_argument(
        "--facts", action="store_true", help="print the facts in the reference format, without comparing them"
    )
    args = parser.parse_args(argv)
    if args.facts:
        if args.output:
            parser.error("--facts prints to standard output and takes no output path")
        print(json.dumps({row["name"]: facts(row) for row in observe_all()}, indent=2))
        return
    if args.output is None:
        parser.error("name an unused output path")
    if args.output.exists():
        parser.error(f"{args.output} already exists")
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    # The measured source can differ from the revision. Name the changed paths that can affect it.
    status = subprocess.check_output(["git", "status", "--porcelain", "--", "src", "bench"], cwd=ROOT, text=True)
    result = document(revision, uncommitted=sorted(line[3:] for line in status.splitlines()))
    with args.output.open("x", encoding="utf-8") as stream:
        stream.write(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
