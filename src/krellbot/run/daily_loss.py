"""Daily-loss entry gate: per-arm equity and each UTC day's opening value.

An arm may carry ``daily_loss_limit_pct`` (``config.ArmedPack``): a percent of
its starting cash on paper or the free quote balance captured at live arm.
Legacy reserved live arms retain their original basis. Off by default. Every tick that acts on a bar measures the
arm's equity just before its entry decision, with or without a limit, and
persists it with the UTC day's opening value in
``<home>/run/daily-loss-<venue>.json`` (written under the venue's tick lock).

Equity of the ownership identity ``(pack, venue, pair, mode)``::

    starting cash
    + the net cash of its attributed fills: each sell's notional x (1 - fee),
      less each buy's notional x (1 + fee), at the venue's taker fee
    + its attributed quantity x the latest close

Quantities are what the journal records attributed to the identity say
executed, the same records ``reconcile.project_ownership`` credits
(reconciled records included), never requested sizes. A resting stop fill
the tick has seen but not journaled yet counts as a sell of that quantity.
Prices come from the venue fills that name a record's orders: by fill id
(``stop_fill_ids``), by client order id (``resolved_coid``, ``entry_coid``,
or the Outbox exit intent of a tick record's bar), or by ``order_coid``.
A quantity that no fill names has no price, and equity is then uncomputable
(``entry_fill_unlinked`` for a buy, ``fill_price_unknown`` for a sell).
A buy is priced only once the fills that name it cover its whole journaled
quantity: a few of an entry's fills, at prices that need not match the rest,
are not its cost, so until the venue shows fills for all of it the buy has
no price (``entry_fill_unlinked``) and nothing of it is cached. Its whole
quantity spans every record journaled under its coid: an entry
``run._account_intent`` sees ``partial``, then ``filled``, is two records,
and fills that cover each on its own need not cover both. So the records
are priced together, only from fills that cover all of them at once.
Live exit deltas use the same whole-order rule. A new delta invalidates the
cached value for the smaller set of records. Live stop rows keep their exact
fill IDs, and a fill named by a stop cannot also price an exit.
Repricing an old live sale cannot reconstruct today's prior opening and
low. If those marks exist, limited entries stay held until the next UTC day.
Paper fills always name their orders. Live adapters name a fill's order
from the venue's own record of it: Kraken follows a trade's ``ordertxid`` to
the order's ``cl_ord_id``, Coinbase a fill's ``order_id`` to the order's
``client_order_id``, for buys as for sells. So a live entry is priced from
the fills that name its coid. A live buy that no fill names, or whose named
fills cover only part of it (some or all of its fills have left the venue's
recent window before it was first priced, or the venue shows no record of
its order), leaves equity uncomputable, and an arm with a limit then holds
entries with ``loss_limit_unavailable``. This fails closed
on live by the owner's decision; no modelled price stands in.

Each record's net cash is cached by a digest of the record the first time it
is priced, so a live fill that later leaves the venue's recent window still
counts. A cached value never changes. A buy's records are cached together:
its cost is priced once, for all of its quantity, and shared between its
records not cached yet, after the buy part of each record cached before
(while it was the buy's only record, or by an earlier build). The cached
values then add up to that cost once, and a reload reads the same total.
External inventory and other identities' records never count.
Equity spans the identity's whole journal history, as ownership does; the
gate only reads changes within one UTC day.

The day's opening value is the first equity measured in that UTC day of the
tick clock, recorded once; ``day_low`` is the lowest equity measured since.
When ``day_open - day_low`` reaches the limit (``starting_cash x pct / 100``),
entries are refused with ``daily_loss_limit`` for the rest of the day.
Equity that cannot be computed (no usable limit or starting cash, ambiguous
ownership, a quantity with no price, an unreadable state file) refuses them
with ``loss_limit_unavailable``. Exits and stops are never gated here.
Decimal throughout, in a fixed context, so the same inputs give the same
result.
"""

from __future__ import annotations

import datetime
import hashlib
import json
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from decimal import Context, Decimal, Inexact, InvalidOperation, localcontext
from pathlib import Path
from typing import Any

from krellbot import paths as kb_paths
from krellbot.storage.database import OperationalStore

from .reconcile import OwnershipIdentity, OwnershipProjection, _qty, _record_mode, _text, _tick_records

CODE_DAILY_LOSS_LIMIT = "daily_loss_limit"
CODE_LOSS_LIMIT_UNAVAILABLE = "loss_limit_unavailable"
SCHEMA_VERSION = 1
# Each quantity field a tick record carries, and the side of the fill behind it.
_FIELDS = (("entry_qty", "buy"), ("exit_qty", "sell"), ("stop_qty", "sell"))
# Fixed so the result never depends on a caller's decimal context.
_CONTEXT = Context(prec=28)


