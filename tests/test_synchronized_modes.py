"""A stored backtest shares the paged comparison's bar times with paper and replay.

The third lane is the linked research run's stored ``research.backtest`` job, joined on exact bar
time. Its settings sit beside the replay's, so a difference shows. A bar its evidence cannot vouch
for reads unknown, and so does a fill its archive cannot prove absent. The lane never breaks the
comparison, and nothing is written.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from krellbot.api.jobs import JobManager
from krellbot.application import comparison_history
from krellbot.application.paper_replay_compare import ComparisonPage, project_replay_compare
from tests.test_ns06_jobs import _bootstrap_session, _build_app, _submit_job
from tests.test_paper_vs_replay_attribution import (
    BAR_KEYS,
    DAY_MS,
    HEADER,
    HOUR_MS,
    J10_BARS,
    J10_HISTORY_ROWS,
    J10_ROWS,
    _arm_eth,
    _catalog_dataset,
    _eth_engine_run,
    _get,
    _store_dataset,
    _tick_engine,
    _tree,
)
from tests.test_research_run_identity import _wait_state

pytestmark = pytest.mark.usefixtures("fresh_keyring")

URL = "/api/v1/paper/replay-compare?venue=coinbase&pair=ETH-USD&start=first&limit=25"
BUY_5 = {"side": "buy", "price": "3051.5650200", "qty": "1.06858924", "is_stop": False}
STOP_11 = {"side": "sell", "price": "2652.4031350", "qty": "1.06858924", "is_stop": True}


def _backtest(app, csrf: str, session: str, pack_path: str, dataset_id: str = "j10-eth", **request) -> str:
    """Run one research.backtest of the armed pack on a catalogued dataset; its job id."""
    payload = {"kind": "research.backtest", "pack_path": pack_path, "dataset_id": dataset_id, **request}
    status, job = _submit_job(app, csrf, session, payload)
    assert status in (200, 201, 202), job
    _wait_state(app, csrf, session, job["id"], "succeeded", timeout=30)
    return job["id"]


def _with_backtest(home: Path, **request) -> tuple[object, str, str, str]:
    """The engine's paper ETH day, its 24 bars catalogued, and one backtest of them; ``(app, csrf, session, job)``."""
    armed = _eth_engine_run(home)
    _catalog_dataset(home, J10_ROWS, "j10-eth")
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    return app, csrf, session, _backtest(app, csrf, session, armed.pack_path, **request)


def _page(app, session: str, url: str = URL) -> dict:
    status, body = _get(app, url, session=session)
    assert status == 200, body
    return body


def _row(body: dict, index: int) -> dict:
    """The listed row of the J10 bar ``index``, found by its time."""
    return next(row for row in body["bars"] if row["bar_ts"] == J10_BARS[index])


def _settings(body: dict) -> dict[str, dict]:
    return {row["name"]: row for row in body["comparison"]["backtest"]["settings"]}


def _restart(home: Path) -> tuple[object, str]:
    app = _build_app(home)
    return app, _bootstrap_session(app)[1]


def _same(body: dict) -> list[str]:
    """The settings that do not read the same as the replay's."""
    return [row["name"] for row in body["comparison"]["backtest"]["settings"] if row["same"] is not True]


def test_a_stored_backtest_shares_bar_times_with_paper_and_replay(home: Path) -> None:
    app, _csrf, session, _job = _with_backtest(home)
    before = _tree(home)
    body = _page(app, session)
    lane = body["comparison"]["backtest"]
    assert lane["status"] == "shown" and lane["reason"] is None and lane["fills_complete"] is True
    assert all(row["backtest"] is not None for row in body["bars"])
    # Bar 10: all three decide exit; paper is already flat and the replay still long.
    ten = _row(body, 10)
    assert ten["backtest"] == {"signal": "exit", "fills": []}
    assert ten["paper"]["position"] == "flat" and ten["replay"]["position"] == "long"
    assert body["comparison"]["first_divergence"]["index"] == 10
    # Bar 5: the run's and the replay's entries fill on the bar they executed, at one price.
    five = _row(body, 5)
    assert five["backtest"] == {"signal": "entry", "fills": [BUY_5]}
    replay = [(m["price"], m["qty"]) for m in five["markers"] if m["source"] == "replay" and m["kind"] == "fill"]
    assert replay == [("3051.5650200", "0.10685892")]
    assert _row(body, 11)["backtest"] == {"signal": "exit", "fills": [STOP_11]}
    # The sizes differ by ten because the run started with ten times the cash, and the lane says so.
    settings = _settings(body)
    assert settings["starting_cash"] == {"name": "starting_cash", "backtest": "10000", "replay": "1000", "same": False}
    assert _same(body) == ["starting_cash"]
    # The run and the replay both evaluate and trade from bar 0, and the run covers every listed bar.
    assert settings["first_evaluated_ms"]["backtest"] == settings["first_traded_ms"]["replay"] == J10_BARS[0]
    assert lane["last_bar_ms"] == J10_BARS[-1]
    # The latest-bar view keeps its shape, and nothing was written.
    status, legacy = _get(app, "/api/v1/paper/replay-compare?venue=coinbase&pair=ETH-USD", session=session)
    assert status == 200 and "comparison" not in legacy
    assert all(set(row) == BAR_KEYS for row in legacy["bars"])
    assert _tree(home) == before


