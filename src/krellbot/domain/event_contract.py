"""Versioned event-contract (prediction market) domain records.

Event contracts are their own instrument class. The spot
:class:`~krellbot.domain.records.InstrumentRecord` keeps refusing them; this
module holds what an event contract needs instead:

- **Identity.** A market is ``(provider, environment, market ticker)``. A
  title is display text and never identity. Demo and production markets never
  share an id, and every event-contract id starts with ``event_contract:``,
  which is not a spot venue.
- **Modes.** Where data comes from and where orders go are separate. Only
  ``provider_demo`` and ``production_execution`` may ever submit to a
  provider; local paper and replay never can. Production execution stays
  behind ``PAPER_ONLY_RELEASE`` and venue qualification, which this module
  does not touch.
- **Ownership.** A position is keyed by account (mode, provider, environment,
  account, subaccount), market and a stable owner: ``external`` or
  ``strategy:<id>``. A pack revision is order provenance, not an owner, so
  editing a pack never creates a new owner for existing inventory.
- **Lifecycle.** Provider statuses map to a small domain lifecycle. Only an
  open market accepts new exposure; a status that claims open past its close
  time is not trusted.
- **Settlement.** Money settles only from the provider's own finalized result.
  Anything ambiguous is an unresolved state, never invented cash.
- **Capabilities.** Typed unsupported reasons; event contracts never claim a
  native or emulated stop.

Every amount is a ``decimal.Decimal``. Nothing here does IO, reads a clock,
or imports a venue adapter.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from .event_prices import (
    MAX_PLACES,
    PriceBand,
    PriceGrid,
    QuantityRule,
    decimal_text,
    exact,
    parse_fixed_point,
    require_decimal,
)
from .records import STOP_UNSUPPORTED

SCHEMA_VERSION = "1"
EVENT_CONTRACT = "event_contract"

# ---- providers and environments ----------------------------------------------------

KALSHI = "kalshi"
POLYMARKET = "polymarket"
PRODUCTION = "production"
DEMO = "demo"
ENVIRONMENTS = frozenset({PRODUCTION, DEMO})

# Identifier patterns, always matched against the whole string (``fullmatch``)
# so a trailing newline can never create a second identity.
_PROVIDER = re.compile(r"[a-z][a-z0-9_]{1,31}")
_TICKER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")
_ACCOUNT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,63}")
_STRATEGY_ID = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
_REVISION = re.compile(r"[0-9a-f]{64}")
_PLAIN_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")

# Provider text (titles, rules) is untrusted. It is stored as-is for display
# and later sanitized at each output boundary, but it is bounded here.
MAX_TEXT_CHARS = 32_000

# ---- modes ----------------------------------------------------------------------

OFFLINE_REPLAY = "offline_replay"
LOCAL_PAPER = "local_paper"
PROVIDER_DEMO = "provider_demo"
PRODUCTION_READ_ONLY = "production_read_only"
PRODUCTION_EXECUTION = "production_execution"
MODES = frozenset({OFFLINE_REPLAY, LOCAL_PAPER, PROVIDER_DEMO, PRODUCTION_READ_ONLY, PRODUCTION_EXECUTION})

_LOCAL_MODES = frozenset({OFFLINE_REPLAY, LOCAL_PAPER})
_ACCOUNT_ENVIRONMENT = {
    PROVIDER_DEMO: DEMO,
    PRODUCTION_READ_ONLY: PRODUCTION,
    PRODUCTION_EXECUTION: PRODUCTION,
}
_SUBMITTING_MODES = frozenset({PROVIDER_DEMO, PRODUCTION_EXECUTION})


def mode_submits_to_provider(mode: str) -> bool:
    """True only for modes whose orders may ever reach a provider.

    This is a necessary condition, never a sufficient one: provider demo and
    production execution are still subject to credential, release and
    qualification gates outside the domain.
    """
    _require_mode(mode)
    return mode in _SUBMITTING_MODES


def _require_mode(mode: str) -> str:
    if mode not in MODES:
        raise ValueError(f"event contract: unknown mode {mode!r}; expected one of {sorted(MODES)}")
    return mode


# ---- helpers ------------------------------------------------------------------------


_decimal = require_decimal


def _optional_decimal(name: str, value: Any) -> Decimal | None:
    return None if value is None else _decimal(name, value)


def _match(name: str, pattern: re.Pattern[str], value: Any) -> str:
    if not isinstance(value, str) or pattern.fullmatch(value) is None:
        raise ValueError(f"event contract: malformed {name} {value!r}")
    return value


def _text(name: str, value: Any) -> str:
    if not isinstance(value, str):
        raise TypeError(f"event contract: {name} must be text")
    if len(value) > MAX_TEXT_CHARS:
        raise ValueError(f"event contract: {name} is longer than {MAX_TEXT_CHARS} characters")
    return value


def _timestamp(name: str, value: Any, *, optional: bool = False) -> int | None:
    if value is None and optional:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"event contract: {name} must be a non-negative integer of epoch milliseconds")
    return value


# ---- identity -----------------------------------------------------------------------


@dataclass(frozen=True)
class EventContractId:
    """The immutable identity of one market on one provider environment."""

    provider: str
    environment: str
    market_ticker: str

    def __post_init__(self) -> None:
        _match("provider", _PROVIDER, self.provider)
        if self.environment not in ENVIRONMENTS:
            raise ValueError(f"event contract: unknown environment {self.environment!r}")
        _match("market ticker", _TICKER, self.market_ticker)

    @property
    def instrument_id(self) -> str:
        """Stable string id, prefixed with ``event_contract:``, which is not a spot venue."""
        return f"{EVENT_CONTRACT}:{self.provider}:{self.environment}:{self.market_ticker}"

    def to_dict(self) -> dict[str, str]:
        return {"provider": self.provider, "environment": self.environment, "market_ticker": self.market_ticker}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> EventContractId:
        return cls(provider=data["provider"], environment=data["environment"], market_ticker=data["market_ticker"])


@dataclass(frozen=True)
class AccountRef:
    """Which account holds a position, and in which mode.

    Local paper and offline replay accounts are local: they have no provider
    environment, so they can never be mistaken for a provider account. Provider
    accounts must name the environment their mode requires: demo for
    ``provider_demo``, production for the production modes.

    :attr:`ledger` is where its positions live. Paper and replay are separate
    local ledgers. A provider account's inventory is the provider's, so the
    same production account has one ledger whether it is read or traded.
    """

    mode: str
    provider: str
    account: str
    environment: str | None = None
    subaccount: int = 0

    def __post_init__(self) -> None:
        _require_mode(self.mode)
        _match("provider", _PROVIDER, self.provider)
        _match("account", _ACCOUNT, self.account)
        if isinstance(self.subaccount, bool) or not isinstance(self.subaccount, int) or self.subaccount < 0:
            raise ValueError("event contract: subaccount must be a non-negative integer")
        if self.mode in _LOCAL_MODES:
            if self.environment is not None:
                raise ValueError("event contract: a local paper or replay account has no provider environment")
            return
        required = _ACCOUNT_ENVIRONMENT[self.mode]
        if self.environment != required:
            raise ValueError(
                f"event contract: a {self.mode} account must be in the {required} environment, not {self.environment!r}"
            )

    @property
    def ledger(self) -> str:
        return self.mode if self.mode in _LOCAL_MODES else "provider"


EXTERNAL_OWNER = "external"
_STRATEGY_PREFIX = "strategy:"


def strategy_owner(strategy_id: str) -> str:
    """The stable owner id for a strategy. Independent of any pack revision."""
    _match("strategy id", _STRATEGY_ID, strategy_id)
    return f"{_STRATEGY_PREFIX}{strategy_id}"


def _require_owner(owner: Any) -> str:
    if owner == EXTERNAL_OWNER:
        return owner
    if (
        isinstance(owner, str)
        and owner.startswith(_STRATEGY_PREFIX)
        and _STRATEGY_ID.fullmatch(owner[len(_STRATEGY_PREFIX) :])
    ):
        return owner
    raise ValueError(f"event contract: owner must be {EXTERNAL_OWNER!r} or 'strategy:<id>'; got {owner!r}")


@dataclass(frozen=True)
class PositionKey:
    """Account-level identity of one owner's position in one market.

    ``exchange_index`` is the provider shard the market trades on. Provider
    positions must name it, and it is part of the stored key, so a later
    cancel or reconcile after a restart targets the right shard and a position
    reported on another shard is never silently merged with this one. Local
    paper and replay positions are not sharded and leave it unset, so one
    local position never has two keys.
    """

    account: AccountRef
    market: EventContractId
    owner: str
    exchange_index: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.account, AccountRef) or not isinstance(self.market, EventContractId):
            raise TypeError("event contract: a position key needs an AccountRef and an EventContractId")
        _require_owner(self.owner)
        if self.account.provider != self.market.provider:
            raise ValueError("event contract: an account cannot hold a market on another provider")
        if self.account.environment is not None and self.account.environment != self.market.environment:
            raise ValueError(
                f"event contract: a {self.account.environment} account cannot hold a "
                f"{self.market.environment} environment market"
            )
        if self.account.mode in _LOCAL_MODES:
            if self.exchange_index is not None:
                raise ValueError("event contract: a local position has no exchange_index shard")
        elif self.exchange_index is None:
            raise ValueError("event contract: a provider position must name its exchange_index shard")
        elif (
            isinstance(self.exchange_index, bool) or not isinstance(self.exchange_index, int) or self.exchange_index < 0
        ):
            raise ValueError("event contract: exchange_index must be a non-negative integer")

    @property
    def storage_key(self) -> str:
        """A stable string for stores and journals."""
        a = self.account
        return "|".join(
            (
                a.ledger,
                a.provider,
                a.environment or "local",
                a.account,
                str(a.subaccount),
                self.market.instrument_id,
                "-" if self.exchange_index is None else str(self.exchange_index),
                self.owner,
            )
        )


@dataclass(frozen=True)
class OrderProvenance:
    """Immutable record of which strategy revision decided an order.

    The owner is the strategy's pack id, as spot ownership is (``pack_version``
    is never part of it), so it stays the same across revisions; the revision
    says exactly which pack bytes made this decision. Moving inventory to
    another owner is a separate, explicit record, never a side effect.
    """

    owner: str
    pack_id: str
    pack_revision: str
    decision_id: str
    intent_id: str
    provider_order_id: str | None = None

    def __post_init__(self) -> None:
        if _require_owner(self.owner) == EXTERNAL_OWNER:
            raise ValueError("event contract: an order's owner must be a strategy, never external inventory")
        _match("pack id", _STRATEGY_ID, self.pack_id)
        if self.owner != strategy_owner(self.pack_id):
            raise ValueError("event contract: an order's owner must be its own strategy (strategy:<pack id>)")
        if not isinstance(self.pack_revision, str) or _REVISION.fullmatch(self.pack_revision) is None:
            raise ValueError("event contract: pack revision must be a lower-case sha256 hex digest")
        _match("decision id", _PLAIN_ID, self.decision_id)
        _match("intent id", _PLAIN_ID, self.intent_id)
        if self.provider_order_id is not None:
            _match("provider order id", _PLAIN_ID, self.provider_order_id)


# ---- lifecycle ----------------------------------------------------------------------

PRE_OPEN = "pre_open"
OPEN = "open"
PAUSED = "paused"
CLOSED = "closed"
DETERMINED = "determined"
DISPUTED = "disputed"
AMENDED = "amended"
FINALIZED = "finalized"
UNKNOWN = "unknown"
LIFECYCLES = frozenset({PRE_OPEN, OPEN, PAUSED, CLOSED, DETERMINED, DISPUTED, AMENDED, FINALIZED, UNKNOWN})

# Kalshi Market.status (OpenAPI 3.38.0, retrieved 2026-11-30). The list
# filter words (unopened/open/paused/closed/settled) are not statuses.
KALSHI_STATUS_TO_LIFECYCLE = {
    "initialized": PRE_OPEN,
    "active": OPEN,
    "inactive": PAUSED,
    "closed": CLOSED,
    "determined": DETERMINED,
    "disputed": DISPUTED,
    "amended": AMENDED,
    "finalized": FINALIZED,
}


def lifecycle_from_kalshi(status: Any) -> str:
    """Map a Kalshi market status to the domain lifecycle; anything else is unknown."""
    if not isinstance(status, str):
        return UNKNOWN
    return KALSHI_STATUS_TO_LIFECYCLE.get(status, UNKNOWN)


# How each provider's raw market status maps to the domain lifecycle. A market
# record must agree with it, so a stored lifecycle can never claim more than
# the provider said.
def lifecycle_from_polymarket(status: Any) -> str:
    """Normalized Gamma/CLOB signal from the Polymarket public-data adapter."""
    if not isinstance(status, str):
        return UNKNOWN
    return {
        "accepting_orders": OPEN,
        "not_accepting_orders": PAUSED,
        "proposed": DETERMINED,
        "disputed": DISPUTED,
        "closed": CLOSED,
        "resolved_winner": FINALIZED,
    }.get(status, UNKNOWN)


_STATUS_MAPPERS = {KALSHI: lifecycle_from_kalshi, POLYMARKET: lifecycle_from_polymarket}


def _require_lifecycle(state: Any) -> str:
    if state not in LIFECYCLES:
        raise ValueError(f"event contract: unknown lifecycle {state!r}")
    return state


def accepts_new_exposure(state: str) -> bool:
    """Only an open market may take new exposure. Paused, closed and unknown never do."""
    return _require_lifecycle(state) == OPEN


def result_may_change(state: str) -> bool:
    """Determined, disputed and amended results are not final yet."""
    return _require_lifecycle(state) in {DETERMINED, DISPUTED, AMENDED}


def is_final(state: str) -> bool:
    """Finalized is the only terminal state; settlement posts only there."""
    return _require_lifecycle(state) == FINALIZED


# ---- payoff and settlement --------------------------------------------------------------

BINARY_UNIT = "binary_unit"
UNSUPPORTED_PAYOFF = "unsupported"
SETTLEMENT_CURRENCY = "USD"


@dataclass(frozen=True)
class Payoff:
    """What one contract pays, or why its payoff is not supported."""

    model: str
    notional: Decimal
    currency: str = SETTLEMENT_CURRENCY
    unsupported_reason: str | None = None

    def __post_init__(self) -> None:
        notional = _decimal("notional", self.notional)
        if notional <= 0:
            raise ValueError("event contract: notional must be positive")
        if self.model not in {BINARY_UNIT, UNSUPPORTED_PAYOFF}:
            raise ValueError(f"event contract: unknown payoff model {self.model!r}")
        if (self.model == UNSUPPORTED_PAYOFF) != (self.unsupported_reason is not None):
            raise ValueError("event contract: an unsupported payoff, and only that, names its reason")
        if self.model == BINARY_UNIT and notional != 1:
            raise ValueError("event contract: a unit binary payoff has a notional of exactly 1")

    @property
    def supported(self) -> bool:
        return self.model != UNSUPPORTED_PAYOFF


def kalshi_payoff(market_type: Any, notional_value: Decimal) -> Payoff:
    """The payoff of a Kalshi market from its ``market_type`` and notional.

    Supported: ``binary`` markets whose contract settles to exactly one dollar.
    """
    notional = _decimal("notional", notional_value)
    if market_type == "binary":
        if notional == Decimal(1):
            return Payoff(model=BINARY_UNIT, notional=Decimal(1))
        return Payoff(model=UNSUPPORTED_PAYOFF, notional=notional, unsupported_reason="non_unit_notional")
    if market_type == "scalar":
        return Payoff(model=UNSUPPORTED_PAYOFF, notional=notional, unsupported_reason="scalar_market")
    return Payoff(model=UNSUPPORTED_PAYOFF, notional=notional, unsupported_reason="unknown_market_type")


@dataclass(frozen=True)
class SettlementObservation:
    """What the provider says about a market's result. Nothing else may settle it.

    ``settlement_value`` is the YES leg's value per contract, as the provider
    reports it (Kalshi ``settlement_value_dollars``).
    """

    lifecycle: str
    result: str
    settlement_value: Decimal | None = None

    def __post_init__(self) -> None:
        _require_lifecycle(self.lifecycle)
        if not isinstance(self.result, str):
            raise TypeError("event contract: result must be text")
        _optional_decimal("settlement value", self.settlement_value)


@dataclass(frozen=True)
class SettlementPayout:
    """Cash per contract for each leg, from the provider's final result."""

    yes: Decimal
    no: Decimal


