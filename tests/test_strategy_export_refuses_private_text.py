"""A strategy file never carries a local path, a credential or a private note.

Export reads every revision saved under the strategy's id, whatever its format, lint result or state, with the date
each was saved and the research results that travel with them. When any string or field name in them holds a local
path, a credential or a private note, the whole export is refused with words that repeat none of it: they name the
newest such revision by its short id and saved date, and the pack format's own field that holds the text when there
is one, and say how to export a copy without it. Ordinary text, such as a label with a slash between numbers or an
ordinary word after "Token:" or "Bearer", still exports, and so does every revision the export carried before. Every
pack below is a synthetic fixture or a documented example, and every receipt a hand-made stand-in, never market
performance. The rule checks for known shapes and is not a guarantee (ADR 1010).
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
COPY_ADVICE = (
    "Copy the newest revision as new, remove the path, credential or note from the copy, save it, then export the copy."
)
RESULT_REFUSED = (
    "A research result of this strategy holds a local path, credential or private note, so this strategy is not "
    "exported. A copy takes no research results with it: copy the newest revision as new, save it, then export the "
    "copy."
)


def _refused_for(revision: dict, field: str | None) -> str:
    """The words refusing an export because of ``revision`` (a saved summary), naming ``field`` when given."""

    where = f" in its {field} field" if field else ""
    return (
        f"Revision {revision['revision_id'][:12]} saved {revision['created_at']} holds a local path, credential or "
        f"private note{where}, so this strategy is not exported. {COPY_ADVICE}"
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


def _v1(**fields) -> dict:
    return {**_fixture_pack(), **fields}


# name: (the private sibling, the pack format's field the refusal names, or None when it names none)
PRIVATE_SIBLINGS = {
    "v1 origin path": (lambda: _v1(origin="Imported from /home/demo/pack.json"), "origin"),
    "v1 home file": (lambda: _v1(origin="~/demo.json"), "origin"),
    "v1 file address": (lambda: _v1(origin="file:///C:/demo/pack.json"), "origin"),
    "v1 windows path": (lambda: _v1(author="C:\\Users\\demo"), "author"),
    "v1 drive after a bracket": (lambda: _v1(author="[C:\\demo\\packs]"), "author"),
    "v1 shared folder": (lambda: _v1(author="\\\\demo-server\\packs"), "author"),
    "v1 shared folder with slashes": (lambda: _v1(origin="see //demo-server/packs/x.json"), "origin"),
    "v1 network share address": (lambda: _v1(origin="smb://demo-nas/packs/x.json"), "origin"),
    "v1 key-like token assignment": (lambda: _v1(label="SMA token=demo4f9a8b7c6d5e4f3a2b1c"), "label"),
    "v1 compound secret assignment": (lambda: _v1(label="SMA client_secret=demo"), "label"),
    "v1 bearer key": (lambda: _v1(origin="Bearer demo0123456789abcdefghij"), "origin"),
    "v1 labelled password": (lambda: _v1(author="Password: demo"), "author"),
    "v1 address with credentials": (lambda: _v1(origin="https://demo:pw@example.com/pack"), "origin"),
    "v1 database address with credentials": (lambda: _v1(origin="postgres://demo:pw@db/x"), "origin"),
    "v1 slack webhook": (lambda: _v1(origin="https://hooks.slack.com/services/T0/B0/demo"), "origin"),
    "v1 discord webhook": (lambda: _v1(origin="https://discord.com/api/webhooks/1/demo"), "origin"),
    "v1 telegram bot": (lambda: _v1(origin="https://api.telegram.org/botdemo/sendMessage"), "origin"),
    "draft private notes": (lambda: _v1(private_notes="call the demo desk"), None),
    "draft api key field": (lambda: _v1(api_key="demo"), None),
    "draft venue secret field": (lambda: _v1(kraken_api_secret="demo"), None),
    "draft camel case token field": (lambda: _v1(telegramBotToken="1:demo"), None),
    "draft nested password": (lambda: _v1(extra=[{"password": "demo"}]), None),
    "draft field named by a path": (lambda: {**_fixture_pack(), "/home/demo/x": 1}, None),
    "event forecast source": (lambda: _event(source="/Users/demo/forecast.csv"), "source"),
    "event input version": (lambda: _event(input_version="password=demo"), "input_version"),
    "joint spot reference": (lambda: _joint(reference="C:\\demo\\spot.csv"), "reference"),
}


@pytest.mark.parametrize("sibling", sorted(PRIVATE_SIBLINGS))
def test_export_refuses_private_text_in_any_revision_saved_under_the_id(home: Path, sibling: str) -> None:
    make, field = PRIVATE_SIBLINGS[sibling]
    store = StrategyDraftService(home)
    store.create(_fixture_pack())
    private = store.create(make())
    app = _build_app(home)

    status, headers, raw = _export(app, _bootstrap_session(app))

    assert status == 409, raw
    assert json.loads(raw) == {
        "schema_version": "1",
        "ok": False,
        "code": "holds_private_text",
        "message": _refused_for(private, field),
    }
    assert headers["cache-control"] == "no-store"
    assert b"demo" not in raw.lower()


def test_a_repeated_field_cannot_hide_private_text_behind_a_later_value(home: Path) -> None:
    store = StrategyDraftService(home)
    store.create(_fixture_pack())
    saved = store.create(_fixture_pack(40))
    path = store.revision_path(saved["revision_id"])
    text = path.read_text(encoding="utf-8").replace('{"author":', '{"origin":"/home/demo/x","author":', 1)
    # The fixture's own "origin" comes later, so a reader that keeps the last value never sees the path.
    assert text.count('"origin":') == 2 and json.loads(text)["origin"] == "Backtest fixture."
    path.write_text(text, encoding="utf-8")

    with pytest.raises(strategy_bundle.BundleRefused) as refused:
        strategy_bundle.export_bundle(home, STRATEGY, jobs=None)

    assert refused.value.code == "holds_private_text"
    assert refused.value.message == _refused_for(saved, "origin")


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
    if where == "saved date":
        assert refused.value.message == (
            f"Revision {revision_id[:12]} has a saved date that holds a local path, credential or private note, so "
            "this strategy is not exported. Copy the newest revision as new, save it, then export the copy."
        )
    else:
        assert refused.value.message == RESULT_REFUSED
    assert "demo" not in refused.value.message


def test_the_refusal_names_the_newest_revision_that_holds_private_text(home: Path) -> None:
    ticks = iter(range(1_800_000_000, 1_800_000_600, 60))
    store = StrategyDraftService(home, clock=lambda: float(next(ticks)))
    store.create(_v1(origin="/home/demo/older.csv"))
    newest_private = store.create({**_fixture_pack(40), "author": "C:\\Users\\demo"})
    store.create(_fixture_pack(30))

    with pytest.raises(strategy_bundle.BundleRefused) as refused:
        strategy_bundle.export_bundle(home, STRATEGY, jobs=None)

    assert newest_private["created_at"] == "2027-01-15T08:01:00Z"
    assert refused.value.message == _refused_for(newest_private, "author")


def test_a_saved_date_not_in_the_stores_own_form_is_never_repeated(home: Path) -> None:
    store = StrategyDraftService(home)
    saved = store.create(_v1(origin="/home/demo/x.csv"))
    meta = store.revision_path(saved["revision_id"]).with_suffix(".meta.json")
    meta.write_text(json.dumps({**json.loads(meta.read_text()), "created_at": "see C:\\demo\\when.txt"}))

    with pytest.raises(strategy_bundle.BundleRefused) as refused:
        strategy_bundle.export_bundle(home, STRATEGY, jobs=None)

    assert refused.value.message == (
        f"Revision {saved['revision_id'][:12]} holds a local path, credential or private note in its origin field, "
        f"so this strategy is not exported. {COPY_ADVICE}"
    )


def test_the_refusal_never_names_a_field_the_pack_formats_do_not_define(home: Path) -> None:
    # The field's name is the person's own text, so it may be private itself.
    saved = StrategyDraftService(home).create(_v1(demo_desk="/home/demo/x.csv"))

    with pytest.raises(strategy_bundle.BundleRefused) as refused:
        strategy_bundle.export_bundle(home, STRATEGY, jobs=None)

    assert refused.value.message == _refused_for(saved, None)
    assert "demo" not in refused.value.message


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


def test_ordinary_words_after_token_secret_or_bearer_and_reddit_names_still_export(home: Path) -> None:
    labels = [
        "My secret: patience",
        "Top secret: RSI 30",
        "Token = SOL",
        "Bearer market rally",
        "see /r/algotrading/",
        "token=PEPE when volume spikes",
        "Secret: buy dips, sell rips",
        "https://user@github.com/me/repo",
    ]
    store = StrategyDraftService(home)
    saved = [store.create(_v1(label=label))["revision_id"] for label in labels]

    raw = strategy_bundle.export_bundle(home, STRATEGY, jobs=None)

    bundle = json.loads(raw)
    assert sorted(entry["revision_id"] for entry in bundle["revisions"]) == sorted(saved)
    assert sorted(json.loads(entry["canonical_json"])["label"] for entry in bundle["revisions"]) == sorted(labels)


@pytest.mark.parametrize("path", sorted(STARTERS.glob("starter-*.json")), ids=lambda path: path.stem)
def test_every_shipped_starter_still_exports(home: Path, path: Path) -> None:
    pack = json.loads(path.read_bytes())
    StrategyDraftService(home).create(pack)

    raw = strategy_bundle.export_bundle(home, pack["id"], jobs=None)

    assert len(json.loads(raw)["revisions"]) == 1
