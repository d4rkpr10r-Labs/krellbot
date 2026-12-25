"""A paper tick that raised its resting stop keeps the observed before and after beside the journal, never in it."""

import json
import re
from decimal import Decimal, InvalidOperation
from itertools import pairwise
from pathlib import Path
from types import SimpleNamespace

import pytest

from krellbot import config, journal
from krellbot.storage import paper_tick_evidence
from tests.test_paper_vs_replay_attribution import (
    HEADER,
    J10_BARS,
    J10_ROWS,
    _arm_eth,
    _eth_engine_run,
    _store_dataset,
    _tick_engine,
)

pytestmark = pytest.mark.usefixtures("fresh_keyring")

DECIMAL = re.compile(r"[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]{1,3})?")


def _ticks(home: Path) -> list[dict]:
    return [record for record in journal.read_records_lenient(home) if record["kind"] == "tick"]


def _evidence_file(home: Path, tick: dict) -> Path:
    return home / "evidence" / "paper-ticks-v1" / (paper_tick_evidence._tick_key(tick) + ".json")


def test_an_engine_tick_records_a_stop_change_only_when_the_wallet_stop_rose(home: Path) -> None:
    _eth_engine_run(home)
    (armed,) = config.load_config(home).armed
    changes = {
        tick["bar_ts"]: paper_tick_evidence.read(home, tick, armed.pack_sha256).get("stop_change")
        for tick in _ticks(home)
    }
    raised = [(J10_BARS.index(stamp), change) for stamp, change in sorted(changes.items()) if change is not None]
    # Long on an entry signal: bars 5 to 9 after the bar-4 buy, and bar 23 after the bar-21 buy.
    assert [index for index, _change in raised] == [5, 6, 7, 8, 9, 23]
    assert raised[4][1] == {"from": "3313.58", "to": "3403.11"}
    for index, change in raised:
        assert Decimal(0) < Decimal(change["from"]) < Decimal(change["to"])
    # Each raise starts from the stop the one before it left resting.
    assert all(later["from"] == earlier["to"] for (_i, earlier), (_j, later) in pairwise(raised[:5]))


def test_a_record_with_a_stop_change_keeps_every_field_a_reader_without_stop_changes_checks(home: Path) -> None:
    """A rollback reads version 1, the body digest, tick, pack and the two original fields, and nothing else."""
    _eth_engine_run(home)
    (armed,) = config.load_config(home).armed
    tick = next(tick for tick in _ticks(home) if tick["bar_ts"] == J10_BARS[9])
    item = json.loads(_evidence_file(home, tick).read_bytes())
    body = item["body"]
    assert item["version"] == 1 and item["sha256"] == paper_tick_evidence._digest(body)
    assert (body["tick"], body["pack"]) == (paper_tick_evidence._tick_key(tick), armed.pack_sha256)
    assert type(body["reconcile_blocked"]) is bool
    assert body["modeled_px"] is None or DECIMAL.fullmatch(body["modeled_px"])
    assert set(body) == {"tick", "pack", "reconcile_blocked", "modeled_px", "stop_change"}


@pytest.mark.parametrize(
    "change",
    [
        {"from": "3403.11", "to": "3403.11"},
        {"from": "3403.11", "to": "3300"},
        {"from": "0", "to": "3300"},
        {"from": "NaN", "to": "3300"},
        {"from": "3300"},
        ["3300", "3403.11"],
    ],
)
def test_a_stop_change_that_is_not_a_rise_is_dropped_and_the_rest_still_reads(home: Path, change: object) -> None:
    _eth_engine_run(home)
    _store_dataset(home, J10_ROWS)
    (armed,) = config.load_config(home).armed
    tick = next(tick for tick in _ticks(home) if tick["bar_ts"] == J10_BARS[4])
    path = _evidence_file(home, tick)
    item = json.loads(path.read_bytes())
    body = {**item["body"], "stop_change": change}
    path.write_text(json.dumps({"version": 1, "body": body, "sha256": paper_tick_evidence._digest(body)}))
    supplement = paper_tick_evidence.read(home, tick, armed.pack_sha256)
    assert "stop_change" not in supplement
    assert supplement["reconcile_blocked"] is False and supplement["modeled_px"] is not None


@pytest.mark.parametrize(
    "stop_price",
    [
        pytest.param("1E-999999999999999999", id="exponent-no-venue-writes"),
        pytest.param("3000." + "1" * 5000, id="more-digits-than-a-record-holds"),
    ],
)
def test_a_damaged_resting_stop_never_stops_the_raise_tick_or_costs_its_other_evidence(
    home: Path, stop_price: str
) -> None:
    """Bars 0 to 5 as the engine ticks them (bought on bar 4), the wallet's stop damaged, then bar 6, a raise bar."""
    _arm_eth(home)
    for index in range(6):
        _tick_engine(home, "coinbase", HEADER, J10_ROWS[: index + 1])
    wallet = home / "run" / "paper-coinbase.json"
    state = json.loads(wallet.read_text(encoding="utf-8"))
    resting = next(order for order in state["open_orders"] if order.get("stop_price") is not None)
    resting["stop_price"] = stop_price
    wallet.write_text(json.dumps(state), encoding="utf-8")
    _tick_engine(home, "coinbase", HEADER, J10_ROWS[:7])
    (armed,) = config.load_config(home).armed
    tick = next(tick for tick in _ticks(home) if tick["bar_ts"] == J10_BARS[6])
    # Journaled, and its record keeps the fields it had before stop changes were kept, with no change.
    assert paper_tick_evidence.read(home, tick, armed.pack_sha256) == {"reconcile_blocked": False, "modeled_px": None}


