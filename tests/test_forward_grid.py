"""A validated grid receives future bars one at a time, under the real freeze and loss limits."""

import json
from contextlib import contextmanager
from decimal import Decimal

import pytest

from krellbot.application import exposure, forward, global_loss, live_gate
from krellbot.application.exposure import paper_exposure
from krellbot.application.strategy import StrategyDraftService
from tests.test_grid_replay import booked, pack, recording
from tests.test_ns06_jobs import _auth_headers, _bootstrap_session, _build_app, _post_json

H = 3600000
MINUTE = 60000


class Session:
    """One browser tab on one account. The clock is the test's; bar i closes at (i + 1) hours.

    A session made with ``share`` uses the same workstation and clock, for a second account.
    """

    def __init__(self, home, monkeypatch, plan=None, tape=None, share=None):
        self.home = home
        if share is None:
            self.app = _build_app(home)
            self.auth = _auth_headers(*_bootstrap_session(self.app))
            self.clock = [3 * H]
            monkeypatch.setattr("time.time_ns", lambda: self.clock[0] * 1000000)
        else:
            self.app, self.auth, self.clock = share.app, share.auth, share.clock
        self.drafts = StrategyDraftService(home)
        self.id = self.drafts.create(plan or pack())["revision_id"]
        self.url = f"/api/v1/strategies/drafts/{self.id}/forward-paper"
        self.tape = tape or recording()
        self.receipt = None

    @property
    def now(self):
        return self.clock[0]

    @now.setter
    def now(self, value):
        self.clock[0] = value

    def post(self, body, expect=200, auth=None):
        status, headers, raw, _ = _post_json(self.app, self.url, body, headers=self.auth if auth is None else auth)
        assert status == expect, raw
        row = json.loads(raw)
        if status != 403:  # The shared session gate answers before the route.
            assert dict(headers)["cache-control"] == "no-store"
        if status == 200:
            self.receipt = row["receipt"]
        return row

    def code(self, body, expect):
        return self.post(body, expect)["error"]["code"]

    def sample(self, i, seed=False):
        if seed:
            return {**self.tape, "frames": self.tape["frames"][:i]}
        return {
            **{key: self.tape[key] for key in ("venue", "pair", "timeframe")},
            "frames": self.tape["frames"][i : i + 1],
        }

    def start(self, i=3):
        self.drafts.validate(self.id)
        self.now = i * H
        return self.post({"action": "start", "observation": self.sample(i, True)})

    def step(self, i, expect=200):
        row = self.post({"action": "advance", "receipt": self.receipt, "observation": self.sample(i)}, expect)
        if expect == 200:  # What a step commits reads back the same.
            assert self.post({"action": "read"}) == row
        return row

    def tick(self, i, expect=200):
        self.now = (i + 1) * H
        return self.step(i, expect)

    def pool(self):
        (pool,) = [row for row in paper_exposure(self.home)["pools"] if row["pool_id"].endswith(self.id)]
        return pool


def sides(row):
    return [(fill["bar"], fill["side"], fill["reason"]) for fill in row["result"]["fills"]]


def test_a_forward_grid_buys_only_after_its_warm_up_and_shows_in_paper_risk_after_a_restart(home, monkeypatch):
    s = Session(home, monkeypatch)
    first = s.start()
    assert first["result"]["fills"] == [] and first["result"]["mode"] == "forward_paper"
    assert first["status"] == "active" and first["blocked"] and first["next_close_ms"] == 4 * H
    order = s.tick(3)
    assert sides(order) == [(3, "buy", "limit")] and not order["blocked"]
    s.app = _build_app(home)
    s.auth = _auth_headers(*_bootstrap_session(s.app))
    assert s.post({"action": "read"}) == order
    exposure = paper_exposure(home)
    assert exposure["sources"] == {"spot": "available", "events": "available", "forward": "available"}
    (pool,) = exposure["pools"]
    assert (pool["pool_id"], pool["venue"], pool["currency"]) == ("forward:grid:" + s.id, "kraken", "USD")
    assert Decimal(pool["positions"][0]["quantity"]) == 4 and Decimal(pool["open_cost"]) == 40
    # Level 2's resting buy of 5 at 8 holds back its cash.
    assert [Decimal(pool[key]) for key in ("cash", "reserved", "available")] == [360, 40, 320]
    assert pool["positions"][0]["valuation"]["source"] == "closed_candle"
    assert Decimal(pool["valuation"]["net_after_fees"]) == 4
    # The account's closes never reach the shared observed prices the paper wallets use.
    assert global_loss.read_mark(home, "kraken", "SUIUSD", "spot", now_ms=s.now, age=300)[0] == "unknown"
    s.now += H
    assert s.pool()["valuation"]["state"] == "stale"


