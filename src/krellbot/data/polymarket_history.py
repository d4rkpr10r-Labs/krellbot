"""Bounded YES-token price samples for charts, never paper execution evidence."""

import re
import time
from decimal import Decimal
from urllib.parse import urlencode

from krellbot.domain.event_prices import decimal_text, parse_fixed_point
from krellbot.predictions.polymarket import CLOB, PolymarketPublic
from krellbot.predictions.public_http import FixtureTransport, PredictionReadError, PublicPredictionTransport


def read_history(home, market_id, params, *, offline, transport=None):
    if (
        not re.fullmatch(r"[1-9][0-9]{0,19}", market_id)
        or set(params) != {"provider", "resource", "start_ts", "end_ts"}
        or params["provider"] != "polymarket"
        or params["resource"] != "prices"
        or not all(re.fullmatch(r"[0-9]{1,10}", params[k]) for k in ("start_ts", "end_ts"))
    ):
        raise PredictionReadError(400, "invalid_history_request", "Choose a valid prediction market.")
    start, end = int(params["start_ts"]), int(params["end_ts"])
    if not start < end <= int(time.time()) or end - start > 7 * 86400:
        raise PredictionReadError(400, "invalid_history_request", "Choose a range of up to seven days.")

    if offline:
        transport = FixtureTransport(home, "polymarket")
    elif transport is None:
        transport = PublicPredictionTransport("polymarket")

    # The CLOB "market" parameter is an outcome token, not a Gamma market ID.
    # Derive it from the verified binary identity, including reversed label order.
    fidelity = 5 if end - start <= 86400 else 60
    try:
        token = PolymarketPublic(transport).get_market(market_id)["yes_asset_id"]
        query = urlencode({"market": token, "startTs": start, "endTs": end, "fidelity": fidelity})
        history = transport.get_json(f"{CLOB}/prices-history?{query}")["history"]
        if not isinstance(history, list) or len(history) > 1500:
            raise ValueError
        samples = {}
        for sample in history:
            at, value = sample["t"], sample["p"]
            if type(at) is not int or not isinstance(value, (Decimal, str, int)):
                raise ValueError
            price = parse_fixed_point("YES price", str(value), max_places=12)
            if not 0 <= price <= 1:
                raise ValueError
            if start <= at <= end and samples.setdefault(at, price) != price:
                raise ValueError
    except (TypeError, ValueError, KeyError, ArithmeticError, RecursionError) as exc:
        raise PredictionReadError(502, "prediction_bad_response", "Invalid price history.") from exc
    return {
        "provider": "polymarket",
        "market_id": market_id,
        "origin": "Fixture" if offline else "Public",
        "resource": "prices",
        "period_minutes": fidelity,
        "start_ts": start,
        "end_ts": end,
        "rows": [{"at_ms": at * 1000, "yes_price": decimal_text(price)} for at, price in sorted(samples.items())],
    }
