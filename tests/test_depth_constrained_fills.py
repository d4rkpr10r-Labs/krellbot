"""Order size never exceeds the observed executable levels, even with abundant cash."""

import json
import sqlite3
from contextlib import closing
from copy import deepcopy
from decimal import ROUND_FLOOR, Context, localcontext
from decimal import Decimal as D
from fractions import Fraction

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


def test_a_callers_decimal_context_never_changes_the_walk():
    plain = [walk(BOOK, side="buy", quantity=D(q), limit=None, fee_bps=40) for q in ("1.5", "1.98765432")]
    with localcontext(Context(prec=5, rounding=ROUND_FLOOR, traps=[])):
        floored = [walk(BOOK, side="buy", quantity=D(q), limit=None, fee_bps=40) for q in ("1.5", "1.98765432")]
    assert floored == plain
    assert plain[0]["remaining"] == "0.0" and plain[1]["notional"] == "199.25308632"


def test_fees_and_cash_are_exact_for_the_longest_amounts():
    wide = "999999999999.999999999999999999"
    book = {"asks": [[wide, wide]], "bids": [["1", "1"]]}
    row = walk(book, side="buy", quantity=D(wide), limit=None, fee_bps=9999)
    notional = Fraction(wide) * Fraction(wide)
    assert Fraction(row["notional"]) == notional and Fraction(row["legs"][0]["fee"]) == notional * 9999 / 10000
    assert Fraction(row["cash_delta"]) == -notional - notional * 9999 / 10000


def test_unfilled_size_says_whether_the_limit_or_the_end_of_the_recorded_levels_stopped_it():
    def why(quantity, limit, side="buy"):
        return walk(BOOK, side=side, quantity=D(quantity), limit=limit and D(limit), fee_bps=10)["unfilled_because"]

    assert why(1, None) is None and why(2, "101") is None
    assert why(5, None) == why(5, "102") == why(5, "97", "sell") == "end_of_recorded_depth"
    assert why(5, "100") == why(5, "99") == why(5, "99", "sell") == "limit_price"
    # The last recorded level sits at the limit, so any deeper level would be past it: the limit stopped the rest.
    assert why(5, "101") == why(5, "98", "sell") == "limit_price"


@pytest.mark.parametrize(
    "bad", [[["100", "1"], ["99", "2"]], [["100", "1"], ["100", "2"]], [["100", "-1"]], [["100", 1.1]], [["99", "2"]]]
)
def test_declines_unsorted_duplicate_negative_lossy_and_crossed_depth(bad):
    with pytest.raises(ValueError):
        walk(dict(BOOK, asks=bad), side="buy", quantity=D(1), limit=None, fee_bps=10)


def _record(home, provider, pair, rows):
    """Append (observed_ms, sample, gap) rows the way the recorder does."""
    store = ObservationStore(home)
    for observed_ms, sample, gap in rows:
        store.append(
            provider,
            pair,
            sample=sample,
            observed_ms=observed_ms,
            next_due_ms=observed_ms + 15000,
            expires_ms=None,
            rules_digest=None,
            gap=gap,
        )


@pytest.fixture
def inspect(home, monkeypatch):
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    wire = dict(COINBASE, **{k: [[*level, 1] for level in levels] for k, levels in BOOK.items()})
    monkeypatch.setattr(spot_books, "_fetch", lambda *_: json.dumps(wire).encode())
    sample = spot_books.observe("coinbase", "ETH-USD")
    at = sample["observed_ms"]
    rows = (
        (sample, None),
        (None, "invalid_book"),
        (dict(sample, asks=wire["asks"], observed_ms=at + 2), None),
        (dict(sample, observed_ms=at + 3), "missed_interval"),
    )
    _record(home, "spot-coinbase", "ETH-USD", [(at + i, detail, gap) for i, (detail, gap) in enumerate(rows)])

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
    assert row["unfilled_because"] == "end_of_recorded_depth" and row["gap"] is None
    assert row["fill_model"]["id"] == "depth_constrained"
    assert row["fill_model"]["size"] == "observed_depth_only"
    assert inspect()[1] == row
    assert inspect(limit="100")[1]["receipt_sha256"] != row["receipt_sha256"]
    for seq in [2, 3, 5]:
        code, error = inspect(sequence=seq)
        assert code == 409 and "filled" not in error
    # A snapshot that arrived after a missed interval still holds its own whole book.
    later = inspect(sequence=4)[1]
    assert later["gap"] == "missed_interval" and later["filled"] == row["filled"]
    assert inspect(venue="x" * 3000)[0] == 413
    for bad in [{"side": "live"}, {"quantity": 0.2}, {"limit": "1e3"}, {"sequence": True}, {"path": "secret"}]:
        assert inspect(**bad)[0] == 400
    assert inspect(token="")[0] == 403
    assert _tree(home) == before


