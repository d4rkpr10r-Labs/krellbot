"""A research-only BTC/USD threshold probe with explicit event and publication clocks (ADR 1301).

Only the frozen study (`cross_market_study`) and joint pack lint call it, never a run. The spot proxy can inform a
forecast. It never settles a contract.

Malformed input always raises ValueError, and it is checked before any skip.
A row dated after the limit is ignored whatever else it holds. A row whose own
time cannot be read cannot be placed, so the input is refused. Every row at or
before the limit is fully checked.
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
from krellbot.predictions.replay import FORMAT, _check_tokens, _digest, _frame, _integer, read_before_open

MODEL = "btc-threshold-proxy-v1"
READINGS = 10_000  # Most contract readings at or before the limit.
CANDLES = 100_000  # Most spot rows at or before the limit.
_MAPPING = frozenset({"reference", "timezone", "cutoff_ms", "strike_usd", "comparison", "venue", "pair", "timeframe"})
_RECORDING = frozenset({"format", "provider", "market_id", "source", "observations"})
_TEXT = ("provider", "market_id", "source", "event_ticker", "payoff_currency", "rules_digest", "frame_sha256")
_TIMES = ("close_ms", "captured_at_ms", "decision_ms", "as_of_ms")
_CONTRACT = _MAPPING | {*_TEXT, *_TIMES, "contract_sha256"}
_STREAM = frozenset({"venue", "pair", "timeframe", "candles"})
_ROW = frozenset({"ts_ms", "received_ms", "close"})
_FEEDS = {"kraken": {"BTCUSD", "XBTUSD"}, "coinbase": {"BTC-USD"}}
_PRICE = re.compile(r"(?:0|[1-9][0-9]{0,14})(?:\.[0-9]{1,12})?")
_DAMAGED = (TypeError, KeyError, AttributeError, ArithmeticError, RecursionError)


class Skip(ValueError):
    """A named reason that a decision gets no forecast. Never a guess. Only ``bind`` raises it."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def _price(value):
    if not isinstance(value, str) or not _PRICE.fullmatch(value) or Decimal(value) <= 0:
        raise ValueError("Specify a positive BTC/USD price.")
    return Decimal(value)


def _check(terms):
    """The mapping's fields. A placeholder reference is well formed: it becomes a skip later."""
    reference, venue, pair, timeframe = terms["reference"], terms["venue"], terms["pair"], terms["timeframe"]
    if (
        not isinstance(reference, str)
        or len(reference) > 1024
        or not reference.isprintable()
        or terms["timezone"] != "UTC"
        or not _known("cutoff_ms", terms["cutoff_ms"])
        or terms["comparison"] not in ("above", "below")
        or not all(isinstance(v, str) for v in (venue, pair, timeframe))
        or timeframe not in TF_MS
        or pair not in _FEEDS.get(venue, ())
    ):
        raise ValueError("Choose an explicit BTC/USD reference, UTC cutoff and supported spot proxy.")
    _price(terms["strike_usd"])


def _placed(rows, field, limit, cap):
    """The rows whose ``field`` time is at or before ``limit``, in their order.

    A row dated later is ignored whatever else it holds, so it never counts
    against ``cap``. A row whose time cannot be read cannot be placed, so the
    input is refused.
    """
    if not isinstance(rows, list):
        raise ValueError("Supply a list of dated rows.")  # noqa: TRY004 - malformed input is a ValueError
    counted = []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("A row without a readable time cannot be placed.")  # noqa: TRY004
        if _integer(row.get(field)) > limit:
            continue
        if len(counted) == cap:
            raise ValueError(f"Supply at most {cap} rows at or before the source time.")
        counted.append(row)
    return counted


def _recording(recording):
    if (
        not isinstance(recording, dict)
        or set(recording) != _RECORDING
        or recording["format"] != FORMAT
        or not isinstance(recording["provider"], str)
        or recording["provider"] not in PROVIDERS
        or recording["source"] not in ("Fixture", PROVIDERS[recording["provider"]] + " public data")
    ):
        raise ValueError("Choose a supported event recording.")
    identity = EventContractId(recording["provider"], PRODUCTION, recording["market_id"])
    if not _MARKET_IDS[identity.provider].fullmatch(identity.market_ticker):
        raise ValueError("Choose a supported event recording.")
    return identity


def _reading(raw, identity):
    """Fully check one reading. Whether its Polymarket book names the reading's tokens is returned for a skip.

    Capture writes a token identity into the reading and into its book. One that
    is missing or not a well-formed identity is damage, not a token mismatch.
    """
    agrees = True
    if identity.provider == "polymarket":
        from krellbot.predictions.polymarket import valid_recorded_identity

        book, market = raw.get("book"), identity.market_ticker
        if not valid_recorded_identity(raw.get("instrument"), market) or (
            isinstance(book, dict) and not valid_recorded_identity(book.get("instrument"), market)
        ):
            raise ValueError("A Polymarket reading or book has no well-formed token identity.")
        if isinstance(book, dict):
            agrees = book["instrument"] == raw["instrument"]
            raw = {**raw, "book": {**book, "instrument": raw["instrument"]}}
    try:
        return _frame(raw, identity).market, agrees
    except _DAMAGED as exc:
        raise ValueError("Choose a supported event recording.") from exc


