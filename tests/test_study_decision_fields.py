"""A resealed dispute cannot be hidden by unchanged sequence, ledger and decision hashes."""

import json

import pytest

from krellbot.application import study_transfer
from tests.test_cross_market_study import case
from tests.test_study_transfer import reseal


@pytest.mark.parametrize(
    ("field", "changed"),
    [
        ("at_ms", None),
        ("reason", "awaiting_next_book"),
        ("intent", "buy_no"),
        ("limit", "0.0123"),
        ("requested", "71"),
        ("quantity", "4"),
    ],
)
def test_an_unchanged_cash_ledger_cannot_conceal_an_altered_decision_step(tmp_path, field, changed):
    cases = [case()]
    evidence = json.loads(study_transfer.export(tmp_path, cases))
    step = evidence["decisions"][0]["executions"]["spot"]["sequence"][0]
    original = step[field]
    step[field] = changed if field != "at_ms" else original + 1
    disputed = reseal(evidence)
    full = study_transfer.verify(tmp_path / "fresh", disputed, cases)
    pair = study_transfer.rerun(tmp_path / "fresh", disputed, cases, 0)
    for result in (full, pair):
        assert (result["status"], result["alternative"], result["step"]) == ("mismatch", "spot", 0)
    before, after = (pair[key]["executions"]["spot"] for key in ("draft", "local"))
    for digest in ("ledger_sha256", "sequence_sha256", "pack_sha256"):
        assert before[digest] == after[digest]
    assert before["sequence"][0][field] == step[field] != after["sequence"][0][field] == original
