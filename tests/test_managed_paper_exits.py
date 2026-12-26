"""Stopping a run preserves an exit-only manager across independent scheduler calls."""

import json
from decimal import Decimal

import pytest

from krellbot import config
from krellbot.application.paper import PaperService, project_left_in_place
from tests import test_paper_stopped_run_leftovers as eth

pytestmark = pytest.mark.usefixtures("fresh_keyring")


def held(home):
    eth._seed_rules(home, "coinbase", "ETH-USD", "ETH", "USD")
    path = home / "breakout.json"
    path.write_text(json.dumps(eth.ETH_BREAKOUT), encoding="utf-8")
    service = PaperService(home=home)
    assert service.arm(path, venue="coinbase", mode="paper", paper_balance=Decimal(1000)).ok
    header, *rows = eth.J10_ETH_CANDLES.read_text(encoding="utf-8").strip().splitlines()
    for bars in range(1, 19):
        wallet = eth._engine_tick(home, header, rows[:bars])
    assert wallet["balances"]["ETH"] == "0.16856"
    return path, service, header, rows, wallet


def test_unarmed_position_still_exits_and_cannot_reenter_after_restart(home):
    path, service, header, rows, wallet = held(home)
    assert service.disarm(venue="coinbase", pair="ETH-USD").ok
    assert not config.load_config(home).armed
    assert project_left_in_place(home)[0]["left_in_place"]["qty"] == "0.16856"
    before = len(wallet["recent_fills"])
    from krellbot.application import live_gate

    live_gate.engage_kill(home, reason="freeze", now=1)
    path.unlink()
    for n in range(19, 21):
        result = eth._engine_tick(home, header, rows[:n])
    assert Decimal(result["balances"].get("ETH", "0")) == 0
    assert len(result["recent_fills"]) == before + 1
    assert result["recent_fills"][-1]["side"] == "sell"
    assert not result["open_orders"]
    assert not config.tick_records(home)
    assert not project_left_in_place(home)


def test_exit_owner_cannot_be_replaced_by_an_unrelated_strategy(home):
    path, service, *_ = held(home)
    assert service.disarm(venue="coinbase", pair="ETH-USD").ok
    (manager,) = config.tick_records(home)
    assert manager.entries_paused and manager.mode == "paper"
    other = home / "other.json"
    other.write_text(json.dumps({**eth.ETH_BREAKOUT, "id": "unrelated"}), encoding="utf-8")
    assert not service.arm(other, venue="coinbase", mode="paper", paper_balance=Decimal(1000)).ok
    assert service.arm(path, venue="coinbase", mode="paper", paper_balance=Decimal(1000)).ok
    (renewed,) = config.tick_records(home)
    assert not renewed.entries_paused
    assert renewed.pack_id == manager.pack_id


def test_loss_limit_rollback_preserves_the_original_manager(home, monkeypatch):
    from krellbot.application import paper

    path, service, *_ = held(home)
    assert service.disarm(venue="coinbase", pair="ETH-USD").ok
    (original,) = config.tick_records(home)
    monkeypatch.setattr(paper, "_apply_loss_limit_to_new_arm", lambda *args, **kwargs: False)
    result = service.arm(
        path, venue="coinbase", mode="paper", paper_balance=Decimal(1000), daily_loss_limit_pct=Decimal(2)
    )
    assert result.code == paper.CODE_LOSS_LIMIT_NOT_APPLIED
    assert not config.load_config(home).armed
    assert config.tick_records(home) == [original]


@pytest.mark.parametrize(
    "bad_pack", [{"id": "j10-eth-breakout"}, {**eth.ETH_BREAKOUT, "markets": [{"venue": "kraken", "pair": "ETHUSD"}]}]
)
def test_unnumbered_position_refuses_to_detach_without_valid_exit_rules(home, bad_pack):
    path, service, *_ = held(home)
    raw = json.loads(config.config_path(home).read_text(encoding="utf-8"))
    raw["armed"][0].pop("arm_id")
    raw["armed"][0]["pack_sha256"] = "0" * 64
    config.config_path(home).write_text(json.dumps(raw), encoding="utf-8")
    path.write_text(json.dumps(bad_pack), encoding="utf-8")
    assert not service.disarm(venue="coinbase", pair="ETH-USD").ok
    assert config.load_config(home).armed


def test_same_strategy_can_rearm_during_a_tick_without_losing_its_manager(home):
    from krellbot.run.lock import TickLock

    path, service, *_ = held(home)
    with TickLock(home, "coinbase") as acquired:
        assert acquired
        assert service.disarm(venue="coinbase", pair="ETH-USD").ok
        (old,) = config.tick_records(home)
        assert old.entries_paused
        assert service.arm(path, venue="coinbase", mode="paper", paper_balance=Decimal(1000)).ok
        (current,) = config.tick_records(home)
        assert current.arm_id != old.arm_id
        assert not current.entries_paused and current.owned_qty == 0


def test_separate_in_memory_paper_engines_keep_their_own_exits(home):
    from krellbot.run import disarm_pack
    from tests import test_entitlement_disclosure_matches_gate as sim

    first, second = sim._Venue(), sim._Venue()
    old = sim._write_pack(home, "own", "one")
    sim._arm(home, old)
    assert sim._tick(home, first, sim.ENTRY_BARS) == 0
    assert first.held() > 0
    assert disarm_pack(home=home, venue="kraken", pair=sim.PAIR) == 0
    old.unlink()
    sim._arm(home, sim._write_pack(home, "own", "two"))
    assert sim._tick(home, second, sim.ENTRY_BARS) == 0
    assert second.held() > 0
    assert sim._tick(home, first, sim.EXIT_BARS) == 0
    assert first.held() == 0
    assert first.calls.count("exit") == 1
    assert second.held() > 0
    assert config.load_config(home).armed[0].pack_id == "two"


def test_in_memory_exit_survives_an_independent_wallet_appearing(home):
    from krellbot.run import disarm_pack
    from tests import test_entitlement_disclosure_matches_gate as sim

    engine = sim._Venue()
    sim._arm(home, sim._write_pack(home, "own", "separate"))
    assert sim._tick(home, engine, sim.ENTRY_BARS) == 0
    assert engine.held() > 0
    assert disarm_pack(home=home, venue="kraken", pair=sim.PAIR) == 0
    wallet = home / "run" / "paper-kraken.json"
    wallet.write_bytes(b"{}")
    assert sim._tick(home, engine, sim.EXIT_BARS) == 0
    assert engine.held() == 0
    assert wallet.read_bytes() == b"{}"
