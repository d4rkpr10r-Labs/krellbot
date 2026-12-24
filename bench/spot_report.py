"""Run both public spot interpreters before timing Krellbot on the identical tape."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
from pathlib import Path

from bench import conformance, tape
from bench.runner import ROOT, digest, fingerprint

FORMAT = "krellbot.spot-execution.v1"


def revision():
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()


def check_proof(proof):
    if not isinstance(proof, dict) or proof.get("format") != "krellbot.cross-engine.v1":
        raise ValueError("Missing conformance evidence")
    verified = conformance.compare(proof.get("native"), proof.get("independent"))
    if verified["state"] != "conformant" or digest(verified) != digest(proof):
        raise ValueError("Invalid conformance evidence")
    return verified["native"]


def validate(result):
    """Recheck the portable proof and the complete native timing report together."""
    commit = result.get("revision")
    if result.get("format") != FORMAT or not isinstance(commit, str) or not re.fullmatch("[0-9a-f]{40}", commit):
        raise ValueError("Missing spot execution identity")
    expected = check_proof(result.get("conformance"))
    timed = result.get("timing")
    if not isinstance(timed, dict) or timed.get("revision") != commit:
        raise ValueError("Different timing revision")
    if result.get("machine_sha256") != digest(timed.get("machine")):
        raise ValueError("Different timing machine")
    tape.validate(timed)
    for row in timed["runs"]:
        if digest({key: row.get(key) for key in expected}) != digest(expected):
            raise ValueError("Timing does not match the conformance evidence")


def report():
    commit = revision()
    runtime = {"node": "unused", "browser": "unused"}
    machine = digest(fingerprint(runtime))
    proof = conformance.report()
    check_proof(proof)
    timed = tape.report(commit)
    if revision() != commit or digest(fingerprint(runtime)) != machine:
        raise ValueError("Revision or machine changed during execution")
    result = {
        "format": FORMAT,
        "revision": commit,
        "machine_sha256": machine,
        "conformance": proof,
        "timing": timed,
    }
    validate(result)
    return result


def write(output):
    value = report()
    with output.open("x", encoding="utf-8") as stream:
        stream.write(json.dumps(value, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    write(parser.parse_args().output)
