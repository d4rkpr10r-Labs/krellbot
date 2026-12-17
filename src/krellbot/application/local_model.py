"""A bounded, local Beta-Bernoulli base rate. Never issues paper instructions."""

from __future__ import annotations

import hashlib
import json
from decimal import Decimal, localcontext

from krellbot.application.forecasts import ForecastRegistry, _valid
from krellbot.domain.replay_arithmetic import replay_context

SOURCE = "Local Beta-Bernoulli v1"
_INPUTS = {"provider", "market_id", "as_of_ms", "expires_at_ms", "yes", "total"}


def evaluate(registry: ForecastRegistry, body: dict) -> dict:
    if not isinstance(body, dict) or body.keys() not in ({"inputs"}, {"inputs", "confirm"}):
        raise ValueError("Expected counts or confirmation.")
    inputs = body["inputs"]
    if not isinstance(inputs, dict) or inputs.keys() != _INPUTS:
        raise ValueError("Expected model inputs.")
    yes, total = inputs["yes"], inputs["total"]
    if type(yes) is not int or type(total) is not int or not 0 <= yes <= total or not 1 <= total <= 1_000_000:
        raise ValueError("Invalid evidence counts.")
    # Uniform Beta(1, 1) prior. Pin rounding independently of the calling thread.
    with localcontext(replay_context()) as context:
        context.prec = 40
        estimate = format(Decimal(yes + 1) / (total + 2), ".12f")
    forecast = {
        **{key: inputs[key] for key in _INPUTS - {"yes", "total"}},
        "horizon": "resolution",
        "probability_yes": estimate,
        "source": SOURCE,
        "input_version": f"operator-counts-v1/{yes}/{total}",
    }
    if not _valid(forecast, registry.clock()):
        raise ValueError("Invalid or expired model forecast.")
    serialized = json.dumps(forecast, sort_keys=True, separators=(",", ":")).encode()
    digest = hashlib.sha256(serialized).hexdigest()
    if "confirm" not in body:
        return {"forecast": forecast, "sha256": digest}
    if body["confirm"] != digest:
        raise ValueError("Review the revised forecast.")
    return {"registered": registry.declare(forecast, require_unlocked=True, model_review_sha256=digest)}
