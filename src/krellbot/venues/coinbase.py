"""Coinbase Advanced Trade venue adapter.

Docs:
- https://docs.cdp.coinbase.com/api-reference/advanced-trade-api/rest-api/orders/create-order
- https://docs.cdp.coinbase.com/api-reference/advanced-trade-api/rest-api/key-permissions/get-api-key-permissions
- https://docs.cdp.coinbase.com/get-started/authentication/jwt-authentication

Auth: per-request JWT. The key type determines the algorithm. A PEM that
parses as an EC private key is ES256. A base64 secret that decodes to 64 bytes
is Ed25519 (`EdDSA`), where the seed is the first 32 bytes. Anything else
raises TypeError; the message never contains the secret.

Duplicate `client_order_id`: a repeat is not resent. The venue keeps a cache
of recent order refs so a second `place_entry_with_stop` for the same `coid`
returns the cached ref and emits zero POSTs.
"""

from __future__ import annotations

import base64
import json
import urllib.parse
from collections.abc import Callable, Collection
from dataclasses import replace
from decimal import ROUND_DOWN, Decimal
from typing import Any, Protocol

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519

from krellbot import release_policy, sanitize
from krellbot.venues.base import (
    UNKNOWN_OUTCOME,
    Balance,
    Fill,
    KeyPerms,
    OpenOrder,
    OrderOutcome,
    OrderRef,
    PairRules,
    ProtectiveStopRejectedError,
    Truth,
    UnreadOrder,
    VenueRejectedError,
    WithdrawCapableError,
)

API_HOST = "api.coinbase.com"
BASE_URL = f"https://{API_HOST}"
DEFAULT_LOT_DECIMALS = 8
DEFAULT_PRICE_DECIMALS = 5
STOP_BUFFER = Decimal("0.005")  # limit = stop * (1 - 0.5%)
# A protective stop's client_order_id is its entry's coid plus this suffix.
STOP_COID_SUFFIX = "_stop"
# Order-history pages read for one lookup: a bound, never full pagination.
ORDER_HISTORY_PAGES = 5
# Documented order statuses. A working order can still execute; a final one
# cannot. Any other status (UNKNOWN_ORDER_STATUS, a new one) proves nothing.
_WORKING_ORDER_STATUSES = frozenset({"PENDING", "QUEUED", "OPEN", "CANCEL_QUEUED"})
_FINAL_ORDER_STATUSES = frozenset({"FILLED", "CANCELLED", "EXPIRED", "FAILED"})
# The statuses ``snapshot`` and ``own_stops`` ask List Orders for: every
# documented status of an order that is not final, so a stop whose cancel or
# edit is only queued still counts as resting.
_RESTING_ORDER_STATUSES = ("PENDING", "OPEN", "QUEUED", "CANCEL_QUEUED", "EDIT_QUEUED")
# Cancel Orders, for one or more order ids:
# https://docs.cdp.coinbase.com/api-reference/advanced-trade-api/rest-api/orders/cancel-order
CANCEL_ORDERS_PATH = "/api/v3/brokerage/orders/batch_cancel"
# Edit Order, for one order id:
# https://docs.cdp.coinbase.com/api-reference/advanced-trade-api/rest-api/orders/edit-order
EDIT_ORDER_PATH = "/api/v3/brokerage/orders/edit"


