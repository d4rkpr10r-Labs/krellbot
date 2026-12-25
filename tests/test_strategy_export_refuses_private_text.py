"""A strategy file never carries a local path, a credential or a private note.

Export reads every revision saved under the strategy's id, whatever its format, lint result or state, with the date
each was saved and the research results that travel with them. When any string or field name in them holds a local
path, a credential or a private note, the whole export is refused with fixed words that repeat none of it. Ordinary
text, such as a label with a slash between numbers or "Token:" in prose, still exports, and so does every revision
the export carried before. Every pack below is a synthetic fixture or a documented example, and every receipt a
hand-made stand-in, never market performance.
"""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path

import pytest

from krellbot.application import strategy_bundle
from krellbot.application.strategy import StrategyDraftService
from tests.test_joint_pack_format import example
from tests.test_ns06_jobs import _bootstrap_session, _build_app
from tests.test_ns08_strategy_drafts import _legacy_pack_dict
from tests.test_recurring_spot_orders import plan
from tests.test_strategy_bundle_round_trip import _export, _fixture_pack, _receipt, _run_naming, _StoredResults

STRATEGY = "sma-cross"
STARTERS = Path(strategy_bundle.__file__).resolve().parents[1] / "packs" / "examples"
REFUSED = (
    "A saved revision or research result of this strategy holds a local path, credential or private note, so it is "
    "not exported. Copy a revision without it as new, save the copy, then export it."
)


def _event(**forecast) -> dict:
    event = deepcopy(example()[0]["event_contract"])
    event["id"] = STRATEGY
    event["forecast"].update(forecast)
    return event


def _joint(**spot_input) -> dict:
    joint = deepcopy(example()[0])
    joint["id"] = joint["event_contract"]["id"] = STRATEGY
    joint["spot_input"].update(spot_input)
    return joint


def _renamed_indicator(name: str) -> dict:
    """The fixture with its one indicator renamed, so a field name holds an object, not text."""

    return json.loads(json.dumps(_fixture_pack()).replace('"sma2"', json.dumps(name)))


PRIVATE_SIBLINGS = {
    "v1 origin path": lambda: {**_fixture_pack(), "origin": "Imported from /home/demo/pack.json"},
    "v1 home file": lambda: {**_fixture_pack(), "origin": "~/demo.json"},
    "v1 file address": lambda: {**_fixture_pack(), "origin": "file:///C:/demo/pack.json"},
    "v1 windows path": lambda: {**_fixture_pack(), "author": "C:\\Users\\demo"},
    "v1 shared folder": lambda: {**_fixture_pack(), "author": "\\\\demo-server\\packs"},
    "v1 token assignment": lambda: {**_fixture_pack(), "label": "SMA token=demo"},
    "v1 address with credentials": lambda: {**_fixture_pack(), "origin": "https://demo:pw@example.com/pack"},
    "v1 webhook": lambda: {**_fixture_pack(), "origin": "https://hooks.slack.com/services/T0/B0/demo"},
    "draft private notes": lambda: {**_fixture_pack(), "private_notes": "call the demo desk"},
    "draft api key field": lambda: {**_fixture_pack(), "api_key": "demo"},
    "draft nested password": lambda: {**_fixture_pack(), "extra": [{"password": "demo"}]},
    "draft field named by a path": lambda: {**_fixture_pack(), "/home/demo/x": 1},
    "event forecast source": lambda: _event(source="/Users/demo/forecast.csv"),
    "event input version": lambda: _event(input_version="password=demo"),
    "joint spot reference": lambda: _joint(reference="C:\\demo\\spot.csv"),
}


