"""A pack's evidence record is bound to the pack bytes on this machine.

``GET /api/v1/packs/{pack_id}/evidence`` serves evidence record v1, built
read-only by ``krellbot.application.pack_evidence`` from what is already
stored:

  * ``historical`` results are the research runs whose receipt names the
    receipt identity of the installed pack bytes (``pack_sha256``, M29.1):
    their run ids, coverage manifests (M29.2), simulated in-sample metrics
    and risk metrics (M29.3), and fee and slippage. A run of other bytes
    under the same pack id is refused, never shown.
  * ``forward_paper`` joins paper fills to the pack only through its paper
    journal ticks' ``entry_coid`` and ``stop_fill_ids``; a fill event's own
    ``pack`` field is never read. With no join the summary reads
    ``unavailable``.
  * ``live`` stays empty while the release is paper only.

Kinds never merge. A catalogue pack whose bytes are not installed reads
``not verifiable: pack bytes not installed``. ``license._normalize_catalogue``
keeps a catalogue entry's ``pack_sha256`` and evidence digest and still
drops every other unknown field.

Every candle and fill below is synthetic local data, never market data, and
every number is a backtest or paper fixture, never market performance.
"""

from __future__ import annotations

import base64
import builtins
import copy
import hashlib
import io
import json
import os
import time
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

import krellbot.backtest.receipt as receipt_module
from krellbot import license as kb_license
from krellbot import release_policy
from krellbot.api.jobs import canonical_receipt_bytes, receipt_canonical_sha256
from krellbot.application import pack_evidence, pack_library
from krellbot.application import paper as paper_app
from krellbot.backtest.receipt import pack_sha256 as receipt_pack_sha256
from krellbot.strategy_ir.v1 import strip_editor
from tests.test_ns06_api import TEST_PORT, asgi_call
from tests.test_ns06_jobs import _bootstrap_session, _build_app, _get_job, _submit_job
from tests.test_research_coverage_manifest import (
    DETERMINISM_CSV,
    DETERMINISM_PACK,
    PINNED_ENGINE_VERSION,
    PINNED_RECEIPT_DIGESTS,
    _lf_bytes,
)

PACK_ID = "sma-cross"
HOUR_MS = 3_600_000
# 2026-03-02T00:00:00Z, the fixture CSV's first bar.
T0_MS = 1_772_409_600_000
T0_S = T0_MS // 1000

RECORD_KEYS = {
    "schema_version",
    "pack_id",
    "pack_sha256",
    "verification",
    "published",
    "results",
    "methodology",
    "known_failure_modes",
    "fee_and_slippage",
    "validation",
    "evidence_sha256",
}
HISTORICAL_KEYS = {
    "kind",
    "basis",
    "label",
    "runs",
    "combined",
    "out_of_sample",
    "out_of_sample_reason",
    "refused",
    "trials",
}
HISTORICAL_RUN_KEYS = {
    "kind",
    "basis",
    "run_id",
    "pack_sha256",
    "receipt_canonical_sha256",
    "engine_version",
    "data_manifest_sha256",
    "market",
    "window",
    "costs",
    "coverage",
    "in_sample",
}
FORWARD_PAPER_KEYS = {"kind", "basis", "label", "binding", "summary", "reason", "ledger_truncated"}
LIVE_KEYS = {"kind", "results", "reason"}
NOT_INSTALLED = "not verifiable: pack bytes not installed"


# ---------------------------------------------------------------------------
# Synthetic inputs
# ---------------------------------------------------------------------------


