"""Each Strategies plan example is a plan main validates and runs where, and as, its own words say.

The examples ship in the workstation bundle (``planExamples.json``), apart from the three catalogue starters. A
scheduled example runs close by close through the real offline paper tick, which pins what it buys and sells and
where its one stop rests after each close. A replay example runs through the same local replay route its Strategies
panel calls. Every number in an example's words comes from its plan, so a change to either alone fails. Opening one
only fills the editor; nothing here arms through the examples.
"""

import json
import re
from decimal import ROUND_DOWN, Decimal
from pathlib import Path

import pytest

from krellbot.application.strategy import StrategyDraftService
from krellbot.backtest.receipt import pack_sha256
from krellbot.pack.lint import check_document
from krellbot.packs import catalogue
from tests import test_recurring_spot_orders as scheduled
from tests.test_ns06_api import _post_json
from tests.test_ns06_jobs import _auth_headers, _bootstrap_session, _build_app

pytestmark = pytest.mark.usefixtures("fresh_keyring")
EXAMPLES = Path(__file__).resolve().parents[1] / "frontend" / "src" / "features" / "strategies" / "planExamples.json"
HOUR = 3_600_000
REPLAYS = ("grid", "basket", "margin")


def examples() -> dict:
    return json.loads(EXAMPLES.read_text(encoding="utf-8"))


def replay_kind(pack: dict) -> str | None:
    return next((kind for kind in REPLAYS if kind in pack["execution"]), None)


def bars(prices, *, start=0):
    return [
        {"ts_ms": (start + i) * HOUR, "open": str(p), "high": str(p), "low": str(p), "close": str(p), "volume": "10"}
        for i, p in enumerate(prices)
    ]


def grid_recording(*, books: bool) -> dict:
    """SUI holds 11 and dips to 9.5 on the third bar, through the 10 USD buy and short of the 8 USD one.

    With books, that bar closes showing 3 SUI offered at 9.5, so the 10 USD level buys only those 3.
    """
    frames = bars([11, 11, 11, 11])
    frames[2] = {**frames[2], "low": "9.5"}
    if books:
        for frame in frames:
            frame["book"] = {"observed_at_ms": frame["ts_ms"] + HOUR, "asks": [], "bids": []}
        frames[2]["book"].update(asks=[["9.5", "3"]], bids=[["9.4", "1"]])
    return {"venue": "kraken", "pair": "SUIUSD", "timeframe": "1h", "cash": "1000", "fee_bps": 20, "frames": frames}


def basket_recording() -> dict:
    return {
        "venue": "kraken",
        "timeframe": "1h",
        "cash": "1000",
        "fee_bps": 40,
        "series": {"BTCUSD": bars([100] * 4), "ETHUSD": bars([10] * 4)},
    }


def margin_recording(product: str) -> dict:
    """BTC rises after the entry at the third bar's open (104): the stop stays where the entry put it."""
    prices = [100, 100, 104, 108, 112]
    return {
        "venue": "binance",
        "pair": "BTCUSDT",
        "timeframe": "1h",
        "cash": "1000",
        "fee_bps": 5,
        "frames": bars(prices),
        "marks": bars(prices),
        "instrument": {
            "venue": "binance",
            "pair": "BTCUSDT",
            "product": product,
            "quote": "USDT",
            "lot": "0.001",
            "max_leverage": 10,
            "maintenance_bps": 50,
            "liquidation_fee_bps": 50,
            "rate_period_bars": 1,
            "first_rate_ms": 0,
            "source": "public_recording",
        },
        "rates": [{"ts_ms": i * HOUR, "rate": "0.0001"} for i in range(len(prices))],
    }


def recording_for(pack: dict) -> dict:
    kind = replay_kind(pack)
    if kind == "grid":
        return grid_recording(books=pack["execution"]["grid"]["model"] == "depth_constrained")
    if kind == "basket":
        return basket_recording()
    return margin_recording(pack["execution"]["margin"]["product"])