@dataclass(frozen=True)
class Measure:
    """One equity measurement: the value, or why there is none, plus newly priced records."""

    equity: Decimal | None
    reason: str | None = None
    priced: dict[str, str] = field(default_factory=dict)
    # Digests of every attributed record measured; None when measuring stopped early.
    keys: frozenset[str] | None = None
    legacy_sale: bool = False


def state_path(home: Path, venue: str) -> Path:
    return Path(home) / "run" / f"daily-loss-{venue}.json"


def arm_key(identity: OwnershipIdentity) -> str:
    """The arm's key in its venue's state file."""
    return f"{identity.pack_id}|{identity.pair}|{identity.mode}"


def utc_day(now: float) -> str:
    return datetime.datetime.fromtimestamp(int(now), tz=datetime.timezone.utc).date().isoformat()


def read_states(home: Path, venue: str) -> dict[str, dict] | None:
    """Per-arm states for ``venue``: empty without a file, None when the file cannot be read."""
    try:
        raw = state_path(home, venue).read_bytes()
    except FileNotFoundError:
        return {}
    except OSError:
        return None
    try:
        document = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        return None
    arms = document.get("arms") if isinstance(document, dict) else None
    if not isinstance(arms, dict):
        return None
    return {key: value for key, value in arms.items() if isinstance(key, str) and isinstance(value, dict)}


def write_states(home: Path, venue: str, arms: dict[str, dict]) -> None:
    payload = {"schema_version": SCHEMA_VERSION, "arms": dict(sorted(arms.items()))}
    data = json.dumps(payload, sort_keys=True, separators=(",", ":")) + "\n"
    kb_paths.atomic_write(state_path(home, venue), data.encode("utf-8"))


class _CashFlows(dict[str, str]):
    """Amounts keyed by journal digest, with separate evidence for live exit orders."""

    def __init__(self) -> None:
        super().__init__()
        self.exit_sources: dict[str, list[str]] = {}


def cached_cash_flows(state: dict | None) -> _CashFlows:
    cached = _CashFlows()
    if not isinstance(state, dict) or not isinstance(state.get("cash_flows"), dict):
        return cached
    cached.update({k: v for k, v in state["cash_flows"].items() if isinstance(k, str) and isinstance(v, str)})
    saved = state.get("exit_sources")
    if isinstance(saved, dict):
        for key, sources in saved.items():
            if (
                key in cached
                and isinstance(sources, list)
                and sources
                and all(
                    isinstance(token, str) and len(token) == 64 and all(c in "0123456789abcdef" for c in token)
                    for token in sources
                )
            ):
                cached.exit_sources[key] = sources
    return cached


