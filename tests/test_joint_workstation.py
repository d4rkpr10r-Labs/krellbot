"""Untrusted v3 pack inspection has no authority. Replay uses the exact stored draft."""

import json

import pytest

from krellbot.application import live_gate
from krellbot.application.strategy import StrategyDraftService
from krellbot.research.experiment_manifest import digest
from tests.test_joint_pack import example
from tests.test_markets_read_api import call, session
from tests.test_ns06_api import _build_app


@pytest.fixture
def post(tmp_path):
    app = _build_app(tmp_path)
    headers = session(app)

    def submit(action, payload, *, csrf=True):
        raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        h = headers if csrf else headers[:-1]
        return call(
            app,
            "/api/v1/prediction-joint/" + action,
            [*h, ("Content-Type", "application/json"), ("Content-Length", str(len(raw)))],
            "POST",
            raw,
        )

    return submit


def test_draft_lint_explicit_save_and_isolated_paper_under_freeze(tmp_path, post):
    pack, inputs = example()
    revision = digest(pack)
    assert post("inspect", {"pack": pack}, csrf=False)[0] == 403
    status, headers, row = post("inspect", {"pack": pack})
    assert status == 200 and "no-store" in str(headers) and row["revision_id"] == revision
    assert row["status"] == "inspected" and row["market_id"] == "KXBTC-TEST"
    assert row["prior_yes"] == "0.50" and row["cutoff_ms"] == pack["spot_input"]["cutoff_ms"]
    assert not (tmp_path / "drafts").exists()
    assert post("import", {"pack": pack, "revision_id": "0" * 64})[0] == 409
    assert post("replay", {"inputs": inputs, "revision_id": revision})[0] == 409
    assert post("import", {"pack": pack, "revision_id": revision}, csrf=False)[0] == 403
    assert not (tmp_path / "drafts").exists()
    for _ in range(2):
        status, _, result = post("import", {"pack": pack, "revision_id": revision})
        assert status == 200 and result == {"status": "saved", "revision_id": revision, "state": "draft"}
    store = StrategyDraftService(tmp_path)
    assert store.get(revision)["state"] == "draft" and not store.get(revision)["runnable"]
    live_gate.engage_kill(tmp_path, reason="private", now=7)
    body = {"inputs": inputs, "revision_id": revision}
    assert post("replay", body, csrf=False)[0] == 403
    status, _, receipt = post("replay", body)
    assert status == 200 and receipt["pack_sha256"] == revision and receipt["probability_yes"] == "0.55"
    assert [r["status"] for r in receipt["paper"]["sequence"]] == ["waiting", "filled", "settled"]
    assert receipt["paper"]["sequence"][1]["fills"][0]["fee"] == "0.035"
    assert post("replay", body)[2] == receipt
    inputs["spot"]["candles"] = []
    assert post("replay", body)[2]["paper"] == {"skip": "no_available_close", "sequence": []}
    assert store.get(revision)["state"] == "draft" and live_gate.kill_state(tmp_path).engaged
    assert not (tmp_path / "ops.sqlite").exists()


@pytest.mark.parametrize("invalid", ["duplicate", "different", "extra"])
def test_replay_refuses_changed_saved_bytes(tmp_path, post, invalid):
    pack, inputs = example()
    revision = StrategyDraftService(tmp_path).create(pack)["revision_id"]
    path = StrategyDraftService(tmp_path).revision_path(revision)
    raw = path.read_bytes()
    if invalid == "duplicate":
        raw = b'{"schema_version":1,' + raw[1:]
    elif invalid == "different":
        raw = raw.replace(b'"0.50"', b'"0.15"')
    else:
        raw += b" "
    path.write_bytes(raw)
    assert post("replay", {"revision_id": revision, "inputs": inputs})[0] == 409


def test_rejects_repeated_fields_oversized_unknown_and_unsafe_inputs(post, tmp_path):
    pack, inputs = example()
    raw = json.dumps({"pack": pack}).encode()
    assert post("inspect", b'{"pack":{},' + raw[1:])[0] == 400
    assert post("inspect", b" " * 70000 + raw)[0] == 413
    assert post("inspect", {"pack": pack, "arm": True})[0] == 400
    assert post("replay", {"inputs": inputs, "revision_id": "../private"})[0] == 400
    assert post("import", {"pack": pack, "revision_id": digest(pack), "live": True})[0] == 400
    pack["spot_input"]["reference"] = "api_key=private"
    status, _, reply = post("inspect", {"pack": pack})
    assert status == 400 and "private" not in str(reply)
    assert not (tmp_path / "drafts").exists()


def test_orphan_revision_never_counts_as_an_owned_draft(tmp_path, post):
    pack, inputs = example()
    store = StrategyDraftService(tmp_path)
    revision = store.create(pack)["revision_id"]
    store.revision_path(revision).with_suffix(".meta.json").unlink()
    assert post("replay", {"revision_id": revision, "inputs": inputs})[0] == 409


def test_saving_an_existing_validated_revision_preserves_its_actual_state(tmp_path, post):
    pack, _ = example()
    store = StrategyDraftService(tmp_path)
    revision = store.create(pack)["revision_id"]
    store.validate(revision)
    status, _, reply = post("import", {"pack": pack, "revision_id": revision})
    assert status == 200 and reply["state"] == "validated"
    assert store.get(revision)["state"] == "validated"
