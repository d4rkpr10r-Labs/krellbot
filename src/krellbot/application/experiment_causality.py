"""Counterfactual spot traces on the verified, holdout-checked time window only."""

from __future__ import annotations

import math
from decimal import Decimal

from krellbot.application.experiment_verifier import spot_inputs, verify
from krellbot.pack import evaluate
from krellbot.research import experiment_manifest as manifest


def _trace(pack, candles):
    # Use the same target and indicator evaluator as a strategy. Include the implicit ATR stop.
    values, atr = evaluate._compute_all(pack, candles)
    series = [values[name] for name in sorted(values)]
    if atr is not None:
        series.append(atr)
    targets = evaluate.run_series(pack, candles)
    if len(targets) != len(candles) or any(
        len(s) != len(candles) or any(x is not None and not math.isfinite(x) for x in s) for s in series
    ):
        raise ValueError("Invalid indicator trace.")
    return targets, series


def _compare(reference, other, start, end, *, shifted=False):
    targets, values = reference
    changed_targets, changed_values = other
    decisions = indicators = excluded = 0
    first = None
    for i in range(start, end):
        j = i - start if shifted else i
        left, right = targets[i], changed_targets[j]
        if shifted and (
            "warmup" in (left.reason, right.reason)
            or any(s[i] is None for s in values)
            or any(s[j] is None for s in changed_values)
        ):
            excluded += 1
            continue
        different = left != right
        moved = any(a[i] != b[j] for a, b in zip(values, changed_values, strict=True))
        if first is None and (different or moved):
            first = i
        decisions += different
        indicators += moved
    return {
        "compared": end - start - excluded,
        "excluded": excluded,
        "first_index": first,
        "changed_decisions": decisions,
        "changed_indicators": indicators,
    }


def _shock(candle):
    # Flat, artificial bars keep valid OHLC bounds while changing every close and volume.
    price = "1" if candle.close != Decimal(1) else "2"
    return {
        "ts_ms": candle.ts_ms,
        "open": price,
        "high": price,
        "low": price,
        "close": price,
        "volume": "0" if candle.volume else "1",
    }


def diagnose(home, body, data, *, future_from=None, drop=None, correction=None):
    """Compare identical timestamps. A changed history is sensitivity, not evidence of a future read."""
    if body["input"]["kind"] != "spot" or verify(home, body, data)["status"] != "verified":
        raise ValueError("Verify an unchanged spot experiment first.")
    pack = body["pack"]
    candles, _ = spot_inputs(home, pack, data)
    n = len(candles)
    cut = n // 2 if future_from is None else future_from
    drop = max(1, n // 10) if drop is None else drop
    if n < 3 or type(cut) is not int or type(drop) is not int or not (1 <= cut < n and 1 <= drop < n):
        raise ValueError("Choose a valid future boundary and warm-up length.")
    synthetic = correction is None
    if synthetic:
        correction = _shock(candles[cut])
    if not isinstance(correction, dict) or "ts_ms" not in correction:
        raise ValueError("Choose one corrected candle.")
    index = next((i for i, c in enumerate(candles) if c.ts_ms == correction.get("ts_ms")), None)
    if index is None or index == 0:
        raise ValueError("The correction needs an earlier comparison window.")
    changed = list(data["candles"])
    changed[index] = correction
    corrected = {**data, "candles": changed}
    revised, _ = spot_inputs(home, pack, corrected)
    if revised[index] == candles[index]:
        raise ValueError("The correction must change a value.")

    original = _trace(pack, candles)
    suffix = [_shock(c) for c in candles[cut:]]
    mutated = {**data, "candles": data["candles"][:cut] + suffix}
    future, _ = spot_inputs(home, pack, mutated)
    shock = _compare(original, _trace(pack, future), 0, cut)
    truncated = _compare(original, _trace(pack, candles[:cut]), 0, cut)
    correction_trace = _trace(pack, revised)
    before = _compare(original, correction_trace, 0, index)
    after = _compare(original, correction_trace, index, n)
    warmup = _compare(original, _trace(pack, candles[drop:]), drop, n, shifted=True)
    warmup["state"] = (
        "unknown" if not warmup["compared"] else "stable" if warmup["first_index"] is None else "sensitive"
    )
    violation = any(case["first_index"] is not None for case in (shock, truncated, before))
    return {
        "causality": "violation" if violation else "no_violation_observed",
        "future_from": cut,
        "warmup_removed": drop,
        "correction_index": index,
        "synthetic_correction": synthetic,
        "original_sha256": body["input"]["sha256"],
        "corrected_sha256": manifest.digest(corrected),
        "future_sha256": manifest.digest(mutated),
        "future": shock,
        "truncation": truncated,
        "before_correction": before,
        "after_correction": after,
        "warmup": warmup,
    }
