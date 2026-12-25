"""A changed later bar is a causal violation only if it changes an earlier decision.

All candles are synthetic test data, not market data.
"""

import copy
import socket
from decimal import ROUND_FLOOR, Context, Decimal, Inexact, Rounded, localcontext

import pytest

from krellbot.application import experiment_causality as causality
from krellbot.application.experiment_causality import diagnose
from krellbot.application.experiment_transfer import sample
from krellbot.application.experiment_verifier import record
from krellbot.backtest.engine import Backtester
from krellbot.pack import evaluate, indicators
from krellbot.pack.model import Target
from krellbot.packs import catalogue, mode_packs
from krellbot.research import experiment_manifest as manifest
from tests.test_experiment_manifest import options
from tests.test_experiment_verifier import (
    HALT_AND_OPEN_BARS,
    HOUR,
    candles,
    halting_pack,
    lock,
    nothing_runs,
    spot,
)
from tests.test_prediction_exact_replay import exact, tape
from tests.test_research_trace_fills import ENTRY_CANDLE_STOP_BARS, _pack

# Closes that rise, fall, crash below a 10% stop and recover, with volume above and below 150.
_CLOSES = (100, 104, 109, 113, 108, 102, 96, 91, 95, 100, 106, 112, 99, 84, 90, 97)
# Cash and costs on which main's engine rounds cash below zero when the copy above wave(12) from bar 9 on buys at
# its open, and stops on its own check (PARKING records the rounding). The experiment itself verifies.
ROUNDING_CASH = "14309147963684033620.67358742"
ROUNDING_COSTS = {**options(False), "slippage_bps": 0, "slippage_mult": "0.3"}
NONE_COULD_NOT_RUN = dict.fromkeys(("no_price_beyond_input", "numbers_refused", "engine_check", "ledger"), 0)


def wave(count, pair="SUIUSD", venue="kraken"):
    rows, previous = [], 100
    for i in range(count):
        close = _CLOSES[i % len(_CLOSES)] + abs(60 - i) // 8
        low = min(previous, close) - 2
        rows.append(
            {
                "ts_ms": i * HOUR,
                "open": str(previous),
                "high": str(max(previous, close) + 2),
                "low": str(low),
                "close": str(close),
                "volume": str(100 + 60 * (i % 3)),
            }
        )
        previous = close
    return {"format": "krellbot.candles.v1", "venue": venue, "pair": pair, "timeframe": "1h", "candles": rows}


def peek_pack(entry):
    """`peek` is an open average the tests replace with the next bar's close."""
    pack = _pack()
    pack["indicators"]["peek"] = {"fn": "sma", "src": "open", "len": 2}
    pack["entry"] = entry
    return pack


def plant_peek(monkeypatch):
    compute = indicators.compute

    def next_close(bars, spec):
        if spec.get("src") != "open":
            return compute(bars, spec)
        # Like a shifted series: the next close, or this close on the last bar.
        return [float(bars[min(i + 1, len(bars) - 1)].close) for i in range(len(bars))]

    monkeypatch.setattr(indicators, "compute", next_close)


def test_a_causal_run_shows_no_violation_and_keeps_correction_effects_apart(tmp_path):
    data = candles(HALT_AND_OPEN_BARS)
    body = spot(tmp_path, data, halting_pack())
    kept = copy.deepcopy((body, data))
    corrected = dict(data["candles"][4], close="90", low="80")
    result = diagnose(tmp_path, body, data, correction=corrected)
    assert (result["status"], result["causality"], result["coverage"]) == (
        "checked",
        "no_violation_found",
        "every_step",
    )
    future = result["future"]
    assert future["coverage"] == "every_step" and future["boundaries"] == list(range(1, 10))
    assert (future["runs"], future["unknown"], future["state"]) == (27, 0, "stable")
    correction = result["correction"]
    assert (correction["index"], correction["synthetic"], correction["state"]) == (4, False, "stable")
    assert correction["candle"] == corrected
    assert correction["before"]["compared"] == 4 and correction["before"]["changed_decisions"] == 0
    assert correction["after"]["first_index"] == 4 and correction["after"]["changed_decisions"] >= 1
    assert correction["sha256"] != result["input_sha256"] == manifest.digest(data)
    assert (body, data) == kept


