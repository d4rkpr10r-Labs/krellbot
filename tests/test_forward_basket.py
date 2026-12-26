"""A validated basket receives the next bar of every market at once, in one shared paper wallet."""

import hashlib
import json
from decimal import Decimal

import pytest

from krellbot.application import forward, global_loss, live_gate
from krellbot.application.basket import replay_basket
from krellbot.application.exposure import paper_exposure
from krellbot.backtest.receipt import pack_sha256
from tests.test_basket_replay import _with_markets, bars, basket, recording
from tests.test_forward_grid import H, Session
from tests.test_forward_paper_api import _watch_reads
from tests.test_forward_paper_store import _holding
from tests.test_grid_api import MIB, _marked_validated, _send
from tests.test_grid_replay import recording as grid_recording
from tests.test_ns06_jobs import _auth_headers, _bootstrap_session, _build_app, _post_json

LIMIT = {"revision": 0, "limits": {"USD": "1000"}, "max_age_seconds": 7200}


def two_markets(btc=(10, 10, 10, 10, 20, 20, 20, 20), eth=(5,) * 8):
    """Bar 3 buys both assets, BTC doubles at bar 4 and stays there, and ETH holds at 5."""
    return {**recording(), "series": {"BTCUSD": bars(list(btc)), "ETHUSD": bars(list(eth))}}


class Basket(Session):
    """The grid tests' tab and clock on a basket revision. Bar i of every market closes at (i + 1) hours."""

    def __init__(self, home, monkeypatch, tape=None, plan=None, share=None):
        super().__init__(home, monkeypatch, plan or basket(), tape or two_markets(), share=share)

    def sample(self, i, seed=False):
        series = self.tape["series"]
        if seed:
            return {**self.tape, "series": {pair: rows[:i] for pair, rows in series.items()}}
        return {
            "venue": self.tape["venue"],
            "timeframe": self.tape["timeframe"],
            "series": {pair: rows[i : i + 1] for pair, rows in series.items()},
        }


def trades(row):
    return [(fill["bar"], fill["symbol"], fill["side"], fill["reason"]) for fill in row["result"]["fills"]]


def account(session):
    return session.home / "run" / "forward-v1" / f"{session.id}.json"


def replayed(session, frozen, **close):
    """The one-shot replay of the account's bars so far, with the bars it froze, as a forward answer."""
    tape = forward._load(session.home, session.id)[1]["tape"]
    result = replay_basket(session.drafts.get(session.id)["pack"], {**tape, "frozen_ms": frozen}, **close)
    return {**result, "mode": "forward_paper"}


def test_one_wallet_trades_bar_by_bar_exactly_as_its_recording_replays_in_one_call(home, monkeypatch):
    s = Basket(home, monkeypatch)
    first = s.start()
    assert first["status"] == "active" and first["blocked"] and first["next_close_ms"] == 4 * H
    assert first["result"]["fills"] == [] and first["result"]["mode"] == "forward_paper"
    assert first["result"]["model"]["id"] == "basket_next_open"
    rows = {i: s.tick(i) for i in range(3, 8)}
    assert trades(rows[3]) == [(3, "BTC", "buy", "rebalance"), (3, "ETH", "buy", "rebalance")]
    # Bar 4 sells the doubled BTC and buys ETH with the cash bar 3 left: one wallet carries on.
    assert trades(rows[7])[2:] == [(4, "BTC", "sell", "rebalance"), (4, "ETH", "buy", "rebalance")]
    assert not any(row["blocked"] for row in rows.values())
    # The warm-up bars could not buy. With them frozen, the same bars replay to the same answer in one call,
    # through the engine and through the one-shot route.
    whole = {**s.tape, "frozen_ms": [0, H, 2 * H]}
    assert rows[7]["result"] == {**replay_basket(basket(), whole), "mode": "forward_paper"}
    status, _, raw, _ = _post_json(s.app, f"/api/v1/strategies/drafts/{s.id}/basket-replay", whole, headers=s.auth)
    assert status == 200 and json.loads(raw)["result"] == {**rows[7]["result"], "mode": "paper_replay"}


