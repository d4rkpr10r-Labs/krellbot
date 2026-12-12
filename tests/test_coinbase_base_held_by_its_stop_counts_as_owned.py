"""Coinbase counts the base the arm's own resting stop holds as the arm's.

Coinbase's List Accounts answers each account's ``available_balance`` and its
``hold``. Base a resting sell order holds is in ``hold``, not in
``available_balance``. The snapshot keeps ``available_balance`` as
``Balance.free`` and reads ``hold`` as ``Balance.locked``.
``CoinbaseVenue.held_by_own_stops`` says how much of that hold the arm's own
stops on the pair have left to sell. Every other sell the snapshot lists on
the base takes what it has left from the hold first, unless together they
have more left than the whole hold. A stop is the arm's when its
``client_order_id`` is an arm coid, or an arm coid plus ``_stop``.
``run.tick`` and ``run.close_position`` add this to the free base, and what
the arm owns stays bounded by its journal, however much its stop holds. So
while the arm's stop holds the whole position:

* no second entry is sent;
* an exit cancels the stop and then sells;
* Close sells the strategy's quantity.

What a sell the person placed by hand holds never counts while List Orders
lists it and the sells listed fit in the hold, and a hold that no order
explains never counts while no stop of the arm's is listed. Quote cash stays
``available_balance``.

The account below answers as Coinbase documents List Accounts, List Orders,
List Fills, Create Order and Cancel Orders. Reading a resting stop-limit
sell's base as ``hold``, and as not in ``available_balance``, is how this
file reads those fields' documented meaning; nothing here checks it against
the live API. The tests that set ``holds_stops`` False cover the other
reading, where Coinbase would leave a stop's base available. The release gate
is patched in-process (``live_capable_release``); ``PAPER_ONLY_RELEASE`` stays
True.
"""

from __future__ import annotations

import json
import urllib.parse
from decimal import Decimal
from pathlib import Path

import pytest
from fakes.fake_coinbase import FakeCoinbaseTransport, RecordedCall, order_record
from fakes.live_grant import write_grant

from krellbot import journal as kb_journal
from krellbot import run
from krellbot.config import ArmedPack, Config, save_config
from krellbot.pack.model import Candle
from krellbot.venues.base import Balance, OpenOrder, Truth
from krellbot.venues.coinbase import CoinbaseVenue

PACK = "own-stop-hold"
VERSION = "1.0.0"
H = 3_600_000
ENTRY_BAR = 2 * H
NOW = 1_700_000_000
PAIR, BASE, QUOTE = "BTC-USD", "BTC", "USD"
QTY = Decimal("0.5")  # what the arm bought, as its journal records it
PRICE = Decimal(10)  # what a market order executes at
STOP = "6"  # the arm's stop: half the entry bar's close, as the crossing pack's stop rule gives
THEIRS = Decimal(2)  # base of the person's own, held by a sell they placed by hand

COINBASE_KEY = "organizations/fake-org/apiKeys/fake-coinbase-key-001"
COINBASE_SECRET = "AQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQGKiOPddAnxlf1S2y08ul1yymcJvx2UEhvzdIgBtA9vXA=="
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "venues" / "coinbase"
ORDERS_PATH = "/api/v3/brokerage/orders"
CANCEL_PATH = "/api/v3/brokerage/orders/batch_cancel"
EDIT_PATH = "/api/v3/brokerage/orders/edit"
FINAL = frozenset({"FILLED", "CANCELLED", "EXPIRED", "FAILED"})
LIST_ORDERS_FILTERS = (("product_ids", "product_id"), ("order_status", "status"), ("order_ids", "order_id"))
PRODUCT = {
    "product_id": PAIR,
    "base_increment": "0.00000001",
    "quote_increment": "0.01",
    "base_min_size": "0.00000001",
    "quote_min_size": "1",
    "price": str(PRICE),
}

# The crossing pack enters when close crosses above sma2 and exits when it crosses below.
CROSSING = {
    "indicators": {"sma2": {"fn": "sma", "src": "close", "len": 2}},
    "entry": ["close", "crosses_above", "sma2"],
    "exit": ["close", "crosses_below", "sma2"],
    "risk": {"max_account_pct": 100, "stop": {"type": "pct", "pct": 50}},
}
ENTRY = ("10", "10", "12")  # entry signal on bar 2
HOLD = (*ENTRY, "13")  # bar 3 neither enters nor exits
EXIT = (*HOLD, "10")  # exit signal on bar 4

# Entry, exit and stop as the DCA starter (``packs/modes/mode-dca.json``) has them:
# the entry is true on every bar.
ALWAYS = {
    "indicators": {"anchor": {"fn": "sma", "src": "close", "len": 2}},
    "entry": {"all": [["close", ">", 0], ["anchor", ">", 0]]},
    "exit": ["close", "<=", 0],
    "risk": {"max_account_pct": 5, "stop": {"type": "pct", "pct": 15}},
}
FLAT = ("10", "10", "10", "10")  # the entry is true on bar 3, as on every bar
DCA_STOP = "8.5"  # 15% under the close of 10: the stop the entry rested, which no bar raises

# The entry coid of another pack's arm, on BTC-USDC: its stops share the BTC account with this arm's.
ANOTHER_ARM = run.coid_for(
    pack_id="another-pack", pack_version=VERSION, venue="coinbase", pair="BTC-USDC", bar_ts=ENTRY_BAR, intent="entry"
)


