"""The strategy review keeps what was recorded when a write is cut short, the log fills or the comparison fails.

``application.strategy_review`` appends one line per decision. The contract
pinned here, beside ``test_strategy_review_decision_log.py``:

  1. When the comparison itself fails, the review still answers with the
     history, ``evidence`` null and a plain reason, and a decision is refused.
     The failure is logged by its type, never its text.
  2. A last line that lost only its line break reads back whole: it is shown,
     and the next decision adds the line break instead of deleting it.
  3. The same decision sent again right after the log filled, as a retry after
     an interrupted answer would, answers that it is already recorded
     (``appended`` false) instead of ``review_log_full``.

Every candle is synthetic fixture data and every backtest figure a replay:
none of it is live results or market performance.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest

from krellbot.application import strategy_review
from tests.test_paper_vs_replay_attribution import _get
from tests.test_strategy_review_decision_log import REASON, _decide, _log, _refused, _review
from tests.test_synchronized_modes import _with_backtest

pytestmark = pytest.mark.usefixtures("fresh_keyring")

# Not hex or base64-like, so nothing else in an answer or a log line can contain it by chance.
PRIVATE = "Quokka-Marker"


def test_a_comparison_that_fails_still_shows_the_history_with_a_plain_reason_and_takes_no_decision(
    home: Path, monkeypatch, caplog
) -> None:
    app, csrf, session, _job = _with_backtest(home)
    review = _review(app, session)
    assert _decide(app, csrf, session, review)[0] == 200
    written = _log(home).read_bytes()

    def fails(*_args, **_kwargs):
        raise RuntimeError(f"{home}/{PRIVATE} could not be read")

    monkeypatch.setattr(strategy_review, "project_replay_compare", fails)
    caplog.set_level(logging.WARNING)
    body = _review(app, session)
    assert (body["status"], body["evidence"], body["review_key"]) == ("unavailable", None, None)
    assert body["unavailable"] == {
        "code": "replay_compare_unavailable",
        "message": "Krellbot could not compare this paper run.",
        "refusal_code": None,
    }
    assert body["pack_sha256"] == review["pack_sha256"]
    assert [item["reason"] for item in body["history"]] == [REASON]
    assert (body["history_status"], body["history_problem"]) == ("complete", None)
    status, refusal = _decide(app, csrf, session, review, "retire")
    _refused(status, refusal, 409, "replay_compare_unavailable")
    assert _log(home).read_bytes() == written
    for answer in (body, refusal):
        assert PRIVATE not in json.dumps(answer) and str(home) not in json.dumps(answer)
    failures = [record for record in caplog.records if "comparison failed" in record.getMessage()]
    assert failures and all(record.getMessage().endswith("RuntimeError") for record in failures)
    assert all(record.exc_info is None for record in failures)
    assert PRIVATE not in caplog.text and str(home) not in caplog.text


def test_a_comparison_that_fails_on_a_market_with_no_paper_arm_is_still_not_found(home: Path, monkeypatch) -> None:
    app, _csrf, session, _job = _with_backtest(home)

    def fails(*_args, **_kwargs):
        raise RuntimeError(PRIVATE)

    monkeypatch.setattr(strategy_review, "project_replay_compare", fails)
    status, body = _get(app, "/api/v1/paper/strategy-review?venue=kraken&pair=ETH-USD", session=session)
    _refused(status, body, 404, "no_paper_arm")


def test_a_whole_last_line_without_its_line_break_is_shown_and_kept_by_the_next_decision(home: Path) -> None:
    app, csrf, session, _job = _with_backtest(home)
    review = _review(app, session)
    assert _decide(app, csrf, session, review)[0] == 200
    whole = _log(home).read_bytes()
    _log(home).write_bytes(whole[:-1])
    shown = _review(app, session)
    assert [item["reason"] for item in shown["history"]] == [REASON]
    assert (shown["history_status"], shown["history_problem"]) == ("complete", None)
    status, body = _decide(app, csrf, session, review, "retire")
    assert status == 200 and body["appended"] is True, body
    assert [item["decision"] for item in body["history"]] == ["keep", "retire"]
    lines = _log(home).read_bytes()
    assert lines.startswith(whole) and lines.count(b"\n") == 2 and lines.endswith(b"\n")
    assert [item["decision"] for item in _review(app, session)["history"]] == ["keep", "retire"]


def test_the_same_decision_sent_again_right_after_the_log_fills_answers_that_it_is_recorded(
    home: Path, monkeypatch
) -> None:
    app, csrf, session, _job = _with_backtest(home)
    monkeypatch.setattr(strategy_review, "_now_ms", lambda: 1_800_000_000_000)
    review = _review(app, session)
    assert _decide(app, csrf, session, review)[0] == 200
    line = _log(home).stat().st_size
    _log(home).unlink()
    # Room for this one line: once it is written, the log is full.
    monkeypatch.setattr(strategy_review, "LOG_MAX_BYTES", line + strategy_review.LINE_MAX_BYTES - 1)
    status, body = _decide(app, csrf, session, review)
    assert status == 200 and body["appended"] is True, body
    assert body["history_status"] == "full" and body["history_problem"]["code"] == "review_log_full"
    written = _log(home).read_bytes()

    status, again = _decide(app, csrf, session, review)
    assert status == 200 and again["appended"] is False, again
    assert again["history"] == body["history"] and again["history_status"] == "full"
    assert _log(home).read_bytes() == written
    # Any other decision is still refused: the log takes no more lines.
    _refused(*_decide(app, csrf, session, review, reason="Another reason."), 409, "review_log_full")
    _refused(*_decide(app, csrf, session, review, "retire"), 409, "review_log_full")
    assert _log(home).read_bytes() == written