def _write(path: Path, body: bytes | str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(body, str):
        body = body.encode("utf-8")
    path.write_bytes(body)
    return path


def _fixture_pack() -> dict:
    return json.loads(_lf_bytes(DETERMINISM_PACK).decode("utf-8"))


def _variant_pack() -> dict:
    """The fixture pack's id with other bytes: a 40% stop instead of 50%."""

    pack = _fixture_pack()
    pack["risk"]["stop"]["pct"] = 40
    return pack


def _identity(pack: dict) -> str:
    return receipt_pack_sha256(strip_editor(pack))


def _install_pack(home: Path, pack: dict) -> Path:
    """Write ``pack`` into the library as ``<home>/packs/<id>.json``."""

    return _write(home / "packs" / f"{pack['id']}.json", json.dumps(pack, indent=2) + "\n")


def _fixture_csv(home: Path) -> Path:
    return _write(home / "inputs" / "fixture.csv", _lf_bytes(DETERMINISM_CSV))


# ---------------------------------------------------------------------------
# API helpers
# ---------------------------------------------------------------------------


def _read_headers(csrf: str, session: str) -> list[tuple[str, str]]:
    return [
        ("Host", f"127.0.0.1:{TEST_PORT}"),
        ("Origin", f"http://127.0.0.1:{TEST_PORT}"),
        ("X-Krellbot-CSRF", csrf),
        ("Cookie", f"krellbot_session={session}"),
    ]


def _get_raw(app, path: str, headers: list[tuple[str, str]], method: str = "GET"):
    status, flat, body, _cookies = asgi_call(app, method=method, path=path, headers=headers)
    return status, {k.lower(): v for k, v in flat}, body


def _get(app, path: str, headers: list[tuple[str, str]]):
    status, _flat, body = _get_raw(app, path, headers)
    return status, (json.loads(body) if body else None)


def _evidence(app, headers: list[tuple[str, str]], pack_id: str = PACK_ID) -> dict:
    status, flat, body = _get_raw(app, f"/api/v1/packs/{pack_id}/evidence", headers)
    assert status == 200, body
    assert flat.get("cache-control") == "no-store"
    record = json.loads(body)
    assert set(record) == RECORD_KEYS, sorted(record)
    return record


def _wait_terminal(app, csrf: str, session: str, job_id: str, timeout: float = 15.0) -> dict:
    deadline = time.monotonic() + timeout
    snap: dict | None = None
    while time.monotonic() < deadline:
        _s, snap = _get_job(app, csrf, session, job_id)
        if snap["state"] in {"succeeded", "failed", "cancelled", "interrupted"}:
            return snap
        time.sleep(0.01)
    raise AssertionError(f"job {job_id} never finished: {snap}")


def _request(pack_path: Path, csv_path: Path, **overrides) -> dict:
    payload: dict = {
        "kind": "research.backtest",
        "correlation_id": "evidence",
        "pack_path": str(pack_path),
        "dataset_csv": str(csv_path),
        "venue": "kraken",
        "fee_bps": 10,
        "slippage_bps": 20,
    }
    payload.update(overrides)
    return payload


def _run(app, csrf: str, session: str, payload: dict, *, expect: str = "succeeded") -> str:
    status, job = _submit_job(app, csrf, session, payload)
    assert status == 200, job
    final = _wait_terminal(app, csrf, session, job["id"])
    assert final["state"] == expect, final
    return job["id"]


def _job_reads(app, headers, job_id: str) -> dict:
    """What the M29.1-M29.3 routes serve for ``job_id``."""

    out = {}
    for name in ("result", "run", "coverage", "analytics"):
        status, body = _get(app, f"/api/v1/jobs/{job_id}/{name}", headers)
        assert status == 200, (name, body)
        out[name] = body
    return out


def _digest_without_itself(record: dict) -> str:
    rest = {key: value for key, value in record.items() if key != "evidence_sha256"}
    return hashlib.sha256(canonical_receipt_bytes(rest)).hexdigest()


def _stored_files(home: Path) -> dict[str, bytes]:
    """Every research store, side-car, pack and journal file under ``home``, by relative POSIX path."""

    return {
        path.relative_to(home).as_posix(): path.read_bytes()
        for path in sorted(home.rglob("*"))
        if path.is_file() and path.relative_to(home).parts[0].startswith(("research", "packs", "journal", "catalog"))
    }


# ---------------------------------------------------------------------------
# Paper journal and wallet (synthetic)
# ---------------------------------------------------------------------------


def _tick(*, ts: int, pack: str, pair: str, mode: str = "paper", venue: str = "kraken", **detail) -> dict:
    return {
        "ts": ts,
        "kind": "tick",
        "venue": venue,
        "pack": pack,
        "bar_ts": ts * 1000,
        "detail": {"pair": pair, "mode": mode, "owned_qty_after": "0", **detail},
    }


def _seed_journal(home: Path, records: list[dict]) -> None:
    lines = "".join(json.dumps(record, separators=(",", ":")) + "\n" for record in records)
    _write(home / "journal" / "2026-03.jsonl", lines)


def _fill(coid: str, pair: str, side: str, ts_ms: int, **extra) -> dict:
    return {"id": coid, "coid": coid, "pair": pair, "side": side, "qty": "10", "price": "1.5", "ts_ms": ts_ms, **extra}


def _seed_wallet(home: Path, venue: str, fills: list[dict]) -> None:
    body = {"venue": venue, "balances": {"USD": "1000"}, "open_orders": [], "recent_fills": fills, "seeded": True}
    _write(home / "run" / f"paper-{venue}.json", json.dumps(body, sort_keys=True))


STOP_FILL = f"stop-SUIUSD-{T0_MS + 3 * HOUR_MS}"


def _seed_paper_runs(home: Path) -> None:
    """One paper run of the pack, one of another pack, and fills the journal never names.

    * ``sma-cross`` on kraken SUIUSD bought under ``kb-entry-1`` and its stop
      filled as ``STOP_FILL``; both fills join through its ticks.
    * ``other-pack`` bought BTCUSD under ``kb-other-1``: not this pack's.
    * ``manual-sell-9`` is a SUIUSD sell no tick names: never attributed.
    * A ``live`` tick of ``sma-cross`` names ``manual-sell-9`` as its entry:
      live ticks are never read as paper, so it joins nothing.
    """

    _seed_journal(
        home,
        [
            _tick(ts=T0_S + 3600, pack=PACK_ID, pair="SUIUSD", entry_coid="kb-entry-1"),
            _tick(ts=T0_S + 3600, pack="other-pack", pair="BTCUSD", entry_coid="kb-other-1"),
            _tick(ts=T0_S + 3 * 3600, pack=PACK_ID, pair="SUIUSD", entry_coid="", stop_fill_ids=[STOP_FILL]),
            _tick(ts=T0_S + 4 * 3600, pack=PACK_ID, pair="SUIUSD", mode="live", entry_coid="manual-sell-9"),
        ],
    )
    _seed_wallet(
        home,
        "kraken",
        [
            _fill("kb-entry-1", "SUIUSD", "buy", T0_MS + HOUR_MS + 5),
            _fill("kb-other-1", "BTCUSD", "buy", T0_MS + HOUR_MS + 6),
            _fill(STOP_FILL, "SUIUSD", "sell", T0_MS + 3 * HOUR_MS, kind="stop", order_coid="kb-entry-1"),
            _fill("manual-sell-9", "SUIUSD", "sell", T0_MS + 4 * HOUR_MS),
        ],
    )


# ---------------------------------------------------------------------------
# 1. Binding to the pack bytes
# ---------------------------------------------------------------------------


def test_a_research_run_of_the_installed_pack_bytes_binds_to_its_evidence(home: Path) -> None:
    pack_path = _install_pack(home, _fixture_pack())
    csv_path = _fixture_csv(home)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    headers = _read_headers(csrf, session)
    job_id = _run(app, csrf, session, _request(pack_path, csv_path))
    reads = _job_reads(app, headers, job_id)
    receipt = reads["result"]["legacy_receipt"]
    run = reads["run"]["run"]

    record = _evidence(app, headers)

    local = _identity(json.loads(pack_path.read_text(encoding="utf-8")))
    assert record["schema_version"] == "1"
    assert record["pack_id"] == PACK_ID
    assert record["pack_sha256"] == local == receipt["pack_sha256"] == run["inputs"]["pack_sha256"]
    assert record["verification"] == "bound"
    assert record["published"] is None
    assert set(record["results"]) == {"historical", "forward_paper", "live"}

    historical = record["results"]["historical"]
    assert set(historical) == HISTORICAL_KEYS
    assert historical["kind"] == "historical"
    assert historical["basis"] == "simulated"
    assert "simulated" in historical["label"].lower()
    assert "not market performance" in historical["label"].lower()
    [entry] = historical["runs"]
    assert set(entry) == HISTORICAL_RUN_KEYS
    assert entry == {
        "kind": "historical",
        "basis": "simulated",
        "run_id": run["run_id"],
        "pack_sha256": local,
        "receipt_canonical_sha256": run["receipt_canonical_sha256"],
        "engine_version": receipt["engine_version"],
        "data_manifest_sha256": receipt["data_manifest_sha256"],
        "market": {"venue": "kraken", "pair": "SUIUSD", "tf": "1h"},
        "window": {"from_ms": None, "to_ms": None, "holdout_from_ms": None, "holdout_to_ms": None},
        "costs": {
            "fee_model": "taker, per side",
            "fee_bps": 10,
            "slippage_bps": 20,
            "slippage_mult": receipt["slippage_mult"],
        },
        "coverage": reads["coverage"]["coverage"],
        "in_sample": {"metrics": receipt["metrics"], "risk": reads["analytics"]["risk"]},
    }
    assert entry["receipt_canonical_sha256"] == receipt_canonical_sha256(receipt)
    # Decimal strings stay exact: the risk block is the side-car's text, never a float.
    risk = entry["in_sample"]["risk"]
    for key in ("bars_per_year", "volatility_pct", "sharpe", "sortino", "win_rate_pct", "profit_factor", "expectancy"):
        assert risk[key] is None or isinstance(risk[key], str), key
    assert historical["refused"] == []
    assert historical["trials"] == {"runs_recorded": 1, "variants_tried": 1}
    assert historical["out_of_sample"] == "unavailable"
    assert "holdout" in historical["out_of_sample_reason"]
    costs = {
        "fee_model": "taker, per side",
        "fee_bps": 10,
        "slippage_bps": 20,
        "slippage_mult": receipt["slippage_mult"],
    }
    assert historical["combined"] == {
        "kind": "historical",
        "run_count": 1,
        "run_ids": [run["run_id"]],
        "markets": [{"venue": "kraken", "pair": "SUIUSD", "tf": "1h"}],
        "fee_and_slippage": [costs],
    }
    assert record["fee_and_slippage"] == {"historical": [costs], "forward_paper": []}
    assert record["validation"]["status"] == "in_sample_only"
    assert "out-of-sample" in record["validation"]["message"]
    assert record["evidence_sha256"] == _digest_without_itself(record)
    assert isinstance(record["methodology"], dict) and set(record["methodology"]) == {
        "historical",
        "forward_paper",
        "live",
    }
    assert record["known_failure_modes"] and all(isinstance(line, str) for line in record["known_failure_modes"])


def test_a_run_of_other_pack_bytes_under_the_same_pack_id_is_refused(home: Path) -> None:
    pack_path = _install_pack(home, _fixture_pack())
    variant_path = _write(home / "inputs" / "variant.json", json.dumps(_variant_pack()))
    csv_path = _fixture_csv(home)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    headers = _read_headers(csrf, session)
    bound_job = _run(app, csrf, session, _request(pack_path, csv_path))
    variant_job = _run(app, csrf, session, _request(variant_path, csv_path))
    # A failed run of the installed bytes is a trial, never a result.
    _run(
        app,
        csrf,
        session,
        _request(pack_path, csv_path, holdout_from_ms=T0_MS, holdout_to_ms=T0_MS + 100 * HOUR_MS),
        expect="failed",
    )
    bound_run = _job_reads(app, headers, bound_job)["run"]["run"]
    variant_run = _job_reads(app, headers, variant_job)["run"]["run"]
    assert variant_run["inputs"]["pack_sha256"] == _identity(_variant_pack()) != _identity(_fixture_pack())

    historical = _evidence(app, headers)["results"]["historical"]

    assert [entry["run_id"] for entry in historical["runs"]] == [bound_run["run_id"]]
    assert historical["refused"] == [{"run_id": variant_run["run_id"], "code": "pack_sha256_mismatch"}]
    assert historical["trials"] == {"runs_recorded": 3, "variants_tried": 2}


def test_changing_the_installed_pack_bytes_refuses_the_runs_of_the_old_bytes(home: Path) -> None:
    pack_path = _install_pack(home, _fixture_pack())
    csv_path = _fixture_csv(home)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    headers = _read_headers(csrf, session)
    old_run = _job_reads(app, headers, _run(app, csrf, session, _request(pack_path, csv_path)))["run"]["run"]
    assert _evidence(app, headers)["results"]["historical"]["runs"][0]["run_id"] == old_run["run_id"]

    _install_pack(home, _variant_pack())
    record = _evidence(app, headers)

    assert record["pack_sha256"] == _identity(_variant_pack())
    assert record["verification"] == "bound"
    historical = record["results"]["historical"]
    assert historical["runs"] == []
    assert historical["refused"] == [{"run_id": old_run["run_id"], "code": "pack_sha256_mismatch"}]
    assert historical["combined"]["run_count"] == 0
    assert record["validation"]["status"] == "no_results"
    assert record["fee_and_slippage"]["historical"] == []


def test_bind_refuses_evidence_whose_pack_sha256_does_not_match_the_local_bytes(home: Path) -> None:
    pack_path = _install_pack(home, _fixture_pack())
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    headers = _read_headers(csrf, session)
    _run(app, csrf, session, _request(pack_path, _fixture_csv(home)))
    record = _evidence(app, headers)
    local = _identity(_fixture_pack())

    assert pack_evidence.bind(copy.deepcopy(record), local_pack_sha256=local) == record

    with pytest.raises(pack_evidence.EvidenceRefused) as refused:
        pack_evidence.bind(copy.deepcopy(record), local_pack_sha256=_identity(_variant_pack()))
    assert refused.value.code == "pack_sha256_mismatch"
    # A fixed message chosen by code: it never echoes either digest.
    assert str(refused.value) == pack_evidence.EvidenceRefused("pack_sha256_mismatch").message
    assert local not in str(refused.value)

    # One run inside a record that claims these bytes, but names others.
    tampered = copy.deepcopy(record)
    tampered["results"]["historical"]["runs"][0]["pack_sha256"] = _identity(_variant_pack())
    with pytest.raises(pack_evidence.EvidenceRefused) as refused:
        pack_evidence.bind(tampered, local_pack_sha256=local)
    assert refused.value.code == "pack_sha256_mismatch"

    # Any other edit no longer matches the record's own digest.
    edited = copy.deepcopy(record)
    edited["results"]["historical"]["runs"][0]["in_sample"]["metrics"]["trade_count"] += 1
    with pytest.raises(pack_evidence.EvidenceRefused) as refused:
        pack_evidence.bind(edited, local_pack_sha256=local)
    assert refused.value.code == "evidence_digest_mismatch"

    # Evidence with no bytes to name never binds.
    with pytest.raises(pack_evidence.EvidenceRefused) as refused:
        pack_evidence.bind({**copy.deepcopy(record), "pack_sha256": None}, local_pack_sha256=local)
    assert refused.value.code == "pack_sha256_mismatch"


# ---------------------------------------------------------------------------
# 2. Kinds never merge
# ---------------------------------------------------------------------------


def test_historical_forward_paper_and_live_results_never_merge(home: Path) -> None:
    pack_path = _install_pack(home, _fixture_pack())
    _seed_paper_runs(home)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    headers = _read_headers(csrf, session)
    _run(app, csrf, session, _request(pack_path, _fixture_csv(home)))
    record = _evidence(app, headers)
    local = _identity(_fixture_pack())

    results = record["results"]
    for kind in ("historical", "forward_paper", "live"):
        assert results[kind]["kind"] == kind
    assert [entry["kind"] for entry in results["historical"]["runs"]] == ["historical"]
    assert [entry["kind"] for entry in results["forward_paper"]["summary"]["runs"]] == ["forward_paper"]
    assert results["live"]["results"] == []
    # Each kind keeps its own fee assumptions.
    assert [c["fee_bps"] for c in record["fee_and_slippage"]["historical"]] == [10]
    assert [c["fee_bps"] for c in record["fee_and_slippage"]["forward_paper"]] == [40]

    historical_run = results["historical"]["runs"][0]
    paper_run = results["forward_paper"]["summary"]["runs"][0]
    for kind, mixed in (
        ("historical", [historical_run, paper_run]),
        ("forward_paper", [paper_run, historical_run]),
        ("live", [historical_run]),
        ("live", [paper_run]),
    ):
        with pytest.raises(pack_evidence.EvidenceRefused) as refused:
            pack_evidence.combine(kind, mixed)
        assert refused.value.code == "kinds_mixed", kind
    with pytest.raises(pack_evidence.EvidenceRefused) as refused:
        pack_evidence.combine("backtest", [historical_run])
    assert refused.value.code == "unknown_kind"
    assert pack_evidence.combine("live", []) == {"kind": "live", "count": 0}

    # A record that files one kind's result under another is refused, not merged.
    moved = copy.deepcopy(record)
    moved["results"]["historical"]["runs"].append(copy.deepcopy(paper_run))
    with pytest.raises(pack_evidence.EvidenceRefused) as refused:
        pack_evidence.bind(moved, local_pack_sha256=local)
    assert refused.value.code == "kinds_mixed"
    moved = copy.deepcopy(record)
    moved["results"]["live"]["results"].append(copy.deepcopy(historical_run))
    with pytest.raises(pack_evidence.EvidenceRefused) as refused:
        pack_evidence.bind(moved, local_pack_sha256=local)
    assert refused.value.code == "kinds_mixed"
    renamed = copy.deepcopy(record)
    renamed["results"]["backtest"] = renamed["results"].pop("historical")
    with pytest.raises(pack_evidence.EvidenceRefused) as refused:
        pack_evidence.bind(renamed, local_pack_sha256=local)
    assert refused.value.code == "unknown_kind"


# ---------------------------------------------------------------------------
# 3. Catalogue packs without installed bytes
# ---------------------------------------------------------------------------


def _catalogue(*entries: dict) -> dict:
    return {"catalogue_version": "1", "packs": list(entries)}


def test_a_catalogue_pack_without_installed_bytes_reads_not_verifiable(home: Path) -> None:
    claimed = "a" * 64
    digest = "b" * 64
    kb_license.write_catalogue_cache(
        home,
        _catalogue(
            {
                "id": "free-dual-ma",
                "tier": "free",
                "version": "1.0.0",
                "pack_sha256": claimed,
                "evidence_sha256": digest,
            },
            {"id": "paid-triple", "tier": "paid", "version": "1.0.0"},
        ),
    )
    row = pack_library.install_from_catalogue(home, "free-dual-ma")
    # Install writes only the download-pending marker: no pack bytes.
    assert row["bucket"] == "download_pending"
    assert not (home / "packs" / "free-dual-ma.json").exists()
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    headers = _read_headers(csrf, session)

    record = _evidence(app, headers, "free-dual-ma")
    assert record["verification"] == NOT_INSTALLED
    assert record["pack_sha256"] is None
    assert record["results"] is None
    assert record["published"] == {
        "pack_sha256": claimed,
        "evidence_sha256": digest,
        "status": NOT_INSTALLED,
        "code": None,
    }
    assert record["validation"] == {"status": "not_verifiable", "message": NOT_INSTALLED}
    assert record["fee_and_slippage"] == {"historical": [], "forward_paper": []}
    assert record["evidence_sha256"] == _digest_without_itself(record)

    # A catalogue entry that was never installed reads the same, with no claim to show.
    other = _evidence(app, headers, "paid-triple")
    assert other["verification"] == NOT_INSTALLED
    assert other["published"] is None
    assert other["results"] is None


def test_a_catalogue_claim_is_checked_against_the_installed_pack_bytes(home: Path) -> None:
    _install_pack(home, _fixture_pack())
    local = _identity(_fixture_pack())
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    headers = _read_headers(csrf, session)

    kb_license.write_catalogue_cache(home, _catalogue({"id": PACK_ID, "tier": "free", "pack_sha256": local}))
    assert _evidence(app, headers)["published"] == {
        "pack_sha256": local,
        "evidence_sha256": None,
        "status": "matches",
        "code": None,
    }

    other = _identity(_variant_pack())
    kb_license.write_catalogue_cache(
        home, _catalogue({"id": PACK_ID, "tier": "free", "pack_sha256": other, "evidence_sha256": "c" * 64})
    )
    record = _evidence(app, headers)
    assert record["published"] == {
        "pack_sha256": other,
        "evidence_sha256": "c" * 64,
        "status": "refused",
        "code": "pack_sha256_mismatch",
    }
    # The local record still binds the installed bytes, not the catalogue's claim.
    assert record["pack_sha256"] == local
    assert record["verification"] == "bound"


# ---------------------------------------------------------------------------
# 4. Forward paper: joined through the journal ticks, never the fill's pack
# ---------------------------------------------------------------------------


def test_forward_paper_summary_joins_fills_through_entry_coid_and_stop_fill_ids(home: Path) -> None:
    _install_pack(home, _fixture_pack())
    _seed_paper_runs(home)
    # Every fill event in the ledger carries an empty pack field.
    ledger = paper_app.project_forward_paper_ledger(home)
    assert {event["pack"] for event in ledger["events"] if event["kind"] == "fill"} == {""}
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)

    forward = _evidence(app, _read_headers(csrf, session))["results"]["forward_paper"]

    assert set(forward) == FORWARD_PAPER_KEYS
    assert forward["kind"] == "forward_paper"
    assert forward["basis"] == "paper"
    assert "not live" in forward["label"].lower()
    assert forward["reason"] is None
    assert forward["ledger_truncated"] is False
    assert forward["binding"]["by"] == "pack_id"
    assert forward["binding"]["pack_bytes_verified"] is False
    assert forward["summary"] == {
        "runs": [
            {
                "kind": "forward_paper",
                "venue": "kraken",
                "pair": "SUIUSD",
                "tick_count": 2,
                "first_tick_ts": T0_S + 3600,
                "last_tick_ts": T0_S + 3 * 3600,
                "fill_count": 2,
                "entry_fill_count": 1,
                "stop_fill_count": 1,
                "costs": {"fee_model": "taker, per side", "fee_bps": 40, "slippage_bps": 5},
            }
        ],
        "combined": {
            "kind": "forward_paper",
            "run_count": 1,
            "tick_count": 2,
            "fill_count": 2,
            "entry_fill_count": 1,
            "stop_fill_count": 1,
        },
    }
    # Counts only: no paper quantity, price or P&L is in the summary.
    text = json.dumps(forward)
    assert '"1.5"' not in text and "pnl" not in text.lower()