def _candle(i: int, close: str) -> Candle:
    c = Decimal(close)
    return Candle(ts_ms=i * H, open=c, high=c + 1, low=c - 1, close=c, volume=Decimal(100))


def _bars(closes: tuple[str, ...]) -> list[Candle]:
    return [_candle(i, close) for i, close in enumerate(closes)]


def _bar_ts(closes: tuple[str, ...]) -> int:
    return (len(closes) - 1) * H


def _coid(intent: str, bar_ts: int, *, pack: str = PACK) -> str:
    return run.coid_for(pack_id=pack, pack_version=VERSION, venue="coinbase", pair=PAIR, bar_ts=bar_ts, intent=intent)


def _documented(name: str) -> dict:
    lines = (FIXTURES / f"{name}.json").read_text(encoding="utf-8").splitlines()
    assert lines[0].startswith("#")
    return json.loads("\n".join(lines[1:]))


# ---- the account, as Coinbase documents it ---------------------------------------------


def _entry_row(coid: str) -> dict:
    """The arm's entry: a market buy of QTY that executed in full."""
    return order_record(
        client_order_id=coid, status="FILLED", filled_size=str(QTY), base_size=str(QTY), product_id=PAIR, side="BUY"
    )


def _stop_row(
    client_order_id: str,
    size: Decimal,
    *,
    filled: str = "0",
    stop: str = STOP,
    status: str = "OPEN",
    product_id: str = PAIR,
) -> dict:
    """A stop-limit sell: the arm's when its ``client_order_id`` is an arm coid (or one plus ``_stop``)."""
    return order_record(
        client_order_id=client_order_id,
        status=status,
        filled_size=filled,
        base_size=str(size),
        product_id=product_id,
        side="SELL",
        stop_price=stop,
    )


def _limit_row(client_order_id: str, side: str, size: Decimal, limit_price: str) -> dict:
    """A limit order the person placed by hand: a buy holds the quote it would spend, a sell its base."""
    row = order_record(
        client_order_id=client_order_id, status="OPEN", filled_size="0", base_size=str(size), product_id=PAIR, side=side
    )
    row["order_type"] = "LIMIT"
    row["order_configuration"] = {
        "limit_limit_gtc": {"base_size": str(size), "limit_price": limit_price, "post_only": False}
    }
    return row


