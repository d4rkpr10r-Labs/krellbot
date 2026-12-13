"""Frozen, isolated BTC event comparisons. Outcomes never enter the prediction function."""

from __future__ import annotations

import itertools
from decimal import Decimal, localcontext

from krellbot.application import btc_events
from krellbot.application.experiment_verifier import record
from krellbot.application.forecast_scores import frame_baseline, score
from krellbot.application.forecast_split import _groups, _read
from krellbot.application.forecasts import ForecastRegistry
from krellbot.data.candles import TF_MS
from krellbot.domain.event_contract import (
    PRODUCTION,
    SETTLEMENT_BOUNDS_DEFAULT,
    EventContractId,
    SettlementPayout,
    settlement_payout,
)
from krellbot.domain.replay_arithmetic import replay_context
from krellbot.execution.family_risk import archived_limits, policy
from krellbot.pack.event_contract import check_event
from krellbot.predictions.replay import _check_tokens, _frame
from krellbot.research import experiment_manifest as manifest
from krellbot.research.holdout_locks import HoldoutLockKey, check_holdout_lock
from krellbot.storage.read_only import read_sqlite_snapshot

FORMAT = "krellbot.btc-study.v1"
_MODES = ("market", "spot", "removed")


def _withheld(home):
    """Block original sealed identities, later masked rows and related events before simulation."""
    registry = ForecastRegistry(home)
    masked = [row for row in registry.rows() if row["outcome"] == "withheld"]

    def sealed(db):
        saved = _read(db)
        if saved is None or saved[2]:
            return [], []
        data = saved[0]
        revision, current = policy(db)
        limits = archived_limits(db, data["family_revision"])
        if revision != data["family_revision"]:
            limits.extend(current)
        return data["test"] + data["purged"], [limit["events"] for limit in limits]

    frozen, links = read_sqlite_snapshot(registry.path, sealed, missing=([], []))
    rows = masked + frozen
    markets = {(r["provider"], r["market_id"]) for r in rows}
    resolve = _groups(links)
    events = {resolve(r["provider"] + ":" + r["event_ticker"]) for r in rows if r.get("event_ticker")}

    def blocked(anchor):
        return (anchor["provider"], anchor["market_id"]) in markets or resolve(
            anchor["provider"] + ":" + anchor["event_ticker"]
        ) in events

    return blocked


def _window(tape, anchor):
    """Use the bound pre-decision book, first later observation and any eventual final label."""
    provider, market = anchor["provider"], anchor["market_id"]
    instrument = EventContractId(provider, PRODUCTION, market)
    rows = tape["observations"]
    if any(a["captured_at_ms"] >= b["captured_at_ms"] for a, b in itertools.pairwise(rows)):
        raise ValueError("Observations must be strictly ordered.")
    if provider == "polymarket":
        _check_tokens(rows, market)
    initial = later = final = target = resolution = None
    invalid_clock = False
    for raw in rows:
        frame = _frame(raw, instrument)
        event = frame.market
        if manifest.digest(raw) == anchor["frame_sha256"]:
            initial = raw
        labelled = event.result or event.settlement_value is not None or event.settled_ts_ms is not None
        if frame.at_ms <= anchor["decision_ms"] and (event.lifecycle == "finalized" or labelled):
            raise ValueError("A result was already visible at this decision.")
        if (final is not None and event.lifecycle != "finalized") or (event.lifecycle == "open" and labelled):
            raise ValueError("Inconsistent contract resolution.")
        if initial is None:
            continue
        if (
            event.event_ticker != anchor["event_ticker"]
            or event.close_ts_ms != anchor["close_ms"]
            or event.payoff.currency != anchor["payoff_currency"]
            or event.payoff.model != "binary_unit"
            or event.payoff.notional != 1
            or event.is_combination
            or event.settlement_bounds != SETTLEMENT_BOUNDS_DEFAULT
            or manifest.digest([event.rules_primary, event.rules_secondary]) != anchor["rules_sha256"]
        ):
            raise ValueError("The recorded contract changed.")
        if frame.at_ms <= anchor["decision_ms"]:
            if event.lifecycle != "open":
                raise ValueError("The contract was not open through the decision.")
            continue
        if later is None:
            later = raw
        if event.lifecycle == "finalized":
            payout = settlement_payout(event.payoff, event.settlement_observation())
            earliest = max(anchor["close_ms"], anchor["cutoff_ms"])
            if event.observed_at_ms < earliest or (
                event.settled_ts_ms is not None and not earliest <= event.settled_ts_ms <= event.observed_at_ms
            ):
                invalid_clock = True
            if event.result in ("yes", "no") and isinstance(payout, SettlementPayout):
                target = "1" if event.result == "yes" else "0"
            else:
                target = None
            if resolution is not None and resolution != (event.result, payout):
                raise ValueError("Conflicting final observations.")
            resolution = event.result, payout
            final = raw
    if invalid_clock:
        # Keep a disputed final out of both the target and the simulated ledger.
        if later["market"]["lifecycle"] == "finalized":
            later = None
        return initial, later, None, None
    return initial, later, final, target


def _skip(reason):
    return {"skip": reason, "sequence": []}


