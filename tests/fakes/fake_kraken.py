"""Fake Kraken transport for tests.

Records every POST and GET. Private POST responses are queued. Public GETs
return AssetPairs and Ticker shapes. OpenOrders and ClosedOrders do not
consume the AddOrder queue.

The `api_key_info` / `api_key_info_error` knobs stub the
`GetApiKeyInfo` endpoint. `api_key_info=None` (the default) means the
endpoint replies with `EAPI:Invalid key: Permission denied`, mirroring
a key that cannot probe its own permissions. Anything truthy replaces
the success body. `api_key_info_error` is a string surfaced in the
`error` field; it overrides `api_key_info` when set so callers can
exercise the "permission denied" branch directly.

`balances` answers the account reads (`Balance`, and an empty
`TradesHistory`) from state instead of the queue, so a multi-tick test
can move the account and the order books (`set_order_books`) between
ticks while one transport keeps the whole call log. `order_info` builds
one documented OpenOrders / ClosedOrders row, including `vol_exec`.

Once order books are set, Query Orders Info answers from them (open and
closed rows, by txid), and a Cancel Order that the venue answers as done
(no `error`, not `pending`) moves that order from the open book to the
closed book as `canceled`. A cancel answered with an error, or as pending,
leaves the order open: the fake never shows a cancel it did not apply.
"""

from __future__ import annotations

from dataclasses import dataclass

_DEFAULT_PAIR = {
    "ordermin": "0.0001",
    "costmin": "0.5",
    "lot_decimals": 8,
    "pair_decimals": 5,
}


@dataclass
class RecordedCall:
    """One POST the venue made through the transport."""

    url: str
    form: dict[str, str]
    headers: dict[str, str]


