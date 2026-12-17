"""No historical entry when the first post-release observation is a late catch-up."""

import json
from decimal import Decimal

import pytest

from krellbot.application import forward, live_gate
from krellbot.backtest.receipt import pack_sha256 as digest
from tests.test_basket import basket
from tests.test_basket import recording as basket_tape
from tests.test_forward_grid import H, Session
from tests.test_forward_maker import Maker
from tests.test_margin_replay import pack as margin
from tests.test_margin_replay import tape as margin_tape
from tests.test_ns06_jobs import _auth_headers, _bootstrap_session, _build_app


def alter_ledger(home, maker, key, value):
    (path,) = (home / "run" / ("maker-v1" if maker else "forward-v1")).glob("*.json")
    ledger = json.loads(path.read_bytes())
    ledger.pop("receipt")
    prior = ledger["steps"][-1] if maker else ledger
    prior[key] = value
    receipt = digest(ledger["steps"] if maker else ledger)
    path.write_text(json.dumps({**ledger, "receipt": receipt}), encoding="utf-8")
    return receipt


def advance(s, i, expect=200):
    return s.post({"action": "advance", "observation": s.sample(i), "receipt": s.receipt}, expect)


@pytest.mark.parametrize("kind", ["grid", "basket", "margin"])
@pytest.mark.parametrize("delay", [0, H // 2])
def test_only_a_new_opening_after_resumption_can_increase_exposure(home, monkeypatch, kind, delay):
    config = {"grid": (), "margin": (margin(), margin_tape()), "basket": (basket(), basket_tape())}
    s = Session(home, monkeypatch, *config[kind])
    s.start(2)
    live_gate.engage_kill(home, reason="paused", now=7201)
    s.now = 4 * H + delay
    live_gate.release_kill(home)
    late = advance(s, 2)
    assert late["blocked"] and not late["result"]["fills"]
    s.app = _build_app(home)
    s.auth = _auth_headers(*_bootstrap_session(s.app))
    assert s.post({"action": "read"}) == late
    inside = advance(s, 3)
    assert not inside["result"]["fills"] and inside["blocked"]
    following = s.tick(4)
    if delay:
        # This bar was already open at release.
        assert not following["result"]["fills"] and following["blocked"]
        if kind == "grid":
            s.tick(5)
            assert s.tick(6)["result"]["fills"][0]["bar"] == 6
    else:
        # Opening at the boundary is eligible.
        assert following["result"]["fills"][0]["bar"] == 4
        assert not following["blocked"]


def test_catch_up_preserves_exits_and_does_not_rebuy_before_resumption(home, monkeypatch):
    s = Session(home, monkeypatch)
    s.start()
    s.tick(3)
    live_gate.engage_kill(home, reason="paused", now=14401)
    s.now = 6 * H + 1
    live_gate.release_kill(home)
    assert advance(s, 4)["blocked"]
    sold = advance(s, 5)
    assert [fill["side"] for fill in sold["result"]["fills"]] == ["buy", "sell"]
    after = s.tick(6)
    assert after["blocked"] and after["result"]["fills"] == sold["result"]["fills"]


def test_arming_commits_after_the_next_bar_has_already_opened(home, monkeypatch):
    s = Session(home, monkeypatch)
    run = forward._run

    def price(row):
        result = run(row)
        s.now += 1
        return result

    with monkeypatch.context() as patch:
        patch.setattr(forward, "_run", price)
        s.start()
    assert not s.tick(3)["result"]["fills"]
    assert s.tick(4)["result"]["fills"]


def change_clock_after_check(monkeypatch, account, new_time):
    check = forward.safe_pool

    def delayed(home, pool, *args):
        clear = check(home, pool, *args)
        account.now = new_time
        return clear

    monkeypatch.setattr(forward, "safe_pool", delayed)


def test_expiry_during_authorization_keeps_only_the_reduction_path(home, monkeypatch):
    s = Session(home, monkeypatch)
    s.start()
    s.now = 5 * H - 1
    change_clock_after_check(monkeypatch, s, 5 * H)
    applied = advance(s, 3)
    assert applied["blocked"] and not applied["result"]["fills"]
    assert applied["next_close_ms"] == 5 * H


@pytest.mark.parametrize("clock", [4 * H - 1, float("nan")])
def test_a_bad_commit_clock_cannot_buy_or_consume_a_bar(home, monkeypatch, clock):
    s = Session(home, monkeypatch)
    first = s.start()
    s.now = 4 * H
    change_clock_after_check(monkeypatch, s, clock)
    advance(s, 3, 409)
    s.now = 4 * H
    assert s.post({"action": "read"}) == first


@pytest.mark.parametrize("clock", [29999, 60000, float("nan")])
def test_a_bad_clock_or_expiring_book_at_commit_leaves_maker_receipt_intact(home, monkeypatch, clock):
    m = Maker(home, monkeypatch)
    m.observe(1)
    first = m.post("start")
    m.observe(2)
    change_clock_after_check(monkeypatch, m, clock)
    if clock == 60000:
        reduced = m.post("advance")
        assert reduced["receipt"] != first["receipt"]
        assert reduced["frozen"] is True and reduced["committed_ms"] == clock
        assert not reduced["orders"] and not reduced["fills"]
        assert Decimal(reduced["inventory"]) == Decimal(reduced["reserved_cash"]) == 0
        assert m.post("read") == reduced
    else:
        m.post("advance", 409)
        m.now = 60000
        assert m.post("read") == first
    assert Decimal(m.post("close")["reserved_cash"]) == 0


@pytest.mark.parametrize("maker", [True, False])
def test_noninteger_ledger_generation_cannot_match_generation_zero(home, monkeypatch, maker):
    if maker:
        m = Maker(home, monkeypatch)
        m.observe(1)
        m.post("start")
        m.observe(2)
    else:
        s = Session(home, monkeypatch)
        s.start()
    receipt = alter_ledger(home, maker, "generation", False)
    if maker:
        m.receipt = receipt
        blocked = m.post("advance")
        assert not blocked["fills"] and Decimal(blocked["reserved_cash"]) == 0
    else:
        s.receipt = receipt
        blocked = s.tick(3)
        assert blocked["blocked"] and not blocked["result"]["fills"]


def test_loss_policy_expiring_before_commit_is_stricter_than_a_fresh_hourly_bar(home, monkeypatch):
    s = Session(home, monkeypatch)
    s.start()
    live_gate.check_paper_loss(home, update={"revision": 0, "limits": {"USD": "10"}, "max_age_seconds": 60})
    s.now = 4 * H + 59999
    change_clock_after_check(monkeypatch, s, 4 * H + 60000)
    checked = advance(s, 3)
    assert checked["blocked"] and not checked["result"]["fills"]


def test_another_pool_mark_expiring_before_commit_holds_a_new_grid_purchase(home, monkeypatch):
    m = Maker(home, monkeypatch)
    m.observe(1)
    m.post("start")
    m.observe(2)
    assert m.post("advance")["fills"]
    s = Session(home, monkeypatch)
    s.start()
    live_gate.check_paper_loss(home, update={"revision": 0, "limits": {"USD": "100"}, "max_age_seconds": 14400})
    s.now = 4 * H + 29999
    change_clock_after_check(monkeypatch, s, 4 * H + 30000)
    checked = advance(s, 3)
    assert checked["blocked"] and not checked["result"]["fills"]
    assert live_gate.freeze_state(home).engaged


@pytest.mark.parametrize("maker", [True, False])
def test_a_regressed_home_generation_cannot_be_learned_as_a_new_release(home, monkeypatch, maker):
    live_gate.engage_kill(home, reason="paused", now=1)
    live_gate.release_kill(home)
    if maker:
        m = Maker(home, monkeypatch)
        m.observe(1)
        m.post("start")
    else:
        s = Session(home, monkeypatch)
        s.start(2)
    # Simulate a partial restoration from an older copy of this isolated test home.
    live_gate._generation_path(home).unlink()
    if maker:
        for i in (2, 3):
            m.observe(i)
            checked = m.post("advance")
            assert not checked["fills"] and Decimal(checked["reserved_cash"]) == 0
    else:
        for i in (2, 3):
            checked = s.tick(i)
            assert checked["blocked"] and not checked["result"]["fills"]


@pytest.mark.parametrize("maker", [True, False])
def test_invalid_activation_time_cannot_approve_a_new_purchase(home, monkeypatch, maker):
    if maker:
        m = Maker(home, monkeypatch)
        m.observe(1)
        m.post("start")
        m.observe(2)
    else:
        s = Session(home, monkeypatch)
        s.start()
    receipt = alter_ledger(home, maker, "committed_ms" if maker else "started_ms", False)
    if maker:
        m.receipt = receipt
        m.post("advance", 409)
        assert m.post("close")["status"] == "closed"
    else:
        s.receipt = receipt
        checked = s.tick(3)
        assert checked["blocked"] and not checked["result"]["fills"]


@pytest.mark.parametrize("maker", [False, True])
def test_expiry_while_hashing_a_history_cannot_publish_a_stale_fill(home, monkeypatch, maker):
    from krellbot.application import forward_maker

    if maker:
        m = Maker(home, monkeypatch)
        m.observe(1)
        first = m.post("start")
        m.observe(2)
        m.now = 59999
    else:
        s = Session(home, monkeypatch)
        first = s.start()
        s.now = 5 * H - 1

    def hash_then_expire(payload):
        result = digest(payload)
        if maker and isinstance(payload, list) and len(payload) == 2:
            m.now = 60000
        if not maker and isinstance(payload, dict) and payload.get("result", {}).get("fills"):
            s.now = 5 * H
        return result

    monkeypatch.setattr(forward_maker if maker else forward, "digest", hash_then_expire)
    if maker:
        m.post("advance", 409)
        assert m.post("read") == first
    else:
        advance(s, 3, 409)
        assert s.post({"action": "read"}) == first
        retry = advance(s, 3)
        assert retry["blocked"] and not retry["result"]["fills"]


def test_a_clock_rollback_before_requesting_closure_cannot_strand_a_maker_exit(home, monkeypatch):
    m = Maker(home, monkeypatch)
    m.observe(1)
    m.post("start")
    m.observe(2)
    purchase = m.post("advance")
    assert Decimal(purchase["inventory"]) == 1
    live_gate.engage_kill(home, reason="reduce", now=30)
    m.now -= 1
    m.post("close", 409)
    assert m.post("read") == purchase
    m.now += 1
    assert m.post("close")["status"] == "closing"
    m.observe(3)
    assert m.post("advance")["status"] == "closed"


def test_a_legacy_maker_already_closing_can_reduce_after_the_clock_recovers(home, monkeypatch):
    m = Maker(home, monkeypatch)
    m.observe(1)
    m.post("start")
    m.observe(2)
    m.post("advance")
    live_gate.engage_kill(home, reason="reduce", now=30)
    assert m.post("close")["status"] == "closing"
    m.receipt = alter_ledger(home, True, "committed_ms", m.now - 1)
    m.observe(3)
    closed = m.post("advance")
    assert closed["status"] == "closed" and closed["fills"][0]["side"] == "sell"
