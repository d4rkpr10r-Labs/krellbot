"""Watched markets persist independently of discovery page, search and paper runs."""

import json

import pytest

from tests.test_markets_read_api import HOST, call, session
from tests.test_ns06_api import _build_app

PATH = "/api/v1/prediction-watchlist"


def write(app, headers, **fields):
    body = json.dumps(fields).encode()
    return call(
        app, PATH, [*headers, ("Content-Type", "application/json"), ("Content-Length", str(len(body)))], "POST", body
    )


def test_cross_provider_restart_remove_and_no_paper_side_effects(tmp_path):
    app = _build_app(tmp_path)
    headers = session(app)
    assert call(app, PATH, [HOST])[0] == 403
    assert call(app, PATH, headers)[2]["items"] == []
    first = {"action": "save", "provider": "kalshi", "market_id": "123", "title": "Rain?"}
    assert write(app, headers[:-1], **first)[0] == 403
    for _ in range(2):
        assert write(app, headers, **first)[0] == 200
    assert write(app, headers, **{**first, "provider": "polymarket"})[0] == 200
    app = _build_app(tmp_path)
    headers = session(app)
    status, _, data = call(app, PATH, headers)
    assert status == 200
    assert [(x["provider"], x["market_id"]) for x in data["items"]] == [("kalshi", "123"), ("polymarket", "123")]
    assert data["coverage"] == {"kalshi": 1, "polymarket": 1}
    assert all(x["saved_at_ms"] > 0 for x in data["items"])
    assert write(app, headers, action="remove", provider="kalshi", market_id="123")[2]["coverage"]["kalshi"] == 0
    assert call(app, PATH, headers)[2]["coverage"]["polymarket"] == 1
    assert not (tmp_path / "predictions" / "runs").exists()


@pytest.mark.parametrize(
    "bad",
    [
        {"provider": "elsewhere"},
        {"market_id": "../orders"},
        {"market_id": "abc"},
        {"title": "hidden\u202e"},
        {"title": " "},
        {"title": "a" * 513},
        {"notes": "private"},
        {"action": "arm"},
        {"provider": []},
        {"market_id": 1},
    ],
)
def test_invalid_item_refused_without_writes(tmp_path, bad):
    app = _build_app(tmp_path)
    headers = session(app)
    item = {"provider": "polymarket", "market_id": "123", "title": "Label", "action": "save"}
    assert write(app, headers, **{**item, **bad})[0] == 400
    assert call(app, PATH, headers)[2]["items"] == []


def test_no_silent_replacement_of_unreadable_watchlist(tmp_path):
    from krellbot.application.watchlist import watch_path

    app = _build_app(tmp_path)
    headers = session(app)
    path = watch_path(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b'{"version":5,"items":[]}')
    assert write(app, headers, action="remove", provider="kalshi", market_id="ABC")[0] == 409
    assert path.read_bytes() == b'{"version":5,"items":[]}'
