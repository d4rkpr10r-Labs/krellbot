"""Replay-only checkpointing must preserve the full ordered ledger semantics."""

from decimal import Decimal

import pytest

from krellbot.domain.event_contract import strategy_owner
from krellbot.execution.event_contracts import _State
from krellbot.predictions.replay import replay
from krellbot.storage.database import OperationalStore
from tests.test_prediction_exact_replay import exact
from tests.test_prediction_record_replay import NOW, observation, recording


@pytest.mark.parametrize(
    ("execution", "decisions", "cash"),
    [
        (
            None,
            "943fc01fa080956c0db5ecdbe92543dbfa799b5e2ec4f1f1041d384ba231cb45",
            "450db443395114e8a54b4665270f8b7d3fba5d81c85044683effce2c5165d016",
        ),
        (
            {"queue_ahead": "9", "latency_ms": 0},
            "6dacc46652852f76351f11fd878cba9e641f93a1775d8f288f8a6f6a2f8ccf58",
            "87cc49c2ebde3c05802ee883874d8620f660158c490430288ac16a0f52f4323d",
        ),
    ],
)
def test_full_ordered_hashes_with_linear_projection_work(monkeypatch, execution, decisions, cash):
    original = _State.apply
    applied = 0
    opened = 0

    def tracked(self, row):
        nonlocal applied
        applied += 1
        original(self, row)

    migrate = OperationalStore._migrate

    def counted(self, conn):
        nonlocal opened
        opened += 1
        migrate(self, conn)

    monkeypatch.setattr(_State, "apply", tracked)
    monkeypatch.setattr(OperationalStore, "_migrate", counted)
    data = recording(*(observation(NOW + 100 * i, finalized=i == 31) for i in range(32)))
    evidence = replay(data, exact(), execution=execution)["evidence"]
    assert evidence["ordered_decisions_sha256"] == decisions
    assert evidence["cash_sha256"] == cash
    assert 1 <= applied <= 32 * 5
    assert opened == 1


def test_failed_transaction_never_advances_committed_checkpoint(tmp_path):
    from krellbot.predictions.private_replay import PrivateReplay

    owner = strategy_owner("case")
    with PrivateReplay(tmp_path, {}).session() as service:
        ledger = service._paper_ledger(service.store, {"provider": "kalshi"})
        ledger.fund(owner, Decimal(5))
        assert ledger.snapshot(owner)["cash"] == "5"
        with pytest.raises(RuntimeError, match="rollback"), service.store.transaction() as db:
            ledger._append(db, owner, cash_change="10")
            assert ledger._read(db).cash[owner] == 15
            raise RuntimeError("rollback")
        assert ledger.snapshot(owner)["cash"] == "5"
        with service.store.transaction() as db:
            ledger._append(db, owner, cash_change="1")
        assert ledger.snapshot(owner)["cash"] == "6"
        with service.store.transaction() as db:
            ledger._read(db).cash[owner] = Decimal(999)
        assert ledger.snapshot(owner)["cash"] == "6"
    with pytest.raises(ValueError), PrivateReplay(tmp_path, {}).session():
        pytest.fail("replay must never reuse an existing workstation store")


def test_single_store_and_provider_per_session(tmp_path):
    from krellbot.predictions.private_replay import PrivateReplay

    with PrivateReplay(tmp_path, {}).session() as service:
        service._paper_ledger(service.store, {"provider": "kalshi"})
        with pytest.raises(ValueError, match="account changed"):
            service._paper_ledger(service.store, {"provider": "polymarket"})
        with pytest.raises(ValueError, match="store changed"):
            service._paper_ledger(OperationalStore(tmp_path / "different.sqlite"), {"provider": "kalshi"})
    assert not (tmp_path / "different.sqlite").exists()
