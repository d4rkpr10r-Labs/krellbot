"""Three frozen alternatives face one decision clock, identical evidence and the same next book."""

from copy import deepcopy
from decimal import ROUND_UP, Decimal, Inexact, Rounded, localcontext

import pytest

from krellbot.application import cross_market_study
from krellbot.application.cross_market_study import study
from krellbot.application.experiment_verifier import ExperimentRefused
from krellbot.application.forecast_scores import frozen_scores
from krellbot.predictions.edge import MAX_AGE_MS
from krellbot.predictions.fees import WAIVER_MODEL
from krellbot.research import experiment_manifest as manifest
from krellbot.research.holdout_locks import HoldoutLockKey, holdout_locks_path, record_holdout_lock
from tests.test_btc_events import AS_OF, DECISION, HOUR, NOW, candle, frame, mapping, polymarket, source, stream
from tests.test_btc_events import swap as swap_tokens
from tests.test_forecast_split import DAMAGED_HOLDOUT, damage, locked_registry
from tests.test_prediction_exact_replay import exact
from tests.test_prediction_run_recovery import fixture as recovery_fixture

fixture = recovery_fixture

SIDES = ("yes_bids", "yes_asks", "no_bids", "no_asks")


def final(row, result="yes", settled=None):
    """The reading ``row`` once the provider has finalized ``result``."""
    row.update(book=None, fees=None)
    at = row["captured_at_ms"]
    row["market"].update(
        lifecycle="finalized",
        provider_status="finalized",
        result=result,
        settled_ts_ms=at if settled is None else settled,
    )
    return row


def tape(*rows, outcome="yes"):
    """Readings at NOW and NOW + 1000 and a final at NOW + 2000, as public provider data."""
    data = source(*(rows or (frame(NOW), frame(NOW + 1000), final(frame(NOW + 2000), outcome))))
    data["source"] = "Kalshi public data"
    return data


def case(outcome="yes", *, recording=None, spot=None, prior="0.50", market="KXBTC-TEST", **terms):
    data = recording or tape(outcome=outcome)
    data["market_id"] = market
    for raw in data["observations"]:
        raw["market"]["id"]["market_ticker"] = market
    pack = exact()["pack"]
    pack["market"]["market_id"] = market
    pack["forecast"].update(probability_yes=prior, as_of_ms=AS_OF)
    return {
        "recording": data,
        "mapping": mapping(**terms),
        "spot": stream(candle()) if spot is None else spot,
        "pack": pack,
        "decision_ms": DECISION,
        "as_of_ms": AS_OF,
    }


def statuses(row, mode):
    return [step["status"] for step in row["executions"][mode]["sequence"]]


def fills(row):
    return [fill for run in row["executions"].values() for step in run["sequence"] for fill in step["fills"]]


@pytest.mark.parametrize(
    ("outcome", "effect", "payout", "briers"),
    [("yes", "helped", "2", ("0.3025", "0.2025", "0.25")), ("no", "failed", "0", ("0.2025", "0.3025", "0.25"))],
)
def test_three_alternatives_share_one_clock_and_match_between_homes(tmp_path, outcome, effect, payout, briers):
    item = case(outcome)
    original = deepcopy(item)
    report = study(tmp_path / "a", [item])
    with localcontext() as context:
        context.prec, context.rounding = 3, ROUND_UP
        context.traps[Inexact] = context.traps[Rounded] = True
        assert study(tmp_path / "b", [item]) == report
    assert item == original
    assert report["study_sha256"] == manifest.digest({k: v for k, v in report.items() if k != "study_sha256"})
    assert "python" not in report["engine"]
    row = report["decisions"][0]
    assert (row["effect"], row["reason"], row["outcome"]) == (effect, None, "settled")
    assert row["target_yes"] == ("1" if outcome == "yes" else "0")
    assert row["baseline"]["midpoint"] == "0.45" and row["group"] == f"btc-cutoff:{NOW + 1800}"
    assert row["probabilities"] == {"market": "0.45", "spot": "0.55", "removed": "0.50"}
    assert row["probe"]["probability_yes"] == "0.60" and row["input_sha256"] == manifest.digest(item)
    for mode in ("market", "removed"):
        assert statuses(row, mode) == ["no_trade", "no_trade", "refused"]
    trace = row["executions"]["spot"]["sequence"]
    assert [step["status"] for step in trace] == ["waiting", "filled", "settled"]
    assert [step["at_ms"] for step in trace] == [DECISION, NOW + 1000, NOW + 2000]
    assert trace[1]["fills"] == [{"side": "buy_yes", "quantity": "2", "price": "0.5", "fee": "0.035", "is_stop": False}]
    assert trace[2]["payout"] == payout
    assert {run["probability_yes"] for run in row["executions"].values()} == {"0.45", "0.55", "0.5"}
    assert report["effects"] == {effect: 1}
    scores = report["common"]["scores"]
    assert report["common"]["n"] == 1 and {mode: scores[mode]["n"] for mode in scores} == dict.fromkeys(scores, 1)
    assert (scores["market"]["brier"], scores["spot"]["brier"], scores["removed"]["brier"]) == briers
    assert scores["market"]["difference"] == "0" and scores["spot"]["paired"] == 1
    for mode, coverage in report["coverage"].items():
        assert coverage == {"decisions": 1, "forecasts": 1, "resolved": 1, "no_forecast": {}, "ran": 1, "not_run": {}}
    for home in ("a", "b"):
        assert not (tmp_path / home / "ops.sqlite").exists() and not holdout_locks_path(tmp_path / home).exists()


