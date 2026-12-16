"""A readable but incomplete sparse fill archive cannot prove a no-fill bar."""

import json

import pytest

from tests.test_synchronized_modes import J10_BARS, URL, _get, _with_backtest

pytestmark = pytest.mark.usefixtures("fresh_keyring")


@pytest.mark.parametrize("damage", ["remove", "replace_with_empty", "legacy"])
def test_sparse_fill_archive_must_establish_completeness_before_showing_empty(home, damage):
    app, session, job = _with_backtest(home)
    jobs = app.state.krellbot.jobs
    path = jobs._fills_path(job)
    data = json.loads(path.read_text())
    purchase = str(J10_BARS[5])
    assert data["fills"][purchase][0]["side"] == "buy"
    assert data["fills"][str(J10_BARS[11])][0]["is_stop"]
    assert _get(app, URL, session=session)[1]["bars"][10]["backtest"]["fills"] == []

    if damage == "legacy":
        path.with_suffix(".comparison.sha256").unlink()
    else:
        if damage == "remove":
            del data["fills"][purchase]
        else:
            data["fills"][purchase] = []
        path.write_text(json.dumps(data))

    status, body = _get(app, URL, session=session)
    assert status == 200
    bars = body["bars"]
    if damage != "legacy":
        assert bars[5]["backtest"]["fills"] is None
    assert bars[10]["backtest"]["fills"] is None
    assert bars[11]["backtest"]["fills"][0]["is_stop"]
    assert jobs.fills_for(job) == data["fills"]
