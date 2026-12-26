"""Compare a spot-informed BTC forecast, the market midpoint and the same forecast without spot input (ADR 1302).

Only `joint_paper` and `study_transfer` call it, never a run or command, and nothing it returns is a claim about
market performance. The home is read for three things only, each once per study: the forecast registry's
masked list, which refuses the study when the registry cannot be read, then the sealed holdout, which alone
decides which contracts and event families the frozen split withholds (ADR 0820), and the spot holdout
locks. Nothing is written to it. Each alternative runs main's exact prediction replay
(`experiment_verifier.record`) in its own temporary ledger. Every Decimal step runs in the scorer's fixed
context, so the caller's context cannot change a result.

Malformed input raises ValueError. A refusal raises `ExperimentRefused`, a kind of ValueError.
"""

from __future__ import annotations

import itertools
import json
import sqlite3
from collections import Counter
from decimal import Decimal, localcontext
from pathlib import Path

from krellbot.application import btc_events, watch_recording
from krellbot.application.capture import _terms
from krellbot.application.experiment_verifier import ExperimentRefused, record
from krellbot.application.forecast_scores import _CONTEXT, sample_baseline, score
from krellbot.application.forecasts import ForecastRegistry, _shows_outcome
from krellbot.application.research import holdout_lock_key
from krellbot.data.candles import TF_MS
from krellbot.domain.event_contract import FINALIZED, OPEN, SettlementPayout, settlement_payout
from krellbot.pack.event_contract import check_event
from krellbot.predictions.edge import MAX_AGE_MS
from krellbot.predictions.recording_stream import MAX_FRAMES
from krellbot.predictions.replay import (
    UNIT_MISMATCH,
    _check_identity,
    _check_tokens,
    _fee_identity,
    _frame,
    _integer,
    own_unit,
    read_before_open,
)
from krellbot.research import experiment_manifest as manifest
from krellbot.research.holdout import HoldoutOverlap, assert_disjoint
from krellbot.research.holdout_locks import HoldoutLockRefusal, read_holdout_locks, refusal_message

STUDY = "krellbot.btc-study.v1"
MAX_CASES = 128
ALTERNATIVES = ("market", "spot", "removed")
_CASE = frozenset({"recording", "mapping", "spot", "pack", "decision_ms", "as_of_ms"})
# An event pack holds a probability to six places, so a replay runs on the forecast rounded to six.
_PLACES = Decimal("0.000001")
# The forecast registry's void results (`forecasts.py`).
_VOID = frozenset({"void", "cancelled", "canceled"})
# The effects that compare the spot blend with the prior on a settled outcome, in time.
_JUDGED = frozenset({"helped", "failed", "unchanged"})
_IDLE = {
    "probability_yes": None,
    "pack_sha256": None,
    "input_sha256": None,
    "costs": None,
    "sequence": [],
    "sequence_sha256": None,
    "ledger_sha256": None,
}
REGISTRY_UNAVAILABLE = "forecasts_unavailable"
_REGISTRY_MESSAGE = "The local forecast records could not be read, so no study can show which forecasts are withheld."


def study(home, cases):
    """One decision per contract, each with three isolated alternatives on identical evidence.

    Raises ValueError for malformed input, never a partial report. `ExperimentRefused` refuses the
    whole study when the registry, a sealed holdout's family links or the holdout locks cannot be read.
    """
    if not isinstance(cases, list) or not 1 <= len(cases) <= MAX_CASES:
        raise ValueError(f"Supply 1 to {MAX_CASES} BTC study cases.")
    with localcontext(_CONTEXT):
        try:
            home = Path(home)
            withheld, locks = _withheld(home), _locks(home)
            seen = set()
            rows = [_case(home, item, withheld, locks, seen) for item in cases]
            result = {
                "format": STUDY,
                "engine": {k: v for k, v in manifest.engine_identity().items() if k != "python"},
                "decisions": rows,
                "effects": dict(sorted(Counter(row["effect"] for row in rows).items())),
                "coverage": {mode: _coverage(rows, mode) for mode in ALTERNATIVES},
                "common": _common(rows),
            }
            # Plain JSON with no reference into the caller's input.
            result = json.loads(manifest.canonical(result))
        except (TypeError, LookupError, AttributeError, ArithmeticError, RecursionError) as exc:
            raise ValueError("Malformed BTC study inputs.") from exc
    return {**result, "study_sha256": manifest.digest(result)}


