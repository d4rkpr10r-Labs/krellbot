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

import asyncio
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
from krellbot.api import jobs as jobs_module
from krellbot.api.jobs import canonical_receipt_bytes, receipt_canonical_sha256
from krellbot.application import pack_evidence, pack_library
from krellbot.application import packs as app_packs
from krellbot.application import paper as paper_app
from krellbot.backtest.receipt import pack_sha256 as receipt_pack_sha256
from krellbot.research.holdout_locks import holdout_locks_path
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
    "sample",
    "in_sample",
    "out_of_sample",
}
FORWARD_PAPER_KEYS = {"kind", "basis", "label", "binding", "summary", "reason"}
LIVE_KEYS = {"kind", "results", "reason"}
NOT_INSTALLED = "not verifiable: pack bytes not installed"
NAME_MISMATCH = "not verifiable: the installed pack file's id does not match its file name"
ID_AMBIGUOUS = "not verifiable: another installed pack file names this pack id with other bytes"
NAME_CASE = "not verifiable: another installed pack file's name differs from this one only by letter case"
NOT_CHECKED = "published, not checked"
NO_OUT_OF_SAMPLE_REASON = (
    "No recorded confirmation run of these pack bytes has scored a locked holdout, "
    "so there are no out-of-sample metrics."
)
IN_SAMPLE_ONLY_MESSAGE = (
    "Simulated in-sample backtests only. No recorded confirmation run of these pack bytes has scored a locked holdout."
)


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


def _edit_stored_job(home: Path, job_id: str, edit) -> None:
    """Rewrite ``research-jobs/<job_id>.json`` through ``edit`` (a test's tampered home only)."""

    path = home / "research-jobs" / f"{job_id}.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    edit(payload)
    path.write_text(json.dumps(payload), encoding="utf-8")


def _restarted(home: Path):
    """A fresh app over ``home`` (it restores the stored jobs) and its read headers."""

    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    return app, _read_headers(csrf, session)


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
    * A ``live`` tick of ``sma-cross`` names the buy ``kb-live-1`` as its
      entry: live ticks are never read as paper, so it joins nothing.
    """

    _seed_journal(
        home,
        [
            _tick(ts=T0_S + 3600, pack=PACK_ID, pair="SUIUSD", entry_coid="kb-entry-1"),
            _tick(ts=T0_S + 3600, pack="other-pack", pair="BTCUSD", entry_coid="kb-other-1"),
            _tick(ts=T0_S + 3 * 3600, pack=PACK_ID, pair="SUIUSD", entry_coid="", stop_fill_ids=[STOP_FILL]),
            _tick(ts=T0_S + 4 * 3600, pack=PACK_ID, pair="SUIUSD", mode="live", entry_coid="kb-live-1"),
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
            _fill("kb-live-1", "SUIUSD", "buy", T0_MS + 4 * HOUR_MS + 5),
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
        "window": {
            "from_ms": None,
            "to_ms": None,
            "holdout_from_ms": None,
            "holdout_to_ms": None,
            # A blank request window still scores bars: the record shows which.
            "scored_from_ms": reads["coverage"]["coverage"]["first_bar_ms"],
            "scored_to_ms": reads["coverage"]["coverage"]["last_bar_ms"],
        },
        "costs": {
            "fee_model": "taker, per side",
            "fee_bps": 10,
            "slippage_bps": 20,
            "slippage_mult": receipt["slippage_mult"],
        },
        "coverage": reads["coverage"]["coverage"],
        "sample": "in_sample",
        "in_sample": {"metrics": receipt["metrics"], "risk": reads["analytics"]["risk"]},
        "out_of_sample": None,
    }
    assert entry["receipt_canonical_sha256"] == receipt_canonical_sha256(receipt)
    # Decimal strings stay exact: the risk block is the side-car's text, never a float.
    risk = entry["in_sample"]["risk"]
    for key in ("bars_per_year", "volatility_pct", "sharpe", "sortino", "win_rate_pct", "profit_factor", "expectancy"):
        assert risk[key] is None or isinstance(risk[key], str), key
    assert historical["refused"] == []
    assert historical["trials"] == {"runs_recorded": 1, "distinct_pack_sha256": 1}
    assert historical["out_of_sample"] == "unavailable"
    assert historical["out_of_sample_reason"] == NO_OUT_OF_SAMPLE_REASON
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
        "out_of_sample_run_ids": [],
        "markets": [{"venue": "kraken", "pair": "SUIUSD", "tf": "1h"}],
        "fee_and_slippage": [costs],
    }
    assert record["fee_and_slippage"] == {"historical": [costs], "forward_paper": []}
    assert record["validation"] == {"status": "in_sample_only", "message": IN_SAMPLE_ONLY_MESSAGE}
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
    assert historical["trials"] == {"runs_recorded": 3, "distinct_pack_sha256": 2}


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


def _receipt_names_other_bytes(payload: dict) -> None:
    receipt = payload["result"]["legacy_receipt"]
    receipt["pack_sha256"] = _identity(_variant_pack())
    # The run record's digest is re-pinned to the edited receipt: only the receipt's pack check can refuse it.
    payload["run"]["receipt_canonical_sha256"] = receipt_canonical_sha256(receipt)


def _run_record_names_other_bytes(payload: dict) -> None:
    # The receipt and its digest still name these bytes: only the run record's pack check can refuse it.
    payload["run"]["inputs"]["pack_sha256"] = _identity(_variant_pack())


def _receipt_edited_after_its_digest(payload: dict) -> None:
    # Both still name these bytes; the stored digest no longer matches the receipt.
    payload["result"]["legacy_receipt"]["metrics"]["trade_count"] += 1


@pytest.mark.parametrize(
    ("edit", "code"),
    [
        (_receipt_names_other_bytes, "pack_sha256_mismatch"),
        (_run_record_names_other_bytes, "pack_sha256_mismatch"),
        (_receipt_edited_after_its_digest, "run_unverified"),
    ],
    ids=["receipt-names-other-bytes", "run-record-names-other-bytes", "receipt-edited-after-its-digest"],
)
def test_a_stored_run_whose_receipt_and_run_record_disagree_is_refused_never_shown(home: Path, edit, code) -> None:
    pack_path = _install_pack(home, _fixture_pack())
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    headers = _read_headers(csrf, session)
    job_id = _run(app, csrf, session, _request(pack_path, _fixture_csv(home)))
    run_id = _job_reads(app, headers, job_id)["run"]["run"]["run_id"]
    assert [entry["run_id"] for entry in _evidence(app, headers)["results"]["historical"]["runs"]] == [run_id]

    _edit_stored_job(home, job_id, edit)
    app, headers = _restarted(home)
    record = _evidence(app, headers)

    historical = record["results"]["historical"]
    assert historical["runs"] == []
    assert historical["refused"] == [{"run_id": run_id, "code": code}]
    assert historical["trials"]["runs_recorded"] == 1
    assert record["validation"]["status"] == "no_results"


# The fixture CSV's 24 hourly bars: develop on the first 12, lock the last 8 as the holdout.
FIRST_BAR_MS = T0_MS
LAST_BAR_MS = T0_MS + 23 * HOUR_MS
DEV_WINDOW = {"from_ms": T0_MS, "to_ms": T0_MS + 11 * HOUR_MS}
HOLDOUT_BOUNDS = {"holdout_from_ms": T0_MS + 16 * HOUR_MS, "holdout_to_ms": LAST_BAR_MS}
OVER_HOLDOUT = {"from_ms": T0_MS + 16 * HOUR_MS, "to_ms": LAST_BAR_MS}
OUT_OF_SAMPLE_MESSAGE = (
    "Simulated backtests, including a recorded confirmation run that scored only a locked holdout. "
    "Every reveal of a holdout, by any pack bytes, is counted: the more often it has been revealed, "
    "the less out-of-sample it is."
)


def _lock_then_confirm(
    home: Path, *, confirm_with: Path | None = None, confirmations: int = 1, window: dict | None = None
):
    """Lock the fixture pack's holdout with one run, then score it with confirmation runs (M29.6)."""

    pack_path = _install_pack(home, _fixture_pack())
    csv_path = _fixture_csv(home)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    headers = _read_headers(csrf, session)
    locking = _run(app, csrf, session, _request(pack_path, csv_path, **DEV_WINDOW, **HOLDOUT_BOUNDS))
    confirm_window = OVER_HOLDOUT if window is None else window
    confirming = [
        _run(app, csrf, session, _request(confirm_with or pack_path, csv_path, confirmation=True, **confirm_window))
        for _ in range(confirmations)
    ]
    runs = [_job_reads(app, headers, job_id)["run"]["run"] for job_id in (locking, *confirming)]
    return app, headers, runs, (locking, *confirming)