class _Account(FakeCoinbaseTransport):
    """A Coinbase account whose List Accounts says what its open orders hold.

    ``totals`` is what each currency's account holds in all. List Accounts
    answers each account's ``available_balance`` and ``hold``: the base a
    working sell has left to sell is held, and so is the quote a working
    limit buy would spend. With ``holds_stops`` False, Coinbase holds nothing
    for a resting stop and its base stays available. ``other_holds`` adds a
    hold that no order explains, such as a pending transfer. ``behind`` names
    the client order ids whose row List Orders still shows as it was, though
    the order executed in full and Coinbase holds nothing for it any more.
    ``unread_executed`` names those whose row List Orders gives without its
    ``filled_size``, while Coinbase holds what they have left.

    List Orders applies the ``product_ids``, ``order_status`` and
    ``order_ids`` filters. List Fills shows ``fill_rows``. Create Order rests
    a stop-limit sell, or refuses it as Coinbase documents when the base
    available is short. A market order executes in full at PRICE, moves both
    balances and adds a fill; one that the available balance cannot cover is
    refused. Cancel Orders and Edit Order answer as the shared fake does,
    over these rows.
    """

    def __init__(self, *, totals: dict[str, Decimal], rows: list[dict]) -> None:
        super().__init__(product=dict(PRODUCT))
        self.totals = {QUOTE: Decimal(1000), **totals}
        self.rows = [json.loads(json.dumps(row)) for row in rows]
        self.fill_rows: list[dict] = []
        self.other_holds: dict[str, Decimal] = {}
        self.holds_stops = True
        self.behind: set[str] = set()
        self.unread_executed: set[str] = set()

    def cancel_rows(self) -> list[dict]:
        return self.rows

    def held(self, currency: str) -> Decimal:
        """What Coinbase holds of ``currency``: what working orders have left, and ``other_holds``."""
        held = self.other_holds.get(currency, Decimal(0))
        for row in self.rows:
            if row["status"] in FINAL or row["client_order_id"] in self.behind:
                continue
            base, _, quote = row["product_id"].partition("-")
            [(kind, box)] = row["order_configuration"].items()
            left = Decimal(box["base_size"]) - Decimal(row.get("filled_size") or "0")
            if row["side"] == "SELL" and currency == base and (self.holds_stops or "stop" not in kind):
                held += left
            elif row["side"] == "BUY" and currency == quote and "limit_price" in box:
                held += left * Decimal(box["limit_price"])
        return held

    def available(self, currency: str) -> Decimal:
        return self.totals.get(currency, Decimal(0)) - self.held(currency)

    def get(self, url: str, headers: dict[str, str]) -> dict:
        if "/brokerage/accounts" in url:
            self.calls.append(RecordedCall(method="GET", url=url, headers=dict(headers)))
            return {
                "accounts": [
                    {
                        "uuid": f"account-{currency.lower()}",
                        "name": f"{currency} Wallet",
                        "currency": currency,
                        "available_balance": {"value": str(self.available(currency)), "currency": currency},
                        "hold": {"value": str(self.held(currency)), "currency": currency},
                        "active": True,
                        "ready": True,
                    }
                    for currency in sorted(self.totals)
                ],
                "has_next": False,
                "cursor": "",
                "size": len(self.totals),
            }
        if "orders/historical/batch" in url:
            self.calls.append(RecordedCall(method="GET", url=url, headers=dict(headers)))
            query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
            rows = [
                json.loads(json.dumps(row))
                for row in self.rows
                if all(row[field] in query[name] for name, field in LIST_ORDERS_FILTERS if name in query)
            ]
            for row in rows:
                if row["client_order_id"] in self.unread_executed:
                    row.pop("filled_size", None)
            return {"orders": rows, "has_next": False, "cursor": ""}
        if "orders/historical/fills" in url:
            self.calls.append(RecordedCall(method="GET", url=url, headers=dict(headers)))
            return {"fills": [dict(row) for row in self.fill_rows], "cursor": ""}
        return super().get(url, headers)

    def post(self, url: str, body: dict, headers: dict[str, str]) -> dict:
        if not url.endswith(ORDERS_PATH):
            return super().post(url, body, headers)
        self.calls.append(
            RecordedCall(method="POST", url=url, headers=dict(headers), body=json.loads(json.dumps(body)))
        )
        coid, side = body["client_order_id"], body["side"]
        [(kind, box)] = body["order_configuration"].items()
        size = Decimal(box["base_size"])
        if kind == "stop_limit_stop_limit_gtc":
            if self.holds_stops and size > self.available(BASE):
                return _documented("insufficient_funds")
            row = _stop_row(coid, size, stop=box["stop_price"])
            self.rows.append(row)
            return {
                "success": True,
                "success_response": {
                    "order_id": row["order_id"],
                    "product_id": PAIR,
                    "side": side,
                    "client_order_id": coid,
                },
            }
        if (side == "SELL" and size > self.available(BASE)) or (side == "BUY" and size * PRICE > self.available(QUOTE)):
            return _documented("insufficient_funds")
        row = order_record(
            client_order_id=coid,
            status="FILLED",
            filled_size=str(size),
            base_size=str(size),
            product_id=PAIR,
            side=side,
        )
        self.rows.append(row)
        sign = Decimal(1) if side == "BUY" else Decimal(-1)
        self.totals[BASE] = self.totals.get(BASE, Decimal(0)) + sign * size
        self.totals[QUOTE] -= sign * size * PRICE
        self.fill_rows.append(
            {
                "entry_id": f"fill-{row['order_id']}",
                "trade_id": f"trade-{row['order_id']}",
                "order_id": row["order_id"],
                "trade_time": "2026-11-26T10:00:00Z",
                "trade_type": "FILL",
                "price": str(PRICE),
                "size": str(size),
                "commission": "0.01",
                "product_id": PAIR,
                "side": side,
            }
        )
        return {
            "success": True,
            "success_response": {
                "order_id": row["order_id"],
                "product_id": PAIR,
                "side": side,
                "client_order_id": coid,
                "status": "FILLED",
            },
        }

    def sent(self) -> list[tuple[str, object]]:
        """Every order request, in order: a cancel (its order ids), an edit, or an order (its side or stop, and size)."""
        out: list[tuple[str, object]] = []
        for call in self.calls:
            if call.method != "POST" or call.body is None:
                continue
            if call.url.endswith(CANCEL_PATH):
                out.append(("cancel", list(call.body["order_ids"])))
            elif call.url.endswith(EDIT_PATH):
                out.append(("edit", call.body["order_id"]))
            elif call.url.endswith(ORDERS_PATH):
                [(kind, box)] = call.body["order_configuration"].items()
                what = "stop" if kind == "stop_limit_stop_limit_gtc" else call.body["side"].lower()
                out.append((what, Decimal(box["base_size"])))
        return out

    def status_of(self, client_order_id: str) -> str:
        [status] = [row["status"] for row in self.rows if row["client_order_id"] == client_order_id]
        return status


def _venue(transport: FakeCoinbaseTransport) -> CoinbaseVenue:
    return CoinbaseVenue(
        COINBASE_KEY, COINBASE_SECRET, transport, product_id=PAIR, now_fn=lambda: NOW, nonce_fn=lambda: "aa" * 16
    )


def _held_by_its_stop(entry_coid: str, *, stop: str = STOP, theirs: tuple[dict, ...] = ()) -> _Account:
    """The arm's stop rests on all of QTY, beside ``theirs``: Coinbase holds the base each of them has left."""
    held_for_them = sum(
        (Decimal(r["order_configuration"]["stop_limit_stop_limit_gtc"]["base_size"]) for r in theirs), Decimal(0)
    )
    return _Account(
        totals={BASE: QTY + held_for_them},
        rows=[_entry_row(entry_coid), _stop_row(entry_coid + "_stop", QTY, stop=stop), *theirs],
    )


# ---- one live arm --------------------------------------------------------------------------


@pytest.fixture
def live_env(home, monkeypatch, live_capable_release):
    monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "1")
    return home