def _withheld(home):
    """What the sealed holdout withholds, read once as watch export reads it (ADR 0910), or None when nothing is.

    The masked list is read first only so that a forecast registry that cannot be read refuses the study whatever
    the split's state: the holdout read skips the records when nothing is sealed or the split is revealed. What is
    withheld comes from the holdout read alone, one state of the split, even when it is sealed, revealed or added to
    between the two reads.
    """
    try:
        ForecastRegistry(home).rows()
        return watch_recording._holdout(home)
    except (
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        RecursionError,
        sqlite3.Error,
        OSError,
        watch_recording.Refused,
    ):
        raise ExperimentRefused(REGISTRY_UNAVAILABLE, _REGISTRY_MESSAGE) from None


def _withholds(withheld, key, events):
    """The sealed holdout withholds this contract, or one of ``events`` its readings name joins a withheld family."""
    if withheld is None:
        return False
    held, groups, root = withheld
    return key in held or any(root(f"{key[0]}:{event}") in groups for event in events)


def _locks(home):
    """Every holdout lock, read once so that one report uses one state of the store."""
    try:
        return read_holdout_locks(home)
    except HoldoutLockRefusal as exc:
        raise ExperimentRefused(exc.code, refusal_message(exc.code, None)) from None


def _readings(recording, limit):
    """Every reading, fully checked, in capture order: those `bind` reads, then the later ones.

    A reading captured at or before ``limit`` is checked as `bind` checks it, so a defect `bind` names
    (two readings at one capture time, Polymarket tokens that differ) stays that decision's skip. Each
    later reading comes strictly after the one before it, and the later Polymarket readings name one
    token identity, in their books too.
    """
    identity = btc_events._recording(recording)
    rows = recording["observations"]
    if not isinstance(rows, list) or len(rows) > MAX_FRAMES:
        raise ValueError(f"Supply at most {MAX_FRAMES} readings.")
    early, late, stamps = [], [], []
    for raw in rows:
        at = _integer(raw["captured_at_ms"])
        if at <= limit:
            early.append((raw, at, btc_events._reading(raw, identity)[0]))
        else:
            late.append((raw, _frame(raw, identity)))
        stamps.append(at)
    if any(b < a or b == a > limit for a, b in itertools.pairwise(stamps)):
        raise ValueError("Order readings by strictly increasing capture time.")
    if identity.provider == "polymarket" and late:
        _check_tokens([raw for raw, _ in late], identity.market_ticker)
    return identity, early, late


def _candles(stream, mapping):
    """Every spot row, fully checked: the lateness label and the holdout window read their times."""
    if (
        not isinstance(stream, dict)
        or set(stream) != btc_events._STREAM
        or any(stream[k] != mapping[k] for k in ("venue", "pair", "timeframe"))
        or not isinstance(stream["candles"], list)
        or len(stream["candles"]) > btc_events.CANDLES
    ):
        raise ValueError("Supply matching spot publication history.")
    interval = TF_MS[mapping["timeframe"]]
    for row in stream["candles"]:
        if not isinstance(row, dict):
            raise ValueError("Invalid spot publication.")  # noqa: TRY004 - malformed input is a ValueError
        btc_events._spot(row, interval)
        _integer(row["received_ms"])
    return stream["candles"]


def _holdout_overlap(locks, pack, mapping, candles, decision):
    """The spot window the study reads overlaps the holdout this pack's id has locked on the proxy.

    The window runs from the earliest bar start among every spot row (or the decision, if earlier) to
    the decision. One shared millisecond is overlap, as `check_holdout_lock` judges it.
    """
    key = holdout_lock_key(pack, venue=mapping["venue"], pair=mapping["pair"], timeframe=mapping["timeframe"])
    lock = locks.get(key)
    if lock is None:
        return False
    start = min([decision, *(row["ts_ms"] for row in candles)])
    try:
        assert_disjoint(start, decision, lock.holdout_from_ms, lock.holdout_to_ms)
    except HoldoutOverlap:
        return True
    return False


