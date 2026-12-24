"""A research-only BTC/USD threshold probe with explicit event and publication clocks (ADR 1301).

Library only: no route, page or run calls it yet. The spot proxy can inform a
forecast. It never settles a contract.
"""

from __future__ import annotations

import re
from decimal import Decimal

from krellbot.application.capture import _terms
from krellbot.application.forecasts import _shows_outcome
from krellbot.application.markets import _MARKET_IDS, PROVIDERS
from krellbot.application.rule_mapping import _known
from krellbot.data.candles import TF_MS
from krellbot.domain.event_contract import PRODUCTION, EventContractId, trading_eligibility
from krellbot.predictions.edge import MAX_AGE_MS
from krellbot.predictions.replay import FORMAT, _check_tokens, _digest, _frame, _integer

MODEL = "btc-threshold-proxy-v1"
_MAPPING = frozenset({"reference", "timezone", "cutoff_ms", "strike_usd", "comparison", "venue", "pair", "timeframe"})
_RECORDING = frozenset({"format", "provider", "market_id", "source", "observations"})
_BOUND = frozenset(
    {"provider", "market_id", "source", "event_ticker", "close_ms", "payoff_currency", "rules_digest"}
    | {"frame_sha256", "captured_at_ms", "decision_ms", "as_of_ms"}
)
_CONTRACT = _MAPPING | _BOUND | {"contract_sha256"}
_STREAM = frozenset({"venue", "pair", "timeframe", "candles"})
_ROW = frozenset({"ts_ms", "received_ms", "close"})
_FEEDS = {"kraken": {"BTCUSD", "XBTUSD"}, "coinbase": {"BTC-USD"}}
_PRICE = re.compile(r"(?:0|[1-9][0-9]{0,14})(?:\.[0-9]{1,12})?")


class Skip(ValueError):
    """A named reason that a decision gets no forecast. Never a guess."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def _price(value):
    if not isinstance(value, str) or not _PRICE.fullmatch(value) or Decimal(value) <= 0:
        raise ValueError("Specify a positive BTC/USD price.")
    return Decimal(value)


def _settings(terms):
    """The operator's mapping. A placeholder reference is a named skip. Any other bad field raises."""
    if not _known("source", terms["reference"]):
        raise Skip("unknown_reference")
    venue, pair, timeframe = terms["venue"], terms["pair"], terms["timeframe"]
    if (
        terms["timezone"] != "UTC"
        or not _known("cutoff_ms", terms["cutoff_ms"])
        or terms["comparison"] not in ("above", "below")
        or not all(isinstance(v, str) for v in (venue, pair, timeframe))
        or timeframe not in TF_MS
        or pair not in _FEEDS.get(venue, ())
    ):
        raise ValueError("Choose an explicit BTC/USD reference, UTC cutoff and supported spot proxy.")
    _price(terms["strike_usd"])


def _recording(recording):
    if (
        not isinstance(recording, dict)
        or set(recording) != _RECORDING
        or recording["format"] != FORMAT
        or not isinstance(recording["provider"], str)
        or recording["provider"] not in PROVIDERS
        or recording["source"] not in ("Fixture", PROVIDERS[recording["provider"]] + " public data")
        or not isinstance(recording["observations"], list)
        or not 1 <= len(recording["observations"]) <= 10_000
        or not all(isinstance(row, dict) for row in recording["observations"])
    ):
        raise ValueError("Choose a supported event recording.")
    identity = EventContractId(recording["provider"], PRODUCTION, recording["market_id"])
    if not _MARKET_IDS[identity.provider].fullmatch(identity.market_ticker):
        raise ValueError("Choose a supported event recording.")
    return identity


