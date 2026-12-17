"""A disputed clock withholds the score without suppressing later validation."""

from copy import deepcopy
from decimal import ROUND_DOWN, DefaultContext, Subnormal

import pytest

from krellbot.application.cross_market_study import study
from tests.test_cross_market_study import case


def disputed():
    item = case()
    rows = item["recording"]["observations"]
    later = deepcopy(rows[-1])
    later["captured_at_ms"] += 100
    later["market"]["observed_at_ms"] += 100
    rows[-1]["market"]["settled_ts_ms"] = item["decision_ms"]
    rows.append(later)
    return item


@pytest.mark.parametrize("change", [{"result": "no"}, {"rules_primary": "Other terms"}])
def test_disputed_clock_does_not_hide_changed_contract_or_final(tmp_path, change):
    item = disputed()
    item["recording"]["observations"][-1]["market"].update(change)
    with pytest.raises(ValueError):
        study(tmp_path, [item])


def test_clean_later_clock_cannot_restore_disputed_credit(tmp_path):
    row = study(tmp_path, [disputed()])["decisions"][0]
    assert row["target_yes"] is None and row["effect"] == "unknown"
    assert all(step["status"] != "settled" for step in row["executions"]["spot"]["sequence"])


def test_study_receipt_ignores_host_decimal_defaults(tmp_path, monkeypatch):
    item = case()
    expected = study(tmp_path, [item])
    monkeypatch.setattr(DefaultContext, "Emin", 0)
    monkeypatch.setattr(DefaultContext, "rounding", ROUND_DOWN)
    monkeypatch.setitem(DefaultContext.traps, Subnormal, True)
    assert study(tmp_path, [item]) == expected