def _late(early, cutoff, decision):
    """Why the decision came too late, read from its own clock and the readings `bind` reads, or None.

    Never from a later reading. A reading by the source time that shows an outcome, a close that the
    newest of those readings has reached, or the cutoff each make it too late, whatever `bind` would say.
    """
    if any(_shows_outcome(market) for _, _, market in early):
        return "outcome_known"
    if early and any(decision >= market.close_ts_ms for _, at, market in early if at == early[-1][1]):
        return "past_close_time"
    if decision >= cutoff:
        return "past_cutoff"
    return None


def _row(key, item, decision, as_of):
    return {
        "provider": key[0],
        "market_id": key[1],
        "decision_ms": decision,
        "as_of_ms": as_of,
        "input_sha256": manifest.digest(item),
        "group": None,
        "contract": None,
        "probe": None,
        "baseline": None,
        "probabilities": dict.fromkeys(ALTERNATIVES),
        "executions": {},
        "outcome": None,
        "target_yes": None,
        "effect": None,
        "reason": None,
    }


def _closed(row, effect, reason):
    """A decision that is not evaluated. Nothing about its outcome is read."""
    status = "blocked" if effect == "blocked" else "skipped"
    executions = {mode: {"status": status, "reason": reason, **_IDLE} for mode in ALTERNATIVES}
    return {**row, "executions": executions, "effect": effect, "reason": reason}


def _case(home, item, withheld, locks, seen):
    if not isinstance(item, dict) or set(item) != _CASE:
        raise ValueError("Specify one complete BTC study case.")
    decision, as_of = _integer(item["decision_ms"]), _integer(item["as_of_ms"])
    recording, mapping, pack = item["recording"], item["mapping"], item["pack"]
    # The latest capture time `bind` may read.
    identity, early, late = _readings(recording, min(as_of, decision - 1))
    key = identity.provider, identity.market_ticker
    if key in seen:
        raise ValueError("Study each contract once.")
    seen.add(key)
    try:
        anchor, skip = btc_events.bind(recording, mapping, decision_ms=decision, as_of_ms=as_of), None
    except btc_events.Skip as exc:
        anchor, skip = None, exc.reason
    candles = _candles(item["spot"], mapping)
    if (
        check_event(pack)
        or pack["market"] != {"provider": key[0], "market_id": key[1]}
        or pack["forecast"]["as_of_ms"] > as_of
        or pack["forecast"]["expires_at_ms"] <= decision
    ):
        raise ValueError("Choose a matching prior forecast known by the source time and current at the decision.")
    # Every input is well formed. Blocks and skips from here on.
    prior = pack["forecast"]["probability_yes"]
    row = _row(key, item, decision, as_of)
    # Every reading counts, whenever it was captured, so a contract that left a withheld event or joined one stays
    # withheld, as in watch export.
    events = {market.event_ticker for _, _, market in early} | {frame.market.event_ticker for _, frame in late}
    if _withholds(withheld, key, events):
        return _closed(row, "blocked", "forecast_withheld")
    if _holdout_overlap(locks, pack, mapping, candles, decision):
        return _closed(row, "blocked", "holdout_overlap")
    # Every reading, the final included, names one market, as the replay checks it (ADR 0828): a late or skipped
    # decision too, but never a blocked one, so a contract that left a withheld event or joined one stays blocked.
    _check_identity([market for _, _, market in early] + [frame.market for _, frame in late])
    late_reason = _late(early, mapping["cutoff_ms"], decision)
    if late_reason:
        return _closed(row, "too_late", late_reason)
    if anchor is None:
        return _closed(row, "skipped", skip)
    first, contract = next((raw, market) for raw, at, market in early if at == anchor["captured_at_ms"])
    if identity.provider == "polymarket" and late:
        # The later readings name the bound reading's tokens.
        _check_tokens([first, *(raw for raw, _ in late)], key[1])
    after = [(raw, frame) for raw, frame in late if frame.at_ms > decision]
    for raw, _ in after:
        _, close, rules = _terms({"provider": key[0], "market_id": key[1], "observations": [raw]}, key)
        if (close, rules) != (anchor["close_ms"], anchor["rules_digest"]):
            raise ValueError("The recorded contract changed after the decision.")
    if not own_unit(contract):
        # Refused as the replay refuses it (ADR 1163), even when nothing below replays it (ADR 1158).
        raise ValueError(UNIT_MISMATCH)
    probe = btc_events.forecast(anchor, item["spot"], decision_ms=decision, as_of_ms=as_of)
    earliest = max(anchor["close_ms"], anchor["cutoff_ms"])
    # The label reads every final after the source time. Only finals after the decision reach a replay.
    outcome, target, _ = _outcome(late, earliest)
    _, _, final = _outcome(after, earliest)
    # A reading after the source time and by the decision changes only the label.
    known = any(_shows_outcome(frame.market) for _, frame in late if frame.at_ms <= decision)
    forecast = {
        "provider": key[0],
        "market_id": key[1],
        "horizon": "resolution",
        "as_of_ms": as_of,
        "declared_ms": decision,
        "close_ms": anchor["close_ms"],
        "event_ticker": anchor["event_ticker"],
    }
    # The scorer's own rule for one reading: only public provider data can stand for the market.
    saved = sample_baseline(forecast, {**recording, "observations": [first]})
    spot = None
    if probe["probability_yes"] is not None:
        spot = manifest.amount((Decimal(prior) + Decimal(probe["probability_yes"])) / 2)
    probabilities = {"market": saved and saved["midpoint"], "spot": spot, "removed": prior}
    skips = {"market": "no_midpoint", "spot": probe.get("skip_reason"), "removed": None}
    deadline = min(anchor["close_ms"], anchor["cutoff_ms"], pack["forecast"]["expires_at_ms"])
    # The replay clock starts at the declared decision. Both native observation times stay as recorded.
    timed = {**first, "captured_at_ms": decision}
    later = after[0] if after else None
    block = _blocked(identity, timed, later, final, decision, deadline)
    # Only an authoritative final can settle. A fill can only come from the first later book.
    replayed = [timed]
    if later is not None:
        replayed.append(later[0])
        if final is not None and final[0] is not later[0]:
            replayed.append(final[0])
    executions = {}
    for mode in ALTERNATIVES:
        if probabilities[mode] is None:
            executions[mode] = {"status": "skipped", "reason": skips[mode], **_IDLE}
        elif block:
            executions[mode] = {"status": "blocked", "reason": block, **_IDLE}
        else:
            executions[mode] = _replay(home, pack, recording, replayed, probabilities[mode], deadline)
    if known:
        effect, reason = "too_late", "outcome_known"
    else:
        effect, reason = _effect(probe, spot, prior, target, outcome, candles, mapping, decision, as_of)
    return {
        **row,
        "group": f"btc-cutoff:{anchor['cutoff_ms']}",
        "contract": anchor,
        "probe": probe,
        "baseline": saved,
        "probabilities": probabilities,
        "executions": executions,
        "outcome": outcome,
        "target_yes": target,
        "effect": effect,
        "reason": reason,
    }


