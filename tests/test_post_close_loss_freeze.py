"""A manual paper close runs the scheduled paper loss check before it answers.

When a typed Close takes the workstation's paper loss to its limit, new
entries freeze now, not at the next tick: the same check, marks, price age,
freeze and generation as the tick (``live_gate.check_paper_loss``). The
close itself always completes and says so, whatever that check finds; a
check that cannot finish says so too. A limit not set adds nothing, and a
live close never runs the paper check. Public paper feeds over fake
transports; ``PAPER_ONLY_RELEASE`` stays True outside the one live test.
"""

import json
import sqlite3
from decimal import Decimal

import pytest

from krellbot import run
from krellbot.application import exposure, global_loss, live_gate
from tests import test_close_position_sells_only_owned_qty as closing
from tests import test_expanded_scheduled as public

workstation = public.workstation
pytestmark = pytest.mark.usefixtures("fresh_keyring")

CLOSED = (
    "Position closed: only this strategy's quantity was sold, after its stop was cancelled. "
    "New buys stay paused until you resume them, or stop the run and arm it again."
)
HELD = " The paper loss check then froze new entries everywhere. Review or release the freeze in Operations."
PENDING = " The paper loss check did not finish. Every new buy still checks the paper loss limits first."


def bought_near_the_limit(home, workstation, monkeypatch, venue):
    """One paper buy, then a loss limit one cent above its loss: the exit fee crosses it."""
    public.wire(monkeypatch, "1h")
    public.prepare(workstation, venue, "1h")
    assert public.cli.cmd_tick(["--venue", venue]) == 0
    pair = public.MARKETS[venue]
    unit = pair.split("-")[1]
    [pool] = exposure.paper_exposure(home)["pools"]
    limit = format(-Decimal(pool["valuation"]["net_after_fees"]) + Decimal("0.01"), "f")
    live_gate.check_paper_loss(home, update={"revision": 0, "limits": {unit: limit}, "max_age_seconds": 300})
    assert not live_gate.freeze_state(home).engaged
    return pair, unit, limit


def close(workstation, venue, pair, confirmation=None):
    status, result = workstation(
        "/api/v1/commands",
        {
            "schema_version": "1",
            "command": "positions.close",
            "correlation_id": "loss-check-close",
            "expected_revision": None,
            "payload": {"venue": venue, "pair": pair, "confirmation": pair if confirmation is None else confirmation},
        },
    )
    assert status == 200, result
    assert result["correlation_id"] == "loss-check-close"
    return result


def one_sale(home, venue):
    """The wallet shows the buy and exactly one sale of what the strategy bought."""
    wallet = json.loads((home / "run" / f"paper-{venue}.json").read_bytes())
    buy, sale = wallet["recent_fills"]
    assert (buy["side"], sale["side"]) == ("buy", "sell")
    assert not wallet["open_orders"]
    assert Decimal(sale["qty"]) == Decimal(buy["managed_qty"])
    return sale


@pytest.mark.parametrize("venue", public.MARKETS)
def test_exit_fee_breaches_the_loss_limit_before_the_next_tick(home, workstation, monkeypatch, venue):
    pair, unit, limit = bought_near_the_limit(home, workstation, monkeypatch, venue)
    generation = live_gate.freeze_state(home).generation

    result = close(workstation, venue, pair)

    assert (result["ok"], result["code"], result["effect"]) == (True, "position_closed", "changed")
    assert result["message"] == CLOSED + HELD
    assert Decimal(result["sold_qty"]) == Decimal(one_sale(home, venue)["qty"])
    usage = global_loss.report(home)["usage"][unit]
    assert usage["state"] == "breach" and Decimal(usage["loss"]) >= Decimal(limit)
    frozen = live_gate.freeze_state(home)
    assert frozen.engaged and frozen.generation == generation + 1
    assert live_gate.kill_state(home).reason == "paper_loss_breach"
    # The scheduled run's own check finds the same freeze and leaves it as it is.
    assert live_gate.check_paper_loss(home) is None
    assert live_gate.freeze_state(home) == frozen


