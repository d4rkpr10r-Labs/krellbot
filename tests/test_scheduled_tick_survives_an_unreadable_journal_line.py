"""One journal line the scheduled tick cannot read never stops it.

Two readers outside the engine stood between the scheduled ``krellbot tick``
and a damaged journal line. ``supervise.last_tick_ts`` dates each venue's last
tick to measure the wake gap before that venue ticks (the heartbeat's stale
alert reads it too), and ``cli._tick_and_summarize`` prints one line for each
record the tick journaled. Both decoded whole journal files strictly, so one
byte that is not UTF-8 anywhere in the journal stopped every venue's tick
before the engine ran (no exit, no stop repair), dropped the alert delivery
after it and silenced the heartbeat. Both now read a line as the engine's own
reader does: records are framed on byte LF only, and a line that is not UTF-8,
not JSON, too deeply nested or not an object is skipped. The wake gap is
measured from the newest tick record that can be read.

The summary notes where each journal file ends before the tick and reads
only what is appended past that point. An older record does not show as new
when a line is skipped or repaired, a month file is added, or a file is
refused or replaced meanwhile. ``krellbot journal`` still refuses a file that
is not UTF-8.

The scheduled cases run ``cli.cmd_tick`` with no venue over a fake fetch and
transport, as the OS scheduler does
(``tests/test_public_paper_market_failure_never_stops_other_venues.py``), and
the heartbeat case runs ``krellbot service heartbeat`` as its unit does
(``tests/test_heartbeat_check_reports_missed_ticks.py``). The summary cases run
``cli._tick_one_venue`` over the candle cache, as
``krellbot tick --venue kraken --offline-candles`` does
(``tests/test_entry_size_preview_matches_tick_sizing.py``). The wake gap cases
call ``supervise.last_tick_ts`` on journals written byte by byte. Every case
runs in an isolated home with no network, a fake keyring and a fake notifier;
the tick cases use the real engine, paper wallets and journal. The candles are
fixture data. Nothing here is market performance.
"""

from __future__ import annotations

import json
import os

import pytest

from krellbot import cli, journal, run
from krellbot import notifications as kb_notifications
from krellbot.application.paper import project_capital_commitments
from krellbot.service import supervise
from tests import test_entry_size_preview_matches_tick_sizing as fixture
from tests import test_heartbeat_check_reports_missed_ticks as heartbeat
from tests import test_public_paper_market_failure_never_stops_other_venues as markets
from tests.test_scheduled_tick_delivers_alerts import LIVE_REFUSED_TITLE, _append_refusal

pytestmark = pytest.mark.usefixtures("fresh_keyring")

HEAD = "kraken SUIUSD size-preview (paper):"
EARLIER = "2023-12.jsonl"  # a month before the one the fixture clock journals in
CURRENT = "2024-01.jsonl"  # the month the fixture clock journals in
LATER = "2026-12.jsonl"  # a month after it, as a clock that once ran ahead leaves behind


def _damaged_tick(kind: str, venue: str, ts: int) -> bytes:
    """A tick line for ``venue`` dated ``ts`` that the scheduled tick cannot read, of one ``kind``."""
    line = b'{"ts":%d,"kind":"tick","venue":"%s","pack":"x","bar_ts":0,"detail":DETAIL}' % (ts, venue.encode())
    damaged = {
        "not-utf8": line.replace(b"DETAIL", b'{"note":"\xff"}'),
        "not-json": line.replace(b"DETAIL}", b"{"),
        "too-deep": line.replace(b"DETAIL", b"[" * 100_000 + b"]" * 100_000),
        "not-an-object": b"[" + line.replace(b"DETAIL", b"{}") + b"]",
    }
    return damaged[kind] + b"\n"


def _damage(home, venues, kind: str = "not-utf8", *, at: int = markets.LATER) -> None:
    """An earlier month holds, for each venue, a tick line of ``kind`` dated a minute before the tick at ``at``.

    Read as a tick, its time would hide the wake gap.
    """
    data = b"".join(_damaged_tick(kind, venue, at - 60) for venue in venues)
    (home / "journal" / "2020-01.jsonl").write_bytes(data)


def _wake_gaps(home, venue) -> list[dict]:
    return [
        record["detail"]
        for record in journal.read_records_lenient(home)
        if record.get("kind") == "supervision" and record.get("venue") == venue
    ]


