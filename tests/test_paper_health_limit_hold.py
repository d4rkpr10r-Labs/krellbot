"""Paper health reads a daily-loss-limit hold as a deliberate hold, not a fault.

When the person's daily loss limit holds a new buy, the engine journals that
tick with ``intent_refused: "daily_loss_limit"``. ``GET /api/v1/paper/health``
reports it as ``state: "held"`` with ``held_reason: "daily_loss_limit"``, and
the check counts as a successful one. A pause keeps its own ``"paused"``
state. A real refusal keeps ``"refused"``: a loss that can't be measured
(``loss_limit_unavailable``), ambiguous ownership, a store fault or a venue
rule. The route keeps its session gate.

All numbers are fixture data, never market performance.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from krellbot import config
from tests.test_daily_loss_limit_holds_entries import (
    PACK_ID,
    PAIR,
    T0,
    TEST_PORT,
    _app,
    _arm,
    _bar_record,
    _call,
    _Paper,
    _session,
)

ROUTE = "/api/v1/paper/health"


def _health(app, session: dict[str, str] | None) -> tuple[int, dict]:
    headers = [("Host", f"127.0.0.1:{TEST_PORT}")]
    if session is not None:
        headers.append(("Cookie", session["cookie"]))
    status, _headers, raw = _call(app, method="GET", path=ROUTE, headers=headers)
    return status, json.loads(raw)


def _write_tick(home: Path, *, ts: int, **detail) -> None:
    """A tick journaled the way the engine writes one, on a fresh candle."""
    directory = home / "journal"
    directory.mkdir(exist_ok=True)
    record = {
        "kind": "tick",
        "ts": ts,
        "venue": "kraken",
        "pack": PACK_ID,
        "bar_ts": (ts - 3_600) * 1000,
        "detail": {"pair": PAIR, "mode": "paper", "reason": "entry", "entry_qty": "0", **detail},
    }
    with (directory / "hand-written.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record) + "\n")


def test_a_buy_the_engine_held_for_the_daily_loss_limit_reads_as_held_not_refused(home):
    _arm(home, limit="5")  # 5% of 1000: 50
    paper = _Paper(home)
    assert paper.tick("10", "12", at=T0) == 0  # entry
    assert paper.tick("10", "12", "8.5", at=T0 + 3_600) == 0  # sold at a loss past 5%

    app = _app(home, now=T0 + 3_600)
    status, before = _health(app, _session(app))
    assert status == 200, before
    assert before["state"] != "held"
    assert before["held_reason"] is None

    assert paper.tick("10", "12", "8.5", "12", at=T0 + 7_200) == 0  # an entry signal, held
    assert _bar_record(home, 3)["intent_refused"] == "daily_loss_limit"

    app = _app(home, now=T0 + 7_200)
    status, body = _health(app, _session(app))
    assert status == 200, body
    assert (body["state"], body["held_reason"]) == ("held", "daily_loss_limit")
    assert body["armed"] is True
    assert (body["venue"], body["pair"], body["pack_id"]) == ("kraken", PAIR, PACK_ID)


def test_a_held_check_is_a_successful_check(home):
    _arm(home, limit="5")
    _write_tick(home, ts=T0, intent_refused="daily_loss_limit")

    app = _app(home, now=T0 + 1)
    status, body = _health(app, _session(app))

    assert status == 200, body
    assert (body["state"], body["held_reason"]) == ("held", "daily_loss_limit")
    assert body["last_check"] == T0
    assert body["last_success"] == T0


@pytest.mark.parametrize(
    "detail",
    [
        {"intent_refused": "loss_limit_unavailable"},
        {"intent_refused": "ownership_ambiguous"},
        {"intent_refused": "store_full"},
        {"metadata_refusal": "metadata_symbol_mismatch"},
    ],
    ids=["loss_unmeasured", "ownership_ambiguous", "store_full", "metadata_mismatch"],
)
def test_a_real_refusal_keeps_refused(home, detail):
    _arm(home, limit="5")
    _write_tick(home, ts=T0, **detail)

    app = _app(home, now=T0 + 1)
    status, body = _health(app, _session(app))

    assert status == 200, body
    assert (body["state"], body["held_reason"]) == ("refused", None)
    assert body["last_success"] is None


def test_a_limit_that_cannot_measure_the_loss_stays_a_refusal_from_the_engine(home):
    _arm(home, limit="5")
    (home / "run").mkdir(exist_ok=True)
    (home / "run" / "daily-loss-kraken.json").write_bytes(b"{not json")
    paper = _Paper(home)
    assert paper.tick("10", "12", at=T0) == 0
    assert _bar_record(home, 1)["intent_refused"] == "loss_limit_unavailable"

    app = _app(home, now=T0)
    status, body = _health(app, _session(app))

    assert status == 200, body
    assert (body["state"], body["held_reason"]) == ("refused", None)


def test_a_pause_keeps_its_own_state_over_a_limit_hold(home):
    _arm(home, limit="5")
    _write_tick(home, ts=T0, intent_refused="daily_loss_limit")
    saved = config.load_config(home)
    saved.armed[0].entries_paused = True
    config.save_config(home, saved)

    app = _app(home, now=T0 + 1)
    status, body = _health(app, _session(app))

    assert status == 200, body
    assert (body["state"], body["held_reason"]) == ("paused", None)


def test_a_check_with_nothing_held_has_no_held_reason(home):
    _arm(home, limit="5")
    _write_tick(home, ts=T0, reason="flat")

    app = _app(home, now=T0 + 1)
    status, body = _health(app, _session(app))

    assert status == 200, body
    assert (body["state"], body["held_reason"]) == ("checked", None)


def test_health_stays_behind_the_session_gate(home):
    _arm(home, limit="5")
    _write_tick(home, ts=T0, intent_refused="daily_loss_limit")

    app = _app(home, now=T0 + 1)
    status, body = _health(app, None)

    assert status in (401, 403), body
    assert "state" not in body
    assert "held_reason" not in body
