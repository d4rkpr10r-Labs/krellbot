"""Pure pack evaluation: pack + candles → Target.

No IO, no clock. Same input always returns the same Target. Decimal only at
the stop price; indicator math is float64 inside.

Precedence on the last bar:
    1. any used indicator None on the last bar -> warmup (long=False, no stop)
    2. exit true -> exit (long=False, no stop)
    3. entry true -> entry (long=True, stop from last bar)
    4. else -> flat (long=False, no stop)

`crosses_above` / `crosses_below` are False on bar 0.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from . import indicators as ind
from .formats import JOINT_ARM_REFUSAL, PLAN_ARM_REFUSAL, pack_format
from .model import Candle, Target

OPS = {">", "<", ">=", "<=", "crosses_above", "crosses_below"}


def run(pack: dict, candles: list[Candle]) -> Target:
    """Evaluate a DSL pack on the given candles and return the Target."""
    if pack_format(pack) == "joint":
        raise ValueError(JOINT_ARM_REFUSAL)
    if pack.get("schema_version") == 1.1:
        raise ValueError(PLAN_ARM_REFUSAL)
    if not candles:
        return Target(long=False, stop_price=None, reason="flat")

    computed, atr_series = _compute_all(pack, candles)
    return _decide(pack, computed, candles, atr_series, len(candles) - 1)


def run_series(pack: dict, candles: list[Candle]) -> list[Target]:
    """Target for every bar index t, identical to run(pack, candles[: t + 1]).

    Every indicator in the pack is causal (the value at index i depends only on
    candles[: i + 1]), so computing each series once over the full candle list
    gives, at every index t, exactly the value that ``ind.compute(candles[: t
    + 1])`` returns at its last index. The precomputed series therefore yields
    bit-identical Targets to the per-prefix ``run`` call.
    """
    if pack_format(pack) == "joint":
        raise ValueError(JOINT_ARM_REFUSAL)
    if pack.get("schema_version") == 1.1:
        raise ValueError(PLAN_ARM_REFUSAL)
    if not candles:
        return []
    computed, atr_series = _compute_all(pack, candles)
    return [_decide(pack, computed, candles, atr_series, t) for t in range(len(candles))]


def stop_price(pack: dict, candles: list[Candle]) -> Decimal | None:
    """The pack's entry stop rule applied to the last of ``candles``.

    This is the price ``run`` sets when the entry fires on that bar, from the
    same code: ``close x (1 - pct/100)`` for a percentage stop, ``close - mult
    x ATR(len)`` from these candles for an ATR stop. ``None`` when no price
    can be computed: no candles, an ATR without a value on the last bar, or a
    stop rule this engine cannot read. Never a fallback price.
    """
    if not candles or not isinstance(pack, dict) or pack.get("schema_version") == 1.1 or pack_format(pack) == "joint":
        return None
    risk = pack.get("risk")
    stop = risk.get("stop") if isinstance(risk, dict) else None
    if not isinstance(stop, dict) or stop.get("type") not in ("pct", "atr"):
        return None
    try:
        price = _stop_at(stop, candles, _atr_series(stop, candles), len(candles) - 1)
    except (KeyError, TypeError, ValueError, ArithmeticError):
        return None
    return price if price is not None and price.is_finite() else None


def _atr_series(stop: dict, candles: list[Candle]) -> list[float | None] | None:
    """The ATR series an ATR stop reads; ``None`` for any other stop."""
    if stop.get("type") == "atr":
        return ind.compute(candles, {"fn": "atr", "len": int(stop["len"])})
    return None


def _compute_all(pack: dict, candles: list[Candle]) -> tuple[dict[str, list[float | None]], list[float | None] | None]:
    """Compute every pack indicator plus the ATR stop series (if any) once."""
    indicators_map: dict[str, dict] = pack.get("indicators", {})
    computed: dict[str, list[float | None]] = {
        name: ind.compute(candles, params) for name, params in indicators_map.items()
    }
    risk = pack.get("risk") or {}
    stop = risk.get("stop") or {}
    return computed, _atr_series(stop, candles)


def _stop_at(stop: dict, candles: list[Candle], atr_series: list[float | None] | None, t: int) -> Decimal | None:
    """The stop price on bar ``t``; ``None`` while the ATR has no value there."""
    last_close = candles[t].close
    if stop["type"] == "pct":
        pct = Decimal(str(stop["pct"]))
        return last_close * (Decimal(1) - pct / Decimal(100))
    # atr
    mult = Decimal(str(stop["mult"]))
    atr_val = atr_series[t] if atr_series is not None else None
    if atr_val is None:
        return None
    return last_close - Decimal(str(atr_val)) * mult


def _decide(
    pack: dict,
    computed: dict[str, list[float | None]],
    candles: list[Candle],
    atr_series: list[float | None] | None,
    t: int,
) -> Target:
    """The per-bar decision used by BOTH ``run`` and ``run_series``.

    Both entry paths share this helper so the two cannot drift: the difference
    between ``run`` and ``run_series`` is only which index they evaluate, never
    the rules at that index.
    """
    # Used indicator names come from the condition tree.
    used = _used_indicators(pack.get("entry")) | _used_indicators(pack.get("exit"))
    for name in used:
        series = computed.get(name)
        if series is None or series[t] is None:
            return Target(long=False, stop_price=None, reason="warmup")

    exit_hit = _eval_condition(pack.get("exit"), computed, candles, t)
    if exit_hit:
        return Target(long=False, stop_price=None, reason="exit")
    entry_hit = _eval_condition(pack.get("entry"), computed, candles, t)
    if not entry_hit:
        return Target(long=False, stop_price=None, reason="flat")

    # Entry fired: compute stop.
    entry_stop = _stop_at(pack["risk"]["stop"], candles, atr_series, t)
    if entry_stop is None:
        return Target(long=False, stop_price=None, reason="warmup")
    return Target(long=True, stop_price=entry_stop, reason="entry")


def _used_indicators(condition: Any) -> set[str]:
    """Walk a condition and collect indicator names referenced as operands."""
    used: set[str] = set()
    if isinstance(condition, dict):
        for sub in condition.get("all", []) + condition.get("any", []):
            used |= _used_indicators(sub)
    elif isinstance(condition, list) and len(condition) == 3:
        for operand in (condition[0], condition[2]):
            if isinstance(operand, str) and operand not in ind.PRICE_FIELDS:
                used.add(operand)
    return used


def _eval_condition(
    condition: Any,
    computed: dict[str, list[float | None]],
    candles: list[Candle],
    i: int,
) -> bool:
    if isinstance(condition, dict):
        if "all" in condition:
            return all(_eval_condition(sub, computed, candles, i) for sub in condition["all"])
        if "any" in condition:
            return any(_eval_condition(sub, computed, candles, i) for sub in condition["any"])
        return False
    if isinstance(condition, list):
        if len(condition) != 3:
            return False
        left, op, right = condition
        if op not in OPS:
            return False
        return _eval_leaf(left, op, right, computed, candles, i)
    return False


def _eval_leaf(
    left: Any,
    op: str,
    right: Any,
    computed: dict[str, list[float | None]],
    candles: list[Candle],
    i: int,
) -> bool:
    if op == "crosses_above":
        if i == 0:
            return False
        l0 = _operand(left, computed, candles, i)
        r0 = _operand(right, computed, candles, i)
        l1 = _operand(left, computed, candles, i - 1)
        r1 = _operand(right, computed, candles, i - 1)
        if l0 is None or r0 is None or l1 is None or r1 is None:
            return False
        return l1 <= r1 and l0 > r0
    if op == "crosses_below":
        if i == 0:
            return False
        l0 = _operand(left, computed, candles, i)
        r0 = _operand(right, computed, candles, i)
        l1 = _operand(left, computed, candles, i - 1)
        r1 = _operand(right, computed, candles, i - 1)
        if l0 is None or r0 is None or l1 is None or r1 is None:
            return False
        return l1 >= r1 and l0 < r0

    lv = _operand(left, computed, candles, i)
    rv = _operand(right, computed, candles, i)
    if lv is None or rv is None:
        return False
    if op == ">":
        return lv > rv
    if op == "<":
        return lv < rv
    if op == ">=":
        return lv >= rv
    if op == "<=":
        return lv <= rv
    return False


def _operand(
    token: Any,
    computed: dict[str, list[float | None]],
    candles: list[Candle],
    i: int,
) -> float | None:
    """Resolve an operand token to a float64 value at bar i."""
    if isinstance(token, (int, float)):
        return float(token)
    if isinstance(token, str):
        if token == "open":
            return float(candles[i].open)
        if token == "high":
            return float(candles[i].high)
        if token == "low":
            return float(candles[i].low)
        if token == "close":
            return float(candles[i].close)
        if token == "volume":
            return float(candles[i].volume)
        series = computed.get(token)
        if series is None:
            return None
        return series[i]
    return None