@dataclass(frozen=True)
class SettlementPending:
    """Not final yet; nothing may be paid."""

    lifecycle: str


@dataclass(frozen=True)
class SettlementUnresolved:
    """Final, but not something the engine can pay. Stays visible until resolved."""

    reason: str


_KNOWN_RESULTS = frozenset({"yes", "no", "scalar", ""})


@exact
def settlement_payout(
    payoff: Payoff, observation: SettlementObservation
) -> SettlementPayout | SettlementPending | SettlementUnresolved:
    """Per-contract payout for each leg, only from a finalized provider result.

    - Before finalization: pending, whatever the result says.
    - An unsupported payoff, a missing or unknown result, a value outside
      ``[0, notional]``, or a yes/no result whose value disagrees: unresolved.
    - Otherwise the provider's settlement value is authoritative (a tie that
      resolves to 0.50 pays 0.50 on both legs); a plain yes/no result with no
      value pays the full notional to the winning leg.
    """
    if not is_final(observation.lifecycle):
        return SettlementPending(lifecycle=observation.lifecycle)
    if not payoff.supported:
        return SettlementUnresolved(reason="unsupported_payoff")
    result = observation.result
    if result not in _KNOWN_RESULTS:
        return SettlementUnresolved(reason="unknown_result")
    if result == "":
        return SettlementUnresolved(reason="missing_result")
    notional = payoff.notional
    value = observation.settlement_value
    if value is None:
        if result == "yes":
            return SettlementPayout(yes=notional, no=Decimal(0))
        if result == "no":
            return SettlementPayout(yes=Decimal(0), no=notional)
        return SettlementUnresolved(reason="missing_settlement_value")
    if value < 0 or value > notional:
        return SettlementUnresolved(reason="value_out_of_range")
    if (result == "yes" and value != notional) or (result == "no" and value != 0):
        return SettlementUnresolved(reason="result_value_mismatch")
    return SettlementPayout(yes=value, no=notional - value)


