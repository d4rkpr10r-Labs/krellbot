"""Research opening-fill decisions can stress the same book without silently swapping its identity."""

import json
import sqlite3
from contextlib import closing
from decimal import Decimal

from krellbot.application.observation_store import ObservationStore
from krellbot.application.spot_variants import _digest
from tests import test_research_recorded_depth as recorded
from tests.test_depth_constrained_fills import PATH
from tests.test_ns06_api import _post_json
from tests.test_ns06_jobs import _auth_headers, _bootstrap_session, _build_app

study = recorded.study
STAMP = recorded.STAMP

DELAY = {"model": "recorded_latency_v1", "delay_ms": 15000}


def source(study):
    app, job, path, headers, add, _sample = study
    add(STAMP - 500)
    status, _, report = recorded._get(app, path, headers)
    assert status == 200
    selection = {"job_id": job, "bar_ts": STAMP, "study_sha256": report["study_sha256"]}
    payload = {
        "venue": "kraken",
        "pair": "SUIUSD",
        "sequence": 1,
        "side": "buy",
        "quantity": report["original"]["qty"],
        "limit": None,
        "research": selection,
    }
    app = _build_app(app.state.krellbot.home)
    csrf, sid = _bootstrap_session(app)

    def post(*, token=csrf, **changes):
        status, _, raw, _ = _post_json(app, PATH, payload | changes, headers=_auth_headers(token, sid))
        return status, json.loads(raw)

    return add, report, payload, post


def test_old_sequence_uses_run_costs_and_measures_delay_from_open_not_last_snapshot(study):
    add, original, payload, post = source(study)
    for i in range(1, 73):
        add(STAMP + i * 15000 - 500)
    assert post(token="")[0] == 403
    status, row = post(sensitivity=DELAY)
    assert status == 200
    variants = row.pop("sensitivity")
    assert variants["baseline_sha256"] == row["receipt_sha256"]
    assert row.pop("receipt_sha256") == _digest(row)
    assert row["research"] == {
        **payload["research"],
        **{k: original[k] for k in ("original", "receipt_sha256", "run_id")},
    }
    assert row["book_sha256"] == original["book_sha256"]
    assert row["fee_bps"] == 10 and Decimal(row["fee"]) == Decimal("0.2005")
    assert [(v["sequence"], v["effective_delay_ms"]) for v in variants["variants"]] == [
        (1, 0),
        (1, 0),
        (3, 29500),
        (3, 29500),
    ]
    status, row = post(queue={"model": "fifo_takers_v1", "ahead": "1.5", "repeats": 2})
    assert status == 200
    assert [Decimal(order["filled"]) for order in row["queue"]["orders"]] == [Decimal("0.5"), 0]
    assert row["fee_bps"] == 10 and row["research"]["original"] == original["original"]
    del payload["research"]
    status, manual = post(sensitivity=DELAY)
    assert status == 200 and manual["sequence"] == 1 and manual["observed_ms"] == STAMP - 500
    assert "research" not in manual and manual["fee_bps"] == 40
    assert manual["sensitivity"]["variants"][2]["sequence"] == 2


def test_delay_cannot_use_later_depth_after_an_intervening_gap(study):
    add, original, _, post = source(study)
    add(STAMP + 14000, gap="provider_unavailable")
    add(STAMP + 28500)
    status, row = post(sensitivity=DELAY)
    assert status == 200 and row["research"]["original"] == original["original"]
    for item in row["sensitivity"]["variants"][2:]:
        assert item["reason"] == "gap" and "filled" not in item


def test_refuse_a_replaced_book_or_newer_asof_observation_and_any_foreign_order(home, study):
    add, _, payload, post = source(study)
    selection = payload["research"]
    assert post()[0] == 200
    for change in (
        {"venue": "coinbase", "pair": "SUI-USD"},
        {"pair": "ETHUSD"},
        {"sequence": 2},
        {"side": "sell"},
        {"quantity": "1"},
        {"limit": "100"},
        {"research": dict(selection, study_sha256="d" * 64)},
        {"research": dict(selection, bar_ts=STAMP + 1)},
        {"research": dict(selection, job_id="unrelated")},
    ):
        status, error = post(**change)
        assert status == 409 and "filled" not in error
    for bad in (None, dict(selection, fee_bps=0), dict(selection, bar_ts=True), dict(selection, job_id="../x")):
        assert post(research=bad)[0] == 400
    store = ObservationStore(home)
    row = store.history("spot-kraken", "SUIUSD")[0]
    with closing(sqlite3.connect(store.path)) as conn, conn:
        conn.execute("UPDATE observation_v1 SET sample=?", (json.dumps(dict(row["sample"], asks=[["222", "50"]])),))
    assert post()[0] == 409
    with closing(sqlite3.connect(store.path)) as conn, conn:
        conn.execute("UPDATE observation_v1 SET sample=?", (json.dumps(row["sample"]),))
    assert post()[0] == 200
    add(STAMP)
    assert post()[0] == 409
