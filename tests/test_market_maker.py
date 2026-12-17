"""Market making uses later observations, held inventory and one paper cash pool."""

import json
from decimal import Decimal as D

import pytest

from krellbot.application.observation_store import ObservationStore
from krellbot.data import spot_books
from tests.test_ns06_api import _post_json
from tests.test_ns06_jobs import _auth_headers, _bootstrap_session
from tests.test_paper_vs_replay_attribution import _build_app, _tree

PATH = "/api/v1/paper/maker-replay"
PLAN = {
    "venue": "coinbase",
    "pair": "ETH-USD",
    "first": 1,
    "last": 5,
    "cash": "1000",
    "inventory": "1",
    "max_inventory": "3",
    "quantity": "2",
    "lifetime": 4,
    "reprice_bps": 1000,
    "frozen": [],
}
BOOKS = [(99, 101), (97, 98), (96, 98), (102, 103), (100, 102)]


def record(home, monkeypatch, books=BOOKS, *, gap=None, repeat=None):
    store = ObservationStore(home)
    for sequence, (bid, ask) in enumerate(books, 1):
        wire = {
            "sequence": sequence - int(sequence == repeat),
            "asks": [[str(ask), "1", 1]],
            "bids": [[str(bid), "1", 1]],
        }
        monkeypatch.setattr(spot_books, "_fetch", lambda *_, wire=wire: json.dumps(wire).encode())
        now = sequence * 15000
        sample = dict(spot_books.observe("coinbase", "ETH-USD"), observed_ms=now)
        store.append(
            "spot-coinbase",
            "ETH-USD",
            sample=sample,
            observed_ms=now,
            next_due_ms=now + 15000,
            expires_ms=None,
            rules_digest=None,
            gap="missed_interval" if gap == sequence else None,
        )


def run(home, **opts):
    from krellbot.application.market_maker import simulate

    return simulate(home, {**PLAN, **opts})


def test_resting_quotes_partial_fills_and_replacement_keep_their_own_reservations(home, monkeypatch):
    record(home, monkeypatch)
    before = _tree(home)
    app = _build_app(home)
    headers = _auth_headers(*_bootstrap_session(app))
    assert _post_json(app, PATH, PLAN, headers=headers[1:])[0] == 403
    status, _, raw, _ = _post_json(app, PATH, PLAN, headers=headers)
    assert status == 200
    result = run(home)
    assert result == json.loads(raw) == run(home)
    assert result["model"] == "maker_cross_v1" and result["mode"] == "paper_replay"
    assert result["fill_model"]["id"] == "depth_constrained" and result["queue"] == "unknown"
    rows = result["events"]
    bid = rows[0]["order"]
    assert [(r["sequence"], r["status"]) for r in rows if r["order"] == bid] == [
        (1, "open"),
        (2, "partial"),
        (3, "filled"),
    ]
    assert [(f["sequence"], f["side"], D(f["price"]), D(f["quantity"])) for f in result["fills"]] == [
        (2, "buy", 99, 1),
        (3, "buy", 99, 1),
        (4, "sell", 101, 1),
    ]
    assert D(result["cash"]) == D(1000) - D(198) * D("1.012") + D(101) * D("0.988")
    assert D(result["inventory"]) == 2
    states = result["ledger"]
    assert D(states[0]["reserved_cash"]) == D("200.376") and D(states[0]["reserved_units"]) == 1
    assert D(states[1]["reserved_cash"]) == D("100.188")
    assert all(0 <= D(r["reserved_cash"]) <= D(r["cash"]) for r in states)
    assert all(0 <= D(r["reserved_units"]) <= D(r["inventory"]) <= 3 for r in states)
    assert D(states[-1]["reserved_units"]) == D(states[-1]["reserved_cash"]) == 0
    assert any(r["reason"] == "end" for r in rows)
    assert _tree(home) == before


def test_lifetime_reprice_and_equal_touch(home, monkeypatch):
    record(home, monkeypatch, [(99, 101), (98, 99), (99, 102), (99, 102), (99, 102)])
    result = run(home, lifetime=1)
    assert not result["fills"]
    assert [e["reason"] for e in result["events"]].count("expired") == 6
    other = run(home, reprice_bps=10)
    assert any(e["reason"] == "reprice" for e in other["events"])
    assert other["receipt_sha256"] != result["receipt_sha256"]
    assert other["books_sha256"] == result["books_sha256"]


def test_frozen_bid_is_cancelled_before_cross_but_sale_survives(home, monkeypatch):
    record(home, monkeypatch)
    result = run(home, frozen=[2, 3, 4, 5])
    assert [(f["side"], f["sequence"]) for f in result["fills"]] == [("sell", 4)]
    assert [e["sequence"] for e in result["events"] if e["reason"] == "frozen"] == [2]
    assert D(result["inventory"]) == 0


def test_no_shorting_or_cash_overcommitment(home, monkeypatch):
    record(home, monkeypatch)
    result = run(home, cash="100", inventory="0")
    assert not result["fills"] and not result["events"]
    assert D(result["cash"]) == 100 and D(result["inventory"]) == 0


@pytest.mark.parametrize("kind", ["gap", "repeat"])
def test_never_reuses_one_snapshot_or_bridges_a_gap(home, monkeypatch, kind):
    record(home, monkeypatch, **{kind: 3})
    with pytest.raises(ValueError):
        run(home)


@pytest.mark.parametrize(
    "bad",
    [
        {"last": 6},
        {"first": True},
        {"quantity": "0"},
        {"mode": "live"},
        {"frozen": [1, 1]},
        {"inventory": "4"},
        {"cash": 1.2},
        {"reprice_bps": -1},
        {"lifetime": 0},
    ],
)
def test_api_rejects_invalid_scenarios(home, monkeypatch, bad):
    record(home, monkeypatch)
    app = _build_app(home)
    headers = _auth_headers(*_bootstrap_session(app))
    status, _, raw, _ = _post_json(app, PATH, {**PLAN, **bad}, headers=headers)
    assert status == (409 if bad.get("last") else 400)
    assert "fills" not in json.loads(raw)


def test_touch_then_strict_cross_only_executes_the_renewed_offer(home, monkeypatch):
    record(home, monkeypatch, [(99, 101), (98, 99), (100, 102), (100, 102), (100, 102)])
    result = run(home, lifetime=1)
    assert [(f["sequence"], f["side"], f["price"], f["order"]) for f in result["fills"]] == [(3, "sell", "99", 4)]
    assert result["events"][2]["reason"] == "expired"


def test_cancels_a_quote_before_placing_a_new_one_at_a_different_price(home, monkeypatch):
    record(home, monkeypatch, [(99, 101), (100, 102), (101, 103), (102, 104), (103, 105)])
    result = run(home, reprice_bps=10)
    assert not result["fills"]
    assert [
        (event["status"], event["order"], event["price"]) for event in result["events"] if event["sequence"] == 2
    ] == [("cancelled", 1, "99"), ("cancelled", 2, "101"), ("open", 3, "100"), ("open", 4, "102")]
