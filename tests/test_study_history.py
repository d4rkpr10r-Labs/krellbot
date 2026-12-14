"""Native history preflight from synthetic inputs only. No participants or peer data."""

import hashlib
import json
from decimal import Decimal
from pathlib import Path

import pytest

from krellbot.api.jobs import JobManager
from krellbot.application.research import ResearchRequest, ResearchService
from krellbot.predictions.replay import replay
from krellbot.predictions.replay_history import history, reopen_replay
from scripts import study_history

INPUTS = json.loads((Path(__file__).parent / "fixtures/study-case-inputs.json").read_bytes())


def canonical(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def source(tmp_path, case):
    # The test fixture contains only the six original input sets. Regenerate the
    # independent moderator results through the same paths as study_cases.
    package = tmp_path / "private"
    root = package / "moderator" / case
    root.mkdir(parents=True)
    for name, data in INPUTS[case].items():
        (root / name).write_bytes(data.encode() if name.endswith(".csv") else canonical(data))
    if case.startswith("spot"):
        result = ResearchService(tmp_path / "research", analytics=True).run(
            ResearchRequest(
                pack_path=root / "pack.json",
                dataset_csv=root / "candles.csv",
                venue="kraken",
                pair="SUIUSD",
                timeframe="1h",
                starting_cash=Decimal(1000),
                fee_bps=40,
                slippage_bps=0,
            )
        )
        report = {"detail": result.detail, "trades": result.analytics["trades"], "receipt": result.legacy_receipt}
    else:
        pack = INPUTS[case]["pack.json"]
        report = replay(
            INPUTS[case]["recording.json"],
            {"pack": pack, "pack_revision": hashlib.sha256(canonical(pack)).hexdigest()},
        )
    (root / "result.json").write_bytes(canonical(report))
    (root.parent / "answers.csv").write_text("private moderator answer")
    return package


@pytest.mark.parametrize("case", sorted(INPUTS))
def test_fresh_study_home_reopens_one_native_run_with_no_moderator_material(tmp_path, monkeypatch, capsys, case):
    monkeypatch.setattr("urllib.request.build_opener", lambda *a, **kw: pytest.fail("network"))
    normal = tmp_path / "normal"
    monkeypatch.setenv("KRELLBOT_HOME", str(normal))
    package = source(tmp_path, case)
    target = tmp_path / "session"
    expected = json.loads((package / "moderator" / case / "result.json").read_bytes())
    study_history.main([str(package), case, str(target)])
    assert "0 participants" in capsys.readouterr().out
    assert not normal.exists()
    assert not (target / "ops.sqlite").exists() and not (target / "config.json").exists()
    jobs = JobManager(home=target)
    if case.startswith("spot"):
        (job,) = jobs.list_jobs()
        assert jobs.result_for(job.id)["legacy_receipt"] == expected["receipt"]
        assert jobs.result_for(job.id)["trace"] == expected["detail"]["trace"]
        assert jobs.analytics_for(job.id)["trades"] == expected["trades"]
        assert not history(target)
    else:
        (reference,) = history(target)
        reopened = reopen_replay(target, reference)
        assert reopened["evidence"] == expected["evidence"]
        step = reopened["steps"][-1]
        assert step["position"] == "open" and step["cash"] == expected["account"]["cash"]
        assert not jobs.list_jobs()
    for item in target.rglob("*"):
        if item.is_file():
            assert item.name not in {"result.json", "answers.csv", "keys.csv", "scores.csv"}
            assert str(tmp_path).encode() not in item.read_bytes()
            assert b"private moderator" not in item.read_bytes()


@pytest.mark.parametrize("case", ["spot-A", "kalshi-B"])
@pytest.mark.parametrize("attack", ["input", "result", "link", "existing", "nested"])
def test_staging_rejects_altered_evidence_and_never_replaces_a_home(tmp_path, case, attack):
    package = source(tmp_path, case)
    root = package / "moderator" / case
    target = tmp_path / "session"
    if attack == "input":
        path = root / "pack.json"
        path.write_bytes(path.read_bytes() + b" ")
        # A hash supplied by the same folder does not authorize new inputs.
        (root.parent / "index.json").write_bytes(
            canonical({"pack.json": hashlib.sha256(path.read_bytes()).hexdigest()})
        )
    elif attack == "result":
        (root / "result.json").write_bytes(b"{}")
    elif attack == "link":
        (tmp_path / "alias").hardlink_to(root / "result.json")
    elif attack == "existing":
        target.mkdir()
        (target / "sentinel").write_text("preserved")
    else:
        target = package / "session"
    with pytest.raises(SystemExit):
        study_history.main([str(package), case, str(target)])
    if attack == "existing":
        assert [f.name for f in target.iterdir()] == ["sentinel"]
        assert (target / "sentinel").read_text() == "preserved"
    else:
        assert not target.exists()


@pytest.mark.parametrize("case", ["spot-B", "polymarket-A"])
def test_reopening_must_agree_even_when_native_preparation_succeeds(tmp_path, monkeypatch, case):
    package = source(tmp_path, case)
    target = tmp_path / "session"
    if case.startswith("spot"):
        monkeypatch.setattr(JobManager, "analytics_for", lambda *_: {"trades": []})
    else:
        read = study_history.reopen_replay

        def mismatch(*args):
            result = read(*args)
            result["steps"][-1]["cash"] = "wrong"
            return result

        monkeypatch.setattr(study_history, "reopen_replay", mismatch)
    with pytest.raises(SystemExit):
        study_history.main([str(package), case, str(target)])
    assert not target.exists()


def test_spot_average_lengths_are_inspectable_only_as_a_non_runnable_draft(tmp_path):
    from krellbot.application.strategy import StrategyDraftService

    package = source(tmp_path, "spot-B")
    target = tmp_path / "session"
    study_history.main([str(package), "spot-B", str(target)])
    expected = (package / "moderator/spot-B/pack.json").read_bytes()
    revision = hashlib.sha256(expected).hexdigest()
    drafts = StrategyDraftService(home=target)
    assert drafts.exists(revision)
    assert not drafts.is_runnable(revision)
    assert drafts.get(revision)["state"] == "draft"
    assert drafts.canonical_bytes(revision) == expected


def test_one_use_manager_joins_every_research_worker(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock

    workers = [Mock(), Mock()]
    manager = Mock(_workers=workers, _worker=workers[0])
    manager.submit.return_value = SimpleNamespace(id="local-job", state="succeeded")
    monkeypatch.setattr(study_history, "JobManager", lambda **kw: manager)
    assert study_history.submit(tmp_path, {}) == "local-job"
    for worker in workers:
        worker.join.assert_called_once_with()
