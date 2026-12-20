"""Remote setup must not invite a sign-in that can only finish locally."""

import json

from krellbot.ai.oauth import SIGNIN_MESSAGES
from krellbot.api.tailnet import write_remote_scope
from tests.test_tailnet_session_read_only_scope import _serve, _tailnet_session


def test_tailnet_provider_list_explains_why_free_signin_is_unavailable(tmp_path, home, fresh_keyring):
    write_remote_scope(home, "full")
    with _serve(tmp_path, home, tailnet=True) as server:
        status, _, body = _tailnet_session(server).send("GET", "/api/v1/ai/providers")
    assert status == 200
    router = next(row for row in json.loads(body)["providers"] if row["id"] == "openrouter")
    assert router["signin_unavailable"] == SIGNIN_MESSAGES["ai_signin_local_only"]
