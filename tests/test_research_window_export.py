"""A saved backtest exports its exact scored window beside its unchanged canonical receipt (ADR 0718).

``GET /api/v1/jobs/{id}/result/window/download`` answers the stored receipt
with ``export_schema``, ``from_ms`` and ``to_ms`` added: the opens of the first
and last bars the run scored. The canonical download, the stored result, the
job file and the receipt digest the run record binds stay byte for byte as
they were. The two times come only from the job's own records, and only when
they agree; a confirmation run, a run whose bars a holdout covers and a
record that does not check out are refused, and nothing is written.

Every candle is synthetic local data, never market data, and every number is
a backtest fixture, never market performance.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
import threading
from dataclasses import replace
from pathlib import Path

import pytest

from krellbot.api.jobs import canonical_receipt_bytes, compute_run_id, receipt_canonical_sha256
from krellbot.application import research_window
from krellbot.research.holdout_locks import (
    CODE_HOLDOUT_LOCKS_UNREADABLE,
    HOLDOUT_LOCKS_UNREADABLE_MESSAGE,
    holdout_locks_path,
    record_holdout_lock,
)
from tests.test_ns06_api import TEST_PORT, _post_json, asgi_call
from tests.test_ns06_jobs import _auth_headers, _bootstrap_session, _build_app
from tests.test_research_coverage_manifest import _run
from tests.test_research_locked_holdout_reveal import (
    DEV_FROM_MS,
    DEV_TO_MS,
    KEY,
    _lock_then_reveal,
    _payload,
    _setup,
)
from tests.test_research_trace_fills import _get, _read_headers, _wait_terminal

FIXTURES = Path(__file__).resolve().parent / "fixtures"
SCHEMA = "krellbot.research-window.v1"
HEX64 = re.compile(r"[0-9a-f]{64}")
# Part of one UTC day: the second through the fifth hourly bar of the fixture.
PART_DAY = (3_600_000, 14_400_000)


def _submit(app, auth: tuple[str, str], *, start: int | None, end: int | None, dataset: str | None = None) -> str:
    payload = {
        "kind": "research.backtest",
        "correlation_id": "window-export",
        "pack_path": str(FIXTURES / "packs" / "sma_cross.json"),
        "dataset_csv": dataset or str(FIXTURES / "candles" / "kraken_SUIUSD_1h_sample.csv"),
        "venue": "kraken",
        "pair": "SUIUSD",
        "fee_bps": 12,
        "slippage_bps": 5,
        "from_ms": start,
        "to_ms": end,
    }
    payload = {key: value for key, value in payload.items() if value is not None}
    status, _hdrs, raw, _cookies = _post_json(app, "/api/v1/research/jobs", payload, headers=_auth_headers(*auth))
    assert status == 200, raw
    return json.loads(raw)["id"]


def _backtest(home: Path, *, start: int | None = PART_DAY[0], end: int | None = PART_DAY[1]):
    """A succeeded research.backtest of the fixture pack and candles: ``(app, read headers, job id)``."""
    app = _build_app(home)
    auth = _bootstrap_session(app)
    job_id = _submit(app, auth, start=start, end=end)
    assert _wait_terminal(app, *auth, job_id)["state"] == "succeeded"
    return app, _read_headers(auth[1]), job_id


def _download(app, path: str, headers: list[tuple[str, str]]) -> tuple[int, dict[str, str], bytes]:
    status, hdrs, raw, _cookies = asgi_call(app, method="GET", path=path, headers=headers)
    return status, {name.lower(): value for name, value in hdrs}, raw


def _window(app, job_id: str, headers: list[tuple[str, str]], query: str = ""):
    return _download(app, f"/api/v1/jobs/{job_id}/result/window/download{query}", headers)


def _canonical(app, job_id: str, headers: list[tuple[str, str]]):
    return _download(app, f"/api/v1/jobs/{job_id}/result/download", headers)


def _job_file(home: Path, job_id: str) -> Path:
    return home / "research-jobs" / f"{job_id}.json"


def _refusal(status: int, hdrs: dict[str, str], raw: bytes) -> tuple[int, dict]:
    assert hdrs["cache-control"] == "no-store"
    assert "content-disposition" not in hdrs
    return status, json.loads(raw)


def _expected(receipt: dict, first: int, last: int) -> bytes:
    return canonical_receipt_bytes({**receipt, "export_schema": SCHEMA, "from_ms": first, "to_ms": last})


def _reopen(home: Path):
    """The same home after a restart: a new app restores its jobs from disk."""
    app = _build_app(home)
    return app, _read_headers(_bootstrap_session(app)[1])


# ---------------------------------------------------------------------------
# The window export and the canonical receipt beside it
# ---------------------------------------------------------------------------


def test_a_part_day_backtest_exports_its_exact_scored_window_and_keeps_the_canonical_receipt(home: Path) -> None:
    app, headers, job_id = _backtest(home)
    before = _job_file(home, job_id).read_bytes()
    inline = _get(app, f"/api/v1/jobs/{job_id}/result", headers)[2]
    receipt = inline["legacy_receipt"]
    run = json.loads(before)["run"]

    status, hdrs, body = _window(app, job_id, headers)

    assert status == 200, body
    assert hdrs["content-type"] == "application/json"
    assert hdrs["content-disposition"] == 'attachment; filename="research-window.json"'
    assert hdrs["cache-control"] == "no-store"
    assert body == _expected(receipt, *PART_DAY)
    # Without the three keys it adds, the export is the canonical receipt, byte for byte,
    # and those bytes still have the digest the run record binds.
    document = json.loads(body)
    assert [document.pop(key) for key in ("export_schema", "from_ms", "to_ms")] == [SCHEMA, *PART_DAY]
    canonical = canonical_receipt_bytes(document)
    assert hashlib.sha256(canonical).hexdigest() == run["receipt_canonical_sha256"]
    assert _canonical(app, job_id, headers)[2] == canonical
    # The receipt itself still names whole UTC days and no time.
    assert receipt["from"] == receipt["to"] == "1970-01-01"
    assert not set(receipt) & {"export_schema", "from_ms", "to_ms"}
    # Exporting changed nothing stored, and a restart answers the same bytes.
    assert _get(app, f"/api/v1/jobs/{job_id}/result", headers)[2] == inline
    assert _get(app, f"/api/v1/jobs/{job_id}/run", headers)[2]["run"] == run
    assert _job_file(home, job_id).read_bytes() == before
    app, headers = _reopen(home)
    assert _window(app, job_id, headers)[2] == body
    assert _canonical(app, job_id, headers)[2] == canonical


def test_an_exported_window_carries_what_it_takes_to_reproduce_a_part_day_run(home: Path) -> None:
    app, headers, job_id = _backtest(home)
    on_screen = _get(app, f"/api/v1/jobs/{job_id}/result", headers)[2]
    exported = json.loads(_window(app, job_id, headers)[2])

    assert exported == {
        **on_screen["legacy_receipt"],
        "export_schema": SCHEMA,
        "from_ms": 3_600_000,
        "to_ms": 14_400_000,
    }
    assert HEX64.fullmatch(exported["pack_sha256"]) and HEX64.fullmatch(exported["data_manifest_sha256"])
    assert (on_screen["trace"][0]["bar_ts"], on_screen["trace"][-1]["bar_ts"]) == PART_DAY
    assert (exported["from_ms"], exported["to_ms"]) == PART_DAY
    assert exported["fee_bps"] == 12
    assert isinstance(exported["slippage_bps"], int) and isinstance(exported["slippage_mult"], float)
    # The canonical download states only the day: its start reads as midnight, not the first bar.
    canonical = json.loads(_canonical(app, job_id, headers)[2])
    assert "from_ms" not in canonical and canonical["from"] == "1970-01-01"


def test_the_exported_window_is_the_bars_the_run_scored_not_the_range_it_asked_for(home: Path) -> None:
    # The request asks for the whole first day; the fixture's bars run from 00:00 to 07:00.
    app, headers, job_id = _backtest(home, start=0, end=86_400_000)
    trace = _get(app, f"/api/v1/jobs/{job_id}/result", headers)[2]["trace"]

    exported = json.loads(_window(app, job_id, headers)[2])

    assert (exported["from_ms"], exported["to_ms"]) == (0, 25_200_000) == (trace[0]["bar_ts"], trace[-1]["bar_ts"])


def test_a_run_that_sent_no_window_exports_the_bars_it_scored(home: Path) -> None:
    app, headers, job_id = _backtest(home, start=None, end=None)

    exported = json.loads(_window(app, job_id, headers)[2])

    assert (exported["from_ms"], exported["to_ms"]) == (0, 25_200_000)


# ---------------------------------------------------------------------------
# The route's gate and refusals
# ---------------------------------------------------------------------------


def test_the_window_download_needs_a_session_a_loopback_origin_and_a_loopback_host(home: Path) -> None:
    app, headers, job_id = _backtest(home)
    host, cookie = headers

    assert _window(app, job_id, [host])[0::2] == (403, b'{"detail":"session required"}')
    assert _window(app, job_id, [host, ("Cookie", "krellbot_session=invented")])[0::2] == (
        403,
        b'{"detail":"session required"}',
    )
    foreign = [host, cookie, ("Origin", "https://evil.example")]
    assert _window(app, job_id, foreign)[0::2] == (403, b'{"detail":"origin not loopback"}')
    assert _window(app, job_id, [("Host", "evil.example"), cookie])[0::2] == (403, b'{"detail":"loopback only"}')
    assert _window(app, job_id, [("Host", f"127.0.0.1:{TEST_PORT + 1}"), cookie])[0] == 403
    # A loopback Origin and no Origin both pass the gate.
    assert _window(app, job_id, [*headers, ("Origin", f"http://127.0.0.1:{TEST_PORT}")])[0] == 200
    assert _window(app, job_id, headers)[0] == 200
    # Read-only, like the canonical download: a read-only Tailscale session may read it and nothing more.
    methods = {route.path: route.methods for route in app.routes if hasattr(route, "methods")}
    assert methods["/api/v1/jobs/{job_id}/result/window/download"] == {"GET"}
    assert methods["/api/v1/jobs/{job_id}/result/download"] == {"GET"}


def test_the_window_download_takes_no_query_parameters(home: Path) -> None:
    app, headers, job_id = _backtest(home)

    for query in ("?from_ms=0", "?to_ms=86400000", "?format=canonical", "?x"):
        assert _refusal(*_window(app, job_id, headers, query)) == (
            400,
            {"code": "invalid_request", "message": research_window.QUERY_REFUSED_MESSAGE},
        )


def test_the_window_download_refuses_an_unknown_job_and_one_without_a_result(home: Path) -> None:
    app = _build_app(home)
    auth = _bootstrap_session(app)
    headers = _read_headers(auth[1])
    failed = _submit(app, auth, start=None, end=None, dataset=str(home / "missing.csv"))
    assert _wait_terminal(app, *auth, failed)["state"] == "failed"

    assert _refusal(*_window(app, "no-such-job", headers)) == (404, {"code": "not_found", "message": "job not found"})
    assert _refusal(*_window(app, failed, headers)) == (
        404,
        {"code": "result_unavailable", "message": research_window.NO_RESULT_MESSAGE},
    )


def test_a_record_that_does_not_check_out_refuses_the_window_but_still_downloads_the_receipt(home: Path) -> None:
    app, headers, job_id = _backtest(home)
    canonical = _canonical(app, job_id, headers)[2]
    path = _job_file(home, job_id)
    stored = json.loads(path.read_bytes())
    stored["result"]["trace"][0]["bar_ts"] = 0
    path.write_text(json.dumps(stored), encoding="utf-8")
    app, headers = _reopen(home)

    assert _refusal(*_window(app, job_id, headers)) == (
        409,
        {"code": "export_window_unavailable", "message": research_window.WINDOW_UNAVAILABLE_MESSAGE},
    )
    assert _canonical(app, job_id, headers)[0::2] == (200, canonical)


# ---------------------------------------------------------------------------
# Holdouts: a window export never reveals or reopens one
# ---------------------------------------------------------------------------


def test_a_confirmation_run_never_exports_its_window_and_nothing_is_written(home: Path) -> None:
    _pack, _csv, app, _csrf, session, locking, confirming = _lock_then_reveal(home)
    headers = _read_headers(session)
    store = holdout_locks_path(home).read_bytes()
    files = {job: _job_file(home, job).read_bytes() for job in (locking, confirming)}

    assert _refusal(*_window(app, confirming, headers)) == (
        409,
        {"code": "export_window_holdout", "message": research_window.WINDOW_HOLDOUT_MESSAGE},
    )
    # The development run that locked the holdout scored only bars before it.
    status, _hdrs, body = _window(app, locking, headers)
    assert status == 200 and (json.loads(body)["from_ms"], json.loads(body)["to_ms"]) == (DEV_FROM_MS, DEV_TO_MS)
    assert _canonical(app, confirming, headers)[0] == 200
    assert holdout_locks_path(home).read_bytes() == store
    assert {job: _job_file(home, job).read_bytes() for job in files} == files


def test_a_holdout_lock_recorded_after_a_run_refuses_that_runs_window(home: Path) -> None:
    pack_path, csv_path, app, csrf, session = _setup(home)
    headers = _read_headers(session)
    job_id = _run(app, csrf, session, _payload(pack_path, csv_path))
    assert _window(app, job_id, headers)[0] == 200

    def lock(key, low: int, high: int) -> None:
        record_holdout_lock(
            home,
            key,
            holdout_from_ms=low,
            holdout_to_ms=high,
            locked_at="2026-12-01T00:00:00Z",
            job_id="j",
            run_id=None,
        )

    # Another strategy's lock on these bars, and this strategy's lock on bars after them, change nothing.
    lock(replace(KEY, strategy_id="another-strategy"), DEV_FROM_MS, DEV_TO_MS)
    lock(KEY, DEV_TO_MS + 3_600_000, DEV_TO_MS + 7_200_000)
    assert _window(app, job_id, headers)[0] == 200

    # A lock on the run's last bar refuses it, keyed by another timeframe than the one the run scored.
    lock(replace(KEY, tf="4h"), DEV_TO_MS, DEV_TO_MS)

    assert _refusal(*_window(app, job_id, headers)) == (
        409,
        {"code": "export_window_holdout", "message": research_window.WINDOW_HOLDOUT_MESSAGE},
    )
    assert _canonical(app, job_id, headers)[0] == 200


def test_an_unreadable_holdout_lock_store_refuses_the_window(home: Path) -> None:
    app, headers, job_id = _backtest(home)
    canonical = _canonical(app, job_id, headers)[2]
    store = holdout_locks_path(home)
    store.parent.mkdir(parents=True, exist_ok=True)
    store.write_bytes(b"{not json")

    assert _refusal(*_window(app, job_id, headers)) == (
        409,
        {"code": CODE_HOLDOUT_LOCKS_UNREADABLE, "message": HOLDOUT_LOCKS_UNREADABLE_MESSAGE},
    )
    assert _canonical(app, job_id, headers)[0::2] == (200, canonical)
    assert store.read_bytes() == b"{not json"


def test_the_window_check_runs_in_a_worker_thread(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    app, headers, job_id = _backtest(home)
    loop_thread = threading.get_ident()
    seen: list[int] = []
    check = research_window.exact_window

    def recorded(*args):
        seen.append(threading.get_ident())
        return check(*args)

    monkeypatch.setattr(research_window, "exact_window", recorded)

    assert _window(app, job_id, headers)[0] == 200
    assert len(seen) == 1 and seen[0] != loop_thread


# ---------------------------------------------------------------------------
# The check itself, over one run's stored records
# ---------------------------------------------------------------------------


def _records(home: Path) -> tuple[dict, dict, dict]:
    """A succeeded part-day run's stored result, run record and coverage record, as its job file holds them."""
    _app, _headers, job_id = _backtest(home)
    stored = json.loads(_job_file(home, job_id).read_bytes())
    return stored["result"], stored["run"], stored["coverage"]