def _reveal(number: int, total: int) -> dict:
    return {
        "tf": "1h",
        **HOLDOUT_BOUNDS,
        "reveal_number": number,
        "holdout_reveals_total": total,
        "words": f"Reveal {number} of {total} of this locked holdout, counting reveals by any pack bytes.",
    }


@pytest.mark.parametrize(
    "window",
    [OVER_HOLDOUT, {"from_ms": T0_MS + 18 * HOUR_MS, "to_ms": T0_MS + 22 * HOUR_MS}],
    ids=["the-whole-holdout", "inside-the-holdout"],
)
def test_a_confirmation_run_that_scored_only_the_locked_holdout_is_out_of_sample(home: Path, window: dict) -> None:
    app, headers, [locking, first, second], _jobs = _lock_then_confirm(home, confirmations=2, window=window)
    assert first["request"]["confirmation"] is True and first["holdout_reveal"]["recorded"] is True

    record = _evidence(app, headers)

    historical = record["results"]["historical"]
    entries = {entry["run_id"]: entry for entry in historical["runs"]}
    assert set(entries) == {locking["run_id"], first["run_id"]}
    developed = entries[locking["run_id"]]
    assert set(developed) == HISTORICAL_RUN_KEYS
    assert developed["sample"] == "in_sample"
    assert developed["out_of_sample"] is None and developed["in_sample"]["metrics"]
    assert developed["window"] == {
        **DEV_WINDOW,
        **HOLDOUT_BOUNDS,
        "scored_from_ms": DEV_WINDOW["from_ms"],
        "scored_to_ms": DEV_WINDOW["to_ms"],
    }
    confirmed = entries[first["run_id"]]
    assert set(confirmed) == HISTORICAL_RUN_KEYS
    assert confirmed["sample"] == "out_of_sample"
    assert confirmed["in_sample"] is None
    assert confirmed["window"] == {
        **window,
        "holdout_from_ms": None,
        "holdout_to_ms": None,
        "scored_from_ms": window["from_ms"],
        "scored_to_ms": window["to_ms"],
    }
    # Two confirmations of identical inputs share one run id: the entry keeps the holdout's latest reveal.
    assert second["run_id"] == first["run_id"]
    assert second["holdout_reveal"]["count"] == 2
    # The lock's bounds, which reveal this was and the holdout's total; no wall-clock time, so the digest
    # depends on runs, not on when they ran.
    assert confirmed["out_of_sample"]["holdout_reveal"] == _reveal(2, 2)
    assert set(confirmed["out_of_sample"]) == {"metrics", "risk", "holdout_reveal"}
    assert historical["out_of_sample"] == "available"
    assert historical["out_of_sample_reason"] is None
    assert historical["combined"]["out_of_sample_run_ids"] == [first["run_id"]]
    assert historical["trials"]["runs_recorded"] == 3
    assert record["validation"] == {"status": "out_of_sample_recorded", "message": OUT_OF_SAMPLE_MESSAGE}
    # Neither "no out-of-sample run" text is shown once one exists.
    text = json.dumps(record)
    assert NO_OUT_OF_SAMPLE_REASON not in text and IN_SAMPLE_ONLY_MESSAGE not in text
    assert "No out-of-sample confirmation run exists" not in text
    assert record["evidence_sha256"] == _digest_without_itself(record)


@pytest.mark.parametrize(
    "window",
    [
        {},
        {"from_ms": FIRST_BAR_MS, "to_ms": LAST_BAR_MS},
        {"from_ms": T0_MS + 12 * HOUR_MS, "to_ms": T0_MS + 20 * HOUR_MS},
    ],
    ids=["blank-window-scores-every-bar", "explicit-whole-dataset", "starts-before-the-holdout"],
)
def test_a_confirmation_run_that_scored_bars_outside_the_holdout_is_refused_never_out_of_sample(
    home: Path, window: dict
) -> None:
    app, headers, [locking, confirmation], _jobs = _lock_then_confirm(home, window=window)
    # M29.6 accepts it: its window touches the holdout, and the reveal is recorded.
    assert confirmation["holdout_reveal"]["recorded"] is True

    record = _evidence(app, headers)

    historical = record["results"]["historical"]
    assert [entry["run_id"] for entry in historical["runs"]] == [locking["run_id"]]
    assert [entry["sample"] for entry in historical["runs"]] == ["in_sample"]
    assert historical["refused"] == [{"run_id": confirmation["run_id"], "code": "confirmation_window_beyond_holdout"}]
    assert historical["out_of_sample"] == "unavailable"
    assert historical["out_of_sample_reason"] == NO_OUT_OF_SAMPLE_REASON
    assert record["validation"] == {"status": "in_sample_only", "message": IN_SAMPLE_ONLY_MESSAGE}


