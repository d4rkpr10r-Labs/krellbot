"""A paper run whose strategy file Krellbot cannot read keeps managing its position by the rules it was armed with.

A numbered paper arm keeps a copy of the exact bytes its arm checked, named by
their digest (``run/managed-exits/<sha256>.json``); a run with no copy that
matches gets one at a tick while its file still does. While the strategy file
is missing, or is not a JSON object Krellbot can read (a broken link, a
directory, bytes that are not UTF-8, a file cut short, nesting too deep, more
than 1 MiB, not an object), each tick follows that copy, whatever its size: the
stop, the pack's exit, the holding time, profit sales and the trail run as
armed, an edit made before the file was lost stops applying, and every check
holds new buys with ``strategy_file_unreadable``, which Operations raises once
per loss of the file; the journal reads a sale on such a bar as the sale.
Putting the file back resumes buys. A file edited into another plan, or into
any other JSON object, is followed as before (``tests/test_limit_schedule.py``
pins how a plan is). With no matching copy either, nothing is guessed: no candle
is read for the run, online or offline, so its stop is not checked; every check
records ``strategy_rules_unavailable``, Operations raises it once while it
lasts, beside the lost file, the venue's other runs are checked, and Close
sends nothing. A stopped run reads only a copy that matches its digest, in the
home it runs in. An arm refuses a file its ticks could not read. Live arms, and
paper arms saved before arm numbers existed, read their file as before.

Paper venue, offline or recorded candles, fixture bars and an isolated home
only. Nothing here describes market performance.
"""

import hashlib
import json
import os
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest

from krellbot import cli, config
from krellbot import journal as kb_journal
from krellbot import run as kb_run
from krellbot.application import alerts
from krellbot.application.paper import PaperService
from krellbot.pack.model import Candle
from tests.test_limit_schedule import edit_plan_file, fills, record, scheduled, timed
from tests.test_recurring_spot_orders import MARKET, arm, fixture, plan
from tests.test_scaled_spot_orders import ladder, trailing

pytestmark = pytest.mark.usefixtures("fresh_keyring")
KEPT = "strategy_file_unreadable"
UNAVAILABLE = "strategy_rules_unavailable"


def tick(home, monkeypatch, *closes):
    """One offline tick over hourly bars closing at 10 and then ``closes``: the tick's journaled detail."""
    candles = fixture._cache(home, "kraken", "SUIUSD", "10", *closes)
    fixture._real_tick(home, "kraken", candles, monkeypatch, now=fixture.NOW_S + (len(closes) - 1) * 3600)
    return record(home)["detail"]


def _armed(home, pair):
    (armed,) = [a for a in config.load_config(home).armed if a.pair == pair]
    return armed


def source(home, pair="SUIUSD") -> Path:
    return Path(_armed(home, pair).pack_path)


def kept_copy(home, pair="SUIUSD") -> Path:
    return home / "run" / "managed-exits" / f"{_armed(home, pair).pack_sha256}.json"


def rules_pack():
    """Buys when the close rises above its two-bar average and sells when it falls below it."""
    return fixture._pack(**MARKET, cap="50", pack_id="exits-sui")


def resting_stop(home) -> Decimal:
    (stop,) = fixture._wallet(home, "kraken")["open_orders"]
    return Decimal(stop["stop_price"])


def latest(home, pair) -> dict:
    return [r for r in fixture._tick_records(home) if r["detail"].get("pair") == pair][-1]


def large_copy_of(pack) -> bytes:
    return json.dumps({**pack, "label": "x" * (1024 * 1024)}).encode("utf-8")


def _replace_with_directory(path: Path) -> None:
    path.unlink()
    path.mkdir()


def _over_1_mib(path: Path) -> None:
    path.write_bytes(large_copy_of(json.loads(path.read_text(encoding="utf-8"))))


def _link(path: Path, target: Path) -> None:
    """Replaces ``path`` with a link to ``target``, where this system can make one."""
    path.unlink(missing_ok=True)
    try:
        os.symlink(target, path)
    except (OSError, NotImplementedError):
        pytest.skip("this system cannot make a link")


FAULTS = {
    "broken_link": lambda path: _link(path, path.with_name("moved-away.json")),
    "deleted": Path.unlink,
    "directory": _replace_with_directory,
    "not_utf8": lambda path: path.write_bytes(b'{"id": "\xff"}'),
    "cut_short": lambda path: path.write_bytes(path.read_bytes()[:40]),
    "nested_too_deep": lambda path: path.write_text("[" * 100_000 + "]" * 100_000, encoding="utf-8"),
    "not_an_object": lambda path: path.write_text("[]", encoding="utf-8"),
    "over_1_mib": _over_1_mib,
}


# ---- the armed rules keep managing the position --------------------------------------------------


