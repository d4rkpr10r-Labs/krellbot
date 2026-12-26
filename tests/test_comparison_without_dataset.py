"""A paper run no dataset covers still lists the blocks its own journal recorded, and compares nothing."""

import datetime
import json
import os
import threading

import pytest

from krellbot import config as kb_config
from krellbot.application import paper_replay_compare as compare
from krellbot.application.comparison_refusals import RefusalQuery
from krellbot.application.paper import PaperService
from krellbot.application.paper_replay_compare import CODE_TEXT, SETTINGS_UNKNOWN, UNKNOWN_CODE_TEXT
from krellbot.research.holdout_locks import HoldoutLockKey, holdout_locks_path, record_holdout_lock
from krellbot.run.protections import protection_ref
from krellbot.storage import paper_tick_evidence
from tests.test_comparison_arm_identity import _identical_ticks_from_two_runs
from tests.test_paper_vs_replay_attribution import (
    ETH_BREAKOUT,
    J10_BARS,
    J10_ROWS,
    _arm_eth,
    _build_app,
    _flat_until_entry,
    _get,
    _journal,
    _rewrite_pack,
    _session,
    _store_dataset,
    _tick,
    _tree,
)
from tests.test_scheduled_decisions import ETH_SCHEDULE

pytestmark = pytest.mark.usefixtures("fresh_keyring")
MARKET = {"venue": "coinbase", "pair": "ETH-USD"}
HOUR = 3_600_000
COOLDOWN = {
    **ETH_BREAKOUT,
    "risk": {**ETH_BREAKOUT["risk"], "protections": {"version": 1, "cooldown": {"lock_bars": 2}}},
}


def inspect(home, query=None):
    return compare.project_replay_compare(home, **MARKET, page=compare.ComparisonPage(None, 25), refusal_query=query)


def blocks(home, query=None):
    body = inspect(home, query)
    assert (body["status"], body["unavailable"]["code"]) == ("unavailable", "no_covering_dataset")
    return body["journal_refusals"]


def recorded_blocks(home, arm):
    """Ticks for J10 bars 0 to 9: a hold of each kind the journal or its evidence records, and bars that hold none."""
    ticks = _flat_until_entry(arm, intent_refused="daily_loss_limit")  # bars 0-3 decide nothing; bar 4 is held
    evidence = _tick(arm, 5, "entry")
    # Two gates on one bar: the tick names the first, as on a comparison.
    both = _tick(arm, 6, "entry", entries_paused=True, intent_refused="daily_loss_limit")
    journaled_only = _tick(arm, 7, "entry", reconcile_blocked=True)
    filled = _tick(arm, 8, "entry", entry_qty="0.1", owned_qty_after="0.1", intent_refused="daily_loss_limit")
    sale = _tick(arm, 9, "exit", owned_qty_after="1", intent_refused="stop_cancel_failed")
    for tick in (evidence, filled, sale):
        # Only an entry that did not happen can be held for reconciliation: the fill and the sale list none.
        paper_tick_evidence.save(home, tick, arm.pack_sha256, arm_id=arm.arm_id, blocked=True, reference="7999.9876")
    _journal(home, *ticks, evidence, both, journaled_only, filled, sale)