def test_forward_paper_never_joins_through_a_fill_events_pack_field(home: Path, monkeypatch) -> None:
    _install_pack(home, _fixture_pack())
    _seed_paper_runs(home)
    real = paper_app.project_forward_paper_ledger

    def ledger_naming_the_pack(path: Path) -> dict:
        body = real(path)
        for event in body["events"]:
            if event["kind"] == "fill":
                event["pack"] = PACK_ID
        return body

    monkeypatch.setattr(paper_app, "project_forward_paper_ledger", ledger_naming_the_pack)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)

    summary = _evidence(app, _read_headers(csrf, session))["results"]["forward_paper"]["summary"]

    # kb-other-1 and manual-sell-9 now say "sma-cross"; neither joins a tick.
    assert summary["combined"]["fill_count"] == 2
    assert [(r["venue"], r["pair"]) for r in summary["runs"]] == [("kraken", "SUIUSD")]


def test_forward_paper_summary_reads_unavailable_without_a_join(home: Path) -> None:
    _install_pack(home, _fixture_pack())
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    headers = _read_headers(csrf, session)

    forward = _evidence(app, headers)["results"]["forward_paper"]
    assert forward["summary"] == "unavailable"
    assert forward["reason"] == "No paper run of this pack is in the journal."

    # Paper ticks of the pack, but no fill under a coid they name.
    _seed_journal(home, [_tick(ts=T0_S, pack=PACK_ID, pair="SUIUSD", entry_coid="kb-entry-1")])
    _seed_wallet(home, "kraken", [_fill("kb-other-1", "SUIUSD", "buy", T0_MS), _fill("x-2", "SUIUSD", "sell", T0_MS)])
    forward = _evidence(app, headers)["results"]["forward_paper"]
    assert forward["summary"] == "unavailable"
    assert forward["reason"] == "No paper fill joins this pack's journal ticks."
    assert _evidence(app, headers)["fee_and_slippage"]["forward_paper"] == []


