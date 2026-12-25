"""A validated isolated margin plan receives its next trade bar, mark bar and due carry rate one closed bar at a time."""

import hashlib
import json
from contextlib import contextmanager
from decimal import Decimal

import pytest

from krellbot.application import forward, global_loss, live_gate, margin_replay
from krellbot.application.exposure import paper_exposure
from krellbot.application.margin_replay import replay_margin
from tests.test_forward_basket import _relabel, _rewrite
from tests.test_forward_grid import H, Session
from tests.test_grid_api import _marked_validated
from tests.test_grid_replay import pack as grid
from tests.test_grid_replay import recording as grid_recording
from tests.test_margin_api import _borrow, _gap, _refused, _too_precise
from tests.test_margin_replay import candles, plan, recording
from tests.test_ns06_jobs import _auth_headers, _bootstrap_session, _build_app, _post_json

LIMIT = {"revision": 0, "limits": {"USDT": "1000"}, "max_age_seconds": 7200}
WARM_UP = [0, H, 2 * H]  # The bars a start at bar 3 sends. None of them can open a position.


def tape(product="linear_perpetual", rate="0.001", bars=8, every=1):
    """Trades and marks at 100 for ``bars`` hours, and a carry rate on every ``every``-th bar from the first."""
    base = recording(product, rate)
    base["frames"], base["marks"] = candles(bars), candles(bars)
    base["instrument"]["rate_period_bars"] = every
    base["rates"] = [{"ts_ms": i * H, "rate": rate} for i in range(0, bars, every)]
    return base


class Margin(Session):
    """The grid tests' tab and clock on a margin revision. Bar i's trades and mark close at (i + 1) hours.

    The plan's entry signal holds from bar 1, so bar 3, the first bar after a start at bar 3, opens 20 BTC.
    """

    def __init__(self, home, monkeypatch, recorded=None, document=None, share=None):
        super().__init__(home, monkeypatch, document or plan(), recorded or tape(), share=share)

    def sample(self, i, seed=False):
        rates = self.tape["rates"]
        if seed:
            due = [row for row in rates if row["ts_ms"] < i * H]
            return {**self.tape, "frames": self.tape["frames"][:i], "marks": self.tape["marks"][:i], "rates": due}
        return {
            **{key: self.tape[key] for key in ("venue", "pair", "timeframe")},
            "frames": self.tape["frames"][i : i + 1],
            "marks": self.tape["marks"][i : i + 1],
            "rates": [row for row in rates if row["ts_ms"] == i * H],
        }


def trades(row):
    return [(fill["bar"], fill["side"], fill["reason"]) for fill in row["result"]["fills"]]


def account(session):
    return session.home / "run" / "forward-v1" / f"{session.id}.json"


def replayed(session, frozen, **close):
    """The engine's replay of the account's bars so far, with the bars it froze, as a forward answer."""
    tape_ = forward._load(session.home, session.id)[1]["tape"]
    result = replay_margin(session.drafts.get(session.id)["pack"], {**tape_, "frozen_ms": frozen}, **close)
    return {**result, "mode": "forward_paper"}


@pytest.mark.parametrize(
    ("side", "product", "every", "carry"),
    [
        ("short", "linear_perpetual", 1, 8),  # Funding of 2 at each of bars 4 to 7, from long to short.
        ("long", "linear_perpetual", 1, -8),
        ("short", "spot_margin_short", 1, -8),  # A borrowed short pays interest.
        ("short", "linear_perpetual", 2, 4),  # Carry times fall on bars 4 and 6 only.
    ],
)
def test_a_margin_account_trades_bar_by_bar_exactly_as_its_recording_replays_in_one_call(
    home, monkeypatch, side, product, every, carry
):
    document = plan(side, product)
    s = Margin(home, monkeypatch, tape(product, every=every), document)
    first = s.start()
    assert first["status"] == "active" and first["blocked"] and first["next_close_ms"] == 4 * H
    assert first["result"]["fills"] == [] and first["result"]["mode"] == "forward_paper"
    assert first["result"]["model"]["id"] == "isolated_mark"
    rows = {i: s.tick(i) for i in range(3, 8)}
    assert trades(rows[7]) == [(3, "sell" if side == "short" else "buy", "entry")]
    assert not any(row["blocked"] for row in rows.values())
    # Each carry time is charged once, on the bar it falls on.
    assert [row["bar"] for row in rows[7]["result"]["carry"]] == ([4, 5, 6, 7] if every == 1 else [4, 6])
    assert Decimal(rows[7]["result"]["net_carry"]) == carry
    # Every step answers what the engine answers for the bars so far with the warm-up bars frozen, and the whole
    # recording answers the same through the one-shot route.
    for i, row in rows.items():
        whole = {**s.sample(i + 1, True), "frozen_ms": WARM_UP}
        assert row["result"] == {**replay_margin(document, whole), "mode": "forward_paper"}
    status, _, raw, _ = _post_json(s.app, f"/api/v1/strategies/drafts/{s.id}/margin-replay", whole, headers=s.auth)
    assert status == 200 and json.loads(raw)["result"] == {**rows[7]["result"], "mode": "paper_replay"}