@pytest.mark.parametrize(
    "pack",
    [row["pack"] for row in catalogue.list_examples()]
    + [mode_packs.load_mode_pack(kind) for kind in mode_packs.available_mode_kinds()]
    + [sample()[0]],
    ids=lambda pack: pack["id"],
)
def test_every_bundled_starter_pack_runs_without_a_false_violation(tmp_path, pack):
    market = pack["markets"][0]
    data = wave(120, market["pair"], market["venue"])
    body = record(tmp_path, pack, data, starting_cash="10000", costs=options(False))
    assert any(row["fills"] for row in body["sequence"])
    result = diagnose(tmp_path, body, data)
    assert (result["causality"], result["coverage"]) == ("no_violation_found", "sampled")
    assert result["future"]["state"] == "stable" and result["future"]["unknown"] == 0
    assert result["future"]["coverage"] == "sampled" and len(result["future"]["boundaries"]) == 64
    assert result["correction"]["state"] == "stable"


@pytest.mark.parametrize("at", range(11))
def test_a_future_read_at_any_step_is_caught_at_that_step(tmp_path, monkeypatch, at):
    decide = evaluate._decide

    def peeks(pack, computed, bars, atr, t):
        if t == at and t + 1 < len(bars):
            return Target(long=False, stop_price=None, reason="flat" if bars[t + 1].close > bars[t].close else "exit")
        return decide(pack, computed, bars, atr, t)

    monkeypatch.setattr(evaluate, "_decide", peeks)
    data = wave(12)
    body = spot(tmp_path, data)
    result = diagnose(tmp_path, body, data)
    assert result["causality"] == "violation" and result["future"]["state"] == "violation"
    assert result["future"]["first"]["index"] == at
    assert result["future"]["first"]["group"] == "decision"
    assert result["future"]["first"]["boundary"] == at + 1


def early_stop(step):
    def stopped(self, t, target, ledger, state):
        later = self.candles[t + 1] if t + 1 < len(self.candles) else None
        if ledger.qty and state.stop_price is not None and later is not None and later.low <= state.stop_price:
            # Sell on this bar because the next bar reaches the stop.
            state.stop_price = max(state.stop_price, self.candles[t].low)
        return step(self, t, target, ledger, state)

    return stopped


def trailing(step):
    def raised(self, t, target, ledger, state):
        legs = step(self, t, target, ledger, state)
        if ledger.qty and t + 1 < len(self.candles):
            # Trail the stop under the next bar's low.
            state.stop_price = max(state.stop_price or Decimal(0), self.candles[t + 1].low * Decimal("0.99"))
        return legs

    return raised


def own_candle(step):
    def skipped(self, t, target, ledger, state):
        legs = step(self, t, target, ledger, state)
        later = self.candles[t + 1] if t + 1 < len(self.candles) else None
        if state.pending is not None and state.pending.side == "buy" and later and later.low <= state.stop_price:
            # Skip an entry its own candle would stop.
            state.pending = None
        return legs

    return skipped


def stop_target(stop_at):
    def lower(stop, bars, atr, t):
        if t + 1 < len(bars):
            return bars[t + 1].low - 1
        return stop_at(stop, bars, atr, t)

    return lower


