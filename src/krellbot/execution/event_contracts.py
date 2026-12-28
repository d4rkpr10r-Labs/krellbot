"""Local-only IOC prediction orders on the operational ledger.

Reservations precede Outbox.dispatch. Only the caller which created a
reservation can dispatch it. A repeat returns its receipt or needs_reconcile;
an abandoned reservation can be cancelled, never automatically resent.
Every cash or inventory transition runs inside one BEGIN IMMEDIATE.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import asdict, dataclass, field
from decimal import Decimal

from krellbot.application import live_gate
from krellbot.domain.event_contract import (
    EXTERNAL_OWNER,
    FINALIZED,
    LOCAL_PAPER,
    OPEN,
    SETTLEMENT_EVIDENCE_ERRORS,
    UNKNOWN,
    AccountRef,
    EventContractMarket,
    OrderProvenance,
    PositionKey,
    SettlementPending,
    SettlementUnresolved,
    settlement_evidence_error,
    settlement_payout,
    strategy_owner,
    trading_eligibility,
)
from krellbot.domain.event_prices import (
    BUY_YES,
    NO,
    SELL_YES,
    YES,
    EventContractBook,
    Level,
    PriceRefusal,
    book_side,
    exact,
    intent_is_buy,
    intent_outcome,
    limit_order,
    require_decimal,
)
from krellbot.execution import family_risk
from krellbot.predictions.fees import (
    TAKER,
    FeeSchedule,
    OrderFeeState,
    estimate_fill,
    worst_case_order_fee,
)
from krellbot.predictions.polymarket_fees import PaperFeeRate
from krellbot.storage.database import OperationalStore
from krellbot.storage.outbox import Outbox
from krellbot.storage.read_only import read_sqlite_snapshot

ZERO = Decimal(0)
PRECISION = Decimal("0.0001")
KIND = "prediction_paper_v1"


def _json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _hash(value: object) -> str:
    return hashlib.sha256(_json(value).encode()).hexdigest()


def _rows(conn: sqlite3.Connection):
    for (payload,) in conn.execute("SELECT payload FROM ledger WHERE kind = ? ORDER BY id", (KIND,)):
        yield json.loads(payload)


def _workstation_key(provider: str) -> list:
    account = AccountRef(LOCAL_PAPER, provider, "workstation")
    return [account.provider, account.account, account.subaccount]


def _text(value: Decimal) -> str:
    if not value:
        return "0"
    return format(value, "f").rstrip("0").rstrip(".") if value.as_tuple().exponent < 0 else format(value, "f")


def _owner(value: str) -> str:
    if not isinstance(value, str) or strategy_owner(value.removeprefix("strategy:")) != value:
        raise ValueError("invalid_strategy_owner")
    return value


@dataclass(frozen=True)
class OutcomeBooks:
    """Independent native-token books; NO prices never come from a YES quote."""

    yes: EventContractBook
    no: EventContractBook

    @property
    def crossed(self) -> bool:
        return self.yes.crossed or self.no.crossed

    def executable(self, intent: str) -> tuple[Level, ...]:
        native = self.yes if intent_outcome(intent) == YES else self.no
        return native.asks if intent_is_buy(intent) else native.bids


@exact
def estimate_buy_reserve(
    fees: FeeSchedule | PaperFeeRate,
    price: Decimal,
    quantity: Decimal,
    max_fills: int,
) -> Decimal:
    """Worst cash debit for a buy split over this many marketable depth levels."""
    if not 0 < require_decimal("price", price) < 1 or require_decimal("quantity", quantity) <= 0:
        raise ValueError("invalid_buy_estimate")
    if type(max_fills) is not int or max_fills < 0:
        raise ValueError("invalid_depth_count")
    if max_fills == 0:
        fee = ZERO
    elif isinstance(fees, FeeSchedule):
        fee = worst_case_order_fee(
            fees, limit_price=price, count=quantity, buy=True, max_fills=max_fills, precision=PRECISION
        )
    elif isinstance(fees, PaperFeeRate):
        peak = min(Decimal("0.5"), price)
        fee = quantity * fees.rate * peak * (1 - peak)
        if fee:
            fee += max_fills * Decimal("0.000005")
    else:
        raise TypeError("fee_schedule_required")
    return price * quantity + fee


@exact
def estimate_buy_cost(fees: FeeSchedule | PaperFeeRate, price: Decimal, quantity: Decimal) -> Decimal:
    """Estimated cash debit for exactly one fill at the given leg price."""
    if not 0 < require_decimal("price", price) < 1 or require_decimal("quantity", quantity) <= 0:
        raise ValueError("invalid_buy_estimate")
    if isinstance(fees, FeeSchedule):
        fee = estimate_fill(
            fees,
            OrderFeeState(precision=PRECISION),
            price=Decimal(_text(price)),
            count=Decimal(_text(quantity)),
            liquidity=TAKER,
            buy=True,
        ).charge.net_fee
    elif isinstance(fees, PaperFeeRate):
        fee = fees.charge(price, quantity)
    else:
        raise TypeError("fee_schedule_required")
    return price * quantity + fee


@dataclass
class _State:
    # Every event recorded for a market. A provider can move a market, which then counts toward each.
    families: dict[str, list] = field(default_factory=dict)
    funding: dict = field(default_factory=dict)
    cash: dict = field(default_factory=dict)
    positions: dict = field(default_factory=dict)
    orders: dict = field(default_factory=dict)
    used_depth: dict = field(default_factory=dict)
    nonopen_at: dict[str, int] = field(default_factory=dict)
    final_markets: set[str] = field(default_factory=set)

    def track_lifecycle(self, market: str, lifecycle: str | None, observed_ms: int) -> None:
        if lifecycle is not None and lifecycle != OPEN:
            self.nonopen_at[market] = max(self.nonopen_at.get(market, -1), observed_ms)
            if lifecycle == FINALIZED:
                self.final_markets.add(market)

    def blocks_open(self, market: str, observed_ms: int) -> bool:
        return market in self.final_markets or observed_ms <= self.nonopen_at.get(market, -1)

    def apply(self, row: dict) -> None:
        owner = row["owner"]
        self.cash[owner] = self.cash.get(owner, ZERO) + Decimal(row.get("cash_change", "0"))
        if "funding" in row:
            self.funding[owner] = row["funding"]
        if "family" in row:
            keys = self.families.setdefault(row["family"]["market"], [])
            if row["family"]["key"] not in keys:
                keys.append(row["family"]["key"])
        if "market_state" in row:
            event = row["market_state"]
            self.track_lifecycle(event["market"], event["lifecycle"], event["observed_ms"])
        if "position" in row:
            p = row["position"]
            key = p["market"] if owner != EXTERNAL_OWNER else (p["market"], p["leg"])
            self.positions[(owner, key)] = p
            # Positions from ledgers written before standalone lifecycle events
            # still carry provider observations for their market.
            self.track_lifecycle(p["market"], p["lifecycle"], p["observed_ms"])
        if "order" in row:
            order = row["order"]
            self.orders[order["coid"]] = order
            if "depth_after" in order:
                self.used_depth[order["depth_key"]] = order

    def pending(self, owner: str) -> list[dict]:
        return [o for o in self.orders.values() if o["owner"] == owner and o["status"] == "reserved"]


def _settlement_unit_error(market: EventContractMarket) -> str | None:
    """A record that names a unit other than its venue's own pays and corrects nothing (ADR 1174)."""
    if market.payoff.currency != family_risk.UNITS[market.id.provider]:
        return "settlement_unit_mismatch"
    return None


