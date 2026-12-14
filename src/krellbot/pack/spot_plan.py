"""Validate the closed execution object added to the original spot vocabulary."""

from __future__ import annotations

import json
import re
from decimal import Decimal
from fractions import Fraction
from functools import lru_cache
from importlib import resources

from jsonschema import Draft202012Validator, validators

# JSON Schema counts 4000.0 as an integer. The engine multiplies Decimals by
# these counts, so a whole number written as a float is refused here.
_WHOLE_NUMBERS = validators.extend(
    Draft202012Validator,
    type_checker=Draft202012Validator.TYPE_CHECKER.redefine("integer", lambda _checker, value: type(value) is int),
)

# A scheduled plan's limit model and holding time (``execution.timing``, ADR 1004).
TIMING_KEYS = ("limit_model", "time_exit_bars")

# A basket replay (ADR 1005) buys and sells each asset with one market order at the next open.
BASKET_ENTRY = {"order_type": "market", "time_in_force": "ioc", "weight_bps": 10000}

# Free-text metadata must be portable. Never repeat a rejected value in the message.
URL_USERINFO_PATTERN = r"\bhttps?://[^\\/\s?#]*@"
_PRIVATE = re.compile(
    # A local path can follow punctuation directly, including Unicode
    # quotes and underscores. Keep BTC/USD and HTTP(S) references,
    # but reject credentials in the URL authority before a path or query.
    URL_USERINFO_PATTERN + "|"
    r"(?:(?<![\w\\/])|(?<=_))(?!(?<=\bhttps:)//|(?<=\bhttp:)//)(?:~|\.{1,2}|[a-z]:)?[\\/]|"
    r"file:[\\/]+|\bbearer\s+\S|"
    r"(?:api[_ -]?key|password|secret|token|private[_ -]?notes?)\s*[:=]|"
    r"-----BEGIN .*PRIVATE KEY|hooks\.slack\.com/services/|discord\.com/api/webhooks/|api\.telegram\.org/bot",
    re.IGNORECASE,
)


@lru_cache(maxsize=1)
def _validator() -> Draft202012Validator:
    raw = resources.files(__package__).joinpath("schema-execution-v1.1.json").read_text(encoding="utf-8")
    return _WHOLE_NUMBERS(json.loads(raw))


def check_execution(pack: dict) -> list[dict]:
    if "venue_registry_version" in pack:
        return [{"field": "venue_registry_version", "message": "Registry v2 requires a single-order v1 strategy."}]
    plan = pack.get("execution")
    errors = []

    def reject(path: str, reason: str):
        errors.append({"field": path, "message": reason})

    for error in _validator().iter_errors(plan):
        path = ".".join(["execution", *map(str, error.absolute_path)])
        reject(path, f"invalid execution field ({error.validator})")
    if errors:
        return errors

    for field in ("label", "author", "origin"):
        text = pack.get(field, "")
        if isinstance(text, str) and (not text.isprintable() or _PRIVATE.search(text)):
            reject(field, "use public text without paths or credentials")
    for group in ("entries", "take_profits"):
        rows = plan.get(group, [])
        if rows and sum(row["weight_bps"] for row in rows) != 10000:
            reject(f"execution.{group}", "weights must total 10000 basis points")
        for i, row in enumerate(rows):
            if group == "entries":
                price = row.get("limit_price", "1")
                if not price.isprintable() or Decimal(price) <= 0:
                    reject(f"execution.entries.{i}.limit_price", "use a positive fixed-point price")
            elif i and row["gain_bps"] <= rows[i - 1]["gain_bps"]:
                reject(f"execution.take_profits.{i}.gain_bps", "profit targets must be strictly increasing")

    # Both belong to a scheduled paper plan (``execution.timing``).
    timed = [key for key in TIMING_KEYS if key in plan]
    if "limit_model" in plan and not any(row["order_type"] == "limit" for row in plan["entries"]):
        reject("execution.limit_model", "limit_model needs at least one limit entry")
    if timed and "grid" in plan:
        reject(f"execution.{timed[0]}", "grid replay has its own fill model: remove limit_model and time_exit_bars")
    elif timed and "basket" in plan:
        reject(f"execution.{timed[0]}", "basket replay has its own fill model: remove limit_model and time_exit_bars")
    elif timed and "margin" in plan:
        reject(f"execution.{timed[0]}", "margin replay has its own fill model: remove limit_model and time_exit_bars")
    elif timed and "budget_schedule" not in plan:
        reject(f"execution.{timed[0]}", "limit_model and time_exit_bars need a budget_schedule")
    if "grid" in plan:
        entries = plan["entries"]
        sells = plan["grid"]["sell_limits"]
        mode = pack.get("mode")
        if isinstance(pack.get("risk"), dict) and set(pack["risk"]) - {"stop", "max_account_pct"}:
            reject(
                "execution.grid", "grid replay requires the account cap and stop without additional protection rules"
            )
        if mode is not None and mode != {"kind": "grid", "levels": len(entries)}:
            reject("mode", "grid levels must match the entry count")
        if set(plan) - set(TIMING_KEYS) != {"entries", "grid"} or any(row["time_in_force"] != "gtc" for row in entries):
            reject("execution.grid", "use only resting limit buys with good-till-cancelled duration")
        elif len(sells) != len(entries) or len({Decimal(row["limit_price"]) for row in entries}) != len(entries):
            reject("execution.grid", "supply a distinct buy and a corresponding sell for every level")
        elif any(
            not sell.isprintable() or Decimal(sell) <= Decimal(row["limit_price"])
            for row, sell in zip(entries, sells, strict=True)
        ):
            reject("execution.grid", "each sell must be above its own buy price")
    if "basket" in plan:
        _check_basket(pack, plan, reject)
    if "margin" in plan:
        _check_margin(pack, plan, reject)

    schedule = plan.get("budget_schedule")
    if schedule:
        amounts = [schedule["installment_quote"], schedule["cap_quote"]]
        if not all(price.isprintable() for price in amounts) or not 0 < Decimal(amounts[0]) <= Decimal(amounts[1]):
            reject("execution.budget_schedule", "use a positive installment no larger than the total cap")
    return errors