def test_a_run_that_starts_elsewhere_than_the_replay_is_never_called_the_same(home: Path) -> None:
    rows = J10_HISTORY_ROWS + J10_ROWS
    armed = _arm_eth(home)
    for index in range(len(J10_ROWS)):
        # The tick reads the day before too, so the replay evaluates it as history and trades none of it.
        _tick_engine(home, "coinbase", HEADER, rows[: len(J10_HISTORY_ROWS) + index + 1])
    _catalog_dataset(home, rows, "j10-history")
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    # A run from the first compared bar has no history: its indicators warm up on bars the replay trades.
    _backtest(app, csrf, session, armed.pack_path, "j10-history", from_ms=J10_BARS[0], starting_cash="1000")
    body = _page(app, session)
    assert _same(body) == ["first_evaluated_ms"]
    assert _settings(body)["first_evaluated_ms"] == {
        "name": "first_evaluated_ms",
        "backtest": J10_BARS[0],
        "replay": J10_BARS[0] - DAY_MS,
        "same": False,
    }
    assert (_row(body, 0)["backtest"]["signal"], _row(body, 0)["replay"]["signal"]) == ("warmup", "exit")
    # A run of the whole dataset evaluates the replay's history, and trades it too.
    _backtest(app, csrf, session, armed.pack_path, "j10-history", starting_cash="1000")
    body = _page(app, session)
    assert _same(body) == ["first_traded_ms"]
    assert _settings(body)["first_traded_ms"] == {
        "name": "first_traded_ms",
        "backtest": J10_BARS[0] - DAY_MS,
        "replay": J10_BARS[0],
        "same": False,
    }


def test_where_a_run_ends_changes_no_bar_before_its_end(home: Path) -> None:
    armed = _eth_engine_run(home)
    # The dataset runs on past the paper day. A later end changes no earlier bar.
    later = [f"{int(row.split(',')[0]) + DAY_MS},{row.split(',', 1)[1]}" for row in J10_ROWS[:6]]
    _catalog_dataset(home, J10_ROWS + later, "j10-eth")
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    _backtest(app, csrf, session, armed.pack_path, starting_cash="1000")
    body = _page(app, session)
    assert _same(body) == [] and body["comparison"]["backtest"]["last_bar_ms"] == J10_BARS[0] + DAY_MS + 5 * HOUR_MS
    assert all(row["backtest"] is not None for row in body["bars"])
    # A run that ends at bar 15 has no bar after it and changes none before it.
    _backtest(app, csrf, session, armed.pack_path, to_ms=J10_BARS[15], starting_cash="1000")
    body = _page(app, session)
    assert _same(body) == [] and body["comparison"]["backtest"]["last_bar_ms"] == J10_BARS[15]
    assert [_row(body, index)["backtest"] is None for index in range(24)] == [False] * 16 + [True] * 8
    assert _row(body, 5)["backtest"]["fills"] == [{**BUY_5, "qty": "0.10685892"}]
    assert _row(body, 11)["backtest"]["fills"] == [{**STOP_11, "qty": "0.10685892"}]


def test_two_jobs_of_one_run_in_one_second_read_the_same_after_a_restart(home: Path, monkeypatch) -> None:
    from krellbot.api import jobs as jobs_module

    ids = iter(["b" * 16, "a" * 16])
    monkeypatch.setattr(jobs_module, "_new_job_id", lambda: next(ids))
    monkeypatch.setattr(jobs_module, "_now_iso", lambda: "2026-12-25T05:00:00Z")
    app, csrf, session, _first = _with_backtest(home)
    _backtest(app, csrf, session, str(home / "eth-breakout.json"), starting_cash="1000")
    # Created in one second, so the larger job id is read: here the first one, at research's default cash.
    assert _settings(_page(app, session))["starting_cash"]["backtest"] == "10000"
    restarted, session = _restart(home)
    assert _settings(_page(restarted, session))["starting_cash"]["backtest"] == "10000"


