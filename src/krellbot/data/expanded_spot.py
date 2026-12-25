"""Public spot contracts for the v2 paper registry. No private venue interface."""

from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass
from decimal import Context, Decimal, localcontext

from krellbot.data.hyperliquid_public import SpotInfoTransport, _spot_name
from krellbot.data.spot_public import PublicCandleTransport
from krellbot.domain.replay_arithmetic import replay_context
from krellbot.pack.venue_registry import PUBLIC_MARKETS as MARKETS
from krellbot.paths import atomic_write
from krellbot.venues.base import PairRules

_HOLLAEX = "https://api.hollaex.com/v2/"
_TTL = 86400
_MAX_TERMS_BYTES = 64 * 1024


def _terms_context() -> Context:
    context = replay_context()
    context.prec = 80
    return context


def _number(raw, *, zero=False):
    if not isinstance(raw, (Decimal, int, str)) or isinstance(raw, bool):
        raise TypeError("invalid market number")
    if isinstance(raw, Decimal):
        if not raw.is_finite() or abs(raw.adjusted()) > 18:
            raise ValueError("market number outside bounds")
        raw = format(raw, "f")
    if not re.fullmatch(r"[0-9]{1,14}(?:\.[0-9]{1,18})?", str(raw)):
        raise ValueError("expected fixed point")
    value = Decimal(raw)
    if not zero and value <= 0:
        raise ValueError("expected positive market number")
    return value


