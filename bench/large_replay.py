"""Capture the authenticated 10,000-frame Kalshi replay with its observed host and evidence."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import math
import os
import platform
import re
import subprocess
import tempfile
from contextlib import redirect_stdout
from pathlib import Path

from tests import test_prediction_large_recording as source

FORMAT = "krellbot.large-replay.v1"
HERE = Path(__file__).resolve().parent


def digest(value):
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def reference():
    return json.loads((HERE / "large-replay-reference.json").read_bytes())


def inputs():
    return {key: value for key, value in reference().items() if key not in ("ordered_decisions_sha256", "cash_sha256")}


def revision():
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=HERE.parent, text=True).strip()


def machine():
    """Match the prediction benchmark's machine fields without collecting a hostname or paths."""
    cpu = Path("/proc/cpuinfo")
    info = cpu.read_text().splitlines() if cpu.exists() else ()
    result = {
        "system": platform.system(),
        "release": platform.release(),
        "arch": platform.machine(),
        "python": platform.python_version(),
        "cpus": os.cpu_count(),
        "processor": next(
            (line.partition(":")[2].strip() for line in info if line.startswith("model name")), platform.processor()
        ),
    }
    for key in ("cpu.max", "memory.max"):
        path = Path("/sys/fs/cgroup") / key
        result[key] = path.read_text().strip() if path.exists() else "unknown"
    return result


def capture(count):
    """Retain the existing timer, isolated store checks and replay assertions."""
    if not __debug__:
        raise RuntimeError("Replay requires Python assertions")
    output = io.StringIO()
    with tempfile.TemporaryDirectory() as directory, redirect_stdout(output):
        source.workload(Path(directory), count)
    return json.loads(output.getvalue())


def document(run, commit, host):
    fields = {"system", "release", "arch", "python", "cpus", "processor", "cpu.max", "memory.max"}
    if (
        not isinstance(commit, str)
        or not re.fullmatch("[0-9a-f]{40}", commit)
        or not isinstance(host, dict)
        or set(host) != fields
        or type(host["cpus"]) is not int
        or host["cpus"] <= 0
        or not all(isinstance(host[key], str) for key in fields - {"cpus"})
    ):
        raise ValueError("Missing revision or machine")
    elapsed = run.get("seconds")
    if type(elapsed) not in (int, float) or not math.isfinite(elapsed) or elapsed <= 0:
        raise ValueError("Invalid timing")
    if digest(run) != digest({**reference(), "seconds": elapsed}):
        raise ValueError("Changed replay workload, coverage or evidence")
    return {
        "format": FORMAT,
        "revision": commit,
        "machine": host,
        "machine_sha256": digest(host),
        "workload_sha256": digest(inputs()),
        "ordered_event_sha256": run["ordered_decisions_sha256"],
        "final_ledger_sha256": run["cash_sha256"],
        "run": run,
    }


def validate(result):
    expected = document(result["run"], result["revision"], result["machine"])
    if digest(result) != digest(expected):
        raise ValueError("Changed recording evidence links")


def report():
    commit, host = revision(), machine()
    run = capture(10_000)
    if commit != revision() or host != machine():
        raise ValueError("Machine or revision changed during recording replay")
    return document(run, commit, host)


def write(path):
    if path.exists():
        raise FileExistsError("Choose an unused report path")
    result = report()
    with path.open("x", encoding="utf-8") as stream:
        stream.write(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    write(parser.parse_args().output)
