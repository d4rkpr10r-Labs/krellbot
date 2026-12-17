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
from dataclasses import dataclass, replace
from decimal import Decimal
from pathlib import Path

from krellbot.application.markets import _MARKET_IDS, PROVIDERS, _clean, _provider, prediction_offline
from krellbot.application.prediction_runs import MAX_AGE_MS, PredictionRuns
from krellbot.domain.event_contract import (
    PRODUCTION,
    EventContractId,
    EventContractMarket,
)
from krellbot.domain.event_prices import MAX_PLACES, EventContractBook, exact, parse_fixed_point
from krellbot.pack.event_contract import check_event
from krellbot.predictions.fees import FEE_MODEL_VERSION, FeeSchedule, FeeUnavailable
from krellbot.predictions.polymarket_fees import PaperFeeRate
from krellbot.predictions.public_http import FixtureTransport, PredictionReadError, PublicPredictionTransport

FORMAT = "krellbot.prediction-recording.v1"
LEVELS = 20
MAX_FRAMES = 100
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
        market = client.get_paper_market(market_id)
        if market.id != EventContractId(provider, PRODUCTION, market_id):
            raise ValueError
        fees, book = None, None
        if market.lifecycle == "open":
            schedule = client.get_paper_fees(market_id)
            if isinstance(schedule, FeeSchedule):
                if provider == "kalshi" and not market.category:
                    market = replace(market, category=client.get_paper_category(market))
                fees = {"fee_type": schedule.fee_type, "multiplier": format(schedule.multiplier, "f")}
            elif isinstance(schedule, PaperFeeRate):
                fees = {"rate": format(schedule.rate, "f")}
            elif not isinstance(schedule, FeeUnavailable):
                raise ValueError
            rows = client.get_book(market_id)
            if rows["provider"] != provider or rows["market_id"] != market_id:
                raise ValueError
            book = {s: rows[s][:LEVELS] for s in SIDES}
            book["observed_at_ms"] = rows["observed_at_ms"]
        now = transport.oldest_receipt_ms if offline else time.time_ns() // 1_000_000
        frame = {"captured_at_ms": now, "market": _clean(market.to_dict()), "fees": fees, "book": book}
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
        if not isinstance(rows, list) or len(rows) > LEVELS:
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


def _frame(raw, identity):
    if not isinstance(raw, dict) or set(raw) != {"captured_at_ms", "market", "book", "fees"}:
        raise ValueError("Invalid observation fields.")
    at = _integer(raw["captured_at_ms"])
    market = EventContractMarket.from_dict(raw["market"])
    if market.id != identity or market.observed_at_ms > at:
        raise ValueError("Market identity or observation time does not match the recording.")
    book = _book(raw["book"], identity.provider) if raw["book"] is not None else None
    if book is not None and book["observed_at_ms"] > at:
        raise ValueError("Book is dated after the observation.")
    fees = None
    terms = raw["fees"]
    if terms is not None:
        if identity.provider == "kalshi" and set(terms) == {"fee_type", "multiplier"}:
            fees = FeeSchedule(terms["fee_type"], _number("fee multiplier", terms["multiplier"]))
        elif identity.provider == "polymarket" and set(terms) == {"rate"}:
            fees = PaperFeeRate(_number("fee rate", terms["rate"]))
        else:
            raise ValueError("Invalid fee model for the recorded provider.")
    return _RecordedObservation(at, market, book, fees)


@dataclass(frozen=True)
class _RecordedObservation:
    at_ms: int
    market: EventContractMarket
    book: dict | None
    fees: FeeSchedule | PaperFeeRate | None

    def get_paper_market(self, market_id):
        if market_id != self.market.id.market_ticker:
            raise ValueError("recording_market_mismatch")
        return self.market

    def get_book(self, market_id):
        if self.book is None:
            raise ValueError("no_recorded_book")
        return {
            **self.book,
            "provider": self.market.id.provider,
            "market_id": self.get_paper_market(market_id).id.market_ticker,
        }

    def get_paper_fees(self, market_id):
        self.get_paper_market(market_id)
        return self.fees or FeeUnavailable("no_recorded_fee_schedule")

    def quotes(self):
        """Chart only the observed top of each native ladder, never inferred mids."""
        if self.book is None or self.at_ms - self.book["observed_at_ms"] > MAX_AGE_MS:
            return {}
        quotes = {}
        for side in SIDES:
            levels = self.book[side]
            if levels:
                best = min if side.endswith("asks") else max
                quotes[side] = best((row["price"] for row in levels), key=Decimal)
        return quotes