@pytest.mark.parametrize(
    ("plant", "bars", "group"),
    [
        ("stop_check", None, "decision"),
        ("trailing", None, "order"),
        ("same_bar", ENTRY_CANDLE_STOP_BARS, "order"),
        ("stop_price", None, "decision"),
    ],
)
def test_future_reads_in_stops_trailing_and_same_bar_rules_are_violations(tmp_path, monkeypatch, plant, bars, group):
    if plant == "stop_price":
        monkeypatch.setattr(evaluate, "_stop_at", stop_target(evaluate._stop_at))
    else:
        wrap = {"stop_check": early_stop, "trailing": trailing, "same_bar": own_candle}[plant]
        monkeypatch.setattr(Backtester, "step_bar", wrap(Backtester.step_bar))
    data = wave(40) if bars is None else candles(bars)
    body = spot(tmp_path, data)
    result = diagnose(tmp_path, body, data)
    first = result["future"]["first"]
    assert result["causality"] == "violation"
    assert first["group"] == group and first["boundary"] == first["index"] + 1


def test_a_masked_future_read_in_one_leaf_of_a_multi_condition_entry_is_caught(tmp_path, monkeypatch):
    plant_peek(monkeypatch)
    pack = peek_pack({"all": [["close", "crosses_above", "sma2"], ["peek", ">", "close"]]})
    data = wave(40)
    body = spot(tmp_path, data, pack)
    result = diagnose(tmp_path, body, data)
    first = result["future"]["first"]
    assert result["causality"] == "violation"
    assert first["group"] == "decision" and first["boundary"] == first["index"] + 1


@pytest.mark.parametrize(("ahead", "rises"), [(1, True), (2, False)])
def test_a_read_of_whether_a_later_bar_rises_or_falls_is_caught(tmp_path, monkeypatch, ahead, rises):
    decide = evaluate._decide

    def reads_shape(pack, computed, bars, atr, t):
        target = decide(pack, computed, bars, atr, t)
        later = bars[t + ahead] if t + ahead < len(bars) else None
        # In wave(12) bar 7 falls and bar 8 rises, so neither read holds on the original input.
        if t == 6 and later is not None and (later.close > later.open if rises else later.close < later.open):
            return Target(long=False, stop_price=None, reason="flat" if target.reason == "exit" else "exit")
        return target

    monkeypatch.setattr(evaluate, "_decide", reads_shape)
    data = wave(12)
    body = spot(tmp_path, data)
    result = diagnose(tmp_path, body, data)
    first = result["future"]["first"]
    assert result["causality"] == "violation" and result["future"]["coverage"] == "every_step"
    assert (first["index"], first["group"]) == (6, "decision") and 6 < first["boundary"] <= 6 + ahead


def toggles_at(step, read):
    """A `_decide` that turns step ``step``'s decision around when ``read(bars, step)`` holds."""
    decide = evaluate._decide

    def planted(pack, computed, bars, atr, t):
        target = decide(pack, computed, bars, atr, t)
        if t == step and t + 1 < len(bars) and read(bars, t):
            return Target(long=False, stop_price=None, reason="flat" if target.reason == "exit" else "exit")
        return target

    return planted


# Bar 7 of wave(12) opens at 102, closes at 97 and spans 95 to 104. Each read names the copy that turns it around.
SIZE_READS = {
    "range_over_6": (lambda bar: bar.high - bar.low > 6, "below"),
    "body_over_4": (lambda bar: abs(bar.close - bar.open) > 4, "below"),
    "range_over_30": (lambda bar: bar.high - bar.low > 30, "above"),
    "range_under_a_hundredth_of_its_low": (lambda bar: (bar.high - bar.low) / bar.low < Decimal("0.01"), "below"),
}


@pytest.mark.parametrize("read", SIZE_READS)
def test_a_read_of_how_wide_a_later_bar_is_is_caught(tmp_path, monkeypatch, read):
    size, copy = SIZE_READS[read]
    monkeypatch.setattr(evaluate, "_decide", toggles_at(6, lambda bars, t: size(bars[t + 1])))
    data = wave(12)
    result = diagnose(tmp_path, spot(tmp_path, data), data)
    first = result["future"]["first"]
    assert result["causality"] == "violation"
    assert (first["index"], first["group"], first["boundary"], first["mutation"]) == (6, "decision", 7, copy)