class FakeKrakenTransport:
    """Returns the next body in `responses` for each non-lookup POST.

    `rate_limit_first_n` makes that many AddOrder posts return
    `EAPI:Rate limit exceeded`. `open_orders` / `closed_orders` are returned
    whole for those endpoints. `api_key_info` / `api_key_info_error` cover
    the GetApiKeyInfo endpoint.
    """

    def __init__(
        self,
        responses: list[dict] | None = None,
        *,
        withdraw_methods: list | dict | None = None,
        rate_limit_first_n: int = 0,
        permission_error_on: set[str] | None = None,
        asset_pairs: dict | None = None,
        ticker_last: str = "100000",
        open_orders: dict | None = None,
        closed_orders: dict | None = None,
        api_key_info: object = None,
        api_key_info_error: str | None = None,
        balances: dict[str, str] | None = None,
    ) -> None:
        self._responses = list(responses or [])
        self.balances = None if balances is None else dict(balances)
        self._withdraw_methods = withdraw_methods
        self._rate_limit_first = rate_limit_first_n
        self._permission_error_on = permission_error_on or set()
        self._asset_pairs = asset_pairs
        self._ticker_last = ticker_last
        self._open_orders = open_orders
        self._closed_orders = closed_orders
        self._api_key_info = api_key_info
        self._api_key_info_error = api_key_info_error
        self.calls: list[RecordedCall] = []
        self.gets: list[str] = []

    def get(self, url: str, headers: dict[str, str] | None = None) -> dict:
        del headers
        self.gets.append(url)
        pair = _query_value(url, "pair") or "XBTUSD"
        if "AssetPairs" in url:
            row = dict(_DEFAULT_PAIR)
            if self._asset_pairs and pair in self._asset_pairs:
                row = dict(self._asset_pairs[pair])
            elif self._asset_pairs:
                row = dict(next(iter(self._asset_pairs.values())))
            return {"error": [], "result": {pair: row}}
        if "Ticker" in url:
            return {"error": [], "result": {pair: {"c": [self._ticker_last, "1"]}}}
        return {"error": [], "result": {}}

    def post(self, url: str, form: dict[str, str], headers: dict[str, str]) -> dict:
        self.calls.append(RecordedCall(url=url, form=dict(form), headers=dict(headers)))
        endpoint = url.rsplit("/", 1)[-1]
        if endpoint in self._permission_error_on:
            return {"error": ["EAPI:Invalid key: Permission denied"]}
        if self.balances is not None and endpoint == "Balance":
            return {"error": [], "result": dict(self.balances)}
        if self.balances is not None and endpoint == "TradesHistory":
            return {"error": [], "result": {"trades": {}, "count": 0}}
        if endpoint == "OpenOrders":
            return self._open_orders or {"error": [], "result": {"open": {}}}
        if endpoint == "ClosedOrders":
            return self._closed_orders or {"error": [], "result": {"closed": {}}}
        if endpoint == "QueryOrders" and self._has_books():
            asked = [txid for txid in str(form.get("txid", "")).split(",") if txid]
            known = {**self._book("closed"), **self._book("open")}
            return {"error": [], "result": {txid: dict(known[txid]) for txid in asked if txid in known}}
        if endpoint == "CancelOrder":
            reply = self._responses.pop(0) if self._responses else {"error": [], "result": {"count": 1}}
            self._apply_cancel(str(form.get("txid", "")), reply)
            return reply
        if endpoint == "AddOrder" and self._rate_limit_first > 0:
            self._rate_limit_first -= 1
            return {"error": ["EAPI:Rate limit exceeded"]}
        if endpoint == "GetApiKeyInfo":
            return self._api_key_info_response()
        if endpoint == "WithdrawMethods":
            if self._withdraw_methods is None:
                return {"error": ["EAPI:Invalid key: Permission denied"]}
            if isinstance(self._withdraw_methods, list):
                return {"result": self._withdraw_methods}
            return self._withdraw_methods
        if not self._responses:
            return {"error": [], "result": {}}
        return self._responses.pop(0)

    def set_order_books(self, *, open_rows: dict | None = None, closed_rows: dict | None = None) -> None:
        """Replace what OpenOrders and ClosedOrders return, keyed by txid."""
        self._open_orders = {"error": [], "result": {"open": dict(open_rows or {})}}
        self._closed_orders = {
            "error": [],
            "result": {"closed": dict(closed_rows or {}), "count": len(closed_rows or {})},
        }

    def _has_books(self) -> bool:
        return self._open_orders is not None or self._closed_orders is not None

    def _book(self, bucket: str) -> dict:
        payload = self._open_orders if bucket == "open" else self._closed_orders
        result = payload.get("result") if isinstance(payload, dict) else None
        book = result.get(bucket) if isinstance(result, dict) else None
        return book if isinstance(book, dict) else {}

    def _apply_cancel(self, txid: str, reply: object) -> None:
        """Move ``txid`` to the closed book when ``reply`` says the cancel was done."""
        if not isinstance(reply, dict) or reply.get("error"):
            return
        result = reply.get("result")
        if isinstance(result, dict) and result.get("pending"):
            return
        open_book = self._book("open")
        if txid not in open_book:
            return
        row = open_book.pop(txid)
        if self._closed_orders is None:
            self._closed_orders = {"error": [], "result": {"closed": {}, "count": 0}}
        closed = self._closed_orders.setdefault("result", {}).setdefault("closed", {})
        # Moving an order into a complete book must keep its reported total in sync.
        result = self._closed_orders["result"]
        if txid not in closed and type(result.get("count")) is int and result["count"] == len(closed):
            result["count"] += 1
        closed[txid] = {**row, "status": "canceled"}

    def _api_key_info_response(self) -> dict:
        if self._api_key_info_error is not None:
            return {"error": [self._api_key_info_error], "result": {}}
        if self._api_key_info is None:
            # Permission denied is the historical default; matches the
            # old WithdrawMethods behavior the fake emulated.
            return {"error": ["EAPI:Invalid key: Permission denied"], "result": {}}
        return {"error": [], "result": self._api_key_info}


def order_info(
    *,
    vol: str,
    vol_exec: str | None,
    status: str,
    pair: str,
    side: str = "buy",
    ordertype: str = "market",
    cl_ord_id: str | None = None,
    userref: int = 0,
    refid: str | None = None,
    stopprice: str = "0.00000000",
) -> dict:
    """One documented Kraken order-info row (OpenOrders / ClosedOrders).

    ``vol`` is the requested volume and ``vol_exec`` the executed volume;
    ``vol_exec=None`` leaves the field out. ``refid`` names the order that
    created this one (a conditional close names its entry).
    """
    row: dict = {
        "refid": refid,
        "userref": userref,
        "status": status,
        "descr": {"pair": pair, "type": side, "ordertype": ordertype, "price": stopprice},
        "vol": vol,
        "stopprice": stopprice,
        "misc": "",
    }
    if vol_exec is not None:
        row["vol_exec"] = vol_exec
    if cl_ord_id is not None:
        row["cl_ord_id"] = cl_ord_id
    return row


def _query_value(url: str, key: str) -> str:
    marker = f"{key}="
    if marker not in url:
        return ""
    return url.split(marker, 1)[1].split("&", 1)[0]