@pytest.mark.parametrize("fault", sorted(FAULTS))
def test_a_strategy_file_krellbot_cannot_read_still_sells_on_time_and_buys_nothing(home, monkeypatch, fault):
    arm(home, timed(2, every=1))
    assert tick(home, monkeypatch, "10")["installment"]["outcome"] == "filled"
    FAULTS[fault](source(home))
    held = tick(home, monkeypatch, "10", "10")
    assert (held["installment"]["reason"], held["intent_refused"]) == (KEPT, KEPT)
    assert tick(home, monkeypatch, "10", "10", "10")["installment"]["reason"] == "time_exit"
    assert fills(home) == ["buy", "sell"]


@pytest.mark.parametrize("put_back", ["the_file", "a_link_to_it"])
def test_putting_the_file_back_resumes_buys(home, monkeypatch, put_back):
    arm(home, plan(every=1))
    assert tick(home, monkeypatch, "10")["installment"]["outcome"] == "filled"
    path = source(home)
    original = path.read_bytes()
    path.unlink()
    assert tick(home, monkeypatch, "10", "10")["installment"]["reason"] == KEPT
    if put_back == "the_file":
        path.write_bytes(original)
    else:
        elsewhere = home / "elsewhere.json"
        elsewhere.write_bytes(original)
        _link(path, elsewhere)
    resumed = tick(home, monkeypatch, "10", "10", "10")
    assert (resumed["installment"]["outcome"], resumed["intent_refused"]) == ("filled", None)
    assert fills(home) == ["buy", "buy"]


def _rules_exit(home, monkeypatch):
    arm(home, rules_pack())
    assert tick(home, monkeypatch, "11")["reason"] == "entry"
    source(home).unlink()
    sold = tick(home, monkeypatch, "11", "10.6")
    assert (sold["reason"], sold["intent_refused"]) == ("exit", KEPT)
    assert fills(home) == ["buy", "sell"]


def _profit_sale(home, monkeypatch):
    arm(home, ladder(every=5))
    tick(home, monkeypatch, "10")
    source(home).unlink()
    sold = tick(home, monkeypatch, "10", "10.6")
    sale = sold["installment"]
    assert (sale["reason"], sale["ladder"]["targets_filled"], sold["intent_refused"]) == ("take_profit", [1], KEPT)
    assert fills(home) == ["buy", "sell"]


def _trail(home, monkeypatch):
    arm(home, trailing(every=5))
    tick(home, monkeypatch, "10")
    source(home).unlink()
    assert tick(home, monkeypatch, "10", "11")["intent_refused"] == KEPT
    assert resting_stop(home) == Decimal("10.78")
    assert tick(home, monkeypatch, "10", "11", "10.7")["intent_refused"] == KEPT
    assert fills(home) == ["buy", "sell"]


def _limit(home, monkeypatch):
    arm(home, scheduled("gtc"))
    assert tick(home, monkeypatch, "11")["installment"]["reason"] == "limit_waiting"
    source(home).unlink()
    cancelled = tick(home, monkeypatch, "11", "10.2")["installment"]
    assert (cancelled["reason"], cancelled["limit"]["state"]) == (KEPT, "cancelled")
    tick(home, monkeypatch, "11", "10.2", "9.9")
    assert fills(home) == []


KINDS = {"rules_exit": _rules_exit, "profit_sale": _profit_sale, "trail": _trail, "limit": _limit}


@pytest.mark.parametrize("kind", sorted(KINDS))
def test_every_plan_kind_keeps_its_armed_exits_while_the_file_is_missing(home, monkeypatch, kind):
    KINDS[kind](home, monkeypatch)


def test_an_edit_made_before_the_file_was_lost_stops_applying_and_the_sale_says_why(home, monkeypatch):
    arm(home, rules_pack())
    assert tick(home, monkeypatch, "11")["reason"] == "entry"
    edit_plan_file(home, lambda pack: pack.update(exit=["close", "<", 1]))  # never sells
    assert tick(home, monkeypatch, "11", "10.6")["reason"] != "exit"
    source(home).unlink()
    # The rules the run started with sell at once.
    sold = tick(home, monkeypatch, "11", "10.6", "10.5")
    assert (sold["reason"], sold["intent_refused"]) == ("exit", KEPT)
    assert fills(home) == ["buy", "sell"]


def test_a_buy_the_kept_copy_signals_is_held(home, monkeypatch):
    arm(home, rules_pack())
    assert tick(home, monkeypatch, "10")["reason"] != "entry"
    source(home).unlink()
    held = tick(home, monkeypatch, "10", "11")
    assert (held["reason"], held["intent_refused"], held["entry_qty"]) == ("entry", KEPT, "0")
    assert fills(home) == []


def test_a_run_started_before_copies_were_kept_gets_one_while_its_file_matches(home, monkeypatch):
    arm(home, rules_pack())
    original = source(home).read_bytes()
    kept_copy(home).unlink()  # as a run started before arms kept one
    assert tick(home, monkeypatch, "11")["reason"] == "entry"
    assert kept_copy(home).read_bytes() == original
    source(home).unlink()
    sold = tick(home, monkeypatch, "11", "10.6")
    assert (sold["reason"], sold["intent_refused"]) == ("exit", KEPT)
    assert fills(home) == ["buy", "sell"]