def _arm(home: Path, rules: dict, *, starting_cash: Decimal | None = Decimal(1000)) -> None:
    body = {
        "schema_version": 1,
        "id": PACK,
        "version": VERSION,
        "label": "Own stop hold",
        "author": "krellbot tests",
        "timeframe": "1h",
        **rules,
        "markets": [{"venue": "coinbase", "pair": PAIR}],
    }
    path = home / "packs" / f"{PACK}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(body), encoding="utf-8")
    armed = ArmedPack(
        pack_path=str(path),
        pack_sha256="0" * 64,
        pack_id=PACK,
        pack_version=VERSION,
        venue="coinbase",
        pair=PAIR,
        cap=Decimal(100),
        stop=Decimal(5),
        mode="live",
        starting_cash=starting_cash,
        requires_license=False,
        armed_at_ts=1,
    )
    save_config(home, Config(armed=[armed]))
    write_grant(home, venue="coinbase", pair=PAIR)


def _entered(home: Path, rules: dict = CROSSING) -> str:
    """Arm the pack live; its journal records the entry of QTY on ENTRY_BAR. Returns the entry's coid."""
    _arm(home, rules)
    coid = _coid("entry", ENTRY_BAR)
    kb_journal.append(
        {
            "ts": 2,
            "kind": "tick",
            "venue": "coinbase",
            "pack": PACK,
            "bar_ts": ENTRY_BAR,
            "detail": {
                "pair": PAIR,
                "mode": "live",
                "reason": "entry",
                "entry_qty": str(QTY),
                "exit_qty": "0",
                "stop_qty": "0",
                "entry_coid": coid,
            },
        }
    )
    return coid


def _tick(home: Path, account: _Account, closes: tuple[str, ...]) -> int:
    return run.tick(
        venue="coinbase",
        venue_obj=_venue(account),
        reader=lambda _venue, _pair: _bars(closes),
        home=home,
        clock=lambda: NOW + 60,
    )


def _close(home: Path, account: _Account) -> run.ClosePositionResult:
    return run.close_position(
        venue="coinbase",
        pair=PAIR,
        confirmation=PAIR,
        open_venue=lambda _armed: (_venue(account), lambda _venue, _pair: _bars(HOLD)),
        home=home,
        clock=lambda: NOW,
    )


def _record_at(home: Path, bar_ts: int) -> dict:
    [record] = [
        r
        for r in kb_journal.read_records_lenient(home)
        if r.get("kind") == "tick"
        and r.get("pack") == PACK
        and r.get("bar_ts") == bar_ts
        and "resolved_coid" not in r["detail"]
    ]
    return record


def _owned_after(home: Path, closes: tuple[str, ...]) -> Decimal:
    return Decimal(_record_at(home, _bar_ts(closes))["detail"]["owned_qty_after"])


WAYS_OUT = pytest.mark.parametrize("way_out", ["exit", "close"])


def _sell_out(home: Path, account: _Account, way_out: str) -> None:
    """Exit on the pack's exit bar, or Close: either goes through without a refusal, for all of QTY."""
    if way_out == "exit":
        assert _tick(home, account, EXIT) == 0
        detail = _record_at(home, _bar_ts(EXIT))["detail"]
        assert (detail["reason"], detail["intent_refused"]) == ("exit", None)
    else:
        result = _close(home, account)
        assert (result.code, result.ok, result.requested_qty) == ("close_pending", True, QTY)


# ---- the adapter -----------------------------------------------------------------------------


def test_the_snapshot_keeps_available_as_free_and_reads_each_hold_as_locked():
    entry_coid = _coid("entry", ENTRY_BAR)
    account = _Account(
        totals={BASE: Decimal(3), QUOTE: Decimal(1500)},
        rows=[
            _stop_row(entry_coid + "_stop", QTY),
            _stop_row("my-own-stop", THEIRS, stop="5"),
            _limit_row("my-limit-buy", "BUY", Decimal(50), "10"),
        ],
    )

    balances = {b.asset: (b.free, b.locked) for b in _venue(account).snapshot().balances}

    assert balances == {BASE: (Decimal("0.5"), Decimal("2.5")), QUOTE: (Decimal(1000), Decimal(500))}


@pytest.mark.parametrize(
    "hold",
    [
        pytest.param(None, id="missing"),
        pytest.param({}, id="no-value"),
        pytest.param({"value": ""}, id="blank"),
        pytest.param({"value": "two"}, id="not-a-number"),
        pytest.param({"value": "-1"}, id="negative"),
        pytest.param({"value": "NaN"}, id="nan"),
        pytest.param({"value": "Infinity"}, id="infinite"),
        pytest.param("0.5", id="not-an-object"),
    ],
)
def test_a_hold_coinbase_does_not_state_readably_holds_nothing(hold):
    account: dict = {"currency": BASE, "available_balance": {"value": "0.25", "currency": BASE}}
    if hold is not None:
        account["hold"] = hold
    transport = FakeCoinbaseTransport(accounts={"accounts": [account], "has_next": False})

    [balance] = _venue(transport).snapshot().balances

    assert (balance.asset, balance.free, balance.locked) == (BASE, Decimal("0.25"), Decimal(0))