@pytest.mark.parametrize(("side", "held", "later"), [("short", 502, 304), ("long", 498, 696)])
def test_paper_risk_shows_a_position_by_size_and_side_valued_at_its_collateral_on_the_last_mark(
    home, monkeypatch, side, held, later
):
    moving = tape()
    moving["marks"][5].update(high="110", low="100", close="110")  # The trades stay at 100.
    s = Margin(home, monkeypatch, moving, plan(side))
    s.start()
    s.tick(3)  # Opens 20 BTC at 100 and posts 500 of margin.
    row = s.tick(4)  # Funding of 2 at bar 4's opening mark, received by the short and paid by the long.
    s.app = _build_app(home)
    s.auth = _auth_headers(*_bootstrap_session(s.app))
    assert s.post({"action": "read"}) == row
    report = paper_exposure(home)
    assert report["sources"] == {"spot": "available", "events": "available", "forward": "available"}
    (pool,) = report["pools"]
    assert (pool["pool_id"], pool["venue"], pool["currency"]) == ("forward:margin:" + s.id, "binance", "USDT")
    # Borrowed proceeds are never cash: the account has what is left after posting its margin, and nothing waits.
    assert [Decimal(pool[key]) for key in ("cash", "reserved", "available")] == [500, 0, 500]
    (position,) = pool["positions"]
    assert (position["market"], position["owner"], position["side"]) == ("BTCUSDT", "isolated-margin", f"BTC {side}")
    # Its size is never negative. What it cost is the margin it posted, without fees, never its notional.
    assert Decimal(position["quantity"]) == 20
    assert Decimal(position["cost_basis"]) == 500 == Decimal(pool["open_cost"])
    # It is worth its collateral at the last mark: what a close there would return before fees.
    assert Decimal(position["collateral"]) == held == Decimal(row["result"]["collateral"])
    assert position["valuation"] == {
        "source": "closed_candle",
        "state": "fresh",
        "observed_ms": 5 * H,
        "price": "100",
        "fresh_for_ms": 300000,
    }
    assert Decimal(pool["valuation"]["open_value"]) == held
    assert Decimal(pool["valuation"]["net_after_fees"]) == Decimal(row["result"]["equity"]) - 1000 == held - 500
    # Bar 5's mark closes at 110: a short is worth 200 less and a long 200 more, after 2 more of funding.
    moved = s.tick(5)
    assert s.pool()["positions"][0]["valuation"]["price"] == "110"
    assert Decimal(s.pool()["valuation"]["open_value"]) == later == Decimal(moved["result"]["collateral"])
    assert Decimal(s.pool()["valuation"]["net_after_fees"]) == Decimal(moved["result"]["equity"]) - 1000
    # The account's marks never reach the shared observed prices the paper wallets use.
    assert global_loss.read_mark(home, "binance", "BTCUSDT", "spot", now_ms=s.now, age=300)[0] == "unknown"


def test_a_stale_mark_leaves_the_account_without_a_value_and_its_loss_limit_freezes_entries(home, monkeypatch):
    s = Margin(home, monkeypatch)
    s.start()
    s.tick(3)
    global_loss.save(home, LIMIT)
    s.now = 4 * H + 7200 * 1000  # Bar 3's mark closed exactly the price age ago.
    assert s.pool()["valuation"]["state"] == "fresh"
    s.now += 1
    assert s.pool()["valuation"] == {"state": "stale", "open_value": None, "net_after_fees": None}
    assert global_loss.report(home)["usage"]["USDT"] == {"state": "stale", "loss": None}
    live_gate.check_paper_loss(home)
    assert live_gate.freeze_state(home).engaged


