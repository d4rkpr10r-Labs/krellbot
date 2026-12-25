"""The CLI tick's summary skips a journal line it cannot read, so the line never stops or fails the tick.

After the engine tick, ``cli._tick_and_summarize`` prints one line for each
record journaled while the tick ran. It used to count every journal record,
strictly decoded, before and after the tick. So one byte that is not UTF-8
anywhere in the journal stopped the tick before the engine ran (no exit, no
stop repair), and the same read after the engine finished failed the tick.
Now the CLI notes where each journal file ends before the tick and reads only
what is appended past that point, skipping a line it cannot read as the
engine's own reader does. An older record does not show as new when a line
is skipped or repaired, a month file is added, or a file is refused or
replaced meanwhile. ``krellbot journal`` still refuses a file that is not
UTF-8.

Every case runs ``cli._tick_one_venue`` over the candle cache, as
``krellbot tick --venue kraken --offline-candles`` does, with the real engine,
paper wallet and journal, in an isolated home with no network
(``tests/test_entry_size_preview_matches_tick_sizing.py``). The candles are
fixture data. Nothing here is market performance.
"""

from __future__ import annotations

import json
import os

import pytest

from krellbot import cli, journal, run
from krellbot.application.paper import project_capital_commitments
from tests import test_entry_size_preview_matches_tick_sizing as fixture

pytestmark = pytest.mark.usefixtures("fresh_keyring")

HEAD = "kraken SUIUSD size-preview (paper):"
EARLIER = "2023-12.jsonl"  # a month before the one the fixture clock journals in
CURRENT = "2024-01.jsonl"  # the month the fixture clock journals in
LATER = "2026-12.jsonl"  # a month after it, as a clock that once ran ahead leaves behind


def _record(bar_ts: int, **detail: str) -> bytes:
    """A tick record of another run on the same market: printed, its line reads like one of this tick's."""
    body = {
        "ts": 1_701_388_800 + bar_ts,
        "kind": "tick",
        "venue": "kraken",
        "pack": "earlier-run",
        "bar_ts": bar_ts,
        "detail": {"pair": "SUIUSD", "mode": "paper", "reason": "entry", "entry_qty": "5", **detail},
    }
    return json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode() + b"\n"


def _summary(capsys) -> list[str]:
    """The summary lines printed since the last read: one per journal record."""
    return [line for line in capsys.readouterr().out.split("\n") if " (paper): " in line]


def _bought(home, monkeypatch, capsys) -> None:
    """Arm the fixture run, then let the tick buy on bar 1."""
    fixture._sol_like_rules(home, "kraken", "SUIUSD")
    fixture._arm(home, "kraken", "SUIUSD", balance="1000", cap="25")
    fixture._real_tick(home, "kraken", fixture._cache(home, "kraken", "SUIUSD", "10", "11"), monkeypatch)
    [buy] = fixture._wallet(home, "kraken")["recent_fills"]
    assert _summary(capsys) == [f"{HEAD} bought {buy['qty']}, protective stop resting"]


def _exit(home, monkeypatch, *, during=None) -> None:
    """Tick bar 2, which closes under its two-bar mean, so the run's exit is due.

    ``during`` runs once the engine tick has returned and before the CLI reads
    what it journaled. ``fixture._real_tick`` fails unless the tick exits 0.
    """
    if during is not None:
        engine_tick = run.tick

        def tick(**kwargs):
            rc = engine_tick(**kwargs)
            during()
            return rc

        monkeypatch.setattr(run, "tick", tick)
    csv = fixture._cache(home, "kraken", "SUIUSD", "10", "11", "10.8")
    fixture._real_tick(home, "kraken", csv, monkeypatch, now=fixture.NOW_S + 3600)


def _sold(home) -> str:
    """The quantity the exit sold. Fails unless the run bought once and then sold once."""
    buy, sale = fixture._wallet(home, "kraken")["recent_fills"]
    assert (buy["side"], sale["side"]) == ("buy", "sell")
    return sale["qty"]