def test_a_restart_reads_the_account_back_and_paper_risk_shows_each_assets_open_amount(home, monkeypatch):
    s = Basket(home, monkeypatch)
    s.start()
    s.tick(3)
    row = s.tick(4)
    s.app = _build_app(home)
    s.auth = _auth_headers(*_bootstrap_session(s.app))
    assert s.post({"action": "read"}) == row
    report = paper_exposure(home)
    assert report["sources"] == {"spot": "available", "events": "available", "forward": "available"}
    (pool,) = report["pools"]
    assert (pool["pool_id"], pool["venue"], pool["currency"]) == ("forward:basket:" + s.id, "kraken", "USD")
    held = {weight["symbol"]: weight["quantity"] for weight in row["result"]["weights"]}
    assert [(p["market"], p["owner"], p["side"], p["quantity"]) for p in pool["positions"]] == [
        ("BTCUSD", "mode-rebalance", "BTC", held["BTC"]),
        ("ETHUSD", "mode-rebalance", "ETH", held["ETH"]),
    ]
    # Market orders at the next open hold no cash back.
    assert (pool["cash"], pool["reserved"], pool["available"]) == (row["result"]["cash"], "0", row["result"]["cash"])
    # Open cost is what the units still held cost, the oldest sold first, without fees.
    btc, eth = pool["positions"]
    assert Decimal(btc["cost_basis"]) == Decimal(held["BTC"]) * 10
    assert Decimal(eth["cost_basis"]) == Decimal(held["ETH"]) * 5
    assert Decimal(pool["open_cost"]) == Decimal(btc["cost_basis"]) + Decimal(eth["cost_basis"])
    # Each asset is valued at its own market's last close. The result after fees is the equity less the start.
    assert [(p["valuation"]["price"], p["valuation"]["observed_ms"]) for p in pool["positions"]] == [
        ("20", 5 * H),
        ("5", 5 * H),
    ]
    assert Decimal(pool["valuation"]["net_after_fees"]) == Decimal(row["result"]["equity"]) - 1000
    # The account's closes never reach the shared observed prices the paper wallets use.
    assert global_loss.read_mark(home, "kraken", "BTCUSD", "spot", now_ms=s.now, age=300)[0] == "unknown"


def test_open_cost_takes_each_sale_from_the_oldest_units_and_stays_exact(home, monkeypatch):
    s = Basket(home, monkeypatch, two_markets(eth=(5, 5, 5, 5, 4.5, 4.5, 6, 6)))
    s.start()
    row = [s.tick(i) for i in range(3, 7)][-1]
    eth = [(f["bar"], f["side"], f["qty"], f["price"]) for f in row["result"]["fills"] if f["symbol"] == "ETH"]
    assert eth == [
        (3, "buy", "59.80861244", "5"),
        (4, "buy", "37.76279928", "4.5"),
        (6, "sell", "17.11009467", "6"),
    ]
    btc, eth = s.pool()["positions"]
    # The sale at 6 takes units bought at 5 first. An average cost would need rounding: 386.7362224152...
    assert Decimal(eth["cost_basis"]) == Decimal("383.42518561")  # 42.69851777 at 5 and 37.76279928 at 4.5
    assert Decimal(btc["cost_basis"]) == Decimal("438.7203764")  # 36.5892794 at 10 and 3.64137912 at 20
    assert Decimal(s.pool()["open_cost"]) == Decimal("822.14556201")


