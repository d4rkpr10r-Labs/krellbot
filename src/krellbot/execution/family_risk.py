"""Versioned local paper limits. Every admission uses its writer's SQLite snapshot."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from decimal import Decimal

from krellbot.domain.event_contract import EXTERNAL_OWNER, PRODUCTION, EventContractId
from krellbot.domain.event_prices import exact, intent_is_buy, parse_fixed_point

UNITS = {"kalshi": "USD", "polymarket": "pUSD"}
_KIND = "event_family_policy_v1"
_KEY = re.compile(r"(kalshi|polymarket):[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")
# A damaged row leaves exposure unknown, never zero.
_DAMAGED = (KeyError, TypeError, ValueError, ArithmeticError, RecursionError)
MISSING = "no_event_identity"
INVALID = "invalid_event_identity"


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


def policy(conn):
    row = conn.execute("SELECT id,payload FROM ledger WHERE kind=? ORDER BY id DESC LIMIT 1", (_KIND,)).fetchone()
    if not row:
        return 0, []
    try:
        limits = json.loads(row[1])
        _validate(limits)
    except (ValueError, TypeError, RecursionError) as exc:
        raise FamilyRefused("family_risk_unknown") from exc
    return row[0], limits


def saved_links(conn):
    """The newest revision, and the events each group of every saved revision names.

    Only the groups and their event keys are read, so a revision whose limits are
    old or damaged still links. Events that are empty or cannot be read refuse: a link may be missing.
    """
    revision, links = 0, []
    for row_id, payload in conn.execute("SELECT id,payload FROM ledger WHERE kind=? ORDER BY id", (_KIND,)):
        try:
            groups = json.loads(payload)
            if not isinstance(groups, list) or not all(
                isinstance(group, dict)
                and isinstance(group.get("events"), list)
                and group["events"]
                and all(isinstance(key, str) and _KEY.fullmatch(key) for key in group["events"])
                for group in groups
            ):
                raise ValueError("invalid_event")
        except (ValueError, TypeError, RecursionError) as exc:
            raise FamilyRefused("family_risk_unknown") from exc
        revision = row_id
        links.extend(group["events"] for group in groups)
    return revision, links


def validate_change(body):
    """Refuse a malformed request before any store read."""
    if set(body) != {"limits", "revision"} or type(body["revision"]) is not int:
        raise ValueError("invalid_policy")
    _validate(body["limits"])
    # A signed zero passes the nonnegative check. Only "0" spells an empty allowance.
    if any(value.startswith("-") for group in body["limits"] for value in group["max_loss"].values()):
        raise ValueError("invalid_loss")


def change(conn, body):
    validate_change(body)
    if body["revision"] != policy(conn)[0]:
        raise ValueError("family_policy_changed")
    conn.execute("INSERT INTO ledger(kind,payload) VALUES (?,?)", (_KIND, json.dumps(body["limits"], sort_keys=True)))


@dataclass
class Exposure:
    # Each position or pending buy by its own key, so a group that names two of its events counts it once.
    items: dict = field(default_factory=dict)
    markets: set[str] = field(default_factory=set)
    unresolved: bool = False

    @property
    def loss(self) -> Decimal:
        return sum(self.items.values(), Decimal(0))


def _valid_key(provider, key):
    return isinstance(key, str) and key.partition(":")[0] == provider and _KEY.fullmatch(key)


def _holdings(state):
    """Run owners and markets of positions, open or closed, and of pending buys. External inventory never counts."""
    for owner, market in state.positions:
        if owner != EXTERNAL_OWNER:
            yield owner, market
    for order in state.orders.values():
        if order["status"] == "reserved" and intent_is_buy(order["intent"]):
            yield order["owner"], order["market"]


# Each distinct reading of one run's recorded checks: the JSON type of the decision and of its comparison, and
# the fields that name the market and its event. Unreadable JSON reads as NULL. SQLite reads each check once.
_CHECKS = """SELECT DISTINCT
  CASE WHEN json_valid(decision) THEN json_type(decision) END,
  CASE WHEN json_valid(decision) THEN json_type(decision, '$.comparison') END,
  CASE WHEN json_valid(decision) THEN json_extract(decision, '$.comparison.version', '$.comparison.provider',
    '$.comparison.market_id', '$.comparison.event') END