def test_a_bar_already_open_at_the_start_never_buys(home, monkeypatch):
    s = Session(home, monkeypatch)
    s.drafts.validate(s.id)
    s.now = 3 * H + 1
    s.post({"action": "start", "observation": s.sample(3, True)})
    opened = s.tick(3)
    assert opened["blocked"] and opened["result"]["fills"] == []
    assert sides(s.tick(4)) == [(4, "buy", "limit"), (4, "buy", "limit")]


def test_a_freeze_or_a_new_freeze_generation_stops_buying_while_sales_continue(home, monkeypatch):
    s = Session(home, monkeypatch)
    s.start()
    s.tick(3)
    live_gate.engage_kill(home, reason="stop", now=10)
    live_gate.release_kill(home)
    blocked = s.tick(4)
    assert len(blocked["result"]["fills"]) == 1 and blocked["blocked"]
    live_gate.engage_kill(home, reason="stop", now=11)
    assert sides(s.tick(5))[-1] == (5, "sell", "limit")
    assert not s.pool()["positions"]
    frozen = s.tick(6)
    assert len(frozen["result"]["fills"]) == 2 and frozen["blocked"]


def test_a_freeze_while_a_bar_is_open_stops_it_buying_even_after_a_late_step(home, monkeypatch):
    s = Session(home, monkeypatch)
    s.start()
    s.now = 4 * H + 10 * MINUTE  # Bar 4 has opened. A freeze comes and goes.
    live_gate.engage_kill(home, reason="stop", now=1)
    s.now = 4 * H + 20 * MINUTE
    live_gate.release_kill(home)
    s.now = 4 * H + 50 * MINUTE  # Bar 3 is still the latest closed bar.
    assert s.step(3)["blocked"]
    s.now = 5 * H
    late = s.step(4)
    assert late["blocked"] and late["result"]["fills"] == []
    s.tick(5)
    assert sides(s.tick(6)) == [(6, "buy", "limit")]


def test_an_account_whose_bars_arrive_a_minute_late_still_buys(home, monkeypatch):
    s = Session(home, monkeypatch)
    s.drafts.validate(s.id)
    s.now = 3 * H + MINUTE
    s.post({"action": "start", "observation": s.sample(3, True)})
    rows = {}
    for i in range(3, 7):
        s.now = (i + 1) * H + MINUTE
        rows[i] = s.step(i)
    assert rows[3]["blocked"] and not rows[4]["blocked"] and not rows[6]["blocked"]
    assert sides(rows[6]) == [(4, "buy", "limit"), (4, "buy", "limit"), *sides(rows[5])[2:], (6, "buy", "limit")]
    # With no freeze change, the start's snapshot is all a later bar needs.
    assert forward._load(home, s.id)[1]["snapshots"] == [[3 * H + MINUTE, 0]]


