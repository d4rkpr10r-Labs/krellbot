"""A torn monthly journal must not swallow the first record after recovery."""

import json

import pytest

from krellbot import journal
from krellbot.domain.spot_fill_models import declaration


def _record(bar):
    return {
        "ts": 1700000000,
        "kind": "tick",
        "venue": "coinbase",
        "pack": "demo",
        "bar_ts": bar,
        "detail": {"mode": "paper", "pair": "ETH-USD", "reason": "exit"},
    }


@pytest.mark.parametrize("tail", [b'{"ts":1', b'{"note":"\xf0\x9f', b'{"bad":}\n', b'{"bad":}\r\n'])
def test_first_tick_after_a_torn_line_keeps_its_receipt_and_the_gap(home, tail):
    path = journal.append(_record(1))
    prefix = path.read_bytes() + tail
    path.write_bytes(prefix)
    second = _record(2)
    second["detail"]["fill_model"] = declaration("bar_close", "1h")
    journal.append(second)
    journal.append(_record(3))

    raw = path.read_bytes()
    assert raw.startswith(prefix)
    lines = raw.split(b"\n")
    assert len(lines) == 5 and not lines[-1]
    assert json.loads(lines[2]) == _record(2)
    skipped = journal.Skipped()
    assert journal.read_records_lenient(home, skipped) == [_record(1), second, _record(3)]
    assert skipped.lines == {path.name: 1}


def test_complete_last_record_without_lf_survives_the_next_append(home):
    path = journal.append(_record(1))
    original = path.read_bytes()
    path.write_bytes(original[:-1])
    journal.append(_record(2))
    assert path.read_bytes().startswith(original)
    assert journal.read_records_lenient(home) == [_record(1), _record(2)]


def test_write_only_fallback_separates_an_unreadable_tail(home, monkeypatch):
    import os

    path = journal.append(_record(1))
    prefix = path.read_bytes() + b'{"unfinished":'
    path.write_bytes(prefix)
    real_open = os.open

    def write_only(name, flags, *args, **kwargs):
        if name == str(path) and flags & os.O_RDWR:
            raise PermissionError
        return real_open(name, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", write_only)
    journal.append(_record(2))
    assert path.read_bytes().startswith(prefix + b"\n")
    assert journal.read_records_lenient(home) == [_record(1), _record(2)]


def test_a_flat_account_cannot_confirm_an_unverifiable_saved_journal():
    from decimal import Decimal

    from krellbot.run.restored_home import Evidence, judge

    flat = Evidence(
        current=Decimal(0),
        venue_base=Decimal(0),
        own_stops=(),
        stop_on_pair=False,
        obligations_readable=True,
        unsettled=(),
        records_settled=True,
        journal_recorded=True,
    )
    verdict = judge(None, flat)
    assert not verdict.agrees
    assert "saved journal" in verdict.message
    assert judge(Decimal(0), flat).agrees


@pytest.mark.parametrize("compare_account", [False, True])
def test_a_torn_restore_does_not_show_current_balances_as_saved_quantities(
    tmp_path_factory, monkeypatch, compare_account
):
    from tests import test_restored_home_holds_live_entries_until_confirmed as restore

    def torn(source):
        with (source / "journal" / "1970-01.jsonl").open("ab") as stream:
            stream.write(b'{"ts":1')

    source = restore._saved_home(
        tmp_path_factory,
        monkeypatch,
        arms=[lambda home: restore._arm(home, venue=restore.KRAKEN)],
        records=[restore._entry_record(venue=restore.KRAKEN)],
        setup=torn,
    )
    home = restore._restore(source, tmp_path_factory, monkeypatch)
    if compare_account:
        restore._live(home, monkeypatch, venue=restore.KRAKEN)
    venue = restore._Exchange(pair=restore.KRAKEN_PAIR, base=restore.OWNED)
    view = restore._compare(home, restore.KRAKEN, venue)
    assert not view["can_confirm"]
    [row] = view["arms"]
    assert row["restored"]["position"] is None
    assert row["restored"]["stop_qty"] is None
    assert venue.sent() == []


def test_first_flat_record_after_damage_does_not_shorten_a_missing_exit_cooldown(tmp_path):
    from tests.test_spot_protections import ENTRY, EXIT, _status, _unverified_until, fixture

    flat = {"owned_qty_after": "0"}
    lines = [(1, ENTRY), '{"ts":1', (3, flat), (4, flat)]
    assert _status(tmp_path / "missing", lines, bar=5) == _unverified_until(7 * fixture.H)
    # A real, fully priced exit after a gap still dates the clean close.
    clean = _status(tmp_path / "priced", [(1, ENTRY), '{"ts":1', (3, EXIT)], bar=4)
    assert clean["locks"] == [{"rule": "cooldown", "resume_ms": 6 * fixture.H}]


@pytest.mark.parametrize("separator", ["\u2028", "\u2029", "\u0085"])
def test_a_valid_note_does_not_delay_the_next_position_check(tmp_path, separator):
    from tests.test_spot_protections import ENTRY, _status, _unverified_until, fixture

    note = json.dumps({"kind": "note", "text": "left" + separator + "right"}, ensure_ascii=False)
    flat = {"owned_qty_after": "0"}
    lines = [(1, ENTRY), note, (3, flat), (4, flat)]
    assert _status(tmp_path, lines, bar=5) == _unverified_until(6 * fixture.H)
