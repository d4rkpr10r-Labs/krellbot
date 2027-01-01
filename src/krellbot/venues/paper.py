"""Paper venue: state in `$KRELLBOT_HOME/run/paper-<venue>.json`, no HTTP.

The paper venue implements the `Venue` protocol. State is a JSON document
with `balances`, `open_orders`, `recent_fills`. Every write goes through
`paths.atomic_write` so a crash mid-write never leaves a half-baked file.

Costs match Phase 3:
    * Kraken taker fee = 40 bps
    * Coinbase taker fee = 120 bps
    * Slippage = 5 bps each side

A market entry fills at pricing_close * (1 + buy_slip). When the reader
includes a forming bar and a timeframe is known, pricing prefers that
forming close (not only the last closed close). A stop fills on a closed
bar whose low <= stop, at min(stop, open) * (1 - sell_slip), before any
new signal fill; a bar that had not closed when the read began may also
trigger the stop without advancing the closed-bar cursor. For Kraken
paper, if a Kraken key is stored AND a validate transport was injected,
the venue also POSTs AddOrder with validate=true; the validate POST never
records a fill.

The candle reader is injected. The CLI uses `--offline-candles <csv>` to
populate the reader; tests inject a static list.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from decimal import ROUND_DOWN, Decimal, Inexact, localcontext
from pathlib import Path
from typing import Any, Protocol

from krellbot import paths as kb_paths
from krellbot.data.candles import TF_MS, drop_forming, pricing_close
from krellbot.data.expanded_spot import Rules as PublicRules
from krellbot.data.instruments import InstrumentMetadataError
from krellbot.execution.recurring import TAKE_PROFIT, Installment
from krellbot.pack.model import Candle
from krellbot.pack.venue_registry import PUBLIC_MARKETS
from krellbot.venues.base import (
    Balance,
    Fill,
    KeyPerms,
    OpenOrder,
    OrderOutcome,
    OrderRef,
    PairRules,
    Truth,
    VenueRejectedError,
)

STATE_FILENAME_TEMPLATE = "paper-{venue}.json"
KRAKEN_TAKER_BPS = 40
COINBASE_TAKER_BPS = 120
BINANCE_TAKER_BPS = 10
# Gate's published base spot taker is 0.20%. Pinned at 20 bps.
GATE_TAKER_BPS = 20
# Pionex's published regular spot taker is 0.05%. Pinned at 5 bps.
PIONEX_TAKER_BPS = 5
OKX_TAKER_BPS = 10
# Bybit publishes a 0.10% non-VIP spot taker. Pinned like Binance.
BYBIT_TAKER_BPS = 10
# KuCoin's published VIP 0 Class A spot taker is 0.10%
# (VIP Fee Structure, updated 2026-05-07). BTC/USDT is Class A. Pinned at 10 bps.
# The KCS discount is not applied.
KUCOIN_TAKER_BPS = 10
# Ourbit's published spot fee notice (2024-09-03, "Zero Trading Fees on All
# Spot Pairs") sets the spot taker to 0%. Pinned at 0 bps. Futures fees are
# not used.
OURBIT_TAKER_BPS = 0

# Toobit's published spot schedule (2026-06-26) lists a 0% spot taker at
# every VIP level and says spot trading remains commission-free. BTCUSDT is
# not an Innovation Zone pair. Pinned at 0 bps. The separate API-user rate
# is not applied.
TOOBIT_TAKER_BPS = 0

# XT's public btc_usdt symbol publishes takerFeeRate 0.002 (0.20%).
# The help-center special-mechanism table (updated 2025-12-29) lists the
# same taker rate. Pinned at 20 bps. Futures fees are not used.
XT_TAKER_BPS = 20

# MEXC's public BTCUSDT symbol publishes takerCommission 0.0005 (0.05%).
# The official fee page lists the same standard spot taker. Pinned at 5 bps.
# The MX deduction is not applied. Futures fees are not used.
MEXC_TAKER_BPS = 5

# Deepcoin's public spot schedule lists a 0.10% taker. The 2025-11-26
# fee notice keeps BTC/USDT at 0.10%. Pinned at 10 bps. Futures fees
# are not used.
DEEPCOIN_TAKER_BPS = 10
# LBank's support article on spot fee vouchers states that BTC/USDT's
# original maker and taker rate is 0.10%. Pinned at 10 bps. Futures
# fees are not used.
LBANK_TAKER_BPS = 10

# Bitget's fee schedule lists VIP 0 spot maker and taker at 0.10%.
# The 2026-08-20 trading-fees FAQ states the same standard spot taker.
# Pinned at 10 bps. The BGB payment discount is not applied. The public
# symbols payload publishes takerFeeRate 0.002; that field is not the
# VIP 0 schedule rate and is not used. Futures fees are not used.
BITGET_TAKER_BPS = 10
# HTX's public fee page lists Prime0 spot maker and taker at 0.2000%.
# Pinned at 20 bps. The 25% HTX-token discount is not applied. Futures
# fees are not used. huobi is the same family, not a second id.
HTX_TAKER_BPS = 20
# BTCC's public spot schedule lists taker at 0.30% for every user.
# The public BTCUSDT market record publishes taker_fee 0.0030.
# Pinned at 30 bps. Futures VIP fees are not used.
BTCC_TAKER_BPS = 30
# Crypto.com Exchange lists Level 1 spot taker at 0.500% without a CRO
# balance. Pinned at 50 bps. The CRO-balance discount is not applied.
# Derivatives fees are not used.
CRYPTOCOM_TAKER_BPS = 50
SLIPPAGE_BPS = 5


class InsufficientQuoteCash(ValueError):
    """Typed refusal: quote cash cannot fund execution price plus fees."""


@dataclass(frozen=True)
class UntimedFill(Fill):
    """A fill whose ``ts_ms`` in the state file is missing or not a JSON integer above 0.

    The paper venue stamps every fill it records with the clock, in whole
    milliseconds, so such a fill was made at no known time. Its ``ts_ms``
    reads 0, whatever JSON value the file holds there (null, text, a
    fraction, true, Infinity, NaN), and the file keeps that value.
    """


def _fee_bps_for(venue: str) -> int:
    if venue == "hyperliquid":
        return 7
    if venue == "hollaex":
        raise ValueError("HollaEx requires the observed hosted tier rate")
    if venue == "kraken":
        return KRAKEN_TAKER_BPS
    if venue == "phemex":
        return 10  # Published sBTCUSDT default spot taker fee, as a fixed paper assumption.
    if venue == "coinex":
        return 20
    if venue in {"bingx", "bitmart", "weex"}:
        return 10
    if venue == "binanceus":
        return 2
    if venue == "binance":
        return BINANCE_TAKER_BPS
    if venue == "gate":
        return GATE_TAKER_BPS
    if venue == "pionex":
        return PIONEX_TAKER_BPS
    if venue == "okx":
        return OKX_TAKER_BPS
    if venue == "bybit":
        return BYBIT_TAKER_BPS
    if venue == "kucoin":
        return KUCOIN_TAKER_BPS
    if venue == "ourbit":
        return OURBIT_TAKER_BPS
    if venue == "toobit":
        return TOOBIT_TAKER_BPS
    if venue == "xt":
        return XT_TAKER_BPS
    if venue == "mexc":
        return MEXC_TAKER_BPS
    if venue == "deepcoin":
        return DEEPCOIN_TAKER_BPS
    if venue == "lbank":
        return LBANK_TAKER_BPS
    if venue == "bitget":
        return BITGET_TAKER_BPS
    if venue == "htx":
        return HTX_TAKER_BPS
    if venue == "btcc":
        return BTCC_TAKER_BPS
    if venue == "cryptocom":
        return CRYPTOCOM_TAKER_BPS
    return COINBASE_TAKER_BPS


def _seed_quote_asset(venue: str) -> str:
    """Quote asset used when seeding paper starting cash for a venue.

    Binance, Bybit, Ourbit, Toobit, XT, MEXC, Bitget, HTX, and BTCC wave paper markets are USDT-quoted (``BTCUSDT``).
    Gate, Pionex, OKX, KuCoin, Deepcoin, LBank, and Crypto.com wave paper markets are USDT-quoted (``BTC-USDT``).
    Kraken and Coinbase wave paper markets seed ``USD``.
    """
    if venue in PUBLIC_MARKETS:
        return _base_quote(PUBLIC_MARKETS[venue])[1]
    if venue in {
        "binance",
        "gate",
        "pionex",
        "okx",
        "bybit",
        "kucoin",
        "ourbit",
        "toobit",
        "xt",
        "mexc",
        "deepcoin",
        "lbank",
        "bitget",
        "htx",
        "btcc",
        "cryptocom",
        "phemex",
        "bingx",
        "coinex",
        "bitmart",
        "weex",
    }:
        return "USDT"
    return "USD"


def _state_path(home: Path, venue: str) -> Path:
    return Path(home) / "run" / STATE_FILENAME_TEMPLATE.format(venue=venue)


class CandleReader(Protocol):
    """Anything with `__call__(venue, pair) -> list[Candle]`."""

    def __call__(self, venue: str, pair: str) -> list: ...


class ValidateTransport(Protocol):
    """An HTTP-shaped object for the Kraken validate=true POST."""

    def post(self, url: str, body: dict, headers: dict) -> dict: ...


class PaperWalletUnreadable(OSError):
    """The existing paper wallet is unavailable. It must not be reseeded."""


def _paper_stop_terms(qty: Decimal, stop: Decimal, rules: PairRules | None) -> tuple[Decimal, Decimal]:
    """Validate the exact terms that will be persisted, including repairs without metadata."""
    if rules is not None:
        try:
            qty = _quantize(qty, rules.lot_decimals)
            stop = _quantize(stop, rules.price_decimals)
        except ArithmeticError as exc:
            raise ValueError("paper: unusable stop terms") from exc
    # Quantization can produce NaN without raising when decimal traps are disabled.
    if not qty.is_finite() or not stop.is_finite():
        raise ValueError("paper: non-finite stop terms")
    if qty <= 0 or stop <= 0:
        raise ValueError("paper: non-positive stop terms")
    return qty, stop


def _check_stop_coverage(stops: list[dict], available: Decimal) -> None:
    """A sale must leave all other runs' stops fully backed, without rounding."""
    ids = set()
    try:
        with localcontext() as context:
            context.traps[Inexact] = True
            for order in stops:
                key = order.get("coid")
                if order.get("side") != "sell" or not isinstance(key, str) or not key.strip() or key in ids:
                    raise PaperWalletUnreadable
                ids.add(key)
                quantity = Decimal(str(order["qty"]))
                if quantity > available:
                    raise PaperWalletUnreadable
                available -= quantity
    except ArithmeticError as exc:
        raise PaperWalletUnreadable from exc