def _wake_gap(now: int) -> dict:
    """The gap from the buys at T1, the newest tick record that can be read, to a tick at ``now``."""
    return {"event": "wake_gap", "gap_s": now - markets.T1, "last_tick_ts": markets.T1}


@pytest.mark.parametrize("kind", ["not-utf8", "not-json", "too-deep", "not-an-object"])
def test_the_scheduled_tick_ticks_every_venue_past_a_journal_line_it_cannot_read(home, monkeypatch, kind):
    markets._bought(home, monkeypatch, ["hollaex", "kraken"])
    _damage(home, ["hollaex", "kraken"], kind)
    markets._at(monkeypatch, markets.LATER)

    assert markets._tick() == 0

    for venue in ("hollaex", "kraken"):
        assert markets._sides(home, venue) == ["buy", "sell"]
        # The gap runs from the newest tick record that can be read, not from the damaged line's time.
        assert _wake_gaps(home, venue) == [_wake_gap(markets.LATER)]


def _steady(venue, index):
    """After the buys on bar 1, no bar reaches a stop or gives an exit signal."""
    return markets._history(venue, index) if venue == "kraken" else markets._fading(venue, index)


def test_the_scheduled_tick_repairs_every_venues_stop_past_a_journal_line_that_is_not_utf8(home, monkeypatch):
    markets._bought(home, monkeypatch, ["hollaex", "kraken"])
    gone = {}
    for venue in ("hollaex", "kraken"):
        path = home / "run" / f"paper-{venue}.json"
        wallet = json.loads(path.read_bytes())
        [gone[venue]] = wallet["open_orders"]
        wallet["open_orders"] = []  # the protective stop is gone
        path.write_text(json.dumps(wallet), encoding="utf-8")
    later = markets.T1 + 3 * 3600
    _damage(home, ["hollaex", "kraken"], at=later)
    markets._at(monkeypatch, later)

    assert markets._tick(history=_steady) == 0

    for venue in ("hollaex", "kraken"):
        # This tick rested a new stop for all the run owns, as the one that is gone did, and sold nothing.
        [stop] = markets._wallet(home, venue)["open_orders"]
        assert (stop["side"], stop["qty"], stop["ts_ms"]) == ("sell", gone[venue]["qty"], later * 1000)
        assert markets._sides(home, venue) == ["buy"]
        assert _wake_gaps(home, venue) == [_wake_gap(later)]


def test_the_scheduled_tick_of_a_public_paper_market_runs_past_a_journal_line_that_is_not_utf8(
    home, monkeypatch, capsys
):
    markets._bought(home, monkeypatch, ["hollaex"])
    _damage(home, ["hollaex"])
    markets._at(monkeypatch, markets.LATER)

    assert markets._tick() == 0

    assert markets._sides(home, "hollaex") == ["buy", "sell"]
    assert _wake_gaps(home, "hollaex") == [_wake_gap(markets.LATER)]
    assert "tick failed" not in capsys.readouterr().out


def test_the_scheduled_tick_still_delivers_alerts_past_a_journal_line_that_is_not_utf8(home, monkeypatch):
    fake = kb_notifications.FakeNotifier()
    monkeypatch.setattr(kb_notifications, "default_notifier", lambda home: fake)
    markets._bought(home, monkeypatch, ["hollaex"])
    kb_notifications.update_settings(home, {"desktop_enabled": True})
    _append_refusal(home)  # an open alert, in a month file other than the damaged one
    _damage(home, ["hollaex"])
    markets._at(monkeypatch, markets.LATER)

    rc = markets._tick()

    assert [(sent["title"], sent["body"]) for sent in fake.sent] == [
        # The damaged line tells the person: read as a gap, the run cannot show what it owns and holds new buys.
        ("Krellbot warning: intent_refused", "count=1 code=ownership_ambiguous venue=hollaex pair=BTC-USDT ack=in-app"),
        (LIVE_REFUSED_TITLE, "count=1 code=live_disabled venue=coinbase pair=BTCUSD ack=in-app"),
    ]
    assert rc == 0 and markets._sides(home, "hollaex") == ["buy", "sell"]