FROM prediction_ticks WHERE run_id = ? AND decision IS NOT NULL"""


def _checked_event(root, comparison, fields, provider, market):
    """The event a recorded check names for this market, nothing for no comparison or another market. Damage raises."""
    if root != "object" or comparison not in (None, "null", "object"):
        raise ValueError("unreadable_check")
    if comparison != "object":
        return ()
    version, source, ticker, event = json.loads(fields)
    if type(version) is not int or version != 1 or any(not isinstance(v, str) for v in (source, ticker, event)):
        raise ValueError("unreadable_check")
    if source != provider or EventContractId(provider, PRODUCTION, ticker).instrument_id != market:
        return ()
    key = f"{provider}:{event}"
    if not _valid_key(provider, key):
        raise ValueError("unreadable_check")
    return (key,)


def _recover(conn, states):
    """The event of each market without a recorded identity, when every check its own runs recorded names it.

    A prediction run checks one market. Each check keeps the event it read in
    ``comparison.event`` from the same reading that observe() records. A check
    that cannot be read, conflicting events or none at all leave the market unknown.
    """
    wanted = {}
    for provider, state in states:
        for owner, market in _holdings(state):
            if not state.families.get(market):
                wanted.setdefault((provider, market), set()).add(owner)
    if (
        not wanted
        or conn is None
        or not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='prediction_ticks'").fetchone()
    ):
        return {}
    found = {}
    for (provider, market), owners in wanted.items():
        events = set()
        for owner in owners:
            if not isinstance(owner, str) or not owner.startswith("strategy:"):
                events.add(None)
                continue
            for reading in conn.execute(_CHECKS, (owner.removeprefix("strategy:"),)):
                try:
                    events.update(_checked_event(*reading, provider, market))
                except _DAMAGED:
                    events.add(None)
        if len(events) == 1 and None not in events:
            found[provider, market] = list(events)
    return found


def _exposure(states, conn=None):
    """Exposure by event, the units a holding without a usable identity leaves unknown, and those holdings."""
    states = list(states)
    recovered = _recover(conn, states)
    families, unknown, unidentified = {}, set(), set()

    def events(provider, state, owner, market):
        keys = state.families.get(market) or recovered.get((provider, market))
        reason = MISSING if not keys else None if all(_valid_key(provider, key) for key in keys) else INVALID
        if reason:
            unknown.add(UNITS[provider])
            unidentified.add((provider, market, owner, reason))
            return ()
        # A market the provider moved to another event counts toward the limits on each.
        return keys

    for provider, state in states:
        for (owner, market), p in state.positions.items():
            if owner == EXTERNAL_OWNER:
                continue
            for key in events(provider, state, owner, market):
                item = families.setdefault(key, Exposure())
                # A known event confines an unresolved settlement to the limits on its own family.
                item.unresolved |= p["status"] == "unresolved"
                item.items[provider, owner, market] = (
                    Decimal(p["cost_basis"]) + Decimal(p["fees"]) + max(0, -Decimal(p["realized_pnl"]))
                )
                if Decimal(p["quantity"]):
                    item.markets.add(market)
        for order in state.orders.values():
            if order["status"] != "reserved" or not intent_is_buy(order["intent"]):
                continue
            for key in events(provider, state, order["owner"], order["market"]):
                item = families.setdefault(key, Exposure())
                item.items[provider, order["coid"]] = Decimal(order["reservation"])
                item.markets.add(order["market"])
    return families, unknown, unidentified


def _usage(group, families, unknown):
    if unknown.intersection(group["max_loss"]) or any(
        families[key].unresolved for key in group["events"] if key in families
    ):
        return {"loss": None, "markets": None, "breach": "family_risk_unknown"}
    items = {unit: {} for unit in group["max_loss"]}
    markets = set()
    for key in group["events"]:
        if key in families:
            items[UNITS[key.partition(":")[0]]].update(families[key].items)
            markets.update(families[key].markets)
    totals = {unit: sum(found.values(), Decimal(0)) for unit, found in items.items()}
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
    families, unknown, unidentified = _exposure(states, conn)
    rows = []
    for key, item in sorted(families.items()):
        unit = UNITS[key.partition(":")[0]]
        rows.append(
            {
                "event": key,
                "unit": unit,
                "loss": None if unit in unknown or item.unresolved else format(item.loss, "f"),
                "markets": None if unit in unknown or item.unresolved else len(item.markets),
            }
        )
    return {
        "schema_version": 1,
        "revision": revision,
        "limits": limits,
        "unknown_units": sorted(unknown),
        # Name each holding that leaves its unit unknown, so its run can be found and checked again.
        "unknown_markets": [
            {
                "provider": provider,
                "market": str(market).split(":", 3)[-1],
                "run": str(owner).removeprefix("strategy:"),
                "reason": reason,
            }
            for provider, market, owner, reason in sorted(unidentified, key=str)
        ],
        "usage": [_usage(group, families, unknown) for group in limits],
        "families": rows,
    }


def covered(conn, keys) -> bool:
    """Whether any limit names one of these events."""
    return any(key in group["events"] for group in policy(conn)[1] for key in keys)


@exact
def check(conn, states, key):
    groups = [g for g in policy(conn)[1] if key in g["events"]]
    if not groups:
        return
    try:
        families, unknown, _ = _exposure(states, conn)
    except _DAMAGED as exc:
        raise FamilyRefused("family_risk_unknown") from exc
    for group in groups:
        reason = _usage(group, families, unknown)["breach"]
        if reason:
            raise FamilyRefused(reason)