def _reseal(result: dict, run: dict) -> None:
    """Make the record bind an edited receipt or edited inputs again, as an editor who knows the scheme would."""
    run["receipt_canonical_sha256"] = receipt_canonical_sha256(result["legacy_receipt"])
    run["run_id"] = compute_run_id(**run["inputs"])


_DROP = object()


def _edit(*changes: tuple[tuple, object], reseal: bool = False):
    """Set (or drop, with ``_DROP``) each ``(path, value)`` in the stored records, then optionally reseal them."""

    def edit(result: dict, run: dict, coverage: dict) -> None:
        for path, value in changes:
            target = {"result": result, "run": run, "coverage": coverage}
            for step in path[:-1]:
                target = target[step]
            if value is _DROP:
                del target[path[-1]]
            else:
                target[path[-1]] = value
        if reseal:
            _reseal(result, run)

    return edit


FIRST_BAR = ("result", "trace", 0, "bar_ts")
LAST_BAR = ("result", "trace", -1, "bar_ts")
RECEIPT = ("result", "legacy_receipt")
INPUTS = ("run", "inputs")

DISAGREEMENTS = {
    "the first bar moved": _edit((FIRST_BAR, 0)),
    "the last bar moved": _edit((LAST_BAR, 18_000_000)),
    "a bar time that is not an integer": _edit((FIRST_BAR, 3_600_000.0)),
    "no bars": _edit((("result", "trace"), [])),
    "no trace": _edit((("result", "trace"), _DROP)),
    "no receipt": _edit((RECEIPT, _DROP)),
    "coverage of another first bar": _edit((("coverage", "first_bar_ms"), 0)),
    "coverage of another last bar": _edit((("coverage", "last_bar_ms"), 18_000_000)),
    "coverage of more bars": _edit((("coverage", "bar_count"), 5)),
    "coverage of another market": _edit((("coverage", "pair"), "ETHUSD")),
    "coverage of other data": _edit((("coverage", "data_manifest_sha256"), "0" * 64)),
    "coverage with no first bar": _edit((("coverage", "first_bar_ms"), _DROP)),
    "coverage with a bar time that is not an integer": _edit((("coverage", "first_bar_ms"), 3_600_000.0)),
    "a run id that does not recompute": _edit(((*INPUTS, "fee_bps"), 13)),
    "a receipt that is not the digested one": _edit(((*RECEIPT, "fee_bps"), 13)),
    "a receipt stating other inputs than the record": _edit(((*RECEIPT, "fee_bps"), 13), reseal=True),
    "a receipt that already has a time": _edit(((*RECEIPT, "from_ms"), 0), reseal=True),
    "a receipt that already has a schema": _edit(((*RECEIPT, "export_schema"), SCHEMA), reseal=True),
    "receipt dates that are not the bars' dates": _edit(((*RECEIPT, "to"), "1970-01-02"), reseal=True),
    "bars before the requested start": _edit(((*INPUTS, "from_ms"), 7_200_000), reseal=True),
    "bars after the requested end": _edit(((*INPUTS, "to_ms"), 10_800_000), reseal=True),
    "half a holdout": _edit(((*INPUTS, "holdout_from_ms"), 0), reseal=True),
    "no strategy": _edit((("run", "request", "strategy_id"), None)),
    "no request echo": _edit((("run", "request"), _DROP)),
    # Every record agrees on these bars, but no receipt date can name them as a receipt writes dates.
    "a first bar before 1970": _edit(
        (FIRST_BAR, -3_600_000),
        (("coverage", "first_bar_ms"), -3_600_000),
        ((*RECEIPT, "from"), "1969-12-31"),
        ((*INPUTS, "from_ms"), None),
        reseal=True,
    ),
    "a last bar after 9999": _edit(
        (LAST_BAR, 253_402_300_800_000),
        (("coverage", "last_bar_ms"), 253_402_300_800_000),
        ((*INPUTS, "to_ms"), None),
        reseal=True,
    ),
}