def far(*rows):
    """A contract that closes ten hours out, so a reading a minute after the decision is still before it."""
    terms = {"close_ts_ms": NOW + 10 * HOUR}
    rows = rows or (frame(NOW, **terms), frame(NOW + 1000, **terms), final(frame(NOW + 10 * HOUR + 1000, **terms)))
    return case(recording=tape(*rows), cutoff_ms=NOW + 10 * HOUR)


def gapped(at=DECISION + MAX_AGE_MS + 1, change=lambda row: row):
    terms = {"close_ts_ms": NOW + 10 * HOUR}
    later = change(frame(at, **terms))
    return far(frame(NOW, **terms), later, final(frame(NOW + 10 * HOUR + 1000, **terms)))


def gapped_and_paused():
    return gapped(change=paused)


def empty(row):
    for side in SIDES:
        row["book"][side] = []


def late_final():
    return case(recording=tape(frame(NOW), final(frame(NOW + 2000))))


def only_reading():
    return case(recording=tape(frame(NOW)))


DEPTH = {
    "decision book missing": (lambda r: r[0].update(book=None), "missing_decision_depth"),
    "decision book empty": (lambda r: empty(r[0]), "missing_decision_depth"),
    "decision book stale": (
        lambda r: r[0]["book"].update(observed_at_ms=DECISION - MAX_AGE_MS - 1),
        "stale_decision_depth",
    ),
    "later book missing": (lambda r: r[1].update(book=None), "missing_later_depth"),
    "later book empty": (lambda r: empty(r[1]), "missing_later_depth"),
    "later book repeated": (lambda r: r[1]["book"].update(observed_at_ms=DECISION), "repeated_depth"),
    "later market paused": (
        lambda r: r[1]["market"].update(lifecycle="paused", provider_status="inactive"),
        "missing_later_depth",
    ),
    "later market shows a result": (lambda r: r[1]["market"].update(result="yes"), "missing_later_depth"),
}


@pytest.mark.parametrize("name", DEPTH)
def test_missing_repeated_or_stale_depth_blocks_every_fill(tmp_path, name):
    change, reason = DEPTH[name]
    item = case()
    change(item["recording"]["observations"])
    row = study(tmp_path, [item])["decisions"][0]
    # The forecasts are still judged against the outcome. Only execution is blocked.
    assert row["effect"] == "helped"
    # A decision book that cannot be traded at the decision gives no midpoint either: a stale one is judged
    # at the decision clock, although it was fresh at the source time.
    unpriced = name.startswith("decision")
    for mode, run in row["executions"].items():
        expected = ("skipped", "no_midpoint") if mode == "market" and unpriced else ("blocked", reason)
        assert (run["status"], run["reason"], run["sequence"]) == (*expected, [])
    assert row["baseline"] is None if unpriced else row["baseline"]["midpoint"] == "0.45"


@pytest.mark.parametrize(
    ("build", "reason", "effect"),
    [
        (gapped, "gapped_depth", "helped"),
        (gapped_and_paused, "missing_later_depth", "helped"),
        (late_final, "missing_later_depth", "helped"),
        (only_reading, "missing_later_depth", "unknown"),
    ],
)
def test_no_fill_without_a_fresh_open_book_within_a_minute_of_the_decision(tmp_path, build, reason, effect):
    row = study(tmp_path, [build()])["decisions"][0]
    assert row["effect"] == effect and not fills(row)
    assert {(run["status"], run["reason"]) for run in row["executions"].values()} == {("blocked", reason)}


def test_far_close_control_fills_on_the_later_book(tmp_path):
    row = study(tmp_path, [far()])["decisions"][0]
    assert statuses(row, "spot") == ["waiting", "filled", "settled"] and len(fills(row)) == 1


def one_sided(asks):
    """The decision book with asks on one side only, its Kalshi ladders still derived from each other."""

    def build():
        item = case()
        book = item["recording"]["observations"][0]["book"]
        if asks == "no":
            book.update(yes_asks=[], no_bids=[])
        else:
            book.update(yes_bids=[], no_asks=[])
        return item

    return build


def stale_edge():
    item = case()
    item["recording"]["observations"][0]["book"]["observed_at_ms"] = DECISION - MAX_AGE_MS
    return item


@pytest.mark.parametrize(
    "build",
    [stale_edge, lambda: gapped(at=DECISION + MAX_AGE_MS), one_sided("no"), one_sided("yes")],
    ids=["decision book a minute old", "later book a minute after", "only no asks", "only yes asks"],
)
def test_depth_a_minute_from_the_decision_or_with_asks_on_one_side_still_counts(tmp_path, build):
    row = study(tmp_path, [build()])["decisions"][0]
    assert row["executions"]["spot"]["status"] == "ran"
    assert "blocked" not in {run["status"] for run in row["executions"].values()}