def test_the_lane_reads_the_same_after_a_restart(home: Path) -> None:
    app, _csrf, session, _job = _with_backtest(home)
    first = _page(app, session)
    restarted, session = _restart(home)
    again = _page(restarted, session)
    assert again["comparison"]["backtest"] == first["comparison"]["backtest"]
    assert [row["backtest"] for row in again["bars"]] == [row["backtest"] for row in first["bars"]]
    assert _row(again, 5)["backtest"]["fills"] == [BUY_5]


def test_the_newest_job_of_the_linked_run_is_read_with_its_own_cash(home: Path, monkeypatch) -> None:
    from krellbot.api import jobs as jobs_module

    monkeypatch.setattr(jobs_module, "_now_iso", lambda: "2026-12-25T05:00:00Z")
    app, csrf, session, _job = _with_backtest(home)
    pack_path = str(home / "eth-breakout.json")
    # Cash is no input of the run id, so both jobs are one run; the one created later is read.
    monkeypatch.setattr(jobs_module, "_now_iso", lambda: "2026-12-25T05:00:01Z")
    _backtest(app, csrf, session, pack_path, starting_cash="1000.00")
    body = _page(app, session)
    # Cash compares by value, however each side writes it.
    assert _settings(body)["starting_cash"] == {
        "name": "starting_cash",
        "backtest": "1000.00",
        "replay": "1000",
        "same": True,
    }
    # At the replay's cash the run buys the replay's quantity.
    assert _row(body, 5)["backtest"]["fills"] == [{**BUY_5, "qty": "0.10685892"}]


def _side_car(home: Path, folder: str, job: str) -> Path:
    return home / folder / f"{job}.json"


def _edit(path: Path, change) -> None:
    payload = json.loads(path.read_text(encoding="utf-8"))
    change(payload)
    path.write_text(json.dumps(payload), encoding="utf-8")


def _no_fills(home: Path, job: str) -> None:
    _side_car(home, "research-fills", job).unlink()


def _no_costs(home: Path, job: str) -> None:
    _side_car(home, "research-costs", job).unlink()


def _recounted(home: Path, job: str) -> None:
    _edit(_side_car(home, "research-costs", job), lambda costs: costs.update(fill_count=costs["fill_count"] + 1))


def _foreign_costs(home: Path, job: str) -> None:
    _edit(_side_car(home, "research-costs", job), lambda costs: costs.update(receipt_canonical_sha256="0" * 64))


def _bar_11_dropped(home: Path, job: str) -> None:
    _edit(_side_car(home, "research-fills", job), lambda fills: fills["fills"].pop(str(J10_BARS[11])))


def _foreign_fills(home: Path, job: str) -> None:
    _edit(_side_car(home, "research-fills", job), lambda fills: fills.update(job_id="another-job"))


def _repeated_bar(home: Path, job: str) -> None:
    path = _side_car(home, "research-fills", job)
    text = path.read_text(encoding="utf-8")
    first = f'"{J10_BARS[5]}": '
    assert text.count(first) == 1
    # The same bar twice: JSON keeps the later one, so neither is trusted.
    path.write_text(text.replace(first, f'"{J10_BARS[5]}": [], ' + first), encoding="utf-8")


def _padded_key(home: Path, job: str) -> None:
    # "05" and "5" would name one bar: only an int's own digits are a bar time.
    _edit(
        _side_car(home, "research-fills", job),
        lambda fills: fills["fills"].update({"0" + str(J10_BARS[5]): fills["fills"].pop(str(J10_BARS[5]))}),
    )


def _overflowing_price(home: Path, job: str) -> None:
    _edit(
        _side_car(home, "research-fills", job),
        lambda fills: fills["fills"][str(J10_BARS[5])][0].update(price="1" + "0" * 400),
    )


def _oversized(home: Path, job: str, monkeypatch) -> None:
    monkeypatch.setattr(
        comparison_history, "FILLS_MAX_BYTES", _side_car(home, "research-fills", job).stat().st_size - 1
    )


# (damage, bar 5's fills, bar 10's fills, bar 11's fills, the run's starting cash)
FILL_DAMAGE = [
    (_no_fills, None, None, None, "10000"),
    (_foreign_fills, None, None, None, "10000"),
    (_repeated_bar, None, None, None, "10000"),
    (_padded_key, None, None, None, "10000"),
    (_overflowing_price, None, None, None, "10000"),
    (_oversized, None, None, None, "10000"),
    (_bar_11_dropped, [BUY_5], None, None, "10000"),
    (_recounted, [BUY_5], None, [STOP_11], "10000"),
    (_no_costs, [BUY_5], None, [STOP_11], None),
    (_foreign_costs, [BUY_5], None, [STOP_11], None),
]