def test_the_heartbeat_still_reports_missed_ticks_past_a_journal_line_that_is_not_utf8(home, monkeypatch):
    fake = kb_notifications.FakeNotifier()
    monkeypatch.setattr(kb_notifications, "default_notifier", lambda home: fake)
    heartbeat._arm_paper(home)
    heartbeat._append_tick(home, heartbeat.LAST_TICK)
    kb_notifications.update_settings(home, {"desktop_enabled": True})
    now = heartbeat.LAST_TICK + 2 * heartbeat.HOUR
    # Beside the venue's last tick, a line that, read, would date a tick a minute ago.
    with (home / "journal" / "2027-01.jsonl").open("ab") as stream:
        stream.write(_damaged_tick("not-utf8", "kraken", now - 60))

    # The check a quarter earlier found the computer awake, the venue not yet stale.
    assert heartbeat._heartbeat(monkeypatch, now - heartbeat.QUARTER) == 0
    assert heartbeat._heartbeat(monkeypatch, now) == 0

    assert [(sent["title"], sent["body"]) for sent in fake.sent] == [(heartbeat.STALE_TITLE, heartbeat.STALE_BODY)]


OLDER, NEWER, HIDDEN = 1_700_000_000, 1_700_003_600, 1_700_007_200


def _tick_line(ts, venue: str = "kraken", **detail) -> bytes:
    """A tick record as ``journal.append`` writes it."""
    body = {"ts": ts, "kind": "tick", "venue": venue, "pack": "p", "bar_ts": 0, "detail": {"pair": "SUIUSD", **detail}}
    return json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode() + b"\n"


def _hidden(ts: bytes) -> bytes:
    return b'{"ts":' + ts + b',"kind":"tick","venue":"kraken","pack":"p","bar_ts":0,"detail":{}}\n'


# None of these is a Kraken tick with a usable time. Those that name one are dated after every tick that can be read.
UNREADABLE = {
    "invalid-byte": _tick_line(HIDDEN, note="?").replace(b'"?"', b'"\xff"'),
    "latin-1": _tick_line(HIDDEN, note="?").replace(b'"?"', b'"caf\xe9"'),
    "torn-character": _tick_line(HIDDEN, note="?").replace(b'"?"}}\n', b'"\xf0\x9f\n'),
    "not-json": _tick_line(HIDDEN)[:-4] + b"\n",
    "byte-order-mark": b"\xef\xbb\xbf" + _tick_line(HIDDEN),
    "too-deep": _tick_line(HIDDEN, nested="?").replace(b'"?"', b"[" * 100_000 + b"]" * 100_000),
    "number-too-long": _tick_line(HIDDEN, note="?").replace(b'"?"', b"9" * 5000),
    "not-an-object": b"[" + _tick_line(HIDDEN)[:-1] + b"]\n",
    "string": b'"tick"\n',
    "null": b"null\n",
    "ts-infinity": _hidden(b"Infinity"),
    "ts-minus-infinity": _hidden(b"-Infinity"),
    "ts-overflowing-float": _hidden(b"1e400"),
    "ts-nan": _hidden(b"NaN"),
    "ts-negative": _hidden(b"-1700007200"),
    "ts-zero": _hidden(b"0"),
    "ts-not-a-number": _hidden(b'"soon"'),
    "ts-list": _hidden(b"[1700007200]"),
}


@pytest.mark.parametrize("line", UNREADABLE.values(), ids=UNREADABLE.keys())
def test_the_wake_gap_reads_the_newest_tick_past_each_kind_of_unreadable_line(home, line):
    path = home / "journal" / "2023-11.jsonl"
    path.parent.mkdir(parents=True)
    path.write_bytes(_tick_line(OLDER) + line + _tick_line(NEWER) + line)

    assert supervise.last_tick_ts(home, "kraken") == NEWER


def test_the_wake_gap_is_unknown_when_no_tick_line_can_be_read(home):
    journal_dir = home / "journal"
    journal_dir.mkdir(parents=True)
    (journal_dir / "2023-10.jsonl").write_bytes(b"".join(UNREADABLE.values()))
    (journal_dir / "2023-11.jsonl").write_bytes(b"".join(UNREADABLE.values()) + _tick_line(NEWER, venue="hollaex"))

    assert supervise.last_tick_ts(home, "kraken") is None


