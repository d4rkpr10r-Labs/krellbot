"""Each Strategies plan example's two example runs are today's engine answers on made-up prices.

``runs()`` runs every plan example in ``planExamples.json`` twice over one made-up recording: as shipped, and with
one setting changed (the amount per buy of a scheduled plan, the basket's BTC weight, or the account cap of the
rest). A scheduled plan runs close by close through the real offline paper tick, in a private temporary home with
made-up order rules; the others run through their own replay engines. It keeps only what the example runs show,
with what each pair started from read back from the runs: a scheduled plan's candles and starting cash, each of its
fills checked against the fee and slippage the screen states, and a margin plan's carry rate. The shipped file must
equal it, so a changed engine answer, a changed example, or an example added without runs fails here before the
screen can show it. After an intended change, rewrite the file, then review the diff and the sentences in
docs/offline-examples.md:

    uv run python -m tests.test_plan_example_runs_match_the_engine

Every price is made up and every figure a local simulation, never market performance.
"""

import json
import sys
from copy import deepcopy
from decimal import Decimal
from pathlib import Path

import pytest

from krellbot.application.basket import replay_basket
from krellbot.application.margin_replay import replay_margin
from krellbot.application.paper import base_quote
from krellbot.backtest.receipt import pack_sha256
from krellbot.data.cache import read_cache
from krellbot.execution.grid import replay_grid
from krellbot.pack.lint import check_document
from krellbot.venues.paper import SLIPPAGE_BPS, _fee_bps_for
from tests import test_recurring_spot_orders as paper

pytestmark = pytest.mark.usefixtures("fresh_keyring")
EXAMPLES = Path(__file__).resolve().parents[1] / "frontend" / "src" / "features" / "strategies" / "planExamples.json"
RUNS = EXAMPLES.with_name("planExampleRuns.json")
HOUR = 3_600_000
# Every replay recording starts with this cash. A scheduled plan's comes from ``paper.arm``, read back from its run.
CASH = "1000"

# The other value of each example's one changed setting: USD per buy, the BTC weight or the account cap, in percent.
OTHER = {
    "recurring": "10",
    "scaled": "50",
    "timed": "10",
    "grid": 10,
    "book": 10,
    "basket": 25,
    "borrowedShort": 10,
    "longPerpetual": 10,
    "shortPerpetual": 10,
}
# A scheduled plan's made-up closes. ``paper.step`` puts a first bar at 10 USD before them.
CLOSES = {"recurring": ["10"] * 4, "scaled": ["10"] * 4, "timed": ["9"] * 7}


def examples() -> dict:
    return json.loads(EXAMPLES.read_text(encoding="utf-8"))


def setting(pack: dict) -> str:
    execution = pack["execution"]
    if "budget_schedule" in execution:
        return "installment"
    return "weight" if "basket" in execution else "account_cap"


def value(pack: dict):
    kind = setting(pack)
    if kind == "installment":
        return pack["execution"]["budget_schedule"]["installment_quote"]
    return pack["mode"]["targets"][0]["weight_pct"] if kind == "weight" else pack["risk"]["max_account_pct"]


def changed(pack: dict, other) -> dict:
    """The plan with its one setting changed. The basket's first coin gives weight to, or takes it from, its cash."""
    plan = deepcopy(pack)
    kind = setting(plan)
    if kind == "installment":
        plan["execution"]["budget_schedule"]["installment_quote"] = other
    elif kind == "weight":
        coin, *_, cash = plan["mode"]["targets"]
        assert cash["symbol"] == "USD"
        cash["weight_pct"] += coin["weight_pct"] - other
        coin["weight_pct"] = other
    else:
        plan["risk"]["max_account_pct"] = other
    return plan


def bars(prices, *, low=None) -> list[dict]:
    """Made-up hourly candles that open, close and range at one price, but ``low`` where it is given by bar."""
    low = low or {}
    return [
        {
            "ts_ms": i * HOUR,
            "open": str(p),
            "high": str(p),
            "low": str(low.get(i, p)),
            "close": str(p),
            "volume": "10",
        }
        for i, p in enumerate(prices)
    ]


