"""Depth and delay studies use contiguous recorded books, read nothing past the one they use and keep the receipt."""

import json
import sqlite3
import sys
import threading
from contextlib import closing
from decimal import Decimal as D

import pytest

from krellbot.application import spot_depth
from krellbot.application.observation_store import ObservationStore
from krellbot.application.spot_variants import _digest
from krellbot.data import spot_books
from tests.test_depth_constrained_fills import BOOK, PATH
from tests.test_ns06_api import TEST_PORT, _post_json, asgi_call
from tests.test_ns06_jobs import _auth_headers, _bootstrap_session
from tests.test_paper_vs_replay_attribution import _build_app, _tree
from tests.test_public_spot_books import COINBASE

STUDY = {"model": "recorded_latency_v1", "delay_ms": 20000}
AT = 1789999900000
# Text that is not JSON, and JSON nested too deeply to parse.
DAMAGE = ["{", "[" * 100_000 + "]" * 100_000]


@pytest.fixture
def scenario(home, monkeypatch):
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    wire = dict(COINBASE, **{k: [[*level, 1] for level in levels] for k, levels in BOOK.items()})
    monkeypatch.setattr(spot_books, "_fetch", lambda *_: json.dumps(wire).encode())
    book = spot_books.observe("coinbase", "ETH-USD")

    def setup(*, gap=None, damaged=False, offsets=(0, 15000, 30000, 45000)):
        """Four books, 15 s apart unless offsets say otherwise. The third shows thinner, dearer asks."""
        archive = ObservationStore(home)
        for i, offset in enumerate(offsets):
            at = AT + offset
            sample = dict(book, observed_ms=at)
            if i == 2:
                sample["asks"] = [["102", "0.4"], ["101" if damaged else "103", "0.6"]]
            if i == 1 and gap == "invalid_book":
                sample = None
            # The clock reads the row's own time, so a row stamped before the last one is a clock that
            # stepped back, as the recorder writes it.
            assert archive.append(
                "spot-coinbase",
                "ETH-USD",
                sample=sample,
                observed_ms=at,
                next_due_ms=at + 15000,
                expires_ms=None,
                rules_digest=None,
                gap=gap if i == 1 else None,
                now_ms=at,
            )

        def post(token=csrf, **options):
            data = {
                "venue": "coinbase",
                "pair": "ETH-USD",
                "sequence": 1,
                "side": "buy",
                "quantity": "5",
                "limit": None,
                **options,
            }
            status, _, body, _ = _post_json(app, PATH, data, headers=_auth_headers(token, session))
            return status, json.loads(body)

        post.app, post.session = app, session
        return post

    return setup


def _damage(home, sequence, text):
    with closing(sqlite3.connect(ObservationStore(home).path)) as db, db:
        db.execute("UPDATE observation_v1 SET sample=? WHERE provider='spot-coinbase' AND sequence=?", (text, sequence))


def test_first_eligible_observation_after_delay_and_depth_only_effect(scenario, home):
    post = scenario()
    before = _tree(home)
    baseline = post()[1]
    status, row = post(sensitivity=STUDY)
    assert status == 200
    assert row == post(sensitivity=STUDY)[1]
    sensitivity = row.pop("sensitivity")
    assert row == baseline
    assert sensitivity.pop("study_sha256") == _digest(sensitivity)
    assert sensitivity["baseline_sha256"] == baseline["receipt_sha256"]
    variants = sensitivity["variants"]
    assert [(v["levels"], v["delay_ms"], v["sequence"], v["effective_delay_ms"]) for v in variants] == [
        (1, 0, 1, 0),
        (50, 0, 1, 0),
        (1, 20000, 3, 30000),
        (50, 20000, 3, 30000),
    ]
    assert [D(v["filled"]) for v in variants] == [D("1.5"), D(2), D("0.4"), D(1)]
    assert [D(v["cash_delta"]) for v in variants] == [-D(p) * D("1.012") for p in ("150", "200.5", "40.8", "102.6")]
    assert variants[1]["ledger_delta_sha256"] == baseline["ledger_delta_sha256"]
    assert variants[1]["ordered_fill_sha256"] == baseline["ordered_fill_sha256"]
    assert all(v["status"] == "partial" for v in variants)
    assert _tree(home) == before


@pytest.mark.parametrize(
    "gap,damaged,offsets,reason",
    [
        ("missed_interval", False, None, "gap"),
        ("invalid_book", False, None, "gap"),
        (None, True, None, "invalid_book"),
        # The clock stepped back: the third book is stamped before the second.
        (None, False, (0, 15000, 5000, 45000), "gap"),
        # Reads paused for two intervals, with no gap recorded.
        (None, False, (0, 15000, 45000, 60000), "gap"),
    ],
)
def test_never_bridge_missing_or_malformed_observations(scenario, gap, damaged, offsets, reason):
    post = scenario(gap=gap, damaged=damaged, **({"offsets": offsets} if offsets else {}))
    status, row = post(sensitivity=STUDY)
    assert status == 200
    for variant in row["sensitivity"]["variants"][2:]:
        assert variant["status"] == "unavailable" and variant["reason"] == reason and "filled" not in variant


