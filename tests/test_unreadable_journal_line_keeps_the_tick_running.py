"""A gap erases earlier ownership evidence, never later readable fills."""

import json
from decimal import Decimal

import pytest

from krellbot import journal, run
from krellbot.application.paper import project_capital_commitments
from krellbot.run.reconcile import OwnershipIdentity, project_ownership
from tests.test_ns14_reservations import _candle
from tests.test_strategy_ownership_is_scoped_to_venue import (
    ENTRY_BARS,
    EXIT_BARS,
    PAIR,
    _arm,
    _BtcUsdtVenue,
    _exits,
    _tick,
)

ARM = OwnershipIdentity("shared-pack", "binance", PAIR, "paper")


def _line(bar=42, **fields):
    detail = {"mode": ARM.mode, "pair": PAIR, **fields}
    record = {"kind": "tick", "pack": ARM.pack_id, "venue": ARM.venue, "bar_ts": bar, "detail": detail}
    return json.dumps(record, ensure_ascii=False).encode() + b"\n"


def _seen(home, bar):
    return run._already_journaled(home, ARM.pack_id, bar, venue=ARM.venue, pair=PAIR)


@pytest.mark.parametrize("gap", [b"\xff\n", b"\xf0\x9f\n", None], ids=["bad-byte", "torn", "unreadable-file"])
def test_gap_resets_every_identity_in_file_order(home, gap, monkeypatch):
    directory = home / "journal"
    directory.mkdir()
    (directory / "01.jsonl").write_bytes(_line(1, entry_qty="7") + _line(2, stop_qty="1"))
    middle = directory / "02.jsonl"
    if gap is None:
        # A file that exists but cannot be opened. chmod binds neither root
        # nor Windows, so only this path's open is refused.
        middle.write_bytes(_line(5, exit_qty="9"))
        real_open = type(middle).open

        def refused(self, *args, **kwargs):
            if self == middle:
                raise PermissionError(13, "Permission denied", str(self))
            return real_open(self, *args, **kwargs)

        monkeypatch.setattr(type(middle), "open", refused)
    else:
        middle.write_bytes(gap)
    (directory / "03.jsonl").write_bytes(_line(3, entry_qty="4") + _line(4, exit_qty="1", note="a\u2028b"))
    ownership = project_ownership(home, ARM)
    assert (ownership.attributable_qty, ownership.ambiguous_records, ownership.position_stop_qty) == (3, 1, 0)
    other = OwnershipIdentity("other", "kraken", "XBTUSD", "live")
    assert project_ownership(home, other).ambiguous_records == 1
    assert _seen(home, 1) and _seen(home, 4)
    assert [r["bar_ts"] for r in journal.read_records_lenient(home)] == [1, 2, 3, 4]


def test_only_lf_delimits_records_and_bad_bars_do_not_mask_later_matches(home):
    directory = home / "journal"
    directory.mkdir()
    bad = b"null\n[]\n{" + b"\n" + b"[" * 5000 + b"]" * 5000 + b"\n" + b"9" * 5000 + b"\n"
    bad += b"".join(_line(v) for v in [None, {}, [], "oops", 42.5, float("inf"), True])
    joined = _line(42, entry_qty="13").rstrip() + b"\r" + _line(42)
    (directory / "01.jsonl").write_bytes(bad + joined + _line(43, note="a\u2028b"))
    assert not _seen(home, 42) and not _seen(home, 1)
    assert _seen(home, 43)
    assert project_ownership(home, ARM).attributable_qty == 0
    assert not any(r.get("bar_ts") == 42 for r in journal.read_records_lenient(home))


def _armed(home):
    _arm(home, pack_id=ARM.pack_id, venue=ARM.venue, cash=Decimal(1000))
    return _BtcUsdtVenue(venue=ARM.venue, pair=PAIR, initial_balances={"USDT": Decimal(1000)})


def test_corruption_holds_buys_and_capital_is_unknown(home):
    fake = _armed(home)
    directory = home / "journal"
    directory.mkdir(exist_ok=True)
    (directory / "01.jsonl").write_bytes(b"\xff\n\xfe\n")
    _tick(home, ARM.venue, fake, ENTRY_BARS, clock=1_000_000)
    assert not [c for c in fake.calls if c.method == "entry"]
    assert project_ownership(home, ARM).ambiguous_records == 2
    ticks = [r for r in journal.read_records_lenient(home) if r.get("kind") == "tick"]
    assert ticks[-1]["detail"]["intent_refused"] == "ownership_ambiguous"
    assert project_capital_commitments(home)["arms"][0]["next_buy"] == "ownership_unknown"


