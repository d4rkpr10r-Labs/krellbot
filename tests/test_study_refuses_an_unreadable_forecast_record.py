"""A frozen BTC study refuses an unreadable forecast record even when no split is sealed."""

import pytest

from krellbot.application import cross_market_study
from krellbot.application.cross_market_study import study
from krellbot.application.experiment_verifier import ExperimentRefused
from krellbot.application.forecast_split import FrozenSplit
from krellbot.application.forecasts import ForecastRegistry
from tests.test_cross_market_study import case
from tests.test_forecast_registry import declared
from tests.test_forecast_split import DAMAGED, damage, locked_registry
from tests.test_prediction_run_recovery import fixture as recovery_fixture

fixture = recovery_fixture


@pytest.mark.parametrize("split", ["never sealed", "revealed"])
def test_an_unreadable_forecast_record_refuses_the_study_when_no_split_is_sealed(tmp_path, fixture, split):
    _, clock, client, _ = fixture
    if split == "revealed":
        _, _, sealed = locked_registry(tmp_path, client, clock)
        FrozenSplit(tmp_path).reveal(sealed["sha256"])
    else:
        ForecastRegistry(tmp_path, clock_ms=clock).declare(declared(market_id="TRAIN", as_of_ms=clock.ms))
    assert study(tmp_path, [case()])["decisions"][0]["effect"] == "helped"
    # The holdout read skips the records while no split is sealed, so only the masked list reads this one.
    damage(tmp_path, DAMAGED["record unreadable"])
    with pytest.raises(ExperimentRefused) as caught:
        study(tmp_path, [case()])
    assert caught.value.code == "forecasts_unavailable"
    assert str(caught.value) == cross_market_study._REGISTRY_MESSAGE