def _coverage_starts_before_the_holdout(payload: dict) -> None:
    # The lock file's reveal still names the holdout window; only the job's coverage says otherwise.
    payload["coverage"]["first_bar_ms"] = DEV_WINDOW["from_ms"]


def _coverage_dropped(payload: dict) -> None:
    # No coverage to read: the lock file's reveal window alone shows the run scored beyond the holdout.
    payload["coverage"] = None


@pytest.mark.parametrize(
    ("window", "edit"),
    [(OVER_HOLDOUT, _coverage_starts_before_the_holdout), ({}, _coverage_dropped)],
    ids=["coverage-says-beyond", "lock-file-says-beyond"],
)
def test_either_record_of_the_scored_bars_can_refuse_a_confirmation_run(home: Path, window: dict, edit) -> None:
    _app, _headers, [_locking, confirmation], jobs = _lock_then_confirm(home, window=window)
    _edit_stored_job(home, jobs[1], edit)
    app, headers = _restarted(home)

    historical = _evidence(app, headers)["results"]["historical"]

    assert historical["refused"] == [{"run_id": confirmation["run_id"], "code": "confirmation_window_beyond_holdout"}]
    assert historical["out_of_sample"] == "unavailable"


def test_a_confirmation_run_matches_its_own_reveal_in_the_lock_file_not_another_runs(home: Path) -> None:
    pack_path = _install_pack(home, _fixture_pack())
    csv_path = _fixture_csv(home)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    headers = _read_headers(csrf, session)
    _run(app, csrf, session, _request(pack_path, csv_path, **DEV_WINDOW, **HOLDOUT_BOUNDS))
    first, second = (
        _run(app, csrf, session, _request(pack_path, csv_path, confirmation=True, fee_bps=fee, **OVER_HOLDOUT))
        for fee in (10, 12)
    )
    first_run, second_run = (_job_reads(app, headers, job_id)["run"]["run"] for job_id in (first, second))

    # The second job now claims reveal 1, which the lock file holds for the first run's id and receipt.
    def claims_the_first_reveal(payload: dict) -> None:
        payload["run"]["holdout_reveal"]["count"] = 1

    _edit_stored_job(home, second, claims_the_first_reveal)
    app, headers = _restarted(home)

    historical = _evidence(app, headers)["results"]["historical"]

    assert [entry["run_id"] for entry in historical["runs"] if entry["sample"] == "out_of_sample"] == [
        first_run["run_id"]
    ]
    assert {"run_id": second_run["run_id"], "code": "holdout_reveal_not_in_lock"} in historical["refused"]


def test_each_confirmation_run_shows_its_reveal_number_and_the_holdouts_total(home: Path) -> None:
    pack_path = _install_pack(home, _fixture_pack())
    variant = _write(home / "inputs" / "variant.json", json.dumps(_variant_pack()))
    csv_path = _fixture_csv(home)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    headers = _read_headers(csrf, session)
    _run(app, csrf, session, _request(pack_path, csv_path, **DEV_WINDOW, **HOLDOUT_BOUNDS))
    # Two confirmations of these bytes with other costs (reveals 1 and 2), then one of other bytes (reveal 3).
    mine = []
    for fee in (10, 12):
        job_id = _run(app, csrf, session, _request(pack_path, csv_path, confirmation=True, fee_bps=fee, **OVER_HOLDOUT))
        run = _job_reads(app, headers, job_id)["run"]["run"]
        mine.append((run["run_id"], run["holdout_reveal"]["count"]))
    other = _run(app, csrf, session, _request(variant, csv_path, confirmation=True, **OVER_HOLDOUT))
    assert _job_reads(app, headers, other)["run"]["run"]["holdout_reveal"]["count"] == 3
    assert [number for _run_id, number in mine] == [1, 2]

    historical = _evidence(app, headers)["results"]["historical"]

    shown = {
        entry["run_id"]: entry["out_of_sample"]["holdout_reveal"]
        for entry in historical["runs"]
        if entry["sample"] == "out_of_sample"
    }
    # The other bytes' reveal is not this pack's result, but it counts toward the holdout's total.
    assert shown == {run_id: _reveal(number, 3) for run_id, number in mine}
    assert historical["combined"]["out_of_sample_run_ids"] == sorted(run_id for run_id, _number in mine)


def test_the_same_window_scored_before_its_lock_is_still_shown_in_sample_beside_the_confirmation(home: Path) -> None:
    pack_path = _install_pack(home, _fixture_pack())
    csv_path = _fixture_csv(home)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    headers = _read_headers(csrf, session)
    # Before any lock, a plain run scores what later becomes the holdout.
    early = _job_reads(app, headers, _run(app, csrf, session, _request(pack_path, csv_path, **OVER_HOLDOUT)))
    locking = _run(app, csrf, session, _request(pack_path, csv_path, **DEV_WINDOW, **HOLDOUT_BOUNDS))
    confirm = _run(app, csrf, session, _request(pack_path, csv_path, confirmation=True, **OVER_HOLDOUT))
    confirmed = _job_reads(app, headers, confirm)["run"]["run"]
    assert confirmed["run_id"] == early["run"]["run"]["run_id"]

    historical = _evidence(app, headers)["results"]["historical"]

    same = [entry for entry in historical["runs"] if entry["run_id"] == confirmed["run_id"]]
    assert sorted(entry["sample"] for entry in same) == ["in_sample", "out_of_sample"]
    # Three entries, two distinct runs: the count is of runs, not entries.
    assert len(historical["runs"]) == 3
    locking_run_id = _job_reads(app, headers, locking)["run"]["run"]["run_id"]
    assert historical["combined"]["run_ids"] == sorted({confirmed["run_id"], locking_run_id})
    assert historical["combined"]["run_count"] == 2