def test_a_new_freeze_generation_or_a_late_bar_keeps_sales_and_stops_but_buys_nothing(home, monkeypatch):
    falls = two_markets()
    falls["series"]["ETHUSD"][5]["low"] = "3.9"  # Through the stop at 4 that bar 3's purchase set.
    s = Basket(home, monkeypatch, falls)
    s.start()
    s.tick(3)
    live_gate.engage_kill(home, reason="stop", now=10)
    live_gate.release_kill(home)
    frozen = s.tick(4)
    assert frozen["blocked"] and trades(frozen)[2:] == [(4, "BTC", "sell", "rebalance")]
    assert frozen["result"]["decisions"][-1]["reason"] == "frozen"
    s.now = 7 * H  # Bar 5 arrives after bar 6 has closed. Its stop still sells.
    late = s.step(5)
    assert late["blocked"] and trades(late)[3:] == [(5, "ETH", "sell", "stop")]
    assert late["result"]["decisions"][-1]["reason"] == "frozen"
    bought = s.step(6)  # On time, after a step that saw the generation before bar 6 opened.
    assert not bought["blocked"]
    assert trades(bought)[4:] == [(6, "BTC", "sell", "rebalance"), (6, "ETH", "buy", "rebalance")]
    assert bought["result"] == replayed(s, [0, H, 2 * H, 4 * H, 5 * H])


def test_a_bar_saved_only_to_sell_answers_as_its_recording_with_that_bar_frozen_replays(home, monkeypatch):
    s = Basket(home, monkeypatch)
    s.start()
    s.tick(3)
    s.tick(4)
    # Bar 5 is still the latest closed bar, but older than the limit's price age, so it may not buy. It would buy
    # nothing anyway, yet a basket's recording names the bars that could not buy, so its answer is that replay.
    global_loss.save(home, {**LIMIT, "max_age_seconds": 60})
    s.now = 6 * H + 120_000
    row = s.step(5)
    assert row["blocked"] and [fill for fill in row["result"]["fills"] if fill["bar"] == 5] == []
    assert row["result"] == replayed(s, [0, H, 2 * H, 5 * H])


@pytest.mark.parametrize(
    "case",
    [
        "one market missing",
        "an extra market",
        "two bars of one market",
        "the bars of two steps",
        "markets a bar apart",
        "markets a millisecond apart",
        "the bar after next",
        "the last bar again",
        "a bar not in a list",
        "another venue",
        "another timeframe",
        "its own frozen bars",
        "a recording field",
        "a grid observation",
    ],
)
def test_an_observation_without_exactly_the_next_bar_of_every_market_changes_nothing(home, monkeypatch, case):
    s = Basket(home, monkeypatch)
    s.start()
    s.tick(3)
    before = account(s).read_bytes()
    s.now = 6 * H  # Bar 5 has closed too, so only the bar's place in line can refuse it.
    sent = s.sample(4)
    series, eth = sent["series"], s.tape["series"]["ETHUSD"]
    if case == "one market missing":
        del series["ETHUSD"]
    elif case == "an extra market":
        series["SOLUSD"] = series["ETHUSD"]
    elif case == "two bars of one market":
        series["ETHUSD"] = eth[4:6]
    elif case == "the bars of two steps":
        sent["series"] = {pair: rows[4:6] for pair, rows in s.tape["series"].items()}
    elif case == "markets a bar apart":
        series["ETHUSD"] = eth[5:6]
    elif case == "markets a millisecond apart":
        series["ETHUSD"] = [{**eth[4], "ts_ms": 4 * H + 1}]
    elif case == "the bar after next":
        sent = s.sample(5)
    elif case == "the last bar again":
        sent = s.sample(3)
    elif case == "a bar not in a list":
        series["ETHUSD"] = eth[4]
    elif case == "another venue":
        sent["venue"] = "coinbase"
    elif case == "another timeframe":
        sent["timeframe"] = "4h"
    elif case == "its own frozen bars":
        sent["frozen_ms"] = []
    elif case == "a recording field":
        sent["cash"] = "1000"
    else:
        sent = {"venue": "kraken", "pair": "BTCUSD", "timeframe": "1h", "frames": s.tape["series"]["BTCUSD"][4:5]}
    assert s.code({"action": "advance", "receipt": s.receipt, "observation": sent}, 400) == (
        "invalid_forward_observation"
    )
    assert account(s).read_bytes() == before
    s.now = 5 * H
    assert trades(s.step(4))[2:] == [(4, "BTC", "sell", "rebalance"), (4, "ETH", "buy", "rebalance")]


