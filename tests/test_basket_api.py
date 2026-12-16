"""An isolated basket replay uses the exact saved revision without arming."""

import json

from krellbot.application.strategy import StrategyDraftService
from tests.test_basket import basket, recording, run
from tests.test_ns06_jobs import _auth_headers, _bootstrap_session, _build_app, _post_json


def test_one_shared_basket_replay_is_separate_from_funded_paper_accounts(home):
    drafts = StrategyDraftService(home)
    revision = drafts.create(basket())["revision_id"]
    path = f"/api/v1/strategies/drafts/{revision}/basket-replay"
    app = _build_app(home)
    headers = _auth_headers(*_bootstrap_session(app))
    tape = recording()
    assert _post_json(app, path, tape, headers=headers[1:])[0] == 403
    assert _post_json(app, path, tape, headers=headers)[0] == 409
    confirmed = drafts.validate(revision)
    assert confirmed["state"] == "validated" and not confirmed["runnable"]
    status, _, response, _ = _post_json(app, path, tape, headers=headers)
    assert status == 200
    assert json.loads(response) == {"revision_id": revision, "result": run(basket(), tape)}
    assert not (home / "run" / "paper-kraken.json").exists()
    assert _post_json(app, path.replace("/basket-", "/grid-"), tape, headers=headers)[0] == 400
    tape["series"]["BTCUSD"].pop()
    assert _post_json(app, path, tape, headers=headers)[0] == 400
    drafts.revision_path(revision).write_text(json.dumps({**basket(), "label": "changed"}))
    assert _post_json(app, path, recording(), headers=headers)[0] == 409
