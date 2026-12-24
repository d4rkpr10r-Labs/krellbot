"""A broken job must not hide independent pool ledgers after a restart."""

from tests.test_one_bad_file_does_not_block_startup_or_pack_list import JOB_FILE_SKIPPED, _alerts, _named
from tests.test_portfolio_pools import _request
from tests.test_research_portfolio_job_records_refusals import _get, _run, _session


def test_damaged_job_preserves_pooled_portfolio_and_reports_only_bad_path(home):
    payload = _request(home)
    app, csrf, session = _session(home)
    job = _run(app, csrf, session, payload)
    path = f"/api/v1/jobs/{job}/portfolio"
    status, original = _get(app, path, csrf, session)
    assert status == 200
    assert original["portfolio"]["pool_sizes"] == [9, 1]

    damaged = home / "research-jobs" / "Broken_Job.json"
    contents = b'{"state":"succeeded","result":"\xff"}'
    damaged.write_bytes(contents)
    restarted, csrf, session = _session(home)
    status, restored = _get(restarted, path, csrf, session)
    assert status == 200
    assert restored["portfolio"] == original["portfolio"]
    assert _named(_alerts(restarted, session), JOB_FILE_SKIPPED) == ["research-jobs/Broken_Job.json"]
    assert damaged.read_bytes() == contents
