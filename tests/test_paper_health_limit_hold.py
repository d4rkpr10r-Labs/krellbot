"""Paper health reads a daily-loss-limit hold as a deliberate hold, not a fault.

When the person's daily loss limit holds a new buy, the engine journals that
tick with ``intent_refused: "daily_loss_limit"``. ``GET /api/v1/paper/health``
reports it as ``state: "held"`` with ``held_reason: "daily_loss_limit"``, and
the check counts as a successful one. A pause keeps its own ``"paused"``
state. A real refusal keeps ``"refused"``: a loss that can't be measured
(``loss_limit_unavailable``), ambiguous ownership, a store fault or a venue
rule. A hold never hides a fault: a held check on a stale candle reads
``"stale_candles"``, and one that is out of date reads ``"stale_check"``. The
route keeps its session gate.

All numbers are fixture data, never market performance.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest

from krellbot import config, run
from krellbot.pack.model import Candle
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
HOUR = 3_600


def _fresh_tick(paper: _Paper, *closes: str, at: int) -> int:
    """Tick the engine on hourly bars whose last one closed at ``at``, so its candle is fresh."""
    paper.bars = [
        Candle(
            ts_ms=(at - HOUR * (len(closes) - i)) * 1000,
            open=Decimal(c),
            high=Decimal(c) + 1,
            low=Decimal(c) - 1,
            close=Decimal(c),
            volume=Decimal(100),
        )
        for i, c in enumerate(closes)
    ]
    paper.now = at
    return run.tick(
        venue="kraken", venue_obj=paper.venue, reader=lambda *_: paper.bars, home=paper.home, clock=lambda: paper.now
    )


def _last_tick(home: Path) -> dict:
    """The engine's latest tick record for the armed pack."""
    lines = [
        json.loads(line)
        for path in sorted((home / "journal").glob("*.jsonl"))
        for line in path.read_text().splitlines()
    ]
    return [r for r in lines if r.get("kind") == "tick" and r.get("pack") == PACK_ID][-1]


def _health(app, session: dict[str, str] | None) -> tuple[int, dict]:
    headers = [("Host", f"127.0.0.1:{TEST_PORT}")]
    if session is not None:
        headers.append(("Cookie", session["cookie"]))
    status, _headers, raw = _call(app, method="GET", path=ROUTE, headers=headers)
    return status, json.loads(raw)


def _write_tick(home: Path, *, ts: int, bar_ts: int | None = None, **detail) -> None:
    """A tick journaled the way the engine writes one, on a fresh candle unless ``bar_ts`` says otherwise."""
    directory = home / "journal"
    directory.mkdir(exist_ok=True)
    record = {
        "kind": "tick",
        "ts": ts,
        "venue": "kraken",
        "pack": PACK_ID,
        "bar_ts": (ts - HOUR) * 1000 if bar_ts is None else bar_ts,
        "detail": {"pair": PAIR, "mode": "paper", "reason": "entry", "entry_qty": "0", **detail},
    }
    with (directory / "hand-written.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record) + "\n")


def test_a_buy_the_engine_held_for_the_daily_loss_limit_reads_as_held_not_refused(home):
    _arm(home, limit="5")  # 5% of 1000: 50
    paper = _Paper(home)
    assert _fresh_tick(paper, "10", "12", at=T0) == 0  # entry
    assert _fresh_tick(paper, "10", "12", "8.5", at=T0 + HOUR) == 0  # sold at a loss past 5%

    app = _app(home, now=T0 + HOUR)
    status, before = _health(app, _session(app))
    assert status == 200, before
    assert before["state"] == "filled"
    assert before["held_reason"] is None

    assert _fresh_tick(paper, "10", "12", "8.5", "12", at=T0 + 2 * HOUR) == 0  # an entry signal, held
    assert _last_tick(home)["detail"]["intent_refused"] == "daily_loss_limit"

    app = _app(home, now=T0 + 2 * HOUR)
    status, body = _health(app, _session(app))
    assert status == 200, body
    assert (body["state"], body["held_reason"]) == ("held", "daily_loss_limit")
    assert body["last_success"] == T0 + 2 * HOUR
    assert body["armed"] is True
    assert (body["venue"], body["pair"], body["pack_id"]) == ("kraken", PAIR, PACK_ID)


def test_an_engine_hold_on_old_candles_reads_as_stale_candles(home):
    # The paper fixture's bars are from 1970, so every candle the tick read is stale.
    _arm(home, limit="5")
    paper = _Paper(home)
    assert paper.tick("10", "12", at=T0) == 0
    assert paper.tick("10", "12", "8.5", at=T0 + HOUR) == 0
    assert paper.tick("10", "12", "8.5", "12", at=T0 + 2 * HOUR) == 0
    assert _bar_record(home, 3)["intent_refused"] == "daily_loss_limit"

    app = _app(home, now=T0 + 2 * HOUR)
    status, body = _health(app, _session(app))

    assert status == 200, body
    assert (body["state"], body["held_reason"]) == ("stale_candles", None)


def test_a_held_check_on_a_stale_candle_reads_as_stale_candles(home):
    _arm(home, limit="5")
    _write_tick(home, ts=T0, intent_refused="daily_loss_limit", bar_ts=(T0 - 30 * HOUR) * 1000)

    app = _app(home, now=T0 + 1)
    status, body = _health(app, _session(app))

    assert status == 200, body
    assert (body["state"], body["held_reason"]) == ("stale_candles", None)
    assert body["last_success"] is None


def test_an_out_of_date_held_check_reads_as_stale_check(home):
    _arm(home, limit="5")
    _write_tick(home, ts=T0, intent_refused="daily_loss_limit")

    app = _app(home, now=T0 + 3 * 24 * HOUR)  # three days, no check since
    status, body = _health(app, _session(app))

    assert status == 200, body
    assert (body["state"], body["held_reason"]) == ("stale_check", None)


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
