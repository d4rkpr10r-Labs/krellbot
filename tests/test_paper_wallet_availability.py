"""A missing wallet target is not a new paper account."""

import pytest

from krellbot.application import paper
from tests import test_paper_capital_commitments_preview as capital


@pytest.mark.parametrize("damage", ["broken", "loop", "directory"])
def test_wallet_views_distinguish_first_use_from_lost_access_and_recover(home, damage):
    capital._armed(home, "eth-trend", venue="coinbase", pair="ETH-USD", cap=30, balance="1000")
    capital._armed(home, "btc-trend", venue="kraken", pair="XBTUSD", cap=20, balance="1000")
    capital._seed_wallet(home, "kraken", {"USD": "650"})
    path = home / "run" / "paper-coinbase.json"
    fresh, healthy = capital._capital(home)["wallets"]
    assert fresh["state"] == "no_wallet"
    assert not paper.project_paper_pnl_ledger(home, venue="coinbase")["wallet"]["exists"]
    if damage == "directory":
        path.mkdir()
    else:
        path.symlink_to(path.name if damage == "loop" else "missing-wallet")
    lost, other = capital._capital(home)["wallets"]
    assert other == healthy
    assert (lost["state"], lost["free_cash"], lost["shortfall"]) == ("unreadable", None, None)
    ledger = paper.project_paper_pnl_ledger(home, venue="coinbase")
    assert ledger["status"] == "unchecked"
    assert "wallet_unreadable" in ledger["notes"]
    exposure = paper.project_asset_exposure(home, venue="coinbase")
    (account,) = exposure["wallets"]
    assert (account["equity"], account["equity_reason"]) == (None, "wallet_unreadable")
    if damage == "directory":
        path.rmdir()
    else:
        assert path.is_symlink()
        path.unlink()
    capital._seed_wallet(home, "coinbase", {"USD": "250"})
    recovered, other = capital._capital(home)["wallets"]
    assert other == healthy
    assert (recovered["free_cash"], recovered["shortfall"]) == ("250", "50")
    assert "wallet_unreadable" not in paper.project_paper_pnl_ledger(home, venue="coinbase")["notes"]
