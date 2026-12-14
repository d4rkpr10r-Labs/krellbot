"""Replay captured binary-market observations using the local strategy and fill model.

One observation can decide an order; only a strictly later book may fill it.
No provider is constructed during replay. All ledger writes use a fresh private
temporary home that is removed before returning the result.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import tempfile
import time
from contextlib import ExitStack
from copy import deepcopy
from dataclasses import dataclass, replace
from pathlib import Path

from krellbot.application.forecast_holdout import require_available
from krellbot.application.markets import _MARKET_IDS, PROVIDERS, _clean, _provider, prediction_offline
from krellbot.application.prediction_runs import MAX_AGE_MS
from krellbot.domain.event_contract import (
    OPEN,
    PRODUCTION,
    EventContractId,
    EventContractMarket,
    settlement_evidence_error,
    trading_eligibility,
)
from krellbot.domain.event_prices import MAX_PLACES, EventContractBook, parse_fixed_point
from krellbot.execution.family_risk import UNITS
from krellbot.predictions import queue
from krellbot.predictions.comparison import compare
from krellbot.predictions.edge import prepare_arm
from krellbot.predictions.fees import NO_WAIVER_MODEL, WAIVER_MODEL, FeeSchedule, FeeUnavailable
from krellbot.predictions.polymarket_fees import PaperFeeRate
from krellbot.predictions.private_replay import PrivateReplay
from krellbot.predictions.public_http import FixtureTransport, PredictionReadError, PublicPredictionTransport
from krellbot.predictions.recording_stream import MAX_FRAMES, FrameStore

FORMAT = "krellbot.prediction-recording.v1"
LEVELS = 50
MAX_BYTES = 2 * 1024 * 1024
SIDES = ("yes_bids", "yes_asks", "no_bids", "no_asks")


def _digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def capture(home, provider, market_id, transport=None):
    if provider not in PROVIDERS or not _MARKET_IDS[provider].fullmatch(market_id):
        raise PredictionReadError(400, "invalid_market_request", "Choose a valid prediction market.")
    offline = prediction_offline()
    if offline:
        transport = FixtureTransport(home, provider)
    client = _provider(provider, transport or PublicPredictionTransport(provider))
    try:
        instrument = None
        if provider == "polymarket":
            market, instrument = client.get_recording_market(market_id)
        else:
            market = client.get_paper_market(market_id)
        if market.id != EventContractId(provider, PRODUCTION, market_id):
            raise ValueError
        fees, book, schedule = None, None, None
        if market.lifecycle == "open":
            schedule = client.get_paper_fees(market_id)
            if isinstance(schedule, FeeSchedule):
                fees = {"model_version": schedule.model_version, **schedule.terms()}
            elif isinstance(schedule, PaperFeeRate):
                fees = {"rate": format(schedule.rate, "f")}
            elif not isinstance(schedule, FeeUnavailable):
                raise ValueError
            if instrument is not None:
                rows, native = client.get_recording_book(market_id)
                if native != instrument:
                    raise ValueError("token_mapping_changed")
            else:
                rows = client.get_book(market_id)
            if rows["provider"] != provider or rows["market_id"] != market_id:
                raise ValueError
            book = {s: rows[s][:LEVELS] for s in SIDES}
            book["observed_at_ms"] = rows["observed_at_ms"]
        now = transport.oldest_receipt_ms if offline else time.time_ns() // 1_000_000
        if isinstance(schedule, FeeSchedule) and not schedule.current(now):
            fees = None
        frame = {"captured_at_ms": now, "market": _clean(market.to_dict()), "fees": fees, "book": book}
        if instrument is not None:
            frame["instrument"] = instrument
            if book is not None:
                book["instrument"] = native
        return {
            "format": FORMAT,
            "provider": provider,
            "market_id": market_id,
            "source": "Fixture" if offline else PROVIDERS[provider] + " public data",
            "observations": [frame],
        }
    except (KeyError, ValueError, TypeError, ArithmeticError) as exc:
        raise PredictionReadError(
            502, "prediction_bad_response", "A complete market observation could not be recorded."
        ) from exc


def _integer(value):
    if type(value) is not int or not 0 <= value <= 253402300799999:
        raise ValueError("Invalid recording timestamp.")
    return value


def _number(name, value):
    return parse_fixed_point(name, value, max_places=MAX_PLACES)


def _book(raw, provider):
    if set(raw) != {"observed_at_ms", *SIDES}:
        raise ValueError("Incomplete recorded book.")
    _integer(raw["observed_at_ms"])

    def levels(side):
        rows = raw[side]
        if (
            not isinstance(rows, list)
            or len(rows) > LEVELS
            or any(not isinstance(row, dict) or set(row) != {"price", "quantity"} for row in rows)
        ):
            raise ValueError("Invalid recorded depth.")
        return [(_number("price", row["price"]), _number("quantity", row["quantity"])) for row in rows]

    def leg(name):
        return EventContractBook.from_yes_coordinate(bids=levels(name + "_bids"), asks=levels(name + "_asks"))

    yes = leg("yes")
    no = leg("no")
    if provider == "kalshi":
        # A Kalshi recording cannot supply an independent second ladder.
        from krellbot.domain.event_prices import BUY_NO, SELL_NO

        if yes.executable(BUY_NO) != no.asks or yes.executable(SELL_NO) != no.bids:
            raise ValueError("Kalshi outcome ladders disagree.")
    return raw


def _legacy_fee(terms):
    if set(terms) != {"fee_type", "multiplier"}:
        raise ValueError("Invalid unversioned Kalshi fee fields.")
    return FeeSchedule(terms["fee_type"], _number("fee multiplier", terms["multiplier"]), model_version=NO_WAIVER_MODEL)


def _december_fee(terms):
    required = {"fee_type", "multiplier", "model_version"}
    if not required <= set(terms) <= required | {"waiver_until_ms", "valid_until_ms"}:
        raise ValueError("Invalid Kalshi fee fields.")
    return FeeSchedule(
        terms["fee_type"],
        _number("fee multiplier", terms["multiplier"]),
        terms.get("waiver_until_ms"),
        terms.get("valid_until_ms"),
        model_version=WAIVER_MODEL,
    )


# Dispatch on captured identity. A new default writer cannot select a different reader.
_FEE_READERS = {WAIVER_MODEL: _december_fee}


def _fee_identity(provider, frames):
    if provider != "kalshi":
        return {"fee_model": "polymarket-usdc-taker-v1"}
    versions = {frame.fees.model_version for frame in frames if isinstance(frame.fees, FeeSchedule)}
    if len(versions) > 1:
        raise ValueError("Mixed Kalshi fee models.")
    if not versions:
        return {"fee_model": "unknown", "recorded_fee_model": None, "fee_input": "missing"}
    model = versions.pop()
    legacy = model == NO_WAIVER_MODEL
    return {
        "fee_model": model,
        "recorded_fee_model": None if legacy else model,
        "fee_input": "legacy_no_waiver" if legacy else "recorded",
    }


def _frame(raw, identity):
    fields = {"captured_at_ms", "market", "book", "fees"}
    if identity.provider == "polymarket":
        fields.add("instrument")
    if not isinstance(raw, dict) or set(raw) != fields:
        raise ValueError("Invalid observation fields.")
    at = _integer(raw["captured_at_ms"])
    market = EventContractMarket.from_dict(raw["market"])
    if market.id != identity or raw["market"]["id"] != identity.to_dict() or market.observed_at_ms > at:
        raise ValueError("Market identity or observation time does not match the recording.")
    depth = raw["book"]
    if identity.provider == "polymarket" and depth is not None:
        if not isinstance(depth, dict):
            raise ValueError("Incomplete recorded book.")
        depth = depth.copy()
        if depth.pop("instrument", None) != raw["instrument"]:
            raise ValueError("Polymarket condition or outcome token mismatch.")
    book = _book(depth, identity.provider) if depth is not None else None
    if book is not None and book["observed_at_ms"] > at:
        raise ValueError("Book is dated after the observation.")
    fees = None
    terms = raw["fees"]
    if terms is not None:
        if identity.provider == "kalshi":
            if not isinstance(terms, dict):
                raise ValueError("Invalid Kalshi fee fields.")
            if "model_version" in terms and not isinstance(terms["model_version"], str):
                raise ValueError("Invalid Kalshi fee model.")
            reader = _legacy_fee if "model_version" not in terms else _FEE_READERS.get(terms["model_version"])
            if reader is None:
                raise ValueError("Unknown Kalshi fee model.")
            fees = reader(terms)
            if not fees.current(at):
                raise ValueError("Expired Kalshi fee schedule.")
        elif identity.provider == "polymarket" and set(terms) == {"rate"}:
            fees = PaperFeeRate(_number("fee rate", terms["rate"]))
        else:
            raise ValueError("Invalid fee model for the recorded provider.")
    return _RecordedObservation(at, market, book, fees, raw.get("instrument"))


@dataclass(frozen=True)
class _RecordedObservation:
    at_ms: int
    market: EventContractMarket
    book: dict | None
    fees: FeeSchedule | PaperFeeRate | None
    instrument: dict | None = None
    archived: tuple[FrameStore, int] | None = None

    def get_recording_market(self, market_id):
        return self.get_paper_market(market_id), self.instrument

    def get_recording_book(self, market_id):
        return self.get_book(market_id), self.instrument

    def get_paper_market(self, market_id):
        if market_id != self.market.id.market_ticker:
            raise ValueError("recording_market_mismatch")
        return self.market

    def get_book(self, market_id):
        book = self.book
        if self.archived:
            rows, index = self.archived
            book = rows[index]["book"]
        if book is None:
            raise ValueError("no_recorded_book")
        return {
            **book,
            "provider": self.market.id.provider,
            "market_id": self.get_paper_market(market_id).id.market_ticker,
        }

    def get_paper_fees(self, market_id):
        self.get_paper_market(market_id)
        return self.fees or FeeUnavailable("no_recorded_fee_schedule")


_VARIANT_FIELDS = frozenset(
    {
        "minimum_edge",
        "forecast.probability_yes",
        "risk.per_order_contracts",
        "risk.max_loss",
        "risk.per_run_capital",
        "risk.per_market_capital",
    }
)


def _variant(pack, edits):
    """Edits apply to a private copy. Preserve even changes in decimal precision."""
    if not isinstance(edits, dict) or edits.keys() - _VARIANT_FIELDS:
        raise ValueError("Invalid replay variant.")
    updated = deepcopy(pack)
    changes = {}
    for path, value in edits.items():
        group, _, key = path.rpartition(".")
        target = updated[group] if group else updated
        if target[key] != value:
            target[key] = changes[path] = value
    prepare_arm({"pack": updated})
    return updated, changes


def _scenario(report, saved, changes):
    identity = {
        "pack_sha256": saved or report["pack_sha256"],
        "effective_pack_sha256": report["pack_sha256"],
        "recording_sha256": report["sha256"],
    }
    kind = "variant" if changes else "exact" if saved else "manual"
    scenario = {
        "format": "krellbot.prediction-scenario.v1",
        "kind": kind,
        **identity,
        "fill_model": report["fill_model"],
        "fee_model": report["fee_model"],
        "changes": changes,
    }
    if "execution" in report:
        scenario["execution"] = report["execution"]
    return scenario, identity, kind


def _evidence(report, saved, changes):
    """Allowlisted manifest only. Forecast text and the ledger stay on this workstation."""
    metadata = {
        key: report[key]
        for key in ("provider", "market_id", "source", "first_ms", "last_ms", "observation_count", "gaps_over_60s")
    }
    scenario, identity, kind = _scenario(report, saved, changes)
    return {
        "format": "krellbot.prediction-evidence.v1",
        "kind": kind,
        **identity,
        "scenario": scenario,
        "metadata": metadata,
        "scenario_sha256": _digest(scenario),
        "ordered_decisions_sha256": _digest(report["events"]),
        "cash_sha256": _digest(report["account"]),
        "metadata_sha256": _digest(metadata),
    }


def _strategy(strategy, identity):
    """An exact replay preserves the saved bytes. Manual requests keep their old digest."""
    if not isinstance(strategy, dict):
        raise TypeError("Invalid recording or replay strategy.")
    market = {"provider": identity.provider, "market_id": identity.market_ticker}
    if set(strategy) - {"changes"} == {"pack", "pack_revision"}:
        payload = {"pack": strategy["pack"]}
        _, pack = prepare_arm(payload)
        revision = _digest(pack)
        if revision != strategy["pack_revision"]:
            raise ValueError("The strategy pack does not match its saved revision.")
        if pack["market"] != market:
            raise ValueError("The recording does not match the strategy pack market.")
        effective, changes = _variant(pack, strategy.get("changes", {}))
        return {"pack": effective}, _digest(effective), changes
    if set(strategy) & {"provider", "market_id", "run_id", "pack", "pack_revision"}:
        raise ValueError("Invalid recording or replay strategy.")
    config = {**strategy, **market, "run_id": "offline-replay"}
    return config, _digest(config), {}


def _check_tokens(rows, market_id):
    from krellbot.predictions.polymarket import valid_recorded_identity

    first = rows[0].get("instrument") if isinstance(rows[0], dict) else None
    if first is None:
        raise ValueError("Polymarket token identity unavailable. Capture a new recording.")
    if not valid_recorded_identity(first, market_id) or any(
        not isinstance(row, dict) or row.get("instrument") != first for row in rows
    ):
        raise ValueError("Polymarket condition or outcome token mismatch.")


def _validate_observation(frame: _RecordedObservation) -> None:
    market = frame.market
    if settlement_evidence_error(market):
        raise ValueError("Recorded settlement evidence contradicts the market state or observation time.")
    if market.payoff.currency != UNITS[market.id.provider]:
        raise ValueError("Recorded settlement unit does not match the provider.")
    # Preserve status-only observations and settlement outside trading hours.
    if market.lifecycle != OPEN and frame.book is None:
        return
    # _frame already requires both reads to be at or before capture.
    if (
        not market.open_ts_ms <= frame.at_ms < market.close_ts_ms
        or market.observed_at_ms < market.open_ts_ms
        or (frame.book is not None and frame.book["observed_at_ms"] < market.open_ts_ms)
    ):
        raise ValueError("Recorded market or depth falls outside the trading window.")
    # Without a book, the paper engine can still report the original refusal.
    if frame.book is not None:
        eligibility = trading_eligibility(market, now_ms=frame.at_ms)
        if not eligibility.eligible:
            reason = eligibility.reasons[0]
            if reason == "unsupported_payoff":
                raise ValueError("Recorded depth uses an unsupported payoff.")
            if reason == "combination_market":
                raise ValueError("Recorded depth belongs to a combination market.")
            if reason == "settlement_bounds_unsupported":
                raise ValueError("Recorded depth uses unsupported settlement bounds.")
            raise ValueError("Recorded market or depth falls outside the trading window.")


def _validated_recording(recording, recording_sha256, *, minimum):
    """Check a recording identically before preview, replay or comparison."""
    if not isinstance(recording, dict) or set(recording) != {
        "format",
        "provider",
        "market_id",
        "source",
        "observations",
    }:
        raise ValueError("Invalid recording format.")
    provider = recording["provider"]
    if (
        recording["format"] != FORMAT
        or provider not in PROVIDERS
        or recording["source"] not in ("Fixture", PROVIDERS[provider] + " public data")
    ):
        raise ValueError("Unknown provider, source or recording version.")
    identity = EventContractId(provider, PRODUCTION, recording["market_id"])
    if not _MARKET_IDS[provider].fullmatch(identity.market_ticker):
        raise ValueError("Invalid recording market ID.")
    rows = recording["observations"]
    if not isinstance(rows, (list, FrameStore)) or not minimum <= len(rows) <= MAX_FRAMES:
        raise ValueError(f"Supply {minimum} to {MAX_FRAMES} observations.")
    recorded_digest = rows.digest(recording) if isinstance(rows, FrameStore) else _digest(recording)
    if recording_sha256 is not None and recording_sha256 != recorded_digest:
        raise ValueError("Recording SHA-256 does not match. Check the selected file.")
    if provider == "polymarket":
        _check_tokens(rows, identity.market_ticker)
    frames = []
    books = 0
    for index, row in enumerate(rows):
        frame = _frame(row, identity)
        _validate_observation(frame)
        books += frame.book is not None
        if isinstance(rows, FrameStore):
            # Retain the verified identity and fee terms. Load the original depth only when used.
            frame = replace(frame, book=None, archived=(rows, index))
        frames.append(frame)
    first = frames[0].market
    if any(
        (f.market.event_ticker, f.market.series_ticker, f.market.payoff.currency)
        != (first.event_ticker, first.series_ticker, first.payoff.currency)
        for f in frames
    ):
        raise ValueError("Market identity changed during the recording.")
    stamps = [f.at_ms for f in frames]
    fee_identity = _fee_identity(provider, frames)
    if any(b <= a for a, b in itertools.pairwise(stamps)):
        raise ValueError("Order observations by strictly increasing capture time.")
    return identity, frames, stamps, fee_identity, recorded_digest, books


def recording_preview(recording):
    """Describe the submitted evidence without arming a strategy or creating a ledger."""
    identity, _, stamps, _, digest, books = _validated_recording(recording, None, minimum=1)
    return {
        "provider": identity.provider,
        "market_id": identity.market_ticker,
        "source": recording["source"],
        "sha256": digest,
        "observation_count": len(stamps),
        "book_count": books,
        "first_ms": stamps[0],
        "last_ms": stamps[-1],
        "gaps_over_60s": sum(b - a > MAX_AGE_MS for a, b in itertools.pairwise(stamps)),
    }


def replay(
    recording: dict,
    strategy: dict,
    *,
    recording_sha256: str | None = None,
    comparison=None,
    home=None,
    execution=None,
    _step=None,
) -> dict:
    identity, frames, stamps, fee_identity, recorded_digest, _ = _validated_recording(
        recording, recording_sha256, minimum=2
    )
    provider = identity.provider
    # The validator binds every frame to one market and one event.
    anchor = {
        "provider": provider,
        "market_id": identity.market_ticker,
        "event_ticker": frames[0].market.event_ticker,
    }

    def check_holdout():
        if home is not None:
            require_available(home, (anchor,))

    check_holdout()
    config, revision, changes = _strategy(strategy, identity)
    model = {"fill_model": "prediction-paper-ioc-v1", **fee_identity}
    if execution is not None:
        model.update(fill_model=queue.MODEL, execution=queue.validate(execution))
    selected = None
    if comparison is not None:
        if (
            home is None
            or "pack" not in config
            or recording_sha256 is None
            or not isinstance(comparison, dict)
            or set(comparison) - {"rerun_index"} != {"scenario_sha256"}
        ):
            raise ValueError("Compare a saved strategy with its recording and scenario hashes.")
        scenario, _, _ = _scenario(
            {"pack_sha256": revision, "sha256": recorded_digest, **model}, strategy["pack_revision"], changes
        )
        if comparison["scenario_sha256"] != _digest(scenario):
            raise ValueError("Scenario changed. Replay the recording again.")
        if "rerun_index" in comparison:
            selected = comparison["rerun_index"]
            if type(selected) is not int or not 0 <= selected < len(frames):
                raise ValueError("Choose a decision in the recording.")
    with tempfile.TemporaryDirectory(prefix="krellbot-prediction-replay-") as folder, ExitStack() as stack:
        # The live run engine retains an unfilled decision until a later book.
        # A replay tick can see only its own frame, including on repeated reads.
        current = frames[0]
        providers = {provider: current}
        clocks = {"clock_ms": lambda: current.at_ms, "wait": lambda _: None}
        service = (
            PrivateReplay(Path(folder), providers, **clocks)
            if execution is None
            else queue.QueueReplay(Path(folder), providers, execution=model["execution"], **clocks)
        )
        stack.enter_context(service.session())
        armed = service.command("arm", config)
        service.index_pending()
        events = []
        decisions = []
        for index, current in enumerate(frames):
            providers[provider] = current
            result = service.command("tick", {"run_id": armed["run_id"], "request_id": f"observation-{index}"})
            decision = result["last_decision"]
            if _step is not None:
                _step(current.at_ms, decision, result["account"])
            event = {"at_ms": current.at_ms, "status": decision["status"], "reason": decision["reason"]}
            event["pack_revision"] = decision["pack_revision"]
            if decision.get("order"):
                order = decision["order"]
                event["order"] = {key: order[key] for key in ("intent", "requested", "filled", "fee", "cash_change")}
            if index == selected:
                check_holdout()
                return {
                    "index": index,
                    "event": event,
                    "scenario_sha256": comparison["scenario_sha256"],
                    "balance": {k: result["account"][k] for k in ("cash", "fees", "realized_pnl")},
                }
            if comparison is not None:
                decisions.append(decision)
            events.append(event)
    if comparison is not None:
        comparison_report = compare(home, armed["run_id"], decisions)
        check_holdout()
        return comparison_report
    report = {
        "label": "Replay of recorded data",
        "source": recording["source"],
        "provider": provider,
        "market_id": identity.market_ticker,
        "sha256": recorded_digest,
        "strategy_sha256": revision,
        "pack_sha256": armed["pack_revision"],
        **model,
        "observation_count": len(frames),
        "first_ms": stamps[0],
        "last_ms": stamps[-1],
        "gaps_over_60s": sum(b - a > MAX_AGE_MS for a, b in itertools.pairwise(stamps)),
        "pending_at_end": bool(result.get("signal"))
        and current.market.lifecycle == "open"
        and current.at_ms < result["expires_at_ms"]
        and current.at_ms - result["signal"]["created_ms"] <= MAX_AGE_MS,
        "events": events,
        "account": result["account"],
    }
    report["evidence"] = _evidence(report, strategy.get("pack_revision"), changes)
    check_holdout()
    return report
