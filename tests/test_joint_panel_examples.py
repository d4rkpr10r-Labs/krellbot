"""The joint paper panel's example answers are exactly what the workstation answers, so the page cannot drift.

They are the documented joint pack and inputs (docs/examples/joint) inspected, saved and replayed through the real
routes, with the states and refusals the page must handle. A receipt names the engine release, so its `engine` and the
digests that cover it, `study_sha256` and `receipt_sha256`, change with every release and are compared by form only.
When an answer changes on purpose, write the file again from the repository root:
``PYTHONPATH=src:. python -c "from tests.test_joint_panel_examples import save; save()"``
"""

import json
import re
import tempfile
from copy import deepcopy
from pathlib import Path

from krellbot.application.strategy import StrategyDraftService
from krellbot.research.holdout_locks import HoldoutLockKey, holdout_locks_path, record_holdout_lock
from tests.test_btc_events import NOW
from tests.test_joint_paper_replay import example, shown_by_decision
from tests.test_joint_workstation import post
from tests.test_markets_read_api import session
from tests.test_ns06_api import _build_app

EXAMPLES = Path(__file__).parents[1] / "frontend/src/features/markets/jointExamples.json"
RECEIPTS = ("replay", "skipped", "too_late", "blocked")
# The parts of a receipt that name the engine release.
RELEASE = ("engine", "study_sha256", "receipt_sha256")


def answer(result):
    status, _, body = result
    return body if status == 200 else {"status": status, "body": body}


def answers(home):
    app = _build_app(home)
    headers = session(app)
    pack, inputs = example()

    def keep(joint):
        """Inspect ``joint``, then save the revision the inspection named, as the panel does."""
        inspected = answer(post(app, headers, "inspect", {"pack": joint}))
        return inspected, answer(post(app, headers, "import", {"revision_id": inspected["revision_id"], "pack": joint}))

    def replay(revision, data):
        return answer(post(app, headers, "replay", {"revision_id": revision, "inputs": data}))

    found = {}
    found["inspect"], found["saved"] = keep(pack)
    revision = found["inspect"]["revision_id"]
    found["replay"] = replay(revision, inputs)
    late = deepcopy(inputs)
    late["spot"]["candles"] = []
    found["skipped"] = replay(revision, late)
    # A pack whose decision comes after the outcome was shown is a revision of its own.
    shown, data = shown_by_decision(pack, inputs, "result", "yes")
    found["too_late_inspect"], found["too_late_saved"] = keep(shown)
    found["too_late"] = replay(found["too_late_inspect"]["revision_id"], data)
    found["pack_changed"] = answer(post(app, headers, "import", {"revision_id": "0" * 64, "pack": pack}))
    found["not_saved"] = replay("0" * 64, inputs)
    found["invalid_inputs"] = replay(revision, {"recording": inputs["recording"]})
    StrategyDraftService(home).validate(revision)
    found["validated"] = keep(pack)[1]
    record_holdout_lock(
        home,
        HoldoutLockKey(pack["id"], "kraken", "BTCUSD", "1h"),
        holdout_from_ms=NOW - 10,
        holdout_to_ms=NOW + 1000,
        locked_at="2026-12-13T00:00:00Z",
        job_id="example",
        run_id=None,
    )
    found["blocked"] = replay(revision, inputs)
    holdout_locks_path(home).write_text("{", encoding="utf-8")
    found["unavailable"] = replay(revision, inputs)
    # A saved copy whose details file is damaged, as after a crash: saving again and replaying both refuse it.
    StrategyDraftService(home).revision_path(revision).with_suffix(".meta.json").write_text("{", encoding="utf-8")
    found["damaged"] = answer(post(app, headers, "import", {"revision_id": revision, "pack": pack}))
    assert replay(revision, inputs) == found["damaged"]
    # A details file the system cannot read, here a directory in its place: both routes answer that files are unavailable.
    details = StrategyDraftService(home).revision_path(revision).with_suffix(".meta.json")
    details.unlink()
    details.mkdir()
    found["files_unavailable"] = answer(post(app, headers, "import", {"revision_id": revision, "pack": pack}))
    assert replay(revision, inputs) == found["files_unavailable"]
    return found


def _without_release(found):
    return {key: {k: v for k, v in value.items() if k not in RELEASE} for key, value in found.items()}


def save():
    with tempfile.TemporaryDirectory() as home:
        found = answers(Path(home))
    EXAMPLES.write_text(json.dumps(found, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def test_panel_examples_are_the_workstations_own_answers(tmp_path):
    found = answers(tmp_path)
    # The states the page must handle, so a regenerated file still covers each.
    assert (found["saved"]["state"], found["validated"]["state"]) == ("draft", "validated")
    # Each receipt belongs to the revision that was inspected and saved, which the page checks.
    for inspected, saved, receipt in (
        ("inspect", "saved", "replay"),
        ("too_late_inspect", "too_late_saved", "too_late"),
    ):
        assert found[receipt]["pack_sha256"] == found[inspected]["revision_id"] == found[saved]["revision_id"]
    assert [found[key]["paper"]["status"] for key in RECEIPTS] == ["ran", "skipped", "ran", "blocked"]
    assert [found[key]["label"] for key in RECEIPTS] == [
        None,
        {"effect": "skipped", "reason": "no_available_close"},
        {"effect": "too_late", "reason": "outcome_known"},
        {"effect": "blocked", "reason": "holdout_overlap"},
    ]
    refusals = ("pack_changed", "not_saved", "damaged", "invalid_inputs", "unavailable", "files_unavailable")
    assert [(found[key]["status"], found[key]["body"]["error"]["code"]) for key in refusals] == [
        (409, "joint_pack_changed"),
        (409, "joint_revision_not_saved"),
        (409, "joint_revision_damaged"),
        (400, "invalid_joint_inputs"),
        (503, "holdout_locks_unreadable"),
        (503, "joint_files_unavailable"),
    ]
    kept = json.loads(EXAMPLES.read_text(encoding="utf-8"))
    assert _without_release(kept) == _without_release(found)
    for key in RECEIPTS:
        assert set(kept[key]["engine"]) == {"uv_lock_sha256", "version"}
        assert all(re.fullmatch("[0-9a-f]{64}", kept[key][name]) for name in ("study_sha256", "receipt_sha256"))
