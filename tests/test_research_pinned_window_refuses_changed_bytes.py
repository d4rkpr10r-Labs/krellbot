"""A pinned research window refuses to score different bytes (F26).

``research/windows.pin_window`` keeps only an in-memory 4-field quad with no
dataset digest, so pinned windows get their own persisted store:
``research/window_pins.py`` keeps ``<home>/research/window-pins.json``,
mapping a request's ``pin_id`` to ``{venue, pair, tf, window_from_ms,
window_to_ms, window_sha256}``. ``window_sha256`` hashes the
window-filtered candles; the window bounds are its first and last bar.

The first run that completes with a ``pin_id`` records the pin. A later run
with the same ``pin_id`` whose window resolves to anything else refuses with
``window_changed``, and the store is left byte-identical. The run record
echoes ``pin_id``. ``pin_window`` and its payload are unchanged.

Every candle below is synthetic local data, never market data, and every
number is a backtest fixture, never market performance.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
from pathlib import Path

import pytest

import krellbot.research.window_pins as window_pins_module
from krellbot.api.jobs import WINDOW_PIN_NOT_SAVED_NOTE
from krellbot.application.research import ResearchRequest, ResearchService
from krellbot.research.datasets import manifest_for
from krellbot.research.window_pins import WINDOW_PIN_KEYS, window_pins_path
from krellbot.research.windows import pin_window
from tests.test_ns06_jobs import _bootstrap_session, _build_app, _cancel_job, _get_job, _submit_job
from tests.test_research_coverage_manifest import (
    GAPPY_ROWS,
    HEADER,
    HOUR_MS,
    T0,
    _coverage_body,
    _csv,
    _get,
    _job_file,
    _pack_file,
    _read_headers,
    _row,
    _run,
    _wait_terminal,
    _write,
)

PIN = "sui-march-window"
WINDOW_FROM_MS = T0 + HOUR_MS
WINDOW_TO_MS = T0 + 8 * HOUR_MS


def _payload(pack_path: Path, csv_path: Path, **overrides) -> dict:
    payload = {
        "kind": "research.backtest",
        "correlation_id": "pinned-window",
        "pack_path": str(pack_path),
        "dataset_csv": str(csv_path),
        "venue": "kraken",
        "fee_bps": 10,
        "slippage_bps": 20,
        "from_ms": WINDOW_FROM_MS,
        "to_ms": WINDOW_TO_MS,
        "pin_id": PIN,
    }
    payload.update(overrides)
    return {key: value for key, value in payload.items() if value is not None}


def _pins(home: Path) -> dict:
    return json.loads(window_pins_path(home).read_text(encoding="utf-8"))


def _window_sha(csv_body: bytes, from_ms: int, to_ms: int) -> str:
    """sha256 of the window-filtered rows, rendered as the cache renders candles."""

    rows = []
    for line in csv_body.decode("utf-8").splitlines():
        parts = line.split(",")
        if len(parts) == 6 and parts[0].isdigit() and from_ms <= int(parts[0]) <= to_ms:
            rows.append(line)
    return hashlib.sha256((HEADER + "\n" + "".join(row + "\n" for row in rows)).encode("utf-8")).hexdigest()


def _edit_volume(ts: int) -> list[str]:
    """GAPPY_ROWS with the volume of the bar at ``ts`` moved from 100 to 101."""

    edited = [row[: -len(",100")] + ",101" if row.startswith(f"{ts},") else row for row in GAPPY_ROWS]
    assert edited != GAPPY_ROWS
    return edited


def _assert_plain(message: str) -> None:
    """A pin message a person reads names no raw field of the pin file."""

    for key in WINDOW_PIN_KEYS:
        assert re.search(rf"\b{key}\b", message) is None, (key, message)


def _wait_failed(app, csrf: str, session: str, job_id: str) -> dict:
    final = _wait_terminal(app, csrf, session, job_id)
    assert final["state"] == "failed", final
    _s, snap = _get_job(app, csrf, session, job_id)
    return snap


def _run_record(app, csrf: str, session: str, job_id: str) -> dict:
    status, body = _get(app, f"/api/v1/jobs/{job_id}/run", _read_headers(csrf, session))
    assert status == 200, body
    return body["run"]


def _setup(home: Path):
    pack_path = _pack_file(home)
    csv_path = _write(home / "inputs" / "gappy.csv", _csv(GAPPY_ROWS))
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    return pack_path, csv_path, app, csrf, session


# ---------------------------------------------------------------------------
# 1. The first completed run records the pin
# ---------------------------------------------------------------------------


def test_the_first_completed_run_with_a_pin_id_records_the_window_and_its_digest(home: Path) -> None:
    pack_path, csv_path, app, csrf, session = _setup(home)
    assert not window_pins_path(home).exists()
    job_id = _run(app, csrf, session, _payload(pack_path, csv_path))

    window_sha = _window_sha(csv_path.read_bytes(), WINDOW_FROM_MS, WINDOW_TO_MS)
    assert window_pins_path(home) == home / "research" / "window-pins.json"
    assert _pins(home) == {
        "schema_version": "1",
        "pins": {
            PIN: {
                "venue": "kraken",
                "pair": "SUIUSD",
                "tf": "1h",
                "window_from_ms": WINDOW_FROM_MS,
                "window_to_ms": WINDOW_TO_MS,
                "window_sha256": window_sha,
            }
        },
    }
    assert set(_pins(home)["pins"][PIN]) == set(WINDOW_PIN_KEYS)
    # The pin names the same window bytes the coverage manifest names.
    assert _coverage_body(app, csrf, session, job_id)["window_sha256"] == window_sha
    # The window bounds are the first and last bar the window resolved to.
    shifted = _run(app, csrf, session, _payload(pack_path, csv_path, to_ms=WINDOW_TO_MS + HOUR_MS // 2))
    assert _job_file(home, shifted)["job"]["state"] == "succeeded"

    record = _run_record(app, csrf, session, job_id)
    assert record["request"] == {"revision_id": None, "strategy_id": "synthetic-coverage", "pin_id": PIN}
    assert record["window_pin"] == {"recorded": True, "note": None}
    # A later run of the same window under the same pin is the pinned window too.
    assert _run_record(app, csrf, session, shifted)["window_pin"] == {"recorded": True, "note": None}
    # No other *.json lands under research-jobs/ for the pin.
    assert all(p.name.endswith(".json") and p.stem in {job_id, shifted} for p in (home / "research-jobs").iterdir())


def test_a_run_without_a_pin_id_records_no_pin_and_echoes_none(home: Path) -> None:
    pack_path, csv_path, app, csrf, session = _setup(home)
    job_id = _run(app, csrf, session, _payload(pack_path, csv_path, pin_id=None))
    assert not window_pins_path(home).exists()
    record = _run_record(app, csrf, session, job_id)
    assert record["request"] == {
        "revision_id": None,
        "strategy_id": "synthetic-coverage",
    }
    # An unpinned run's record keeps M29.1's key set.
    assert set(record) == {"schema_version", "run_id", "inputs", "receipt_canonical_sha256", "request", "state"}


# ---------------------------------------------------------------------------
# 2. Same bytes run; changed bytes refuse
# ---------------------------------------------------------------------------


def test_the_same_window_bytes_run_again_and_leave_the_store_untouched(home: Path) -> None:
    pack_path, csv_path, app, csrf, session = _setup(home)
    first = _run(app, csrf, session, _payload(pack_path, csv_path))
    before = window_pins_path(home).read_bytes()

    again = _run(app, csrf, session, _payload(pack_path, csv_path, fee_bps=30))
    assert window_pins_path(home).read_bytes() == before

    # Bytes outside the window may change: the pin holds the window, not the file.
    outside = _write(
        home / "inputs" / "longer.csv",
        _csv(GAPPY_ROWS + [_row(T0 + 10 * HOUR_MS, "107"), _row(T0 + 11 * HOUR_MS, "108")]),
    )
    grown = _run(app, csrf, session, _payload(pack_path, outside))
    assert window_pins_path(home).read_bytes() == before
    first_record = _run_record(app, csrf, session, first)
    grown_record = _run_record(app, csrf, session, grown)
    assert grown_record["inputs"]["data_manifest_sha256"] != first_record["inputs"]["data_manifest_sha256"]
    assert grown_record["run_id"] != first_record["run_id"]
    assert _run_record(app, csrf, session, again)["request"]["pin_id"] == PIN


def test_changed_bytes_inside_the_pinned_window_refuse_with_window_changed(home: Path) -> None:
    pack_path, csv_path, app, csrf, session = _setup(home)
    _run(app, csrf, session, _payload(pack_path, csv_path))
    before = window_pins_path(home).read_bytes()

    # The volume of one bar inside the window moves from 100 to 101.
    edited = _write(home / "inputs" / "edited.csv", _csv(_edit_volume(T0 + 4 * HOUR_MS)))
    status, job = _submit_job(app, csrf, session, _payload(pack_path, edited))
    assert status == 200, job
    final = _wait_failed(app, csrf, session, job["id"])
    assert final["error"]["code"] == "window_changed"
    message = final["error"]["message"]
    assert message == (
        f"This run's window does not match the window pinned as {PIN!r}: "
        "the candles in the window changed. Use a new pin id to pin this window."
    )
    _assert_plain(message)

    assert window_pins_path(home).read_bytes() == before
    assert _job_file(home, job["id"])["result"] is None
    record = _run_record(app, csrf, session, job["id"])
    assert record["state"] == "failed"
    assert record["request"]["pin_id"] == PIN
    assert record["window_pin"] == {"recorded": False, "note": None}
    # The refused run still names the window it resolved.
    coverage = _coverage_body(app, csrf, session, job["id"])
    assert coverage["window_sha256"] == _window_sha(edited.read_bytes(), WINDOW_FROM_MS, WINDOW_TO_MS)
    assert coverage["window_sha256"] != _pins(home)["pins"][PIN]["window_sha256"]


@pytest.mark.parametrize(
    "change",
    [
        {"from_ms": T0 + 2 * HOUR_MS},
        {"to_ms": T0 + 6 * HOUR_MS},
        {"from_ms": None, "to_ms": None},
    ],
    ids=["later-start", "earlier-end", "whole-file"],
)
def test_another_window_under_the_same_pin_refuses(home: Path, change: dict) -> None:
    pack_path, csv_path, app, csrf, session = _setup(home)
    _run(app, csrf, session, _payload(pack_path, csv_path))
    before = window_pins_path(home).read_bytes()

    status, job = _submit_job(app, csrf, session, _payload(pack_path, csv_path, **change))
    assert status == 200, job
    error = _wait_failed(app, csrf, session, job["id"])["error"]
    assert error["code"] == "window_changed"
    # The message names what moved in plain words, never a raw field name.
    assert "the candles in the window" in error["message"]
    assert ("the first bar" in error["message"]) == ("from_ms" in change)
    assert ("the last bar" in error["message"]) == ("to_ms" in change)
    _assert_plain(error["message"])
    assert window_pins_path(home).read_bytes() == before

    # A new pin id pins the new window beside the old one.
    _run(app, csrf, session, _payload(pack_path, csv_path, pin_id="another-window", **change))
    pins = _pins(home)["pins"]
    assert set(pins) == {PIN, "another-window"}
    assert pins[PIN] == json.loads(before)["pins"][PIN]


def test_a_pin_survives_a_workstation_restart(home: Path) -> None:
    pack_path, csv_path, app, csrf, session = _setup(home)
    _run(app, csrf, session, _payload(pack_path, csv_path))
    edited = _write(home / "inputs" / "edited.csv", _csv(_edit_volume(T0 + 3 * HOUR_MS)))

    restarted = _build_app(home)
    csrf2, session2 = _bootstrap_session(restarted)
    _run(restarted, csrf2, session2, _payload(pack_path, csv_path))
    status, job = _submit_job(restarted, csrf2, session2, _payload(pack_path, edited))
    assert status == 200, job
    assert _wait_failed(restarted, csrf2, session2, job["id"])["error"]["code"] == "window_changed"


def test_a_pin_is_recorded_only_by_a_run_that_completes(home: Path) -> None:
    pack_path, csv_path, app, csrf, session = _setup(home)
    # The holdout overlaps the scored window: the run refuses, so nothing is pinned.
    refused = _run(
        app,
        csrf,
        session,
        _payload(pack_path, csv_path, holdout_from_ms=T0 + 3 * HOUR_MS, holdout_to_ms=T0 + 4 * HOUR_MS),
        expect="failed",
    )
    assert not window_pins_path(home).exists()
    assert _run_record(app, csrf, session, refused)["request"]["pin_id"] == PIN

    # A later window under the same pin id runs, and that one is pinned.
    _run(app, csrf, session, _payload(pack_path, csv_path, from_ms=T0 + 4 * HOUR_MS, to_ms=T0 + 6 * HOUR_MS))
    assert _pins(home)["pins"][PIN]["window_from_ms"] == T0 + 4 * HOUR_MS
    assert _pins(home)["pins"][PIN]["window_to_ms"] == T0 + 6 * HOUR_MS


def test_a_pinned_job_cancelled_mid_run_records_no_pin(home: Path, monkeypatch) -> None:
    pack_path, csv_path, app, csrf, session = _setup(home)
    entered = threading.Event()
    release = threading.Event()
    real = ResearchService.run_with_cost_reruns

    def held(self, request):
        result = real(self, request)
        # The run itself has completed; the job is cancelled before it finalizes.
        entered.set()
        assert release.wait(10), "test never released the held run"
        return result

    monkeypatch.setattr(ResearchService, "run_with_cost_reruns", held)
    status, job = _submit_job(app, csrf, session, _payload(pack_path, csv_path))
    assert status == 200 and job["state"] == "running", job
    assert entered.wait(10)
    status, snap = _cancel_job(app, csrf, session, job["id"])
    assert status == 200 and snap["state"] == "cancelling", snap
    release.set()
    assert _wait_terminal(app, csrf, session, job["id"])["state"] == "cancelled"

    # No visible result scored the window, so nothing is pinned under the id.
    assert not window_pins_path(home).exists()
    record = _run_record(app, csrf, session, job["id"])
    assert record["state"] == "cancelled"
    assert record["window_pin"] == {"recorded": False, "note": None}
    # The same pin id then pins whatever window the next completed run scores.
    _run(app, csrf, session, _payload(pack_path, csv_path, to_ms=T0 + 6 * HOUR_MS))
    assert _pins(home)["pins"][PIN]["window_to_ms"] == T0 + 6 * HOUR_MS


def test_a_pin_file_that_cannot_be_written_keeps_the_result_and_says_so(home: Path, monkeypatch) -> None:
    pack_path, csv_path, app, csrf, session = _setup(home)

    def disk_full(path, data, mode=0o600):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(window_pins_module, "atomic_write", disk_full)
    job_id = _run(app, csrf, session, _payload(pack_path, csv_path))

    # The run's result and coverage stand.
    status, stored = _get(app, f"/api/v1/jobs/{job_id}/result", _read_headers(csrf, session))
    assert status == 200 and set(stored) == {"legacy_receipt", "trace"}
    coverage = _coverage_body(app, csrf, session, job_id)
    record = _run_record(app, csrf, session, job_id)
    assert record["receipt_canonical_sha256"] is not None
    # The record says, in plain words, that the window is not pinned.
    assert record["window_pin"] == {"recorded": False, "note": WINDOW_PIN_NOT_SAVED_NOTE}
    assert "research/window-pins.json" in WINDOW_PIN_NOT_SAVED_NOTE
    _assert_plain(WINDOW_PIN_NOT_SAVED_NOTE)
    assert not window_pins_path(home).exists()

    # Once the file can be written, the same pin id pins that window.
    monkeypatch.undo()
    again = _run(app, csrf, session, _payload(pack_path, csv_path))
    assert _run_record(app, csrf, session, again)["window_pin"] == {"recorded": True, "note": None}
    assert _pins(home)["pins"][PIN]["window_sha256"] == coverage["window_sha256"]


# ---------------------------------------------------------------------------
# 3. The research service only reads pins
# ---------------------------------------------------------------------------


def test_the_research_service_reads_pins_and_never_writes_them(home: Path) -> None:
    pack_path = _pack_file(home)
    csv_path = _write(home / "inputs" / "gappy.csv", _csv(GAPPY_ROWS))
    request = ResearchRequest(
        pack_path=pack_path,
        venue="kraken",
        dataset_csv=csv_path,
        from_ms=WINDOW_FROM_MS,
        to_ms=WINDOW_TO_MS,
        pin_id=PIN,
    )
    service = ResearchService(home)
    unpinned = service.run(request)
    assert unpinned.ok, unpinned.refusal
    assert not window_pins_path(home).exists()

    store = window_pins_path(home)
    store.parent.mkdir(parents=True)
    pinned = {
        "venue": "kraken",
        "pair": "SUIUSD",
        "tf": "1h",
        "window_from_ms": WINDOW_FROM_MS,
        "window_to_ms": WINDOW_TO_MS,
        "window_sha256": "0" * 64,
    }
    store.write_text(json.dumps({"schema_version": "1", "pins": {PIN: pinned}}), encoding="utf-8")
    before = store.read_bytes()
    refused = service.run(request)
    assert not refused.ok
    assert refused.refusal["code"] == "window_changed"
    assert refused.legacy_receipt is None
    assert refused.coverage["window_sha256"] == unpinned.coverage["window_sha256"]
    assert store.read_bytes() == before

    store.write_text(
        json.dumps(
            {"schema_version": "1", "pins": {PIN: {**pinned, "window_sha256": unpinned.coverage["window_sha256"]}}}
        ),
        encoding="utf-8",
    )
    assert service.run(request).ok


def test_an_unreadable_pin_store_refuses_pinned_runs_and_is_never_overwritten(home: Path) -> None:
    pack_path, csv_path, app, csrf, session = _setup(home)
    store = window_pins_path(home)
    store.parent.mkdir(parents=True)
    store.write_bytes(b"{not json")

    status, job = _submit_job(app, csrf, session, _payload(pack_path, csv_path))
    assert status == 200, job
    error = _wait_failed(app, csrf, session, job["id"])["error"]
    assert error["code"] == "window_pins_unreadable"
    # It names the file to fix.
    assert "research/window-pins.json" in error["message"]
    _assert_plain(error["message"])
    assert store.read_bytes() == b"{not json"
    # A run without a pin never reads the store.
    _run(app, csrf, session, _payload(pack_path, csv_path, pin_id=None))
    assert store.read_bytes() == b"{not json"


# ---------------------------------------------------------------------------
# 4. Bad input and the unchanged in-memory pin
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("bad", [123, "", "has space", "x" * 129, ["a"], {"id": "a"}, True, "-leading-dash"])
def test_a_bad_pin_id_is_refused_before_a_job_exists(home: Path, bad) -> None:
    pack_path, csv_path, app, csrf, session = _setup(home)
    status, body = _submit_job(app, csrf, session, {**_payload(pack_path, csv_path), "pin_id": bad})
    assert status == 400, body
    assert body["schema_version"] == "1"
    assert body["code"] == "invalid_pin_id"
    assert isinstance(body["message"], str) and body["message"]
    status, listing = _get(app, "/api/v1/jobs", _read_headers(csrf, session))
    assert status == 200 and listing["jobs"] == []
    assert not window_pins_path(home).exists()


def test_a_null_pin_id_runs_unpinned(home: Path) -> None:
    pack_path, csv_path, app, csrf, session = _setup(home)
    job_id = _run(app, csrf, session, {**_payload(pack_path, csv_path), "pin_id": None})
    assert "pin_id" not in _run_record(app, csrf, session, job_id)["request"]
    assert not window_pins_path(home).exists()


def test_pin_window_and_its_payload_stay_unchanged(home: Path) -> None:
    manifest = manifest_for(
        b"synthetic bytes",
        source="synthetic",
        source_version="1",
        venue="kraken",
        pair="SUIUSD",
        tf="1h",
        window_from_ms=WINDOW_FROM_MS,
        window_to_ms=WINDOW_TO_MS,
        timestamp_semantic="bar_open",
        missing_bars=(),
    )
    store: dict[str, bytes] = {}
    stored = pin_window(store, PIN, manifest)
    assert json.loads(stored) == {
        "venue": "kraken",
        "pair": "SUIUSD",
        "window_from_ms": WINDOW_FROM_MS,
        "window_to_ms": WINDOW_TO_MS,
    }
    assert store == {PIN: stored}
    assert not window_pins_path(home).exists()