def test_a_fall_read_through_floats_as_conditions_read_prices_is_caught(tmp_path, monkeypatch):
    # Bar 8 of wave(12) rises, so only a copy whose bar 8 falls can turn this read around.

    def falls(bars, t):
        return float(bars[t + 1].close) < float(bars[t + 1].open)

    monkeypatch.setattr(evaluate, "_decide", toggles_at(7, falls))
    data = wave(12)
    result = diagnose(tmp_path, spot(tmp_path, data), data)
    first = result["future"]["first"]
    assert (first["index"], first["boundary"], first["mutation"]) == (7, 8, "below")


@pytest.mark.parametrize("leak", ["next_bar", "series_length"])
def test_an_indicator_that_reads_a_later_bar_without_changing_a_decision_is_not_a_violation(
    tmp_path, monkeypatch, leak
):
    if leak == "next_bar":
        plant_peek(monkeypatch)
        pack = peek_pack({"any": [["close", "crosses_above", "sma2"], ["peek", ">", 1000000]]})
    else:
        compute = indicators.compute

        def counts_bars(bars, spec):
            return [None if v is None else v + len(bars) / 10**9 for v in compute(bars, spec)]

        monkeypatch.setattr(indicators, "compute", counts_bars)
        pack = _pack()
    data = wave(30)
    body = spot(tmp_path, data, pack)
    result = diagnose(tmp_path, body, data)
    future = result["future"]
    assert result["causality"] == "no_violation_found"
    assert (future["state"], future["first"], future["changed_runs"]) == ("indicator_read_later_bar", None, 0)
    assert future["indicator_only_runs"] > 0 and future["first_indicator"]["index"] <= 1


def test_a_correction_catches_an_earlier_read_of_the_corrected_candle(tmp_path, monkeypatch):
    decide = evaluate._decide

    def reads_bar_seven(pack, computed, bars, atr, t):
        if t == 5 and len(bars) > 7:
            return Target(long=False, stop_price=None, reason="exit" if bars[7].close < 100 else "flat")
        return decide(pack, computed, bars, atr, t)

    monkeypatch.setattr(evaluate, "_decide", reads_bar_seven)
    data = wave(12)
    body = spot(tmp_path, data)
    corrected = dict(data["candles"][7], close="120", high="122")
    result = diagnose(tmp_path, body, data, correction=corrected)
    correction = result["correction"]
    assert (correction["state"], correction["before"]["first_index"]) == ("violation", 5)
    assert correction["before"]["first_group"] == "decision" and result["causality"] == "violation"


def test_recursive_warmup_differences_stay_sensitivity(tmp_path):
    pack, source = sample()
    pack["indicators"]["sma20"]["fn"] = "ema"
    # The bundled first closes descend linearly, giving equal EMA seeds at this cut.
    source["candles"][0]["close"] = "2.1780"
    body = record(tmp_path, pack, source, starting_cash="1000", costs=options(False))
    result = diagnose(tmp_path, body, source, drop=4)
    warmup = result["warmup"]
    assert result["causality"] == "no_violation_found"
    assert warmup["state"] == "sensitive" and warmup["changed_indicators"] > 0
    assert warmup["compared"] > 0 and warmup["excluded"] > 0 and warmup["first_index"] >= 23


def test_a_cross_is_compared_only_where_both_runs_have_the_bar_before(tmp_path):
    data = candles(HALT_AND_OPEN_BARS)
    result = diagnose(tmp_path, spot(tmp_path, data, halting_pack()), data, drop=1)
    # Bar 2 crosses above the average. Without bar 0, the shorter run has no average on bar 1 to cross from.
    assert result["warmup"] == {
        "removed": 1,
        "compared": 7,
        "excluded": 2,
        "first_index": None,
        "changed_decisions": 0,
        "changed_indicators": 0,
        "state": "stable",
    }


@pytest.mark.parametrize("drop", [5, 6, 50])
def test_too_little_comparable_history_is_unknown(tmp_path, drop):
    data = candles()
    result = diagnose(tmp_path, spot(tmp_path, data), data, drop=drop)
    assert result["warmup"]["state"] == "unknown" and result["warmup"]["compared"] == 0


