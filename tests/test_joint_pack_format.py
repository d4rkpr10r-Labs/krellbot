"""A joint pack 3 lints by the BTC family's own rules, and no engine can arm, schedule or evaluate it.

The pack and its inputs are the synthetic documented example. No market data, credentials or orders.
"""

import hashlib
import json
from copy import deepcopy
from decimal import Context, Decimal, InvalidOperation, localcontext
from pathlib import Path

import pytest

from krellbot import community as kb_community
from krellbot import run as kb_run
from krellbot.application import strategy_bundle
from krellbot.application.btc_events import Skip, bind
from krellbot.application.experiment_verifier import record
from krellbot.application.strategy import DraftNotRunnable, StrategyDraftService
from krellbot.pack import check, check_document, discover, evaluate, pack_format
from krellbot.pack.event_contract import run_from_pack
from krellbot.pack.formats import UNKNOWN_REFUSAL
from krellbot.pack.joint import check_joint
from krellbot.pack.model import Candle
from tests.test_btc_events import AS_OF, DECISION
from tests.test_community_pack_paper_arm import (
    PACK_URL,
    _auth,
    _bootstrap,
    _FakeBytesTransport,
    _get,
    _index_bytes,
    _pack_dict,
    _paper_arm,
    _post_draft,
    _post_install,
    _validate,
)
from tests.test_ns06_api import _build_app

EXAMPLE = Path(__file__).resolve().parents[1] / "docs" / "examples" / "joint"
REFUSAL = "Joint pack 3 supports isolated paper replay only. No engine can arm, schedule or backtest it."
INVALID = "invalid joint pack field"
CLOCKS = "order the prior, the source time and the decision before the prior expires"
PUBLIC = "use public text without paths or credentials"
MARK = "DEMO-VALUE"
CANDLES = [
    Candle(ts_ms=0, open=Decimal(100), high=Decimal(100), low=Decimal(100), close=Decimal(100), volume=Decimal(1))
]


def example():
    """The documented joint pack and its inputs, as JSON."""
    return tuple(json.loads((EXAMPLE / name).read_bytes()) for name in ("pack.json", "inputs.json"))


def changed(pack, field, value):
    pack = deepcopy(pack)
    node = pack
    *path, leaf = field.split(".")
    for name in path:
        node = node[name]
    node[leaf] = value
    return pack


def test_the_documented_joint_pack_lints_and_names_the_recorded_contract_terms():
    pack, inputs = example()
    assert pack_format(pack) == "joint"
    assert check_document(pack) == [] and check_joint(pack) == []
    terms = bind(inputs["recording"], pack["spot_input"], decision_ms=pack["decision_ms"], as_of_ms=pack["as_of_ms"])
    assert terms["rules_digest"] == pack["rules_digest"]


def test_no_engine_evaluates_arms_or_backtests_a_joint_pack(tmp_path, capsys):
    pack, _ = example()
    assert check(pack) == [{"field": "asset_class", "message": REFUSAL}]
    for engine in (evaluate.run, evaluate.run_series):
        with pytest.raises(ValueError) as caught:
            engine(pack, CANDLES)
        assert str(caught.value) == REFUSAL
    # Not even a joint document that carries a spot stop rule gets a stop price.
    for document in (pack, {**pack, "risk": {"stop": {"type": "pct", "pct": 5}}}):
        assert pack_format(document) == "joint" and evaluate.stop_price(document, CANDLES) is None
    for mode in ("paper", "live"):
        assert kb_run.arm_terms_from_pack(pack, venue="kraken", mode=mode) == 2
        assert capsys.readouterr().out == f"asset_class: {REFUSAL}\n"
    with pytest.raises(ValueError, match=r"^Unsupported experiment pack\.$"):
        record(tmp_path, pack, {})
    with pytest.raises(ValueError) as caught:
        run_from_pack(pack)
    assert "example" not in str(caught.value)
    assert list(tmp_path.iterdir()) == []


def test_a_joint_draft_validates_but_never_arms_or_deploys(tmp_path):
    pack, _ = example()
    drafts = StrategyDraftService(tmp_path)
    revision = drafts.create(pack)["revision_id"]
    snapshot = drafts.validate(revision)
    assert (snapshot["state"], snapshot["runnable"], snapshot["pack_format"], snapshot["errors"]) == (
        "validated",
        False,
        "joint",
        [],
    )
    edited = drafts.validate(drafts.edit(revision, changed(pack, "event_contract.minimum_edge", "0.03"))["revision_id"])
    assert (edited["state"], edited["runnable"]) == ("validated", False)
    for row in (snapshot, edited):
        for action in (drafts.pack_for_arm, drafts.mark_deployed):
            with pytest.raises(DraftNotRunnable) as caught:
                action(row["revision_id"])
            assert caught.value.reason == REFUSAL
    listed = {row["revision_id"]: row for row in drafts.list_owned_summaries()}
    assert {(row["state"], row["pack_format"], row["runnable"]) for row in listed.values()} == {
        ("validated", "joint", False)
    }
    assert set(listed) == {snapshot["revision_id"], edited["revision_id"]}