def test_only_the_arms_own_resting_stops_count_toward_what_it_holds():
    entry_coid = _coid("entry", ENTRY_BAR)
    repaired = _coid("stop", 3 * H)
    account = _Account(
        totals={BASE: Decimal("102.6")},
        rows=[
            _entry_row(entry_coid),
            _stop_row(entry_coid + "_stop", QTY, filled="0.1"),  # the entry's stop: 0.4 left to sell
            _stop_row(repaired, Decimal("0.2")),  # a stop the tick repaired, under its own coid
            _stop_row("my-own-stop", Decimal(40)),
            _stop_row("", Decimal(30)) | {"order_id": "order-hand-untagged"},
            _stop_row("someone_stop", Decimal(20)),
            _limit_row("my-limit-sell", "SELL", Decimal(5), "20"),
            _stop_row(entry_coid + "_stop", Decimal(1), product_id="ETH-USD") | {"order_id": "order-eth-stop"},
        ],
    )
    venue = _venue(account)
    truth = venue.snapshot()
    assert {b.asset: (b.free, b.locked) for b in truth.balances}[BASE] == (Decimal(7), Decimal("95.6"))

    def held(own: set[str]) -> Decimal:
        return venue.held_by_own_stops(truth, PAIR, base=BASE, own=own)

    assert held({entry_coid, repaired}) == Decimal("0.6")
    assert held({entry_coid}) == Decimal("0.4")
    assert held({repaired}) == Decimal("0.2")
    assert held({_coid("entry", ENTRY_BAR, pack="another-pack")}) == 0
    assert held(set()) == 0
    assert held({""}) == 0


def _own_stop(entry_coid: str, **fields) -> OpenOrder:
    """The entry's stop for QTY, as a snapshot's open orders give it."""
    return OpenOrder(
        **{
            "id": "order-own-stop",
            "coid": entry_coid + "_stop",
            "pair": PAIR,
            "side": "sell",
            "qty": QTY,
            "stop_price": Decimal(STOP),
            "filled_qty": Decimal(0),
            **fields,
        }
    )


@pytest.mark.parametrize(("hold", "counted"), [("0.25", "0.25"), ("0", "0"), ("3", "0.5")])
def test_what_the_arms_stop_counts_for_is_never_more_than_the_account_holds(hold, counted):
    entry_coid = _coid("entry", ENTRY_BAR)
    truth = Truth(balances=[Balance(BASE, free=Decimal(0), locked=Decimal(hold))], open_orders=[_own_stop(entry_coid)])

    held = _venue(FakeCoinbaseTransport()).held_by_own_stops(truth, PAIR, base=BASE, own={entry_coid})

    assert held == Decimal(counted)


@pytest.mark.parametrize(
    ("stop_fields", "balances"),
    [
        pytest.param({"filled_qty": None}, [Balance(BASE, Decimal(0), QTY)], id="executed-size-unread"),
        pytest.param({"qty": Decimal("NaN")}, [Balance(BASE, Decimal(0), QTY)], id="size-unread"),
        pytest.param({"stop_price": None}, [Balance(BASE, Decimal(0), QTY)], id="not-a-stop"),
        pytest.param({"side": "buy"}, [Balance(BASE, Decimal(0), QTY)], id="a-buy"),
        pytest.param({}, [], id="no-base-account"),
        pytest.param({}, [Balance(BASE, Decimal(0), QTY), Balance(BASE, Decimal(0), QTY)], id="two-base-accounts"),
    ],
)
def test_nothing_counts_without_a_readable_sell_stop_and_one_base_account(stop_fields, balances):
    entry_coid = _coid("entry", ENTRY_BAR)
    truth = Truth(balances=balances, open_orders=[_own_stop(entry_coid, **stop_fields)])

    held = _venue(FakeCoinbaseTransport()).held_by_own_stops(truth, PAIR, base=BASE, own={entry_coid})

    assert held == 0


@pytest.mark.parametrize(
    ("theirs", "hold", "counted"),
    [
        # A sell of the person's on a BTC product takes what it has left first.
        pytest.param({"stop_price": None}, "2.5", "0.5", id="coinbase-holds-both"),
        pytest.param({"stop_price": None}, "2", "0", id="the-hold-is-all-theirs"),
        pytest.param({"pair": "BTC-EUR", "stop_price": None}, "2", "0", id="another-quote-of-the-base"),
        pytest.param({"filled_qty": Decimal("1.5")}, "1", "0.5", id="theirs-part-executed"),
        pytest.param({"filled_qty": Decimal("1.5")}, "0.5", "0", id="theirs-part-executed-all-theirs"),
        pytest.param({"filled_qty": THEIRS}, "0.5", "0.5", id="theirs-fully-executed"),
        # One that has more left than the whole hold: the hold is not shared out, as with no other sell.
        pytest.param({"qty": Decimal(5)}, "2", "0.5", id="theirs-more-than-the-whole-hold"),
        pytest.param({"qty": Decimal(5)}, "0.25", "0.25", id="theirs-more-than-a-hold-short-of-the-stop"),
        # One whose size or executed size cannot be read takes nothing, as the arm's own stop would count nothing.
        pytest.param({"filled_qty": None}, "2.2", "0.5", id="theirs-executed-unread"),
        pytest.param({"qty": Decimal("NaN")}, "3", "0.5", id="theirs-size-unread"),
        # An order that is not a sell on a BASE-QUOTE product of BTC takes nothing; 1.7 more is held for a transfer.
        pytest.param({"side": "buy", "stop_price": None}, "2.2", "0.5", id="a-buy"),
        pytest.param({"pair": "ETH-USD"}, "2.2", "0.5", id="another-base"),
        pytest.param({"pair": "BTC-PERP-INTX"}, "2.2", "0.5", id="not-a-base-quote-product"),
        pytest.param({"pair": ""}, "2.2", "0.5", id="no-product"),
    ],
)
def test_the_hold_goes_first_to_every_other_sell_listed_on_the_base(theirs, hold, counted):
    """The arm's stop has 0.5 left to sell; an order of the person's rests beside it, a stop for 2 unless named."""
    entry_coid = _coid("entry", ENTRY_BAR)
    their_order = OpenOrder(
        **{
            "id": "order-theirs",
            "coid": "my-own-order",
            "pair": PAIR,
            "side": "sell",
            "qty": THEIRS,
            "stop_price": Decimal(5),
            "filled_qty": Decimal(0),
            **theirs,
        }
    )
    truth = Truth(
        balances=[Balance(BASE, free=Decimal(0), locked=Decimal(hold))],
        open_orders=[_own_stop(entry_coid), their_order],
    )

    held = _venue(FakeCoinbaseTransport()).held_by_own_stops(truth, PAIR, base=BASE, own={entry_coid})

    assert held == Decimal(counted)


