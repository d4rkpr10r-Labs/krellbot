"""Detached cross-market experiments bind every ordered decision and skip."""

import json

import pytest

from krellbot.application import study_transfer as transfer
from krellbot.research import experiment_manifest as manifest
from krellbot.research.holdout_locks import HoldoutLockKey, LockedHoldoutOverlap, record_holdout_lock
from tests.test_cross_market_study import NOW, case, stream


def inputs():
    one, two = case(), case("no")
    one["pack"]["forecast"]["source"] = "secret_token"
    one["mapping"]["reference"] = "/home/operator/private"
    two["spot"] = stream()
    two["pack"]["market"]["market_id"] = two["recording"]["market_id"] = "KXBTC-SECOND"
    for frame in two["recording"]["observations"]:
        frame["market"]["id"]["market_ticker"] = "KXBTC-SECOND"
    return [one, two]


def reseal(draft):
    draft.pop("transfer_sha256")
    draft["transfer_sha256"] = manifest.digest(draft)
    return manifest.canonical(draft)


@pytest.fixture
def raw(tmp_path):
    return transfer.export(tmp_path / "source", inputs())


def test_draft_recomputes_each_fill_and_skip_in_a_fresh_home(tmp_path, raw):
    home = tmp_path / "fresh"
    for text in (b"secret_token", b"/home/", b"KXBTC", b"rules_primary", b"candles", b"forecast"):
        assert text not in raw
    assert transfer.inspect(raw)["status"] == "draft"
    assert transfer.inspect(raw)["count"] == 2
    left, right = json.loads(raw)["decisions"]
    steps = left["executions"]["spot"]["sequence"]
    assert [step["status"] for step in steps] == ["waiting", "filled", "settled"]
    assert steps[1]["fills"] == [{"side": "buy_yes", "price": "0.5", "quantity": "2", "fee": "0.035", "is_stop": False}]
    assert right["executions"]["spot"] == {"skip": "no_available_close", "sequence": []}
    result = transfer.verify(home, raw, inputs())
    assert result["status"] == "verified" and result["study_sha256"] == json.loads(raw)["study_sha256"]
    assert result["fills"] and result["skips"] == 1
    assert not (home / "ops.sqlite").exists()


@pytest.mark.parametrize(
    ("damage", "reason", "decision", "step"),
    [
        ("fill", "fill", 0, 1),
        ("skip", "skip", 1, None),
        ("missing", "step", 0, 2),
        ("ledger", "ledger_sha256", 0, None),
        ("claim", "decision_sha256", 0, None),
    ],
)
def test_resealed_fabrication_has_a_first_difference_and_checked_local_rerun(
    tmp_path, raw, damage, reason, decision, step
):
    draft = json.loads(raw)
    row = draft["decisions"][decision]
    path = row["executions"]["spot"]
    if damage == "fill":
        path["sequence"][1]["fills"][0]["fee"] = "0.004"
    elif damage == "skip":
        path["skip"] = "stale_close"
    elif damage == "missing":
        path["sequence"].pop()
    elif damage == "ledger":
        path["ledger_sha256"] = "0" * 64
    else:
        row["decision_sha256"] = "0" * 64
    forged = reseal(draft)
    result = transfer.verify(tmp_path, forged, inputs())
    assert result["status"] == "mismatch" and result["index"] == decision
    assert result["reason"] == reason and result["step"] == step
    if damage != "claim":
        assert result["alternative"] == "spot"
    check = transfer.rerun(tmp_path, forged, inputs(), decision)
    assert check["status"] == "mismatch" and check["index"] == decision
    assert check["actual"] == json.loads(raw)["decisions"][decision]
    assert "secret_token" not in str(check)