@pytest.mark.parametrize("sibling", sorted(PRIVATE_SIBLINGS))
def test_export_refuses_private_text_in_any_revision_saved_under_the_id(home: Path, sibling: str) -> None:
    store = StrategyDraftService(home)
    store.create(_fixture_pack())
    store.create(PRIVATE_SIBLINGS[sibling]())
    app = _build_app(home)

    status, headers, raw = _export(app, _bootstrap_session(app))

    assert status == 409, raw
    assert json.loads(raw) == {"schema_version": "1", "ok": False, "code": "holds_private_text", "message": REFUSED}
    assert headers["cache-control"] == "no-store"
    assert b"demo" not in raw.lower()


def test_a_repeated_field_cannot_hide_private_text_behind_a_later_value(home: Path) -> None:
    store = StrategyDraftService(home)
    store.create(_fixture_pack())
    sibling = store.create(_fixture_pack(40))["revision_id"]
    path = store.revision_path(sibling)
    text = path.read_text(encoding="utf-8").replace('{"author":', '{"origin":"/home/demo/x","author":', 1)
    # The fixture's own "origin" comes later, so a reader that keeps the last value never sees the path.
    assert text.count('"origin":') == 2 and json.loads(text)["origin"] == "Backtest fixture."
    path.write_text(text, encoding="utf-8")

    with pytest.raises(strategy_bundle.BundleRefused) as refused:
        strategy_bundle.export_bundle(home, STRATEGY, jobs=None)

    assert refused.value.code == "holds_private_text"


@pytest.mark.parametrize("where", ["saved date", "research result", "run record"])
def test_export_refuses_a_saved_date_or_research_result_that_carries_private_text(home: Path, where: str) -> None:
    pack = _fixture_pack()
    store = StrategyDraftService(home)
    revision_id = store.create(pack)["revision_id"]
    receipt = _receipt(pack)
    run = _run_naming(receipt)
    if where == "saved date":
        meta = store.revision_path(revision_id).with_suffix(".meta.json")
        meta.write_text(json.dumps({**json.loads(meta.read_text()), "created_at": "/home/demo/x.csv"}))
    elif where == "research result":
        receipt = _receipt(pack, note="candles from C:\\demo\\sui.csv")
        run = _run_naming(receipt)
    else:
        run = {**run, "state": "see /home/demo/runs/1"}

    with pytest.raises(strategy_bundle.BundleRefused) as refused:
        strategy_bundle.export_bundle(home, STRATEGY, jobs=_StoredResults([{"receipt": receipt, "run": run}]))

    assert refused.value.code == "holds_private_text"
    assert refused.value.status == 409


def test_export_still_carries_every_revision_and_result_that_holds_no_private_text(home: Path) -> None:
    ordinary = [
        _fixture_pack(),
        {
            **_fixture_pack(40),
            "label": "SMA 10 / 30 · RSI 30/70",
            "author": "Token: SOL desk",
            "origin": "https://example.com/strategies/sma-cross",
        },
        _renamed_indicator("token"),
        _renamed_indicator("secret"),
        {**_fixture_pack(30), "risk": "not a risk block"},
        {**_legacy_pack_dict(), "id": STRATEGY},
        {**plan(), "id": STRATEGY},
        _event(),
        _joint(),
    ]
    store = StrategyDraftService(home)
    saved = [store.create(pack)["revision_id"] for pack in ordinary]
    receipt = _receipt(ordinary[0])

    raw = strategy_bundle.export_bundle(
        home, STRATEGY, jobs=_StoredResults([{"receipt": receipt, "run": _run_naming(receipt)}])
    )

    bundle = json.loads(raw)
    assert sorted(entry["revision_id"] for entry in bundle["revisions"]) == sorted(saved)
    assert [entry["receipt"] for entry in bundle["receipts"]] == [receipt]


@pytest.mark.parametrize("path", sorted(STARTERS.glob("starter-*.json")), ids=lambda path: path.stem)
def test_every_shipped_starter_still_exports(home: Path, path: Path) -> None:
    pack = json.loads(path.read_bytes())
    StrategyDraftService(home).create(pack)

    raw = strategy_bundle.export_bundle(home, pack["id"], jobs=None)

    assert len(json.loads(raw)["revisions"]) == 1
