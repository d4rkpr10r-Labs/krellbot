"""Session-gated raw study bytes and decision-bound workstation actions."""

import json

import pytest

from krellbot.application import study_transfer
from krellbot.research.experiment_manifest import canonical
from tests.test_markets_read_api import call, session
from tests.test_ns06_api import _build_app
from tests.test_study_transfer import inputs, reseal


def workstation(home):
    app = _build_app(home)
    headers = session(app)

    def request(action, draft=b"", cases=b"", index=None, *, csrf=True, header=None):
        info = {"draft_size": len(draft)}
        if index is not None:
            info["index"] = index
        body = (canonical(info) if header is None else header) + b"\n" + draft + cases
        h = headers if csrf else headers[:-1]
        return call(
            app,
            "/api/v1/prediction-study/" + action,
            [*h, ("Content-Type", "application/octet-stream"), ("Content-Length", str(len(body)))],
            "POST",
            body,
        )

    return request


def test_user_chosen_inputs_verify_in_one_home_and_detect_tampering_in_another(tmp_path):
    cases = canonical(inputs())
    first = workstation(tmp_path / "first")
    second = workstation(tmp_path / "second")
    assert first("export", cases=cases, csrf=False)[0] == 403
    status, headers, result = first("export", cases=cases)
    assert status == 200 and "no-store" in str(headers)
    assert result["status"] == "draft" and result["count"] == 2
    assert "secret_token" not in str(result) and "/home/" not in str(result)
    draft = result.pop("document").encode()
    assert second("inspect", draft)[2] == result
    assert second("verify", draft, cases, csrf=False)[0] == 403
    assert second("verify", draft, cases)[2] == {
        "status": "verified",
        "study_sha256": result["study_sha256"],
        "fills": 1,
        "skips": 1,
    }
    forged = json.loads(draft)
    forged["decisions"][1]["executions"]["spot"]["skip"] = "stale_close"
    changed = reseal(forged)
    assert second("verify", changed, cases)[2] == {
        "status": "mismatch",
        "index": 1,
        "alternative": "spot",
        "reason": "skip",
        "step": None,
    }
    replay = second("rerun", changed, cases, 1)[2]
    assert replay["status"] == "mismatch" and replay["index"] == 1
    assert replay["draft"]["executions"]["spot"]["skip"] == "stale_close"
    assert replay["actual"]["executions"]["spot"]["skip"] == "no_available_close"
    assert second("rerun", changed, cases, 0)[2]["status"] == "decision_reproduced"
    for root in (tmp_path / "first", tmp_path / "second"):
        assert not (root / "ops.sqlite").exists() and not (root / "drafts").exists()


def test_inert_inspection_and_malformed_framing_do_not_run_a_study(tmp_path, monkeypatch):
    request = workstation(tmp_path)
    cases = canonical(inputs())
    draft = study_transfer.export(tmp_path, inputs())
    monkeypatch.setattr(study_transfer, "study", lambda *args: pytest.fail("unexpected execution"))
    assert request("inspect", draft)[2]["status"] == "draft"
    for header in (
        b'{"draft_size":0,"draft_size":1}',
        b'{"draft_size":false}',
        b'{"draft_size":-1}',
        b'{"draft_size":1,"action":"export"}',
        b'{"draft_size":67108865}',
        b" " * 1025,
    ):
        assert request("inspect", draft, header=header)[0] == 400
    for args in (
        ("inspect", draft, cases),
        ("verify", draft),
        ("rerun", draft, cases, True),
        ("verify", draft, cases, 0),
        ("export", draft, cases),
        ("arm", draft, cases),
        ("export", b"", b'[{"pack":{},"pack":{}}]'),
        ("inspect", draft[:-1]),
    ):
        assert request(*args)[0] == 400