@pytest.mark.parametrize("damaged", ["{", "[" * 100_000 + "]" * 100_000])
def test_an_unreadable_recorded_row_refuses_only_itself(home, inspect, damaged):
    with closing(sqlite3.connect(ObservationStore(home).path)) as db, db:
        db.execute("UPDATE observation_v1 SET sample=? WHERE provider='spot-coinbase' AND sequence=3", (damaged,))
    assert inspect(sequence=3)[0] == 409
    status, row = inspect(sequence=1)
    assert status == 200 and D(row["filled"]) == 2
    assert inspect(sequence=4)[0] == 200


def test_only_the_pairs_latest_64_observations_can_be_chosen(home, inspect):
    (last,) = ObservationStore(home).history("spot-coinbase", "ETH-USD", limit=1)
    at = last["observed_ms"]
    rows = [(at + i, dict(last["sample"], observed_ms=at + i), None) for i in range(1, 62)]
    _record(home, "spot-coinbase", "ETH-USD", rows[:60])
    # Sixty-four observations: sequence 1 is the oldest that can still be chosen.
    assert inspect(sequence=1)[0] == 200
    _record(home, "spot-coinbase", "ETH-USD", rows[60:])
    # Sixty-five: sequence 1 is now too old, while the books after it still answer.
    assert inspect(sequence=1)[0] == 409
    assert inspect(sequence=4)[0] == inspect(sequence=65)[0] == 200
    assert inspect(sequence=66)[0] == 409


def test_a_recorded_kraken_book_is_estimated_through_the_route_at_the_kraken_paper_rate(home, inspect, monkeypatch):
    levels = {"asks": [["20.01", "2"], ["20.02", "1.5"]], "bids": [["20", "1"], ["19.5", "2"]]}
    book = {side: [[*level, 1800000000] for level in rows] for side, rows in levels.items()}
    wire = {"error": [], "result": {"XXBTZUSD": book}}
    monkeypatch.setattr(spot_books, "_fetch", lambda *_: json.dumps(wire).encode())
    sample = spot_books.observe("kraken", "XXBTZUSD")
    assert sample["status"] == "observed" and sample["source_sequence"] is None
    _record(home, "spot-kraken", "XXBTZUSD", [(sample["observed_ms"], sample, None)])
    before = _tree(home)
    status, row = inspect(venue="kraken", pair="XXBTZUSD", side="sell", quantity="2.5", limit="19.5")
    assert status == 200 and (row["venue"], row["pair"], row["sequence"]) == ("kraken", "XXBTZUSD", 1)
    assert row["fee_bps"] == 40 and row["status"] == "filled" and row["unfilled_because"] is None
    legs = [(leg["price"], D(leg["quantity"]), D(leg["fee"])) for leg in row["legs"]]
    assert legs == [("20", 1, D("0.08")), ("19.5", D("1.5"), D("0.117"))]
    assert D(row["fee"]) == D("0.197") and D(row["cash_delta"]) == D("49.053")
    assert D(row["quantity_delta"]) == D("-2.5")
    assert row["remaining_depth"] == {"asks": levels["asks"], "bids": [["19.5", "0.5"]]}
    assert _tree(home) == before
