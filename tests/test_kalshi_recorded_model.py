"""Archived Kalshi fee terms stay replayable independent of the current default."""

import json
from pathlib import Path

import pytest

from krellbot.predictions.replay import replay
from tests.test_prediction_record_replay import strategy

CURRENT_CAPTURE = "kalshi-fees-2026-12-13"
NO_WAIVER_READER = "kalshi-fees-2026-11-30"


def read(name):
    path = Path(__file__).parent / "fixtures" / "predictions" / f"kalshi-{name}-fees.json"
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    ("name", "captured", "model", "amount", "cash"),
    [
        ("legacy", None, NO_WAIVER_READER, "0.035", "98.965"),
        ("2026-12-13", CURRENT_CAPTURE, CURRENT_CAPTURE, "0", "99"),
    ],
)
def test_recorded_and_applied_model_survive_default_version_change(monkeypatch, name, captured, model, amount, cash):
    recording = read(name)
    for module in (
        "application.prediction_runs",
        "predictions.fees",
        "predictions.edge",
        "predictions.replay",
        "execution.event_contracts",
    ):
        monkeypatch.setattr(f"krellbot.{module}.FEE_MODEL_VERSION", "kalshi-fees-future", raising=False)
    result = replay(recording, strategy())
    assert result["recorded_fee_model"] == captured
    assert result["fee_model"] == model
    assert result["fee_input"] == ("legacy_no_waiver" if captured is None else "recorded")
    (order,) = result["account"]["orders"]
    assert order["fee_model"] == model
    assert order["fee"] == amount and result["account"]["cash"] == cash


@pytest.mark.parametrize("version", ["unknown", None, [], NO_WAIVER_READER])
def test_unknown_or_unbound_waiver_is_not_a_legacy_input(version):
    data = read("2026-12-13")
    data["observations"][0]["fees"]["model_version"] = version
    with pytest.raises(ValueError, match="fee"):
        replay(data, strategy())


def test_a_mixture_cannot_be_reported_as_one_model():
    data = read("2026-12-13")
    data["observations"][0]["fees"] = read("legacy")["observations"][0]["fees"]
    with pytest.raises(ValueError, match="fee"):
        replay(data, strategy())