def test_a_hold_no_order_explains_adds_nothing_to_what_the_arms_stop_has_left():
    """Coinbase holds 1 BTC for a transfer, beside the 0.3 the arm's stop has left of its 0.5.
    An order under the arm's coid on ETH-USD is no stop of the arm's on BTC-USD."""
    entry_coid = _coid("entry", ENTRY_BAR)
    truth = Truth(
        balances=[Balance(BASE, free=Decimal(0), locked=Decimal("1.3"))],
        open_orders=[
            _own_stop(entry_coid, filled_qty=Decimal("0.2")),
            _own_stop(entry_coid, id="order-eth-stop", pair="ETH-USD", qty=Decimal(1)),
        ],
    )

    held = _venue(FakeCoinbaseTransport()).held_by_own_stops(truth, PAIR, base=BASE, own={entry_coid})

    assert held == Decimal("0.3")


def test_another_arms_stop_on_another_quote_keeps_its_own_hold():
    """This arm's stop rests on BTC-USD for 0.5; another pack's rests on BTC-USDC for 0.7."""
    mine = _coid("entry", ENTRY_BAR)
    other_stop = _own_stop(ANOTHER_ARM, id="order-other-arm-stop", pair="BTC-USDC", qty=Decimal("0.7"))
    venue = _venue(FakeCoinbaseTransport())

    def held(hold: str, pair: str, own: str) -> Decimal:
        truth = Truth(balances=[Balance(BASE, Decimal(0), Decimal(hold))], open_orders=[_own_stop(mine), other_stop])
        return venue.held_by_own_stops(truth, pair, base=BASE, own={own})

    assert held("1.2", PAIR, mine) == QTY
    assert held("1.2", "BTC-USDC", ANOTHER_ARM) == Decimal("0.7")
    assert held("0.7", PAIR, mine) == 0, "this arm's stop sold and still shows resting: the hold is the other arm's"


# ---- while the arm's stop holds the whole position ----------------------------------------


def test_no_second_entry_is_sent_while_the_arms_stop_holds_the_whole_position(live_env):
    """An entry that is true on every bar, as the DCA starter's, buys only while the arm owns nothing."""
    entry_coid = _entered(live_env, ALWAYS)
    account = _held_by_its_stop(entry_coid, stop=DCA_STOP)
    assert account.available(BASE) == 0, "Coinbase holds all of it for the stop"

    for closes in (FLAT, (*FLAT, "10")):
        assert _tick(live_env, account, closes) == 0
        detail = _record_at(live_env, _bar_ts(closes))["detail"]
        assert (detail["reason"], detail["entry_qty"], _owned_after(live_env, closes)) == ("entry", "0", QTY)

    assert account.sent() == [], "no entry, no second stop, no edit of the arm's stop"
    assert account.status_of(entry_coid + "_stop") == "OPEN"


def test_no_second_entry_is_sent_when_another_sells_row_does_not_say_what_it_executed(live_env):
    """The arm's stop holds all of it. The person's limit sell of 2 executed 1.5, so Coinbase holds
    0.5 for it, but its row does not say what it executed: it takes none of the hold."""
    entry_coid = _entered(live_env, ALWAYS)
    their_sell = _limit_row("my-limit-sell", "SELL", THEIRS, "20") | {"filled_size": "1.5"}
    account = _Account(
        totals={BASE: QTY + Decimal("0.5")},
        rows=[_entry_row(entry_coid), _stop_row(entry_coid + "_stop", QTY, stop=DCA_STOP), their_sell],
    )
    account.unread_executed.add("my-limit-sell")
    assert (account.available(BASE), account.held(BASE)) == (0, QTY + Decimal("0.5"))

    assert _tick(live_env, account, FLAT) == 0

    detail = _record_at(live_env, _bar_ts(FLAT))["detail"]
    assert (detail["reason"], detail["entry_qty"], _owned_after(live_env, FLAT)) == ("entry", "0", QTY)
    assert account.sent() == [], "no entry and no second stop"


