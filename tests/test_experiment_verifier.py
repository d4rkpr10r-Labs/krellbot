"""A fresh home reruns an experiment on reattached data and names the first step that differs.

All candles and books are synthetic test data, not market data.
"""

import copy
import json
import socket
from decimal import ROUND_FLOOR, ROUND_HALF_EVEN, Context, Decimal, Inexact, Rounded, localcontext
from hashlib import sha256
from pathlib import Path

import pytest

from krellbot.application.experiment_verifier import ExperimentRefused, record, verify
from krellbot.application.research import ResearchRequest, ResearchService
from krellbot.backtest.engine import Backtester
from krellbot.pack.event_contract import pack_from_run
from krellbot.pack.model import Candle
from krellbot.predictions import replay as prediction_replay
from krellbot.predictions.fees import NO_WAIVER_MODEL, WAIVER_MODEL
from krellbot.predictions.replay import capture, replay
from krellbot.research import experiment_manifest as manifest
from krellbot.research.holdout_locks import HoldoutLockKey, record_holdout_lock
from tests import test_prediction_market_workflow as events
from tests.test_experiment_manifest import options
from tests.test_experiment_manifest import row as waiting_step
from tests.test_prediction_exact_replay import exact, tape
from tests.test_prediction_queue import ladder
from tests.test_prediction_record_replay import NOW, observation, recording, strategy
from tests.test_research_trace_fills import ENTRY_CANDLE_STOP_BARS, ENTRY_THEN_EXIT_BARS, _pack

workstation = events.workstation
HOUR = 3_600_000
# Bars 0 to 3 enter and stop on the entry candle. A cooldown then holds the entries signalled
# on bars 4 and 6. Bar 8 enters again and the run ends with that position open.
HALT_AND_OPEN_BARS = (
    *ENTRY_CANDLE_STOP_BARS,
    (4 * HOUR, "80", "95", "80", "95"),
    (5 * HOUR, "95", "96", "94", "94"),
    (6 * HOUR, "94", "100", "94", "99"),
    (7 * HOUR, "99", "99", "97", "97"),
    (8 * HOUR, "97", "102", "97", "101"),
    (9 * HOUR, "101", "104", "100", "103"),
)


def candles(bars=ENTRY_THEN_EXIT_BARS, timeframe="1h", spacing=1):
    return {
        "format": "krellbot.candles.v1",
        "venue": "kraken",
        "pair": "SUIUSD",
        "timeframe": timeframe,
        "candles": [
            {"ts_ms": ts * spacing, "open": o, "high": h, "low": low, "close": close, "volume": "100"}
            for ts, o, h, low, close in bars
        ],
    }


def halting_pack():
    pack = _pack()
    pack["risk"]["protections"] = {"version": 1, "cooldown": {"lock_bars": 3}}
    return pack


def spot(home, data, pack=None, costs=None):
    return record(home, pack or _pack(), data, starting_cash="10000", costs=costs or options(False))


def rehash(body):
    """Every digest recomputed and nothing checked, as a sender who edits a document would."""
    body["pack_sha256"] = manifest.digest(body["pack"])
    body["sequence_sha256"] = manifest.digest(body["sequence"])
    body.pop("manifest_sha256")
    body["manifest_sha256"] = manifest.digest(body)
    return body


def seal(body):
    return manifest.decode(manifest.encode(rehash(body)))


def seal_steps(body):
    """Reseal edited steps with the count and the first and last times rewritten to match them."""
    rows = body["sequence"]
    body["input"].update(count=len(rows), first_ms=rows[0]["at_ms"], last_ms=rows[-1]["at_ms"])
    return seal(body)


def recorded(home, kind):
    """A spot run with a same-candle stop, a halt and an open position, or an event run that settles."""
    if kind == "spot":
        data = candles(HALT_AND_OPEN_BARS)
        return spot(home, data, halting_pack()), data
    return record(home, exact()["pack"], tape()), tape()