def measure(
    home: Path,
    identity: OwnershipIdentity,
    *,
    ownership: OwnershipProjection,
    starting_cash: Decimal | None,
    fills: Iterable[Any],
    candles: list,
    cached: dict[str, str],
    fee_bps: int,
    hold_coid: Callable[[str], str],
    stop_fill_ids: Iterable[str] = (),
    stop_fill_qty: Decimal = Decimal(0),
) -> Measure:
    """The identity's equity now; see the module docstring for the formula.

    ``hold_coid`` maps a venue fill id to the coid of the exit hold
    (``run._unlinked_sell_coid``) an operator resolve of that sell names.
    ``StoreError`` from reading the Outbox propagates.
    """
    with localcontext(_CONTEXT):
        if not _usable_cash(starting_cash):
            return Measure(None, "starting_cash_unknown")
        if ownership.ambiguous:
            return Measure(None, "ownership_ambiguous")
        if not candles:
            return Measure(None, "no_close")
        last_close = _decimal(getattr(candles[-1], "close", None))
        if last_close is None:
            return Measure(None, "no_close")
        fills = list(fills)
        fee = Decimal(fee_bps) / Decimal(10_000)
        exits: dict[int, set[str]] | None = None

        def exit_coids(bar_ts: object) -> set[str]:
            nonlocal exits
            if exits is None:
                exits = _exit_coids(home, identity)
            return exits.get(bar_ts, set()) if isinstance(bar_ts, int) else set()

        records = attributed_records(home, identity)
        priced = _CashFlows()
        exit_prices: dict[int, Decimal | None] = {}
        invalid_keys: set[str] = set()
        ambiguous_stops: set[int] = set()
        disputed: set[str] = set()
        # Detect legacy amounts before grouping split exits or pruning unpriced
        # records. Neither fresh fills nor a new cache can repair past daily marks.
        legacy_sale = any(
            key.removeprefix("whole-sells:") in cached for key, _ in records if key.startswith("whole-sells:")
        )
        if identity.mode == "live":
            disputed = _disputed_sell_ids(identity.pair, fills)
            stop_ids, ambiguous_stops = _live_stop_sources(records, disputed)
            available = [fill for fill in fills if getattr(fill, "id", None) not in stop_ids]
            exit_prices, invalid_keys, priced.exit_sources = _live_exit_cash(
                identity, records, available, fee, hold_coid, exit_coids, cached, stop_ids | disputed
            )
            invalid_keys.update(key for key, record in records if id(record) in ambiguous_stops)
            cached = {key: value for key, value in cached.items() if key not in invalid_keys}

        def record_cash(record: dict, buy: Decimal | None = None) -> tuple[Decimal | None, str | None]:
            if id(record) in ambiguous_stops:
                return None, "fill_price_unknown"
            return _record_cash(
                identity,
                record,
                fills=fills,
                fee=fee,
                hold_coid=hold_coid,
                exit_coids=exit_coids,
                buy=buy,
                live_exit=exit_prices.get(id(record)),
            )

        # Why a quantity had no price; kept as a set so the reason does not
        # depend on record order.
        unpriced: set[str] = set()
        # Each buy's records are priced together, first: by position, each
        # record's value, or None while its buy has no price.
        grouped: dict[int, Decimal | None] = {}
        for coid, members in _buy_groups(records).items():
            values, reason = _buy_cash(
                identity,
                coid,
                [records[index] for index in members],
                cached=cached,
                fills=fills,
                fee=fee,
                hold_coid=hold_coid,
                record_cash=record_cash,
            )
            if values is None:
                unpriced.add(reason or "entry_fill_unlinked")
            for position, index in enumerate(members):
                grouped[index] = None if values is None else values[position]
        cash = Decimal(0)
        for index, (key, record) in enumerate(records):
            value = _decimal(cached.get(key))
            if index in grouped:
                together = grouped[index]
                if together is None:
                    continue  # its buy has no price: nothing of it is cached
                if value is None:
                    value = together
                    priced[key] = str(value)
            elif value is None:
                value, reason = record_cash(record)
                if value is None:
                    # Keep pricing the rest, so their fills are cached while the venue shows them.
                    unpriced.add(reason or "fill_price_unknown")
                    continue
                priced[key] = str(value)
            cash += value
        qty = ownership.attributable_qty
        if stop_fill_qty > 0:
            pending_ids = set(stop_fill_ids)
            pending = None
            if not pending_ids.intersection(disputed):
                pending = _cash(identity.pair, "sell", stop_fill_qty, fills, set(), pending_ids, hold_coid, fee)
            if pending is None:
                unpriced.add("fill_price_unknown")
            else:
                cash += pending
                qty = max(qty - stop_fill_qty, Decimal(0))
        keys = frozenset(key for key, _record in records if key not in invalid_keys)
        if unpriced:
            return Measure(None, min(unpriced), priced, keys, legacy_sale)
        return Measure(starting_cash + cash + qty * last_close, None, priced, keys, legacy_sale)


def attributed_records(home: Path, identity: OwnershipIdentity) -> list[tuple[str, dict]]:
    """``identity``'s journal records with a quantity, in journal order, each with its digest.

    A record counts when it names the identity's pack and every one of its
    venue, pair and mode, exactly as ``project_ownership`` credits it. The
    digest covers the whole record; identical records are told apart by
    occurrence.
    """
    expected = (identity.venue, identity.pair, identity.mode)
    seen: dict[str, int] = {}
    out: list[tuple[str, dict]] = []
    for record in _tick_records(home):
        detail = record.get("detail")
        if record.get("pack") != identity.pack_id or not isinstance(detail, dict):
            continue
        if (_text(record.get("venue")), _text(detail.get("pair")), _record_mode(detail)) != expected:
            continue
        if all(_qty(detail, name) == 0 for name, _side in _FIELDS):
            continue
        canonical = json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:32]
        if identity.mode == "live" and any(_qty(detail, name) != 0 for name in ("exit_qty", "stop_qty")):
            digest = "whole-sells:" + digest
        occurrence = seen.get(digest, 0)
        seen[digest] = occurrence + 1
        out.append((digest if occurrence == 0 else f"{digest}:{occurrence}", record))
    return out


