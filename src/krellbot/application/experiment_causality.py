"""Change-the-past checks on a verified spot experiment (ADR 0955).

Library only: no route, page or command calls it yet. `diagnose` first verifies the experiment with
`experiment_verifier.verify`, which meets the receiving home's holdout lock. Then it reruns main's research
loop on changed copies of the input and compares each step with the original run:

* Future: for each boundary, the later bars move above every price in the input, then below every price,
  then they are removed. Above and below, the later bars alternate between two prices: above, a rising bar
  first, then a falling one; below, a falling bar first. The bars above are wide, from a hair over the input's
  highest price to twice it; the bars below are narrow, a hair apart under half its lowest price. A step
  before the boundary must not change.
* Correction: one candle is replaced, keeping its time. A step before it must not change. Steps from it on
  show how far one corrected candle reaches.
* Warm-up: the earliest bars are removed. Steps both runs have ready are compared.

A causal violation is only an earlier decision that changed because a later bar changed. A decision is what
a step records (status, reason, stop, fills, quantity, cash) and the order and stop it leaves for the next
bar. An earlier indicator that moved while every decision held read a later bar without changing a
decision. Changes at or after a corrected candle, and changes after removing warm-up history, are
sensitivity. Too little comparable history is unknown.

A rerun that stops before the changed bar, on the engine's own check or on fills that do not reconcile with
the ledger, is a violation too: an honest copy runs exactly as the original until then. One that stops at or
after it could not run, as does one with no price beyond the input or numbers the verifier refuses.

The verdict is ``violation`` when any rerun changed an earlier decision, whatever else could not run. It is
``incomplete`` when no rerun did but a planned rerun could not run or the correction had nothing earlier to
compare. It is ``unknown`` when no rerun gave evidence, and ``no_violation_found`` otherwise. ``coverage``
beside it says whether every boundary was checked or a sample.

Blind spots: a read that only changes for later prices or volumes inside the input's range, such as a band
between two input prices; a read of a later bar's wicks, of a later bar at one price (its open equals its
close, or its high its low), of its size beyond what the wide and narrow copies reach (range, body, high to
low ratio), or of two later bars in a row that both rise or both fall, since every changed bar is a plain
rising or falling bar and the copies alternate; and the order of prices inside a bar.

Everything runs in the manifest's fixed Decimal settings. Nothing is written to the home, the experiment
and its input are not changed, and no network is used. Each rerun counts its bars times the verifier's units
per bar twice: once for the loop and once for the indicator comparison. One diagnosis reruns the strategy
at most ``3 * MAX_BOUNDARIES + 3`` times within ``MAX_CHECK_WORK`` units. Every boundary is checked only
when the experiment has at most ``MAX_BOUNDARIES + 1`` bars and its reruns fit that budget, so a heavy pack
is sampled even on a short experiment. For the largest experiment v1 accepts, that is six reruns of 100,000
bars and one boundary, the last bar.
"""

from __future__ import annotations

import math
from decimal import ROUND_CEILING, ROUND_FLOOR, Context, Decimal, DecimalException, localcontext
from functools import partial

from krellbot.application.experiment_verifier import (
    _UNRECONCILED,
    MAX_SPOT_WORK,
    ExperimentRefused,
    _candles,
    _settings,
    _simulate,
    _units,
    verify,
)
from krellbot.backtest.engine import Backtester
from krellbot.backtest.trades import record_legs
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
# Exact for any two attachment prices, whose digits the manifest's 28 would round.
_WIDE = Context(prec=64)
# Why a planned rerun could not run.
_CAUSES = ("no_price_beyond_input", "numbers_refused", "engine_check", "ledger")


class _Decisions(Backtester):
    """Main's loop, unchanged. After each bar it keeps the order queued for the next bar and the resting stop. It
    also keeps the step it is on and its records, to find where a rerun that stopped did so."""

    def __init__(self, *args, built, **kwargs):
        super().__init__(*args, **kwargs)
        self.orders = []
        self.stepping = self.records = None
        built.append(self)

    def run(self):
        self.records = super().run()
        return self.records

    def step_bar(self, t, target, ledger, state):
        self.stepping = t
        legs = super().step_bar(t, target, ledger, state)
        # The queued price is the next open by design. The side and the stop are what this close decided.
        self.orders.append((None if state.pending is None else state.pending.side, state.stop_price))
        return legs


def _indicators(pack, candles):
    """Each step's indicator values, the stop's ATR last, as the strategy computes them."""
    values, atr = evaluate._compute_all(pack, candles)
    series = [values[name] for name in sorted(values)] + ([] if atr is None else [atr])
    return list(zip(*series)) if series else [()] * len(candles)


def _trace(pack, candles, cash, costs, built=None):
    """Each step's decision and indicators. ``built`` collects the loop the run builds."""
    built = [] if built is None else built
    steps, engine = _simulate(pack, candles, cash, costs, runner=partial(_Decisions, built=built))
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
    """A comparison of the steps before a changed bar."""
    if result is None or not result["compared"]:
        return "unknown"
    if result["changed_decisions"]:
        return "violation"
    return "indicator_read_later_bar" if result["changed_indicators"] else "stable"