def test_a_copy_that_cannot_be_written_never_stops_or_changes_the_tick(home, monkeypatch):
    arm(home, rules_pack())
    copies = kept_copy(home).parent
    kept_copy(home).unlink()
    copies.rmdir()
    copies.write_text("", encoding="utf-8")  # a file where the copies belong: none can be written
    entered = tick(home, monkeypatch, "11")
    assert (entered["reason"], entered["intent_refused"], fills(home)) == ("entry", None, ["buy"])
    assert copies.is_file()


@pytest.mark.skipif(not Path("/dev/zero").exists(), reason="needs an endless device")
@pytest.mark.parametrize("linked", ["strategy_file", "kept_copy"])
def test_a_link_to_an_endless_device_is_never_read_as_the_rules(home, monkeypatch, linked):
    arm(home, rules_pack())
    assert tick(home, monkeypatch, "11")["reason"] == "entry"
    device, gone = (source(home), kept_copy(home)) if linked == "strategy_file" else (kept_copy(home), source(home))
    gone.unlink()
    device.unlink()
    device.symlink_to("/dev/zero")
    lost = tick(home, monkeypatch, "11", "10.6")
    assert (lost["reason"], lost["intent_refused"], fills(home)) == ("no_candles", UNAVAILABLE, ["buy"])


def test_a_run_armed_from_a_file_over_1_mib_keeps_its_exits_by_a_copy_of_any_size(home, monkeypatch):
    arm(home, rules_pack())
    assert tick(home, monkeypatch, "11")["reason"] == "entry"
    # As a run armed before arms were held to 1 MiB: its record names a larger file, and no copy of it is kept.
    large = large_copy_of(rules_pack())
    path = home / "packs" / "large.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(large)
    stored_path = home / "config.json"
    stored = json.loads(stored_path.read_text(encoding="utf-8"))
    (armed,) = stored["armed"]
    armed.update(pack_path=str(path), pack_sha256=hashlib.sha256(large).hexdigest())
    stored_path.write_text(json.dumps(stored), encoding="utf-8")
    sold = tick(home, monkeypatch, "11", "10.6")
    assert (sold["reason"], sold["intent_refused"]) == ("exit", KEPT)
    assert kept_copy(home).read_bytes() == large
    assert fills(home) == ["buy", "sell"]


def test_a_copy_that_no_longer_matches_is_kept_again_while_the_file_still_does(home, monkeypatch):
    arm(home, rules_pack())
    original = source(home).read_bytes()
    kept_copy(home).write_text("{}", encoding="utf-8")  # no longer the bytes the arm checked
    assert tick(home, monkeypatch, "11")["reason"] == "entry"
    assert kept_copy(home).read_bytes() == original
    source(home).unlink()
    sold = tick(home, monkeypatch, "11", "10.6")
    assert (sold["reason"], sold["intent_refused"]) == ("exit", KEPT)
    assert fills(home) == ["buy", "sell"]


def test_a_readable_object_that_is_no_plan_is_followed_as_the_file_not_the_copy(home, monkeypatch):
    arm(home, rules_pack())
    assert tick(home, monkeypatch, "11")["reason"] == "entry"
    source(home).write_text(json.dumps({"note": "not a plan"}), encoding="utf-8")
    assert kb_run.tick_rules(home, _armed(home, "SUIUSD")) == ({"note": "not a plan"}, None)
    # The copy sells on this bar. The file can be read, so it decides, as before: no sale and no hold.
    followed = tick(home, monkeypatch, "11", "10.6")
    assert (followed["reason"], followed["intent_refused"], fills(home)) == ("flat", None, ["buy"])


@pytest.mark.parametrize(("close", "sold_as"), [("10.6", "sold"), ("5", "stop filled, sold")])
def test_a_sale_while_the_copy_decides_reads_as_the_sale_in_the_journal(home, monkeypatch, close, sold_as):
    arm(home, rules_pack())
    assert tick(home, monkeypatch, "11")["reason"] == "entry"
    source(home).unlink()
    assert tick(home, monkeypatch, "11", "11")["intent_refused"] == KEPT
    assert kb_journal.summarize_record(record(home)) == "refused: strategy_file_unreadable (SUIUSD)"
    sale = tick(home, monkeypatch, "11", "11", close)
    sold = sale["exit_qty"] if close == "10.6" else sale["stop_qty"]
    assert (sale["intent_refused"], fills(home)) == (KEPT, ["buy", "sell"])
    assert kb_journal.summarize_record(record(home)) == f"kraken SUIUSD exits-sui (paper): {sold_as} {sold}"


# ---- no matching copy: nothing is guessed ---------------------------------------------------------