# ---------------------------------------------------------------------------
# 5. Live stays empty
# ---------------------------------------------------------------------------


def test_the_live_kind_stays_empty_in_a_paper_only_release(home: Path) -> None:
    assert release_policy.PAPER_ONLY_RELEASE is True
    _install_pack(home, _fixture_pack())
    _seed_paper_runs(home)  # includes a live tick of this pack
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)

    record = _evidence(app, _read_headers(csrf, session))

    live = record["results"]["live"]
    assert set(live) == LIVE_KEYS
    assert live == {
        "kind": "live",
        "results": [],
        "reason": "This release trades paper only, so there are no live results.",
    }
    # The live tick is not paper evidence either.
    assert record["results"]["forward_paper"]["summary"]["combined"]["tick_count"] == 2


# ---------------------------------------------------------------------------
# 6. The route
# ---------------------------------------------------------------------------


def test_evidence_route_keeps_the_session_and_origin_gate(home: Path) -> None:
    _install_pack(home, _fixture_pack())
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    path = f"/api/v1/packs/{PACK_ID}/evidence"
    assert _get(app, path, _read_headers(csrf, session))[0] == 200
    # A read: the session is required, CSRF is not (as for every GET route).
    no_csrf = [h for h in _read_headers(csrf, session) if h[0] != "X-Krellbot-CSRF"]
    assert _get(app, path, no_csrf)[0] == 200

    no_session = [("Host", f"127.0.0.1:{TEST_PORT}"), ("Origin", f"http://127.0.0.1:{TEST_PORT}")]
    status, body = _get(app, path, no_session)
    assert status == 403 and body == {"detail": "session required"}
    status, body = _get(app, path, no_session + [("X-Krellbot-CSRF", csrf)])
    assert status == 403 and body == {"detail": "session required"}
    status, body = _get(app, path, no_session + [("Cookie", "krellbot_session=invented")])
    assert status == 403 and body == {"detail": "session required"}
    foreign_origin = [
        ("Host", f"127.0.0.1:{TEST_PORT}"),
        ("Origin", "http://evil.example"),
        ("Cookie", f"krellbot_session={session}"),
    ]
    assert _get(app, path, foreign_origin)[0] == 403
    foreign_host = [("Host", "evil.example"), ("Cookie", f"krellbot_session={session}")]
    assert _get(app, path, foreign_host)[0] == 403
    # Read-only: no state-changing method is served, even with session and CSRF.
    for method in ("POST", "PUT", "DELETE"):
        assert _get_raw(app, path, _read_headers(csrf, session), method=method)[0] == 405, method


