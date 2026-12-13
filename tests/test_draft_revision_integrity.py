"""A draft filename cannot authorize a different saved decision."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from krellbot.agent.core import _arm_request
from krellbot.agent.tools_research import _revision_bytes
from krellbot.api.jobs import JobManager
from krellbot.application import research_portfolio as portfolios
from krellbot.application import strategy_bundle as bundles
from krellbot.application.research import ResearchService
from krellbot.application.strategy import DraftNotRunnable, RevisionNotFound, StrategyDraftService
from tests.test_joint_pack import example
from tests.test_ns08_strategy_drafts import (
    _arm_by_rev,
    _bootstrap_via_test,
    _build_app,
    _post_draft,
    _put_draft,
    _valid_pack_dict,
    _validate_draft,
)
from tests.test_recurring_spot_orders import plan


def _versions():
    joint, _ = example()
    return [_valid_pack_dict(), plan(), joint["event_contract"], joint]


def _change(path, change):
    meta = path.with_suffix(".meta.json")
    if change == "bytes":
        path.write_bytes(path.read_bytes() + b" ")
    else:
        altered = {**json.loads(meta.read_bytes()), change: "0" * 64}
        meta.write_text(json.dumps(altered), encoding="utf-8")
    return {p: p.read_bytes() for p in (path, meta)}


@pytest.mark.parametrize("pack", _versions())
@pytest.mark.parametrize("change", ["bytes", "revision_id", "strategy_id"])
def test_changed_revision_never_counts_as_a_usable_duplicate_or_keeps_validation(home, pack, change):
    store = StrategyDraftService(home)
    revision = store.create(pack)["revision_id"]
    saved = store.validate(revision)
    assert saved["state"] == "validated"
    source = bundles.export_bundle(home, pack["id"], jobs=None)
    review = bundles.dry_run(home, source)
    assert review["counts"]["exists"] == 1
    assert store.create(pack)["outcome"] == "existing"
    assert store.get(revision) == saved

    before = _change(store.revision_path(revision), change)
    assert store.get(revision) is None
    assert not store.is_runnable(revision)
    assert store.list_owned_summaries() == []
    for operation in (store.validate, store.mark_deployed, store.pack_for_arm):
        with pytest.raises(RevisionNotFound):
            operation(revision)
    with pytest.raises(ValueError):
        store.create(pack)
    with pytest.raises(bundles.BundleRefused):
        bundles.validated_bytes(home, revision)
    with pytest.raises(bundles.BundleRefused):
        bundles.export_bundle(home, pack["id"], jobs=None)
    changed = bundles.dry_run(home, source)
    assert changed["counts"]["left_out"] == 1
    assert changed["revisions"][0]["reason"] == "not_usable_here"
    with pytest.raises(bundles.BundleRefused, match="plan_changed"):
        bundles.commit(home, source, plan_sha256=review["plan_sha256"])
    assert {p: p.read_bytes() for p in before} == before


def test_authenticated_draft_commands_cannot_reuse_a_changed_parent_or_rewrite_its_metadata(home):
    app = _build_app(home)
    auth = _bootstrap_via_test(app)
    store = StrategyDraftService(home)
    revision = store.create(plan())["revision_id"]
    assert _validate_draft(app, *auth, revision)[0] == 200
    path = store.revision_path(revision)
    replacement = plan(amount="15")
    path.write_bytes(json.dumps(replacement, sort_keys=True, separators=(",", ":")).encode())
    meta = path.with_suffix(".meta.json")
    before = meta.read_bytes()
    assert _validate_draft(app, *auth, revision)[0] == 404
    assert _put_draft(app, *auth, revision, replacement)[0] == 404
    assert _post_draft(app, *auth, plan())[0] == 400
    assert meta.read_bytes() == before
    assert not (home / "config.json").exists()


@pytest.mark.parametrize("pack", [_valid_pack_dict(), plan()])
def test_positive_flag_on_an_unvalidated_import_cannot_authorize_arm(home, pack):
    store = StrategyDraftService(home)
    revision = store.create(pack)["revision_id"]
    meta = store.revision_path(revision).with_suffix(".meta.json")
    meta.write_text(json.dumps({**json.loads(meta.read_bytes()), "runnable": True}), encoding="utf-8")
    assert not store.get(revision)["runnable"]
    assert not store.list_owned_summaries()[0]["runnable"]
    with pytest.raises(DraftNotRunnable):
        store.pack_for_arm(revision)
    assert store.validate(revision)["runnable"]


def test_invalid_sibling_cannot_disappear_from_bundle_review(home):
    store = StrategyDraftService(home)
    old = store.create(plan())["revision_id"]
    new = store.edit(old, plan(amount="15"))["revision_id"]
    _change(store.revision_path(old), "revision_id")
    assert [row["revision_id"] for row in store.list_owned_summaries()] == [new]
    with pytest.raises(bundles.BundleRefused):
        bundles.export_bundle(home, plan()["id"], jobs=None)


@pytest.mark.parametrize("change", ["bytes", "revision_id"])
def test_jobs_agent_and_portfolio_never_score_changed_bytes_under_an_old_revision_id(home, change):
    store = StrategyDraftService(home)
    revision = store.create(_valid_pack_dict())["revision_id"]
    path = store.revision_path(revision)
    manager = JobManager(home=home)
    ctx = SimpleNamespace(home=home, clock=lambda: 1)
    item = {"revision_id": revision}
    assert manager._research_request(item, {})[1] is None
    assert _revision_bytes(ctx, "backtest", revision) == path.read_bytes()
    assert portfolios._identify(home, 1, item, [{}])["pack_id"] == "trend-follow"
    _change(path, change)
    assert manager._research_request(item, {})[1]["code"] == "not_found"
    assert _revision_bytes(ctx, "backtest", revision)["ok"] is False
    with pytest.raises(portfolios.PortfolioRequestRefused) as refused:
        portfolios._identify(home, 1, item, [{}])
    assert refused.value.code == portfolios.CODE_REVISION_NOT_FOUND


def test_a_local_unvalidated_sibling_cannot_skip_the_import_lint(home):
    from tests.test_strategy_bundle_round_trip import _body, _bundle, _receipt, _revision

    invalid = plan()
    invalid["entry"] = ["close", ">", "ghost"]
    store = StrategyDraftService(home)
    draft = store.create(invalid)
    raw = _body(_bundle([_revision(invalid)], [{"receipt": _receipt(invalid)}], strategy_id=invalid["id"]))
    review = bundles.dry_run(home, raw)
    assert review["revisions"][0]["reason"] == "lint_failed"
    assert review["receipts"][0]["reason"] == "revision_left_out"
    assert store.get(draft["revision_id"])["state"] == "draft"


@pytest.mark.parametrize("action", ["single", "grid"])
def test_a_new_file_after_job_resolution_never_replaces_the_scored_snapshot(home, monkeypatch, action):
    store = StrategyDraftService(home)
    original = _valid_pack_dict()
    revision = store.create(original)["revision_id"]
    manager = JobManager(home=home)
    prepare = manager._research_request

    def switch_after_resolution(payload, identity):
        request, refused = prepare(payload, identity)
        path = store.revision_path(revision)
        path.write_text(json.dumps({**original, "label": "replacement"}), encoding="utf-8")
        return request, refused

    monkeypatch.setattr(manager, "_research_request", switch_after_resolution)
    data = Path(__file__).parent / "fixtures" / "candles" / "kraken_SUIUSD_1h_sample.csv"
    payload = {"revision_id": revision, "dataset_csv": str(data), "venue": "kraken"}
    if action == "single":
        request, refused = manager._research_request(payload, {})
        assert refused is None
        outcome = ResearchService(home).run_with_cost_reruns(request)
        assert outcome.ok and outcome.legacy_receipt["pack_sha256"] == revision
    else:
        setup, refused = manager._grid_setup(payload, lambda *_: None, manager._sweep_failed)
        assert refused is None and setup.pack == original


@pytest.mark.parametrize("channel", ["workstation", "agent"])
def test_a_new_file_after_arm_resolution_never_replaces_the_approved_bytes(home, monkeypatch, channel):
    store = StrategyDraftService(home)
    pack = _valid_pack_dict()
    revision = store.create(pack)["revision_id"]
    assert store.validate(revision)["runnable"]
    raw = store.canonical_bytes(revision)
    resolve = StrategyDraftService.pack_for_arm

    def switch_after_check(service, ref):
        path, checked = resolve(service, ref)
        path.write_text(json.dumps({**pack, "label": "replacement"}), encoding="utf-8")
        return path, checked

    monkeypatch.setattr(StrategyDraftService, "pack_for_arm", switch_after_check)
    if channel == "workstation":
        app = _build_app(home)
        status, reply = _arm_by_rev(app, *_bootstrap_via_test(app), revision)
        assert status == 200 and json.loads(reply)["ok"]
        armed = json.loads((home / "config.json").read_bytes())["armed"][0]
        assert armed["pack_sha256"] == revision and Path(armed["pack_path"]).read_bytes() == raw
    else:
        ctx = SimpleNamespace(home=home, clock=lambda: 1)
        prepared = _arm_request(ctx, {"venue": "kraken", "revision_id": revision})
        assert prepared.pack_bytes == raw


def test_duplicate_metadata_keys_do_not_hide_a_changed_binding(home):
    store = StrategyDraftService(home)
    revision = store.create(plan())["revision_id"]
    assert store.validate(revision)["runnable"]
    path = store.revision_path(revision).with_suffix(".meta.json")
    path.write_bytes(b'{"revision_id":"another",' + path.read_bytes()[1:])
    assert store.get(revision) is None
    assert not store.is_runnable(revision)
