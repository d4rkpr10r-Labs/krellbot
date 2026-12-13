"""Local, authenticated replay against a specific validated grid only."""

import json

from krellbot.application.strategy import StrategyDraftService
from tests.test_grid_replay import pack, recording, simulate
from tests.test_ns06_jobs import _auth_headers, _bootstrap_session, _build_app, _post_json


def test_grid_replay_requires_authentication_validation_and_unchanged_bytes(home):
    drafts = StrategyDraftService(home)
    revision = drafts.create(pack())["revision_id"]
    app = _build_app(home)
    headers = _auth_headers(*_bootstrap_session(app))
    path = f"/api/v1/strategies/drafts/{revision}/grid-replay"

    def post(tape, auth=headers):
        status, _, body, _ = _post_json(app, path, tape, headers=auth)
        return status, json.loads(body)

    assert post(recording(), auth=headers[1:])[0] == 403
    assert post(recording(), auth=headers[:1] + headers[2:])[0] == 403
    assert post(recording(), auth=headers[:2])[0] == 403
    assert post(recording())[0] == 409
    assert not drafts.validate(revision)["runnable"]
    status, result = post(recording())
    assert status == 200
    assert result == {"revision_id": revision, "result": simulate(pack(), recording())}
    assert drafts.get(revision)["state"] == "validated"
    assert not (home / "run" / "paper-kraken.json").exists()
    forged = pack()
    forged["execution"]["grid"]["sell_limits"][0] = "15"
    drafts.revision_path(revision).write_text(json.dumps(forged))
    assert post(recording())[0] == 409


def test_invalid_grid_recordings_do_not_echo_input(home):
    drafts = StrategyDraftService(home)
    revision = drafts.create(pack())["revision_id"]
    drafts.validate(revision)
    app = _build_app(home)
    headers = _auth_headers(*_bootstrap_session(app))
    path = f"/api/v1/strategies/drafts/{revision}/grid-replay"
    for item, expected in (({"path": "/private/file.csv"}, 400), ({"note": "x" * 1100000}, 413)):
        status, _, body, _ = _post_json(app, path, item, headers=headers)
        assert status == expected
        assert b"/private" not in body and len(body) < 500
