"""Change-the-past checks on a verified spot experiment (ADR 0955).

Library only: no route, page or command calls it yet. `diagnose` first verifies the experiment with
`experiment_verifier.verify`, which meets the receiving home's holdout lock. Then it reruns main's research
loop on changed copies of the input and compares each step with the original run:

* Future: for each boundary, every later bar becomes a flat bar above every price in the input, then one
  below every price, then the later bars are removed. A step before the boundary must not change.
* Correction: one candle is replaced, keeping its time. A step before it must not change. Steps from it on
  show how far one corrected candle reaches.
* Warm-up: the earliest bars are removed. Steps both runs have ready are compared.

A causal violation is only an earlier decision that changed because a later bar changed. A decision is what
a step records (status, reason, stop, fills, quantity, cash) and the order and stop it leaves for the next
bar. An earlier indicator that moved while every decision held is sensitivity. So are changes at or after a
corrected candle and changes after removing warm-up history. Too little comparable history is unknown.

Everything runs in the manifest's fixed Decimal settings. Nothing is written to the home, the experiment
and its input are not changed, and no network is used. Each rerun counts its bars times the verifier's units
per bar twice: once for the loop and once for the indicator comparison. One diagnosis reruns the strategy
at most ``3 * MAX_BOUNDARIES + 3`` times within ``MAX_CHECK_WORK`` units. For the largest experiment v1
accepts, that is six reruns of 100,000 bars and one boundary, the last bar.
"""

from __future__ import annotations

import math
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal, DecimalException, localcontext

from krellbot.application.experiment_verifier import (
    MAX_SPOT_WORK,
    ExperimentRefused,
    _candles,
    _simulate,
    _units,
    verify,
)
from krellbot.backtest.engine import Backtester
from krellbot.pack import evaluate
from krellbot.research import experiment_manifest as manifest

MAX_BOUNDARIES = 64
# Twelve verification runs at the verifier's limit: room for the original trace, the correction, the warm-up
# and the three reruns of one boundary on the largest experiment v1 accepts.
MAX_CHECK_WORK = 12 * MAX_SPOT_WORK
_GROUPS = ("decision", "fill", "quantity", "cash", "order")
# The largest whole price and the smallest price an attachment can hold.
_MOST = Decimal(9999999999999999)
_LEAST = Decimal("1E-16")