@pytest.mark.parametrize("copy_fault", ["missing", "damaged"])
@pytest.mark.parametrize("fault", sorted(FAULTS))
def test_without_a_matching_copy_no_candle_is_read_buys_stay_held_and_the_stop_goes_unchecked(
    home, monkeypatch, fault, copy_fault
):
    arm(home, timed(2, every=1))
    tick(home, monkeypatch, "10")
    recorded = resting_stop(home)
    FAULTS[fault](source(home))
    if copy_fault == "missing":
        kept_copy(home).unlink()
    else:
        kept_copy(home).write_text("{}", encoding="utf-8")  # no longer matches the digest
    # A bar far below the stop, then past the holding time: candles read at a guessed interval
    # could fill the stop on a low from before the buy, so none are read and neither fires.
    lost = tick(home, monkeypatch, "10", "5")
    assert (lost["reason"], lost["intent_refused"], "installment" in lost) == ("no_candles", UNAVAILABLE, False)
    assert tick(home, monkeypatch, "10", "5", "5")["intent_refused"] == UNAVAILABLE
    assert fills(home) == ["buy"] and resting_stop(home) == recorded
    raised = alerts.collect(home, now=fixture.NOW_S + 7200)
    assert ("intent_refused", UNAVAILABLE) in {(a.kind, a.code) for a in raised}


def test_operations_raises_lost_rules_once_while_they_stay_lost_and_again_when_lost_again(home, monkeypatch):
    arm(home, timed(9, every=1))
    tick(home, monkeypatch, "10")
    path = source(home)
    original = path.read_bytes()
    path.unlink()
    kept_copy(home).unlink()

    def lost_rules(hour):
        (alert,) = [a for a in alerts.collect(home, now=fixture.NOW_S + hour * 3600) if a.code == UNAVAILABLE]
        return alert

    tick(home, monkeypatch, "10", "10")
    first = lost_rules(1)
    alerts.acknowledge(home, first.id, now=fixture.NOW_S + 3600)
    # A record accounting a reconciled order carries a bar but reads no rules: the occurrence goes on.
    settled = {"pair": "SUIUSD", "mode": "paper", "reason": "reconciled", "resolved_coid": "settled-before"}
    pack_id = _armed(home, "SUIUSD").pack_id
    bar = {"ts": fixture.NOW_S + 3601, "kind": "tick", "venue": "kraken", "pack": pack_id, "bar_ts": fixture.T0_MS}
    kb_journal.append({**bar, "detail": {**settled, "entry_qty": "0", "exit_qty": "0", "stop_qty": "0"}})
    assert tick(home, monkeypatch, "10", "10", "10")["intent_refused"] == UNAVAILABLE
    still = lost_rules(2)
    assert (still.acknowledged, still.first_ts, still.count) == (True, first.first_ts, 2)
    path.write_bytes(original)
    assert tick(home, monkeypatch, "10", "10", "10", "10")["intent_refused"] is None
    assert kept_copy(home).read_bytes() == original  # kept again while the file matches
    path.unlink()
    kept_copy(home).unlink()
    tick(home, monkeypatch, "10", "10", "10", "10", "10")
    again = lost_rules(4)
    assert (again.acknowledged, again.count) == (False, 1) and again.first_ts > first.first_ts


def alert_for(home, code, *, hour, pair="SUIUSD"):
    """The Operations alert of ``code`` for ``pair``, read ``hour`` hours after the second fixture bar closed."""
    (alert,) = [a for a in alerts.collect(home, now=fixture.NOW_S + hour * 3600) if (a.code, a.pair) == (code, pair)]
    return alert


def journal_line(home, *, hour, bar_ts, **detail):
    """Journals a record of the SUIUSD run a second after the check of ``hour``, as another writer would."""
    line = {"ts": fixture.NOW_S + hour * 3600 + 1, "kind": "tick", "venue": "kraken", "bar_ts": bar_ts}
    kb_journal.append({**line, "pack": _armed(home, "SUIUSD").pack_id, "detail": {"pair": "SUIUSD", **detail}})


def test_operations_raises_a_lost_strategy_file_once_while_the_copy_decides_and_again_when_lost_again(
    home, monkeypatch
):
    arm(home, timed(9, every=1))
    tick(home, monkeypatch, "10")
    path = source(home)
    original = path.read_bytes()
    path.unlink()
    assert tick(home, monkeypatch, "10", "10")["intent_refused"] == KEPT
    first = alert_for(home, KEPT, hour=1)
    alerts.acknowledge(home, first.id, now=fixture.NOW_S + 3600)
    # Close sells at a bar and records no hold, but the run's rules decided nothing: the loss goes on.
    closed = kb_run.close_position(
        venue="kraken",
        pair="SUIUSD",
        confirmation="SUIUSD",
        open_venue=lambda arms: cli.venue_for_tick(home, arms, transport=_Transport(), fetch=_Fetch("10", "10")),
        home=home,
        clock=lambda: float(fixture.NOW_S + 3600),
    )
    assert closed.ok, closed.code
    assert tick(home, monkeypatch, "10", "10", "10")["intent_refused"] == KEPT
    still = alert_for(home, KEPT, hour=2)
    assert (still.acknowledged, still.first_ts, still.count) == (True, first.first_ts, 2)
    path.write_bytes(original)
    assert tick(home, monkeypatch, "10", "10", "10", "10")["intent_refused"] is None
    path.unlink()
    assert tick(home, monkeypatch, "10", "10", "10", "10", "10")["intent_refused"] == KEPT
    again = alert_for(home, KEPT, hour=4)
    assert (again.acknowledged, again.count) == (False, 1) and again.first_ts > first.first_ts