@pytest.mark.parametrize(
    ("damage", "five", "ten", "eleven", "cash"), FILL_DAMAGE, ids=[case[0].__name__.strip("_") for case in FILL_DAMAGE]
)
def test_a_missing_fill_reads_unknown_unless_the_archive_is_provably_complete(
    home: Path, monkeypatch, damage, five, ten, eleven, cash
) -> None:
    app, _csrf, session, job = _with_backtest(home)
    if damage is _oversized:
        damage(home, job, monkeypatch)
    else:
        damage(home, job)
    body = _page(app, session)
    lane = body["comparison"]["backtest"]
    assert lane["status"] == "shown" and lane["fills_complete"] is False
    # The decisions still read; only what the archive cannot vouch for is unknown, never "no fill".
    assert [_row(body, index)["backtest"]["signal"] for index in (5, 10, 11)] == ["entry", "exit", "exit"]
    assert [_row(body, index)["backtest"]["fills"] for index in (5, 10, 11)] == [five, ten, eleven]
    assert _settings(body)["starting_cash"]["backtest"] == cash
    assert _settings(body)["starting_cash"]["same"] is (None if cash is None else False)
    assert "1" + "0" * 400 not in json.dumps(body)


def _trace_row(index: int):
    def pick(trace: list) -> dict:
        return next(row for row in trace if row.get("bar_ts") == J10_BARS[index])

    return pick


def _string_time(trace: list) -> None:
    _trace_row(10)(trace)["bar_ts"] = str(J10_BARS[10])


def _null_time(trace: list) -> None:
    _trace_row(10)(trace)["bar_ts"] = None


def _repeated_time(trace: list) -> None:
    trace.append({**_trace_row(10)(trace), "target": {"long": True, "stop_price": 1.0, "reason": "entry"}})


def _missing_bar(trace: list) -> None:
    trace.remove(_trace_row(10)(trace))


def _other_candle(trace: list) -> None:
    _trace_row(10)(trace)["input"]["close"] = 123.0


def _other_candle_time(trace: list) -> None:
    _trace_row(10)(trace)["input"]["ts_ms"] = J10_BARS[10] + HOUR_MS


def _unknown_reason(trace: list) -> None:
    _trace_row(10)(trace)["target"]["reason"] = "/private/note"


def _overflowing_number(trace: list) -> None:
    _trace_row(10)(trace)["input"]["open"] = 10**400


@pytest.mark.parametrize(
    "damage",
    [
        _string_time,
        _null_time,
        _repeated_time,
        _missing_bar,
        _other_candle,
        _other_candle_time,
        _unknown_reason,
        _overflowing_number,
    ],
)
def test_a_bar_the_stored_trace_cannot_vouch_for_stays_unknown(home: Path, damage) -> None:
    _app, _csrf, _session, job = _with_backtest(home)
    # A damaged job file, restored as the workstation starts.
    _edit(home / "research-jobs" / f"{job}.json", lambda stored: damage(stored["result"]["trace"]))
    app, session = _restart(home)
    body = _page(app, session)
    assert body["comparison"]["backtest"]["status"] == "shown"
    assert _row(body, 10)["backtest"] is None
    # Nothing joins by position: the bars around it keep their own times.
    assert _row(body, 9)["backtest"] == {"signal": "entry", "fills": []}
    assert _row(body, 11)["backtest"] == {"signal": "exit", "fills": [STOP_11]}
    assert "/private/note" not in json.dumps(body)
    assert body["comparison"]["first_divergence"]["index"] == 10


def _last_row_dropped(trace: list) -> None:
    trace.pop()


def _first_time_as_text(trace: list) -> None:
    trace[0]["bar_ts"] = str(trace[0]["bar_ts"])


@pytest.mark.parametrize("damage", [_last_row_dropped, _first_time_as_text])
def test_a_run_whose_trace_and_coverage_disagree_on_its_ends_names_no_ends(home: Path, damage) -> None:
    _app, _csrf, _session, job = _with_backtest(home)
    _edit(home / "research-jobs" / f"{job}.json", lambda stored: damage(stored["result"]["trace"]))
    app, session = _restart(home)
    body = _page(app, session)
    # Its coverage record still names bars 0 and 23: where the run starts and ends is unknown, never moved.
    assert body["comparison"]["backtest"]["last_bar_ms"] is None
    assert [_settings(body)[name]["same"] for name in ("first_evaluated_ms", "first_traded_ms")] == [None, None]
    assert _row(body, 11)["backtest"] == {"signal": "exit", "fills": [STOP_11]}