def test_after_a_release_buying_waits_for_a_bar_that_opens_after_a_step_has_seen_it(home, monkeypatch):
    s = Session(home, monkeypatch)
    s.start()
    s.now = 4 * H + 10 * MINUTE
    live_gate.engage_kill(home, reason="stop", now=1)
    s.now = 4 * H + 50 * MINUTE
    assert s.step(3)["blocked"]  # It records entries as frozen.
    s.now = 4 * H + 55 * MINUTE
    live_gate.release_kill(home)  # Before bar 5 opens, but no step saw it then.
    rows = {}
    for i in (4, 5, 6):
        s.now = (i + 1) * H + MINUTE
        rows[i] = s.step(i)
    assert rows[4]["blocked"] and rows[5]["blocked"] and not rows[6]["blocked"]
    assert sides(rows[6]) == [(6, "buy", "limit")]


def test_a_clock_set_back_between_steps_keeps_the_account_readable_and_cautious(home, monkeypatch):
    s = Session(home, monkeypatch)
    s.start()
    s.now = 3 * H + 5 * MINUTE
    live_gate.engage_kill(home, reason="stop", now=1)
    live_gate.release_kill(home)
    s.now = 5 * H + 30 * MINUTE  # Bar 3 arrives after bar 4 has closed.
    assert s.step(3)["blocked"]
    s.now = 5 * H + 10 * MINUTE  # The clock goes back 20 minutes, then the freeze changes again.
    live_gate.engage_kill(home, reason="stop", now=2)
    live_gate.release_kill(home)
    assert s.step(4)["blocked"]  # Its read-back would fail on snapshots out of order.
    assert s.tick(5)["blocked"]
    assert sides(s.tick(6)) == [(6, "buy", "limit")]


def test_a_buying_step_prices_the_limits_once_under_its_lock_and_again_after_it(home, monkeypatch):
    s = Session(home, monkeypatch)
    s.start()
    live_gate.check_paper_loss(home, update={"revision": 0, "limits": {"USD": "1000"}, "max_age_seconds": 7200})
    held, projections = [], []
    lock, project = live_gate.entry_lock, exposure.paper_exposure

    @contextmanager
    def watched(at):
        with lock(at) as acquired:
            held.append(None)
            try:
                yield acquired
            finally:
                held.pop()

    def counted(*args, **kwargs):
        projections.append(bool(held))
        return project(*args, **kwargs)

    monkeypatch.setattr(live_gate, "entry_lock", watched)
    monkeypatch.setattr(exposure, "paper_exposure", counted)
    assert sides(s.tick(3)) == [(3, "buy", "limit")]
    # One with the step's lock held, its sales saved; one after, which takes the lock for itself.
    assert projections == [True, False]


def test_a_failed_loss_check_after_a_saved_step_still_answers_with_the_step(home, monkeypatch):
    s = Session(home, monkeypatch)
    s.start()

    def broken(*args, **kwargs):
        raise KeyError("damaged")

    monkeypatch.setattr(live_gate, "check_paper_loss", broken)
    assert sides(s.tick(3)) == [(3, "buy", "limit")]


def test_a_failed_entry_check_saves_the_bar_without_its_buys(home, monkeypatch):
    s = Session(home, monkeypatch)
    s.start()

    def broken(*args, **kwargs):
        raise KeyError("damaged")

    monkeypatch.setattr(live_gate, "entry_decision", broken)
    row = s.tick(3)
    assert row["blocked"] and row["result"]["fills"] == []


def test_a_close_while_frozen_sells_at_the_next_open_and_ends_the_account(home, monkeypatch):
    s = Session(home, monkeypatch)
    s.start()
    s.tick(3)
    live_gate.engage_kill(home, reason="stop", now=11)
    assert s.post({"action": "close", "receipt": s.receipt})["status"] == "closing"
    assert s.code({"action": "close", "receipt": s.receipt}, 409) == "forward_close_requested"
    done = s.tick(4)
    assert done["status"] == "closed" and sides(done)[-1] == (4, "sell", "manual_exit")
    assert s.code({"action": "advance", "receipt": s.receipt, "observation": s.sample(5)}, 409) == (
        "forward_account_closed"
    )
    assert s.code({"action": "start", "observation": s.sample(5, True)}, 409) == "forward_account_exists"