def bind(recording, mapping, *, decision_ms, as_of_ms):
    """Bind the mapping to the latest contract reading captured by the source time and before the decision.

    A reading that cannot carry a forecast raises Skip with a named reason.
    Operators must still check their mapping against the bound rules.
    """
    if not isinstance(mapping, dict) or set(mapping) != _MAPPING:
        raise ValueError("Declare the full BTC event mapping.")
    _settings(mapping)
    if _integer(as_of_ms) > _integer(decision_ms):
        raise ValueError("A forecast cannot read a later source.")
    identity = _recording(recording)
    venue, market = identity.provider, identity.market_ticker
    limit = min(as_of_ms, decision_ms - 1)
    rows = [row for row in recording["observations"] if _integer(row.get("captured_at_ms")) <= limit]
    if not rows:
        raise Skip("no_contract_observation")
    if len({row["captured_at_ms"] for row in rows}) != len(rows):
        raise Skip("ambiguous_contract_observation")
    if venue == "polymarket":
        try:
            _check_tokens(rows, market)
        except (ValueError, TypeError) as exc:
            raise Skip("outcome_token_mismatch") from exc
        books = [row["book"] for row in rows if isinstance(row.get("book"), dict)]
        if any(book.get("instrument") != rows[0]["instrument"] for book in books):
            raise Skip("outcome_token_mismatch")
    raw = max(rows, key=lambda row: row["captured_at_ms"])
    try:
        # The capture archive stores this digest for the same reading (D-03).
        at, close, rules = _terms({"provider": venue, "market_id": market, "observations": [raw]}, (venue, market))
        contract = _frame(raw, identity).market
    except (TypeError, KeyError, ArithmeticError) as exc:
        raise ValueError("Choose a supported event recording.") from exc
    if _shows_outcome(contract):
        raise Skip("outcome_known")
    reasons = trading_eligibility(contract, now_ms=decision_ms).reasons
    if reasons:
        raise Skip(reasons[0])
    if decision_ms - contract.observed_at_ms > MAX_AGE_MS:
        raise Skip("stale_contract_observation")
    if not contract.rules_primary.strip():
        raise Skip("missing_rules")
    terms = {
        **mapping,
        "provider": venue,
        "market_id": market,
        "source": recording["source"],
        "event_ticker": contract.event_ticker,
        "close_ms": close,
        "payoff_currency": contract.payoff.currency,
        "rules_digest": rules,
        "frame_sha256": _digest(raw),
        "captured_at_ms": at,
        "decision_ms": decision_ms,
        "as_of_ms": as_of_ms,
    }
    return {**terms, "contract_sha256": _digest(terms)}


def _latest(candles, interval, through):
    """The newest bar completed and received by ``through``, at its latest revision then.

    A bar is complete once its interval has ended, as ``drop_forming`` judges it.
    A row received before then stays provisional: waiting never turns it into a close.
    """
    available = {}
    ambiguous = False
    for row in candles:
        if not isinstance(row, dict) or set(row) != _ROW:
            raise ValueError("Invalid spot publication.")
        received = _integer(row["received_ms"])
        if received > through:
            continue
        start = _integer(row["ts_ms"])
        if start + interval > received:
            continue
        _price(row["close"])
        ambiguous |= (start, received) in available
        available[start, received] = {**row, "closed_ms": start + interval}
    if ambiguous:
        raise Skip("ambiguous_publication")
    return available[max(available)] if available else None


def forecast(contract, stream, *, decision_ms, as_of_ms):
    """A fixed, intentionally uncalibrated probability probe. The spot proxy never settles the contract."""
    if (
        not isinstance(contract, dict)
        or set(contract) != _CONTRACT
        or contract["contract_sha256"] != _digest({k: v for k, v in contract.items() if k != "contract_sha256"})
        or _integer(decision_ms) != _integer(contract["decision_ms"])
        or _integer(as_of_ms) != _integer(contract["as_of_ms"])
        or as_of_ms > decision_ms
    ):
        raise ValueError("Review contract terms for this decision.")
    _settings(contract)
    if (
        not isinstance(stream, dict)
        or set(stream) != _STREAM
        or any(stream[k] != contract[k] for k in ("venue", "pair", "timeframe"))
        or not isinstance(stream["candles"], list)
        or len(stream["candles"]) > 100_000
    ):
        raise ValueError("Supply matching spot publication history.")
    result = {
        "model": MODEL,
        "reference": contract["reference"],
        "cutoff_ms": contract["cutoff_ms"],
        "contract_sha256": contract["contract_sha256"],
        "spot": None,
        "probability_yes": None,
    }
    if decision_ms >= min(contract["cutoff_ms"], _integer(contract["close_ms"])):
        return {**result, "skip_reason": "past_cutoff"}
    interval = TF_MS[contract["timeframe"]]
    try:
        latest = _latest(stream["candles"], interval, min(as_of_ms, decision_ms - 1))
    except Skip as skip:
        return {**result, "skip_reason": skip.reason}
    if latest is None:
        return {**result, "skip_reason": "no_available_close"}
    if decision_ms - latest["closed_ms"] > interval:
        return {**result, "skip_reason": "stale_close"}
    close, strike = _price(latest["close"]), _price(contract["strike_usd"])
    favorable = close > strike if contract["comparison"] == "above" else close < strike
    probability = "0.50" if close == strike else "0.60" if favorable else "0.40"
    return {**result, "spot": latest, "probability_yes": probability}