def _between(low, high, upper=False):
    """A price an attachment holds strictly between two prices, or None when there is none.

    It lies a hair above ``low``, or below ``high`` when ``upper``, or nearer when the room is smaller. A hair is
    the price's 13th significant digit and at least the 16th decimal: small beside the price, yet floats, which
    the evaluator's conditions compare, still tell the two prices apart.
    """
    near = high if upper else low
    with localcontext(_WIDE):
        step = max(Decimal(1).scaleb(near.adjusted() - 12), _LEAST)
        while step >= _LEAST:
            whole = (near / step).to_integral_value(ROUND_CEILING if upper else ROUND_FLOOR)
            price = (whole - 1 if upper else whole + 1) * step
            if low < price < high:
                return price
            step = step.scaleb(-1)
    return None


def _levels(candles):
    """The two prices and the volume of the copy above and of the copy below the input, as text.

    The copy above is wide: ``high`` is twice the input's highest price, at most 9999999999999999, the largest
    whole price an attachment holds, and ``low`` is a hair over the input's highest price. It is None when the
    input reaches that largest whole price. The copy below is narrow: ``high`` is half the input's lowest price,
    rounded down to a whole number when it is at least 1 and to 16 decimal places otherwise, and ``low`` is a hair
    under it. It is None when that half rounds to zero. ``low`` is ``high`` when no price lies between. The volume
    above is above every volume in the input, at most 9999999999999999, so it is not above an input volume that
    large. The volume below is zero.
    """
    top, bottom = max(c.high for c in candles), min(c.low for c in candles)
    roof = (top * 2).to_integral_value(ROUND_CEILING)
    if roof > _MOST:
        roof = _MOST if top < _MOST else None
    half = bottom / 2
    floor = half.quantize(_LEAST, ROUND_FLOOR) if half < 1 else half.to_integral_value(ROUND_FLOOR)
    loud = min((max(c.volume for c in candles) * 2 + 1).to_integral_value(ROUND_CEILING), _MOST)
    above = below = None
    if roof is not None:
        inner = _between(top, roof)
        above = _level(roof if inner is None else inner, roof, loud)
    if floor:
        inner = _between(Decimal(0), floor, upper=True)
        below = _level(floor if inner is None else inner, floor, Decimal(0))
    return above, below


def _level(low, high, volume):
    return {"low": manifest.amount(low), "high": manifest.amount(high), "volume": manifest.amount(volume)}


def _flat(row, price, volume):
    return {"ts_ms": row["ts_ms"], **dict.fromkeys(("open", "high", "low", "close"), price), "volume": volume}


def _alternating(rows, level, rising):
    """The later bars at a copy's two prices: a rising bar, then a falling one, and so on, or falling first."""
    low, high, volume = level["low"], level["high"], level["volume"]
    bars = []
    for k, row in enumerate(rows):
        opening, closing = (low, high) if (k % 2 == 0) == rising else (high, low)
        bars.append(
            {"ts_ms": row["ts_ms"], "open": opening, "high": high, "low": low, "close": closing, "volume": volume}
        )
    return bars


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


def _engine_stopped(error):
    """Whether the engine's own invariant check raised this AssertionError, rather than any other code."""
    last = error.__traceback__
    while last.tb_next is not None:
        last = last.tb_next
    return last.tb_frame.f_globals.get("__name__") == Backtester.__module__


def _unreconciled_at(records, cash, costs):
    """The first step whose fills do not reproduce the ledger, as the verifier's check meets it, or None."""

    def reconciles(count):
        return record_legs(records[:count], starting_cash=Decimal(cash), **_settings(costs)) is not None

    if records is None or reconciles(len(records)):
        return None
    # The check stops at the first step that fails, so a longer prefix fails whenever a shorter one does.
    low, high = 0, len(records) - 1
    while low < high:
        middle = (low + high) // 2
        low, high = (middle + 1, high) if reconciles(middle + 1) else (low, middle)
    return low


def _rerun(pack, candles, cash, costs):
    """Main's loop on a changed copy: ``(trace, None)``, or ``(None, (cause, step))`` when it could not finish.

    A refusal of the copy's numbers has no step. When the engine stops on its own check, as main's engine can
    when it rounds a changed copy's cash below zero, the step is the one it was on. When the copy's fills do not
    reconcile with its ledger, it is the first step whose fills do not reproduce it. Any other error is raised,
    and so is a stop whose step cannot be found.
    """
    built = []
    try:
        return _trace(pack, candles, cash, costs, built), None
    except ExperimentRefused:
        return None, ("numbers_refused", None)
    except AssertionError as error:
        step = built[0].stepping if built and _engine_stopped(error) else None
        if step is None:
            raise
        return None, ("engine_check", step)
    except ValueError as error:
        step = _unreconciled_at(built[0].records, cash, costs) if built and error.args == (_UNRECONCILED,) else None
        if step is None:
            raise
        return None, ("ledger", step)


