"""Summarize currently registered arms and retained buys across generations."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from krellbot.config import load_config
from krellbot.pack.venue_registry import paper_venues

from . import forward, forward_maker, live_gate
from .prediction_runs import PredictionRuns


def _ledgers(root: Path) -> list[Path]:
    """Only a never-created store can safely be treated as empty on a read error."""
    try:
        paths = sorted(root.iterdir())
    except FileNotFoundError:
        if root.is_symlink():
            raise
        return []
    return [path for path in paths if path.name.lower().endswith(".json")]


def _accounts(home):
    """Read only retained entry fills. A short cover is an exit, even when it is a buy."""
    for path in _ledgers(forward._root(home)):
        row, receipt = forward._load(path)
        result, tape = row["result"], row["tape"]
        kind = "margin" if "marks" in tape else "basket" if "series" in tape else "grid"
        fills = result["fills"]
        count = (
            sum(f["reason"] == "entry" for f in fills) if kind == "margin" else sum(f["side"] == "buy" for f in fills)
        )
        yield {
            "account_id": path.stem,
            "kind": kind,
            "venue": tape["venue"],
            "markets": sorted(tape["series"]) if kind == "basket" else [tape["pair"]],
            "state": forward._view(row, receipt)["status"],
            "direction": result["side"] if kind == "margin" else "long",
            "entry_fills": count,
        }
    for path in _ledgers(home / "run" / "maker-v1"):
        steps = forward_maker._load(path)["steps"]
        current = steps[-1]
        yield {
            "account_id": path.stem,
            "kind": "maker",
            "venue": current["market"]["venue"],
            "markets": [current["market"]["pair"]],
            "state": current["status"],
            "direction": "long",
            "entry_fills": sum(f["side"] == "buy" for step in steps for f in step["fills"]),
        }


def committed(home: Path) -> dict:
    """Include registered arms, known buys and forward accounts. Never query providers.

    Check the generation on both sides of the read instead of blocking a
    release on ledger I/O. A release, even followed by another freeze, makes
    this view obsolete.
    """
    freeze = live_gate.freeze_state(home)
    if not freeze.engaged or freeze.generation is None:
        raise live_gate.EntryFrozen("freeze_changed")
    counts: Counter[tuple[str, str]] = Counter()
    arms = 0
    config = load_config(home)
    if config.loaded is None or config.unread or not isinstance(config.loaded.raw.get("armed", []), list):
        raise ValueError("unreadable_paper_arms")
    for arm in config.armed:
        if arm.mode == "paper":
            counts[arm.venue, arm.pair] += 0
            arms += 1
    # A configured loss policy also lives under paper-*.json.
    for venue in sorted(paper_venues(2)):
        path = home / "run" / f"paper-{venue}.json"
        try:
            state = json.loads(path.read_bytes())
        except FileNotFoundError:
            continue
        for fill in state["recent_fills"]:
            if fill["side"] == "buy":
                counts[venue, fill["pair"]] += 1
    for run in PredictionRuns(home, {}).status()["runs"]:
        if run["state"] != "stopped":
            arms += 1
        buys = sum(len(order["fills"]) for order in run["account"]["orders"] if order["intent"].startswith("buy_"))
        if buys or run["state"] != "stopped":
            counts[run["provider"], run["market_id"]] += buys
    try:
        accounts = list(_accounts(home))
    except (IndexError, RecursionError) as exc:
        raise ValueError("unreadable_forward_ledger") from exc
    if live_gate.freeze_state(home) != freeze:
        raise live_gate.EntryFrozen("freeze_changed")
    return {
        "generation": freeze.generation,
        "arms": arms,
        "forward": accounts,
        "markets": [
            {"venue": venue, "market": market, "buy_fills": count} for (venue, market), count in sorted(counts.items())
        ],
    }
