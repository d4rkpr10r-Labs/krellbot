"""Versioned, single-market prediction packs and their paper-run projection."""

from __future__ import annotations

import json
from decimal import Decimal
from functools import lru_cache
from importlib import resources

from jsonschema import Draft202012Validator

_CAPS = ("per_market_capital", "per_run_capital", "max_loss")
RUN_FIELDS = frozenset(
    {
        "run_id",
        "provider",
        "market_id",
        "capital",
        "quantity",
        "minimum_edge",
        "probability_yes",
        "source",
        "as_of_ms",
        "expires_at_ms",
    }
)
_MAX_FORECAST_MS = 30 * 24 * 60 * 60 * 1000


@lru_cache(maxsize=1)
def _validator() -> Draft202012Validator:
    raw = resources.files(__package__).joinpath("schema-event-v1.json").read_text(encoding="utf-8")
    return Draft202012Validator(json.loads(raw))


def check_event(pack: object) -> list[dict[str, str]]:
    """Validate the stored format, including expired forecasts kept for replay.

    Only paths from the closed schema appear in diagnostics. JSON Schema
    messages can quote arbitrary user-supplied properties and values.
    """
    errors = []
    for err in _validator().iter_errors(pack):
        field = ".".join(map(str, err.absolute_path)) or "<root>"
        errors.append({"field": field, "message": f"invalid prediction pack field ({err.validator})"})
    if errors:
        return errors

    def invalid(path: str, reason: str) -> None:
        errors.append({"field": path, "message": reason})

    forecast = pack["forecast"]
    risk = pack["risk"]
    entry = pack.get("entry", {})
    sizing = risk.get("sizing", {})
    for key in ("minutes", "lookback"):
        if key in entry and type(entry[key]) is not int:
            invalid("entry." + key, "use an integer")
    for field, value in (
        ("id", pack["id"]),
        ("market.market_id", pack["market"]["market_id"]),
        ("forecast.source", forecast["source"]),
        ("forecast.input_version", forecast["input_version"]),
    ):
        if not value.isprintable() or not value.strip():
            invalid(field, "use a nonempty printable string")
    start, end = forecast["as_of_ms"], forecast["expires_at_ms"]
    if type(start) is not int or type(end) is not int or not 0 < end - start <= _MAX_FORECAST_MS:
        invalid("forecast.expires_at_ms", "use integer millisecond times with a positive window of at most 30 days")
    for name, value in (
        ("forecast.probability_yes", forecast["probability_yes"]),
        ("minimum_edge", pack["minimum_edge"]),
        *((f"risk.{key}", risk[key]) for key in (*_CAPS, "per_order_contracts")),
        *(
            (f"risk.{key}", risk[key])
            for key in ("category_capital", "daily_loss", "take_profit", "stop_loss")
            if key in risk
        ),
        *((f"risk.sizing.{key}", sizing[key]) for key in ("percent", "fraction") if key in sizing),
        *((f"entry.{key}", entry[key]) for key in ("max_price", "drop") if key in entry),
    ):
        if not value.isprintable():
            invalid(name, "use an unsigned fixed-point decimal string")
            continue
        amount = Decimal(value)
        if name == "forecast.probability_yes":
            if amount > 1:
                invalid(name, "probability must be at most one")
        elif name == "minimum_edge":
            if amount >= 1:
                invalid(name, "minimum edge must be less than one")
        elif name in ("entry.max_price", "entry.drop", "risk.take_profit", "risk.stop_loss"):
            if not 0 < amount < 1:
                invalid(name, "use a price strictly between zero and one")
        elif name == "risk.sizing.percent":
            if not 0 < amount <= 100:
                invalid(name, "use a positive percentage up to 100")
        elif name == "risk.sizing.fraction":
            if not 0 < amount <= 1:
                invalid(name, "use a positive Kelly fraction up to one")
        elif not 0 < amount <= 1_000_000:
            invalid(name, "limit must be positive and at most 1,000,000")
        elif name == "risk.per_order_contracts" and amount % Decimal("0.01"):
            invalid(name, "order size must be a multiple of 0.01 contracts")
    if "take_profit" in risk and "stop_loss" in risk and Decimal(risk["take_profit"]) <= Decimal(risk["stop_loss"]):
        invalid("risk.take_profit", "take profit must exceed stop loss")
    return errors


def _require_valid(pack: dict) -> None:
    errors = check_event(pack)
    if errors:
        first = errors[0]
        raise ValueError(f"{first['field']}: {first['message']}")


def pack_from_run(config: dict) -> dict:
    """Encode the simple workstation form; one budget bounds all exposure."""
    if not isinstance(config, dict) or set(config) != RUN_FIELDS:
        raise ValueError("supply exactly the required prediction run fields")
    pack = {
        "schema_version": 2,
        "asset_class": "event_contract",
        "id": config["run_id"],
        "market": {"provider": config["provider"], "market_id": config["market_id"]},
        "forecast": {
            "input_version": "manual-v1",
            **{k: config[k] for k in ("probability_yes", "source", "as_of_ms", "expires_at_ms")},
        },
        "minimum_edge": config["minimum_edge"],
        "leg_policy": "best_edge",
        "risk": {
            "per_order_contracts": config["quantity"],
            **dict.fromkeys(_CAPS, config["capital"]),
            "max_open_markets": 1,
        },
    }
    _require_valid(pack)
    return pack


def run_from_pack(pack: dict) -> dict:
    """Project a validated pack to run inputs using the tightest capital cap."""
    _require_valid(pack)
    risk = pack["risk"]
    forecast = pack["forecast"]
    return {
        "run_id": pack["id"],
        **pack["market"],
        "capital": min((risk[key] for key in _CAPS), key=Decimal),
        "quantity": risk["per_order_contracts"],
        "minimum_edge": pack["minimum_edge"],
        **{k: forecast[k] for k in ("probability_yes", "source", "as_of_ms", "expires_at_ms")},
    }
