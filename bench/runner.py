"""Run the NS20 workload, serially, in independently started cold/warm pairs."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import subprocess
import sys
from pathlib import Path

from bench.evidence_output import publish
from bench.stages import partition

ROOT = Path(__file__).resolve().parents[1]
WORKLOAD = "ns20-100k-sma2-kraken-suiusd-10bps-v2"


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def capture(home, measurements):
    job_id = measurements.pop("job")

    server = json.loads((home / f"{job_id}.stages.json").read_text())
    measurements.update(partition(server, measurements.pop("browser_marks")))
    data = json.loads((home / "research-jobs" / f"{job_id}.json").read_text())["result"]
    fills = json.loads((home / "research-fills" / f"{job_id}.json").read_text())["fills"]
    ledger = (home / "ledger.jsonl").read_text().splitlines()
    if len(data["trace"]) != 100000 or not fills or len(ledger) != (1 if measurements["state"] == "cold" else 2):
        raise ValueError(f"unexpected benchmark evidence: {len(data['trace'])}, {len(fills)}, {len(ledger)}")
    return dict(
        measurements,
        ordered_event_sha256=digest(data["trace"]),
        receipt_sha256=digest(data["legacy_receipt"]),
        fills_sha256=digest(fills),
        final_ledger_sha256=digest(json.loads(ledger[-1])),
    )


if __name__ == "__main__" and sys.argv[1:2] == ["capture"]:
    print(json.dumps(capture(Path(sys.argv[2]), json.loads(sys.argv[3]))))
    sys.exit(0)


def summary(runs):
    from math import ceil
    from statistics import median

    matching_evidence(runs)
    for row in runs:
        for key in ("run_ms", "bottom_ms", "middle_ms", "detail_ms"):
            if type(row[key]) is not int or row[key] < 0:
                raise ValueError(f"Invalid {key}")
    n = len(runs) // 2
    if not n or [(row["pair"], row["state"]) for row in runs] != [
        (i, state) for i in range(n) for state in ("cold", "warm")
    ]:
        raise ValueError("Expected consecutive cold/warm pairs")
    result = {}
    for state in ("cold", "warm"):
        rows = [r for r in runs if r["state"] == state]
        result[state] = {
            "count": n,
            "median_ms": median(r["run_ms"] for r in rows),
            "median_bottom_ms": median(r["bottom_ms"] for r in rows),
            "median_middle_ms": median(r["middle_ms"] for r in rows),
            "p95_detail_ms": sorted(r["detail_ms"] for r in rows)[ceil(0.95 * n) - 1],
        }
    return result


def matching_evidence(runs):
    import re

    for field in ("ordered_event_sha256", "receipt_sha256", "fills_sha256", "final_ledger_sha256"):
        if (
            not runs
            or not isinstance(runs[0].get(field), str)
            or not re.fullmatch("[0-9a-f]{64}", runs[0][field])
            or any(r.get(field) != runs[0][field] for r in runs)
        ):
            raise ValueError(f"Missing or changed {field}")


def matching_navigation(runs):
    if any(r.get("selected_bar_ts") != "1880000000000" or r.get("detail_close") != "69.6489" for r in runs):
        raise ValueError("Missing or incorrect navigation identity")


def verify(candidate, baseline, *, smoke=False):
    for result in (candidate, baseline):
        if not result.get("machine") or digest(result["machine"]) != result["machine_sha256"]:
            raise ValueError("Invalid machine fingerprint")
    for key in ("workload", "machine_sha256"):
        if not baseline[key] or candidate[key] != baseline[key]:
            raise ValueError(f"Cannot compare different {key}")
    if candidate["workload"] == WORKLOAD:
        matching_navigation(candidate["runs"] + baseline["runs"])
    matching_evidence(candidate["runs"] + baseline["runs"])
    left, right = summary(candidate["runs"]), summary(baseline["runs"])
    for state, current in left.items():
        original = right[state]
        if smoke:
            if current["median_ms"] > original["median_ms"] * 1.2:
                raise ValueError(f"{state} regression exceeds 20%")
            continue
        if current["count"] != 30 or original["count"] != 30:
            raise ValueError("Both sides need exactly 30 pairs")
        if current["median_ms"] > original["median_ms"] * 0.75:
            raise ValueError(f"{state} improvement below 25%")
        if current["p95_detail_ms"] >= 250:
            raise ValueError(f"{state} detail p95 reached 250 ms")
        for key in ("median_bottom_ms", "median_middle_ms"):
            if current[key] > original[key]:
                raise ValueError(f"{state} {key} regression")


def fingerprint(first):
    def field(file):
        path = Path(file)
        return path.read_text().strip() if path.exists() else "unavailable"

    cpu = next(
        (s.split(":", 1)[1].strip() for s in field("/proc/cpuinfo").splitlines() if s.startswith("model name")),
        platform.processor(),
    )
    return {
        "arch": platform.machine(),
        "system": platform.system(),
        "release": platform.release(),
        "processor": cpu,
        "cpus": os.cpu_count(),
        "python": platform.python_version(),
        "node": first["node"],
        "chromium": first["browser"],
        "cpu_max": field("/sys/fs/cgroup/cpu.max"),
        "memory_max": field("/sys/fs/cgroup/memory.max"),
    }


def document(runs, revision):
    matching_evidence(runs)
    matching_navigation(runs)
    machine = fingerprint(runs[0])
    if any((r["node"], r["browser"]) != (machine["node"], machine["chromium"]) for r in runs):
        raise ValueError("runtime changed")
    return {
        "schema_version": 1,
        "workload": WORKLOAD,
        "revision": revision,
        "machine": machine,
        "machine_sha256": digest(machine),
        "summary": summary(runs),
        "runs": runs,
    }


def main():
    import argparse
    import tempfile

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--smoke", action="store_true", help="Run one pair rather than 30")
    parser.add_argument("--against", type=Path, help="Gate the result against another file from this same runner")
    args = parser.parse_args()
    if args.against and args.output.resolve() == args.against.resolve():
        parser.error("Preserve the reference file")
    if args.output.exists() or args.output.is_symlink():
        parser.error("Choose an unused result path")
    pairs = 1 if args.smoke else 30
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    with tempfile.TemporaryDirectory() as home:
        records = Path(home) / "runs.jsonl"
        frontend = ROOT / "frontend"
        subprocess.run(["npm.cmd" if os.name == "nt" else "npm", "run", "build"], cwd=frontend, check=True)
        subprocess.run(
            [
                "node",
                "node_modules/@playwright/test/cli.js",
                "test",
                "ns20-100k-rows",
                f"--repeat-each={pairs}",
                "--workers=1",
                "--max-failures=1",
                f"--output={home}/results",
            ],
            cwd=frontend,
            check=True,
            env={**os.environ, "KRELLBOT_BENCH_RESULTS": str(records)},
        )
        runs = [json.loads(line) for line in records.read_text().splitlines()]
        if len(runs) != pairs * 2:
            raise ValueError("Incomplete benchmark")
        result = document(runs, revision)
    publish(args.output, result, inline=args.smoke)
    print(json.dumps(result["summary"]))
    if args.against:
        verify(result, json.loads(args.against.read_text()), smoke=args.smoke)


if __name__ == "__main__":
    main()
