"""The exact v3 revision and its original inputs can travel separately from a study draft."""

import json

import pytest

from krellbot.application import joint_paper
from krellbot.application.strategy import StrategyDraftService
from krellbot.research.experiment_manifest import canonical
from krellbot.research.holdout_locks import HoldoutLockKey, record_holdout_lock
from tests.test_cross_market_study import NOW
from tests.test_joint_pack import example
from tests.test_study_transfer import reseal
from tests.test_study_workstation import workstation


def attach(home, pack, inputs):
    revision = StrategyDraftService(home).create(pack)["revision_id"]
    receipt = joint_paper.replay(home, pack, inputs)
    return {"revision_id": revision, "receipt_sha256": receipt["receipt_sha256"]}, receipt


def submit(request, action, binding, inputs, draft=b"", index=None, **kwargs):
    info = {"joint": binding, "draft_size": len(draft)}
    if index is not None:
        info["index"] = index
    data = inputs if isinstance(inputs, bytes) else canonical(inputs)
    return request(action, draft, data, header=canonical(info), **kwargs)


@pytest.mark.parametrize("missing", [False, True])
def test_original_files_roundtrip_without_case_rewriting_or_data_export(tmp_path, missing):
    pack, inputs = example()
    if missing:
        inputs["spot"]["candles"] = []
    a, b = tmp_path / "first", tmp_path / "second"
    first, second = workstation(a), workstation(b)
    binding, receipt = attach(a, pack, inputs)
    assert submit(first, "export", binding, inputs, csrf=False)[0] == 403
    status, headers, summary = submit(first, "compare", binding, inputs)
    assert status == 200 and "no-store" in str(headers)
    assert summary["study_sha256"] == receipt["study_sha256"] and summary["coverage_only"]
    assert summary["decisions"][0]["effect"] == ("unavailable" if missing else "helped")
    status, _, info = submit(first, "export", binding, inputs)
    assert status == 200 and info["study_sha256"] == receipt["study_sha256"]
    draft = info["document"].encode()
    assert not any(key in draft for key in (b"rules_primary", b"candles", b"forecast", b"KXBTC", b"/home"))
    assert second("inspect", draft)[2]["status"] == "draft"
    assert submit(second, "verify", binding, inputs, draft)[0] == 409
    assert attach(b, pack, inputs) == (binding, receipt)
    assert submit(second, "verify", binding, inputs, draft)[2] == {
        "status": "verified",
        "study_sha256": receipt["study_sha256"],
        "fills": int(not missing),
        "skips": int(missing),
    }
    forged = json.loads(draft)
    spot = forged["decisions"][0]["executions"]["spot"]
    if missing:
        spot["skip"] = "stale_close"
    else:
        spot["sequence"][1]["fills"][0]["quantity"] = "99"
    bad = reseal(forged)
    result = submit(second, "rerun", binding, inputs, bad, 0)[2]
    assert result["status"] == "mismatch" and result["reason"] == ("skip" if missing else "fill")
    assert result["alternative"] == "spot" and result["actual"] == json.loads(draft)["decisions"][0]
    for home in (a, b):
        assert not (home / "ops.sqlite").exists()
        assert not StrategyDraftService(home).get(binding["revision_id"])["runnable"]


def test_receipt_and_revision_must_still_match_before_showing_evidence(tmp_path):
    pack, inputs = example()
    request = workstation(tmp_path)
    binding, _ = attach(tmp_path, pack, inputs)
    draft = submit(request, "export", binding, inputs)[2]["document"].encode()
    for invalid in (None, {}, {**binding, "pack": pack}, {**binding, "revision_id": "../secret"}):
        assert submit(request, "compare", invalid, inputs)[0] == 400
    assert submit(request, "inspect", binding, b"", draft)[0] == 400
    assert submit(request, "export", binding, b'{"spot":{},' + canonical(inputs)[1:])[0] == 400
    for action in ("compare", "export", "verify", "rerun"):
        body = draft if action in ("verify", "rerun") else b""
        assert (
            submit(
                request, action, {**binding, "receipt_sha256": "0" * 64}, inputs, body, 0 if action == "rerun" else None
            )[0]
            == 400
        )
    inputs["spot"]["candles"] = []
    assert submit(request, "export", binding, inputs)[0] == 400
    path = StrategyDraftService(tmp_path).revision_path(binding["revision_id"])
    path.write_bytes(path.read_bytes() + b" ")
    assert submit(request, "compare", binding, inputs)[0] == 409


def test_holdout_added_after_replay_still_refuses_even_matching_inputs(tmp_path):
    pack, inputs = example()
    request = workstation(tmp_path)
    binding, _ = attach(tmp_path, pack, inputs)
    draft = submit(request, "export", binding, inputs)[2]["document"].encode()
    record_holdout_lock(
        tmp_path,
        HoldoutLockKey(pack["id"], "kraken", "BTCUSD", "1h"),
        holdout_from_ms=NOW - 10,
        holdout_to_ms=NOW + 1000,
        locked_at="2026-12-13T00:00:00Z",
        job_id="x",
        run_id=None,
    )
    assert submit(request, "verify", binding, inputs, draft)[0] == 409
    assert submit(request, "rerun", binding, inputs, draft, 0)[0] == 409
    assert submit(request, "compare", binding, inputs)[0] == 409
    assert submit(request, "export", binding, inputs)[0] == 409


def test_malformed_receipt_never_enters_the_simulator(tmp_path, monkeypatch):
    pack, inputs = example()
    request = workstation(tmp_path)
    binding, _ = attach(tmp_path, pack, inputs)
    monkeypatch.setattr("krellbot.application.study_transfer.study", lambda *_: pytest.fail("unexpected study"))
    for invalid in ([1], None, "not-a-digest", "c" * 65):
        assert submit(request, "compare", {**binding, "receipt_sha256": invalid}, inputs)[0] == 400