def replay(home, pack: dict, tape: dict) -> tuple[int, dict, str]:
    drafts = StrategyDraftService(home)
    revision = drafts.create(pack)["revision_id"]
    assert drafts.validate(revision)["state"] == "validated"
    app = _build_app(home)
    path = f"/api/v1/strategies/drafts/{revision}/{replay_kind(pack)}-replay"
    status, _headers, body, _cookies = _post_json(app, path, tape, headers=_auth_headers(*_bootstrap_session(app)))
    return status, json.loads(body), revision


def test_every_example_is_a_plan_main_validates_and_runnable_only_where_it_says_scheduled_paper(home):
    drafts = StrategyDraftService(home)
    shown = examples()
    assert shown, "no plan examples"
    for key, example in shown.items():
        pack = example["pack"]
        assert example["runs"] in {"scheduled", "replay"}, key
        assert pack["schema_version"] == 1.1 and check_document(pack) == [], key
        saved = drafts.create(pack)
        assert saved["state"] == "draft" and saved["revision_id"] == pack_sha256(pack), key
        validated = drafts.validate(saved["revision_id"])
        assert validated["state"] == "validated" and validated["errors"] == [], key
        # Run opens only what the paper engine runs; every other example has its own replay panel.
        assert validated["runnable"] is (example["runs"] == "scheduled"), key
        assert (replay_kind(pack) is None) is (example["runs"] == "scheduled"), key
    assert not (home / "config.json").exists()


def n(value) -> str:
    """A plan number as the words write it: 25, 0.05, 40 (from 4000 basis points)."""
    return format(Decimal(str(value)).normalize(), "f")


def pct(bps) -> str:
    return n(Decimal(bps) / 100)


COUNTS = {2: "two", 3: "three"}


def cadence(every: int) -> str:
    return "on each hourly close" if every == 1 else f"every {every} hourly closes"


