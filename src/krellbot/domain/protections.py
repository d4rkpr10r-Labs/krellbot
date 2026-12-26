"""Pure spot entry locks evaluated on completed, fee-inclusive round trips."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Context, Decimal, localcontext

# The rules cannot be evaluated (a live arm keeps no history, the capital or the pack is unusable): entries are
# held, and nothing locks on a timer.
UNAVAILABLE = "protection_unavailable"
# A position returned to zero but its trade's result cannot be established from the records.
UNVERIFIED = "closed_trade_unverified"
# A store the rules read cannot be read at all right now.
UNREADABLE = "protection_state_unreadable"

_RULES = ("cooldown", "stoploss_guard", "drawdown_lock", "low_profit_lock")


@dataclass(frozen=True)
class Close:
    at_ms: int
    net: Decimal
    stopped: bool


def _trigger(name, rule, trades, capital):
    if name == "cooldown":
        return True
    count = int(rule["trades"])
    window = trades[-count:]
    if name == "stoploss_guard":
        return sum(t.stopped for t in window) >= rule["stops"]
    if name == "low_profit_lock":
        return len(window) == count and sum(t.net for t in window) * 10000 < capital * int(rule["min_profit_bps"])
    if name == "drawdown_lock":
        # Peak of closed-trade equity to the latest close, in units of starting capital.
        total = peak = Decimal(0)
        for trade in window:
            total += trade.net
            peak = max(peak, total)
        return (peak - total) * 10000 >= capital * int(rule["max_drawdown_bps"])
    raise ValueError("unsupported protection")


def unknown(reason: str = UNAVAILABLE):
    return {"version": 1, "status": "unknown", "reason": reason, "locks": []}


def assess(
    rules: dict,
    trades: list[Close],
    *,
    bar_ms: int,
    period_ms: int,
    capital: Decimal,
    unverified: Iterable[int] = (),
) -> dict:
    """The close and the following N complete bars are protected. No timer runs on reads.

    ``unverified`` holds the times of closes whose result is not known. Each
    locks every configured rule for that rule's own ``lock_bars`` from the
    latest of them, under ``UNVERIFIED``, and none of them is ever counted
    in a rule's trade window: once their locks end, the clean trades in
    ``trades`` decide alone.
    """
    unverified = list(unverified)
    latest = max([*unverified, *(trade.at_ms for trade in trades[-1:])], default=None)
    if capital is None or not capital.is_finite() or capital <= 0 or (latest is not None and latest > bar_ms):
        return unknown()
    locks = []
    with localcontext(Context(prec=60)):
        if unverified:
            since = max(unverified)
            for name in _RULES:
                if name in rules:
                    until = since + (int(rules[name]["lock_bars"]) + 1) * period_ms
                    if bar_ms < until:
                        locks.append({"rule": name, "resume_ms": until, "reason": UNVERIFIED})
        if trades:
            for name in _RULES:
                if name not in rules:
                    continue
                rule = rules[name]
                until = trades[-1].at_ms + (int(rule["lock_bars"]) + 1) * period_ms
                if bar_ms < until and _trigger(name, rule, trades, capital):
                    locks.append({"rule": name, "resume_ms": until})
    return {
        "version": 1,
        "status": "locked" if locks else "clear",
        "reason": locks[0].get("reason", locks[0]["rule"]) if locks else None,
        "locks": locks,
    }