@pytest.mark.parametrize("terms", [{"cutoff_ms": NOW + 900}, {}])
def test_a_later_book_at_the_cutoff_or_forecast_expiry_is_missed(tmp_path, terms):
    item = case(**terms)
    if not terms:
        item["pack"]["forecast"]["expires_at_ms"] = NOW + 1000
    row = study(tmp_path, [item])["decisions"][0]
    assert row["effect"] == "helped" and not fills(row)
    assert {(run["status"], run["reason"]) for run in row["executions"].values()} == {("blocked", "missed_deadline")}


def test_a_bar_received_exactly_at_the_decision_is_late_even_when_the_source_time_is_the_decision(tmp_path):
    item = case(spot=stream(candle(at=DECISION)))
    item["as_of_ms"] = DECISION
    row = study(tmp_path, [item])["decisions"][0]
    assert (row["effect"], row["reason"], row["probabilities"]["spot"]) == ("too_late", "late_publication", None)


@pytest.mark.parametrize("close", ["90", "250"])
def test_late_publication_reads_too_late_and_its_price_never_enters(tmp_path, close):
    item = case(spot=stream(candle(close, at=DECISION + 1)))
    row = study(tmp_path, [item])["decisions"][0]
    assert (row["effect"], row["reason"], row["probabilities"]["spot"]) == ("too_late", "late_publication", None)
    assert row["executions"]["spot"] == {
        **row["executions"]["spot"],
        "status": "skipped",
        "reason": "no_available_close",
    }
    assert statuses(row, "removed") == statuses(row, "market") == ["no_trade", "no_trade", "refused"]
    assert {k: v for k, v in row.items() if k != "input_sha256"} == {
        k: v
        for k, v in study(tmp_path, [case(spot=stream(candle("1", at=DECISION + 1)))])["decisions"][0].items()
        if k != "input_sha256"
    }


def deciding(item, decision):
    """``item`` decided at ``decision``, with the source time a millisecond before it."""
    item["decision_ms"], item["as_of_ms"] = decision, decision - 1
    return item


def closed_by_provider(row):
    row.update(book=None, fees=None)
    row["market"].update(lifecycle="closed", provider_status="closed")
    return row


def paused(row):
    row["market"].update(lifecycle="paused", provider_status="inactive")
    return row


NEWEST = {"open": lambda row: row, "paused": paused, "closed": closed_by_provider, "finalized": final}


def assert_too_late(row, reason):
    """Nothing is computed for a decision that came too late."""
    assert (row["effect"], row["reason"]) == ("too_late", reason)
    assert row["contract"] is row["probe"] is row["baseline"] is row["outcome"] is None
    assert row["probabilities"] == dict.fromkeys(("market", "spot", "removed"))
    assert {(run["status"], run["reason"]) for run in row["executions"].values()} == {("skipped", reason)}


@pytest.mark.parametrize("newest", NEWEST)
@pytest.mark.parametrize(
    ("terms", "decision", "reason"),
    [({}, NOW + 1900, "past_close_time"), ({"cutoff_ms": NOW + 900}, NOW + 950, "past_cutoff")],
)
def test_a_decision_after_the_close_or_cutoff_is_too_late_whatever_the_market_status(
    tmp_path, newest, terms, decision, reason
):
    # The newest reading by the source time, 50 ms before the decision, is open, paused, closed or final.
    reading = NEWEST[newest](frame(decision - 50))
    item = deciding(case(recording=tape(frame(NOW), reading, final(frame(NOW + 2000))), **terms), decision)
    assert_too_late(study(tmp_path, [item])["decisions"][0], "outcome_known" if newest == "finalized" else reason)


@pytest.mark.parametrize(
    ("terms", "edge", "reason"),
    [({"cutoff_ms": NOW + 5000}, NOW + 1800, "past_close_time"), ({"cutoff_ms": NOW + 900}, NOW + 900, "past_cutoff")],
)
def test_lateness_starts_at_the_exact_close_or_cutoff(tmp_path, terms, edge, reason):
    rows = tape(frame(NOW), frame(NOW + 1000), final(frame(NOW + 6000)))
    late = deciding(case(recording=deepcopy(rows), **terms), edge)
    in_time = deciding(case(recording=rows, market="KXBTC-OTHER", **terms), edge - 1)
    too_late, judged = study(tmp_path, [late, in_time])["decisions"]
    assert_too_late(too_late, reason)
    assert (judged["effect"], judged["outcome"]) == ("helped", "settled")


def test_lateness_reads_the_newest_readings_by_the_source_time_and_any_outcome_shown_by_then(tmp_path):
    # An older reading with an earlier close does not make the decision late: the newest reading's close does.
    older_close = case(recording=tape(frame(NOW - 1000, close_ts_ms=NOW + 50), frame(NOW), final(frame(NOW + 2000))))
    # Two newest readings at one capture time, one of them past its close.
    tied = tape(frame(NOW), frame(NOW + 90, close_ts_ms=NOW + 50), frame(NOW + 90), final(frame(NOW + 2000)))
    # An outcome an older reading showed is still known at the decision.
    shown = tape(frame(NOW - 1000), frame(NOW), final(frame(NOW + 2000)))
    shown["observations"][0]["market"]["result"] = "yes"
    cases = [older_close, case(recording=tied, market="KXBTC-TIED"), case(recording=shown, market="KXBTC-SHOWN")]
    judged, tied, known = study(tmp_path, cases)["decisions"]
    assert judged["effect"] == "helped"
    assert_too_late(tied, "past_close_time")
    assert_too_late(known, "outcome_known")