def nothing_runs(monkeypatch):
    monkeypatch.setattr(Backtester, "run", lambda *_: pytest.fail("a strategy ran"))
    monkeypatch.setattr(prediction_replay, "replay", lambda *_args, **_kwargs: pytest.fail("a replay ran"))


def heavy_pack():
    """Four windows at lint's longest and 601 condition leaves."""
    heavy = _pack()
    heavy["indicators"] = {f"h{i}": {"fn": "hma", "src": "close", "len": 599} for i in range(4)}
    heavy["entry"] = {"any": [["close", ">", f"h{i % 4}"] for i in range(600)]}
    heavy["exit"] = ["close", "<", "h1"]
    return heavy


def flat_bars(count):
    return [(i * HOUR, "10", "11", "9", "10") for i in range(count)]


def lock(home, start, end=100 * HOUR, tf="1h"):
    key = HoldoutLockKey(_pack()["id"], "kraken", "SUIUSD", tf)
    record_holdout_lock(
        home, key, holdout_from_ms=start, holdout_to_ms=end, locked_at="2026-12-13T00:00:00Z", job_id="j", run_id=None
    )


def research(home, pack, data):
    """Main's research run on the same pack, candles, timeframe and costs."""
    fields = ("open", "high", "low", "close", "volume")
    bars = [Candle(row["ts_ms"], *(Decimal(row[k]) for k in fields)) for row in data["candles"]]
    request = ResearchRequest(
        pack_path=Path("pack.json"),
        pack=pack,
        venue="kraken",
        pair="SUIUSD",
        timeframe=data["timeframe"],
        starting_cash=Decimal(10000),
        fee_bps=40,
        slippage_bps=5,
        slippage_mult=1.0,
    )
    return ResearchService(home, fetch=lambda *_: bars).run(request)


def leg_text(leg):
    return {
        "side": leg["side"],
        "quantity": manifest.amount(leg["qty"]),
        "price": manifest.amount(leg["price"]),
        "fee": manifest.amount(leg["fee"]),
        "is_stop": leg["is_stop"],
    }


@pytest.mark.parametrize(
    ("pack", "data"),
    [
        (_pack(), candles(ENTRY_CANDLE_STOP_BARS)),
        (_pack(), candles(ENTRY_THEN_EXIT_BARS)),
        (halting_pack(), candles(HALT_AND_OPEN_BARS)),
        (halting_pack(), candles(HALT_AND_OPEN_BARS, "4h", 4)),
    ],
)
def test_spot_recording_is_the_research_runs_legs_cash_fees_and_quantity(tmp_path, pack, data):
    body = spot(tmp_path / "producer", data, pack)
    result = research(tmp_path / "research", pack, data)
    assert result.ok, result.refusal
    cash, quantity, fees = Decimal(10000), Decimal(0), Decimal(0)
    for row in body["sequence"]:
        legs = result.fills.get(row["at_ms"], [])
        assert row["fills"] == [leg_text(leg) for leg in legs]
        for leg in legs:
            amount = leg["qty"] * leg["price"]
            cash += -(amount + leg["fee"]) if leg["side"] == "buy" else amount - leg["fee"]
            quantity += leg["qty"] if leg["side"] == "buy" else -leg["qty"]
            fees += leg["fee"]
        assert (row["cash"], row["quantity"], row["fees"]) == tuple(map(manifest.amount, (cash, quantity, fees)))
    assert fees == Decimal(result.costs["total_fees"])
    assert body["input"]["timeframe"] == data["timeframe"]
    assert verify(tmp_path / "fresh", manifest.decode(manifest.encode(body)), data)["status"] == "verified"


def test_spot_recording_keeps_both_legs_of_a_same_candle_stop_a_halt_and_the_open_position(tmp_path):
    rows = spot(tmp_path, candles(HALT_AND_OPEN_BARS), halting_pack())["sequence"]
    assert [fill["side"] for fill in rows[3]["fills"]] == ["buy", "sell"]
    assert rows[3]["fills"][1]["is_stop"]
    held = [index for index, row in enumerate(rows) if row["status"] == "locked"]
    assert held == [3, 4, 5, 6] and rows[4]["reason"] == rows[6]["reason"] == "entry"
    assert rows[5]["fills"] == rows[7]["fills"] == []
    assert [fill["side"] for fill in rows[9]["fills"]] == ["buy"] and rows[-1]["quantity"] != "0"