class _Decisions(Backtester):
    """Main's loop, unchanged. After each bar it keeps the order queued for the next bar and the resting stop."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.orders = []

    def step_bar(self, t, target, ledger, state):
        legs = super().step_bar(t, target, ledger, state)
        # The queued price is the next open by design. The side and the stop are what this close decided.
        self.orders.append((None if state.pending is None else state.pending.side, state.stop_price))
        return legs


def _indicators(pack, candles):
    """Each step's indicator values, the stop's ATR last, as the strategy computes them."""
    values, atr = evaluate._compute_all(pack, candles)
    series = [values[name] for name in sorted(values)] + ([] if atr is None else [atr])
    return list(zip(*series)) if series else [()] * len(candles)


def _trace(pack, candles, cash, costs):
    steps, engine = _simulate(pack, candles, cash, costs, runner=_Decisions)
    decisions = [
        (
            (status, target.reason, target.stop_price),
            tuple((leg["side"], leg["price"], leg["qty"], leg["fee"], leg["is_stop"]) for leg in bar),
            record.qty_after,
            record.cash_after,
            order,
        )
        for (record, target, bar, status), order in zip(steps, engine.orders, strict=True)
    ]
    return decisions, _indicators(pack, candles)


def _same(left, right):
    """Equal indicator rows. A NaN equals a NaN in the same place."""
    return all(
        a == b or (a is not None and b is not None and math.isnan(a) and math.isnan(b))
        for a, b in zip(left, right, strict=True)
    )


def _compare(original, changed, start, stop, unqueued=None):
    """Steps start..stop-1 of two traces. ``unqueued`` is a last bar, which queues nothing for a bar it lacks."""
    first = group = moved = None
    decisions = indicators = 0
    for t in range(start, stop):
        groups = [name for name, a, b in zip(_GROUPS, original[0][t], changed[0][t], strict=True) if a != b]
        if t == unqueued and groups[-1:] == ["order"]:
            groups.pop()
        if groups:
            decisions += 1
            if first is None:
                first, group = t, groups[0]
        if not _same(original[1][t], changed[1][t]):
            indicators += 1
            moved = t if moved is None else moved
    return {
        "compared": stop - start,
        "first_index": first,
        "first_group": group,
        "changed_decisions": decisions,
        "first_indicator_index": moved,
        "changed_indicators": indicators,
    }


def _state(result):
    if result is None or not result["compared"]:
        return "unknown"
    if result["changed_decisions"]:
        return "violation"
    return "sensitive" if result["changed_indicators"] else "stable"


def _prices(candles):
    """Flat prices above and below every price in the input, and a volume above every volume, as text.

    A price is None when no attachment price lies beyond the input's.
    """
    top, bottom = max(c.high for c in candles), min(c.low for c in candles)
    above = (top * 2).to_integral_value(ROUND_CEILING)
    if above > _MOST:
        above = _MOST if top < _MOST else None
    half = bottom / 2
    below = half.quantize(_LEAST, ROUND_FLOOR) if half < 1 else half.to_integral_value(ROUND_FLOOR)
    loud = min((max(c.volume for c in candles) * 2 + 1).to_integral_value(ROUND_CEILING), _MOST)
    texts = [None if p is None or not p else manifest.amount(p) for p in (above, below)]
    return texts[0], texts[1], manifest.amount(loud)


def _flat(row, price, volume):
    return {"ts_ms": row["ts_ms"], **dict.fromkeys(("open", "high", "low", "close"), price), "volume": volume}


def _spread(pool, count):
    return pool if count >= len(pool) else [pool[i * len(pool) // count] for i in range(count)]


def _boundaries(rows, count):
    """Every boundary when ``count`` allows. Otherwise the last bar, then right after evenly chosen steps that
    signal, fill or hold an entry back, where a future read shows first, then evenly chosen other steps."""
    n = len(rows)
    if count >= n - 1:
        return list(range(1, n))
    events = [
        t + 1 for t, row in enumerate(rows[:-2]) if row["reason"] in ("entry", "exit") or row["status"] != "observed"
    ]
    picked = {n - 1, *_spread(events, count - 1)}
    others = [b for b in range(1, n - 1) if b not in picked]
    return sorted(picked.union(_spread(others, count - len(picked))))


def _rerun(pack, data, rows, cash, costs):
    """Main's loop on a changed attachment the verifier accepts, or None when it refuses the numbers."""
    try:
        return _trace(pack, _candles(pack, {**data, "candles": rows}), cash, costs)
    except ExperimentRefused:
        return None


def _future(pack, data, original, boundaries, prices, cash, costs):
    above, below, loud = prices
    runs = unknown = changed = moved = 0
    first = first_indicator = None
    for b in boundaries:
        for mutation, price, volume in (("above", above, loud), ("below", below, "0"), ("removed", "0", "0")):
            trace = None
            if price is not None:
                later = [] if mutation == "removed" else [_flat(row, price, volume) for row in data["candles"][b:]]
                trace = _rerun(pack, data, data["candles"][:b] + later, cash, costs)
            if trace is None:
                unknown += 1
                continue
            runs += 1
            # Removing the later bars leaves the last kept bar no bar to queue an order for.
            result = _compare(original, trace, 0, b, b - 1 if mutation == "removed" else None)
            found = result["first_index"]
            if found is not None:
                changed += 1
                if first is None or found < first["index"]:
                    first = {"index": found, "group": result["first_group"], "boundary": b, "mutation": mutation}
            elif result["changed_indicators"]:
                moved += 1
            found = result["first_indicator_index"]
            if found is not None and (first_indicator is None or found < first_indicator["index"]):
                first_indicator = {"index": found, "boundary": b, "mutation": mutation}
    state = "unknown" if not runs else "violation" if changed else "sensitive" if first_indicator else "stable"
    return {
        "coverage": "none" if not boundaries else "every_step" if boundaries[-1] == len(boundaries) else "sampled",
        "boundaries": boundaries,
        "above": above,
        "below": below,
        "runs": runs,
        "unknown": unknown,
        "changed_runs": changed,
        "first": first,
        "indicator_only_runs": moved,
        "first_indicator": first_indicator,
        "state": state,
    }


