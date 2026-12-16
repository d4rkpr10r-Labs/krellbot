"""Validate the closed execution object added to the original spot vocabulary."""

from __future__ import annotations

import json
import re
from decimal import Context, Decimal, localcontext
from functools import lru_cache
from importlib import resources

from jsonschema import Draft202012Validator

# Free-text metadata must be portable. Never repeat a rejected value in the message.
_PRIVATE = re.compile(
    # A local path can follow punctuation directly, including Unicode
    # quotes and underscores. Keep BTC/USD and HTTP(S) references,
    # but reject credentials in the URL authority before a path or query.
    r"\bhttps?://[^\\/\s?#]*@|"
    r"(?:(?<![\w\\/])|(?<=_))(?!(?<=\bhttps:)//|(?<=\bhttp:)//)(?:~|\.{1,2}|[a-z]:)?[\\/]|"
    r"file:[\\/]+|\bbearer\s+\S|"
    r"(?:api[_ -]?key|password|secret|token|private[_ -]?notes?)\s*[:=]|"
    r"-----BEGIN .*PRIVATE KEY|hooks\.slack\.com/services/|discord\.com/api/webhooks/|api\.telegram\.org/bot",
    re.IGNORECASE,
)


@lru_cache(maxsize=1)
def _validator() -> Draft202012Validator:
    raw = resources.files(__package__).joinpath("schema-execution-v1.1.json").read_text(encoding="utf-8")
    return Draft202012Validator(json.loads(raw))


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

    if "limit_model" in plan and not any(row["order_type"] == "limit" for row in plan["entries"]):
        reject("execution.limit_model", "include at least one limit entry")
    if "margin" in plan:
        margin, risk = plan["margin"], pack.get("risk")
        if (
            set(plan) != {"entries", "margin"}
            or plan["entries"] != [{"order_type": "market", "time_in_force": "ioc", "weight_bps": 10000}]
            or "mode" in pack
            or not isinstance(pack.get("markets"), list)
            or len(pack["markets"]) != 1
            or not isinstance(risk, dict)
            or set(risk) != {"max_account_pct", "stop"}
            or not isinstance(risk.get("stop"), dict)
            or risk["stop"].get("type") != "pct"
            or (margin["product"] == "spot_margin_short" and margin["side"] != "short")
        ):
            reject("execution.margin", "use one market, one IOC entry, a percentage stop and a valid product direction")
    if "basket" in plan:
        mode, markets, risk = pack.get("mode"), pack.get("markets"), pack.get("risk")
        if (
            not isinstance(mode, dict)
            or mode.get("kind") != "rebalance"
            or set(plan) != {"entries", "basket"}
            or plan["entries"] != [{"order_type": "market", "time_in_force": "ioc", "weight_bps": 10000}]
            or not isinstance(markets, list)
            or not all(isinstance(row, dict) for row in markets)
            or not any(row.get("pair") == plan["basket"]["signal_pair"] for row in markets)
            or not isinstance(risk, dict)
            or set(risk) != {"stop", "max_account_pct"}
            or not isinstance(risk.get("stop"), dict)
            or risk["stop"].get("type") != "pct"
        ):
            reject(
                "execution.basket",
                "use rebalance targets, a declared signal pair, one IOC market order and a percentage stop",
            )
        else:
            if any(row.get("venue") != markets[0].get("venue") for row in markets):
                reject("markets", "basket assets must share one venue")
            targets = mode.get("targets")
            if (
                isinstance(targets, list)
                and all(isinstance(t, dict) and isinstance(t.get("symbol"), str) for t in targets)
                and len({t["symbol"] for t in targets}) != len(targets)
            ):
                reject("mode.targets", "use each basket symbol once")
    if "grid" in plan:
        entries = plan["entries"]
        sells = plan["grid"]["sell_limits"]
        mode = pack.get("mode")
        if isinstance(pack.get("risk"), dict) and set(pack["risk"]) - {"stop", "max_account_pct"}:
            reject(
                "execution.grid", "grid execution requires the account cap and stop without additional protection rules"
            )
        if mode is not None and mode != {"kind": "grid", "levels": len(entries)}:
            reject("mode", "grid levels must match the entry count")
        if set(plan) != {"entries", "grid"} or any(row["time_in_force"] != "gtc" for row in entries):
            reject("execution.grid", "use only resting limit buys with good-till-cancelled duration")
        elif len(sells) != len(entries) or len({Decimal(row["limit_price"]) for row in entries}) != len(entries):
            reject("execution.grid", "supply a distinct buy and a corresponding sell for every level")
        elif any(
            not sell.isprintable() or Decimal(sell) <= Decimal(row["limit_price"])
            for row, sell in zip(entries, sells, strict=True)
        ):
            reject("execution.grid", "each sell must be above its own buy price")

    schedule = plan.get("budget_schedule")
    if schedule:
        amounts = [schedule["installment_quote"], schedule["cap_quote"]]
        if not all(price.isprintable() for price in amounts) or not 0 < Decimal(amounts[0]) <= Decimal(amounts[1]):
            reject("execution.budget_schedule", "use a positive installment no larger than the total cap")
    return errors


def check_basket_allocation(pack: dict) -> list[dict]:
    """Validate a structurally correct basket before asking for any observations."""
    from krellbot.data.market_identity import market_identity

    assets = set()
    quote = None
    for market in pack["markets"]:
        identity = market_identity(market["venue"], market["pair"])
        if identity is None:
            return [{"field": "markets", "message": "use unambiguous basket pairs, with a dash when needed"}]
        asset, currency = identity
        if asset in assets or asset == currency or (quote is not None and currency != quote):
            return [{"field": "markets", "message": "use distinct basket assets with one settlement currency"}]
        assets.add(asset)
        quote = currency

    # Match basket._prepare exactly, including the precision of existing accounts.
    with localcontext(Context(prec=60)):
        goals = {row["symbol"]: Decimal(str(row["weight_pct"])) / 100 for row in pack["mode"]["targets"]}
        if sum(goals.values()) != 1:
            return [{"field": "mode.targets", "message": "basket weights must total exactly 100%"}]
        goals.setdefault(quote, Decimal(0))
        if set(goals) != assets | {quote}:
            return [{"field": "mode.targets", "message": "name each basket asset once, optionally including cash"}]
        if (1 - goals[quote]) * 100 > int(pack["risk"]["max_account_pct"]):
            return [{"field": "risk.max_account_pct", "message": "the account cap must cover all non-cash targets"}]
    return []


def recurring_plan(pack: dict) -> bool:
    """Capability check after linting. Unsupported instructions never get dropped."""
    plan = pack.get("execution")
    if pack.get("schema_version") != 1.1 or not isinstance(plan, dict):
        return False
    entries = plan.get("entries")
    return (
        "budget_schedule" in plan
        and set(plan)
        <= {"entries", "budget_schedule", "take_profits", "trailing_stop_bps", "limit_model", "time_exit_bars"}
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