def test_one_margin_accounts_gain_never_offsets_anothers_loss(home, monkeypatch):
    rising = tape()
    rising["marks"][4].update(high="110", close="110")
    short = Margin(home, monkeypatch, rising, {**plan(), "label": "Short"})
    long = Margin(home, monkeypatch, rising, {**plan("long"), "label": "Long"}, share=short)
    for i in (None, 3, 4):
        for session in (short, long):
            session.start() if i is None else session.tick(i)
    assert Decimal(long.pool()["valuation"]["net_after_fees"]) == 198
    assert Decimal(short.pool()["valuation"]["net_after_fees"]) == -198
    global_loss.save(home, LIMIT)
    usage = global_loss.report(home)["usage"]["USDT"]
    assert usage["state"] == "clear" and Decimal(usage["loss"]) == 198


@pytest.mark.parametrize(
    ("how", "reason"),
    [("stop", "stop"), ("exit signal", "signal_exit")],
)
def test_under_a_freeze_a_short_still_settles_carry_and_buys_back_but_never_opens_again(home, monkeypatch, how, reason):
    recorded = tape()
    if how == "stop":
        recorded["frames"][5]["high"] = "106"  # Through the 5% stop at 105.
    else:
        recorded["frames"][4]["volume"] = "10"  # Bar 4 closes on an exit signal.
    s = Margin(home, monkeypatch, recorded, plan(stop=5))
    s.start()
    s.tick(3)
    live_gate.engage_kill(home, reason="stop", now=10)
    held = s.tick(4)
    assert held["blocked"] and [row["bar"] for row in held["result"]["carry"]] == [4]
    covered = s.tick(5)
    # Buying a short back reduces it. Only a new short or long is an entry.
    assert covered["blocked"] and trades(covered) == [(3, "sell", "entry"), (5, "buy", reason)]
    again = s.tick(6)
    assert again["blocked"] and trades(again) == trades(covered)
    assert again["result"]["decisions"][-1]["reason"] == "frozen"
    assert again["result"] == replayed(s, [*WARM_UP, 4 * H, 5 * H, 6 * H])


def test_a_freeze_engaged_and_released_before_a_bar_stops_its_new_short(home, monkeypatch):
    s = Margin(home, monkeypatch)
    s.start()
    live_gate.engage_kill(home, reason="stop", now=10)
    live_gate.release_kill(home)
    blocked = s.tick(3)
    assert blocked["blocked"] and blocked["result"]["fills"] == []
    assert blocked["result"]["decisions"][-1]["reason"] == "frozen"
    assert trades(s.tick(4)) == [(4, "sell", "entry")]


def test_a_freeze_during_the_replay_cancels_a_new_short_but_keeps_the_bar(home, monkeypatch):
    s = Margin(home, monkeypatch)
    s.start()
    original = forward._run

    def run(*args):
        result = original(*args)
        if result["fills"]:
            live_gate.engage_kill(home, reason="stop", now=11)
            live_gate.release_kill(home)
        return result

    monkeypatch.setattr(forward, "_run", run)
    row = s.tick(3)  # Reads the account back and finds this answer.
    assert row["blocked"] and row["result"]["fills"] == []
    assert row["result"] == replayed(s, [*WARM_UP, 3 * H])


def test_a_late_bar_still_buys_a_short_back_at_its_stop_but_opens_nothing(home, monkeypatch):
    stopped = tape()
    stopped["frames"][4]["high"] = "106"
    s = Margin(home, monkeypatch, stopped, plan(stop=5))
    s.start()
    s.tick(3)
    s.now = 6 * H  # Bar 4 arrives after bar 5 has closed.
    late = s.step(4)
    assert late["blocked"] and trades(late) == [(3, "sell", "entry"), (4, "buy", "stop")]
    assert [row["bar"] for row in late["result"]["carry"]] == [4]
    reopened = s.step(5)  # On time.
    assert not reopened["blocked"] and trades(reopened)[-1] == (5, "sell", "entry")


@pytest.mark.parametrize(("late", "enters"), [(60000, True), (60001, False)])
def test_under_a_loss_limit_a_new_short_needs_a_bar_no_older_than_its_price_age(home, monkeypatch, late, enters):
    s = Margin(home, monkeypatch)
    s.start()
    live_gate.check_paper_loss(home, update={"revision": 0, "limits": {"USDT": "10"}, "max_age_seconds": 60})
    s.now = 4 * H + late
    row = s.step(3)
    assert row["blocked"] is not enters and bool(row["result"]["fills"]) is enters