def test_a_confirmation_run_of_other_pack_bytes_is_refused_and_the_record_stays_in_sample(home: Path) -> None:
    variant = _write(home / "inputs" / "variant.json", json.dumps(_variant_pack()))
    app, headers, [locking, confirmation], _jobs = _lock_then_confirm(home, confirm_with=variant)
    assert confirmation["holdout_reveal"]["recorded"] is True
    assert confirmation["inputs"]["pack_sha256"] == _identity(_variant_pack())

    record = _evidence(app, headers)

    historical = record["results"]["historical"]
    assert [entry["run_id"] for entry in historical["runs"]] == [locking["run_id"]]
    assert historical["refused"] == [{"run_id": confirmation["run_id"], "code": "pack_sha256_mismatch"}]
    # True as worded: no confirmation run of *these* bytes has scored the holdout.
    assert historical["out_of_sample"] == "unavailable"
    assert historical["out_of_sample_reason"] == NO_OUT_OF_SAMPLE_REASON
    assert record["validation"] == {"status": "in_sample_only", "message": IN_SAMPLE_ONLY_MESSAGE}


def _reveal_not_recorded(payload: dict) -> None:
    payload["run"]["holdout_reveal"] = {"recorded": False, "count": None, "revealed_at": None, "tf": None}


def _reveal_flagged_not_recorded_with_a_count(payload: dict) -> None:
    payload["run"]["holdout_reveal"]["recorded"] = False


def _reveal_count_zero(payload: dict) -> None:
    payload["run"]["holdout_reveal"]["count"] = 0


def _reveal_missing(payload: dict) -> None:
    del payload["run"]["holdout_reveal"]


def _reveal_count_not_an_int(payload: dict) -> None:
    payload["run"]["holdout_reveal"]["count"] = True


@pytest.mark.parametrize(
    "edit",
    [
        _reveal_not_recorded,
        _reveal_flagged_not_recorded_with_a_count,
        _reveal_count_zero,
        _reveal_missing,
        _reveal_count_not_an_int,
    ],
    ids=[
        "reveal-not-recorded",
        "recorded-false-count-1",
        "recorded-true-count-0",
        "reveal-missing",
        "count-not-an-int",
    ],
)
def test_a_confirmation_run_whose_reveal_is_not_on_record_is_refused_never_in_sample(home: Path, edit) -> None:
    _app, _headers, [locking, confirmation], jobs = _lock_then_confirm(home)
    _edit_stored_job(home, jobs[1], edit)
    app, headers = _restarted(home)

    record = _evidence(app, headers)

    historical = record["results"]["historical"]
    assert [entry["run_id"] for entry in historical["runs"]] == [locking["run_id"]]
    assert [entry["sample"] for entry in historical["runs"]] == ["in_sample"]
    assert historical["refused"] == [{"run_id": confirmation["run_id"], "code": "holdout_reveal_unrecorded"}]
    assert historical["out_of_sample"] == "unavailable"
    assert record["validation"]["status"] == "in_sample_only"


def _without_the_confirmation_echo(payload: dict) -> None:
    del payload["run"]["request"]["confirmation"]


@pytest.mark.parametrize(
    ("window", "sample", "code"),
    [(OVER_HOLDOUT, "out_of_sample", None), ({}, None, "confirmation_window_beyond_holdout")],
    ids=["only-the-holdout", "beyond-the-holdout"],
)
def test_a_run_with_a_recorded_reveal_is_a_confirmation_run_even_without_the_echo(
    home: Path, window: dict, sample: str | None, code: str | None
) -> None:
    _app, _headers, [locking, confirmation], jobs = _lock_then_confirm(home, window=window)
    _edit_stored_job(home, jobs[1], _without_the_confirmation_echo)
    app, headers = _restarted(home)
    assert "confirmation" not in _job_reads(app, headers, jobs[1])["run"]["run"]["request"]

    historical = _evidence(app, headers)["results"]["historical"]

    # A recorded reveal is never listed in-sample: it is out-of-sample under the same checks, or refused.
    in_sample = [entry["run_id"] for entry in historical["runs"] if entry["sample"] == "in_sample"]
    assert in_sample == [locking["run_id"]]
    if sample is not None:
        [confirmed] = [entry for entry in historical["runs"] if entry["run_id"] == confirmation["run_id"]]
        assert confirmed["sample"] == sample
        assert confirmed["out_of_sample"]["holdout_reveal"]["reveal_number"] == 1
    else:
        assert historical["refused"] == [{"run_id": confirmation["run_id"], "code": code}]


def _lock_file_missing(home: Path, _job_id: str) -> None:
    holdout_locks_path(home).unlink()


def _lock_file_unreadable(home: Path, _job_id: str) -> None:
    holdout_locks_path(home).write_text("not a lock file", encoding="utf-8")


def _job_claims_another_reveal(home: Path, job_id: str) -> None:
    def edit(payload: dict) -> None:
        payload["run"]["holdout_reveal"]["count"] = 5

    _edit_stored_job(home, job_id, edit)


@pytest.mark.parametrize(
    ("tamper", "code"),
    [
        (_lock_file_missing, "holdout_reveal_not_in_lock"),
        (_job_claims_another_reveal, "holdout_reveal_not_in_lock"),
        (_lock_file_unreadable, "holdout_locks_unreadable"),
    ],
    ids=["lock-file-missing", "job-claims-another-reveal", "lock-file-unreadable"],
)
def test_a_confirmation_run_is_out_of_sample_only_when_the_lock_file_holds_its_reveal(
    home: Path, tamper, code: str
) -> None:
    _app, _headers, [locking, confirmation], jobs = _lock_then_confirm(home)
    tamper(home, jobs[1])
    app, headers = _restarted(home)

    record = _evidence(app, headers)

    historical = record["results"]["historical"]
    assert [entry["run_id"] for entry in historical["runs"]] == [locking["run_id"]]
    assert historical["refused"] == [{"run_id": confirmation["run_id"], "code": code}]
    assert historical["out_of_sample"] == "unavailable"
    assert record["validation"]["status"] == "in_sample_only"


def test_evidence_binds_the_pack_file_the_packs_row_reads(home: Path) -> None:
    # A copy that keeps the id sorts first ("-" < "."); the Packs row and Update and Deploy read sma-cross.json.
    real = _install_pack(home, _fixture_pack())
    copy_path = _write(home / "packs" / "sma-cross-copy.json", json.dumps(_variant_pack()))
    csv_path = _fixture_csv(home)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    headers = _read_headers(csrf, session)
    real_run = _job_reads(app, headers, _run(app, csrf, session, _request(real, csv_path)))["run"]["run"]
    copy_run = _job_reads(app, headers, _run(app, csrf, session, _request(copy_path, csv_path)))["run"]["run"]
    assert [row["pack_id"] for row in app_packs.list_packs(home)] == [PACK_ID]
    # With the copy present, two installed files name the id with different bytes: nothing binds.
    assert _evidence(app, headers)["verification"] == ID_AMBIGUOUS

    # Rename the copy to its own id: the evidence binds sma-cross.json, and the copy's run is refused.
    copy_path.write_text(json.dumps({**_variant_pack(), "id": "sma-cross-copy"}), encoding="utf-8")
    record = _evidence(app, headers)

    assert record["verification"] == "bound"
    assert record["pack_sha256"] == _identity(_fixture_pack()) == real_run["inputs"]["pack_sha256"]
    historical = record["results"]["historical"]
    assert [entry["run_id"] for entry in historical["runs"]] == [real_run["run_id"]]
    assert historical["refused"] == [{"run_id": copy_run["run_id"], "code": "pack_sha256_mismatch"}]