@pytest.mark.parametrize("strategy_id", ["../escaped", "..", "Example", "a/b", "a\\b"])
def test_a_joint_draft_needs_a_safe_strategy_id_before_anything_is_written(tmp_path, strategy_id):
    pack = changed(changed(example()[0], "id", strategy_id), "event_contract.id", strategy_id)
    home = tmp_path / "home"
    with pytest.raises(ValueError, match="^invalid prediction pack id$"):
        StrategyDraftService(home).create(pack)
    assert [path.relative_to(tmp_path).as_posix() for path in tmp_path.rglob("*")] == []


@pytest.mark.parametrize(
    ("field", "value", "where", "message"),
    [
        ("schema_version", 3.0, "<root>", INVALID),
        ("model", MARK, "<root>", INVALID),
        ("mode", "live", "<root>", INVALID),
        ("rules_digest", "A" * 64, "<root>", INVALID),
        ("rules_digest", MARK, "<root>", INVALID),
        ("event_contract.id", "other", "id", INVALID),
        ("event_contract.schema_version", 2.0, "event_contract.schema_version", INVALID),
        (
            "event_contract.risk.max_open_markets",
            2,
            "event_contract.risk.max_open_markets",
            "invalid prediction pack field (const)",
        ),
        ("event_contract.forecast.source", f"Bearer {MARK}", "event_contract.forecast.source", PUBLIC),
        ("event_contract.forecast.input_version", "file:///home/demo", "event_contract.forecast.input_version", PUBLIC),
        ("spot_input.reference", f"api_key={MARK}", "spot_input.reference", PUBLIC),
        ("spot_input.reference", "C:\\Users\\demo\\btc.csv", "spot_input.reference", PUBLIC),
        ("spot_input.reference", "../private.csv", "spot_input.reference", PUBLIC),
        ("spot_input.reference", f"{MARK}\n", "spot_input", INVALID),
        ("spot_input.venue", [MARK], "spot_input", INVALID),
        ("spot_input.pair", "ETHUSD", "spot_input", INVALID),
        ("spot_input.strike_usd", "NaN", "spot_input", INVALID),
        ("spot_input.timezone", "CET", "spot_input", INVALID),
        ("spot_input.cutoff_ms", 0, "spot_input", INVALID),
        ("spot_input.margin", MARK, "spot_input", INVALID),
        ("decision_ms", -1, "decision_ms", INVALID),
        ("as_of_ms", True, "as_of_ms", INVALID),
        ("as_of_ms", DECISION + 1, "decision_ms", CLOCKS),
        ("event_contract.forecast.as_of_ms", AS_OF + 1, "decision_ms", CLOCKS),
        ("event_contract.forecast.expires_at_ms", DECISION, "decision_ms", CLOCKS),
    ],
)
def test_an_invalid_joint_pack_gets_a_fixed_message_and_stays_a_draft(tmp_path, field, value, where, message):
    pack = changed(example()[0], field, value)
    errors = check_document(pack)
    assert errors == [{"field": where, "message": message}]
    assert MARK not in json.dumps(errors) and check(pack) == [{"field": "asset_class", "message": REFUSAL}]
    drafts = StrategyDraftService(tmp_path)
    snapshot = drafts.validate(drafts.create(pack)["revision_id"])
    assert (snapshot["state"], snapshot["runnable"], snapshot["errors"]) == ("draft", False, errors)


@pytest.mark.parametrize(
    "change",
    [
        {},
        {"reference": "x" * 1024},
        {"reference": "x" * 1025},
        {"reference": "unknown"},
        {"reference": "missing"},
        {"reference": "a\tb"},
        {"cutoff_ms": 1},
        {"cutoff_ms": 253402300800000},
        {"cutoff_ms": 1.5},
        {"pair": "XBTUSD"},
        {"venue": "coinbase", "pair": "BTC-USD"},
        {"venue": "coinbase"},
        {"timeframe": "4h"},
        {"timeframe": "15m"},
        {"strike_usd": "0"},
        {"strike_usd": "1e3"},
        {"strike_usd": "0.000000000001"},
        {"strike_usd": "1000000000000000"},
        {"comparison": "below"},
        {"comparison": "at"},
        {"timezone": "utc"},
    ],
)
def test_lint_checks_a_mapping_by_the_rules_bind_uses(change):
    pack, inputs = example()
    pack["spot_input"].update(change)
    try:
        bind(inputs["recording"], pack["spot_input"], decision_ms=pack["decision_ms"], as_of_ms=pack["as_of_ms"])
    except Skip:
        bound = True
    except ValueError:
        bound = False
    else:
        bound = True
    assert (check_joint(pack) == []) is bound


