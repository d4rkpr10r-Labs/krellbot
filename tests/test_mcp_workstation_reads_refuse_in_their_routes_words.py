"""The MCP workstation reads say what they did not read, and refuse in their routes' fixed words.

All candles, packs and fills here are synthetic test data: none of it is market data or market performance.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from krellbot.agent.actors import Actor
from krellbot.agent.assemble import build_agent_core
from krellbot.application import experiment_answers as answers
from krellbot.application import experiment_transfer as transfer
from krellbot.application import paper_replay_compare as compare
from krellbot.application.paper_replay_compare import ComparisonPage, project_replay_compare
from krellbot.research import experiment_manifest as manifest
from tests.test_experiment_api import post, workstation
from tests.test_experiment_verifier import candles, rehash, spot
from tests.test_markets_read_api import call
from tests.test_mcp_workstation_reads import _files, _save_market
from tests.test_paper_vs_replay_attribution import (
    J10_ROWS,
    _catalog_dataset,
    _eth_engine_run,
    _run_row,
    _two_datasets,
)
from tests.test_research_trace_fills import _pack

CURSOR = Actor.mcp("Cursor")
ETH = {"venue": "coinbase", "pair": "ETH-USD"}
ROUTE = "/api/v1/paper/replay-compare?venue=coinbase&pair=ETH-USD"
# What the comparison says of the research runs it did not read, and the refusal's advice then.
NOT_READ = (
    "Stored research runs were not read, so no research run is linked and no user CSV is looked for: one is found "
    "only through a research run that used it. The dataset compared can differ from the one Why different? in the "
    "workstation compares."
)
NO_DATASET_FOUND = (
    "No dataset found covers every bar this paper run was due to evaluate. Stored research runs were not read, so "
    "no user CSV was looked for: Why different? in the workstation reads them and finds a CSV a research run used. "
    "Otherwise import or fetch this market's candles from the first of those bars to its last evaluated bar."
)


def _why_different(home: Path) -> dict:
    result = build_agent_core(home).call(CURSOR, "why_different", ETH)
    assert result["ok"] is True, result
    return result["report"]


# ---- Why different? without the stored research runs -----------------------------------------------------------


def test_a_csv_only_a_research_run_used_is_said_to_be_unread_and_the_advice_is_not_to_import_it_again(home):
    _eth_engine_run(home)
    path = _catalog_dataset(home, J10_ROWS, "j10-eth")
    runs = [_run_row("run-1", hashlib.sha256(path.read_bytes()).hexdigest())]
    # The workstation's route reads the stored research runs, so it finds the CSV the run used and compares.
    workstation = project_replay_compare(home, page=ComparisonPage(None, 1), read_runs=lambda **_: runs, **ETH)
    assert workstation["status"] == "compared" and workstation["dataset"]["dataset_id"] == "j10-eth"
    before = _files(home)

    report = _why_different(home)

    assert report["unavailable"] == {"code": "no_covering_dataset", "message": NO_DATASET_FOUND, "refusal_code": None}
    assert NOT_READ in report["notes"] and compare.NOTE_RUNS_NOT_READ == NOT_READ
    assert _files(home) == before


def test_the_dataset_compared_without_the_research_runs_is_said_to_differ_from_the_workstations(home):
    digest = _two_datasets(home)
    runs = [_run_row("run-1", digest)]
    workstation = project_replay_compare(home, page=ComparisonPage(None, 1), read_runs=lambda **_: runs, **ETH)

    report = _why_different(home)

    assert (workstation["dataset"]["dataset_id"], report["dataset"]["dataset_id"]) == ("longer", None)
    assert NOT_READ in report["notes"] and workstation["research_run"]["run_id"] == "run-1"
    assert report["research_run"] is None


def test_the_workstation_keeps_its_advice_when_it_read_the_research_runs_and_still_found_no_dataset(home):
    _eth_engine_run(home)

    body = project_replay_compare(home, page=ComparisonPage(None, 1), read_runs=lambda **_: [], **ETH)

    assert body["unavailable"]["message"] == compare.UNAVAILABLE_MESSAGES["no_covering_dataset"]
    assert NOT_READ not in body["notes"]


def test_the_tool_description_says_the_research_runs_are_not_read():
    from krellbot.agent.tools_workstation import workstation_specs

    (spec,) = [spec for spec in workstation_specs() if spec.name == "why_different"]
    flat = " ".join(spec.description.split())
    assert "Stored research runs are not read" in flat and "Why different? in the workstation" in flat


# ---- the experiment read's fixed words ----------------------------------------------------------------------------


def test_an_experiment_whose_rerun_fails_in_a_librarys_words_is_refused_in_verifys_fixed_words(tmp_path):
    bad = candles()
    row = bad["candles"][2]
    row["high"], row["low"] = row["low"], row["high"]
    body = spot(tmp_path / "draft", candles())
    # A draft that names candles whose high is below their low, which only the rerun reads.
    body["input"]["sha256"] = manifest.digest(bad)
    fields = {"document": transfer.export(rehash(body)).decode(), "pack": json.dumps(_pack()), "data": json.dumps(bad)}
    app, headers = workstation(tmp_path / "research")

    result = build_agent_core(tmp_path / "agent").call(CURSOR, "experiment", fields)

    status, _, answer = post(app, headers, "verify", fields)
    assert (result["code"], result["message"]) == ("invalid_draft", answers.VERIFY_INVALID)
    assert (status, answer) == (400, {"error": {"code": "invalid_draft", "message": answers.VERIFY_INVALID}})
    assert "inconsistent" not in json.dumps(result)


def test_an_experiment_draft_refused_in_a_librarys_words_is_refused_in_inspects_fixed_words(tmp_path, monkeypatch):
    def inspect(_raw):
        raise ValueError(f"private detail under {tmp_path}")

    monkeypatch.setattr(transfer, "inspect", inspect)
    app, headers = workstation(tmp_path / "research")

    result = build_agent_core(tmp_path / "agent").call(CURSOR, "experiment", {"document": "{}"})

    status, _, answer = post(app, headers, "inspect", {"document": "{}"})
    assert (result["code"], result["message"]) == ("invalid_draft", answers.DRAFT_INVALID)
    assert (status, answer) == (400, {"error": {"code": "invalid_draft", "message": answers.DRAFT_INVALID}})
    assert "private detail" not in json.dumps(result)


# ---- the watchlist's capture and the comparison, when they cannot be read ----------------------------------------


def test_a_damaged_capture_archive_refuses_the_watchlist_read_as_the_capture_route_does(home):
    _save_market(home)
    archive = home / "markets" / "observations-v1.sqlite3"
    archive.write_bytes(b"not an archive")
    app, headers = workstation(home)

    result = build_agent_core(home).call(CURSOR, "watchlist", {})

    status, _, answer = call(app, "/api/v1/prediction-watchlist/capture", headers)
    assert (status, (result["code"], result["message"])) == (503, (answer["error"]["code"], answer["error"]["message"]))
    assert result["code"] == "capture_unavailable" and archive.read_bytes() == b"not an archive"


def test_a_comparison_that_fails_refuses_the_read_as_the_comparison_route_does(home, monkeypatch):
    def fails(*_args, **_kwargs):
        raise RuntimeError(f"private detail under {home}")

    monkeypatch.setattr(compare, "project_replay_compare", fails)
    app, headers = workstation(home)

    result = build_agent_core(home).call(CURSOR, "why_different", ETH)

    status, _, answer = call(app, ROUTE, headers)
    assert (status, (result["code"], result["message"])) == (500, (answer["code"], answer["message"]))
    assert result["code"] == "replay_compare_unavailable" and "private detail" not in json.dumps(result)
