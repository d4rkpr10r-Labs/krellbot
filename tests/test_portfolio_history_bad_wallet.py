"""A damaged paper wallet cannot hide the other venue's portfolio history."""

import json

import pytest

from krellbot.application.paper import project_portfolio_history
from tests.test_ns06_api import TEST_PORT, _bootstrap_and_get_csrf, _build_app, asgi_call
from tests.test_portfolio_equity_adds_up import BTC, SOL, Desk


@pytest.mark.usefixtures("fresh_keyring")
@pytest.mark.parametrize(
    "damage", [b"[]", b"null", b"\xff", b"[" * 5000 + b"]" * 5000], ids=["array", "null", "invalid-utf8", "deep"]
)
def test_history_keeps_healthy_equity_and_recovers_without_rewriting(home, monkeypatch, damage):
    desk = Desk(home, monkeypatch, [BTC, SOL])
    for bar in range(8):
        desk.tick(bar, [BTC, SOL])
    before = project_portfolio_history(home)
    assert set(before["equity_by_quote"]) == {"USD", "USDT"}
    healthy = before["equity_by_quote"]["USDT"]
    assert len(healthy) > 1
    wallet = home / "run" / "paper-kraken.json"
    saved = wallet.read_bytes()
    wallet.write_bytes(damage)

    app = _build_app(home)
    _bootstrap_and_get_csrf(app, "boot-test-token")
    session = next(iter(app.state.krellbot.sessions))
    status, _, raw, _ = asgi_call(
        app,
        method="GET",
        path="/api/v1/portfolio/history",
        headers=[
            ("Host", f"127.0.0.1:{TEST_PORT}"),
            ("Origin", f"http://127.0.0.1:{TEST_PORT}"),
            ("Cookie", f"krellbot_session={session}"),
        ],
    )
    assert status == 200, raw
    assert json.loads(raw)["equity_by_quote"] == {"USDT": healthy}
    assert wallet.read_bytes() == damage
    wallet.write_bytes(saved)
    assert project_portfolio_history(home)["equity_by_quote"] == before["equity_by_quote"]