def recording(pack: dict) -> dict:
    """One made-up recording per kind of replay."""
    execution = pack["execution"]
    if "grid" in execution:
        # SUI holds 11 and trades down to 9.5 on bar 2, through the 10 USD buy and short of the 8 USD one.
        frames = bars([11, 11, 11, 11], low={2: "9.5"})
        if execution["grid"]["model"] == "depth_constrained":
            # Each close records a book; bar 2's shows 7 SUI offered at 9.5 USD.
            for frame in frames:
                frame["book"] = {"observed_at_ms": frame["ts_ms"] + HOUR, "asks": [], "bids": []}
            frames[2]["book"].update(asks=[["9.5", "7"]], bids=[["9.4", "1"]])
        return {"venue": "kraken", "pair": "SUIUSD", "timeframe": "1h", "cash": CASH, "fee_bps": 20, "frames": frames}
    if "basket" in execution:
        series = {"BTCUSD": bars([100] * 4), "ETHUSD": bars([10] * 4)}
        return {"venue": "kraken", "timeframe": "1h", "cash": CASH, "fee_bps": 40, "series": series}
    # BTC rises after the position opens at bar 2's open of 104 USDT.
    prices = [100, 100, 104, 108, 112]
    instrument = {
        "venue": "binance",
        "pair": "BTCUSDT",
        "product": execution["margin"]["product"],
        "quote": "USDT",
        "lot": "0.001",
        "max_leverage": 10,
        "maintenance_bps": 50,
        "liquidation_fee_bps": 50,
        "rate_period_bars": 1,
        "first_rate_ms": 0,
        "source": "public_recording",
    }
    return {
        "venue": "binance",
        "pair": "BTCUSDT",
        "timeframe": "1h",
        "cash": CASH,
        "fee_bps": 5,
        "frames": bars(prices),
        "marks": bars(prices),
        "instrument": instrument,
        "rates": [{"ts_ms": i * HOUR, "rate": "0.0001"} for i in range(len(prices))],
    }


def fill(side: str, asset: str, qty: str, price: str) -> dict:
    return {"side": side, "asset": asset, "qty": qty, "price": price}


def total(fees) -> str:
    return format(sum((Decimal(fee) for fee in fees), Decimal(0)), "f")


def priced(fills: list[dict], candles, *, fee_bps: int, slippage_bps: int) -> None:
    """Each fill's price and fee are the stated slippage and fee, rounded down to the step the fill's price shows."""
    for row in fills:
        price, qty, fee = Decimal(row["price"]), Decimal(row["qty"]), Decimal(row["fee"])
        step = Decimal(1).scaleb(price.as_tuple().exponent)
        # The tick fills at the close of the last bar that had closed.
        close = [bar.close for bar in candles if bar.ts_ms + HOUR <= row["ts_ms"]][-1]
        against = 1 if row["side"] == "buy" else -1
        slipped = close * (1 + against * Decimal(slippage_bps) / 10_000)
        assert price <= slipped < price + step, row
        exact = qty * price * fee_bps / 10_000
        assert fee <= exact < fee + step, row


