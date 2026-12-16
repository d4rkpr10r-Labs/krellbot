"""A saved strategy travels as one file and comes back as new drafts.

``GET /api/v1/strategies/bundles/{strategy_id}`` (the read gate) exports one
owned strategy as bundle schema ``"1"``: each revision's canonical bytes,
parent id and ``created_at``, plus the stored research results whose receipt
``pack_sha256`` names one of those revisions, each with its M29.1 run record
when one names that result.

``POST /api/v1/strategies/bundles/dry-run`` (the state-change gate) reads a
bundle as untrusted input and reports what an import would do: each revision
would be created, is already here, or is left out with its reason (lint
errors included); each receipt is matched to a revision or left out; unknown
fields are listed. It writes nothing.

``POST /api/v1/strategies/bundles/commit`` (the state-change gate) needs the
plan digest that dry run returned. It creates new drafts through the draft
store and nothing else: no arm, no config, no journal, no outbox, no research
result.

Every candle below is a synthetic fixture and every receipt a backtest of it
or a hand-made stand-in, never market performance.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

from krellbot import paths as kb_paths
from krellbot.api.jobs import receipt_canonical_sha256
from krellbot.application import strategy_bundle
from krellbot.application.strategy import StrategyDraftService
from krellbot.backtest.receipt import pack_sha256 as receipt_pack_sha256
from krellbot.config import load_config
from krellbot.storage.database import OperationalStore
from krellbot.storage.outbox import Outbox
from krellbot.strategy_ir.v1 import strip_editor
from tests.test_ns06_api import TEST_PORT, _run_paper_arm, asgi_call
from tests.test_ns06_jobs import _bootstrap_session, _build_app, _get_job, _submit_job
from tests.test_ns08_strategy_drafts import _legacy_pack_dict, _valid_pack_dict
from tests.test_research_coverage_manifest import DETERMINISM_CSV, DETERMINISM_PACK, _lf_bytes

STRATEGY_ID = "sma-cross"
EXPORT_PATH = "/api/v1/strategies/bundles/{}"
DRY_RUN_PATH = "/api/v1/strategies/bundles/dry-run"
COMMIT_PATH = "/api/v1/strategies/bundles/commit"
PLAN_HEADER = "X-Krellbot-Import-Plan"
# 2026-03-02T00:00:00Z, the fixture CSV's first bar.
T0_S = 1_772_409_600
TERMINAL = {"succeeded", "failed", "cancelled", "interrupted"}


# ---------------------------------------------------------------------------
# Synthetic packs, revisions and bundles
# ---------------------------------------------------------------------------


def _fixture_pack(stop_pct: int | None = None) -> dict:
    """The sma-cross fixture pack; ``stop_pct`` makes another revision of it."""

    pack = json.loads(_lf_bytes(DETERMINISM_PACK).decode("utf-8"))
    if stop_pct is not None:
        pack["risk"]["stop"]["pct"] = stop_pct
    return pack


def _canonical_text(pack: dict) -> str:
    """The draft store's canonical form: sorted keys, no whitespace."""

    return json.dumps(pack, sort_keys=True, separators=(",", ":"))


def _revision(
    pack: dict | None = None,
    *,
    parent: str | None = None,
    created_at: str = "2026-03-02T00:00:00Z",
    text: str | None = None,
) -> dict:
    text = _canonical_text(pack) if text is None else text
    return {
        "revision_id": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        "parent_revision_id": parent,
        "created_at": created_at,
        "canonical_json": text,
    }


def _chain(*packs: dict) -> list[dict]:
    """Revisions of ``packs``, each the parent of the next."""

    out: list[dict] = []
    parent = None
    for index, pack in enumerate(packs):
        revision = _revision(pack, parent=parent, created_at=f"2026-03-02T00:0{index}:00Z")
        out.append(revision)
        parent = revision["revision_id"]
    return out


def _bundle(revisions: list[dict], receipts: list | tuple = (), *, strategy_id=STRATEGY_ID, **extra) -> dict:
    return {
        "bundle_schema": "1",
        "strategy_id": strategy_id,
        "revisions": list(revisions),
        "receipts": list(receipts),
        **extra,
    }


def _body(bundle: dict) -> bytes:
    return json.dumps(bundle).encode("utf-8")


def _identity(pack: dict) -> str:
    """The receipt identity of ``pack``: what a stored result's ``pack_sha256`` names."""

    return receipt_pack_sha256(strip_editor(pack))


def _receipt(pack: dict, **fields) -> dict:
    """A hand-made stored-result receipt naming ``pack``: a stand-in, never market performance."""

    receipt = {
        "engine_version": "0.0.0-test",
        "pack_sha256": _identity(pack),
        "data_manifest_sha256": "0" * 64,
        "venue": "kraken",
        "pair": "SUIUSD",
        "tf": "1h",
        "from": "2026-03-02",
        "to": "2026-03-03",
        "fee_bps": 10,
        "slippage_bps": 20,
        "slippage_mult": 1.0,
        "metrics": {"total_return_pct": 1.5, "trade_count": 2},
        "equity_curve": [0.0, 1.5],
    }
    receipt.update(fields)
    return receipt


def _run_naming(receipt: dict, run_id: str = "1" * 64) -> dict:
    """A run record whose ``receipt_canonical_sha256`` names ``receipt``."""

    return {
        "schema_version": "1",
        "run_id": run_id,
        "inputs": {"pack_sha256": receipt["pack_sha256"]},
        "receipt_canonical_sha256": receipt_canonical_sha256(receipt),
        "request": {"revision_id": None, "strategy_id": STRATEGY_ID},
        "state": "succeeded",
    }


# ---------------------------------------------------------------------------
# API helpers
# ---------------------------------------------------------------------------


def _headers(csrf: str, session: str, *, body: bytes | None = None, extra=()) -> list[tuple[str, str]]:
    headers = [
        ("Host", f"127.0.0.1:{TEST_PORT}"),
        ("Origin", f"http://127.0.0.1:{TEST_PORT}"),
        ("X-Krellbot-CSRF", csrf),
        ("Cookie", f"krellbot_session={session}"),
    ]
    if body is not None:
        headers += [("Content-Type", "application/json"), ("Content-Length", str(len(body)))]
    return headers + list(extra)


def _call(app, method: str, path: str, headers, body: bytes | None = None):
    status, flat, raw, _cookies = asgi_call(app, method=method, path=path, body=body, headers=headers)
    return status, {name.lower(): value for name, value in flat}, raw


def _dry_run(app, auth: tuple[str, str], body: bytes) -> tuple[int, dict]:
    csrf, session = auth
    status, _headers_out, raw = _call(app, "POST", DRY_RUN_PATH, _headers(csrf, session, body=body), body)
    return status, json.loads(raw)


def _commit(app, auth: tuple[str, str], body: bytes, plan: str | None) -> tuple[int, dict]:
    csrf, session = auth
    extra = [] if plan is None else [(PLAN_HEADER, plan)]
    status, _headers_out, raw = _call(app, "POST", COMMIT_PATH, _headers(csrf, session, body=body, extra=extra), body)
    return status, json.loads(raw)


def _export(app, auth: tuple[str, str], strategy_id: str = STRATEGY_ID):
    csrf, session = auth
    return _call(app, "GET", EXPORT_PATH.format(strategy_id), _headers(csrf, session))


def _listed(app, auth: tuple[str, str]) -> list[str]:
    """The revision ids the library lists, read from the drafts route, which must answer."""

    status, _headers_out, raw = _call(app, "GET", "/api/v1/strategies/drafts", _headers(*auth))
    assert status == 200, raw
    return [row["revision_id"] for row in json.loads(raw)["drafts"]]


def _streamed_post(app, path: str, headers: list[tuple[str, str]], chunks: list[bytes]) -> tuple[int, bytes, int]:
    """One POST whose body arrives in ``chunks``; returns the status, the body and how many chunks the app read.

    No Content-Length is sent unless ``headers`` names one, as a chunked upload does.
    """

    pending = list(chunks)
    read = {"chunks": 0}
    captured: dict = {"status": None, "body": b""}

    async def receive() -> dict:
        if not pending:
            return {"type": "http.disconnect"}
        read["chunks"] += 1
        chunk = pending.pop(0)
        return {"type": "http.request", "body": chunk, "more_body": bool(pending)}

    async def send(message: dict) -> None:
        if message["type"] == "http.response.start":
            captured["status"] = message["status"]
        elif message["type"] == "http.response.body":
            captured["body"] += message.get("body", b"")

    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": b"",
        "server": ("127.0.0.1", TEST_PORT),
        "client": ("127.0.0.1", 12345),
        "headers": [(name.lower().encode("latin-1"), value.encode("latin-1")) for name, value in headers],
        "root_path": "",
    }
    asyncio.run(app(scope, receive, send))
    return captured["status"], captured["body"], read["chunks"]


ONE_MIB = b" " * (1024 * 1024)


def _reviewed_commit(app, auth: tuple[str, str], body: bytes) -> tuple[dict, dict]:
    """Dry-run ``body``, then commit the plan that dry run returned."""

    status, report = _dry_run(app, auth, body)
    assert status == 200, report
    status, result = _commit(app, auth, body, report["plan_sha256"])
    assert status == 200, result
    return report, result


def _actions(report: dict) -> list[tuple[str, str, str | None]]:
    return [(row["revision_id"], row["action"], row["reason"]) for row in report["revisions"]]


def _snapshot(home: Path) -> dict[str, bytes]:
    """Every file under ``home`` with its bytes; sqlite's shared-memory index is not data."""

    return {
        path.relative_to(home).as_posix(): path.read_bytes()
        for path in sorted(home.rglob("*"))
        if path.is_file() and not path.name.endswith("-shm")
    }


def _outside_drafts(snapshot: dict[str, bytes]) -> dict[str, bytes]:
    return {name: data for name, data in snapshot.items() if not name.startswith("drafts/")}


def _armed(home: Path) -> list[tuple]:
    return [(armed.pack_id, armed.venue, armed.pair, armed.mode) for armed in load_config(home).armed]


def _seeded_home(root: Path) -> tuple[Path, list[tuple[int, str, str]]]:
    """A home holding an armed paper record, a journal file and an outbox row; and its ledger rows."""

    _run_paper_arm(root)
    journal = root / "journal"
    journal.mkdir(exist_ok=True)
    (journal / "2026-03-02.jsonl").write_text('{"event":"seed","ts":1772409600}\n', encoding="utf-8")
    store = OperationalStore(root / "ops.sqlite")
    # A fake send: the outbox row is a fixture, no order goes anywhere.
    Outbox(store).dispatch("seed-coid", '{"fake":true}', lambda _coid, _body: None, mode="paper", venue="kraken")
    ledger = store.read_ledger()
    store.connect().close()
    return root, ledger


def _backtest(app, auth: tuple[str, str], revision_id: str, csv: Path) -> str:
    """Run one research.backtest of a stored revision over the synthetic fixture CSV."""

    csrf, session = auth
    payload = {
        "kind": "research.backtest",
        "correlation_id": "bundle",
        "revision_id": revision_id,
        "dataset_csv": str(csv),
        "venue": "kraken",
        "fee_bps": 10,
        "slippage_bps": 20,
    }
    status, job = _submit_job(app, csrf, session, payload)
    assert status == 200, job
    deadline = time.monotonic() + 30.0
    while True:
        _status, snap = _get_job(app, csrf, session, job["id"])
        if snap["state"] in TERMINAL:
            break
        assert time.monotonic() < deadline, snap
        time.sleep(0.01)
    assert snap["state"] == "succeeded", snap
    return job["id"]