def _asks(book):
    return book is not None and bool(book["yes_asks"] or book["no_asks"])


def _blocked(identity, timed, later, final, decision, deadline):
    """Why no alternative may trade on this evidence, or None. A fill needs fresh depth strictly after the decision.

    The deadline is after the decision here: a decision at or after the close or cutoff is too late,
    and a prior that has expired by then refuses the case.
    """
    try:
        first = _frame(timed, identity)
    except ValueError:
        # Only the fee schedule can expire between the reading and the decision.
        return "expired_fee_schedule"
    if not _asks(first.book):
        return "missing_decision_depth"
    if decision - first.book["observed_at_ms"] > MAX_AGE_MS:
        return "stale_decision_depth"
    if later is None:
        return "missing_later_depth"
    frame = later[1]
    if frame.market.lifecycle != OPEN or _shows_outcome(frame.market) or not _asks(frame.book):
        return "missing_later_depth"
    if frame.at_ms - decision > MAX_AGE_MS:
        return "gapped_depth"
    if frame.book["observed_at_ms"] <= decision:
        return "repeated_depth"
    if frame.at_ms >= deadline:
        return "missed_deadline"
    try:
        _fee_identity(identity.provider, [first, frame, *(final[1:] if final else ())])
    except ValueError:
        # The replay reads one Kalshi fee model across the frames it is given.
        return "mixed_fee_models"
    if read_before_open(frame.market, frame.book):
        # The replay would refuse this fill (ADR 1163). Its book comes after the decision, so only the market record
        # can be this early. Every reason above keeps its place.
        return "before_open_time"
    return None


