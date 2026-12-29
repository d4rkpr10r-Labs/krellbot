"""Summarize currently registered arms, retained buys across generations and what forward accounts hold now."""

from __future__ import annotations

import json
import os
from collections import Counter
from decimal import Decimal
from pathlib import Path

from krellbot.config import load_config
from krellbot.domain.event_prices import intent_is_buy
from krellbot.pack.venue_registry import paper_venues

from . import forward, forward_maker, live_gate, paper
from .exposure import event_allocations
from .strategy import _read_regular_file


def _load(home: Path, name: str):
    """An account file's head and body, read with every check its own commands make.

    A revision's commands never read a market's maker account: for one, ``forward._load`` answers not found, and the
    maker commands' own read decides.
    """
    try:
        return forward._load(home, name)
    except forward.Refusal as exc:
        if exc.code != "forward_account_not_found":
            raise
    return forward_maker._load(home, name)


def _forward_accounts(home: Path) -> list[dict]:
    """Each forward paper account that still holds something or holds cash back for a resting buy.

    Every account file is read as the account's own commands read it, with no lock and no replay. One that fails
    any check fails the report: it never counts as an account that holds nothing. Its amounts are the exact strings
    its head records for paper risk. Prices, costs and results are left out.
    """
    root = home / "run" / "forward-v1"
    try:
        names = sorted(os.listdir(root))
    except FileNotFoundError:
        return []
    rows = []
    for name in names:
        if not forward._NAME.fullmatch(name):
            continue  # A step's candidate and other files beside the accounts are no accounts.
        try:
            head, body = _load(home, name[: -len(".json")])
        except forward.Refusal as exc:
            raise ValueError("unreadable_forward_account") from exc
        pool = head["pool"]
        if not pool["positions"] and not Decimal(pool["reserved"]):
            continue
        maker = head["kind"] == "maker"
        rows.append(
            {
                "kind": head["kind"],
                "venue": pool["venue"],
                # A maker account quotes the one pair it started with. Its held-back cash is its resting bid's.
                "markets": [body["market"]["pair"]] if maker else sorted(forward._markets(body["tape"])),
                "status": forward._status(body, pool),
                "holdings": [
                    {"market": row["market"], "asset": row["side"], "quantity": row["quantity"]}
                    for row in pool["positions"]
                ],
                "currency": pool["currency"],
                "reserved": pool["reserved"],
            }
        )
    return rows


def committed(home: Path) -> dict:
    """Include active paper arms, known buys and forward accounts with something committed. Never query providers.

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
        # Only an absent directory entry means no wallet. Let the bounded
        # reader follow links and reject dangling or looping targets.
        try:
            path.lstat()
        except FileNotFoundError:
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
    accounts = _forward_accounts(home)
    if live_gate.freeze_state(home) != freeze:
        raise live_gate.EntryFrozen("freeze_changed")
    report = {
        "generation": freeze.generation,
        "arms": arms,
        "markets": [
            {"venue": venue, "market": market, "buy_fills": count} for (venue, market), count in sorted(counts.items())
        ],
    }
    # Without such an account the answer is exactly the one before forward accounts existed.
    if accounts:
        report["forward"] = accounts
    return report