def test_a_queued_buy_the_ledger_cannot_pay_for_is_unfunded(tmp_path):
    rows = record(tmp_path, _pack(), candles(), starting_cash="0.000001", costs=options(False))["sequence"]
    assert [row["status"] for row in rows] == ["observed"] * 3 + ["unfunded"] + ["observed"] * 2
    assert all(row["fills"] == [] and row["cash"] == "0.000001" for row in rows)


def event_cases():
    pack = exact()
    deep = copy.deepcopy(pack)
    deep["pack"]["risk"]["per_order_contracts"] = "5"
    deep["pack_revision"] = manifest.digest(deep["pack"])
    asks = [Decimal("0.46") + Decimal("0.01") * i for i in range(5)]
    levels = observation(NOW + 1000)
    levels["book"]["yes_asks"] = [{"price": str(p), "quantity": "1"} for p in asks]
    levels["book"]["no_bids"] = [{"price": str(1 - p), "quantity": "1"} for p in reversed(asks)]
    no_fees = recording(observation(NOW), observation(NOW + 1000), observation(NOW + 2000, finalized=True))
    for frame in no_fees["observations"][:2]:
        frame["fees"] = None
    crossed = ladder(observation(NOW + 1000), bids=(("0.50", "10"),), asks=(("0.50", "10"),))
    return {
        "settlement": (pack, tape(), None),
        "levels": (deep, recording(observation(NOW), levels, observation(NOW + 2000, finalized=True)), None),
        "queue": (pack, tape(), {"queue_ahead": "9", "latency_ms": 1000}),
        "fees_refused": (pack, no_fees, None),
        "book_refused": (pack, recording(observation(NOW), crossed, observation(NOW + 2000)), None),
    }


def assert_replay_steps(body, report):
    """Each recorded step against main's own replay answer."""
    rows, orders = body["sequence"], iter(report["account"]["orders"])
    cash = Decimal(report["account"]["funding"])
    assert [(row["status"], row["reason"]) for row in rows] == [(e["status"], e["reason"]) for e in report["events"]]
    for row, event in zip(rows, report["events"], strict=True):
        if "order" in event:
            order = next(orders)
            assert row["fills"] == [
                {
                    "side": order["intent"],
                    "quantity": manifest.amount(Decimal(fill["quantity"])),
                    "price": manifest.amount(Decimal(fill["price"])),
                    "fee": manifest.amount(Decimal(fill["fee"])),
                    "is_stop": False,
                }
                for fill in order["fills"]
            ]
            assert sum(Decimal(f["quantity"]) for f in row["fills"]) == Decimal(event["order"]["filled"])
            cash += Decimal(event["order"]["cash_change"])
        else:
            assert row["fills"] == []
        if row["status"] != "settled":
            assert Decimal(row["cash"]) == cash
        cash = Decimal(row["cash"])
    final = report["account"]
    assert (Decimal(rows[-1]["cash"]), Decimal(rows[-1]["fees"])) == (Decimal(final["cash"]), Decimal(final["fees"]))
    assert body["ledger_sha256"] == report["evidence"]["cash_sha256"]
    assert body["input"]["sha256"] == report["sha256"]