@pytest.mark.parametrize("change", DISAGREEMENTS.values(), ids=DISAGREEMENTS.keys())
def test_each_disagreement_between_the_stored_records_refuses_the_window(home: Path, change) -> None:
    result, run, coverage = _records(home)
    assert research_window.exact_window(home, result, run, coverage)[1] is None
    change(result, run, coverage)

    assert research_window.exact_window(home, result, run, coverage) == (None, "export_window_unavailable")


def test_records_that_are_not_objects_refuse_the_window(home: Path) -> None:
    result, run, coverage = _records(home)
    for records in ((None, run, coverage), (result, None, coverage), (result, run, None), ([], run, coverage)):
        assert research_window.exact_window(home, *records) == (None, "export_window_unavailable")


def _declared_holdout(result: dict, run: dict, coverage: dict) -> None:
    """A development run whose declared holdout shares its last bar, sealed as a record would be."""
    run["inputs"]["holdout_from_ms"], run["inputs"]["holdout_to_ms"] = PART_DAY[1], PART_DAY[1] + 3_600_000
    _reseal(result, run)


HOLDOUT_SCORES = {
    "a confirmation run": _edit((("run", "request", "confirmation"), True)),
    "a recorded reveal": _edit((("run", "holdout_reveal"), {"recorded": True, "count": 1})),
    "a declared holdout sharing the last bar": _declared_holdout,
}


@pytest.mark.parametrize("change", HOLDOUT_SCORES.values(), ids=HOLDOUT_SCORES.keys())
def test_a_run_that_scored_holdout_bars_never_exports_its_window(home: Path, change) -> None:
    result, run, coverage = _records(home)
    change(result, run, coverage)

    assert research_window.exact_window(home, result, run, coverage) == (None, "export_window_holdout")


def test_the_window_check_only_reads_the_stored_records(home: Path) -> None:
    result, run, coverage = _records(home)
    kept = copy.deepcopy((result, run, coverage))

    body, code = research_window.exact_window(home, result, run, coverage)

    assert code is None and body == _expected(result["legacy_receipt"], *PART_DAY)
    assert (result, run, coverage) == kept
    assert not holdout_locks_path(home).exists()
