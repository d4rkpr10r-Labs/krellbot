"""Repeat exact detail navigation on a warm 100k result. No resubmission between clicks."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from math import ceil
from pathlib import Path

from bench.runner import ROOT, WORKLOAD, digest, matching_evidence, matching_navigation, summary

HISTORY = "ns20-warm-100k-navigation-v1"
INDICES = range(1_000, 100_000, 3_300)
EVIDENCE = ("ordered_event_sha256", "final_ledger_sha256", "receipt_sha256", "fills_sha256")


def report(source, records):
    if source.get("workload") != WORKLOAD or digest(source["machine"]) != source["machine_sha256"]:
        raise ValueError("Wrong source workload or machine")
    control = json.loads((ROOT / "bench/smoke.json").read_bytes())
    pair = source["runs"]
    if len(pair) != 2 or summary(pair) != source["summary"]:
        raise ValueError("A complete cold and warm pair is required")
    matching_navigation(pair)
    matching_evidence(pair + control["runs"])
    runs = []
    for row, index in zip(records, INDICES, strict=True):
        if (
            type(row.get("index")) is not int
            or row["index"] != index
            or row.get("bar_ts") != str(1_700_000_000_000 + 3_600_000 * index)
            or not row.get("close")
            or row["close"] != row.get("expected")
            or type(row.get("mounted")) is not int
            or not 0 < row["mounted"] < 500
            or type(row.get("detail_ms")) is not int
            or row["detail_ms"] < 0
        ):
            raise ValueError("Wrong or incomplete detail at index " + str(index))
        runs.append({**row, **{k: pair[1][k] for k in EVIDENCE}, "machine_sha256": source["machine_sha256"]})
    # Ordered, trimmed closes from the NS20 seed. Two matching report fields
    # cannot substitute for the independently pinned prices.
    if digest([r["expected"] for r in runs]) != "efbfc9623f9067ea87ae2dc0738b3cdc55614b5f6bc55f289a1e7ea45a71a166":
        raise ValueError("Selected closes differ from the original CSV")
    return {
        "workload": HISTORY,
        "source_workload": WORKLOAD,
        "revision": source["revision"],
        "machine": source["machine"],
        "machine_sha256": source["machine_sha256"],
        "runs": runs,
        "p95_detail_ms": sorted(row["detail_ms"] for row in runs)[ceil(len(runs) * 0.95) - 1],
    }


def main():
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Choose an unused result path")
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder)
        source = path / "source.json"
        rows = path / "navigation.jsonl"
        subprocess.run(
            [sys.executable, "-m", "bench.runner", str(source), "--smoke"],
            check=True,
            cwd=ROOT,
            env={**os.environ, "KRELLBOT_HISTORY_PROBES": str(rows)},
        )
        result = report(json.loads(source.read_bytes()), [json.loads(r) for r in rows.read_text().splitlines()])
    with args.output.open("x", encoding="utf-8") as stream:
        stream.write(json.dumps(result, indent=2) + "\n")
    print(result["p95_detail_ms"])
    if result["p95_detail_ms"] >= 250:
        raise SystemExit("History p95 must be below 250 ms")


if __name__ == "__main__":
    main()