def test_typed_close_expires_old_mark_and_prices_remaining_dust_at_new_closed_bar(home, workstation, monkeypatch):
    from tests import test_hyperliquid_spot_candles as source

    venue, pair = "hollaex", public.MARKETS["hollaex"]
    public.wire(monkeypatch, "1h")
    public.prepare(workstation, venue, "1h")
    assert public.cli.cmd_tick(["--venue", venue]) == 0
    live_gate.check_paper_loss(home, update={"revision": 0, "limits": {"USDT": "100"}, "max_age_seconds": 300})
    later = public.NOW + public.TF_MS["1h"]
    monkeypatch.setattr(public, "NOW", later)
    monkeypatch.setattr(source, "NOW", later)
    public.wire(monkeypatch, "1h")

    result = run.close_position(home=home, venue=venue, pair=pair, confirmation=pair)

    assert result.ok and result.loss_check is None and result.message == CLOSED
    [pool] = exposure.paper_exposure(home)["pools"]
    [dust] = pool["positions"]
    assert Decimal(dust["quantity"]) > 0
    assert dust["valuation"]["source"] == "closed_candle"
    assert dust["valuation"]["observed_ms"] == later
    assert Decimal(dust["valuation"]["price"]) == 92000
    assert global_loss.report(home)["usage"]["USDT"]["state"] == "clear"
    assert not live_gate.freeze_state(home).engaged


def test_a_close_without_a_loss_limit_says_only_what_the_close_did(home, workstation, monkeypatch):
    venue = "hollaex"
    public.wire(monkeypatch, "1h")
    public.prepare(workstation, venue, "1h")
    assert public.cli.cmd_tick(["--venue", venue]) == 0
    before = live_gate.freeze_state(home)

    result = close(workstation, venue, public.MARKETS[venue])

    assert (result["ok"], result["code"], result["message"]) == (True, "position_closed", CLOSED)
    one_sale(home, venue)
    assert live_gate.freeze_state(home) == before and not before.engaged
    assert not (home / "run" / "paper-loss-v1.json").exists()


def test_a_freeze_already_engaged_is_neither_advanced_nor_claimed(home, workstation, monkeypatch):
    venue = "hollaex"
    pair, _unit, _limit = bought_near_the_limit(home, workstation, monkeypatch, venue)
    live_gate.engage_kill(home, reason="operator halt", now=1)
    before = live_gate.freeze_state(home)

    result = close(workstation, venue, pair)

    assert (result["ok"], result["code"], result["message"]) == (True, "position_closed", CLOSED)
    one_sale(home, venue)
    assert live_gate.freeze_state(home) == before and before.engaged
    assert live_gate.kill_state(home).reason == "operator halt"


def _unreadable_limit_file(home, monkeypatch):
    path = home / "run" / "paper-loss-v1.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b'{"limits": ')


def _risk_store_raises(error):
    def inject(home, monkeypatch):
        def read(_home):
            raise error

        monkeypatch.setattr(exposure, "event_allocations", read)

    return inject


def _check_raises(home, monkeypatch):
    def refusal(_home):
        raise RuntimeError("unexpected")

    monkeypatch.setattr(global_loss, "refusal", refusal)


def _mark_raises(home, monkeypatch):
    def record_close(*_args):
        raise RuntimeError("unexpected")

    monkeypatch.setattr(global_loss, "record_close", record_close)


def _freeze_unwritable(home, monkeypatch):
    def engage(*_args, **_kwargs):
        raise PermissionError("read-only home")

    monkeypatch.setattr(live_gate, "_engage_locked", engage)