@pytest.mark.parametrize("case", ["settlement", "levels", "queue", "fees_refused", "book_refused"])
def test_event_recording_is_mains_exact_replay_tick_by_tick(tmp_path, case):
    strategy_, data, execution = event_cases()[case]
    report = replay(data, strategy_, execution=execution)
    body = record(tmp_path / "producer", strategy_["pack"], data, execution=execution)
    assert_replay_steps(body, report)
    if case == "settlement":
        assert body["sequence"][-1]["payout"] == "2" and body["sequence"][1]["fills"][0]["fee"] == "0.035"
    if case == "levels":
        assert len(body["sequence"][1]["fills"]) == 5
    if case == "queue":
        assert body["sequence"][1]["status"] == "partial" and body["sequence"][1]["fills"][0]["quantity"] == "1"
    if case.endswith("refused"):
        assert body["sequence"][1]["status"] == "refused" and body["sequence"][-1]["quantity"] == "0"
    assert verify(tmp_path / "fresh", manifest.decode(manifest.encode(body)), data)["status"] == "verified"


def test_polymarket_no_queue_depletion_matches_the_replay(workstation, tmp_path):
    _, _, venues = workstation
    market = events.config("polymarket")["market_id"]
    data = capture(tmp_path, "polymarket", market, venues)
    data["observations"] += capture(tmp_path, "polymarket", market, venues)["observations"]
    config = dict(strategy(quantity="5", probability_yes="0.10"), run_id="sample", provider="polymarket")
    pack = pack_from_run(dict(config, market_id=market))
    execution = {"queue_ahead": "19", "latency_ms": 0}
    body = record(tmp_path / "producer", pack, data, execution=execution)
    assert_replay_steps(body, replay(data, {"pack": pack, "pack_revision": manifest.digest(pack)}, execution=execution))
    assert [(f["side"], f["quantity"]) for f in body["sequence"][1]["fills"]] == [("buy_no", "1")]
    assert verify(tmp_path / "fresh", body, data)["status"] == "verified"


@pytest.mark.parametrize("execution", [None, {"queue_ahead": "9.25", "latency_ms": 1000}])
def test_replay_answers_are_byte_identical_with_the_step_reader(execution):
    def vandal(_at_ms, decision, account):
        decision.clear()
        account["cash"] = "999"
        account["orders"].clear()

    plain = manifest.canonical(replay(tape(), exact(), execution=execution))
    assert manifest.canonical(replay(tape(), exact(), execution=execution, _step=lambda *_: None)) == plain
    assert manifest.canonical(replay(tape(), exact(), execution=execution, _step=vandal)) == plain


@pytest.mark.parametrize(("swap", "group", "index"), [("reason", "decision", 2), ("fills", "fill", 3)])
def test_swapped_actions_with_the_same_final_cash_fail_at_the_first_swapped_step(tmp_path, swap, group, index):
    body = spot(tmp_path, candles())
    rows = body["sequence"]
    other = 4 if swap == "reason" else 5
    assert rows[index][swap] and rows[other][swap] and rows[index][swap] != rows[other][swap]
    ledger = body["ledger_sha256"]
    rows[index][swap], rows[other][swap] = rows[other][swap], rows[index][swap]
    result = verify(tmp_path / "fresh", seal(body), candles())
    assert (result["status"], result["group"], result["index"]) == ("mismatch", group, index)
    assert result["expected"][swap] == rows[index][swap] and result["actual"][swap] == rows[other][swap]
    assert result["expected"]["cash"] == result["actual"]["cash"] and body["ledger_sha256"] == ledger


@pytest.mark.parametrize(
    ("field", "group"),
    [("fees", "fees"), ("quantity", "quantity"), ("payout", "settlement"), ("cash", "cash"), ("fills", "fill")],
)
def test_resealed_event_evidence_fails_at_the_first_divergence(tmp_path, field, group):
    body = record(tmp_path, exact()["pack"], tape())
    body["sequence"][1][field] = [] if field == "fills" else "9"
    body["sequence"][2]["reason"] = "later"
    result = verify(tmp_path / "fresh", seal(body), tape())
    assert (result["status"], result["group"], result["index"]) == ("mismatch", group, 1)