def _source_home(home: Path) -> dict:
    """Three revisions of sma-cross and one of trend-follow, with research results naming them.

    r1 is validated, so the import must not carry its state across. r1, r2
    and trend-follow each have a backtest with a run record; a copy of r1's
    stored result without its run record, renamed to name r3's bytes, stands
    for a result stored before M29.1.
    """

    r1 = StrategyDraftService(home, clock=lambda: T0_S).create(_fixture_pack())["revision_id"]
    r2 = StrategyDraftService(home, clock=lambda: T0_S + 60).edit(r1, _fixture_pack(40))["revision_id"]
    r3 = StrategyDraftService(home, clock=lambda: T0_S + 120).edit(r2, _fixture_pack(30))["revision_id"]
    other = StrategyDraftService(home, clock=lambda: T0_S).create(_valid_pack_dict())["revision_id"]
    assert StrategyDraftService(home).validate(r1)["state"] == "validated"

    csv = home / "inputs" / "fixture.csv"
    csv.parent.mkdir(parents=True, exist_ok=True)
    csv.write_bytes(_lf_bytes(DETERMINISM_CSV))
    app = _build_app(home)
    auth = _bootstrap_session(app)
    jobs = {rid: _backtest(app, auth, rid, csv) for rid in (r1, r2, other)}

    stored = json.loads((home / "research-jobs" / f"{jobs[r1]}.json").read_text(encoding="utf-8"))
    stored["job"]["id"] = "stored-before-run-records"
    stored["result"]["legacy_receipt"]["pack_sha256"] = _identity(_fixture_pack(30))
    stored.pop("run", None)
    stored.pop("coverage", None)
    (home / "research-jobs" / "stored-before-run-records.json").write_text(json.dumps(stored), encoding="utf-8")

    # A fresh app restores every stored job, the one without a run record included.
    app = _build_app(home)
    return {
        "app": app,
        "auth": _bootstrap_session(app),
        "revisions": [r1, r2, r3],
        "identities": [_identity(_fixture_pack()), _identity(_fixture_pack(40)), _identity(_fixture_pack(30))],
        "other_identity": _identity(_valid_pack_dict()),
    }


# ---------------------------------------------------------------------------
# Export and the round trip
# ---------------------------------------------------------------------------


def test_export_carries_each_revision_its_parent_and_the_results_that_name_it(home: Path) -> None:
    source = _source_home(home)
    r1, r2, r3 = source["revisions"]
    id1, id2, id3 = source["identities"]
    store = StrategyDraftService(home)

    status, headers, raw = _export(source["app"], source["auth"])

    assert status == 200, raw
    assert headers["content-type"].startswith("application/json")
    assert headers["cache-control"] == "no-store"
    assert headers["content-disposition"] == 'attachment; filename="sma-cross.strategy-bundle.json"'
    bundle = json.loads(raw)
    assert set(bundle) == {"bundle_schema", "strategy_id", "revisions", "receipts"}
    assert bundle["bundle_schema"] == "1"
    assert bundle["strategy_id"] == STRATEGY_ID

    revisions = bundle["revisions"]
    assert [entry["revision_id"] for entry in revisions] == [r1, r2, r3]
    assert [entry["parent_revision_id"] for entry in revisions] == [None, r1, r2]
    assert [entry["created_at"] for entry in revisions] == [
        "2026-03-02T00:00:00Z",
        "2026-03-02T00:01:00Z",
        "2026-03-02T00:02:00Z",
    ]
    for entry in revisions:
        assert set(entry) == {"revision_id", "parent_revision_id", "created_at", "canonical_json"}
        assert entry["canonical_json"].encode("utf-8") == store.canonical_bytes(entry["revision_id"])

    receipts = bundle["receipts"]
    for entry in receipts:
        assert set(entry) == {"receipt", "run"}
    named = sorted((entry["receipt"]["pack_sha256"], entry["run"] is not None) for entry in receipts)
    assert named == sorted([(id1, True), (id2, True), (id3, False)])
    for entry in receipts:
        if entry["run"] is not None:
            assert entry["run"]["receipt_canonical_sha256"] == receipt_canonical_sha256(entry["receipt"])
            assert entry["run"]["request"]["revision_id"] in {r1, r2}
            # J7.3 is not delivered here: the receipt window stays date-only.
            assert len(entry["receipt"]["from"]) == len("2026-03-02")
    assert source["other_identity"] not in raw.decode("utf-8")
    assert str(home) not in raw.decode("utf-8")

    # The same strategy exports the same bytes again.
    assert _export(source["app"], source["auth"])[2] == raw


class _StoredResults:
    """A stand-in for the research job store: stored results and the run records listed with them; nothing runs."""

    def __init__(self, evidence: list[dict]) -> None:
        self._evidence = evidence

    def run_evidence(self) -> list[dict]:
        return [dict(row) for row in self._evidence]

    def list_jobs(self) -> list:
        return []


def test_export_carries_a_run_record_only_with_the_result_it_names(home: Path) -> None:
    StrategyDraftService(home, clock=lambda: T0_S).create(_fixture_pack())
    named = _receipt(_fixture_pack())
    other = _receipt(_fixture_pack(), to="2026-03-04")
    stored = _StoredResults(
        [
            {"receipt": named, "run": _run_naming(named)},
            # A run record listed with a result it does not name, as a damaged store could list it.
            {"receipt": other, "run": _run_naming(named, run_id="2" * 64)},
        ]
    )

    bundle = json.loads(strategy_bundle.export_bundle(home, STRATEGY_ID, jobs=stored))

    carried = {entry["receipt"]["to"]: entry["run"] for entry in bundle["receipts"]}
    assert set(carried) == {"2026-03-03", "2026-03-04"}
    assert carried["2026-03-03"]["run_id"] == "1" * 64
    assert carried["2026-03-04"] is None


def test_round_trip_into_a_second_home_creates_drafts_only(home: Path, tmp_path_factory) -> None:
    source = _source_home(home)
    r1, r2, r3 = source["revisions"]
    _status, _headers_out, raw = _export(source["app"], source["auth"])
    exported = json.loads(raw)

    second, ledger_before = _seeded_home(tmp_path_factory.mktemp("second-home"))
    assert [row[1] for row in ledger_before] == ["outbox"]
    app = _build_app(second)
    auth = _bootstrap_session(app)
    armed_before = _armed(second)
    assert armed_before, "the second home starts with an armed paper record"
    config_before = (second / "config.json").read_bytes()
    before = _snapshot(second)
    journal_before = {name: data for name, data in before.items() if name.startswith("journal/")}
    assert journal_before
    assert "ops.sqlite" in before

    status, report = _dry_run(app, auth, raw)

    assert status == 200, report
    assert _snapshot(second) == before, "a dry run writes nothing"
    assert report["code"] == "bundle_dry_run"
    assert report["strategy_id"] == STRATEGY_ID
    assert report["bundle_sha256"] == hashlib.sha256(raw).hexdigest()
    assert report["revisions_on_this_machine"] == 0
    assert _actions(report) == [(r1, "create", None), (r2, "create", None), (r3, "create", None)]
    assert [row["parent_revision_id"] for row in report["revisions"]] == [None, r1, r2]
    by_revision = {tuple(entry["revision_ids"]): entry for entry in report["receipts"]}
    assert set(by_revision) == {(r1,), (r2,), (r3,)}
    assert {entry["status"] for entry in report["receipts"]} == {"matched"}
    assert by_revision[(r1,)]["run_record"] == "names_this_result"
    assert by_revision[(r2,)]["run_record"] == "names_this_result"
    assert by_revision[(r3,)]["run_record"] == "none"
    assert by_revision[(r3,)]["run_id"] is None
    assert by_revision[(r1,)]["from"] == "2026-03-02"
    assert report["unknown_fields"] == []
    assert report["counts"] == {"create": 3, "exists": 0, "left_out": 0, "receipts_matched": 3, "receipts_left_out": 0}

    status, result = _commit(app, auth, raw, report["plan_sha256"])

    assert status == 200, result
    assert result["code"] == "bundle_imported"
    assert result["created"] == [r1, r2, r3]
    assert result["already_here"] == []
    after = _snapshot(second)
    assert _outside_drafts(after) == _outside_drafts(before), "only drafts change"
    assert set(after) - set(before) == {
        f"drafts/{STRATEGY_ID}/{rid}{suffix}" for rid in (r1, r2, r3) for suffix in (".json", ".meta.json")
    }
    assert (second / "config.json").read_bytes() == config_before
    assert {name: data for name, data in after.items() if name.startswith("journal/")} == journal_before
    assert after["ops.sqlite"] == before["ops.sqlite"]
    assert _armed(second) == armed_before
    assert OperationalStore(second / "ops.sqlite").read_ledger() == ledger_before

    imported = StrategyDraftService(second)
    for entry in exported["revisions"]:
        summary = imported.get(entry["revision_id"])
        assert imported.canonical_bytes(entry["revision_id"]) == entry["canonical_json"].encode("utf-8")
        assert summary["parent_revision_id"] == entry["parent_revision_id"]
        assert summary["created_at"] == entry["created_at"]
        assert summary["state"] == "draft"
        assert summary["runnable"] is False

    # The second home exports the same revisions; research results are shown at import, never stored.
    status, _headers_out, raw_back = _export(app, auth)
    assert status == 200
    assert json.loads(raw_back)["revisions"] == exported["revisions"]
    assert json.loads(raw_back)["receipts"] == []
    assert not (second / "research-jobs").exists() or not any((second / "research-jobs").iterdir())

    # Importing the same file again finds every revision already here.
    status, again = _dry_run(app, auth, raw)
    assert status == 200
    assert _actions(again) == [(r1, "exists", None), (r2, "exists", None), (r3, "exists", None)]
    assert again["revisions_on_this_machine"] == 3
    assert {entry["status"] for entry in again["receipts"]} == {"matched"}


def test_importing_into_the_home_it_came_from_creates_nothing(home: Path) -> None:
    source = _source_home(home)
    r1, r2, r3 = source["revisions"]
    _status, _headers_out, raw = _export(source["app"], source["auth"])
    before = _snapshot(home)

    report, result = _reviewed_commit(source["app"], source["auth"], raw)

    assert _actions(report) == [(r1, "exists", None), (r2, "exists", None), (r3, "exists", None)]
    assert report["revisions_on_this_machine"] == 3
    assert result["created"] == []
    assert result["already_here"] == [r1, r2, r3]
    assert _snapshot(home) == before
    assert StrategyDraftService(home).get(r1)["state"] == "validated"


def test_a_dry_run_writes_nothing_and_a_commit_needs_the_plan_it_reviewed(home: Path) -> None:
    app = _build_app(home)
    auth = _bootstrap_session(app)
    revisions = _chain(_fixture_pack(), _fixture_pack(40))
    body = _body(_bundle(revisions))
    before = _snapshot(home)

    status, report = _dry_run(app, auth, body)

    assert status == 200, report
    assert _snapshot(home) == before
    assert not (home / "drafts").exists()
    assert len(report["plan_sha256"]) == 64

    status, refused = _commit(app, auth, body, None)
    assert status == 409, refused
    assert refused["code"] == "confirmation_required"
    status, refused = _commit(app, auth, body, "0" * 64)
    assert status == 409, refused
    assert refused["code"] == "plan_changed"
    status, refused = _commit(app, auth, body, "not a digest")
    assert status == 409, refused
    assert refused["code"] == "confirmation_required"
    assert _snapshot(home) == before

    # A plan reviewed for other bytes does not confirm these.
    other_body = _body(_bundle(_chain(_fixture_pack(10))))
    _status, other_report = _dry_run(app, auth, other_body)
    status, refused = _commit(app, auth, body, other_report["plan_sha256"])
    assert status == 409, refused
    assert refused["code"] == "plan_changed"
    assert _snapshot(home) == before

    # Once something the plan would create is already here, the reviewed plan no longer holds.
    StrategyDraftService(home).create(_fixture_pack())
    status, refused = _commit(app, auth, body, report["plan_sha256"])
    assert status == 409, refused
    assert refused["code"] == "plan_changed"
    assert not StrategyDraftService(home).exists(revisions[1]["revision_id"])