def test_a_mark_gap_through_the_collateral_keeps_the_uncovered_loss_apart_and_trips_the_loss_limit(home, monkeypatch):
    gapped = tape()
    gapped["marks"][5].update(open="130", high="130", low="130", close="130")  # The trades never move.
    s = Margin(home, monkeypatch, gapped)
    s.start()
    s.tick(3)
    s.tick(4)
    live_gate.check_paper_loss(home, update={"revision": 0, "limits": {"USDT": "350"}, "max_age_seconds": 7200})
    row = s.tick(5)
    result = row["result"]
    # Funding of 2.6 settles on the opening mark, then that mark liquidates the short there, past its collateral.
    assert trades(row)[-1] == (5, "buy", "liquidation") and result["fills"][-1]["price"] == "130"
    assert result["carry"][-1] == {"bar": 5, "rate": "0.001", "mark": "130", "collateral_change": "2.600000"}
    assert (Decimal(result["uncovered"]), Decimal(result["cash"])) == (Decimal("95.4"), 500)
    assert result == replayed(s, [*WARM_UP, 5 * H])
    # The account lost all its collateral. The loss beyond it is the result's uncovered amount, never cash.
    pool = s.pool()
    assert row["status"] == "active" and pool["positions"] == [] and Decimal(pool["open_cost"]) == 0
    assert Decimal(pool["realized_after_fees"]) == -500 == Decimal(pool["valuation"]["net_after_fees"])
    assert live_gate.freeze_state(home).engaged
    usage = global_loss.report(home)["usage"]["USDT"]
    assert usage["state"] == "breach" and Decimal(usage["loss"]) == 500
    # A liquidated strategy may open again on a later signal, but that is an entry: the freeze stops it.
    again = s.tick(6)
    assert again["blocked"] and trades(again)[-1] == (5, "buy", "liquidation")


DUE = 4  # With carry on even bars, a rate is due at bar 4's open and none at bar 5's.


@pytest.mark.parametrize(
    ("case", "bar"),
    [
        ("no mark", DUE),
        ("two marks", DUE),
        ("the next bar's mark", DUE),
        ("the last bar's mark again", DUE),
        ("a mark a millisecond off", DUE),
        ("a mark not in a list", DUE),
        ("a mark outside its own range", DUE),
        ("no rate though one is due", DUE),
        ("the last rate again", DUE),
        ("the due rate twice", DUE),
        ("the next rate early", DUE),
        ("a rate a millisecond off", DUE),
        ("a rate not in a list", DUE),
        ("a rate of one", DUE),
        ("no rates", DUE),
        ("no marks", DUE),
        ("a grid observation", DUE),
        ("the contract terms", DUE),
        ("a recording field", DUE),
        ("its own frozen bars", DUE),
        ("another pair", DUE),
        ("another venue", DUE),
        ("another timeframe", DUE),
        ("two trade bars", DUE),
        ("the bar after next", DUE),
        ("a rate when none is due", DUE + 1),
        ("the last rate late", DUE + 1),
        ("an empty object for rates", DUE + 1),
    ],
)
def test_an_observation_without_exactly_the_next_trade_bar_mark_and_due_rate_changes_nothing(
    home, monkeypatch, case, bar
):
    s = Margin(home, monkeypatch, tape(every=2))
    s.start()
    for i in range(3, bar):
        s.tick(i)
    before = account(s).read_bytes()
    s.now = (bar + 2) * H  # The bar after it has closed too, so only what is sent can refuse it.
    sent = s.sample(bar)
    marks = s.tape["marks"]
    rate = {"ts_ms": bar * H, "rate": "0.001"}
    if case == "no mark":
        sent["marks"] = []
    elif case == "two marks":
        sent["marks"] = marks[bar : bar + 2]
    elif case == "the next bar's mark":
        sent["marks"] = marks[bar + 1 : bar + 2]
    elif case == "the last bar's mark again":
        sent["marks"] = marks[bar - 1 : bar]
    elif case == "a mark a millisecond off":
        sent["marks"] = [{**marks[bar], "ts_ms": bar * H + 1}]
    elif case == "a mark not in a list":
        sent["marks"] = marks[bar]
    elif case == "a mark outside its own range":
        sent["marks"] = [{**marks[bar], "high": "99"}]
    elif case == "no rate though one is due":
        sent["rates"] = []
    elif case == "the last rate again":
        sent["rates"] = [{"ts_ms": (bar - 2) * H, "rate": "0.001"}]
    elif case == "the due rate twice":
        sent["rates"] = [rate, rate]
    elif case == "the next rate early":
        sent["rates"] = [rate, {"ts_ms": (bar + 2) * H, "rate": "0.001"}]
    elif case == "a rate a millisecond off":
        sent["rates"] = [{**rate, "ts_ms": bar * H + 1}]
    elif case == "a rate not in a list":
        sent["rates"] = rate
    elif case == "a rate of one":
        sent["rates"] = [{**rate, "rate": "1"}]
    elif case == "no rates":
        del sent["rates"]
    elif case == "no marks":
        del sent["marks"]
    elif case == "a grid observation":
        sent = {key: sent[key] for key in ("venue", "pair", "timeframe", "frames")}
    elif case == "the contract terms":
        sent["instrument"] = s.tape["instrument"]
    elif case == "a recording field":
        sent["cash"] = "1000"
    elif case == "its own frozen bars":
        sent["frozen_ms"] = []
    elif case == "another pair":
        sent["pair"] = "ETHUSDT"
    elif case == "another venue":
        sent["venue"] = "coinbase"
    elif case == "another timeframe":
        sent["timeframe"] = "4h"
    elif case == "two trade bars":
        sent["frames"] = s.tape["frames"][bar - 1 : bar + 1]
    elif case == "the bar after next":
        sent = {**s.sample(bar + 1), "rates": []}
    elif case == "a rate when none is due":
        sent["rates"] = [rate]
    elif case == "the last rate late":
        sent["rates"] = [{"ts_ms": (bar - 1) * H, "rate": "0.001"}]
    else:
        sent["rates"] = {}
    assert s.code({"action": "advance", "receipt": s.receipt, "observation": sent}, 400) == (
        "invalid_forward_observation"
    )
    assert account(s).read_bytes() == before
    s.now = (bar + 1) * H
    assert s.step(bar)["result"] == replayed(s, WARM_UP)


