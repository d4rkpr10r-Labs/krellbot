"""Direct edits must reject ambiguous strategy fields before creating a draft."""

import json

import pytest

from krellbot.application import strategy_bundle as bundles
from krellbot.application.strategy import StrategyDraftService
from tests.test_joint_pack import example
from tests.test_paper_plan_examples import examples
from tests.test_strategy_bundle_round_trip import _bootstrap_session, _build_app, _call, _headers


def _inputs():
    joint, _ = example()
    return [examples()["recurring"], joint["event_contract"], joint]


@pytest.mark.parametrize("pack", _inputs())
@pytest.mark.parametrize("method", ["POST", "PUT"])
def test_repeated_fields_never_create_or_edit_a_revision(home, pack, method):
    app = _build_app(home)
    auth = _bootstrap_session(app)
    store = StrategyDraftService(home)
    route = "/api/v1/strategies/drafts"
    if method == "PUT":
        rev = store.create(pack)["revision_id"]
        route += "/" + rev
    before = store.list_owned_summaries()
    text = json.dumps({"pack": pack})
    field = '"max_account_pct"' if pack["schema_version"] == 1.1 else '"max_loss"'
    duplicate = field.replace("a", r"\u0061")
    raw = text.replace(field + ":", duplicate + ': "PRIVATE", ' + field + ":").encode()
    assert b"PRIVATE" in raw
    status, _, reply = _call(app, method, route, _headers(*auth, body=raw), raw)
    assert status == 400 and b"PRIVATE" not in reply
    assert store.list_owned_summaries() == before
    assert not (home / "config.json").exists()


def test_all_shipped_plans_export_exactly_and_arrive_as_unvalidated_drafts(home):
    source = StrategyDraftService(home)
    receiver = StrategyDraftService(home / "fresh")
    for pack in examples().values():
        revision = source.create(pack)["revision_id"]
        assert source.validate(revision)["state"] == "validated"
        assert json.loads(bundles.validated_bytes(home, revision)) == pack
        raw = bundles.export_bundle(home, pack["id"], jobs=None)
        review = bundles.dry_run(receiver.home, raw)
        assert review["counts"]["create"] == 1
        bundles.commit(receiver.home, raw, plan_sha256=review["plan_sha256"])
        imported = receiver.get(revision)
        assert imported["pack"] == pack and imported["state"] == "draft" and not imported["runnable"]
        assert not (receiver.home / "config.json").exists()
