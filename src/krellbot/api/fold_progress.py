"""Atomic checkpoints for expanded folds. Bound write amplification to 16 trial rows."""

import json
from pathlib import Path

from krellbot.paths import atomic_write

WIDTH = 16


def checkpoint(directory: Path, ledger: dict, results: dict, fold: int) -> Path:
    last = ledger["records"][-1]["trial_id"]
    count = results["trials"][last]["index"] % WIDTH + 1
    records = ledger["records"][-count:]
    rows = [results["trials"][r["trial_id"]] for r in records]
    path = directory / f"progress-{fold}-{rows[0]['index']}.json"
    block = {"records": records, "rows": rows, "coverage": results["coverage"]}
    atomic_write(path, json.dumps(block).encode())
    return path


def recover(directory: Path, ledger: dict, document: dict) -> None:
    """Recover the in-progress prefix if a worker stopped before the next full fold save."""
    existing = {r["trial_id"]: r for r in ledger["records"]}
    for number, fold in enumerate(document["folds"], 1):
        sweep = fold["sweep"]
        if type(fold["fold"]) is not int or fold["fold"] != number or not 1 <= sweep["trial_count"] <= 256:
            raise ValueError("Invalid fold")
        if sweep["complete"] or fold["out_of_sample_result"]["status"] != "not_run":
            continue
        entries = sorted(sweep["trials"].values(), key=lambda item: item["index"])
        for offset in range(0, sweep["trial_count"], WIDTH):
            path = directory / f"progress-{fold['fold']}-{offset}.json"
            try:
                block = json.loads(path.read_bytes())
            except FileNotFoundError:
                if all(r["state"] != "not_run" for r in entries[offset : offset + WIDTH]):
                    # A fallback full save already contains this block.
                    continue
                if any(r["trial_id"] in existing and r["state"] == "not_run" for r in entries[offset:]):
                    raise ValueError("Missing trial checkpoint")
                return
            rows = block["rows"]
            if not 0 < len(rows) <= WIDTH:
                raise ValueError("Invalid progress length")
            for i, (row, record) in enumerate(zip(rows, block["records"], strict=True), offset):
                trial_id = row["trial_id"]
                if (
                    i != row["index"]
                    or i != sweep["trials"][trial_id]["index"]
                    or record["experiment_id"] != document["job_id"]
                    or record["trial_id"] != trial_id
                    or record["state"] not in ("failed", "succeeded", "cancelled")
                    or record["state"] != row["state"]
                    or not record["config_sha256"] == row["config_sha256"] == sweep["trials"][trial_id]["config_sha256"]
                    or existing.get(trial_id, record) != record
                ):
                    raise ValueError("Mismatched trial")
                if trial_id not in existing:
                    ledger["records"].append(record)
                sweep["trials"][trial_id] = row
            sweep["coverage"] = block["coverage"]
            if len(rows) < WIDTH:
                return
