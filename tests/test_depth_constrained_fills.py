"""Order size never exceeds the observed executable levels, even with abundant cash."""

import json
from copy import deepcopy
from decimal import Decimal as D

import pytest

from krellbot.application.observation_store import ObservationStore
from krellbot.data import spot_books
from krellbot.execution.spot_depth import walk
from tests.test_ns06_api import _post_json
from tests.test_ns06_jobs import _auth_headers, _bootstrap_session
from tests.test_paper_vs_replay_attribution import _build_app, _tree
from tests.test_public_spot_books import COINBASE

BOOK = {"asks": [["100", "1.5"], ["101", "0.5"]], "bids": [["99", "1"], ["98", "3"]]}
PATH = "/api/v1/paper/depth-fill"


def test_buy_five_with_two_available_fills_two_and_leaves_three():
    book = deepcopy(BOOK)
    row = walk(book, side="buy", quantity=D(5), limit=None, fee_bps=10)
    assert row["status"] == "partial" and D(row["filled"]) == 2 and D(row["remaining"]) == 3
    assert D(row["notional"]) == D("200.5") and D(row["fee"]) == D("0.2005")
    assert D(row["cash_delta"]) == D("-200.7005") and D(row["quantity_delta"]) == 2
    assert [leg["price"] for leg in row["legs"]] == ["100", "101"]
    assert row["remaining_depth"] == {"asks": [], "bids": BOOK["bids"]}
    assert book == BOOK


def test_exact_limit_and_consumption_for_both_sides():
    order = walk(BOOK, side="sell", quantity=D("3.1"), limit=D(98), fee_bps=25)
    assert order["status"] == "filled" and D(order["quantity_delta"]) == D("-3.1")
    assert D(order["cash_delta"]) == D("304.8") * D("0.9975")
    assert order["remaining_depth"]["bids"] == [["98", "0.9"]]
    for side, limit, filled in [("buy", 100, "1.5"), ("sell", 99, "1"), ("buy", 99, "0"), ("sell", 100, "0")]:
        row = walk(BOOK, side=side, quantity=D(5), limit=D(limit), fee_bps=20)
        assert D(row["filled"]) == D(filled) and D(row["remaining"]) == 5 - D(filled)
        assert sum(D(leg["fee"]) for leg in row["legs"]) == D(row["fee"])


@pytest.mark.parametrize(
    "bad", [[["100", "1"], ["99", "2"]], [["100", "1"], ["100", "2"]], [["100", "-1"]], [["100", 1.1]], [["99", "2"]]]
)
def test_declines_unsorted_duplicate_negative_lossy_and_crossed_depth(bad):
    with pytest.raises(ValueError):
        walk(dict(BOOK, asks=bad), side="buy", quantity=D(1), limit=None, fee_bps=10)


@pytest.fixture
def inspect(home, monkeypatch):
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    wire = dict(COINBASE, **{k: [[*level, 1] for level in levels] for k, levels in BOOK.items()})
    monkeypatch.setattr(spot_books, "_fetch", lambda *_: json.dumps(wire).encode())
    sample = spot_books.observe("coinbase", "ETH-USD")
    at = sample["observed_ms"]
    store = ObservationStore(home)
    for i, detail in enumerate((sample, None, dict(sample, asks=wire["asks"], observed_ms=at + 2))):
        store.append(
            "spot-coinbase",
            "ETH-USD",
            sample=detail,
            observed_ms=at + i,
            next_due_ms=at + 15000 + i,
            expires_ms=None,
            rules_digest=None,
            gap="invalid_book" if detail is None else None,
        )

    def post(token=csrf, **opts):
        payload = {"venue": "coinbase", "pair": "ETH-USD", "sequence": 1, "side": "buy", "quantity": "5", "limit": None}
        status, _, body, _ = _post_json(app, PATH, {**payload, **opts}, headers=_auth_headers(token, session))
        return status, json.loads(body)

    return post


def test_isolated_recorded_book_receipt_and_no_stale_fallback(home, inspect):
    before = _tree(home)
    status, row = inspect()
    assert status == 200 and row["sequence"] == 1 and row["fee_bps"] == 120
    assert D(row["remaining"]) == 3 and D(row["fee"]) == D("2.406")
    assert row["fill_model"]["id"] == "depth_constrained"
    assert row["fill_model"]["size"] == "observed_depth_only"
    assert inspect()[1] == row
    assert inspect(limit="100")[1]["receipt_sha256"] != row["receipt_sha256"]
    for seq in [2, 3, 4]:
        code, error = inspect(sequence=seq)
        assert code == 409 and "filled" not in error
    for bad in [{"side": "live"}, {"quantity": 0.2}, {"limit": "1e3"}, {"sequence": True}, {"path": "secret"}]:
        assert inspect(**bad)[0] == 400
    assert inspect(token="")[0] == 403
    assert _tree(home) == before
