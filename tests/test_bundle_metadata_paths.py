"""A portable pack can retain trading symbols and public URLs without exposing local paths."""

import json

import pytest

from krellbot.application import strategy_bundle as bundles
from krellbot.application.strategy import StrategyDraftService
from krellbot.pack import lint
from tests.test_joint_pack_format import example
from tests.test_recurring_spot_orders import plan
from tests.test_strategy_bundle_round_trip import _body, _bundle, _revision


@pytest.mark.parametrize(
    "label",
    [
        "csv:/home/demo/private.csv",
        r"[C:\Users\demo\private.csv]",
        "source:D:/demo/private.csv",
        r"folder:\\server\share\private.csv",
        "[//server/share/private.csv]",
        "origin:{/Users/demo/private.csv}",
        "data|/mnt/private.csv",
        "copy ‘/tmp/private.csv’",
        "origin:“~/private.csv”",
        "csv_/home/demo/private.csv",
        r"data_\\server\share\private.csv",
        'local "/opt/private.csv"',
        "local\u00a0/var/private.csv",
        "file:///tmp/private.csv",
        "source:https://public.example/data?q=/home/demo/private.csv",
    ],
)
def test_spot_plan_rejects_embedded_paths_without_echoing_them(label):
    errors = lint.check_document({**plan(), "label": label})
    assert any(e["field"] == "label" for e in errors)
    assert "private.csv" not in json.dumps(errors)


@pytest.mark.parametrize(
    "source",
    [
        "https://demo:fixture@public.example/data",
        "HTTP://demo@public.example/",
        "see (https://demo%3Afixture@public.example/)",
    ],
)
def test_source_with_embedded_userinfo_cannot_leave_the_home(home, source):
    pack = example()[0]["event_contract"]
    pack["forecast"]["source"] = source
    store = StrategyDraftService(home)
    revision = store.create(pack)["revision_id"]
    assert store.validate(revision)["state"] == "validated"
    with pytest.raises(bundles.BundleRefused):
        bundles.revision_download(home, revision)
    raw = _body(_bundle([_revision(pack)], strategy_id=pack["id"]))
    assert bundles.dry_run(home / "other", raw)["counts"]["create"] == 0


@pytest.mark.parametrize("kind", ["spot", "event"])
@pytest.mark.parametrize(
    "source",
    [
        "path:/home/demo/private.csv",
        r"[C:\Users\demo\private.csv]",
        r"data_\\server\share\private.csv",
        "data_//server/share/private.csv",
    ],
)
def test_both_export_paths_and_draft_preview_refuse_local_paths(home, kind, source):
    if kind == "spot":
        pack = {**plan(), "schema_version": 1, "origin": source}
        del pack["execution"]
    else:
        pack = example()[0]["event_contract"]
        pack["forecast"]["source"] = source
    store = StrategyDraftService(home)
    revision = store.create(pack)["revision_id"]
    assert store.validate(revision)["state"] == "validated"
    with pytest.raises(bundles.BundleRefused):
        bundles.revision_download(home, revision)
    with pytest.raises(bundles.BundleRefused):
        bundles.export_bundle(home, pack["id"], jobs=None)
    raw = _body(_bundle([_revision(pack)], strategy_id=pack["id"]))
    result = bundles.dry_run(home / "other", raw)
    assert result["counts"]["create"] == 0 and "private.csv" not in json.dumps(result)


@pytest.mark.parametrize(
    "label",
    [
        "BTC/USD",
        "ETH/USDT · RSI 50/100",
        "https://public.example/markets/BTC/USD",
        "Docs: https://example.org/a?c=d",
        "HTTP://public.example/users/@sample",
        "https://public.example/data?owner=demo@example.org",
        "Δ 12% — [A:B]",
    ],
)
def test_public_metadata_keeps_exact_bytes_and_digest(home, label):
    pack = {**plan(), "label": label}
    assert not lint.check_document(pack)
    store = StrategyDraftService(home)
    revision = store.create(pack)["revision_id"]
    assert store.validate(revision)["state"] == "validated"
    assert bundles.revision_download(home, revision) == store.canonical_bytes(revision)
    raw = bundles.export_bundle(home, pack["id"], jobs=None)
    assert bundles.dry_run(home / "other", raw)["counts"]["create"] == 1