def test_a_one_bar_experiment_has_nothing_earlier_to_compare(tmp_path):
    data = candles(((0, "90", "91", "89", "90"),))
    result = diagnose(tmp_path, spot(tmp_path, data), data)
    assert (result["causality"], result["coverage"]) == ("unknown", "none")
    assert (result["future"]["state"], result["future"]["coverage"]) == ("unknown", "none")
    assert result["correction"]["state"] == "unknown" and result["correction"]["index"] == 0
    assert result["warmup"]["state"] == "unknown"


def test_changed_bars_stay_valid_candles_at_the_limits_of_the_attachment(tmp_path):
    bars = ((0, "90", "91", "89", "90"), (HOUR, "90", "9999999999999998", "0.0000000000000001", "95"))
    bars += ((2 * HOUR, "95", "96", "94", "95"),)
    data = candles(bars)
    # The largest volume an attachment holds: no volume lies above it.
    data["candles"][2]["volume"] = "9999999999999999"
    result = diagnose(tmp_path, spot(tmp_path, data), data)
    future = result["future"]
    above = {"low": "9999999999999998.1", "high": "9999999999999999", "volume": "9999999999999999"}
    assert (future["above"], future["below"]) == (above, None)
    assert future["runs"] == 4 and future["unknown"] == 2
    # Nothing lies below the smallest price, so the verdict says reruns are missing.
    assert result["causality"] == "incomplete"
    flat = dict.fromkeys(("open", "high", "low", "close"), "9999999999999999")
    assert result["correction"]["candle"] == {"ts_ms": HOUR, **flat, "volume": "9999999999999999"}


@pytest.mark.parametrize(
    ("high", "low", "above_low", "below_low", "below_high"),
    [
        # A price lies between the input's top and the largest whole price only at the 13th decimal.
        ("9999999999999998.9999999999995", "0.0000000000000004", "9999999999999998.9999999999996", "1E-16", "2E-16"),
        # Half the lowest price is the smallest price an attachment holds, so the copy below is flat.
        ("96", "0.0000000000000002", "96.00000000001", "1E-16", "1E-16"),
        # The copy below a whole half price sits a hair under it, far enough apart for floats.
        ("96", "84", "96.00000000001", "41.99999999999", "42"),
    ],
)
def test_each_copy_finds_its_second_price_when_one_exists(tmp_path, high, low, above_low, below_low, below_high):
    bars = ((0, "90", "91", "89", "90"), (HOUR, "90", high, low, "95"), (2 * HOUR, "95", "96", "94", "95"))
    data = candles(bars)
    future = diagnose(tmp_path, spot(tmp_path, data), data)["future"]
    text = manifest.amount
    assert (future["above"]["low"], future["below"]["low"], future["below"]["high"]) == (
        above_low,
        text(Decimal(below_low)),
        text(Decimal(below_high)),
    )
    assert Decimal(future["above"]["low"]) > Decimal(high) and Decimal(future["below"]["high"]) < Decimal(low)


def test_an_engine_check_that_stops_a_changed_copy_counts_as_unknown(tmp_path):
    data = wave(12)
    body = record(tmp_path, _pack(), data, starting_cash=ROUNDING_CASH, costs=ROUNDING_COSTS)
    result = diagnose(tmp_path, body, data)
    assert (result["status"], result["causality"]) == ("checked", "incomplete")
    assert (result["future"]["runs"], result["future"]["unknown"]) == (32, 1)
    assert result["future"]["could_not_run"] == {**NONE_COULD_NOT_RUN, "engine_check": 1}


