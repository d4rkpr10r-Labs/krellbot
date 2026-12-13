"""All strategy siblings must be safe before portable export."""

import json

import pytest

from krellbot.application import strategy_bundle as bundles
from krellbot.application.strategy import StrategyDraftService
from tests.test_joint_pack import example
from tests.test_recurring_spot_orders import plan


@pytest.mark.parametrize("kind", ["joint", "spot_plan"])
@pytest.mark.parametrize("sibling", ["malformed", "event", "private_spot"])
def test_no_private_sibling_can_bypass_bundle_export(home, kind, sibling):
    joint, _ = example()
    spot = {**plan(), "id": joint["id"]}
    event = joint["event_contract"]
    source = joint if kind == "joint" else spot
    bad = {
        "malformed": {**spot, "schema_version": "1.1", "private_notes": "DEMO"},
        "event": {**event, "forecast": {**event["forecast"], "source": "/home/demo/private.json"}},
        "private_spot": {**spot, "schema_version": 1, "origin": "token=DEMO"},
    }[sibling]
    if sibling == "private_spot":
        del bad["execution"]
    drafts = StrategyDraftService(home)
    for pack in (source, bad):
        drafts.create(pack)
    with pytest.raises(bundles.BundleRefused):
        bundles.export_bundle(home, source["id"], jobs=None)


def _versions():
    joint, _ = example()
    return [plan(), joint["event_contract"], joint]


@pytest.mark.parametrize("pack", _versions())
def test_each_version_requires_revalidation_in_an_empty_home(home, pack):
    store = StrategyDraftService(home)
    revision = store.create(pack)["revision_id"]
    assert store.validate(revision)["state"] == "validated"
    raw = bundles.export_bundle(home, pack["id"], jobs=None)
    assert json.loads(raw)["receipts"] == []
    target = home / "target"
    observed = bundles.dry_run(target, raw)
    assert observed["counts"]["create"] == 1
    bundles.commit(target, raw, plan_sha256=observed["plan_sha256"])
    received = StrategyDraftService(target).get(revision)
    assert received["pack"] == pack and received["state"] == "draft" and not received["runnable"]
    assert store.get(revision)["state"] == "validated"
    assert not (target / "ops.sqlite").exists()


@pytest.mark.parametrize("pack", _versions())
def test_download_checks_exact_validated_canonical_bytes_after_authentication(home, pack):
    from tests.test_strategy_bundle_round_trip import _bootstrap_session, _build_app, _call, _headers, _refused_headers

    app = _build_app(home)
    auth = _bootstrap_session(app)
    service = StrategyDraftService(home)
    revision = service.create(pack)["revision_id"]
    path = f"/api/v1/strategies/drafts/{revision}/download"

    def read():
        return _call(app, "GET", path, _headers(*auth))

    assert read()[0] == 409
    service.validate(revision)
    assert read()[0] == 200 and read()[2] == service.canonical_bytes(revision)
    for attempt in ("no_session", "wrong_origin", "wrong_host"):
        assert _call(app, "GET", path, _refused_headers(attempt, *auth))[0] == 403
    service.revision_path(revision).write_bytes(service.canonical_bytes(revision) + b" ")
    assert read()[0] == 409


def test_private_receipt_cannot_borrow_a_revision_identity(home):
    from tests.test_strategy_bundle_round_trip import _fixture_pack, _receipt, _StoredResults

    pack = _fixture_pack()
    StrategyDraftService(home).create(pack)
    receipt = {**_receipt(pack), "private_notes": "DEMO"}
    with pytest.raises(bundles.BundleRefused):
        bundles.export_bundle(home, pack["id"], jobs=_StoredResults([{"receipt": receipt}]))


def test_no_other_format_claims_a_spot_receipt_when_all_own_the_same_id(home):
    versions = [{**pack, "id": "example"} for pack in _versions()]
    store = StrategyDraftService(home)
    revisions = [store.create(pack)["revision_id"] for pack in versions]
    for revision, kind, runnable in zip(
        revisions, ["spot_plan", "event_contract", "joint"], [True, False, False], strict=True
    ):
        summary = store.validate(revision)
        assert summary["pack_format"] == kind
        assert summary["runnable"] is runnable
    target = home / "target"
    raw = bundles.export_bundle(home, "example", jobs=None)
    review = bundles.dry_run(target, raw)
    assert review["counts"]["create"] == 3
    bundles.commit(target, raw, plan_sha256=review["plan_sha256"])
    received = StrategyDraftService(target)
    assert all(received.get(revision)["state"] == "draft" for revision in revisions)
    assert all(not received.get(revision)["runnable"] for revision in revisions)
    received.validate(revisions[0])
    assert not any(received.get(r)["runnable"] for r in revisions[1:])
    again = bundles.dry_run(target, raw)
    bundles.commit(target, raw, plan_sha256=again["plan_sha256"])
    assert received.get(revisions[0])["state"] == "validated"
    assert not (target / "ops.sqlite").exists()


def test_sibling_created_at_cannot_carry_local_paths(home):
    pack = plan()
    store = StrategyDraftService(home)
    revision = store.create(pack)["revision_id"]
    metadata = store.revision_path(revision).with_suffix(".meta.json")
    altered = {**json.loads(metadata.read_bytes()), "created_at": "/home/demo/private.csv"}
    metadata.write_text(json.dumps(altered), encoding="utf-8")
    with pytest.raises(bundles.BundleRefused):
        bundles.export_bundle(home, pack["id"], jobs=None)


@pytest.mark.parametrize("field", ["source", "input_version"])
def test_untrusted_event_import_refuses_private_content_without_printing_it(home, field):
    from tests.test_strategy_bundle_round_trip import _body, _bundle, _revision

    event = example()[0]["event_contract"]
    event["forecast"][field] = "/home/demo/private.csv"
    raw = _body(_bundle([_revision(event)], strategy_id=event["id"]))
    report = bundles.dry_run(home, raw)
    assert report["counts"]["create"] == 0 and "private.csv" not in json.dumps(report)
    assert StrategyDraftService(home).list_owned_summaries() == []
