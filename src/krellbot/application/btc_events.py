"""A research-only BTC/USD threshold family with explicit event and publication clocks."""

from __future__ import annotations

import re
from decimal import Decimal

from krellbot.application.markets import _MARKET_IDS
from krellbot.data.candles import TF_MS
from krellbot.domain.event_contract import PRODUCTION, SETTLEMENT_BOUNDS_DEFAULT, EventContractId
from krellbot.predictions.replay import FORMAT, _check_tokens, _digest, _frame

MODEL = "btc-threshold-proxy-v1"
_MAPPING = {"reference", "timezone", "cutoff_ms", "strike_usd", "comparison", "venue", "pair", "timeframe"}
_FEEDS = {"kraken": {"BTCUSD", "XBTUSD"}, "coinbase": {"BTC-USD"}}
_PRICE = re.compile(r"(?:0|[1-9][0-9]{0,14})(?:\.[0-9]{1,12})?")


def _price(value):
    if not isinstance(value, str) or not _PRICE.fullmatch(value) or Decimal(value) <= 0:
        raise ValueError("Specify a positive BTC/USD price.")
    return Decimal(value)


def _ms(n):
    if type(n) is not int or not 0 <= n < 253402300800000:
        raise ValueError("Expected UTC milliseconds.")
    return n


def _settings(terms):
    reference = terms["reference"]
    if (
        not isinstance(reference, str)
        or not 1 <= len(reference) <= 160
        or not reference.isprintable()
        or reference.strip().casefold() in ("", "unknown", "none", "unverified", "?", "n/a")
        or terms["timezone"] != "UTC"
        or not _ms(terms["cutoff_ms"])
        or terms["comparison"] not in ("above", "below")
        or terms["timeframe"] not in TF_MS
        or terms["pair"] not in _FEEDS.get(terms["venue"], set())
    ):
        raise ValueError("Choose an explicit BTC/USD reference, UTC cutoff and supported spot proxy.")
    _price(terms["strike_usd"])


def bind(recording, mapping, *, decision_ms, as_of_ms):
    """Bind the latest visible contract rules. Operators must check their mapping against those rules."""
    if not isinstance(mapping, dict) or set(mapping) != _MAPPING:
        raise ValueError("Declare the full BTC event mapping.")
    _settings(mapping)
    if _ms(as_of_ms) > _ms(decision_ms):
        raise ValueError("A forecast cannot read a later source.")
    if (
        not isinstance(recording, dict)
        or recording.get("format") != FORMAT
        or recording.get("provider") not in _MARKET_IDS
        or not _MARKET_IDS[recording["provider"]].fullmatch(recording.get("market_id", ""))
        or not isinstance(recording.get("observations"), list)
        or not 1 <= len(recording["observations"]) <= 10_000
    ):
        raise ValueError("Choose a supported event recording.")
    venue, market = recording["provider"], recording["market_id"]
    limit = min(as_of_ms, decision_ms - 1)
    rows = [r for r in recording["observations"] if _ms(r["captured_at_ms"]) <= limit]
    if not rows or len({r["captured_at_ms"] for r in rows}) != len(rows):
        raise ValueError("Missing or ambiguous contract observation.")
    if venue == "polymarket":
        _check_tokens(rows, market)
    raw = max(rows, key=lambda r: r["captured_at_ms"])
    instrument = EventContractId(venue, PRODUCTION, market)
    contract = _frame(raw, instrument).market
    if (
        not contract.event_ticker
        or contract.lifecycle != "open"
        or contract.result
        or contract.settlement_value is not None
        or contract.settled_ts_ms is not None
        or contract.payoff.model != "binary_unit"
        or contract.payoff.notional != 1
        or contract.is_combination
        or contract.settlement_bounds != SETTLEMENT_BOUNDS_DEFAULT
        or not contract.rules_primary.strip()
        or not _ms(contract.close_ts_ms)
    ):
        raise ValueError("An open, unlabelled binary event with written settlement terms is required.")
    terms = {
        **mapping,
        "provider": venue,
        "market_id": market,
        "event_ticker": contract.event_ticker,
        "close_ms": contract.close_ts_ms,
        "payoff_currency": contract.payoff.currency,
        "rules_sha256": _digest([contract.rules_primary, contract.rules_secondary]),
        "frame_sha256": _digest(raw),
        "decision_ms": decision_ms,
        "as_of_ms": as_of_ms,
    }
    return {**terms, "contract_sha256": _digest(terms)}


def _latest(terms, stream, through):
    if (
        not isinstance(stream, dict)
        or set(stream) != {"venue", "pair", "timeframe", "candles"}
        or any(stream[k] != terms[k] for k in ("venue", "pair", "timeframe"))
        or not isinstance(stream["candles"], list)
        or len(stream["candles"]) > 100_000
    ):
        raise ValueError("Supply matching spot publication history.")
    interval = TF_MS[terms["timeframe"]]
    available = {}
    for row in stream["candles"]:
        if not isinstance(row, dict) or set(row) != {"ts_ms", "received_ms", "close"}:
            raise ValueError("Invalid spot publication.")
        received = _ms(row["received_ms"])
        if received > through:
            continue
        start = _ms(row["ts_ms"])
        end = start + interval
        if end > received:
            continue  # A provisional observation cannot later become a published close.
        key = (start, received)
        if key in available:
            raise ValueError("Ambiguous publication identity.")
        _price(row["close"])
        available[key] = {**row, "closed_ms": end}
    return available[max(available)] if available else None


def forecast(contract, candles, *, decision_ms, as_of_ms):
    """A fixed, intentionally uncalibrated probability probe. The spot proxy never settles the contract."""
    _settings(contract)
    if (
        _ms(decision_ms) != contract["decision_ms"]
        or _ms(as_of_ms) != contract["as_of_ms"]
        or as_of_ms > decision_ms
        or contract["contract_sha256"] != _digest({k: v for k, v in contract.items() if k != "contract_sha256"})
    ):
        raise ValueError("Review contract terms for this decision.")
    result = {
        "model": MODEL,
        "reference": contract["reference"],
        "cutoff_ms": contract["cutoff_ms"],
        "contract_sha256": contract["contract_sha256"],
        "spot": None,
        "probability_yes": None,
    }
    if decision_ms >= min(contract["cutoff_ms"], _ms(contract["close_ms"])):
        return {**result, "skip_reason": "past_cutoff"}
    latest = _latest(contract, candles, min(as_of_ms, decision_ms - 1))
    if latest is None:
        return {**result, "skip_reason": "no_available_close"}
    if decision_ms - latest["closed_ms"] > TF_MS[contract["timeframe"]]:
        return {**result, "skip_reason": "stale_close"}
    close, strike = _price(latest["close"]), _price(contract["strike_usd"])
    favorable = close > strike if contract["comparison"] == "above" else close < strike
    probability = "0.50" if close == strike else "0.60" if favorable else "0.40"
    return {**result, "spot": latest, "probability_yes": probability}