def test_a_copy_whose_fills_stop_reconciling_at_or_after_the_changed_bar_counts_as_unknown(tmp_path, monkeypatch):
    execute = Backtester._execute_pending
    step = Backtester.step_bar

    def remembers(self, t, target, ledger, state):
        self.at = t
        return step(self, t, target, ledger, state)

    def free_before_loud_bars(self, pending, ledger, candle_open):
        # No fee when the next bar trades over 150: the run's fills then disagree with its own fee.
        later = self.candles[self.at + 1] if self.at + 1 < len(self.candles) else None
        saved, self.fee_bps = self.fee_bps, 0 if later is not None and later.volume > 150 else self.fee_bps
        try:
            return execute(self, pending, ledger, candle_open)
        finally:
            self.fee_bps = saved

    monkeypatch.setattr(Backtester, "step_bar", remembers)
    monkeypatch.setattr(Backtester, "_execute_pending", free_before_loud_bars)
    data = wave(40)
    body = spot(tmp_path, data)
    unreconciled = []
    trace = causality._trace

    def watched(*args):
        try:
            return trace(*args)
        except ValueError as error:
            unreconciled.append(str(error))
            raise

    monkeypatch.setattr(causality, "_trace", watched)
    result = diagnose(tmp_path, body, data)
    assert unreconciled and set(unreconciled) == {"Experiment fills do not reconcile with the ledger."}
    unknown = result["future"]["unknown"]
    assert result["future"]["could_not_run"] == {**NONE_COULD_NOT_RUN, "ledger": unknown}
    assert 0 < unknown <= len(unreconciled)
    # The read of the next bar's volume also changes earlier fees, which the copy below shows.
    assert result["causality"] == "violation" and result["future"]["first"]["group"] == "fill"


TOP = Decimal(150)  # above every close of wave(40), below every price of the copy above it


def overspends_or_misreports(kind):
    """A buy whose next bar closes above 150 spends more than the cash, or reports a fee it did not charge."""
    execute = Backtester._execute_pending

    def planted(self, pending, ledger, candle_open):
        price = execute(self, pending, ledger, candle_open)
        later = self.candles[self.at + 1] if self.at + 1 < len(self.candles) else None
        if pending.side == "buy" and ledger.last_fill_qty and later is not None and later.close > TOP:
            if kind == "engine_check":
                ledger.cash -= ledger.cash + 1
            else:
                ledger.last_fill_fee += 1
        return price

    return planted


def remembers_the_step(monkeypatch):
    step = Backtester.step_bar

    def remembers(self, t, target, ledger, state):
        self.at = t
        return step(self, t, target, ledger, state)

    monkeypatch.setattr(Backtester, "step_bar", remembers)


@pytest.mark.parametrize("cause", ["engine_check", "ledger"])
def test_a_copy_that_stops_before_the_changed_bar_is_a_violation(tmp_path, monkeypatch, cause):
    remembers_the_step(monkeypatch)
    monkeypatch.setattr(Backtester, "_execute_pending", overspends_or_misreports(cause))
    data = wave(40)
    result = diagnose(tmp_path, spot(tmp_path, data), data)
    first = result["future"]["first"]
    assert result["causality"] == "violation" and result["future"]["state"] == "violation"
    assert (first["group"], first["mutation"], first["boundary"]) == (cause, "above", first["index"] + 1)
    assert result["future"]["could_not_run"][cause] == 0


@pytest.mark.parametrize("cause", ["engine_check", "ledger"])
def test_a_corrected_copy_that_stops_before_the_corrected_candle_is_a_violation(tmp_path, monkeypatch, cause):
    data = wave(40)
    body = spot(tmp_path, data)
    bought = next(t for t, row in enumerate(body["sequence"]) if any(f["side"] == "buy" for f in row["fills"]))
    remembers_the_step(monkeypatch)
    monkeypatch.setattr(Backtester, "_execute_pending", overspends_or_misreports(cause))
    corrected = dict(data["candles"][bought + 1], close="200", high="202")
    result = diagnose(tmp_path, body, data, correction=corrected)
    correction = result["correction"]
    assert (correction["state"], correction["stopped"]) == ("violation", {"index": bought, "cause": cause})
    assert correction["before"] is correction["after"] is None and result["causality"] == "violation"