@pytest.mark.parametrize("bad_id", ["..", ".hidden", "-dash", "has space", "bad$id", "a" * 82])
def test_a_bad_pack_id_is_a_400_in_the_house_error_shape(home: Path, bad_id: str) -> None:
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    status, body = _get(app, f"/api/v1/packs/{bad_id}/evidence", _read_headers(csrf, session))
    assert status == 400
    assert body == {
        "schema_version": "1",
        "code": "invalid_pack_id",
        "message": "A pack id is letters, digits, dots, dashes and underscores.",
    }


def _record_opens(monkeypatch) -> list[str]:
    """Every path opened through ``open``, ``io.open`` or ``os.open`` from now on."""

    opened: list[str] = []
    real_io_open, real_os_open = io.open, os.open

    def io_open(file, *args, **kwargs):
        # An int is an already-open descriptor: nothing new is opened by path.
        if isinstance(file, (str, bytes, os.PathLike)):
            opened.append(os.fsdecode(file))
        return real_io_open(file, *args, **kwargs)

    def os_open(path, *args, **kwargs):
        opened.append(os.fsdecode(path))
        return real_os_open(path, *args, **kwargs)

    monkeypatch.setattr(io, "open", io_open)
    monkeypatch.setattr(builtins, "open", io_open)
    monkeypatch.setattr(os, "open", os_open)
    return opened