FAULTS = {
    "limit file unreadable": (_unreadable_limit_file, HELD, "paper_loss_unknown"),
    "risk store busy": (_risk_store_raises(sqlite3.OperationalError("database is locked")), HELD, "paper_loss_unknown"),
    "risk store damaged": (
        _risk_store_raises(sqlite3.DatabaseError("database disk image is malformed")),
        HELD,
        "paper_loss_unknown",
    ),
    "risk store missing": (
        _risk_store_raises(sqlite3.OperationalError("unable to open database file")),
        HELD,
        "paper_loss_unknown",
    ),
    "loss check raises": (_check_raises, PENDING, None),
    "mark write raises": (_mark_raises, PENDING, None),
    "freeze cannot be saved": (_freeze_unwritable, PENDING, None),
}


@pytest.mark.parametrize("fault", FAULTS)
def test_a_loss_check_that_fails_never_fails_or_repeats_the_close(home, workstation, monkeypatch, fault):
    venue = "hollaex"
    pair, _unit, _limit = bought_near_the_limit(home, workstation, monkeypatch, venue)
    generation = live_gate.freeze_state(home).generation
    inject, sentence, reason = FAULTS[fault]
    with monkeypatch.context() as patch:
        inject(home, patch)

        result = close(workstation, venue, pair)

        frozen = live_gate.freeze_state(home).engaged
        again = close(workstation, venue, pair)
        # While the fault stands, a buy's own admission still checks first and is refused.
        try:
            with live_gate.entry_decision(home, generation) as admitted:
                pass
        except RuntimeError:
            admitted = False  # the same unexpected error stops the buy too

    assert (result["ok"], result["code"], result["effect"]) == (True, "position_closed", "changed")
    assert result["message"] == CLOSED + sentence
    assert Decimal(result["sold_qty"]) == Decimal(one_sale(home, venue)["qty"])
    assert frozen is (reason is not None)
    if reason is not None:
        assert live_gate.kill_state(home).reason == reason
    # A second close sells nothing, and no buy is admitted.
    assert (again["ok"], again["code"], again["effect"]) == (False, "nothing_to_close", "refused")
    one_sale(home, venue)
    assert admitted is False
    with live_gate.entry_decision(home, generation) as allowed:
        assert not allowed
    assert live_gate.freeze_state(home).engaged


def test_a_refused_close_runs_no_loss_check(home, workstation, monkeypatch):
    venue = "hollaex"
    pair = public.MARKETS[venue]
    public.wire(monkeypatch, "1h")
    public.prepare(workstation, venue, "1h")  # armed, nothing bought yet
    checks = []
    monkeypatch.setattr(live_gate, "check_paper_loss", lambda *args, **kwargs: checks.append(args))

    mistyped = close(workstation, venue, pair, confirmation="ETH-USDT")
    nothing = close(workstation, venue, pair)

    assert (mistyped["ok"], mistyped["code"], mistyped["effect"]) == (False, "confirmation_mismatch", "refused")
    assert mistyped["message"] == "The typed pair does not match this run's pair."
    assert (nothing["ok"], nothing["code"], nothing["effect"]) == (False, "nothing_to_close", "refused")
    assert nothing["message"] == "This strategy owns nothing on this pair. Nothing was sent."
    assert checks == []


@pytest.mark.usefixtures("live_capable_release")
def test_a_live_close_never_runs_the_paper_loss_check(home, monkeypatch):
    venue = closing._two_live_arms(home, monkeypatch)
    # Any paper check would fail closed on this file and freeze entries.
    _unreadable_limit_file(home, monkeypatch)
    calls = []
    monkeypatch.setattr(live_gate, "check_paper_loss", lambda *args, **kwargs: calls.append("check"))
    monkeypatch.setattr(global_loss, "record_close", lambda *args: calls.append("mark"))

    result = closing._mem_close(home, venue)

    assert (result.code, result.ok, result.effect, result.mode) == ("close_pending", True, "changed", "live")
    assert result.loss_check is None and calls == []
    assert result.message == run._CLOSE_MESSAGES["close_pending"]
    assert not live_gate.freeze_state(home).engaged