def test_a_bar_whose_amounts_need_more_digits_than_an_exact_ledger_holds_is_refused(home, monkeypatch):
    tiny, huge = "0.000000000001", "999999999999.999999999999"
    plan = basket()
    plan["entry"], plan["exit"] = ["close", ">", 0], ["sma2", "<", 0]
    swing = two_markets([tiny] * 3 + [huge] * 3, [tiny] * 4 + [huge] * 2)
    s = Basket(home, monkeypatch, {**swing, "cash": huge}, plan)
    s.start(2)
    s.tick(2)
    s.tick(3)
    before, receipt = account(s).read_bytes(), s.receipt
    s.now = 5 * H  # Bar 4's second swing across the price range cannot be recorded exactly.
    assert s.code({"action": "advance", "receipt": receipt, "observation": s.sample(4)}, 400) == (
        "invalid_forward_observation"
    )
    assert account(s).read_bytes() == before and s.post({"action": "read"})["receipt"] == receipt


def test_a_market_named_twice_in_one_observation_is_not_a_command(home, monkeypatch):
    s = Basket(home, monkeypatch)
    s.start()
    before = account(s).read_bytes()
    s.now = 4 * H
    again = json.dumps(s.sample(3)["series"]["BTCUSD"])
    twice = json.dumps(s.sample(3)).replace('"series": {', '"series": {"BTCUSD": ' + again + ", ", 1)
    body = '{"action": "advance", "receipt": "' + s.receipt + '", "observation": ' + twice + "}"
    status, _, raw = _send(s.app, s.url, body.encode(), s.auth)
    assert (status, json.loads(raw)["error"]["code"]) == (400, "invalid_forward_command")
    assert account(s).read_bytes() == before


def test_the_order_of_the_markets_in_an_observation_changes_no_byte(home, monkeypatch, tmp_path_factory):
    saved = []
    for where, order in ((home, 1), (tmp_path_factory.mktemp("second"), -1)):
        s = Basket(where, monkeypatch)
        s.start()
        s.now = 4 * H
        sent = s.sample(3)
        sent["series"] = dict(list(sent["series"].items())[::order])
        s.post({"action": "advance", "receipt": s.receipt, "observation": sent})
        saved.append(account(s).read_bytes())
    assert saved[0] == saved[1]


def test_a_close_sells_every_holding_at_the_first_open_after_the_request(home, monkeypatch):
    s = Basket(home, monkeypatch, two_markets(eth=(5, 5, 5, 5, 5, 3.5, 5, 5)))  # ETH opens bar 5 below its stop.
    s.start()
    s.tick(3)
    s.tick(4)
    requested = s.post({"action": "close", "receipt": s.receipt})
    assert requested["status"] == "closing" and s.post({"action": "read"}) == requested
    assert s.code({"action": "close", "receipt": s.receipt}, 409) == "forward_close_requested"
    done = s.tick(5)
    # A holding that opened through its stop keeps that reason. The close sells the rest at the same open.
    assert done["status"] == "closed" and done["blocked"]
    assert trades(done)[4:] == [(5, "ETH", "sell", "stop"), (5, "BTC", "sell", "manual_exit")]
    assert done["result"]["decisions"][-1]["reason"] == "close"
    assert [weight["quantity"] for weight in done["result"]["weights"][:2]] == ["0", "0"]
    assert s.pool()["positions"] == [] and Decimal(s.pool()["open_cost"]) == 0
    assert done["result"] == replayed(s, [0, H, 2 * H, 5 * H], close_ms=5 * H)
    assert s.code({"action": "advance", "receipt": s.receipt, "observation": s.sample(6)}, 409) == (
        "forward_account_closed"
    )