def test_a_plan_reviewed_for_the_same_revisions_with_other_dates_does_not_confirm_these_bytes(home: Path) -> None:
    app = _build_app(home)
    auth = _bootstrap_session(app)
    reviewed = _chain(_fixture_pack(), _fixture_pack(40))
    redated = [dict(revision, created_at="2026-03-01T00:00:00Z") for revision in reviewed]
    status, report = _dry_run(app, auth, _body(_bundle(reviewed)))
    assert status == 200, report
    _status, other = _dry_run(app, auth, _body(_bundle(redated)))
    assert _actions(other) == _actions(report), "the same revisions, the same actions"

    status, refused = _commit(app, auth, _body(_bundle(redated)), report["plan_sha256"])

    assert status == 409, refused
    assert refused["code"] == "plan_changed"
    assert not (home / "drafts").exists()


def test_the_review_says_when_a_new_draft_gets_the_import_time_instead_of_the_files_date(home: Path) -> None:
    now = T0_S + 3600  # 2026-03-02T01:00:00Z
    stamps = ["2026-03-02T00:00:00Z", "2026-03-02T02:00:00Z", "1999-12-31T23:59:59Z", "yesterday"]
    revisions = [_revision(_fixture_pack(10 + index), created_at=stamp) for index, stamp in enumerate(stamps)]
    body = _body(_bundle(revisions))

    report = strategy_bundle.dry_run(home, body, clock=lambda: now)

    assert [row["created_at_kept"] for row in report["revisions"]] == [True, False, False, False]
    assert [row["created_at"] for row in report["revisions"]] == stamps
    # Once the future date has passed, a draft would keep it: that is not the plan that was reviewed.
    with pytest.raises(strategy_bundle.BundleRefused) as refused:
        strategy_bundle.commit(home, body, plan_sha256=report["plan_sha256"], clock=lambda: now + 7200)
    assert refused.value.code == "plan_changed"
    assert not (home / "drafts").exists()

    result = strategy_bundle.commit(home, body, plan_sha256=report["plan_sha256"], clock=lambda: now)

    store = StrategyDraftService(home)
    assert [store.get(revision_id)["created_at"] for revision_id in result["created"]] == [
        "2026-03-02T00:00:00Z",
        "2026-03-02T01:00:00Z",
        "2026-03-02T01:00:00Z",
        "2026-03-02T01:00:00Z",
    ]


def test_an_imported_created_at_is_kept_only_when_it_is_a_plain_past_utc_time(home: Path) -> None:
    app = _build_app(home)
    auth = _bootstrap_session(app)
    stamps = ["2026-03-02T00:00:00Z", "2999-01-01T00:00:00Z", "1999-12-31T23:59:59Z", "yesterday", ""]
    revisions = [_revision(_fixture_pack(10 + index), created_at=stamp) for index, stamp in enumerate(stamps)]
    started = datetime.now(timezone.utc).replace(microsecond=0)

    _report, result = _reviewed_commit(app, auth, _body(_bundle(revisions)))

    finished = datetime.now(timezone.utc)
    assert result["created"] == [revision["revision_id"] for revision in revisions]
    store = StrategyDraftService(home)
    kept = store.get(revisions[0]["revision_id"])["created_at"]
    assert kept == "2026-03-02T00:00:00Z"
    for revision in revisions[1:]:
        stamp = store.get(revision["revision_id"])["created_at"]
        when = datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        assert started <= when <= finished, (revision["created_at"], stamp)


# ---------------------------------------------------------------------------
# Untrusted input
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("schema", ["2", "1.0", 1, None, "missing"])
def test_a_file_of_another_bundle_schema_is_refused_whole(home: Path, schema) -> None:
    app = _build_app(home)
    auth = _bootstrap_session(app)
    bundle = _bundle(_chain(_fixture_pack()))
    if schema == "missing":
        del bundle["bundle_schema"]
    else:
        bundle["bundle_schema"] = schema
    before = _snapshot(home)

    status, refused = _dry_run(app, auth, _body(bundle))

    assert status == 400, refused
    assert refused["code"] == "unsupported_bundle_schema"
    assert refused["ok"] is False
    assert _snapshot(home) == before


@pytest.mark.parametrize(
    "body",
    [
        b"\xff\xfe not text",
        b"not json",
        b'{"bundle_schema":"1","strategy_id":"sma-cross","revisions":[],"receipts":[],"x":NaN}',
        b'{"bundle_schema":"1","strategy_id":"sma-cross","revisions":[],"receipts":[],"x":Infinity}',
        b'{"bundle_schema":"1","strategy_id":"sma-cross","revisions":[],"receipts":[],"x":1e400}',
        b'{"bundle_schema":"1","bundle_schema":"1","strategy_id":"sma-cross","revisions":[],"receipts":[]}',
    ],
    ids=["not-utf8", "not-json", "nan", "infinity", "overflow", "duplicate-key"],
)
def test_a_file_that_is_not_strict_json_is_refused_whole(home: Path, body: bytes) -> None:
    app = _build_app(home)
    auth = _bootstrap_session(app)

    status, refused = _dry_run(app, auth, body)

    assert status == 400, refused
    assert refused["code"] == "not_json"


@pytest.mark.parametrize(
    "bundle",
    [
        [],
        "a string",
        {"bundle_schema": "1", "strategy_id": STRATEGY_ID, "revisions": [], "receipts": []},
        {"bundle_schema": "1", "strategy_id": STRATEGY_ID, "revisions": {}, "receipts": []},
        {"bundle_schema": "1", "strategy_id": STRATEGY_ID, "revisions": ["x"], "receipts": []},
        {"bundle_schema": "1", "strategy_id": STRATEGY_ID, "revisions": [{}], "receipts": []},
        {"bundle_schema": "1", "strategy_id": STRATEGY_ID, "receipts": []},
        {"bundle_schema": "1", "strategy_id": STRATEGY_ID, "revisions": [_revision(_fixture_pack())], "receipts": {}},
        {"bundle_schema": "1", "strategy_id": STRATEGY_ID, "revisions": [_revision(_fixture_pack())]},
    ],
    ids=[
        "array",
        "string",
        "no-revisions",
        "revisions-object",
        "revision-string",
        "revision-empty",
        "no-revisions-key",
        "receipts-object",
        "missing-receipts",
    ],
)
def test_a_file_that_does_not_have_the_bundle_shape_is_refused_whole(home: Path, bundle) -> None:
    app = _build_app(home)
    auth = _bootstrap_session(app)

    status, refused = _dry_run(app, auth, json.dumps(bundle).encode("utf-8"))

    assert status == 400, refused
    assert refused["code"] == "invalid_bundle"


def test_a_deeply_nested_file_is_refused_whole(home: Path) -> None:
    app = _build_app(home)
    auth = _bootstrap_session(app)
    bundle = _bundle(_chain(_fixture_pack()), [{"receipt": _receipt(_fixture_pack()), "run": None}])
    deep: list = []
    for _ in range(200):
        deep = [deep]
    bundle["receipts"][0]["receipt"]["deep"] = deep

    status, refused = _dry_run(app, auth, _body(bundle))

    assert status == 400, refused
    assert refused["code"] == "invalid_bundle"


def _nested(levels: int, kind: type) -> dict | list:
    value: dict | list = kind()
    for _ in range(levels - 1):
        value = {"a": value} if kind is dict else [value]
    return value


# Run by a fresh interpreter: tracemalloc counts every thread of its process, and
# this test process holds other tests' threads (job workers wake every 0.1 s).
_NESTING_MEMORY_PROBE = """
import gc, sys, threading, tracemalloc

from krellbot.application import strategy_bundle

wide = [[[]] for _ in range(int(sys.argv[1]))]
assert threading.active_count() == 1, f"the probe needs a process of its own: {threading.enumerate()}"
gc.collect()
gc.disable()
tracemalloc.start()
too_deep = strategy_bundle._too_deep(wide, strategy_bundle.MAX_JSON_DEPTH)
peak = tracemalloc.get_traced_memory()[1]
tracemalloc.stop()
print(too_deep, peak)
"""


def test_checking_nesting_takes_memory_for_the_depth_not_for_the_width(home: Path) -> None:
    limit = strategy_bundle.MAX_JSON_DEPTH
    for kind in (list, dict):
        assert strategy_bundle._too_deep(_nested(limit, kind), limit) is False
        assert strategy_bundle._too_deep(_nested(limit + 1, kind), limit) is True

    probe = subprocess.run(
        [sys.executable, "-c", _NESTING_MEMORY_PROBE, "200000"],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )

    assert probe.returncode == 0, probe.stderr
    too_deep, peak = probe.stdout.split()
    assert too_deep == "False"
    # Each child holds an array, so the walk opens it. A walk that keeps anything for every child, or for every
    # child that holds something, costs at least 8 bytes a child: 1.6 MB for these.
    assert int(peak) < 64 * 1024, f"checking 200,000 arrays that each hold an empty array took {peak} bytes"


def test_a_file_over_the_size_bound_is_refused_before_it_is_read(home: Path, monkeypatch) -> None:
    app = _build_app(home)
    auth = _bootstrap_session(app)
    small = _body(_bundle(_chain(_fixture_pack())))
    status, report = _dry_run(app, auth, small)
    assert status == 200, report
    # Still a well-formed bundle: only its trailing whitespace pushes it over the bound.
    oversize = small + b" " * (strategy_bundle.MAX_BUNDLE_BYTES + 1 - len(small))
    before = _snapshot(home)

    status, refused = _dry_run(app, auth, oversize)
    assert status == 413, refused
    assert refused["code"] == "bundle_too_large"
    status, refused = _commit(app, auth, oversize, report["plan_sha256"])
    assert status == 413, refused
    assert refused["code"] == "bundle_too_large"
    assert _snapshot(home) == before

    with pytest.raises(strategy_bundle.BundleRefused) as refusal:
        strategy_bundle.dry_run(home, oversize)
    assert refusal.value.code == "bundle_too_large"

    # The route refuses an oversize upload itself: the file is never handed to the reader.
    handed: list[int] = []

    def reader(_home, body, **_kwargs):
        handed.append(len(body))
        raise AssertionError("an oversize file reached the reader")

    monkeypatch.setattr(strategy_bundle, "dry_run", reader)
    monkeypatch.setattr(strategy_bundle, "commit", reader)
    status, refused = _dry_run(app, auth, oversize)
    assert status == 413, refused
    status, refused = _commit(app, auth, oversize, report["plan_sha256"])
    assert status == 413, refused
    assert handed == []