def _future(pack, data, original, boundaries, levels, cash, costs):
    above, below = levels
    runs = unknown = changed = moved = 0
    first = first_indicator = None
    causes = dict.fromkeys(_CAUSES, 0)
    for b in boundaries:
        for mutation, level in (("above", above), ("below", below), ("removed", None)):
            trace, stop = None, ("no_price_beyond_input", None)
            if mutation == "removed" or level is not None:
                later = [] if level is None else _alternating(data["candles"][b:], level, mutation == "above")
                rows = data["candles"][:b] + later
                trace, stop = _rerun(pack, _candles(pack, {**data, "candles": rows}), cash, costs)
            if stop is not None:
                cause, step = stop
                if step is None or step >= b:
                    unknown += 1
                    causes[cause] += 1
                    continue
                # An honest copy runs exactly as the original until the boundary: this one read a later bar.
                runs += 1
                changed += 1
                if first is None or step < first["index"]:
                    first = {"index": step, "group": cause, "boundary": b, "mutation": mutation}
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
    if not runs:
        state = "unknown"
    elif changed:
        state = "violation"
    else:
        state = "indicator_read_later_bar" if first_indicator else "stable"
    return {
        "coverage": "none" if not boundaries else "every_step" if boundaries[-1] == len(boundaries) else "sampled",
        "boundaries": boundaries,
        "above": above,
        "below": below,
        "runs": runs,
        "unknown": unknown,
        "could_not_run": causes,
        "changed_runs": changed,
        "first": first,
        "indicator_only_runs": moved,
        "first_indicator": first_indicator,
        "state": state,
    }


def _correction(pack, data, candles, original, correction, levels, cash, costs):
    n = len(candles)
    synthetic = correction is None
    if synthetic:
        level = levels[0] if levels[0] is not None else levels[1]
        index = n // 2
        correction = None if level is None else _flat(data["candles"][index], level["high"], level["volume"])
    else:
        stamp = correction.get("ts_ms") if isinstance(correction, dict) else None
        index = next(
            (i for i, row in enumerate(data["candles"]) if type(stamp) is int and row["ts_ms"] == stamp),
            None,
        )
        if index is None:
            raise ValueError("Choose a candle of the experiment's input to correct.")
    if correction is None:
        empty = dict.fromkeys(("index", "candle", "sha256", "before", "after"))
        stopped = {"index": None, "cause": "no_price_beyond_input"}
        return {**empty, "synthetic": True, "stopped": stopped, "state": "unknown"}
    rows = list(data["candles"])
    rows[index] = correction
    corrected = {**data, "candles": rows}
    revised = _candles(pack, corrected)
    if revised[index] == candles[index]:
        raise ValueError("The correction must change a value.")
    trace, stop = _rerun(pack, revised, cash, costs)
    before = None if trace is None else _compare(original, trace, 0, index)
    if stop is None:
        state = _state(before)
    else:
        # Stopping before the corrected candle shows an earlier step read it.
        state = "violation" if stop[1] is not None and stop[1] < index else "unknown"
    return {
        "index": index,
        "candle": dict(correction),
        "synthetic": synthetic,
        "sha256": manifest.digest(corrected),
        "before": before,
        "after": None if trace is None else _compare(original, trace, index, n),
        "stopped": None if stop is None else {"index": stop[1], "cause": stop[0]},
        "state": state,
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


def _verdict(future, corrected):
    """Missing reruns never read as agreement, and a found violation stays a violation."""
    if "violation" in (future["state"], corrected["state"]):
        return "violation"
    if not future["runs"] and corrected["state"] == "unknown":
        return "unknown"
    return "incomplete" if future["unknown"] or corrected["state"] == "unknown" else "no_violation_found"


def diagnose(home, body, data, *, drop=None, correction=None):
    """Verify a spot experiment, then check whether changing later bars changes earlier steps.

    ``drop`` is how many of the earliest bars the warm-up check removes: a tenth of the input by default, at
    least one. ``correction`` is one candle of the input with new values and the same time. By default the
    middle candle becomes a flat bar at the higher price of the copy above the input, or of the copy below it when
    there is no copy above.

    Returns the verifier's own result, unchanged, when the experiment does not verify or the home refuses it.
    Otherwise returns ``checked`` with the verdict (``causality``), the boundaries' ``coverage`` beside it, and
    the future, correction and warm-up checks. The warm-up check never changes the verdict. Raises ValueError
    for a malformed or event experiment, data or option.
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
        levels = _levels(candles)
        future = _future(pack, data, original, boundaries, levels, cash, costs)
        corrected = _correction(pack, data, candles, original, correction, levels, cash, costs)
        warmup = _warmup(pack, candles, original, max(1, n // 10) if drop is None else drop)
    return {
        "status": "checked",
        "causality": _verdict(future, corrected),
        "coverage": future["coverage"],
        "input_sha256": body["input"]["sha256"],
        "future": future,
        "correction": corrected,
        "warmup": warmup,
    }