def test_a_bar_whose_carry_needs_more_digits_than_an_exact_ledger_holds_is_refused(home, monkeypatch):
    s = Margin(home, monkeypatch, _too_precise(), plan("long"))
    s.start(2)
    assert trades(s.tick(2)) == [(2, "buy", "entry")]
    before = account(s).read_bytes()
    s.now = 4 * H
    advance = {"action": "advance", "receipt": s.receipt, "observation": s.sample(3)}
    assert s.code(advance, 400) == "invalid_forward_observation"  # Bar 3's funding needs 61 significant digits.
    assert account(s).read_bytes() == before


@pytest.mark.parametrize(("side", "cover"), [("short", "buy"), ("long", "sell")])
def test_a_close_while_frozen_buys_a_short_back_or_sells_a_long_at_the_first_open_after_the_request(
    home, monkeypatch, side, cover
):
    moved = tape()
    moved["frames"][5].update(open="101", high="102", low="99", close="100")
    s = Margin(home, monkeypatch, moved, plan(side))
    s.start()
    s.tick(3)
    s.tick(4)
    live_gate.engage_kill(home, reason="stop", now=11)
    requested = s.post({"action": "close", "receipt": s.receipt})
    assert requested["status"] == "closing" and s.post({"action": "read"}) == requested
    assert s.code({"action": "close", "receipt": s.receipt}, 409) == "forward_close_requested"
    done = s.tick(5)
    result = done["result"]
    assert done["status"] == "closed" and done["blocked"]
    # Carry settles at the open first. Then the close fills the whole position at the trade open.
    assert [row["bar"] for row in result["carry"]] == [4, 5]
    closing = result["fills"][-1]
    assert (closing["bar"], closing["side"], closing["reason"], closing["price"]) == (5, cover, "manual_exit", "101")
    assert result["decisions"][-1]["reason"] == "close" and result["signed_quantity"] == "0"
    assert result == replayed(s, [*WARM_UP, 5 * H], close_ms=5 * H)
    assert s.pool()["positions"] == [] and Decimal(s.pool()["open_cost"]) == 0
    assert s.code({"action": "advance", "receipt": s.receipt, "observation": s.sample(6)}, 409) == (
        "forward_account_closed"
    )