def scheduled(home: Path, monkeypatch, pack: dict, closes: list[str], **stated) -> tuple[dict, dict]:
    """A scheduled plan's run through the offline paper tick, close by close, in a home of its own.

    Also returns what the run started from, read back from it: the candles the tick read last and the cash before
    its fills. Every fill must follow the ``stated`` fee and slippage.
    """
    # The paper helpers arm and tick Kraken SUI/USD only, with made-up order rules and a simulated wallet.
    assert pack["markets"] == [paper.MARKET]
    home.mkdir(parents=True)
    with monkeypatch.context() as patch:
        patch.setenv("KRELLBOT_HOME", str(home))
        paper.arm(home, pack)
        for n in range(1, len(closes) + 1):
            paper.step(home, patch, *closes[:n])
    venue, pair = paper.MARKET["venue"], paper.MARKET["pair"]
    base, quote = base_quote(pair)
    wallet = paper.fixture._wallet(home, venue)
    fills = wallet["recent_fills"]
    assert {row["fee_asset"] for row in fills} == {quote}
    candles, _sha256 = read_cache(home, venue, pair, pack["timeframe"])
    priced(fills, candles, **stated)
    # Nothing was held before the first fill, and every fill is here.
    held = wallet["balances"][base]
    bought = sum((Decimal(row["qty"]) * (1 if row["side"] == "buy" else -1) for row in fills), Decimal(0))
    assert Decimal(held) == bought
    spent = sum(
        (
            Decimal(row["qty"]) * Decimal(row["price"]) * (1 if row["side"] == "buy" else -1) + Decimal(row["fee"])
            for row in fills
        ),
        Decimal(0),
    )
    start = Decimal(wallet["balances"][quote]) + spent
    first = fills[0]
    run = {
        "first": fill(first["side"], base, first["qty"], first["price"]),
        "fills": len(fills),
        "fees": total(row["fee"] for row in fills),
        "cash": wallet["balances"][quote],
        "held": [{"asset": base, "qty": held}] if Decimal(held) else [],
        "collateral": None,
    }
    return run, {"bars": len(candles), "cash": format(start.normalize(), "f")}


def replayed(pack: dict, tape: dict) -> tuple[dict, dict]:
    """A replay plan's run through its own replay engine, and the carry rate a margin run settled, as basis points."""
    execution = pack["execution"]
    base, _quote = base_quote(pack["markets"][0]["pair"])
    if "grid" in execution:
        result = replay_grid(pack, tape)
        first = result["fills"][0]
        held = sum((Decimal(level["held"]) for level in result["levels"]), Decimal(0))
        return {
            "first": fill(first["side"], base, first["qty"], first["price"]),
            "fills": len(result["fills"]),
            "fees": total(row["fee"] for row in result["fills"]),
            "cash": result["cash"],
            "held": [{"asset": base, "qty": format(held, "f")}] if held else [],
            "collateral": None,
        }, {"carry_bps": None}
    if "basket" in execution:
        result = replay_basket(pack, tape)
        first = result["fills"][0]
        return {
            "first": fill(first["side"], first["symbol"], first["qty"], first["price"]),
            "fills": len(result["fills"]),
            "fees": total(row["fee"] for row in result["fills"]),
            "cash": result["cash"],
            "held": [
                {"asset": row["symbol"], "qty": row["quantity"]}
                for row in result["weights"]
                if row["symbol"] != result["quote"] and Decimal(row["quantity"])
            ],
            "collateral": None,
        }, {"carry_bps": None}
    result = replay_margin(pack, tape)
    first = result["fills"][0]
    # A short holds a negative quantity.
    open_ = Decimal(result["signed_quantity"]) != 0
    # One made-up rate each hourly bar, as borrow interest or funding, and every settlement moves the collateral.
    assert tape["timeframe"] == "1h" and tape["instrument"]["rate_period_bars"] == 1
    assert result["carry"] and all(Decimal(row["collateral_change"]) for row in result["carry"])
    (rate,) = {Decimal(row["rate"]) * 10_000 for row in result["carry"]}
    assert rate == int(rate)
    return {
        "first": fill(first["side"], base, first["qty"], first["price"]),
        "fills": len(result["fills"]),
        "fees": total(row["fee"] for row in result["fills"]),
        "cash": result["cash"],
        "held": [{"asset": base, "qty": result["signed_quantity"]}] if open_ else [],
        "collateral": result["collateral"] if open_ else None,
    }, {"carry_bps": int(rate)}