def test_losing_the_copy_too_raises_lost_rules_beside_the_lost_file_and_the_copy_coming_back_ends_only_that(
    home, monkeypatch
):
    arm(home, timed(9, every=1))
    tick(home, monkeypatch, "10")
    copy = kept_copy(home)
    saved = copy.read_bytes()
    source(home).unlink()
    tick(home, monkeypatch, "10", "10")
    lost_file = alert_for(home, KEPT, hour=1)
    alerts.acknowledge(home, lost_file.id, now=fixture.NOW_S + 3600)
    # A bar the copy decides can carry another refusal instead, as a sale the venue refused: the loss goes on.
    unsold = {"entry_qty": "0", "exit_qty": "0", "stop_qty": "0", "intent_refused": "order_minimum_not_met"}
    journal_line(home, hour=1, bar_ts=fixture.T0_MS + fixture.HOUR_MS, mode="paper", reason="exit", **unsold)
    assert tick(home, monkeypatch, "10", "10", "10")["intent_refused"] == KEPT
    assert alert_for(home, KEPT, hour=2).first_ts == lost_file.first_ts
    copy.unlink()
    assert tick(home, monkeypatch, "10", "10", "10", "10")["intent_refused"] == UNAVAILABLE
    no_rules = alert_for(home, UNAVAILABLE, hour=3)
    alerts.acknowledge(home, no_rules.id, now=fixture.NOW_S + 3 * 3600)
    # A check that read no candle, as one cut short by another market's failed read: the loss goes on.
    journal_line(home, hour=3, bar_ts=0, mode="paper", reason="check_incomplete", exception="CandleFetchError")
    assert tick(home, monkeypatch, "10", "10", "10", "10", "10")["intent_refused"] == UNAVAILABLE
    assert alert_for(home, UNAVAILABLE, hour=4).acknowledged
    copy.write_bytes(saved)
    assert tick(home, monkeypatch, *["10"] * 6)["intent_refused"] == KEPT
    copy.unlink()
    assert tick(home, monkeypatch, *["10"] * 7)["intent_refused"] == UNAVAILABLE
    # The file stayed lost throughout: one occurrence, still acknowledged.
    file_lost = alert_for(home, KEPT, hour=6)
    assert (file_lost.acknowledged, file_lost.first_ts, file_lost.count) == (True, lost_file.first_ts, 3)
    # The copy came back, so losing it again is a new occurrence.
    rules_lost = alert_for(home, UNAVAILABLE, hour=6)
    assert (rules_lost.acknowledged, rules_lost.count) == (False, 1) and rules_lost.first_ts > no_rules.first_ts


def test_a_stopped_run_never_follows_a_kept_copy_that_no_longer_matches(home, monkeypatch):
    pack = rules_pack()
    arm(home, pack)
    tick(home, monkeypatch, "11")
    copy = kept_copy(home)
    assert PaperService(home=home).disarm(**MARKET).ok
    copy.write_text(json.dumps({**pack, "exit": ["close", ">", 1]}), encoding="utf-8")  # sells on any close
    held = tick(home, monkeypatch, "11", "12")
    assert held["intent_refused"] == UNAVAILABLE
    assert fills(home) == ["buy"]


def test_a_stopped_run_saved_without_an_arm_number_never_follows_a_copy_that_no_longer_matches(home, monkeypatch):
    pack = rules_pack()
    arm(home, pack)
    tick(home, monkeypatch, "11")
    copy = kept_copy(home)
    assert PaperService(home=home).disarm(**MARKET).ok
    path = home / "config.json"
    stored = json.loads(path.read_text(encoding="utf-8"))
    (manager,) = stored["paper_exits_v1"]
    del manager["arm_id"]  # its record names its copy, and no arm number
    path.write_text(json.dumps(stored), encoding="utf-8")
    copy.write_text(json.dumps({**pack, "exit": ["close", ">", 1]}), encoding="utf-8")  # sells on any close
    held = tick(home, monkeypatch, "11", "12")
    assert held["intent_refused"] == UNAVAILABLE
    assert fills(home) == ["buy"]


