"""Time 30 exact bar selections on one warm 100,000-bar result, after a standard NS20 smoke pair."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from math import ceil
from pathlib import Path

from bench.evidence_output import publish
from bench.runner import ROOT, WORKLOAD, digest, matching_evidence, matching_navigation, summary

HISTORY = "ns20-warm-100k-navigation-v1"
LIMIT_MS = 250
# The bars ns20-100k-rows.spec.ts selects, in order, and each one's close in
# the seeded 100k CSV as the detail panel shows it.
INDICES = tuple(range(1_000, 100_000, 3_300))
CLOSES = (
    "117.2058",
    "165.298",
    "186.7836",
    "183.5194",
    "175.3748",
    "166.7966",
    "111.1177",
    "77.2823",
    "74.2779",
    "65.3524",
    "73.291",
    "67.1928",
    "67.0473",
    "77.0632",
    "107.8796",
    "68.0871",
    "78.6597",
    "96.3284",
    "107.1187",
    "91.0705",
    "69.8421",
    "54.5548",
    "51.7232",
    "51.8346",
    "61.4404",
    "81.7108",
    "58.8403",
    "100.1879",
    "51.6845",
    "65.5748",
)
FIELDS = {"index", "bar_ts", "expected", "close", "mounted", "detail_ms"}
EVIDENCE = ("ordered_event_sha256", "final_ledger_sha256", "receipt_sha256", "fills_sha256")


def readings(records):
    """The browser's rows, one per selection in order, each naming its own bar and close."""
    rows = list(records)
    if len(rows) != len(INDICES):
        raise ValueError(f"Expected {len(INDICES)} selections, found {len(rows)}")
    for row, index, close in zip(rows, INDICES, CLOSES):
        if (
            not isinstance(row, dict)
            or set(row) != FIELDS
            or type(row["index"]) is not int
            or row["index"] != index
            or row["bar_ts"] != str(1_700_000_000_000 + 3_600_000 * index)
            or row["expected"] != close
            or row["close"] != close
            or type(row["mounted"]) is not int
            or not 0 < row["mounted"] < 500
            or type(row["detail_ms"]) is not int
            or row["detail_ms"] < 0
        ):
            raise ValueError(f"Wrong or incomplete selection of bar {index}")
    return rows


def report(source, records):
    """Bind the selections to the smoke pair that ran before them on the same page."""
    if source.get("workload") != WORKLOAD or digest(source["machine"]) != source["machine_sha256"]:
        raise ValueError("Wrong source workload or machine")
    pair = source["runs"]
    if len(pair) != 2 or summary(pair) != source["summary"]:
        raise ValueError("One complete cold and warm pair is required")
    matching_navigation(pair)
    # Unchanged simulation: the pair must reproduce the recorded control's four digests.
    matching_evidence(pair + json.loads((ROOT / "bench/smoke.json").read_bytes())["runs"])
    rows = readings(records)
    proof = {key: pair[1][key] for key in EVIDENCE}
    return {
        "schema_version": 1,
        "workload": HISTORY,
        "revision": source["revision"],
        "machine_sha256": source["machine_sha256"],
        # Nearest rank over all 30 selections.
        "p95_detail_ms": sorted(row["detail_ms"] for row in rows)[ceil(0.95 * len(rows)) - 1],
        "runs": [dict(row, **proof, machine_sha256=source["machine_sha256"]) for row in rows],
        "source": source,
    }


def validate(document):
    """Rebuild a saved report from its own selections and smoke pair, and return its p95."""
    try:
        rows = [{key: value for key, value in row.items() if key in FIELDS} for row in document["runs"]]
        rebuilt = report(document["source"], rows)
    except (AttributeError, KeyError, TypeError) as exc:
        raise ValueError("Incomplete navigation report") from exc
    if document != rebuilt:
        raise ValueError("Saved report disagrees with its own selections")
    return rebuilt["p95_detail_ms"]


def main():
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.output.exists() or args.output.is_symlink():
        parser.error("Choose an unused result path")
    from bench.large_replay import revision

    # The report names the commit the runner reads, so refuse anything Git sees as different before the browser starts.
    try:
        revision()
    except ValueError as exc:
        parser.error(f"{exc}. Commit or remove the changes, and write the report outside the checkout")
    with tempfile.TemporaryDirectory() as folder:
        source = Path(folder) / "source.json"
        rows = Path(folder) / "navigation.jsonl"
        # Only this command sets the variable that turns the selections on.
        subprocess.run(
            [sys.executable, "-m", "bench.runner", str(source), "--smoke"],
            check=True,
            cwd=ROOT,
            env={**os.environ, "KRELLBOT_HISTORY_PROBES": str(rows)},
        )
        lines = rows.read_text(encoding="utf-8").splitlines() if rows.exists() else []
        result = report(json.loads(source.read_bytes()), [json.loads(line) for line in lines])
    publish(args.output, result)
    print(json.dumps({"p95_detail_ms": result["p95_detail_ms"], "limit_ms": LIMIT_MS}))
    if result["p95_detail_ms"] >= LIMIT_MS:
        raise SystemExit(f"Navigation p95 of {result['p95_detail_ms']} ms is not below {LIMIT_MS} ms")


if __name__ == "__main__":
    main()