@pytest.mark.parametrize("kind", ["spot", "event"])
@pytest.mark.parametrize("change", ["delete_middle", "delete_last", "append", "first_time", "last_time"])
def test_an_added_removed_or_retimed_step_fails_at_that_step(tmp_path, kind, change):
    original, data = recorded(tmp_path / "producer", kind)
    body = copy.deepcopy(original)
    rows = body["sequence"]
    if change == "delete_middle":
        # The spot run's step 3 is the entry stopped on its own candle.
        index, group = (3 if kind == "spot" else 1), "time"
        del rows[index]
    elif change == "delete_last":
        rows.pop()
        index, group = len(rows), "count"
    elif change == "append":
        rows.append(dict(rows[-1], at_ms=rows[-1]["at_ms"] + 1))
        index, group = len(rows) - 1, "count"
    else:
        index, group = (0 if change == "first_time" else len(rows) - 1), "time"
        rows[index]["at_ms"] += 1
    result = verify(tmp_path / "fresh", seal_steps(body), data)
    assert (result["status"], result["group"], result["index"]) == ("mismatch", group, index)
    rerun = original["sequence"]
    assert result["expected"] == (rows[index] if index < len(rows) else None)
    assert result["actual"] == (rerun[index] if index < len(rerun) else None)


@pytest.mark.parametrize("kind", ["spot", "event"])
@pytest.mark.parametrize(("field", "change"), [("count", 1), ("count", -1), ("first_ms", 1), ("last_ms", 1)])
def test_a_document_whose_count_or_end_times_alone_lie_cannot_verify(tmp_path, monkeypatch, kind, field, change):
    body, data = recorded(tmp_path / "producer", kind)
    body["input"][field] += change
    nothing_runs(monkeypatch)
    with pytest.raises(ValueError):
        verify(tmp_path / "fresh", rehash(body), data)


@pytest.mark.parametrize(("field", "claim"), [("provider", "coinbase"), ("market_id", "XBTUSD"), ("timeframe", "4h")])
def test_a_document_that_misnames_its_market_or_timeframe_fails_at_the_input(tmp_path, field, claim):
    pack = _pack()
    pack["markets"] = [
        {"venue": v, "pair": p} for v, p in (("kraken", "SUIUSD"), ("coinbase", "SUIUSD"), ("kraken", "XBTUSD"))
    ]
    body = spot(tmp_path / "producer", candles(), pack)
    ran = {key: body["input"][key] for key in ("provider", "market_id", "timeframe", "sha256")}
    body["input"][field] = claim
    result = verify(tmp_path / "fresh", seal(body), candles())
    assert (result["status"], result["group"], result["index"]) == ("mismatch", "input", None)
    assert (result["expected"], result["actual"]) == ({**ran, field: claim}, ran)


@pytest.mark.parametrize("change", ["version", "uv_lock_sha256", "python", "input", "ledger", "costs", "pack"])
def test_changed_engine_input_costs_or_pack_cannot_verify(tmp_path, change):
    data = candles()
    body = spot(tmp_path, data)
    if change == "input":
        data["candles"][0]["volume"] = "200"
    elif change == "ledger":
        body["ledger_sha256"] = "a" * 64
    elif change == "costs":
        body["costs"]["fee_bps"] = 41
    elif change == "pack":
        body["pack"]["risk"]["stop"]["pct"] = 11
    else:
        body["engine"][change] = {"version": "0.0.1", "python": "3.0", "uv_lock_sha256": "a" * 64}[change]
    result = verify(tmp_path / "fresh", seal(body), data)
    first = {"input": ("input", None), "ledger": ("ledger", None), "costs": ("fill", 3), "pack": ("decision", 2)}
    assert (result["status"], result["group"], result["index"]) == ("mismatch", *first.get(change, ("engine", None)))


@pytest.mark.parametrize("claim", [WAIVER_MODEL, "unknown"])
def test_an_event_document_that_claims_another_fee_model_is_a_costs_mismatch(tmp_path, claim):
    body = record(tmp_path / "producer", exact()["pack"], tape())
    # The recording's fee terms name no model version, so the replay reads them as the legacy no-waiver model.
    assert body["costs"]["fee_model"] == NO_WAIVER_MODEL
    body["costs"]["fee_model"] = claim
    result = verify(tmp_path / "fresh", seal(body), tape())
    assert (result["status"], result["group"], result["index"]) == ("mismatch", "costs", None)
    assert (result["expected"]["fee_model"], result["actual"]["fee_model"]) == (claim, NO_WAIVER_MODEL)


