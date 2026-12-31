"""A damaged rehearsal wallet must not end the background driver or invent a balance."""

import asyncio
import json

from krellbot.api.app import _rehearsal_service
from krellbot.application import rehearsal
from tests.test_ns06_api import TEST_PORT, _bootstrap_and_get_csrf, _build_app, _post_json, asgi_call


def test_damaged_wallet_holds_commands_and_driver_until_repaired(tmp_path, monkeypatch):
    app = _build_app(tmp_path, bootstrap_token="wallet-recovery")
    csrf = _bootstrap_and_get_csrf(app, "wallet-recovery")
    headers = [
        ("Origin", f"http://127.0.0.1:{TEST_PORT}"),
        ("X-Krellbot-CSRF", csrf),
        ("Cookie", f"krellbot_session={next(iter(app.state.krellbot.sessions))}"),
    ]

    def pause():
        return _post_json(app, "/api/v1/commands", {"command": "rehearsal.pause", "payload": {}}, headers=headers)

    def status():
        return asgi_call(
            app, method="GET", path="/api/v1/rehearsal/status", headers=[("Host", f"127.0.0.1:{TEST_PORT}"), *headers]
        )

    service = _rehearsal_service(app.state.krellbot)
    assert service.handle("rehearsal.start")["ok"]
    cursor = service.status_dict()["cursor"]
    wallet = service.rehearsal_home / "run" / "paper-kraken.json"
    original = wallet.read_bytes()
    wallet.write_bytes(b'{"balances":')
    state = service.rehearsal_home / "state.json"
    before = state.read_bytes()
    for call in (status, pause):
        code, _, body, _ = call()
        assert code == 503
        assert "rehearsal wallet" in json.loads(body)["detail"]
        assert "balances" not in json.loads(body)
        assert state.read_bytes() == before

    async def exercise():
        attempted = asyncio.Event()
        advanced = asyncio.Event()
        drive = service.drive

        def observe():
            attempted.set()
            if drive():
                advanced.set()
                return True
            return False

        monkeypatch.setattr(service, "drive", observe)
        monkeypatch.setattr(rehearsal, "DRIVER_CADENCE_SECONDS", 0.02)
        async with app.router.lifespan_context(app):
            await asyncio.wait_for(attempted.wait(), 5)
            assert state.read_bytes() == before
            assert wallet.read_bytes() == b'{"balances":'
            wallet.write_bytes(original)
            await asyncio.wait_for(advanced.wait(), 5)

    asyncio.run(exercise())
    assert pause()[0] == 200
    code, _, body, _ = status()
    assert code == 200
    assert json.loads(body)["cursor"] > cursor
