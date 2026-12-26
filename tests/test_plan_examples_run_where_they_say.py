"""Each Strategies plan example is a plan main validates and runs where its own words say.

The examples ship in the workstation bundle (``planExamples.json``), apart from the three catalogue starters. A
scheduled example buys through the real offline paper tick. A replay example runs through the same local replay
route its Strategies panel calls. Opening one only fills the editor; nothing here arms through the examples.
"""

import json
from decimal import Decimal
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
    return {
        "venue": "binance",
        "pair": "BTCUSDT",
        "timeframe": "1h",
        "cash": "1000",
        "fee_bps": 5,
        "frames": bars([100] * 4),
        "marks": bars([100] * 4),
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
        "rates": [{"ts_ms": i * HOUR, "rate": "0.0001"} for i in range(4)],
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


def test_the_examples_stay_apart_from_the_three_catalogue_starters():
    starters = {row["id"] for row in catalogue.list_examples()}
    for key, example in examples().items():
        pack = example["pack"]
        assert pack["id"] not in starters, key
        # The Editor reads these marks as a catalogue starter (``starterIdOf``).
        assert not pack["origin"].startswith("Shipped starter example."), key


@pytest.mark.parametrize(
    ("key", "closes", "reasons"),
    [
        ("recurring", ["10"] * 4, ["filled", "filled", "filled", "cap_reached"]),
        ("scaled", ["10", "10", "10.6", "11.3"], ["filled", "filled", "take_profit", "take_profit"]),
        ("timed", ["11"] * 3, ["limit_waiting", "limit_waiting", "limit_expired"]),
        ("timed", ["9"] * 7, ["filled", "not_due", "not_due", "not_due", "not_due", "filled", "time_exit"]),
    ],
)
def test_a_scheduled_example_buys_through_the_offline_paper_tick(home, monkeypatch, key, closes, reasons):
    scheduled.arm(home, examples()[key]["pack"])
    slots = [scheduled.step(home, monkeypatch, *closes[:n]) for n in range(1, len(closes) + 1)]
    assert [slot["reason"] for slot in slots] == reasons
    wallet = scheduled.fixture._wallet(home, "kraken")
    if key == "recurring":
        # Up to 25 USD a close until the 60 USD cap; one stop covers everything bought.
        assert [slot["allocated"] for slot in slots] == ["25", "50", "60", "60"]
        (stop,) = wallet["open_orders"]
        assert Decimal(stop["qty"]) == Decimal(wallet["balances"]["SUI"])
    elif key == "scaled":
        # 40% then 60% of 100 USD, then the 5% and 10% sales.
        assert [slot["budget"] for slot in slots[:2]] == ["40", "60"]
        assert [row["side"] for row in wallet["recent_fills"]] == ["buy", "buy", "sell", "sell"]
    else:
        assert not wallet["open_orders"]
        assert len(wallet["recent_fills"]) == (0 if reasons[-1] == "limit_expired" else 3)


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
    elif kind == "basket":
        assert {(fill["symbol"], fill["side"]) for fill in result["fills"]} == {("BTC", "buy"), ("ETH", "buy")}
    else:
        margin = pack["execution"]["margin"]
        assert result["product"] == margin["product"] and result["side"] == margin["side"]
        assert result["fills"], result
    assert not (home / "config.json").exists()


def test_only_the_book_grid_says_it_needs_an_order_book_and_its_replay_refuses_candles_alone(home):
    shown = examples()
    for key, example in shown.items():
        model = example["pack"]["execution"].get("grid", {}).get("model")
        assert ("order book at every bar close" in example["needs"]) is (model == "depth_constrained"), key
    (book,) = [example["pack"] for example in shown.values() if "order book at every" in example["needs"]]
    status, answer, _ = replay(home, book, grid_recording(books=False))
    assert status == 400 and answer["error"]["code"] == "invalid_grid_recording"
