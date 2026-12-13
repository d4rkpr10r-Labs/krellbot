"""Pure spot entry locks evaluated on completed, fee-inclusive round trips."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Context, Decimal, localcontext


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


def unknown():
    return {"version": 1, "status": "unknown", "reason": "protection_unavailable", "locks": []}


def assess(rules: dict, trades: list[Close], *, bar_ms: int, period_ms: int, capital: Decimal) -> dict:
    """The close and the following N complete bars are protected. No timer runs on reads."""
    if capital is None or not capital.is_finite() or capital <= 0 or (trades and trades[-1].at_ms > bar_ms):
        return unknown()
    locks = []
    if trades:
        with localcontext(Context(prec=60)):
            for name in ("cooldown", "stoploss_guard", "drawdown_lock", "low_profit_lock"):
                if name not in rules:
                    continue
                rule = rules[name]
                until = trades[-1].at_ms + (int(rule["lock_bars"]) + 1) * period_ms
                if bar_ms < until and _trigger(name, rule, trades, capital):
                    locks.append({"rule": name, "resume_ms": until})
    return {
        "version": 1,
        "status": "locked" if locks else "clear",
        "reason": locks[0]["rule"] if locks else None,
        "locks": locks,
    }