@pytest.mark.parametrize("copy_at", ["packs/sma-cross-copy.json", "packs/community/sma-cross.json"])
def test_another_installed_file_naming_the_pack_id_with_other_bytes_reads_not_verifiable(
    home: Path, copy_at: str
) -> None:
    real = _install_pack(home, _fixture_pack())
    copy_path = _write(home / copy_at, json.dumps(_variant_pack()))
    csv_path = _fixture_csv(home)
    kb_license.write_catalogue_cache(
        home, _catalogue({"id": PACK_ID, "tier": "free", "pack_sha256": _identity(_fixture_pack())})
    )
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    headers = _read_headers(csrf, session)
    _run(app, csrf, session, _request(real, csv_path))
    _run(app, csrf, session, _request(copy_path, csv_path))

    record = _evidence(app, headers)

    assert record["pack_id"] == PACK_ID
    assert record["verification"] == ID_AMBIGUOUS
    assert record["pack_sha256"] is None
    assert record["results"] is None
    assert record["validation"] == {"status": "not_verifiable", "message": ID_AMBIGUOUS}
    assert record["fee_and_slippage"] == {"historical": [], "forward_paper": []}
    # The catalogue's claim is not checked against either file.
    assert record["published"]["pack_sha256_status"] == ID_AMBIGUOUS
    assert record["published"]["code"] is None
    assert record["evidence_sha256"] == _digest_without_itself(record)


def test_another_installed_file_with_the_same_receipt_identity_still_binds(home: Path) -> None:
    _install_pack(home, _fixture_pack())
    # Editor keys only: other raw bytes, the same receipt identity.
    _write(home / "packs" / "community" / "sma-cross.json", json.dumps({**_fixture_pack(), "layout": {"zoom": 2}}))
    _write(home / "packs" / "sma-cross-editor.json", json.dumps({**_fixture_pack(), "x": 10, "y": 20}))
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)

    record = _evidence(app, _read_headers(csrf, session))

    assert record["verification"] == "bound"
    assert record["pack_sha256"] == _identity(_fixture_pack())


@pytest.mark.parametrize(
    ("files", "requested"),
    [
        ({"foo.json": "bar"}, "bar"),
        ({"bar.json": "foo", "other.json": "bar"}, "bar"),
        ({"bar.json": "foo", "other.json": "bar"}, "foo"),
        # The Packs row reads packs/ before community/: the first sma-cross.json names another id.
        ({"sma-cross.json": "other", "community/sma-cross.json": "sma-cross"}, "sma-cross"),
    ],
    ids=[
        "only-another-file-names-the-id",
        "the-id-file-names-another-id",
        "the-id-is-named-under-another-file",
        "packs-is-read-before-community",
    ],
)
def test_an_installed_file_whose_id_differs_from_its_file_name_never_binds(
    home: Path, files: dict[str, str], requested: str
) -> None:
    for name, pack_id in files.items():
        _write(home / "packs" / name, json.dumps({**_fixture_pack(), "id": pack_id}))
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)

    record = _evidence(app, _read_headers(csrf, session), requested)

    assert record["pack_id"] == requested
    assert record["verification"] == NAME_MISMATCH
    assert record["pack_sha256"] is None
    assert record["results"] is None
    assert record["validation"] == {"status": "not_verifiable", "message": NAME_MISMATCH}


def _case_sensitive(directory: Path) -> bool:
    directory.mkdir(parents=True, exist_ok=True)
    probe = directory / "case-probe.tmp"
    probe.write_text("x", encoding="utf-8")
    try:
        return not (directory / "CASE-PROBE.tmp").exists()
    finally:
        probe.unlink()


@pytest.mark.parametrize(
    "files",
    [
        # Another root: the Packs row on a case-insensitive file system opens packs/Sma-Cross.json for sma-cross.
        {"Sma-Cross.json": "x", "community/sma-cross.json": PACK_ID},
        # The same folder, which only a case-sensitive file system can hold.
        {"sma-cross.json": PACK_ID, "SMA-CROSS.json": PACK_ID},
    ],
    ids=["another-root", "the-same-folder"],
)
def test_pack_file_names_that_differ_only_by_letter_case_never_bind(home: Path, files: dict[str, str]) -> None:
    same_folder = len({Path(name).parent for name in files}) == 1
    if same_folder and not _case_sensitive(home / "packs"):
        pytest.skip("only a case-sensitive file system holds both names in one folder")
    for name, pack_id in files.items():
        _write(home / "packs" / name, json.dumps({**_fixture_pack(), "id": pack_id}))
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)

    record = _evidence(app, _read_headers(csrf, session))

    assert record["verification"] == NAME_CASE
    assert record["pack_sha256"] is None
    assert record["results"] is None
    assert record["validation"] == {"status": "not_verifiable", "message": NAME_CASE}


# ---------------------------------------------------------------------------
# 1b. Research batch members (M29.5) are runs and trials like single jobs
# ---------------------------------------------------------------------------


def _batch_member(csv_path: Path, from_ms: int, to_ms: int) -> dict:
    return {
        "dataset_csv": str(csv_path),
        "from_ms": from_ms,
        "to_ms": to_ms,
        "venue": "kraken",
        "pair": "SUIUSD",
        "timeframe": "1h",
    }


def _batch_request(pack_path: Path, members: list[dict]) -> dict:
    return {
        "kind": "research.batch",
        "correlation_id": "evidence-batch",
        "pack_path": str(pack_path),
        "fee_bps": 10,
        "slippage_bps": 20,
        "members": members,
    }


def _batch_file(home: Path, job_id: str) -> dict:
    return json.loads((home / "research-batches" / f"{job_id}.json").read_text(encoding="utf-8"))


def _edit_batch_file(home: Path, job_id: str, edit) -> None:
    """Rewrite ``research-batches/<job_id>.json`` through ``edit`` (a test's tampered home only)."""

    path = home / "research-batches" / f"{job_id}.json"
    document = json.loads(path.read_text(encoding="utf-8"))
    edit(document)
    path.write_text(json.dumps(document), encoding="utf-8")


