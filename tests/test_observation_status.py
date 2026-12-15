"""Status reflects the foreground worker's last pass. Reads cannot run or refresh it."""

import json
import time

import pytest

from krellbot.application import observation_scheduler as observer
from tests.test_markets_read_api import _build_app, call, session
from tests.test_operations_status_stream import BASE

NOW = 1_800_000_000_000


@pytest.fixture
def observe(tmp_path, monkeypatch):
    app = _build_app(tmp_path)
    headers = session(app)
    now = [NOW]
    app.state.krellbot.clock = lambda: now[0] / 1000
    monkeypatch.setattr(observer.paths, "home", lambda: tmp_path)
    monkeypatch.setattr(time, "time_ns", lambda: now[0] * 1000000)
    reads = []

    def run(self, **kwargs):
        reads.append(now[0])
        return {
            "runs": ["private-run-id"],
            "capture": {
                "captured": 1,
                "gaps": 1,
                "attempts": {"kalshi": 1, "polymarket": 1},
                "backlog": {"kalshi": 1, "polymarket": 3},
            },
            "age": {"watched": 5, "ages_ms": [50, 51, 52, 41000], "unknown": 1, "p95_ms": None, "shortfall": 2},
        }

    monkeypatch.setattr(observer.ObservationScheduler, "step", run)

    def read():
        status, headers_out, result = call(app, BASE, headers)
        assert status == 200 and "no-store" in str(headers_out)
        assert "private-run-id" not in str(result)
        assert result["schedule"]["capacity"] == 2
        return result["observer"]

    return read, reads, now, tmp_path / "run" / "observation-status-v1.json"


def test_read_does_not_install_run_or_renew_the_foreground_worker(observe):
    read, reads, now, path = observe
    assert read() is None and not path.exists() and not reads
    assert observer.main(["--once", "--kalshi-reads", "5", "--polymarket-reads", "7", "--spot-budget", "2"]) == 0
    initial = path.read_bytes(), path.stat().st_mtime_ns
    assert b"private-run-id" not in initial[0]
    report = read()
    assert report["status"] == "observed" and report["once"] is True and report["at_ms"] == NOW
    assert report["limits"] == {"kalshi": 5, "polymarket": 7}
    assert report["spot_budget"] == 2 and report["checked"] == 1 and report["backlog"] == 4
    assert (report["watched"], report["p95_ms"], report["unknown"], report["shortfall"]) == (5, None, 1, 2)
    assert report["captured"] == report["gaps"] == 1
    now[0] += 29_999
    assert read()["fresh_for_ms"] == 1
    now[0] += 1
    assert read() == {"status": "stale", "at_ms": NOW}
    now[0] = NOW - 1
    assert read() is None
    assert initial == (path.read_bytes(), path.stat().st_mtime_ns)
    assert reads == [NOW]


@pytest.mark.parametrize(
    "case", ["oversize", "broken", "unknown_field", "bool", "partial_p95", "count", "invalid_version"]
)
def test_corrupt_reports_are_unknown_without_suppressing_the_schedule(observe, case):
    read, _, _, path = observe
    assert observer.main(["--once"]) == 0
    report = json.loads(path.read_bytes())
    if case == "oversize":
        path.write_bytes(path.read_bytes() + b" " * 4096)
    elif case == "broken":
        path.write_bytes(b"{")
    else:
        report.update(
            {
                "unknown_field": {"extra": "private-run-id"},
                "bool": {"gaps": True},
                "partial_p95": {"p95_ms": 1},
                "count": {"unknown": 9},
                "invalid_version": {"version": 1.0},
            }[case]
        )
        path.write_text(json.dumps(report), encoding="utf-8")
    assert read() is None


@pytest.mark.parametrize("offline", [True, False])
def test_failed_and_offline_worker_replace_prior_observations(observe, monkeypatch, offline):
    read, _, now, _ = observe
    assert observer.main(["--once"]) == 0

    def serve(self, *, emit, **kwargs):
        emit({"offline": True, "runs": []} if offline else {"error": "observation_pass_unavailable"})

    now[0] += 10
    monkeypatch.setattr(observer.ObservationScheduler, "serve", serve)
    assert observer.main([]) == 0
    report = read()
    assert report["status"] == ("offline" if offline else "error")
    assert report["once"] is False and "checked" not in report and "watched" not in report


@pytest.mark.parametrize(
    ("p95", "shortfall", "trusted"), [(30000, 1, False), (29999, 2, False), (30000, 2, True), (29999, 1, True)]
)
def test_complete_age_nearest_rank_must_match_the_reported_shortfall(observe, p95, shortfall, trusted):
    read, _, _, path = observe
    assert observer.main(["--once"]) == 0
    report = json.loads(path.read_bytes())
    report.update(watched=20, unknown=0, p95_ms=p95, shortfall=shortfall)
    path.write_text(json.dumps(report), encoding="utf-8")
    assert (read() is not None) is trusted