def described(pack: dict) -> tuple[list[str], list[str]]:
    """What an example's words must say about its plan: phrases for "does", then for "cap".

    Every number the words use is in one of these phrases, built from the plan.
    """
    assert pack["timeframe"] == "1h"  # The words say "hourly".
    risk, execution = pack["risk"], pack["execution"]
    stop, account = n(risk["stop"]["pct"]), n(risk["max_account_pct"])
    base = re.sub(r"USDT?$", "", pack["markets"][0]["pair"])
    entries = execution["entries"]
    if "budget_schedule" in execution:
        schedule = execution["budget_schedule"]
        amount, cap, due = n(schedule["installment_quote"]), n(schedule["cap_quote"]), cadence(schedule["every_bars"])
        caps = [
            f"At most {cap} USD for each start or applied revision, and never more than {account}% of the simulated balance you start with."
        ]
        rule = f"{stop}% below the close of the first buy"
        if "limit_model" in execution:
            (limit,) = entries
            price = n(limit["limit_price"])
            return [
                f"A limit buy of up to {amount} USD of {base} is due {due}.",
                f"both at or under {price} USD, on the bar that places it or the next {limit['timeout_bars']}.",
                f"The whole position is sold {execution['time_exit_bars']} bars after the first buy.",
                f"{rule}, raised to {stop}% below each later close where the entry rule holds.",
                f"{price} USD is an illustrative price",
            ], caps
        if "take_profits" in execution:
            first, second = (pct(entry["weight_bps"]) for entry in entries)
            (gain, part), (top, last) = ((pct(t["gain_bps"]), pct(t["weight_bps"])) for t in execution["take_profits"])
            rest = "the rest" if Decimal(part) + Decimal(last) == 100 else f"{last}% of it"
            trail = pct(execution["trailing_stop_bps"])
            always = ", which here is always" if Decimal(trail) <= Decimal(stop) else ""
            return [
                f"{COUNTS[len(entries)].capitalize()} market buys of {base} share up to {amount} USD: {first}% of it, then {second}%.",
                f"A buy is due {due}, but a due buy waits while the stop is at or above the close",
                f"at least {gain}% more than the average buy price, it sells {part}% of the position, and at {top}% it sells {rest}.",
                f"{stop}% below each close where the entry rule holds, or {trail}% below the highest price since the first buy where that is higher{always}.",
            ], caps
        (entry,) = entries
        assert entry["order_type"] == "market"
        return [
            f"A buy of up to {amount} USD of {base} at market is due {due}.",
            f"Each buy adds to one position until {cap} USD is spent.",
            f"It starts {rule} and rises to {stop}% below each later close where the entry rule holds.",
            f"even after the {cap} USD is spent",
        ], caps
    if "grid" in execution:
        (low, high), (sell_low, sell_high) = (
            (n(e["limit_price"]) for e in entries),
            (n(p) for p in execution["grid"]["sell_limits"]),
        )
        weights = {pct(e["weight_bps"]) for e in entries}
        share = (
            f"at most {weights.pop()}% of that for each level."
            if len(weights) == 1
            else "an unequal share for each level."
        )
        levels = f"a buy at {low} sells at {sell_low}, and a buy at {high} sells at {sell_high}."
        orders = (
            [f"rests {COUNTS[len(entries)]} limit buys of {base}, at {low} and {high} USD.", levels]
            if execution["grid"]["model"] == "grid_cross"
            else [f"limit buys of {base} rest at {low} and {high} USD, {levels}"]
        )
        return [*orders, f"Each level's stop sits {stop}% below its buy price and does not move."], [
            f"{account}% of the recording's starting cash, fees included: {share}"
        ]
    if "basket" in execution:
        (coin, a), (other, b), (cash, c) = ((t["symbol"], n(t["weight_pct"])) for t in pack["mode"]["targets"])
        allows = "allows" if Decimal(a) + Decimal(b) <= Decimal(account) else "does not allow"
        return [
            f"Holds {a}% {coin}, {b}% {other} and {c}% {cash} from one shared cash balance.",
            f"more than {n(pack['mode']['threshold_pct'])} percentage points from its target",
            f"Each coin's stop sits {stop}% below the highest price it was bought at since it last sold out.",
        ], [
            f"The {coin} and {other} targets together are {n(Decimal(a) + Decimal(b))}% of the basket's value, which its {account}% account cap {allows}.",
            f"The other {c}% stays in {cash}",
        ]
    margin = execution["margin"]
    leverage, short = margin["leverage"], margin["side"] == "short"
    lead = (
        f"borrows {base} and sells it short at {leverage}× leverage"
        if margin["product"] == "spot_margin_short"
        else f"{'sells' if short else 'buys'} {base} perpetual contracts {'short ' if short else ''}at {leverage}× leverage"
    )
    carry = "pays borrow interest" if margin["product"] == "spot_margin_short" else "pays or receives funding"
    return [
        lead,
        carry,
        f"a stop {stop}% {'above' if short else 'below'} the entry price, which does not move",
    ], [
        f"At most {account}% of the cash goes to margin and fees, so at {leverage}× leverage the position is worth up to about {n(Decimal(account) * leverage)}% of the cash."
    ]


def unexplained(text: str, phrases: list[str]) -> str:
    """The text left after each phrase is found once and taken out."""
    for phrase in phrases:
        assert phrase in text, phrase
        text = text.replace(phrase, "", 1)
    return text


def test_every_number_in_an_examples_words_comes_from_its_plan():
    shown = examples()
    for key, example in shown.items():
        does, cap = described(example["pack"])
        for words, phrases in ((example["does"], does), (example["cap"], cap)):
            left = unexplained(words, phrases)
            assert not re.search(r"\d", left), (key, left)
        assert not re.search(r"\d", example["needs"] + example["title"]), key
    # "The levels of Grid on candles": the book grid rests the same orders.
    assert shown["book"]["does"].startswith("The levels of Grid on candles: ")
    assert shown["book"]["pack"]["execution"]["entries"] == shown["grid"]["pack"]["execution"]["entries"]
    assert (
        shown["book"]["pack"]["execution"]["grid"]["sell_limits"]
        == shown["grid"]["pack"]["execution"]["grid"]["sell_limits"]
    )


