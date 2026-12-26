"""The paper status response names the paper arm, so the panel can tell re-arms apart.

The JSON body keeps its closed shape. The session-gated response adds the
arm's number in ``X-Krellbot-Paper-Arm`` for a paper arm only, and is never
cached, so a Close receipt is dropped when the same market and pack are armed
again between two reads.
"""

import json

from krellbot.application.paper import PaperService
from krellbot.config import load_config, save_config
from tests.test_ns06_api import TEST_PORT, _build_app, _run_paper_arm
from tests.test_ns10_paper_status import _bootstrap_session_cookie, _get_paper_status

KEY = "x-krellbot-paper-arm"


def _reader(home, token):
    app = _build_app(home, bootstrap_token=token)
    session = _bootstrap_session_cookie(app, token)
    headers = [("Origin", f"http://127.0.0.1:{TEST_PORT}"), ("Cookie", f"krellbot_session={session}")]

    def read():
        status, fields, raw, _ = _get_paper_status(app, headers=headers)
        assert status == 200
        named = {k.lower(): v for k, v in fields}
        return json.loads(raw), named.get(KEY), named.get("cache-control")

    return app, read


def test_close_receipt_arm_changes_without_an_intermediate_status_read(home):
    app, read = _reader(home, "paper-run-receipt")

    assert read()[1] is None
    _run_paper_arm(home)
    first, identity, cache = read()
    assert identity and identity.isdecimal() and cache == "no-store"
    assert read() == (first, identity, cache)
    denied, fields, _, _ = _get_paper_status(app)
    assert denied == 403 and KEY not in {k.lower() for k, _ in fields}
    assert PaperService(home=home).disarm(venue=first["venue"], pair=first["pair"]).ok
    _run_paper_arm(home)
    second, current, _ = read()
    assert first == second
    assert current and current != identity


def test_a_live_arm_is_never_named_in_the_paper_status_response(home):
    _run_paper_arm(home)
    config = load_config(home)
    config.armed[0].mode = "live"
    save_config(home, config)
    assert load_config(home).armed[0].arm_id
    _app, read = _reader(home, "paper-run-receipt-live")

    body, identity, cache = read()

    assert body["mode"] == "live" and identity is None and cache == "no-store"
