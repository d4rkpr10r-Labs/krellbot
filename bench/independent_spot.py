"""Portable, standard-library-only reference interpreter for the published SMA2 tape."""

from __future__ import annotations

import csv
import hashlib
import json
from decimal import ROUND_DOWN, Context, Decimal, localcontext
from pathlib import Path


def fingerprint(value):
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode()).hexdigest()


WORKLOAD = "0e86c051403cf3c2bb1bc277292d87f54822230089d479de8dbc73c32eb42709"


def replay(directory):
    """Simulate this single specification. Refuse any other tape or strategy."""
    spec = json.loads((directory / "strategy.json").read_bytes())
    terms = json.loads((directory / "scenario.json").read_bytes())
    bars = (directory / "hourly.csv").read_bytes()
    if fingerprint({"pack": spec, "scenario": terms, "csv_sha256": hashlib.sha256(bars).hexdigest()}) != WORKLOAD:
        raise ValueError("Unknown conformance workload")
    with localcontext(Context(prec=40)):
        return _run(list(csv.DictReader(bars.decode().splitlines())), terms)


def _run(bars, terms):
    balance = Decimal(terms["starting_cash"])
    slip = Decimal(terms["slippage_bps"]) / 10000 * Decimal(str(terms["slippage_mult"]))
    shares = Decimal(0)
    previous = previous_mean = stop = queued = None
    events, decisions, ledger, fills = [], [], [], {}

    for bar in bars:
        timestamp = int(bar["ts_ms"])
        opening, low, close = (Decimal(bar[key]) for key in ("open", "low", "close"))

        def transact(buy, base, stopped=False, *, timestamp=timestamp):
            nonlocal balance, shares
            price = base * (1 + slip if buy else 1 - slip)
            per_unit = price * (1 + Decimal(terms["fee_bps"]) / 10000)
            quantity = (balance / per_unit).quantize(Decimal("1e-8"), rounding=ROUND_DOWN) if buy else shares
            notional = price * quantity
            fee = notional * terms["fee_bps"] / 10000
            balance += (-notional if buy else notional) - fee
            shares = quantity if buy else Decimal(0)
            fills.setdefault(str(timestamp), []).append(
                {
                    "side": "buy" if buy else "sell",
                    "price": str(price),
                    "qty": str(quantity),
                    "fee": str(fee),
                    "is_stop": stopped,
                }
            )

        # A carried stop has precedence over a queued sale. A new purchase
        # activates its own stop before the end of this same candle.
        if queued == "buy":
            transact(True, opening)
        stopped = shares > 0 and stop is not None and low <= stop
        if stopped:
            transact(False, min(stop, opening), True)
        elif queued == "sell":
            transact(False, opening)
        queued = None

        mean = (previous + close) / 2 if previous is not None else None
        ready = previous_mean is not None
        enter = ready and previous <= previous_mean and close > mean
        exit_signal = ready and previous >= previous_mean and close < mean
        reason = "entry" if enter else "exit" if exit_signal else "warmup" if mean is None else "flat"
        trigger = close * Decimal("0.9") if enter else None
        if not stopped and enter and not shares:
            queued, stop = "buy", trigger
        elif not stopped and exit_signal and shares:
            queued = "sell"

        current = float(mean) if mean is not None else None
        rules = []
        for path, op, result in (("entry", "crosses_above", enter), ("exit", "crosses_below", exit_signal)):
            rules.append(
                {
                    "path": path,
                    "outcome": result if ready else "unknown",
                    "operands": {
                        "left": "close",
                        "op": op,
                        "right": "sma2",
                        "left_value": float(close),
                        "right_value": current,
                    },
                }
            )
        events.append(
            {
                "bar_ts": timestamp,
                "warmup": mean is None,
                "input": {key: timestamp if key == "ts_ms" else float(value) for key, value in bar.items()},
                "indicators": {"sma2": current},
                "conditions": rules,
                "target": {"long": enter, "reason": reason, "stop_price": float(trigger) if enter else None},
            }
        )
        decisions.append([timestamp, enter, reason, str(trigger) if enter else None])
        ledger.append([timestamp, str(balance), str(shares), str(balance + shares * close)])
        previous, previous_mean = close, mean
    return {"events": events, "decisions": decisions, "ledger": ledger, "fills": fills}


def evidence(directory):
    run = replay(directory)
    return {
        "workload_sha256": WORKLOAD,
        "event_count": len(run["events"]),
        "fill_count": sum(map(len, run["fills"].values())),
        "ordered_event_sha256": fingerprint(run["events"]),
        "ordered_decision_sha256": fingerprint(run["decisions"]),
        "cash_history_sha256": fingerprint(run["ledger"]),
        "final_ledger_sha256": fingerprint(run["ledger"][-1][1:]),
        "fills_sha256": fingerprint(run["fills"]),
    }


if __name__ == "__main__":
    print(json.dumps(evidence(Path(__file__).resolve().parent / "tapes" / "spot-v1"), indent=2))