def test_one_case_rerun_never_verifies_a_different_case_or_total(tmp_path, raw, monkeypatch):
    replay = transfer.study
    calls = []

    def tracked(home, items):
        calls.append([manifest.digest(i) for i in items])
        return replay(home, items)

    monkeypatch.setattr(transfer, "study", tracked)
    inspected = transfer.inspect(raw)
    assert not calls
    result = transfer.rerun(tmp_path, raw, inputs(), 1)
    assert result["status"] == "decision_reproduced"
    assert calls == [[inspected["inputs"][1]]]
    for bad in (-1, True, 1.0, 2):
        with pytest.raises(ValueError):
            transfer.rerun(tmp_path, raw, inputs(), bad)
    assert transfer.verify(tmp_path, raw, inputs()[::-1])["reason"] == "input"
    assert transfer.verify(tmp_path, raw, inputs()[:1])["reason"] == "count"
    doc = json.loads(raw)
    doc["engine"]["python"] = "8.4"
    assert transfer.verify(tmp_path, reseal(doc), inputs())["reason"] == "engine"
    assert len(calls) == 1


def test_invalid_untrusted_document_never_invokes_a_strategy(tmp_path, raw, monkeypatch):
    monkeypatch.setattr(transfer, "study", lambda *args: pytest.fail("inert"))
    doc = json.loads(raw)
    doc["decisions"][0]["executions"]["spot"]["sequence"][0]["status"] = "run_code"
    for bad in (
        raw[:-1],
        raw + b"{}",
        b'{"format":"injected",' + raw[1:],
        reseal(doc),
        raw.replace(b"waiting", b"settled"),
    ):
        with pytest.raises(ValueError):
            transfer.inspect(bad)
    doc = json.loads(raw)
    doc["decisions"][1]["executions"]["spot"]["path"] = "/tmp/input"
    with pytest.raises(ValueError):
        transfer.verify(tmp_path, reseal(doc), inputs())


def test_locked_windows_on_receiver_block_both_paths(tmp_path, raw):
    pack = inputs()[0]["pack"]
    record_holdout_lock(
        tmp_path,
        HoldoutLockKey(pack["id"], "kraken", "BTCUSD", "1h"),
        holdout_from_ms=NOW - 10,
        holdout_to_ms=NOW + 1000,
        locked_at="2026-12-13T00:00:00Z",
        job_id="x",
        run_id=None,
    )
    with pytest.raises(LockedHoldoutOverlap):
        transfer.verify(tmp_path, raw, inputs())
    with pytest.raises(LockedHoldoutOverlap):
        transfer.rerun(tmp_path, raw, inputs(), 0)


def test_written_draft_and_explicit_verify_in_other_home(tmp_path):
    cases = tmp_path / "cases.json"
    draft = tmp_path / "transfer.json"
    cases.write_bytes(manifest.canonical(inputs()))
    data = cases.read_bytes()
    response = transfer.operate(tmp_path / "source", "export", cases=data)
    assert response["status"] == "draft"
    draft.write_bytes(response["document"].encode())
    first = draft.read_bytes()
    home = tmp_path / "fresh"
    with pytest.raises(ValueError):
        transfer.operate(home, "export", draft=first, cases=data)
    assert draft.read_bytes() == first
    assert transfer.operate(home, "inspect", draft=first)["status"] == "draft"
    assert transfer.operate(home, "verify", draft=first, cases=data)["status"] == "verified"
    assert transfer.operate(home, "rerun", draft=first, cases=data, index=0)["status"] == "decision_reproduced"
    cases.write_bytes(b'[{"pack":1,"pack":2}]')
    with pytest.raises(ValueError):
        transfer.operate(home, "verify", draft=first, cases=cases.read_bytes())
    assert draft.read_bytes() == first
    assert not (home / "ops.sqlite").exists()


def test_aggregate_tampering_never_looks_like_a_verified_study(tmp_path, raw):
    draft = json.loads(raw)
    draft["study_sha256"] = "0" * 64
    forged = reseal(draft)
    assert transfer.verify(tmp_path, forged, inputs())["reason"] == "study_sha256"
    assert transfer.rerun(tmp_path, forged, inputs(), 0)["status"] == "decision_reproduced"


def test_unavailable_or_withheld_remains_explicit_at_destination(tmp_path, raw, monkeypatch):
    from krellbot.application.forecasts import ForecastRegistry

    item = inputs()[0]
    monkeypatch.setattr(ForecastRegistry, "rows", lambda _: [{**item["pack"]["market"], "outcome": "withheld"}])
    with pytest.raises(ValueError):
        transfer.verify(tmp_path, raw, inputs())
    with pytest.raises(ValueError):
        transfer.rerun(tmp_path, raw, inputs(), 0)