@pytest.mark.parametrize(("ts", "read"), [(b"true", 1), (b"1" + b"0" * 400, 10**400)], ids=["true", "huge-number"])
def test_a_tick_time_of_true_or_a_huge_number_reads_as_it_did(home, ts, read):
    path = home / "journal" / "2023-11.jsonl"
    path.parent.mkdir(parents=True)
    path.write_bytes(_hidden(ts))

    assert supervise.last_tick_ts(home, "kraken") == read


def _healthy(home) -> None:
    """A journal the writer wrote: three months, two venues, a newer supervision record and a tick dated 0.

    The clock stepped back once, so the newest Kraken tick is not the last one written.
    """
    for ts, kind, venue in [
        (OLDER, "tick", "kraken"),
        (NEWER, "tick", "kraken"),
        (1_702_000_000, "tick", "kraken"),
        (1_701_900_000, "tick", "kraken"),
        (0, "tick", "kraken"),
        (1_702_500_000, "tick", "hollaex"),
        (1_703_000_000, "supervision", "kraken"),
    ]:
        journal.append({"ts": ts, "kind": kind, "venue": venue, "pack": "p", "bar_ts": 0, "detail": {"pair": "SUIUSD"}})


@pytest.mark.parametrize("ending", [b"\n", b"\r\n"], ids=["lf", "crlf"])
def test_the_wake_gap_reads_a_healthy_journal_as_before(home, ending):
    _healthy(home)
    for path in (home / "journal").glob("*.jsonl"):
        path.write_bytes(path.read_bytes().replace(b"\n", ending))

    assert supervise.last_tick_ts(home, "kraken") == 1_702_000_000
    assert supervise.last_tick_ts(home, "hollaex") == 1_702_500_000
    assert supervise.last_tick_ts(home, "coinbase") is None


def test_the_wake_gap_is_unknown_without_a_journal(home):
    assert supervise.last_tick_ts(home, "kraken") is None


def test_the_wake_gap_skips_a_journal_file_it_cannot_open_as_before(home):
    _healthy(home)
    (home / "journal" / "2023-12.jsonl").unlink()
    (home / "journal" / "2023-12.jsonl").mkdir()  # opening it fails as a refused or vanished file does

    assert supervise.last_tick_ts(home, "kraken") == NEWER


def test_the_wake_gap_never_ends_a_record_at_a_carriage_return_alone(home):
    """The writer escapes CR inside a string, so only a damaged file holds one between records.

    The engine's reader frames on byte LF only, so the two records a lone CR
    joins are one line that is not JSON, and it skips both. ``str.splitlines``
    split there and dated the wake gap from them. Now the gap runs from the
    newest tick the engine can read.
    """
    path = home / "journal" / "2023-11.jsonl"
    path.parent.mkdir(parents=True)
    path.write_bytes(_tick_line(OLDER) + _tick_line(NEWER)[:-1] + b"\r" + _tick_line(HIDDEN))

    assert supervise.last_tick_ts(home, "kraken") == OLDER


@pytest.mark.parametrize("separator", ["\u2028", "\u2029", "\u0085"], ids=["U+2028", "U+2029", "U+0085"])
def test_the_wake_gap_reads_a_tick_whose_text_holds_a_unicode_line_separator(home, separator):
    """The writer keeps these characters raw inside a string and ends the record with byte LF only.

    Split at them, as ``str.splitlines`` did, the record was two pieces that
    are not JSON, so the gap ran from the tick before it. Framed as the writer
    frames it, the record is read, as the engine and ``krellbot journal`` read it.
    """
    journal.append({"ts": OLDER, "kind": "tick", "venue": "kraken", "pack": "p", "bar_ts": 0, "detail": {}})
    journal.append(
        {"ts": NEWER, "kind": "tick", "venue": "kraken", "pack": "p", "bar_ts": 0, "detail": {"note": f"a{separator}b"}}
    )

    assert supervise.last_tick_ts(home, "kraken") == NEWER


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


def test_records_a_lone_carriage_return_joins_while_the_tick_runs_print_no_line(home, monkeypatch, capsys):
    """They are one line that is not JSON, and the engine's reader skips both."""
    _bought(home, monkeypatch, capsys)

    _exit(home, monkeypatch, during=_append(home, _record(5)[:-1] + b"\r" + _record(6)))

    assert _summary(capsys) == [f"{HEAD} sold {_sold(home)}"]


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