def observe(previous: dict | None, measured: Measure, *, now: float) -> dict:
    """The arm's state after ``measured``: equity, the day's opening value (once) and its low."""
    previous = previous if isinstance(previous, dict) else {}
    today = utc_day(now)
    flows = cached_cash_flows(previous)
    sources = flows.exit_sources.copy()
    if isinstance(measured.priced, _CashFlows):
        sources.update(measured.priced.exit_sources)
    if measured.keys is not None:
        flows = {key: value for key, value in flows.items() if key in measured.keys}
    flows.update(measured.priced)
    same_day = previous.get("day") == today
    day_open = _decimal(previous.get("day_open")) if same_day else None
    day_low = _decimal(previous.get("day_low")) if same_day else None
    unreliable_day = same_day and (
        previous.get("legacy_sale_basis") is True
        or (measured.legacy_sale and (day_open is not None or day_low is not None))
    )
    equity = measured.equity
    if equity is not None:
        if day_open is None:
            day_open = equity
        day_low = equity if day_low is None else min(day_low, equity)
    state: dict = {
        "cash_flows": dict(sorted(flows.items())),
        "day": today,
        "day_open": None if day_open is None else str(day_open),
        "day_low": None if day_low is None else str(day_low),
        "equity": None if equity is None else str(equity),
        "equity_ts": int(now),
    }
    retained = {key: ids for key, ids in sources.items() if key in flows}
    if retained:
        state["exit_sources"] = retained
    if unreliable_day:
        state["legacy_sale_basis"] = True
    if equity is None:
        state["unavailable"] = measured.reason or "unknown"
    return state


def assess(
    limit_pct: Decimal | None, starting_cash: Decimal | None, state: dict | None, *, now: float
) -> tuple[str | None, str | None]:
    """``(refusal code, reason)`` for an arm's entries; ``(None, None)`` when nothing holds them.

    ``state`` is the arm's state for the tick clock's day. A state from an
    earlier day holds nothing: the next tick opens the new day.
    """
    if limit_pct is None:
        return None, None
    if not _usable_pct(limit_pct):
        return CODE_LOSS_LIMIT_UNAVAILABLE, "limit_invalid"
    if not _usable_cash(starting_cash):
        return CODE_LOSS_LIMIT_UNAVAILABLE, "starting_cash_unknown"
    if not isinstance(state, dict) or state.get("day") != utc_day(now):
        return None, None
    with localcontext(_CONTEXT):
        day_open, day_low = _decimal(state.get("day_open")), _decimal(state.get("day_low"))
        if (
            day_open is not None
            and day_low is not None
            and day_open - day_low >= limit_amount(starting_cash, limit_pct)
        ):
            return CODE_DAILY_LOSS_LIMIT, None
    if _decimal(state.get("equity")) is None:
        reason = state.get("unavailable")
        return CODE_LOSS_LIMIT_UNAVAILABLE, reason if isinstance(reason, str) else "unknown"
    # Keep an already tripped limit above. Otherwise do not grant fresh
    # headroom by resetting the opening value partway through the UTC day.
    if state.get("legacy_sale_basis") is True:
        return CODE_LOSS_LIMIT_UNAVAILABLE, "legacy_sale_basis"
    return None, None


def limit_amount(starting_cash: Decimal, limit_pct: Decimal) -> Decimal:
    with localcontext(_CONTEXT):
        return starting_cash * limit_pct / Decimal(100)


def project(home: Path, armed: Any, *, now: float) -> dict:
    """What the Workstation shows for ``armed``: its limit and the gate as of its last tick."""
    identity = OwnershipIdentity(pack_id=armed.pack_id, venue=armed.venue, pair=armed.pair, mode=armed.mode)
    states = read_states(home, armed.venue)
    state = (states or {}).get(arm_key(identity)) or {}
    limit, cash = armed.daily_loss_limit_pct, armed.daily_loss_basis
    if armed.mode == "live" and armed.live_loss_basis is not None and cash is None:
        code, reason = CODE_LOSS_LIMIT_UNAVAILABLE, "starting_cash_unknown"
    elif limit is not None and states is None:
        code, reason = CODE_LOSS_LIMIT_UNAVAILABLE, "state_unreadable"
    else:
        code, reason = assess(limit, cash, state, now=now)
    usable = _usable_pct(limit) and _usable_cash(cash)
    return {
        "venue": armed.venue,
        "pair": armed.pair,
        "mode": armed.mode,
        "daily_loss_limit_pct": plain(limit),
        "starting_cash": plain(cash),
        "limit_amount": plain(limit_amount(cash, limit)) if usable else None,
        "day": state.get("day") if isinstance(state.get("day"), str) else None,
        "day_open": plain(_decimal(state.get("day_open"))),
        "day_low": plain(_decimal(state.get("day_low"))),
        "equity": plain(_decimal(state.get("equity"))),
        "code": code,
        "reason": reason,
    }


def plain(value: Decimal | None) -> str | None:
    """A Decimal as plain text without exponent or trailing zeros."""
    if value is None:
        return None
    if not value.is_finite():
        return str(value)
    if value.is_zero():
        return "0"
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


# ---- internals ---------------------------------------------------------------------------