def test_batch_members_are_runs_and_trials_and_a_refused_member_is_listed(home: Path, monkeypatch) -> None:
    pack_path = _install_pack(home, _fixture_pack())
    csv_path = _fixture_csv(home)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    headers = _read_headers(csrf, session)
    single = _job_reads(app, headers, _run(app, csrf, session, _request(pack_path, csv_path)))["run"]["run"]
    members = [
        _batch_member(csv_path, T0_MS, T0_MS + 23 * HOUR_MS),
        # After the last bar: no candle falls inside, so M29.5 refuses it (empty_dataset).
        _batch_member(csv_path, T0_MS + 30 * HOUR_MS, T0_MS + 31 * HOUR_MS),
        _batch_member(csv_path, T0_MS + 3 * HOUR_MS, T0_MS + 20 * HOUR_MS),
    ]
    batch_id = _run(app, csrf, session, _batch_request(pack_path, members))
    stored = _batch_file(home, batch_id)["members"]
    assert [member["status"] for member in stored] == ["ok", "refused", "ok"]
    real_run_evidence = jobs_module.JobManager.run_evidence
    unfiltered: list[dict] = []

    def also_unfiltered(self, **kwargs):
        unfiltered.extend(real_run_evidence(self))
        return real_run_evidence(self, **kwargs)

    monkeypatch.setattr(jobs_module.JobManager, "run_evidence", also_unfiltered)

    record = _evidence(app, headers)

    historical = record["results"]["historical"]
    entries = {entry["run_id"]: entry for entry in historical["runs"]}
    ok_members = [stored[0], stored[2]]
    assert set(entries) == {single["run_id"], *(member["run"]["run_id"] for member in ok_members)}
    assert {entry["sample"] for entry in entries.values()} == {"in_sample"}
    for member in ok_members:
        entry = entries[member["run"]["run_id"]]
        assert entry["receipt_canonical_sha256"] == member["run"]["receipt_canonical_sha256"]
        assert entry["in_sample"]["metrics"] == member["receipt"]["metrics"]
        assert entry["coverage"] == member["coverage"]
        assert entry["window"]["from_ms"] == member["run"]["inputs"]["from_ms"]
    # Every recorded run is a trial: the single job and all three members.
    assert historical["trials"] == {"runs_recorded": 4, "distinct_pack_sha256": 1}
    assert historical["refused"] == [{"run_id": None, "code": "empty_dataset"}]
    assert historical["combined"]["run_count"] == 3
    assert record["validation"]["status"] == "in_sample_only"
    # Unfiltered, the batch job's own record (no strategy, no bytes, no receipt) is never a row; its members are.
    assert len(unfiltered) == 4
    assert [row["run"]["request"]["strategy_id"] for row in unfiltered] == [PACK_ID] * 4
    assert not [row for row in unfiltered if row["state"] == "succeeded" and row["receipt"] is None]


def test_a_batch_member_of_other_pack_bytes_is_never_a_result(home: Path, monkeypatch) -> None:
    _install_pack(home, _fixture_pack())
    variant = _write(home / "inputs" / "variant.json", json.dumps(_variant_pack()))
    other = _write(home / "inputs" / "other.json", json.dumps({**_fixture_pack(), "id": "other"}))
    csv_path = _fixture_csv(home)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    headers = _read_headers(csrf, session)
    window = _batch_member(csv_path, T0_MS, T0_MS + 23 * HOUR_MS)
    variant_batch = _run(app, csrf, session, _batch_request(variant, [window]))
    _run(app, csrf, session, _batch_request(other, [window]))
    [member] = _batch_file(home, variant_batch)["members"]
    assert member["status"] == "ok" and member["run"]["inputs"]["pack_sha256"] == _identity(_variant_pack())
    real_run_evidence = jobs_module.JobManager.run_evidence
    handed: list[dict] = []

    def keeping(self, **kwargs):
        rows = real_run_evidence(self, **kwargs)
        handed.extend(rows)
        return rows

    monkeypatch.setattr(jobs_module.JobManager, "run_evidence", keeping)

    historical = _evidence(app, headers)["results"]["historical"]

    # The job store hands over only this pack id's members, never the other pack's.
    assert [row["run"]["request"]["strategy_id"] for row in handed] == [PACK_ID]

    assert historical["runs"] == []
    assert historical["refused"] == [{"run_id": member["run"]["run_id"], "code": "pack_sha256_mismatch"}]
    # The variant's member is a trial of this pack id; the other pack's is not.
    assert historical["trials"] == {"runs_recorded": 1, "distinct_pack_sha256": 1}


def test_a_batch_member_is_a_result_only_when_its_status_is_ok(home: Path) -> None:
    pack_path = _install_pack(home, _fixture_pack())
    csv_path = _fixture_csv(home)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    headers = _read_headers(csrf, session)
    batch_id = _run(
        app, csrf, session, _batch_request(pack_path, [_batch_member(csv_path, T0_MS, T0_MS + 23 * HOUR_MS)])
    )

    def not_run_but_keeps_its_receipt(document: dict) -> None:
        document["members"][0]["status"] = "not_run"

    _edit_batch_file(home, batch_id, not_run_but_keeps_its_receipt)
    historical = _evidence(app, headers)["results"]["historical"]

    assert historical["runs"] == []
    assert historical["refused"] == []
    assert historical["trials"]["runs_recorded"] == 1


def _member_receipt_edited(document: dict) -> None:
    document["members"][0]["receipt"]["metrics"]["trade_count"] += 1


def _member_receipt_names_other_bytes(document: dict) -> None:
    member = document["members"][0]
    member["receipt"]["pack_sha256"] = _identity(_variant_pack())
    # Re-pinned, so only the receipt's pack check can refuse it.
    member["run"]["receipt_canonical_sha256"] = receipt_canonical_sha256(member["receipt"])


@pytest.mark.parametrize(
    ("edit", "code"),
    [(_member_receipt_edited, "run_unverified"), (_member_receipt_names_other_bytes, "pack_sha256_mismatch")],
    ids=["receipt-edited-after-its-digest", "receipt-names-other-bytes"],
)
def test_a_tampered_batch_member_receipt_is_refused(home: Path, edit, code: str) -> None:
    pack_path = _install_pack(home, _fixture_pack())
    csv_path = _fixture_csv(home)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    headers = _read_headers(csrf, session)
    batch_id = _run(
        app, csrf, session, _batch_request(pack_path, [_batch_member(csv_path, T0_MS, T0_MS + 23 * HOUR_MS)])
    )
    run_id = _batch_file(home, batch_id)["members"][0]["run"]["run_id"]
    assert [entry["run_id"] for entry in _evidence(app, headers)["results"]["historical"]["runs"]] == [run_id]

    _edit_batch_file(home, batch_id, edit)
    historical = _evidence(app, headers)["results"]["historical"]

    assert historical["runs"] == []
    assert historical["refused"] == [{"run_id": run_id, "code": code}]
    assert historical["trials"]["runs_recorded"] == 1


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


