"""Collect matched NS20 populations, or rehearse the handoff with the pinned Cloud archive."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import subprocess
import tempfile
from pathlib import Path

from bench import runner

CONTROL = "19cf7caeca5fe41788a93a7069b1444061490a49"
REHEARSAL = "10f154fdf435b0b5e7affb352845fe6a3058d8ff"
BUNDLE = "c086eeeb96923b3533c60118881669ea542b1ffc82916d2472616ffefb49677f"
BASELINE = "0a07e2fa6dc05d067d1cf6392619d087d8e73bb3d03bfaf7019fe0e37eb003a7"
ARCHIVE = "e94141299534bf53e05304000e1fbec60d7a98785ea5d11c236c9b574a19bd89"
SPEC = "frontend/e2e/ns20-100k-rows.spec.ts"
OBSERVERS = (
    "bench/__init__.py",
    "bench/runner.py",
    "bench/stages.py",
    "bench/workstation.py",
    "bench/evidence_output.py",
)
STAGES = {
    "queue",
    "load",
    "compute",
    "store",
    "poll",
    "serialization",
    "dispatch_and_transfer",
    "parse",
    "summary_render",
}
ROLES = ("control", "candidate")


def checksum(data):
    return hashlib.sha256(data).hexdigest()


def pinned(path, expected):
    data = path.read_bytes()
    if checksum(data) != expected:
        raise ValueError(f"Expected SHA-256 {expected}")
    return data


def save(path, data):
    with path.open("xb") as stream:
        stream.write(data)


def restore(root, candidate, bundle):
    """No remote or alternates. Only the disposable repository receives refs and worktrees."""
    repo = root / "objects.git"
    repo.mkdir()
    local = {
        "PATH": os.environ["PATH"],
        "GIT_ALLOW_PROTOCOL": "file",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
    }

    if "SYSTEMROOT" in os.environ:
        local["SYSTEMROOT"] = os.environ["SYSTEMROOT"]

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=repo, env=local, text=True).strip()

    git("init", "-q", "--bare")
    # Background repacks can race TemporaryDirectory cleanup. Keep this
    # limited to the two fetches into the disposable repository.
    fetch = ("fetch", "-q", "--no-auto-maintenance", "--no-tags", "--no-write-fetch-head")
    git(*fetch, runner.ROOT, CONTROL + ":refs/heads/control")
    if bundle:
        copy = root / "verified.bundle"
        save(copy, pinned(bundle, BUNDLE))
        git("bundle", "verify", copy)
        git(*fetch, copy, "refs/heads/check-10f154fd:refs/heads/candidate")
    else:
        git(*fetch, runner.ROOT, candidate + ":refs/heads/candidate")
    git("merge-base", "--is-ancestor", CONTROL, candidate)
    sources = {}
    for role, revision in zip(ROLES, (CONTROL, candidate)):
        tree = root / role
        if git("rev-parse", f"refs/heads/{role}^{{commit}}") != revision:
            raise ValueError("Wrong application revision")
        git("worktree", "add", "-q", "--detach", tree, revision)
        sources[role] = {
            "tree": git("rev-parse", revision + "^{tree}"),
            "uv_lock_sha256": checksum((tree / "uv.lock").read_bytes()),
            "npm_lock_sha256": checksum((tree / "frontend/package-lock.json").read_bytes()),
        }

    trial = root / "candidate"
    if not (trial / "bench/candidate.json").is_file():
        raise ValueError("Use an integrated revision containing the P-02 changes")
    (root / "control/bench").mkdir()
    observers = {}
    for name in (*OBSERVERS, SPEC):
        data = (trial / name).read_bytes()
        observers[name] = checksum(data)
        if name == SPEC:
            # v2 on the runner stack and v2 with the optional post-pair navigation probe.
            if observers[name] not in {
                "3f66da616d212e6b3e8ec0b273895368d1f0426c2d15739ba04439d35479eaa2",
                "688d23a2ed3c969c8d369927685812a799e2fff6be53d6e0985ae4e759cc8e55",
            }:
                raise ValueError("Unknown NS20 workload")
            # Replace only the disposable 19cf7ca browser driver. The application stays untouched.
            (root / "control" / SPEC).write_bytes(data)
        else:
            if data != (runner.ROOT / name).read_bytes():
                raise ValueError(f"Different observer: {name}")
            save(root / "control" / name, data)
    return {**sources, "observer_sha256": observers}


def execute(cmd, cwd, env, log):
    with log.open("xb") as stream:
        subprocess.run(cmd, cwd=cwd, env=env, stdout=stream, stderr=subprocess.STDOUT, check=True)


def collect(root, output, candidate):
    # Windows 3.10 needs the OS root to initialize its randomness provider.
    # Do not carry hash seeds, user profiles or other caller state into either role.
    keep = ("PATH", "SYSTEMROOT", "UV_CACHE_DIR", "NPM_CONFIG_CACHE", "PLAYWRIGHT_BROWSERS_PATH", "LANG")
    env = {name: os.environ[name] for name in keep if name in os.environ}
    cache = Path.home() / ".cache"
    env.setdefault("UV_CACHE_DIR", str(cache / "uv"))
    env.setdefault("NPM_CONFIG_CACHE", str(Path.home() / ".npm"))
    env.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(cache / "ms-playwright"))
    env.update(
        KRELLBOT_ENABLE_LIVE="0",
        PYTHON_KEYRING_BACKEND="tests.fakes.fake_keyring.FakeKeyring",
        UV_OFFLINE="1",
        UV_NO_SYNC="1",
    )
    environments = {}
    for role in ROLES:
        home = root / f"{role}-home"
        scratch = root / f"{role}-tmp"
        home.mkdir(mode=0o700)
        scratch.mkdir(mode=0o700)
        # tempfile and Node's os.tmpdir must stay on the selected volume.
        # Keep scratch outside the Git trees and separate across populations.
        environments[role] = dict(
            env, HOME=str(home), KRELLBOT_HOME=str(home), TMPDIR=str(scratch), TMP=str(scratch), TEMP=str(scratch)
        )

    def step(role, command, cwd, filename):
        log = output / filename
        try:
            execute(command, cwd, environments[role], log)
        except (subprocess.CalledProcessError, OSError) as failure:
            # A launch failure can precede log creation. Never mask the
            # subprocess error or invent the digest of an empty log.
            # A command that never started has no return code.
            try:
                log_digest = checksum(log.read_bytes())
            except OSError:
                log_digest = None
            record = {
                "format": "krellbot.ns20-incomplete.v1",
                "control": CONTROL,
                "candidate": candidate,
                "log": filename,
                "log_sha256": log_digest,
                "returncode": getattr(failure, "returncode", None),
            }
            save(output / "failure.json", (json.dumps(record, indent=2) + "\n").encode())
            raise

    for role in ROLES:
        tree = root / role
        step(role, ["uv", "sync", "--frozen", "--group", "dev", "--python", "3.13"], tree, f"{role}-uv.log")
        npm = ["npm", "ci", "--offline", "--include=dev", "--no-audit", "--no-fund"]
        step(role, npm, tree / "frontend", f"{role}-npm.log")
    for role in ROLES:
        tree = root / role
        command = [str(tree / ".venv/bin/python"), "-m", "bench.runner", str(output / f"{role}.json")]
        if role == "candidate":
            command.extend(["--against", str(output / "control.json")])
        step(role, command, tree, f"{role}.log")


def validate(doc, revision, *, stages):
    if doc["revision"] != revision or doc["workload"] != runner.WORKLOAD or doc["schema_version"] != 1:
        raise ValueError("Different revision, schema or workload")
    for row in doc["runs"]:
        if type(row["pair"]) is not int or (row["node"], row["browser"]) != (
            doc["machine"]["node"],
            doc["machine"]["chromium"],
        ):
            raise ValueError("Invalid sample number or changed runtime")
        if stages:
            parts = row.get("stages_ms")
            total = row.get("first_summary_ms")
            if (
                not isinstance(parts, dict)
                or parts.keys() != STAGES
                or any(type(x) not in (int, float) or not math.isfinite(x) or x < 0 for x in (*parts.values(), total))
                or not 0 < total <= row["run_ms"]
                or abs(sum(parts.values()) - total) > 0.01
            ):
                raise ValueError("Missing or inconsistent stage timings")
    computed = runner.summary(doc["runs"])
    if doc["summary"] != computed:
        raise ValueError("Stored summary disagrees with samples")
    return computed


def run(output: Path, candidate: str, *, bundle: Path | None = None, dry_run: Path | None = None):
    if not re.fullmatch("[0-9a-f]{40}", candidate) or candidate == CONTROL:
        raise ValueError("Supply the full integrated candidate commit")
    if (bundle or dry_run) and candidate != REHEARSAL:
        raise ValueError("This archive is for the 10f154fd rehearsal only")
    reference = pinned(runner.ROOT / "bench/baseline.json", BASELINE)
    archived = pinned(dry_run, ARCHIVE) if dry_run else None
    output = output.absolute()
    output.mkdir(mode=0o700)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        sources = restore(root, candidate, bundle)
        if archived:
            save(output / "control.json", reference)
            save(output / "candidate.json", archived)
        else:
            collect(root, output, candidate)

    report = {
        "format": "krellbot.ns20-comparison.v1",
        "mode": "historical-dry-run" if archived else "fresh",
        "host_confirmation_required": True,
        "workload": runner.WORKLOAD,
        "sources": sources,
    }
    docs = {}
    pins = json.loads(reference)["runs"][0]
    for role, revision in zip(ROLES, (CONTROL, candidate)):
        data = (output / f"{role}.json").read_bytes()
        if not archived:
            lines = (output / f"{role}.log").read_bytes().splitlines()
            prefix = b"[bench-evidence] "
            links = [json.loads(line[len(prefix) :])["artifact_sha256"] for line in lines if line.startswith(prefix)]
            if links != [checksum(data)]:
                raise ValueError("Result differs from its collection log")
        docs[role] = json.loads(data)
        # The archived 19cf7ca control predates stage instrumentation.
        summary = validate(docs[role], revision, stages=not archived or role == "candidate")
        report[role] = {"revision": revision, "artifact_sha256": checksum(data), "summary": summary}

    runner.matching_evidence([pins, docs["control"]["runs"][0]])
    runner.verify(docs["candidate"], docs["control"])
    report["machine_sha256"] = docs["candidate"]["machine_sha256"]
    report["simulation"] = {k: v for k, v in pins.items() if k.endswith("_sha256")}
    report["reduction_pct"] = {
        state: round(100 * (1 - report["candidate"]["summary"][state]["median_ms"] / base["median_ms"]), 2)
        for state, base in report["control"]["summary"].items()
    }
    data = (json.dumps(report, indent=2, allow_nan=False) + "\n").encode()
    save(output / "comparison.json", data)
    print(report["mode"], "comparison passed, report SHA-256", checksum(data))
    print(
        json.dumps(report["reduction_pct"]), "percent lower median. Fixed-host status requires separate confirmation."
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New private directory under an existing parent")
    parser.add_argument("--candidate", required=True, help="Trusted integrated commit, 40 lowercase hex characters")
    parser.add_argument("--bundle", type=Path, help="Verified local check-10f154fd.bundle for the rehearsal snapshot")
    parser.add_argument("--dry-run", type=Path, help="Recheck the archived 10f154fd.json without measuring")
    run(**vars(parser.parse_args()))