def test_a_run_no_dataset_covers_lists_its_paper_blocks_without_reading_prices_wallet_or_replay(home, monkeypatch):
    arm = _arm_eth(home)
    recorded_blocks(home, arm)
    _journal(home, _tick(arm, 10, "entry", intent_refused="private text"))

    def forbidden(*args, **kwargs):
        raise AssertionError("the journal's blocks need no wallet, candle, replay or stored backtest")

    for name in ("_wallet_fills", "_read_paper_wallet", "_replay", "_replay_range", "attach_history"):
        monkeypatch.setattr(compare, name, forbidden)
    before = _tree(home)
    result = inspect(home)
    assert _tree(home) == before
    assert (result["status"], result["unavailable"]["code"]) == ("unavailable", "no_covering_dataset")
    assert result["bars"] == [] and "comparison" not in result
    assert result["replay"] is result["counts"] is result["bar_count"] is result["dataset"] is None
    report = result["journal_refusals"]
    assert report["version"] == "1" and report["label"].startswith("This run's own paper records")
    assert report["run_sha256"] == compare._run_sha256(kb_config.load_config(home).armed[0])
    assert (report["bar_count"], report["unknown"], report["total"], report["bars"]) == (11, 0, 5, 5)
    assert report["journal"] == {"lines": 0, "files": 0}
    assert report["items"] == [
        {
            "bar_ts": J10_BARS[4],
            "source": "paper",
            "signal": "entry",
            "code": "daily_loss_limit",
            "rule": "daily_loss",
            "text": CODE_TEXT["daily_loss_limit"],
        },
        {
            "bar_ts": J10_BARS[5],
            "source": "paper",
            "signal": "entry",
            "code": "reconcile_blocked",
            "rule": "reconciliation",
            "text": CODE_TEXT["reconcile_blocked"],
        },
        {
            "bar_ts": J10_BARS[6],
            "source": "paper",
            "signal": "entry",
            "code": "entries_paused",
            "rule": "entries_paused",
            "text": CODE_TEXT["entries_paused"],
        },
        {
            "bar_ts": J10_BARS[9],
            "source": "paper",
            "signal": "exit",
            "code": "stop_cancel_failed",
            "rule": "intent_refused",
            "text": CODE_TEXT["stop_cancel_failed"],
        },
        {
            "bar_ts": J10_BARS[10],
            "source": "paper",
            "signal": "entry",
            "code": "unknown",
            "rule": "intent_refused",
            "text": UNKNOWN_CODE_TEXT,
        },
    ]
    shown = json.dumps(result)
    assert "private text" not in shown and "7999.9876" not in shown
    # The list names no comparison class or index, and an unpaged read keeps its shape.
    assert "journal_refusals" not in compare.project_replay_compare(home, **MARKET)


def test_each_journal_block_reads_as_the_comparison_lists_paper_once_its_candles_arrive(home):
    arm = _arm_eth(home, COOLDOWN)
    recorded_blocks(home, arm)
    rules = COOLDOWN["risk"]["protections"]
    checked = _tick(arm, 10, "entry", intent_refused="cooldown", protection_ref=protection_ref(arm, rules))
    unchecked = _tick(arm, 11, "entry", intent_refused="cooldown")
    _journal(home, checked, unchecked)
    journal = blocks(home)
    _store_dataset(home, J10_ROWS)
    compared = inspect(home, RefusalQuery(source="paper"))
    assert compared["status"] == "compared"
    listed = compared["comparison"]["refusals"]
    assert [{k: v for k, v in item.items() if k not in ("index", "class")} for item in listed["items"]] == journal[
        "items"
    ]
    assert listed["facets"] == journal["facets"] and listed["total"] == journal["total"]
    assert journal["run_sha256"] == compared["comparison"]["run_sha256"]
    texts = {item["bar_ts"]: item["text"] for item in journal["items"]}
    assert texts[J10_BARS[10]].endswith("on the bar each trade closed on and the next 2 bars.")
    assert texts[J10_BARS[11]] == CODE_TEXT["cooldown"] + " " + SETTINGS_UNKNOWN


def test_unknown_unreadable_and_unfilled_ticks_are_never_listed_as_blocks(home):
    first = _arm_eth(home)
    assert PaperService(home).disarm(**MARKET).ok
    arm = _arm_eth(home)
    boundary = _tick(first, 0, "entry", entries_paused=True)
    boundary["ts"] = arm.armed_at_ts  # the earlier run may have journaled it in this run's first second
    duplicate = _tick(arm, 1, "entry", entries_blocked=True)
    malformed = _tick(arm, 2, "entry", intent_refused="minimum_not_met", entry_qty="bad")
    unfilled = _tick(arm, 4, "entry")  # nothing sent and no gate recorded: not a block
    filled = _tick(arm, 5, "entry", entry_qty="0.1", owned_qty_after="0.1", intent_refused="daily_loss_limit")
    _journal(home, boundary, duplicate, duplicate, malformed, unfilled, filled)
    report = blocks(home)
    assert (report["bar_count"], report["unknown"], report["total"], report["items"]) == (5, 3, 0, [])
    assert report["facets"]["code"] == {}