def test_a_close_waits_for_the_first_open_after_the_request(home, monkeypatch):
    s = Session(home, monkeypatch)
    s.start()
    s.tick(3)
    s.now += 1  # Bar 4 opened before the request, so its open is already past.
    requested = s.post({"action": "close", "receipt": s.receipt})
    assert requested["status"] == "closing" and s.post({"action": "read"}) == requested
    held = s.tick(4)
    assert held["status"] == "closing" and held["blocked"] and len(held["result"]["fills"]) == 1
    assert sides(s.tick(5))[-1] == (5, "sell", "manual_exit")


def test_start_needs_a_session_a_validated_grid_open_entries_and_the_latest_closed_bar(home, monkeypatch):
    s = Session(home, monkeypatch)
    op = {"action": "start", "observation": s.sample(3, True)}
    s.post(op, 403, auth=s.auth[1:])
    assert s.code(op, 409) == "grid_not_validated"
    s.drafts.validate(s.id)
    live_gate.engage_kill(home, reason="stop", now=10)
    assert s.code(op, 409) == "forward_entries_frozen"
    live_gate.release_kill(home)
    s.now = 4 * H  # Bar 3 has closed, so bar 2 is no longer the latest.
    assert s.code(op, 400) == "invalid_forward_observation"
    s.now = 3 * H - 1  # Bar 2 has not closed yet.
    assert s.code(op, 400) == "invalid_forward_observation"
    many = {**s.tape, "frames": [{**s.tape["frames"][0], "ts_ms": i * H} for i in range(2049)]}
    s.now = 2049 * H
    assert s.code({"action": "start", "observation": many}, 400) == "invalid_forward_observation"
    assert not (home / "run" / "forward-v1").exists() or not any((home / "run" / "forward-v1").iterdir())
    s.now = 3 * H
    assert s.post(op)["status"] == "active"


def test_a_receipt_is_good_for_one_step_and_a_bar_must_have_closed(home, monkeypatch):
    s = Session(home, monkeypatch)
    first = s.start()
    advance = {"action": "advance", "receipt": s.receipt, "observation": s.sample(3)}
    s.now = 4 * H - 1
    assert s.code(advance, 400) == "invalid_forward_observation"
    s.now = 4 * H
    s.post(advance)
    assert s.code(advance, 409) == "forward_receipt_stale"
    assert s.code({**advance, "receipt": s.receipt}, 400) == "invalid_forward_observation"
    assert s.post({"action": "read"})["receipt"] not in (None, first["receipt"])


def test_a_loss_realized_by_a_stop_engages_the_freeze(home, monkeypatch):
    s = Session(home, monkeypatch)
    s.start()
    s.tick(3)
    live_gate.check_paper_loss(home, update={"revision": 0, "limits": {"USD": "10"}, "max_age_seconds": 7200})
    s.tape["frames"][4]["low"] = "6"
    assert sides(s.tick(4))[-1] == (4, "sell", "stop")
    assert live_gate.freeze_state(home).engaged
    assert global_loss.report(home)["usage"]["USD"]["state"] == "breach"


@pytest.mark.parametrize("field", ["pair", "timeframe", "venue"])
def test_observations_cannot_change_the_market_or_skip_a_bar(home, monkeypatch, field):
    s = Session(home, monkeypatch)
    s.start()
    s.now = 5 * H
    for sample in ({**s.sample(3), field: "x"}, s.sample(4)):
        assert s.code({"action": "advance", "receipt": s.receipt, "observation": sample}, 400) == (
            "invalid_forward_observation"
        )
    assert s.post({"action": "read"})["result"]["fills"] == []


