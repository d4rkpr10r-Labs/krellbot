"""A paper run whose strategy file Krellbot cannot read keeps managing its position by the rules it was armed with.

A numbered paper arm keeps a copy of the exact bytes its arm checked, named by
their digest (``run/managed-exits/<sha256>.json``). While the strategy file is
missing, or is not a JSON object Krellbot can read (a broken link, a directory,
bytes that are not UTF-8, a file cut short, nesting too deep, more than 1 MiB,
not an object), each tick follows that copy: the stop, the pack's exit, the
holding time, profit sales and the trail run as armed, and new buys are held
with ``strategy_file_unreadable``. Putting the file back resumes buys. A file
edited into another plan is followed as before (``tests/test_limit_schedule.py``
pins how). With no matching copy either, nothing is guessed: buys stay held
with ``strategy_rules_unavailable`` on every tick, Operations raises it, and
the stop recorded at entry protects the position; an online tick reads no
candles and journals the fetch error. A stopped run reads only a copy that
matches its digest, in the home it runs in. Live arms, and paper arms saved
before arm numbers existed, read their file as before.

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
from krellbot import run as kb_run
from krellbot.application import alerts
from krellbot.application.paper import PaperService
from tests.test_limit_schedule import fills, record, scheduled, timed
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


def source(home) -> Path:
    (armed,) = config.load_config(home).armed
    return Path(armed.pack_path)


def kept_copy(home) -> Path:
    (armed,) = config.load_config(home).armed
    return home / "run" / "managed-exits" / f"{armed.pack_sha256}.json"


def rules_pack():
    """Buys when the close rises above its two-bar average and sells when it falls below it."""
    return fixture._pack(**MARKET, cap="50", pack_id="exits-sui")


def resting_stop(home) -> Decimal:
    (stop,) = fixture._wallet(home, "kraken")["open_orders"]
    return Decimal(stop["stop_price"])


def _replace_with_directory(path: Path) -> None:
    path.unlink()
    path.mkdir()


def _over_1_mib(path: Path) -> None:
    pack = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps({**pack, "label": "x" * (1024 * 1024)}), encoding="utf-8")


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
    assert tick(home, monkeypatch, "11", "10.6")["reason"] == "exit"
    assert fills(home) == ["buy", "sell"]


def _profit_sale(home, monkeypatch):
    arm(home, ladder(every=5))
    tick(home, monkeypatch, "10")
    source(home).unlink()
    sale = tick(home, monkeypatch, "10", "10.6")["installment"]
    assert (sale["reason"], sale["ladder"]["targets_filled"]) == ("take_profit", [1])
    assert fills(home) == ["buy", "sell"]


def _trail(home, monkeypatch):
    arm(home, trailing(every=5))
    tick(home, monkeypatch, "10")
    source(home).unlink()
    tick(home, monkeypatch, "10", "11")
    assert resting_stop(home) == Decimal("10.78")
    tick(home, monkeypatch, "10", "11", "10.7")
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


# ---- no matching copy: nothing is guessed ---------------------------------------------------------


@pytest.mark.parametrize("copy_fault", ["missing", "damaged"])
@pytest.mark.parametrize("fault", sorted(FAULTS))
def test_without_a_matching_copy_buys_stay_held_and_the_stop_recorded_at_entry_protects(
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
    path = home / "run" / "paper-kraken.json"
    wallet = json.loads(path.read_text(encoding="utf-8"))
    wallet["open_orders"] = []  # the resting stop is lost too
    path.write_text(json.dumps(wallet), encoding="utf-8")
    repaired = tick(home, monkeypatch, "10", "10")
    assert (repaired["intent_refused"], "installment" in repaired) == (UNAVAILABLE, False)
    assert repaired["stop_price_unavailable"] is True and repaired["ensure_stop_failed"] is False
    assert resting_stop(home) == recorded
    # The holding time is not known without the rules: its deadline passes and nothing is sold.
    assert tick(home, monkeypatch, "10", "10", "10")["intent_refused"] == UNAVAILABLE
    assert fills(home) == ["buy"] and resting_stop(home) == recorded
    raised = alerts.collect(home, now=fixture.NOW_S + 7200)
    assert ("intent_refused", UNAVAILABLE) in {(a.kind, a.code) for a in raised}
    assert [a.severity for a in raised if a.kind == "stop_price_unavailable"] == [alerts.SEVERITY_CRITICAL]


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
    """Records each candle request and answers with the fixture bars."""

    def __init__(self, *closes):
        self.bars = [fixture._bar(i, close) for i, close in enumerate(closes)]
        self.calls = []

    def __call__(self, venue, pair, timeframe, transport):
        self.calls.append(timeframe)
        return list(self.bars)


class _Transport:
    """Answers nothing and is never asked for a private endpoint on paper."""

    def get(self, url, headers=None):
        assert "/private/" not in url
        return {"error": [], "result": {}}

    def post(self, url, form, headers):
        raise AssertionError("a paper tick never posts")


def test_an_online_tick_reads_candles_at_the_armed_timeframe_while_the_file_is_missing(home):
    fixture._sol_like_rules(home, "kraken", "SUIUSD")
    path = home / "packs" / "four-hours.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({**rules_pack(), "timeframe": "4h"}), encoding="utf-8")
    assert kb_run.arm_pack(path, venue="kraken", mode="paper", paper_balance=Decimal(1000), home=home) == 0
    path.unlink()
    fetch = _Fetch("10", "10")
    assert cli.cmd_tick(["--venue", "kraken"], fetch=fetch, transport=_Transport()) == 0
    assert fetch.calls and set(fetch.calls) == {"4h"}


def test_an_online_tick_without_any_readable_rules_guesses_no_timeframe_and_records_the_fetch_error(home):
    fixture._sol_like_rules(home, "kraken", "SUIUSD")
    path = home / "packs" / "four-hours.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({**rules_pack(), "timeframe": "4h"}), encoding="utf-8")
    assert kb_run.arm_pack(path, venue="kraken", mode="paper", paper_balance=Decimal(1000), home=home) == 0
    FAULTS["not_utf8"](path)
    kept_copy(home).write_text("{}", encoding="utf-8")  # no longer matches the digest
    fetch = _Fetch("10", "10")
    assert cli.cmd_tick(["--venue", "kraken"], fetch=fetch, transport=_Transport()) == 1
    assert fetch.calls == []
    assert record(home)["detail"]["reason"] == "fetch_error"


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
    assert set(fetch.calls) == {"1h"}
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