def _execute(home, item, frames, probability, reason):
    if probability is None:
        return _skip(reason)
    first, later, final = frames
    at = item["decision_ms"]
    if not first.get("book"):
        return _skip("missing_decision_depth")
    if (
        not later
        or not later.get("book")
        or later["book"]["observed_at_ms"] <= at
        or not (later["book"]["yes_asks"] or later["book"]["no_asks"])
    ):
        return _skip("missing_later_depth")
    pack = item["pack"]
    deadline = min(first["market"]["close_ts_ms"], item["mapping"]["cutoff_ms"], pack["forecast"]["expires_at_ms"])
    if later["captured_at_ms"] >= deadline:
        return _skip("too_late")
    # Set the replay clock to the decision without changing either native observation time.
    rows = [{**first, "captured_at_ms": at}, later]
    if final is not None and final is not later:
        rows.append(final)
    settings = {
        **pack["forecast"],
        "probability_yes": format(Decimal(probability).quantize(Decimal("0.000001")), "f"),
        "expires_at_ms": deadline,
    }
    replay = record(home, {**pack, "forecast": settings}, {**item["recording"], "observations": rows})
    return {
        "skip": None,
        **{k: replay[k] for k in ("sequence", "sequence_sha256", "ledger_sha256", "pack_sha256", "costs")},
    }


def _effect(probe, spot, target, prior, item):
    if spot is None:
        if probe["skip_reason"] == "past_cutoff":
            return "too_late"
        limit = min(item["decision_ms"] - 1, item["as_of_ms"])
        period = TF_MS[item["mapping"]["timeframe"]]
        if any(
            item["decision_ms"] - period <= r["ts_ms"] + period <= limit < r["received_ms"]
            for r in item["spot"]["candles"]
        ):
            return "too_late"
        return "unavailable"
    if target is None:
        return "unknown"
    gain = (Decimal(prior) - Decimal(target)) ** 2 - (Decimal(spot) - Decimal(target)) ** 2
    return "helped" if gain > 0 else "failed" if gain < 0 else "unchanged"


def _case(home, item, withheld):
    if not isinstance(item, dict) or set(item) != {"recording", "mapping", "spot", "pack", "decision_ms", "as_of_ms"}:
        raise ValueError("Specify one complete BTC study case.")
    pack, tape = item["pack"], item["recording"]
    decision, as_of = item["decision_ms"], item["as_of_ms"]
    clocks = {"decision_ms": decision, "as_of_ms": as_of}
    anchor = btc_events.bind(tape, item["mapping"], **clocks)
    if (
        withheld(anchor)
        or check_event(pack)
        or pack["market"] != {"provider": anchor["provider"], "market_id": anchor["market_id"]}
        or pack["forecast"]["as_of_ms"] > as_of
        or pack["forecast"]["expires_at_ms"] <= decision
    ):
        raise ValueError("Choose a matching, available prior forecast.")
    probe = btc_events.forecast(anchor, item["spot"], **clocks)
    check_holdout_lock(
        home,
        HoldoutLockKey(pack["id"], anchor["venue"], anchor["pair"], anchor["timeframe"]),
        declared=None,
        scored_from_ms=min([decision] + [r["ts_ms"] for r in item["spot"]["candles"]]),
        scored_to_ms=decision,
        confirmation=False,
    )
    first, later, final, target = _window(tape, anchor)
    row = {k: anchor[k] for k in ("provider", "market_id", "event_ticker", "close_ms", "as_of_ms")}
    row.update(horizon="resolution", declared_ms=decision, group=f"btc:{anchor['cutoff_ms']}")
    midpoint = frame_baseline(row, first)
    prior = pack["forecast"]["probability_yes"]
    spot = None
    if probe["probability_yes"] is not None:
        blend = (Decimal(prior) + Decimal(probe["probability_yes"])) / 2
        spot = format(blend.quantize(Decimal("0.000001")).normalize(), "f")
    probabilities = {"market": midpoint["midpoint"] if midpoint else None, "spot": spot, "removed": prior}
    executions = {
        k: _execute(
            home, item, (first, later, final), p, probe.get("skip_reason") if k == "spot" else "missing_midpoint"
        )
        for k, p in probabilities.items()
    }
    return {
        **row,
        "input_sha256": manifest.digest(item),
        "contract": anchor,
        "probe": probe,
        "probabilities": probabilities,
        "baseline": midpoint,
        "executions": executions,
        "effect": _effect(probe, spot, target, prior, item),
        "target_yes": target,
        "outcome": "settled" if target else "unresolved",
    }


def _scores(rows):
    return {mode: score([{**row, "probability_yes": row["probabilities"][mode]} for row in rows]) for mode in _MODES}


def study(home, cases):
    """Recompute each isolated alternative with identical fees, size, risk and observation clocks."""
    if not isinstance(cases, list) or not 1 <= len(cases) <= 128:
        raise ValueError("Supply 1 to 128 BTC cases.")
    withheld = _withheld(home)
    with localcontext(replay_context()) as context:
        context.prec = 48
        try:
            rows = [_case(home, item, withheld) for item in cases]
        except (TypeError, KeyError, AttributeError, RecursionError) as exc:
            raise ValueError("Malformed BTC study inputs.") from exc
        common = [r for r in rows if r["target_yes"] is not None and None not in r["probabilities"].values()]
        result = {
            "format": FORMAT,
            "engine": manifest.engine_identity(),
            "decisions": rows,
            "scores": _scores(rows),
            "common_scores": _scores(common),
        }
    return {**result, "study_sha256": manifest.digest(result)}
