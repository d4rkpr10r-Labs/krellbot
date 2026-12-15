"""One operator check prices resting maker orders against the newest public observation."""

import json
from decimal import Decimal as D

import pytest

from krellbot.application import global_loss, live_gate
from krellbot.application.exposure import paper_exposure
from krellbot.application.observation_store import ObservationStore
from krellbot.data import spot_books
from tests.test_market_maker import BOOKS, PLAN
from tests.test_ns06_jobs import _auth_headers, _bootstrap_session, _build_app, _post_json

MARKET = {"venue": "coinbase", "pair": "ETH-USD"}
SETTINGS = {k: PLAN[k] for k in ("cash", "quantity", "max_inventory", "lifetime", "reprice_bps")}


class Maker:
    def __init__(self, home, monkeypatch):
        self.home = home
        self.patch = monkeypatch
        self.app = _build_app(home)
        self.auth = _auth_headers(*_bootstrap_session(self.app))
        self.now = 0
        self.receipt = None
        monkeypatch.setattr("time.time_ns", lambda: self.now * 1000000)

    def observe(self, i, *, gap=None):
        self.now = i * 15000
        bid, ask = BOOKS[i - 1]
        wire = {"sequence": i, "asks": [[str(ask), "1", 1]], "bids": [[str(bid), "1", 1]]}
        self.patch.setattr(spot_books, "_fetch", lambda *_: json.dumps(wire).encode())
        sample = dict(spot_books.observe("coinbase", "ETH-USD"), observed_ms=self.now)
        ObservationStore(self.home).append(
            "spot-coinbase",
            "ETH-USD",
            sample=sample,
            observed_ms=self.now,
            next_due_ms=self.now + 15000,
            expires_ms=None,
            rules_digest=None,
            gap=gap,
        )

    def post(self, action, status=200, *, auth=None, **extra):
        body = {"action": action, **MARKET}
        if action == "start":
            body["settings"] = SETTINGS
        elif action != "read":
            body["receipt"] = self.receipt
        code, _, raw, _ = _post_json(
            self.app, "/api/v1/paper/forward-maker", {**body, **extra}, headers=self.auth if auth is None else auth
        )
        assert code == status, raw
        data = json.loads(raw)
        if code == 200:
            self.receipt = data["receipt"]
        return data


def test_waiting_bid_partial_fills_and_reservations_survive_restart(home, monkeypatch):
    m = Maker(home, monkeypatch)
    m.observe(1)
    m.post("start", 403, auth=m.auth[1:])
    first = m.post("start")
    assert D(first["reserved_cash"]) == D("200.376")
    m.post("advance", 409)
    m.observe(2)
    step = m.post("advance")
    assert D(step["inventory"]) == 1 and D(step["reserved_cash"]) == D("100.188")
    # The current offer (98) would cross our own remaining bid at 99.
    assert D(step["reserved_units"]) == 0
    assert [(o["side"], D(o["left"])) for o in step["orders"]] == [("buy", 1)]
    nxt = Maker(home, monkeypatch)
    nxt.now = m.now
    assert nxt.post("read") == step
    nxt.observe(3)
    nxt.post("advance", 409, receipt=first["receipt"])
    after = nxt.post("advance")
    assert D(after["inventory"]) == D(after["reserved_units"]) == 2
    (pool,) = paper_exposure(home)["pools"]
    assert pool["currency"] == "USD" and pool["pool_id"].startswith("forward:maker:")
    assert D(pool["valuation"]["open_value"]) == 192
    assert D(pool["available"]) + D(pool["reserved"]) == D(pool["cash"])


def test_crossing_a_freeze_generation_blocks_retained_bids_and_keeps_offers(home, monkeypatch):
    m = Maker(home, monkeypatch)
    m.observe(1)
    m.post("start")
    m.observe(2)
    m.post("advance")
    live_gate.engage_kill(home, reason="halt", now=31)
    live_gate.release_kill(home)
    m.observe(3)
    row = m.post("advance")
    assert D(row["inventory"]) == 1 and D(row["reserved_cash"]) == 0
    assert row["events"][0]["reason"] == "frozen"
    live_gate.engage_kill(home, reason="halt", now=46)
    m.observe(4)
    row = m.post("advance")
    assert D(row["inventory"]) == 0 and row["fills"][0]["side"] == "sell"


def test_manual_close_releases_and_sells_only_remaining_public_depth(home, monkeypatch):
    m = Maker(home, monkeypatch)
    for i in (1, 2, 3):
        m.observe(i)
        m.post("start" if i == 1 else "advance")
    live_gate.engage_kill(home, reason="stop", now=46)
    close = m.post("close")
    assert D(close["reserved_units"]) == D(close["reserved_cash"]) == 0
    m.observe(4)
    after = m.post("advance")
    assert after["status"] == "closing" and D(after["inventory"]) == 1
    m.observe(5)
    assert m.post("advance")["status"] == "closed"
    assert not paper_exposure(home)["pools"][0]["positions"]


@pytest.mark.parametrize("skip", [True, False])
def test_skipped_or_missing_capture_cancels_old_quotes_before_matching(home, monkeypatch, skip):
    m = Maker(home, monkeypatch)
    m.observe(1)
    m.post("start")
    m.observe(2, gap=None if skip else "missed_interval")
    if skip:
        m.observe(3)
    row = m.post("advance")
    assert row["events"][0]["reason"] == "gap" and not row["fills"]


def test_loss_on_a_new_partial_fill_freezes_and_untrusted_depth_is_rejected(home, monkeypatch):
    m = Maker(home, monkeypatch)
    m.observe(1)
    m.post("start", 400, settings={**SETTINGS, "bids": [[99, 9]]})
    live_gate.check_paper_loss(home, update={"revision": 0, "limits": {"USD": "1"}, "max_age_seconds": 30})
    m.post("start")
    m.observe(2)
    row = m.post("advance")
    assert len(row["fills"]) == 1
    assert global_loss.report(home)["usage"]["USD"]["state"] == "breach"
    assert live_gate.freeze_state(home).engaged


def test_stale_or_future_capture_and_freeze_refuse_new_accounts(home, monkeypatch):
    maker = Maker(home, monkeypatch)
    maker.observe(1)
    maker.now -= 1
    maker.post("start", 409)
    maker.now = 45000
    maker.post("start", 409)
    maker.observe(4)
    live_gate.engage_kill(home, reason="halt", now=61)
    maker.post("start", 409)
    assert not paper_exposure(home)["pools"]
