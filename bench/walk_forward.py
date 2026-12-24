"""Matched, isolated, fully instrumented production walk-forward jobs."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import tempfile
import time
from contextlib import ExitStack
from functools import partial
from pathlib import Path
from unittest.mock import patch

from bench.runner import ROOT, digest, fingerprint
from krellbot.api import trial_workers
from krellbot.api.jobs import JobManager
from krellbot.application import research


# Keep input generation independent of any user home, catalog or cached dataset.
def workload(home: Path, smoke: bool):
    values = [2, 3, 4, 5, 10, 20, 30, 50]
    pack = {
        "schema_version": 1,
        "id": "expanded-bench",
        "version": "1.0.0",
        "label": "Synthetic walk-forward",
        "author": "Krellbot",
        "timeframe": "1h",
        "origin": "Synthetic fixture",
        "indicators": {"sma2": {"fn": "sma", "src": "close", "len": 2}},
        "entry": ["close", "crosses_above", "sma2"],
        "exit": ["close", "crosses_below", "sma2"],
        "risk": {"max_account_pct": 100, "stop": {"type": "pct", "pct": 50}},
        "markets": [{"venue": "kraken", "pair": "SUIUSD"}],
        "parameters": [
            {
                "path": "risk.max_account_pct",
                "type": "integer",
                "values": [50, 100] if smoke else [10, 20, 30, 40, 50, 60, 80, 100],
            },
            {"path": "risk.stop.pct", "type": "number", "values": [5] if smoke else values},
        ],
    }
    count = 24 if smoke else 144
    rows = ["ts_ms,open,high,low,close,volume"]
    for i in range(count):
        p = (100, 97, 101, 103, 101, 102, 98, 100)[i % 8] + i // 8
        rows.append(f"{1700000000000 + i * 3600000},{p},{p + 2},{p - 2},{p},100")
    csv = home / "bars.csv"
    csv.write_bytes(("\n".join(rows) + "\n").encode())
    strategy = home / "pack.json"
    strategy.write_text(json.dumps(pack), encoding="utf-8")
    options = {
        "profile": "expanded_v1",
        "venue": "kraken",
        "pair": "SUIUSD",
        "selection_metric": "total_return_pct",
        "in_sample_bars": 16,
        "out_of_sample_bars": 8,
        "cost_scenarios": [{"fee_bps": f, "slippage_bps": s} for f in (10, 20) for s in (5, 10)],
    }
    return {**options, "pack_path": str(strategy), "dataset_csv": str(csv)}, digest([rows, pack, options])


def install(folder: Path, stack=None):
    """Observe engine records in this isolated benchmark process only."""
    original_receipt = research.build_receipt
    original_run = research.ResearchService._run
    original_score = JobManager._score_trial
    evidence = {}

    def receipt(**kwargs):
        result = original_receipt(**kwargs)
        evidence["receipt"] = digest(result)
        evidence["ledger"] = digest(
            [[r.ts_ms, str(r.cash_after), str(r.qty_after), str(r.equity)] for r in kwargs["records"]]
        )
        return result

    def run(*args, **kwargs):
        result = original_run(*args, **kwargs)
        if result.ok:
            evidence["events"] = digest(result.detail["trace"])
            evidence["fills"] = digest(research.fills_to_json(result.fills))
            evidence["legs"] = sum(len(legs) for legs in result.fills.values())
        return result

    def score(trial, *args, **kwargs):
        evidence.clear()
        outcome = original_score(trial, *args, **kwargs)
        path = folder / f"{trial.trial_id}.json"
        with path.open("x") as stream:
            json.dump({**evidence, "pid": os.getpid()}, stream)
        return outcome

    for observer in (
        patch.object(research, "build_receipt", receipt),
        patch.object(research.ResearchService, "_run", run),
        patch.object(JobManager, "_score_trial", staticmethod(score)),
    ):
        observer.start()
        if stack is not None:
            stack.callback(observer.stop)


# The production scorer. ``measure`` swaps ``trial_workers.score`` in its own process only; a spawned worker imports
# this module to run ``observed_score`` and finds the real scorer here.
_REAL_SCORE = trial_workers.score
_WORKER_FOLDER = []


def observed_score(trial, *, folder, **kwargs):
    """``trial_workers.score`` in a spawned worker (ADR 0711): observe this process once, then score as usual."""
    if not _WORKER_FOLDER:
        install(Path(folder))
        _WORKER_FOLDER.append(folder)
    return _REAL_SCORE(trial, **kwargs)


def measure(home: Path, workers: int, *, smoke=False):
    home.mkdir(exist_ok=True)
    folder = home / "evidence"
    folder.mkdir()
    payload, identity = workload(home, smoke)
    machine = fingerprint({"node": "unused", "browser": "unused"})
    job_process = os.getpid()
    with ExitStack() as stack:
        stack.enter_context(patch.dict(os.environ, KRELLBOT_RESEARCH_WORKERS=str(workers), KRELLBOT_HOME=str(home)))
        install(folder, stack)
        # The job sends each in-sample trial to its pool as ``trial_workers.score``, read when each fold starts.
        stack.enter_context(patch.object(trial_workers, "score", partial(observed_score, folder=str(folder))))
        manager = JobManager(home=home)
        start = time.perf_counter_ns()
        job = manager.submit(kind="research.walk_forward", correlation_id="bench", request=payload)
        while manager.get(job.id).state in ("queued", "running"):
            time.sleep(0.01)
        elapsed = time.perf_counter_ns() - start
        manager._stop.set()
        manager._wake.set()
        for worker in manager._workers:
            worker.join()
        result = manager.walk_forward_for(job.id)
        if not result or result["state"] != "succeeded" or not result["walk_forward"]["complete"]:
            raise ValueError("Incomplete walk-forward job")
        study = result["walk_forward"]
    for record in study["ledger"]:
        if record.pop("experiment_id") != job.id or record["state"] != "succeeded":
            raise ValueError("Missing or foreign trial")
    rows = []
    processes = set()
    for fold in study["folds"]:
        number = fold["fold"]
        trials = fold["sweep"]["trials"]
        if len(trials) != (8 if smoke else 256) or fold["out_of_sample_result"]["status"] != "scored":
            raise ValueError("Incomplete fold")
        inputs = [(t["trial_id"], t["run"]) for t in trials]
        inputs.append((f"f{number:02d}-out-of-sample", fold["out_of_sample_result"]["run"]))
        for name, run in inputs:
            path = folder / f"{name}.json"
            observed = json.loads(path.read_bytes()) if path.is_file() else {}
            if set(observed) != {"receipt", "ledger", "events", "fills", "legs", "pid"}:
                raise ValueError(f"Missing evidence for {name}")
            if observed["receipt"] != run["receipt_canonical_sha256"]:
                raise ValueError("Receipt mismatch")
            if name.endswith("out-of-sample"):
                if observed["pid"] != job_process:
                    raise ValueError("Out-of-sample run scored outside the job")
            else:
                # One worker scores every trial in the job's process. With more, none falls back to it.
                if (observed["pid"] == job_process) != (workers == 1):
                    raise ValueError("Trial scored in the wrong process")
                processes.add(observed["pid"])
            rows.append((name, observed))
    if len(list(folder.iterdir())) != len(rows):
        raise ValueError("Evidence for a run the study does not hold")

    def rollup(key):
        return digest([[name, row[key]] for name, row in rows])

    return {
        "workers": workers,
        "processes": len(processes),
        "trials": len(study["ledger"]),
        "out_of_sample": len(study["folds"]),
        "fills": sum(r["legs"] for _, r in rows),
        "elapsed_ns": elapsed,
        "workload_sha256": identity,
        "machine_sha256": digest(machine),
        "ordered_event_sha256": rollup("events"),
        "final_ledger_sha256": rollup("ledger"),
        "fills_sha256": rollup("fills"),
        "receipt_sha256": rollup("receipt"),
        "study_sha256": digest(study),
    }


FORMAT = "expanded-walk-forward-v1"
COUNTS = ("workers", "processes", "trials", "out_of_sample", "fills", "elapsed_ns")
DIGESTS = (
    "workload_sha256",
    "ordered_event_sha256",
    "receipt_sha256",
    "fills_sha256",
    "final_ledger_sha256",
    "study_sha256",
)


def validate(report):
    # Exactly these fields at the top and in each run. The machine is ``bench.runner.fingerprint`` as it was read.
    if (
        not isinstance(report, dict)
        or set(report) != {"format", "revision", "machine", "runs"}
        or report["format"] != FORMAT
        or not isinstance(report["revision"], str)
        or not re.fullmatch("[a-f0-9]{40}", report["revision"])
        or not isinstance(report["machine"], dict)
        or not isinstance(report["runs"], list)
    ):
        raise ValueError("Not an expanded walk-forward report")
    rows = report["runs"]
    if any(not isinstance(row, dict) or set(row) != {"machine_sha256", *COUNTS, *DIGESTS} for row in rows):
        raise ValueError("Unexpected run fields")
    if [r["workers"] for r in rows] != [1, 2]:
        raise ValueError("Expected the serial and two-worker pair")
    for row in rows:
        if (
            row["machine_sha256"] != digest(report["machine"])
            or any(type(row[k]) is not int for k in COUNTS)
            or row["processes"] != row["workers"]
            or row["trials"] != 4096
            or row["out_of_sample"] != 16
            or row["elapsed_ns"] <= 0
            or row["fills"] <= 0
            or row["fills"] != rows[0]["fills"]
        ):
            raise ValueError("Invalid run or machine")
        for field in DIGESTS:
            value = row[field]
            if not isinstance(value, str) or not re.fullmatch("[a-f0-9]{64}", value) or value != rows[0][field]:
                raise ValueError(f"Inconsistent {field}")


# What the recorded pair (walk-forward.json) produced for this workload with one and with two workers. It lives here, so
# replacing that file cannot redefine it. Machine, revision and elapsed times belong to each measurement. Receipts name
# the engine version, so the receipt and study hashes are those of Krellbot 0.9.7. The study hash also covers the
# answer's wording (ADR 1122).
_REFERENCE = {
    "fills": 41024,
    "workload_sha256": "f746f9c928c78e8097ca7c210778d9c47bc17bedc1aec664277841b4bc1d8237",
    "ordered_event_sha256": "47f7cc01a8c6dd7e4f2c74186a23268d0c0736218daf5c4b5dc6f56f7237be37",
    "final_ledger_sha256": "acb42161fff3e740843b43613e602d157c21fb03211c1b3a87f31084475ba41a",
    "fills_sha256": "d257c05ab725f699e2eacc424ff8f318e82f3a45d93b94972c8533e500e4f605",
    "receipt_sha256": "d61852d9aaade96c4fa887a6ab221284c6cfec11b0149370e4d8bf2c8a04a760",
    "study_sha256": "9a13761a2927eebc103c73d011fc931bbb31fcfc539de32023850f26a3d032ce",
}


def validate_for_publication(report):
    """``validate``, then both runs against the reference: a change both workers share cannot publish."""
    validate(report)
    for row in report["runs"]:
        for field, expected in _REFERENCE.items():
            if row[field] != expected:
                raise ValueError(
                    f"Expanded walk-forward reference drift in {field}: got {row[field]}, expected {expected}"
                )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    path = parser.parse_args().output
    if path.exists():
        parser.error("Choose a new output path")
    with tempfile.TemporaryDirectory() as scratch:
        report = {
            "format": FORMAT,
            "revision": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
            "machine": fingerprint({"node": "unused", "browser": "unused"}),
            "runs": [measure(Path(scratch) / str(n), n) for n in (1, 2)],
        }
    validate_for_publication(report)
    with path.open("x", encoding="utf-8") as stream:
        stream.write(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