@pytest.mark.parametrize(
    "their_row",
    [
        pytest.param(_limit_row("my-limit-sell", "SELL", THEIRS, "20"), id="the-persons-limit-sell"),
        pytest.param(_stop_row(ANOTHER_ARM + "_stop", Decimal("0.7"), product_id="BTC-USDC"), id="another-arms-stop"),
    ],
)
def test_no_second_entry_is_sent_while_another_sells_row_still_shows_base_it_sold(live_env, their_row):
    """The arm's stop holds all of it. Another sell on BTC executed in full and its base left the
    account, but List Orders still shows it resting with nothing executed. That row says more is
    left than the account holds in all, so the hold is not shared out."""
    entry_coid = _entered(live_env, ALWAYS)
    account = _Account(
        totals={BASE: QTY},
        rows=[_entry_row(entry_coid), _stop_row(entry_coid + "_stop", QTY, stop=DCA_STOP), their_row],
    )
    account.behind.add(their_row["client_order_id"])
    assert (account.available(BASE), account.held(BASE)) == (0, QTY)

    assert _tick(live_env, account, FLAT) == 0

    detail = _record_at(live_env, _bar_ts(FLAT))["detail"]
    assert (detail["reason"], detail["entry_qty"], _owned_after(live_env, FLAT)) == ("entry", "0", QTY)
    assert account.sent() == [], "no entry and no second stop"


@WAYS_OUT
def test_the_arms_stop_is_cancelled_and_then_all_it_held_is_sold(live_env, way_out):
    entry_coid = _entered(live_env)
    account = _held_by_its_stop(entry_coid)
    assert account.available(BASE) == 0, "Coinbase holds all of it for the stop"

    _sell_out(live_env, account, way_out)

    assert account.sent() == [("cancel", [f"order-{entry_coid}_stop"]), ("sell", QTY)], "the stop goes first"
    assert account.status_of(entry_coid + "_stop") == "CANCELLED"
    assert account.totals[BASE] == 0


@WAYS_OUT
def test_a_stop_holding_part_of_the_position_leaves_all_of_it_to_sell(live_env, way_out):
    entry_coid = _entered(live_env)
    part = Decimal("0.2")
    account = _Account(totals={BASE: QTY}, rows=[_entry_row(entry_coid), _stop_row(entry_coid + "_stop", part)])
    assert (account.available(BASE), account.held(BASE)) == (QTY - part, part)

    _sell_out(live_env, account, way_out)

    assert account.sent() == [("cancel", [f"order-{entry_coid}_stop"]), ("sell", QTY)]
    assert account.totals[BASE] == 0


@WAYS_OUT
def test_a_sell_the_person_placed_beside_the_arms_stop_stays_with_its_base(live_env, way_out):
    entry_coid = _entered(live_env)
    account = _held_by_its_stop(entry_coid, theirs=(_stop_row("my-own-stop", THEIRS, stop="5"),))
    assert (account.available(BASE), account.held(BASE)) == (0, QTY + THEIRS)

    _sell_out(live_env, account, way_out)

    assert account.sent() == [("cancel", [f"order-{entry_coid}_stop"]), ("sell", QTY)], "only the arm's stop"
    assert account.status_of("my-own-stop") == "OPEN"
    assert (account.totals[BASE], account.held(BASE)) == (THEIRS, THEIRS), "the person's base stays, held as before"


def test_only_what_the_arms_own_stop_has_left_counts_when_another_sell_holds_base_too(live_env):
    """The arm's stop sold 0.2 before this tick and rests for the rest. No fill lists that sale
    yet, so the journal still says 0.5. The person's own sell holds 2 more. The arm owns only
    what its stop holds now."""
    entry_coid = _entered(live_env)
    sold = Decimal("0.2")
    account = _Account(
        totals={BASE: QTY - sold + THEIRS},
        rows=[
            _entry_row(entry_coid),
            _stop_row(entry_coid + "_stop", QTY, filled=str(sold)),
            _stop_row("my-own-stop", THEIRS, stop="5"),
        ],
    )
    assert (account.available(BASE), account.held(BASE)) == (0, QTY - sold + THEIRS)

    assert _tick(live_env, account, HOLD) == 0

    assert _owned_after(live_env, HOLD) == QTY - sold
    assert account.sent() == []


def _stop_enlarged_for_theirs(entry_coid: str) -> _Account:
    """The person enlarged the arm's stop to cover their own 2 BTC too: it holds 2.5, and the journal says 0.5."""
    account = _Account(
        totals={BASE: QTY + THEIRS}, rows=[_entry_row(entry_coid), _stop_row(entry_coid + "_stop", QTY + THEIRS)]
    )
    assert (account.available(BASE), account.held(BASE)) == (0, QTY + THEIRS)
    return account


def test_the_arm_owns_no_more_than_its_journal_however_much_its_stop_holds(live_env):
    entry_coid = _entered(live_env)
    account = _stop_enlarged_for_theirs(entry_coid)

    assert _tick(live_env, account, HOLD) == 0

    assert _owned_after(live_env, HOLD) == QTY
    assert account.sent() == []


@WAYS_OUT
def test_an_exit_or_close_sells_only_what_the_journal_records_when_the_arms_stop_holds_more(live_env, way_out):
    entry_coid = _entered(live_env)
    account = _stop_enlarged_for_theirs(entry_coid)

    _sell_out(live_env, account, way_out)

    assert account.sent() == [("cancel", [f"order-{entry_coid}_stop"]), ("sell", QTY)]
    assert account.totals[BASE] == THEIRS, "the person's 2 BTC stays"


