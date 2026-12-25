"""The strategy review decision log: an operator's decisions about one paper strategy, and what they rested on.

``GET /api/v1/paper/strategy-review`` shows what the paper run's comparison
shows now (the linked run's stored backtest as expected, the counts since the
arm as observed), the digest of that evidence and the decisions recorded on
this pack revision. ``POST`` appends keep, pause entries or retire with a
reason. The contract pinned here:

  1. A decision is one fsynced line in a private, append-only log keyed by the
     armed venue, pair and canonical pack digest. It holds the time, the reason
     and the evidence, recomputed before it is written. Nothing else changes:
     the paper run is not paused, stopped or re-armed.
  2. A decision on evidence that changed since it was read is refused, and so
     is one while another is being written. The same decision sent twice adds
     one line. A paper tick and a decision never wait on each other.
  3. A cut-off last line is never shown and is replaced by the next decision.
     Any other damage, or a full log, refuses reads and writes and leaves the
     file as it is.
  4. Reasons are checked, never echoed, and never leave the log for the
     journal, diagnostics or the pack export. A home backup copies the log, so
     a reason that looks like a key is refused.
  5. Writes keep the loopback, session, origin and CSRF checks before the body
     is read, a body limit, and the read-only Tailscale refusal.

Every candle is synthetic fixture data, every fill a local paper simulation,
and every backtest figure a replay: none of it is live results or market
performance.
"""

from __future__ import annotations

import io
import json
import os
import tarfile
from pathlib import Path

import pytest

from krellbot import config as kb_config
from krellbot.application import strategy_review
from krellbot.application.paper import PaperService
from krellbot.application.paper_replay_compare import CLASSES, UNAVAILABLE_MESSAGES
from krellbot.backtest.receipt import pack_sha256 as receipt_pack_sha256
from krellbot.run.lock import TickLock
from krellbot.storage import home_backup
from krellbot.strategy_ir.v1 import strip_editor
from tests.test_ns06_api import TEST_PORT, asgi_call
from tests.test_ns06_jobs import _auth_headers, _bootstrap_session, _build_app
from tests.test_paper_run_fills_route import ETH_BREAKOUT
from tests.test_paper_vs_replay_attribution import (
    HEADER,
    J10_ROWS,
    _arm_eth,
    _catalog_dataset,
    _eth_engine_run,
    _get,
    _store_dataset,
    _tick_engine,
    _tree,
)
from tests.test_synchronized_modes import _backtest, _with_backtest

pytestmark = pytest.mark.usefixtures("fresh_keyring")

ROUTE = "/api/v1/paper/strategy-review"
QUERY = ROUTE + "?venue=coinbase&pair=ETH-USD"
REASON = "Paper trails the backtest by one gap; keep watching."
REFUSAL_KEYS = {"schema_version", "code", "message"}
ETH_PACK_SHA = receipt_pack_sha256(strip_editor(ETH_BREAKOUT))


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
    return home / "strategy-reviews" / f"coinbase-ETH-USD-{ETH_PACK_SHA}.jsonl"


def _refused(status: int, body: dict, expected_status: int, code: str) -> None:
    assert (status, body["code"]) == (expected_status, code), body
    assert set(body) == REFUSAL_KEYS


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
    app, csrf, session, _job = _with_backtest(home)
    review = _review(app, session)
    assert review["pack_sha256"] == ETH_PACK_SHA
    assert len(review["run_id"]) == 64 and len(review["receipt_sha256"]) == 64
    assert set(review["expected"]) == {
        "from",
        "to",
        "same_dataset",
        "trade_count",
        "total_return_pct",
        "max_drawdown_pct",
    }
    assert review["expected"]["same_dataset"] is True
    assert list(review["observed"]) == list(CLASSES)
    assert review["observed"]["match"] == 23
    assert review["window"]["paper_ticks"] == 24
    assert review["history"] == []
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
        for name in ("run_id", "receipt_sha256", "expected", "observed", "window", "pack_sha256", "arm_id"):
            assert entry[name] == review[name]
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
        _log(home).relative_to(home).as_posix(),
    }
    if os.name != "nt":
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
    assert second["window"]["paper_ticks"] == first["window"]["paper_ticks"] + 1
    assert second["review_key"] != first["review_key"]
    status, body = _decide(app, csrf, session, second, "pause_entries")
    assert status == 200, body
    then, now = body["history"]
    assert (then["window"], then["observed"]) == (first["window"], first["observed"])
    assert (now["window"], now["observed"]) == (second["window"], second["observed"])


