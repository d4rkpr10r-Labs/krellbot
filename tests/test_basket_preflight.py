"""A validated allocation must fit the declared assets before a recording is supplied."""

from decimal import localcontext
from pathlib import Path

import pytest

from krellbot.application.research_portfolio import market_identity
from krellbot.application.strategy import StrategyDraftService
from krellbot.backtest.receipt import pack_sha256
from krellbot.pack.lint import check_document, lint_pack
from tests.test_basket import basket, recording, run


@pytest.mark.parametrize(
    ("fault", "field"),
    [
        ("over_cap", "risk.max_account_pct"),
        ("wrong_asset", "mode.targets"),
        ("missing_asset", "mode.targets"),
        ("imprecise_total", "mode.targets"),
        ("wrong_quote", "markets"),
        ("aliased_duplicate", "markets"),
        ("ambiguous_pair", "markets"),
        ("self_trade", "markets"),
    ],
)
def test_impossible_allocations_cannot_offer_replay_or_forward_paper(home, fault, field):
    pack = basket()
    markets = pack["markets"]
    targets = pack["mode"]["targets"]
    if fault == "over_cap":
        pack["risk"]["max_account_pct"] = 79
    elif fault == "wrong_asset":
        targets[0]["symbol"] = "SOL"
    elif fault == "missing_asset":
        targets.pop(1)
        targets[0]["weight_pct"] = 80
    elif fault == "imprecise_total":
        targets[0]["weight_pct"] = 49.999
    elif fault == "wrong_quote":
        markets[1]["pair"] = "ETHUSDT"
    elif fault == "aliased_duplicate":
        markets[1]["pair"] = "XXBTZUSD"
    elif fault == "ambiguous_pair":
        markets[1]["pair"] = "SHIBUSD"
    elif fault == "self_trade":
        markets[1]["pair"] = "USD-USD"
    before = pack_sha256(pack)
    drafts = StrategyDraftService(home)
    revision = drafts.create(pack)["revision_id"]
    checked = drafts.validate(revision)
    assert checked["state"] == "draft" and not checked["runnable"]
    assert any(e["field"] == field for e in checked["errors"])
    assert checked["errors"] == check_document(pack) == lint_pack(drafts.revision_path(revision))
    assert revision == pack_sha256(checked["pack"]) == before
    assert not (home / "run" / "forward-v1").exists()


def test_kraken_aliases_resolve_to_the_same_assets_at_validation_and_execution():
    pack, tape = basket(), recording()
    pack["markets"][0]["pair"] = pack["execution"]["basket"]["signal_pair"] = "XXBTZUSD"
    tape["series"]["XXBTZUSD"] = tape["series"].pop("BTCUSD")
    assert market_identity("kraken", "XXBTZUSD") == ("BTC", "USD")
    assert not check_document(pack)
    result = run(pack, tape)
    assert {fill["symbol"] for fill in result["fills"]} == {"BTC", "ETH"}
    assert result["quote"] == "USD"


def test_exact_decimal_totals_independent_of_caller_precision_and_optional_cash():
    pack = basket()
    pack["mode"]["targets"][0]["weight_pct"] = 49.999
    pack["mode"]["targets"][1]["weight_pct"] = 30.001
    with localcontext() as ctx:
        ctx.prec = 3
        assert not check_document(pack)
        pack["mode"]["targets"][1]["weight_pct"] = 30
        assert any(e["field"] == "mode.targets" for e in check_document(pack))
    pack["mode"]["targets"] = [{"symbol": "BTC", "weight_pct": 50}, {"symbol": "ETH", "weight_pct": 50}]
    assert any(e["field"] == "risk.max_account_pct" for e in check_document(pack))
    pack["risk"]["max_account_pct"] = 100
    assert not check_document(pack)


def test_basket_preflight_keeps_existing_v1_mode_metadata_and_digest():
    source = Path(__file__).resolve().parents[1] / "src/krellbot/packs/modes/mode-rebalance.json"
    assert not lint_pack(source)
    # The v1 mode is descriptive. Its targets retain the historic 0.01% tolerance.
    original = basket()
    del original["execution"]
    original["schema_version"] = 1
    original["mode"]["targets"][0]["weight_pct"] = 49.999
    original["risk"]["max_account_pct"] = 25
    before = pack_sha256(original)
    assert not check_document(original)
    assert pack_sha256(original) == before


def test_preflight_preserves_the_existing_sixty_digit_execution_precision():
    # A stricter arithmetic rule could make a prior account impossible to close.
    pack = basket()
    pack["mode"]["targets"][0]["weight_pct"] = 80
    pack["mode"]["targets"][1]["weight_pct"] = 1e-100
    assert not check_document(pack)
    assert run(pack, recording())["fills"][0]["symbol"] == "BTC"
