"""Reproduce each chooser example at its original size and with less exposure."""

import json
from copy import deepcopy
from decimal import Decimal
from hashlib import sha256

from krellbot.backtest.receipt import pack_sha256
from krellbot.pack.lint import check_document
from tests.test_paper_plan_examples import PLANS, SCHEDULED, basket, examples, grid, margin, paper

PINS = PLANS.with_name("paperPlanRuns.json")


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def size(key, plan, smaller):
    """Change only the illustrated trade-off. Never mutate a shipped pack."""
    if key in SCHEDULED:
        budget = plan["execution"]["budget_schedule"]
        if smaller:
            budget["installment_quote"] = "50" if key == "scaled" else "10"
        return budget["installment_quote"] + " USD per cycle"
    if key == "basket":
        btc, _, cash = plan["mode"]["targets"]
        if smaller:
            btc["weight_pct"], cash["weight_pct"] = 25, 45
        return f"{btc['weight_pct']}% BTC / {cash['weight_pct']}% cash"
    if smaller:
        plan["risk"]["max_account_pct"] = 10
    return f"{plan['risk']['max_account_pct']}% account cap"


def scheduled(home, monkeypatch, key, plan):
    prices = {"recurring": ["1"] * 4, "scaled": ["10", "10", "10.6", "11.3"], "timed": ["9"] * 7}[key]
    home.mkdir()
    with monkeypatch.context() as patch:
        patch.setenv("KRELLBOT_HOME", str(home))
        paper.arm(home, plan)
        decisions = [paper.step(home, patch, *prices[:i]) for i in range(1, len(prices) + 1)]
    wallet = paper.fixture._wallet(home, "kraken")
    fills = [{k: row[k] for k in ("side", "price", "qty", "fee")} for row in wallet["recent_fills"]]
    return {
        "fills": fills,
        "cash": wallet["balances"]["USD"],
        "sha256": {
            "pack": pack_sha256(plan),
            "recording": digest(["10", *prices]),
            "decisions": digest(
                [{k: row[k] for k in ("bar_ms", "outcome", "reason", "allocated")} for row in decisions]
            ),
            "cash": digest([fills, wallet["balances"]]),
        },
    }


def replay(key, plan):
    if key == "basket":
        return basket.run(plan, basket.recording())
    if "grid" in plan["execution"]:
        tape = grid.recording()
        if key == "depth":
            for bar in tape["frames"]:
                bar["book"] = {"observed_at_ms": bar["ts_ms"] + 3600000, "asks": [], "bids": []}
            tape["frames"][3]["book"]["asks"] = [["8", "5"]]
        return grid.simulate(plan, tape)
    return margin.replay(plan, margin.tape(plan["execution"]["margin"]["product"]))


def trials(home, monkeypatch):
    output = {}
    for key, source in examples().items():
        versions = output[key] = []
        for smaller in (False, True):
            plan = deepcopy(source)
            label = size(key, plan, smaller)
            assert not check_document(plan)
            result = (
                scheduled(home / (key + str(smaller)), monkeypatch, key, plan)
                if key in SCHEDULED
                else replay(key, plan)
            )
            fills = result["fills"]
            first = fills[0]
            versions.append(
                {
                    "choice": label,
                    "side": first["side"],
                    "quantity": first["qty"],
                    "price": first["price"],
                    "fee": first["fee"],
                    "count": len(fills),
                    "cash": result["cash"],
                    "hashes": result["sha256"],
                }
            )
    return output


def test_every_plan_has_an_original_and_an_independently_reproduced_smaller_first_fill(
    home, fresh_keyring, monkeypatch
):
    pinned = json.loads(PINS.read_bytes())
    assert pinned == trials(home, monkeypatch)
    assert set(pinned) == set(examples())
    for key, (base, smaller) in pinned.items():
        assert base["hashes"]["pack"] == pack_sha256(examples()[key])
        assert base["hashes"]["recording"] == smaller["hashes"]["recording"]
        for field in ("pack", "decisions", "cash"):
            assert base["hashes"][field] != smaller["hashes"][field]
        assert 0 < Decimal(smaller["quantity"]) < Decimal(base["quantity"])
        assert smaller["side"] == base["side"]


if __name__ == "__main__":
    from pathlib import Path
    from tempfile import TemporaryDirectory

    import keyring
    from pytest import MonkeyPatch

    from tests.fakes.fake_keyring import FakeKeyring

    keyring.set_keyring(FakeKeyring())
    with TemporaryDirectory() as folder, MonkeyPatch.context() as patch:
        patch.setenv("HOME", folder)
        patch.setenv("USERPROFILE", folder)
        patch.setenv("KRELLBOT_HOME", folder)
        runs = trials(Path(folder), patch)
    rows = [
        f'  "{key}": [\n    {json.dumps(base)},\n    {json.dumps(small)}\n  ]' for key, (base, small) in runs.items()
    ]
    PINS.write_text("{\n" + ",\n".join(rows) + "\n}\n", encoding="utf-8")