def test_bind_refuses_a_record_whose_section_names_another_kind(home: Path) -> None:
    _install_pack(home, _fixture_pack())
    _seed_paper_runs(home)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    record = _evidence(app, _read_headers(csrf, session))
    local = _identity(_fixture_pack())

    for kind in ("historical", "forward_paper", "live"):
        for other in ("historical", "forward_paper", "live", "backtest"):
            if other == kind:
                continue
            renamed = copy.deepcopy(record)
            renamed["results"][kind]["kind"] = other
            # Re-digested, so only the section's kind can refuse it.
            renamed["evidence_sha256"] = pack_evidence.evidence_sha256(renamed)
            with pytest.raises(pack_evidence.EvidenceRefused) as refused:
                pack_evidence.bind(renamed, local_pack_sha256=local)
            assert refused.value.code == "kinds_mixed", (kind, other)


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
        "pack_sha256_status": NOT_INSTALLED,
        "code": None,
        "evidence_sha256": digest,
        "evidence_sha256_status": NOT_CHECKED,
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
        "pack_sha256_status": "matches",
        "code": None,
        "evidence_sha256": None,
        "evidence_sha256_status": None,
    }

    other = _identity(_variant_pack())
    kb_license.write_catalogue_cache(
        home, _catalogue({"id": PACK_ID, "tier": "free", "pack_sha256": other, "evidence_sha256": "c" * 64})
    )
    record = _evidence(app, headers)
    assert record["published"] == {
        "pack_sha256": other,
        "pack_sha256_status": "refused",
        "code": "pack_sha256_mismatch",
        "evidence_sha256": "c" * 64,
        "evidence_sha256_status": NOT_CHECKED,
    }
    # The local record still binds the installed bytes, not the catalogue's claim.
    assert record["pack_sha256"] == local
    assert record["verification"] == "bound"


def test_a_published_evidence_digest_is_shown_as_published_and_never_as_checked(home: Path) -> None:
    _install_pack(home, _fixture_pack())
    local = _identity(_fixture_pack())
    # Anyone can compute the identity of a public pack and pair it with any evidence digest.
    kb_license.write_catalogue_cache(
        home, _catalogue({"id": PACK_ID, "tier": "free", "pack_sha256": local, "evidence_sha256": "d" * 64})
    )
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)

    record = _evidence(app, _read_headers(csrf, session))

    assert record["published"] == {
        "pack_sha256": local,
        "pack_sha256_status": "matches",
        "code": None,
        "evidence_sha256": "d" * 64,
        "evidence_sha256_status": "published, not checked",
    }
    # No bare "status" that a screen could read as covering the evidence digest too.
    assert "status" not in record["published"]
    assert record["evidence_sha256"] != "d" * 64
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
                "joined_fill_count": 2,
                "entry_fill_count": 1,
                "stop_fill_count": 1,
                "costs": {"fee_model": "taker, per side", "fee_bps": 40, "slippage_bps": 5},
            }
        ],
        "combined": {
            "kind": "forward_paper",
            "run_count": 1,
            "tick_count": 2,
            "joined_fill_count": 2,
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

    def ledger_naming_the_pack(path: Path, **kwargs) -> dict:
        body = real(path, **kwargs)
        for event in body["events"]:
            if event["kind"] == "fill":
                event["pack"] = PACK_ID
        return body

    monkeypatch.setattr(paper_app, "project_forward_paper_ledger", ledger_naming_the_pack)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)

    summary = _evidence(app, _read_headers(csrf, session))["results"]["forward_paper"]["summary"]

    # kb-other-1, manual-sell-9 and kb-live-1 now say "sma-cross"; none joins a paper tick.
    assert summary["combined"]["joined_fill_count"] == 2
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


def test_forward_paper_joins_a_fill_only_on_the_venue_and_pair_of_the_tick_that_names_it(home: Path) -> None:
    _install_pack(home, _fixture_pack())
    _seed_journal(
        home,
        [
            _tick(ts=T0_S + 3600, pack=PACK_ID, pair="SUIUSD", entry_coid="kb-entry-1", stop_fill_ids=["stop-1"]),
            _tick(ts=T0_S + 3600, pack=PACK_ID, pair="BTCUSD", entry_coid=""),
            _tick(ts=T0_S + 3600, pack=PACK_ID, pair="SUIUSD", venue="coinbase", entry_coid=""),
        ],
    )
    # The same coids on another pair, and on another venue: never this tick's fills.
    _seed_wallet(
        home,
        "kraken",
        [
            _fill("kb-entry-1", "BTCUSD", "buy", T0_MS + HOUR_MS + 1),
            _fill("stop-1", "BTCUSD", "sell", T0_MS + HOUR_MS + 2),
            _fill("kb-entry-1", "SUIUSD", "buy", T0_MS + HOUR_MS + 3),
        ],
    )
    _seed_wallet(
        home,
        "coinbase",
        [
            _fill("kb-entry-1", "SUIUSD", "buy", T0_MS + HOUR_MS + 4),
            _fill("stop-1", "SUIUSD", "sell", T0_MS + HOUR_MS + 5),
        ],
    )
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)

    summary = _evidence(app, _read_headers(csrf, session))["results"]["forward_paper"]["summary"]

    counts = {
        (run["venue"], run["pair"]): (run["joined_fill_count"], run["entry_fill_count"], run["stop_fill_count"])
        for run in summary["runs"]
    }
    assert counts == {
        ("coinbase", "SUIUSD"): (0, 0, 0),
        ("kraken", "BTCUSD"): (0, 0, 0),
        ("kraken", "SUIUSD"): (1, 1, 0),
    }