def test_lint_gives_one_verdict_under_any_caller_decimal_context():
    pack, _ = example()
    uneven = changed(pack, "event_contract.risk.per_order_contracts", "2.001")
    expected = check_document(uneven)
    assert expected == [
        {
            "field": "event_contract.risk.per_order_contracts",
            "message": "order size must be a multiple of 0.01 contracts",
        }
    ]
    with localcontext(Context(prec=2, traps=[InvalidOperation])):
        assert check_document(pack) == []
        assert check_document(uneven) == expected


def test_documents_of_other_formats_keep_their_format_and_verdicts():
    spot = _pack_dict("trend-follow")
    assert check(spot) == [] and evaluate.stop_price(spot, CANDLES) == Decimal("95.00")
    for document in (
        {"schema_version": 3},
        {"schema_version": 3, "asset_class": "event_contract"},
        {"schema_version": 2, "asset_class": "joint"},
        {**spot, "schema_version": 3},
    ):
        assert pack_format(document) == "unknown"
        assert check(document) == check_document(document) == [{"field": "schema_version", "message": UNKNOWN_REFUSAL}]
    # The spot evaluator still reads a document it does not know exactly as before: only the joint format is refused.
    assert evaluate.stop_price({**spot, "schema_version": 3}, CANDLES) == Decimal("95.00")


def test_pack_discovery_lists_no_joint_pack(tmp_path):
    pack, _ = example()
    for folder in ("packs", "packs/community"):
        (tmp_path / folder).mkdir(parents=True, exist_ok=True)
        (tmp_path / folder / "example.json").write_text(json.dumps(pack), encoding="utf-8")
    assert discover(tmp_path) == []


def test_a_strategy_bundle_never_carries_a_joint_revision_into_a_home(tmp_path):
    pack, _ = example()
    StrategyDraftService(tmp_path / "source").create(pack)
    with pytest.raises(strategy_bundle.BundleRefused) as caught:
        strategy_bundle.export_bundle(tmp_path / "source", "example", jobs=None)
    assert caught.value.code == "not_a_spot_strategy"
    text = json.dumps(pack, sort_keys=True, separators=(",", ":"))
    revision = {
        "revision_id": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        "parent_revision_id": None,
        "created_at": "2026-03-02T00:00:00Z",
        "canonical_json": text,
    }
    body = json.dumps({"bundle_schema": "1", "strategy_id": "example", "revisions": [revision], "receipts": []})
    report = strategy_bundle.dry_run(tmp_path / "receiver", body.encode("utf-8"))
    assert [(row["action"], row["reason"]) for row in report["revisions"]] == [("left_out", "unsupported_format")]


def test_an_installed_community_joint_pack_never_arms_in_paper(home):
    pack, _ = example()
    app = _build_app(home)
    app.state.krellbot.community_transport = _FakeBytesTransport(
        {kb_community.INDEX_URL: _index_bytes(pack_id="example"), PACK_URL: json.dumps(pack).encode("utf-8")}
    )
    headers = _auth(*_bootstrap(app))
    status, body = _post_install(app, "example", headers=headers)
    assert status == 200, body
    status, body = _get(app, "/api/v1/community/packs/example", headers=headers)
    assert status == 200, body
    status, body = _post_draft(app, json.loads(body)["pack"], headers=headers)
    assert status == 200, body
    revision = json.loads(body)["revision_id"]
    status, body = _validate(app, revision, headers=headers)
    assert status == 200 and json.loads(body)["state"] == "validated" and json.loads(body)["runnable"] is False
    status, body = _paper_arm(app, headers=headers, revision_id=revision)
    assert status == 403 and json.loads(body)["code"] == "draft_not_runnable", body
    status, body = _paper_arm(app, headers=headers, pack_path="packs/community/example.json")
    refused = json.loads(body)
    assert (refused["ok"], refused["code"], refused["effect"], refused["message"]) == (
        False,
        "invalid_pack",
        "refused",
        "pack validation failed",
    ), (status, body)
    assert not (home / "config.json").exists()