def _check_saved_stops(orders: object) -> None:
    """Reject unusable stop terms before a cursor migration or a simulated sale."""
    if not isinstance(orders, list):
        raise PaperWalletUnreadable
    for order in orders:
        if not isinstance(order, dict):
            raise PaperWalletUnreadable
        pair = order.get("pair")
        if not isinstance(pair, str) or not pair.strip() or order.get("side") not in ("sell", "buy"):
            raise PaperWalletUnreadable
        for key in ("qty", "stop_price"):
            try:
                value = Decimal(str(order.get(key)))
            except (ArithmeticError, ValueError, RecursionError) as exc:
                raise PaperWalletUnreadable from exc
            if not value.is_finite() or value <= 0:
                raise PaperWalletUnreadable


class PaperVenue:
    """A local-only venue that records fills in a JSON state file."""

    def __init__(
        self,
        venue: str,
        *,
        rules_provider: Callable[[str], PairRules],
        candle_reader: CandleReader,
        home: Path,
        starting_cash: Decimal | None = None,
        has_stored_key: bool = False,
        validate_transport: ValidateTransport | None = None,
        clock: Callable[[], float] | None = None,
        timeframe_for_pair: Callable[[str], str] | None = None,
    ) -> None:
        self.venue = venue
        self._rules_provider = rules_provider
        self._reader = candle_reader
        # One entry's candles, and the clock just before they were read, from
        # before its caller took the entry lock (``entry_prices``).
        self._entry_reads: tuple[int, dict[str, list]] | None = None
        self._exit_stop_ids: set[str] | None = None
        self._home = Path(home)
        self._fee_bps = None if venue in PUBLIC_MARKETS else _fee_bps_for(venue)
        self._slip = Decimal(SLIPPAGE_BPS) / Decimal(10_000)
        self._has_stored_key = has_stored_key
        self._validate_transport = validate_transport
        self._clock = clock
        self._timeframe_for_pair = timeframe_for_pair
        self._state = self._load_state()
        self._cursor_migration_pending = False
        cursors = self._state.setdefault("last_applied_ts_by_pair", {})
        pairs = {str(o["pair"]) for o in self._state["open_orders"] if o.get("stop_price") is not None}
        legacy_ts = self._state.get("last_applied_ts")
        for pair in sorted(pairs):
            if pair not in cursors:
                # A scalar cannot reveal independent historical pair processing.
                # Preserve its conservative no-replay boundary, never infer history.
                cursors[pair] = int(legacy_ts) if legacy_ts is not None else self._latest_bar_ts(pair)
                self._cursor_migration_pending = True
        if self._cursor_migration_pending and legacy_ts is None:
            self._state["last_applied_ts"] = max(cursors.values())
            self._persist()
        # Scalar-bearing files retain their bytes on construction (#111).
        # Persist the seeded map with the next snapshot or state mutation.
        if starting_cash is not None and not self._state.get("seeded"):
            self._state["balances"][_seed_quote_asset(venue)] = starting_cash
            self._state["seeded"] = True
            self._persist()

    # ---- Venue protocol ----------------------------------------------------

    def rules(self, pair: str) -> PairRules:
        rules = self._rules_provider(pair)
        if (self.venue in PUBLIC_MARKETS or isinstance(rules, PublicRules)) and (
            not isinstance(rules, PublicRules)
            or (rules.venue, rules.pair) != (self.venue, pair)
            or PUBLIC_MARKETS.get(self.venue) != pair
        ):
            raise ValueError("unverified paper market identity")
        return rules

    def snapshot(self) -> Truth:
        self._apply_triggered_stops()
        return _to_truth(self._state, self.venue)

    def _has_paper_fill(self, coid: str) -> bool:
        """A fired stop carries its original ID in order_coid."""
        fills = self._state.get("recent_fills")
        if not isinstance(fills, list):
            raise PaperWalletUnreadable
        for fill in fills:
            if not isinstance(fill, dict):
                raise PaperWalletUnreadable
            if coid in (fill.get("coid"), fill.get("id"), fill.get("order_coid")):
                return True
        return False

    @contextmanager
    def entry_prices(self, coid: str, pair: str) -> Iterator[None]:
        """Read every candle an entry on ``pair`` needs, then price it from those reads alone.

        The caller takes the home's entry lock inside this block, so a pause,
        stop or freeze never waits on a price provider. Inside it the clock
        stays where it was just before those reads, for the fill's price and
        time and for which bars have closed, so a bar that closes while the
        caller waits for the lock still counts as forming. A failed read
        raises here, before anything is written. An entry this wallet already
        holds reads nothing, as placement resolves or refuses it unpriced.
        """
        if any(row.get("coid") == coid for row in self._state["open_orders"]) or self._has_paper_fill(coid):
            yield
            return
        read_ms = self._now_ms()
        stops = {str(o.get("pair", "")) for o in self._state.get("open_orders", []) if o.get("stop_price") is not None}
        reads = {name: list(self._reader(self.venue, name) or []) for name in sorted(stops | {pair})}
        if not reads[pair]:
            raise ValueError("paper: no candle available to price entry")
        self._entry_reads = (read_ms, reads)
        try:
            yield
        finally:
            self._entry_reads = None

    def entry_rule_refused(self, coid: str, qty: Decimal, stop: Decimal, *, pair: str) -> bool:
        """True when ``place_entry_with_stop`` would refuse this entry under a registry v2 market's own rule.

        ``Rules.entry`` checks the order and also its protective stop: the lot
        the wallet would protect (on HollaEx, net of the base fee) at the
        stop's price must meet the market's size, price and notional limits.
        Asked inside ``entry_prices``, before any intent is committed, it
        prices from the same reads, clock and rules as the placement, and
        writes nothing. False for an entry this wallet already holds, which
        the placement resolves or refuses unpriced, and for every v1 market, whose checks
        stay in the placement as they were. Rules that cannot be read raise
        as they do for the placement.
        """
        if any(row.get("coid") == coid for row in self._state["open_orders"]) or self._has_paper_fill(coid):
            return False
        rules = self.rules(pair)
        if not isinstance(rules, PublicRules):
            return False
        last_close = self._last_close_for(pair)
        if last_close is None:
            return False  # the placement refuses it with its own error
        try:
            rules.entry(qty, last_close, self._slip, stop)
        except ValueError:
            return True
        return False

    def place_entry_with_stop(
        self,
        coid: str,
        qty: Decimal,
        stop: Decimal,
        *,
        pair: str,
        order: Installment | None = None,
    ) -> OrderRef:
        if order is not None and self.venue in PUBLIC_MARKETS:
            # Refuse before advancing a resting stop or matching an old receipt.
            raise ValueError("paper: registry v2 uses single-entry plans, without scheduled installments")
        existing = self.order_by_coid(coid)
        if existing is not None:
            if existing.pair != pair:
                raise ValueError("paper: order ID belongs to another market")
            # A registry v2 buy shares its ID with the sell stop. The fill
            # reports the gross buy, while the stop protects only the managed
            # lot after any base fee and rounding. Never size from the retry.
            fills = self._state.get("recent_fills")
            if self.venue in PUBLIC_MARKETS and existing.side == "sell" and isinstance(fills, list):
                matches = [
                    row
                    for row in fills
                    if isinstance(row, dict) and row.get("coid") == coid and row.get("pair") == pair
                ]
                if len(matches) == 1 and matches[0].get("side") == "buy" and _recorded_lot(matches[0]) == existing.qty:
                    gross = Decimal(str(matches[0]["qty"]))
                    return OrderRef(
                        id=coid,
                        coid=coid,
                        pair=pair,
                        side="buy",
                        qty=gross,
                        filled_qty=gross,
                        stop_price=existing.stop_price,
                    )
            return OrderRef(
                id=existing.id,
                coid=existing.coid,
                pair=existing.pair,
                side=existing.side,
                qty=existing.qty,
                filled_qty=existing.qty,
                stop_price=existing.stop_price,
            )
        # A fill without a resting order cannot confirm protection. The retry
        # quantity and stop are a request, never evidence of what executed.
        if self._has_paper_fill(coid):
            # A repeat after the attached stop fired is an idempotent no-op.
            # Only order_outcome reports the historical buy. Crediting its
            # quantity here would reopen the position in the tick ledger.
            fills = self._state["recent_fills"]
            if any(
                isinstance(f, dict) and f.get("coid") == coid and f.get("pair") == pair and f.get("side") == "buy"
                for f in fills
            ) and any(
                isinstance(f, dict)
                and f.get("order_coid") == coid
                and f.get("pair") == pair
                and f.get("kind") == "stop"
                and f.get("side") == "sell"
                for f in fills
            ):
                return OrderRef(id=coid, coid=coid, pair=pair, side="buy", qty=qty, filled_qty=Decimal(0))
            raise ValueError("paper: order already recorded without a resting stop")
        self._apply_triggered_stops()
        rules = self.rules(pair)
        if qty < rules.ordermin:
            raise ValueError("qty below ordermin")
        last_close = self._last_close_for(pair)
        if last_close is None:
            raise ValueError("paper: no candle available to price entry")
        base_fee = Decimal(0)
        terms = {}
        if isinstance(rules, PublicRules):
            buy_price, protected, stop_q, base_fee, fee = rules.entry(qty, last_close, self._slip, stop)
            notional = qty * buy_price
            terms = {"rules_sha256": rules.source_sha256, "managed_qty": protected}
        else:
            protected = qty
            # Buy slippage applied to last close.
            buy_price = (last_close * (Decimal(1) + self._slip)).quantize(
                Decimal(1).scaleb(-rules.price_decimals), rounding=ROUND_DOWN
            )
            # A scheduled limit (``execution.timing``) never buys above its price, before anything is spent.
            limit = order.clock.limit if order is not None and order.clock is not None else None
            if limit is not None and buy_price > Decimal(limit["price"]):
                order.reason = "limit_price_exceeded"
                raise ValueError("paper: execution price above the buy limit")
            # Validate notional after slippage.
            notional = qty * buy_price
            if notional < rules.costmin:
                raise ValueError("notional below costmin")

            # Fee subtracted from quote balance.
            fee = (notional * Decimal(self._fee_bps) / Decimal(10_000)).quantize(
                Decimal(1).scaleb(-rules.price_decimals), rounding=ROUND_DOWN
            )
        base, quote = _base_quote(pair)
        available = self._state["balances"].get(quote, Decimal(0))
        if notional + fee > available:
            raise InsufficientQuoteCash("paper: insufficient quote cash for execution price and fee")
        if order is not None:
            if (coid, pair) != (order.coid, order.pair) or not order.ready or notional + fee > order.budget:
                order.reason = "budget_exceeded"
                raise InsufficientQuoteCash("paper: installment refused")
            # One stop covers the whole campaign. Never lower the previous
            # protection or absorb unrelated holdings into the order.
            old = [o for o in self._state["open_orders"] if o["pair"] == pair and o.get("stop_price") is not None]
            if not order.protected_by([(o.get("coid"), o.get("side"), Decimal(str(o["qty"]))) for o in old]):
                order.reason = "protection_mismatch"
                raise ValueError("paper: protection mismatch")
            if old and stop.is_finite():
                stop = max(stop, Decimal(str(old[0]["stop_price"])))
            protected += order.owned
        # Check the marketable lot before spending cash or removing the previous stop.
        if not isinstance(rules, PublicRules):
            protected, stop_q = _paper_stop_terms(protected, stop, rules)
        if order is not None:
            if old:
                self._state["open_orders"].remove(old[0])
            order.stop_coid = coid
            if order.ladder is not None:
                order.ladder.buy(owned=order.owned, qty=qty, price=buy_price)
            order.allocated += order.budget
            order.debit = notional + fee
            order.reason = "filled"
            # Same atomic write as the cash, fill and replacement stop.
            self._state.setdefault("installments", {})[order.arm_id] = order.finish(None)
        self._state["balances"][quote] = available - notional - fee
        self._state["balances"][base] = self._state["balances"].get(base, Decimal(0)) + (qty - base_fee)

        ts_ms = self._now_ms()
        self._state["recent_fills"].append(
            {
                "id": coid,
                "coid": coid,
                "pair": pair,
                "side": "buy",
                "qty": _quantize(qty, rules.lot_decimals),
                "price": buy_price,
                "ts_ms": ts_ms,
                "fee": fee + base_fee,
                "fee_asset": base if self.venue == "hollaex" else quote,
                **terms,
            }
        )

        self._state["open_orders"].append(
            {
                "coid": coid,
                "pair": pair,
                "side": "sell",
                "qty": protected,
                "stop_price": stop_q,
                "ts_ms": ts_ms,
            }
        )

        self._advance_pair_cursor(pair, self._latest_bar_ts(pair, active_ms=ts_ms))
        self._persist()

        # Kraken paper shape check: validate=true POST, no fill. Only a caller
        # that injects a validate transport makes it, and none in krellbot does.
        # It stays after the fill, inside a tick's entry lock: sent first, it
        # would also go out for buys a hold, a freeze or the cash check refuses;
        # sent after the lock, its failure would surface after the Outbox had
        # marked the buy sent.
        if self.venue == "kraken" and self._has_stored_key and self._validate_transport is not None:
            self._validate_transport.post(
                "https://api.kraken.com/0/private/AddOrder",
                {
                    "ordertype": "market",
                    "type": "buy",
                    "pair": pair,
                    "volume": format(qty, "f"),
                    "validate": "true",
                },
                {},
            )

        return OrderRef(
            id=coid,
            coid=coid,
            pair=pair,
            side="buy",
            qty=_quantize(qty, rules.lot_decimals),
            filled_qty=_quantize(qty, rules.lot_decimals),
            stop_price=stop_q,
        )

    def modeled_exit_price(self, pair: str) -> Decimal | None:
        last_close = self._last_close_for(pair)
        if last_close is None or not last_close.is_finite() or last_close <= 0:
            return None
        decimals = self.rules(pair).price_decimals
        try:
            price = _quantize(last_close * (Decimal(1) - self._slip), decimals)
        except ArithmeticError:
            return None
        return price if price.is_finite() and price > 0 else None

    def _check_exit_history(self, coid: str, pair: str) -> None:
        """A wallet can outlive its Outbox. Never report an old sale as a new exit."""
        fills = self._state.get("recent_fills")
        if not isinstance(fills, list):
            raise PaperWalletUnreadable
        for fill in reversed(fills):
            if not isinstance(fill, dict):
                raise PaperWalletUnreadable
            recorded = fill.get("coid")
            if isinstance(recorded, str) and recorded.strip() and recorded != coid and fill.get("id") != coid:
                continue
            market = fill.get("pair")
            if not isinstance(market, str) or not market or market != market.strip():
                raise PaperWalletUnreadable
            if market != pair or fill.get("side") == "buy":
                continue
            if fill.get("side") != "sell" or recorded != coid:
                raise PaperWalletUnreadable
            raise ValueError("paper: exit already recorded")

    @contextmanager
    def exit_stops(self, own: set[str]) -> Iterator[None]:
        """Limit the next run exit to its own stops without cancelling ahead of the sale."""
        previous = self._exit_stop_ids
        self._exit_stop_ids = own
        try:
            yield
        finally:
            self._exit_stop_ids = previous

    def place_exit(self, coid: str, qty: Decimal, *, pair: str, order: Installment | None = None) -> OrderRef:
        if order is not None and self.venue in PUBLIC_MARKETS:
            raise ValueError("paper: registry v2 uses single-entry plans, without take-profit ladders")
        self._check_exit_history(coid, pair)
        rules = self.rules(pair)
        if isinstance(rules, PublicRules):
            # Registry v2 prices the sale from the unrounded close by the venue's own
            # increments and fee (ADR 1009), never by ``modeled_exit_price``'s decimal places.
            last_close = self._last_close_for(pair)
            if last_close is None:
                raise ValueError("paper: no candle available to price exit")
            sell_price, fee = rules.sale(qty, last_close * (Decimal(1) - self._slip), self.owned_qty(pair))
        else:
            sell_price = self.modeled_exit_price(pair)
            if sell_price is None:
                raise ValueError("paper: no candle available to price exit")
        # A sub-lot sale would debit the wallet but record a zero fill.
        valid_quantity = (
            qty.is_finite() and qty > 0 and (rules.lot_decimals < 0 or qty >= Decimal(1).scaleb(-rules.lot_decimals))
        )
        remainder = None
        if order is not None and order.ladder is not None:
            # Only the sale the ladder decided, and never a sale of no units.
            # The price is read again here, from new candles on an online
            # run, so it can be below the target the tick saw. Each refusal
            # comes before anything in the wallet changes, and is typed: the
            # tick journals its code and settles the sale as never executed.
            if (
                not valid_quantity
                or (coid, pair, qty) != (order.coid, order.pair, order.ladder.sell)
                or sell_price < order.ladder.minimum
            ):
                order.refuse_sale("profit_price_not_met")
                raise VenueRejectedError("paper", "profit_price_not_met")
            old = [o for o in self._state["open_orders"] if o["pair"] == pair and o.get("stop_price") is not None]
            if (
                not order.protected_by([(o.get("coid"), o.get("side"), Decimal(str(o["qty"]))) for o in old])
                or qty > order.owned
                or order.owned > self.owned_qty(pair)
            ):
                order.refuse_sale("protection_mismatch")
                raise VenueRejectedError("paper", "protection_mismatch")
            if qty < order.owned:
                remainder = {**old[0], "qty": order.owned - qty}
                if order.ladder.stop is not None:
                    # The higher of the resting stop and this bar's: the signal's own, or the trail.
                    remainder["stop_price"] = max(
                        Decimal(str(remainder["stop_price"])),
                        _quantize(order.ladder.stop, rules.price_decimals),
                    )
            order.ladder.complete()
            order.reason = TAKE_PROFIT
            self._state.setdefault("installments", {})[order.arm_id] = order.finish(None)
        elif not isinstance(rules, PublicRules):
            # A rejected exit must leave both the position and its stop intact.
            if not valid_quantity:
                raise VenueRejectedError("paper", "order_minimum_not_met")
            if qty > self.owned_qty(pair):
                raise VenueRejectedError("paper", "insufficient_funds")
        keep = [o for o in self._state["open_orders"] if o["pair"] != pair]
        if self._exit_stop_ids is not None:
            foreign = [
                o
                for o in self._state["open_orders"]
                if o["pair"] == pair and str(o.get("coid", "")) not in self._exit_stop_ids
            ]
            if foreign:
                try:
                    with localcontext() as context:
                        context.traps[Inexact] = True
                        _check_stop_coverage(foreign, self.owned_qty(pair) - qty)
                except (ArithmeticError, PaperWalletUnreadable) as exc:
                    raise VenueRejectedError("paper", "protection_mismatch") from exc
                keep.extend(foreign)
        proceeds = qty * sell_price
        if not isinstance(rules, PublicRules):
            fee = (proceeds * Decimal(self._fee_bps) / Decimal(10_000)).quantize(
                Decimal(1).scaleb(-rules.price_decimals), rounding=ROUND_DOWN
            )
        base, quote = _base_quote(pair)
        self._state["balances"][base] = self._state["balances"].get(base, Decimal(0)) - qty
        self._state["balances"][quote] = self._state["balances"].get(quote, Decimal(0)) + proceeds - fee

        ts_ms = int((self._clock() if self._clock else _now_seconds()) * 1000)
        self._state["recent_fills"].append(
            {
                "id": coid,
                "coid": coid,
                "pair": pair,
                "side": "sell",
                "qty": _quantize(qty, rules.lot_decimals),
                "price": sell_price,
                "ts_ms": ts_ms,
                "fee": fee,
                "fee_asset": quote,
                **({"rules_sha256": rules.source_sha256} if isinstance(rules, PublicRules) else {}),
            }
        )
        # Record the sale and its stop removal in one wallet write.
        self._state["open_orders"] = keep
        if remainder is not None:
            self._state["open_orders"].append(remainder)
        self._persist()
        return OrderRef(
            id=coid,
            coid=coid,
            pair=pair,
            side="sell",
            qty=_quantize(qty, rules.lot_decimals),
            filled_qty=_quantize(qty, rules.lot_decimals),
            stop_price=None,
        )

    def cancel_stops(self, pair: str) -> None:
        self._state["open_orders"] = [
            o for o in self._state["open_orders"] if not (o["pair"] == pair and o.get("stop_price") is not None)
        ]
        self._persist()

    def raise_stop(self, pair: str, new_stop: Decimal, *, coid: str | None = None) -> None:
        """Raise the stops resting on ``pair``; with ``coid``, only the order with that coid."""
        rules = self.rules(pair)
        price = rules.price(new_stop) if isinstance(rules, PublicRules) else _quantize(new_stop, rules.price_decimals)
        for o in self._state["open_orders"]:
            if o["pair"] == pair and o.get("stop_price") is not None and (coid is None or o.get("coid") == coid):
                current = Decimal(str(o["stop_price"]))
                if price > current:
                    if isinstance(rules, PublicRules):
                        rules.check(Decimal(str(o["qty"])), price)
                    o["stop_price"] = format(price, "f")
        self._persist()

    def order_by_coid(self, coid: str) -> OpenOrder | None:
        for o in self._state["open_orders"]:
            if o.get("coid") == coid:
                return OpenOrder(
                    id=str(o.get("id", o.get("coid", ""))),
                    coid=str(o.get("coid", "")),
                    pair=str(o.get("pair", "")),
                    side=str(o.get("side", "")),
                    qty=Decimal(str(o.get("qty", "0"))),
                    stop_price=(Decimal(str(o["stop_price"])) if o.get("stop_price") is not None else None),
                )
        return None

    def check_key(self) -> KeyPerms:
        # Paper venue is always trade-yes / withdraw-off.
        return KeyPerms(can_trade=True, can_withdraw=False)

    def place_stop(self, coid: str, qty: Decimal, stop: Decimal, *, pair: str) -> None:
        """Rest a stop order without placing an entry.

        Used by the engine to repair missing stops on positions that the
        pack already owns (from a prior tick or recovered from a crash).
        No fill is recorded; only the resting stop lands in the order book.

        When the rules provider refuses the pair (missing / stale /
        mismatched metadata), the protective stop still lands using the
        qty and stop as supplied by the engine. Failing to rest an
        already-owned position's stop on a metadata refusal would leave
        the position unprotected, which is worse than landing an
        imprecisely-quantized stop. The owner-of-position tick carries
        `metadata_refusal` so the operator can investigate independently.
        """
        if self.order_by_coid(coid) is not None:
            return
        try:
            rules = self.rules(pair)
        except InstrumentMetadataError:
            rules = None
        if isinstance(rules, PublicRules):
            q, s = qty, rules.price(stop)
            rules.check(q, s)
            if q > self.owned_qty(pair):
                raise ValueError("unowned stop quantity")
        else:
            q, s = _paper_stop_terms(Decimal(str(qty)), Decimal(str(stop)), rules)
            if rules is not None and q < rules.ordermin:
                raise ValueError("qty below ordermin")
        ts_ms = int((self._clock() if self._clock else _now_seconds()) * 1000)
        self._state["open_orders"].append(
            {
                "coid": coid,
                "pair": pair,
                "side": "sell",
                "qty": q,
                "stop_price": s,
                "ts_ms": ts_ms,
            }
        )
        self._advance_pair_cursor(pair, self._latest_bar_ts(pair, active_ms=ts_ms))
        self._persist()

    # ---- paper-specific helpers (used by the engine) ----------------------

    def record_stop_fill(
        self,
        coid: str,
        qty: Decimal,
        price: Decimal,
        *,
        pair: str,
        order_coid: str | None = None,
    ) -> None:
        """Land a stop fill at the given price. Removes the resting stop.

        ``order_coid`` is the client order id of the resting stop that fired,
        so the engine can attribute the fill to the strategy that placed it.
        """
        rules = self.rules(pair)
        base, quote = _base_quote(pair)
        stops = [o for o in self._state["open_orders"] if o["pair"] == pair and o.get("stop_price") is not None]
        if len(stops) > 1:
            _check_stop_coverage(stops, self.owned_qty(pair))
            if order_coid != stops[0]["coid"]:
                raise PaperWalletUnreadable
        linked_qty, linked_coid = self._resting_stop_order(pair)
        if isinstance(rules, PublicRules):
            q = qty
            if q != linked_qty or (order_coid is not None and order_coid != linked_coid):
                raise ValueError("unmatched stop execution")
            p, fee = rules.sale(q, price, self.owned_qty(pair), resting=True)
            proceeds = q * p
        else:
            # Rounding down could hide a stop larger than the held position.
            if not qty.is_finite() or qty <= 0 or qty > self.owned_qty(pair):
                raise PaperWalletUnreadable
            if qty != linked_qty or (order_coid is not None and order_coid != linked_coid):
                raise PaperWalletUnreadable
            q = _quantize(qty, rules.lot_decimals)
            p = _quantize(price, rules.price_decimals)
            if q <= 0 or p <= 0:
                raise PaperWalletUnreadable
            # Sell qty from base, add proceeds to quote.
            proceeds = q * p
            fee = (proceeds * Decimal(self._fee_bps) / Decimal(10_000)).quantize(
                Decimal(1).scaleb(-rules.price_decimals), rounding=ROUND_DOWN
            )
        self._state["balances"][base] = self._state["balances"].get(base, Decimal(0)) - q
        self._state["balances"][quote] = self._state["balances"].get(quote, Decimal(0)) + proceeds - fee
        trigger = self.resting_stop(pair)  # the stop that fired, kept with its fill before it is dropped

        ts_ms = self._now_ms()
        self._state["recent_fills"].append(
            {
                "id": coid,
                "coid": coid,
                "pair": pair,
                "side": "sell",
                "qty": q,
                "price": p,
                "ts_ms": ts_ms,
                "kind": "stop",
                **({"order_coid": order_coid} if order_coid else {}),
                "fee": fee,
                **({"stop_price": trigger} if trigger is not None else {}),
                "fee_asset": quote,
                **({"rules_sha256": rules.source_sha256} if isinstance(rules, PublicRules) else {}),
            }
        )
        # Only the first resting stop was priced. Keep every other order.
        self._state["open_orders"].remove(stops[0])
        self._persist()

    def balances(self) -> dict[str, Decimal]:
        """Return the current balances mapping (Decimal-valued)."""
        return {k: Decimal(str(v)) for k, v in self._state.get("balances", {}).items()}

    def owned_qty(self, pair: str) -> Decimal:
        """Return the base balance for the pair."""
        base, _ = _base_quote(pair)
        return Decimal(str(self._state["balances"].get(base, Decimal(0))))

    def order_outcome(self, coid: str, *, pair: str) -> OrderOutcome:
        """Report what the paper ledger holds for ``coid``; authoritative.

        The paper venue's state is the complete record of paper execution:
        every fill is kept and every resting order is listed. A fill whose
        ``coid`` matches is an executed entry or exit; a stop fill whose
        ``order_coid`` matches is an executed stop; a resting order with the
        coid is open; nothing at all is a proven absence.

        A registry v2 buy counts the lot its fill records as protected
        (``managed_qty``), never its gross quantity: the base fee and any dust
        stay in the wallet, outside the order's owner (ADR 1009). Its sells,
        and every fill of the other venues, count their quantity. A registry
        v2 buy whose record holds no lot is ``unknown``: the settle leaves it
        for reconcile rather than count the gross.
        """
        self._apply_triggered_stops()
        direct = [f for f in self._state.get("recent_fills", []) if f.get("coid") == coid and f.get("pair") == pair]
        stop_fills = [
            f for f in self._state.get("recent_fills", []) if f.get("order_coid") == coid and f.get("pair") == pair
        ]
        fills = direct or stop_fills
        if fills:
            counted = [
                _recorded_lot(f)
                if self.venue in PUBLIC_MARKETS and f.get("side") == "buy"
                else Decimal(str(f.get("qty", "0")))
                for f in fills
            ]
            if None in counted:
                return OrderOutcome(status="unknown")
            qty = sum(counted, Decimal(0))
            ids = tuple(str(f.get("id", "")) for f in fills)
            return OrderOutcome(status="filled", filled_qty=qty, fill_ids=ids, authoritative=True)
        if any(o.get("coid") == coid and o.get("pair") == pair for o in self._state.get("open_orders", [])):
            return OrderOutcome(status="open", authoritative=True)
        return OrderOutcome(status="absent", authoritative=True)

    def resting_stop(self, pair: str) -> Decimal | None:
        """Return the stop price resting on this pair, or None."""
        for o in self._state["open_orders"]:
            if o["pair"] == pair and o.get("stop_price") is not None:
                return Decimal(str(o["stop_price"]))
        return None

    # ---- internals ---------------------------------------------------------

    def _candles(self, pair: str) -> list:
        """``pair``'s candles: those read for the entry being placed, else a fresh read."""
        if self._entry_reads is not None and pair in self._entry_reads[1]:
            return self._entry_reads[1][pair]
        return self._reader(self.venue, pair) or []

    def _now_ms(self) -> int:
        """The clock, or while an entry is priced from its earlier reads (``entry_prices``), the clock before them."""
        if self._entry_reads is not None:
            return self._entry_reads[0]
        return int((self._clock() if self._clock else _now_seconds()) * 1000)

    def _timeframe(self, pair: str) -> str | None:
        if self._timeframe_for_pair is None:
            return None
        tf = self._timeframe_for_pair(pair)
        return tf if tf in TF_MS else None

    def _stop_observation(self, pair: str, *, active_ms: int | None = None) -> tuple[list, list]:
        """``pair``'s candles a stop may mark checked, and those whose lows it may only act on.

        When the timeframe is known, a candle counts as checked only if it had
        closed at the earlier of the clock readings around the read and, for
        a stop that became active at ``active_ms``, by then: a close during
        the read, or after activation, keeps that candle's final low for a
        later check. The rest that had begun by the end of the read are
        provisional, oldest first. Candles that had not begun are left out.
        """
        started = self._now_ms() if self._timeframe_for_pair is not None else None
        candles = sorted(self._candles(pair), key=lambda candle: int(candle.ts_ms))
        tf = self._timeframe(pair)
        if tf is None or started is None:
            return candles, []
        ended = self._now_ms()
        cutoff = min(started, ended) if active_ms is None else min(started, ended, active_ms)
        provisional = [c for c in candles if int(c.ts_ms) <= ended and cutoff < int(c.ts_ms) + TF_MS[tf]]
        return drop_forming(candles, tf, cutoff), provisional

    def _latest_bar_ts(self, pair: str, *, active_ms: int | None = None) -> int:
        """Latest closed bar timestamp when timeframe is known; else max ts.

        Entry placement advances the stop cursor to this value so a still-
        forming bar remains eligible for an intrabar stop check, as does a
        bar that closes after the stop became active (``active_ms``).
        """
        closed, _provisional = self._stop_observation(pair, active_ms=active_ms)
        return max((int(candle.ts_ms) for candle in closed), default=-1)

    def _advance_pair_cursor(self, pair: str, ts: int) -> None:
        cursors = self._state["last_applied_ts_by_pair"]
        cursors[pair] = max(int(cursors.get(pair, -1)), ts)
        # Compatibility metadata only: never a post-migration processing gate.
        self._state["last_applied_ts"] = max(int(self._state.get("last_applied_ts", -1)), cursors[pair])

    def _apply_triggered_stops(self) -> None:
        """Fill a resting stop when a newer closed bar's low touches it.

        Placing an entry or repairing a stop marks applied only the bars that
        had closed before it took effect. The bar in progress at that moment
        is checked once it closes, on its whole range, so a low from before
        the entry or repair can still fire the stop. A later closed bar fires
        at min(stop, open) * (1 - sell slippage), before any new signal fill.
        When timeframe is known, a provisional bar (``_stop_observation``:
        one still forming, or closed or begun during the read) may also
        trigger the stop, oldest first, without advancing the closed-bar
        cursor, so a later read still checks its final low.
        """
        pairs = {str(o.get("pair", "")) for o in self._state.get("open_orders", []) if o.get("stop_price") is not None}
        if not pairs:
            return
        changed = self._cursor_migration_pending
        for pair in sorted(pairs):
            closed, provisional = self._stop_observation(pair)
            last_applied = int(self._state["last_applied_ts_by_pair"][pair])
            for candle in closed:
                if int(candle.ts_ms) <= last_applied:
                    continue
                last_applied = int(candle.ts_ms)
                changed = True
                self._fill_touched_stops(pair, candle)
                self._advance_pair_cursor(pair, last_applied)
            if self.resting_stop(pair) is None:
                continue
            for candle in provisional:
                if int(candle.ts_ms) <= last_applied:
                    continue
                if self._fill_touched_stops(pair, candle):
                    # That saved the whole wallet, earlier cursor moves included.
                    changed = False
                    if self.resting_stop(pair) is None:
                        break
        if changed:
            self._persist()

    def _fill_touched_stops(self, pair: str, candle: Candle) -> bool:
        """Keep first-stop priority, checking the next stop on the same bar after a fill."""
        filled = False
        while (stop := self.resting_stop(pair)) is not None and Decimal(str(candle.low)) <= stop:
            qty, order_coid = self._resting_stop_order(pair)
            fill = min(stop, Decimal(str(candle.open))) * (Decimal(1) - self._slip)
            fill_id = self._unique_stop_fill_id(f"stop-{pair}-{candle.ts_ms}")
            self.record_stop_fill(fill_id, qty, fill, pair=pair, order_coid=order_coid)
            filled = True
        return filled

    def _unique_stop_fill_id(self, bar_id: str) -> str:
        """``bar_id`` (``stop-<pair>-<bar_ts>``), or ``bar_id-<n>`` with the lowest n >= 2 no fill holds.

        One pair can be stopped twice on one bar: a stop fills on the forming
        bar, the tick buys again, and that bar fills the new stop too. The
        engine accounts stop fills by id (``run._stop_fills_for``), so each
        needs its own. The first keeps the bar's id, so a wallet with no such
        repeat names its fills exactly as before; the suffix is read from the
        wallet's own fills, so a replay of the same ticks names them the same.
        """
        taken = {
            str(fill[key])
            for fill in self._state.get("recent_fills", [])
            for key in ("id", "coid")
            if isinstance(fill, dict) and fill.get(key)
        }
        if bar_id not in taken:
            return bar_id
        n = 2
        while f"{bar_id}-{n}" in taken:
            n += 1
        return f"{bar_id}-{n}"

    def _resting_stop_order(self, pair: str) -> tuple[Decimal, str | None]:
        """Quantity and client order id of the resting stop on ``pair``."""
        for o in self._state["open_orders"]:
            if o.get("pair") == pair and o.get("stop_price") is not None:
                # Foreign buys remain visible for mismatch reporting, never as sales.
                if o.get("side") != "sell":
                    raise PaperWalletUnreadable
                coid = o.get("coid")
                return Decimal(str(o.get("qty", "0"))), (str(coid) if coid else None)
        return Decimal(0), None

    def _last_close_for(self, pair: str) -> Decimal | None:
        candles = self._candles(pair)
        if not candles:
            return None
        tf = self._timeframe(pair)
        if tf is not None:
            return pricing_close(candles, tf, self._now_ms())
        ordered = sorted(candles, key=lambda c: int(c.ts_ms))
        return Decimal(str(ordered[-1].close))

    def _load_state(self) -> dict[str, Any]:
        path = _state_path(self._home, self.venue)
        # Only an absent directory entry permits initial funding. A broken
        # link may point to a wallet with an open position and resting stops.
        try:
            path.lstat()
        except FileNotFoundError:
            return {
                "venue": self.venue,
                "balances": {},
                "open_orders": [],
                "recent_fills": [],
                "seeded": False,
            }
        except OSError as exc:
            raise PaperWalletUnreadable from exc

        from krellbot.application.strategy import _read_regular_file

        data = _read_regular_file(path, None)
        if data is None:
            raise PaperWalletUnreadable
        # A damaged file is not evidence of a flat account. Refuse before
        # cursor migration or funding can write over a recoverable wallet.
        try:
            raw = json.loads(data.decode("utf-8"))
        except (ValueError, RecursionError) as exc:
            raise PaperWalletUnreadable from exc
        if not isinstance(raw, dict) or not isinstance(raw.get("balances", {}), dict):
            raise PaperWalletUnreadable
        try:
            balances = {asset: Decimal(str(value)) for asset, value in raw.get("balances", {}).items()}
        except (ArithmeticError, ValueError, RecursionError) as exc:
            raise PaperWalletUnreadable from exc
        if any(not amount.is_finite() for amount in balances.values()):
            raise PaperWalletUnreadable
        raw["balances"] = balances
        raw.setdefault("venue", self.venue)
        _check_saved_stops(raw.setdefault("open_orders", []))
        raw.setdefault("recent_fills", [])
        raw.setdefault("seeded", True)
        return raw

    def _persist(self) -> None:
        path = _state_path(self._home, self.venue)
        path.parent.mkdir(parents=True, exist_ok=True)
        body = json.dumps(self._state, sort_keys=True, default=_decimal_default)
        kb_paths.atomic_write(path, body.encode("utf-8"))
        self._cursor_migration_pending = False


