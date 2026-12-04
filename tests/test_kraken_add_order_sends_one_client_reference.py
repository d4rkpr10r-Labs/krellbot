"""Kraken orders carry one client reference (M46.F1).

Kraken's AddOrder reference (https://docs.kraken.com/api-reference/trading/add-order)
documents ``cl_ord_id`` and ``userref`` as mutually exclusive. Pins:

* Entry (with its conditional stop), exit, standalone stop and the
  validate-only preflight form send the coid as ``cl_ord_id`` and never a
  ``userref``.
* The resend guard and ``order_outcome`` find an order by its ``cl_ord_id``
  through the documented Get Open Orders / Get Closed Orders filter, so an
  order this build placed is found, and never sent twice.
* An order an older build placed, which may carry only the coid's
  ``userref``, is still found: it still blocks a resend and still reports
  what executed.

The fake Kraken filters the order lists by the request's ``cl_ord_id`` or
``userref`` as Kraken does, and refuses an AddOrder that carries both. Fake
transport only; ``PAPER_ONLY_RELEASE`` stays True in source and the
``live_capable_release`` fixture lifts it for this process only.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest
from fakes.fake_kraken import FakeKrakenTransport, order_info

from krellbot.venues.kraken import KrakenVenue, build_entry_with_stop_form, build_stop_form, coid_userref

pytestmark = pytest.mark.usefixtures("live_capable_release")

KEY = "FAKE_KEY_FOR_KRAKEN_TESTS"
SECRET = "kQH5HW/8p1uGOVjbgWA7FunAmGO8lsSUXNsu3eow76sz84Q18fWxnyRzBHCd3pd5nE9qa99HAZtuZuj6F1huXg=="
PAIR = "XBTUSD"
COID = "c0ffee00c0ffee00f1"
OTHER = "0ther0ther0ther0f1"


class DocumentedKraken(FakeKrakenTransport):
    """Answers the order lists as Kraken does, filtered by ``cl_ord_id`` or ``userref``.

    An AddOrder that carries both references is refused, as the reference
    says they are mutually exclusive. Every accepted AddOrder is answered
    with a fresh txid and nothing is listed for it.
    """

    def __init__(self, *, open_rows: dict | None = None, closed_rows: dict | None = None) -> None:
        super().__init__()
        self.open_rows = dict(open_rows or {})
        self.closed_rows = dict(closed_rows or {})
        self._txids = 0

    def post(self, url: str, form: dict[str, str], headers: dict[str, str]) -> dict:
        endpoint = url.rsplit("/", 1)[-1]
        if endpoint in ("OpenOrders", "ClosedOrders"):
            self.calls.append(_recorded(url, form, headers))
            rows = self.open_rows if endpoint == "OpenOrders" else self.closed_rows
            bucket = "open" if endpoint == "OpenOrders" else "closed"
            return {"error": [], "result": {bucket: _filtered(rows, form)}}
        if endpoint == "AddOrder":
            self.calls.append(_recorded(url, form, headers))
            if "cl_ord_id" in form and "userref" in form:
                return {"error": ["EGeneral:Invalid arguments:cl_ord_id and userref are mutually exclusive"]}
            self._txids += 1
            return {"error": [], "result": {"txid": [f"ONEW{self._txids:02d}-AAAAA-BBBBBB"], "descr": {"pair": PAIR}}}
        return super().post(url, form, headers)


def _recorded(url: str, form: dict[str, str], headers: dict[str, str]):
    from fakes.fake_kraken import RecordedCall

    return RecordedCall(url=url, form=dict(form), headers=dict(headers))


def _filtered(rows: dict, form: dict[str, str]) -> dict:
    if "cl_ord_id" in form:
        return {t: dict(r) for t, r in rows.items() if str(r.get("cl_ord_id") or "") == form["cl_ord_id"]}
    if "userref" in form:
        return {t: dict(r) for t, r in rows.items() if int(r.get("userref") or 0) == int(form["userref"])}
    return {t: dict(r) for t, r in rows.items()}


def _venue(home: Path, transport: FakeKrakenTransport) -> KrakenVenue:
    return KrakenVenue(KEY, SECRET, transport, now_ms=lambda: 1_700_000_000_000, min_interval_ms=0, home=home)


def _adds(transport: FakeKrakenTransport) -> list[dict[str, str]]:
    return [{k: v for k, v in c.form.items() if k != "nonce"} for c in transport.calls if c.url.endswith("/AddOrder")]


def _lookups(transport: FakeKrakenTransport) -> list[dict[str, str]]:
    return [
        {k: v for k, v in c.form.items() if k != "nonce"}
        for c in transport.calls
        if c.url.endswith(("/OpenOrders", "/ClosedOrders"))
    ]


def _mine(*, status: str = "open", vol_exec: str = "0.00000000", userref: int = 0, cl_ord_id: str | None = COID):
    return order_info(
        vol="0.01000000",
        vol_exec=vol_exec,
        status=status,
        pair=PAIR,
        cl_ord_id=cl_ord_id,
        userref=userref,
        stopprice="30000.0" if status == "open" else "0.00000000",
    )


# ------------------------------------------------------------ what is sent


def test_entry_with_stop_sends_the_coid_as_cl_ord_id_and_no_userref(home):
    transport = DocumentedKraken()

    ref = _venue(home, transport).place_entry_with_stop(COID, Decimal("0.01"), Decimal(30000), pair=PAIR)

    [add] = _adds(transport)
    assert add["cl_ord_id"] == COID
    assert "userref" not in add
    assert add["close[ordertype]"] == "stop-loss"
    assert ref.id == "ONEW01-AAAAA-BBBBBB" and ref.coid == COID


def test_exit_sends_the_coid_as_cl_ord_id_and_no_userref(home):
    transport = DocumentedKraken()

    ref = _venue(home, transport).place_exit(COID, Decimal("0.01"), pair=PAIR)

    [add] = _adds(transport)
    assert (add["type"], add["ordertype"], add["cl_ord_id"]) == ("sell", "market", COID)
    assert "userref" not in add
    assert ref.id == "ONEW01-AAAAA-BBBBBB"


def test_standalone_stop_sends_the_coid_as_cl_ord_id_and_no_userref(home):
    transport = DocumentedKraken()

    _venue(home, transport).place_stop(COID, Decimal("0.01"), Decimal(30000), pair=PAIR)

    [add] = _adds(transport)
    assert add["cl_ord_id"] == COID
    assert "userref" not in add


def test_validate_only_preflight_sends_the_same_single_reference(home):
    transport = DocumentedKraken()

    _venue(home, transport).validate_entry_with_stop(COID, Decimal("0.01"), Decimal(30000), pair=PAIR)

    [add] = _adds(transport)
    assert add["validate"] == "true"
    assert add["cl_ord_id"] == COID
    assert "userref" not in add


def test_every_add_order_form_carries_exactly_one_client_reference():
    entry = build_entry_with_stop_form(
        COID, Decimal("0.01"), Decimal(30000), pair=PAIR, lot_decimals=8, price_decimals=1
    )
    stop = build_stop_form(COID, Decimal("0.01"), Decimal(30000), pair=PAIR)

    for form in (entry, stop):
        assert form["cl_ord_id"] == COID
        assert "userref" not in form


def test_entry_exit_and_stop_are_all_accepted_by_a_kraken_that_enforces_the_exclusion(home):
    transport = DocumentedKraken()
    venue = _venue(home, transport)

    venue.place_entry_with_stop(COID, Decimal("0.01"), Decimal(30000), pair=PAIR)
    venue.place_exit(OTHER, Decimal("0.01"), pair=PAIR)
    venue.place_stop("st0pst0pst0pst0pf1", Decimal("0.01"), Decimal(30000), pair=PAIR)

    assert len(_adds(transport)) == 3
    assert all("userref" not in add for add in _adds(transport))


# ------------------------------------------------------------ finding this build's orders


@pytest.mark.parametrize("side", ["entry", "exit"])
@pytest.mark.parametrize("bucket", ["open", "closed"])
def test_an_order_listed_under_its_cl_ord_id_is_never_sent_again(home, side, bucket):
    row = _mine(status="open" if bucket == "open" else "closed", vol_exec="0.00400000")
    transport = DocumentedKraken(
        **({"open_rows": {"OMINE": row}} if bucket == "open" else {"closed_rows": {"OMINE": row}})
    )
    venue = _venue(home, transport)

    if side == "entry":
        ref = venue.place_entry_with_stop(COID, Decimal("0.01"), Decimal(30000), pair=PAIR)
    else:
        ref = venue.place_exit(COID, Decimal("0.01"), pair=PAIR)

    assert _adds(transport) == []
    assert ref.id == "OMINE"
    assert ref.filled_qty == Decimal("0.004")  # what executed, never what was asked
    assert _lookups(transport)[0] == {"cl_ord_id": COID}


@pytest.mark.parametrize(
    ("open_rows", "closed_rows", "status", "filled"),
    [
        ({"OMINE": _mine(vol_exec="0.00000000")}, {}, "open", "0"),
        ({"OMINE": _mine(vol_exec="0.00300000")}, {}, "partial", "0.003"),
        ({}, {"OMINE": _mine(status="closed", vol_exec="0.01000000")}, "filled", "0.01"),
        ({}, {"OMINE": _mine(status="canceled", vol_exec="0.00000000")}, "absent", "0"),
    ],
    ids=["open", "partly-executed", "filled", "cancelled-unexecuted"],
)
def test_order_outcome_finds_this_builds_order_by_its_cl_ord_id(home, open_rows, closed_rows, status, filled):
    transport = DocumentedKraken(open_rows=open_rows, closed_rows=closed_rows)

    outcome = _venue(home, transport).order_outcome(COID, pair=PAIR)

    assert (outcome.status, outcome.filled_qty, outcome.authoritative) == (status, Decimal(filled), True)
    assert _lookups(transport)[0] == {"cl_ord_id": COID}
    assert _adds(transport) == []


def test_an_order_nothing_lists_is_unknown_after_both_references_are_asked(home):
    transport = DocumentedKraken(open_rows={"OTHER": _mine(cl_ord_id=OTHER)})

    outcome = _venue(home, transport).order_outcome(COID, pair=PAIR)

    assert (outcome.status, outcome.authoritative) == ("unknown", False)
    assert _lookups(transport) == [
        {"cl_ord_id": COID},
        {"cl_ord_id": COID},
        {"userref": str(coid_userref(COID))},
        {"userref": str(coid_userref(COID))},
    ]


# ------------------------------------------------------------ an older build's orders


def test_an_older_builds_order_with_only_a_userref_is_not_sent_again(home):
    legacy = _mine(cl_ord_id=None, userref=coid_userref(COID), vol_exec="0.00200000")
    transport = DocumentedKraken(open_rows={"OLEGACY": legacy})

    ref = _venue(home, transport).place_entry_with_stop(COID, Decimal("0.01"), Decimal(30000), pair=PAIR)

    assert _adds(transport) == []
    assert ref.id == "OLEGACY"
    assert ref.filled_qty == Decimal("0.002")


def test_an_older_builds_order_with_only_a_userref_reports_what_executed(home):
    legacy = _mine(status="closed", cl_ord_id=None, userref=coid_userref(COID), vol_exec="0.00700000")
    transport = DocumentedKraken(closed_rows={"OLEGACY": legacy})

    outcome = _venue(home, transport).order_outcome(COID, pair=PAIR)

    assert (outcome.status, outcome.filled_qty, outcome.authoritative) == ("filled", Decimal("0.007"), True)


def test_an_older_builds_order_carrying_both_references_is_found_by_cl_ord_id(home):
    both = _mine(status="closed", userref=coid_userref(COID), vol_exec="0.01000000")
    transport = DocumentedKraken(closed_rows={"OBOTH": both})

    outcome = _venue(home, transport).order_outcome(COID, pair=PAIR)

    assert (outcome.status, outcome.filled_qty) == ("filled", Decimal("0.01"))
    assert {"userref": str(coid_userref(COID))} not in _lookups(transport)


def test_another_order_on_the_same_userref_is_not_this_coids_outcome(home):
    stranger = _mine(status="closed", cl_ord_id=OTHER, userref=coid_userref(COID), vol_exec="0.01000000")
    transport = DocumentedKraken(closed_rows={"OSTRANGER": stranger})

    outcome = _venue(home, transport).order_outcome(COID, pair=PAIR)

    assert (outcome.status, outcome.authoritative) == ("unknown", False)
