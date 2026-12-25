"""The strategy review decision log: an operator's decisions about one paper strategy, and what they rested on.

``GET /api/v1/paper/strategy-review`` shows what the paper run's comparison
shows now as ``evidence`` (the linked run's stored backtest as expected, the
counts since the arm as observed), the digest of that evidence and the
decisions recorded on this pack revision. ``POST`` appends keep, pause entries
or retire with a reason. The contract pinned here:

  1. A decision is one fsynced line in a private, append-only log keyed by the
     armed venue, pair and canonical pack digest. It holds the time, the reason
     and the evidence, recomputed before it is written. Nothing else changes:
     the paper run is not paused, stopped or re-armed.
  2. The history stays shown when the comparison cannot run, with the evidence
     null and the comparison's own reason; recording then is refused.
  3. Expected is the linked run's stored backtest, exactly as its receipt says,
     or unknown with the Backtest lane's reason, never an error. The run id is
     kept whenever a stored record of it recomputes.
  4. A decision on evidence that changed since it was read is refused, and so
     is one while another is being written. The same decision sent twice adds
     one line. A paper tick and a decision never wait on each other.
  5. A cut-off last line is never shown and is replaced by the next decision.
     A damaged log shows the lines that check out, marked; an unreadable log
     shows none and a full one all of them. None of them takes a decision,
     each says how to start again, and the file is left as it is.
  6. Reasons are checked, never echoed, and never leave the log for the
     journal, diagnostics or the pack export. A home backup copies the log, so
     a reason that looks like a key is refused.
  7. Writes keep the loopback, session, origin and CSRF checks before the body
     is read, a body limit, and the read-only Tailscale refusal.

Every candle is synthetic fixture data, every fill a local paper simulation,
and every backtest figure a replay: none of it is live results or market
performance.
"""

from __future__ import annotations

import io
import json
import os
import shutil
import tarfile
from pathlib import Path

import pytest