def _append(home, data: bytes):
    """Append ``data`` to this month's journal file, as another writer would."""

    def append():
        with (home / "journal" / CURRENT).open("ab") as stream:
            stream.write(data)

    return append


def _refuse(monkeypatch, path, method: str, *, refused: bool) -> dict:
    """Make ``path``'s ``method`` (``open`` or ``stat``) fail while the returned switch's ``refused`` is True.

    chmod binds neither root nor Windows, so only this path's call fails.
    """
    switch = {"refused": refused}
    real = getattr(type(path), method)

    def refusing(self, *args, **kwargs):
        if switch["refused"] and self == path:
            raise PermissionError(13, "Permission denied", str(self))
        return real(self, *args, **kwargs)

    monkeypatch.setattr(type(path), method, refusing)
    return switch


@pytest.mark.parametrize(
    "line",
    [
        b'{"ts":1701388800,"kind":"tick","venue":"kraken","detail":{"note":"bad \xff byte"}}\n',
        b'{"ts":1701388800,"kind":"tick","venue":"kraken","detail":{"note":"caf\xe9"}}\n',
        b'{"ts":1701388800,"kind":"tick","venue":"kraken","detail":{"note":"torn \xf0\x9f',
    ],
    ids=["invalid-byte", "latin-1", "torn-character"],
)
def test_a_line_in_an_earlier_month_that_is_not_utf8_never_stops_the_exit(home, monkeypatch, capsys, line):
    _bought(home, monkeypatch, capsys)
    (home / "journal" / EARLIER).write_bytes(line)

    _exit(home, monkeypatch)

    sold = _sold(home)
    assert _summary(capsys) == [f"{HEAD} sold {sold}"]
    # What tells the person: the engine reads the line as a gap, cannot show
    # the run flat and holds its new buys, and the Operations journal and the
    # capital panel say so.
    last = journal.read_records_lenient(home)[-1]
    assert (last["detail"]["exit_qty"], last["detail"]["intent_refused"]) == (sold, "ownership_ambiguous")
    assert journal.browse(home, tail=1)[0]["summary"] == "refused: ownership_ambiguous (SUIUSD)"
    assert project_capital_commitments(home)["arms"][0]["next_buy"] == "ownership_unknown"
    # ``krellbot journal`` still refuses the file the tick read past.
    with pytest.raises(UnicodeDecodeError):
        cli.cmd_journal(["--tail", "5"])


def test_a_line_that_is_not_utf8_in_the_file_the_tick_writes_never_stops_the_tick(home, monkeypatch, capsys):
    _bought(home, monkeypatch, capsys)
    path = home / "journal" / CURRENT
    path.write_bytes(path.read_bytes() + b'{"ts":1704070860,"kind":"tick","note":"\xff"}\n')
    size = path.stat().st_size

    _exit(home, monkeypatch)

    # The engine ran: it journaled bar 2, holding new buys for the gap.
    [record] = [json.loads(line) for line in path.read_bytes()[size:].splitlines()]
    assert record["bar_ts"] == fixture.T0_MS + 2 * fixture.HOUR_MS
    assert record["detail"]["intent_refused"] == "ownership_ambiguous"
    assert _summary(capsys) == [cli._tick_summary_line(record, "paper")]


def _later_month_file(home, monkeypatch):
    """The tick journals into a month that sorts before a later month's file."""
    (home / "journal" / LATER).write_bytes(_record(1) + _record(2))


def _new_month_file(home, monkeypatch):
    """The tick starts a month file: everything journaled before is in an earlier month."""
    os.replace(home / "journal" / CURRENT, home / "journal" / EARLIER)


def _repaired(damaged: bytes, repaired: bytes):
    def setup(home, monkeypatch):
        """A damaged earlier line is repaired in place while the tick runs."""
        path = home / "journal" / EARLIER
        path.write_bytes(_record(1) + damaged)
        return lambda: path.write_bytes(_record(1) + repaired)

    return setup