def _correction(pack, data, candles, original, correction, prices, cash, costs):
    n = len(candles)
    synthetic = correction is None
    if synthetic:
        above, below, loud = prices
        price, volume = (above, loud) if above is not None else (below, "0")
        index = n // 2
        correction = None if price is None else _flat(data["candles"][index], price, volume)
    else:
        stamp = correction.get("ts_ms") if isinstance(correction, dict) else None
        index = next(
            (i for i, row in enumerate(data["candles"]) if type(stamp) is int and row["ts_ms"] == stamp),
            None,
        )
        if index is None:
            raise ValueError("Choose a candle of the experiment's input to correct.")
    if correction is None:
        return {"index": None, "synthetic": True, "sha256": None, "before": None, "after": None, "state": "unknown"}
    rows = list(data["candles"])
    rows[index] = correction
    corrected = {**data, "candles": rows}
    revised = _candles(pack, corrected)
    if revised[index] == candles[index]:
        raise ValueError("The correction must change a value.")
    try:
        trace = _trace(pack, revised, cash, costs)
    except ExperimentRefused:
        trace = None
    before = None if trace is None else _compare(original, trace, 0, index)
    return {
        "index": index,
        "synthetic": synthetic,
        "sha256": manifest.digest(corrected),
        "before": before,
        "after": None if trace is None else _compare(original, trace, index, n),
        "state": _state(before),
    }


def _warmup(pack, candles, original, drop):
    n = len(candles)
    compared = excluded = decisions = indicators = 0
    first = None
    try:
        targets = evaluate.run_series(pack, candles[drop:]) if drop < n else []
        values = _indicators(pack, candles[drop:]) if drop < n else []
    except (DecimalException, OverflowError):
        targets = values = []
    # Ready on both sides, on this bar and the bar before, which a cross also reads.
    ready = [
        original[0][t][0][1] != "warmup" and other.reason != "warmup" and None not in original[1][t] + row
        for t, other, row in zip(range(drop, n), targets, values)
    ]
    for t in range(drop, drop + len(targets)):
        _, reason, stop = original[0][t][0]
        other, left, right = targets[t - drop], original[1][t], values[t - drop]
        if t == drop or not (ready[t - drop] and ready[t - drop - 1]):
            excluded += 1
            continue
        compared += 1
        decided = (reason, stop) != (other.reason, other.stop_price)
        moved = not _same(left, right)
        decisions += decided
        indicators += moved
        if first is None and (decided or moved):
            first = t
    state = "unknown" if not compared else "sensitive" if first is not None else "stable"
    return {
        "removed": drop,
        "compared": compared,
        "excluded": excluded,
        "first_index": first,
        "changed_decisions": decisions,
        "changed_indicators": indicators,
        "state": state,
    }


def diagnose(home, body, data, *, drop=None, correction=None):
    """Verify a spot experiment, then check whether changing later bars changes earlier steps.

    ``drop`` is how many of the earliest bars the warm-up check removes: a tenth of the input by default, at
    least one. ``correction`` is one candle of the input with new values and the same time. By default the
    middle candle becomes a flat bar above every price in the input.

    Returns the verifier's own result, unchanged, when the experiment does not verify or the home refuses it.
    Otherwise returns ``checked`` with the future, correction and warm-up checks. Raises ValueError for a
    malformed or event experiment, data or option.
    """
    window = body.get("input") if isinstance(body, dict) else None
    if not isinstance(window, dict) or window.get("kind") != "spot":
        raise ValueError("Choose a spot experiment.")
    if drop is not None and (type(drop) is not int or drop < 1):
        raise ValueError("Choose how many warm-up bars to remove.")
    with localcontext(manifest.decimal_context()):
        verified = verify(home, body, data)
        if verified["status"] != "verified":
            return verified
        pack, cash, costs = body["pack"], body["initial_state"]["cash"], body["costs"]
        candles = _candles(pack, data)
        n = len(candles)
        fits = MAX_CHECK_WORK // (2 * n * _units(pack))
        boundaries = _boundaries(body["sequence"], min(n - 1, MAX_BOUNDARIES, (fits - 3) // 3))
        original = _trace(pack, candles, cash, costs)
        prices = _prices(candles)
        future = _future(pack, data, original, boundaries, prices, cash, costs)
        corrected = _correction(pack, data, candles, original, correction, prices, cash, costs)
        warmup = _warmup(pack, candles, original, max(1, n // 10) if drop is None else drop)
    states = {future["state"], corrected["state"]}
    causality = "violation" if "violation" in states else "unknown" if states == {"unknown"} else "no_violation_found"
    return {
        "status": "checked",
        "causality": causality,
        "input_sha256": body["input"]["sha256"],
        "future": future,
        "correction": corrected,
        "warmup": warmup,
    }