def test_a_stopped_run_whose_home_moved_reads_the_copy_kept_in_this_home(home, monkeypatch):
    arm(home, rules_pack())
    tick(home, monkeypatch, "11")
    copy = kept_copy(home)
    assert PaperService(home=home).disarm(**MARKET).ok
    # The home now sits elsewhere: the stopped run's record still names the copy where the home was.
    path = home / "config.json"
    stored = json.loads(path.read_text(encoding="utf-8"))
    (manager,) = stored["paper_exits_v1"]
    assert Path(manager["pack_path"]).name == copy.name
    manager["pack_path"] = str(home.parent / "home-before-the-move" / "run" / "managed-exits" / copy.name)
    path.write_text(json.dumps(stored), encoding="utf-8")
    sold = tick(home, monkeypatch, "11", "10.6")
    assert (sold["reason"], sold["intent_refused"]) == ("exit", None)
    assert fills(home) == ["buy", "sell"]


# ---- candles for a tick and a close -------------------------------------------------------------


class _Fetch:
    """Records each candle request as ``(pair, timeframe)`` and answers with the fixture bars of that pair.

    Like the public fetch it takes ``include_forming``, so the tick keeps
    forming bars for prices and cuts them by each run's own timeframe.
    """

    def __init__(self, *closes, **closes_by_pair):
        self.bars = {pair: [fixture._bar(i, c) for i, c in enumerate(cs)] for pair, cs in closes_by_pair.items()}
        self.default = [c if isinstance(c, Candle) else fixture._bar(i, c) for i, c in enumerate(closes)]
        self.calls = []

    def __call__(self, venue, pair, timeframe, transport, *, include_forming=False):
        self.calls.append((pair, timeframe))
        return list(self.bars.get(pair, self.default))


class _Transport:
    """Answers nothing and is never asked for a private endpoint on paper."""

    def get(self, url, headers=None):
        assert "/private/" not in url
        return {"error": [], "result": {}}

    def post(self, url, form, headers):
        raise AssertionError("a paper tick never posts")


def armed_online(home, *pairs, timeframe="1h"):
    """Arms the two-bar average strategy on each pair from its own file, in order: the files."""
    paths = []
    for pair in pairs:
        fixture._sol_like_rules(home, "kraken", pair)
        path = home / "packs" / f"{pair}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        pack = fixture._pack("kraken", pair, cap="50", pack_id=f"exits-{pair.lower()}")
        path.write_text(json.dumps({**pack, "timeframe": timeframe}), encoding="utf-8")
        assert kb_run.arm_pack(path, venue="kraken", mode="paper", paper_balance=Decimal(1000), home=home) == 0
        paths.append(path)
    return paths


def check_online(monkeypatch, fetch, *, hour):
    """One scheduled online check of kraken, ``hour`` hours after the second fixture bar closed."""
    monkeypatch.setattr(kb_run, "_now_seconds", lambda: float(fixture.NOW_S + hour * 3600))
    return cli.cmd_tick(["--venue", "kraken"], fetch=fetch, transport=_Transport())


def test_an_online_tick_reads_candles_at_the_armed_timeframe_while_the_file_is_missing(home):
    (path,) = armed_online(home, "SUIUSD", timeframe="4h")
    path.unlink()
    fetch = _Fetch("10", "10")
    assert cli.cmd_tick(["--venue", "kraken"], fetch=fetch, transport=_Transport()) == 0
    assert fetch.calls and set(fetch.calls) == {("SUIUSD", "4h")}


def test_an_online_check_reads_no_candles_for_a_run_without_rules_and_still_checks_the_others(home, monkeypatch):
    sui, _sol = armed_online(home, "SUIUSD", "SOLUSD")
    assert check_online(monkeypatch, _Fetch(SUIUSD=("10", "11"), SOLUSD=("10", "10")), hour=0) == 0
    assert fills(home) == ["buy"] and resting_stop(home) == Decimal("10.45")
    sui.unlink()
    kept_copy(home, "SUIUSD").unlink()
    fetch = _Fetch(SUIUSD=("10", "11", "5"), SOLUSD=("10", "10", "10"))
    assert check_online(monkeypatch, fetch, hour=1) == 0
    # SUIUSD is never asked for: a bar at 5 read at a guessed interval could fill its stop.
    assert set(fetch.calls) == {("SOLUSD", "1h")}
    assert fills(home) == ["buy"] and resting_stop(home) == Decimal("10.45")
    lost = latest(home, "SUIUSD")["detail"]
    assert (lost["reason"], lost["intent_refused"]) == ("no_candles", UNAVAILABLE)
    checked = latest(home, "SOLUSD")
    assert checked["bar_ts"] == fixture.T0_MS + 2 * fixture.HOUR_MS
    assert checked["detail"]["reason"] not in {"fetch_error", "check_incomplete"}
    raised = alerts.collect(home, now=fixture.NOW_S + 3600)
    assert ("intent_refused", UNAVAILABLE, "SUIUSD") in {(a.kind, a.code, a.pair) for a in raised}