def _record_cash(
    identity: OwnershipIdentity,
    record: dict,
    *,
    fills: list,
    fee: Decimal,
    hold_coid: Callable[[str], str],
    exit_coids: Callable[[object], set[str]],
    buy: Decimal | None = None,
    live_exit: Decimal | None = None,
) -> tuple[Decimal | None, str | None]:
    """The net cash of one attributed record, or ``(None, reason)`` when a quantity in it has no price.

    Only a fill that names the record's order prices it: a buy no fill names,
    or whose named fills cover less than its quantity, is
    ``entry_fill_unlinked``, never a modelled or partial price. ``buy``,
    when given, stands for the record's buy quantity: what ``_buy_cash``
    priced for it together with the other records of its order.
    """
    detail = record["detail"]
    bar_ts = record.get("bar_ts")
    resolved = _text(detail.get("resolved_coid"))
    ids = _fill_ids(detail)
    total = Decimal(0)
    for name, side in _FIELDS:
        qty = _qty(detail, name)
        if qty is None:
            return None, "fill_price_unknown"
        if qty == 0:
            continue
        if side == "buy" and buy is not None:
            total += buy
            continue
        if name == "exit_qty" and identity.mode == "live":
            if live_exit is None:
                return None, "fill_price_unknown"
            total += live_exit
            continue
        if name == "stop_qty" and identity.mode == "live":
            coids, fill_ids = set(), ids
        elif resolved is not None:
            # A reconciled record: the intent's own coid names its fills (an
            # exit hold's coid names the sell it holds), plus any stop fill ids.
            coids, fill_ids = {resolved}, ids
        elif name == "entry_qty":
            entry = _text(detail.get("entry_coid"))
            coids, fill_ids = ({entry} if entry else set()), set()
        elif name == "exit_qty":
            coids, fill_ids = exit_coids(bar_ts), set()
        else:
            coids, fill_ids = set(), ids
        value = _cash(
            identity.pair,
            side,
            qty,
            fills,
            coids,
            fill_ids,
            hold_coid,
            fee,
            whole=side == "buy" or identity.mode == "live",
        )
        if value is None:
            return None, "entry_fill_unlinked" if side == "buy" else "fill_price_unknown"
        total += value
    return total, None


def _disputed_sell_ids(pair: str, fills: list) -> set[str]:
    """Repeated reports may overlap, but their economic terms must agree before pricing or cache reuse."""
    seen: dict[str, tuple[Decimal | None, ...]] = {}
    disputed: set[str] = set()
    for fill in fills:
        if getattr(fill, "pair", None) != pair or getattr(fill, "side", None) != "sell":
            continue
        fill_id = getattr(fill, "id", None)
        if not fill_id:
            continue
        fields = ("qty", "price", "managed_qty", "cash_delta") if hasattr(fill, "cash_delta") else ("qty", "price")
        terms = tuple(_decimal(getattr(fill, field, None)) for field in fields)
        if seen.setdefault(fill_id, terms) != terms:
            disputed.add(fill_id)
    return disputed


def _live_stop_sources(records: list[tuple[str, dict]], disputed: set[str]) -> tuple[set[str], set[int]]:
    """Disallow missing or reused stop fill IDs and reserve named fills for the stop rows."""
    owners: dict[str, int] = {}
    ambiguous: set[int] = set()
    for _, record in records:
        detail = record["detail"]
        if _qty(detail, "stop_qty") == 0:
            continue
        ids = _fill_ids(detail)
        if not ids or ids.intersection(disputed):
            ambiguous.add(id(record))
        for fill_id in ids:
            owner = owners.setdefault(fill_id, id(record))
            if owner != id(record):
                ambiguous.update((owner, id(record)))
    return set(owners), ambiguous