def _replaced(home, monkeypatch):
    """A copy of this month's file holding one more earlier record replaces it while the tick runs.

    The tick's own record went with the file it replaced.
    """
    path = home / "journal" / CURRENT
    copy = path.read_bytes() + _record(4)

    def replace():
        spare = path.with_name("restored.tmp")
        spare.write_bytes(copy)
        os.replace(spare, path)

    return replace


@pytest.mark.parametrize(
    ("setup", "kept"),
    [
        (_later_month_file, True),
        (_new_month_file, True),
        (_repaired(_record(3, note="?").replace(b'"?"', b'"\xff"'), _record(3, note="\u00ff")), True),
        (_repaired(_record(3)[:-3] + b"\n", _record(3)), True),
        (_replaced, False),
    ],
    ids=["later-month-file", "new-month-file", "invalid-byte-repaired", "torn-line-repaired", "file-replaced"],
)
def test_the_summary_shows_only_what_the_tick_journaled(home, monkeypatch, capsys, setup, kept):
    _bought(home, monkeypatch, capsys)
    during = setup(home, monkeypatch)

    _exit(home, monkeypatch, during=during)

    assert _summary(capsys) == ([f"{HEAD} sold {_sold(home)}"] if kept else [])


@pytest.mark.parametrize("method", ["open", "stat"])
@pytest.mark.parametrize(
    ("before", "after"),
    [(True, False), (False, True), (True, True)],
    ids=["refused-until-the-engine-returns", "refused-once-the-engine-returns", "refused-throughout"],
)
def test_a_journal_file_that_cannot_be_read_never_shows_an_old_record_as_new(
    home, monkeypatch, capsys, method, before, after
):
    _bought(home, monkeypatch, capsys)
    path = home / "journal" / EARLIER
    path.write_bytes(_record(1) + _record(2))
    switch = _refuse(monkeypatch, path, method, refused=before)

    _exit(home, monkeypatch, during=lambda: switch.update(refused=after))

    assert _summary(capsys) == [f"{HEAD} sold {_sold(home)}"]


def test_records_journaled_in_several_files_while_the_tick_runs_print_in_journal_order(home, monkeypatch, capsys):
    _bought(home, monkeypatch, capsys)
    path = home / "journal" / EARLIER

    _exit(home, monkeypatch, during=lambda: path.write_bytes(_record(7)))

    assert _summary(capsys) == [
        "kraken SUIUSD earlier-run (paper): bought 5, protective stop resting",
        f"{HEAD} sold {_sold(home)}",
    ]


def test_records_journaled_while_the_tick_runs_are_framed_on_byte_lf_only(home, monkeypatch, capsys):
    _bought(home, monkeypatch, capsys)
    separators = _record(5, note="line\u2028paragraph\u2029next\u0085line")
    torn = _record(6)[:40]

    _exit(home, monkeypatch, during=_append(home, separators[:-1] + b"\r\n" + torn))

    assert _summary(capsys) == [
        f"{HEAD} sold {_sold(home)}",
        "kraken SUIUSD earlier-run (paper): bought 5, protective stop resting",
    ]


@pytest.mark.parametrize(
    "line",
    [
        b'{"ts":1704074460,"kind":"tick","note":"\xff"}\n',
        b"[1]\n",
        b'{"ts":1704074460,"kind":"tick","venue":"kraken","detail":"text"}\n',
        b"[" * 100_000 + b"]" * 100_000 + b"\n",
        b"\xef\xbb\xbf" + _record(8),
    ],
    ids=["invalid-byte", "not-an-object", "detail-not-an-object", "nested-too-deep", "byte-order-mark"],
)
def test_a_line_written_while_the_tick_runs_that_cannot_be_read_never_fails_it(home, monkeypatch, capsys, line):
    _bought(home, monkeypatch, capsys)

    _exit(home, monkeypatch, during=_append(home, line))

    assert _summary(capsys) == [f"{HEAD} sold {_sold(home)}"]