def test_another_run_on_the_venue_never_ends_a_lost_strategy_file(home, monkeypatch):
    sui, _sol = armed_online(home, "SUIUSD", "SOLUSD")
    assert check_online(monkeypatch, _Fetch(SUIUSD=("10", "11"), SOLUSD=("10", "10")), hour=0) == 0
    sui.unlink()
    assert check_online(monkeypatch, _Fetch(SUIUSD=("10", "11", "11"), SOLUSD=("10", "10", "10")), hour=1) == 0
    first = alert_for(home, KEPT, hour=1)
    alerts.acknowledge(home, first.id, now=fixture.NOW_S + 3600)
    fetch = _Fetch(SUIUSD=("10", "11", "11", "11"), SOLUSD=("10", "10", "10", "10"))
    assert check_online(monkeypatch, fetch, hour=2) == 0
    # Each check reads SOLUSD's bar by its own file, after SUIUSD's.
    assert latest(home, "SOLUSD")["detail"]["intent_refused"] is None
    still = alert_for(home, KEPT, hour=2)
    assert (still.acknowledged, still.first_ts, still.count) == (True, first.first_ts, 2)


FOUR_HOURS_MS = 4 * fixture.HOUR_MS


def four_hour_bar(index, close, *, low=None, opened_at=None) -> Candle:
    """The fixture's 4h candle ``index``, closing at ``close``; its low and open are the close unless given."""
    close, low, opened = Decimal(close), Decimal(low or close), Decimal(opened_at or close)
    return Candle(fixture.T0_MS + index * FOUR_HOURS_MS, opened, max(opened, close), low, close, Decimal(100))


@pytest.mark.parametrize("read", ["online", "offline"])
@pytest.mark.parametrize("strategy_file", ["readable", "missing"])
def test_a_run_following_its_copy_treats_a_forming_candle_as_a_run_with_its_file_does(
    home, monkeypatch, read, strategy_file
):
    (path,) = armed_online(home, "SUIUSD", timeframe="4h")
    settled = [four_hour_bar(0, "10"), four_hour_bar(1, "11")]

    def check(bars, at_ms):
        monkeypatch.setattr(kb_run, "_now_seconds", lambda: at_ms / 1000)
        if read == "online":
            assert cli.cmd_tick(["--venue", "kraken"], fetch=_Fetch(*bars), transport=_Transport()) == 0
            return
        rows = "".join(f"{b.ts_ms},{b.open},{b.high},{b.low},{b.close},{b.volume}\n" for b in bars)
        candles = home / "candles.csv"
        candles.write_text("ts_ms,open,high,low,close,volume\n" + rows, encoding="utf-8")
        transport = fixture._FailingTransport()
        assert cli._tick_one_venue(home, "kraken", offline=candles, fetch=fixture._fail, transport=transport) == 0

    check(settled, fixture.T0_MS + 2 * FOUR_HOURS_MS + 60_000)
    assert fills(home) == ["buy"] and resting_stop(home) == Decimal("10.45")
    if strategy_file == "missing":
        path.unlink()
    # Halfway through the next 4h candle: no decision on it, and its low so far is above the stop.
    check([*settled, four_hour_bar(2, "10.8", low="10.6")], fixture.T0_MS + 2 * FOUR_HOURS_MS + 2 * fixture.HOUR_MS)
    assert fills(home) == ["buy"] and resting_stop(home) == Decimal("10.45")
    # Closed, with a final low below the stop: the stop sells on it, and the closed candle is decided.
    closed = four_hour_bar(2, "11", low="10", opened_at="10.8")
    check([*settled, closed], fixture.T0_MS + 3 * FOUR_HOURS_MS + 60_000)
    assert fills(home) == ["buy", "sell"] and fixture._wallet(home, "kraken")["open_orders"] == []
    decided = latest(home, "SUIUSD")
    assert (decided["bar_ts"], decided["detail"]["intent_refused"]) == (
        closed.ts_ms,
        KEPT if strategy_file == "missing" else None,
    )


def test_close_sends_nothing_for_a_run_without_rules_and_says_why(home, monkeypatch):
    (path,) = armed_online(home, "SUIUSD")
    assert check_online(monkeypatch, _Fetch(SUIUSD=("10", "11")), hour=0) == 0
    path.unlink()
    kept_copy(home).unlink()
    fetch = _Fetch(SUIUSD=("10", "11", "5"))
    closed = kb_run.close_position(
        venue="kraken",
        pair="SUIUSD",
        confirmation="SUIUSD",
        open_venue=lambda arms: cli.venue_for_tick(home, arms, transport=_Transport(), fetch=fetch),
        home=home,
        clock=lambda: float(fixture.NOW_S + 3600),
    )
    assert (closed.ok, closed.effect, closed.code) == (False, "refused", UNAVAILABLE)
    assert "check its stop, until the file is back. Nothing was sent." in closed.message
    assert fetch.calls == [] and fills(home) == ["buy"] and resting_stop(home) == Decimal("10.45")