def _paper_tick() -> dict:
    return {"ts": 1, "kind": "tick", "venue": "coinbase", "pack": "p", "bar_ts": 1, "detail": {"mode": "paper"}}


@pytest.mark.parametrize(
    "change",
    [
        pytest.param({"from": "3000", "to": "1e999"}, id="exponent"),
        pytest.param({"from": "3000", "to": "3000." + "1" * 19}, id="nineteen-places"),
        pytest.param({"from": "3000", "to": "1" * 15}, id="fifteen-integer-digits"),
    ],
)
def test_a_recorded_stop_change_outside_the_price_bound_is_dropped_and_the_rest_still_reads(
    home: Path, change: dict
) -> None:
    tick = _paper_tick()
    body = {
        "tick": paper_tick_evidence._tick_key(tick),
        "pack": "f" * 64,
        "reconcile_blocked": False,
        "modeled_px": "3000.5",
        "stop_change": change,
    }
    path = home / "evidence" / "paper-ticks-v1" / (body["tick"] + ".json")
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"version": 1, "body": body, "sha256": paper_tick_evidence._digest(body)}))
    assert paper_tick_evidence.read(home, tick, "f" * 64) == {"reconcile_blocked": False, "modeled_px": "3000.5"}


def test_a_stop_change_the_reader_would_drop_is_never_written_so_the_record_keeps_its_other_fields(home: Path) -> None:
    """A 5,000-digit level would push the record past the reader's 4 KiB cap and cost every field in it."""
    tick = _paper_tick()
    change = {"from": "3000", "to": "3000." + "1" * 5000}
    paper_tick_evidence.save(home, tick, "f" * 64, blocked=True, reference="3000.5", stop_change=change)
    assert paper_tick_evidence.read(home, tick, "f" * 64) == {"reconcile_blocked": True, "modeled_px": "3000.5"}


def _stop(coid: str, price: str, pair: str = "ETH-USD") -> SimpleNamespace:
    return SimpleNamespace(coid=coid, pair=pair, stop_price=Decimal(price))


def test_the_raise_observation_reads_the_first_stop_back_by_its_order_id() -> None:
    orders = [_stop("other", "10", "BTC-USD"), _stop("first", "3398.67"), _stop("second", "3000")]
    seen: list[str] = []

    def by_coid(coid: str) -> SimpleNamespace:
        seen.append(coid)
        return _stop(coid, "3403.11")

    assert paper_tick_evidence.stop_change(orders, "ETH-USD", by_coid) == {"from": "3398.67", "to": "3403.11"}
    assert seen == ["first"]


def _refuse(_coid: str) -> object:
    raise InvalidOperation("unreadable stop price")


def _exhaust(_coid: str) -> object:
    raise MemoryError


@pytest.mark.parametrize(
    ("orders", "read"),
    [
        ([_stop("first", "3403.11")], lambda coid: _stop(coid, "3403.11")),
        ([_stop("first", "3403.11")], lambda coid: _stop(coid, "3300")),
        ([_stop("first", "3403.11")], lambda coid: None),
        ([_stop("", "3300")], lambda coid: _stop(coid, "3403.11")),
        ([], lambda coid: _stop(coid, "3403.11")),
        ([_stop("first", "3300")], _refuse),
        ([_stop("first", "3300")], _exhaust),
    ],
)
def test_no_rise_or_a_failed_read_records_nothing_and_never_reaches_the_tick(orders: list, read) -> None:
    assert paper_tick_evidence.stop_change(orders, "ETH-USD", read) is None


def test_a_raise_on_a_tiny_price_is_recorded_in_plain_digits() -> None:
    """``str()`` would write ``1E-7``; the record keeps the wallet's own digits, as the comparison prints prices."""
    orders = [_stop("first", "0.0000001")]
    change = paper_tick_evidence.stop_change(orders, "ETH-USD", lambda coid: _stop(coid, "0.00000012"))
    assert change == {"from": "0.0000001", "to": "0.00000012"}


@pytest.mark.parametrize(
    ("before", "after"),
    [
        pytest.param("1E-999999999999999999", "3125.27", id="exponent-before"),
        pytest.param("3000", "1E+999999999999999999", id="exponent-after"),
        pytest.param("3000." + "1" * 5000, "3125.27", id="five-thousand-digits"),
        pytest.param("0.0000000000000000001", "0.0000000000000000002", id="nineteen-places"),
        pytest.param("100000000000000", "200000000000000", id="fifteen-integer-digits"),
        pytest.param("-0", "3125.27", id="signed-zero"),
        pytest.param("sNaN", "3125.27", id="signalling-nan"),
        pytest.param("3000", "NaN", id="nan"),
    ],
)
def test_a_stop_price_outside_the_price_bound_records_nothing_and_never_reaches_the_tick(
    before: str, after: str
) -> None:
    """No venue rule's price step gives these, and writing some of them out in plain digits cannot be done."""
    orders = [_stop("first", before)]
    assert paper_tick_evidence.stop_change(orders, "ETH-USD", lambda coid: _stop(coid, after)) is None


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("99999999999999.999999999999999998", "99999999999999.999999999999999999"),
        ("0.000000000000000001", "0.000000000000000002"),
    ],
)
def test_a_raise_at_the_edge_of_the_price_bound_still_records(before: str, after: str) -> None:
    """Fourteen integer digits and eighteen places, the most a market number the engine reads can carry."""
    orders = [_stop("first", before)]
    change = paper_tick_evidence.stop_change(orders, "ETH-USD", lambda coid: _stop(coid, after))
    assert change == {"from": before, "to": after}