def _refusing_reader(monkeypatch) -> list[int]:
    """Stand in for the module's dry run and commit; returns the sizes of the bodies they were handed."""

    handed: list[int] = []

    def reader(_home, body, **_kwargs):
        handed.append(len(body))
        raise AssertionError("an oversize file reached the reader")

    monkeypatch.setattr(strategy_bundle, "dry_run", reader)
    monkeypatch.setattr(strategy_bundle, "commit", reader)
    return handed


@pytest.mark.parametrize("path", [DRY_RUN_PATH, COMMIT_PATH])
def test_an_oversize_upload_that_declares_no_length_is_refused_before_the_reader(
    home: Path, monkeypatch, path: str
) -> None:
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    small = _body(_bundle(_chain(_fixture_pack())))
    handed = _refusing_reader(monkeypatch)
    headers = _headers(csrf, session) + [("Content-Type", "application/json"), (PLAN_HEADER, "0" * 64)]

    status, raw, _read = _streamed_post(app, path, headers, [small] + [ONE_MIB] * 16)

    assert status == 413, raw
    assert json.loads(raw)["code"] == "bundle_too_large"
    assert handed == []


@pytest.mark.parametrize(
    "declared", [str(strategy_bundle.MAX_BUNDLE_BYTES + 1), "9" * 5000], ids=["one-byte-over", "5000-digits"]
)
@pytest.mark.parametrize("path", [DRY_RUN_PATH, COMMIT_PATH])
def test_an_upload_declared_over_the_size_bound_is_refused_unread(
    home: Path, monkeypatch, path: str, declared: str
) -> None:
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    small = _body(_bundle(_chain(_fixture_pack())))
    handed = _refusing_reader(monkeypatch)
    headers = _headers(csrf, session) + [
        ("Content-Type", "application/json"),
        ("Content-Length", declared),
        (PLAN_HEADER, "0" * 64),
    ]

    status, raw, read = _streamed_post(app, path, headers, [small] + [ONE_MIB] * 16)

    assert status == 413, raw
    assert json.loads(raw)["code"] == "bundle_too_large"
    assert read == 0, "the body was read although its declared length is over the bound"
    assert handed == []


def test_too_many_or_too_large_revisions_and_receipts_are_refused_whole(home: Path) -> None:
    app = _build_app(home)
    auth = _bootstrap_session(app)
    pack = _fixture_pack()

    many = [_revision(dict(pack, version=f"1.0.{index}")) for index in range(strategy_bundle.MAX_REVISIONS + 1)]
    status, refused = _dry_run(app, auth, _body(_bundle(many)))
    assert status == 413, refused
    assert refused["code"] == "too_many_revisions"

    large = _revision(dict(pack, label="x" * strategy_bundle.MAX_REVISION_BYTES))
    status, refused = _dry_run(app, auth, _body(_bundle([large])))
    assert status == 413, refused
    assert refused["code"] == "revision_too_large"

    receipt = {"receipt": _receipt(pack), "run": None}
    status, refused = _dry_run(app, auth, _body(_bundle(_chain(pack), [receipt] * (strategy_bundle.MAX_RECEIPTS + 1))))
    assert status == 413, refused
    assert refused["code"] == "too_many_receipts"

    padded = {"receipt": _receipt(pack, equity_curve=[0.5] * strategy_bundle.MAX_RECEIPT_BYTES), "run": None}
    status, refused = _dry_run(app, auth, _body(_bundle(_chain(pack), [padded])))
    assert status == 413, refused
    assert refused["code"] == "receipt_too_large"
    assert not (home / "drafts").exists()


def test_a_revision_that_fails_lint_is_listed_with_its_errors_and_never_becomes_a_draft(home: Path) -> None:
    app = _build_app(home)
    auth = _bootstrap_session(app)
    good = _fixture_pack()
    bad = _fixture_pack(40)
    bad["entry"] = ["close", "crosses_above", "ghost"]
    after_bad = _fixture_pack(30)
    legacy = dict(_legacy_pack_dict(), id=STRATEGY_ID)
    prediction = {"schema_version": 2, "asset_class": "event_contract", "id": STRATEGY_ID}
    revisions = _chain(good, bad, after_bad) + [_revision(legacy), _revision(prediction)]
    receipts = [{"receipt": _receipt(bad), "run": None}]
    rid = [revision["revision_id"] for revision in revisions]

    report, result = _reviewed_commit(app, auth, _body(_bundle(revisions, receipts)))

    assert _actions(report) == [
        (rid[0], "create", None),
        (rid[1], "left_out", "lint_failed"),
        (rid[2], "left_out", "parent_left_out"),
        (rid[3], "left_out", "unsupported_format"),
        (rid[4], "left_out", "unsupported_format"),
    ]
    assert {"field": "entry.[1]", "message": "operand `ghost` is not a price field or a defined indicator"} in report[
        "revisions"
    ][1]["errors"]
    assert report["receipts"][0]["status"] == "left_out"
    assert report["receipts"][0]["reason"] == "revision_left_out"
    assert result["created"] == [rid[0]]
    assert sorted(result["left_out"]) == sorted(rid[1:])
    assert sorted(path.name for path in (home / "drafts" / STRATEGY_ID).iterdir()) == sorted(
        [f"{rid[0]}.json", f"{rid[0]}.meta.json"]
    )


def test_unknown_fields_are_listed_and_an_unknown_pack_field_leaves_its_revision_out(home: Path) -> None:
    app = _build_app(home)
    auth = _bootstrap_session(app)
    first = _fixture_pack()
    second = dict(_fixture_pack(40), colour="teal")
    revisions = _chain(first, second)
    revisions[0]["note"] = "from my laptop"
    receipts = [{"receipt": _receipt(first), "run": None, "extra": 1}]

    status, report = _dry_run(app, auth, _body(_bundle(revisions, receipts, exported_by="someone")))

    assert status == 200, report
    assert report["unknown_fields"] == ["exported_by", "revisions[0].note", "receipts[0].extra"]
    assert report["unknown_fields_total"] == 3
    assert _actions(report)[0][1:] == ("create", None)
    assert _actions(report)[1][1:] == ("left_out", "lint_failed")
    assert {"field": "colour", "message": "Additional properties are not allowed ('colour' was unexpected)"} in report[
        "revisions"
    ][1]["errors"]
    assert report["receipts"][0]["status"] == "matched"


def test_a_receipt_that_names_no_revision_is_listed_and_left_out(home: Path) -> None:
    app = _build_app(home)
    auth = _bootstrap_session(app)
    first, second = _fixture_pack(), _fixture_pack(40)
    revisions = _chain(first, second)
    r1, r2 = (revision["revision_id"] for revision in revisions)
    matched = _receipt(first)
    elsewhere = _receipt(_fixture_pack(10))
    misnamed = _receipt(second)
    receipts = [
        {"receipt": matched, "run": _run_naming(matched)},
        {"receipt": elsewhere, "run": _run_naming(elsewhere)},
        {"receipt": misnamed, "run": _run_naming(_receipt(second, to="2026-03-04"))},
        {"receipt": dict(matched, pack_sha256="../../config.json"), "run": None},
        {"receipt": "not a receipt", "run": None},
        {"receipt": dict(matched, **{"from": "2026-03-02T05:00:00Z"}), "run": None},
    ]
    jobs_before = sorted((home / "research-jobs").glob("*")) if (home / "research-jobs").exists() else []

    report, result = _reviewed_commit(app, auth, _body(_bundle(revisions, receipts)))

    entries = report["receipts"]
    assert [(entry["status"], entry["reason"]) for entry in entries] == [
        ("matched", None),
        ("left_out", "no_matching_revision"),
        ("matched", None),
        ("left_out", "not_a_receipt"),
        ("left_out", "not_a_receipt"),
        ("matched", None),
    ]
    assert entries[0]["revision_ids"] == [r1]
    assert entries[0]["run_record"] == "names_this_result"
    assert entries[0]["run_id"] == "1" * 64
    assert entries[1]["revision_ids"] == []
    assert entries[2]["revision_ids"] == [r2]
    assert entries[2]["run_record"] == "does_not_match"
    assert entries[2]["run_id"] is None
    # J7.3 is not delivered here: a window is shown only as the receipt's own date-only text.
    assert entries[5]["from"] == ""
    assert entries[5]["to"] == "2026-03-03"
    assert report["counts"]["receipts_matched"] == 3
    assert report["counts"]["receipts_left_out"] == 3
    assert result["created"] == [r1, r2]
    # A commit stores drafts only: no research result is written for any receipt.
    jobs_after = sorted((home / "research-jobs").glob("*")) if (home / "research-jobs").exists() else []
    assert jobs_after == jobs_before
    assert not (home / "receipts").exists() or not any((home / "receipts").iterdir())


def test_duplicate_revision_ids_refuse_the_whole_file(home: Path) -> None:
    app = _build_app(home)
    auth = _bootstrap_session(app)
    revisions = _chain(_fixture_pack(), _fixture_pack(40))

    status, refused = _dry_run(app, auth, _body(_bundle(revisions + [dict(revisions[0])])))

    assert status == 400, refused
    assert refused["code"] == "duplicate_revision_id"


def test_parent_links_that_loop_refuse_the_whole_file(home: Path) -> None:
    app = _build_app(home)
    auth = _bootstrap_session(app)
    a = _revision(_fixture_pack())
    b = _revision(_fixture_pack(40), parent=a["revision_id"])
    a["parent_revision_id"] = b["revision_id"]
    selfish = _revision(_fixture_pack(30))
    selfish["parent_revision_id"] = selfish["revision_id"]

    for revisions in ([a, b], [selfish]):
        status, refused = _dry_run(app, auth, _body(_bundle(revisions)))
        assert status == 400, refused
        assert refused["code"] == "parent_cycle"


def test_a_parent_that_is_not_in_the_file_leaves_that_revision_and_its_children_out(home: Path) -> None:
    app = _build_app(home)
    auth = _bootstrap_session(app)
    r1, r2, r3 = _chain(_fixture_pack(), _fixture_pack(40), _fixture_pack(30))
    other_root = _revision(_fixture_pack(20))

    report, result = _reviewed_commit(app, auth, _body(_bundle([r2, r3, other_root])))

    assert _actions(report) == [
        (r2["revision_id"], "left_out", "parent_not_in_bundle"),
        (r3["revision_id"], "left_out", "parent_left_out"),
        (other_root["revision_id"], "create", None),
    ]
    assert result["created"] == [other_root["revision_id"]]
    assert not StrategyDraftService(home).exists(r1["revision_id"])
    assert not StrategyDraftService(home).exists(r2["revision_id"])


def test_a_child_listed_before_its_parent_is_created_after_it(home: Path) -> None:
    app = _build_app(home)
    auth = _bootstrap_session(app)
    r1, r2, r3 = _chain(_fixture_pack(), _fixture_pack(40), _fixture_pack(30))

    report, result = _reviewed_commit(app, auth, _body(_bundle([r3, r1, r2])))

    assert [row[1:] for row in _actions(report)] == [("create", None)] * 3
    assert result["created"] == [r1["revision_id"], r2["revision_id"], r3["revision_id"]]
    store = StrategyDraftService(home)
    for revision in (r1, r2, r3):
        summary = store.get(revision["revision_id"])
        assert summary["parent_revision_id"] == revision["parent_revision_id"]
        assert store.canonical_bytes(revision["revision_id"]) == revision["canonical_json"].encode("utf-8")


SECRETS = ["kb_live_" + "A1b2C3d4E5f6G7h8I9j0K1", "-----BEGIN " + "RSA PRIVATE KEY-----"]