def test_a_close_waits_for_the_first_open_after_the_request(home, monkeypatch):
    s = Margin(home, monkeypatch)
    s.start()
    s.tick(3)
    s.now += 1  # Bar 4 opened before the request, so its open is already past.
    s.post({"action": "close", "receipt": s.receipt})
    held = s.tick(4)
    assert held["status"] == "closing" and held["blocked"] and trades(held) == [(3, "sell", "entry")]
    assert trades(s.tick(5))[-1] == (5, "buy", "manual_exit")


@pytest.mark.parametrize(
    ("series", "prices", "reason", "price"),
    [
        ("frames", "112", "stop", "112"),  # The trades open through the 10% stop at 110.
        ("marks", "125", "liquidation", "125"),  # The opening mark puts the collateral below maintenance.
    ],
)
def test_on_the_bar_a_close_fills_a_stop_or_liquidation_at_the_open_keeps_its_reason(
    home, monkeypatch, series, prices, reason, price
):
    moved = tape()
    moved[series][5].update(open=prices, high=prices, low=prices, close=prices)
    s = Margin(home, monkeypatch, moved, plan(stop=10))
    s.start()
    s.tick(3)
    s.tick(4)
    s.post({"action": "close", "receipt": s.receipt})
    done = s.tick(5)
    closing = done["result"]["fills"][-1]
    assert done["status"] == "closed" and (closing["bar"], closing["reason"], closing["price"]) == (5, reason, price)
    assert done["result"]["decisions"][-1]["reason"] == "close"


def test_open_cost_leaves_the_opening_fee_out_and_a_manual_close_pays_only_the_trading_fee(home, monkeypatch):
    priced = tape(rate="0.0002")
    priced["fee_bps"] = 10  # A liquidation would also pay the recording's liquidation fee of 25 bps.
    priced["frames"][5].update(open="101", high="102", low="99", close="100")
    s = Margin(home, monkeypatch, priced)
    s.start()
    entry = s.tick(3)["result"]["fills"][-1]
    # 19.92 BTC at 100 is 1,992 of notional: a fee of 1.992 and a margin of 498, a quarter of it.
    assert [Decimal(entry[key]) for key in ("fee", "collateral", "cash_change", "cash")] == [
        Decimal("1.992"),
        498,
        Decimal("-499.992"),
        Decimal("500.008"),
    ]
    s.tick(4)  # Funding of 19.92 x 100 x 0.0002 = 0.3984 at bar 4's opening mark.
    pool = s.pool()
    assert Decimal(pool["open_cost"]) == 498 == Decimal(pool["positions"][0]["cost_basis"])
    assert Decimal(pool["realized_after_fees"]) == Decimal("-1.992")  # 500.008 - 1,000 + 498.
    s.post({"action": "close", "receipt": s.receipt})
    closing = s.tick(5)["result"]["fills"][-1]
    # Bar 5's funding takes the collateral to 498.7968, and buying 19.92 back at 101 loses 19.92 of it.
    assert (closing["reason"], closing["price"], Decimal(closing["collateral"])) == (
        "manual_exit",
        "101",
        Decimal("478.8768"),
    )
    # The close pays the trading fee alone, 19.92 x 101 x 0.001, and returns the rest of the collateral.
    assert [Decimal(closing[key]) for key in ("fee", "cash_change", "cash")] == [
        Decimal("2.01192"),
        Decimal("476.86488"),
        Decimal("976.87288"),
    ]
    pool = s.pool()
    assert pool["positions"] == [] and Decimal(pool["open_cost"]) == 0
    assert Decimal(pool["realized_after_fees"]) == Decimal("-23.12712")


def test_from_its_close_on_a_margin_replay_opens_nothing_even_on_a_bar_it_did_not_freeze():
    assert [(fill["bar"], fill["reason"]) for fill in replay_margin(plan(), recording())["fills"]] == [(2, "entry")]
    closed = replay_margin(plan(), recording(), close_ms=2 * H)  # No bar is frozen.
    assert closed["fills"] == [] and closed["signed_quantity"] == "0" and closed["cash"] == "1000"
    assert [(row["bar"], row["signal"], row["reason"]) for row in closed["decisions"]] == [
        (1, "warmup", "warmup"),
        (2, "entry", "close"),
        (3, "entry", "close"),
        (4, "entry", "close"),
    ]