@pytest.mark.parametrize(
    ("spot", "reason"),
    [
        (stream(), "no_available_close"),
        (stream(candle(at=DECISION + 1, start=NOW - 4 * HOUR)), "no_available_close"),
        (stream(candle(start=NOW - 3 * HOUR, at=NOW - 2 * HOUR)), "stale_close"),
    ],
)
def test_missing_or_obsolete_spot_input_is_skipped_not_failed(tmp_path, spot, reason):
    row = study(tmp_path, [case(spot=spot)])["decisions"][0]
    assert (row["effect"], row["reason"], row["probabilities"]["spot"]) == ("skipped", reason, None)
    assert row["executions"]["removed"]["status"] == "ran"


def test_a_named_bind_skip_is_one_explicit_decision(tmp_path):
    report = study(tmp_path, [case(reference="unknown"), case(market="KXBTC-OTHER")])
    skipped, evaluated = report["decisions"]
    assert (skipped["effect"], skipped["reason"], skipped["probabilities"]) == (
        "skipped",
        "unknown_reference",
        dict.fromkeys(("market", "spot", "removed")),
    )
    assert evaluated["effect"] == "helped"
    assert report["coverage"]["removed"]["no_forecast"] == {"unknown_reference": 1}


def test_two_readings_at_one_capture_time_by_the_source_time_are_one_named_skip(tmp_path):
    item = case()
    rows = item["recording"]["observations"]
    rows.insert(1, deepcopy(rows[0]))
    skipped, evaluated = study(tmp_path, [item, case(market="KXBTC-OTHER")])["decisions"]
    assert (skipped["effect"], skipped["reason"]) == ("skipped", "ambiguous_contract_observation")
    assert evaluated["effect"] == "helped"


def test_polymarket_tokens_that_differ_by_the_source_time_are_one_named_skip(tmp_path, monkeypatch):
    def recorded():
        data = polymarket(tmp_path, monkeypatch, NOW)
        later = polymarket(tmp_path, monkeypatch, NOW + 1000)["observations"][0]
        later["market"]["rules_primary"] = data["observations"][0]["market"]["rules_primary"]
        later["book"]["observed_at_ms"] = NOW + 1000
        data["observations"].append(later)
        return data

    # An earlier reading that names other tokens.
    between = recorded()
    earlier = deepcopy(between["observations"][0])
    earlier["captured_at_ms"] = earlier["market"]["observed_at_ms"] = earlier["book"]["observed_at_ms"] = NOW - 1000
    swap_tokens(earlier)
    between["observations"].insert(0, earlier)
    # The bound reading's book names another token than the reading.
    own_book = recorded()
    own_book["observations"][0]["book"]["instrument"]["no_asset_id"] = "99"
    for n, data in enumerate((between, own_book)):
        item = case(recording=data, market="123")
        item["pack"]["market"]["provider"] = "polymarket"
        skipped, evaluated = study(tmp_path / f"study{n}", [item, case()])["decisions"]
        assert (skipped["effect"], skipped["reason"]) == ("skipped", "outcome_token_mismatch")
        assert evaluated["effect"] == "helped"


def contradictory():
    return case(recording=tape(frame(NOW), frame(NOW + 1000), final(frame(NOW + 2000)), final(frame(NOW + 3000), "no")))


def early():
    return case(recording=tape(frame(NOW), frame(NOW + 1000), final(frame(NOW + 1500))))


def early_unstamped():
    item = early()
    item["recording"]["observations"][-1]["market"]["settled_ts_ms"] = None
    return item


def unresolved(result):
    def build():
        item = case()
        item["recording"]["observations"][-1]["market"]["result"] = result
        return item

    return build


def backdated():
    item = case()
    item["recording"]["observations"][-1]["market"]["settled_ts_ms"] = DECISION
    return item


def pending():
    item = case()
    item["recording"]["observations"].pop()
    return item


def settled_after_observed():
    item = case()
    item["recording"]["observations"][-1]["market"]["settled_ts_ms"] = NOW + 2001
    return item


def another_payout():
    """Two finals that agree on the result, one with a settlement value that does not pay it."""
    item = contradictory()
    item["recording"]["observations"][-1]["market"].update(result="yes", settlement_value="0.5")
    return item


@pytest.mark.parametrize(
    ("build", "outcome"),
    [
        (pending, "no_final"),
        (unresolved("void"), "void"),
        (unresolved("cancelled"), "void"),
        (unresolved("canceled"), "void"),
        (unresolved("scalar"), "unresolved"),
        (backdated, "disputed_clock"),
        (settled_after_observed, "disputed_clock"),
        (early, "disputed_clock"),
        (early_unstamped, "disputed_clock"),
        (contradictory, "contradictory_final"),
        (another_payout, "contradictory_final"),
    ],
)
def test_unknown_or_contradictory_outcomes_never_score_or_count_as_failed(tmp_path, build, outcome):
    report = study(tmp_path, [build()])
    row = report["decisions"][0]
    assert (row["outcome"], row["target_yes"], row["effect"], row["reason"]) == (outcome, None, "unknown", outcome)
    assert report["common"]["n"] == 0 and report["coverage"]["spot"]["resolved"] == 0
    settles = outcome in ("void", "unresolved")
    assert "settled" not in statuses(row, "spot") and (len(statuses(row, "spot")) == 3) == settles


