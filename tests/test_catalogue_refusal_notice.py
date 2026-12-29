"""Give Packs a safe reason without adding fields to a signed catalogue."""

import json

from tests import test_catalogue_serves_verified_cache_when_store_down as cache
from tests.test_ns06_api import TEST_PORT, asgi_call


def test_only_a_refused_update_marks_the_saved_list_response(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    trusted = cache._Signer()
    cache._trust_only(tmp_path, monkeypatch, trusted)
    store = cache._FakeStore(None)
    app, headers = cache._app_with(home, store)
    cache._keep_a_verified_copy(app, headers, store, trusted)
    files = cache._snapshot(cache._kept_files(home))
    for answer, expected in [(cache._tampered(trusted), "rejected"), (TimeoutError(), None)]:
        store.answer = answer
        status, response, body, _ = asgi_call(
            app, method="GET", path=cache.CATALOGUE_PATH, headers=[("Host", f"127.0.0.1:{TEST_PORT}"), *headers]
        )
        assert status == 200
        saved = json.loads(body)
        assert saved["stale"] is True
        assert saved["packs"] == cache.CATALOGUE_V1["packs"]
        assert cache._snapshot(cache._kept_files(home)) == files
        assert dict(response).get("x-krellbot-catalogue-update") == expected