# ---- helpers --------------------------------------------------------------


def _base_quote(pair: str) -> tuple[str, str]:
    """Split a venue pair into ``(base, quote)``.

    Coinbase product ids use ``BASE-QUOTE`` (wave paper arm: ``BTC-USD``).
    Binance-class compact symbols strip longer stablecoin suffixes first
    (``BTCUSDT`` → BTC/USDT) so a trailing ``USD`` match does not yield
    ``BTCU`` / ``SDT``. Kraken-style compact pairs like ``SUIUSD`` strip
    a trailing ``USD``.
    """
    if not pair:
        return ("", "")
    if "-" in pair:
        base, _, quote = pair.partition("-")
        if base and quote and "-" not in quote:
            return base, quote
    for quote in ("USDT", "USDC", "USD"):
        if pair.endswith(quote) and len(pair) > len(quote):
            return pair[: -len(quote)], quote
    if len(pair) >= 6:
        return pair[:-3], pair[-3:]
    return pair, ""


def _quantize(value: Decimal, decimals: int) -> Decimal:
    if decimals < 0:
        return value
    return value.quantize(Decimal(1).scaleb(-decimals), rounding=ROUND_DOWN)


def _decimal_default(obj: Any) -> Any:
    if isinstance(obj, Decimal):
        return str(obj)
    raise TypeError(f"not JSON serializable: {type(obj).__name__}")