def test_a_revision_holding_a_secret_is_left_out_so_no_draft_carries_it(home: Path) -> None:
    app = _build_app(home)
    auth = _bootstrap_session(app)
    plain = _revision(_fixture_pack())
    holding = [
        _revision(dict(_fixture_pack(40 + index), label=f"note {secret}")) for index, secret in enumerate(SECRETS)
    ]

    report, result = _reviewed_commit(app, auth, _body(_bundle([plain, *holding])))

    assert [row[1:] for row in _actions(report)] == [
        ("create", None),
        ("left_out", "holds_a_secret"),
        ("left_out", "holds_a_secret"),
    ]
    assert all(secret not in json.dumps(report) for secret in SECRETS)
    assert result["created"] == [plain["revision_id"]]
    written = b"".join(path.read_bytes() for path in (home / "drafts").rglob("*.json"))
    assert all(secret.encode("utf-8") not in written for secret in SECRETS)


@pytest.mark.parametrize("secret", SECRETS, ids=["license-token", "private-key"])
def test_export_of_a_strategy_holding_a_secret_is_refused(home: Path, secret: str) -> None:
    StrategyDraftService(home).create(dict(_fixture_pack(), label=f"note {secret}"))
    app = _build_app(home)
    auth = _bootstrap_session(app)

    status, _headers_out, raw = _export(app, auth)

    assert status == 400, raw
    assert json.loads(raw)["code"] == "secret_detected"
    assert secret.encode("utf-8") not in raw


def test_a_revision_whose_bytes_are_not_what_its_id_names_is_left_out(home: Path) -> None:
    app = _build_app(home)
    auth = _bootstrap_session(app)
    honest = _revision(_fixture_pack())
    swapped = dict(_revision(_fixture_pack(40)), canonical_json=_canonical_text(_fixture_pack(30)))
    pretty_text = json.dumps(_fixture_pack(20), indent=2, sort_keys=True)
    pretty = _revision(text=pretty_text)
    with_editor = _revision(dict(_fixture_pack(10), editor={"x": 1}))
    not_json = _revision(text="{not json")
    not_a_pack = _revision(text="[1,2]")
    other_id = _revision(dict(_fixture_pack(), id="trend-follow"))
    hostile_id = _revision(dict(_fixture_pack(), id="../../config"))

    report, result = _reviewed_commit(
        app,
        auth,
        _body(_bundle([honest, swapped, pretty, with_editor, not_json, not_a_pack, other_id, hostile_id])),
    )

    assert [row[1:] for row in _actions(report)] == [
        ("create", None),
        ("left_out", "revision_id_mismatch"),
        ("left_out", "not_canonical"),
        ("left_out", "not_canonical"),
        ("left_out", "not_json"),
        ("left_out", "not_a_pack"),
        ("left_out", "strategy_id_mismatch"),
        ("left_out", "strategy_id_mismatch"),
    ]
    assert result["created"] == [honest["revision_id"]]
    assert sorted(path.name for path in (home / "drafts").iterdir()) == [STRATEGY_ID]
    assert not (home.parent / "config").exists()


def test_a_revision_whose_json_escapes_a_lone_surrogate_is_left_out_and_the_library_still_answers(home: Path) -> None:
    app = _build_app(home)
    auth = _bootstrap_session(app)
    plain = _revision(_fixture_pack())
    # An ASCII-only canonical text whose escape decodes to half a character.
    broken = _revision(dict(_fixture_pack(40), label="note \ud800 here"))
    assert broken["canonical_json"].isascii()

    report, result = _reviewed_commit(app, auth, _body(_bundle([plain, broken])))

    assert [row[1:] for row in _actions(report)] == [("create", None), ("left_out", "not_text")]
    assert result["created"] == [plain["revision_id"]]
    assert _listed(app, auth) == [plain["revision_id"]]


def test_text_shown_from_a_file_is_printable_and_never_half_a_character(home: Path) -> None:
    app = _build_app(home)
    auth = _bootstrap_session(app)
    pack = _fixture_pack()
    revision = _revision(pack, created_at="\ud800\u202e2026")
    shown = _receipt(pack, venue="\udc00\u202ekraken", pair="BTC\x00USD")
    bundle = _bundle([revision], [{"receipt": shown, "run": None}], **{"\ud800x": 1, "note\u202e": 2})

    status, report = _dry_run(app, auth, _body(bundle))

    assert status == 200, report
    assert report["revisions"][0]["created_at"] == "\ufffd\ufffd2026"
    assert report["revisions"][0]["created_at_kept"] is False
    assert (report["receipts"][0]["venue"], report["receipts"][0]["pair"]) == ("\ufffd\ufffdkraken", "BTC\ufffdUSD")
    assert report["unknown_fields"] == ["note\ufffd", "\ufffdx"]


def test_a_revision_saved_here_under_another_strategy_is_left_out(home: Path) -> None:
    app = _build_app(home)
    auth = _bootstrap_session(app)
    revision = _revision(_fixture_pack())
    StrategyDraftService(home).create(_fixture_pack())
    # A hand-moved folder: the same bytes, filed under another strategy.
    (home / "drafts" / STRATEGY_ID).rename(home / "drafts" / "other-strategy")

    report, result = _reviewed_commit(app, auth, _body(_bundle([revision])))

    assert _actions(report) == [(revision["revision_id"], "left_out", "held_by_another_strategy")]
    assert (result["created"], result["already_here"]) == ([], [])
    assert not (home / "drafts" / STRATEGY_ID).exists()


def test_a_revision_nested_deeper_than_the_bound_is_left_out(home: Path) -> None:
    app = _build_app(home)
    auth = _bootstrap_session(app)
    plain = _revision(_fixture_pack())
    nested = _revision(dict(_fixture_pack(40), deep=_nested(strategy_bundle.MAX_JSON_DEPTH + 5, list)))

    report, result = _reviewed_commit(app, auth, _body(_bundle([plain, nested])))

    assert [row[1:] for row in _actions(report)] == [("create", None), ("left_out", "too_deep")]
    assert report["revisions"][1]["errors"] == []
    assert result["created"] == [plain["revision_id"]]


@pytest.mark.parametrize(
    "strategy_id",
    ["../evil", "..", "a/b", "a\\b", "Sma-Cross", "", "-lead", "x" * 33, "sma-cross\n", 7, None],
)
def test_a_path_like_or_hostile_strategy_id_refuses_the_whole_file(home: Path, strategy_id) -> None:
    app = _build_app(home)
    auth = _bootstrap_session(app)
    pack = dict(_fixture_pack(), id=strategy_id)
    before = _snapshot(home)

    status, refused = _dry_run(app, auth, _body(_bundle([_revision(pack)], strategy_id=strategy_id)))

    assert status == 400, refused
    assert refused["code"] == "invalid_strategy_id"
    assert _snapshot(home) == before


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("revision_id", "../../config.json"),
        ("revision_id", "A" * 64),
        ("revision_id", "g" * 64),
        ("revision_id", "0" * 63),
        ("revision_id", "0" * 64 + "/x"),
        ("revision_id", 7),
        ("revision_id", None),
        ("parent_revision_id", "../drafts"),
        ("parent_revision_id", ""),
        ("parent_revision_id", "B" * 64),
        ("parent_revision_id", 7),
    ],
)
def test_a_path_like_or_hostile_revision_id_refuses_the_whole_file(home: Path, field: str, value) -> None:
    app = _build_app(home)
    auth = _bootstrap_session(app)
    revision = _revision(_fixture_pack())
    revision[field] = value
    before = _snapshot(home)

    status, refused = _dry_run(app, auth, _body(_bundle([revision])))

    assert status == 400, refused
    assert refused["code"] == "invalid_revision_id"
    assert _snapshot(home) == before


def test_a_commit_that_fails_part_way_says_exactly_which_drafts_it_created(home: Path, monkeypatch) -> None:
    app = _build_app(home)
    auth = _bootstrap_session(app)
    revisions = _chain(_fixture_pack(), _fixture_pack(40), _fixture_pack(30))
    r1, r2, r3 = (revision["revision_id"] for revision in revisions)
    body = _body(_bundle(revisions))
    status, report = _dry_run(app, auth, body)
    assert status == 200, report

    real_edit = StrategyDraftService.edit
    calls = {"edit": 0}

    def edit_until_the_disk_fills(self, parent_revision_id, pack, **kwargs):
        calls["edit"] += 1
        if calls["edit"] == 2:
            raise OSError("No space left on device: /secret/path")
        return real_edit(self, parent_revision_id, pack, **kwargs)

    monkeypatch.setattr(StrategyDraftService, "edit", edit_until_the_disk_fills)

    status, result = _commit(app, auth, body, report["plan_sha256"])

    assert status == 500, result
    assert result["ok"] is False
    assert result["code"] == "bundle_import_incomplete"
    assert result["created"] == [r1, r2]
    assert result["not_created"] == [r3]
    assert result["not_usable"] == []
    assert "secret" not in json.dumps(result)
    store = StrategyDraftService(home)
    assert store.exists(r1)
    assert store.exists(r2)
    assert not store.exists(r3)


def _meta_write_fails_at(monkeypatch, call: int, error: Exception) -> None:
    """Make the draft store's ``call``-th write of a revision's details raise ``error``: the disk fills between files."""

    real_write_meta = StrategyDraftService._write_meta
    calls = {"meta": 0}

    def write_meta(self, strategy_id, revision_id, meta):
        calls["meta"] += 1
        if calls["meta"] == call:
            raise error
        return real_write_meta(self, strategy_id, revision_id, meta)

    monkeypatch.setattr(StrategyDraftService, "_write_meta", write_meta)


def test_a_step_that_stops_between_a_drafts_two_files_keeps_its_file_and_a_retry_saves_it_once_the_file_is_moved(
    home: Path, monkeypatch
) -> None:
    app = _build_app(home)
    auth = _bootstrap_session(app)
    revisions = _chain(_fixture_pack(), _fixture_pack(40), _fixture_pack(30))
    r1, r2, r3 = (revision["revision_id"] for revision in revisions)
    r2_bytes = revisions[1]["canonical_json"].encode("utf-8")
    body = _body(_bundle(revisions))
    status, report = _dry_run(app, auth, body)
    assert status == 200, report

    with monkeypatch.context() as patched:
        _meta_write_fails_at(patched, 2, OSError("No space left on device"))
        status, result = _commit(app, auth, body, report["plan_sha256"])

    assert status == 500, result
    assert result["code"] == "bundle_import_incomplete"
    assert (result["created"], result["not_created"], result["not_usable"]) == ([r1], [r3], [r2])
    assert "if the library still does not show one, moving its file out of the drafts folder" in result["message"]
    folder = home / "drafts" / STRATEGY_ID
    half_saved = folder / f"{r2}.json"
    # Nothing is removed: the half-written revision file stays, byte for byte.
    assert sorted(path.name for path in folder.iterdir()) == sorted([f"{r1}.json", f"{r1}.meta.json", f"{r2}.json"])
    assert half_saved.read_bytes() == r2_bytes
    assert _listed(app, auth) == [r1]

    status, again = _dry_run(app, auth, body)
    assert status == 200, again
    assert _actions(again) == [
        (r1, "exists", None),
        (r2, "left_out", "not_usable_here"),
        (r3, "left_out", "parent_left_out"),
    ]
    assert (
        "If the library still does not show it, moving that copy's file out of the drafts folder"
        in again["revisions"][1]["message"]
    )
    status, retried = _commit(app, auth, body, again["plan_sha256"])

    assert status == 200, retried
    assert (retried["created"], retried["already_here"], retried["left_out"]) == ([], [r1], [r2, r3])
    assert half_saved.read_bytes() == r2_bytes
    assert _listed(app, auth) == [r1]

    # The person moves the file out of the drafts folder: the next import saves the rest.
    half_saved.rename(home / f"{r2}.json.moved")
    status, after = _dry_run(app, auth, body)
    assert status == 200, after
    assert _actions(after) == [(r1, "exists", None), (r2, "create", None), (r3, "create", None)]
    status, saved = _commit(app, auth, body, after["plan_sha256"])

    assert status == 200, saved
    assert (saved["created"], saved["already_here"]) == ([r2, r3], [r1])
    assert sorted(_listed(app, auth)) == sorted([r1, r2, r3])
    status, _headers_out, raw = _call(app, "GET", f"/api/v1/strategies/drafts/{r2}", _headers(*auth))
    assert status == 200, raw
    assert json.loads(raw)["parent_revision_id"] == r1


