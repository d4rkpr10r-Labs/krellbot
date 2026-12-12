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

import hashlib
import json
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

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
    assert "secret" not in json.dumps(result)
    store = StrategyDraftService(home)
    assert store.exists(r1)
    assert store.exists(r2)
    assert not store.exists(r3)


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
