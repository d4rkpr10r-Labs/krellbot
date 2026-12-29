"""History and export must not silently treat a lost wallet as first use."""

import pytest

from krellbot.application.paper import project_paper_fills_export, project_portfolio_history
from tests.test_paper_fills_export_schema import _of
from tests.test_portfolio_equity_adds_up import BTC, SOL, Desk


@pytest.mark.usefixtures("fresh_keyring")
@pytest.mark.parametrize("report", ["history", "export"])
@pytest.mark.parametrize("damage", ["missing_target", "loop", "directory"])
def test_unavailable_wallet_has_no_invented_curve_and_export_names_the_gap(home, monkeypatch, damage, report):
    desk = Desk(home, monkeypatch, [BTC, SOL])
    for bar in range(8):
        desk.tick(bar, [BTC, SOL])
    curves = project_portfolio_history(home)["equity_by_quote"]
    assert set(curves) == {"USD", "USDT"}
    export = project_paper_fills_export(home)
    other = [row for row in _of(export, "fill") if row["venue"] != "kraken"]
    assert other
    wallet = home / "run" / "paper-kraken.json"
    saved = wallet.with_name("saved-wallet")
    wallet.rename(saved)
    if damage == "directory":
        wallet.mkdir()
    else:
        wallet.symlink_to(wallet.name if damage == "loop" else "missing")

    if report == "history":
        assert project_portfolio_history(home)["equity_by_quote"] == {"USDT": curves["USDT"]}
    else:
        partial = project_paper_fills_export(home)
        assert _of(partial, "fill") == other
        assert [(row["venue"], row["note"]) for row in _of(partial, "notice")] == [("kraken", "wallet_unreadable")]
    if damage == "directory":
        wallet.rmdir()
    else:
        assert wallet.is_symlink()
        wallet.unlink()
    saved.rename(wallet)
    assert project_portfolio_history(home)["equity_by_quote"] == curves
    assert project_paper_fills_export(home) == export