def test_a_step_that_fails_after_its_draft_is_saved_reports_that_draft_as_created(home: Path, monkeypatch) -> None:
    app = _build_app(home)
    auth = _bootstrap_session(app)
    revisions = _chain(_fixture_pack(), _fixture_pack(40), _fixture_pack(30))
    r1, r2, r3 = (revision["revision_id"] for revision in revisions)
    body = _body(_bundle(revisions))
    status, report = _dry_run(app, auth, body)
    assert status == 200, report
    real_summary = StrategyDraftService._summary
    failed = {"once": False}

    def summary(self, strategy_id, revision_id):
        # Reading r2 back right after both of its files were written fails once.
        if revision_id == r2 and not failed["once"]:
            failed["once"] = True
            raise OSError("Input/output error")
        return real_summary(self, strategy_id, revision_id)

    monkeypatch.setattr(StrategyDraftService, "_summary", summary)

    status, result = _commit(app, auth, body, report["plan_sha256"])

    assert status == 500, result
    assert (result["created"], result["not_created"], result["not_usable"]) == ([r1, r2], [r3], [])
    assert sorted(_listed(app, auth)) == sorted([r1, r2])


def _another_writer_during(
    monkeypatch, revision_id: str, *, before_step: bool, data: bytes, folder: str
) -> dict[str, Path]:
    """Stand in for another writer: it leaves ``data`` as ``revision_id``'s file in ``folder``, with no details.

    With ``before_step`` it does so once the step before is saved; otherwise
    during the step for ``revision_id``, which then fails. The returned
    mapping holds the file's path under ``"path"`` once it is written.
    """

    real_create_draft = strategy_bundle._create_draft
    target: dict[str, Path] = {}

    def create_draft(home_path, entry, now):
        target["path"] = home_path / "drafts" / folder / f"{revision_id}.json"
        if before_step and entry.revision_id != revision_id:
            outcome = real_create_draft(home_path, entry, now)
            target["path"].write_bytes(data)
            return outcome
        if not before_step and entry.revision_id == revision_id:
            target["path"].parent.mkdir(parents=True, exist_ok=True)
            target["path"].write_bytes(data)
            raise OSError("No space left on device")
        return real_create_draft(home_path, entry, now)

    monkeypatch.setattr(strategy_bundle, "_create_draft", create_draft)
    return target


@pytest.mark.parametrize(
    ("before_step", "same_bytes", "folder"),
    [
        (True, True, STRATEGY_ID),
        (False, True, STRATEGY_ID),
        (False, False, STRATEGY_ID),
        (False, True, "other-strategy"),
    ],
    ids=[
        "file-there-before-the-step",
        "file-written-during-the-step",
        "file-with-other-bytes",
        "file-in-another-strategy-folder",
    ],
)
def test_a_failed_step_never_removes_a_revision_file_whoever_wrote_it(
    home: Path, monkeypatch, before_step: bool, same_bytes: bool, folder: str
) -> None:
    revisions = _chain(_fixture_pack(), _fixture_pack(40))
    r1, r2 = (revision["revision_id"] for revision in revisions)
    body = _body(_bundle(revisions))
    plan = strategy_bundle.dry_run(home, body)["plan_sha256"]
    data = revisions[1]["canonical_json"].encode("utf-8") if same_bytes else b'{"written":"by someone else"}'
    written = _another_writer_during(monkeypatch, r2, before_step=before_step, data=data, folder=folder)

    result = strategy_bundle.commit(home, body, plan_sha256=plan)

    assert result["code"] == "bundle_import_incomplete"
    assert (result["created"], result["not_created"], result["not_usable"]) == ([r1], [], [r2])
    assert written["path"].read_bytes() == data


class _OsWithAnotherWriterFirst:
    """``os`` as ``krellbot.paths`` sees it: before the first replace onto ``target``, ``first()`` runs once."""

    def __init__(self, real_os, target: Path, first) -> None:
        self._real_os, self._target, self._first = real_os, target, first
        self._ran = False

    def __getattr__(self, name: str):
        return getattr(self._real_os, name)

    def replace(self, source, destination) -> None:
        if not self._ran and Path(destination) == self._target:
            self._ran = True
            self._first()
        self._real_os.replace(source, destination)


@pytest.mark.parametrize("its_details_land", ["after-the-import-answers", "before-the-import-reads-the-disk"])
def test_a_failed_step_never_removes_the_file_of_another_writer_saving_the_same_revision(
    home: Path, monkeypatch, its_details_land: str
) -> None:
    revisions = _chain(_fixture_pack(), _fixture_pack(40))
    r1, r2 = (revision["revision_id"] for revision in revisions)
    r1_bytes = revisions[0]["canonical_json"].encode("utf-8")
    body = _body(_bundle(revisions))
    plan = strategy_bundle.dry_run(home, body)["plan_sha256"]
    target = home / "drafts" / STRATEGY_ID / f"{r1}.json"
    file_written, details_may_land = threading.Event(), threading.Event()
    saved: list[dict] = []
    real_write_meta = StrategyDraftService._write_meta

    def write_meta(self, strategy_id, revision_id, meta):
        if threading.current_thread() is editor:
            file_written.set()
            assert details_may_land.wait(10)
        return real_write_meta(self, strategy_id, revision_id, meta)

    # An editor save of the same pack, as the draft route makes it: same revision, same temporary file.
    editor = threading.Thread(
        target=lambda: saved.append(StrategyDraftService(home).create(json.loads(r1_bytes))), daemon=True
    )

    def editor_gets_there_first() -> None:
        # Called inside the import's own replace of its written temporary file onto r1's file: the editor
        # rewrites that same temporary file and replaces it first, so the import's replace finds it gone.
        editor.start()
        assert file_written.wait(10)
        if its_details_land == "before-the-import-reads-the-disk":
            details_may_land.set()
            editor.join(10)

    monkeypatch.setattr(StrategyDraftService, "_write_meta", write_meta)
    monkeypatch.setattr(kb_paths, "os", _OsWithAnotherWriterFirst(kb_paths.os, target, editor_gets_there_first))

    result = strategy_bundle.commit(home, body, plan_sha256=plan)
    details_may_land.set()
    editor.join(10)

    assert result["code"] == "bundle_import_incomplete"
    if its_details_land == "after-the-import-answers":
        assert (result["created"], result["not_created"], result["not_usable"]) == ([], [r2], [r1])
    else:
        # A usable draft with no file before the step: listed as created, though the editor finished it.
        assert (result["created"], result["not_created"], result["not_usable"]) == ([r1], [r2], [])
    assert not editor.is_alive()
    assert [(answer["outcome"], answer["revision_id"]) for answer in saved] == [("created", r1)]
    assert target.read_bytes() == r1_bytes
    store = StrategyDraftService(home)
    assert [row["revision_id"] for row in store.list_owned_summaries()] == [r1]
    assert store.get(r1)["revision_id"] == r1


def test_a_failed_steps_revision_another_writer_had_begun_before_the_step_is_already_here_not_created(
    home: Path, monkeypatch
) -> None:
    revisions = _chain(_fixture_pack(), _fixture_pack(40), _fixture_pack(30))
    r1, r2, r3 = (revision["revision_id"] for revision in revisions)
    r2_bytes = revisions[1]["canonical_json"].encode("utf-8")
    body = _body(_bundle(revisions))
    plan = strategy_bundle.dry_run(home, body)["plan_sha256"]
    file_written, details_may_land = threading.Event(), threading.Event()
    saved: list[dict] = []
    real_write_meta = StrategyDraftService._write_meta
    real_create_draft = strategy_bundle._create_draft

    def write_meta(self, strategy_id, revision_id, meta):
        if threading.current_thread() is editor:
            file_written.set()
            assert details_may_land.wait(10)
        return real_write_meta(self, strategy_id, revision_id, meta)

    # An editor save of r2 after r1, as the draft route makes it, once the import has saved r1.
    editor = threading.Thread(
        target=lambda: saved.append(StrategyDraftService(home).edit(r1, json.loads(r2_bytes))), daemon=True
    )

    def create_draft(home_path, entry, now):
        if entry.revision_id != r2:
            outcome = real_create_draft(home_path, entry, now)
            if entry.revision_id == r1:
                # The editor writes r2's file and is about to write its details when the import's step for r2 begins.
                editor.start()
                assert file_written.wait(10)
            return outcome
        try:
            # The step finds the editor's file, and fails reading the details that are not there yet.
            return real_create_draft(home_path, entry, now)
        finally:
            # The editor's details land before the import reads the disk.
            details_may_land.set()
            editor.join(10)

    monkeypatch.setattr(StrategyDraftService, "_write_meta", write_meta)
    monkeypatch.setattr(strategy_bundle, "_create_draft", create_draft)

    result = strategy_bundle.commit(home, body, plan_sha256=plan)

    assert result["code"] == "bundle_import_incomplete"
    # r2 had a file when the import's step for it began, so the import does not count it as one it saved.
    assert (result["created"], result["already_here"], result["not_created"], result["not_usable"]) == (
        [r1],
        [r2],
        [r3],
        [],
    )
    assert not editor.is_alive()
    assert [(answer["outcome"], answer["revision_id"]) for answer in saved] == [("created", r2)]
    assert (home / "drafts" / STRATEGY_ID / f"{r2}.json").read_bytes() == r2_bytes
    store = StrategyDraftService(home)
    assert sorted(row["revision_id"] for row in store.list_owned_summaries()) == sorted([r1, r2])


def test_a_drafts_folder_that_cannot_be_read_after_a_failed_step_is_never_called_not_on_this_computer(
    home: Path, monkeypatch
) -> None:
    revisions = _chain(_fixture_pack(), _fixture_pack(40), _fixture_pack(30))
    r1, r2, r3 = (revision["revision_id"] for revision in revisions)
    body = _body(_bundle(revisions))
    plan = strategy_bundle.dry_run(home, body)["plan_sha256"]
    real_exists = StrategyDraftService.exists
    failed = {"now": False}

    def edit(self, parent_revision_id, pack, **kwargs):
        failed["now"] = True
        raise OSError("Input/output error")

    def exists(self, revision_id):
        if failed["now"]:
            raise PermissionError("Permission denied: the drafts folder")
        return real_exists(self, revision_id)

    monkeypatch.setattr(StrategyDraftService, "edit", edit)
    monkeypatch.setattr(StrategyDraftService, "exists", exists)

    result = strategy_bundle.commit(home, body, plan_sha256=plan)

    assert result["code"] == "bundle_import_incomplete"
    assert (result["created"], result["not_created"], result["not_usable"]) == ([r1], [], [r2, r3])
    assert "a folder that could not be read" in result["message"]


