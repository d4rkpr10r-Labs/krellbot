"""The portable prediction pack and the spot admission boundary."""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path

import pytest

from krellbot import catalog, cli
from krellbot.application.strategy import DraftNotRunnable, StrategyDraftService
from krellbot.pack import check, check_event, discover, load_pack, pack_format
from krellbot.pack.event_contract import pack_from_run, run_from_pack
from krellbot.pack.formats import EVENT_ARM_REFUSAL
from krellbot.run import arm_pack

EXAMPLE = Path(__file__).parent / "fixtures" / "predictions" / "probability-edge-v2.json"


@pytest.fixture
def pack():
    return json.loads(EXAMPLE.read_text(encoding="utf-8"))


def test_example_and_round_trip(pack):
    assert check_event(pack) == []
    assert load_pack(EXAMPLE) == ("event_contract", pack)
    run = run_from_pack(pack)
    assert run == {
        "run_id": "forecast-demo",
        "provider": "kalshi",
        "market_id": "EXAMPLE-26DEC-YES",
        "source": "Synthetic test forecast",
        "as_of_ms": 1796256000000,
        "expires_at_ms": 1796342400000,
        "probability_yes": "0.61",
        "quantity": "2.5",
        "capital": "12",
        "minimum_edge": "0.04",
    }
    assert pack_from_run(run) == pack
    poly = {**run, "provider": "polymarket", "market_id": "1234"}
    assert run_from_pack(pack_from_run(poly)) == poly
    with pytest.raises(ValueError):
        pack_from_run({**run, "live": True})


@pytest.mark.parametrize("cap", ["max_loss", "per_market_capital", "per_run_capital"])
def test_runtime_budget_respects_tightest_cap(pack, cap):
    pack["risk"][cap] = "0.005"
    assert run_from_pack(pack)["capital"] == "0.005"


@pytest.mark.parametrize(
    ("path", "value"),
    [
        ("id", "../p"),
        ("id", "trailing\n"),
        ("market.market_id", "two tickers"),
        ("market.market_id", "x\n"),
        ("market.provider", "polymarket"),
        ("market.provider", "unknown"),
        ("forecast.probability_yes", "1.001"),
        ("forecast.probability_yes", True),
        ("forecast.probability_yes", 0.5),
        ("forecast.source", "\nforged"),
        ("forecast.source", " "),
        ("forecast.input_version", ""),
        ("forecast.as_of_ms", 1796256000000.0),
        ("forecast.as_of_ms", -1),
        ("forecast.expires_at_ms", 1796256000000),
        ("forecast.expires_at_ms", 1796256000000 + 31 * 86400000),
        ("minimum_edge", "1"),
        ("minimum_edge", "0\n"),
        ("minimum_edge", "-0.1"),
        ("risk.max_loss", "1000000.1"),
        ("risk.per_market_capital", "0"),
        ("risk.per_run_capital", "1e2"),
        ("risk.per_order_contracts", "0.001"),
        ("risk.max_open_markets", 2),
        ("leg_policy", "buy_both"),
        ("risk.\x1b[2Jsecret", 0),
        ("executor", "live"),
    ],
)
def test_reject_malformed_without_echo(pack, path, value):
    target = pack
    *parts, key = path.split(".")
    for part in parts:
        target = target[part]
    target[key] = value
    errors = check_event(pack)
    assert errors
    assert "\x1b" not in str(errors) and "secret" not in str(errors)
    with pytest.raises(ValueError):
        run_from_pack(pack)


def test_format_classifier_and_spot_refusal(pack):
    assert pack_format(pack) == "event_contract"
    assert check(pack) == [{"field": "asset_class", "message": EVENT_ARM_REFUSAL}]
    assert pack_format({"schema_version": 1.0}) == "spot"
    assert pack_format({"id": "a", "public_label": "A"}) == "legacy"
    for version in [True, "2", 4, None]:
        doc = {**pack, "schema_version": version}
        assert pack_format(doc) == "unknown" and len(check(doc)) == 1


def test_draft_format_survives_edits_and_stale_meta(pack, tmp_path):
    service = StrategyDraftService(tmp_path)
    first = service.create(pack)
    assert first["pack_format"] == "event_contract"
    revision = first["revision_id"]
    snap = service.validate(revision)
    assert snap["state"] == "validated" and snap["runnable"] is False and snap["errors"] == []
    meta_path = service.revision_path(revision).with_suffix(".meta.json")
    meta = json.loads(meta_path.read_bytes())
    assert meta["pack_format"] == "event_contract"
    meta.update({"pack_format": "spot", "runnable": True})
    meta_path.write_text(json.dumps(meta), encoding="utf-8")
    assert not service.is_runnable(revision)
    assert service.list_owned_summaries()[0]["runnable"] is False
    assert service.list_owned_summaries()[0]["pack_format"] == "event_contract"
    with pytest.raises(DraftNotRunnable, match="prediction markets"):
        service.pack_for_arm(revision)
    with pytest.raises(DraftNotRunnable, match="prediction markets"):
        service.mark_deployed(revision)
    changed = deepcopy(pack)
    changed["minimum_edge"] = "2"
    edited = service.edit(revision, changed)
    assert edited["pack_format"] == "event_contract"
    assert service.validate(edited["revision_id"])["errors"]
    with pytest.raises(ValueError, match="invalid prediction pack id"):
        service.create({**pack, "id": "../invalid"})


@pytest.mark.parametrize("mode", ["paper", "live"])
def test_spot_engine_refuses_before_side_effects(tmp_path, capsys, mode):
    assert arm_pack(EXAMPLE, venue="kraken", mode=mode, home=tmp_path) == 2
    assert EVENT_ARM_REFUSAL in capsys.readouterr().out
    assert not list(tmp_path.iterdir())


def test_discovery_and_cli(pack, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("KRELLBOT_HOME", str(tmp_path))
    monkeypatch.setattr(cli, "load_catalog", lambda: None)
    where = tmp_path / "packs" / "community"
    where.mkdir(parents=True)
    example = where / "forecast.json"
    example.write_text(json.dumps(pack), encoding="utf-8")
    assert discover(tmp_path) == [(example, "event_contract", pack)]
    assert catalog.discover(tmp_path) == []
    assert cli.cmd_lint(str(example)) == 0
    assert cli.cmd_list() == 0
    assert cli.cmd_show(pack["id"]) == 0
    out = capsys.readouterr().out
    assert out.count("Prediction market paper strategy") == 2
    assert out.count(cli.COMMUNITY_BANNER) == 2
    example.write_text(json.dumps({**pack, "id": "\x1b[2Jforged\nline"}), encoding="utf-8")
    assert cli.cmd_list() == 0
    out = capsys.readouterr().out
    assert "forged line" in out and "\x1b" not in out


def test_workstation_validates_pack_and_refuses_spot_arm(pack, home):
    from tests.test_ns06_api import _build_app
    from tests.test_ns08_strategy_drafts import (
        _arm_by_rev,
        _bootstrap_via_test,
        _config_bytes,
        _create_revision,
        _validate_draft,
    )

    app = _build_app(home)
    csrf, session = _bootstrap_via_test(app)
    rev = _create_revision(app, csrf, session, pack)["revision_id"]
    status, body = _validate_draft(app, csrf, session, rev)
    assert status == 200
    assert json.loads(body)["pack_format"] == "event_contract"
    assert json.loads(body)["runnable"] is False
    before = _config_bytes(home)
    status, body = _arm_by_rev(app, csrf, session, rev)
    assert status == 403
    assert json.loads(body)["code"] == "draft_not_runnable"
    assert _config_bytes(home) == before