# ---- capabilities ----------------------------------------------------------------------

REST_SNAPSHOT = "rest_snapshot"
STREAM = "stream"
LIMIT = "limit"
GOOD_TILL_CANCELED = "good_till_canceled"
IMMEDIATE_OR_CANCEL = "immediate_or_cancel"
FILL_OR_KILL = "fill_or_kill"


@dataclass(frozen=True)
class Unsupported:
    """A typed reason something cannot be done, for refusals and receipts."""

    code: str
    detail: str


@dataclass(frozen=True)
class EventContractCapabilities:
    """What a provider connection or simulator actually supports.

    ``stop`` is always ``unsupported``: an event-contract integration never
    claims a native or emulated stop to satisfy the spot interface. A local
    price-triggered exit, if a strategy declares one, is a separate,
    explicitly labelled behaviour.
    """

    market_data: frozenset[str]
    order_types: frozenset[str]
    time_in_force: frozenset[str]
    cancel: bool
    amend: bool
    reduce_only: bool
    reduce_only_requires_ioc: bool = False
    stop: str = STOP_UNSUPPORTED

    def __post_init__(self) -> None:
        if self.stop != STOP_UNSUPPORTED:
            raise ValueError("event contract: event contracts declare no native or emulated stop")
        if not self.market_data <= {REST_SNAPSHOT, STREAM}:
            raise ValueError("event contract: unknown market data capability")
        if not self.order_types <= {LIMIT}:
            raise ValueError("event contract: only limit orders are modelled")
        if not self.time_in_force <= {GOOD_TILL_CANCELED, IMMEDIATE_OR_CANCEL, FILL_OR_KILL}:
            raise ValueError("event contract: unknown time in force")

    def check_order(
        self,
        *,
        order_type: str,
        time_in_force: str,
        reduce_only: bool = False,
        stop: bool = False,
    ) -> Unsupported | None:
        """``None`` when this order shape is supported, else the typed reason."""
        if stop:
            return Unsupported("stop_unsupported", "event contracts have no native or emulated stop here")
        if order_type not in self.order_types:
            return Unsupported("order_type_unsupported", f"order type {order_type!r} is not supported")
        if time_in_force not in self.time_in_force:
            return Unsupported("time_in_force_unsupported", f"time in force {time_in_force!r} is not supported")
        if reduce_only and not self.reduce_only:
            return Unsupported("reduce_only_unsupported", "reduce-only orders are not supported")
        if reduce_only and self.reduce_only_requires_ioc and time_in_force != IMMEDIATE_OR_CANCEL:
            return Unsupported("reduce_only_requires_ioc", "reduce-only orders must be immediate-or-cancel")
        return None


