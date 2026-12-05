"""A Coinbase order found already listed credits only what it executed.

``CoinbaseVenue.place_entry_with_stop`` and ``place_stop`` look the coid up
in List Orders before sending, and return the listed order when Coinbase
already shows it (a process sent it and lost its own record). That order's
``filled_qty`` is its ``filled_size``, the executed size
(https://docs.cdp.coinbase.com/api-reference/advanced-trade-api/rest-api/orders/list-orders).
"0", a missing field or an unreadable one means nothing executed. It is
never the requested ``base_size``, so a fresh dispatch of that coid credits
nothing it cannot prove; the entry then waits for ``order_outcome`` as any
live acknowledgement without a fill does.

Runs on fake transports with the release gate patched in-process
(``live_capable_release``); ``PAPER_ONLY_RELEASE`` stays True in source.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest
from fakes.fake_coinbase import FakeCoinbaseTransport, RecordedCall, order_record
from fakes.live_grant import write_grant

from krellbot import journal as kb_journal
from krellbot import run
from krellbot.config import ArmedPack, Config, save_config
from krellbot.execution.obligations import read_obligations
from krellbot.pack.model import Candle
from krellbot.run.reconcile import OwnershipIdentity, project_ownership
from krellbot.storage.database import OperationalStore
from krellbot.venues.coinbase import CoinbaseVenue

pytestmark = pytest.mark.usefixtures("live_capable_release")

COINBASE_KEY = "organizations/fake-org/apiKeys/fake-coinbase-key-001"
COINBASE_SECRET = "AQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQGKiOPddAnxlf1S2y08ul1yymcJvx2UEhvzdIgBtA9vXA=="

PAIR = "BTC-USD"
PACK = "coinbase-listed-order"
H = 3_600_000
ENTRY_BAR = 2 * H
PRODUCT = {
    "product_id": PAIR,
    "base_increment": "0.00000001",
    "quote_increment": "0.01",
    "base_min_size": "0.00000001",
    "quote_min_size": "1",
    "price": "12",
}
ACCOUNTS = {
    "accounts": [
        {"currency": "USD", "available_balance": {"value": "1000", "currency": "USD"}},
        {"currency": "BTC", "available_balance": {"value": "0", "currency": "BTC"}},
    ]
}

# The executed sizes a listed order can show that prove nothing executed.
NOTHING_EXECUTED = {
    "zero": "0",
    "zero-with-decimals": "0.00000000",
    "missing": None,
    "empty": "",
    "unreadable": "n/a",
    "negative": "-1",
    "not-finite": "NaN",
}


def _venue(transport: FakeCoinbaseTransport) -> CoinbaseVenue:
    return CoinbaseVenue(
        COINBASE_KEY,
        COINBASE_SECRET,
        transport,
        product_id=PAIR,
        now_fn=lambda: 1_700_000_000,
        nonce_fn=lambda: "aa" * 16,
    )


def _listed(*rows: dict) -> FakeCoinbaseTransport:
    return FakeCoinbaseTransport(
        product=dict(PRODUCT),
        orders={"orders": list(rows), "has_next": False},
        accounts=ACCOUNTS,
    )


def _order_posts(transport: FakeCoinbaseTransport) -> list:
    return [c for c in transport.calls if c.method == "POST" and c.url.endswith("/orders")]


# ---- the adapter --------------------------------------------------------------------


@pytest.mark.parametrize("filled_size", NOTHING_EXECUTED.values(), ids=NOTHING_EXECUTED.keys())
@pytest.mark.parametrize("status", ["OPEN", "CANCELLED", "EXPIRED", "FILLED"])
def test_a_listed_entry_that_shows_no_executed_size_credits_nothing(status, filled_size):
    transport = _listed(
        order_record(client_order_id="entry-coid", status=status, filled_size=filled_size, base_size="2")
    )

    ref = _venue(transport).place_entry_with_stop("entry-coid", Decimal(2), Decimal(6), pair=PAIR)

    assert ref.filled_qty == Decimal(0)
    assert ref.qty == Decimal(2)  # the requested size is still reported as requested
    assert ref.id == "order-entry-coid"
    assert _order_posts(transport) == []  # the coid is never sent again


@pytest.mark.parametrize(
    ("filled_size", "credited"),
    [("0.5", Decimal("0.5")), ("2", Decimal(2)), ("1.99999999", Decimal("1.99999999"))],
    ids=["partial", "full", "all-but-one-increment"],
)
def test_a_listed_entry_credits_exactly_its_executed_size(filled_size, credited):
    transport = _listed(
        order_record(client_order_id="entry-coid", status="FILLED", filled_size=filled_size, base_size="2")
    )

    ref = _venue(transport).place_entry_with_stop("entry-coid", Decimal(2), Decimal(6), pair=PAIR)

    assert ref.filled_qty == credited
    assert _order_posts(transport) == []


@pytest.mark.parametrize("status", ["PENDING", "QUEUED", "OPEN", "CANCEL_QUEUED"])
def test_a_listed_entry_still_working_credits_nothing_until_order_outcome_settles_it(status):
    transport = _listed(order_record(client_order_id="entry-coid", status=status, filled_size="0.5", base_size="2"))
    venue = _venue(transport)

    ref = venue.place_entry_with_stop("entry-coid", Decimal(2), Decimal(6), pair=PAIR)

    assert ref.filled_qty == Decimal(0)  # more may execute after this read
    assert _order_posts(transport) == []
    # order_outcome reads the same row as a working partial, so reconciliation sees the 0.5.
    outcome = venue.order_outcome("entry-coid", pair=PAIR)
    assert (outcome.status, outcome.filled_qty) == ("partial", Decimal("0.5"))


# Statuses that are neither working nor final: they prove nothing about what may still execute.
UNRECOGNIZED_STATUS = {
    "missing": None,
    "empty": "",
    "unknown": "UNKNOWN_ORDER_STATUS",
    "undocumented": "PARTIALLY_SETTLED",
}


def _with_status(row: dict, status: str | None) -> dict:
    if status is None:
        row.pop("status")
    else:
        row["status"] = status
    return row


@pytest.mark.parametrize("status", UNRECOGNIZED_STATUS.values(), ids=UNRECOGNIZED_STATUS.keys())
def test_a_listed_entry_with_an_unrecognized_status_credits_nothing_and_order_outcome_stays_unknown(status):
    row = _with_status(order_record(client_order_id="entry-coid", status="", filled_size="0.5", base_size="2"), status)
    transport = _listed(row)
    venue = _venue(transport)

    ref = venue.place_entry_with_stop("entry-coid", Decimal(2), Decimal(6), pair=PAIR)

    assert ref.filled_qty == Decimal(0)  # only a final status proves the executed size is the whole of it
    assert _order_posts(transport) == []
    assert venue.order_outcome("entry-coid", pair=PAIR).status == "unknown"


def test_a_listed_resting_stop_reports_nothing_executed():
    transport = _listed(
        order_record(
            client_order_id="entry-coid_stop",
            status="OPEN",
            filled_size="0",
            base_size="2",
            side="SELL",
            stop_price="6",
        )
    )

    ref = _venue(transport).place_stop("entry-coid_stop", Decimal(2), Decimal(6), pair=PAIR)

    assert ref.filled_qty == Decimal(0)
    assert ref.qty == Decimal(2)
    assert ref.stop_price == Decimal(6)
    assert _order_posts(transport) == []


def test_a_listed_stop_without_an_executed_size_reports_nothing_executed():
    transport = _listed(
        order_record(
            client_order_id="entry-coid_stop",
            status="OPEN",
            filled_size=None,
            base_size="2",
            side="SELL",
            stop_price="6",
        )
    )

    ref = _venue(transport).place_stop("entry-coid_stop", Decimal(2), Decimal(6), pair=PAIR)

    assert ref.filled_qty == Decimal(0)


# ---- a fresh dispatch through the tick --------------------------------------------------


class _HistoryShowsItLate(FakeCoinbaseTransport):
    """List Orders shows the coid's order only from the second lookup by product.

    The tick asks ``order_by_coid`` before it sizes an entry, and skips one
    the venue already lists. This history shows the order only a moment
    later, when ``place_entry_with_stop`` looks again before sending: the
    already-listed path. No order is open (``order_status=OPEN`` is empty).
    """

    def __init__(self, row: dict, **kwargs) -> None:
        super().__init__(**kwargs)
        self.row = row
        self.product_lookups = 0

    def get(self, url: str, headers: dict[str, str]) -> dict:
        if "orders/historical/batch" in url:
            self.calls.append(RecordedCall(method="GET", url=url, headers=dict(headers)))
            if "product_ids=" not in url:
                return {"orders": [], "has_next": False}
            self.product_lookups += 1
            rows = [dict(self.row)] if self.product_lookups > 1 else []
            return {"orders": rows, "has_next": False}
        return super().get(url, headers)


def _candle(ts_ms: int, close: str) -> Candle:
    c = Decimal(close)
    return Candle(ts_ms=ts_ms, open=c, high=c + 1, low=c - 1, close=c, volume=Decimal(100))


# The pack enters on the third bar, when close crosses above sma2.
ENTRY_BARS = [_candle(0, "10"), _candle(H, "10"), _candle(ENTRY_BAR, "12")]


def _arm(home: Path) -> None:
    pack = {
        "schema_version": 1,
        "id": PACK,
        "version": "1.0.0",
        "label": "Coinbase listed order",
        "author": "krellbot tests",
        "timeframe": "1h",
        "indicators": {"sma2": {"fn": "sma", "src": "close", "len": 2}},
        "entry": ["close", "crosses_above", "sma2"],
        "exit": ["close", "crosses_below", "sma2"],
        "risk": {"max_account_pct": 100, "stop": {"type": "pct", "pct": 50}},
        "markets": [{"venue": "coinbase", "pair": PAIR}],
    }
    pack_path = home / f"{PACK}.json"
    pack_path.write_text(json.dumps(pack), encoding="utf-8")
    armed = ArmedPack(
        pack_path=str(pack_path),
        pack_sha256="0" * 64,
        pack_id=PACK,
        pack_version="1.0.0",
        venue="coinbase",
        pair=PAIR,
        cap=Decimal(100),
        stop=Decimal(5),
        mode="live",
        starting_cash=Decimal(100),
        requires_license=False,
        armed_at_ts=1,
    )
    save_config(home, Config(armed=[armed]))


ENTRY_COID = run.coid_for(
    pack_id=PACK, pack_version="1.0.0", venue="coinbase", pair=PAIR, bar_ts=ENTRY_BAR, intent="entry"
)
IDENTITY = OwnershipIdentity(pack_id=PACK, venue="coinbase", pair=PAIR, mode="live")


@pytest.fixture
def armed_home(home, monkeypatch):
    monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "1")
    write_grant(home, venue="coinbase", pair=PAIR)
    _arm(home)
    return home


def _tick(home: Path, transport: FakeCoinbaseTransport) -> None:
    rc = run.tick(
        venue="coinbase",
        venue_obj=_venue(transport),
        reader=lambda *_: ENTRY_BARS,
        home=home,
        clock=lambda: 1_700_000_000,
    )
    assert rc == 0


def _entry_record(home: Path) -> dict:
    [record] = [
        r["detail"]
        for r in kb_journal.read_records_lenient(home)
        if r.get("kind") == "tick" and r.get("pack") == PACK and r.get("bar_ts") == ENTRY_BAR
    ]
    return record


def _marked(home: Path) -> list[str]:
    rows = OperationalStore(home / "ops.sqlite").read_ledger()
    return [json.loads(payload)["coid"] for _id, kind, payload in rows if kind == "needs_reconcile"]


@pytest.mark.parametrize("filled_size", ["0", None], ids=["zero", "missing"])
def test_a_fresh_dispatch_of_a_listed_coid_that_executed_nothing_credits_nothing(armed_home, filled_size):
    transport = _HistoryShowsItLate(
        order_record(client_order_id=ENTRY_COID, status="CANCELLED", filled_size=filled_size, base_size="8"),
        product=dict(PRODUCT),
        accounts=ACCOUNTS,
    )

    _tick(armed_home, transport)

    assert transport.product_lookups == 2  # the dispatch found the coid already listed

    record = _entry_record(armed_home)
    assert Decimal(record["entry_qty"]) == 0
    assert Decimal(record["owned_qty_after"]) == 0
    assert project_ownership(armed_home, IDENTITY).attributable_qty == 0
    assert _order_posts(transport) == []  # neither the entry nor a stop is sent
    # The entry waits for order_outcome, as any live acknowledgement without a fill does.
    assert ENTRY_COID in _marked(armed_home)
    assert ENTRY_COID in {o.coid for o in read_obligations(armed_home).unresolved}


def test_a_fresh_dispatch_of_a_listed_coid_credits_only_its_executed_size(armed_home):
    transport = _HistoryShowsItLate(
        order_record(client_order_id=ENTRY_COID, status="FILLED", filled_size="0.5", base_size="8"),
        product=dict(PRODUCT),
        accounts=ACCOUNTS,
    )

    _tick(armed_home, transport)

    assert transport.product_lookups == 2

    record = _entry_record(armed_home)
    assert Decimal(record["entry_qty"]) == Decimal("0.5")
    assert Decimal(record["owned_qty_after"]) == Decimal("0.5")
    assert project_ownership(armed_home, IDENTITY).attributable_qty == Decimal("0.5")
    assert _order_posts(transport) == []


def _credited(home: Path) -> Decimal:
    """Every ``entry_qty`` journaled for the entry coid: at its dispatch, or reconciled by ``resolved_coid``."""
    total = Decimal(0)
    for r in kb_journal.read_records_lenient(home):
        detail = r.get("detail")
        if r.get("kind") != "tick" or r.get("pack") != PACK or not isinstance(detail, dict):
            continue
        if detail.get("resolved_coid") == ENTRY_COID or (
            r.get("bar_ts") == ENTRY_BAR and "resolved_coid" not in detail
        ):
            total += Decimal(str(detail.get("entry_qty") or "0"))
    return total


def _entry_sends(transport: FakeCoinbaseTransport) -> list:
    return [c for c in _order_posts(transport) if (c.body or {}).get("client_order_id") == ENTRY_COID]


def test_a_listed_entry_still_working_is_reconciled_and_its_final_size_credited_once(armed_home):
    transport = _HistoryShowsItLate(
        order_record(client_order_id=ENTRY_COID, status="OPEN", filled_size="0.5", base_size="0.8"),
        product=dict(PRODUCT),
        accounts=ACCOUNTS,
    )

    # The dispatch finds the coid listed and still working: nothing is credited yet,
    # and the entry is held for order_outcome, as an acknowledgement without a fill is.
    _tick(armed_home, transport)
    assert transport.product_lookups >= 2
    assert _credited(armed_home) == 0
    assert ENTRY_COID in _marked(armed_home)
    assert ENTRY_COID in {o.coid for o in read_obligations(armed_home).unresolved}

    # The next tick reads the working partial and credits what executed so far.
    _tick(armed_home, transport)
    assert _credited(armed_home) == Decimal("0.5")
    assert ENTRY_COID in {o.coid for o in read_obligations(armed_home).unresolved}

    # The order completes at 0.8: only the 0.3 not yet credited is added, and once.
    transport.row = order_record(client_order_id=ENTRY_COID, status="FILLED", filled_size="0.8", base_size="0.8")
    _tick(armed_home, transport)
    _tick(armed_home, transport)
    assert _credited(armed_home) == Decimal("0.8")
    assert project_ownership(armed_home, IDENTITY).attributable_qty == Decimal("0.8")
    assert _entry_sends(transport) == []  # the entry's coid is never sent again


@pytest.mark.parametrize("status", UNRECOGNIZED_STATUS.values(), ids=UNRECOGNIZED_STATUS.keys())
def test_a_listed_entry_with_an_unrecognized_status_is_held_until_its_record_is_final(armed_home, status):
    transport = _HistoryShowsItLate(
        _with_status(order_record(client_order_id=ENTRY_COID, status="", filled_size="0.5", base_size="0.8"), status),
        product=dict(PRODUCT),
        accounts=ACCOUNTS,
    )

    # The dispatch finds the coid listed with a status it cannot read: nothing is credited,
    # and the entry is held for order_outcome.
    _tick(armed_home, transport)
    assert transport.product_lookups >= 2
    assert _credited(armed_home) == 0
    assert ENTRY_COID in _marked(armed_home)
    assert ENTRY_COID in {o.coid for o in read_obligations(armed_home).unresolved}

    # order_outcome reads the same row as unknown, so the hold stays and nothing is credited.
    _tick(armed_home, transport)
    assert _credited(armed_home) == 0
    assert ENTRY_COID in {o.coid for o in read_obligations(armed_home).unresolved}

    # Once the record shows a final status, its executed size is credited, and once.
    transport.row = order_record(client_order_id=ENTRY_COID, status="FILLED", filled_size="0.8", base_size="0.8")
    _tick(armed_home, transport)
    _tick(armed_home, transport)
    assert _credited(armed_home) == Decimal("0.8")
    assert project_ownership(armed_home, IDENTITY).attributable_qty == Decimal("0.8")
    assert _entry_sends(transport) == []  # the entry's coid is never sent again