def bind(recording, mapping, *, decision_ms, as_of_ms):
    """Bind the mapping to the latest contract reading captured by the source time and before the decision.

    A reading that cannot carry a forecast raises Skip with a named reason,
    after every malformed input has raised ValueError. Operators must still
    check their mapping against the bound rules.
    """
    if not isinstance(mapping, dict) or set(mapping) != _MAPPING:
        raise ValueError("Declare the full BTC event mapping.")
    _check(mapping)
    if _integer(as_of_ms) > _integer(decision_ms):
        raise ValueError("A forecast cannot read a later source.")
    identity = _recording(recording)
    venue, market = identity.provider, identity.market_ticker
    rows = _placed(recording["observations"], "captured_at_ms", min(as_of_ms, decision_ms - 1), READINGS)
    readings = [_reading(row, identity) for row in rows]
    # Every input is well formed. Skips from here on.
    if not _known("source", mapping["reference"]):
        raise Skip("unknown_reference")
    if not rows:
        raise Skip("no_contract_observation")
    if len({row["captured_at_ms"] for row in rows}) != len(rows):
        raise Skip("ambiguous_contract_observation")
    if venue == "polymarket":
        try:
            _check_tokens(rows, market)
        except (ValueError, TypeError) as exc:
            raise Skip("outcome_token_mismatch") from exc
        if not all(agrees for _, agrees in readings):
            raise Skip("outcome_token_mismatch")
    latest = max(range(len(rows)), key=lambda i: rows[i]["captured_at_ms"])
    raw, contract = rows[latest], readings[latest][0]
    try:
        # The capture archive stores this digest for the same reading (D-03).
        at, close, rules = _terms({"provider": venue, "market_id": market, "observations": [raw]}, (venue, market))
    except _DAMAGED as exc:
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
    if read_before_open(contract, raw["book"]):
        # The replay refuses such a read (ADR 1163), so `bind` skips it (ADR 1158). Every skip above keeps its place.
        raise Skip("before_open_time")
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


def _contract(contract):
    """A binding in the form ``bind`` returns. Anything else raises ValueError, never TypeError."""
    if not isinstance(contract, dict) or set(contract) != _CONTRACT:
        raise ValueError("Review contract terms for this decision.")
    _check(contract)
    for key in _TIMES:
        _integer(contract[key])
    if (
        not all(isinstance(contract[key], str) for key in (*_TEXT, "contract_sha256"))
        or contract["provider"] not in PROVIDERS
        or contract["source"] not in ("Fixture", PROVIDERS[contract["provider"]] + " public data")
        or not _MARKET_IDS[contract["provider"]].fullmatch(contract["market_id"])
        or contract["as_of_ms"] > contract["decision_ms"]
        or contract["captured_at_ms"] > min(contract["as_of_ms"], contract["decision_ms"] - 1)
        or contract["contract_sha256"] != _digest({k: v for k, v in contract.items() if k != "contract_sha256"})
    ):
        raise ValueError("Review contract terms for this decision.")


def _spot(row, interval):
    """Fully check one spot row at or before the limit. Bars start on their interval, as provider bars do."""
    if set(row) != _ROW or _integer(row["ts_ms"]) % interval:
        raise ValueError("Invalid spot publication.")
    _price(row["close"])
    return row


def forecast(contract, stream, *, decision_ms, as_of_ms):
    """A fixed, intentionally uncalibrated probability probe. The spot proxy never settles the contract.

    Malformed input raises ValueError. Every skip is returned as a record: this never raises Skip.
    """
    _contract(contract)
    if _integer(decision_ms) != contract["decision_ms"] or _integer(as_of_ms) != contract["as_of_ms"]:
        raise ValueError("Review contract terms for this decision.")
    if (
        not isinstance(stream, dict)
        or set(stream) != _STREAM
        or any(stream[k] != contract[k] for k in ("venue", "pair", "timeframe"))
    ):
        raise ValueError("Supply matching spot publication history.")
    interval = TF_MS[contract["timeframe"]]
    rows = [
        _spot(row, interval)
        for row in _placed(stream["candles"], "received_ms", min(as_of_ms, decision_ms - 1), CANDLES)
    ]
    # Every input is well formed. Skips from here on.
    result = {
        "model": MODEL,
        "reference": contract["reference"],
        "cutoff_ms": contract["cutoff_ms"],
        "contract_sha256": contract["contract_sha256"],
        "spot": None,
        "probability_yes": None,
    }
    if not _known("source", contract["reference"]):
        return {**result, "skip_reason": "unknown_reference"}
    if decision_ms >= min(contract["cutoff_ms"], contract["close_ms"]):
        return {**result, "skip_reason": "past_cutoff"}
    # A bar is complete once its interval has ended, as ``drop_forming`` judges it. A row
    # received before then stays provisional: waiting never turns it into a close.
    completed = [row for row in rows if row["ts_ms"] + interval <= row["received_ms"]]
    if not completed:
        return {**result, "skip_reason": "no_available_close"}
    # The newest bar, at its latest revision known then. Identical copies of that row are one row.
    key = max((row["ts_ms"], row["received_ms"]) for row in completed)
    used = [row for row in completed if (row["ts_ms"], row["received_ms"]) == key]
    if any(row != used[0] for row in used):
        return {**result, "skip_reason": "ambiguous_publication"}
    latest = {**used[0], "closed_ms": key[0] + interval}
    if decision_ms - latest["closed_ms"] > interval:
        return {**result, "skip_reason": "stale_close"}
    close, strike = _price(latest["close"]), _price(contract["strike_usd"])
    favorable = close > strike if contract["comparison"] == "above" else close < strike
    probability = "0.50" if close == strike else "0.60" if favorable else "0.40"
    return {**result, "spot": latest, "probability_yes": probability}