@pytest.mark.parametrize(
    ("terms", "observed"),
    # The cutoff before the close, then after it: a final observed before the later of the two is disputed.
    [({"cutoff_ms": NOW + 900}, NOW + 1500), ({"cutoff_ms": NOW + 3000}, NOW + 2000)],
)
def test_a_final_before_the_later_of_the_close_and_the_cutoff_is_disputed(tmp_path, terms, observed):
    item = case(recording=tape(frame(NOW), frame(NOW + 500), final(frame(observed))), **terms)
    row = study(tmp_path, [item])["decisions"][0]
    assert (row["outcome"], row["effect"]) == ("disputed_clock", "unknown")


def test_a_final_observed_and_settled_exactly_at_the_close_and_cutoff_settles(tmp_path):
    item = case(recording=tape(frame(NOW), frame(NOW + 1000), final(frame(NOW + 1800))))
    row = study(tmp_path, [item])["decisions"][0]
    assert (row["outcome"], row["target_yes"], row["effect"]) == ("settled", "1", "helped")


def test_the_replay_settles_on_the_first_of_agreeing_finals(tmp_path):
    item = case(recording=tape(frame(NOW), frame(NOW + 1000), final(frame(NOW + 2000)), final(frame(NOW + 3000))))
    row = study(tmp_path, [item])["decisions"][0]
    assert row["outcome"] == "settled"
    assert [step["at_ms"] for step in row["executions"]["spot"]["sequence"]] == [DECISION, NOW + 1000, NOW + 2000]


@pytest.mark.parametrize(
    ("index", "key", "value"), [(0, "is_combination", True), (0, "settlement_bounds", "floor_and_cap")]
)
def test_unsupported_terms_at_the_decision_are_a_named_skip(tmp_path, index, key, value):
    item = case()
    item["recording"]["observations"][index]["market"][key] = value
    row = study(tmp_path, [item])["decisions"][0]
    assert row["effect"] == "skipped"
    assert row["reason"] == ("combination_market" if key == "is_combination" else "settlement_bounds_unsupported")


@pytest.mark.parametrize("index", [1, 2])
@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("is_combination", True),
        ("settlement_bounds", "floor_and_cap"),
        ("rules_primary", "Other terms"),
        ("close_ts_ms", NOW + 1700),
    ],
)
def test_changed_terms_after_the_decision_refuse_the_study(tmp_path, index, key, value):
    item = case()
    item["recording"]["observations"][index]["market"][key] = value
    with pytest.raises(ValueError, match="changed after the decision"):
        study(tmp_path, [item])


def malformed(change):
    def build():
        item = case()
        change(item)
        return [item]

    return build


def swap(item):
    rows = item["recording"]["observations"]
    rows[0], rows[1] = rows[1], rows[0]


MALFORMED = {
    "wrong pack market": malformed(lambda i: i["pack"]["market"].update(market_id="WRONG")),
    "prior known only later": malformed(lambda i: i["pack"]["forecast"].update(as_of_ms=AS_OF + 1)),
    "prior expired at the decision": malformed(lambda i: i["pack"]["forecast"].update(expires_at_ms=DECISION)),
    "invalid prior": malformed(lambda i: i["pack"]["forecast"].update(probability_yes="1.5")),
    "extra field": malformed(lambda i: i.update(outcome="yes")),
    "decision not an integer": malformed(lambda i: i.update(decision_ms=True)),
    "source after decision": malformed(lambda i: i.update(as_of_ms=DECISION + 1)),
    "unordered readings": malformed(swap),
    "readings by the source time out of order": malformed(
        lambda i: i["recording"]["observations"].insert(0, frame(NOW + 50))
    ),
    "two later readings at one capture time": malformed(
        lambda i: i["recording"]["observations"].append(final(frame(NOW + 2000)))
    ),
    "unreadable later reading": malformed(lambda i: i["recording"]["observations"][2].update(captured_at_ms="x")),
    "later reading without time": malformed(lambda i: i["recording"]["observations"][2].pop("captured_at_ms")),
    "too many levels later": malformed(
        lambda i: i["recording"]["observations"][1]["book"].update(yes_asks=[{"price": "0.50", "quantity": "1"}] * 21)
    ),
    "mapping venue": malformed(lambda i: i["mapping"].update(venue=[])),
    "spot from another venue": malformed(lambda i: i["spot"].update(venue="coinbase")),
    "late spot row": malformed(lambda i: i["spot"]["candles"].append(candle("1e3", at=DECISION + 5))),
    "late spot row off its interval": malformed(
        lambda i: i["spot"]["candles"].append(candle(at=NOW + HOUR, start=NOW + 1))
    ),
    "unreadable spot receipt for a skipped decision": malformed(
        lambda i: (i["mapping"].update(reference="unknown"), i["spot"]["candles"].append(candle(at="later")))
    ),
    "recording not an object": malformed(lambda i: i.update(recording=[])),
    "pack not an object": malformed(lambda i: i.update(pack="pack")),
    "duplicate contract": lambda: [case(), case()],
    "no cases": list,
    "too many cases": lambda: [case(market=f"KXBTC-{n}") for n in range(cross_market_study.MAX_CASES + 1)],
}


