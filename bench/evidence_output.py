"""Persist an already verified measurement once and identify its evidence in logs."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path


def publish(output: Path, result: dict, *, inline: bool = False) -> None:
    """Each supported report has already checked one shared set of digests across its rows."""
    data = (json.dumps(result, indent=2, allow_nan=False) + "\n").encode()
    timed = result.get("timing", result)
    first = timed["runs"][0]
    record = {
        "format": "krellbot.benchmark-output.v1",
        "artifact_sha256": hashlib.sha256(data).hexdigest(),
        "revision": result["revision"],
        "workload": timed["workload"] if "workload" in timed else first["workload_sha256"],
        "machine_sha256": result["machine_sha256"] if "machine_sha256" in result else first["machine_sha256"],
        "count": len(timed["runs"]),
        **{
            key: first[key] for key in ("ordered_event_sha256", "final_ledger_sha256", "receipt_sha256", "fills_sha256")
        },
    }
    if inline:
        # The two smoke rows are small enough to retain when the CI workspace expires.
        record["document"] = result
    with output.open("xb") as stream:
        stream.write(data)
    print("[bench-evidence] " + json.dumps(record, separators=(",", ":"), allow_nan=False), flush=True)
