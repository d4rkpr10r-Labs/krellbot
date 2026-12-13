"""Latency studies are bounded to contiguous books and preserve the original fill."""

import json
from decimal import Decimal as D

import pytest

from krellbot.application.observation_store import ObservationStore
from krellbot.application.spot_variants import _digest
from krellbot.data import spot_books
from tests.test_depth_constrained_fills import BOOK, PATH
from tests.test_ns06_api import _post_json
from tests.test_ns06_jobs import _auth_headers, _bootstrap_session
from tests.test_paper_vs_replay_attribution import _build_app, _tree
from tests.test_public_spot_books import COINBASE

STUDY = {"model": "recorded_latency_v1", "delay_ms": 20000}
AT = 1789999900000


@pytest.fixture
def scenario(home, monkeypatch):
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    wire = dict(COINBASE, **{k: [[*level, 1] for level in levels] for k, levels in BOOK.items()})
    monkeypatch.setattr(spot_books, "_fetch", lambda *_: json.dumps(wire).encode())
    book = spot_books.observe("coinbase", "ETH-USD")

    def setup(*, gap=None, damaged=False):
        archive = ObservationStore(home)
        for i in range(4):
            at = AT + i * 15000
            sample = dict(book, observed_ms=at)
            if i == 2:
                sample["asks"] = [["102", "0.4"], ["101" if damaged else "103", "0.6"]]
            if i == 1 and gap == "invalid_book":
                sample = None
            assert archive.append(
                "spot-coinbase",
                "ETH-USD",
                sample=sample,
                observed_ms=at,
                next_due_ms=at + 15000,
                expires_ms=None,
                rules_digest=None,
                gap=gap if i == 1 else None,
            )

        def post(**options):
            data = {
                "venue": "coinbase",
                "pair": "ETH-USD",
                "sequence": 1,
                "side": "buy",
                "quantity": "5",
                "limit": None,
                **options,
            }
            status, _, body, _ = _post_json(app, PATH, data, headers=_auth_headers(csrf, session))
            return status, json.loads(body)

        return post

    return setup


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
    "gap,damaged,reason",
    [("missed_interval", False, "gap"), ("invalid_book", False, "gap"), (None, True, "invalid_book")],
)
def test_never_bridge_missing_or_malformed_observations(scenario, gap, damaged, reason):
    post = scenario(gap=gap, damaged=damaged)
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