def _floor(value, step):
    if not isinstance(value, Decimal) or not value.is_finite() or value < 0 or abs(value.adjusted()) > 40:
        raise ValueError("invalid amount")
    with localcontext(_terms_context()):
        return (value // step) * step


@dataclass(frozen=True)
class Rules(PairRules):
    venue: str
    pair: str
    price_increment: Decimal
    size_increment: Decimal
    fee_rate: Decimal
    min_price: Decimal
    max_price: Decimal | None
    max_size: Decimal | None
    source_sha256: str
    retrieved_at: int

    @property
    def base(self):
        return self.pair.split("-")[0]

    @property
    def quote(self):
        return self.pair.split("-")[1]

    def price(self, value):
        with localcontext(_terms_context()):
            step = self.price_increment
            if self.venue == "hyperliquid" and value.is_finite() and value > 0:
                # At most five significant digits, except integers are always permissible.
                step = max(step, Decimal(1).scaleb(min(0, value.adjusted() - 4)))
            return _floor(value, step)

    def size(self, value):
        return _floor(value, self.size_increment)

    def spendable(self, gross):
        with localcontext(_terms_context()):
            return self.size(gross * (1 - self.fee_rate) if self.venue == "hollaex" else gross)

    def fundable(self, budget, close, slip):
        with localcontext(_terms_context()):
            price = self.price(close * (1 + slip))
            if price <= 0:
                return Decimal(0)
            unit = price * (1 + self.fee_rate) if self.venue == "hyperliquid" else price
            return self.size(min(budget / unit, self.max_size or budget / unit))

    def entry(self, quantity, close, slip, stop):
        with localcontext(_terms_context()):
            price = self.price(close * (1 + slip))
            protect, trigger = self.spendable(quantity), self.price(stop)
            self.check(quantity, price)
            self.check(protect, trigger)
            if trigger >= price:
                raise ValueError("stop must rest below acquisition price")
            notional = quantity * price
            base_fee = quantity * self.fee_rate if self.venue == "hollaex" else Decimal(0)
            quote_fee = notional * self.fee_rate if self.venue == "hyperliquid" else Decimal(0)
            return price, protect, trigger, base_fee, quote_fee

    def sale(self, quantity, price, owned, *, resting=False):
        with localcontext(_terms_context()):
            execution = self.price(price)
            if resting:
                # The order met the placement limits when accepted. A later
                # gap or execution slippage cannot cancel its protection.
                if quantity <= 0 or execution <= 0:
                    raise ValueError("invalid triggered amount")
            else:
                self.check(quantity, execution)
            if quantity > owned:
                raise ValueError("insufficient spendable base")
            return execution, quantity * execution * self.fee_rate

    def check(self, quantity, price):
        if (
            self.size(quantity) != quantity
            or quantity < self.ordermin
            or self.price(price) != price
            or price < self.min_price
            or (self.max_price is not None and price > self.max_price)
            or (self.max_size is not None and quantity > self.max_size)
            or _terms_context().multiply(quantity, price) < self.costmin
        ):
            raise ValueError("outside paper instrument rules")


def _digest(data):
    return hashlib.sha256(
        json.dumps(data, sort_keys=True, allow_nan=False, separators=(",", ":"), default=str).encode()
    ).hexdigest()


def _terms(venue):
    if venue == "hyperliquid":
        meta = SpotInfoTransport().spot_meta()
        market = _spot_name(meta)
        (token,) = [t for t in meta["tokens"] if t["name"] == "UBTC"]
        return {"asset": market, "decimals": token["szDecimals"], "source_sha256": _digest(meta)}
    transport = PublicCandleTransport()
    constants = transport.get(_HOLLAEX + "constants", {})
    tiers = transport.get(_HOLLAEX + "tiers", {})
    row = constants["pairs"]["btc-usdt"]
    first = tiers["1"]
    if (
        row["active"] is not True
        or (row["name"], row["pair_base"], row["pair_2"]) != ("btc-usdt", "btc", "usdt")
        or str(first["id"]) != "1"
        or constants.get("status", True) is not True
    ):
        raise ValueError("wrong HollaEx market or fee tier")
    public = {
        key: format(_number(row[key]), "f")
        for key in ("increment_size", "increment_price", "min_size", "max_size", "min_price", "max_price")
    }
    public["taker_pct"] = format(_number(first["fees"]["taker"]["btc-usdt"], zero=True), "f")
    return {**public, "source_sha256": _digest([constants, tiers])}


def _rules(doc):
    with localcontext(_terms_context()):
        return _contract(doc)


def _contract(doc):
    venue, pair, at, terms = doc["venue"], doc["pair"], doc["retrieved_at"], doc["terms"]
    source = terms["source_sha256"]
    if not re.fullmatch("[a-f0-9]{64}", source):
        raise ValueError("invalid source digest")
    if venue == "hyperliquid":
        size = terms["decimals"]
        if type(size) is not int or not 0 <= size <= 8 or not re.fullmatch("@[0-9]+", terms["asset"]):
            raise ValueError("invalid spot metadata")
        lot, tick = Decimal(1).scaleb(-size), Decimal(1).scaleb(size - 8)
        return Rules(
            lot, Decimal(10), size, 8 - size, venue, pair, tick, lot, Decimal("0.0007"), tick, None, None, source, at
        )
    lower, upper, floor, ceiling, lot, tick = (
        _number(terms[k])
        for k in ("min_size", "max_size", "min_price", "max_price", "increment_size", "increment_price")
    )
    rate = _number(terms["taker_pct"], zero=True) / 100
    if lower > _floor(upper, lot) or floor > _floor(ceiling, tick) or rate >= 1:
        raise ValueError("inconsistent market limits or rate")
    return Rules(
        lower,
        lower * floor,
        -lot.as_tuple().exponent,
        -tick.as_tuple().exponent,
        venue,
        pair,
        tick,
        lot,
        rate,
        floor,
        ceiling,
        upper,
        source,
        at,
    )


def _path(home, venue, pair):
    if venue not in MARKETS or MARKETS[venue] != pair:
        raise ValueError("unqualified paper market")
    return home / "run" / f"public-spot-v2-{venue}.json"


def refresh(home, venue, pair, *, now=None):
    path = _path(home, venue, pair)
    at = int(time.time()) if now is None else now
    if type(at) is not int or at < 0:
        raise ValueError("invalid observation time")
    try:
        doc = {"version": 2, "venue": venue, "pair": pair, "retrieved_at": at, "terms": _terms(venue)}
        rules = _rules(doc)
    except (KeyError, TypeError, AttributeError, ArithmeticError) as exc:
        raise ValueError("unverified market terms") from exc
    from krellbot.run.lock import TickLock

    with TickLock(home, "spot-v2-metadata") as acquired:
        if not acquired:
            raise ValueError("metadata busy")
        path.parent.mkdir(mode=0o700, exist_ok=True, parents=True)
        atomic_write(path, json.dumps({**doc, "sha256": _digest(doc)}, allow_nan=False).encode())
    return rules


def load(home, venue, pair, *, now=None):
    path = _path(home, venue, pair)
    at = int(time.time()) if now is None else now
    try:
        with path.open("rb") as source:
            data = source.read(_MAX_TERMS_BYTES + 1)
        if len(data) > _MAX_TERMS_BYTES:
            raise ValueError("public terms too large")
        doc = json.loads(data)
        if (
            doc.pop("sha256") != _digest(doc)
            or type(doc["version"]) is not int
            or doc["version"] != 2
            or doc["venue"] != venue
            or doc["pair"] != pair
            or type(doc["retrieved_at"]) is not int
            or type(at) is not int
            or not 0 <= at - doc["retrieved_at"] < _TTL
        ):
            raise ValueError("missing or stale public terms")
        return _rules(doc)
    except (OSError, TypeError, AttributeError, KeyError, RecursionError, ArithmeticError) as exc:
        raise ValueError("missing or invalid public terms") from exc