@pytest.mark.parametrize("current_writes", [True, False], ids=["record-names-this-run", "record-names-the-earlier-run"])
def test_two_runs_in_one_second_leave_their_shared_bar_unknown(home, monkeypatch, current_writes):
    _identical_ticks_from_two_runs(home, monkeypatch, current_writes=current_writes)
    before = _tree(home)
    result = inspect(home)
    assert _tree(home) == before
    assert result["window"]["paper_ticks"] == 2 and "comparison" not in result
    report = result["journal_refusals"]
    assert (report["bar_count"], report["unknown"], report["total"], report["items"]) == (1, 1, 0, [])
    assert "entries_paused" not in json.dumps(result)


def test_the_list_stays_one_page_of_twenty_whatever_the_run_length_and_follows_its_filters(home):
    arm = _arm_eth(home)
    ticks = []
    for i in range(400):
        held = {"entries_paused": True} if i % 8 == 0 else {"kill_switch": True} if i % 8 == 1 else {}
        tick = _tick(arm, 0, "entry", **held)
        tick["ts"], tick["bar_ts"] = arm.armed_at_ts + i + 1, J10_BARS[0] + i * HOUR
        ticks.append(tick)
    ticks.append({**_tick(arm, 0, "exit", owned_qty_after="1", exits_pending=True), "bar_ts": J10_BARS[0] + 400 * HOUR})
    _journal(home, *ticks)
    every = blocks(home)
    assert (every["bar_count"], every["total"], every["bars"], every["matching"]) == (401, 101, 101, 101)
    assert len(every["items"]) == 20 and every["page"] == {"start": 0, "limit": 20, "previous": None, "next": 20}
    assert every["facets"]["code"] == {"entries_paused": 50, "exits_pending": 1, "kill_switch": 50}
    later = blocks(home, RefusalQuery(code="kill_switch", start=40))
    assert later["filter"] == {"source": None, "signal": None, "code": "kill_switch"}
    assert later["matching"] == 50 and later["page"]["next"] is None and len(later["items"]) == 10
    assert {item["code"] for item in later["items"]} == {"kill_switch"}
    (sale,) = blocks(home, RefusalQuery(signal="exit"))["items"]
    assert (sale["code"], sale["bar_ts"]) == ("exits_pending", J10_BARS[0] + 400 * HOUR)
    assert blocks(home, RefusalQuery(source="replay"))["items"] == []


def test_a_damaged_journal_line_is_counted_beside_the_list(home):
    arm = _arm_eth(home)
    _journal(home, *_flat_until_entry(arm, entries_paused=True))
    month = datetime.datetime.fromtimestamp(arm.armed_at_ts, tz=datetime.timezone.utc).strftime("%Y-%m")
    with (home / "journal" / f"{month}.jsonl").open("a", encoding="utf-8") as fh:
        fh.write("{not json\n")
    report = blocks(home)
    assert report["journal"] == {"lines": 1, "files": 0} and report["total"] == 1


def lock(home, holdout):
    key = HoldoutLockKey(strategy_id=ETH_BREAKOUT["id"], tf="1h", **MARKET)
    record_holdout_lock(
        home,
        key,
        holdout_from_ms=holdout[0],
        holdout_to_ms=holdout[1],
        locked_at="2026-03-01T00:00:00Z",
        job_id="fixture-job",
        run_id=None,
    )


def _store(home, body):
    holdout_locks_path(home).parent.mkdir(parents=True, exist_ok=True)
    holdout_locks_path(home).write_text(body, encoding="utf-8")