def _new_backtest(home: Path, app, csrf: str, session: str, monkeypatch) -> None:
    from krellbot.api import jobs as jobs_module

    monkeypatch.setattr(jobs_module, "_now_iso", lambda: "2099-01-01T00:00:00Z")
    _backtest(app, csrf, session, str(home / "eth-breakout.json"), starting_cash="1000")


def _rearm(home: Path, app, csrf: str, session: str, monkeypatch) -> None:
    service = PaperService(home=home)
    assert service.disarm(venue="coinbase", pair="ETH-USD").ok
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


def test_a_cut_off_last_line_is_never_shown_and_the_next_decision_replaces_it(home: Path) -> None:
    app, csrf, session, _job = _with_backtest(home)
    review = _review(app, session)
    assert _decide(app, csrf, session, review)[0] == 200
    whole = _log(home).read_bytes()
    with _log(home).open("ab") as handle:
        handle.write(b'{"decision":"retire","reas')
    assert len(_review(app, session)["history"]) == 1
    status, body = _decide(app, csrf, session, review, "retire")
    assert status == 200 and [item["decision"] for item in body["history"]] == ["keep", "retire"]
    lines = _log(home).read_bytes()
    assert lines.startswith(whole) and lines.count(b"\n") == 2 and lines.endswith(b"\n")
    assert b'"reas{' not in lines


def _garbage_line(path: Path) -> None:
    path.write_bytes(path.read_bytes() + b"not json\n")


def _another_pack(path: Path) -> None:
    entry = json.loads(path.read_bytes())
    entry["pack_sha256"] = "f" * 64
    names = {"version", "recorded_ms", "decision", "reason", "review_key"}
    entry["review_key"] = strategy_review._key({k: v for k, v in entry.items() if k not in names})
    path.write_bytes(json.dumps(entry).encode() + b"\n")


def _edited_evidence(path: Path) -> None:
    entry = json.loads(path.read_bytes())
    entry["observed"]["match"] += 1
    path.write_bytes(json.dumps(entry).encode() + b"\n")


def _repeated_key(path: Path) -> None:
    path.write_bytes(path.read_bytes().replace(b'"decision":', b'"decision":"keep","decision":', 1))


def _blank_line(path: Path) -> None:
    path.write_bytes(b"\n" + path.read_bytes())


def _not_a_file(path: Path) -> None:
    path.unlink()
    (path / "inside").mkdir(parents=True)


@pytest.mark.parametrize(
    "damage", [_garbage_line, _another_pack, _edited_evidence, _repeated_key, _blank_line, _not_a_file]
)
def test_a_damaged_log_is_unreadable_and_never_written(home: Path, damage) -> None:
    app, csrf, session, _job = _with_backtest(home)
    review = _review(app, session)
    assert _decide(app, csrf, session, review)[0] == 200
    damage(_log(home))
    before = _tree(home)
    status, body = _get(app, QUERY, session=session)
    _refused(status, body, 409, "review_log_unreadable")
    status, body = _decide(app, csrf, session, review, "retire")
    _refused(status, body, 409, "review_log_unreadable")
    assert _tree(home) == before


def test_an_oversized_log_is_unreadable_and_a_full_one_refuses_the_next_decision(home: Path, monkeypatch) -> None:
    app, csrf, session, _job = _with_backtest(home)
    review = _review(app, session)
    assert _decide(app, csrf, session, review)[0] == 200
    written = _log(home).read_bytes()
    monkeypatch.setattr(strategy_review, "LOG_MAX_BYTES", len(written) + 10)
    status, body = _decide(app, csrf, session, review, "retire")
    _refused(status, body, 409, "review_log_full")
    monkeypatch.setattr(strategy_review, "LOG_MAX_BYTES", len(written) - 1)
    status, body = _get(app, QUERY, session=session)
    _refused(status, body, 409, "review_log_unreadable")
    assert _log(home).read_bytes() == written