def test_a_close_while_frozen_still_sells_every_holding(home, monkeypatch):
    s = Basket(home, monkeypatch)
    s.start()
    s.tick(3)
    live_gate.engage_kill(home, reason="stop", now=11)
    s.post({"action": "close", "receipt": s.receipt})
    done = s.tick(4)
    assert done["status"] == "closed"
    assert trades(done)[2:] == [(4, "BTC", "sell", "manual_exit"), (4, "ETH", "sell", "manual_exit")]


def test_a_wallet_is_valued_only_while_every_close_it_holds_is_fresh(home, monkeypatch):
    s = Basket(home, monkeypatch)
    s.start()
    s.tick(3)
    global_loss.save(home, LIMIT)
    s.now = 4 * H + 7200 * 1000  # Bar 3 closed exactly the price age ago.
    pool = s.pool()
    assert pool["valuation"]["state"] == "fresh" and len(pool["positions"]) == 2
    assert all(p["valuation"]["state"] == "fresh" for p in pool["positions"])
    s.now += 1
    assert s.pool()["valuation"] == {"state": "stale", "open_value": None, "net_after_fees": None}
    assert global_loss.report(home)["usage"]["USD"] == {"state": "stale", "loss": None}
    live_gate.check_paper_loss(home)
    assert live_gate.freeze_state(home).engaged


@pytest.mark.parametrize(("shift", "state"), [(-1, "stale"), (3 * H, "unknown")])
def test_one_stale_or_unknown_close_leaves_the_whole_wallet_without_a_value(home, monkeypatch, shift, state):
    s = Basket(home, monkeypatch)
    s.start()
    s.tick(3)
    (pool,) = forward.pools(home)
    pool["positions"][1]["mark"]["observed_ms"] += shift
    valued = forward.valuation(pool, 4 * H + 7200 * 1000, 7200)
    assert [p["valuation"]["state"] for p in pool["positions"]] == ["fresh", state]
    assert valued == {"state": state, "open_value": None, "net_after_fees": None}


def test_a_wallets_gain_never_offsets_another_accounts_loss(home, monkeypatch):
    falling = grid_recording()
    falling["frames"][4]["close"] = "8"
    loss = _holding(home, monkeypatch, tape=falling)
    gain = Basket(home, monkeypatch, share=loss)
    gain.start()
    gain.now = 4 * H
    gain.step(3)
    gain.now = 5 * H
    gain.step(4)
    loss.step(4)
    assert Decimal(gain.pool()["valuation"]["net_after_fees"]) > 400
    assert Decimal(loss.pool()["valuation"]["net_after_fees"]) == -8
    global_loss.save(home, LIMIT)
    usage = global_loss.report(home)["usage"]["USD"]
    assert usage["state"] == "clear" and Decimal(usage["loss"]) == 8


def _rewrite(session, edit):
    """Edit the head in place and give it a receipt that matches, as a deliberate local edit would."""
    path = account(session)
    data = path.read_bytes()
    cut = data.index(b"\n")
    head = {key: value for key, value in json.loads(data[:cut]).items() if key != "receipt"}
    edit(head)
    head["receipt"] = pack_sha256(head)
    path.write_bytes(json.dumps(head, sort_keys=True, separators=(",", ":")).encode() + data[cut:])


def _relabel(session, kind, pool_kind):
    """Rewrite the head as another kind of account."""

    def edit(head):
        head["kind"] = kind
        head["pool"] = {**head["pool"], "pool_id": f"forward:{pool_kind}:{session.id}"}

    _rewrite(session, edit)


