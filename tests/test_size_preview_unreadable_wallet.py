"""Size hints must not substitute starting cash for an inaccessible existing wallet."""

import pytest

from tests import test_entry_size_preview_matches_tick_sizing as sizing


@pytest.fixture
def wallet(home):
    sizing._rules(
        home,
        "kraken",
        "SOLUSD",
        min_quantity="0.01",
        min_notional="1",
        quantity_increment="0.001",
        price_increment="0.01",
    )
    sizing._arm(home, "kraken", "SOLUSD", balance="1000", cap="10")
    sizing._cache(home, "kraken", "SOLUSD", "149", "151.77")
    path = home / "run" / "paper-kraken.json"
    assert not path.exists()
    assert sizing._armed_preview(home, "kraken", "SOLUSD")["free_cash"] == "1000"
    return path


def _unavailable(home):
    result = sizing._armed_preview(home, "kraken", "SOLUSD")
    assert result["state"] == "wallet_unreadable"
    assert all(result[key] is None for key in ("free_cash", "budget", "qty", "notional", "would_skip"))


def _recover(home, path):
    raw = b'{"balances":{"USD":"245.60"},"seeded":true}'
    path.write_bytes(raw)
    result = sizing._armed_preview(home, "kraken", "SOLUSD")
    assert result["state"] == "sized"
    assert (result["free_cash"], result["budget"]) == ("245.60", "24.56")
    assert path.read_bytes() == raw


@pytest.mark.parametrize("loop", [True, False])
def test_preview_waits_for_the_linked_wallet_to_return(home, wallet, loop):
    target = wallet.with_name("saved-wallet")
    wallet.symlink_to(target.name)
    if loop:
        target.symlink_to(wallet.name)
    _unavailable(home)
    assert wallet.is_symlink()
    if loop:
        assert target.is_symlink()
        target.unlink()
    else:
        assert not target.exists()
    _recover(home, target)


@pytest.mark.parametrize("value", ["Infinity", "NaN", "-Infinity", "sNaN"])
def test_nonfinite_cash_cannot_produce_a_preview(home, wallet, value):
    raw = ('{"balances":{"USD":"' + value + '"},"seeded":true}').encode()
    wallet.write_bytes(raw)
    _unavailable(home)
    assert wallet.read_bytes() == raw
    _recover(home, wallet)


@pytest.mark.parametrize("raw", [b"[" * 5000 + b"]" * 5000, b"{", b"null"], ids=["nested", "torn", "null"])
def test_invalid_wallet_is_unreadable_until_repaired(home, wallet, raw):
    wallet.write_bytes(raw)
    _unavailable(home)
    assert wallet.read_bytes() == raw
    _recover(home, wallet)


def test_wallet_metadata_failure_does_not_reseed_cash(home, wallet, monkeypatch):
    original = type(wallet).lstat

    def denied(path):
        if path == wallet:
            raise PermissionError
        return original(path)

    with monkeypatch.context() as patch:
        patch.setattr(type(wallet), "lstat", denied)
        _unavailable(home)
    _recover(home, wallet)
