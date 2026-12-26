"""Existing wallet snapshots must remain readable under different Decimal defaults."""

from decimal import ROUND_DOWN, DefaultContext

from tests import test_wallet_research as wallets

setup = wallets.setup


def test_saved_wallet_bytes_survive_changed_decimal_defaults(tmp_path, setup, monkeypatch):
    app, headers, public = setup
    assert wallets.post(app, headers, "track")[0] == 200
    status, _, saved = wallets.post(app, headers, "refresh")
    assert status == 200 and saved["wallets"][0]["trades"]
    path = tmp_path / "markets" / "polymarket-wallets-v1.json"
    original = path.read_bytes()
    monkeypatch.setattr(DefaultContext, "rounding", ROUND_DOWN)
    monkeypatch.setattr(DefaultContext, "Emax", 0)
    monkeypatch.setattr(DefaultContext, "clamp", 1)
    reopened = wallets._build_app(tmp_path)
    status, _, restored = wallets.call(reopened, wallets.BASE, wallets.session(reopened))
    assert status == 200
    assert restored == saved
    assert path.read_bytes() == original
    assert len(public.requests) == 1