@pytest.mark.parametrize(
    "reason",
    ["", "   ", "x" * 601, "line one\nline two marker", "tab\tmarker", "\u202emarker", "nul\x00marker", "\ue000marker"],
)
def test_a_reason_outside_one_printable_line_of_600_characters_is_refused_and_never_echoed(
    home: Path, reason: str
) -> None:
    app, csrf, session, _job = _with_backtest(home)
    review = _review(app, session)
    status, body = _decide(app, csrf, session, review, reason=reason)
    _refused(status, body, 400, "invalid_review_reason")
    assert "marker" not in json.dumps(body) and "xxxx" not in json.dumps(body)
    assert not (home / "strategy-reviews").exists()


def test_a_reason_is_trimmed_and_may_be_600_characters(home: Path) -> None:
    app, csrf, session, _job = _with_backtest(home)
    review = _review(app, session)
    status, body = _decide(app, csrf, session, review, reason="  " + "é" * 600 + " ")
    assert status == 200, body
    assert body["history"][0]["reason"] == "é" * 600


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
    assert any(name.endswith("strategy-reviews/" + _log(home).name) for name in names)
    assert not any(name.endswith("strategy-review.lock") for name in names)


def test_the_reason_stays_out_of_errors_the_journal_diagnostics_and_the_pack_export(home: Path) -> None:
    app, csrf, session, _job = _with_backtest(home)
    review = _review(app, session)
    marker = "Marker zqxjv: private review note."
    assert _decide(app, csrf, session, review, reason=marker)[0] == 200
    stale = {**_decision(review, "retire", marker), "review_key": "0" * 64}
    status, body = _post(app, csrf, session, stale)
    _refused(status, body, 409, "review_changed")
    assert marker not in json.dumps(body)
    status, report = _get(app, "/api/v1/diagnostics/report", session=session)
    assert status == 200 and "zqxjv" not in json.dumps(report)
    exported = PaperService(home=home).export(venue="coinbase", pair="ETH-USD")
    assert exported.ok and b"zqxjv" not in exported.pack_bytes
    for path in home.rglob("*"):
        if path.is_file() and path != _log(home):
            assert b"zqxjv" not in path.read_bytes(), path.relative_to(home).as_posix()


def test_without_a_stored_backtest_the_expected_side_reads_unknown(home: Path) -> None:
    _eth_engine_run(home)
    _store_dataset(home, J10_ROWS)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    review = _review(app, session)
    assert (review["run_id"], review["receipt_sha256"], review["expected"]) == (None, None, None)
    assert review["observed"]["match"] == 23
    status, body = _decide(app, csrf, session, review)
    assert status == 200 and body["history"][0]["expected"] is None and body["history"][0]["run_id"] is None


def test_a_comparison_that_cannot_run_refuses_the_review_with_its_own_reason(home: Path) -> None:
    _arm_eth(home)
    app = _build_app(home)
    _csrf, session = _bootstrap_session(app)
    status, body = _get(app, QUERY, session=session)
    _refused(status, body, 409, "no_ticks_since_arm")
    assert body["message"] == UNAVAILABLE_MESSAGES["no_ticks_since_arm"]
    status, body = _get(app, ROUTE + "?venue=kraken&pair=ETH-USD", session=session)
    _refused(status, body, 404, "no_paper_arm")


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
    from tests.test_synchronized_modes import _page, _restart, _settings

    _job_ids(monkeypatch, order)
    app, csrf, session, first = _with_backtest(home)
    second = _backtest(app, csrf, session, str(home / "eth-breakout.json"), starting_cash="1000")
    larger = max(first, second)
    cash = "10000" if larger == first else "1000"
    digest = app.state.krellbot.jobs._jobs[larger].run["receipt_canonical_sha256"]
    assert _settings(_page(app, session))["starting_cash"]["backtest"] == cash
    assert _review(app, session)["receipt_sha256"] == digest
    restarted, session = _restart(home)
    assert _settings(_page(restarted, session))["starting_cash"]["backtest"] == cash
    assert _review(restarted, session)["receipt_sha256"] == digest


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