class CoinbaseDocumentedOutcome:
    """Closed taxonomy for documented Coinbase Advanced Trade response shapes.

    Fixtures under ``tests/fixtures/venues/coinbase/`` are derived from
    Coinbase's published Advanced Trade REST docs, not recorded from a real
    account. Each fixture maps to exactly one of these outcomes via
    ``classify_documented_response``. The closed set matches the Kraken M1.6
    spine so live-path callers share one typed vocabulary.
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
    """Map a documented Coinbase Advanced Trade body (or timeout) to one outcome.

    ``None`` means the transport got no HTTP body (timeout / no response).
    Create-order failures use ``error_response.error`` / preview failure
    reasons from the published Create Order docs. Cancel uses the Cancel
    Orders ``results`` list. Partial fill and stop-triggered shapes match
    Get Order / List Orders examples with filled size and stop-limit config.
    """
    if payload is None:
        return CoinbaseDocumentedOutcome.NO_RESPONSE
    if not isinstance(payload, dict):
        raise TypeError("coinbase documented response must be a dict or None")

    error_response = payload.get("error_response")
    if isinstance(error_response, dict):
        return _classify_coinbase_error_response(error_response)

    top_error = payload.get("error")
    if isinstance(top_error, str) and top_error:
        return _classify_coinbase_error_token(
            top_error,
            message=str(payload.get("message") or ""),
            details=str(payload.get("error_details") or ""),
        )

    results = payload.get("results")
    if isinstance(results, list) and results:
        for item in results:
            if isinstance(item, dict) and item.get("success") is True and item.get("order_id"):
                return CoinbaseDocumentedOutcome.CANCEL_ACCEPTED
        raise ValueError(f"unrecognized documented coinbase cancel results: {results!r}")

    order = payload.get("order")
    if isinstance(order, dict):
        return _classify_coinbase_order(order)

    if payload.get("success") is True:
        box = payload.get("success_response")
        if isinstance(box, dict) and box.get("order_id"):
            return CoinbaseDocumentedOutcome.ORDER_ACCEPTED

    raise ValueError("unrecognized documented coinbase response shape")


def _classify_coinbase_error_response(error_response: dict) -> str:
    token = str(error_response.get("error") or "")
    message = str(error_response.get("message") or "")
    details = str(error_response.get("error_details") or "")
    preview = str(error_response.get("preview_failure_reason") or "")
    joined = " ".join(part for part in (token, message, details, preview) if part)
    return _classify_coinbase_error_token(joined, message=message, details=details)


def _classify_coinbase_error_token(token: str, *, message: str = "", details: str = "") -> str:
    joined = " ".join(part for part in (token, message, details) if part).upper()
    if "INSUFFICIENT_FUND" in joined or "INSUFFICIENT FUND" in joined:
        return CoinbaseDocumentedOutcome.INSUFFICIENT_FUNDS
    if "TOO_SMALL" in joined or "SIZE_TOO_SMALL" in joined or "ORDER_MINIMUM" in joined or "BELOW MINIMUM" in joined:
        return CoinbaseDocumentedOutcome.ORDER_MINIMUM_NOT_MET
    if "RATE_LIMIT" in joined or "TOO_MANY_REQUESTS" in joined:
        return CoinbaseDocumentedOutcome.RATE_LIMIT
    if "NONCE" in joined or "INVALID JWT" in joined or "UNAUTHENTICATED" in joined:
        return CoinbaseDocumentedOutcome.INVALID_NONCE
    raise ValueError(f"unrecognized documented coinbase error: {token!r}")


def _classify_coinbase_order(order: dict) -> str:
    config = order.get("order_configuration")
    stop_box = config.get("stop_limit_stop_limit_gtc") if isinstance(config, dict) else None
    status = str(order.get("status") or "").upper()
    order_type = str(order.get("order_type") or "").upper()
    # Documented stop-limit fill after the stop fires.
    if (
        isinstance(stop_box, dict)
        and (status == "FILLED" or order_type in {"STOP", "STOP_LIMIT", "STOP_LIMIT_STOP_LIMIT_GTC"})
        and (status == "FILLED" or _optional_decimal(order.get("filled_size")) is not None)
    ):
        filled = _optional_decimal(order.get("filled_size")) or Decimal(0)
        if filled > 0 or status == "FILLED":
            return CoinbaseDocumentedOutcome.STOP_TRIGGERED

    filled = _optional_decimal(order.get("filled_size"))
    total = _optional_decimal(_coinbase_size(order))
    if filled is not None and total is not None and Decimal(0) < filled < total:
        return CoinbaseDocumentedOutcome.PARTIALLY_FILLED
    if status in {"PENDING", "OPEN"} and filled is not None and filled > 0 and total is None:
        return CoinbaseDocumentedOutcome.PARTIALLY_FILLED

    raise ValueError("unrecognized documented coinbase order shape")


class Transport(Protocol):
    """Anything with `get` and `post` returning parsed JSON dicts."""

    def get(self, url: str, headers: dict[str, str]) -> dict: ...
    def post(self, url: str, body: dict, headers: dict[str, str]) -> dict: ...


class HttpTransport:
    """Real urllib transport. Tests must not call this directly."""

    def get(self, url: str, headers: dict[str, str]) -> dict:
        import urllib.request

        from krellbot.tls import urlopen

        req = urllib.request.Request(url, headers=headers, method="GET")
        with urlopen(req, timeout=20) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def post(self, url: str, body: dict, headers: dict[str, str]) -> dict:
        import urllib.request

        from krellbot.tls import urlopen

        req = urllib.request.Request(
            url,
            data=json.dumps(body).encode("utf-8"),
            headers={**headers, "content-type": "application/json"},
            method="POST",
        )
        with urlopen(req, timeout=20) as resp:
            return json.loads(resp.read().decode("utf-8"))


class KeyError_(TypeError):
    """Raised when the Coinbase key cannot be classified. The message never
    contains the secret byte-for-byte; it only mentions the exception class
    name from the underlying parse step.
    """


def detect_key(secret: str) -> tuple[str, Any]:
    """Classify a Coinbase key. Returns `(alg_name, signer)` where `signer` is
    a cryptography primitive ready to call `sign()`.

    Algorithms:
    * EC PEM (BEGIN ... PRIVATE KEY) -> ES256
    * base64 of 64 bytes              -> EdDSA; seed is the first 32 bytes.
    Anything else raises `KeyError_`. The error message never contains the
    secret.
    """
    if "BEGIN" in secret and "PRIVATE KEY" in secret:
        try:
            key = serialization.load_pem_private_key(secret.encode("utf-8"), password=None)
        except (ValueError, TypeError) as exc:
            raise KeyError_(f"coinbase: PEM key parse failed: {type(exc).__name__}") from None
        if not isinstance(key, ec.EllipticCurvePrivateKey):
            raise KeyError_("coinbase: PEM is not an EC private key")
        return ("ES256", key)
    try:
        decoded = base64.b64decode(secret, validate=True)
    except (ValueError, TypeError) as exc:
        raise KeyError_(f"coinbase: not a recognized key: {type(exc).__name__}") from None
    if len(decoded) == 64:
        try:
            seed = decoded[:32]
            key = ed25519.Ed25519PrivateKey.from_private_bytes(seed)
        except (ValueError, TypeError) as exc:
            raise KeyError_(f"coinbase: ed25519 key build failed: {type(exc).__name__}") from None
        return ("EdDSA", key)
    raise KeyError_("coinbase: key shape is unknown")


def build_jwt(
    alg: str,
    key: Any,
    *,
    key_name: str,
    nonce_hex: str,
    method: str,
    host: str,
    path: str,
    now: int,
) -> str:
    """Build a CDP JWT for one request.

    Header: `{"alg", "typ": "JWT", "kid": key_name, "nonce": nonce_hex}`.
    Claims: `sub=key_name, iss="cdp", aud=["cdp_service"], nbf=now,
    exp=now+120, uri="{METHOD} {host}{path}"` with a single space. Returns
    the three-part compact serialization.

    Coinbase signs the path WITHOUT its query string: a `?...` in the `uri`
    claim is rejected with 401. The query is stripped here so every caller
    is covered; the request URL itself keeps the query.
    """
    path = path.split("?", 1)[0]
    header = {"alg": alg, "typ": "JWT", "kid": key_name, "nonce": nonce_hex}
    claims = {
        "sub": key_name,
        "iss": "cdp",
        "aud": ["cdp_service"],
        "nbf": now,
        "exp": now + 120,
        "uri": f"{method} {host}{path}",
    }
    header_b64 = _b64url(json.dumps(header, separators=(",", ":")))
    claims_b64 = _b64url(json.dumps(claims, separators=(",", ":")))
    signing_input = f"{header_b64}.{claims_b64}".encode("ascii")
    if alg == "ES256":
        signature = key.sign(signing_input, ec.ECDSA(hashes.SHA256()))
    elif alg == "EdDSA":
        signature = key.sign(signing_input)
    else:
        raise KeyError_(f"coinbase: unsupported alg {alg!r}")
    return f"{header_b64}.{claims_b64}.{_b64url_bytes(signature)}"


def _b64url(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode("utf-8")).rstrip(b"=").decode("ascii")


def _b64url_bytes(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _quantize_qty(value: Decimal, decimals: int) -> Decimal:
    return value.quantize(Decimal(1).scaleb(-decimals), rounding=ROUND_DOWN)


def _quantize_price(value: Decimal, decimals: int) -> Decimal:
    return value.quantize(Decimal(1).scaleb(-decimals), rounding=ROUND_DOWN)


def _default_now() -> int:
    import time as _time

    return int(_time.time())


def _default_nonce() -> str:
    import os

    return os.urandom(16).hex()


class CoinbaseVenue:
    """Coinbase Advanced Trade spot adapter.

    Orders require `pair=` and will not default to BTC-USD. Tests inject a fake
    `transport`, and may override `now_fn`/`nonce_fn` to control JWT claims.
    """

    # ``cancel_stops`` takes the arm's coids, cancels only its stops and
    # confirms they are gone (``run`` reads this to pass them).
    cancels_own_stops = True

    def __init__(
        self,
        api_key_name: str,
        api_secret: str,
        transport: Transport,
        product_id: str = "",
        *,
        now_fn: Callable[[], int] | None = None,
        nonce_fn: Callable[[], str] | None = None,
    ) -> None:
        sanitize.register_secret(api_key_name, api_secret)
        alg, key = detect_key(api_secret)
        self._alg = alg
        self._key = key
        self._api_key_name = api_key_name
        self._transport = transport
        self._product_id = product_id
        self._now_fn = now_fn or _default_now
        self._nonce_fn = nonce_fn or _default_nonce
        self._recent: dict[str, OrderRef] = {}
        self._prices: dict[str, Decimal] = {}
        # Order records read for sell fills, by order_id (None: not shown).
        self._fill_orders: dict[str, dict | None] = {}
        # The rows the latest snapshot could not read (``Truth.unread``): the
        # read of the arm's stops refuses one that may be the arm's, as it
        # does one of the rows its caller's snapshot could not read
        # (``_own_stop_rows``). What the arm's stops hold never goes by them,
        # only by the truth it is given (``held_by_own_stops``).
        self._latest_unread: tuple[UnreadOrder, ...] = ()

    # ---- public protocol surface ----------------------------------------

    def rules(self, pair: str) -> PairRules:
        if not pair:
            raise ValueError("coinbase rules require a pair")
        payload = self._public_get(f"/api/v3/brokerage/market/products/{pair}")
        if not isinstance(payload, dict):
            raise TypeError("coinbase product rules missing")
        self._prices[pair] = Decimal(str(payload["price"]))
        return PairRules(
            ordermin=Decimal(str(payload["base_min_size"])),
            costmin=Decimal(str(payload["quote_min_size"])),
            lot_decimals=_decimals(str(payload["base_increment"])),
            price_decimals=_decimals(str(payload["quote_increment"])),
        )

    def snapshot(self) -> Truth:
        """The account's balances, its orders that are not final, and its recent fills.

        A reply without its list, and a list read only in part, raise
        ``RuntimeError``, never an empty list. An order row of a status that
        is not final that the snapshot cannot read (``_parse_coinbase_orders``)
        is left out of ``open_orders`` and listed in ``unread``, as who it may
        be (its ``client_order_id`` and ``product_id``): it is never read as
        gone, and never as a size it does not give. The adapter also keeps
        those rows until its next snapshot, so the read of the arm's stops
        refuses one that may be the arm's even where its own List Orders read
        does not list it (``_own_stop_rows``).
        """
        accounts = self._get("/api/v3/brokerage/accounts")
        orders = self._complete_order_rows("&".join(f"order_status={status}" for status in _RESTING_ORDER_STATUSES))
        fills = self._get("/api/v3/brokerage/orders/historical/fills?limit=50")
        balances = _parse_coinbase_balances(accounts)
        open_orders, unread = _parse_coinbase_orders(orders)
        recent_fills = self._link_fills(_parse_coinbase_fills(fills))
        self._latest_unread = unread
        return Truth(balances=balances, open_orders=open_orders, recent_fills=recent_fills, unread=unread)

    def preview_entry(self, qty: Decimal, *, pair: str, rules: PairRules) -> dict:
        """Preview only the initial market buy. Its stop depends on the actual fill."""
        lot = _quantize_qty(qty, rules.lot_decimals)
        _reject_size(lot, rules, self._prices.get(pair))
        return self._post(
            "/api/v3/brokerage/orders/preview",
            {
                "product_id": pair,
                "side": "BUY",
                "order_configuration": {"market_market_ioc": {"base_size": format(lot, "f")}},
            },
        )

    def place_entry_with_stop(self, coid: str, qty: Decimal, stop: Decimal, *, pair: str) -> OrderRef:
        release_policy.ensure_live_orders_allowed()
        if coid in self._recent:
            return self._recent[coid]
        product = pair or self._product_id
        if not product:
            raise ValueError("coinbase entry requires a pair")
        found = self._find_order(coid, product)
        if found is not None:
            self._recent[coid] = found
            return found
        rules = self.rules(product)
        lot = _quantize_qty(qty, rules.lot_decimals)
        price_stop = _quantize_price(stop, rules.price_decimals)
        _reject_size(lot, rules, self._prices.get(product))
        limit_price = _quantize_price(
            price_stop * (Decimal(1) - STOP_BUFFER),
            rules.price_decimals,
        )
        entry = self._post(
            "/api/v3/brokerage/orders",
            {
                "client_order_id": coid,
                "product_id": product,
                "side": "BUY",
                "order_configuration": {
                    "market_market_ioc": {"base_size": format(lot, "f")},
                },
            },
        )
        filled_qty = _entry_filled_qty(entry, requested=lot)
        if filled_qty is None:
            code = _documented_refusal(entry)
            if code is not None:
                raise VenueRejectedError("coinbase", code)
            raise RuntimeError("coinbase entry was not filled; stop not placed")

        stop_body = {
            "client_order_id": coid + "_stop",
            "product_id": product,
            "side": "SELL",
            "order_configuration": {
                "stop_limit_stop_limit_gtc": {
                    "stop_price": format(price_stop, "f"),
                    "limit_price": format(limit_price, "f"),
                    "stop_direction": "STOP_DIRECTION_STOP_DOWN",
                    "base_size": format(filled_qty, "f"),
                },
            },
        }
        stop_resp = self._post("/api/v3/brokerage/orders", stop_body)
        if not _order_ok(stop_resp):
            raise ProtectiveStopRejectedError("coinbase stop was not accepted")
        stop_id = _extract_order_id(stop_resp)
        ref = OrderRef(
            id=_extract_order_id(entry) or stop_id,
            coid=coid,
            pair=product,
            side="buy",
            qty=lot,
            filled_qty=filled_qty,
            stop_price=price_stop,
        )
        self._recent[coid] = ref
        return ref

    def place_exit(self, coid: str, qty: Decimal, *, pair: str) -> OrderRef:
        release_policy.ensure_live_orders_allowed()
        product = pair or self._product_id
        if not product:
            raise ValueError("coinbase exit requires a pair")
        rules = self.rules(product)
        lot = _quantize_qty(qty, rules.lot_decimals)
        _reject_size(lot, rules, self._prices.get(product))
        resp = self._post(
            "/api/v3/brokerage/orders",
            {
                "client_order_id": coid,
                "product_id": product,
                "side": "SELL",
                "order_configuration": {
                    "market_market_ioc": {"base_size": format(lot, "f")},
                },
            },
        )
        if not _order_ok(resp):
            code = _documented_refusal(resp)
            if code is not None:
                raise VenueRejectedError("coinbase", code)
            raise RuntimeError("coinbase exit was not accepted")
        return OrderRef(
            id=_extract_order_id(resp),
            coid=coid,
            pair=product,
            side="sell",
            qty=lot,
            filled_qty=lot,
            stop_price=None,
        )

    def place_stop(self, coid: str, qty: Decimal, stop: Decimal, *, pair: str) -> OrderRef:
        """Rest a stop-limit GTC sell for ``qty`` at ``stop`` whose ``client_order_id`` is ``coid``.

        Create Order
        (https://docs.cdp.coinbase.com/api-reference/advanced-trade-api/rest-api/orders/create-order)
        with ``stop_limit_stop_limit_gtc``: the same order the entry's protective
        stop is, limit ``STOP_BUFFER`` under the stop, ``STOP_DIRECTION_STOP_DOWN``.
        The coid itself is the ``client_order_id``, so ``order_outcome`` finds it
        by exact match and ``_link_fills`` names its fills by it. An order the
        bounded history already shows under the coid is returned and nothing is
        sent. Only ``base_min_size`` is checked here. A documented create-order
        refusal raises ``VenueRejectedError``; any other failure ``RuntimeError``.
        """
        release_policy.ensure_live_orders_allowed()
        product = pair or self._product_id
        if not product:
            raise ValueError("coinbase stop requires a pair")
        found = self._find_order(coid, product)
        if found is not None:
            return found
        rules = self.rules(product)
        lot = _quantize_qty(qty, rules.lot_decimals)
        price_stop = _quantize_price(stop, rules.price_decimals)
        _reject_size(lot, rules, None)
        limit_price = _quantize_price(price_stop * (Decimal(1) - STOP_BUFFER), rules.price_decimals)
        resp = self._post(
            "/api/v3/brokerage/orders",
            {
                "client_order_id": coid,
                "product_id": product,
                "side": "SELL",
                "order_configuration": {
                    "stop_limit_stop_limit_gtc": {
                        "base_size": format(lot, "f"),
                        "stop_price": format(price_stop, "f"),
                        "limit_price": format(limit_price, "f"),
                        "stop_direction": "STOP_DIRECTION_STOP_DOWN",
                    },
                },
            },
        )
        if not _order_ok(resp):
            code = _documented_refusal(resp)
            if code is not None:
                raise VenueRejectedError("coinbase", code)
            raise RuntimeError("coinbase stop was not accepted")
        return OrderRef(
            id=_extract_order_id(resp),
            coid=coid,
            pair=product,
            side="sell",
            qty=lot,
            filled_qty=Decimal(0),
            stop_price=price_stop,
        )

    def cancel_stops(
        self,
        pair: str,
        *,
        own: Collection[str] = (),
        seen: Collection[str] = (),
        record: Callable[[dict[str, Decimal | None]], None] | None = None,
        unread: Collection[UnreadOrder] = (),
    ) -> dict[str, Decimal]:
        """Cancel the stops resting on ``pair`` that belong to ``own``, confirm they are gone, say what they executed.

        ``own`` holds the arm's order coids: its entries and its repaired
        stops. Only the stops ``own_stops`` finds for them are cancelled, so a
        stop the person placed by hand stays, and with no ``own`` nothing is
        read or sent. ``unread`` holds the rows the caller's snapshot could
        not read (``Truth.unread``): while one may be the arm's, the read
        refuses before it reads or sends anything, as it does for the latest
        snapshot's (``_own_stop_rows``). So an exit or Close cancels by the
        snapshot it read what the arm owns from (``held_by_own_stops``), even
        where a later snapshot, such as the one another arm's exit read after
        its cancel, read that row in full. ``record``, when given, is called
        once that complete read is done and before any cancel is sent, with
        the order id and requested size of each stop about to be cancelled
        and each id of ``seen`` that read no longer shows resting (size None):
        every order whose execution this call goes on to read. If it raises,
        nothing is sent. They go in one Cancel Orders request (``POST
        /api/v3/brokerage/orders/batch_cancel`` with ``order_ids``). Its reply
        has one ``results`` entry per order whose ``success`` says whether the
        cancel request was submitted. Unless every stop sent has a result with
        ``success`` true, this raises ``RuntimeError``: a cancel Coinbase
        refused (``ORDER_IS_FULLY_FILLED``, ``DUPLICATE_CANCEL_REQUEST``, any
        other ``failure_reason``) or did not answer for is never taken as done.
        No venue text is kept. A submitted cancel is not yet a cancelled
        order, so the orders are read again: if one of the arm's stops is still
        resting (its cancel only queued, say), this raises ``RuntimeError``, so
        a caller never sells under it.

        Returns, by order id, the order coid its fills name
        (``_link_fills``: ``<entry coid>_stop`` names the entry coid)
        and the size it executed in all, for each stop cancelled here and
        each order of ``seen`` (the stop order ids the caller's snapshot
        showed on the pair) that no longer rests and proves to be the arm's.
        Each record is read again through List Orders' ``order_ids`` filter
        for its ``filled_size``. A record the bounded lookup does not show, one whose
        status is not final, or one without a readable ``filled_size``
        raises ``RuntimeError``: what that stop sold is not known, so a
        caller sells nothing.
        """
        release_policy.ensure_live_orders_allowed()
        wanted = {coid for coid in own if coid}
        if not wanted:
            return {}
        stops, open_ids = self._own_stops(pair, wanted, unread=unread)
        if record is not None:
            left_first = {oid: None for oid in seen if oid and oid not in open_ids}
            record({**left_first, **{order.id: order.qty for order, _coid in stops}})
        order_ids = [order.id for order, _coid in stops]
        if order_ids:
            reply = self._post(CANCEL_ORDERS_PATH, {"order_ids": order_ids})
            results = reply.get("results") if isinstance(reply, dict) else None
            submitted = {
                str(result.get("order_id") or "")
                for result in (results if isinstance(results, list) else [])
                if isinstance(result, dict) and result.get("success") is True
            }
            if not set(order_ids) <= submitted:
                raise RuntimeError("coinbase did not submit a cancel for every stop")
            remaining, open_ids = self._own_stops(pair, wanted, unread=unread)
            if remaining:
                raise RuntimeError("coinbase still shows the strategy's stop resting after the cancel")
        gone = {order.id: coid for order, coid in stops}
        left = {oid for oid in seen if oid and oid not in open_ids and oid not in gone}
        return self._executed(gone, left, wanted)

    def _executed(self, gone: dict[str, str], left: set[str], wanted: set[str]) -> dict[str, tuple[str, Decimal]]:
        """The arm's orders among ``gone`` and ``left``: order id to its coid and executed size; see ``cancel_stops``."""
        order_ids = set(gone) | left
        if not order_ids:
            return {}
        found = self._order_records_by_id(order_ids)
        executed: dict[str, tuple[str, Decimal]] = {}
        for order_id in sorted(order_ids):
            raw = found.get(order_id)
            if raw is None:
                raise RuntimeError("coinbase does not show the record of a stop that left the book")
            coid = gone.get(order_id) or _owning_coid(str(raw.get("client_order_id") or ""), wanted)
            if coid is None:
                continue  # an order of the person's that left the book
            if str(raw.get("status") or "").upper() not in _FINAL_ORDER_STATUSES:
                raise RuntimeError("coinbase shows the strategy's stop still working")
            qty = _executed_qty(raw)
            if qty is None:
                raise RuntimeError("coinbase shows the strategy's stop without a readable executed size")
            executed[order_id] = (coid, qty)
        return executed

    def stop_records(
        self, pair: str, *, own: Collection[str], order_ids: Collection[str]
    ) -> dict[str, tuple[str, Decimal]]:
        """What each of ``order_ids`` that proves to be the arm's executed in all; nothing is cancelled or sent.

        For a run that stopped after it began cancelling the arm's stops on
        ``pair`` and before it recorded what they executed: the caller passes
        the stop order ids its snapshot showed then that no longer rest. Each
        record is read through List Orders' ``order_ids`` filter, as
        ``cancel_stops`` reads the orders that left the book, and is returned
        the same way: order id to the order coid its fills name and its
        ``filled_size``. One whose ``client_order_id`` belongs to no coid of
        ``own`` is left out. A record the bounded lookup does not show, one
        whose status is not final, or one without a readable ``filled_size``
        raises ``RuntimeError``: what that stop sold is not known.
        """
        wanted = {coid for coid in own if coid}
        ids = {oid for oid in order_ids if oid}
        if not wanted or not ids:
            return {}
        return self._executed({}, ids, wanted)

    def own_stops(self, pair: str, own: Collection[str]) -> list[OpenOrder]:
        """The stops still resting on ``pair`` whose ``client_order_id`` belongs to ``own``.

        List Orders is read for the product and every status that is not final
        (``_RESTING_ORDER_STATUSES``), within the same five-page bound as
        ``_find_order``
        (https://docs.cdp.coinbase.com/api-reference/advanced-trade-api/rest-api/orders/list-orders).
        A row whose status is final (filled, cancelled, expired, failed) is
        skipped; any other row with a stop price counts as resting. A stop is
        the arm's when its ``client_order_id`` is one of ``own`` (a repaired
        stop) or is one of them plus ``STOP_COID_SUFFIX`` (the protective stop
        ``place_entry_with_stop`` rests). A stop under any other
        ``client_order_id``, or none, is someone else's and is never returned.
        With no ``own`` nothing is read.

        An incomplete read is never an empty list. The rows come from
        ``_complete_order_rows``, which raises ``RuntimeError`` when a page
        is malformed, gives a ``cursor`` an earlier page gave, or the list
        goes on past the bound: any of them could hide the arm's stop.

        A row whose ``client_order_id`` is someone else's is passed over
        whatever else it shows, so an order of the person's this adapter
        cannot read leaves the arm's stops to be found and cancelled. Any
        other row of a status that is not final, one whose
        ``client_order_id`` is the arm's or cannot be read, raises
        ``RuntimeError`` unless its status is one List Orders documents as
        not final and its one ``order_configuration`` gives a positive finite
        ``base_size`` (``_open_from_coinbase``): it may be the arm's stop.
        So, before anything is read, does a row the latest ``snapshot`` could
        not read that may be the arm's (its ``client_order_id`` is the arm's
        or cannot be read, on ``pair`` or a product it cannot read), whether
        or not this read lists it, and, for ``cancel_stops``, such a row of
        the ones its caller's snapshot could not read. So does a resting row
        of ``own`` that cannot be told from the arm's stop or cancelled: one
        without a ``product_id``, one whose ``order_configuration`` names a
        stop (``_stop_configured``) without a readable ``stop_price``, and a
        stop without an ``order_id`` for Cancel Orders. ``cancel_stops`` reads
        through here before and after it cancels, so a caller never sells on
        such a read. ``raise_linked_stop`` reads through here before it
        edits, and refuses any resting row on ``pair`` it cannot read,
        whoever's it is.
        """
        wanted = {coid for coid in own if coid}
        if not wanted:
            return []
        return [order for order, _coid in self._own_stops(pair, wanted)[0]]

    def _own_stops(
        self, pair: str, wanted: set[str], *, unread: Collection[UnreadOrder] = ()
    ) -> tuple[list[tuple[OpenOrder, str]], set[str]]:
        """The arm's stops on ``pair`` with the coid their fills name, and every resting order id; see ``own_stops``."""
        rows, resting = self._own_stop_rows(pair, wanted, unread=unread)
        return [(order, coid) for _raw, order, coid in rows], resting

    def _own_stop_rows(
        self,
        pair: str,
        wanted: set[str],
        *,
        every_row: bool = False,
        unread: Collection[UnreadOrder] = (),
    ) -> tuple[list[tuple[dict, OpenOrder, str]], set[str]]:
        """As ``_own_stops``, with each of the arm's stops' List Orders row first.

        With ``every_row`` (the raise) a resting row of someone else's that
        cannot be read raises too, as any other does.

        A row that may be the arm's (``_may_be_own``) among ``unread``, the
        rows the caller's snapshot could not read, or among those the latest
        ``snapshot`` of this adapter could not read, refuses first.
        """
        if _may_be_own(unread, pair, wanted) or _may_be_own(self._latest_unread, pair, wanted):
            raise RuntimeError("coinbase listed a resting order it cannot read")
        query = "&".join(
            [f"product_ids={urllib.parse.quote(pair, safe='')}"]
            + [f"order_status={status}" for status in _RESTING_ORDER_STATUSES]
        )
        mine: list[tuple[dict, OpenOrder, str]] = []
        resting: set[str] = set()
        for raw in self._complete_order_rows(query):
            value = raw.get("status")
            status = value.upper() if isinstance(value, str) else ""
            if status in _FINAL_ORDER_STATUSES:
                continue
            client = raw.get("client_order_id")
            if not every_row and isinstance(client, str) and client.strip() and _owning_coid(client, wanted) is None:
                resting.add(str(raw.get("order_id", "")))
                continue  # someone else's order, whatever it shows
            order = _open_from_coinbase(raw, resting=True) if status in _RESTING_ORDER_STATUSES else None
            if order is None:
                raise RuntimeError("coinbase listed a resting order it cannot read")
            resting.add(order.id)
            coid = _owning_coid(order.coid, wanted)
            if coid is None:
                continue  # someone else's order, whatever it is
            if not order.pair:
                raise RuntimeError("coinbase listed an order of the strategy without its product")
            if order.pair != pair:
                continue
            if not _stop_configured(raw):
                continue  # a readable market or limit order: not a stop
            if order.stop_price is None:
                raise RuntimeError("coinbase listed a stop of the strategy without a readable trigger price")
            if not order.id:
                raise RuntimeError("coinbase listed a stop of the strategy without an order id to cancel")
            mine.append((raw, order, coid))
        return mine, resting

    def held_by_own_stops(self, truth: Truth, pair: str, *, base: str, own: Collection[str]) -> Decimal:
        """How much of ``truth``'s ``base`` hold the arm's own stops resting on ``pair`` have left to sell.

        List Accounts answers each account's ``available_balance`` and ``hold``
        (https://docs.cdp.coinbase.com/api-reference/advanced-trade-api/rest-api/accounts/list-accounts),
        which ``snapshot`` keeps as ``Balance.free`` and ``Balance.locked``. Base
        that a resting sell holds is not available. So while the arm's stop
        holds the whole position, the free balance shows none of it, and the
        caller adds what this returns.

        The orders counted are ``truth``'s open orders that are sell stops on
        ``pair`` whose ``client_order_id`` belongs to ``own``: an arm coid, or
        an arm coid plus ``STOP_COID_SUFFIX``, as ``own_stops`` tells them.
        Each counts for what it has left to sell: its size less what it
        executed. A stop whose size or executed size cannot be read counts for
        nothing.

        The ``base`` account's ``hold`` goes first to every other sell
        ``truth`` lists on a ``BASE-QUOTE`` product of ``base`` (``BTC-USD``,
        ``BTC-EUR``), the person's or another arm's. Each takes what it has
        left to sell, read as for the arm's stops, so one whose size or
        executed size cannot be read takes nothing. The arm's stops count for
        no more than what is left of the hold, so what such a sell has left to
        sell is not counted as the arm's.

        If those sells have more left to sell than the whole hold, Coinbase is
        not holding all of it for them: a row still shows base its order has
        sold, or Coinbase holds nothing for one of them. The hold is then not
        shared out, and the arm's stops count for no more than all of it, as
        when no other sell is listed. Taking what those rows say off the hold
        could count nothing for a stop that holds the whole position, and an
        entry that is always true would buy again.

        The snapshot lists an order in every status that is not final
        (``_RESTING_ORDER_STATUSES``), so a stop of the arm's whose cancel or
        edit is only queued, or that is not open on the book yet, counts as
        one that is OPEN does.

        While a row ``truth`` could not read (``Truth.unread``) may be one of
        the arm's orders on ``pair`` (``_may_be_own``: its
        ``client_order_id`` is the arm's or cannot be read, on ``pair`` or a
        product it cannot read), what the arm's stops have left is not known:
        the row may be the arm's stop, holding the position. The arm's stops
        then count for all that is left of the hold once the other sells have
        taken theirs, so the arm is not read as owning nothing while its stop
        may hold what it owns. The caller still bounds what is owned by the
        journal; a live tick holds entries, stop repair and raise while
        ``truth`` lists an order unread (``run.OPEN_ORDERS_UNREAD``) and
        adopts no pending pack version; and the cancel of an exit or Close,
        which is given the same rows (``cancel_stops``' ``unread``), refuses
        while such a row is among them, so it sells nothing on it. Only
        ``truth``'s own rows count, whatever a later snapshot read: the hold
        and the rows come from the same snapshot.

        The arm's stops are not told apart from the rest of the hold: a
        transfer, a buy on a product quoted in ``base``, an order the snapshot
        does not list or cannot read (``Truth.unread``: what such an order
        holds is not known, so nothing is taken off the hold for it),
        and the sells listed when the hold is not shared out.
        Where Coinbase holds a resting stop's base and each row shows what its
        order has left, the rest of the hold is at least what the arm's stops
        have left, so they count all of it. Where Coinbase leaves a stop's
        base available, the rest of the hold counts as the arm's too, up to
        what its stops have left to sell, so the arm's base counts twice, as
        available and as held. Where the arm's stop row still shows base the
        stop has sold, the rest of the hold counts for base the arm no longer
        has, up to what that row has left to sell. The caller still bounds
        what is owned by the journal. Where another sell's row still shows
        base it has sold, and the sells listed still fit in the hold, as much
        of that base as the rest of the hold does not cover comes off what the
        arm's stops count, down to nothing.

        Nothing is counted with no ``own``, or with no ``base`` account or more
        than one, since their holds cannot be told apart. Nothing is read or
        sent.
        """
        wanted = {coid for coid in own if coid}
        accounts = [balance for balance in truth.balances if balance.asset == base]
        if not wanted or len(accounts) != 1:
            return Decimal(0)

        def is_own_stop(order: OpenOrder) -> bool:
            return (
                order.pair == pair
                and order.side == "sell"
                and order.stop_price is not None
                and _owning_coid(order.coid, wanted) is not None
            )

        left = sum((_left_to_sell(order) for order in truth.open_orders if is_own_stop(order)), Decimal(0))
        taken = sum(
            (
                _left_to_sell(order)
                for order in truth.open_orders
                if not is_own_stop(order) and order.side == "sell" and _product_base(order.pair) == base
            ),
            Decimal(0),
        )
        hold = max(accounts[0].locked, Decimal(0))
        if taken and taken <= hold:
            hold -= taken
        if _may_be_own(truth.unread, pair, wanted):
            return hold  # what the arm's stops have left is not known: the row may be one of them
        return min(left, hold)

    def raise_stop(self, pair: str, new_stop: Decimal) -> None:
        """Edit nothing: without the arm's orders, no stop on ``pair`` is proven the arm's.

        The run raises through ``raise_linked_stop`` and names the arm's
        orders (``run._raise_arm_stop``). A caller that cannot name them would
        move a stop the person placed by hand, so this only applies the
        release gate and the price check, and leaves every stop where it is:
        nothing is read or sent.
        """
        self.raise_linked_stop(pair, new_stop, order_coids=())

    def raise_linked_stop(self, pair: str, new_stop: Decimal, *, order_coids: Collection[str]) -> None:
        """Move each of the arm's resting sell stops on ``pair`` up to ``new_stop``, through Edit Order.

        ``order_coids`` are the arm's orders as the run names them
        (``run._raise_arm_stop``): its entries and its repaired stops, from
        its journal and from the intents it committed. The arm's stops are
        the ones ``own_stops`` finds for them in one complete read of List
        Orders for the product and every status that is not final: those
        whose ``client_order_id`` is one of them (a repaired stop) or one of
        them plus ``STOP_COID_SUFFIX`` (an entry's protective stop). Nothing
        is ever sent for any other order: a stop the person placed by hand,
        one another arm left on the pair, or one without a
        ``client_order_id``, wherever List Orders lists it and whatever its
        trigger.

        Each stop of the arm's that is a sell whose status is ``OPEN``, and
        whose own trigger is below ``new_stop`` rounded down to as many
        decimal places as the product's ``quote_increment`` has, gets one Edit
        Order to that price, as Kraken's ``raise_linked_stop`` amends each
        linked stop. Each is compared with that price by its own trigger
        alone, so none is ever lowered, and no other stop's trigger decides
        where one moves. Any other stop of the arm's stays as it is: a buy,
        one whose status is ``PENDING``, ``QUEUED``, ``CANCEL_QUEUED``,
        ``EDIT_QUEUED`` or one this adapter does not know, and one already at
        or above the new price. No stop is placed here. The edits go out
        lowest trigger first, then in order of order id, whatever order List
        Orders lists them in.

        Edit Order (``EDIT_ORDER_PATH``) is sent the stop's ``order_id`` and
        the new ``stop_price``, the fields this adapter has always sent it,
        and nothing else. It keeps the order and its ids (``_link_fills``),
        so a fill of a raised stop still names the entry it protects. The
        first reply whose ``success`` is not true raises ``RuntimeError`` at
        once: that stop is taken to be where it was, no edit is sent for the
        stops after it, which stay where they were until the next raise asks
        again, and nothing is placed or cancelled.

        With no ``order_coids`` nothing is read or sent. A ``new_stop`` that
        is not a finite number raises ``ValueError`` before anything is read.
        A read ``own_stops`` cannot complete raises ``RuntimeError`` before
        anything is sent, as does any stop of the arm's whose trigger is not
        a finite number, and, unlike the read an exit's cancel makes, any
        resting row on ``pair`` it cannot read, someone else's included. The
        product's rules are read only when a stop of the arm's is below
        ``new_stop``.
        """
        release_policy.ensure_live_orders_allowed()
        if not new_stop.is_finite():
            raise ValueError("coinbase cannot raise a stop to a price that is not a finite number")
        wanted = {coid for coid in order_coids if coid}
        if not wanted:
            return
        # ``_own_stop_rows`` has already refused a stop of the arm's without a trigger.
        stops, _resting = self._own_stop_rows(pair, wanted, every_row=True)
        if any(not order.stop_price.is_finite() for _raw, order, _coid in stops):
            raise RuntimeError("coinbase listed a stop of the strategy without a readable trigger price")
        below = sorted(
            (
                order
                for raw, order, _coid in stops
                if order.side == "sell"
                and str(raw.get("status") or "").upper() == "OPEN"
                and order.stop_price < new_stop
            ),
            key=lambda order: (order.stop_price, order.id),
        )
        if not below:
            return
        price = _quantize_price(new_stop, self.rules(pair).price_decimals)
        for order in below:
            if price <= order.stop_price:
                continue  # a stop is only ever raised
            reply = self._post(EDIT_ORDER_PATH, {"order_id": order.id, "stop_price": format(price, "f")})
            if not _order_ok(reply):
                raise RuntimeError("coinbase did not edit the strategy's stop")

    def order_by_coid(self, coid: str) -> OpenOrder | None:
        ref = self._recent.get(coid)
        if ref is None and self._product_id:
            found = self._find_order(coid, self._product_id)
            if found is not None:
                ref = found
                self._recent[coid] = found
        if ref is None:
            return None
        return OpenOrder(
            id=ref.id,
            coid=ref.coid,
            pair=ref.pair,
            side=ref.side,
            qty=ref.qty,
            stop_price=ref.stop_price,
        )

    def order_outcome(self, coid: str, *, pair: str) -> OrderOutcome:
        """Report what Coinbase's own record of ``coid``'s order says executed.

        Finds the order by exact ``client_order_id`` through the bounded
        order-history lookup that stops ``place_entry_with_stop`` from
        resending a coid (``_find_order``), so the coid's ``<coid>_stop`` or
        any other order never stands in for it. Reads the executed size
        (``filled_size``), never the requested ``base_size``. Still working:
        ``open`` with nothing executed, else ``partial``. Filled, cancelled,
        expired or failed: ``filled`` at the executed size, or ``absent`` when
        the record shows nothing executed, as for an IOC that found no
        liquidity. No match in the five bounded pages (a rejected entry is
        never recorded), an unreadable executed size or status, or ``FILLED``
        with nothing executed is ``unknown``: the history is not a complete
        record, so the caller keeps its hold. Never sends an order.
        """
        product = pair or self._product_id
        if not product:
            return UNKNOWN_OUTCOME
        raw = self._find_order_record(coid, product)
        if raw is None:
            return UNKNOWN_OUTCOME
        executed = _executed_qty(raw)
        if executed is None:
            return UNKNOWN_OUTCOME
        status = str(raw.get("status") or "").upper()
        if status in _WORKING_ORDER_STATUSES:
            if executed > 0:
                return OrderOutcome(status="partial", filled_qty=executed, authoritative=True)
            return OrderOutcome(status="open", authoritative=True)
        if status in _FINAL_ORDER_STATUSES:
            if executed > 0:
                return OrderOutcome(status="filled", filled_qty=executed, authoritative=True)
            if status != "FILLED":
                return OrderOutcome(status="absent", authoritative=True)
        return UNKNOWN_OUTCOME

    def check_key(self) -> KeyPerms:
        perms = self._get("/api/v3/brokerage/key_permissions")
        # Coinbase returns one object per scope (view, trade, transfer). If
        # transfer/can_transfer is true the key can withdraw assets; the
        # engine refuses that. trade-only is the only key we accept.
        entries = perms if isinstance(perms, list) else [perms]
        can_trade = False
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            if entry.get("can_transfer") is True:
                raise WithdrawCapableError("coinbase key can transfer; trade-only keys refused")
            if entry.get("can_trade") is True:
                can_trade = True
        return KeyPerms(can_trade=can_trade, can_withdraw=False)

    # ---- internals ------------------------------------------------------

    def _auth_headers(self, method: str, path: str) -> dict[str, str]:
        nonce_hex = self._nonce_fn()
        now = int(self._now_fn())
        token = build_jwt(
            self._alg,
            self._key,
            key_name=self._api_key_name,
            nonce_hex=nonce_hex,
            method=method,
            host=API_HOST,
            path=path,
            now=now,
        )
        return {"authorization": f"Bearer {token}"}

    def _get(self, path: str) -> Any:
        headers = self._auth_headers("GET", path)
        url = f"{BASE_URL}{path}"
        return self._transport.get(url, headers)

    def _post(self, path: str, body: dict) -> Any:
        headers = self._auth_headers("POST", path)
        url = f"{BASE_URL}{path}"
        return self._transport.post(url, body, headers)

    def _public_get(self, path: str) -> Any:
        return self._transport.get(f"{BASE_URL}{path}", {})

    def _find_order(self, coid: str, pair: str) -> OrderRef | None:
        raw = self._find_order_record(coid, pair)
        return _ref_from_coinbase(raw, coid) if raw is not None else None

    def _find_order_record(self, coid: str, pair: str) -> dict | None:
        """The order row whose ``client_order_id`` is ``coid``, from at most five pages."""
        rows = self._order_history_rows(f"product_ids={pair}")
        return next((raw for raw in rows if str(raw.get("client_order_id") or "") == coid), None)

    def _order_history_rows(self, query: str):
        """Yield List Orders rows for ``query`` from at most ``ORDER_HISTORY_PAGES`` pages, lazily."""
        cursor = ""
        for _page in range(ORDER_HISTORY_PAGES):
            payload = self._get(_order_list_path(query, cursor))
            if not isinstance(payload, dict):
                return
            orders = payload.get("orders")
            if isinstance(orders, list):
                yield from (raw for raw in orders if isinstance(raw, dict))
            if payload.get("has_next") is not True:
                return
            cursor = str(payload.get("cursor") or "")
            if not cursor:
                return

    def _complete_order_rows(self, query: str) -> list[dict]:
        """Every List Orders row for ``query``, or ``RuntimeError`` when the list cannot be read in full.

        List Orders pages with ``has_next`` and ``cursor``
        (https://docs.cdp.coinbase.com/api-reference/advanced-trade-api/rest-api/orders/list-orders).
        Unlike ``_order_history_rows``, which stops quietly, this raises when a
        page is not an object, its ``orders`` is not a list of objects, its
        ``has_next`` is not a boolean, ``has_next`` is true without a
        ``cursor`` or with a ``cursor`` an earlier page gave, or ``has_next``
        is still true after ``ORDER_HISTORY_PAGES`` pages. A short read is
        never taken for the whole list. Each ``cursor`` goes back
        percent-encoded (``_order_list_path``).
        """
        rows: list[dict] = []
        cursor = ""
        seen: set[str] = set()
        for _page in range(ORDER_HISTORY_PAGES):
            payload = self._get(_order_list_path(query, cursor))
            orders = payload.get("orders") if isinstance(payload, dict) else None
            if not isinstance(orders, list) or not all(isinstance(raw, dict) for raw in orders):
                raise RuntimeError("coinbase did not return a readable order list")
            rows.extend(orders)
            has_next = payload.get("has_next")
            if has_next is False:
                return rows
            if has_next is not True:
                raise RuntimeError("coinbase did not say whether the order list goes on")
            cursor = str(payload.get("cursor") or "")
            if not cursor:
                raise RuntimeError("coinbase said the order list goes on but gave no cursor")
            if cursor in seen:
                raise RuntimeError("coinbase gave an order-list cursor it gave before")
            seen.add(cursor)
        raise RuntimeError("coinbase lists more orders than krellbot reads")

    def _link_fills(self, fills: list[tuple[Fill, str]]) -> list[Fill]:
        """Name the client order behind each buy and sell fill, from documented fields only.

        A List Fills row names the order it executed by ``order_id`` and
        carries no client order id
        (https://docs.cdp.coinbase.com/api-reference/advanced-trade-api/rest-api/orders/list-fills).
        The order record, read through the documented ``order_ids`` filter of
        List Orders within the same five-page bound as ``_find_order``
        (https://docs.cdp.coinbase.com/api-reference/advanced-trade-api/rest-api/orders/list-orders),
        carries ``client_order_id``.

        A buy is named by its own order's ``client_order_id``: an entry's is
        the entry coid, so the entry's fills name it and the daily-loss gate
        prices the entry from them. A buy whose order the bounded lookup does
        not show, or whose record has no ``client_order_id``, names no order;
        ``order_unknown`` stays False, because a buy is never a protective stop.

        A sell: ``place_entry_with_stop`` gives the protective stop
        ``<entry coid>_stop``, and Edit Order keeps the order and its ids, so
        the fill's ``order_coid`` is the entry coid. Any other order is named
        by its own ``client_order_id``. An order the bounded lookup does not
        show, or a record without a ``client_order_id``, is ``order_unknown``.

        Buys' and sells' orders are read in one lookup. Each order is read
        once per adapter instance; a failed read raises, as any other snapshot
        read does.
        """
        wanted = {oid for fill, oid in fills if fill.side in ("buy", "sell") and oid and oid not in self._fill_orders}
        if wanted:
            found = self._order_records_by_id(wanted)
            self._fill_orders.update({oid: found.get(oid) for oid in wanted})
        linked: list[Fill] = []
        for fill, order_id in fills:
            if fill.side not in ("buy", "sell"):
                linked.append(fill)
                continue
            raw = self._fill_orders.get(order_id) if order_id else None
            client = str(raw.get("client_order_id") or "") if raw is not None else ""
            if fill.side == "buy":
                linked.append(replace(fill, order_coid=client) if client else fill)
                continue
            if not client:
                linked.append(replace(fill, order_unknown=True))
                continue
            if client.endswith(STOP_COID_SUFFIX) and len(client) > len(STOP_COID_SUFFIX):
                client = client[: -len(STOP_COID_SUFFIX)]
            linked.append(replace(fill, order_coid=client))
        return linked

    def _order_records_by_id(self, order_ids: set[str]) -> dict[str, dict]:
        """The order row for each of ``order_ids`` that the bounded lookup shows."""
        query = "&".join(f"order_ids={urllib.parse.quote(oid, safe='')}" for oid in sorted(order_ids))
        found: dict[str, dict] = {}
        for raw in self._order_history_rows(query):
            order_id = str(raw.get("order_id") or "")
            if order_id in order_ids:
                found.setdefault(order_id, raw)
                if len(found) == len(order_ids):
                    break
        return found


def _order_list_path(query: str, cursor: str) -> str:
    """The List Orders path for ``query``, and for the page after the one that gave ``cursor``.

    The cursor is percent-encoded, as ``_own_stop_rows`` and
    ``_order_records_by_id`` encode the product and order ids in their
    ``query``, so it goes back as one query value: a cursor of letters,
    digits and ``-._~`` goes as it came, and any other character is encoded.
    Sent raw, a space stops the request before it is sent with
    ``http.client.InvalidURL``, which is no ``OSError``, ``RuntimeError`` or
    ``ValueError``, so Close's handler does not catch it; ``&`` and ``#`` cut
    the cursor short, and ``+`` and ``%`` change it.
    """
    path = f"/api/v3/brokerage/orders/historical/batch?{query}"
    return f"{path}&cursor={urllib.parse.quote(cursor, safe='')}" if cursor else path


def _decimals(increment: str) -> int:
    exp = Decimal(increment).as_tuple().exponent
    if not isinstance(exp, int) or exp >= 0:
        return 0
    return -exp


def _reject_size(qty: Decimal, rules: PairRules, price: Decimal | None) -> None:
    if qty < rules.ordermin:
        raise ValueError("qty below ordermin")
    if price is not None and qty * price < rules.costmin:
        raise ValueError("notional below costmin")


def _readable_queued_order(raw: dict, order: OpenOrder) -> bool:
    """True when a queued row (PENDING, QUEUED, CANCEL_QUEUED or EDIT_QUEUED) is read in full.

    A queued order still rests, and a queued cancel or edit releases neither
    a stop nor what it has left to sell, so the row counts as an OPEN one
    does. It is read in full when it gives its ``order_id``,
    ``client_order_id`` and ``product_id`` as non-empty strings, a
    ``BASE-QUOTE`` product, a buy or sell side and a readable ``filled_size``
    no larger than its size, and, when its configuration names a stop
    (``_stop_configured``), a positive finite ``stop_price`` that
    ``_coinbase_stop`` reads. Read without any of them, a stop of the arm's
    could count as no stop on the arm's pair, or as more than it has left.
    """
    if not all(isinstance(raw.get(k), str) and raw[k].strip() for k in ("order_id", "client_order_id", "product_id")):
        return False
    if not _product_base(order.pair) or order.side not in {"buy", "sell"}:
        return False
    if order.filled_qty is None or order.filled_qty > order.qty:
        return False
    if _stop_configured(raw):
        price = order.stop_price
        return price is not None and price.is_finite() and price > 0
    return True


def _parse_coinbase_orders(rows: list[dict]) -> tuple[list[OpenOrder], tuple[UnreadOrder, ...]]:
    """Each row of a complete List Orders read whose order is not final: as an ``OpenOrder``, or as unread.

    ``_complete_order_rows`` has already refused a reply without its
    ``orders`` list. Rows are told apart by ``status``, in any letter case.
    A row of a status that is not final (``_RESTING_ORDER_STATUSES``) is an
    open order: OPEN, and PENDING, QUEUED, CANCEL_QUEUED and EDIT_QUEUED, in
    which an order can still execute, whether it is not open on the book yet
    or a cancel or an edit of it is only queued. A row of a final status
    (``_FINAL_ORDER_STATUSES``) is not an open order and is left out before
    anything else in it is read.

    Any other row is unread: returned second, as who it may be
    (``_unread_identity``), never as an open order. That is a row whose
    status is missing, null, empty, not a string, ``UNKNOWN_ORDER_STATUS``
    or one List Orders does not document, which proves nothing; a row of a
    status that is not final unless its one ``order_configuration`` gives
    the order's size as a positive finite ``base_size``
    (``_open_from_coinbase``), whatever its side or type: a buy the person
    sized in the quote currency, a sell and a row without a configuration
    alike; a stop-limit row without a positive finite trigger; and a
    queued row (of any of those statuses but OPEN) that
    ``_readable_queued_order`` does not read in full. What a row executed
    (``filled_size``) is never read as its size. Left out unseen, any of
    them could hide the arm's own stop or base that a sell holds, so the
    caller lists them (``Truth.unread``).
    """
    out: list[OpenOrder] = []
    unread: list[UnreadOrder] = []
    for raw in rows:
        value = raw.get("status")
        status = value.upper() if isinstance(value, str) else ""
        if status in _FINAL_ORDER_STATUSES:
            continue
        order = _open_from_coinbase(raw, resting=True) if status in _RESTING_ORDER_STATUSES else None
        if order is None or (status != "OPEN" and not _readable_queued_order(raw, order)):
            unread.append(_unread_identity(raw))
            continue
        # OPEN skips queued-order validation. Its trigger must still be a
        # price before the tick can compare stops across the whole pair.
        if status == "OPEN" and "stop_limit_stop_limit_gtc" in raw["order_configuration"]:
            price = order.stop_price
            if price is None or not price.is_finite() or price <= 0:
                unread.append(_unread_identity(raw))
                continue
        out.append(order)
    return out, tuple(unread)


def _unread_identity(raw: dict) -> UnreadOrder:
    """Who a row the snapshot cannot read may be: its ``client_order_id`` and ``BASE-QUOTE`` ``product_id``.

    Either is None when the row does not give it as a string the adapter can
    read: a ``client_order_id`` that is blank, and a ``product_id`` that is
    not ``BASE-QUOTE`` (``_product_base``).
    """
    client = raw.get("client_order_id")
    product = raw.get("product_id")
    return UnreadOrder(
        coid=client if isinstance(client, str) and client.strip() else None,
        pair=product if isinstance(product, str) and _product_base(product) is not None else None,
    )


def _may_be_own(unread: Collection[UnreadOrder], pair: str, wanted: set[str]) -> bool:
    """Whether a row of ``unread`` (rows a snapshot could not read) may be one of the arm's orders on ``pair``.

    Such a row may be the arm's unless its ``client_order_id`` is someone
    else's or it is on another product: one whose ``client_order_id`` or
    product cannot be read may be the arm's.
    """
    for row in unread:
        if row.coid is not None and _owning_coid(row.coid, wanted) is None:
            continue  # someone else's, by its client_order_id
        if row.pair is not None and row.pair != pair:
            continue  # on another product
        return True
    return False


def _open_from_coinbase(raw: dict, *, resting: bool = False) -> OpenOrder | None:
    if resting:
        # A partial fill never establishes the size of a still-working order:
        # the size is the one ``base_size`` its one configuration gives.
        config = raw.get("order_configuration")
        if not isinstance(config, dict) or len(config) != 1:
            return None
        box = next(iter(config.values()))
        qty = _optional_decimal(box.get("base_size")) if isinstance(box, dict) else None
        if qty is None or not qty.is_finite() or qty <= 0:
            return None
    else:
        qty = _optional_decimal(_coinbase_size(raw))
        if qty is None:
            return None
    return OpenOrder(
        id=str(raw.get("order_id", "")),
        coid=str(raw.get("client_order_id", "")),
        pair=str(raw.get("product_id", "")),
        side=str(raw.get("side", "")).lower(),
        qty=qty,
        stop_price=_coinbase_stop(raw),
        filled_qty=_executed_qty(raw),
    )


def _ref_from_coinbase(raw: dict, coid: str) -> OrderRef:
    """The ``OrderRef`` of a listed order row, crediting only what it executed.

    ``filled_qty`` is the row's ``filled_size``, the executed size
    (https://docs.cdp.coinbase.com/api-reference/advanced-trade-api/rest-api/orders/list-orders).
    "0", a missing field or an unreadable one means nothing executed, never
    the requested ``base_size``: a fresh dispatch that finds its coid already
    listed (``place_entry_with_stop``, ``place_stop``) credits only that.

    Only a row with a final ``status`` (FILLED, CANCELLED, EXPIRED or FAILED)
    credits its executed size here. A row still working (PENDING, QUEUED,
    OPEN or CANCEL_QUEUED) may execute more after this read, and a missing
    or unrecognized status proves nothing, so either credits nothing even
    with part of it executed. The caller then holds the coid as an unresolved
    intent, as for any live acknowledgement without a fill, and
    ``order_outcome`` settles what executed once the record shows a status
    it recognizes, without resending.
    """
    order = _open_from_coinbase(raw)
    qty = order.qty if order is not None else Decimal(0)
    status = str(raw.get("status") or "").upper()
    filled = (_executed_qty(raw) or Decimal(0)) if status in _FINAL_ORDER_STATUSES else Decimal(0)
    return OrderRef(
        id=str(raw.get("order_id", "")),
        coid=coid,
        pair=str(raw.get("product_id", "")),
        side=str(raw.get("side", "")).lower(),
        qty=qty,
        filled_qty=filled,
        stop_price=order.stop_price if order is not None else None,
    )


def _coinbase_size(raw: dict) -> Any:
    config = raw.get("order_configuration")
    if isinstance(config, dict):
        for box in config.values():
            if isinstance(box, dict) and "base_size" in box:
                return box["base_size"]
    return raw.get("filled_size")


def _owning_coid(client: str, wanted: set[str]) -> str | None:
    """The arm coid a ``client_order_id`` belongs to, as its fills name it, or None when it is not the arm's.

    A repaired stop's ``client_order_id`` is its own coid; an entry's
    protective stop's is the entry coid plus ``STOP_COID_SUFFIX``, and its
    fills name the entry coid (``_link_fills``).
    """
    if client in wanted:
        return client
    if client.endswith(STOP_COID_SUFFIX) and client[: -len(STOP_COID_SUFFIX)] in wanted:
        return client[: -len(STOP_COID_SUFFIX)]
    return None


def _left_to_sell(order: OpenOrder) -> Decimal:
    """What a resting order has left to sell: its size less what it executed, or 0 when either cannot be read."""
    if order.filled_qty is None or not order.filled_qty.is_finite() or not order.qty.is_finite():
        return Decimal(0)
    return max(order.qty - order.filled_qty, Decimal(0))


def _product_base(product_id: str) -> str | None:
    """The base currency of a ``BASE-QUOTE`` product id (``BTC`` for ``BTC-USD``), or None for any other id."""
    base, _, quote = product_id.partition("-")
    return base if base and quote and "-" not in quote else None


def _stop_configured(raw: dict) -> bool:
    """True unless the row's ``order_configuration`` is readable and names no stop.

    The configuration is one object keyed by the order type
    (https://docs.cdp.coinbase.com/api-reference/advanced-trade-api/rest-api/orders/list-orders):
    a key with ``stop`` or ``trigger`` in it is a stop-limit or a bracket
    with a trigger price. A row with no readable configuration could be any
    of them, so it counts as one.
    """
    config = raw.get("order_configuration")
    if not isinstance(config, dict) or not config:
        return True
    return any("stop" in str(key) or "trigger" in str(key) for key in config)


def _coinbase_stop(raw: dict) -> Decimal | None:
    config = raw.get("order_configuration")
    if not isinstance(config, dict):
        return None
    box = config.get("stop_limit_stop_limit_gtc")
    if not isinstance(box, dict):
        return None
    return _optional_decimal(box.get("stop_price"))


def _optional_decimal(raw: Any) -> Decimal | None:
    if raw in (None, ""):
        return None
    try:
        return Decimal(str(raw))
    except (ValueError, ArithmeticError, TypeError):
        return None


def _executed_qty(raw: dict) -> Decimal | None:
    """The order's executed size (``filled_size``), or None when unreadable."""
    executed = _optional_decimal(raw.get("filled_size"))
    if executed is None or not executed.is_finite() or executed < 0:
        return None
    return executed


def _entry_filled_qty(resp: Any, *, requested: Decimal) -> Decimal | None:
    """Read the confirmed IOC fill, using FILLED only when size is omitted."""
    if not isinstance(resp, dict) or resp.get("success") is not True:
        return None
    box = resp.get("success_response")
    if not isinstance(box, dict):
        return None
    raw = box.get("filled_size")
    if raw in (None, ""):
        return requested if str(box.get("status", "")).upper() == "FILLED" else None
    filled = _optional_decimal(raw)
    if filled is None or not filled.is_finite() or not Decimal(0) < filled <= requested:
        return None
    return filled


# Documented create-order failures that prove Coinbase refused the order.
_ORDER_REFUSALS = frozenset(
    {CoinbaseDocumentedOutcome.INSUFFICIENT_FUNDS, CoinbaseDocumentedOutcome.ORDER_MINIMUM_NOT_MET}
)


def _documented_refusal(resp: Any) -> str | None:
    """The refusal code when ``resp`` is a documented create-order failure.

    Only ``success: false`` with an ``error_response`` that
    ``classify_documented_response`` maps to a refusal counts. No response, a
    request-level error (authentication, rate limit), an unrecognized failure
    or an accepted order proves nothing about execution: ``None``.
    """
    if not isinstance(resp, dict) or resp.get("success") is not False:
        return None
    if not isinstance(resp.get("error_response"), dict):
        return None
    try:
        code = classify_documented_response(resp)
    except (TypeError, ValueError):
        return None
    return code if code in _ORDER_REFUSALS else None


def _order_ok(resp: Any) -> bool:
    if isinstance(resp, dict):
        success = resp.get("success")
        if success is True:
            return True
    return False


def _extract_order_id(resp: Any) -> str:
    if not isinstance(resp, dict):
        return ""
    success_response = resp.get("success_response")
    if isinstance(success_response, dict) and success_response.get("order_id"):
        return str(success_response.get("order_id", ""))
    success = resp.get("success")
    if isinstance(success, dict):
        return str(success.get("order_id", ""))
    nested = resp.get("order")
    if isinstance(nested, dict):
        return str(nested.get("order_id", ""))
    return ""


def _parse_coinbase_balances(payload: Any) -> list[Balance]:
    """Each List Accounts account as a ``Balance``: ``available_balance`` is free and ``hold`` is locked.

    A reply without an ``accounts`` list is an unreadable snapshot and raises
    ``RuntimeError``, never an account that holds nothing; so does an
    account that is not an object or has no finite ``available_balance``,
    since leaving it out would read its currency as zero. A ``hold`` that is
    missing, cannot be read, is not finite or is negative is 0: nothing
    counts as held unless Coinbase says it is.
    """
    accounts = payload.get("accounts") if isinstance(payload, dict) else None
    if not isinstance(accounts, list):
        raise RuntimeError("coinbase did not return a readable account list")  # noqa: TRY004 - a refusal the run maps
    out: list[Balance] = []
    for raw in accounts:
        if not isinstance(raw, dict):
            raise RuntimeError("coinbase listed an account it cannot read")  # noqa: TRY004 - a refusal the run maps
        balance = raw.get("available_balance")
        free = _optional_decimal(balance.get("value") if isinstance(balance, dict) else None)
        if free is None or not free.is_finite():
            raise RuntimeError("coinbase listed an account it cannot read")
        hold = raw.get("hold")
        locked = _optional_decimal(hold.get("value") if isinstance(hold, dict) else None)
        if locked is None or not locked.is_finite() or locked < 0:
            locked = Decimal(0)
        out.append(Balance(asset=str(raw.get("currency", "")), free=free, locked=locked))
    return out


def _parse_coinbase_fills(payload: Any) -> list[tuple[Fill, str]]:
    """Each List Fills row as a ``Fill`` and the ``order_id`` of the order it executed.

    A reply without a ``fills`` list is an unreadable snapshot and raises
    ``RuntimeError``, never a window without fills; so does a row that is not
    an object, lacks a finite ``size`` or ``price``, or gives a
    ``trade_time`` that is a number but no time (``_fill_ts``), since leaving
    it out could hide a fill of the arm's stop.
    """
    fills = payload.get("fills") if isinstance(payload, dict) else None
    if not isinstance(fills, list):
        raise RuntimeError("coinbase did not return a readable fill list")  # noqa: TRY004 - a refusal the run maps
    out: list[tuple[Fill, str]] = []
    for raw in fills:
        if not isinstance(raw, dict):
            raise RuntimeError("coinbase listed a fill it cannot read")  # noqa: TRY004 - a refusal the run maps
        fee = _optional_decimal(raw.get("commission"))
        asset = raw.get("commission_currency") or raw.get("fee_asset")
        qty = _optional_decimal(raw.get("size"))
        price = _optional_decimal(raw.get("price"))
        ts_ms = _fill_ts(raw.get("trade_time"))
        if qty is None or price is None or not qty.is_finite() or not price.is_finite() or ts_ms is None:
            raise RuntimeError("coinbase listed a fill it cannot read")
        fill = Fill(
            id=raw["entry_id"] if isinstance(raw.get("entry_id"), str) else "",
            coid=str(raw.get("client_order_id", "")),
            pair=str(raw.get("product_id", "")),
            # Documented as BUY / SELL; the engine compares lowercase sides.
            side=str(raw.get("side", "")).lower(),
            qty=qty,
            price=price,
            fee=fee if fee is not None and fee.is_finite() else None,
            fee_asset=asset.strip() if isinstance(asset, str) and asset.strip() else None,
            ts_ms=ts_ms,
        )
        out.append((fill, str(raw.get("order_id") or "")))
    return out


def _fill_ts(raw: Any) -> int | None:
    """A ``trade_time`` given as seconds, in milliseconds: 0 when it is no number, None when it is no time.

    A missing ``trade_time``, or one that is not a number (an RFC 3339
    string), reads as 0, as it always has. A number that is not finite, or
    too large to count in milliseconds (``1E+999999``), is None, so the
    caller refuses the row with ``RuntimeError``, where turning it into
    milliseconds would raise ``ValueError`` (NaN), ``OverflowError`` (an
    infinity) or ``decimal.Overflow`` (``1E+999999``).
    """
    stamp = _optional_decimal(raw)
    if stamp is None:
        return 0
    if not stamp.is_finite():
        return None
    try:
        return int(stamp * 1000)
    except ArithmeticError:
        return None