def test_without_a_research_run_the_lane_says_so(home: Path) -> None:
    _eth_engine_run(home)
    _store_dataset(home, J10_ROWS)
    app, session = _restart(home)
    body = _page(app, session)
    assert body["research_run"] is None
    assert body["comparison"]["backtest"] == {
        "status": "unavailable",
        "reason": "no_research_run",
        "fills_complete": False,
        "settings": [],
        "last_bar_ms": None,
    }
    assert all(row["backtest"] is None for row in body["bars"])
    assert body["comparison"]["first_divergence"]["index"] == 10


def test_a_run_on_other_data_is_never_joined(home: Path) -> None:
    armed = _eth_engine_run(home)
    _store_dataset(home, J10_ROWS)
    # The run scored only the first twelve bars: another dataset, which cannot cover the paper run.
    _catalog_dataset(home, J10_ROWS[:12], "j10-head")
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    _backtest(app, csrf, session, armed.pack_path, dataset_id="j10-head")
    body = _page(app, session)
    assert body["research_run"]["same_dataset"] is False
    assert body["comparison"]["backtest"]["reason"] == "other_dataset"
    assert all(row["backtest"] is None for row in body["bars"])


def test_a_stored_run_that_fails_its_checks_leaves_the_comparison_as_it_is(home: Path) -> None:
    app, _csrf, session, job = _with_backtest(home)
    shown = _page(app, session)
    # A receipt changed in the job file no longer matches the digest its run record holds.
    _edit(
        home / "research-jobs" / f"{job}.json",
        lambda stored: stored["result"]["legacy_receipt"]["metrics"].update(trade_count=7),
    )
    app, session = _restart(home)
    body = _page(app, session)
    assert body["comparison"]["backtest"]["status"] == "unavailable"
    assert body["comparison"]["backtest"]["reason"] == "unverified"
    assert all(row["backtest"] is None for row in body["bars"])
    for row in (*shown["bars"], *body["bars"]):
        row.pop("backtest")
    shown["comparison"].pop("backtest")
    body["comparison"].pop("backtest")
    assert body == shown


def test_a_lane_that_cannot_be_read_leaves_the_comparison_as_it_is(home: Path, monkeypatch) -> None:
    app, _csrf, session, _job = _with_backtest(home)

    def broken(self, run_id):
        raise RuntimeError("side-car changed while read")

    monkeypatch.setattr(JobManager, "stored_backtest", broken)
    body = _page(app, session)
    assert body["status"] == "compared" and body["comparison"]["first_divergence"]["index"] == 10
    assert body["comparison"]["backtest"]["reason"] == "unreadable"
    assert all(row["backtest"] is None for row in body["bars"])
    assert "side-car changed" not in json.dumps(body)


def test_a_bar_inside_the_runs_declared_holdout_is_never_shown(home: Path) -> None:
    app, _csrf, _session, _job = _with_backtest(home)
    jobs = app.state.krellbot.jobs

    def declared(run_id):
        # As a confirmation run's would: its trace scores the bars its holdout declares.
        stored = jobs.stored_backtest(run_id)
        return {**stored, "inputs": {**stored["inputs"], "holdout_from_ms": J10_BARS[4], "holdout_to_ms": J10_BARS[6]}}

    body = project_replay_compare(
        home,
        venue="coinbase",
        pair="ETH-USD",
        page=ComparisonPage(0, 24),
        read_runs=jobs.run_evidence,
        read_history=declared,
    )
    assert [_row(body, index)["backtest"] for index in (4, 5, 6)] == [None, None, None]
    assert _row(body, 3)["backtest"] == {"signal": "exit", "fills": []}
    assert _row(body, 7)["backtest"]["signal"] == "entry"


def test_a_locked_holdout_keeps_the_lane_closed(home: Path) -> None:
    armed = _eth_engine_run(home)
    _catalog_dataset(home, J10_ROWS, "j10-eth")
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    # The run scores bars 0 to 15 and locks 16 to 23 as its holdout.
    _backtest(
        app,
        csrf,
        session,
        armed.pack_path,
        from_ms=J10_BARS[0],
        to_ms=J10_BARS[15],
        holdout_from_ms=J10_BARS[16],
        holdout_to_ms=J10_BARS[23],
    )
    body = _page(app, session)
    assert body["status"] == "unavailable" and body["unavailable"]["code"] == "holdout_locked"
    assert body["bars"] == [] and "comparison" not in body
