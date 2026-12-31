"""A malformed paper wallet cannot masquerade as a flat account."""

import pytest

from krellbot import journal
from tests import test_public_paper_market_failure_never_stops_other_venues as markets


@pytest.mark.parametrize(
    "damaged",
    [
        pytest.param(b'{"balances":', id="truncated"),
        pytest.param(b"null", id="null"),
        pytest.param(b"[]", id="list"),
        pytest.param(b"[" * 5000 + b"]" * 5000, id="too-deep"),
        pytest.param(b'{"balances":[]}', id="not-a-balance-map"),
        pytest.param(b'{"balances":{"BTC":"bad"}}', id="not-a-number"),
        pytest.param(b'{"balances":{"BTC":"Infinity"}}', id="infinite"),
        pytest.param(b'{"balances":{"USDT":"NaN"}}', id="nan"),
    ],
)
def test_bad_wallet_holds_one_market_then_recovers_its_stop(home, fresh_keyring, monkeypatch, damaged):
    markets._bought(home, monkeypatch, ["hollaex", "kraken"])
    path = home / "run" / "paper-hollaex.json"
    original = path.read_bytes()
    assert markets._wallet(home, "hollaex")["open_orders"]
    path.write_bytes(damaged)

    markets._at(monkeypatch, markets.LATER)
    assert markets._tick() == 1
    assert path.read_bytes() == damaged
    assert markets._sides(home, "kraken") == ["buy", "sell"]
    assert any(
        record.get("venue") == "hollaex"
        and record.get("kind") == "tick"
        and record["detail"].get("reason") == "check_incomplete"
        and record["detail"].get("exception") == "PaperWalletUnreadable"
        for record in journal.read_records_lenient(home)
    )

    path.write_bytes(original)
    assert markets._tick() == 0
    assert markets._sides(home, "hollaex") == ["buy", "sell"]
    assert not markets._wallet(home, "hollaex")["open_orders"]
    assert markets._sides(home, "kraken") == ["buy", "sell"]