def test_forward_paper_counts_an_entry_only_as_a_buy_and_a_stop_only_as_a_sell(home: Path) -> None:
    _install_pack(home, _fixture_pack())
    _seed_journal(
        home, [_tick(ts=T0_S + 3600, pack=PACK_ID, pair="SUIUSD", entry_coid="kb-entry-1", stop_fill_ids=["stop-1"])]
    )
    # A sell under the entry coid and a buy under the stop fill id join nothing.
    _seed_wallet(
        home,
        "kraken",
        [
            _fill("kb-entry-1", "SUIUSD", "sell", T0_MS + HOUR_MS + 1),
            _fill("stop-1", "SUIUSD", "buy", T0_MS + HOUR_MS + 2),
        ],
    )
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    headers = _read_headers(csrf, session)

    forward = _evidence(app, headers)["results"]["forward_paper"]
    assert forward["summary"] == "unavailable"
    assert forward["reason"] == "No paper fill joins this pack's journal ticks."

    _seed_wallet(
        home,
        "kraken",
        [
            _fill("kb-entry-1", "SUIUSD", "buy", T0_MS + HOUR_MS + 1),
            _fill("stop-1", "SUIUSD", "sell", T0_MS + HOUR_MS + 2),
        ],
    )
    combined = _evidence(app, headers)["results"]["forward_paper"]["summary"]["combined"]
    assert (combined["joined_fill_count"], combined["entry_fill_count"], combined["stop_fill_count"]) == (2, 1, 1)


@pytest.mark.parametrize("surplus", [0, 1], ids=["at-the-wire-cap", "one-past-the-wire-cap"])
def test_forward_paper_counts_every_ledger_event_at_and_past_the_wire_cap(home: Path, surplus: int) -> None:
    cap = paper_app.FORWARD_PAPER_LEDGER_MAX_EVENTS
    _install_pack(home, _fixture_pack())
    # A busy pack's older ticks fill the wire ledger; this pack's tick and fill are the newest events.
    busy = [_tick(ts=T0_S + i, pack="busy-pack", pair="BTCUSD") for i in range(cap - 2 + surplus)]
    late = T0_S + 2 * cap
    _seed_journal(home, [*busy, _tick(ts=late, pack=PACK_ID, pair="SUIUSD", entry_coid="kb-entry-1")])
    _seed_wallet(home, "kraken", [_fill("kb-entry-1", "SUIUSD", "buy", late * 1000 + 5)])
    wire = paper_app.project_forward_paper_ledger(home)["events"]
    assert len(wire) == cap
    # One past the cap, the wire drops the newest event: this pack's fill.
    assert [event["kind"] for event in wire].count("fill") == (1 - surplus)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)

    forward = _evidence(app, _read_headers(csrf, session))["results"]["forward_paper"]

    assert set(forward) == FORWARD_PAPER_KEYS
    assert forward["summary"]["combined"] == {
        "kind": "forward_paper",
        "run_count": 1,
        "tick_count": 1,
        "joined_fill_count": 1,
        "entry_fill_count": 1,
        "stop_fill_count": 0,
    }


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


UNAVAILABLE_BODY = {
    "schema_version": "1",
    "code": "evidence_unavailable",
    "message": "Krellbot could not read this pack's evidence.",
}


@pytest.mark.parametrize(
    "error",
    [OSError("/home/secret/journal unreadable"), KeyError("/home/secret"), RecursionError("/home/secret too deep")],
    ids=["os-error", "key-error", "recursion-error"],
)
@pytest.mark.parametrize("where", ["paper-ledger", "job-store"])
def test_any_failure_while_building_evidence_is_a_500_in_the_house_shape_without_its_text(
    home: Path, monkeypatch, error: BaseException, where: str
) -> None:
    _install_pack(home, _fixture_pack())
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)

    def fail(*_args, **_kwargs):
        raise error

    if where == "paper-ledger":
        monkeypatch.setattr(paper_app, "project_forward_paper_ledger", fail)
    else:
        monkeypatch.setattr(jobs_module.JobManager, "run_evidence", fail)

    status, flat, raw = _get_raw(app, f"/api/v1/packs/{PACK_ID}/evidence", _read_headers(csrf, session))

    assert status == 500
    assert json.loads(raw) == UNAVAILABLE_BODY
    assert flat.get("cache-control") == "no-store"
    assert b"secret" not in raw and type(error).__name__.encode() not in raw


def test_evidence_reads_only_the_requested_packs_runs_and_side_cars(home: Path, monkeypatch) -> None:
    other = _write(home / "packs" / "other.json", json.dumps({**_fixture_pack(), "id": "other"}))
    pack_path = _install_pack(home, _fixture_pack())
    csv_path = _fixture_csv(home)
    kb_license.write_catalogue_cache(home, _catalogue({"id": "free-dual-ma", "tier": "free"}))
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    headers = _read_headers(csrf, session)
    for fee in (10, 11):
        _run(app, csrf, session, _request(other, csv_path, fee_bps=fee))
    mine = _job_reads(app, headers, _run(app, csrf, session, _request(pack_path, csv_path)))["run"]["run"]
    reads: list[dict] = []
    side_cars: list[str] = []
    real_run_evidence = jobs_module.JobManager.run_evidence
    real_analytics_for = jobs_module.JobManager.analytics_for

    def counting_run_evidence(self, **kwargs):
        reads.append(kwargs)
        return real_run_evidence(self, **kwargs)

    def counting_analytics_for(self, job_id):
        side_cars.append(job_id)
        return real_analytics_for(self, job_id)

    monkeypatch.setattr(jobs_module.JobManager, "run_evidence", counting_run_evidence)
    monkeypatch.setattr(jobs_module.JobManager, "analytics_for", counting_analytics_for)

    record = _evidence(app, headers)

    local = _identity(_fixture_pack())
    assert reads == [{"strategy_id": PACK_ID, "pack_sha256": local}]
    assert len(side_cars) == 1
    assert [entry["run_id"] for entry in record["results"]["historical"]["runs"]] == [mine["run_id"]]
    assert record["results"]["historical"]["trials"] == {"runs_recorded": 1, "distinct_pack_sha256": 1}

    # An unknown pack and a pack with no bytes to bind read no job at all.
    reads.clear()
    side_cars.clear()
    assert _get(app, "/api/v1/packs/no-such-pack/evidence", headers)[0] == 404
    assert _evidence(app, headers, "free-dual-ma")["verification"] == NOT_INSTALLED
    assert reads == [] and side_cars == []


def test_the_evidence_record_is_built_off_the_event_loop(home: Path, monkeypatch) -> None:
    _install_pack(home, _fixture_pack())
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    real = pack_evidence.build_pack_evidence
    where: list[str] = []

    def spy(*args, **kwargs):
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            where.append("worker thread")
        else:
            where.append("event loop")
        return real(*args, **kwargs)

    monkeypatch.setattr(pack_evidence, "build_pack_evidence", spy)

    assert _evidence(app, _read_headers(csrf, session))["verification"] == "bound"
    assert where == ["worker thread"]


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
