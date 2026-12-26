"""Require a scheduler receipt written after the inspected container started."""

import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path


def start_ns(started: str) -> int:
    # Docker StartedAt is UTC RFC3339Nano. Keep all nine fractional digits.
    match = re.fullmatch(r"([0-9-]+T[0-9:]+)(?:\.([0-9]{1,9}))?Z", started)
    if not match:
        raise ValueError("Invalid scheduler start timestamp")
    seconds = int(datetime.fromisoformat(match[1] + "+00:00").timestamp())
    return seconds * 10**9 + int((match[2] or "").ljust(9, "0"))


def ready(path: Path, started: int, now: int) -> bool:
    try:
        # Read the timestamp and contents from the same inode across atomic replacements.
        with path.open(encoding="utf-8") as stream:
            modified = os.fstat(stream.fileno()).st_mtime_ns
            beat = json.load(stream)
    except (OSError, ValueError):
        return False
    if not isinstance(beat, dict) or beat.get("kind") != "container":
        return False
    updated = beat.get("updated_at")
    return (
        type(updated) is int
        and started < modified <= now
        and started // 10**9 <= updated <= now // 10**9
        and now // 10**9 - updated < 7200
    )


if __name__ == "__main__":
    start = start_ns(sys.argv[1])
    for _ in range(30):
        if ready(Path("/data/service/scheduler_heartbeat.json"), start, time.time_ns()):
            break
        time.sleep(1)
    else:
        sys.exit("No fresh scheduler heartbeat since container startup")