@pytest.mark.parametrize("bad_id", ["..%2F..%2Fetc", "..%2Fpacks%2Fsma-cross", "." * 120, "a" + "." * 81, "...etc"])
def test_a_traversal_or_long_dotted_pack_id_is_a_400_and_reads_no_file_outside_the_packs_directory(
    home: Path, monkeypatch, bad_id: str
) -> None:
    _install_pack(home, _fixture_pack())
    _write(home / "etc.json", json.dumps({**_fixture_pack(), "id": "etc"}))
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    headers = _read_headers(csrf, session)
    packs_dir = (home / "packs").resolve()
    opened = _record_opens(monkeypatch)

    status, body = _get(app, f"/api/v1/packs/{bad_id}/evidence", headers)

    assert status == 400
    assert body["code"] == "invalid_pack_id"
    outside = [path for path in opened if not Path(path).resolve().is_relative_to(packs_dir)]
    assert outside == []


def test_a_requested_pack_id_never_becomes_a_path(home: Path, monkeypatch) -> None:
    # A valid-shaped id that names only a file outside the library is unknown:
    # the id is matched against the ids Krellbot lists, never joined onto a path.
    _install_pack(home, _fixture_pack())
    sentinel = _write(home / "etc.json", json.dumps({**_fixture_pack(), "id": "etc"}))
    stray = _write(home / "packs" / "elsewhere" / "etc.json", json.dumps({**_fixture_pack(), "id": "etc"}))
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    opened = _record_opens(monkeypatch)

    status, body = _get(app, "/api/v1/packs/etc/evidence", _read_headers(csrf, session))

    assert status == 404 and body["code"] == "pack_not_found"
    resolved = {Path(path).resolve() for path in opened}
    assert sentinel.resolve() not in resolved
    assert stray.resolve() not in resolved
    # No file named after the request is even tried (``packs/etc.json``, ``etc.deployed.json``, ...).
    assert [path for path in opened if Path(path).name.startswith("etc")] == []