# ---- the market record --------------------------------------------------------------------


class UnsupportedSchemaVersion(ValueError):
    """A stored record from a version this build does not read. Never guessed."""

    def __init__(self, version: Any) -> None:
        super().__init__(
            f"event contract: record schema_version {version!r} is not supported (reads {SCHEMA_VERSION!r})"
        )
        self.version = version


SETTLEMENT_BOUNDS_DEFAULT = "default"


@dataclass(frozen=True)
class EventContractMarket:
    """One market as observed at ``observed_at_ms``, normalized from a provider.

    Times are epoch milliseconds. ``title``, ``yes_label`` and the rules are
    untrusted provider text: stored bounded and unchanged, sanitized wherever
    they are shown or handed to an agent, and never used for identity or
    settlement.
    """

    id: EventContractId
    event_ticker: str
    series_ticker: str | None
    title: str
    yes_label: str
    provider_status: str
    lifecycle: str
    open_ts_ms: int
    close_ts_ms: int
    expected_expiration_ts_ms: int | None
    latest_expiration_ts_ms: int | None
    settled_ts_ms: int | None
    can_close_early: bool
    payoff: Payoff
    price_grid: PriceGrid
    quantity_rule: QuantityRule
    result: str
    settlement_value: Decimal | None
    settlement_bounds: str
    is_combination: bool
    exchange_index: int | None
    rules_primary: str
    rules_secondary: str
    observed_at_ms: int
    category: str | None = None

    def __post_init__(self) -> None:
        if self.category is not None:
            label = _text("category", self.category)
            if not label.strip() or len(label) > 128 or not label.isprintable():
                raise ValueError("event contract: invalid category")
        if not isinstance(self.id, EventContractId):
            raise TypeError("event contract: id must be an EventContractId")
        _match("event ticker", _TICKER, self.event_ticker)
        if self.series_ticker is not None:
            _match("series ticker", _TICKER, self.series_ticker)
        _text("title", self.title)
        _text("yes label", self.yes_label)
        _text("provider status", self.provider_status)
        _require_lifecycle(self.lifecycle)
        _timestamp("open time", self.open_ts_ms)
        _timestamp("close time", self.close_ts_ms)
        _timestamp("expected expiration time", self.expected_expiration_ts_ms, optional=True)
        _timestamp("latest expiration time", self.latest_expiration_ts_ms, optional=True)
        _timestamp("settled time", self.settled_ts_ms, optional=True)
        _timestamp("observed time", self.observed_at_ms)
        if self.close_ts_ms < self.open_ts_ms:
            raise ValueError("event contract: a market cannot close before it opens")
        mapper = _STATUS_MAPPERS.get(self.id.provider)
        if mapper is None:
            raise ValueError(f"event contract: no status mapping for provider {self.id.provider!r}")
        if mapper(self.provider_status) != self.lifecycle:
            raise ValueError(
                f"event contract: lifecycle {self.lifecycle!r} is not what provider status "
                f"{self.provider_status!r} says"
            )
        if not isinstance(self.can_close_early, bool) or not isinstance(self.is_combination, bool):
            raise TypeError("event contract: can_close_early and is_combination must be booleans")
        if not isinstance(self.payoff, Payoff) or not isinstance(self.price_grid, PriceGrid):
            raise TypeError("event contract: payoff and price grid must be domain records")
        if not isinstance(self.quantity_rule, QuantityRule):
            raise TypeError("event contract: quantity rule must be a QuantityRule")
        if self.payoff.supported and self.price_grid.payout != self.payoff.notional:
            raise ValueError("event contract: the price grid's payout must equal the contract's notional")
        _text("result", self.result)
        _optional_decimal("settlement value", self.settlement_value)
        _text("settlement bounds", self.settlement_bounds)
        if self.exchange_index is not None and (
            isinstance(self.exchange_index, bool) or not isinstance(self.exchange_index, int) or self.exchange_index < 0
        ):
            raise ValueError("event contract: exchange_index must be a non-negative integer")
        _text("rules_primary", self.rules_primary)
        _text("rules_secondary", self.rules_secondary)

    def settlement_observation(self) -> SettlementObservation:
        return SettlementObservation(
            lifecycle=self.lifecycle, result=self.result, settlement_value=self.settlement_value
        )

    def to_dict(self) -> dict[str, Any]:
        """A JSON-ready dict. Decimals are strings; there are no floats."""
        return {
            "schema_version": SCHEMA_VERSION,
            "asset_class": EVENT_CONTRACT,
            "id": self.id.to_dict(),
            "event_ticker": self.event_ticker,
            "series_ticker": self.series_ticker,
            **({"category": self.category} if self.category is not None else {}),
            "title": self.title,
            "yes_label": self.yes_label,
            "provider_status": self.provider_status,
            "lifecycle": self.lifecycle,
            "open_ts_ms": self.open_ts_ms,
            "close_ts_ms": self.close_ts_ms,
            "expected_expiration_ts_ms": self.expected_expiration_ts_ms,
            "latest_expiration_ts_ms": self.latest_expiration_ts_ms,
            "settled_ts_ms": self.settled_ts_ms,
            "can_close_early": self.can_close_early,
            "payoff": {
                "model": self.payoff.model,
                "notional": decimal_text(self.payoff.notional),
                "currency": self.payoff.currency,
                "unsupported_reason": self.payoff.unsupported_reason,
            },
            "price_grid": {
                "payout": decimal_text(self.price_grid.payout),
                "bands": [
                    {"start": decimal_text(b.start), "end": decimal_text(b.end), "step": decimal_text(b.step)}
                    for b in self.price_grid.bands
                ],
            },
            "quantity_rule": {
                "step": decimal_text(self.quantity_rule.step),
                "minimum": decimal_text(self.quantity_rule.minimum),
            },
            "result": self.result,
            "settlement_value": None if self.settlement_value is None else decimal_text(self.settlement_value),
            "settlement_bounds": self.settlement_bounds,
            "is_combination": self.is_combination,
            "exchange_index": self.exchange_index,
            "rules_primary": self.rules_primary,
            "rules_secondary": self.rules_secondary,
            "observed_at_ms": self.observed_at_ms,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> EventContractMarket:
        """Read a stored record. A different ``schema_version`` is refused."""
        if not isinstance(data, dict):
            raise TypeError("event contract: a market record must be an object")
        version = data.get("schema_version")
        if version != SCHEMA_VERSION:
            raise UnsupportedSchemaVersion(version)
        if data.get("asset_class") != EVENT_CONTRACT:
            raise ValueError(f"event contract: asset_class must be {EVENT_CONTRACT!r}")

        def dec(name: str, text: Any) -> Decimal:
            return parse_fixed_point(name, text, max_places=MAX_PLACES)

        payoff = data["payoff"]
        grid = data["price_grid"]
        qty = data["quantity_rule"]
        value = data.get("settlement_value")
        return cls(
            id=EventContractId.from_dict(data["id"]),
            event_ticker=data["event_ticker"],
            series_ticker=data.get("series_ticker"),
            category=data.get("category"),
            title=data["title"],
            yes_label=data["yes_label"],
            provider_status=data["provider_status"],
            lifecycle=data["lifecycle"],
            open_ts_ms=data["open_ts_ms"],
            close_ts_ms=data["close_ts_ms"],
            expected_expiration_ts_ms=data.get("expected_expiration_ts_ms"),
            latest_expiration_ts_ms=data.get("latest_expiration_ts_ms"),
            settled_ts_ms=data.get("settled_ts_ms"),
            can_close_early=data["can_close_early"],
            payoff=Payoff(
                model=payoff["model"],
                notional=dec("notional", payoff["notional"]),
                currency=payoff["currency"],
                unsupported_reason=payoff.get("unsupported_reason"),
            ),
            price_grid=PriceGrid(
                bands=tuple(
                    PriceBand(dec("band start", b["start"]), dec("band end", b["end"]), dec("band step", b["step"]))
                    for b in grid["bands"]
                ),
                payout=dec("payout", grid["payout"]),
            ),
            quantity_rule=QuantityRule(step=dec("quantity step", qty["step"]), minimum=dec("minimum", qty["minimum"])),
            result=data["result"],
            settlement_value=None if value is None else dec("settlement value", value),
            settlement_bounds=data["settlement_bounds"],
            is_combination=data["is_combination"],
            exchange_index=data.get("exchange_index"),
            rules_primary=data["rules_primary"],
            rules_secondary=data["rules_secondary"],
            observed_at_ms=data["observed_at_ms"],
        )


# ---- settlement evidence ------------------------------------------------------------------

# How far a final's settlement time may follow the observation that reports it. Kalshi dates an
# observation by its HTTP Date header, whole seconds rounded down, or by this computer's receipt
# time when that is earlier. Its settlement time keeps milliseconds. So an honest final read in
# its settlement second reads up to 999 ms early, and one read through a clock that trails the
# provider's reads early by that lag. Five seconds covers both: `krellbot doctor` warns only
# beyond five seconds of skew. A later read of the same final passes once its clock catches up.
SETTLEMENT_CLOCK_TOLERANCE_MS = 5_000


def settlement_evidence_error(market: EventContractMarket) -> str | None:
    """Why the market's own settlement fields contradict its status or observation time, or None.

    ``future_settlement``: finalized, with a settlement time more than
    ``SETTLEMENT_CLOCK_TOLERANCE_MS`` after the observation that reports it.
    ``open_with_outcome``: open, yet carrying a result, a settlement value
    (zero included) or a settlement time. A closed, determined, disputed or
    amended result is legitimate and still waits for the final.
    """
    if (
        market.lifecycle == FINALIZED
        and market.settled_ts_ms is not None
        and market.settled_ts_ms - market.observed_at_ms > SETTLEMENT_CLOCK_TOLERANCE_MS
    ):
        return "future_settlement"
    if market.lifecycle == OPEN and (
        market.result or market.settlement_value is not None or market.settled_ts_ms is not None
    ):
        return "open_with_outcome"
    return None


# Every code settlement_evidence_error returns. Each describes one read that contradicts itself,
# not the result, so a strictly newer coherent read of the market supersedes it.
SETTLEMENT_EVIDENCE_ERRORS = frozenset({"future_settlement", "open_with_outcome"})


# ---- trading eligibility ------------------------------------------------------------------


@dataclass(frozen=True)
class Eligibility:
    """Whether a market may take new exposure now, with every reason it may not."""

    eligible: bool
    reasons: tuple[str, ...]


def trading_eligibility(market: EventContractMarket, *, now_ms: int) -> Eligibility:
    """New exposure is allowed only on an open, unit-binary, ordinary market inside its trading window.

    Every reason is collected, in this order, so a person sees all of them:
    ``unsupported_payoff``, ``combination_market``,
    ``settlement_bounds_unsupported`` (settlement floors are not launched),
    ``not_open``, ``before_open_time``, ``past_close_time``. A status that
    says open past the close time is not trusted: time-based transitions
    have no stream event and status reads can lag.
    """
    _timestamp("now", now_ms)
    reasons: list[str] = []
    if not market.payoff.supported:
        reasons.append("unsupported_payoff")
    if market.is_combination:
        reasons.append("combination_market")
    if market.settlement_bounds != SETTLEMENT_BOUNDS_DEFAULT:
        reasons.append("settlement_bounds_unsupported")
    if not accepts_new_exposure(market.lifecycle):
        reasons.append("not_open")
    if now_ms < market.open_ts_ms:
        reasons.append("before_open_time")
    if now_ms >= market.close_ts_ms:
        reasons.append("past_close_time")
    return Eligibility(eligible=not reasons, reasons=tuple(reasons))
