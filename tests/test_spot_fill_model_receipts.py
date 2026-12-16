"""Spot receipts report the simulated model without altering the original receipt."""

import json

import pytest

from krellbot.api.jobs import receipt_canonical_sha256
from tests.test_ns06_jobs import _bootstrap_session, _build_app
from tests.test_pack_evidence_binding import _fixture_pack, _get, _read_headers
from tests.test_paper_vs_replay_attribution import _eth_engine_run
from tests.test_research_batch_records_every_member import _batch, _inputs, _member, _single
from tests.test_research_portfolio_job_records_refusals import _portfolio, _revision
from tests.test_research_sweep_trial_ledger import _run, _sweep
from tests.test_research_walk_forward import _walk_forward, _wf_inputs


def _models(app, path, csrf, session):
    status, body = _get(app, path, [*_read_headers(csrf, session), ("X-Krellbot-Fill-Models", "1")])
    assert status == 200
    return body["fill_models"]


def test_model_registry_never_infers_depth_from_a_bar():
    from krellbot.domain.spot_fill_models import REGISTRY, declaration

    assert set(REGISTRY) == {"bar_close", "next_open", "depth_constrained", "grid_cross", "isolated_mark"}
    for name in ("bar_close", "next_open", "grid_cross", "isolated_mark"):
        model = declaration(name, "1h")
        assert model["size"] == "unknown"
        assert model["resolution"] == "bar" and model["timeframe"] == "1h"
        assert model["assumptions"] and model["version"] == 1
    depth = declaration("depth_constrained", "1h")
    assert depth["resolution"] == "order_book"
    assert depth["size"] == "unknown"
    assert "book" in depth["assumptions"]
    with pytest.raises(ValueError):
        declaration("unknown", "1h")


def test_new_paper_ticks_declare_the_pricing_close_and_keep_old_evidence_unknown(home):
    _eth_engine_run(home)
    app = _build_app(home)
    headers = _read_headers(*_bootstrap_session(app))
    status, body = _get(app, "/api/v1/paper/ledger", headers)
    assert status == 200
    rows = [row for row in body["events"] if row["kind"] == "tick"]
    assert len(rows) == 24
    for row in rows:
        model = row["detail"]["fill_model"]
        assert model["id"] == "bar_close"
        assert model["size"] == "unknown"
        assert model["timeframe"] == "1h" and "forming" in model["assumptions"]


def test_stored_model_binds_the_unchanged_receipt_and_refuses_tampering(home):
    csv, _, pack, stamps = _inputs(home)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    job = _run(app, csrf, session, _single(pack, _member(csv, stamps[0], stamps[-1])))
    path = f"/api/v1/jobs/{job}/result"
    status, result = _get(app, path, _read_headers(csrf, session))
    assert status == 200 and set(result) == {"legacy_receipt", "trace"}
    (row,) = _models(app, path, csrf, session)
    assert row["model"]["id"] == "next_open"
    assert row["model"]["timeframe"] == "1h"
    assert row["model"]["size"] == "unknown"
    assert row["receipt_canonical_sha256"] == receipt_canonical_sha256(result["legacy_receipt"])
    restarted = _build_app(home)
    assert _models(restarted, path, *_bootstrap_session(restarted)) == [row]
    sidecar = home / "research-fill-models" / f"{job}.json"
    recorded = json.loads(sidecar.read_text())
    recorded[0]["model"]["size"] = "known"
    sidecar.write_text(json.dumps(recorded))
    assert _models(app, path, csrf, session) is None
    sidecar.unlink()
    assert _models(app, path, csrf, session) is None


def test_every_scored_member_declares_a_model(home):
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    csv, _, pack, stamps = _inputs(home)
    batch = _batch(pack, [_member(csv, stamps[0], stamps[8]), _member(csv, stamps[9], stamps[-1])])
    portfolio = _portfolio(
        [{"revision_id": _revision(home, _fixture_pack()), "dataset_csv": str(csv)}],
        starting_capital="10000",
        from_ms=0,
        to_ms=2**53 - 1,
    )
    csv, grid, stamps = _wf_inputs(home)
    for route, payload, count in (
        ("batch", batch, 2),
        ("portfolio", portfolio, 1),
        ("sweep", _sweep(grid, csv, stamps), 9),
        ("walk-forward", _walk_forward(grid, csv, stamps), 16),
    ):
        job = _run(app, csrf, session, payload)
        rows = _models(app, f"/api/v1/jobs/{job}/{route}", csrf, session)
        assert len(rows) == count
        for row in rows:
            assert len(row["run_id"]) == 64
            assert row["model"]["id"] == "next_open" and row["model"]["size"] == "unknown"


def test_batch_omits_refusals_and_rechecks_recorded_receipt(home):
    csv, _, pack, stamps = _inputs(home)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    selected = [_member(csv, stamps[0], stamps[-1]), _member(csv, stamps[-1] + 3600000, stamps[-1] + 7200000)]
    job = _run(app, csrf, session, _batch(pack, selected))
    path = f"/api/v1/jobs/{job}/batch"
    (row,) = _models(app, path, csrf, session)
    file = home / "research-batches" / f"{job}.json"
    batch = json.loads(file.read_text())
    receipt = batch["members"][0]["receipt"]
    assert row["receipt_canonical_sha256"] == receipt_canonical_sha256(receipt)
    receipt["tf"] = "4h"
    file.write_text(json.dumps(batch))
    assert _models(app, path, csrf, session) is None