def _check_basket(pack: dict, plan: dict, reject) -> None:
    """A basket's own rules. Its replay also reads each pair, so asset names and the cap are checked there."""
    mode, markets, risk = pack.get("mode"), pack.get("markets"), pack.get("risk")
    stop = risk.get("stop") if isinstance(risk, dict) else None
    if isinstance(risk, dict) and (
        set(risk) - {"stop", "max_account_pct"}
        or not isinstance(stop, dict)
        or stop.get("type") != "pct"
        or type(stop.get("pct")) not in (int, float)
        or not 0 < stop["pct"] <= 100
    ):
        reject(
            "execution.basket",
            "basket replay requires the account cap and a percentage stop without additional protection rules",
        )
    if not isinstance(mode, dict) or mode.get("kind") != "rebalance":
        reject("mode", "basket replay requires rebalance targets")
    if set(plan) - set(TIMING_KEYS) != {"entries", "basket"} or plan["entries"] != [BASKET_ENTRY]:
        reject("execution.basket", "use one immediate-or-cancel market entry without other order rules")
    rows = markets if isinstance(markets, list) and all(isinstance(row, dict) for row in markets) else []
    if not any(row.get("pair") == plan["basket"]["signal_pair"] for row in rows):
        reject("execution.basket.signal_pair", "the signal pair must be one of the markets")
    if any(row.get("venue") != rows[0].get("venue") for row in rows):
        reject("markets", "basket assets must share one venue")
    targets = mode.get("targets") if isinstance(mode, dict) else None
    if not isinstance(targets, list) or not all(isinstance(row, dict) for row in targets):
        return
    symbols = [row.get("symbol") for row in targets]
    if all(isinstance(symbol, str) for symbol in symbols) and len(set(symbols)) != len(symbols):
        reject("mode.targets", "use each basket symbol once")
    # The replay allocates the written weights exactly, so the ±0.01 the v1 rules allow is not enough.
    weights = [row.get("weight_pct") for row in targets]
    if (
        all(type(weight) in (int, float) and 0 < weight <= 100 for weight in weights)
        and sum(Fraction(str(weight)) for weight in weights) != 100
    ):
        reject("mode.targets", "basket weights must total exactly 100")


def _check_margin(pack: dict, plan: dict, reject) -> None:
    """One isolated position (ADR 1006). Its replay checks the contract terms, marks and rates of each recording."""
    risk, markets = pack.get("risk"), pack.get("markets")
    stop = risk.get("stop") if isinstance(risk, dict) else None
    if isinstance(risk, dict) and (
        set(risk) - {"stop", "max_account_pct"}
        or not isinstance(stop, dict)
        or stop.get("type") != "pct"
        or type(stop.get("pct")) not in (int, float)
        or not 0 < stop["pct"] <= 100
    ):
        reject(
            "execution.margin",
            "margin replay requires the account cap and a percentage stop without additional protection rules",
        )
    if "mode" in pack:
        reject("mode", "margin replay trades one market without a mode")
    if not isinstance(markets, list) or len(markets) != 1:
        reject("markets", "margin replay trades exactly one market")
    # The same single market order as a basket: it opens or closes the whole position at the next open.
    if set(plan) - set(TIMING_KEYS) != {"entries", "margin"} or plan["entries"] != [BASKET_ENTRY]:
        reject("execution.margin", "use one immediate-or-cancel market entry without other order rules")
    if plan["margin"]["product"] == "spot_margin_short" and plan["margin"]["side"] != "short":
        reject("execution.margin.side", "a spot margin position can only be short")


def recurring_plan(pack: dict) -> bool:
    """Capability check after linting. Unsupported instructions never get dropped."""
    plan = pack.get("execution")
    if pack.get("schema_version") != 1.1 or not isinstance(plan, dict):
        return False
    entries = plan.get("entries")
    return (
        "budget_schedule" in plan
        and set(plan) <= {"entries", "budget_schedule", "take_profits", "trailing_stop_bps", *TIMING_KEYS}
        and isinstance(entries, list)
        and bool(entries)
        and all(
            isinstance(row, dict)
            and (
                row.get("order_type") == "market"
                or (row.get("order_type") == "limit" and plan.get("limit_model") == "close_confirmed_v1")
            )
            for row in entries
        )
    )


def signal_rules(pack: dict) -> dict:
    """The signal evaluator sees only the v1 rules. The order engine retains the plan."""
    return {**{key: value for key, value in pack.items() if key != "execution"}, "schema_version": 1}