def test_a_review_waits_for_a_commit_in_progress_and_shows_what_it_saved(home: Path, monkeypatch) -> None:
    revisions = _chain(_fixture_pack(), _fixture_pack(40))
    r1 = revisions[0]["revision_id"]
    body = _body(_bundle(revisions))
    plan = strategy_bundle.dry_run(home, body)["plan_sha256"]
    real_create_draft = strategy_bundle._create_draft
    paused, resume = threading.Event(), threading.Event()

    def create_draft(home_path, entry, now):
        outcome = real_create_draft(home_path, entry, now)
        if entry.revision_id == r1:
            paused.set()
            resume.wait(10)
        return outcome

    monkeypatch.setattr(strategy_bundle, "_create_draft", create_draft)
    committed: list = []
    reviews: list = []
    committer = threading.Thread(
        target=lambda: committed.append(strategy_bundle.commit(home, body, plan_sha256=plan)), daemon=True
    )
    reviewer = threading.Thread(target=lambda: reviews.append(strategy_bundle.dry_run(home, body)), daemon=True)
    committer.start()
    assert paused.wait(10)
    reviewer.start()
    reviewer.join(0.5)
    reviewed_mid_commit = not reviewer.is_alive()
    resume.set()
    committer.join(10)
    reviewer.join(10)

    assert not reviewed_mid_commit, "a review ran while a commit was half done"
    assert committed[0]["code"] == "bundle_imported"
    assert [row["action"] for row in reviews[0]["revisions"]] == ["exists", "exists"]


def test_a_commit_stops_at_the_first_step_that_fails_and_tries_no_later_one(home: Path, monkeypatch) -> None:
    app = _build_app(home)
    auth = _bootstrap_session(app)
    roots = [_revision(_fixture_pack(stop)) for stop in (40, 30, 20)]
    a, b, c = (revision["revision_id"] for revision in roots)
    body = _body(_bundle(roots))
    status, report = _dry_run(app, auth, body)
    assert status == 200, report
    real_create = StrategyDraftService.create
    calls = {"create": 0}

    def create(self, pack, **kwargs):
        calls["create"] += 1
        if calls["create"] == 2:
            raise OSError("No space left on device")
        return real_create(self, pack, **kwargs)

    monkeypatch.setattr(StrategyDraftService, "create", create)

    status, result = _commit(app, auth, body, report["plan_sha256"])

    assert status == 500, result
    assert (result["created"], result["not_created"], result["not_usable"]) == ([a], [b, c], [])
    assert calls["create"] == 2, "a step after the failed one was tried"
    store = StrategyDraftService(home)
    assert [store.exists(revision_id) for revision_id in (a, b, c)] == [True, False, False]


def test_two_commits_of_one_file_at_once_create_each_draft_once_and_the_later_one_is_told_the_plan_changed(
    home: Path, monkeypatch
) -> None:
    revisions = _chain(*(_fixture_pack(stop) for stop in (None, 40, 30, 20, 15, 10)))
    ids = [revision["revision_id"] for revision in revisions]
    body = _body(_bundle(revisions))
    plan = strategy_bundle.dry_run(home, body)["plan_sha256"]
    # Both commits have worked their plan out before either writes, unless one waits for the other.
    both_planned = threading.Barrier(2, timeout=1.0)
    real_create_draft = strategy_bundle._create_draft
    waited: set[int] = set()

    def create_draft(home_path, entry, now):
        if threading.get_ident() not in waited:
            waited.add(threading.get_ident())
            try:
                both_planned.wait()
            except threading.BrokenBarrierError:
                pass
        return real_create_draft(home_path, entry, now)

    monkeypatch.setattr(strategy_bundle, "_create_draft", create_draft)
    answers: list = []

    def commit() -> None:
        try:
            answers.append(strategy_bundle.commit(home, body, plan_sha256=plan))
        except strategy_bundle.BundleRefused as refused:
            answers.append(refused.to_dict())

    workers = [threading.Thread(target=commit, daemon=True) for _ in range(2)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(30)

    assert not any(worker.is_alive() for worker in workers)
    assert sorted(answer["code"] for answer in answers) == ["bundle_imported", "plan_changed"], answers
    imported = next(answer for answer in answers if answer["code"] == "bundle_imported")
    assert (imported["created"], imported["already_here"]) == (ids, [])
    assert sorted(row["revision_id"] for row in StrategyDraftService(home).list_owned_summaries()) == sorted(ids)


# ---------------------------------------------------------------------------
# One import at a time per app, admitted before the shared thread pool
# ---------------------------------------------------------------------------

# A read on main that runs in the default thread pool (``asyncio.to_thread``), as ``positions.close`` does.
UNRELATED_READ_PATH = "/api/v1/paper/position-age?venue=kraken&pair=SUIUSD"
IMPORT_IN_PROGRESS = (
    "Krellbot is already reviewing or importing a strategy file, so it did not read this one. "
    "Nothing was saved. Wait until that is done, then choose this file again."
)


async def _request(app, method: str, path: str, headers, body: bytes = b"") -> tuple[int, dict[str, str], bytes]:
    """One request on the running event loop, from a client that stays connected until it is answered."""

    path_only, _, query = path.partition("?")
    unread = [body]
    answered = asyncio.Event()
    captured: dict = {"status": None, "headers": {}, "body": b""}

    async def receive() -> dict:
        if unread:
            return {"type": "http.request", "body": unread.pop(), "more_body": False}
        await answered.wait()
        return {"type": "http.disconnect"}

    async def send(message: dict) -> None:
        if message["type"] == "http.response.start":
            captured["status"] = message["status"]
            captured["headers"] = {
                name.decode("latin-1").lower(): value.decode("latin-1") for name, value in message.get("headers", [])
            }
        elif message["type"] == "http.response.body":
            captured["body"] += message.get("body", b"")
            if not message.get("more_body", False):
                answered.set()

    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path_only,
        "raw_path": path_only.encode("ascii"),
        "query_string": query.encode("ascii"),
        "server": ("127.0.0.1", TEST_PORT),
        "client": ("127.0.0.1", 12345),
        "headers": [(name.lower().encode("latin-1"), value.encode("latin-1")) for name, value in headers],
        "root_path": "",
    }
    await app(scope, receive, send)
    return captured["status"], captured["headers"], captured["body"]


class _HeldImport:
    """Holds the first review or commit inside the engine's lock until ``release`` is set.

    ``began`` names each review or commit the engine began, each in a worker
    thread of the default pool; one that waits for the engine's lock has begun.
    """

    def __init__(self, monkeypatch) -> None:
        self.release = threading.Event()
        self.began: list[str] = []
        self._first = threading.Lock()
        self._signal = lambda: None
        real_plan, real_dry_run, real_commit = strategy_bundle._plan, strategy_bundle.dry_run, strategy_bundle.commit

        def plan(home_path, body, now):
            if self._first.acquire(blocking=False):
                self._signal()
                if not self.release.wait(60):
                    raise RuntimeError("the held import was never released")
            return real_plan(home_path, body, now)

        def dry_run(*args, **kwargs):
            self.began.append("review")
            return real_dry_run(*args, **kwargs)

        def commit(*args, **kwargs):
            self.began.append("commit")
            return real_commit(*args, **kwargs)

        monkeypatch.setattr(strategy_bundle, "_plan", plan)
        monkeypatch.setattr(strategy_bundle, "dry_run", dry_run)
        monkeypatch.setattr(strategy_bundle, "commit", commit)

    def inside(self) -> asyncio.Event:
        """An event of the running loop, set once the held import is inside the engine's lock."""

        loop = asyncio.get_running_loop()
        event = asyncio.Event()
        self._signal = lambda: loop.call_soon_threadsafe(event.set)
        return event


def _busy(answer: tuple[int, dict[str, str], bytes] | None) -> bool:
    """Whether ``answer`` is the import-in-progress refusal, with its fixed words and no caching."""

    if answer is None:
        return False
    status, headers, raw = answer
    body = {"schema_version": "1", "ok": False, "code": "import_in_progress", "message": IMPORT_IN_PROGRESS}
    return status == 409 and json.loads(raw) == body and headers.get("cache-control") == "no-store"


def test_imports_sent_while_one_runs_wait_in_no_worker_so_an_unrelated_request_still_answers(
    home: Path, monkeypatch
) -> None:
    app = _build_app(home)
    auth = _bootstrap_session(app)
    body = _body(_bundle(_chain(_fixture_pack(), _fixture_pack(40))))
    held = _HeldImport(monkeypatch)
    seen: dict = {}

    async def scenario() -> None:
        loop = asyncio.get_running_loop()
        inside = held.inside()
        first = asyncio.ensure_future(_request(app, "POST", DRY_RUN_PATH, _headers(*auth, body=body), body))
        more: list = []
        unrelated = None
        try:
            await asyncio.wait_for(inside.wait(), 30)
            # The held review's job made this loop's default pool; its size depends on the machine, so read it.
            seen["workers"] = workers = loop._default_executor._max_workers
            paths = [COMMIT_PATH if index % 2 else DRY_RUN_PATH for index in range(workers + 1)]
            more = [
                asyncio.ensure_future(
                    _request(app, "POST", path, _headers(*auth, body=body, extra=[(PLAN_HEADER, "0" * 64)]), body)
                )
                for path in paths
            ]
            answered, _waiting = await asyncio.wait(more, timeout=10)
            seen["more"] = [task.result() if task in answered else None for task in more]
            unrelated = asyncio.ensure_future(_request(app, "GET", UNRELATED_READ_PATH, _headers(*auth)))
            answered, _waiting = await asyncio.wait([unrelated], timeout=10)
            seen["unrelated"] = unrelated.result() if answered else None
            seen["held_when_it_answered"] = not first.done()
            seen["began"] = list(held.began)
        finally:
            held.release.set()
        seen["first"] = await asyncio.wait_for(first, 30)
        await asyncio.wait_for(asyncio.gather(*more, *([unrelated] if unrelated is not None else [])), 60)
        seen["next"] = await asyncio.wait_for(_request(app, "POST", DRY_RUN_PATH, _headers(*auth, body=body), body), 30)

    asyncio.run(scenario())

    assert seen["unrelated"] is not None, "an unrelated read waited behind imports that only waited for another import"
    status, _headers_out, raw = seen["unrelated"]
    assert (status, json.loads(raw)["state"]) == (200, "not_armed"), raw
    assert seen["held_when_it_answered"], "the held import had finished before the unrelated read answered"
    assert len(seen["more"]) == seen["workers"] + 1
    assert all(_busy(answer) for answer in seen["more"]), seen["more"]
    assert seen["began"] == ["review"], "an import that had to wait for another reached the engine in a worker"
    status, _headers_out, raw = seen["first"]
    assert (status, json.loads(raw)["code"]) == (200, "bundle_dry_run"), raw
    status, _headers_out, raw = seen["next"]
    assert (status, json.loads(raw)["code"]) == (200, "bundle_dry_run"), raw


