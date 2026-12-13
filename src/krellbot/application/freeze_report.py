"""Summarize currently registered arms and retained buys across generations."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from krellbot.config import load_config

from . import live_gate
from .prediction_runs import PredictionRuns


def committed(home: Path) -> dict:
    """Include active paper arms and known buys only. Never query providers.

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
    for path in sorted((home / "run").glob("paper-*.json")):
        venue = path.stem.removeprefix("paper-")
        state = json.loads(path.read_bytes())
        for fill in state["recent_fills"]:
            if fill["side"] == "buy":
                counts[venue, fill["pair"]] += 1
    for run in PredictionRuns(home, {}).status()["runs"]:
        if run["state"] != "stopped":
            arms += 1
        buys = sum(len(order["fills"]) for order in run["account"]["orders"] if order["intent"].startswith("buy_"))
        if buys or run["state"] != "stopped":
            counts[run["provider"], run["market_id"]] += buys
    if live_gate.freeze_state(home) != freeze:
        raise live_gate.EntryFrozen("freeze_changed")
    return {
        "generation": freeze.generation,
        "arms": arms,
        "markets": [
            {"venue": venue, "market": market, "buy_fills": count} for (venue, market), count in sorted(counts.items())
        ],
    }
