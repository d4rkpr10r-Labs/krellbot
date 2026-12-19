"""Kraken spot venue adapter.

Docs:
- https://docs.kraken.com/api/docs/rest-api/add-order
- https://docs.kraken.com/api/docs/guides/spot-rest-auth
- https://docs.kraken.com/api/docs/rest-api/get-withdrawal-methods

Auth: HMAC-SHA512 over `path + SHA256(nonce + postdata)`, key =
base64decode(secret); the signature is base64 and goes in `API-Sign`. Tests
inject the epoch-microsecond clock (`now_ms`, a historical name) that feeds
the monotonic nonces, a `sleep`, and `min_interval_ms` for the 1-per-second
private-call budget; the journal is appended only on the third rate-limit
failure.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
import urllib.parse
from collections.abc import Callable, Collection, Iterator
from dataclasses import dataclass, field, replace
from decimal import ROUND_DOWN, Decimal
from itertools import pairwise
from pathlib import Path
from typing import Any, NamedTuple, Protocol

from krellbot import journal, paths, release_policy, sanitize
from krellbot.venues.base import (
    UNKNOWN_OUTCOME,
    Balance,
    Fill,
    KeyMalformedError,
    KeyPerms,
    KeyTradeOffError,
    KeyUnverifiableError,
    KrakenKeyUnknownPermissionError,
    OpenOrder,
    OrderOutcome,
    OrderRef,
    PairRules,
    Truth,
    VenueRejectedError,
    WithdrawCapableError,
)

BASE_URL = "https://api.kraken.com"
PUBLIC_PATH = "/0/public"
PRIVATE_PATH = "/0/private"
GET_API_KEY_INFO = "GetApiKeyInfo"
ADD_ORDER = "AddOrder"
AMEND_ORDER = "AmendOrder"
QUERY_ORDERS = "QueryOrders"
OPEN_ORDERS = "OpenOrders"
CANCEL_ORDER = "CancelOrder"
# Query Orders Info takes a comma-delimited list of at most 50 txids.
QUERY_ORDERS_MAX_TXIDS = 50
# Orders followed through ``refid`` from a sell's own order towards the order
# that created it. An entry's conditional close is one hop from the entry.
MAX_REFERRAL_HOPS = 3
# Query Orders Info statuses of an order that will execute no more.
_KRAKEN_DONE_STATUSES = frozenset({"closed", "canceled", "expired"})
NS_PER_US = 1_000
US_PER_MS = 1_000
US_PER_S = 1_000_000

# `GetApiKeyInfo` permissions as documented at
# https://docs.kraken.com/api-reference/account-data/get-api-key-info.
# The endpoint requires no extra permission: it returns the calling key's
# own permission set. The engine accepts the key only when every required
# permission is present and no withdrawal/address-management rights are
# granted.
#
# The four trade permissions.
TRADE_PERMISSIONS = frozenset({"modify-trades", "close-trades", "query-funds", "query-open-trades"})
# Query Closed Orders & Trades. Every snapshot reads TradesHistory. The order
# lookups (`_lookup`, `_lookup_client_order`) read ClosedOrders whenever the
# order is not open, so the check each order send runs first reads it too:
# without this permission no snapshot completes and no order is sent.
CLOSED_TRADES_PERMISSION = "query-closed-trades"
REQUIRED_PERMISSIONS = TRADE_PERMISSIONS | {CLOSED_TRADES_PERMISSION}
FORBIDDEN_PERMISSIONS = frozenset(
    {
        "withdraw-funds",
        "add-funds",  # explicit deposit rights; conservative
        "earn-funds",
        "add-withdraw-address",
        "update-withdraw-address",
    }
)

# Tokens Kraken publishes in the API keys guide that grant read-only /
# ancillary access (no funds movement). Anything outside this set AND
# `REQUIRED_PERMISSIONS` AND `FORBIDDEN_PERMISSIONS` is treated as an
# unrecognized scope and the key is refused. This is the documented set
# only — not a claim of exhaustiveness.
#
# Sources:
#   * https://docs.kraken.com/api-reference/account-data/get-api-key-info
#     schema enum (response-side spellings), which is authoritative for
#     any token Kraken returns in `GetApiKeyInfo.permissions`.
#   * https://docs.kraken.com/exchange/guides/rest/api-keys (UI-side
#     permission names shown in Settings → API). Tokens from this guide
#     are included when their GetApiKeyInfo spelling is unambiguous.
#
# If Kraken later adds a new permission token that is not in this set,
# the venue refuses it (see `KrakenKeyUnknownPermissionError`); the
# allowlist is updated only after confirming the token is published in
# the API reference or the guide above.
DOCUMENTED_HARMLESS_EXTRAS = frozenset(
    {
        "query-ledger",
        "export-data",
        "create-ws-token",
        "query-affiliate-participants",
    }
)

ALL_KNOWN_PERMISSIONS = REQUIRED_PERMISSIONS | FORBIDDEN_PERMISSIONS | DOCUMENTED_HARMLESS_EXTRAS


def _default_now_us() -> int:
    """Wall clock in epoch microseconds: the nonce scale Kraken has accepted."""
    return time.time_ns() // NS_PER_US


NONCE_FILENAME = "kraken.nonce"
RATE_LIMIT_MARKER = "EAPI:Rate limit exceeded"
# Get Tradable Asset Pairs' error for a name it lists no pair under.
UNKNOWN_PAIR_ERROR = "EQuery:Unknown asset pair"
DEFAULT_LOT_DECIMALS = 8
DEFAULT_PRICE_DECIMALS = 5


class KrakenDocumentedOutcome:
    """Closed taxonomy for documented Kraken REST response shapes (M1.6).

    Fixtures under ``tests/fixtures/venues/kraken/`` are derived from Kraken's
    published REST docs, not recorded from a real account. Each fixture maps
    to exactly one of these outcomes via ``classify_documented_response``.
    """

    ORDER_ACCEPTED = "order_accepted"
    INSUFFICIENT_FUNDS = "insufficient_funds"
    ORDER_MINIMUM_NOT_MET = "order_minimum_not_met"
    RATE_LIMIT = "rate_limit"
    INVALID_NONCE = "invalid_nonce"
    NO_RESPONSE = "no_response"
    PARTIALLY_FILLED = "partially_filled"
    STOP_TRIGGERED = "stop_triggered"
    CANCEL_ACCEPTED = "cancel_accepted"

    _ALL = frozenset(
        {
            ORDER_ACCEPTED,
            INSUFFICIENT_FUNDS,
            ORDER_MINIMUM_NOT_MET,
            RATE_LIMIT,
            INVALID_NONCE,
            NO_RESPONSE,
            PARTIALLY_FILLED,
            STOP_TRIGGERED,
            CANCEL_ACCEPTED,
        }
    )

    @classmethod
    def values(cls) -> frozenset[str]:
        return cls._ALL


def classify_documented_response(payload: object) -> str:
    """Map a documented Kraken REST body (or timeout) to one typed outcome.

    ``None`` means the transport got no HTTP body (timeout / no response).
    Error strings match the published error guide. Success shapes match
    AddOrder / CancelOrder / OpenOrders / ClosedOrders examples.
    """
    if payload is None:
        return KrakenDocumentedOutcome.NO_RESPONSE
    if not isinstance(payload, dict):
        raise TypeError("kraken documented response must be a dict or None")

    errors = payload.get("error")
    if isinstance(errors, list) and errors:
        joined = " ".join(str(item) for item in errors)
        if "Insufficient funds" in joined:
            return KrakenDocumentedOutcome.INSUFFICIENT_FUNDS
        if "Order minimum not met" in joined:
            return KrakenDocumentedOutcome.ORDER_MINIMUM_NOT_MET
        if "Rate limit exceeded" in joined:
            return KrakenDocumentedOutcome.RATE_LIMIT
        if "Invalid nonce" in joined:
            return KrakenDocumentedOutcome.INVALID_NONCE
        raise ValueError(f"unrecognized documented kraken error: {errors!r}")

    result = payload.get("result")
    if not isinstance(result, dict):
        raise TypeError("kraken documented response missing result object")

    if "txid" in result:
        return KrakenDocumentedOutcome.ORDER_ACCEPTED
    if "count" in result:
        return KrakenDocumentedOutcome.CANCEL_ACCEPTED

    for bucket in ("open", "closed"):
        book = result.get(bucket)
        if not isinstance(book, dict) or not book:
            continue
        for raw in book.values():
            if not isinstance(raw, dict):
                continue
            misc_tokens = {part.strip() for part in str(raw.get("misc") or "").split(",") if part.strip()}
            if "stopped" in misc_tokens:
                return KrakenDocumentedOutcome.STOP_TRIGGERED
            if "partial" in misc_tokens:
                return KrakenDocumentedOutcome.PARTIALLY_FILLED
            vol = _optional_decimal(raw.get("vol"))
            vol_exec = _optional_decimal(raw.get("vol_exec"))
            if vol is not None and vol_exec is not None and Decimal(0) < vol_exec < vol:
                return KrakenDocumentedOutcome.PARTIALLY_FILLED

    raise ValueError("unrecognized documented kraken response shape")


# Documented AddOrder errors that prove Kraken refused the order.
_ORDER_REFUSALS = frozenset(
    {
        KrakenDocumentedOutcome.INSUFFICIENT_FUNDS,
        KrakenDocumentedOutcome.ORDER_MINIMUM_NOT_MET,
        KrakenDocumentedOutcome.INVALID_NONCE,
    }
)


def _documented_refusal(errors: list) -> str | None:
    """The refusal code when every error Kraken returned is one documented order refusal.

    An error ``classify_documented_response`` does not recognize, a documented
    error that is not a refusal (a rate limit), or a mix of codes proves
    nothing about execution: ``None``, and the send's outcome stays unknown.
    """
    codes: set[str] = set()
    for item in errors:
        try:
            codes.add(classify_documented_response({"error": [item]}))
        except (TypeError, ValueError):
            return None
    if len(codes) != 1 or not codes <= _ORDER_REFUSALS:
        return None
    return codes.pop()


class Transport(Protocol):
    """Anything with a `post(url, form)` returning a parsed JSON dict."""

    def post(self, url: str, form: dict[str, str], headers: dict[str, str]) -> dict: ...

    def get(self, url: str, headers: dict[str, str] | None = None) -> dict: ...


class HttpTransport:
    """Real urllib transport. Tests must not call this directly."""

    def post(self, url: str, form: dict[str, str], headers: dict[str, str]) -> dict:
        import urllib.request

        from krellbot.tls import urlopen

        body = urllib.parse.urlencode(form).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=body,
            headers={**headers, "content-type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        with urlopen(req, timeout=20) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def get(self, url: str, headers: dict[str, str] | None = None) -> dict:
        import urllib.request

        from krellbot.tls import urlopen

        req = urllib.request.Request(url, headers=headers or {}, method="GET")
        with urlopen(req, timeout=20) as resp:
            return json.loads(resp.read().decode("utf-8"))


def sign(secret_b64: str, path: str, nonce: str, postdata: str) -> str:
    """Produce the value of `API-Sign` per Kraken's documented auth recipe.

    `path` is the request path beginning with `/0/private`. `postdata` is the
    URL-encoded body, exactly as sent. Returns base64(HMAC-SHA512).
    """
    secret = base64.b64decode(secret_b64)
    sha256 = hashlib.sha256((nonce + postdata).encode("utf-8")).digest()
    msg = path.encode("utf-8") + sha256
    digest = hmac.new(secret, msg, hashlib.sha512).digest()
    return base64.b64encode(digest).decode("utf-8")


def coid_userref(coid: str) -> int:
    """Derive Kraken's `userref` integer from a coid.

    First four bytes of SHA256(coid) as a big-endian unsigned 32-bit int,
    masked with `0x7FFFFFFF` so the wire value is non-negative and fits
    Kraken's int32-ish field.
    """
    digest = hashlib.sha256(coid.encode("utf-8")).digest()
    value = int.from_bytes(digest[:4], "big")
    return value & 0x7FFFFFFF


def build_entry_with_stop_form(
    coid: str,
    qty: Decimal,
    stop: Decimal,
    *,
    pair: str,
    lot_decimals: int,
    price_decimals: int,
) -> dict[str, str]:
    """Build the AddOrder form for a market buy with an attached stop-loss.

    Same field set the live engine posts via ``place_entry_with_stop``. Does
    not include ``validate`` or ``nonce``; callers that must never place an
    order set ``validate=true`` before send.
    """
    lot = _quantize_qty(qty, lot_decimals)
    price = _quantize_price(stop, price_decimals)
    return {
        "pair": pair,
        "ordertype": "market",
        "type": "buy",
        "volume": format(lot, "f"),
        "cl_ord_id": coid,
        "userref": str(coid_userref(coid)),
        "close[ordertype]": "stop-loss",
        "close[price]": format(price, "f"),
    }


def build_stop_form(coid: str, qty: Decimal, stop: Decimal, *, pair: str) -> dict[str, str]:
    """Build the AddOrder form for a standalone sell stop-loss (a repaired protective stop).

    Per the AddOrder reference (https://docs.kraken.com/api-reference/trading/add-order),
    ``ordertype=stop-loss`` is a market order triggered at ``price``, the same order
    type as the entry's conditional close. The coid goes in ``cl_ord_id`` and no
    ``userref`` is sent: the reference documents the two as mutually exclusive.
    ``qty`` and ``stop`` are already quantized by the caller.
    """
    return {
        "pair": pair,
        "type": "sell",
        "ordertype": "stop-loss",
        "price": format(stop, "f"),
        "volume": format(qty, "f"),
        "cl_ord_id": coid,
    }


def require_validate_true(body: dict[str, str]) -> None:
    """Refuse any request body that is not explicitly validate-only."""
    if body.get("validate") != "true":
        raise ValueError("refusing to send request body without validate=true")


def _quantize_qty(value: Decimal, lot_decimals: int) -> Decimal:
    """Round quantity DOWN to the venue's lot precision."""
    if value.is_nan() or not value.is_finite():
        raise ValueError("qty must be finite")
    return value.quantize(Decimal(1).scaleb(-lot_decimals), rounding=ROUND_DOWN)


def _quantize_price(value: Decimal, price_decimals: int) -> Decimal:
    """Round price DOWN to the venue's price precision."""
    return value.quantize(Decimal(1).scaleb(-price_decimals), rounding=ROUND_DOWN)


@dataclass
class _NonceStore:
    """Monotonic nonce counter, persisted at `paths.home()/run/kraken.nonce`.

    `next(now_us)` takes the current time in epoch microseconds. Nonces stay
    on that scale so a fresh home never sends one below a nonce Kraken
    already accepted for the key; tests inject a clock so the nonce never
    reuses across simulated restarts.
    """

    home: Path

    def _path(self) -> Path:
        run = self.home / "run"
        run.mkdir(parents=True, exist_ok=True)
        return run / NONCE_FILENAME

    def _read_last(self) -> int:
        p = self._path()
        if not p.exists():
            return 0
        raw = p.read_text(encoding="utf-8").strip()
        return int(raw) if raw else 0

    def _write(self, nonce: int) -> None:
        target = self._path()
        paths.atomic_write(target, f"{nonce}\n".encode())

    def next(self, now_us: int) -> int:
        last = self._read_last()
        nonce = max(last + 1, now_us)
        self._write(nonce)
        return nonce


class RateLimitStop(RuntimeError):
    """Third consecutive rate-limit failure; the adapter stops retrying."""


class _PairNotListed(TypeError):
    """Kraken answered that it lists no pair by the name asked (``UNKNOWN_PAIR_ERROR``)."""


class KrakenVenue:
    """Kraken spot adapter.

    `transport` is injected; tests pass a fake. `now_ms` is the clock and,
    despite its historical name, returns epoch microseconds: it feeds the
    nonce, the private-call spacing and the journal's seconds. Private calls
    are spaced `min_interval_ms` real milliseconds apart through `sleep`
    (seconds); tests inject all three.
    """

    # ``cancel_stops`` takes the arm's coids, cancels only its stops and
    # confirms they are gone (``run`` reads this to pass them).
    cancels_own_stops = True

    def __init__(
        self,
        api_key: str,
        secret_b64: str,
        transport: Transport,
        now_ms: Callable[[], int] | None = None,
        min_interval_ms: int = 1000,
        home: Path | None = None,
        *,
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        sanitize.register_secret(api_key, secret_b64)
        self._api_key = api_key
        self._secret = secret_b64
        self._transport = transport
        self._now_us = now_ms or _default_now_us
        self._min_interval_ms = min_interval_ms
        self._nonce = _NonceStore(home if home is not None else paths.home())
        self._last_call_us: int | None = None
        self._rate_failures: int = 0
        self._sleep = sleep or time.sleep
        # Query Orders Info rows read for sell fills, by txid (None: not shown).
        self._order_rows: dict[str, dict | None] = {}
        # AssetPairs entries read, by every name they were asked or listed under.
        self._pairs: dict[str, tuple[str, dict]] = {}
        # Names AssetPairs answered it does not list.
        self._unlisted: set[str] = set()

    # ---- public protocol surface ----------------------------------------

    def rules(self, pair: str) -> PairRules:
        if not pair:
            raise ValueError("kraken rules require a pair")
        _key, row = self._asset_pair(pair, fresh=True)
        return PairRules(
            ordermin=_required_decimal(row, "ordermin"),
            costmin=_required_decimal(row, "costmin"),
            lot_decimals=int(row["lot_decimals"]),
            price_decimals=int(row["pair_decimals"]),
        )

    def snapshot(self) -> Truth:
        balances_data, open_orders_data, recent_trades_data = (
            self._private("Balance", {}),
            self._private(OPEN_ORDERS, {}),
            self._private("TradesHistory", {"trades": True}),
        )
        return Truth(
            balances=_parse_balances(balances_data),
            open_orders=_parse_open_orders(open_orders_data),
            recent_fills=self._link_fills(_parse_recent_trades(recent_trades_data)),
        )

    def place_entry_with_stop(self, coid: str, qty: Decimal, stop: Decimal, *, pair: str) -> OrderRef:
        release_policy.ensure_live_orders_allowed()
        if not pair:
            raise ValueError("kraken entry requires a pair")
        existing = self._existing(coid)
        if existing is not None:
            return existing
        rules = self.rules(pair)
        lot = _quantize_qty(qty, rules.lot_decimals)
        price = _quantize_price(stop, rules.price_decimals)
        _reject_size(lot, rules, self._last_price(pair))
        form = build_entry_with_stop_form(
            coid,
            lot,
            price,
            pair=pair,
            lot_decimals=rules.lot_decimals,
            price_decimals=rules.price_decimals,
        )
        return self._place(ADD_ORDER, form, coid=coid, side="buy", qty=lot, stop=price)

    def validate_entry_with_stop(self, coid: str, qty: Decimal, stop: Decimal, *, pair: str) -> Any:
        """Post the engine's entry-with-stop AddOrder shape with ``validate=true``.

        Kraken's validate flag checks inputs and never submits the order, so
        this path does not call ``ensure_live_orders_allowed``. Callers must
        still refuse any body that lacks ``validate=true`` before send.
        """
        if not pair:
            raise ValueError("kraken validate requires a pair")
        rules = self.rules(pair)
        lot = _quantize_qty(qty, rules.lot_decimals)
        price = _quantize_price(stop, rules.price_decimals)
        _reject_size(lot, rules, self._last_price(pair))
        form = build_entry_with_stop_form(
            coid,
            lot,
            price,
            pair=pair,
            lot_decimals=rules.lot_decimals,
            price_decimals=rules.price_decimals,
        )
        form["validate"] = "true"
        require_validate_true(form)
        return self._private(ADD_ORDER, form)

    def place_exit(self, coid: str, qty: Decimal, *, pair: str) -> OrderRef:
        release_policy.ensure_live_orders_allowed()
        if not pair:
            raise ValueError("kraken exit requires a pair")
        existing = self._existing(coid)
        if existing is not None:
            return existing
        rules = self.rules(pair)
        lot = _quantize_qty(qty, rules.lot_decimals)
        _reject_size(lot, rules, self._last_price(pair))
        form = {
            "pair": pair,
            "ordertype": "market",
            "type": "sell",
            "volume": format(lot, "f"),
            "cl_ord_id": coid,
            "userref": str(coid_userref(coid)),
        }
        return self._place(ADD_ORDER, form, coid=coid, side="sell", qty=lot, stop=None)

    def place_stop(self, coid: str, qty: Decimal, stop: Decimal, *, pair: str) -> OrderRef:
        """Rest a sell stop-loss for ``qty`` triggered at ``stop``, under ``cl_ord_id=coid``.

        See ``build_stop_form`` for the request. An order Kraken already lists
        under the coid's ``cl_ord_id`` is returned and nothing is sent, even
        one whose row ``_open_order`` cannot read (no readable ``vol``, or a
        trigger price that is not a finite number): that one is returned with
        a ``qty`` of 0 and no ``stop_price``. Its fills name the coid through
        ``_link_fills`` (the order carries ``cl_ord_id``), and
        ``stop_outcome`` finds it again. Only ``ordermin`` is checked here:
        whether the stop's cost is acceptable is Kraken's to say. The send
        goes through ``_place``, so a documented refusal raises
        ``VenueRejectedError`` and any other error ``RuntimeError``.
        """
        release_policy.ensure_live_orders_allowed()
        if not pair:
            raise ValueError("kraken stop requires a pair")
        found = self._lookup_client_order(coid)
        if found is not None:
            _bucket, order_id, raw = found
            try:
                order = _open_order(order_id, raw)
            except RuntimeError:
                # Its trigger price is not a finite number. It is still the
                # coid's order: refusing would read as a stop that could not
                # rest, and the tick then sells what the arm owns while this
                # order may still rest.
                order = None
            return OrderRef(
                id=order_id,
                coid=coid,
                pair=order.pair if order is not None else pair,
                side="sell",
                qty=order.qty if order is not None else Decimal(0),
                filled_qty=_executed_qty(raw) or Decimal(0),
                stop_price=order.stop_price if order is not None else None,
            )
        rules = self.rules(pair)
        lot = _quantize_qty(qty, rules.lot_decimals)
        price = _quantize_price(stop, rules.price_decimals)
        _reject_size(lot, rules, None)
        form = build_stop_form(coid, lot, price, pair=pair)
        return self._place(ADD_ORDER, form, coid=coid, side="sell", qty=lot, stop=price)

    def cancel_stops(
        self,
        pair: str,
        *,
        own: Collection[str] = (),
        seen: Collection[str] = (),
        record: Callable[[dict[str, Decimal | None]], None] | None = None,
    ) -> dict[str, Decimal]:
        """Cancel the stops resting on ``pair`` that belong to ``own``, confirm they are gone, say what they executed.

        ``own`` holds the arm's order coids: its entries and its repaired
        stops. Only the stops ``own_stops`` finds for them are cancelled, so a
        stop the person placed by hand stays, and with no ``own`` nothing is
        read or cancelled. ``record``, when given, is called once that read is
        done and before any cancel is sent, with the txid and requested
        volume of each stop about to be cancelled and each txid of ``seen``
        that read no longer shows open (volume None): every order whose
        execution this call goes on to read. If it raises, nothing is
        cancelled. Cancel Order is sent for each txid
        (https://docs.kraken.com/api-reference/trading/cancel-order), never for
        the whole account. A refused cancel raises, as every private call does.
        Then the open orders are read again: if one of the arm's stops is still
        open (its cancel only pending, say), this raises ``RuntimeError``, so a
        caller never sells under it.

        Returns, by txid, the order coid its fills name (``_link_fills``)
        and the volume it executed in all, for each stop cancelled here and
        each order of ``seen`` (the stop txids the caller's snapshot showed on
        the pair) that is no longer open and proves to be the arm's. Each is
        read afresh through Query Orders Info
        (https://docs.kraken.com/api-reference/account-data/query-orders-info)
        for its ``vol_exec``. A record Query Orders does not show, one still
        working, or one without a readable ``vol_exec`` raises
        ``RuntimeError``: what that stop sold is not known, so a caller sells
        nothing.
        """
        release_policy.ensure_live_orders_allowed()
        wanted = {coid for coid in own if coid}
        if not wanted:
            return {}
        stops, open_txids = self._own_stops(pair, wanted)
        if record is not None:
            left_first = {oid: None for oid in seen if oid and oid not in open_txids}
            record({**left_first, **{order.id: order.qty for order, _client in stops}})
        for order, _client in stops:
            self._private(CANCEL_ORDER, {"txid": order.id})
        if stops:
            remaining, open_txids = self._own_stops(pair, wanted)
            if remaining:
                raise RuntimeError("kraken still shows the strategy's stop open after the cancel")
        gone = {order.id: client for order, client in stops}
        left = {txid for txid in seen if txid and txid not in open_txids and txid not in gone}
        return self._executed(gone, left, wanted)

    def _executed(self, gone: dict[str, str], left: set[str], wanted: set[str]) -> dict[str, tuple[str, Decimal]]:
        """The arm's orders among ``gone`` and ``left``: txid to its coid and executed volume; see ``cancel_stops``."""
        txids = sorted(set(gone) | left)
        if not txids:
            return {}
        rows: dict[str, Any] = {}
        for start in range(0, len(txids), QUERY_ORDERS_MAX_TXIDS):
            chunk = txids[start : start + QUERY_ORDERS_MAX_TXIDS]
            result = _result(self._private(QUERY_ORDERS, {"txid": ",".join(chunk)}))
            rows.update({txid: result.get(txid) for txid in chunk})
        if any(not isinstance(rows[txid], dict) for txid in txids):
            raise RuntimeError("kraken does not show the record of a stop that left the book")
        creators = {ref for txid in left if (ref := _referrer(rows[txid])) is not None}
        self._read_orders(creators, follow=creators)  # _client_of walks each chain
        executed: dict[str, tuple[str, Decimal]] = {}
        for txid in txids:
            row = rows[txid]
            client = gone.get(txid) or self._client_of(row)
            if client not in wanted:
                continue  # an order of the person's that left the book
            if str(row.get("status") or "") not in _KRAKEN_DONE_STATUSES:
                raise RuntimeError("kraken shows the strategy's stop still working")
            qty = _executed_volume(row)
            if qty is None:
                raise RuntimeError("kraken shows the strategy's stop without a readable executed volume")
            executed[txid] = (client, qty)
        return executed

    def stop_records(
        self, pair: str, *, own: Collection[str], order_ids: Collection[str]
    ) -> dict[str, tuple[str, Decimal]]:
        """What each of ``order_ids`` that proves to be the arm's executed in all; nothing is cancelled or sent.

        For a run that stopped after it began cancelling the arm's stops on
        ``pair`` and before it recorded what they executed: the caller passes
        the stop txids its snapshot showed then that the book no longer shows.
        Each is read through Query Orders Info, as ``cancel_stops`` reads the
        orders that left the book, and is returned the same way: txid to the
        order coid its fills name and its ``vol_exec``. One that is not the
        arm's (its chain names no coid of ``own``) is left out. A record Query
        Orders does not show, one still working, or one without a readable
        ``vol_exec`` raises ``RuntimeError``: what that stop sold is not known.
        """
        wanted = {coid for coid in own if coid}
        txids = {txid for txid in order_ids if txid}
        if not wanted or not txids:
            return {}
        return self._executed({}, txids, wanted)

    def own_stops(self, pair: str, own: Collection[str]) -> list[OpenOrder]:
        """The stops still open on ``pair`` whose client reference is one of ``own``.

        Get Open Orders shows each order's ``cl_ord_id`` and ``refid``, the
        order that created it
        (https://docs.kraken.com/api-reference/account-data/get-open-orders).
        A repaired stop carries its own coid as ``cl_ord_id``. An entry's
        protective stop is its conditional close: it has no ``cl_ord_id`` of
        its own, and its ``refid`` leads to the entry, whose ``cl_ord_id`` is
        the entry coid. So a stop is the arm's when its ``cl_ord_id``, or
        otherwise the first ``cl_ord_id`` along its ``refid`` chain (read
        through Query Orders Info, as ``_link_fills`` reads it), is in
        ``own``.

        A stop with neither field, or whose chain ends at an order without a
        ``cl_ord_id``, is not krellbot's and is never returned. A chain that
        Query Orders does not show cannot be told apart from the arm's own
        stop, so it raises ``RuntimeError`` rather than let a caller sell
        under it. With no ``own`` nothing is read.

        An incomplete read is never an empty book. A reply without an
        ``open`` object, a row that is not an object, a row without a
        readable ``vol`` or ``descr.pair``, a row whose trigger price is not a
        finite number (``_trigger_price``), and a stop on ``pair`` without a
        readable trigger price could each hide the arm's stop, so each raises
        ``RuntimeError``. So does an order on ``pair`` that belongs to
        ``own`` but shows neither a readable ``descr.ordertype`` nor a
        trigger price: it may be the arm's stop, and nothing proves it is
        not. ``cancel_stops`` reads through here before and after it
        cancels, so a caller never sells on such a read.
        """
        wanted = {coid for coid in own if coid}
        if not wanted:
            return []
        return [order for order, _client in self._own_stops(pair, wanted)[0]]

    def _own_stops(self, pair: str, wanted: set[str]) -> tuple[list[tuple[OpenOrder, str]], set[str]]:
        """The arm's stops on ``pair`` with the coid each belongs to, and every open txid; see ``own_stops``."""
        book = _result(self._private(OPEN_ORDERS, {})).get("open")
        if not isinstance(book, dict):
            raise RuntimeError("kraken did not return a readable open-orders list")  # noqa: TRY004 - a refusal the run maps
        stops: list[tuple[dict, OpenOrder]] = []
        unclassified: list[dict] = []
        for order_id, raw in book.items():
            order = _open_order(str(order_id), raw)
            if order is None or not order.pair:
                raise RuntimeError("kraken listed an open order it cannot read")
            if order.pair != pair:
                continue
            if order.stop_price is None and "stop" in str(raw["descr"].get("ordertype", "")):
                raise RuntimeError("kraken listed a stop without a readable trigger price")
            if order.stop_price is not None:
                stops.append((raw, order))
            elif not _known_non_stop(raw):
                unclassified.append(raw)
        referrers = {ref for raw, _order in stops if (ref := _referrer(raw)) is not None}
        creators = referrers | {ref for raw in unclassified if (ref := _referrer(raw)) is not None}
        self._read_orders(creators, follow=creators)  # _client_of walks each chain
        if any(self._client_of(raw) in wanted for raw in unclassified):
            raise RuntimeError("kraken listed an order of the strategy it cannot tell from a stop")
        mine = [(order, client) for raw, order in stops if (client := self._client_of(raw)) in wanted]
        return mine, {str(txid) for txid in book}

    def _client_of(self, raw: dict) -> str | None:
        """An open order's ``cl_ord_id``, else the first along its ``refid`` chain; see ``own_stops``.

        None when the order has neither field (someone else placed it) or its
        chain ends at an order without a ``cl_ord_id``.
        """
        client = _text(raw.get("cl_ord_id"))
        if client is not None:
            return client
        referrer = _referrer(raw)
        return None if referrer is None else self._creator_coid(referrer)

    def _creator_coid(self, txid: str) -> str | None:
        """The first ``cl_ord_id`` along the ``refid`` chain from order ``txid``; see ``own_stops``.

        None when the chain ends at an order with neither field. Raises
        ``RuntimeError`` when Query Orders does not show an order on the chain,
        or the chain runs past ``MAX_REFERRAL_HOPS``.
        """
        row = self._order_rows.get(txid)
        for _hop in range(MAX_REFERRAL_HOPS + 1):
            if row is None:
                break
            client = _text(row.get("cl_ord_id"))
            if client is not None:
                return client
            referrer = _referrer(row)
            if referrer is None:
                return None
            row = self._order_rows.get(referrer)
        raise RuntimeError("kraken cannot tell whose stop is resting on the pair")

    def raise_stop(self, pair: str, new_stop: Decimal) -> None:
        """Amend nothing: without the arm's orders, no stop on ``pair`` is proven the arm's.

        The run raises through ``raise_linked_stop`` and names the orders the
        arm journaled. A caller that cannot name them would move a stop the
        person placed by hand, so this only applies the release gate and the
        same reads, and leaves every stop where it is.
        """
        self.raise_linked_stop(pair, new_stop, order_coids=())

    def raise_linked_stop(self, pair: str, new_stop: Decimal, *, order_coids: Collection[str]) -> None:
        """Move the arm's resting sell stop on ``pair`` to ``new_stop`` in place, through Amend Order.

        ``order_coids`` are the orders the arm journaled. A stop is the arm's
        only when it is a sell whose own ``cl_ord_id`` is one of them (a
        repaired stop), or whose ``refid`` leads to an order whose
        ``cl_ord_id`` is one of them (an entry's conditional close). The link
        is read through Query Orders exactly as ``_link_fills`` reads a
        fill's order. Any other stop on the pair is left as it is: a buy stop,
        one the person placed by hand, one another order created, or one whose
        origin Query Orders does not show. A linked stop is only ever raised:
        one whose own trigger is already at or above ``new_stop`` is not
        amended.

        Amend Order (https://docs.kraken.com/api-reference/trading/amend-order)
        changes ``trigger_price`` on the same order: "The order identifiers
        assigned by Kraken and/or client will stay the same", so the stop
        keeps its txid, its ``cl_ord_id`` and the ``refid`` that names the
        entry it protects, and a fill of the raised stop links to that entry
        through ``_link_fills`` as before the raise. Edit Order is not
        used: it cancels the order and creates one with a new txid, does not
        support ``cl_ord_id`` and does not carry ``userref`` over
        (https://docs.kraken.com/api-reference/trading/edit-order), which left
        a raised stop's fill unlinkable. A refused amend raises
        ``RuntimeError``; nothing is placed or cancelled.
        """
        release_policy.ensure_live_orders_allowed()
        rules = self.rules(pair)
        price = _quantize_price(new_stop, rules.price_decimals)
        snapshot = self.snapshot()
        own = {coid for coid in order_coids if coid}
        stops = [
            order
            for order in snapshot.open_orders
            if order.pair == pair and order.stop_price is not None and order.side == "sell"
        ]
        if not own or not stops:
            return
        stop_ids = {order.id for order in stops}
        self._read_orders(stop_ids, follow=stop_ids)  # each stop's creator names its entry
        for order in stops:
            if order.stop_price is not None and price <= order.stop_price:
                continue  # a stop is only ever raised
            origin, _unknown = self._order_origin(order.id)
            if origin is not None and origin in own:
                self._private(AMEND_ORDER, {"txid": order.id, "trigger_price": format(price, "f")})

    def order_by_coid(self, coid: str) -> OpenOrder | None:
        snapshot = self.snapshot()
        for order in snapshot.open_orders:
            if order.coid == coid:
                return order
        return None

    def order_outcome(self, coid: str, *, pair: str) -> OrderOutcome:
        """Report what Kraken's own record of ``coid``'s order says executed.

        Selects the order through ``_lookup``, the one selection that also
        stops ``place_*`` from resending a coid, over the same bounded reads,
        so a settlement credits the order a send would have returned, and
        reads its executed volume (``vol_exec``), never its requested
        ``vol``. Still on the book: ``open`` with nothing executed, else
        ``partial``. Closed, cancelled or expired: ``filled`` at the executed
        volume, or ``absent`` when nothing executed.

        Everything else is ``unknown``, never a fill, and the caller keeps its
        hold: no order listed (the lists are not a complete record, so a miss
        proves nothing), an unreadable executed volume, a refusal of
        ``_lookup`` (lists read only in part, an order listed twice whose two
        copies disagree or cannot be compared, or orders without a client ID
        none of which is proven the coid's), and an order it selects without a
        fill: an open conditional close in place of its parent, or a parent
        listed beside a row it cannot read. Each shows the coid was sent, not
        what executed of it. Never sends an order.
        """
        del pair  # the coid's own cl_ord_id / userref identify the order
        try:
            found = self._lookup(coid)
        except _Unproven:
            return UNKNOWN_OUTCOME
        if found is None or not found.credit:
            return UNKNOWN_OUTCOME
        return _outcome_of((found.bucket, found.order_id, found.row))

    def stop_outcome(self, coid: str, *, pair: str) -> OrderOutcome:
        """``order_outcome`` for a stop ``place_stop`` rested, found by its ``cl_ord_id``.

        ``place_stop`` sends no ``userref``, so the userref lookup cannot find
        it; this reads the same open and closed lists through their documented
        ``cl_ord_id`` filter (``_lookup_client_order``). The answer is mapped as
        in ``order_outcome``: resting with nothing executed is ``open``, and a
        miss is ``unknown``. Never sends an order.
        """
        del pair  # the cl_ord_id identifies the order
        return _outcome_of(self._lookup_client_order(coid))

    def check_key(self) -> KeyPerms:
        # Strictly validate the key against `GetApiKeyInfo` permissions.
        # See https://docs.kraken.com/api-reference/account-data/get-api-key-info.
        #
        # A key that cannot probe its own permissions (invalid key,
        # permission denied) cannot be verified — refuse. A key whose
        # permission set is missing, malformed, lacks a required
        # permission, or grants withdrawal/address-management rights is
        # also refused. Only a documented trade-only permission set is
        # accepted.
        #
        # Unknown permission strings fail closed so a future Kraken-added
        # token (e.g. `transfer-funds`) cannot silently make a verified
        # key partially-trusted. Each refusal subclass is still
        # `isinstance(WithdrawCapableError)` so the engine never weakens.
        #
        # `CLOSED_TRADES_PERMISSION` is checked last, so a key refused for
        # anything else is refused exactly as it was before that permission
        # was required.
        try:
            data = self._private(GET_API_KEY_INFO, {})
        except _PermissionDenied:
            raise KeyUnverifiableError("kraken GetApiKeyInfo denied; key cannot be verified as trade-only") from None
        result = _result(data)
        if not isinstance(result, dict):
            raise KeyMalformedError("kraken GetApiKeyInfo shape unknown; refused")
        permissions = result.get("permissions")
        if not isinstance(permissions, list) or not all(isinstance(p, str) for p in permissions):
            raise KeyMalformedError("kraken GetApiKeyInfo permissions missing or malformed; refused")
        perm_set = set(permissions)
        forbidden = FORBIDDEN_PERMISSIONS & perm_set
        if forbidden:
            raise WithdrawCapableError(f"kraken key grants forbidden permissions: {sorted(forbidden)}; refused")
        missing = TRADE_PERMISSIONS - perm_set
        if missing:
            raise _missing_permissions(missing)
        unknown = sorted(perm_set - ALL_KNOWN_PERMISSIONS)
        if unknown:
            raise KrakenKeyUnknownPermissionError(f"kraken key grants unrecognized permissions: {unknown}; refused")
        missing = REQUIRED_PERMISSIONS - perm_set
        if missing:
            raise _missing_permissions(missing)
        return KeyPerms(can_trade=True, can_withdraw=False)

    # ---- internals ------------------------------------------------------

    def _place(
        self,
        endpoint: str,
        form: dict[str, str],
        *,
        coid: str,
        side: str,
        qty: Decimal,
        stop: Decimal | None,
    ) -> OrderRef:
        payload = self._private(endpoint, form, order_send=True)
        order_id = ""
        if isinstance(payload, dict):
            result = payload.get("result")
            if isinstance(result, dict):
                txid = result.get("txid")
                if isinstance(txid, list) and txid:
                    order_id = str(txid[0])
                elif txid:
                    order_id = str(txid)
        pair = ""
        if isinstance(payload, dict) and isinstance(payload.get("result"), dict):
            pair = str(payload["result"].get("descr", {}).get("pair", ""))
        if not pair:
            pair = str(form.get("pair", ""))
        return OrderRef(
            id=order_id,
            coid=coid,
            pair=pair,
            side=side,
            qty=qty,
            filled_qty=Decimal(0),
            stop_price=stop,
        )

    def _existing(self, coid: str) -> OrderRef | None:
        # The order ``_lookup`` selects suppresses a resend. Its executed
        # volume, not its requested one, is what the caller may credit, and
        # nothing when ``_lookup`` selects it without a fill. A refusal of
        # ``_lookup`` raises: read as no order, it would send the coid again.
        found = self._lookup(coid)
        if found is None:
            return None
        order = _open_order(found.order_id, found.row)
        if order is None:  # ``_lookup`` selects only rows ``_open_order`` reads
            raise _Unproven(_UNREAD)
        return OrderRef(
            id=order.id,
            coid=coid,
            pair=order.pair,
            side=order.side,
            qty=order.qty,
            filled_qty=(_executed_qty(found.row) or Decimal(0)) if found.credit else Decimal(0),
            stop_price=order.stop_price,
        )

    def _lookup(self, coid: str) -> _Listed | None:
        """Select ``coid``'s order from Kraken's open, then closed, orders, or None when it lists none.

        The one selection behind both the resend guard (``_existing``) and
        the settlement (``order_outcome``), over the same reads: Get Open
        Orders and then Get Closed Orders, page by page within
        ``_userref_books``'s bound, both by the coid's ``userref``. Each reply
        is read by ``_match_userref``.

        * The order whose ``cl_ord_id`` is the coid always wins, wherever it
          is listed and whatever other order is listed before it: the reads
          stop at it. Listed closed after a copy of the same order on the
          book, it is read from both copies, as any order is (``_merged``).
        * Otherwise, once every page is read, the orders on the userref
          without a client ID decide (``_UserrefScan.pick``), each read from
          all its copies: an order listed on the book and again among the
          closed orders, as one that closes between the two reads is, counts
          once, by its closed copy, and only when the two copies agree. One
          such order, with the conditional closes it created, is the coid's;
          so is the parent that an open conditional close that executed
          nothing names, beside other such orders, when no other is so named;
          and such a close alone stands in for its parent, without its fill.
        * Two or more such orders, none of them proven the coid's, refuse with
          ``_Unproven``, and so does an order whose two copies disagree or
          cannot be compared: the send sends nothing and the settlement is
          unknown, so the intent stays unresolved and holds entries.
        * Lists read only in part refuse too, unless the coid's own ID is
          listed: a reply without its list, a contradictory or non-integer
          ``count``, pages that overlap or run past the bound, or a row whose
          trigger price is not a finite number. A row it cannot otherwise
          read (not an object, no readable ``vol``, a ``userref`` that is not
          a whole number within 32 bits, or a client ID or ``refid`` that is
          not text) may be the coid's own order or another without a client
          ID: beside one, the order selected still stops a resend but supplies
          no fill, and with no order on the userref without a client ID
          listed, this refuses.
        """
        userref = coid_userref(coid)
        scan = _UserrefScan(userref)
        for bucket, payload in self._userref_books(userref):
            found = _match_userref(payload, bucket, coid, scan)
            if found is not None:
                return found
        return scan.pick()

    def _userref_books(self, userref: int) -> Iterator[tuple[str, dict]]:
        """Yield Get Open Orders and each page of Get Closed Orders by ``userref``, for ``_lookup``.

        Each reply is yielded before it is checked, so the coid's own ID on it
        ends the reads. Get Closed Orders lists at most 50 orders a page, read
        by ``ofs`` up to five pages (offsets 0 to 200). A short page ends the
        history when its ``count``, if given, matches every order read. A
        reply without its list, a page of more than 50 orders or one that
        repeats an order an earlier closed page listed, a ``count`` that is
        not an integer, is fewer than the orders read or changes, a short page
        short of the ``count``, and a fifth full page raise ``_Unproven``: a
        full page alone never proves the history ends, and the history is not
        read past the bound. An order listed on the book and again among the
        closed orders is no such repeat: ``_UserrefScan.pick`` reconciles its
        two copies.
        """
        query = {"userref": str(userref)}
        yield "open", self._private("OpenOrders", query)

        page_size = 50
        max_pages = 5
        seen: set[str] = set()
        expected = None
        for page in range(max_pages):
            form = {**query, "ofs": str(page * page_size)} if page else query
            payload = self._private("ClosedOrders", form)
            yield "closed", payload
            result = _result(payload)
            rows = result.get("closed")
            if not isinstance(rows, dict) or len(rows) > page_size or seen.intersection(rows):
                break
            seen.update(rows)
            if "count" in result:
                count = result["count"]
                if type(count) is not int or count < len(seen) or (expected is not None and count != expected):
                    break
                expected = count
            if len(rows) < page_size:
                if expected is None or len(seen) == expected:
                    return
                break
        raise _Unproven(_UNREAD)

    def _lookup_client_order(self, coid: str) -> tuple[str, str, dict] | None:
        """Find the order whose own ``cl_ord_id`` is ``coid`` in the open, then closed, orders.

        Queries by the ``cl_ord_id`` filter of Get Open Orders
        (https://docs.kraken.com/api-reference/account-data/get-open-orders) and
        Get Closed Orders
        (https://docs.kraken.com/api-reference/account-data/get-closed-orders).
        Only a row that carries ``coid`` as its ``cl_ord_id`` counts. Returns
        ``(bucket, order_id, row)``.
        """
        for endpoint, bucket in (("OpenOrders", "open"), ("ClosedOrders", "closed")):
            book = _result(self._private(endpoint, {"cl_ord_id": coid})).get(bucket)
            if not isinstance(book, dict):
                continue
            for order_id, raw in book.items():
                if isinstance(raw, dict) and str(raw.get("cl_ord_id") or "") == coid:
                    return bucket, str(order_id), raw
        return None

    def _link_fills(self, fills: list[Fill]) -> list[Fill]:
        """Name the client order behind each buy and sell fill, from documented fields only.

        A TradesHistory trade names the order that executed it, ``ordertxid``
        (https://docs.kraken.com/api-reference/account-data/get-trades-history).
        Query Orders Info shows that order's ``cl_ord_id`` and its ``refid``,
        the "referral order transaction ID that created this order"
        (https://docs.kraken.com/api-reference/account-data/query-orders-info).

        A buy is named by its own order's ``cl_ord_id``: an entry carries the
        entry coid, so the entry's fills name it and the daily-loss gate
        prices the entry from them. A buy whose order carries no ``cl_ord_id``
        (a person's own buy), or that Query Orders does not show, names no
        order; ``order_unknown`` stays False, because a buy is never a
        protective stop.

        A sell: an entry's protective stop is its conditional close
        (``close[ordertype]=stop-loss``, triggered by execution of the primary
        order: https://docs.kraken.com/api-reference/trading/add-order). It
        has no ``cl_ord_id`` of its own, so ``refid`` leads to the entry, whose
        ``cl_ord_id`` is the entry coid: that is the fill's ``order_coid``.

        * An order that carries a ``cl_ord_id`` is named by it.
        * A sell that is not a stop order (market, limit, ...) and carries no
          ``cl_ord_id`` is no protective stop: krellbot's Kraken stops are
          only ever stop-loss orders. Its ``order_coid`` stays None.
        * Otherwise ``refid`` is followed, at most ``MAX_REFERRAL_HOPS``
          orders, to the first order with a ``cl_ord_id``.
        * Anything else is ``order_unknown``: an order Query Orders does not
          show, a chain that ends without a ``cl_ord_id``, or a stop order
          with neither field. ``raise_stop`` amends a stop in place (Amend
          Order keeps its identifiers), so a raised stop is still linked. A
          stop an older build raised through Edit Order was replaced by a new
          order with neither field
          (https://docs.kraken.com/api-reference/trading/edit-order); such a
          fill is not guessed at.

        Buys' and sells' own orders are read together, at most
        ``QUERY_ORDERS_MAX_TXIDS`` per call; only sells follow ``refid``. Each
        order is read once per adapter instance. A rejected read raises, as
        any other snapshot read does, and nothing is inferred from it.
        """
        sells = {f.coid for f in fills if f.side == "sell" and f.coid}
        buys = {f.coid for f in fills if f.side == "buy" and f.coid}
        if not any(f.side == "sell" for f in fills) and not buys:
            return fills
        self._read_orders(sells | buys, follow=sells)
        linked: list[Fill] = []
        for fill in fills:
            if fill.side == "buy":
                row = self._order_rows.get(fill.coid) if fill.coid else None
                client = _text(row.get("cl_ord_id")) if row is not None else None
                linked.append(replace(fill, order_coid=client) if client is not None else fill)
                continue
            if fill.side != "sell":
                linked.append(fill)
                continue
            order_coid, unknown = self._order_origin(fill.coid) if fill.coid else (None, True)
            linked.append(replace(fill, order_coid=order_coid, order_unknown=unknown))
        return linked

    def _read_orders(self, txids: set[str], *, follow: set[str]) -> None:
        """Read Query Orders Info for ``txids`` and, hop by hop, the orders that created ``follow``."""
        pending = sorted(txid for txid in txids if txid not in self._order_rows)
        chained = set(follow)
        for _hop in range(MAX_REFERRAL_HOPS + 1):  # the fills' own orders, then the sells' creators
            for start in range(0, len(pending), QUERY_ORDERS_MAX_TXIDS):
                chunk = pending[start : start + QUERY_ORDERS_MAX_TXIDS]
                rows = _result(self._private(QUERY_ORDERS, {"txid": ",".join(chunk)}))
                for txid in chunk:
                    row = rows.get(txid)
                    self._order_rows[txid] = row if isinstance(row, dict) else None
            referrers = {_referrer(self._order_rows.get(txid)) for txid in chained}
            chained = {ref for ref in referrers if ref}
            pending = sorted(ref for ref in chained if ref not in self._order_rows)
            if not chained:
                return

    def _order_origin(self, txid: str) -> tuple[str | None, bool]:
        """``(order_coid, order_unknown)`` for the sell order ``txid``; see ``_link_fills``."""
        row = self._order_rows.get(txid)
        for hop in range(MAX_REFERRAL_HOPS + 1):
            if row is None:
                return None, True
            client = _text(row.get("cl_ord_id"))
            if client is not None:
                return client, False
            if hop == 0 and _known_non_stop(row):
                return None, False
            referrer = _referrer(row)
            if referrer is None:
                return None, True
            row = self._order_rows.get(referrer)
        return None, True

    def _last_price(self, pair: str) -> Decimal:
        payload = self._public("Ticker", {"pair": pair})
        result = _result(payload)
        row = result.get(pair)
        if not isinstance(row, dict):
            # Ticker, like AssetPairs, keys its answer by the asset-pair key.
            row = result.get(self._asset_pair(pair)[0])
        if not isinstance(row, dict):
            raise TypeError("kraken Ticker did not return the pair")
        last = row.get("c")
        if not isinstance(last, list) or not last:
            raise RuntimeError("kraken Ticker last price missing")
        return Decimal(str(last[0]))

    def same_pair(self, a: str, b: str) -> bool | None:
        """Whether Kraken names one pair by both ``a`` and ``b``; ``None`` when it cannot tell.

        Kraken's TradesHistory names a trade's pair by its asset-pair key
        (``XXBTZUSD``), while an arm may use the name it was asked for
        (``XBTUSD``). Both resolve through Get Tradable Asset Pairs
        (https://docs.kraken.com/api-reference/market-data/get-tradable-asset-pairs)
        to one entry. ``True`` when they resolve to the same entry; ``False``
        when they resolve to different entries, or when Kraken answers that it
        lists no pair by one of the names (a name it does not list matches only
        itself). ``None`` when a read fails or its answer resolves neither way:
        unknown is never reported as a different pair. Public reads only;
        never raises for a read that fails.
        """
        if a == b:
            return True
        if not a or not b:
            return False
        keys: list[str | None] = []
        for name in (a, b):
            try:
                keys.append(self._asset_pair(name)[0])
            except _PairNotListed:
                return False
            except (OSError, RuntimeError, TypeError, ValueError, KeyError):
                keys.append(None)
        if keys[0] is None or keys[1] is None:
            return None
        return keys[0] == keys[1]

    def _asset_pair(self, pair: str, *, fresh: bool = False) -> tuple[str, dict]:
        """``(asset-pair key, row)`` of the AssetPairs entry Kraken lists for ``pair``.

        Kraken keys AssetPairs (and Ticker) by the asset-pair key, so asking
        for ``XBTUSD`` returns the ``XXBTZUSD`` entry, whose ``altname`` is
        ``XBTUSD`` and ``wsname`` is ``XBT/USD``. The entry counts when ``pair``
        is its key, its ``altname`` or its ``wsname``, and nothing else is
        guessed. The entry is remembered under all three names, so comparing
        names reads it once per adapter; ``fresh`` reads it again (order
        rules always come from a new read). ``_PairNotListed`` when Kraken
        answers that it lists no such pair; ``TypeError`` when the answer
        names no entry for ``pair`` otherwise.
        """
        cached = None if fresh else self._pairs.get(pair)
        if cached is not None:
            return cached
        if not fresh and pair in self._unlisted:
            raise _PairNotListed("kraken AssetPairs does not list the pair")
        payload = self._public("AssetPairs", {"pair": pair})
        result = _result(payload)
        found: tuple[str, dict] | None = None
        row = result.get(pair)
        if isinstance(row, dict):
            found = (pair, row)
        else:
            named = [
                (str(key), raw)
                for key, raw in result.items()
                if isinstance(raw, dict) and pair in (raw.get("altname"), raw.get("wsname"))
            ]
            if len(named) == 1:
                found = named[0]
        if found is None:
            errors = payload.get("error") if isinstance(payload, dict) else None
            if not result and isinstance(errors, list) and any(UNKNOWN_PAIR_ERROR in str(e) for e in errors):
                self._unlisted.add(pair)
                raise _PairNotListed("kraken AssetPairs does not list the pair")
            raise TypeError("kraken AssetPairs did not return the pair")
        self._unlisted.discard(pair)
        for name in (pair, found[0], found[1].get("altname"), found[1].get("wsname")):
            if isinstance(name, str) and name:
                self._pairs[name] = found
        return found

    def _public(self, endpoint: str, query: dict[str, str]) -> Any:
        url = f"{BASE_URL}{PUBLIC_PATH}/{endpoint}?{urllib.parse.urlencode(query)}"
        return self._transport.get(url, {})

    def _private(self, endpoint: str, form: dict[str, str], *, order_send: bool = False) -> Any:
        """POST one private call; ``order_send`` marks the call that places an order.

        Only an order send turns a documented refusal into ``VenueRejectedError``.
        """
        for _attempt in range(3):
            payload = self._send_once(endpoint, form)
            err = payload.get("error") if isinstance(payload, dict) else None
            if isinstance(err, list) and err:
                if any(RATE_LIMIT_MARKER in str(item) for item in err):
                    self._note_rate_limit()
                    continue
                if any("Permission" in str(item) or "Invalid key" in str(item) for item in err):
                    raise _PermissionDenied("kraken permission denied")
                code = _documented_refusal(err) if order_send else None
                if code is not None:
                    raise VenueRejectedError("kraken", code)
                raise RuntimeError(f"kraken {endpoint} rejected the request")
            self._rate_failures = 0
            return payload
        self._journal_rate_limit()
        raise RateLimitStop("kraken rate limit: stopped after 3 failures")

    def _send_once(self, endpoint: str, form: dict[str, str]) -> Any:
        # Wait for the slot before drawing the nonce, so a nonce never sits
        # through the wait while another process on this home sends a higher
        # one. One POST per call: throttling never resends.
        self._wait_for_private_slot()
        nonce_str = str(self._nonce.next(int(self._now_us())))
        body = dict(form)
        body["nonce"] = nonce_str
        path = f"{PRIVATE_PATH}/{endpoint}"
        postdata = urllib.parse.urlencode(body)
        signature = sign(self._secret, path, nonce_str, postdata)
        headers = {"API-Key": self._api_key, "API-Sign": signature}
        return self._transport.post(f"{BASE_URL}{path}", body, headers)

    def _wait_for_private_slot(self) -> None:
        # Space private calls `min_interval_ms` real milliseconds apart. The
        # clock is in microseconds, so the interval is converted to it before
        # comparing, and `sleep` takes seconds. A wall clock that steps back
        # waits one interval, never longer.
        interval_us = self._min_interval_ms * US_PER_MS
        now_us = int(self._now_us())
        if self._last_call_us is not None:
            wait_us = min(interval_us - (now_us - self._last_call_us), interval_us)
            if wait_us > 0:
                self._sleep(wait_us / US_PER_S)
                now_us = int(self._now_us())
        self._last_call_us = now_us

    def _note_rate_limit(self) -> None:
        self._rate_failures += 1
        if self._rate_failures >= 3:
            self._journal_rate_limit()
            raise RateLimitStop("kraken rate limit: stopped after 3 failures")
        self._sleep(300.0 if self._rate_failures == 1 else 600.0)

    def _journal_rate_limit(self) -> None:
        journal.append(
            {
                "ts": int(self._now_us()) // US_PER_S,
                "kind": "rate_limit",
                "venue": "kraken",
                "pack": "",
                "bar_ts": 0,
                "detail": "rate limit",
            }
        )


class _PermissionDenied(RuntimeError):
    """Internal marker: the venue rejected a private call as not authorized."""


def _missing_permissions(missing: Collection[str]) -> KeyTradeOffError:
    """The ``check_key`` refusal that names the required permissions ``missing``, sorted."""
    return KeyTradeOffError(f"kraken key missing required trade permissions: {sorted(missing)}; refused")


def _result(payload: Any) -> dict:
    if not isinstance(payload, dict):
        return {}
    result = payload.get("result")
    return result if isinstance(result, dict) else {}


def _required_decimal(row: dict, key: str) -> Decimal:
    if key not in row:
        raise RuntimeError("kraken pair rules missing a required field")
    return Decimal(str(row[key]))


def _optional_decimal(raw: Any) -> Decimal | None:
    if raw in (None, ""):
        return None
    try:
        return Decimal(str(raw))
    except (ValueError, ArithmeticError, TypeError):
        return None


def _reject_size(qty: Decimal, rules: PairRules, price: Decimal | None) -> None:
    if qty < rules.ordermin:
        raise ValueError("qty below ordermin")
    if price is not None and qty * price < rules.costmin:
        raise ValueError("notional below costmin")


def _finite_decimal(raw: Any) -> Decimal | None:
    """``raw`` as a finite Decimal, or None when it cannot be read as one."""
    value = _optional_decimal(raw)
    return value if value is not None and value.is_finite() else None


def _epoch_ms(raw: Any) -> int | None:
    """``raw``, a time in seconds, in whole milliseconds, or None when it is no finite number that fits."""
    stamp = _finite_decimal(raw)
    if stamp is None:
        return None
    try:
        return int(stamp * 1000)
    except ArithmeticError:  # 1E+999999 is finite, but has no milliseconds in Decimal's range
        return None


def _parse_balances(payload: Any) -> list[Balance]:
    """Each Balance asset as a ``Balance``, or ``RuntimeError`` when the reply is not a readable balance list.

    The Balance ``result`` object is the list: a reply without one is an
    unreadable snapshot, never an account that holds nothing, and so is an
    amount that is not a finite number, since leaving it out would read the
    asset as zero. An empty ``result`` is an account with no balances.
    """
    result = payload.get("result") if isinstance(payload, dict) else None
    if not isinstance(result, dict):
        raise RuntimeError("kraken did not return a readable balance list")  # noqa: TRY004 - a refusal the run maps
    out: list[Balance] = []
    for asset, raw in result.items():
        free = _finite_decimal(raw)
        if free is None:
            raise RuntimeError("kraken listed a balance it cannot read")
        out.append(Balance(asset=str(asset), free=free))
    return out


def _parse_open_orders(payload: Any) -> list[OpenOrder]:
    """Each OpenOrders row as an ``OpenOrder``, or ``RuntimeError`` when the reply is not a readable list.

    A reply without an ``open`` object is an unreadable snapshot, never an
    empty book, and so is a row that is not an object, has no finite
    ``vol`` or gives a trigger price that is not a finite number
    (``_trigger_price``): leaving it out could hide the arm's own stop.
    """
    book = _result(payload).get("open")
    if not isinstance(book, dict):
        raise RuntimeError("kraken did not return a readable open-order list")  # noqa: TRY004 - a refusal the run maps
    out: list[OpenOrder] = []
    for order_id, raw in book.items():
        order = _open_order(str(order_id), raw)
        if order is None or not order.qty.is_finite():
            raise RuntimeError("kraken listed an open order it cannot read")
        out.append(order)
    return out


def _open_order(order_id: str, raw: Any) -> OpenOrder | None:
    """``raw``, an order row Get Open Orders or Get Closed Orders lists, as an ``OpenOrder``.

    None when the row is not an object or has no readable ``vol``. A row
    whose trigger price is not a finite number raises ``RuntimeError``
    (``_trigger_price``).
    """
    if not isinstance(raw, dict):
        return None
    descr_raw = raw.get("descr")
    descr = descr_raw if isinstance(descr_raw, dict) else {}
    qty = _optional_decimal(raw.get("vol"))
    if qty is None:
        return None
    stop = _trigger_price(raw, descr)
    return OpenOrder(
        id=order_id,
        coid=str(raw.get("cl_ord_id") or ""),
        pair=str(descr.get("pair", "")),
        side=str(descr.get("type", "")),
        qty=qty,
        stop_price=stop,
        filled_qty=_executed_volume(raw),
    )


def _trigger_price(raw: dict, descr: dict) -> Decimal | None:
    """The order's trigger price, or None when it has none; ``RuntimeError`` when it is not a finite number.

    ``stopprice`` is the trigger. Absent, or not above zero, it says the
    order has none of its own: a stop order then gives its trigger as
    ``descr.price``, and any other order has none. A ``stopprice``, or a
    ``descr.price`` read in its place, that is not a finite number is
    refused before it is compared: kept, it is no price a stop triggers at,
    and read as no trigger, it could hide a stop.
    """
    stop = _optional_decimal(raw.get("stopprice"))
    if stop is not None and not stop.is_finite():
        raise RuntimeError("kraken listed an open order it cannot read")
    if stop is not None and stop > 0:
        return stop
    if "stop" not in str(descr.get("ordertype", "")):
        return None
    price = _optional_decimal(descr.get("price"))
    if price is not None and not price.is_finite():
        raise RuntimeError("kraken listed an open order it cannot read")
    return price


def _executed_volume(raw: dict) -> Decimal | None:
    """The order's executed volume (``vol_exec``), or None when it cannot be read."""
    qty = _optional_decimal(raw.get("vol_exec"))
    if qty is None or not qty.is_finite() or qty < 0:
        return None
    return qty


# ``_lookup``'s refusals. The first is the one every reply read only in part
# has always raised; the second refuses orders it can read, none of which is
# proven the coid's; the third, an order listed on the book and again among
# the closed orders whose two copies disagree; the fourth, such an order one
# of whose copies it cannot read, so the two cannot be compared (``_merged``).
_UNREAD = "kraken listed an open order it cannot read"
_UNTOLD = "kraken cannot tell which listed order is the coid's"
_TORN = "kraken listed one order twice, and the two copies disagree"
_UNREAD_COPY = "kraken listed one order twice, and cannot read one copy"


class _Unproven(RuntimeError):
    """The orders Kraken lists under a coid's ``userref`` neither prove which is the coid's nor that none is.

    ``_lookup`` raises it, so a send sends nothing, and ``order_outcome``
    reports it as unknown, so the intent stays unresolved and holds entries.
    """


class _Listed(NamedTuple):
    """An order Kraken lists under a coid's ``userref``: its list (``open`` or ``closed``), txid and row.

    ``credit`` is False when the order shows the coid was sent but not what
    executed of it: an open conditional close that executed nothing, selected
    in place of its parent, and a parent selected beside a row
    ``_match_userref`` cannot read (``_UserrefScan.pick``).
    """

    bucket: str
    order_id: str
    row: dict
    credit: bool = True


@dataclass
class _UserrefScan:
    """What the replies ``_match_userref`` reads list under a coid's ``userref``, besides the coid's own ID."""

    userref: int  # the coid's
    missing: bool = False  # a reply came without its list
    unpriced: bool = False  # a row whose trigger price is not a finite number
    # Each listing of each order, by txid, in the order read; None where ``_match_userref`` cannot read it.
    copies: dict[str, list[_Listed | None]] = field(default_factory=dict)

    def pick(self) -> _Listed | None:
        """The order these replies prove the coid's, None when they list none, else ``_Unproven``.

        For when no reply listed the coid's own ID, so only once every page is
        read. Each order is first read from all its copies (``_merged``): an
        order listed on the book and again among the closed orders, as one
        that closes between the two reads is, counts once, by its closed copy,
        when the two copies agree, and reads two ways when they disagree. An
        order with a copy ``_match_userref`` cannot read counts as a row it
        cannot read.

        An order on the userref without a client ID is then a parent, unless
        it names the order that created it (``refid``): then it is a child,
        such as a conditional close, of the parent it names, and the two are
        one family. A child of an order with another client ID is of no
        family. With one family, it is the coid's; with several, the coid's is
        the family that an open child that executed nothing names, when no
        other family is so named. That family's parent, when listed, is
        selected with its fill, unless a row ``_match_userref`` cannot read is
        listed too: that row may be the coid's own order or of another family,
        so the parent is selected without a fill. A child never supplies a
        fill: with its parent not listed, an open child that executed nothing
        is selected in its place, without a fill, but only when its family is
        the only one.

        Anything else refuses. With the message that a listed order cannot be
        read: a reply without its list or a row whose trigger price is not a
        finite number, whatever the others list, and no family at all beside
        rows ``_match_userref`` cannot read or orders with another client ID.
        With the message that one order's two copies disagree, or that one
        copy cannot be read (``_merged``): any order whose copies disagree, or
        one of which shows an executed volume it cannot read, on whatever
        userref, wherever it is listed and whatever else is. With the
        message that the coid's order cannot be told: several families, none
        or more than one of them so named; the one so named, its parent not
        listed; a lone family whose parent is not listed and none of whose
        children rests unexecuted.
        """
        if self.missing or self.unpriced:
            # The list not shown, or the row not read, may hold the coid's own order.
            raise _Unproven(_UNREAD)
        unread = False
        orders: dict[str, _Listed] = {}
        for txid, copies in self.copies.items():
            if any(listed is None for listed in copies):
                unread = True  # what this order shows cannot be read: it may be the coid's own
                continue
            order = _merged(copies)  # on whatever userref it shows: Kraken listed it under the coid's
            if _userref_of(order.row) == self.userref:
                orders[txid] = order
        conflicting = {txid for txid, order in orders.items() if _client_of(order.row)}  # a userref collision
        parents: dict[str, _Listed] = {}  # no client ID and no ``refid``, by txid
        named: dict[str, list[_Listed]] = {}  # the children that name each parent
        for txid, order in orders.items():
            refid = _refid_of(order.row)
            if txid in conflicting:
                continue
            if not refid:
                parents[txid] = order
            elif refid not in conflicting:
                named.setdefault(refid, []).append(order)
        families = set(parents) | set(named)
        if not families:
            if unread or conflicting:
                raise _Unproven(_UNREAD)
            return None
        guards: dict[str, _Listed] = {}  # each family named by an open close that executed nothing, and that close
        for parent, children in named.items():
            guard = next((child for child in children if _resting_unexecuted(child)), None)
            if guard is not None:
                guards[parent] = guard
        if len(families) == 1:
            [family] = families
        elif len(guards) == 1:
            [family] = guards
        else:
            raise _Unproven(_UNTOLD)
        if family in parents:
            # A row it cannot read may be the coid's own order, or of another
            # family: beside one, the parent still stops a resend, but its fill
            # is not proven the coid's.
            return parents[family]._replace(credit=not unread)
        if len(families) == 1 and family in guards:
            return guards[family]._replace(credit=False)
        raise _Unproven(_UNTOLD)


def _merged(copies: list[_Listed | None]) -> _Listed:
    """The order ``copies`` list, in the order read, by its latest copy; ``_Unproven`` unless every copy agrees.

    Get Open Orders is read before Get Closed Orders, so an order that
    closes between the two reads is listed on the book and again closed,
    under one txid: the closed copy is the later. Two copies agree when they
    show the same client ID, ``refid`` and ``userref``, and the later shows
    no less executed than the earlier. Copies that disagree leave the order
    reading two ways, and refuse with the message that they disagree. A copy
    ``_match_userref`` cannot read (None), or one whose executed volume
    cannot be read, leaves the two beyond comparing, and refuses with the
    message that a copy cannot be read. Either way, no copy may supply a
    fill, stand in for the order or name a family.
    """
    readable = [listed for listed in copies if listed is not None]
    if len(readable) < len(copies):
        raise _Unproven(_UNREAD_COPY)
    for earlier, later in pairwise(readable):
        if _identity(earlier.row) != _identity(later.row):
            raise _Unproven(_TORN)
        before, after = _executed_qty(earlier.row), _executed_qty(later.row)
        if before is None or after is None:
            raise _Unproven(_UNREAD_COPY)
        if after < before:
            raise _Unproven(_TORN)
    return readable[-1]


def _identity(raw: dict) -> tuple[str | None, str | None, int | None]:
    """What every copy of one order shows alike: its client ID, ``refid`` and ``userref``; None where unreadable."""
    return _client_of(raw), _refid_of(raw), _userref_of(raw)


def _client_of(raw: dict) -> str | None:
    """The order's client ID (``cl_ord_id``): "" when it has none, and None when it is not text (``_id_of``)."""
    return _id_of(raw, "cl_ord_id")


def _refid_of(raw: dict) -> str | None:
    """The order that created this one (``refid``), as a conditional close names its entry; see ``_id_of``."""
    return _id_of(raw, "refid")


def _id_of(raw: dict, key: str) -> str | None:
    """``raw[key]``, an order's ID that Kraken lists as text: "" when missing or null, and None when not text.

    Empty text, too, reads as no ID. Anything else that is not text (a
    boolean, a number, a list or an object) is no ID Kraken sends: read as
    missing, as Python reads false, 0, 0.0, [] and {}, it would make someone's
    order one without a client ID, or a conditional close one that names no
    order, and its fill the coid's; read as the text Python makes of it, it
    would make up an ID.
    """
    value = raw.get(key)
    if value is None:
        return ""
    return value if isinstance(value, str) else None


# Kraken's ``userref`` is a signed 32-bit integer.
_USERREFS = range(-(2**31), 2**31)


def _userref_of(raw: dict) -> int | None:
    """The order's ``userref``: 0 when it shows none, and None when the one it shows is no 32-bit whole number.

    Kraken shows the userref an order was sent with as a signed 32-bit
    integer, and text of its decimal digits reads as the same number.
    Anything else (other text, a float even when whole, a boolean, an object
    or a list, or a whole number outside 32 bits) is no userref Kraken sends:
    read as one, ``int`` would truncate a fraction to some userref and drop
    the rest to 0, and a number past 32 bits would pass as another order's,
    so the order would pass as on a userref it never showed. Text is read
    only up to the ten digits such a number has, so the answer never turns on
    how many digits ``int`` reads from text on the interpreter at hand.
    """
    value = raw.get("userref")
    if value is None:
        return 0
    if isinstance(value, str):
        digits = value.removeprefix("-")
        if not (digits.isascii() and digits.isdigit() and len(digits) <= 10):
            return None
        value = int(value)
    elif type(value) is not int:
        return None
    return value if value in _USERREFS else None


def _resting_unexecuted(listed: _Listed) -> bool:
    """True for an order still on the book whose executed volume reads as zero."""
    return listed.bucket == "open" and _executed_qty(listed.row) == 0


def _match_userref(payload: Any, bucket: str, coid: str, scan: _UserrefScan) -> _Listed | None:
    """The order ``payload``, the ``bucket`` list of a reply by the coid's ``userref``, lists under ``coid``'s ID.

    The row whose ``cl_ord_id`` is ``coid`` is returned at once, wherever it
    comes in the reply and whatever other order comes before it, and
    ``_lookup`` reads no further. It is read with any copy of the same order
    noted before it (``_merged``): one that shows another client ID, or none,
    or that it cannot read, refuses with ``_Unproven``. Every other row is
    noted in ``scan``, by txid, for ``_UserrefScan.pick``, which reads each
    order from all its copies once every page is read: an order listed on the
    book and again among the closed orders is noted twice. Otherwise None.

    A row it cannot read is noted as such, whatever else it shows, even the
    coid's own ID: one ``_open_order`` cannot read (not an object, or no
    readable ``vol``), one whose ``userref`` is not a whole number within 32
    bits (``_userref_of``), which shows neither that the order is on the
    coid's userref nor that it is not, and one whose client ID or ``refid``
    is not text (``_id_of``), which shows neither which order it is nor that
    it is no other's. So is a row whose trigger price is not a finite number,
    and the scan is noted as unpriced: passed over, it could be the coid's own
    order, so only the coid's own ID, listed on a row it reads and not on a
    later copy of the same order, outweighs it. A reply without the
    ``bucket`` object is noted as missing. Past any of these, the reply is
    read on for the coid's own ID.
    """
    book = _result(payload).get(bucket)
    if not isinstance(book, dict):
        scan.missing = True
        return None
    for txid, raw in book.items():
        order_id = str(txid)
        try:
            readable = _open_order(order_id, raw) is not None and None not in _identity(raw)
        except RuntimeError:  # its trigger price is not a finite number
            scan.unpriced = True
            scan.copies.setdefault(order_id, []).append(None)  # a copy of its order that cannot be read
            continue
        listed = _Listed(bucket, order_id, raw) if readable else None
        if listed is not None and _client_of(raw) == coid:
            return _merged([*scan.copies.get(order_id, []), listed])
        scan.copies.setdefault(order_id, []).append(listed)
    return None


def _text(raw: Any) -> str | None:
    return raw if isinstance(raw, str) and raw.strip() else None


def _referrer(row: dict | None) -> str | None:
    """The ``refid`` to follow from an order with no ``cl_ord_id`` of its own."""
    if row is None or _text(row.get("cl_ord_id")) is not None:
        return None
    return _text(row.get("refid"))


def _known_non_stop(row: dict) -> bool:
    """True when the order's documented ``descr.ordertype`` is readable and no stop type."""
    descr = row.get("descr")
    ordertype = _text(descr.get("ordertype")) if isinstance(descr, dict) else None
    return ordertype is not None and "stop" not in ordertype


def _executed_qty(raw: dict) -> Decimal | None:
    """The order's executed volume (``vol_exec``), or None when unreadable."""
    executed = _optional_decimal(raw.get("vol_exec"))
    if executed is None or not executed.is_finite() or executed < 0:
        return None
    return executed


def _outcome_of(found: tuple[str, str, dict] | None) -> OrderOutcome:
    """Map a looked-up ``(bucket, order_id, row)`` to its outcome; see ``KrakenVenue.order_outcome``."""
    if found is None:
        return UNKNOWN_OUTCOME
    bucket, _order_id, raw = found
    executed = _executed_qty(raw)
    if executed is None:
        return UNKNOWN_OUTCOME
    if bucket == "open":
        if executed > 0:
            return OrderOutcome(status="partial", filled_qty=executed, authoritative=True)
        return OrderOutcome(status="open", authoritative=True)
    if executed > 0:
        return OrderOutcome(status="filled", filled_qty=executed, authoritative=True)
    return OrderOutcome(status="absent", authoritative=True)


def _parse_recent_trades(payload: Any) -> list[Fill]:
    """Each TradesHistory trade as a ``Fill``, or ``RuntimeError`` when the reply is not a readable trade list.

    A reply without a ``trades`` object is an unreadable snapshot, never a
    window without trades, and so is a trade that is not an object, lacks a
    finite ``vol`` or ``price``, or lacks a ``time`` that is a finite number
    of seconds with a value in milliseconds (``_epoch_ms``): leaving it out
    could hide a fill of the arm's stop.
    """
    trades = _result(payload).get("trades")
    if not isinstance(trades, dict):
        raise RuntimeError("kraken did not return a readable trade list")  # noqa: TRY004 - a refusal the run maps
    out: list[Fill] = []
    for trade_id, raw in trades.items():
        if not isinstance(raw, dict):
            raise RuntimeError("kraken listed a trade it cannot read")  # noqa: TRY004 - a refusal the run maps
        qty = _finite_decimal(raw.get("vol"))
        price = _finite_decimal(raw.get("price"))
        ts_ms = _epoch_ms(raw.get("time"))
        if qty is None or price is None or ts_ms is None:
            raise RuntimeError("kraken listed a trade it cannot read")
        out.append(
            Fill(
                id=str(trade_id),
                coid=str(raw.get("ordertxid", "")),
                pair=str(raw.get("pair", "")),
                side=str(raw.get("type", "")),
                qty=qty,
                price=price,
                ts_ms=ts_ms,
            )
        )
    return out