@pytest.mark.parametrize(
    ("case", "status", "code"),
    [
        ("not validated", 409, "margin_not_validated"),
        ("marked validated by hand", 409, "margin_not_validated"),
        ("entries frozen", 409, "forward_entries_frozen"),
        ("its own frozen bars", 400, "invalid_forward_observation"),
        ("not the latest closed bar", 400, "invalid_forward_observation"),
        ("too many bars", 400, "invalid_forward_observation"),
        ("marks out of step", 400, "invalid_forward_observation"),
        ("a carry rate missing", 400, "invalid_forward_observation"),
        ("terms another product's", 400, "invalid_forward_observation"),
        ("a grid recording", 400, "invalid_forward_observation"),
    ],
)
def test_a_margin_start_needs_a_validated_plan_open_entries_and_its_full_recording_to_the_latest_bar(
    home, monkeypatch, case, status, code
):
    s = Margin(home, monkeypatch)
    s.drafts.validate(s.id)
    s.now = 3 * H
    sent = s.sample(3, True)
    if case == "not validated":
        s.id = s.drafts.create({**plan(), "label": "Unvalidated margin"})["revision_id"]
    elif case == "marked validated by hand":
        broken = plan()
        broken["execution"]["margin"]["leverage"] = 101
        s.id = s.drafts.create(broken)["revision_id"]
        assert s.drafts.validate(s.id)["state"] == "draft"
        _marked_validated(home, s.id)
    elif case == "entries frozen":
        live_gate.engage_kill(home, reason="stop", now=10)
    elif case == "its own frozen bars":
        sent["frozen_ms"] = WARM_UP
    elif case == "not the latest closed bar":
        s.now = 4 * H
    elif case == "too many bars":
        sent = tape(bars=2049)
        s.now = 2049 * H
    elif case == "marks out of step":
        sent["marks"] = sent["marks"][1:]
    elif case == "a carry rate missing":
        sent["rates"] = sent["rates"][:-1]
    elif case == "terms another product's":
        sent["instrument"] = {**sent["instrument"], "product": "spot_margin_short"}
    else:
        sent = {**grid_recording(), "frames": grid_recording()["frames"][:3]}
    s.url = f"/api/v1/strategies/drafts/{s.id}/forward-paper"
    assert s.code({"action": "start", "observation": sent}, status) == code
    assert not (home / "run" / "forward-v1").exists() or not any((home / "run" / "forward-v1").iterdir())


def test_a_grid_revision_never_starts_on_a_margin_recording(home, monkeypatch):
    s = Margin(home, monkeypatch)
    s.now = 3 * H
    other = Session(home, monkeypatch, grid(), share=s)
    other.drafts.validate(other.id)
    assert other.code({"action": "start", "observation": s.sample(3, True)}, 400) == "invalid_forward_observation"
    assert not (home / "run" / "forward-v1").exists() or not any((home / "run" / "forward-v1").iterdir())


@pytest.mark.parametrize("other", ["grid", "basket"])
def test_a_margin_account_never_opens_as_another_kind(home, monkeypatch, other):
    s = Margin(home, monkeypatch)
    s.start()
    s.tick(3)
    _relabel(s, other, other)
    for command in ({"action": "read"}, {"action": "close", "receipt": s.receipt}):
        assert s.code(command, 500) == "forward_account_unreadable"
    assert paper_exposure(home)["sources"]["forward"] == "unavailable"


def test_a_grid_account_never_opens_as_a_margin_account(home, monkeypatch):
    s = Session(home, monkeypatch)
    s.start()
    s.tick(3)
    _relabel(s, "margin", "margin")
    assert s.code({"action": "read"}, 500) == "forward_account_unreadable"
    assert paper_exposure(home)["sources"]["forward"] == "unavailable"


@pytest.mark.parametrize(
    "case", ["no collateral", "a negative size", "collateral that is not an amount", "a second position"]
)
def test_a_margin_head_paper_risk_cannot_read_truthfully_is_never_counted(home, monkeypatch, case):
    s = Margin(home, monkeypatch)
    s.start()
    s.tick(3)

    def edit(head):
        (position,) = head["pool"]["positions"]
        if case == "no collateral":
            del position["collateral"]
        elif case == "a negative size":
            position["quantity"] = "-20.000"
        elif case == "collateral that is not an amount":
            position["collateral"] = 500
        else:
            head["pool"]["positions"].append({**position, "market": "ETHUSDT"})

    _rewrite(s, edit)
    assert paper_exposure(home)["sources"]["forward"] == "unavailable"
    global_loss.save(home, LIMIT)
    assert global_loss.report(home)["usage"]["USDT"] == {"state": "unknown", "loss": None}
    assert s.code({"action": "read"}, 500) == "forward_account_unreadable"