def test_exact_boundary_queue_reuse_missing_tail_and_closed_shape(scenario):
    post = scenario()
    queue = {"model": "fifo_takers_v1", "ahead": "1", "repeats": 2}
    status, row = post(queue=queue, sensitivity=dict(STUDY, delay_ms=15000))
    assert status == 200
    one, full = row["sensitivity"]["variants"][2:]
    assert full["sequence"] == one["sequence"] == 2
    assert D(one["filled"]) == D("0.5") and D(full["filled"]) == 1
    status, row = post(sequence=4, sensitivity=STUDY)
    assert status == 200 and row["sensitivity"]["variants"][2]["reason"] == "not_recorded"
    for bad in (
        None,
        {},
        dict(STUDY, model="new"),
        dict(STUDY, extra=1),
        *[dict(STUDY, delay_ms=d) for d in (True, "1", 0, -1, 300001)],
    ):
        assert post(sensitivity=bad)[0] == 400


def test_a_later_book_with_nothing_inside_the_limit_is_a_known_zero_fill_not_unknown(scenario):
    status, row = scenario()(limit="101", sensitivity=STUDY)
    assert status == 200
    variants = row["sensitivity"]["variants"]
    assert [(v["status"], D(v["filled"])) for v in variants] == [
        ("partial", D("1.5")),
        ("partial", 2),
        ("unfilled", 0),
        ("unfilled", 0),
    ]
    assert all(D(v["fee"]) == D(v["cash_delta"]) == 0 and v["sequence"] == 3 for v in variants[2:])


@pytest.mark.parametrize("text", DAMAGE)
def test_only_the_rows_from_the_chosen_book_to_the_delayed_book_are_read(scenario, home, text):
    post = scenario()
    study = dict(STUDY, delay_ms=15000)
    clean = post(sequence=2, sensitivity=study)
    assert clean[0] == 200 and clean[1]["sensitivity"]["variants"][3]["sequence"] == 3
    # Unreadable rows before the chosen book and after the delayed one change nothing.
    for sequence in (1, 4):
        _damage(home, sequence, text)
    assert post(sequence=2, sensitivity=study) == clean


@pytest.mark.parametrize("text", DAMAGE)
def test_an_unreadable_row_on_the_way_leaves_only_the_delayed_rows_unknown(scenario, home, text):
    post = scenario()
    clean = post(sensitivity=STUDY)[1]
    _damage(home, 2, text)
    status, row = post(sensitivity=STUDY)
    assert status == 200
    study, before = row.pop("sensitivity"), clean.pop("sensitivity")
    assert row == clean
    assert study["variants"][:2] == before["variants"][:2]
    assert [(v["status"], v["reason"]) for v in study["variants"][2:]] == [("unavailable", "invalid_book")] * 2
    assert study.pop("study_sha256") == _digest(study)


def test_a_failed_read_of_the_later_books_keeps_the_estimate_and_leaves_only_the_delayed_rows_unknown(
    scenario, monkeypatch
):
    post = scenario()
    clean = post(sensitivity=STUDY)[1]
    connect = ObservationStore._connect

    def locked(self):
        # The chosen book reads as before. The read of the books after it finds the archive still locked.
        if sys._getframe(1).f_code.co_name == "_delayed":
            raise sqlite3.OperationalError("database is locked")
        return connect(self)

    monkeypatch.setattr(ObservationStore, "_connect", locked)
    status, row = post(sensitivity=STUDY)
    assert status == 200
    study, before = row.pop("sensitivity"), clean.pop("sensitivity")
    assert row == clean
    assert study["variants"][:2] == before["variants"][:2]
    assert [(v["status"], v["reason"]) for v in study["variants"][2:]] == [("unavailable", "read_failed")] * 2
    assert study.pop("study_sha256") == _digest(study)


def test_the_study_reads_its_books_off_the_event_loop(scenario, monkeypatch):
    post = scenario()
    # The test harness runs the event loop on this thread.
    loop_thread = threading.current_thread()
    on_loop = []
    connect = ObservationStore._connect

    def tracked(self):
        on_loop.append(threading.current_thread() is loop_thread)
        return connect(self)

    monkeypatch.setattr(ObservationStore, "_connect", tracked)
    status, row = post(sensitivity=STUDY)
    assert status == 200 and row["sensitivity"]["variants"][3]["sequence"] == 3
    assert on_loop and not any(on_loop)


def test_a_study_meets_the_same_session_csrf_origin_and_host_gate_before_any_read(scenario, monkeypatch):
    post = scenario()
    monkeypatch.setattr(spot_depth, "simulate", lambda *_, **__: pytest.fail("simulated before the gate"))
    data = {"venue": "coinbase", "pair": "ETH-USD", "sequence": 1, "side": "buy", "quantity": "5", "limit": None}
    body = json.dumps({**data, "sensitivity": STUDY}).encode()
    loopback = f"127.0.0.1:{TEST_PORT}"
    cookie = ("Cookie", f"krellbot_session={post.session}")
    for host, origin, csrf, detail in [
        (loopback, f"http://{loopback}", "", "csrf required"),
        (loopback, "http://evil.example", "x", "origin not loopback"),
        (f"evil.example:{TEST_PORT}", f"http://{loopback}", "x", "loopback only"),
    ]:
        headers = [("Host", host), ("Origin", origin), ("X-Krellbot-CSRF", csrf), cookie]
        headers.append(("Content-Type", "application/json"))
        status, _, answer, _ = asgi_call(post.app, method="POST", path=PATH, body=body, headers=headers)
        assert (status, json.loads(answer)) == (403, {"detail": detail})