@pytest.mark.parametrize("kind", ["spot", "event"])
def test_a_changed_attachment_is_refused_before_any_strategy_runs(tmp_path, monkeypatch, kind):
    body, data = recorded(tmp_path / "producer", kind)
    if kind == "spot":
        data["candles"][0]["volume"] = "200"
    else:
        data["observations"][0]["captured_at_ms"] += 1
    nothing_runs(monkeypatch)
    result = verify(tmp_path / "fresh", body, data)
    assert (result["status"], result["group"], result["index"]) == ("mismatch", "input", None)
    assert (result["expected"], result["actual"]) == (body["input"]["sha256"], manifest.digest(data))


def test_tampered_document_is_refused_before_anything_runs(tmp_path, monkeypatch):
    body = spot(tmp_path, candles())
    body["sequence"][3]["cash"] = "1"
    monkeypatch.setattr(Backtester, "run", lambda *_: pytest.fail("a strategy ran"))
    with pytest.raises(ValueError):
        verify(tmp_path / "fresh", body, candles())


def test_holdout_travels_as_evidence_and_never_becomes_a_local_lock(tmp_path):
    producer, fresh = tmp_path / "producer", tmp_path / "fresh"
    lock(producer, 90 * HOUR)
    body = spot(producer, candles())
    assert (body["holdout"]["from_ms"], body["holdout"]["to_ms"]) == (90 * HOUR, 100 * HOUR)
    assert verify(fresh, body, candles())["status"] == "verified"
    assert verify(producer, body, candles())["status"] == "verified"
    assert not fresh.exists()


@pytest.mark.parametrize(
    ("start", "end", "tf", "spacing", "code"),
    [
        (1, 100 * HOUR, "1h", 1, "holdout_overlap"),
        (5 * HOUR, 5 * HOUR, "1h", 1, "holdout_overlap"),
        (8 * HOUR, 9 * HOUR, "1h", 4, "holdout_overlap"),
        (95 * HOUR, 100 * HOUR, "1h", 1, "holdout_lock_changed"),
    ],
)
def test_receiving_locks_refuse_without_running_or_returning_results(
    tmp_path, monkeypatch, start, end, tf, spacing, code
):
    producer, receiver = tmp_path / "producer", tmp_path / "receiver"
    if code == "holdout_lock_changed":
        lock(producer, 90 * HOUR)
    data = candles(ENTRY_THEN_EXIT_BARS, "4h" if spacing == 4 else "1h", spacing)
    body = spot(producer, data)
    lock(receiver, start, end, tf)
    if code == "holdout_overlap":
        with pytest.raises(ExperimentRefused) as refused:
            spot(receiver, data)
        assert refused.value.code == code
    monkeypatch.setattr(Backtester, "run", lambda *_: pytest.fail("a strategy ran"))
    result = verify(receiver, body, data)
    assert (result["status"], result["reason"]) == ("refused", code)
    assert result["index"] is result["expected"] is result["actual"] is None
    assert "sequence" not in json.dumps(result) and "cash" not in json.dumps(result)


def test_reruns_write_nothing_restore_nothing_and_use_no_network(tmp_path, monkeypatch):
    env_home = tmp_path / "env-home"
    env_home.mkdir()
    monkeypatch.setenv("KRELLBOT_HOME", str(env_home))

    def offline(*_args, **_kwargs):
        raise AssertionError("network used")

    monkeypatch.setattr(socket.socket, "connect", offline)
    monkeypatch.setattr(socket, "create_connection", offline)
    monkeypatch.setattr("urllib.request.build_opener", offline)
    receiver = tmp_path / "receiver"
    receiver.mkdir()
    lock(receiver, 90 * HOUR)
    before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    spot_body = spot(tmp_path / "producer", candles())
    event_body = record(tmp_path / "producer", exact()["pack"], tape())
    assert verify(receiver, spot_body, candles())["status"] == "verified"
    assert verify(receiver, event_body, tape())["status"] == "verified"
    assert {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()} == before
    assert not (tmp_path / "producer").exists() and list(env_home.iterdir()) == []