def test_an_unknown_pack_is_a_404_in_the_house_not_found_shape(home: Path) -> None:
    _install_pack(home, _fixture_pack())
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    status, body = _get(app, "/api/v1/packs/no-such-pack/evidence", _read_headers(csrf, session))
    assert status == 404
    assert body == {"schema_version": "1", "code": "pack_not_found", "message": "pack not found"}


def test_no_evidence_response_carries_a_filesystem_path(home: Path) -> None:
    pack_path = _install_pack(home, _fixture_pack())
    _seed_paper_runs(home)
    kb_license.write_catalogue_cache(home, _catalogue({"id": "free-dual-ma", "tier": "free", "pack_sha256": "a" * 64}))
    pack_library.install_from_catalogue(home, "free-dual-ma")
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    headers = _read_headers(csrf, session)
    _run(app, csrf, session, _request(pack_path, _fixture_csv(home)))

    def strings(value) -> list[str]:
        """Every key and string value in a decoded JSON body (so escaping never hides a path)."""

        if isinstance(value, dict):
            return [s for key, item in value.items() for s in [key, *strings(item)]]
        if isinstance(value, list):
            return [s for item in value for s in strings(item)]
        return [value] if isinstance(value, str) else []

    fragments = (
        str(home),
        str(home.resolve()),
        home.as_posix(),
        home.resolve().as_posix(),
        home.name,
        "inputs/",
        "inputs\\",
        "packs/",
        "packs\\",
        ".csv",
        ".json",
        "\\",
    )
    for pack_id, expected in ((PACK_ID, 200), ("free-dual-ma", 200), ("no-such-pack", 404), ("..", 400)):
        status, _flat, raw = _get_raw(app, f"/api/v1/packs/{pack_id}/evidence", headers)
        assert status == expected, (pack_id, raw[:200])
        for text in strings(json.loads(raw)):
            for fragment in fragments:
                assert fragment not in text, (pack_id, fragment, text)


