"""Exercise both supported evidence representations with complete paper holdings and fresh marks."""

from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path
from time import perf_counter_ns

from bench.prediction import FIXTURES, SEPARATE, SPEC, digest, fingerprint, rotation

REPORT = "prediction-mark-rotations-v1"


def validate(result):
    machine = result.get("machine")
    rows = result.get("runs")
    if (
        not machine
        or not result.get("revision")
        or result.get("format") != REPORT
        or not isinstance(rows, list)
        or len(rows) != 2
    ):
        raise ValueError("Incomplete rotations")
    original = json.loads((FIXTURES / "reference.json").read_bytes())["rotation"]
    extra = json.loads((FIXTURES / "marks-reference.json").read_bytes())
    if original.keys() & extra[SPEC].keys():
        raise ValueError("Supplement cannot redefine historical evidence")
    for profile, row in zip((SPEC, SEPARATE), rows, strict=True):
        if type(row.get("elapsed_ns")) is not int or row["elapsed_ns"] < 0:
            raise ValueError("Invalid timing")
        reference = {**original, **extra[profile]} if profile == SPEC else extra[profile]
        expected = {**reference, "profile": profile, "machine_sha256": digest(machine), "elapsed_ns": row["elapsed_ns"]}
        if digest(row) != digest(expected):
            raise ValueError("Unexpected decision, mark, coverage or cash evidence")


def document(revision, *, clock=perf_counter_ns):
    machine = fingerprint()
    runs = []
    for profile in (SPEC, SEPARATE):
        row, extra = rotation(clock, combined=profile == SPEC)
        runs.append({**row, **extra, "profile": profile, "machine_sha256": digest(machine)})
    result = {"format": REPORT, "machine": machine, "revision": revision, "runs": runs}
    validate(result)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = document(subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip())
    with args.output.open("x", encoding="utf-8") as stream:
        stream.write(json.dumps(result, indent=2) + "\n")