@pytest.mark.parametrize(
    "settings",
    [{"prec": 3}, {"prec": 8, "rounding": ROUND_FLOOR}, {"traps": [Inexact, Rounded]}, {"Emax": 3, "Emin": -3}],
)
def test_the_callers_decimal_context_cannot_change_a_result(tmp_path, settings):
    expected_spot = spot(tmp_path, candles(HALT_AND_OPEN_BARS), halting_pack())
    expected_event = record(tmp_path, exact()["pack"], tape(), execution={"queue_ahead": "9.25", "latency_ms": 0})
    with localcontext(Context(**settings)):
        assert spot(tmp_path, candles(HALT_AND_OPEN_BARS), halting_pack()) == expected_spot
        execution = {"queue_ahead": "9.25", "latency_ms": 0}
        assert record(tmp_path, exact()["pack"], tape(), execution=execution) == expected_event
        assert verify(tmp_path, expected_spot, candles(HALT_AND_OPEN_BARS))["status"] == "verified"
        assert verify(tmp_path, expected_event, tape())["status"] == "verified"


def test_no_caller_can_change_the_fixed_decimal_settings_another_caller_gets(tmp_path):
    expected = spot(tmp_path, candles(HALT_AND_OPEN_BARS), halting_pack())
    held = manifest.decimal_context()
    held.prec, held.rounding, held.Emax = 3, ROUND_FLOOR, 3
    held.traps[Inexact] = True
    fresh = manifest.decimal_context()
    assert (fresh.prec, fresh.rounding, fresh.Emax, fresh.traps[Inexact]) == (28, ROUND_HALF_EVEN, 999999, False)
    assert spot(tmp_path, candles(HALT_AND_OPEN_BARS), halting_pack()) == expected
    assert verify(tmp_path, expected, candles(HALT_AND_OPEN_BARS))["status"] == "verified"
    # No settings object is shared at module level, public or private, for in-process code to change.
    assert not [name for name, value in vars(manifest).items() if isinstance(value, Context)]


def test_hostile_inputs_are_bounded_before_a_strategy_runs(tmp_path, monkeypatch):
    monkeypatch.setattr(Backtester, "run", lambda *_: pytest.fail("a strategy ran"))
    rows = flat_bars(manifest.MAX_STEPS)
    with pytest.raises(ValueError, match="work"):
        spot(tmp_path, candles(rows), heavy_pack())
    too_many = candles(rows + [(manifest.MAX_STEPS * HOUR, "10", "11", "9", "10")])
    with pytest.raises(ValueError):
        spot(tmp_path, too_many)
    huge = candles()
    huge["candles"][1]["close"] = "1" * 10_000_000
    with pytest.raises(ValueError):
        spot(tmp_path, huge)


def test_a_hostile_document_cannot_make_verify_run_more_work_than_v1_allows(tmp_path, monkeypatch):
    # The sender attaches the bars its document names, so only the work bound stands before the run.
    data = candles(flat_bars(manifest.MAX_STEPS))
    body = manifest.build(
        pack=heavy_pack(),
        provider="kraken",
        market_id="SUIUSD",
        timeframe="1h",
        input_sha256=manifest.digest(data),
        starting_cash="10000",
        costs=options(False),
        sequence=[waiting_step(0)],
        ledger_sha256="b" * 64,
    )
    nothing_runs(monkeypatch)
    with pytest.raises(ValueError, match="work"):
        verify(tmp_path, body, data)


class Replayed(Exception):
    """The replay was reached."""