@pytest.mark.parametrize("after", [True, False])
@pytest.mark.parametrize("exit_signal", [True, False])
def test_only_positions_established_after_the_gap_can_exit_or_repair(home, after, exit_signal):
    fake = _armed(home)
    _tick(home, ARM.venue, fake, ENTRY_BARS, clock=1_000_000)
    owned = fake._balances["BTC"]
    assert owned > 0
    path = next(p for p in (home / "journal").glob("*.jsonl") if b'"entry_qty"' in p.read_bytes())
    data = path.read_bytes()
    path.write_bytes(b"\xff\n" + data if after else data + b"\xff\n")
    fake.calls.clear()
    if not exit_signal:
        fake._orders.clear()
    resting = list(fake._orders)
    _tick(
        home, ARM.venue, fake, EXIT_BARS if exit_signal else [*ENTRY_BARS, _candle(10_800_000, "12")], clock=1_003_600
    )
    assert _exits(fake) == ([owned] if after and exit_signal else [])
    assert [c.qty for c in fake.calls if c.method == "stop"] == ([owned] if after and not exit_signal else [])
    if not after:
        assert fake._orders == resting


def test_one_gap_inside_a_month_preserves_both_neighbors_and_later_stop_debit(home):
    directory = home / "journal"
    directory.mkdir()
    path = directory / "2026-12.jsonl"
    data = (
        _line(1, entry_qty="10") + b'{"kind":"tick","note":"\xff"}\n' + _line(2, entry_qty="4") + _line(3, stop_qty="1")
    )
    path.write_bytes(data)
    ownership = project_ownership(home, ARM)
    assert (ownership.attributable_qty, ownership.ambiguous_records, ownership.position_stop_qty) == (3, 1, 1)
    assert _seen(home, 1) and _seen(home, 3)
    assert [r["bar_ts"] for r in journal.read_records_lenient(home)] == [1, 2, 3]
    assert path.read_bytes() == data


def test_decodable_parser_rejections_are_not_missing_bytes(home):
    directory = home / "journal"
    directory.mkdir()
    path = directory / "2026-12.jsonl"
    path.write_bytes(
        _line("10", entry_qty="2") + b"[\nnull\n" + b"[" * 5000 + b"]" * 5000 + b"\n" + _line(11, exit_qty="1")
    )
    ownership = project_ownership(home, ARM)
    assert not ownership.ambiguous
    assert ownership.attributable_qty == 1
    assert _seen(home, 10) and _seen(home, 11)


@pytest.mark.parametrize("damage", [b"\xff\n", _line(None), _line("bad")])
def test_revision_evidence_must_be_readable_even_after_a_matching_bar(home, damage):
    directory = home / "journal"
    directory.mkdir()
    (directory / "01.jsonl").write_bytes(_line(42) + damage)
    assert _seen(home, 42)
    with pytest.raises(ValueError):
        run._already_journaled(home, ARM.pack_id, 42, venue=ARM.venue, pair=PAIR, require_readable=True)


def test_repaired_journal_allows_a_new_signal_to_buy(home):
    fake = _armed(home)
    directory = home / "journal"
    directory.mkdir(exist_ok=True)
    path = directory / "01.jsonl"
    path.write_bytes(b'{"kind":"supervision","note":"\xff"}\n')

    _tick(home, ARM.venue, fake, ENTRY_BARS, clock=1_000_000)
    assert project_ownership(home, ARM).ambiguous
    assert not [call for call in fake.calls if call.method == "entry"]

    path.write_bytes(b'{"kind":"supervision","note":"repaired"}\n')
    later_bars = [*ENTRY_BARS, _candle(10_800_000, "9"), _candle(14_400_000, "12")]
    _tick(home, ARM.venue, fake, later_bars, clock=1_007_200)

    [entry] = [call for call in fake.calls if call.method == "entry"]
    assert entry.qty > 0
    assert project_ownership(home, ARM).attributable_qty == entry.qty
    assert not project_ownership(home, ARM).ambiguous