def _arm_inputs(strategy, identity):
    if not isinstance(strategy, dict) or set(strategy) & {"provider", "market_id", "run_id"}:
        raise ValueError("The recording supplies the provider and market.")
    target = {"provider": identity.provider, "market_id": identity.market_ticker}
    if "pack" not in strategy:
        return {**strategy, **target, "run_id": "offline-replay"}
    if set(strategy) != {"pack"} or check_event(strategy["pack"]):
        raise ValueError("Choose a valid version 2 prediction pack.")
    if strategy["pack"]["market"] != target:
        raise ValueError("The pack must match the recorded provider and market.")
    return strategy


@exact
def _net_result(account):
    # Ending cash excludes the value of outstanding contracts. Wait for
    # settlement or an exit instead of marking these at a hypothetical price.
    if any(Decimal(p["quantity"]) or p["status"] == "unresolved" for p in account["positions"]):
        return None
    return format(Decimal(account["cash"]) - Decimal(account["funding"]), "f")


def replay(recording: dict, strategy: dict) -> dict:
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
    if not isinstance(rows, list) or not 2 <= len(rows) <= MAX_FRAMES:
        raise ValueError(f"Supply 2 to {MAX_FRAMES} observations.")
    frames = [_frame(r, identity) for r in rows]
    stamps = [f.at_ms for f in frames]
    if any(b <= a for a, b in itertools.pairwise(stamps)):
        raise ValueError("Order observations by strictly increasing capture time.")
    config = _arm_inputs(strategy, identity)
    with tempfile.TemporaryDirectory(prefix="krellbot-prediction-replay-") as folder:
        # The live run engine retains an unfilled decision until a later book.
        # A replay tick can see only its own frame, including on repeated reads.
        current = frames[0]
        providers = {provider: current}
        service = PredictionRuns(Path(folder), providers, clock_ms=lambda: current.at_ms, wait=lambda _: None)
        armed = service.command("arm", config)
        events = []
        for index, current in enumerate(frames):
            providers[provider] = current
            result = service.command("tick", {"run_id": armed["run_id"], "request_id": f"observation-{index}"})
            decision = result["last_decision"]
            event = {
                "at_ms": current.at_ms,
                "quotes": current.quotes(),
                "cash": result["account"]["cash"],
                "status": decision["status"],
                "reason": decision["reason"],
            }
            for field in ("intent", "quantity", "limit_price", "edge_per_contract"):
                if field in decision:
                    event[field] = decision[field]
            if decision.get("order"):
                order = decision["order"]
                event["order"] = {
                    key: order[key] for key in ("intent", "requested", "filled", "fee", "cash_change", "fills")
                }
            events.append(event)
    # Preserve earlier form digests. File replays identify the exact pack
    # revision used for the order receipts, just like an armed paper run.
    revision = armed["pack_revision"] if "pack" in config else _digest(config)
    return {
        "label": "Replay of recorded data",
        "source": recording["source"],
        "provider": provider,
        "market_id": identity.market_ticker,
        "sha256": _digest(recording),
        "pack_id": armed["run_id"] if "pack" in config else None,
        "strategy_sha256": revision,
        "fee_model": FEE_MODEL_VERSION if provider == "kalshi" else "polymarket-usdc-taker-v1",
        "fill_model": "prediction-paper-ioc-v1",
        "observation_count": len(frames),
        "first_ms": stamps[0],
        "last_ms": stamps[-1],
        "gaps_over_60s": sum(b - a > MAX_AGE_MS for a, b in itertools.pairwise(stamps)),
        "pending_at_end": bool(result.get("signal")),
        "net_pnl": _net_result(result["account"]),
        "events": events,
        "account": result["account"],
    }