def test_an_assertion_raised_outside_the_engine_is_not_hidden(tmp_path, monkeypatch):
    decide = evaluate._decide

    def fails_on_copies(pack, computed, bars, atr, t):
        assert max(bar.high for bar in bars) < 150, "planted fault"
        return decide(pack, computed, bars, atr, t)

    monkeypatch.setattr(evaluate, "_decide", fails_on_copies)
    data = wave(12)
    body = spot(tmp_path, data)
    with pytest.raises(AssertionError, match="planted fault"):
        diagnose(tmp_path, body, data)


def spike(data):
    """The first candle spans the highest and lowest prices an attachment holds."""
    data["candles"][0].update(high="9999999999999999", low="0.0000000000000001")
    return data


def test_reruns_that_cannot_run_never_read_as_no_violation(tmp_path, monkeypatch):
    decide = evaluate._decide

    def peeks(pack, computed, bars, atr, t):
        # A level inside the input's range, which only the flat copies beyond the range could reach.
        if t + 1 < len(bars) and bars[t + 1].close > 1_000_000:
            return Target(long=False, stop_price=None, reason="exit")
        return decide(pack, computed, bars, atr, t)

    monkeypatch.setattr(evaluate, "_decide", peeks)
    data = spike(wave(40))
    result = diagnose(tmp_path, spot(tmp_path, data), data)
    future = result["future"]
    assert (future["above"], future["below"], future["runs"], future["unknown"]) == (None, None, 39, 78)
    assert future["could_not_run"] == {**NONE_COULD_NOT_RUN, "no_price_beyond_input": 78}
    assert result["correction"]["stopped"] == {"index": None, "cause": "no_price_beyond_input"}
    assert (result["causality"], result["coverage"]) == ("incomplete", "every_step")
    assert future["state"] == "stable" and result["correction"]["state"] == "unknown"


def test_a_found_violation_stays_a_violation_when_other_reruns_cannot_run(tmp_path, monkeypatch):
    decide = evaluate._decide

    def counts_bars(pack, computed, bars, atr, t):
        if t == len(bars) - 3:
            return Target(long=False, stop_price=None, reason="exit")
        return decide(pack, computed, bars, atr, t)

    monkeypatch.setattr(evaluate, "_decide", counts_bars)
    data = spike(wave(40))
    result = diagnose(tmp_path, spot(tmp_path, data), data)
    assert result["future"]["unknown"] == 78 and result["future"]["first"]["mutation"] == "removed"
    assert result["causality"] == "violation"


def test_a_heavy_pack_is_sampled_even_on_a_short_experiment(tmp_path):
    pack = _pack()
    pack["indicators"] = {f"s{i}": {"fn": "sma", "src": "close", "len": 599} for i in range(400)}
    pack["indicators"]["sma2"] = {"fn": "sma", "src": "close", "len": 2}
    pack["entry"] = {"any": [["close", "crosses_above", "sma2"]] + [["close", ">", f"s{i}"] for i in range(400)]}
    data = wave(65)
    result = diagnose(tmp_path, spot(tmp_path, data, pack), data)
    boundaries = result["future"]["boundaries"]
    fits = causality.MAX_CHECK_WORK // (2 * 65 * causality._units(pack))
    assert len(boundaries) == (fits - 3) // 3 < 64 and boundaries[-1] == 64
    assert (result["coverage"], result["future"]["coverage"]) == ("sampled", "sampled")