@pytest.mark.parametrize("name", MALFORMED)
def test_malformed_or_unbound_cases_raise_value_error_and_nothing_else(tmp_path, name):
    with pytest.raises(ValueError) as caught:
        study(tmp_path, MALFORMED[name]())
    assert not isinstance(caught.value, ExperimentRefused)


@pytest.mark.parametrize("cases", [None, {}, "cases", (1,)])
def test_cases_must_be_a_list(tmp_path, cases):
    with pytest.raises(ValueError):
        study(tmp_path, cases)


def test_home_must_be_a_path(tmp_path):
    with pytest.raises(ValueError):
        study(None, [case()])


def test_common_scores_use_one_resolved_cohort_and_coverage_stays_apart(tmp_path):
    settled = case()
    unforecast = case("no", spot=stream(), market="KXBTC-SPOTLESS")
    open_ended = pending()
    open_ended = case(recording=open_ended["recording"], market="KXBTC-OPEN")
    report = study(tmp_path, [settled, unforecast, open_ended])
    assert report["effects"] == {"helped": 1, "skipped": 1, "unknown": 1}
    spot, removed = report["coverage"]["spot"], report["coverage"]["removed"]
    assert (spot["forecasts"], spot["resolved"], spot["no_forecast"]) == (2, 1, {"no_available_close": 1})
    assert (removed["forecasts"], removed["resolved"], removed["no_forecast"]) == (3, 2, {})
    assert spot["not_run"] == {"no_available_close": 1} and spot["ran"] == 2
    common = report["common"]
    assert common["n"] == 1
    assert {mode: common["scores"][mode]["brier"] for mode in common["scores"]} == {
        "market": "0.3025",
        "spot": "0.2025",
        "removed": "0.25",
    }


def test_spot_holdout_lock_blocks_the_decision_before_its_forecast_is_computed(tmp_path, monkeypatch):
    item, other = case(), case(market="KXBTC-OTHER")
    other["pack"]["id"] = "another-pack"
    record_holdout_lock(
        tmp_path,
        HoldoutLockKey(item["pack"]["id"], "kraken", "BTCUSD", "1h"),
        holdout_from_ms=NOW - 10,
        holdout_to_ms=NOW + 1000,
        locked_at="2026-12-13T00:00:00Z",
        job_id="x",
        run_id=None,
    )
    expected = study(tmp_path / "unlocked", [other])["decisions"][0]
    called = []
    for name in ("forecast",):
        real = getattr(cross_market_study.btc_events, name)
        monkeypatch.setattr(
            cross_market_study.btc_events,
            name,
            lambda *a, _real=real, **k: called.append(a[0]["market_id"]) or _real(*a, **k),
        )
    blocked, evaluated = study(tmp_path, [item, other])["decisions"]
    assert called == ["KXBTC-OTHER"]
    assert (blocked["effect"], blocked["reason"]) == ("blocked", "holdout_overlap")
    assert blocked["probe"] is blocked["contract"] is blocked["outcome"] is blocked["baseline"] is None
    assert {(run["status"], run["reason"]) for run in blocked["executions"].values()} == {
        ("blocked", "holdout_overlap")
    }
    assert evaluated == expected