def test_a_typed_close_sells_at_the_armed_timeframe_while_the_file_is_missing(home, monkeypatch):
    arm(home, plan(every=5))
    tick(home, monkeypatch, "10")
    source(home).unlink()
    fetch = _Fetch("10", "10")
    closed = kb_run.close_position(
        venue="kraken",
        pair="SUIUSD",
        confirmation="SUIUSD",
        open_venue=lambda arms: cli.venue_for_tick(home, arms, transport=_Transport(), fetch=fetch),
        home=home,
        clock=lambda: float(fixture.NOW_S + 3600),
    )
    assert closed.ok, closed.code
    assert set(fetch.calls) == {("SUIUSD", "1h")}
    (closing,) = [r for r in kb_journal.read_records_lenient(home) if r["detail"].get("reason") == "close"]
    assert closing["detail"]["fill_model"]["timeframe"] == "1h"  # the copy's, as the candles were read
    assert fills(home) == ["buy", "sell"]


# ---- what an arm keeps, and what reads as before -------------------------------------------------


def test_an_arm_digests_and_keeps_the_bytes_it_checked_even_if_the_file_changes_before_it_is_saved(home, monkeypatch):
    fixture._sol_like_rules(home, "kraken", "SUIUSD")
    path = home / "packs" / "race.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    checked = json.dumps(rules_pack()).encode("utf-8")
    path.write_bytes(checked)
    checks = kb_run.arm_terms_from_pack

    def checked_then_replaced(pack, **kwargs):
        terms = checks(pack, **kwargs)
        path.write_text(json.dumps({**rules_pack(), "timeframe": "never"}), encoding="utf-8")  # never checked
        return terms

    monkeypatch.setattr(kb_run, "arm_terms_from_pack", checked_then_replaced)
    assert kb_run.arm_pack(path, venue="kraken", mode="paper", paper_balance=Decimal(1000), home=home) == 0
    (armed,) = config.load_config(home).armed
    assert armed.pack_sha256 == hashlib.sha256(checked).hexdigest()
    assert kept_copy(home).read_bytes() == checked


def _named_pipe(path: Path) -> None:
    if not hasattr(os, "mkfifo"):
        pytest.skip("this system cannot make a named pipe")
    os.mkfifo(path)


ARM_REFUSALS = {
    "directory": (Path.mkdir, "pack cannot be read"),
    "named_pipe": (_named_pipe, "pack cannot be read"),
    "over_1_mib": (lambda path: path.write_bytes(large_copy_of(rules_pack())), "pack cannot be read"),
    "not_utf8": (FAULTS["not_utf8"], "invalid JSON"),
    "nested_too_deep": (FAULTS["nested_too_deep"], "invalid JSON"),
}


@pytest.mark.parametrize("kind", sorted(ARM_REFUSALS))
def test_a_paper_arm_refuses_a_strategy_file_its_ticks_could_not_read(home, capsys, kind):
    fixture._sol_like_rules(home, "kraken", "SUIUSD")
    path = home / "packs" / "unreadable.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    make, words = ARM_REFUSALS[kind]
    make(path)
    assert kb_run.arm_pack(path, venue="kraken", mode="paper", paper_balance=Decimal(1000), home=home) == 2
    assert words in capsys.readouterr().out.splitlines()
    assert config.load_config(home).armed == []
    assert not (home / "run" / "managed-exits").exists()


def test_live_arms_and_arms_from_before_arm_numbers_read_their_file_as_before(home):
    path = home / "packs" / "as-before.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    original = json.dumps(rules_pack()).encode("utf-8")
    path.write_bytes(original)
    digest = hashlib.sha256(original).hexdigest()
    copy = home / "run" / "managed-exits" / f"{digest}.json"
    copy.parent.mkdir(parents=True)
    copy.write_bytes(original)
    live = config.ArmedPack(
        pack_path=str(path),
        pack_sha256=digest,
        pack_id="exits-sui",
        pack_version="1.0.0",
        venue="kraken",
        pair="SUIUSD",
        cap=Decimal(50),
        stop=Decimal(5),
        mode="live",
        starting_cash=None,
        requires_license=False,
        armed_at_ts=1,
        arm_id="1",
    )
    unnumbered = replace(live, mode="paper", starting_cash=Decimal(1000), arm_id=None)
    edited = {**rules_pack(), "exit": ["close", ">", 1]}
    path.write_text(json.dumps(edited), encoding="utf-8")
    for armed in (live, unnumbered):
        assert not kb_run.reads_kept_copy(armed)
        assert kb_run.armed_pack_dict(home, armed) == edited
        assert kb_run.tick_rules(home, armed) == (edited, None)
    path.write_text("{not json", encoding="utf-8")
    assert kb_run.tick_rules(home, live) == kb_run.tick_rules(home, unnumbered) == ({}, None)
    path.unlink()
    assert kb_run.tick_rules(home, live) == kb_run.tick_rules(home, unnumbered) == ({}, None)
    assert kb_run.armed_pack_dict(home, live) == {}
