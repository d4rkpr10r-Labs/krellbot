"""Seeded diagnostics over stored evidence. No strategy evaluation or data retrieval."""

import hashlib
import json
import random
import re
from collections.abc import Callable
from decimal import Context, Decimal, localcontext

DRAWS = 1024
MODEL = "backtest_resampling_v1"


def _money(value: str) -> Decimal:
    if not isinstance(value, str) or len(value) > 160 or not re.fullmatch(r"-?[0-9]+(?:\.[0-9]+)?", value):
        raise ValueError("Unusable trade amount")
    return Decimal(value)


def _drawdown(sequence: list[Decimal]) -> Decimal:
    peak = total = worst = Decimal(0)
    for change in sequence:
        total += change
        if total > peak:
            peak = total
        elif peak - total > worst:
            worst = peak - total
    return worst


def _entry_rule(trace: list, seed: int) -> dict | None:
    """One-sided circular test for next observed bar close > open after an entry target."""
    signals, up = [], []
    for i, row in enumerate(trace[:-1]):
        if row["warmup"] is True:
            continue
        reason = row["target"]["reason"]
        following = trace[i + 1]["input"]
        if row["warmup"] is not False or reason not in ("entry", "flat", "exit"):
            return None
        prices = [Decimal(str(following[k])) for k in ("open", "close")]
        if not all(p.is_finite() and p > 0 for p in prices):
            return None
        signals.append("1" if reason == "entry" else "0")
        up.append("1" if prices[1] > prices[0] else "0")
    n = len(signals)
    events = signals.count("1")
    if events in (0, n) or up.count("1") in (0, n):
        return None
    entries = int("".join(signals), 2)
    # Concatenating the mask with itself makes each shift wrap at n.
    outcomes = int("".join(up), 2)
    doubled = outcomes | (outcomes << n)
    hits = (entries & outcomes).bit_count()
    shifts = range(n) if n <= DRAWS else [0, *random.Random(seed).sample(range(1, n), DRAWS - 1)]
    extreme = sum(((doubled >> offset) & entries).bit_count() >= hits for offset in shifts)
    return {
        "observations": n,
        "events": events,
        "hits": hits,
        "up_bars": outcomes.bit_count(),
        "extreme": extreme,
        "shifts": len(shifts),
        "p": format(Decimal(extreme) / len(shifts), "f"),
    }


def inputs_sha256(trades: list | None, trace: list) -> str:
    """Hash canonical [trades, trace] in blocks without a second full trace in memory."""
    digest = hashlib.sha256(b"[")

    def rows(values):
        if values is None:
            digest.update(b"null")
            return
        digest.update(b"[")
        for start in range(0, len(values), 512):
            if start:
                digest.update(b",")
            block = json.dumps(values[start : start + 512], sort_keys=True, separators=(",", ":"), allow_nan=False)
            digest.update(block[1:-1].encode())
        digest.update(b"]")

    rows(trades)
    digest.update(b",")
    rows(trace)
    digest.update(b"]")
    return digest.hexdigest()


def completed_inputs(outcome: object) -> str | None:
    """An optional study must never invalidate a completed backtest."""
    if not isinstance(outcome, dict) or outcome.get("ok") is not True:
        return None
    analytics, trace = outcome.get("analytics"), outcome.get("trace")
    if not isinstance(analytics, dict) or not isinstance(trace, list):
        return None
    try:
        trades = analytics["trades"]
        return inputs_sha256(trades, trace) if trades is None or isinstance(trades, list) else None
    except Exception:  # noqa: BLE001 — without a digest only the study is withheld
        return None


def study_binding(job_id: str, run_id: str, receipt: str, inputs: str) -> bytes:
    """Local file integrity only. The portable study hash remains independent of job identity."""
    fields = ["study_evidence_v1", job_id, run_id, receipt, inputs]
    return hashlib.sha256(json.dumps(fields, separators=(",", ":")).encode()).hexdigest().encode("ascii")


def resample(trades: list | None, trace: list, seed: int, *, verify: Callable[[str], bool] | None = None) -> dict:
    """Preserve the original amounts, including fees. Use separate random streams per statistic."""
    n = None if trades is None else len(trades)
    inputs = inputs_sha256(trades, trace)
    if verify is not None and not verify(inputs):
        raise ValueError("Unverified study inputs")
    with localcontext(Context(prec=28)):
        report = {
            "model": MODEL,
            "seed": seed,
            "inputs_sha256": inputs,
            "trade_count": n,
            "draws": DRAWS,
            "entry_rule": _entry_rule(trace, seed),
            "monte_carlo": None,
            "bootstrap": None,
        }
        if n is None or n < 2:
            return report
        pnl = [_money(t["net_pnl"]) for t in trades]
        returns = [_money(t["return_pct"]) for t in trades]
        observed = _drawdown(pnl)
        losses, means = [], []
        shuffle = random.Random(seed + 2**32).shuffle
        choose = random.Random(seed + 2**33).choice
        for _ in range(DRAWS):
            shuffle(pnl)
            losses.append(_drawdown(pnl))
            means.append(sum(choose(returns) for _ in range(n)) / n)
        losses.sort()
        means.sort()
        # Empirical nearest ranks at 95%, 2.5% and 97.5%.
        report["monte_carlo"] = {
            "observed_loss": format(observed, "f"),
            "p95_loss": format(losses[(95 * DRAWS - 1) // 100], "f"),
        }
        report["bootstrap"] = {
            "lower_pct": format(means[(DRAWS - 1) // 40], "f"),
            "upper_pct": format(means[(39 * DRAWS - 1) // 40], "f"),
        }
        return report