def test_the_check_stays_within_its_work_and_always_tries_the_last_bar(tmp_path, monkeypatch):
    data = wave(200)
    body = spot(tmp_path, data)
    runs = []
    trace = causality._trace
    monkeypatch.setattr(causality, "_trace", lambda *args: runs.append(len(args[1])) or trace(*args))
    result = diagnose(tmp_path, body, data)
    boundaries = result["future"]["boundaries"]
    assert (result["coverage"], result["future"]["coverage"]) == ("sampled", "sampled")
    assert len(boundaries) == 64 and boundaries[-1] == 199
    assert len(runs) == 2 + 3 * 64 and max(runs) == 200
    # The largest experiment v1 accepts leaves room for six reruns: one boundary.
    assert causality.MAX_CHECK_WORK // (2 * causality.MAX_SPOT_WORK) == 6
    runs.clear()
    monkeypatch.setattr(causality, "MAX_CHECK_WORK", 6 * 2 * 200 * causality._units(body["pack"]))
    result = diagnose(tmp_path, body, data)
    assert result["future"]["boundaries"] == [199] and len(runs) == 2 + 3


def test_a_receiving_holdout_lock_refuses_before_any_check_runs(tmp_path, monkeypatch):
    producer, receiver = tmp_path / "producer", tmp_path / "receiver"
    data = candles()
    body = spot(producer, data)
    lock(receiver, 1)
    monkeypatch.setattr(Backtester, "run", lambda *_: pytest.fail("a strategy ran"))
    result = diagnose(receiver, body, data)
    assert (result["status"], result["reason"]) == ("refused", "holdout_overlap")
    assert result["index"] is result["expected"] is result["actual"] is None


def test_an_experiment_that_does_not_verify_gets_the_verifiers_answer(tmp_path, monkeypatch):
    data = candles()
    body = spot(tmp_path, data)
    data["candles"][0]["volume"] = "200"
    nothing_runs(monkeypatch)
    result = diagnose(tmp_path, body, data)
    assert (result["status"], result["group"]) == ("mismatch", "input")


def test_an_event_experiment_is_refused_before_anything_runs(tmp_path, monkeypatch):
    body = record(tmp_path, exact()["pack"], tape())
    nothing_runs(monkeypatch)
    with pytest.raises(ValueError, match="spot"):
        diagnose(tmp_path, body, tape())


@pytest.mark.parametrize("bad", ["time", "unchanged", "negative", "not_a_candle", "drop_zero", "drop_bool"])
def test_impossible_corrections_and_warmups_refuse(tmp_path, bad):
    data = candles()
    body = spot(tmp_path, data)
    correction = dict(data["candles"][2], close="95")
    if bad == "time":
        correction["ts_ms"] += 1
    if bad == "unchanged":
        correction = dict(data["candles"][2], close="100.0")
    if bad == "negative":
        correction["low"] = "-1"
    if bad == "not_a_candle":
        correction = [correction]
    drop = {"drop_zero": 0, "drop_bool": True}.get(bad)
    with pytest.raises(ValueError):
        diagnose(tmp_path, body, data, drop=drop, correction=correction)


def test_checks_write_nothing_change_nothing_and_use_no_network(tmp_path, monkeypatch):
    def offline(*_args, **_kwargs):
        raise AssertionError("network used")

    monkeypatch.setattr(socket.socket, "connect", offline)
    monkeypatch.setattr(socket, "create_connection", offline)
    receiver = tmp_path / "receiver"
    receiver.mkdir()
    lock(receiver, 90 * HOUR)
    data = candles(HALT_AND_OPEN_BARS)
    body = spot(tmp_path / "producer", data, halting_pack())
    kept = copy.deepcopy((body, data))
    before = {p: p.is_file() and p.read_bytes() for p in tmp_path.rglob("*")}
    assert diagnose(receiver, body, data)["status"] == "checked"
    assert {p: p.is_file() and p.read_bytes() for p in tmp_path.rglob("*")} == before
    assert (body, data) == kept


@pytest.mark.parametrize(
    "settings",
    [{"prec": 3}, {"prec": 8, "rounding": ROUND_FLOOR}, {"traps": [Inexact, Rounded]}, {"Emax": 3, "Emin": -3}],
)
def test_the_callers_decimal_context_cannot_change_a_check(tmp_path, settings):
    data = wave(40)
    body = spot(tmp_path, data)
    expected = diagnose(tmp_path, body, data)
    with localcontext(Context(**settings)):
        assert diagnose(tmp_path, body, data) == expected
