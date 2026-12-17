"""A stream book carries depth but no Coinbase REST sequence."""

import json
from decimal import ROUND_FLOOR, Decimal, localcontext

import pytest

from krellbot.application import live_gate
from krellbot.application.observation_store import ObservationStore
from krellbot.data import spot_books
from krellbot.data.stream_snapshots import StreamBooks
from tests.test_forward_maker import Maker
from tests.test_market_maker import BOOKS, record, run


def observe(maker, index, source, *, repeat=None):
    maker.now = index * 15000
    bid, ask = BOOKS[(repeat or index) - 1]
    if source is None:
        message = {"type": "snapshot", "product_id": "ETH-USD", "asks": [[str(ask), "1"]], "bids": [[str(bid), "1"]]}
    else:
        message = {"sequence": source, "asks": [[str(ask), "1", 1]], "bids": [[str(bid), "1", 1]]}
    blob = json.dumps(message).encode()
    maker.patch.setattr(spot_books, "_fetch", lambda *_: blob)
    stream = StreamBooks(lambda *_: (blob, maker.now), clock_ms=lambda: maker.now, mode="stream")
    sample = stream.read("coinbase", "ETH-USD", lambda: spot_books.observe("coinbase", "ETH-USD"))
    assert sample["source_sequence"] == (None if source is None else str(source))
    assert ObservationStore(maker.home).append(
        "spot-coinbase",
        "ETH-USD",
        sample=sample,
        observed_ms=maker.now,
        next_due_ms=maker.now + 15000,
        expires_ms=None,
        rules_digest=None,
    )


def test_first_rest_book_after_stream_start_can_fill_a_resting_order(home, monkeypatch):
    m = Maker(home, monkeypatch)
    observe(m, 1, None)
    m.post("start")
    observe(m, 2, 100)
    result = m.post("advance")
    assert [fill["side"] for fill in result["fills"]] == ["buy"]
    assert Decimal(result["inventory"]) == 1
    assert run(home, last=2)["fills"][0]["sequence"] == 2


def test_rest_recovery_can_finish_an_existing_close_after_restart_under_freeze(home, monkeypatch):
    m = Maker(home, monkeypatch)
    for i, source in enumerate([100, None, None], 1):
        observe(m, i, source)
        m.post("start" if i == 1 else "advance")
    live_gate.engage_kill(home, reason="halt", now=46)
    closing = m.post("close")
    assert closing["status"] == "closing" and Decimal(closing["inventory"]) == 2
    resumed = Maker(home, monkeypatch)
    resumed.now = m.now
    assert resumed.post("read") == closing
    observe(resumed, 4, 101)
    partial = resumed.post("advance")
    assert partial["status"] == "closing" and Decimal(partial["inventory"]) == 1
    observe(resumed, 5, 102)
    final = resumed.post("advance")
    assert final["status"] == "closed" and Decimal(final["inventory"]) == 0
    for step in (partial, final):
        assert step["frozen"] and [f["side"] for f in step["fills"]] == ["sell"]
        assert not step["orders"]


@pytest.mark.parametrize("source", [99, 100])
def test_replay_refuses_repeated_or_older_native_sequence_across_stream(home, monkeypatch, source):
    m = Maker(home, monkeypatch)
    for i, seq in enumerate([100, None, source], 1):
        observe(m, i, seq)
    with pytest.raises(ValueError, match="missing or repeated depth"):
        run(home, last=3)


@pytest.mark.parametrize("source", [99, 100])
def test_rest_high_water_mark_survives_stream_and_close(home, monkeypatch, source):
    m = Maker(home, monkeypatch)
    observe(m, 1, 100)
    m.post("start")
    observe(m, 2, None)
    m.post("advance")
    before = m.post("close")
    observe(m, 3, source)
    m.post("advance", 409)
    assert m.post("read") == before
    observe(m, 4, 101)
    assert m.post("advance")["status"] == "closed"


def test_repeated_stream_payload_cannot_supply_new_size_after_a_different_book(home, monkeypatch):
    m = Maker(home, monkeypatch)
    observe(m, 1, None)
    m.post("start")
    observe(m, 2, None)
    before = m.post("advance")
    observe(m, 3, None, repeat=1)
    m.post("advance", 409)
    assert m.post("read") == before
    with pytest.raises(ValueError, match="missing or repeated depth"):
        run(home, last=3)


@pytest.mark.parametrize("limit_exponents", [False, True])
def test_replay_receipt_does_not_inherit_caller_decimal_context(home, monkeypatch, limit_exponents):
    record(home, monkeypatch)
    expected = run(home, frozen=[2, 3, 4, 5])
    with localcontext() as context:
        context.rounding = ROUND_FLOOR
        if limit_exponents:
            context.Emax = 2
        assert run(home, frozen=[2, 3, 4, 5]) == expected
        assert context.rounding == ROUND_FLOOR


@pytest.mark.parametrize("invalid", ["0", str(2**64), "1e9"])
def test_invalid_source_never_becomes_an_account_sequence(home, monkeypatch, invalid):
    m = Maker(home, monkeypatch)
    observe(m, 1, 100)
    first = m.post("start")
    observe(m, 2, 101)
    original = ObservationStore.history

    def damaged(*args, **kwargs):
        rows = original(*args, **kwargs)
        rows[-1]["sample"]["source_sequence"] = invalid
        return rows

    with monkeypatch.context() as patch:
        patch.setattr(ObservationStore, "history", damaged)
        m.post("advance", 400)
        assert m.post("read") == first
        with pytest.raises(ValueError):
            run(home, last=2)
    assert m.post("advance")["source_sequence"] == "101"


@pytest.mark.parametrize("invalid", ["0", str(2**64)])
def test_legacy_sequence_damage_allows_only_close_on_fresh_unnumbered_depth(home, monkeypatch, invalid):
    from tests.test_forward_resumption import alter_ledger

    m = Maker(home, monkeypatch)
    observe(m, 1, 100)
    m.post("start")
    observe(m, 2, 101)
    assert Decimal(m.post("advance")["inventory"]) == 1
    # Recreate a receipt from the older digit-only check.
    m.receipt = alter_ledger(home, True, "source_sequence", invalid)
    damaged = m.post("read")
    observe(m, 3, None)
    m.post("advance", 400)
    assert m.post("read") == damaged
    live_gate.engage_kill(home, reason="halt", now=46)
    closing = m.post("close")
    assert closing["status"] == "closing" and not closing["orders"]
    observe(m, 4, 102)
    m.post("advance", 400)
    assert m.post("read") == closing
    observe(m, 5, None)
    result = m.post("advance")
    assert result["frozen"] and result["status"] == "closed"
    assert Decimal(result["inventory"]) == 0
    assert [fill["side"] for fill in result["fills"]] == ["sell"]