# Each describes one read that contradicts itself or its venue's unit, not the result, so a strictly newer
# coherent read of the market supersedes it.
_READ_ERRORS = SETTLEMENT_EVIDENCE_ERRORS | {"settlement_unit_mismatch"}


def _position(market: str, leg: str) -> dict:
    return {
        "market": market,
        "leg": leg,
        "quantity": "0",
        "cost_basis": "0",
        "fees": "0",
        "realized_pnl": "0",
        "lots": [],
        "status": "open",
        "settled_quantity": "0",
        "payout": "0",
        "observed_ms": -1,
        "lifecycle": None,
    }


def _public(obj: dict) -> dict:
    return {k: v for k, v in obj.items() if k not in {"lots", "request_key", "depth_key", "depth_after"}}


def _take_cost(lots: list, quantity: Decimal) -> Decimal:
    """Release FIFO basis exactly, including fractional lots without division."""
    cost = ZERO
    while quantity:
        qty, price = map(Decimal, lots[0])
        take = min(qty, quantity)
        cost += take * price
        quantity -= take
        if take == qty:
            lots.pop(0)
        else:
            lots[0][0] = _text(qty - take)
    return cost


class PredictionPaperLedger:
    def __init__(self, store: OperationalStore, account: AccountRef):
        if account.mode != LOCAL_PAPER:
            raise ValueError("local_paper_required")
        self.store = store
        self.account = account
        self.account_key = [account.provider, account.account, account.subaccount]

    def _read(self, conn: sqlite3.Connection, others: dict | None = None) -> _State:
        """This account's state. A family check also keeps the other workstation rows from the same pass."""
        state = _State()
        keys = {provider: _workstation_key(provider) for provider in others or ()}
        for row in _rows(conn):
            if row["account"] == self.account_key:
                state.apply(row)
                continue
            for provider, key in keys.items():
                if row["account"] == key:
                    others[provider].append(row)
        return state

    def _append(self, conn: sqlite3.Connection, owner: str, **event) -> None:
        row = dict(event, owner=owner, account=self.account_key)
        conn.execute("INSERT INTO ledger(kind,payload) VALUES (?,?)", (KIND, _json(row)))

    @exact
    def fund(self, owner: str, amount: Decimal) -> None:
        """Seed this owner's isolated paper allocation once, including across restarts."""
        _owner(owner)
        if require_decimal("funding", amount) <= 0:
            raise ValueError("positive_funding_required")
        with self.store.transaction() as conn:
            state = self._read(conn)
            if owner in state.funding:
                if Decimal(state.funding[owner]) != amount:
                    raise ValueError("allocation_already_funded")
                return
            self._append(conn, owner, funding=_text(amount), cash_change=_text(amount))

    @exact
    def snapshot(self, owner: str) -> dict:
        _owner(owner)
        state = read_sqlite_snapshot(self.store.path, self._read, missing=_State())
        return self._owner_snapshot(state, owner)

    @exact
    def allocations(self, conn: sqlite3.Connection) -> dict[str, dict]:
        """Read each strategy's independently funded allocation at one SQLite snapshot."""
        state = self._read(conn)
        owners = {key[0] for key in state.positions} | {order["owner"] for order in state.orders.values()}
        if owners.difference(state.funding, {EXTERNAL_OWNER}):
            raise ValueError("unfunded_owner")
        return {owner: self._owner_snapshot(state, _owner(owner)) for owner in state.funding}

    def _owner_snapshot(self, state: _State, owner: str) -> dict:
        positions = [_public(p) for (who, _), p in state.positions.items() if who == owner]
        cash = state.cash.get(owner, ZERO)
        reserved = sum((Decimal(o["reservation"]) for o in state.pending(owner)), ZERO)
        return {
            "owner": owner,
            "funding": state.funding.get(owner, "0"),
            "cash": _text(cash),
            "reserved": _text(reserved),
            "available": _text(cash - reserved),
            "fees": _text(sum((Decimal(p["fees"]) for p in positions), ZERO)),
            "realized_pnl": _text(sum((Decimal(p["realized_pnl"]) for p in positions), ZERO)),
            "positions": positions,
            "external_positions": [_public(p) for (who, _), p in state.positions.items() if who == EXTERNAL_OWNER],
            "orders": [_public(o) for o in state.orders.values() if o["owner"] == owner],
        }

    @exact
    def record_external(self, market: EventContractMarket, *, leg: str, quantity: Decimal) -> None:
        PositionKey(self.account, market.id, EXTERNAL_OWNER)
        if leg not in (YES, NO) or require_decimal("quantity", quantity) < 0:
            raise ValueError("invalid_external_inventory")
        with self.store.transaction() as conn:
            p = _position(market.id.instrument_id, leg)
            p.update(quantity=_text(quantity), status="external")
            self._append(conn, EXTERNAL_OWNER, position=p)

    @exact
    def execute(
        self,
        *,
        market: EventContractMarket,
        book: EventContractBook | OutcomeBooks,
        book_observed_ms: int,
        created_ms: int,
        now_ms: int,
        max_age_ms: int,
        provenance: OrderProvenance,
        intent: str,
        quantity: Decimal,
        limit_price: Decimal,
        fees: FeeSchedule | PaperFeeRate,
        freeze_generation: int | None = None,
        entry_guard: Callable[[sqlite3.Connection, Decimal, str, int], str | None] | None = None,
        entry_clock: Callable[[], int] | None = None,
    ) -> dict:
        home = self.store.path.parent
        buy = intent_is_buy(intent)
        if buy and freeze_generation is None:
            freeze_generation = live_gate.freeze_state(home).generation
        key = PositionKey(self.account, market.id, provenance.owner)
        if provenance.provider_order_id is not None:
            raise ValueError("provider_order_not_allowed")
        if any(type(v) is not int or v < 0 for v in (created_ms, now_ms, max_age_ms, book_observed_ms)):
            raise ValueError("invalid_observation_time")
        owner = key.owner
        market_id = market.id.instrument_id
        provenance_data = asdict(provenance)
        coid = "prediction-paper-" + _hash([self.account_key, owner, provenance.intent_id])
        request_key = _hash(
            [
                market_id,
                provenance_data,
                intent,
                _text(require_decimal("quantity", quantity)),
                _text(require_decimal("limit price", limit_price)),
                created_ms,
            ]
        )

        family = family_risk.family_key(market) if buy and self.account.account == "workstation" else None

        def read(conn):
            # A family check needs the other provider's workstation rows. Parse each row once.
            others = {p: [] for p in family_risk.UNITS if p != self.account.provider} if family else None
            return self._read(conn, others), others

        def check_family(conn, state, others):
            if not family:
                return
            keys = state.families.setdefault(market_id, [])
            if family not in keys:
                # This entry counts toward its own event, besides any recorded one.
                keys.append(family)
            if len(keys) > 1:
                # The provider moved this market. Its holdings count toward each event, so no limit may cover one.
                if family_risk.covered(conn, keys):
                    raise family_risk.FamilyRefused("family_identity_changed")
                return
            states = workstation_states(self.store, conn, self.account.provider, state, others)
            family_risk.check(conn, states, family)

        def gate():
            return live_gate.entry_decision(home, freeze_generation) if buy else nullcontext(True)

        def exit_clock_refusal(stamp, prior):
            if stamp < prior:
                return "exit_clock_regressed"
            if stamp - min(created_ms, book_observed_ms, market.observed_at_ms) > max_age_ms:
                return "stale_decision"
            eligibility = trading_eligibility(market, now_ms=stamp)
            if not eligibility.eligible:
                return eligibility.reasons[0]
            if isinstance(fees, FeeSchedule) and not fees.current(stamp):
                return "fee_schedule_expired"
            return None

        with gate() as permitted, self.store.transaction() as conn:
            state, others = read(conn)
            previous = state.orders.get(coid)
            if previous is not None:
                if previous["request_key"] != request_key:
                    raise ValueError("intent_id_conflict")
                return self._receipt(previous)
            if not permitted:
                raise live_gate.EntryFrozen(live_gate.CODE_KILL_SWITCH)
            if state.blocks_open(market_id, market.observed_at_ms):
                raise ValueError("market_observation_superseded")
            eligible = trading_eligibility(market, now_ms=now_ms)
            if not eligible.eligible:
                raise ValueError(eligible.reasons[0])
            if problem := settlement_evidence_error(market):
                raise ValueError(problem)
            if not (created_ms < book_observed_ms <= now_ms and now_ms - book_observed_ms <= max_age_ms):
                raise ValueError("fresh_post_intent_book_required")
            if not 0 <= now_ms - market.observed_at_ms <= max_age_ms:
                raise ValueError("stale_market")
            if isinstance(fees, FeeSchedule) and not fees.current(now_ms):
                raise ValueError("fee_schedule_expired")
            if market.quantity_rule.check(quantity):
                raise ValueError("invalid_quantity")
            leg = intent_outcome(intent)
            # Polymarket's tick grid applies to each native token.
            grid_intent = (BUY_YES if buy else SELL_YES) if self.account.provider == "polymarket" else intent
            checked = limit_order(grid_intent, limit_price, market.price_grid)
            if isinstance(checked, PriceRefusal):
                raise ValueError(checked.code + "_limit")  # noqa: TRY004 - grid refusal is a value error
            levels, canonical, depth_key = self._levels(market, intent, book, fees)
            book_digest = _hash([(_text(level.price), _text(level.qty)) for level in canonical])
            consumed = self._consumed(state, depth_key, canonical, book_digest, book_observed_ms, intent)
            pending = [o for o in state.orders.values() if o["status"] == "reserved"]
            if any(o["market"] == market_id for o in pending):
                raise ValueError("market_has_reserved_order")
            if owner not in state.funding:
                raise ValueError("allocation_not_funded")
            if any(
                who != owner and who != EXTERNAL_OWNER and m == market_id and Decimal(p["quantity"]) > 0
                for (who, m), p in state.positions.items()
            ):
                raise ValueError("market_owned_by_another_strategy")
            if buy and any(who == owner and p["status"] == "unresolved" for (who, _), p in state.positions.items()):
                raise ValueError("strategy_settlement_unresolved")
            position = state.positions.get((owner, market_id), _position(market_id, leg))
            if (
                position["status"] in {"settled", "unresolved"}
                or market.observed_at_ms < position["observed_ms"]
                or (market.observed_at_ms == position["observed_ms"] and position["lifecycle"] != market.lifecycle)
            ):
                raise ValueError("market_observation_superseded")
            held = Decimal(position["quantity"])
            if held and position["leg"] != leg:
                raise ValueError("other_leg_held")
            if not buy and quantity > held:
                raise ValueError("insufficient_owned_contracts")
            marketable = tuple(l for l in levels if (l.price <= limit_price if buy else l.price >= limit_price))
            fills = self._match(consumed, marketable, market, fees, intent, quantity)
            cost = sum((Decimal(f["quantity"]) * Decimal(f["price"]) for f in fills), ZERO)
            total_fee = sum((Decimal(f["fee"]) for f in fills), ZERO)
            filled = sum((Decimal(f["quantity"]) for f in fills), ZERO)
            cash_change = (-cost if buy else cost) - total_fee
            reserve = (
                estimate_buy_reserve(fees, limit_price, quantity, len(marketable)) if buy else max(ZERO, -cash_change)
            )
            if reserve < -cash_change:
                raise ValueError("reservation_invariant")
            available = state.cash[owner] - sum((Decimal(o["reservation"]) for o in state.pending(owner)), ZERO)
            if reserve > available:
                raise ValueError("insufficient_available_cash")
            reserved_ms = entry_clock() if entry_clock else now_ms
            if not buy and entry_clock:
                refusal = exit_clock_refusal(reserved_ms, now_ms)
                if refusal:
                    raise ValueError(refusal)
            if buy and entry_guard:
                # Shared limits and this reservation must see the same ledger.
                refusal = entry_guard(conn, reserve, coid, reserved_ms)
                if refusal:
                    raise ValueError(refusal)
            order = {
                "coid": coid,
                "status": "reserved",
                "request_key": request_key,
                "market": market_id,
                "owner": owner,
                "provenance": provenance_data,
                "intent": intent,
                "requested": _text(quantity),
                "filled": "0",
                "unfilled": _text(quantity),
                "fills": [],
                "limit_price": _text(limit_price),
                "fee": "0",
                "cash_change": "0",
                "reservation": _text(reserve),
                "fee_model": fees.model_version if isinstance(fees, FeeSchedule) else "polymarket-usdc-taker-v1",
                "fee_schedule": {
                    k: str(v) for k, v in (fees.terms() if isinstance(fees, FeeSchedule) else asdict(fees)).items()
                },
                "created_ms": created_ms,
                "book_observed_ms": book_observed_ms,
                "market_observed_ms": market.observed_at_ms,
                "depth_key": depth_key,
                "book_digest": book_digest,
            }
            if family:
                state.orders[coid] = order
                check_family(conn, state, others)
                self._append(conn, owner, order=order, family={"market": market_id, "key": family})
            else:
                self._append(conn, owner, order=order)

        def simulate(_coid, _body):
            with gate() as permitted, self.store.transaction() as conn:
                state, others = read(conn)
                if state.orders[coid]["status"] != "reserved":
                    return
                if not permitted:
                    self._cancel(conn, {**order, "cancel_reason": live_gate.CODE_KILL_SWITCH})
                    return
                try:
                    check_family(conn, state, others)
                except family_risk.FamilyRefused as exc:
                    self._cancel(conn, {**order, "cancel_reason": str(exc)})
                    return
                p = state.positions.get((owner, market_id), _position(market_id, leg))
                if (
                    state.blocks_open(market_id, market.observed_at_ms)
                    or p["status"] in {"unresolved", "settled"}
                    or (p["observed_ms"] >= market.observed_at_ms and p["lifecycle"] not in (None, "open"))
                ):
                    self._cancel(conn, order)
                    return
                # A different market can settle (or receive a correction)
                # in the window between durable intent and simulated send.
                other_reserves = sum(
                    (Decimal(o["reservation"]) for o in state.pending(owner) if o["coid"] != coid), ZERO
                )
                blocked = buy and any(
                    who == owner and pos["status"] == "unresolved" for (who, _), pos in state.positions.items()
                )
                if blocked or (cash_change < 0 and state.cash[owner] - other_reserves + cash_change < 0):
                    self._cancel(conn, order)
                    return
                posted_ms = entry_clock() if entry_clock else now_ms
                if not buy and entry_clock:
                    refusal = exit_clock_refusal(posted_ms, reserved_ms)
                    if refusal:
                        self._cancel(conn, {**order, "cancel_reason": refusal, "reason": refusal})
                        return
                if buy and entry_guard:
                    # Another worker can change limits before dispatch. The
                    # guard excludes this order's own durable reservation.
                    refusal = entry_guard(conn, reserve, coid, posted_ms)
                    if posted_ms < reserved_ms:
                        refusal = "entry_clock_regressed"
                    if refusal:
                        self._cancel(conn, {**order, "cancel_reason": refusal, "reason": refusal})
                        return
                for fill in fills:
                    price = fill["native_price"]
                    consumed[price] = consumed.get(price, ZERO) + Decimal(fill["quantity"])
                order["depth_after"] = {price: _text(q) for price, q in consumed.items() if q}
                self._post_fill(conn, p, order, market, fills, cost, total_fee, filled, cash_change, posted_ms)

        Outbox(self.store).dispatch(coid, _json(order), simulate, mode=LOCAL_PAPER, venue=self.account.provider)
        return self._receipt(self._read(self.store.connect()).orders[coid])

    def _levels(self, market, intent, book, fees):
        if self.account.provider == "kalshi" and isinstance(fees, FeeSchedule) and isinstance(book, EventContractBook):
            native = book
            levels = book.executable(intent)
            # The same resting YES ask can match a YES buy or a NO sale.
            side = book_side(intent)
            canonical = book.asks if side == "bid" else book.bids
        elif (
            self.account.provider == "polymarket" and isinstance(fees, PaperFeeRate) and isinstance(book, OutcomeBooks)
        ):
            leg = intent_outcome(intent)
            native = book.yes if leg == YES else book.no
            levels = book.executable(intent)
            side = intent
            canonical = levels
        else:
            raise ValueError("native_book_and_fee_schedule_required")
        if book.crossed or native.payout != market.payoff.notional:
            raise ValueError("invalid_book")
        return levels, canonical, market.id.instrument_id + "|" + side

    def _consumed(self, state, depth_key, canonical, book_digest, stamp, intent):
        """Carry spent quantity across snapshots for each native price.

        A changed distant price never replenishes the best quote. Falling
        displayed size caps the spent quantity, so subsequent increases count
        as new liquidity. Absence beyond a truncated book proves nothing.
        """
        prior = state.used_depth.get(depth_key)
        if not prior:
            return {}
        if stamp < prior["book_observed_ms"] or (
            stamp == prior["book_observed_ms"] and book_digest != prior["book_digest"]
        ):
            raise ValueError("book_observation_superseded")
        visible = {_text(level.price): level.qty for level in canonical}
        ascending = book_side(intent) == "bid" if self.account.provider == "kalshi" else intent_is_buy(intent)
        used = {}
        for price, consumed in prior["depth_after"].items():
            if price in visible:
                used[price] = min(Decimal(consumed), visible[price])
            elif canonical and (
                Decimal(price) > canonical[-1].price if ascending else Decimal(price) < canonical[-1].price
            ):
                used[price] = Decimal(consumed)
        return used

    def _match(self, consumed, levels, market, fees, intent, quantity):
        """Validate and price the match before recording the reservation."""
        fills = []
        buy = intent_is_buy(intent)
        leg = intent_outcome(intent)
        left = quantity
        charge_state = OrderFeeState(precision=PRECISION)
        for level in levels:
            if not left:
                break
            # Shared Kalshi ladder coordinates must also match across complementary intents.
            native_price = 1 - level.price if self.account.provider == "kalshi" and leg == NO else level.price
            available = level.qty - consumed.get(_text(native_price), ZERO)
            size = market.quantity_rule.floor(min(left, available))
            if not size:
                continue
            if not market.price_grid.check(native_price).ok:
                raise ValueError("off_grid_depth")
            if isinstance(fees, FeeSchedule):
                charge = estimate_fill(
                    fees,
                    charge_state,
                    price=Decimal(_text(level.price)),
                    count=Decimal(_text(size)),
                    liquidity=TAKER,
                    buy=buy,
                ).charge
                fee = charge.net_fee
                charge_state = charge.state_after
            else:
                fee = fees.charge(level.price, size)
            left -= size
            fills.append(
                {
                    "price": _text(level.price),
                    "quantity": _text(size),
                    "fee": _text(fee),
                    "native_price": _text(native_price),
                }
            )
        return fills

    def _post_fill(self, conn, p, order, market, fills, cost, total_fee, total_qty, cash_change, now_ms):
        buy = intent_is_buy(order["intent"])
        leg = intent_outcome(order["intent"])
        left = Decimal(order["requested"]) - total_qty
        order["fills"] = fills
        if total_qty:
            p["leg"] = leg
            basis = Decimal(p["cost_basis"])
            realized = Decimal(p["realized_pnl"])
            if buy:
                p["lots"].extend([f["quantity"], f["price"]] for f in fills)
                basis += cost
            else:
                sold_cost = _take_cost(p["lots"], total_qty)
                basis -= sold_cost
                realized += cost - sold_cost
            p.update(
                quantity=_text(Decimal(p["quantity"]) + (total_qty if buy else -total_qty)),
                status="exited" if not buy and Decimal(p["quantity"]) == total_qty else "open",
                cost_basis=_text(basis),
                fees=_text(Decimal(p["fees"]) + total_fee),
                realized_pnl=_text(realized),
                observed_ms=market.observed_at_ms,
                lifecycle=market.lifecycle,
            )
        order.update(
            status=("cancelled" if not total_qty else "partial" if left else "filled"),
            filled=_text(total_qty),
            unfilled=_text(left),
            reservation="0",
            cash_change=_text(cash_change),
            fee=_text(total_fee),
        )
        self._append(
            conn,
            order["owner"],
            order=order,
            cash_change=_text(cash_change),
            posted_ms=now_ms,
            **({"position": p} if total_qty else {}),
        )

    def _receipt(self, order):
        result = _public(order)
        if result["status"] == "reserved":
            result["status"] = "needs_reconcile"
        return result

    def _cancel(self, conn, order):
        cancelled = dict(order, status="cancelled", reservation="0")
        self._append(conn, order["owner"], order=cancelled)
        return _public(cancelled)

    @exact
    def cancel(self, *, owner: str, coid: str) -> dict:
        _owner(owner)
        with self.store.transaction() as conn:
            order = self._read(conn).orders.get(coid)
            if not order or order["owner"] != owner:
                raise ValueError("unknown_order")
            if order["status"] != "reserved":
                return _public(order)
            return self._cancel(conn, order)

    @exact
    def observe(self, market: EventContractMarket, *, owner: str, now_ms: int | None = None) -> dict:
        """Record the provider lifecycle. Pay once; compensate only a newer final result."""
        _owner(owner)
        PositionKey(self.account, market.id, owner)
        market_id = market.id.instrument_id
        with self.store.transaction() as conn:
            state = self._read(conn)
            p = state.positions.get((owner, market_id))
            # Market eligibility is shared across strategy allocations, even
            # before the first fill. Compare provider timestamps, not the time
            # at which a local reservation was written.
            stamp = market.observed_at_ms
            problem = settlement_evidence_error(market)
            if not problem and market.lifecycle == FINALIZED:
                # Only a final pays or corrects, so only a final must name its venue's unit. As any final, it still
                # cancels reservations and blocks new orders on this market.
                problem = _settlement_unit_error(market)
            # A contradictory open report supersedes older reservations across owners.
            # Preserve its original status on the position for later review.
            gate = UNKNOWN if problem and market.lifecycle == OPEN else market.lifecycle
            if gate != OPEN:
                if stamp > state.nonopen_at.get(market_id, -1) or (
                    gate == FINALIZED and market_id not in state.final_markets
                ):
                    self._append(
                        conn,
                        owner,
                        market_state={
                            "market": market_id,
                            "lifecycle": gate,
                            "observed_ms": stamp,
                        },
                    )
                state.track_lifecycle(market_id, gate, stamp)
                for order in state.orders.values():
                    if (
                        order["market"] == market_id
                        and order["status"] == "reserved"
                        and state.blocks_open(market_id, order.get("market_observed_ms", 0))
                    ):
                        self._cancel(conn, order)
            family = family_risk.family_key(market)
            # A fresh observation records a missing event, or one the provider moved the market to.
            if (
                p is not None
                and self.account.account == "workstation"
                and family not in state.families.get(market_id, ())
            ):
                self._append(conn, owner, family={"market": market_id, "key": family})
            if p is not None and p["status"] == "exited":
                return _public(p)
            if p is None or not (Decimal(p["quantity"]) or Decimal(p["settled_quantity"])):
                return {"status": "no_position", "market": market_id}
            result = (
                SettlementUnresolved(reason=problem)
                if problem
                else settlement_payout(market.payoff, market.settlement_observation())
            )
            evidence = {
                "result": market.result,
                "value": None if market.settlement_value is None else _text(market.settlement_value),
                "lifecycle": market.lifecycle,
                "observed_ms": stamp,
            }
            if problem:
                # An inconsistent clock or unit must not look like a repeat of a valid payout.
                evidence.update(problem=problem, settled_ts_ms=market.settled_ts_ms)
            previous = p.get("evidence")
            if stamp < p["observed_ms"] or previous == evidence:
                return _public(p)
            conflicting = previous is not None and stamp == p["observed_ms"] and previous != evidence
            p.update(evidence=evidence, observed_ms=stamp, lifecycle=market.lifecycle)
            settled_qty = Decimal(p["settled_quantity"])
            delta = ZERO
            if conflicting:
                p.update(status="unresolved", reason="conflicting_observations")
            elif isinstance(result, SettlementUnresolved):
                # A contradictory read never replaces another reason the position is unresolved for.
                kept = problem and p["status"] == "unresolved" and p.get("reason") not in _READ_ERRORS
                p.update(status="unresolved", reason=p.get("reason") if kept else result.reason)
            elif isinstance(result, SettlementPending):
                # A position that only contradictory reads left unresolved, and that was never settled,
                # takes this read's ordinary state. The read is strictly newer: an older one returned
                # above, and a different one at the same time is conflicting.
                contradicted = p["status"] == "unresolved" and p.get("reason") in _READ_ERRORS
                if settled_qty or (p["status"] == "unresolved" and not contradicted):
                    p.update(status="unresolved", reason="awaiting_final_correction")
                else:
                    p.update(status="open" if market.lifecycle == "open" else "pending", reason=None)
            else:
                qty = settled_qty or Decimal(p["quantity"])
                payout = qty * (result.yes if p["leg"] == YES else result.no)
                delta = payout - Decimal(p["payout"])
                realized = Decimal(p["realized_pnl"]) + delta - Decimal(p["cost_basis"])
                p.update(
                    status="settled",
                    quantity="0",
                    cost_basis="0",
                    lots=[],
                    reason=None,
                    payout=_text(payout),
                    settled_quantity=_text(qty),
                    realized_pnl=_text(realized),
                )
            self._append(
                conn,
                owner,
                position=p,
                cash_change=_text(delta),
                settlement=evidence,
                posted_ms=stamp if now_ms is None else now_ms,
            )
            return _public(p)


def workstation_states(store, conn, current=None, state=None, rows=None):
    """Include all run owners on both providers at this admission or reporting snapshot.

    Each ledger row is parsed once. An admission passes its own state and the
    other provider's rows from the same read, applied only when a limit needs them.
    """
    if current is None:
        states = {provider: _State() for provider in family_risk.UNITS}
        keys = {provider: _workstation_key(provider) for provider in family_risk.UNITS}
        for row in _rows(conn):
            for provider, key in keys.items():
                if row["account"] == key:
                    states[provider].apply(row)
        yield from states.items()
        return
    for provider in family_risk.UNITS:
        if provider == current:
            yield provider, state
        elif rows is not None:
            other = _State()
            for row in rows[provider]:
                other.apply(row)
            yield provider, other
        else:
            ledger = PredictionPaperLedger(store, AccountRef(LOCAL_PAPER, provider, "workstation"))
            yield provider, ledger._read(conn)
