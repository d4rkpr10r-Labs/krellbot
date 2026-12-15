"""A validated strategy receives future observations one at a time, under the real freeze."""

import json
from decimal import Decimal

import pytest

from krellbot.application import global_loss, live_gate
from krellbot.application.exposure import paper_exposure
from krellbot.application.strategy import StrategyDraftService
from tests.test_grid_replay import pack, recording
from tests.test_ns06_jobs import _auth_headers, _bootstrap_session, _build_app, _post_json

H = 3600000


class Session:
    def __init__(self, home, monkeypatch, plan=None, tape=None):
        self.app = _build_app(home)
        self.auth = _auth_headers(*_bootstrap_session(self.app))
        self.drafts = StrategyDraftService(home)
        self.id = self.drafts.create(plan or pack())["revision_id"]
        self.url = f"/api/v1/strategies/drafts/{self.id}/forward-paper"
        self.tape = tape or recording()
        self.now = 3 * H
        monkeypatch.setattr("time.time_ns", lambda: self.now * 1000000)
        self.receipt = None

    def post(self, body, expect=200, auth=None):
        status, _, raw, _ = _post_json(self.app, self.url, body, headers=self.auth if auth is None else auth)
        assert status == expect, raw
        row = json.loads(raw)
        if status == 200:
            self.receipt = row["receipt"]
        return row

    def sample(self, i, seed=False):
        item = {k: v for k, v in self.tape.items() if seed or k not in ("cash", "fee_bps", "instrument")}

        def window(rows):
            return rows[:i] if seed else rows[i : i + 1]

        for key in ("frames", "marks", "rates"):
            if key in item:
                item[key] = window(item[key])
        if "series" in item:
            item["series"] = {k: window(v) for k, v in item["series"].items()}
        return item

    def start(self, i=3):
        self.drafts.validate(self.id)
        self.now = i * H
        return self.post({"action": "start", "observation": self.sample(i, True)})

    def tick(self, i):
        self.now = (i + 1) * H
        return self.post({"action": "advance", "receipt": self.receipt, "observation": self.sample(i)})


def test_forward_grid_is_flat_until_next_bar_and_visible_to_risk_after_restart(home, monkeypatch):
    s = Session(home, monkeypatch)
    first = s.start()
    assert first["result"]["fills"] == [] and first["result"]["mode"] == "forward_paper"
    assert first["next_close_ms"] == 4 * H
    order = s.tick(3)
    assert [(f["side"], f["level"]) for f in order["result"]["fills"]] == [("buy", 1)]
    s.app = _build_app(home)
    s.auth = _auth_headers(*_bootstrap_session(s.app))
    assert s.post({"action": "read"}) == order
    (pool,) = paper_exposure(home)["pools"]
    assert pool["currency"] == "USD" and pool["pool_id"].endswith(s.id)
    assert Decimal(pool["positions"][0]["quantity"]) == 4
    assert Decimal(pool["valuation"]["net_after_fees"]) == 4
    assert global_loss.read_mark(home, "kraken", "SUIUSD", "spot", now_ms=s.now, age=300)[0] == "unknown"
    s.now += H
    assert paper_exposure(home)["pools"][0]["valuation"]["state"] == "stale"


def test_freeze_and_generation_change_cancel_buys_keep_protection_and_sell(home, monkeypatch):
    s = Session(home, monkeypatch)
    s.start()
    s.tick(3)
    live_gate.engage_kill(home, reason="stop", now=10)
    live_gate.release_kill(home)
    blocked = s.tick(4)
    assert len(blocked["result"]["fills"]) == 1 and blocked["blocked"]
    live_gate.engage_kill(home, reason="stop", now=11)
    assert s.tick(5)["result"]["fills"][-1]["side"] == "sell"
    assert not paper_exposure(home)["pools"][0]["positions"]
    assert len(s.tick(6)["result"]["fills"]) == 2


def test_manual_exit_while_frozen_does_not_drop_protection_or_restart(home, monkeypatch):
    s = Session(home, monkeypatch)
    s.start()
    s.tick(3)
    live_gate.engage_kill(home, reason="stop", now=11)
    assert s.post({"action": "close", "receipt": s.receipt})["status"] == "closing"
    done = s.tick(4)
    assert done["status"] == "closed" and done["result"]["fills"][-1]["reason"] == "manual_exit"
    s.post({"action": "start", "observation": s.sample(5, True)}, 409)


