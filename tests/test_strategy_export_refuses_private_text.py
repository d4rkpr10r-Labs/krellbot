"""A strategy file never carries a local path, a credential or a private note.

Export reads every revision saved under the strategy's id, whatever its format, lint result or state, with the date
each was saved and the research results that travel with them. When any string or field name in them holds a local
path, a credential or a private note, the whole export is refused with words that repeat none of it: they name the
newest such revision by its short id and saved date, and the field that holds the text when it is one of the pack
format's own, in its own place. They then say to copy the newest spot revision as new, remove any path, credential or
note from the copy, save it and export the copy, and doing so exports. Which text is private is
``test_private_text_known_shapes``'s; here is where the export looks. Every pack below is a synthetic fixture or a
documented example, and every receipt a hand-made stand-in, never market performance. The rule checks for known
shapes and is not a guarantee (ADR 1010).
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
    "Copy the newest spot revision as new, remove any path, credential or note from the copy, save it, then export "
    "the copy."
)
# The id Copy as new gives a copy of sma-cross: the id cut short, "-copy-" and 20 random hex digits.
COPY = "sma-cr-copy-0123456789abcdef0123"


def _refused_for(revision: dict, field: str | None) -> str:
    """The words refusing an export because of ``revision`` (a saved summary), naming ``field`` when given."""

    where = f" in its {field} field" if field else ""
    return (
        f"Revision {revision['revision_id'][:12]} saved {revision['created_at']} holds a local path, credential or "
        f"private note{where}, so this strategy is not exported. {COPY_ADVICE}"
    )


def _ticking(home: Path) -> StrategyDraftService:
    """A draft store whose every save is a minute after the one before, so the newest revision is plain."""

    ticks = iter(range(1_800_000_000, 1_800_006_000, 60))
    return StrategyDraftService(home, clock=lambda: float(next(ticks)))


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


def _joint_with_event_source(source: str) -> dict:
    joint = _joint()
    joint["event_contract"]["forecast"]["source"] = source
    return joint


def _renamed_indicator(name: str) -> dict:
    """The fixture with its one indicator renamed, so a field name holds an object, not text."""

    return json.loads(json.dumps(_fixture_pack()).replace('"sma2"', json.dumps(name)))


def _v1(**fields) -> dict:
    return {**_fixture_pack(), **fields}


# name: (the private sibling, the pack format's field the refusal names, or None when it names none)
PRIVATE_SIBLINGS = {
    "v1 origin": (lambda: _v1(origin="Imported from /home/demo/pack.json"), "origin"),
    "v1 author": (lambda: _v1(author="C:\\Users\\demo"), "author"),
    "v1 label": (lambda: _v1(label="SMA client_secret=demo"), "label"),
    "v1 market pair": (lambda: _v1(markets=[{"venue": "kraken", "pair": "/home/demo/pair"}]), "pair"),
    "v1 field the formats do not define": (lambda: _v1(demo_desk="/home/demo/x.csv"), None),
    "v1 field named for a credential": (lambda: _v1(api_key="demo"), None),
    "v1 field named for private notes": (lambda: _v1(private_notes="call the demo desk"), None),
    "v1 nested field named for a password": (lambda: _v1(extra=[{"password": "demo"}]), None),
    "v1 field named by a path": (lambda: {**_fixture_pack(), "/home/demo/x": 1}, None),
    "v1 nested look-alike of its label": (lambda: _v1(extra={"label": "C:\\demo\\x"}), None),
    "legacy rule": (lambda: {**_legacy_pack_dict(), "id": STRATEGY, "rule": "see /home/demo/notes"}, "rule"),
    "event forecast source": (lambda: _event(source="/Users/demo/forecast.csv"), "source"),
    "event input version": (lambda: _event(input_version="password=demo"), "input_version"),
    "event pack holding a spot pack's field": (lambda: {**_event(), "label": "C:\\demo\\x"}, None),
    "joint spot reference": (lambda: _joint(reference="C:\\demo\\spot.csv"), "reference"),
    "joint event source": (lambda: _joint_with_event_source("~/demo/forecast.csv"), "source"),
}


@pytest.mark.parametrize("sibling", sorted(PRIVATE_SIBLINGS))
def test_export_refuses_private_text_in_any_revision_saved_under_the_id(home: Path, sibling: str) -> None:
    make, field = PRIVATE_SIBLINGS[sibling]
    store = _ticking(home)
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
            f"this strategy is not exported. {COPY_ADVICE}"
        )
    else:
        assert refused.value.message == (
            "A research result of this strategy holds a local path, credential or private note, so this strategy is "
            f"not exported. A copy takes no research results with it. {COPY_ADVICE}"
        )
    assert "demo" not in refused.value.message


def test_the_refusal_names_the_newest_revision_that_holds_private_text(home: Path) -> None:
    store = _ticking(home)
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


def _clean(pack: dict) -> dict:
    return {**pack, "origin": "Backtest fixture."}


# name: (the revisions saved in order, oldest first, and whether a research result holds private text)
FOLLOWED = {
    "the newest spot revision holds it": (lambda: [_fixture_pack(), _v1(origin="/home/demo/x.csv")], False),
    "only an older spot revision holds it": (lambda: [_v1(origin="/home/demo/x.csv"), _fixture_pack(40)], False),
    "the newest revision is an event pack holding it": (lambda: [_fixture_pack(), _event(source="~/demo.csv")], False),
    "the newest revision is a joint pack holding it": (lambda: [_fixture_pack(), _joint(reference="C:\\demo")], False),
    "the newest revision is a clean event pack": (lambda: [_v1(origin="/home/demo/x.csv"), _event()], False),
    "a research result holds it": (lambda: [_fixture_pack()], True),
}


@pytest.mark.parametrize("case", sorted(FOLLOWED))
def test_following_the_refusal_exports_a_copy_of_the_newest_spot_revision(home: Path, case: str) -> None:
    make, private_result = FOLLOWED[case]
    packs = make()
    store = _ticking(home)
    for pack in packs:
        store.create(pack)
    note = "candles from C:\\demo\\sui.csv" if private_result else "candles from the venue"
    receipt = _receipt(packs[0], note=note)
    jobs = _StoredResults([{"receipt": receipt, "run": _run_naming(receipt)}])
    with pytest.raises(strategy_bundle.BundleRefused) as refused:
        strategy_bundle.export_bundle(home, STRATEGY, jobs=jobs)
    assert refused.value.code == "holds_private_text"
    assert refused.value.message.endswith(COPY_ADVICE)

    # Copy the newest spot revision as new, as Copy as new does: the library lists the newest first, and the copy
    # gets a fresh id and a label naming the revision it came from. Then remove any path, save it and export it.
    rows = [row for row in store.list_owned_summaries() if row["strategy_id"] == STRATEGY]
    newest_spot = next(row for row in rows if row["pack_format"] in ("spot", "spot_plan"))
    pack = json.loads(store.canonical_bytes(newest_spot["revision_id"]))
    copy = _clean({**pack, "id": COPY, "label": f"{pack['label']} (copy of {newest_spot['revision_id']})"})
    saved = store.create(copy)

    bundle = json.loads(strategy_bundle.export_bundle(home, COPY, jobs=jobs))
    assert [entry["revision_id"] for entry in bundle["revisions"]] == [saved["revision_id"]]
    assert bundle["receipts"] == []


def test_a_saved_date_refusal_is_followed_the_same_way(home: Path) -> None:
    store = StrategyDraftService(home)
    saved = store.create(_fixture_pack())
    meta = store.revision_path(saved["revision_id"]).with_suffix(".meta.json")
    meta.write_text(json.dumps({**json.loads(meta.read_text()), "created_at": "C:\\demo\\when"}))
    with pytest.raises(strategy_bundle.BundleRefused) as refused:
        strategy_bundle.export_bundle(home, STRATEGY, jobs=None)
    assert refused.value.message.endswith(COPY_ADVICE)

    store.create({**_fixture_pack(), "id": COPY, "label": f"SMA cross (copy of {saved['revision_id']})"})

    assert len(json.loads(strategy_bundle.export_bundle(home, COPY, jobs=None))["revisions"]) == 1


def test_a_strategy_with_no_spot_revision_is_never_told_to_copy_one(home: Path) -> None:
    store = StrategyDraftService(home)
    private = store.create(_event(source="/Users/demo/forecast.csv"))

    with pytest.raises(strategy_bundle.BundleRefused) as refused:
        strategy_bundle.export_bundle(home, STRATEGY, jobs=None)
    assert refused.value.code == "not_a_spot_strategy"
    assert "copy" not in refused.value.message.lower()

    # Export pack downloads the revision on screen instead, and its refusal says to remove the text in the editor,
    # save, then export again. Doing so downloads.
    with pytest.raises(strategy_bundle.BundleRefused) as refused:
        strategy_bundle.revision_download(home, private["revision_id"])
    assert refused.value.message.endswith("Remove the path, credential or note in the editor, save, then export again.")
    cleaned = store.edit(private["revision_id"], _event(source="Public model"))

    assert strategy_bundle.revision_download(home, cleaned["revision_id"]) == store.canonical_bytes(
        cleaned["revision_id"]
    )


@pytest.mark.parametrize("bound", ["one revision's size", "the number of revisions", "their total size"])
def test_a_strategy_too_large_for_one_file_is_refused_before_it_is_checked(home: Path, monkeypatch, bound: str) -> None:
    store = StrategyDraftService(home)
    first = store.create(_v1(origin="/home/demo/x.csv"))["revision_id"]
    if bound == "one revision's size":
        store.create({**_fixture_pack(40), "label": "x" * strategy_bundle.MAX_REVISION_BYTES})
    else:
        second = store.create(_fixture_pack(40))["revision_id"]
        if bound == "the number of revisions":
            monkeypatch.setattr(strategy_bundle, "MAX_REVISIONS", 1)
        else:
            sizes = [len(store.canonical_bytes(revision_id)) for revision_id in (first, second)]
            monkeypatch.setattr(strategy_bundle, "MAX_BUNDLE_BYTES", sum(sizes) - 1)
    checked: list[str] = []
    monkeypatch.setattr(strategy_bundle, "_text_private_place", lambda text: checked.append(text))

    with pytest.raises(strategy_bundle.BundleRefused) as refused:
        strategy_bundle.export_bundle(home, STRATEGY, jobs=None)

    assert refused.value.code == "strategy_too_large"
    assert checked == []


def test_research_results_too_many_for_one_file_are_refused_before_they_are_checked(home: Path, monkeypatch) -> None:
    pack = _fixture_pack()
    StrategyDraftService(home).create(pack)
    results = [_receipt(pack, note="candles from C:\\demo\\sui.csv"), _receipt(pack, to="2026-03-04")]
    monkeypatch.setattr(strategy_bundle, "MAX_RECEIPTS", 1)

    with pytest.raises(strategy_bundle.BundleRefused) as refused:
        strategy_bundle.export_bundle(
            home, STRATEGY, jobs=_StoredResults([{"receipt": r, "run": None} for r in results])
        )

    assert refused.value.code == "strategy_too_large"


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