def _live_exit_cash(
    identity: OwnershipIdentity,
    records: list[tuple[str, dict]],
    fills: list,
    fee: Decimal,
    hold_coid: Callable[[str], str],
    exit_coids: Callable[[object], set[str]],
    cached: dict[str, str],
    stop_ids: set[str],
) -> tuple[dict[int, Decimal | None], set[str], dict[str, list[str]]]:
    """Price one complete live exit order, regardless of how many deltas were journaled."""
    groups: dict[str, list[int]] = {}
    invalid: set[str] = set()
    prices: dict[int, Decimal | None] = {}
    for index, (key, record) in enumerate(records):
        detail = record["detail"]
        if _qty(detail, "exit_qty") == 0:
            continue
        declared = _text(detail.get("resolved_coid"))
        candidates = {declared} if declared else exit_coids(record.get("bar_ts"))
        if len(candidates) == 1:
            groups.setdefault(next(iter(candidates)), []).append(index)
        else:
            invalid.add(key)

    # Bind cached proceeds to the venue fills that funded them. A later
    # lookback can show the same fill under another order without showing
    # the first order at all. Never accept a pre-provenance exit cache.
    claims = _exit_fill_claims(identity.pair, fills, groups.keys(), hold_coid)
    saved = cached.exit_sources if isinstance(cached, _CashFlows) else {}
    evidence: dict[str, list[str]] = {}
    reusable: set[str] = set()
    owners: dict[str, set[str]] = {}

    reserved = {hashlib.sha256(fill_id.encode("utf-8")).hexdigest() for fill_id in stop_ids}
    for coid, indexes in groups.items():
        # A larger journaled order must be covered again in full. Old cache
        # entries for a smaller cohort cannot keep counting after another delta.
        if len(indexes) > 1:
            cohort = hashlib.sha256("|".join(records[i][0] for i in indexes).encode("ascii")).hexdigest()[:32]
            for index in indexes:
                key, record = records[index]
                records[index] = (f"{key}:{cohort}", record)
        # Restore only a complete cohort. Its first record carries the
        # source list once, even for an order split across many ticks.
        base = records[indexes[0]][0]
        sources = claims.get(coid, set())
        if base in saved and all(_decimal(cached.get(records[i][0])) is not None for i in indexes):
            sources = set(saved[base])
            reusable.add(coid)
        if not sources:
            invalid.update(records[i][0] for i in indexes)
        else:
            evidence[base] = sorted(sources)
        for source in sources | claims.get(coid, set()):
            owners.setdefault(source, set()).add(coid)

    ambiguous = {order for source, names in owners.items() if len(names) > 1 or source in reserved for order in names}
    for coid, indexes in groups.items():
        members = [records[i] for i in indexes]
        if coid in ambiguous or any(key in invalid for key, _ in members):
            invalid.update(key for key, _ in members)
            continue
        if coid in reusable:
            continue
        # Replace the cohort in one calculation whenever any member is missing.
        invalid.update(key for key, _ in members)
        quantities = [_qty(record["detail"], "exit_qty") for _, record in members]
        if any(qty is None or qty <= 0 for qty in quantities):
            continue
        sizes = [qty for qty in quantities if qty is not None]
        quantity = sum(sizes, Decimal(0))
        value = _cash(identity.pair, "sell", quantity, fills, {coid}, set(), hold_coid, fee, whole=True)
        if value is None:
            continue
        remaining = value
        for qty, (_, record) in zip(sizes[:-1], members[:-1], strict=True):
            share = value * qty / quantity
            prices[id(record)] = share
            remaining -= share
        prices[id(members[-1][1])] = remaining
    return prices, invalid, evidence


def _exit_fill_claims(
    pair: str, fills: list, orders: Iterable[str], hold_coid: Callable[[str], str]
) -> dict[str, set[str]]:
    """Collect stable source fingerprints even when only one order exists so far."""
    known = set(orders)
    claims: dict[str, set[str]] = {}
    for fill in fills:
        if getattr(fill, "pair", None) != pair or getattr(fill, "side", None) != "sell":
            continue
        qty, price = _decimal(getattr(fill, "qty", None)), _decimal(getattr(fill, "price", None))
        if qty is None or qty <= 0 or price is None or price <= 0:
            continue
        coid = getattr(fill, "coid", None)
        fill_id = getattr(fill, "id", "") or ""
        names = {coid, getattr(fill, "order_coid", None)}
        if fill_id:
            names.add(hold_coid(fill_id))
        matching = known.intersection(names)
        if matching:
            key = fill_id or (coid, getattr(fill, "ts_ms", None), qty, price)
            source = hashlib.sha256(str(key).encode("utf-8")).hexdigest()
            for order in matching:
                claims.setdefault(order, set()).add(source)
    return claims


def _buy_groups(records: list[tuple[str, dict]]) -> dict[str, list[int]]:
    """The positions of the records each buy order's coid names, in journal order.

    A record's buy is named by the coid ``_record_cash`` prices it from: its
    ``resolved_coid`` when it was reconciled, else its ``entry_coid``. An
    entry seen ``partial``, then ``filled``, is two records under one coid.
    A record whose buy quantity is unreadable still joins its coid, so the
    others are never priced without it. A buy that names no coid has no
    group: no fill names it (``entry_fill_unlinked``).
    """
    groups: dict[str, list[int]] = {}
    for index, (_key, record) in enumerate(records):
        detail = record["detail"]
        if _qty(detail, "entry_qty") == 0:
            continue
        coid = _text(detail.get("resolved_coid")) or _text(detail.get("entry_coid"))
        if coid is not None:
            groups.setdefault(coid, []).append(index)
    return groups