@pytest.mark.parametrize("held_for", ["their_sell", "transfer"])
def test_base_held_for_anything_but_the_arms_own_stop_is_never_the_arms(live_env, held_for):
    """The arm's stop sold all of it. No fill lists that sale yet, so the journal still says
    0.5, and no stop of the arm's rests. Coinbase holds the base left on the account for a
    sell the person placed, or for something no order explains, such as a transfer."""
    entry_coid = _entered(live_env)
    account = _Account(
        totals={BASE: THEIRS},
        rows=[_entry_row(entry_coid), _stop_row(entry_coid + "_stop", QTY, filled=str(QTY), status="FILLED")],
    )
    if held_for == "their_sell":
        account.rows.append(_stop_row("my-own-stop", THEIRS, stop="5"))
    else:
        account.other_holds[BASE] = THEIRS
    assert (account.available(BASE), account.held(BASE)) == (0, THEIRS)

    assert _tick(live_env, account, HOLD) == 0
    assert _owned_after(live_env, HOLD) == 0

    assert _close(live_env, account).code == "nothing_to_close"
    assert account.sent() == [], "nothing is re-protected, cancelled or sold"


def test_a_stop_still_listed_after_it_sold_counts_none_of_another_sells_hold(live_env):
    """The arm's stop sold all of it. No fill lists that sale yet, so the journal still says 0.5,
    and List Orders still shows the stop resting with nothing executed. Coinbase holds only the
    person's 2 BTC, for the stop they placed."""
    entry_coid = _entered(live_env)
    account = _Account(
        totals={BASE: THEIRS},
        rows=[
            _entry_row(entry_coid),
            _stop_row(entry_coid + "_stop", QTY),
            _stop_row("my-own-stop", THEIRS, stop="5"),
        ],
    )
    account.behind.add(entry_coid + "_stop")
    assert (account.available(BASE), account.held(BASE)) == (0, THEIRS)

    assert _tick(live_env, account, HOLD) == 0
    assert _owned_after(live_env, HOLD) == 0

    assert _close(live_env, account).code == "nothing_to_close"
    assert account.sent() == [], "nothing is cancelled or sold"


def test_a_stop_the_tick_repaired_still_counts_once_it_holds_the_position(live_env):
    entry_coid = _entered(live_env)
    account = _Account(totals={BASE: QTY}, rows=[_entry_row(entry_coid)])

    assert _tick(live_env, account, HOLD) == 0  # no stop rests and the base is free: the tick rests one
    repaired = _coid("stop", _bar_ts(HOLD))
    assert account.sent() == [("stop", QTY)]
    assert (account.status_of(repaired), account.available(BASE)) == ("OPEN", 0)

    later = (*HOLD, "14")
    assert _tick(live_env, account, later) == 0

    assert _owned_after(live_env, later) == QTY
    assert account.sent() == [("stop", QTY)], "no second stop"


@WAYS_OUT
def test_a_stop_whose_base_coinbase_leaves_available_is_not_counted_twice(live_env, way_out):
    """Should Coinbase hold nothing for a resting stop, its base is already in ``available_balance``."""
    entry_coid = _entered(live_env)
    account = _held_by_its_stop(entry_coid)
    account.holds_stops = False
    assert (account.available(BASE), account.held(BASE)) == (QTY, 0)

    _sell_out(live_env, account, way_out)

    assert account.sent() == [("cancel", [f"order-{entry_coid}_stop"]), ("sell", QTY)]


@WAYS_OUT
@pytest.mark.parametrize("product", [PAIR, "BTC-EUR"])
def test_a_sell_of_the_persons_that_coinbase_holds_is_not_taken_for_the_arms_stop(live_env, way_out, product):
    """Should Coinbase hold nothing for a resting stop, the arm's base stays available, and all the
    account holds is for a limit sell the person placed, on this product or another quote of BTC."""
    entry_coid = _entered(live_env)
    their_sell = _limit_row("my-limit-sell", "SELL", THEIRS, "20") | {"product_id": product}
    account = _Account(
        totals={BASE: QTY + THEIRS},
        rows=[_entry_row(entry_coid), _stop_row(entry_coid + "_stop", QTY), their_sell],
    )
    account.holds_stops = False
    assert (account.available(BASE), account.held(BASE)) == (QTY, THEIRS)

    _sell_out(live_env, account, way_out)

    assert account.sent() == [("cancel", [f"order-{entry_coid}_stop"]), ("sell", QTY)]
    assert account.status_of("my-limit-sell") == "OPEN"
    assert (account.totals[BASE], account.held(BASE)) == (THEIRS, THEIRS), "the person's base stays, held as before"


def test_quote_cash_for_an_entry_stays_the_available_balance(live_env):
    """A limit buy the person placed holds 500 of the account's 1500 USD: the entry is sized on the 1000 available."""
    _arm(live_env, CROSSING, starting_cash=None)
    account = _Account(totals={QUOTE: Decimal(1500)}, rows=[_limit_row("my-limit-buy", "BUY", Decimal(50), "10")])
    assert (account.available(QUOTE), account.held(QUOTE)) == (Decimal(1000), Decimal(500))

    assert _tick(live_env, account, ENTRY) == 0

    sent = account.sent()
    assert [what for what, _size in sent] == ["buy", "stop"]
    size = sent[0][1]
    assert isinstance(size, Decimal)
    assert 0 < size * Decimal(ENTRY[-1]) <= Decimal(1000)
