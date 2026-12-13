"""The saved isolated replay binds the contract direction to a validated draft."""

import json

from krellbot.application.strategy import StrategyDraftService
from tests.test_margin_replay import pack, replay, tape
from tests.test_ns06_jobs import _auth_headers, _bootstrap_session, _build_app, _post_json


def test_isolated_margin_uses_an_exact_validated_revision_and_complete_recording(home):
    drafts = StrategyDraftService(home)
    revision = drafts.create(pack())["revision_id"]
    path = f"/api/v1/strategies/drafts/{revision}/margin-replay"
    app = _build_app(home)
    headers = _auth_headers(*_bootstrap_session(app))
    data = tape()
    assert _post_json(app, path, data, headers=headers[1:])[0] == 403
    assert _post_json(app, path, data, headers=headers)[0] == 409
    confirmed = drafts.validate(revision)
    assert confirmed["state"] == "validated" and not confirmed["runnable"]
    status, _, response, _ = _post_json(app, path, data, headers=headers)
    assert status == 200
    body = json.loads(response)
    assert body == {"revision_id": revision, "result": replay(pack(), data)}
    assert body["result"]["side"] == "short" and body["result"]["leverage"] == 4
    assert body["result"]["venue"] == data["venue"] and body["result"]["pair"] == data["pair"]
    assert _post_json(app, path.replace("/margin-", "/grid-"), data, headers=headers)[0] == 400
    assert _post_json(app, path, {**data, "padding": "x" * 1048576}, headers=headers)[0] == 413
    data["rates"].pop()
    assert _post_json(app, path, data, headers=headers)[0] == 400
    drafts.revision_path(revision).write_text(json.dumps({**pack(), "label": "changed"}))
    assert _post_json(app, path, tape(), headers=headers)[0] == 409