def runs(root: Path, monkeypatch) -> dict:
    """Every plan example, as shipped and with its one setting changed, on the same made-up prices."""
    # The paper engine's own fee and slippage, which every scheduled fill must show.
    stated = {"fee_bps": _fee_bps_for(paper.MARKET["venue"]), "slippage_bps": SLIPPAGE_BPS}
    shown = {}
    for key, example in examples().items():
        original = example["pack"]
        kind = setting(original)
        pair, seen = [], []
        for plan in (original, changed(original, OTHER[key])):
            assert check_document(plan) == [], key
            if kind == "installment":
                run, started = scheduled(root / f"{key}-{len(pair)}", monkeypatch, plan, CLOSES[key], **stated)
                started = {**started, **stated, "carry_bps": None}
            else:
                tape = recording(plan)
                run, started = replayed(plan, tape)
                count = len(next(iter(tape["series"].values()))) if "series" in tape else len(tape["frames"])
                terms = {"bars": count, "cash": tape["cash"], "fee_bps": tape["fee_bps"], "slippage_bps": None}
                started = {**terms, **started}
            pair.append({"value": value(plan), **run})
            seen.append(started)
        # Both runs started alike.
        assert seen[0] == seen[1], key
        quote = base_quote(original["markets"][0]["pair"])[1]
        shown[key] = {"pack_sha256": pack_sha256(original), "setting": kind, "quote": quote, **seen[0], "runs": pair}
    return {"schema": 1, "examples": shown}


def paths(node, path=()):
    if isinstance(node, dict):
        return set().union(*(paths(child, (*path, name)) for name, child in node.items())) or {path}
    if isinstance(node, list):
        return set().union(*(paths(child, (*path, i)) for i, child in enumerate(node))) or {path}
    return {path}


def lookup(node, path):
    for step in path:
        try:
            node = node[step]
        except (KeyError, IndexError, TypeError):
            return None
    return node


def test_the_shipped_plan_example_runs_are_todays_engine_answers_for_every_plan_example(home, monkeypatch):
    shipped = json.loads(RUNS.read_text(encoding="utf-8"))
    assert shipped == runs(home, monkeypatch)
    assert list(shipped["examples"]) == list(examples())


def test_the_two_runs_differ_in_one_setting_and_in_what_it_changes():
    shipped = json.loads(RUNS.read_text(encoding="utf-8"))["examples"]
    for key, example in examples().items():
        original = example["pack"]
        other = changed(original, OTHER[key])
        differences = [path for path in paths(original) | paths(other) if lookup(original, path) != lookup(other, path)]
        # The basket's cash target takes up the weight its first coin gives up.
        assert len(differences) == (2 if setting(original) == "weight" else 1), (key, differences)
        first, second = shipped[key]["runs"]
        assert (first["value"], second["value"]) == (value(original), OTHER[key]), key
        # The same prices: each run's first fill is the same order at the same price, sized differently.
        assert {k: v for k, v in first["first"].items() if k != "qty"} == {
            k: v for k, v in second["first"].items() if k != "qty"
        }, key
        for field in ("cash", "fees"):
            assert Decimal(first[field]) != Decimal(second[field]), (key, field)


def test_an_example_added_or_changed_without_new_runs_fails(home, monkeypatch):
    shipped = json.loads(RUNS.read_text(encoding="utf-8"))["examples"]
    shown = examples()

    added = {"addedLater": deepcopy(shown["grid"]), **deepcopy(shown)}
    monkeypatch.setattr(sys.modules[__name__], "examples", lambda: deepcopy(added))
    with pytest.raises(KeyError, match="addedLater"):
        runs(home / "added", monkeypatch)

    # A change no run shows still changes the digest the runs keep.
    edited = deepcopy(shown)
    edited["grid"]["pack"]["risk"]["stop"]["pct"] = 31
    monkeypatch.setattr(sys.modules[__name__], "examples", lambda: deepcopy(edited))
    again = runs(home / "edited", monkeypatch)["examples"]
    assert again["grid"]["runs"] == shipped["grid"]["runs"]
    assert again["grid"]["pack_sha256"] != shipped["grid"]["pack_sha256"]


if __name__ == "__main__":
    from tempfile import TemporaryDirectory

    import keyring

    from tests.fakes.fake_keyring import FakeKeyring

    keyring.set_keyring(FakeKeyring())
    with TemporaryDirectory() as folder, pytest.MonkeyPatch.context() as patch:
        for name in ("HOME", "USERPROFILE", "KRELLBOT_HOME"):
            patch.setenv(name, folder)
        answers = runs(Path(folder), patch)
    RUNS.write_text(json.dumps(answers, indent=2) + "\n", encoding="utf-8", newline="\n")
