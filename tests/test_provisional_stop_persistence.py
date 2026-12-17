"""Persist the provisional fill before returning without publishing it twice."""

from decimal import Decimal

from krellbot import paths
from tests.test_paper_stop_observation import HOUR, PAIR, _bar, _cursor, _Observation


def test_provisional_stop_publishes_one_durable_wallet_snapshot(home, monkeypatch):
    feed = _Observation()
    wallet = feed.open_wallet(home)
    wallet.place_entry_with_stop("buy", Decimal(5), Decimal(15), pair=PAIR)
    feed.bars[-1] = _bar(HOUR, close="20", low="14")
    writes = []
    publish = paths.atomic_write

    def record(path, data, *args, **kwargs):
        publish(path, data, *args, **kwargs)
        writes.append((path, data))

    monkeypatch.setattr(paths, "atomic_write", record)
    truth = wallet.snapshot()
    assert len(truth.recent_fills) == 2
    assert truth.recent_fills[-1].side == "sell"
    assert not truth.open_orders
    assert _cursor(home) == 0
    assert len(writes) == 1
    path, data = writes[0]
    assert path.read_bytes() == data
    assert feed.open_wallet(home).snapshot().recent_fills == truth.recent_fills
    assert len(writes) == 1
