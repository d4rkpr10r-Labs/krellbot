"""Versioned local paper limits. Every admission uses its writer's SQLite snapshot."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from decimal import Decimal

from krellbot.domain.event_contract import EXTERNAL_OWNER
from krellbot.domain.event_prices import exact, intent_is_buy, parse_fixed_point

UNITS = {"kalshi": "USD", "polymarket": "pUSD"}
_KIND = "event_family_policy_v1"
_KEY = re.compile(r"(kalshi|polymarket):[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")


class FamilyRefused(ValueError):
    """Only these fixed reasons may enter a cancellation receipt."""


def family_key(market) -> str:
    """Use the provider's event identity, never a title or ticker prefix."""
    return f"{market.id.provider}:{market.event_ticker}"


def _validate(limits):
    if not isinstance(limits, list) or len(limits) > 64:
        raise ValueError("invalid_limits")
    seen = set()
    for group in limits:
        if not isinstance(group, dict) or set(group) != {"events", "max_loss", "max_markets"}:
            raise ValueError("invalid_group")
        keys, loss, count = group["events"], group["max_loss"], group["max_markets"]
        if (
            not isinstance(keys, list)
            or not 1 <= len(keys) <= 32
            or any(not isinstance(k, str) or not _KEY.fullmatch(k) for k in keys)
            or len(set(keys)) != len(keys)
            or frozenset(keys) in seen
        ):
            raise ValueError("invalid_event")
        seen.add(frozenset(keys))
        if not isinstance(loss, dict) or set(loss) != {UNITS[k.partition(":")[0]] for k in keys}:
            raise ValueError("invalid_currency")
        if any(parse_fixed_point("max_loss", v, max_places=12) < 0 for v in loss.values()):
            raise ValueError("invalid_loss")
        if type(count) is not int or not 0 <= count <= 10000:
            raise ValueError("invalid_count")


def _limits(payload):
    try:
        limits = json.loads(payload)
        _validate(limits)
    except (ValueError, TypeError, RecursionError) as exc:
        raise FamilyRefused("family_risk_unknown") from exc
    return limits


def policy(conn):
    row = conn.execute("SELECT id,payload FROM ledger WHERE kind=? ORDER BY id DESC LIMIT 1", (_KIND,)).fetchone()
    if not row:
        return 0, []
    return row[0], _limits(row[1])


def archived_limits(conn, revision):
    """Resolve the exact historical family links used by a frozen forecast split."""
    if type(revision) is not int or not 0 <= revision < 2**63:
        raise FamilyRefused("family_risk_unknown")
    if revision == 0:
        return []
    row = conn.execute("SELECT payload FROM ledger WHERE kind=? AND id=?", (_KIND, revision)).fetchone()
    if not row:
        raise FamilyRefused("family_risk_unknown")
    return _limits(row[0])


def change(conn, body):
    if set(body) != {"limits", "revision"} or type(body["revision"]) is not int:
        raise ValueError("invalid_policy")
    _validate(body["limits"])
    if body["revision"] != policy(conn)[0]:
        raise ValueError("family_policy_changed")
    conn.execute("INSERT INTO ledger(kind,payload) VALUES (?,?)", (_KIND, json.dumps(body["limits"], sort_keys=True)))


@dataclass
class Exposure:
    loss: Decimal = Decimal(0)
    markets: set[str] = field(default_factory=set)


def _valid_key(provider, key):
    return isinstance(key, str) and key.partition(":")[0] == provider and _KEY.fullmatch(key)


def _exposure(states):
    families = {}
    unknown = set()
    for provider, state in states:
        for (owner, market), p in state.positions.items():
            if owner == EXTERNAL_OWNER:
                continue
            key = state.families.get(market)
            if not _valid_key(provider, key) or p["status"] == "unresolved":
                unknown.add(UNITS[provider])
                continue
            item = families.setdefault(key, Exposure())
            item.loss += Decimal(p["cost_basis"]) + Decimal(p["fees"]) + max(0, -Decimal(p["realized_pnl"]))
            if Decimal(p["quantity"]):
                item.markets.add(market)
        for order in state.orders.values():
            if order["status"] != "reserved" or not intent_is_buy(order["intent"]):
                continue
            key = state.families.get(order["market"])
            if not _valid_key(provider, key):
                unknown.add(UNITS[provider])
                continue
            item = families.setdefault(key, Exposure())
            item.loss += Decimal(order["reservation"])
            item.markets.add(order["market"])
    return families, unknown


def _usage(group, families, unknown):
    if unknown.intersection(group["max_loss"]):
        return {"loss": None, "markets": None, "breach": "family_risk_unknown"}
    totals = dict.fromkeys(group["max_loss"], Decimal(0))
    markets = set()
    for key in group["events"]:
        if key in families:
            totals[UNITS[key.partition(":")[0]]] += families[key].loss
            markets.update(families[key].markets)
    reason = None
    if any(total > Decimal(group["max_loss"][unit]) for unit, total in totals.items()):
        reason = "family_max_loss"
    elif len(markets) > group["max_markets"]:
        reason = "family_max_markets"
    return {
        "loss": {unit: format(total, "f") for unit, total in totals.items()},
        "markets": len(markets),
        "breach": reason,
    }


@exact
def report(conn, states):
    revision, limits = policy(conn) if conn is not None else (0, [])
    families, unknown = _exposure(states)
    rows = []
    for key, item in sorted(families.items()):
        unit = UNITS[key.partition(":")[0]]
        rows.append(
            {
                "event": key,
                "unit": unit,
                "loss": None if unit in unknown else format(item.loss, "f"),
                "markets": None if unit in unknown else len(item.markets),
            }
        )
    return {
        "schema_version": 1,
        "revision": revision,
        "limits": limits,
        "unknown_units": sorted(unknown),
        "usage": [_usage(group, families, unknown) for group in limits],
        "families": rows,
    }


@exact
def check(conn, states, key):
    groups = [g for g in policy(conn)[1] if key in g["events"]]
    if not groups:
        return
    try:
        families, unknown = _exposure(states)
    except (KeyError, TypeError, ValueError, ArithmeticError) as exc:
        raise FamilyRefused("family_risk_unknown") from exc
    for group in groups:
        reason = _usage(group, families, unknown)["breach"]
        if reason:
            raise FamilyRefused(reason)