def _outcome(readings, earliest):
    """The result every finalized reading among ``readings`` shows, and the first final, or why there is none.

    ``earliest`` is the later of the close and the cutoff.
    """
    finals = [pair for pair in readings if pair[1].market.lifecycle == FINALIZED]
    if not finals:
        return "no_final", None, None
    for _, frame in finals:
        market = frame.market
        settled = market.settled_ts_ms
        if market.observed_at_ms < earliest or (
            settled is not None and not earliest <= settled <= market.observed_at_ms
        ):
            # One final before the cutoff or settled before it disputes them all. A later clean one cannot restore it.
            return "disputed_clock", None, None
    results = {
        (f.market.result, settlement_payout(f.market.payoff, f.market.settlement_observation())) for _, f in finals
    }
    if len(results) > 1:
        return "contradictory_final", None, None
    ((result, payout),) = results
    if result in ("yes", "no") and isinstance(payout, SettlementPayout):
        return "settled", "1" if result == "yes" else "0", finals[0]
    return "void" if result in _VOID else "unresolved", None, finals[0]


def _replay(home, pack, recording, rows, probability, deadline):
    used = manifest.amount(Decimal(probability).quantize(_PLACES))
    forecast = {**pack["forecast"], "probability_yes": used, "expires_at_ms": deadline}
    run = record(home, {**pack, "forecast": forecast}, {**recording, "observations": rows})
    kept = ("pack_sha256", "costs", "sequence", "sequence_sha256", "ledger_sha256")
    return {
        "status": "ran",
        "reason": None,
        **_IDLE,
        "probability_yes": used,
        "input_sha256": run["input"]["sha256"],
        **{k: run[k] for k in kept},
    }


def _published_late(candles, mapping, decision, as_of):
    """A bar fresh enough for the decision had closed by the source time but arrived after it."""
    interval, limit = TF_MS[mapping["timeframe"]], min(as_of, decision - 1)
    return any(decision - interval <= row["ts_ms"] + interval <= limit < row["received_ms"] for row in candles)


def _effect(probe, spot, prior, target, outcome, candles, mapping, decision, as_of):
    if spot is None:
        skip = probe["skip_reason"]
        if skip in ("no_available_close", "stale_close") and _published_late(candles, mapping, decision, as_of):
            # Read after the fact from receipt times only. The late price never enters the forecast.
            return "too_late", "late_publication"
        return "skipped", skip
    if target is None:
        return "unknown", outcome
    y = Decimal(target)
    gain = (Decimal(prior) - y) ** 2 - (Decimal(spot) - y) ** 2
    return "helped" if gain > 0 else "failed" if gain < 0 else "unchanged", None


def _coverage(rows, mode):
    """Counts for one alternative over every decision. Never a score: cohorts differ between alternatives."""
    has = [row for row in rows if row["probabilities"][mode] is not None]
    missing = Counter(row["executions"][mode]["reason"] for row in rows if row["probabilities"][mode] is None)
    runs = [row["executions"][mode] for row in rows]
    return {
        "decisions": len(rows),
        "forecasts": len(has),
        "resolved": sum(row["target_yes"] is not None for row in has),
        "no_forecast": dict(sorted(missing.items())),
        "ran": sum(run["status"] == "ran" for run in runs),
        "not_run": dict(sorted(Counter(run["reason"] for run in runs if run["status"] != "ran").items())),
    }


def _common(rows):
    """Scores on the decisions judged on a settled outcome, in time, where all three alternatives forecast."""
    cohort = [row for row in rows if row["effect"] in _JUDGED and None not in row["probabilities"].values()]
    scores = {}
    for mode in ALTERNATIVES:
        sealed = [
            {
                "provider": row["provider"],
                "market_id": row["market_id"],
                "horizon": "resolution",
                "outcome": "settled",
                "target_yes": row["target_yes"],
                "group": row["group"],
                "probability_yes": row["probabilities"][mode],
                "baseline": row["baseline"],
            }
            for row in cohort
        ]
        scores[mode] = score(sealed)
    return {"n": len(cohort), "scores": scores}