@pytest.mark.parametrize(
    ("dataset", "seed", "code", "withheld"),
    [
        pytest.param(True, lambda home: lock(home, (J10_BARS[3], J10_BARS[4])), "holdout_locked", None, id="dataset"),
        pytest.param(False, lambda home: lock(home, (J10_BARS[3], J10_BARS[4])), None, "holdout_locked", id="locked"),
        pytest.param(False, lambda home: lock(home, (J10_BARS[4], J10_BARS[4])), None, "holdout_locked", id="held bar"),
        pytest.param(False, lambda home: _store(home, "{damaged"), None, "holdout_unreadable", id="damaged store"),
        # Nested past the recursion limit, the store raises RecursionError, not the store's own refusal.
        pytest.param(False, lambda home: _store(home, "[" * 100_000), None, "holdout_unreadable", id="deep store"),
    ],
)
def test_a_locked_holdout_keeps_every_journal_block_hidden_and_says_why(home, dataset, seed, code, withheld):
    arm = _arm_eth(home)
    _journal(home, *_flat_until_entry(arm, intent_refused="daily_loss_limit"))
    if dataset:
        _store_dataset(home, J10_ROWS)
    seed(home)
    result = inspect(home)
    assert result["unavailable"]["code"] == (code or "no_covering_dataset")
    assert "journal_refusals" not in result and "comparison" not in result
    assert "daily_loss_limit" not in json.dumps(result)
    # Only which of the two: no bar, count or decision.
    assert result.get("journal_withheld") == withheld
    unpaged = compare.project_replay_compare(home, **MARKET)
    assert "journal_withheld" not in unpaged and "journal_refusals" not in unpaged


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="named pipes are not available here")
def test_a_pipe_at_the_holdout_store_keeps_the_notice_without_waiting_on_it(home):
    arm = _arm_eth(home)
    _journal(home, *_flat_until_entry(arm, intent_refused="daily_loss_limit"))
    path = holdout_locks_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    os.mkfifo(path)
    answers = []
    reader = threading.Thread(target=lambda: answers.append(inspect(home)), daemon=True)
    reader.start()
    reader.join(timeout=30)
    waited = reader.is_alive()
    if waited:
        # Opened without waiting for a reader, the write end frees a read blocked on the pipe, so the test can end.
        os.close(os.open(path, os.O_WRONLY | os.O_NONBLOCK))
        reader.join()
    assert not waited, "the read waited on the pipe"
    assert answers[0]["unavailable"]["code"] == "no_covering_dataset"
    assert answers[0]["journal_withheld"] == "holdout_unreadable" and "journal_refusals" not in answers[0]


def test_a_holdout_outside_the_run_leaves_the_list_shown(home):
    arm = _arm_eth(home)
    _journal(home, *_flat_until_entry(arm, intent_refused="daily_loss_limit"))
    lock(home, (J10_BARS[0] - 10 * HOUR, J10_BARS[0] - HOUR))
    assert [item["code"] for item in blocks(home)["items"]] == ["daily_loss_limit"]


def _no_ticks(home):
    _arm_eth(home)


def _timeframe(home):
    arm = _arm_eth(home)
    _journal(home, *_flat_until_entry(arm, entries_paused=True))
    _rewrite_pack(home, json.dumps({**ETH_BREAKOUT, "timeframe": "15m"}).encode())


def _invalid_pack(home):
    arm = _arm_eth(home)
    _journal(home, *_flat_until_entry(arm, entries_paused=True))
    _rewrite_pack(home, json.dumps({**ETH_BREAKOUT, "risk": {"max_account_pct": 0}}).encode())


def _scheduled(home):
    arm = _arm_eth(home, ETH_SCHEDULE)
    _journal(home, *_flat_until_entry(arm, entries_paused=True))


@pytest.mark.parametrize(
    ("seed", "code"),
    [
        pytest.param(_no_ticks, "no_ticks_since_arm", id="no tick since the arm"),
        pytest.param(_timeframe, "replay_refused", id="unsupported timeframe"),
        pytest.param(_invalid_pack, "replay_refused", id="pack the backtest refuses"),
        pytest.param(_scheduled, "scheduled_plan", id="scheduled plan"),
    ],
)
def test_every_other_reason_keeps_its_answer_without_a_journal_list(home, seed, code):
    seed(home)
    result = inspect(home)
    assert result["unavailable"]["code"] == code
    assert "journal_refusals" not in result and "journal_withheld" not in result


def test_the_route_serves_the_list_behind_the_session_gate_and_its_filters(home):
    arm = _arm_eth(home)
    recorded_blocks(home, arm)
    app = _build_app(home)
    url = "/api/v1/paper/replay-compare?venue=coinbase&pair=ETH-USD&start=first&limit=25"
    assert _get(app, url, session=None)[0] in (401, 403)
    session = _session(app)
    status, body = _get(app, url + "&refusal_signal=exit", session=session)
    assert status == 200 and body["unavailable"]["code"] == "no_covering_dataset"
    assert [item["code"] for item in body["journal_refusals"]["items"]] == ["stop_cancel_failed"]
    status, body = _get(app, url.split("&start")[0], session=session)
    assert status == 200 and "journal_refusals" not in body
    status, body = _get(app, url.split("&start")[0] + "&refusal_signal=exit", session=session)
    assert status == 400 and body["code"] == "invalid_refusal_filter"
