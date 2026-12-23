"""Summarize currently registered arms and retained buys across generations."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from krellbot import secrets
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
    # Only a known venue names a paper wallet. Other run/paper-*.json files, such
    # as the paper loss settings, are not venue state. A wallet that exists but
    # cannot be read fails the report: it never counts as no activity.
    for venue in sorted(secrets.VENUES):
        try:
            state = json.loads((home / "run" / f"paper-{venue}.json").read_bytes())
        except FileNotFoundError:
            continue
        fills = state["recent_fills"]
        if not isinstance(fills, list):
            raise TypeError("unreadable_paper_fills")
        for fill in fills:
            if fill["side"] == "buy" and isinstance(fill["pair"], str) and fill["pair"]:
                counts[venue, fill["pair"]] += 1
            elif fill["side"] != "sell":
                raise ValueError("unreadable_paper_fills")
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
