"""Compare the public spot specification across two independently implemented engines."""

from __future__ import annotations

import json
import re

from bench.independent_spot import evidence
from bench.tape import FIXTURES, WORKLOAD_SHA256, load, observe

HASHES = (
    "workload_sha256",
    "ordered_event_sha256",
    "ordered_decision_sha256",
    "cash_history_sha256",
    "final_ledger_sha256",
    "fills_sha256",
)
COUNTS = ("event_count", "fill_count")


def compare(native, independent):
    def valid(row):
        return (
            isinstance(row, dict)
            and all(isinstance(row.get(key), str) and re.fullmatch("[0-9a-f]{64}", row[key]) for key in HASHES)
            and all(type(row.get(key)) is int and row[key] > 0 for key in COUNTS)
        )

    native = native if isinstance(native, dict) else {}
    independent = independent if isinstance(independent, dict) else {}
    domain = HASHES + COUNTS
    differences = [k for k in domain if native.get(k) != independent.get(k)]
    if not valid(native) or not valid(independent):
        state = "incomplete"
    elif any(row["workload_sha256"] != WORKLOAD_SHA256 for row in (native, independent)):
        state = "different_workload"
    elif differences:
        state = "divergent"
    else:
        pinned = json.loads((FIXTURES / "reference.json").read_bytes())
        differences = [key for key in domain if native[key] != pinned.get(key)]
        state = "reference_drift" if differences else "conformant"
    return {
        "format": "krellbot.cross-engine.v1",
        "state": state,
        "speed_comparison": "not_measured",
        "differences": differences,
        "native": {key: native.get(key) for key in domain},
        "independent": {key: independent.get(key) for key in domain},
    }


def report():
    # Obtain the real engine evidence without taking or publishing timings.
    native = observe(load(), clock=lambda: 0)
    pinned = json.loads((FIXTURES / "reference.json").read_text())
    if any(native.get(key) != value for key, value in pinned.items()):
        raise ValueError("Native result changed from the pinned public tape")
    return compare(native, evidence(FIXTURES))


if __name__ == "__main__":
    result = report()
    print(json.dumps(result, indent=2))
    raise SystemExit(0 if result["state"] == "conformant" else 1)