def test_a_depth_close_keeps_the_unsold_part_until_new_bids_arrive(home, monkeypatch):
    tape = booked()
    tape["frames"][3]["book"]["asks"] = [["9", "3"]]
    tape["frames"][4]["book"]["bids"] = [["10", "2"]]
    tape["frames"][5]["book"]["bids"] = [["10", "2"]]  # The same size at the same price is not new size.
    tape["frames"][6]["book"]["bids"] = [["9.5", "1"]]
    s = Session(home, monkeypatch, pack("depth_constrained"), tape)
    s.start()
    s.tick(3)
    s.post({"action": "close", "receipt": s.receipt})
    assert s.tick(4)["status"] == "closing"
    assert Decimal(s.pool()["positions"][0]["quantity"]) == 1
    assert s.tick(5)["status"] == "closing"
    assert Decimal(s.pool()["positions"][0]["quantity"]) == 1
    done = s.tick(6)
    assert done["status"] == "closed" and sides(done)[-1] == (6, "sell", "manual_exit")
    assert s.pool()["positions"] == []


def test_a_stop_triggered_before_a_close_keeps_its_reason_and_cap(home, monkeypatch):
    tape = booked()
    tape["frames"][3]["book"]["asks"] = [["9", "3"]]
    tape["frames"][4]["low"] = "6"  # Through the stop at 7, with no bid to sell into.
    tape["frames"][5]["book"]["bids"] = [["12", "3"]]
    s = Session(home, monkeypatch, pack("depth_constrained"), tape)
    s.start()
    s.tick(3)
    stopped = s.tick(4)
    assert stopped["result"]["levels"][0]["pending_exit"] == "stop"
    s.post({"action": "close", "receipt": s.receipt})
    sale = s.tick(5)["result"]["fills"][-1]
    assert (sale["reason"], Decimal(sale["price"]), Decimal(sale["qty"])) == ("stop", 7, 3)


def test_a_freeze_during_the_replay_cancels_the_buy_but_keeps_the_bar(home, monkeypatch):
    from krellbot.application import forward

    s = Session(home, monkeypatch)
    s.start()
    original = forward._run

    def run(*args):
        result = original(*args)
        if result["fills"]:
            live_gate.engage_kill(home, reason="stop", now=11)
            live_gate.release_kill(home)
        return result

    monkeypatch.setattr(forward, "_run", run)
    row = s.tick(3)
    assert not row["result"]["fills"] and row["blocked"]
    assert row["next_close_ms"] == 5 * H


@pytest.mark.parametrize(("late", "buys"), [(60000, True), (60001, False)])
def test_under_a_loss_limit_a_purchase_needs_a_bar_no_older_than_its_limit(home, monkeypatch, late, buys):
    s = Session(home, monkeypatch)
    s.start()
    live_gate.check_paper_loss(home, update={"revision": 0, "limits": {"USD": "10"}, "max_age_seconds": 60})
    s.now = 4 * H + late
    row = s.step(3)
    assert row["blocked"] is not buys and bool(row["result"]["fills"]) is buys


def test_near_the_bar_limit_the_account_closes_itself_and_refuses_bars_past_it(home, monkeypatch):
    from krellbot.application import forward

    monkeypatch.setattr(forward, "MAX_BARS", 6)  # Within 1% of it means from 5 bars.
    tape = booked()
    tape["frames"][3]["book"]["asks"] = [["9", "3"]]
    s = Session(home, monkeypatch, pack("depth_constrained"), tape)
    s.start()
    assert s.tick(3)["status"] == "active"
    closing = s.tick(4)  # The fifth bar: it buys nothing, and the next bar sells.
    assert closing["status"] == "closing" and closing["blocked"]
    assert s.post({"action": "read"}) == closing
    assert s.tick(5)["status"] == "closing"  # No bid yet: the holding stays.
    before = (home / "run" / "forward-v1" / f"{s.id}.json").read_bytes()
    s.now = 7 * H
    assert s.code({"action": "advance", "receipt": s.receipt, "observation": s.sample(6)}, 409) == (
        "forward_history_full"
    )
    assert (home / "run" / "forward-v1" / f"{s.id}.json").read_bytes() == before
    assert Decimal(s.pool()["positions"][0]["quantity"]) == 3