def test_a_head_that_holds_one_market_twice_is_never_counted(home, monkeypatch):
    s = Basket(home, monkeypatch)
    s.start()
    s.tick(3)
    assert [p["market"] for p in s.pool()["positions"]] == ["BTCUSD", "ETHUSD"]

    def twice(head):
        btc, eth = head["pool"]["positions"]
        head["pool"]["positions"] = [btc, {**eth, "market": btc["market"]}]

    _rewrite(s, twice)
    assert paper_exposure(home)["sources"]["forward"] == "unavailable"
    assert s.code({"action": "read"}, 500) == "forward_account_unreadable"


@pytest.mark.parametrize("relabelled", ["grid", "basket"])
def test_an_account_of_one_kind_never_opens_as_the_other(home, monkeypatch, relabelled):
    grid = Session(home, monkeypatch)
    grid.start()
    wallet = Basket(home, monkeypatch, share=grid)
    wallet.start()
    target, other = (grid, "basket") if relabelled == "grid" else (wallet, "grid")
    _relabel(target, other, other)
    for command in ({"action": "read"}, {"action": "close", "receipt": target.receipt}):
        assert target.code(command, 500) == "forward_account_unreadable"
    # A head whose kind and pool disagree is unknown to paper risk.
    _relabel(target, other, relabelled)
    assert paper_exposure(home)["sources"]["forward"] == "unavailable"


def test_a_grid_or_basket_revision_starts_only_on_its_own_kind_of_recording(home, monkeypatch):
    s = Basket(home, monkeypatch)
    s.drafts.validate(s.id)
    s.now = 3 * H
    grid_tape = grid_recording()
    sent = {**grid_tape, "frames": grid_tape["frames"][:3]}
    assert s.code({"action": "start", "observation": sent}, 400) == "invalid_forward_observation"
    grid = Session(home, monkeypatch, share=s)
    grid.drafts.validate(grid.id)
    assert grid.code({"action": "start", "observation": s.sample(3, True)}, 400) == "invalid_forward_observation"
    assert not (home / "run" / "forward-v1").exists() or not any((home / "run" / "forward-v1").iterdir())


@pytest.mark.parametrize(
    ("case", "status", "code"),
    [
        ("not validated", 409, "basket_not_validated"),
        ("marked validated by hand", 409, "basket_not_validated"),
        ("its own frozen bars", 400, "invalid_forward_observation"),
        ("markets out of line", 400, "invalid_forward_observation"),
        ("one market missing", 400, "invalid_forward_observation"),
        ("too many bars", 400, "invalid_forward_observation"),
        ("not the latest closed bar", 400, "invalid_forward_observation"),
        ("entries frozen", 409, "forward_entries_frozen"),
        ("series not an object", 400, "invalid_forward_observation"),
    ],
)
def test_a_basket_start_needs_a_validated_basket_open_entries_and_aligned_closed_bars(
    home, monkeypatch, case, status, code
):
    s = Basket(home, monkeypatch)
    s.drafts.validate(s.id)
    s.now = 3 * H
    sent = s.sample(3, True)
    if case == "not validated":
        s.id = s.drafts.create({**basket(), "label": "Unvalidated basket"})["revision_id"]
    elif case == "marked validated by hand":
        broken = basket()
        broken["mode"]["targets"][2]["weight_pct"] = 19.995  # The weights total 99.995.
        s.id = s.drafts.create(broken)["revision_id"]
        assert s.drafts.validate(s.id)["state"] == "draft"
        _marked_validated(home, s.id)
    elif case == "its own frozen bars":
        sent["frozen_ms"] = [0, H, 2 * H]
    elif case == "markets out of line":
        sent["series"]["ETHUSD"] = s.tape["series"]["ETHUSD"][1:4]
    elif case == "one market missing":
        del sent["series"]["ETHUSD"]
    elif case == "too many bars":
        many = bars([10] * 2049)
        sent["series"] = {"BTCUSD": many, "ETHUSD": many}
        s.now = 2049 * H
    elif case == "not the latest closed bar":
        s.now = 4 * H
    elif case == "series not an object":
        sent["series"] = list(sent["series"].items())
    else:
        live_gate.engage_kill(home, reason="stop", now=10)
    s.url = f"/api/v1/strategies/drafts/{s.id}/forward-paper"
    assert s.code({"action": "start", "observation": sent}, status) == code
    assert not (home / "run" / "forward-v1").exists() or not any((home / "run" / "forward-v1").iterdir())