def test_an_event_recording_over_the_replay_limit_is_refused_before_it_replays(tmp_path, monkeypatch):
    body = record(tmp_path / "producer", exact()["pack"], tape())
    at_limit = tape()
    market = at_limit["observations"][0]["market"]
    market["rules_secondary"] = ""
    market["rules_secondary"] = "r" * (prediction_replay.MAX_BYTES - len(manifest.canonical(at_limit)))
    over = copy.deepcopy(at_limit)
    over["observations"][0]["market"]["rules_secondary"] += "r"
    sizes = (len(manifest.canonical(at_limit)), len(manifest.canonical(over)))
    assert sizes == (prediction_replay.MAX_BYTES, prediction_replay.MAX_BYTES + 1)

    def replayed(*_args, **_kwargs):
        raise Replayed

    monkeypatch.setattr(prediction_replay, "replay", replayed)
    for data, outcome in ((at_limit, Replayed), (over, ValueError)):
        # The sender names this recording's own digest, so only the size bound stands before the replay.
        named = seal(dict(copy.deepcopy(body), input={**body["input"], "sha256": manifest.digest(data)}))
        with pytest.raises(outcome):
            record(tmp_path / "producer", exact()["pack"], data)
        with pytest.raises(outcome):
            verify(tmp_path / "fresh", named, data)


def test_runs_v1_cannot_record_are_refused(tmp_path):
    plan = _pack()
    plan["schema_version"] = 1.1
    gapped = candles()
    del gapped["candles"][2]
    wide = _pack()
    wide["risk"]["stop"] = {"type": "atr", "len": 2, "mult": 20}
    below_zero = candles()
    below_zero["candles"][2]["high"] = "120"
    for pack, data, kwargs in [
        (plan, candles(), {"starting_cash": "10000", "costs": options(False)}),
        (_pack(), gapped, {"starting_cash": "10000", "costs": options(False)}),
        (_pack(), candles(), {"starting_cash": "10000", "costs": {**options(False), "slippage_mult": "0." + "1" * 20}}),
        (_pack(), candles(), {"starting_cash": "10000", "costs": options(False), "execution": {}}),
        (exact()["pack"], tape(), {"costs": options(True)}),
        (_pack(), candles(), {"starting_cash": "4.20", "costs": options(False)}),
        (wide, below_zero, {"starting_cash": "10000", "costs": options(False)}),
    ]:
        with pytest.raises(ValueError):
            record(tmp_path, pack, data, **kwargs)


def test_spot_steps_hold_four_fills_in_the_portable_schema(tmp_path):
    from jsonschema import Draft202012Validator

    body = spot(tmp_path, candles())
    level = {"side": "buy", "quantity": "1", "price": "1", "fee": "0", "is_stop": False}
    body["sequence"][1]["fills"] = [level] * (manifest.MAX_SPOT_FILLS + 1)
    assert not Draft202012Validator(manifest.SCHEMA).is_valid(body)
    body["sequence"][1]["fills"] = [dict(level, side="buy_yes")]
    assert not Draft202012Validator(manifest.SCHEMA).is_valid(body)


def test_an_oversized_document_is_refused_before_the_full_schema(tmp_path, monkeypatch):
    class Schema:
        def is_valid(self, _body):
            pytest.fail("the full schema ran")

    level = {"side": "buy", "quantity": "1", "price": "1", "fee": "0", "is_stop": False}
    many_fills, long_count = spot(tmp_path, candles()), spot(tmp_path, candles())
    many_fills["sequence"][1]["fills"] = [level] * (manifest.MAX_SPOT_FILLS + 1)
    long_count["input"]["count"] += 1
    monkeypatch.setattr(manifest, "_validator", Schema())
    for body in (many_fills, long_count):
        with pytest.raises(ValueError):
            manifest.validate(body)


def test_spot_input_digest_is_the_attachments_canonical_bytes(tmp_path):
    body = spot(tmp_path, candles())
    assert body["input"]["sha256"] == sha256(manifest.canonical(candles())).hexdigest()