def test_unreadable_holdout_locks_refuse_the_whole_study(tmp_path):
    path = holdout_locks_path(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text("{")
    with pytest.raises(ExperimentRefused) as caught:
        study(tmp_path, [case()])
    assert caught.value.code == "holdout_locks_unreadable" and str(tmp_path) not in caught.value.message


def test_withheld_forecast_is_blocked_and_the_sealed_split_is_neither_read_out_nor_revealed(tmp_path, fixture):
    _, clock, client, _ = fixture
    locked_registry(tmp_path, client, clock)
    before = (tmp_path / "ops.sqlite").read_bytes()
    withheld, visible = study(tmp_path, [case(market="TEST"), case(market="TRAIN")])["decisions"]
    assert (withheld["effect"], withheld["reason"], withheld["outcome"]) == ("blocked", "forecast_withheld", None)
    assert withheld["probabilities"] == dict.fromkeys(("market", "spot", "removed"))
    assert visible["effect"] == "helped"
    assert (tmp_path / "ops.sqlite").read_bytes() == before
    assert frozen_scores(tmp_path)["state"] == "locked"


def spy(monkeypatch):
    """Record which contract each probe, midpoint and outcome the study computes is for."""
    seen = []

    def wrap(target, name, contract):
        real = getattr(target, name)
        monkeypatch.setattr(target, name, lambda *a, **k: seen.append((name, contract(*a))) or real(*a, **k))

    wrap(cross_market_study.btc_events, "forecast", lambda binding, *_: binding["market_id"])
    wrap(cross_market_study, "sample_baseline", lambda forecast, *_: forecast["market_id"])
    wrap(cross_market_study, "_outcome", lambda readings, *_: readings[0][1].market.id.market_ticker)
    return seen


def test_blocks_come_first_and_a_blocked_contract_is_never_forecast_priced_or_resolved(tmp_path, fixture, monkeypatch):
    _, clock, client, _ = fixture
    locked_registry(tmp_path, client, clock)
    withheld, visible = case(market="TEST"), case(market="TRAIN")
    visible["pack"]["id"] = "another-pack"
    record_holdout_lock(
        tmp_path,
        HoldoutLockKey(withheld["pack"]["id"], "kraken", "BTCUSD", "1h"),
        holdout_from_ms=NOW - 10,
        holdout_to_ms=NOW + 1000,
        locked_at="2026-12-13T00:00:00Z",
        job_id="x",
        run_id=None,
    )
    # Withheld and locked; locked and unbound; locked and too late.
    cases = [withheld, case(reference="unknown", market="KXBTC-UNBOUND"), case(cutoff_ms=DECISION, market="KXBTC-LATE")]
    seen = spy(monkeypatch)
    rows = study(tmp_path, [*cases, visible])["decisions"]
    assert [(row["effect"], row["reason"]) for row in rows] == [
        ("blocked", "forecast_withheld"),
        ("blocked", "holdout_overlap"),
        ("blocked", "holdout_overlap"),
        ("helped", None),
    ]
    assert {name for name, _ in seen} == {"forecast", "sample_baseline", "_outcome"}
    assert {contract for _, contract in seen} == {"TRAIN"}


def test_one_study_reads_the_registry_and_the_holdout_locks_once(tmp_path, monkeypatch):
    calls = []
    for target, name in ((cross_market_study, "read_holdout_locks"), (cross_market_study.ForecastRegistry, "rows")):
        real = getattr(target, name)
        monkeypatch.setattr(target, name, lambda *a, _real=real, _name=name, **k: calls.append(_name) or _real(*a, **k))
    study(tmp_path, [case(), case(market="KXBTC-OTHER"), case(market="KXBTC-THIRD")])
    assert sorted(calls) == ["read_holdout_locks", "rows"]


def test_unreadable_forecast_registry_refuses_the_whole_study(tmp_path, fixture):
    _, clock, client, _ = fixture
    locked_registry(tmp_path, client, clock)
    damage(tmp_path, DAMAGED_HOLDOUT["digest"])
    with pytest.raises(ExperimentRefused) as caught:
        study(tmp_path, [case(market="TRAIN")])
    assert caught.value.code == "forecasts_unavailable"


def test_study_digest_does_not_depend_on_the_python_version(tmp_path, monkeypatch):
    expected = study(tmp_path, [case()])
    engine = manifest.engine_identity()
    monkeypatch.setattr(manifest, "engine_identity", lambda: {**engine, "python": "3.10"})
    assert study(tmp_path, [case()]) == expected


def test_fee_schedule_that_expires_before_the_decision_blocks_execution(tmp_path):
    item = case()
    fees = {"fee_type": "quadratic", "multiplier": "1", "model_version": WAIVER_MODEL, "valid_until_ms": NOW + 50}
    item["recording"]["observations"][0]["fees"] = fees
    row = study(tmp_path, [item])["decisions"][0]
    assert row["effect"] == "helped" and row["baseline"]["midpoint"] == "0.45"
    assert {(run["status"], run["reason"]) for run in row["executions"].values()} == {
        ("blocked", "expired_fee_schedule")
    }


def test_polymarket_case_runs_and_a_token_change_after_the_source_time_refuses(tmp_path, monkeypatch):
    data = polymarket(tmp_path, monkeypatch, NOW)
    later = polymarket(tmp_path, monkeypatch, NOW + 1000)["observations"][0]
    later["market"]["rules_primary"] = data["observations"][0]["market"]["rules_primary"]
    later["book"]["observed_at_ms"] = NOW + 1000
    data["observations"].append(later)
    item = case(recording=data, market="123")
    item["pack"]["market"]["provider"] = "polymarket"
    row = study(tmp_path / "study", [item])["decisions"][0]
    assert row["probabilities"] == {"market": "0.585", "spot": "0.55", "removed": "0.50"}
    assert {run["status"] for run in row["executions"].values()} == {"ran"}
    assert row["executions"]["spot"]["costs"]["fee_model"] == "polymarket-usdc-taker-v1"
    # A reading after the source time and at the decision is neither bound nor replayed. Its tokens are still checked.
    extra = polymarket(tmp_path, monkeypatch, DECISION)["observations"][0]
    extra["market"]["rules_primary"] = later["market"]["rules_primary"]
    data["observations"].insert(1, extra)
    again = study(tmp_path / "study", [item])["decisions"][0]
    assert {**again, "input_sha256": None} == {**row, "input_sha256": None}
    swap_tokens(extra)
    with pytest.raises(ValueError):
        study(tmp_path / "study", [item])
    # Later readings that disagree refuse the study even when the decision itself is skipped.
    with pytest.raises(ValueError):
        study(tmp_path / "study", [{**item, "mapping": {**item["mapping"], "reference": "unknown"}}])
    # With no reading after the decision, the one at it must still name the bound reading's tokens.
    data["observations"].pop()
    with pytest.raises(ValueError):
        study(tmp_path / "study", [item])


def test_mixed_kalshi_fee_models_block_execution_rather_than_refuse_the_study(tmp_path):
    item = case()
    fees = {"fee_type": "quadratic", "multiplier": "1", "model_version": WAIVER_MODEL}
    item["recording"]["observations"][1]["fees"] = fees
    row = study(tmp_path, [item])["decisions"][0]
    assert {(run["status"], run["reason"]) for run in row["executions"].values()} == {("blocked", "mixed_fee_models")}


def test_a_blend_equal_to_the_prior_is_unchanged(tmp_path):
    row = study(tmp_path, [case(prior="0.60")])["decisions"][0]
    assert (row["probabilities"]["spot"], row["effect"], row["reason"]) == ("0.6", "unchanged", None)


def prices(row, bid, ask):
    """A Kalshi book with one level each side, its NO ladder derived from YES."""
    one = "1"
    row["book"].update(
        yes_bids=[{"price": bid, "quantity": "10"}],
        yes_asks=[{"price": ask, "quantity": "10"}],
        no_bids=[{"price": str(Decimal(one) - Decimal(ask)), "quantity": "10"}],
        no_asks=[{"price": str(Decimal(one) - Decimal(bid)), "quantity": "10"}],
    )
    return row


def test_nothing_after_the_source_time_changes_what_was_decided(tmp_path):
    base = study(tmp_path, [case()])["decisions"][0]
    item = case()
    rows = item["recording"]["observations"]
    # A reading at the decision itself, after the source time, and a cheaper later book.
    rows.insert(1, prices(frame(DECISION), "0.05", "0.10"))
    prices(rows[2], "0.20", "0.30")
    # A correction of the used bar and a new bar, both received after the decision.
    item["spot"]["candles"] += [candle("50", at=DECISION + 1), candle("50", at=NOW + HOUR + 1, start=NOW)]
    row = study(tmp_path, [item])["decisions"][0]
    for key in ("contract", "probe", "baseline", "probabilities", "effect", "outcome"):
        assert row[key] == base[key]
    for mode in ("market", "spot", "removed"):
        assert row["executions"][mode]["sequence"][0] == base["executions"][mode]["sequence"][0]
    # Only the fill moved, to the later book's price.
    assert row["executions"]["spot"]["sequence"][1]["fills"][0]["price"] == "0.3"


def shown_result(row):
    row["market"]["result"] = "yes"
    return row


@pytest.mark.parametrize(
    ("shown", "outcome"),
    [
        (lambda row: final(row, settled=DECISION), "disputed_clock"),
        (lambda row: final(row, "no", settled=DECISION), "disputed_clock"),
        (shown_result, "settled"),
    ],
    ids=["final", "contradictory final", "result on an open reading"],
)
def test_an_outcome_shown_by_the_decision_makes_it_too_late_and_changes_only_the_label(tmp_path, shown, outcome):
    base = study(tmp_path, [case()])["decisions"][0]
    item = case()
    # A reading after the source time and at the decision.
    item["recording"]["observations"].insert(1, shown(frame(DECISION)))
    report = study(tmp_path, [item])
    row = report["decisions"][0]
    assert (row["effect"], row["reason"], row["outcome"]) == ("too_late", "outcome_known", outcome)
    for key in ("group", "contract", "probe", "baseline", "probabilities", "executions"):
        assert row[key] == base[key]
    assert report["common"]["n"] == 0 and report["effects"] == {"too_late": 1}


def test_a_final_with_another_fee_model_blocks_execution_too(tmp_path):
    item = case()
    fees = {"fee_type": "quadratic", "multiplier": "1", "model_version": WAIVER_MODEL}
    item["recording"]["observations"][2]["fees"] = fees
    row = study(tmp_path, [item])["decisions"][0]
    assert row["outcome"] == "settled"
    assert {(run["status"], run["reason"]) for run in row["executions"].values()} == {("blocked", "mixed_fee_models")}


def test_each_contract_is_studied_once(tmp_path):
    with pytest.raises(ValueError, match="once"):
        study(tmp_path, [case(spot=stream()), case(spot=stream())])


def test_a_holdout_over_the_spot_bar_alone_still_blocks(tmp_path):
    item = case()
    bar = item["spot"]["candles"][0]["ts_ms"]
    key = HoldoutLockKey(item["pack"]["id"], "kraken", "BTCUSD", "1h")
    record_holdout_lock(
        tmp_path,
        key,
        holdout_from_ms=bar,
        holdout_to_ms=bar + 1,
        locked_at="2026-12-13T00:00:00Z",
        job_id="x",
        run_id=None,
    )
    assert study(tmp_path, [item])["decisions"][0]["reason"] == "holdout_overlap"


@pytest.mark.parametrize(
    ("bar", "holdout", "blocked"),
    [
        (NOW - 2 * HOUR, (NOW - 2 * HOUR, NOW - 2 * HOUR), True),
        (NOW - 2 * HOUR, (NOW - 2 * HOUR - 10, NOW - 2 * HOUR - 1), False),
        (NOW + HOUR, (DECISION, DECISION), True),
        (NOW + HOUR, (DECISION + 1, NOW + 2 * HOUR), False),
    ],
)
def test_the_holdout_window_runs_from_the_earliest_spot_bar_to_the_decision(tmp_path, bar, holdout, blocked):
    # A bar received only after the decision widens the window back to its start, never past the decision.
    item = case()
    item["spot"]["candles"].append(candle(at=NOW + 3 * HOUR, start=bar))
    key = HoldoutLockKey(item["pack"]["id"], "kraken", "BTCUSD", "1h")
    record_holdout_lock(
        tmp_path,
        key,
        holdout_from_ms=holdout[0],
        holdout_to_ms=holdout[1],
        locked_at="2026-12-13T00:00:00Z",
        job_id="x",
        run_id=None,
    )
    row = study(tmp_path, [item])["decisions"][0]
    assert (row["effect"], row["reason"]) == (("blocked", "holdout_overlap") if blocked else ("helped", None))
