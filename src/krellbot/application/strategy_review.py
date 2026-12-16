"""Private, local operator decisions. A review never changes the deployment."""

import hashlib
import json
import re
import time
import unicodedata
from pathlib import Path

from krellbot.application.paper_replay_compare import (
    REPLAY_VENUES,
    STATUS_COMPARED,
    _paper_arm,
    project_replay_compare,
)
from krellbot.paths import atomic_write
from krellbot.run.lock import TickLock

_SHA = re.compile(r"[a-f0-9]{64}")
_PAIR = re.compile(r"[A-Z0-9][A-Z0-9-]{2,23}")
_DECISIONS = ("keep", "pause_entries", "retire")


class StaleReview(Exception):
    """Identity changed, deployment busy, or evidence unavailable."""


def valid_market(venue: str, pair: str) -> bool:
    return venue in REPLAY_VENUES and bool(_PAIR.fullmatch(pair))


def valid_decision(review_key, decision, reason) -> bool:
    return bool(
        _SHA.fullmatch(review_key)
        and decision in _DECISIONS
        and reason.strip()
        and len(reason) <= 600
        and all(unicodedata.category(c) not in ("Cc", "Cs") for c in reason)
    )


def _encode(data: dict) -> bytes:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _history(path: Path, identity: dict) -> list:
    try:
        data = json.loads(path.read_bytes())
    except FileNotFoundError:
        return []
    if data["identity"] != identity or not isinstance(data["history"], list):
        raise StaleReview
    for entry in data["history"]:
        if (
            set(entry) != {"run_id", "recorded_ms", "review_key", "decision", "reason"}
            or type(entry["recorded_ms"]) is not int
            or entry["recorded_ms"] <= 0
            or (entry["run_id"] is not None and not _SHA.fullmatch(entry["run_id"]))
            or not valid_decision(entry["review_key"], entry["decision"], entry["reason"])
        ):
            raise StaleReview
    return data["history"]


def review(home: Path, venue: str, pair: str, runs: list, summary, *, choice: dict | None = None) -> dict:
    """Read the current evidence, then optionally append to the matching local log."""
    if not valid_market(venue, pair):
        raise ValueError
    armed = _paper_arm(home, venue, pair)
    if armed is None:
        raise StaleReview
    evidence = project_replay_compare(home, venue=venue, pair=pair, read_runs=lambda: runs)
    if not evidence or evidence["status"] != STATUS_COMPARED or _paper_arm(home, venue, pair) != armed:
        raise StaleReview
    sha = evidence["replay"]["pack_sha256"]
    if not _SHA.fullmatch(sha):
        raise StaleReview
    identity = {"venue": venue, "pair": pair, "pack_sha256": sha}
    path = home / "strategy-reviews" / sha / f"{venue}-{pair}.json"
    link = evidence["research_run"]
    expected = summary(runs, link) if link else None
    run_id = link["run_id"] if expected else None
    body = {
        **identity,
        "run_id": run_id,
        "expected": expected,
        "observed": evidence["counts"],
        "window": evidence["window"],
        "data_manifest_sha256": evidence["replay"]["data_manifest_sha256"],
    }
    key = hashlib.sha256(_encode({**body, "arm_id": armed.arm_id, "file_sha": armed.pack_sha256})).hexdigest()
    if choice is None:
        history = _history(path, identity)
    else:
        if not valid_decision(**choice) or key != choice["review_key"]:
            raise StaleReview
        # Keep expensive replay outside the deployment lock. A review is of
        # the displayed evidence window, even if another bar arrives later.
        with TickLock(home, venue) as acquired:
            if (
                not acquired
                or _paper_arm(home, venue, pair) != armed
                or hashlib.sha256(Path(armed.pack_path).read_bytes()).hexdigest() != armed.pack_sha256
            ):
                raise StaleReview
            history = _history(path, identity)
            history.append(
                {
                    **choice,
                    "run_id": run_id,
                    "reason": choice["reason"].strip(),
                    "recorded_ms": time.time_ns() // 1_000_000,
                }
            )
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            atomic_write(path, _encode({"identity": identity, "history": history}))
    return {**body, "review_key": key, "history": history}