@pytest.mark.parametrize(
    ("pairs", "targets"),
    [
        (["BTCUSD", "WBTCUSD"], [("BTC", 50), ("WBTC", 31), ("USD", 19)]),  # 81% in assets, over the 80% cap.
        (["BTCUSD", "ETHUSD"], [("BTC", 50), ("ETH", 20), ("SOL", 10), ("USD", 20)]),  # No market sells SOL.
        (["BTCUSD", "ETHUSDT"], [("BTC", 50), ("ETH", 30), ("USD", 20)]),  # Two quote currencies.
    ],
)
def test_a_basket_the_engine_cannot_run_is_refused_for_its_plan_and_not_its_bars(home, monkeypatch, pairs, targets):
    plan, tape = _with_markets(pairs, targets)
    s = Basket(home, monkeypatch, tape, plan)
    s.drafts.validate(s.id)
    assert s.drafts.get(s.id)["state"] == "validated"  # Lint accepts the plan.
    s.now = 3 * H
    for sent in (s.sample(3, True), {}):  # Good bars or none: the plan is what is refused.
        error = s.post({"action": "start", "observation": sent}, 409)["error"]
        assert error["code"] == "forward_plan_refused"
        assert "markets, targets and account cap" in error["message"] and "bar" not in error["message"]
    assert not (home / "run" / "forward-v1").exists()


def test_a_close_sells_at_the_opening_price_of_the_first_bar_after_the_request(home, monkeypatch):
    tape = two_markets()
    for pair, (opened, closed) in {"BTCUSD": ("21", "23"), "ETHUSD": ("6", "7")}.items():
        tape["series"][pair][5].update(open=opened, high=closed, low=opened, close=closed)
    s = Basket(home, monkeypatch, tape)
    s.start()
    s.tick(3)
    s.tick(4)
    s.post({"action": "close", "receipt": s.receipt})
    done = s.tick(5)
    assert [(f["symbol"], f["price"], f["reason"]) for f in done["result"]["fills"] if f["bar"] == 5] == [
        ("BTC", "21", "manual_exit"),
        ("ETH", "6", "manual_exit"),
    ]


def test_a_basket_counts_in_its_own_quote_currency_and_a_usd_limit_leaves_it_alone(home, monkeypatch):
    plan, tape = _with_markets(["BTCEUR", "ETHEUR"], [("BTC", 50), ("ETH", 30), ("EUR", 20)])
    s = Basket(home, monkeypatch, tape, plan)
    s.start()
    global_loss.save(home, {**LIMIT, "max_age_seconds": 60})
    # Two minutes after bar 3 closed is past the USD limit's price age, but the limit does not cover EUR.
    s.now = 4 * H + 120_000
    row = s.step(3)
    assert not row["blocked"] and trades(row) == [(3, "BTC", "buy", "rebalance"), (3, "ETH", "buy", "rebalance")]
    pool = s.pool()
    assert pool["currency"] == "EUR" and [p["market"] for p in pool["positions"]] == ["BTCEUR", "ETHEUR"]
    assert global_loss.report(home)["usage"]["USD"]["state"] == "clear"


def test_an_account_holding_all_four_assets_reads_back(home, monkeypatch):
    pairs = ["ADAUSD", "BTCUSD", "ETHUSD", "SOLUSD"]
    plan, tape = _with_markets(pairs, [("ADA", 20), ("BTC", 20), ("ETH", 20), ("SOL", 20), ("USD", 20)])
    s = Basket(home, monkeypatch, tape, plan)
    s.start()
    s.tick(3)  # Reads the account back and finds the same answer.
    assert [p["side"] for p in s.pool()["positions"]] == ["ADA", "BTC", "ETH", "SOL"]