def test_paper_operator_close_records_its_pricing_model(home):
    from krellbot.run import CLOSE_REASON
    from tests.test_close_position_sells_only_owned_qty import _PaperMarket, _records

    assert _PaperMarket(home).close().ok
    (detail,) = [row["detail"] for row in _records(home) if row["detail"].get("reason") == CLOSE_REASON]
    assert detail["fill_model"]["id"] == "bar_close"
    assert detail["fill_model"]["timeframe"] == "1h"


def test_paper_model_is_bound_to_the_exact_journal_line_and_occurrence(home):
    from krellbot import journal
    from krellbot.domain.spot_fill_models import declaration

    detail = {"mode": "paper", "pair": "ETH-USD", "reason": "entry"}
    tick = {"ts": 1700000000, "kind": "tick", "venue": "coinbase", "pack": "demo", "bar_ts": 1, "detail": detail}
    path = journal.append(tick)
    model = declaration("bar_close", "1h")
    journal.append({**tick, "detail": {**detail, "fill_model": model}})
    lines = path.read_bytes().splitlines()
    assert lines[0] == lines[1] and b"fill_model" not in lines[1]
    first, second = journal.read_records_lenient(home)
    assert "fill_model" not in first["detail"]
    assert second["detail"]["fill_model"] == model
    evidence = home / "paper-fill-models" / path.name
    original = evidence.read_bytes()
    evidence.write_bytes(original.replace(b"1h", b"4h"))
    assert "fill_model" not in journal.read_records_lenient(home)[1]["detail"]
    evidence.write_bytes(original)
    path.write_bytes(path.read_bytes().replace(b"ETH-USD", b"BTC-USD"))
    assert "fill_model" not in journal.read_records_lenient(home)[1]["detail"]


def test_failed_paper_model_write_preserves_journal_and_unknown_evidence(home):
    from krellbot import journal
    from krellbot.domain.spot_fill_models import declaration

    (home / "paper-fill-models").write_bytes(b"file")
    detail = {"mode": "paper", "pair": "ETH-USD", "fill_model": declaration("bar_close", "1h")}
    path = journal.append(
        {"ts": 1700000000, "kind": "tick", "venue": "coinbase", "pack": "demo", "bar_ts": 1, "detail": detail}
    )
    assert b"ETH-USD" in path.read_bytes()
    assert "fill_model" not in journal.read_records_lenient(home)[0]["detail"]


def test_paper_sidecar_never_copies_unrecognized_model_data(home):
    from krellbot import journal

    detail = {"mode": "paper", "fill_model": {"id": "bar_close", "private_note": "must stay local"}}
    path = journal.append(
        {"ts": 1700000000, "kind": "tick", "venue": "coinbase", "pack": "demo", "bar_ts": 1, "detail": detail}
    )
    assert not (home / "paper-fill-models" / path.name).exists()
    assert "fill_model" not in journal.read_records_lenient(home)[0]["detail"]


@pytest.mark.parametrize("limit", ["bytes", "records"])
def test_oversized_paper_evidence_preserves_receipts_and_order_state(home, limit):
    from krellbot import journal

    _eth_engine_run(home)
    (evidence,) = (home / "paper-fill-models").glob("*.jsonl")
    original = evidence.read_bytes()
    if limit == "bytes":
        padded = original + b" " * (8 * 1024 * 1024 - len(original) - 1) + b"\n"
    else:
        padded = original + b"\n" * (32768 - original.count(b"\n"))
    evidence.write_bytes(padded)
    receipts = journal.read_records_lenient(home)
    ticks = [row for row in receipts if row["kind"] == "tick"]
    assert len(ticks) == 24
    for tick in ticks:
        assert tick["detail"].pop("fill_model")["id"] == "bar_close"

    evidence.write_bytes(padded + b"\n")
    before = {p: p.read_bytes() for p in home.rglob("*") if p.is_file()}
    assert journal.read_records_lenient(home) == receipts
    assert {p: p.read_bytes() for p in home.rglob("*") if p.is_file()} == before


def test_nonregular_model_evidence_never_opens_or_hides_receipts(home, monkeypatch):
    import os
    from pathlib import Path

    from krellbot import journal

    _eth_engine_run(home)
    (evidence,) = (home / "paper-fill-models").glob("*.jsonl")
    receipts = journal.read_records_lenient(home)
    for row in receipts:
        if row["kind"] == "tick":
            row["detail"].pop("fill_model")
    evidence.unlink()
    if hasattr(os, "mkfifo"):
        os.mkfifo(evidence)
    else:
        evidence.mkdir()

    # Fail before a blocking open can hang the test on a writerless pipe.
    original = Path.open

    def guard(path, *args, **kwargs):
        assert path != evidence
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", guard)
    assert journal.read_records_lenient(home) == receipts