@dataclass(frozen=True, kw_only=True)
class _PublicFill(Fill):
    managed_qty: Decimal
    cash_delta: Decimal


@dataclass(frozen=True, kw_only=True)
class _UntimedPublicFill(_PublicFill, UntimedFill):
    """A registry v2 fill with an unusable ``ts_ms``: read as untimed, with the same exact cash fields."""


def _recorded_lot(fill: dict) -> Decimal | None:
    """The protected lot a registry v2 buy's fill records (ADR 1009); None when it records none.

    A lot is positive, finite and no more than the quantity bought. No reader
    puts the gross quantity in its place: that would give the strategy the fee
    and any dust.
    """
    try:
        lot, bought = Decimal(str(fill["managed_qty"])), Decimal(str(fill["qty"]))
    except (KeyError, ArithmeticError, ValueError):
        return None
    return lot if lot.is_finite() and bought.is_finite() and Decimal(0) < lot <= bought else None


def _to_truth(state: dict, venue: str | None = None) -> Truth:
    """The wallet ``state`` as a ``Truth``, its fills read by the rules of ``venue``.

    ``PaperVenue`` passes the venue it serves, which ``order_outcome`` also
    reads by, so a file naming another venue cannot change how either reads
    a fill. A reader without a wallet goes by the venue the file names.
    """
    balances = [
        Balance(asset=str(k), free=Decimal(str(v))) for k, v in state.get("balances", {}).items() if Decimal(str(v)) > 0
    ]
    orders: list[OpenOrder] = []
    for o in state.get("open_orders", []):
        orders.append(
            OpenOrder(
                id=str(o.get("id", o.get("coid", ""))),
                coid=str(o.get("coid", "")),
                pair=str(o.get("pair", "")),
                side=str(o.get("side", "")),
                qty=Decimal(str(o.get("qty", "0"))),
                stop_price=(Decimal(str(o["stop_price"])) if o.get("stop_price") is not None else None),
            )
        )
    fills: list[Fill] = []
    for f in state.get("recent_fills", []):
        made = f.get("ts_ms", 0)
        timed = type(made) is int and made > 0
        extra = {}
        fill_type = Fill if timed else UntimedFill
        if (state.get("venue") if venue is None else venue) in PUBLIC_MARKETS:
            quantity, price, fee = (Decimal(str(f[k])) for k in ("qty", "price", "fee"))
            quote_fee = fee if f["fee_asset"] == _base_quote(f["pair"])[1] else Decimal(0)
            gross = quantity * price
            extra = {
                # A buy with no lot on record claims none, never its gross: order_outcome holds it unknown.
                "managed_qty": Decimal(str(f.get("managed_qty", 0 if f["side"] == "buy" else quantity))),
                "cash_delta": (gross if f["side"] == "sell" else -gross) - quote_fee,
            }
            fill_type = _PublicFill if timed else _UntimedPublicFill
        fills.append(
            fill_type(
                **extra,
                id=str(f.get("id", "")),
                coid=str(f.get("coid", "")),
                pair=str(f.get("pair", "")),
                side=str(f.get("side", "")),
                qty=Decimal(str(f.get("qty", "0"))),
                price=Decimal(str(f.get("price", "0"))),
                ts_ms=made if timed else 0,
                order_coid=(str(f["order_coid"]) if f.get("order_coid") else None),
            )
        )
    return Truth(
        balances=balances,
        open_orders=orders,
        recent_fills=fills,
        installments={key: dict(value) for key, value in state.get("installments", {}).items()},
    )


def _now_seconds() -> float:
    import time

    return time.time()


def default_rules(pair: str) -> PairRules:
    """Minimums checked against the public Kraken AssetPairs response.

    SUIUSD on 2026-09-23: ordermin 5, costmin 0.5, lot_decimals 5,
    pair_decimals 4. Unknown pairs are refused rather than given a fake minimum.
    """
    if pair == "SUIUSD":
        return PairRules(
            ordermin=Decimal(5),
            costmin=Decimal("0.5"),
            lot_decimals=5,
            price_decimals=4,
        )
    raise ValueError(f"paper rules are not loaded for {pair}")