def numbers(node, path=()):
    """Every number in a plan, with its path: weights, prices, bar counts, caps, gains and the trail."""
    if isinstance(node, dict):
        for name, value in node.items():
            yield from numbers(value, (*path, name))
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from numbers(value, (*path, index))
    elif isinstance(node, bool):
        return
    elif isinstance(node, (int, float)) or (isinstance(node, str) and re.fullmatch(r"\d+(\.\d+)?", node)):
        yield path, node


def changed(pack: dict, path: tuple, value) -> dict:
    copy = json.loads(json.dumps(pack))
    node = copy
    for step in path[:-1]:
        node = node[step]
    node[path[-1]] = str(Decimal(value) * 2) if isinstance(value, str) else value * 2
    return copy


def test_changing_any_number_in_a_plan_leaves_its_words_wrong():
    for key, example in examples().items():
        pack = example["pack"]
        plan = {name: pack[name] for name in ("risk", "execution", "mode") if name in pack}
        found = list(numbers(plan))
        assert found, key
        for path, value in found:
            if (
                path[:2] == ("execution", "entries")
                and path[-1] == "weight_bps"
                and len(pack["execution"]["entries"]) == 1
            ):
                continue  # One entry always carries all 10,000 basis points.
            does, cap = described(changed(pack, path, value))
            words = example["does"] + " " + example["cap"]
            assert not all(phrase in words for phrase in does + cap), (key, path)


def test_the_examples_stay_apart_from_the_three_catalogue_starters():
    starters = {row["id"] for row in catalogue.list_examples()}
    for key, example in examples().items():
        pack = example["pack"]
        assert pack["id"] not in starters, key
        # The Editor reads these marks as a catalogue starter (``starterIdOf``).
        assert not pack["origin"].startswith("Shipped starter example."), key


@pytest.mark.parametrize(
    ("key", "closes", "rows"),
    [
        pytest.param(
            "recurring",
            ["10", "12", "14", "16", "18"],
            [
                ("filled", "8.50"),
                ("filled", "10.20"),
                ("filled", "11.90"),
                ("cap_reached", "13.60"),
                ("cap_reached", "15.30"),
            ],
            id="recurring-stop-follows-each-higher-close-after-the-cap",
        ),
        pytest.param(
            "scaled",
            ["10", "10.2", "10.4", "10.6", "10.8", "11.3"],
            [
                ("filled", "9.80"),
                ("filled", "9.99"),
                ("cap_reached", "10.19"),
                ("cap_reached", "10.38"),
                ("take_profit", "10.58"),
                ("take_profit", None),
            ],
            id="scaled-trail-follows-the-highs-then-two-sales",
        ),
        pytest.param(
            "scaled",
            ["10", "9.9", "10"],
            [("filled", "9.80"), ("filled", "9.80"), ("cap_reached", "9.80")],
            id="scaled-trail-holds-above-the-15-percent-rule-on-a-dip",
        ),
        pytest.param(
            "timed",
            ["11", "11", "11"],
            [("limit_waiting", None), ("limit_waiting", None), ("limit_expired", None)],
            id="timed-limit-expires-unfilled",
        ),
        pytest.param(
            "timed",
            ["9", "9", "10", "11", "12", "13", "14"],
            [
                ("filled", "7.65"),
                ("not_due", "7.65"),
                ("not_due", "8.50"),
                ("not_due", "9.35"),
                ("not_due", "10.20"),
                ("limit_waiting", "11.05"),
                ("time_exit", None),
            ],
            id="timed-stop-follows-each-higher-close-until-the-time-exit",
        ),
    ],
)
def test_a_scheduled_example_runs_close_by_close_through_the_offline_paper_tick(home, monkeypatch, key, closes, rows):
    """After each close: what the plan decided, and the price of the one stop resting on the position (or none)."""
    scheduled.arm(home, examples()[key]["pack"])
    seen, slots = [], []
    for n in range(1, len(closes) + 1):
        slots.append(scheduled.step(home, monkeypatch, *closes[:n]))
        wallet = scheduled.fixture._wallet(home, "kraken")
        stops = wallet["open_orders"]
        assert len(stops) <= 1, stops
        if stops:
            # One stop covers everything the strategy holds.
            assert Decimal(stops[0]["qty"]) == Decimal(wallet["balances"]["SUI"])
        seen.append((slots[-1]["reason"], stops[0]["stop_price"] if stops else None))
    assert seen == rows
    sides = [(fill["side"], Decimal(fill["qty"])) for fill in wallet["recent_fills"]]
    if key == "recurring":
        # Up to 25 USD a close until 60 USD is spent.
        assert [slot["allocated"] for slot in slots] == ["25", "50", "60", "60", "60"]
        assert [side for side, _ in sides] == ["buy", "buy", "buy"]
    elif key == "scaled":
        # 40% then 60% of 100 USD.
        assert [slot["budget"] for slot in slots[:2]] == ["40", "60"]
        if len(sides) == 4:
            # 30% of the position at the first target, the rest at the second.
            (_, first), (_, second), (sale, part), (last, rest) = sides
            assert (sale, last) == ("sell", "sell")
            assert part == (Decimal("0.3") * (first + second)).quantize(Decimal("0.001"), rounding=ROUND_DOWN)
            assert part + rest == first + second
    elif seen[0][0] == "filled":
        # Bought on the first close, sold whole 6 bars later.
        assert [side for side, _ in sides] == ["buy", "sell"] and sides[0][1] == sides[1][1]
    else:
        assert sides == []