from krellbot import config as kb_config
from krellbot.api.jobs import JobManager
from krellbot.application import strategy_review
from krellbot.application.paper import PaperService
from krellbot.application.paper_replay_compare import CLASSES, UNAVAILABLE_MESSAGES, _unavailable
from krellbot.backtest.receipt import pack_sha256 as receipt_pack_sha256
from krellbot.run.lock import TickLock
from krellbot.storage import home_backup
from krellbot.strategy_ir.v1 import strip_editor
from tests.test_ns06_api import TEST_PORT, asgi_call
from tests.test_ns06_jobs import _auth_headers, _bootstrap_session, _build_app, _submit_job
from tests.test_paper_run_fills_route import ETH_BREAKOUT
from tests.test_paper_vs_replay_attribution import (
    HEADER,
    HOUR_MS,
    J10_BARS,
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
from tests.test_synchronized_modes import _backtest, _page, _restart, _settings, _with_backtest

pytestmark = pytest.mark.usefixtures("fresh_keyring")

ROUTE = "/api/v1/paper/strategy-review"
QUERY = ROUTE + "?venue=coinbase&pair=ETH-USD"
REASON = "Paper trails the backtest by one gap; keep watching."
REFUSAL_KEYS = {"schema_version", "code", "message"}
ETH_PACK_SHA = receipt_pack_sha256(strip_editor(ETH_BREAKOUT))
LOG_FILE = f"strategy-reviews/coinbase-ETH-USD-{ETH_PACK_SHA}.jsonl"


def _review(app, session: str, path: str = QUERY) -> dict:
    status, body = _get(app, path, session=session)
    assert status == 200, body
    return body


def _post(app, csrf: str, session: str, payload, *, headers=None, content_type="application/json", path=ROUTE):
    raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
    sent = [("Host", f"127.0.0.1:{TEST_PORT}"), ("Content-Type", content_type)]
    sent += _auth_headers(csrf, session) if headers is None else headers
    status, flat, out, _cookies = asgi_call(app, method="POST", path=path, body=raw, headers=sent)
    assert [v for k, v in flat if k.lower() == "cache-control"] == ["no-store"] or status == 403
    return status, json.loads(out)


def _decision(review: dict, decision: str = "keep", reason: str = REASON) -> dict:
    return {
        "venue": "coinbase",
        "pair": "ETH-USD",
        "review_key": review["review_key"],
        "decision": decision,
        "reason": reason,
    }


def _decide(app, csrf: str, session: str, review: dict, decision: str = "keep", reason: str = REASON):
    return _post(app, csrf, session, _decision(review, decision, reason))


def _log(home: Path) -> Path:
    return home / LOG_FILE


def _refused(status: int, body: dict, expected_status: int, code: str) -> None:
    assert (status, body["code"]) == (expected_status, code), body
    assert set(body) == REFUSAL_KEYS


def _summary(app, job: str, *, same_dataset: bool = True) -> dict:
    """What the review must show as expected: the job's own stored receipt."""
    receipt = app.state.krellbot.jobs._jobs[job].result["legacy_receipt"]
    metrics = receipt["metrics"]
    return {
        "from": receipt["from"],
        "to": receipt["to"],
        "same_dataset": same_dataset,
        "trade_count": metrics["trade_count"],
        "total_return_pct": metrics["total_return_pct"],
        "max_drawdown_pct": metrics["max_drawdown_pct"],
    }


def _partial_run(home: Path, bars: int) -> tuple[object, str, str, kb_config.ArmedPack]:
    """The engine's paper ETH run over its first ``bars`` bars, the day catalogued and backtested once."""
    armed = _arm_eth(home)
    for index in range(bars):
        _tick_engine(home, "coinbase", HEADER, J10_ROWS[: index + 1])
    _catalog_dataset(home, J10_ROWS, "j10-eth")
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    _backtest(app, csrf, session, armed.pack_path)
    return app, csrf, session, armed


def test_each_decision_is_one_appended_line_with_its_reason_time_and_evidence_and_nothing_else_changes(
    home: Path,
) -> None:
    app, csrf, session, job = _with_backtest(home)
    review = _review(app, session)
    evidence = review["evidence"]
    assert (review["status"], review["unavailable"], review["pack_sha256"]) == ("compared", None, ETH_PACK_SHA)
    assert evidence["pack_sha256"] == ETH_PACK_SHA
    assert evidence["run_id"] == app.state.krellbot.jobs._jobs[job].run["run_id"]
    assert evidence["receipt_sha256"] == app.state.krellbot.jobs._jobs[job].run["receipt_canonical_sha256"]
    assert evidence["expected"] == _summary(app, job)
    assert evidence["expected_reason"] is None
    assert list(evidence["observed"]) == list(CLASSES)
    assert evidence["observed"]["match"] == 23
    assert evidence["window"]["paper_ticks"] == 24
    assert (review["history"], review["history_status"], review["history_problem"]) == ([], "complete", None)
    assert review["commands"] == {"pause_entries": "paper.pause_entries", "retire": "paper.disarm"}
    assert "does not pause, retire, arm or change the paper run" in review["effect"]
    assert review["basis"] == "paper evidence and backtest"
    config_before = kb_config.load_config(home).armed
    before = _tree(home)

    written = []
    for count, decision in enumerate(("keep", "pause_entries", "retire"), start=1):
        status, body = _decide(app, csrf, session, review, decision, f"{decision}: {REASON}")
        assert status == 200, body
        assert body["appended"] is True and body["review_key"] == review["review_key"]
        assert [item["decision"] for item in body["history"]] == ["keep", "pause_entries", "retire"][:count]
        written.append(_log(home).read_bytes())

    entries = [json.loads(line) for line in written[-1].decode("ascii").splitlines()]
    assert len(entries) == 3 and written[-1].count(b"\n") == 3
    for entry, decision in zip(entries, ("keep", "pause_entries", "retire")):
        assert entry["decision"] == decision and entry["reason"] == f"{decision}: {REASON}"
        assert entry["recorded_ms"] > 0 and entry["review_key"] == review["review_key"]
        assert entry["evidence"] == evidence
    assert _review(app, session)["history"] == entries
    # Appended, never rewritten: each state of the file starts with the one before it.
    assert written[1].startswith(written[0]) and written[2].startswith(written[1])
    # A decision only records: the run is not paused, stopped or re-armed, and no other file changes.
    assert kb_config.load_config(home).armed == config_before
    after = _tree(home)
    assert before.keys() <= after.keys()
    assert {Path(name).as_posix() for name in after if before.get(name) != after[name]} == {
        "run/strategy-review.lock",
        "strategy-reviews",
        LOG_FILE,
    }
    if os.name != "nt":
        assert _log(home).stat().st_mode & 0o777 == 0o600
        assert _log(home).parent.stat().st_mode & 0o777 == 0o700
        # Wider permissions set by hand are narrowed again by the next decision.
        os.chmod(_log(home), 0o644)
        os.chmod(_log(home).parent, 0o755)
        assert _decide(app, csrf, session, review, "keep")[0] == 200
        assert _log(home).stat().st_mode & 0o777 == 0o600
        assert _log(home).parent.stat().st_mode & 0o777 == 0o700


def test_a_decision_is_recorded_while_the_venue_tick_runs_and_a_tick_runs_while_a_decision_holds_its_lock(
    home: Path, capsys
) -> None:
    app, csrf, session, _job = _with_backtest(home)
    review = _review(app, session)
    with TickLock(home, "coinbase") as ticking:
        assert ticking
        status, body = _decide(app, csrf, session, review)
        assert status == 200, body
    with TickLock(home, strategy_review.LOCK_NAME) as deciding:
        assert deciding
        status, body = _decide(app, csrf, session, review, "retire")
        _refused(status, body, 409, "review_busy")
        capsys.readouterr()
        _tick_engine(home, "coinbase", HEADER, J10_ROWS)
        assert "another tick running" not in capsys.readouterr().out
    assert len(_review(app, session)["history"]) == 1


def test_each_decision_keeps_what_the_comparison_showed_then_and_a_newer_tick_makes_an_old_review_stale(
    home: Path,
) -> None:
    app, csrf, session, _armed = _partial_run(home, len(J10_ROWS) - 1)
    first = _review(app, session)
    assert _decide(app, csrf, session, first)[0] == 200
    _tick_engine(home, "coinbase", HEADER, J10_ROWS)
    written = _log(home).read_bytes()
    status, body = _decide(app, csrf, session, first, "pause_entries")
    _refused(status, body, 409, "review_changed")
    assert _log(home).read_bytes() == written
    second = _review(app, session)
    assert second["evidence"]["window"]["paper_ticks"] == first["evidence"]["window"]["paper_ticks"] + 1
    assert second["review_key"] != first["review_key"]
    status, body = _decide(app, csrf, session, second, "pause_entries")
    assert status == 200, body
    then, now = body["history"]
    assert then["evidence"] == first["evidence"] and now["evidence"] == second["evidence"]


def _new_backtest(home: Path, app, csrf: str, session: str, monkeypatch) -> None:
    from krellbot.api import jobs as jobs_module

    monkeypatch.setattr(jobs_module, "_now_iso", lambda: "2099-01-01T00:00:00Z")
    _backtest(app, csrf, session, str(home / "eth-breakout.json"), starting_cash="1000")


def _rearm(home: Path, app, csrf: str, session: str, monkeypatch) -> None:
    assert PaperService(home=home).disarm(venue="coinbase", pair="ETH-USD").ok
    _arm_eth(home)


def _pack_edited(home: Path, app, csrf: str, session: str, monkeypatch) -> None:
    path = home / "eth-breakout.json"
    path.write_bytes(path.read_bytes() + b" ")


@pytest.mark.parametrize(
    ("change", "codes"),
    [
        (_new_backtest, {"review_changed"}),
        # Another arm has another arm id; once its second has passed, the ticks before it no longer count.
        (_rearm, {"review_changed", "no_ticks_since_arm"}),
        (_pack_edited, {"pack_changed_since_arm"}),
    ],
)
def test_a_decision_on_evidence_that_changed_since_it_was_read_is_refused(
    home: Path, monkeypatch, change, codes
) -> None:
    app, csrf, session, _job = _with_backtest(home)
    review = _review(app, session)
    change(home, app, csrf, session, monkeypatch)
    status, body = _decide(app, csrf, session, review)
    assert status == 409 and body["code"] in codes and set(body) == REFUSAL_KEYS, body
    assert not (home / "strategy-reviews").exists()


def test_an_arm_that_changes_while_the_review_is_read_is_refused(home: Path, monkeypatch) -> None:
    app, csrf, session, _job = _with_backtest(home)
    review = _review(app, session)
    read = strategy_review.project_replay_compare

    def rearmed_meanwhile(*args, **kwargs):
        body = read(*args, **kwargs)
        assert PaperService(home=home).disarm(venue="coinbase", pair="ETH-USD").ok
        _arm_eth(home)
        return body

    monkeypatch.setattr(strategy_review, "project_replay_compare", rearmed_meanwhile)
    status, body = _decide(app, csrf, session, review)
    _refused(status, body, 409, "review_changed")
    assert not (home / "strategy-reviews").exists()


def test_a_pack_file_that_changes_while_the_review_is_read_is_refused(home: Path, monkeypatch) -> None:
    app, csrf, session, _job = _with_backtest(home)
    review = _review(app, session)
    read = strategy_review.project_replay_compare
    pack = home / "eth-breakout.json"

    def edited_meanwhile(*args, **kwargs):
        body = read(*args, **kwargs)
        pack.write_bytes(pack.read_bytes() + b" ")
        return body

    monkeypatch.setattr(strategy_review, "project_replay_compare", edited_meanwhile)
    _refused(*_get(app, QUERY, session=session), 409, "review_changed")
    pack.write_bytes(pack.read_bytes()[:-1])
    _refused(*_decide(app, csrf, session, review), 409, "review_changed")
    assert not (home / "strategy-reviews").exists()


def test_the_same_decision_sent_twice_on_the_same_evidence_is_recorded_once(home: Path) -> None:
    app, csrf, session, _job = _with_backtest(home)
    review = _review(app, session)
    assert _decide(app, csrf, session, review)[1]["appended"] is True
    written = _log(home).read_bytes()
    status, body = _decide(app, csrf, session, review)
    assert status == 200 and body["appended"] is False and len(body["history"]) == 1
    assert _log(home).read_bytes() == written
    # Only a repeat of the last decision is dropped.
    assert _decide(app, csrf, session, review, reason="Another reason.")[1]["appended"] is True
    assert _decide(app, csrf, session, review)[1]["appended"] is True
    assert [item["reason"] for item in _review(app, session)["history"]] == [REASON, "Another reason.", REASON]


def test_the_order_of_record_holds_when_the_clock_moves_back(home: Path, monkeypatch) -> None:
    app, csrf, session, _job = _with_backtest(home)
    review = _review(app, session)
    times = iter([1_800_000_000_000, 1_700_000_000_000, -1_000])
    monkeypatch.setattr(strategy_review, "_now_ms", lambda: next(times))
    assert _decide(app, csrf, session, review, "keep")[0] == 200
    assert _decide(app, csrf, session, review, "retire")[0] == 200
    # Even a clock set before 1970 records, and its line reads back.
    assert _decide(app, csrf, session, review, "keep")[0] == 200
    history = _review(app, session)["history"]
    assert [(item["decision"], item["recorded_ms"]) for item in history] == [
        ("keep", 1_800_000_000_000),
        ("retire", 1_700_000_000_000),
        ("keep", -1_000),
    ]


@pytest.mark.parametrize("clock", [8_640_000_000_000_001, -8_640_000_000_000_001])
def test_a_clock_outside_the_dates_the_log_reads_back_is_refused_before_anything_is_written(
    home: Path, monkeypatch, clock: int
) -> None:
    app, csrf, session, _job = _with_backtest(home)
    review = _review(app, session)
    monkeypatch.setattr(strategy_review, "_now_ms", lambda: clock)
    status, body = _decide(app, csrf, session, review)
    _refused(status, body, 409, "review_clock_invalid")
    assert not _log(home).exists()
    monkeypatch.setattr(strategy_review, "_now_ms", lambda: 1_800_000_000_000)
    assert _decide(app, csrf, session, review)[0] == 200
    assert _review(app, session)["history_status"] == "complete"


def test_each_line_is_flushed_to_disk_before_the_decision_returns(home: Path, monkeypatch) -> None:
    app, csrf, session, _job = _with_backtest(home)
    review = _review(app, session)
    synced = []
    fsync = os.fsync

    def recorded(fd: int) -> None:
        synced.append((os.fstat(fd).st_ino, os.fstat(fd).st_size))
        fsync(fd)

    monkeypatch.setattr(strategy_review.os, "fsync", recorded)
    assert _decide(app, csrf, session, review)[0] == 200
    assert (_log(home).stat().st_ino, _log(home).stat().st_size) in synced


def test_a_cut_off_last_line_is_never_shown_and_the_next_decision_replaces_it(home: Path) -> None:
    app, csrf, session, _job = _with_backtest(home)
    review = _review(app, session)
    assert _decide(app, csrf, session, review)[0] == 200
    whole = _log(home).read_bytes()
    with _log(home).open("ab") as handle:
        handle.write(b'{"decision":"retire","reas')
    shown = _review(app, session)
    assert (len(shown["history"]), shown["history_status"]) == (1, "complete")
    status, body = _decide(app, csrf, session, review, "retire")
    assert status == 200 and [item["decision"] for item in body["history"]] == ["keep", "retire"]
    lines = _log(home).read_bytes()
    assert lines.startswith(whole) and lines.count(b"\n") == 2 and lines.endswith(b"\n")
    assert b'"reas{' not in lines


def _last_line(path: Path, change) -> None:
    *head, last = path.read_bytes().splitlines(keepends=True)
    path.write_bytes(b"".join(head) + change(last))


def _garbage_line(path: Path) -> None:
    path.write_bytes(path.read_bytes() + b"not json\n")


def _another_pack(path: Path) -> None:
    def change(line: bytes) -> bytes:
        entry = json.loads(line)
        entry["evidence"]["pack_sha256"] = "f" * 64
        entry["review_key"] = strategy_review._key(entry["evidence"])
        return json.dumps(entry).encode() + b"\n"

    _last_line(path, change)


def _edited_evidence(path: Path) -> None:
    def change(line: bytes) -> bytes:
        entry = json.loads(line)
        entry["evidence"]["observed"]["match"] += 1
        return json.dumps(entry).encode() + b"\n"

    _last_line(path, change)


def _repeated_key(path: Path) -> None:
    _last_line(path, lambda line: line.replace(b'"decision":', b'"decision":"keep","decision":', 1))


def _blank_line(path: Path) -> None:
    path.write_bytes(b"\n" + path.read_bytes())


def _control_character(path: Path) -> None:
    _last_line(path, lambda line: line.replace(json.dumps(REASON).encode(), b'"bad\\u0007bell"'))


def _time_out_of_range(path: Path) -> None:
    def change(line: bytes) -> bytes:
        entry = json.loads(line)
        entry["recorded_ms"] = 9_000_000_000_000_000
        return json.dumps(entry).encode() + b"\n"

    _last_line(path, change)


@pytest.mark.parametrize(
    ("damage", "shown"),
    [
        (_garbage_line, ["keep", "retire"]),
        (_another_pack, ["keep"]),
        (_edited_evidence, ["keep"]),
        (_repeated_key, ["keep"]),
        (_blank_line, ["keep", "retire"]),
        (_control_character, ["keep"]),
        (_time_out_of_range, ["keep"]),
    ],
)
def test_a_damaged_log_shows_the_lines_that_check_out_marked_and_takes_no_decision(home: Path, damage, shown) -> None:
    app, csrf, session, _job = _with_backtest(home)
    review = _review(app, session)
    assert _decide(app, csrf, session, review)[0] == 200
    assert _decide(app, csrf, session, review, "retire")[0] == 200
    damage(_log(home))
    before = _tree(home)
    body = _review(app, session)
    assert [item["decision"] for item in body["history"]] == shown
    assert body["history_status"] == "damaged"
    problem = body["history_problem"]
    assert (problem["code"], problem["path"]) == ("review_log_damaged", LOG_FILE)
    assert "1 line(s)" in problem["message"] and LOG_FILE in problem["message"]
    assert str(home) not in json.dumps(body)
    status, refusal = _decide(app, csrf, session, review, "pause_entries")
    _refused(status, refusal, 409, "review_log_damaged")
    assert str(home) not in json.dumps(refusal)
    assert _tree(home) == before


def _directory(home: Path, monkeypatch) -> None:
    _log(home).unlink()
    (_log(home) / "inside").mkdir(parents=True)


def _oversized(home: Path, monkeypatch) -> None:
    monkeypatch.setattr(strategy_review, "LOG_MAX_BYTES", _log(home).stat().st_size - 1)


def _linked_log(home: Path, monkeypatch) -> None:
    if os.name == "nt":
        pytest.skip("creating links needs extra rights on Windows")
    elsewhere = home.parent / (home.name + "-elsewhere.jsonl")
    shutil.move(str(_log(home)), str(elsewhere))
    _log(home).symlink_to(elsewhere)


def _linked_folder(home: Path, monkeypatch) -> None:
    if os.name == "nt":
        pytest.skip("creating links needs extra rights on Windows")
    elsewhere = home.parent / (home.name + "-elsewhere")
    shutil.move(str(_log(home).parent), str(elsewhere))
    os.chmod(elsewhere, 0o755)
    _log(home).parent.symlink_to(elsewhere, target_is_directory=True)


def _outside(home: Path) -> dict[str, tuple[int, bytes | list[str]]]:
    """The mode and content of what a link in the home points to."""
    found = {}
    for path in (home.parent / (home.name + "-elsewhere"), home.parent / (home.name + "-elsewhere.jsonl")):
        if path.is_dir():
            found[path.name] = (path.stat().st_mode, sorted(item.name for item in path.iterdir()))
            found.update(
                {f"{path.name}/{item.name}": (item.stat().st_mode, item.read_bytes()) for item in path.iterdir()}
            )
        elif path.exists():
            found[path.name] = (path.stat().st_mode, path.read_bytes())
    return found


@pytest.mark.parametrize(
    ("damage", "place"),
    [
        (_directory, LOG_FILE),
        (_oversized, LOG_FILE),
        (_linked_log, LOG_FILE),
        (_linked_folder, "strategy-reviews"),
    ],
)
def test_an_unreadable_or_linked_log_is_not_shown_or_written_and_says_how_to_start_again(
    home: Path, monkeypatch, damage, place
) -> None:
    app, csrf, session, _job = _with_backtest(home)
    review = _review(app, session)
    assert _decide(app, csrf, session, review)[0] == 200
    damage(home, monkeypatch)
    before = (_tree(home), _outside(home))
    body = _review(app, session)
    assert (body["history"], body["history_status"]) == (None, "unreadable")
    problem = body["history_problem"]
    assert (problem["code"], problem["path"]) == ("review_log_unreadable", place)
    assert f"move {place} in your Krellbot home folder" in problem["message"]
    assert str(home) not in json.dumps(body)
    status, refusal = _decide(app, csrf, session, review, "retire")
    _refused(status, refusal, 409, "review_log_unreadable")
    assert str(home) not in json.dumps(refusal)
    assert (_tree(home), _outside(home)) == before


@pytest.mark.skipif(os.name == "nt", reason="creating links needs extra rights on Windows")
@pytest.mark.parametrize("swap", [_linked_log, _linked_folder])
def test_a_log_swapped_for_a_link_after_it_was_read_is_not_written_through(home: Path, monkeypatch, swap) -> None:
    app, csrf, session, _job = _with_backtest(home)
    review = _review(app, session)
    assert _decide(app, csrf, session, review)[0] == 200
    written = _log(home).read_bytes()
    read = strategy_review._read_log

    def swapped_after_reading(*args, **kwargs):
        log = read(*args, **kwargs)
        swap(home, monkeypatch)
        return log

    monkeypatch.setattr(strategy_review, "_read_log", swapped_after_reading)
    status, body = _decide(app, csrf, session, review, "retire")
    _refused(status, body, 409, "review_log_unreadable")
    # What the link points to keeps its one decision and its mode.
    outside = _outside(home)
    assert [content for _mode, content in outside.values() if isinstance(content, bytes)] == [written]
    if swap is _linked_folder:
        assert outside[home.name + "-elsewhere"][0] & 0o777 == 0o755


def test_a_full_log_still_shows_its_decisions_and_takes_no_more(home: Path, monkeypatch) -> None:
    app, csrf, session, _job = _with_backtest(home)
    review = _review(app, session)
    assert _decide(app, csrf, session, review)[0] == 200
    written = _log(home).read_bytes()
    monkeypatch.setattr(strategy_review, "LOG_MAX_BYTES", len(written) + strategy_review.LINE_MAX_BYTES - 1)
    body = _review(app, session)
    assert [item["decision"] for item in body["history"]] == ["keep"]
    assert body["history_status"] == "full"
    problem = body["history_problem"]
    assert (problem["code"], problem["path"]) == ("review_log_full", LOG_FILE)
    assert f"move {LOG_FILE} in your Krellbot home folder" in problem["message"]
    status, refusal = _decide(app, csrf, session, review, "retire")
    _refused(status, refusal, 409, "review_log_full")
    assert _log(home).read_bytes() == written
    # Whatever room a log keeps, no line is written past its limit.
    monkeypatch.setattr(strategy_review, "LINE_MAX_BYTES", 0)
    monkeypatch.setattr(strategy_review, "LOG_MAX_BYTES", len(written) + 100)
    assert _review(app, session)["history_status"] == "complete"
    status, refusal = _decide(app, csrf, session, review, "retire")
    _refused(status, refusal, 409, "review_log_full")
    assert _log(home).read_bytes() == written


@pytest.mark.parametrize(
    "reason",
    [
        "",
        "   ",
        "\u00ad\u200d",
        "x" * 601,
        "line one\nline two marker",
        "tab\tmarker",
        "\u202emarker",
        "zero\u200bwidth marker",
        "line\u2028marker",
        "nul\x00marker",
        "\ue000marker",
    ],
)
def test_a_reason_outside_one_line_of_600_shown_characters_is_refused_and_never_echoed(home: Path, reason: str) -> None:
    app, csrf, session, _job = _with_backtest(home)
    review = _review(app, session)
    status, body = _decide(app, csrf, session, review, reason=reason)
    _refused(status, body, 400, "invalid_review_reason")
    assert "marker" not in json.dumps(body) and "xxxx" not in json.dumps(body)
    assert not (home / "strategy-reviews").exists()


@pytest.mark.parametrize(
    "reason",
    [
        "keep\u00a0watching",
        "Bon r\u00e9sultat\u202f!",
        "family \U0001f468\u200d\U0001f469\u200d\U0001f467",
        "soft\u00adhyphen",
    ],
)
def test_pasted_text_with_no_break_spaces_soft_hyphens_and_joined_emoji_is_kept_as_typed(
    home: Path, reason: str
) -> None:
    app, csrf, session, _job = _with_backtest(home)
    review = _review(app, session)
    status, body = _decide(app, csrf, session, review, reason=reason)
    assert status == 200, body
    assert _review(app, session)["history"][0]["reason"] == reason


def test_a_reason_is_trimmed_and_may_be_600_characters(home: Path) -> None:
    app, csrf, session, _job = _with_backtest(home)
    review = _review(app, session)
    status, body = _decide(app, csrf, session, review, reason="  " + "é" * 600 + " ")
    assert status == 200, body
    assert body["history"][0]["reason"] == "é" * 600
    # The longest line there can be still fits in the room a log keeps before it reads as full.
    written = _log(home).stat().st_size
    assert _decide(app, csrf, session, review, reason="\U0001f600" * 600)[0] == 200
    assert _log(home).stat().st_size - written < strategy_review.LINE_MAX_BYTES


def test_a_reason_that_looks_like_a_key_is_refused_so_the_home_backup_still_works(home: Path, tmp_path_factory) -> None:
    app, csrf, session, _job = _with_backtest(home)
    review = _review(app, session)
    for reason in ("kb_live_" + "A1" * 12, "-----BEGIN RSA PRIVATE KEY----- pasted"):
        status, body = _decide(app, csrf, session, review, reason=reason)
        _refused(status, body, 400, "review_reason_refused")
        assert "kb_live_" not in json.dumps(body) and "PRIVATE KEY" not in json.dumps(body)
    assert _decide(app, csrf, session, review)[0] == 200
    out = tmp_path_factory.mktemp("backup") / "home.tar.gz"
    home_backup.create(home, out, now=1_800_000_000)
    with tarfile.open(out) as archive:
        names = {Path(name).as_posix() for name in archive.getnames()}
        captured = next(name for name in archive.getnames() if name.endswith(_log(home).name))
        assert REASON.encode() in archive.extractfile(captured).read()
    assert any(name.endswith(LOG_FILE) for name in names)
    assert not any(name.endswith("strategy-review.lock") for name in names)


def test_the_reason_stays_out_of_errors_the_journal_diagnostics_and_the_pack_export(home: Path) -> None:
    app, csrf, session, _job = _with_backtest(home)
    review = _review(app, session)
    # Not hex or base64-like, so no digest or id elsewhere in the home can contain it by chance.
    marker = "Quokka-Marker: private review note."
    assert _decide(app, csrf, session, review, reason=marker)[0] == 200
    stale = {**_decision(review, "retire", marker), "review_key": "0" * 64}
    status, body = _post(app, csrf, session, stale)
    _refused(status, body, 409, "review_changed")
    assert marker not in json.dumps(body)
    status, report = _get(app, "/api/v1/diagnostics/report", session=session)
    assert status == 200 and "Quokka" not in json.dumps(report)
    exported = PaperService(home=home).export(venue="coinbase", pair="ETH-USD")
    assert exported.ok and b"Quokka" not in exported.pack_bytes
    for path in home.rglob("*"):
        if path.is_file() and path != _log(home):
            assert b"Quokka" not in path.read_bytes(), path.relative_to(home).as_posix()


def test_without_a_research_run_the_expected_side_reads_unknown_and_a_decision_records_it(home: Path) -> None:
    _eth_engine_run(home)
    _store_dataset(home, J10_ROWS)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    review = _review(app, session)
    evidence = review["evidence"]
    assert (evidence["run_id"], evidence["receipt_sha256"], evidence["expected"]) == (None, None, None)
    assert evidence["expected_reason"] == "no_research_run"
    assert evidence["observed"]["match"] == 23
    status, body = _decide(app, csrf, session, review)
    assert status == 200 and body["history"][0]["evidence"] == evidence


def test_a_run_on_another_dataset_shows_its_own_summary_marked_as_another_dataset(home: Path) -> None:
    armed = _eth_engine_run(home)
    _store_dataset(home, J10_ROWS)
    _catalog_dataset(home, J10_ROWS[:12], "j10-head")
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    job = _backtest(app, csrf, session, armed.pack_path, dataset_id="j10-head")
    lane = _page(app, session)["comparison"]["backtest"]
    assert (lane["status"], lane["reason"]) == ("unavailable", "other_dataset")
    evidence = _review(app, session)["evidence"]
    assert evidence["expected"] == _summary(app, job, same_dataset=False)
    assert evidence["run_id"] == app.state.krellbot.jobs._jobs[job].run["run_id"]
    assert evidence["data_manifest_sha256"] != app.state.krellbot.jobs._jobs[job].run["inputs"]["data_manifest_sha256"]


def test_an_unreadable_stored_backtest_leaves_expected_unknown_and_a_decision_records_that(
    home: Path, monkeypatch
) -> None:
    app, csrf, session, job = _with_backtest(home)

    def unreadable(self, run_id):
        raise RuntimeError("the side file changed while it was read")

    monkeypatch.setattr(JobManager, "stored_backtest", unreadable)
    assert _page(app, session)["comparison"]["backtest"]["reason"] == "unreadable"
    review = _review(app, session)
    evidence = review["evidence"]
    assert (evidence["expected"], evidence["receipt_sha256"], evidence["expected_reason"]) == (None, None, "unreadable")
    assert evidence["run_id"] == app.state.krellbot.jobs._jobs[job].run["run_id"]
    status, body = _decide(app, csrf, session, review)
    assert status == 200 and body["history"][0]["evidence"]["expected_reason"] == "unreadable"


def test_a_damaged_job_record_leaves_expected_unknown_and_names_no_run(home: Path) -> None:
    _app, _csrf, _session, job = _with_backtest(home)
    path = home / "research-jobs" / f"{job}.json"
    stored = json.loads(path.read_text(encoding="utf-8"))
    del stored["run"]["inputs"]["holdout_to_ms"]
    path.write_text(json.dumps(stored), encoding="utf-8")
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    assert _page(app, session)["comparison"]["backtest"]["reason"] == "unreadable"
    review = _review(app, session)
    evidence = review["evidence"]
    assert (evidence["run_id"], evidence["expected"], evidence["expected_reason"]) == (None, None, "unreadable")
    status, body = _decide(app, csrf, session, review)
    assert status == 200 and body["history"][0]["evidence"] == evidence


def test_a_stored_receipt_that_fails_its_checks_leaves_expected_unknown_and_keeps_the_run_id(home: Path) -> None:
    _app, _csrf, _session, job = _with_backtest(home)
    path = home / "research-jobs" / f"{job}.json"
    stored = json.loads(path.read_text(encoding="utf-8"))
    stored["result"]["legacy_receipt"]["metrics"]["trade_count"] = 7
    path.write_text(json.dumps(stored), encoding="utf-8")
    app, session = _restart(home)
    assert _page(app, session)["comparison"]["backtest"]["reason"] == "unverified"
    evidence = _review(app, session)["evidence"]
    # Its inputs still recompute the run id; only the figures are unknown.
    assert (evidence["run_id"], evidence["receipt_sha256"], evidence["expected"]) == (
        stored["run"]["run_id"],
        None,
        None,
    )
    assert evidence["expected_reason"] == "unverified"


def test_a_run_only_a_batch_holds_keeps_its_run_id_and_reads_unknown_figures(home: Path) -> None:
    armed = _eth_engine_run(home)
    csv = _catalog_dataset(home, J10_ROWS, "j10-eth")
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    member = {
        "dataset_csv": str(csv),
        "from_ms": J10_BARS[0],
        "to_ms": J10_BARS[-1],
        "venue": "coinbase",
        "pair": "ETH-USD",
        "timeframe": "1h",
    }
    payload = {"kind": "research.batch", "correlation_id": "batch", "pack_path": armed.pack_path, "members": [member]}
    status, job = _submit_job(app, csrf, session, payload)
    assert status in (200, 201, 202), job
    _wait_state(app, csrf, session, job["id"], "succeeded", timeout=30)
    page = _page(app, session)
    assert page["comparison"]["backtest"]["reason"] == "no_stored_trace"
    evidence = _review(app, session)["evidence"]
    assert evidence["run_id"] == page["research_run"]["run_id"]
    assert (evidence["expected"], evidence["expected_reason"]) == (None, "no_stored_trace")


def test_the_history_stays_shown_when_the_comparison_cannot_run_and_no_decision_is_taken(home: Path) -> None:
    app, csrf, session, _job = _with_backtest(home)
    review = _review(app, session)
    assert _decide(app, csrf, session, review)[0] == 200
    last = J10_ROWS[-1].split(",")
    beyond = ",".join([str(int(last[0]) + HOUR_MS), *last[1:]])
    _tick_engine(home, "coinbase", HEADER, [*J10_ROWS, beyond])
    written = _log(home).read_bytes()
    body = _review(app, session)
    assert (body["status"], body["evidence"], body["review_key"]) == ("unavailable", None, None)
    assert body["unavailable"] == {
        "code": "no_covering_dataset",
        "message": UNAVAILABLE_MESSAGES["no_covering_dataset"],
        "refusal_code": None,
    }
    assert body["pack_sha256"] == ETH_PACK_SHA
    assert [item["reason"] for item in body["history"]] == [REASON] and body["history_status"] == "complete"
    status, refusal = _decide(app, csrf, session, review, "retire")
    _refused(status, refusal, 409, "no_covering_dataset")
    assert _log(home).read_bytes() == written


def test_the_comparisons_refusal_code_is_passed_on(home: Path, monkeypatch) -> None:
    app, csrf, session, _job = _with_backtest(home)
    review = _review(app, session)
    read = strategy_review.project_replay_compare

    def refused(*args, **kwargs):
        return _unavailable(read(*args, **kwargs), "replay_refused", refusal_code="numeric_out_of_range")

    monkeypatch.setattr(strategy_review, "project_replay_compare", refused)
    body = _review(app, session)
    assert body["unavailable"] == {
        "code": "replay_refused",
        "message": UNAVAILABLE_MESSAGES["replay_refused"],
        "refusal_code": "numeric_out_of_range",
    }
    assert (body["evidence"], body["history"]) == (None, [])
    _refused(*_decide(app, csrf, session, review), 409, "replay_refused")


def test_a_fresh_arm_shows_an_empty_history_with_its_reason_and_another_market_has_no_review(home: Path) -> None:
    _arm_eth(home)
    app = _build_app(home)
    _csrf, session = _bootstrap_session(app)
    body = _review(app, session)
    assert (body["status"], body["unavailable"]["code"], body["history"]) == ("unavailable", "no_ticks_since_arm", [])
    assert body["unavailable"]["message"] == UNAVAILABLE_MESSAGES["no_ticks_since_arm"]
    status, body = _get(app, ROUTE + "?venue=kraken&pair=ETH-USD", session=session)
    _refused(status, body, 404, "no_paper_arm")


def test_a_changed_pack_file_cannot_locate_its_history_until_its_bytes_return(home: Path) -> None:
    app, csrf, session, _job = _with_backtest(home)
    review = _review(app, session)
    assert _decide(app, csrf, session, review)[0] == 200
    pack = home / "eth-breakout.json"
    original = pack.read_bytes()
    pack.write_bytes(original + b" ")
    body = _review(app, session)
    assert (body["unavailable"]["code"], body["pack_sha256"], body["history"]) == ("pack_changed_since_arm", None, None)
    assert (body["history_status"], body["history_problem"]["code"]) == ("unavailable", "review_revision_unknown")
    pack.write_bytes(original)
    assert [item["reason"] for item in _review(app, session)["history"]] == [REASON]


def test_writes_keep_the_loopback_session_origin_and_csrf_checks_before_the_body_is_read(home: Path) -> None:
    app, csrf, session, _job = _with_backtest(home)
    oversized = b"{" + b" " * 9000 + b"}"
    origin = ("Origin", f"http://127.0.0.1:{TEST_PORT}")
    for headers, detail in [
        ([origin, ("X-Krellbot-CSRF", csrf)], "session required"),
        ([("Origin", "http://evil.example"), *_auth_headers(csrf, session)[1:]], "origin not loopback"),
        ([origin, ("Cookie", f"krellbot_session={session}")], "csrf required"),
        ([origin, ("X-Krellbot-CSRF", "wrong"), ("Cookie", f"krellbot_session={session}")], "csrf required"),
    ]:
        assert _post(app, csrf, session, oversized, headers=headers) == (403, {"detail": detail})
    status, _flat, raw, _cookies = asgi_call(
        app,
        method="POST",
        path=ROUTE,
        body=oversized,
        headers=[("Host", "attacker.example"), ("Content-Type", "application/json"), *_auth_headers(csrf, session)],
    )
    assert (status, json.loads(raw)) == (403, {"detail": "loopback only"})
    assert _get(app, QUERY, session=None) == (403, {"detail": "session required"})
    assert _get(app, QUERY, session=session, origin="http://evil.example")[0] == 403
    assert not (home / "strategy-reviews").exists()


def test_a_read_only_tailscale_session_cannot_record_a_decision(tmp_path: Path) -> None:
    from tests.test_tailnet_session_read_only_scope import _code, _serve, _tailnet_session

    with _serve(tmp_path, tmp_path / "home", tailnet=True) as server:
        status, _headers, body = _tailnet_session(server).send("POST", ROUTE)
    assert (status, _code(body)) == (403, "remote_read_only")
    assert not (tmp_path / "home" / "strategy-reviews").exists()


def test_requests_outside_the_contract_are_refused_in_the_house_shape(home: Path) -> None:
    app, csrf, session, _job = _with_backtest(home)
    review = _review(app, session)
    good = _decision(review)
    cases = [
        (b"{" + b" " * 8192 + b"}", {}, 413, "review_too_large"),
        (b"{not json", {}, 400, "invalid_review_request"),
        (b'{"venue":"coinbase","venue":"coinbase"}', {}, 400, "invalid_review_request"),
        ({**good, "extra": "x"}, {}, 400, "invalid_review_request"),
        ({k: v for k, v in good.items() if k != "reason"}, {}, 400, "invalid_review_request"),
        ({**good, "reason": 7}, {}, 400, "invalid_review_request"),
        (good, {"content_type": "text/plain"}, 400, "invalid_review_request"),
        (good, {"path": ROUTE + "?venue=coinbase"}, 400, "invalid_review_request"),
        ({**good, "venue": "nowhere"}, {}, 400, "invalid_venue"),
        ({**good, "pair": "eth/usd"}, {}, 400, "invalid_pair"),
        ({**good, "review_key": "A" * 64}, {}, 400, "invalid_review_request"),
        ({**good, "decision": "close"}, {}, 400, "invalid_review_request"),
    ]
    for payload, options, status_code, code in cases:
        status, body = _post(app, csrf, session, payload, **options)
        _refused(status, body, status_code, code)
    for query in (
        "?venue=coinbase",
        "?venue=coinbase&pair=ETH-USD&start=first",
        "?venue=coinbase&venue=kraken&pair=ETH-USD",
    ):
        status, body = _get(app, ROUTE + query, session=session)
        _refused(status, body, 400, "invalid_review_request")
    status, body = _get(app, ROUTE + "?venue=nowhere&pair=ETH-USD", session=session)
    _refused(status, body, 400, "invalid_venue")
    assert not (home / "strategy-reviews").exists()


def _job_ids(monkeypatch, order: tuple[str, str]) -> None:
    from krellbot.api import jobs as jobs_module

    ids = iter(order)
    monkeypatch.setattr(jobs_module, "_new_job_id", lambda: next(ids))
    monkeypatch.setattr(jobs_module, "_now_iso", lambda: "2026-12-25T05:00:00Z")


@pytest.mark.parametrize("order", [("b" * 16, "a" * 16), ("a" * 16, "b" * 16)])
def test_a_same_second_tie_between_two_jobs_reads_the_larger_job_id_whichever_sorts_first(
    home: Path, monkeypatch, order
) -> None:
    _job_ids(monkeypatch, order)
    app, csrf, session, first = _with_backtest(home)
    second = _backtest(app, csrf, session, str(home / "eth-breakout.json"), starting_cash="1000")
    larger = max(first, second)
    cash = "10000" if larger == first else "1000"
    digest = app.state.krellbot.jobs._jobs[larger].run["receipt_canonical_sha256"]
    expected = _summary(app, larger)
    assert expected != _summary(app, min(first, second))
    assert _settings(_page(app, session))["starting_cash"]["backtest"] == cash
    evidence = _review(app, session)["evidence"]
    assert (evidence["receipt_sha256"], evidence["expected"]) == (digest, expected)
    restarted, session = _restart(home)
    assert _settings(_page(restarted, session))["starting_cash"]["backtest"] == cash
    evidence = _review(restarted, session)["evidence"]
    assert (evidence["receipt_sha256"], evidence["expected"]) == (digest, expected)


def test_the_log_reads_back_on_a_fresh_app(home: Path) -> None:
    app, csrf, session, _job = _with_backtest(home)
    review = _review(app, session)
    assert _decide(app, csrf, session, review)[0] == 200
    restarted = _build_app(home)
    _csrf, session = _bootstrap_session(restarted)
    again = _review(restarted, session)
    assert again["review_key"] == review["review_key"]
    assert [item["reason"] for item in again["history"]] == [REASON]


def test_entries_written_by_this_log_read_back_byte_for_byte(home: Path) -> None:
    app, csrf, session, _job = _with_backtest(home)
    review = _review(app, session)
    assert _decide(app, csrf, session, review, reason='Ünïcode, emoji \U0001f600 and "quotes"')[0] == 200
    raw = _log(home).read_bytes()
    assert raw.isascii()
    (line,) = io.BytesIO(raw).readlines()
    assert json.loads(line)["reason"] == 'Ünïcode, emoji \U0001f600 and "quotes"'
