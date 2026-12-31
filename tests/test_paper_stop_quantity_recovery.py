"""A paper stop that rounds to zero must remain recoverable."""

import json
from decimal import Decimal

import pytest

from krellbot.venues.paper import PaperWalletUnreadable
from tests.test_paper_pair_cursors import PAIRS, Reader, bar, legacy_state, saved, venue_at


@pytest.mark.parametrize("field,value", [("qty", "0.000001"), ("stop_price", "0.00001")])
def test_unsettleable_stop_preserves_the_wallet_until_repair(tmp_path, field, value):
    pair, other = PAIRS
    legacy_state(tmp_path, last_applied_ts_by_pair={pair: 100, other: 100})
    path = tmp_path / "run/paper-kraken.json"
    original = path.read_bytes()
    state = saved(tmp_path)
    state["open_orders"][0][field] = value
    damaged = json.dumps(state).encode()
    path.write_bytes(damaged)
    reader = Reader({pair: [bar(200, "0.000001")], other: [bar(200)]})
    with pytest.raises(PaperWalletUnreadable):
        venue_at(tmp_path, reader).snapshot()
    assert path.read_bytes() == damaged

    path.write_bytes(original)
    venue_at(tmp_path, reader).snapshot()
    truth = venue_at(tmp_path, reader).snapshot()
    assert [(f.pair, f.qty, f.side) for f in truth.recent_fills] == [(pair, Decimal(5), "sell")]
    assert [o.pair for o in truth.open_orders] == [other]
    assert Decimal(saved(tmp_path)["balances"]["ADA"]) == 0