@pytest.mark.parametrize("key", [key for key, example in examples().items() if example["runs"] == "replay"])
def test_a_replay_example_runs_through_its_strategies_replay_route(home, key):
    pack = examples()[key]["pack"]
    status, answer, revision = replay(home, pack, recording_for(pack))
    assert status == 200, answer
    result = answer["result"]
    assert answer["revision_id"] == revision and result["sha256"]["pack"] == revision
    kind = replay_kind(pack)
    if kind == "grid":
        assert result["model"]["id"] == pack["execution"]["grid"]["model"]
        (buy,) = result["fills"]
        assert (buy["side"], buy["level"], buy["price"]) == ("buy", 1, "10")
        if result["model"]["id"] == "depth_constrained":
            assert Decimal(buy["qty"]) == 3  # No more than the book showed.
        # The level's stop sits 30% below its buy price.
        assert Decimal(result["levels"][0]["stop"]) == 7
    elif kind == "basket":
        assert {(fill["symbol"], fill["side"]) for fill in result["fills"]} == {("BTC", "buy"), ("ETH", "buy")}
        # Each coin's stop sits 20% below its buy price: BTC bought at 100, ETH at 10.
        stops = {row["symbol"]: row.get("stop") for row in result["weights"]}
        assert (Decimal(stops["BTC"]), Decimal(stops["ETH"])) == (80, 8)
    else:
        margin = pack["execution"]["margin"]
        assert result["product"] == margin["product"] and result["side"] == margin["side"]
        # As many whole lots as 20% of the cash covers in margin and fee, at 2x leverage, at the next open.
        (entry,) = result["fills"]
        assert (entry["side"], entry["price"], entry["qty"]) == (
            "buy" if margin["side"] == "long" else "sell",
            "104",
            "3.842",
        )
        # A stop 10% from the entry price, which stays put while the price rises.
        held = [(row["reason"], row["stop"]) for row in result["decisions"]]
        stop = "93.6" if margin["side"] == "long" else "114.4"
        assert held == [("warmup", None), ("entry", stop), ("hold", stop), ("hold", stop)]
    assert not (home / "config.json").exists()


def test_only_the_book_grid_says_it_needs_an_order_book_and_its_replay_refuses_candles_alone(home):
    shown = examples()
    for key, example in shown.items():
        model = example["pack"]["execution"].get("grid", {}).get("model")
        assert ("order book at every bar close" in example["needs"]) is (model == "depth_constrained"), key
    (book,) = [example["pack"] for example in shown.values() if "order book at every" in example["needs"]]
    status, answer, _ = replay(home, book, grid_recording(books=False))
    assert status == 400 and answer["error"]["code"] == "invalid_grid_recording"