def test_an_import_sent_while_a_commit_runs_is_refused_at_once_saves_nothing_and_the_stale_plan_still_refuses(
    home: Path, monkeypatch
) -> None:
    app = _build_app(home)
    auth = _bootstrap_session(app)
    csrf, session = auth
    revisions = _chain(_fixture_pack(), _fixture_pack(40))
    ids = [revision["revision_id"] for revision in revisions]
    body = _body(_bundle(revisions))
    status, report = _dry_run(app, auth, body)
    assert status == 200, report
    plan = report["plan_sha256"]
    commit_headers = _headers(csrf, session, body=body, extra=[(PLAN_HEADER, plan)])
    held = _HeldImport(monkeypatch)
    seen: dict = {}

    async def scenario() -> None:
        inside = held.inside()
        first = asyncio.ensure_future(_request(app, "POST", COMMIT_PATH, commit_headers, body))
        try:
            await asyncio.wait_for(inside.wait(), 30)
            seen["review"] = await asyncio.wait_for(
                _request(app, "POST", DRY_RUN_PATH, _headers(csrf, session, body=body), body), 30
            )
            seen["commit"] = await asyncio.wait_for(_request(app, "POST", COMMIT_PATH, commit_headers, body), 30)
            # The gates and the size bound answer before the admission: a request they refuse never reaches it.
            no_csrf = _refused_headers("no_csrf", csrf, session) + [
                ("Content-Type", "application/json"),
                ("Content-Length", str(len(body))),
                (PLAN_HEADER, plan),
            ]
            seen["no_csrf"] = await asyncio.wait_for(_request(app, "POST", COMMIT_PATH, no_csrf, body), 30)
            too_large = _headers(csrf, session) + [
                ("Content-Type", "application/json"),
                ("Content-Length", str(strategy_bundle.MAX_BUNDLE_BYTES + 1)),
            ]
            seen["too_large"] = await asyncio.wait_for(_request(app, "POST", DRY_RUN_PATH, too_large), 30)
            seen["drafts_while_held"] = (home / "drafts").exists()
            seen["began"] = list(held.began)
        finally:
            held.release.set()
        seen["first"] = await asyncio.wait_for(first, 30)

    asyncio.run(scenario())

    assert _busy(seen["review"]), seen["review"]
    assert _busy(seen["commit"]), seen["commit"]
    status, _headers_out, raw = seen["no_csrf"]
    assert (status, json.loads(raw)) == (403, {"detail": "csrf required"})
    status, _headers_out, raw = seen["too_large"]
    assert (status, json.loads(raw)["code"]) == (413, "bundle_too_large")
    assert not seen["drafts_while_held"]
    assert seen["began"] == ["commit"]
    status, _headers_out, raw = seen["first"]
    result = json.loads(raw)
    assert (status, result["code"], result["created"]) == (200, "bundle_imported", ids), raw
    # The commit that ran saved the drafts, so the plan reviewed before it no longer holds.
    status, answer = _commit(app, auth, body, plan)
    assert (status, answer["code"]) == (409, "plan_changed"), answer
    status, report = _dry_run(app, auth, body)
    assert [row["action"] for row in report["revisions"]] == ["exists", "exists"]
    assert sorted(row["revision_id"] for row in StrategyDraftService(home).list_owned_summaries()) == sorted(ids)


@pytest.mark.parametrize("path", [DRY_RUN_PATH, COMMIT_PATH])
def test_an_import_that_fails_or_is_refused_gives_its_place_back(home: Path, monkeypatch, path: str) -> None:
    app = _build_app(home)
    auth = _bootstrap_session(app)
    body = _body(_bundle(_chain(_fixture_pack())))
    status, report = _dry_run(app, auth, body)
    assert status == 200, report
    plan = [(PLAN_HEADER, report["plan_sha256"])]
    real_plan = strategy_bundle._plan
    failures = {"left": 1}

    def plan_fails_once(home_path, raw, now):
        if failures["left"]:
            failures["left"] -= 1
            raise OSError("Input/output error")
        return real_plan(home_path, raw, now)

    monkeypatch.setattr(strategy_bundle, "_plan", plan_fails_once)

    status, _headers_out, raw = _call(app, "POST", path, _headers(*auth, body=body, extra=plan), body)
    assert (status, json.loads(raw)["code"]) == (500, "bundle_unavailable"), raw
    status, _headers_out, raw = _call(app, "POST", path, _headers(*auth, body=b"[]", extra=plan), b"[]")
    assert (status, json.loads(raw)["code"]) == (400, "invalid_bundle"), raw
    status, _headers_out, raw = _call(app, "POST", path, _headers(*auth, body=body, extra=plan), body)
    assert status == 200, raw
    assert json.loads(raw)["code"] == ("bundle_dry_run" if path == DRY_RUN_PATH else "bundle_imported")


def test_a_review_whose_request_is_cancelled_keeps_its_place_until_its_job_is_done(home: Path, monkeypatch) -> None:
    app = _build_app(home)
    auth = _bootstrap_session(app)
    body = _body(_bundle(_chain(_fixture_pack())))
    review_headers = _headers(*auth, body=body)
    held = _HeldImport(monkeypatch)
    seen: dict = {}

    async def scenario() -> None:
        loop = asyncio.get_running_loop()
        inside = held.inside()
        first = asyncio.ensure_future(_request(app, "POST", DRY_RUN_PATH, review_headers, body))
        try:
            await asyncio.wait_for(inside.wait(), 30)
            first.cancel()
            seen["first"] = (await asyncio.gather(first, return_exceptions=True))[0]
            # Its job still runs in the pool and holds the engine's lock: no second job is let in behind it.
            seen["while_its_job_runs"] = await asyncio.wait_for(
                _request(app, "POST", DRY_RUN_PATH, review_headers, body), 10
            )
            seen["began"] = list(held.began)
        finally:
            held.release.set()
        # Once that job is done, its place is free again.
        deadline = loop.time() + 30
        while True:
            answer = await asyncio.wait_for(_request(app, "POST", DRY_RUN_PATH, review_headers, body), 30)
            if not _busy(answer) or loop.time() > deadline:
                break
            await asyncio.sleep(0.01)
        seen["after"] = answer

    asyncio.run(scenario())

    assert isinstance(seen["first"], asyncio.CancelledError), seen["first"]
    assert _busy(seen["while_its_job_runs"]), seen["while_its_job_runs"]
    assert seen["began"] == ["review"]
    status, _headers_out, raw = seen["after"]
    assert (status, json.loads(raw)["code"]) == (200, "bundle_dry_run"), raw


# ---------------------------------------------------------------------------
# Export refusals
# ---------------------------------------------------------------------------


def test_export_refuses_an_unknown_a_malformed_or_a_non_spot_strategy(home: Path) -> None:
    StrategyDraftService(home).create(_legacy_pack_dict())
    app = _build_app(home)
    auth = _bootstrap_session(app)

    status, _headers_out, raw = _export(app, auth, "no-such-strategy")
    assert status == 404, raw
    assert json.loads(raw)["code"] == "strategy_not_found"
    for malformed in ("Bad_Id", "..", "-lead", "x" * 33):
        status, _headers_out, raw = _export(app, auth, malformed)
        assert status == 400, (malformed, raw)
        assert json.loads(raw)["code"] == "invalid_strategy_id"
    status, _headers_out, raw = _export(app, auth, "old-style")
    assert status == 409, raw
    assert json.loads(raw)["code"] == "not_a_spot_strategy"


def test_export_of_saved_revisions_whose_parents_loop_is_refused_and_finishes(home: Path) -> None:
    store = StrategyDraftService(home)
    first = store.create(_fixture_pack())["revision_id"]
    second = store.edit(first, _fixture_pack(40))["revision_id"]
    # A hand-edited meta file makes the two revisions each other's parent.
    meta = home / "drafts" / STRATEGY_ID / f"{first}.meta.json"
    record = json.loads(meta.read_text(encoding="utf-8"))
    record["parent_revision_id"] = second
    meta.write_text(json.dumps(record), encoding="utf-8")
    outcome: list = []

    def export() -> None:
        try:
            outcome.append(strategy_bundle.export_bundle(home, STRATEGY_ID, jobs=None))
        except strategy_bundle.BundleRefused as refused:
            outcome.append(refused.code)

    worker = threading.Thread(target=export, daemon=True)
    worker.start()
    worker.join(30)

    assert not worker.is_alive(), "the export never finished"
    assert outcome == ["lineage_loops"]


# ---------------------------------------------------------------------------
# Gates: the read gate for export, the state-change gate for dry run and commit
# ---------------------------------------------------------------------------


def _refused_headers(case: str, csrf: str, session: str) -> list[tuple[str, str]]:
    host = ("Host", f"127.0.0.1:{TEST_PORT}")
    origin = ("Origin", f"http://127.0.0.1:{TEST_PORT}")
    cookie = ("Cookie", f"krellbot_session={session}")
    token = ("X-Krellbot-CSRF", csrf)
    return {
        "no_session": [host, origin, token],
        "invented_session": [host, origin, ("Cookie", "krellbot_session=invented"), token],
        "wrong_origin": [host, ("Origin", "http://evil.example"), cookie, token],
        "wrong_host": [("Host", "evil.example"), origin, cookie, token],
        "no_csrf": [host, origin, cookie],
        "wrong_csrf": [host, origin, cookie, ("X-Krellbot-CSRF", "not-the-token")],
    }[case]


EXPECTED_DETAIL = {
    "no_session": "session required",
    "wrong_origin": "origin not loopback",
    "wrong_host": "loopback only",
    "no_csrf": "csrf required",
    "wrong_csrf": "csrf required",
}


@pytest.mark.parametrize("case", ["no_session", "invented_session", "wrong_origin", "wrong_host"])
def test_export_is_refused_without_a_session_or_from_another_origin_or_host(home: Path, case: str) -> None:
    StrategyDraftService(home).create(_fixture_pack())
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    assert _export(app, (csrf, session))[0] == 200

    status, _headers_out, raw = _call(
        app, "GET", EXPORT_PATH.format(STRATEGY_ID), _refused_headers(case, csrf, session)
    )

    assert status == 403, raw
    assert STRATEGY_ID not in raw.decode("utf-8")
    assert json.loads(raw)["detail"] == EXPECTED_DETAIL.get(case, "session required")


@pytest.mark.parametrize("path", [DRY_RUN_PATH, COMMIT_PATH])
@pytest.mark.parametrize(
    "case", ["no_session", "invented_session", "wrong_origin", "wrong_host", "no_csrf", "wrong_csrf"]
)
def test_dry_run_and_commit_are_refused_without_the_full_state_change_gate(home: Path, path: str, case: str) -> None:
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    body = _body(_bundle(_chain(_fixture_pack(), _fixture_pack(40))))
    status, report = _dry_run(app, (csrf, session), body)
    assert status == 200, report
    before = _snapshot(home)
    headers = _refused_headers(case, csrf, session) + [
        ("Content-Type", "application/json"),
        ("Content-Length", str(len(body))),
        (PLAN_HEADER, report["plan_sha256"]),
    ]

    status, _headers_out, raw = _call(app, "POST", path, headers, body)

    assert status == 403, raw
    assert json.loads(raw)["detail"] == EXPECTED_DETAIL.get(case, "csrf required")
    assert _snapshot(home) == before
    assert not (home / "drafts").exists()


@pytest.mark.parametrize("path", [DRY_RUN_PATH, COMMIT_PATH])
@pytest.mark.parametrize("case", ["no_session", "no_csrf"])
def test_the_gate_refuses_an_upload_before_any_of_its_body_is_read(home: Path, path: str, case: str) -> None:
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    headers = _refused_headers(case, csrf, session) + [("Content-Type", "application/json"), (PLAN_HEADER, "0" * 64)]

    status, raw, read = _streamed_post(app, path, headers, [ONE_MIB] * 17)

    assert status == 403, raw
    assert json.loads(raw)["detail"] == EXPECTED_DETAIL[case]
    assert read == 0, "the body was read before the gate refused the request"
