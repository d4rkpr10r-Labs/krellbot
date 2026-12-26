"""Summarize currently registered arms and retained buys across generations."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from krellbot.config import load_config
from krellbot.domain.event_prices import intent_is_buy
from krellbot.pack.venue_registry import paper_venues

from . import live_gate, paper
from .exposure import event_allocations
from .strategy import _read_regular_file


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
    # cannot be read fails the report: it never counts as no activity. It is
    # read as the tick reads it: a regular file within the tick's size limit,
    # never waiting on a pipe or a device.
    for venue in sorted(paper_venues(2)):
        path = home / "run" / f"paper-{venue}.json"
        if not path.exists():
            continue
        raw = _read_regular_file(path, paper._MAX_PAPER_WALLET_BYTES)
        if raw is None:
            raise ValueError("unreadable_paper_wallet")
        try:
            state = json.loads(raw.decode("utf-8"))
        except RecursionError as exc:
            raise ValueError("unreadable_paper_wallet") from exc
        fills = state["recent_fills"]
        if not isinstance(fills, list):
            raise TypeError("unreadable_paper_fills")
        for fill in fills:
            if fill["side"] == "buy" and isinstance(fill["pair"], str) and fill["pair"]:
                counts[venue, fill["pair"]] += 1
            elif fill["side"] != "sell":
                raise ValueError("unreadable_paper_fills")
    # Prediction history is read the way exposure reads it, so a lost store, a
    # lost run table or ledger buys without their run fail the report.
    for run, allocation in event_allocations(home):
        active = run["state"] != "stopped"
        arms += active
        buys = sum(len(order["fills"]) for order in allocation["orders"] if intent_is_buy(order["intent"]))
        if buys or active:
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