def test_the_bar_limit_counts_the_bars_of_each_market_not_their_sum(home, monkeypatch):
    monkeypatch.setattr(forward, "MAX_BARS", 100)
    s = Basket(home, monkeypatch, two_markets(btc=(10,) * 62, eth=(5,) * 62))
    s.start(60)
    assert s.tick(60)["status"] == "active"  # 61 bars of each market, 122 in all.


def test_a_basket_near_its_fills_bound_closes_itself_and_past_it_refuses_new_bars(home, monkeypatch):
    monkeypatch.setattr("krellbot.application.basket.MAX_FILLS", 3)
    monkeypatch.setitem(forward._MAX_FILLS, "basket", 3)
    s = Basket(home, monkeypatch)
    s.start()
    assert len(s.tick(3)["result"]["fills"]) == 2  # Within 1% of the bound of 3.
    near = s.tick(4)  # This bar buys nothing, and the next one sells.
    assert near["status"] == "closing" and near["blocked"]
    assert trades(near)[2:] == [(4, "BTC", "sell", "rebalance")]
    before = account(s).read_bytes()
    s.now = 6 * H
    advance = {"action": "advance", "receipt": s.receipt, "observation": s.sample(5)}
    assert s.code(advance, 409) == "forward_history_full"  # Its sales would pass the bound.
    assert account(s).read_bytes() == before


@pytest.mark.parametrize(
    ("case", "status", "code"),
    [
        ("no CSRF token", 403, None),
        ("malformed revision", 404, "draft_not_found"),
        ("query parameter", 400, "invalid_request"),
        ("text content type", 400, "invalid_request"),
        ("over 1 MiB", 413, "recording_too_large"),
    ],
)
def test_a_basket_start_meets_the_shared_checks_before_anything_is_read(home, monkeypatch, case, status, code):
    s = Basket(home, monkeypatch)
    s.drafts.validate(s.id)
    s.now = 3 * H
    reads = _watch_reads(monkeypatch)
    body = json.dumps({"action": "start", "observation": s.sample(3, True)}).encode()
    path, auth, content_type = s.url, s.auth, "application/json"
    if case == "no CSRF token":
        auth = [header for header in s.auth if header[0] != "X-Krellbot-CSRF"]
    elif case == "malformed revision":
        path = path.replace(s.id, s.id.upper())
    elif case == "query parameter":
        path += "?path=/private/CANARY"
    elif case == "text content type":
        content_type = "text/plain"
    else:
        body = body[:-1] + b',"note":"/private/CANARY' + b"x" * MIB + b'"}'
    answer, _, raw = _send(s.app, path, body, auth, content_type)
    assert answer == status and (code is None or json.loads(raw)["error"]["code"] == code)
    assert b"CANARY" not in raw and reads == []
    assert not (home / "run" / "forward-v1").exists()


def test_the_one_shot_basket_replay_answers_exactly_as_before():
    def digest(result):
        return hashlib.sha256(json.dumps(result, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    frozen = {**recording(), "frozen_ms": [4 * H]}
    stopped = {**recording(), "frozen_ms": [0, H, 4 * H]}
    stopped["series"]["ETHUSD"][4]["low"] = "3.9"
    assert [digest(replay_basket(basket(), one)) for one in (recording(), frozen, stopped)] == [
        "e51b7c9026d4c2591ea8299f25db4b5602e36459cc21abe795ee34c35affa40e",
        "0cfe19caabe9d78c03c47fe8590d8297d0c7ecd68c343e33a63363c7de59f68b",
        "cdca6504c3abcdf252534c5b66ce6cd6895aa30ab9e59c74b1b71481672db404",
    ]
