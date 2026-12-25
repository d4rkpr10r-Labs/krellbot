"""Replay the 10,000-frame synthetic Kalshi recording once and name the clean commit and machine that ran it."""

from __future__ import annotations

import argparse
import io
import json
import math
import os
import re
import subprocess
import sys
import tempfile
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from bench.runner import ROOT, digest, fingerprint
from tests import test_prediction_large_recording as source

FORMAT = "krellbot.large-replay.v1"
FRAMES = 10_000
UNUSED = {"node": "unused", "browser": "unused"}  # No browser runs, as for the walk-forward pair.
# Where each package must load from in this checkout. The receipt names this checkout's commit.
PACKAGES = {"krellbot": ("src", "krellbot"), "bench": ("bench",), "tests": ("tests",), "scripts": ("scripts",)}

# The line `python -m tests.test_prediction_large_recording` printed for 10,000 frames at 54b07ffb, less its seconds.
# It lives here, so no data file can redefine it (ADR 1122). No Krellbot version enters any of these values.
REFERENCE = {
    "frames": 10000,
    "levels_per_side": 50,
    "bytes": 87090762,
    "recording_sha256": "a54eee68937420625035f327b9b504f8321f7a67f5a8bfd33df6ed1e0a57a804",
    "pack_sha256": "9bb3ec099ccbcd164acea8aa57f89e266d43b8489c132d2a9919ceced05ae096",
    "effective_pack_sha256": "9bb3ec099ccbcd164acea8aa57f89e266d43b8489c132d2a9919ceced05ae096",
    "metadata_sha256": "d75722f6c67990762ac04e6f2183cb822a4939dafe9f0ae31c2cd6e741936b11",
    "scenario_sha256": "dc373638e85c233ea58a9447eadb3724e43747518ee83d6f0f5653d01e13f048",
    "ordered_decisions_sha256": "870aa67c7f24f65ad2da9382917c4ca915dc056764562dc69054c0006c8ad668",
    "cash_sha256": "d93a91bc7ae6af622524a72ef366d3acbf1a270bedf30402224c3ac08062a60d",
}
RESULT = ("ordered_decisions_sha256", "cash_sha256")  # What the replay decided. The other fields are its input.
RECEIPT = {"format", "revision", "machine", "machine_sha256", "workload_sha256", "ordered_event_sha256"}
RECEIPT |= {"final_ledger_sha256", "run"}


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def revision():
    """The commit, only when ROOT is the top of its own checkout and Git sees nothing that differs from it."""
    try:
        commit = git("rev-parse", "HEAD").decode().strip()
        # Not a folder inside another checkout, nor a tree that GIT_DIR or GIT_WORK_TREE point Git away to.
        top = Path(os.fsdecode(git("rev-parse", "--show-toplevel")).rstrip("\n")).resolve()
        # Name the untracked files whatever status.showUntrackedFiles says. Lowercase tags are assume-unchanged
        # files and S marks skip-worktree: Git stops comparing both with the working tree.
        changed = (
            top != Path(ROOT).resolve()
            or git("status", "--porcelain", "--untracked-files=all")
            or any(entry[:1].islower() or entry[:1] == b"S" for entry in git("ls-files", "-v", "-z").split(b"\0"))
        )
    except (OSError, subprocess.CalledProcessError):
        commit, changed = "", True
    if changed or not re.fullmatch("[0-9a-f]{40}", commit):
        raise ValueError("Run from a clean Git checkout: the receipt names a commit, so nothing may differ from it")
    return commit


def check_code(modules=None):
    """Every loaded engine, workload, bench and script module, this one included, must be a file Git tracks here."""
    root = Path(ROOT).resolve()
    try:
        tracked = {os.path.normcase(os.fsdecode(name)) for name in git("ls-files", "-z").split(b"\0")}
    except (OSError, subprocess.CalledProcessError):
        tracked = set()
    # Run as a script or with -m, this module is __main__, which the loop below would not check.
    modules = {**sys.modules, "bench.large_replay": sys.modules[__name__]} if modules is None else modules
    for name, module in list(modules.items()):
        top = name.partition(".")[0]
        if top not in PACKAGES:
            continue
        file = getattr(module, "__file__", None)
        if file is None and hasattr(module, "__path__"):
            continue  # A namespace package such as tests. Each module loaded through it is checked here.
        place = root.joinpath(*PACKAGES[top])
        # Links count where they lead. Windows paths compare without case. An ignored .pyc or .so is not tracked.
        path = None if file is None else Path(file).resolve()
        if path is None or not path.is_relative_to(place) or os.path.normcase(path.relative_to(root)) not in tracked:
            raise ValueError(
                f"Run this checkout's own code: {name} loads from {file}, not a file Git tracks in {place}"
            )


def capture(count):
    """Run the source workload once in a new empty home, with its command's arguments, and read the line it prints."""
    if not __debug__:
        raise RuntimeError("Run without -O: the workload checks its replay with assertions")
    output = io.StringIO()
    with tempfile.TemporaryDirectory() as home, patch.dict(os.environ, KRELLBOT_HOME=home), redirect_stdout(output):
        source.workload(Path(home), count, compare=False)
    return json.loads(output.getvalue())


def check(run):
    """Only the seconds belong to the run. Every other field must be the reference's, of the same type."""
    if not isinstance(run, dict) or set(run) != {*REFERENCE, "seconds"}:
        raise ValueError("Not a large replay run")
    seconds = run["seconds"]
    if type(seconds) not in (int, float) or not math.isfinite(seconds) or seconds <= 0:
        raise ValueError("Invalid timing")
    for field, expected in REFERENCE.items():
        if type(run[field]) is not type(expected) or run[field] != expected:
            raise ValueError(f"Large replay reference drift in {field}: got {run[field]}, expected {expected}")


def document(run, commit, machine):
    check(run)
    if (
        not isinstance(commit, str)
        or not re.fullmatch("[0-9a-f]{40}", commit)
        or not isinstance(machine, dict)
        or set(machine) != set(fingerprint(UNUSED))
        or type(machine["cpus"]) is not int
        or not all(isinstance(value, str) for key, value in machine.items() if key != "cpus")
    ):
        raise ValueError("Missing revision or machine")
    return {
        "format": FORMAT,
        "revision": commit,
        "machine": machine,
        "machine_sha256": digest(machine),
        "workload_sha256": digest({key: value for key, value in REFERENCE.items() if key not in RESULT}),
        "ordered_event_sha256": run["ordered_decisions_sha256"],
        "final_ledger_sha256": run["cash_sha256"],
        "run": run,
    }


def validate(receipt):
    """Check a saved receipt's fields, run, links and machine digest. Consistent edits still pass (ADR 1115)."""
    if not isinstance(receipt, dict) or set(receipt) != RECEIPT:
        raise ValueError("Not a large replay receipt")
    if digest(receipt) != digest(document(receipt["run"], receipt["revision"], receipt["machine"])):
        raise ValueError("Changed receipt links")


def report():
    check_code()
    commit, machine = revision(), fingerprint(UNUSED)
    run = capture(FRAMES)
    check_code()
    if revision() != commit or fingerprint(UNUSED) != machine:
        raise ValueError("The checkout or machine changed during the replay")
    return document(run, commit, machine)


def write(path):
    if path.exists() or path.is_symlink():
        raise FileExistsError("Choose an unused output path")
    if not path.parent.is_dir():
        raise FileNotFoundError("Create the output folder first")
    data = (json.dumps(report(), indent=2, allow_nan=False) + "\n").encode()
    with path.open("xb") as stream:
        stream.write(data)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="an unused path for the receipt")
    write(parser.parse_args().output)