def test_two_tabs_sending_one_receipt_change_a_margin_account_once(home, monkeypatch):
    s = Margin(home, monkeypatch)
    s.start()
    s.now = 4 * H
    step = {"action": "advance", "receipt": s.receipt, "observation": s.sample(3)}
    original = live_gate.entry_lock
    first = []

    @contextmanager
    def racing(at):
        if not first:  # The other tab commits the same step first.
            first.append(None)
            first.append(s.post(step))
        with original(at) as acquired:
            yield acquired

    monkeypatch.setattr(live_gate, "entry_lock", racing)
    assert s.code(step, 409) == "forward_receipt_stale"
    assert s.post({"action": "read"}) == first[1]
    assert trades(first[1]) == [(3, "sell", "entry")]


def test_a_margin_step_while_the_freeze_lock_is_busy_changes_nothing(home, monkeypatch):
    s = Margin(home, monkeypatch)
    s.start()
    before = account(s).read_bytes()

    @contextmanager
    def busy(at):
        yield False

    monkeypatch.setattr(live_gate, "entry_lock", busy)
    s.now = 4 * H
    status, headers, raw, _ = _post_json(
        s.app, s.url, {"action": "advance", "receipt": s.receipt, "observation": s.sample(3)}, headers=s.auth
    )
    assert (status, json.loads(raw)["error"]["code"], dict(headers)["retry-after"]) == (409, "forward_busy", "1")
    assert account(s).read_bytes() == before


def test_near_its_fills_bound_a_margin_account_closes_itself_and_past_it_refuses_new_bars(home, monkeypatch):
    monkeypatch.setattr(margin_replay, "MAX_FILLS", 2)
    monkeypatch.setitem(forward._MAX_FILLS, "margin", 2)
    s = Margin(home, monkeypatch)
    s.start()
    assert trades(s.tick(3)) == [(3, "sell", "entry")]  # Within 1% of the bound of 2.
    near = s.tick(4)  # This bar opens nothing, and the next one buys the short back.
    assert near["status"] == "closing" and near["blocked"]
    monkeypatch.setattr(margin_replay, "MAX_FILLS", 1)
    monkeypatch.setitem(forward._MAX_FILLS, "margin", 1)
    before = account(s).read_bytes()
    s.now = 6 * H
    advance = {"action": "advance", "receipt": s.receipt, "observation": s.sample(5)}
    assert s.code(advance, 409) == "forward_history_full"  # Its close would pass the bound.
    assert account(s).read_bytes() == before


def test_the_one_shot_margin_replay_answers_exactly_as_before():
    def digest(result):
        return hashlib.sha256(json.dumps(result, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    reentry = recording()
    reentry["marks"][3]["high"] = "130"
    frozen = {**recording(), "frozen_ms": [3 * H, 4 * H]}
    frozen["marks"][4]["high"] = "130"
    cases = [
        (plan(), recording()),
        (plan("long"), recording()),
        (plan(), _gap()),
        _borrow(),
        (plan(), _refused()),
        (plan(), reentry),
        (plan(), frozen),
    ]
    assert [digest(replay_margin(document, recorded)) for document, recorded in cases] == [
        "5e2180ca35816a988cfa03a9b5588499e526335a38253eb422779635a537af6e",
        "c0ac2bf675a82f89532c8dceb1e6e144a503960228ea3ae8a490a0f6bef4d929",
        "8a0f41cd838c23e6169388b56629e05db5591973ffb2faeedc4538d21f429c75",
        "f9e722b6a720f5f3bb352ddd90c868d5d28ff1262ece2680903df926e3b4d7ce",
        "6dd24a8ef3758becf08a9c56d9c16c1753d71a8ea41b6d499f84371a3aa9e6da",
        "f74266c2ee2647c68b59d82f6f68f7b7d7c4bd9e84d9a0a0e6fb3be5cd66dd9e",
        "1e3d00e077e62865452d143bb211cd05f28b49560d1605216f0eeed69276c491",
    ]
