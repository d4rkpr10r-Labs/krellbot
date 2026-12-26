"""A saved midpoint whose capture time or reading digest is damaged gives no scores, like any other damage."""

import json

import pytest

from krellbot.application.forecast_scores import score
from tests.test_forecast_scores import SAVED, SCORES, UNREADABLE, prediction, sealed
from tests.test_forecast_split import holdout
from tests.test_markets_read_api import call, session
from tests.test_ns06_api import _build_app

DAMAGED_FIELDS = {
    "capture time as text": {"captured_at_ms": "1"},
    "capture time as a fraction": {"captured_at_ms": 1.5},
    "capture time as a flag": {"captured_at_ms": True},
    "capture time before 1970": {"captured_at_ms": -1},
    "capture time missing": {"captured_at_ms": None},
    "digest too short": {"frame_sha256": "0" * 63},
    "digest not hexadecimal": {"frame_sha256": "g" * 64},
    "digest in capitals": {"frame_sha256": "A" * 64},
    "digest a number": {"frame_sha256": 0},
    "digest missing": {"frame_sha256": None},
}


def paired(change):
    row = prediction("A", "0.8", "1", "0.5", "0.02", "a")
    row["baseline"] = {**SAVED, "midpoint": "0.5", "spread": "0.02", **change}
    return row


def test_a_well_formed_saved_midpoint_is_scored():
    assert score([paired({})])["paired"] == 1


@pytest.mark.parametrize("change", DAMAGED_FIELDS.values(), ids=DAMAGED_FIELDS)
def test_damaged_capture_time_or_digest_refuses_the_scores(tmp_path, change):
    with pytest.raises(ValueError):
        score([paired(change)])
    app = _build_app(tmp_path)
    host, origin, cookie, _ = session(app)
    holdout(tmp_path, json.dumps(sealed([paired(change)])))
    assert call(app, SCORES, [host, origin, cookie])[0:3:2] == (503, UNREADABLE)