def test_forward_admission_receipt_binding_time_and_stale_tabs(home, monkeypatch):
    s = Session(home, monkeypatch)
    op = {"action": "start", "observation": s.sample(3, True)}
    s.post(op, 403, auth=s.auth[1:])
    s.post(op, 409)
    s.drafts.validate(s.id)
    live_gate.engage_kill(home, reason="stop", now=10)
    s.post(op, 409)
    live_gate.release_kill(home)
    s.now += 1
    first = s.post(op)
    advance = {"action": "advance", "receipt": s.receipt, "observation": s.sample(3)}
    s.post(advance, 400)
    s.now = 4 * H
    assert not s.post(advance)["result"]["fills"]  # already open at activation
    s.post(advance, 409)
    s.post({**advance, "receipt": s.receipt}, 400)
    assert s.post({"action": "read"})["receipt"] != first["receipt"]


def test_forward_loss_freezes_after_sale_even_when_no_new_bid(home, monkeypatch):
    s = Session(home, monkeypatch)
    s.start()
    s.tick(3)
    live_gate.check_paper_loss(home, update={"revision": 0, "limits": {"USD": "10"}, "max_age_seconds": 7200})
    s.tape["frames"][4]["low"] = "6"
    s.tick(4)
    assert live_gate.freeze_state(home).engaged
    assert global_loss.report(home)["usage"]["USD"]["state"] == "breach"


@pytest.mark.parametrize("field", ["pair", "timeframe", "venue"])
def test_observations_cannot_change_identity_or_skip_bars(home, monkeypatch, field):
    s = Session(home, monkeypatch)
    s.start()
    s.now = 5 * H
    for sample in ({**s.sample(3), field: "x"}, s.sample(4)):
        s.post({"action": "advance", "receipt": s.receipt, "observation": sample}, 400)
    assert s.post({"action": "read"})["result"]["fills"] == []


def test_depth_closure_persists_until_actual_opposing_quantity(home, monkeypatch):
    tape = recording()
    for frame in tape["frames"]:
        frame["book"] = {"observed_at_ms": frame["ts_ms"] + H, "asks": [], "bids": []}
    tape["frames"][3]["book"]["asks"] = [["9", "3"]]
    tape["frames"][4]["book"]["bids"] = [["10", "2"]]
    tape["frames"][5]["book"]["bids"] = [["10", "1"]]
    s = Session(home, monkeypatch, pack("depth_constrained"), tape)
    s.start()
    s.tick(3)
    s.post({"action": "close", "receipt": s.receipt})
    assert s.tick(4)["status"] == "closing"
    assert Decimal(paper_exposure(home)["pools"][0]["positions"][0]["quantity"]) == 1
    assert s.tick(5)["status"] == "closed"


def test_freeze_during_processing_cancels_a_candidate_not_the_observation(home, monkeypatch):
    from krellbot.application import forward

    s = Session(home, monkeypatch)
    s.start()
    original = forward._run

    def run(row):
        result = original(row)
        if result["fills"]:
            live_gate.engage_kill(home, reason="stop", now=11)
            live_gate.release_kill(home)
        return result

    monkeypatch.setattr(forward, "_run", run)
    row = s.tick(3)
    assert not row["result"]["fills"] and row["blocked"]
    assert row["next_close_ms"] == 5 * H


def test_active_limit_rejects_stale_first_purchase(home, monkeypatch):
    s = Session(home, monkeypatch)
    s.start()
    live_gate.check_paper_loss(home, update={"revision": 0, "limits": {"USD": "10"}, "max_age_seconds": 60})
    s.now = 4 * H + 61000
    row = s.post({"action": "advance", "receipt": s.receipt, "observation": s.sample(3)})
    assert row["blocked"] and not row["result"]["fills"]


def test_history_limit_only_forces_reductions_and_still_advances(home, monkeypatch):
    from krellbot.application import forward

    monkeypatch.setattr(forward, "MAX_BARS", 5)
    tape = recording()
    for frame in tape["frames"]:
        frame["book"] = {"observed_at_ms": frame["ts_ms"] + H, "asks": [], "bids": []}
    tape["frames"][3]["book"]["asks"] = [["9", "3"]]
    tape["frames"][5]["book"]["bids"] = [["10", "3"]]
    s = Session(home, monkeypatch, pack("depth_constrained"), tape)
    s.start()
    s.tick(3)
    assert s.tick(4)["status"] == "closing"
    assert s.tick(5)["status"] == "closed"
