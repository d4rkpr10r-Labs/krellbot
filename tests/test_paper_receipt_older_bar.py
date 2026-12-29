"""A stale candle is not evidence that a scheduled purchase followed damage."""

import json

import pytest

from tests.test_recurring_spot_orders import arm, plan, step
from tests.test_repaired_journal_line_counts_each_fill_once import (
    _damage_plan_record,
    _lenient_cli,
    _plan_lines,
    _plan_owns,
    _plan_records,
    _remove,
    _repair,
    _tick_at,
    _wallet_sui,
)


@pytest.mark.usefixtures("fresh_keyring")
@pytest.mark.parametrize("remedy", [_repair, _remove], ids=["repair", "remove"])
@pytest.mark.parametrize("evidence", ["pending", "legacy"])
def test_old_candle_after_damage_does_not_duplicate_a_scheduled_purchase(home, monkeypatch, remedy, evidence):
    _lenient_cli(monkeypatch)
    arm(home, plan())
    assert step(home, monkeypatch, "10", "10")["outcome"] == "filled"
    bought = _wallet_sui(home)
    assert _plan_owns(home) == bought > 0
    bar = _plan_records(home)[-1]["bar_ts"]
    damage = _damage_plan_record(home, -1)
    _tick_at(home, monkeypatch, "10", later=3660)
    assert 0 < _plan_records(home)[-1]["bar_ts"] < bar
    stale = _plan_records(home)[-1]
    assert stale["detail"]["receipt_pending"] is True
    assert stale["detail"]["installment"]["reason"] == "already_processed"
    # Older records have no pending marker. A tick with no installment
    # details must still protect the receipt using the marker alone.
    key = "receipt_pending" if evidence == "legacy" else "installment"
    path, index = _plan_lines(home)[-1]
    lines = path.read_bytes().split(b"\n")
    stale = json.loads(lines[index])
    del stale["detail"][key]
    lines[index] = json.dumps(stale).encode()
    path.write_bytes(b"\n".join(lines))
    assert _plan_records(home)[-1] == stale
    _tick_at(home, monkeypatch, "10", "10", later=120)
    assert not any(r["detail"]["reason"] == "reconciled" for r in _plan_records(home))
    remedy(damage)
    _tick_at(home, monkeypatch, "10", "10", "10")
    assert _plan_owns(home) == bought == _wallet_sui(home)
    reconciled = [r for r in _plan_records(home) if r["detail"]["reason"] == "reconciled"]
    assert len(reconciled) == int(remedy is _remove)
