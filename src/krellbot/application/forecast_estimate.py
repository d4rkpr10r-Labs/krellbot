"""A YES probability worked out locally from counts of comparable resolved cases.

The person types how many comparable cases resolved, how many of them resolved YES, and where the
counts come from. The counts are their own claim: nothing here checks them. The estimate starts
from a uniform prior, as if one YES and one NO had already been seen (Laplace's rule of
succession), so it is never 0 or 1:

    probability_yes = (yes + 1) / (cases + 2), rounded half to even at 12 decimal places.

Only integers are used, so no Decimal or float setting of the caller can change the answer.

A preview answers the forecast and a digest of it and writes nothing. A confirmation sends the same
inputs with that digest. The forecast is worked out again from the inputs and declared through the
forecast registry, with every refusal a typed declaration gets, only while the digest still matches.
Nothing here reads a provider, places or prepares an order, or starts a paper run.
"""

from __future__ import annotations

import hashlib
import json
import re

from krellbot.application.forecasts import ForecastRegistry, _valid

# The method's version. A registered forecast names it with its counts in `input_version`.
METHOD = "past-outcomes-v1"
PLACES = 12
MAX_CASES = 1_000_000
# As long as an armed run's forecast source may be.
MAX_SOURCE = 200
INPUTS = frozenset({"provider", "market_id", "cases", "yes", "source", "as_of_ms", "expires_at_ms"})
_DIGEST = re.compile("[0-9a-f]{64}")


class EstimateChanged(ValueError):
    """The confirmed digest is not the digest of the forecast its inputs give now."""


def probability(yes: int, cases: int) -> str:
    """(yes + 1) / (cases + 2) as a plain decimal, rounded half to even at PLACES places."""
    whole, rest = divmod((yes + 1) * 10**PLACES, cases + 2)
    if 2 * rest > cases + 2 or (2 * rest == cases + 2 and whole % 2):
        whole += 1
    return f"0.{whole:0{PLACES}d}"


def forecast(inputs, now: int) -> dict:
    """The forecast these inputs give at ``now``. ValueError, before anything is written, if there is none."""
    if not isinstance(inputs, dict) or inputs.keys() != INPUTS:
        raise ValueError("Invalid estimate inputs.")
    cases, yes, source = inputs["cases"], inputs["yes"], inputs["source"]
    if type(cases) is not int or type(yes) is not int or not 1 <= cases <= MAX_CASES or not 0 <= yes <= cases:
        raise ValueError("Invalid estimate counts.")
    if not isinstance(source, str) or len(source) > MAX_SOURCE:
        raise ValueError("Invalid estimate source.")
    item = {
        "provider": inputs["provider"],
        "market_id": inputs["market_id"],
        "horizon": "resolution",
        "probability_yes": probability(yes, cases),
        "source": source,
        "input_version": f"{METHOD}/{yes}-of-{cases}",
        "as_of_ms": inputs["as_of_ms"],
        "expires_at_ms": inputs["expires_at_ms"],
    }
    # The registry's own declaration rules: the contract, a printable source and the time window.
    if not _valid(item, now):
        raise ValueError("Invalid estimate.")
    return item


def digest(item: dict) -> str:
    return hashlib.sha256(json.dumps(item, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def estimate(registry: ForecastRegistry, body) -> dict:
    """``{"inputs"}`` previews the forecast. ``{"inputs", "confirm"}`` declares it if ``confirm`` is its digest."""
    if not isinstance(body, dict) or set(body) not in ({"inputs"}, {"inputs", "confirm"}):
        raise ValueError("Invalid estimate request.")
    item = forecast(body["inputs"], registry.clock())
    shown = digest(item)
    if "confirm" not in body:
        return {"forecast": item, "sha256": shown}
    confirm = body["confirm"]
    if not isinstance(confirm, str) or not _DIGEST.fullmatch(confirm):
        raise ValueError("Invalid estimate confirmation.")
    if confirm != shown:
        raise EstimateChanged("The estimate changed after review.")
    # The registry checks the declaration again at its own time, so one that expired since the review is refused.
    return {"registered": registry.declare(item)}