def _buy_cash(
    identity: OwnershipIdentity,
    coid: str,
    members: list[tuple[str, dict]],
    *,
    cached: dict[str, str],
    fills: list,
    fee: Decimal,
    hold_coid: Callable[[str], str],
    record_cash: Callable[..., tuple[Decimal | None, str | None]],
) -> tuple[list[Decimal] | None, str | None]:
    """The net cash of each of one buy's records (``_buy_groups``), or ``(None, reason)`` for all of them.

    The records are priced together. The fills that name ``coid`` must cover
    all of their buy quantity at once: two records of 0.10 that 0.10 of
    fills covers each on its own are not priced (``entry_fill_unlinked``),
    let alone as 0.20 at those fills' price. A record with another quantity
    that has no price leaves the whole buy unpriced too. An unpriced buy
    gives no record a value, so nothing of it is cached.

    Once covered, the buy's cost is priced once, for its whole quantity, at
    the fills' volume-weighted price. A record cached before (priced alone
    while it was the buy's only record, or by an earlier build) keeps its
    value: its buy part, the value less the cash of its other quantities,
    counts toward that cost. The records not cached yet share the rest in
    proportion to their quantities, the last taking what rounding leaves, so
    their shares add up to the rest exactly. The records' values then add up
    to the buy's cost once, plus their other quantities' cash, whatever was
    cached before; the next pass reads that total back from the cache.
    """
    known = [_decimal(cached.get(key)) for key, _record in members]
    if None not in known:
        return [value for value in known if value is not None], None  # cached whole
    # Checked in _record_cash's order, so one record gives the same reason as
    # before: its buy quantity, the buy's fills, then its other quantities.
    quantities: list[Decimal] = []
    ids: set[str] = set()
    for _key, record in members:
        detail = record["detail"]
        qty = _qty(detail, "entry_qty")
        if qty is None:
            return None, "fill_price_unknown"
        quantities.append(qty)
        if _text(detail.get("resolved_coid")) is not None:
            ids |= _fill_ids(detail)  # a reconciled record's fills may be named by id too, as in _record_cash
    bought = quantities[0]  # summed without a leading zero: one record is priced exactly as before
    for qty in quantities[1:]:
        bought += qty
    cost = _cash(identity.pair, "buy", bought, fills, {coid}, ids, hold_coid, fee, whole=True)
    if cost is None:
        return None, "entry_fill_unlinked"
    others: list[Decimal] = []  # each record's net cash apart from its buy
    for _key, record in members:
        other, reason = record_cash(record, buy=Decimal(0))
        if other is None:
            return None, reason or "fill_price_unknown"
        others.append(other)
    rest = cost
    for value, other in zip(known, others, strict=True):
        if value is not None:
            rest -= value - other
    fresh = [position for position, value in enumerate(known) if value is None]
    fresh_qty = sum((quantities[position] for position in fresh), Decimal(0))
    shares = [rest * quantities[position] / fresh_qty for position in fresh[:-1]]
    last = rest
    for share in shares:
        last -= share
    share_of = dict(zip(fresh, [*shares, last], strict=True))
    values: list[Decimal] = []
    for position, ((_key, record), value) in enumerate(zip(members, known, strict=True)):
        if value is None:
            value, reason = record_cash(record, buy=share_of[position])
            if value is None:
                return None, reason or "fill_price_unknown"
        values.append(value)
    return values, None


def _fill_ids(detail: dict) -> set[str]:
    """The venue fill ids a record names (``stop_fill_ids``)."""
    raw = detail.get("stop_fill_ids")
    return {i for i in raw if isinstance(i, str) and i} if isinstance(raw, list) else set()


def _cash(
    pair: str,
    side: str,
    qty: Decimal,
    fills: list,
    coids: set[str],
    ids: set[str],
    hold_coid: Callable[[str], str],
    fee: Decimal,
    *,
    whole: bool = False,
) -> Decimal | None:
    """Signed net cash of ``qty`` at the volume-weighted price of the fills that name it.

    With ``whole``, None unless those fills cover all of ``qty``: the fills
    a venue still shows may be only some of an order's, at other prices.
    """
    coids = {coid for coid in coids if coid}
    if not coids and not ids:
        return None
    matched: dict[object, tuple[Decimal, Decimal]] = {}
    exact = {}
    for fill in fills:
        if getattr(fill, "pair", None) != pair or getattr(fill, "side", None) != side:
            continue
        fill_id = getattr(fill, "id", "") or ""
        named = (
            (fill_id and fill_id in ids)
            or getattr(fill, "coid", None) in coids
            or getattr(fill, "order_coid", None) in coids
            or (fill_id and coids and hold_coid(fill_id) in coids)
        )
        if not named:
            continue
        fill_qty, price = _decimal(getattr(fill, "qty", None)), _decimal(getattr(fill, "price", None))
        if fill_qty is None or price is None or fill_qty <= 0 or price <= 0:
            continue
        if hasattr(fill, "cash_delta"):
            amount = _decimal(fill.cash_delta)
            managed = _decimal(fill.managed_qty)
            if (
                amount is None
                or managed is None
                or managed <= 0
                or managed > fill_qty
                or (amount >= 0 if side == "buy" else amount <= 0)
            ):
                return None
            exact[fill_id] = (managed, amount)
        matched[fill_id or (getattr(fill, "coid", None), getattr(fill, "ts_ms", None), fill_qty, price)] = (
            fill_qty,
            price,
        )
    if exact:
        # For v2 public markets quote cash includes the actual charged fee.
        # A buy may protect fewer base units than the gross amount purchased.
        if exact.keys() != matched.keys() or sum(q for q, _ in exact.values()) != qty:
            return None
        return sum(delta for _, delta in exact.values())
    volume = sum((q for q, _p in matched.values()), Decimal(0))
    if volume <= 0 or (whole and volume < qty):
        return None
    notional = qty * sum((q * p for q, p in matched.values()), Decimal(0)) / volume
    return notional * (1 - fee) if side == "sell" else -(notional * (1 + fee))