# ---------------------------------------------------------------------------
# 7. license._normalize_catalogue keeps the binding fields only
# ---------------------------------------------------------------------------


def test_normalize_catalogue_keeps_pack_sha256_and_the_evidence_digest_and_drops_other_unknown_fields() -> None:
    document = {
        "catalogue_version": "1",
        "updated": "2026-11-15T00:00:00Z",
        "publisher": "dropped",
        "packs": [
            {
                "id": "free-dual-ma",
                "tier": "free",
                "label": "Free Dual MA",
                "version": "1.0.0",
                "permissions": ["catalog"],
                "pack_sha256": "a" * 64,
                "evidence_sha256": "b" * 64,
                "family_id": "dropped",
                "disclosures": {"not_personalized_advice": True},
                "price": "9.99",
                "evidence": {"historical": "dropped"},
            }
        ],
    }

    out = kb_license._normalize_catalogue(document)

    assert out == {
        "catalogue_version": "1",
        "updated": "2026-11-15T00:00:00Z",
        "packs": [
            {
                "id": "free-dual-ma",
                "tier": "free",
                "label": "Free Dual MA",
                "version": "1.0.0",
                "permissions": ["catalog"],
                "pack_sha256": "a" * 64,
                "evidence_sha256": "b" * 64,
            }
        ],
    }


@pytest.mark.parametrize("bad", ["A" * 64, "a" * 63, "a" * 65, "g" * 64, " " + "a" * 63, 7, None, ["a" * 64]])
def test_normalize_catalogue_drops_a_malformed_digest(bad) -> None:
    entry = {"id": "x", "tier": "paid", "pack_sha256": bad, "evidence_sha256": bad}
    [row] = kb_license._normalize_catalogue({"catalogue_version": "1", "packs": [entry]})["packs"]
    assert row == {"id": "x", "tier": "paid", "permissions": []}


def test_a_signed_catalogue_keeps_the_binding_fields_through_verify_and_the_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    private = Ed25519PrivateKey.generate()
    keys = tmp_path / "catalogue-keys"
    keys.mkdir()
    pub_line = base64.urlsafe_b64encode(private.public_key().public_bytes_raw()).rstrip(b"=").decode("ascii")
    (keys / "catalogue-dev.pub").write_text(f"# DEV\n{pub_line}\n", encoding="utf-8")
    monkeypatch.setattr(kb_license, "_KEYS_DIR", keys)
    document = _catalogue(
        {"id": "free-dual-ma", "tier": "free", "pack_sha256": "a" * 64, "evidence_sha256": "b" * 64, "x": 1}
    )
    payload = json.dumps(document, sort_keys=True, separators=(",", ":")).encode("utf-8")
    sig = base64.urlsafe_b64encode(private.sign(payload)).rstrip(b"=").decode("ascii")

    verified = kb_license.verify_catalogue(payload, sig)
    kb_license.write_catalogue_cache(tmp_path, verified)
    cached = kb_license.read_catalogue_cache(tmp_path)

    expected = {
        "id": "free-dual-ma",
        "tier": "free",
        "permissions": [],
        "pack_sha256": "a" * 64,
        "evidence_sha256": "b" * 64,
    }
    assert verified["packs"] == [expected]
    assert cached is not None and cached["packs"] == [expected]
    assert pack_library.list_catalogue(tmp_path)["packs"] == [expected]


# ---------------------------------------------------------------------------
# 8. Determinism: receipts, metrics and digests stay byte-identical
# ---------------------------------------------------------------------------


def test_building_evidence_leaves_every_receipt_metric_and_digest_byte_identical(home: Path, monkeypatch) -> None:
    monkeypatch.setattr(receipt_module, "ENGINE_VERSION", PINNED_ENGINE_VERSION)
    pack_path = _install_pack(home, _fixture_pack())
    csv_path = _fixture_csv(home)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    headers = _read_headers(csrf, session)
    job_id = _run(app, csrf, session, _request(pack_path, csv_path))
    reads = _job_reads(app, headers, job_id)
    receipt = reads["result"]["legacy_receipt"]
    # The digest M29.2 pinned on main's code path for this very run.
    pinned = PINNED_RECEIPT_DIGESTS["full"]
    assert receipt_canonical_sha256(receipt) == pinned
    assert reads["run"]["run"]["receipt_canonical_sha256"] == pinned
    before = _stored_files(home)
    assert f"research-jobs/{job_id}.json" in before and f"research-analytics/{job_id}.json" in before

    first = _evidence(app, headers)
    second = _evidence(app, headers)

    # Reading evidence writes nothing: every stored job, side-car and receipt is unchanged.
    assert _stored_files(home) == before
    assert sorted(p.name for p in (home / "research-jobs").glob("*.json")) == [f"{job_id}.json"]
    assert _job_reads(app, headers, job_id) == reads
    [entry] = first["results"]["historical"]["runs"]
    assert entry["receipt_canonical_sha256"] == pinned
    assert entry["in_sample"]["metrics"] == receipt["metrics"]
    assert entry["engine_version"] == PINNED_ENGINE_VERSION
    # The record is deterministic, also across a restart.
    assert second == first
    restarted = _build_app(home)
    csrf2, session2 = _bootstrap_session(restarted)
    assert _evidence(restarted, _read_headers(csrf2, session2)) == first
    assert _stored_files(home) == before