def _exit_coids(home: Path, identity: OwnershipIdentity) -> dict[int, set[str]]:
    """The coids of ``identity``'s exit intents by bar, from the Outbox (committed before any send)."""
    path = Path(home) / "ops.sqlite"
    if not path.exists():
        return {}
    out: dict[int, set[str]] = {}
    for _row_id, kind, payload in OperationalStore(path).read_ledger():
        if kind != "outbox":
            continue
        try:
            record = json.loads(payload)
            body = json.loads(record["body"])
        except (json.JSONDecodeError, KeyError, TypeError):
            continue
        if not isinstance(record, dict) or not isinstance(body, dict):
            continue
        if (record.get("venue"), record.get("mode")) != (identity.venue, identity.mode):
            continue
        if body.get("kind") != "exit" or body.get("pair") != identity.pair or body.get("pack_id") != identity.pack_id:
            continue
        bar_ts, coid = body.get("bar_ts"), record.get("coid")
        if isinstance(bar_ts, int) and not isinstance(bar_ts, bool) and isinstance(coid, str) and coid:
            out.setdefault(bar_ts, set()).add(coid)
    return out


def _decimal(raw: object) -> Decimal | None:
    """A finite Decimal from a Decimal, an int or a decimal string; None otherwise."""
    if isinstance(raw, bool) or not isinstance(raw, (Decimal, int, str)):
        return None
    try:
        value = raw if isinstance(raw, Decimal) else Decimal(str(raw))
    except (InvalidOperation, ValueError):
        return None
    return value if value.is_finite() else None


def _usable_pct(pct: Decimal | None) -> bool:
    return isinstance(pct, Decimal) and pct.is_finite() and Decimal(0) < pct <= Decimal(100)


def live_basis(transport: Any, venue: str, pair: str) -> Decimal | None:
    """Read available quote only, after permission and exact-market checks."""
    from http.client import HTTPException

    from krellbot.application.live_preflight import PreflightTransportError, VenueBackedPreflightTransport
    from krellbot.config import live_quote_basis
    from krellbot.run import _base_quote
    from krellbot.venues.kraken import balance_assets

    if getattr(transport, "account", None) != venue or venue not in ("kraken", "coinbase"):
        return None
    split = _base_quote(pair)
    quote = split[1]
    if not quote:
        return None
    try:
        if not isinstance(transport, VenueBackedPreflightTransport):
            funds = transport.balances()
            if venue == "kraken":
                _, quote = balance_assets(pair, split, funds)
            free = _decimal(funds.get(quote))
        elif venue == "kraken":
            # Balance includes funds held for orders. BalanceEx identifies
            # those holds. Do not include borrowing capacity in the basis.
            reply = transport._venue._send_once("BalanceEx", {})
            if reply.get("error") != []:
                return None
            rows = reply["result"]
            _, quote = balance_assets(pair, split, rows)
            row = rows[quote]
            total, held = _decimal(row["balance"]), _decimal(row["hold_trade"])
            if total is None or held is None or held < 0 or _decimal(row.get("credit_used", "0")) != 0:
                return None
            with localcontext(_CONTEXT) as ctx:
                ctx.traps[Inexact] = True
                free = total - held
        else:
            reply = transport._venue._get("/api/v3/brokerage/accounts")
            if reply.get("has_next", False) is not False or reply.get("cursor") or reply.get("error"):
                return None
            # Reject duplicate matches instead of selecting an arbitrary wallet.
            [row] = [r for r in reply["accounts"] if r["currency"] == quote]
            available = row["available_balance"]
            if (
                available.get("currency", quote) != quote
                or row.get("active", True) is not True
                or row.get("ready", True) is not True
            ):
                return None
            free = _decimal(available["value"])
        return live_quote_basis(free)
    except (
        PreflightTransportError,
        HTTPException,
        OSError,
        RuntimeError,
        ArithmeticError,
        KeyError,
        ValueError,
        TypeError,
        AttributeError,
    ):
        return None


def _usable_cash(cash: Decimal | None) -> bool:
    return isinstance(cash, Decimal) and cash.is_finite() and cash > 0
