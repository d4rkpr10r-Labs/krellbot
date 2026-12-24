"""Canonical v1 experiments. Parsing and schema checks never arm or run a strategy."""

from __future__ import annotations

import hashlib
import itertools
import json
import sys
from decimal import Decimal
from pathlib import Path

from jsonschema import Draft202012Validator, validators

from krellbot import __version__
from krellbot.data.candles import TF_MS
from krellbot.domain.event_prices import exact
from krellbot.pack import lint
from krellbot.pack.event_contract import check_event, run_from_pack
from krellbot.pack.formats import pack_format
from krellbot.research.holdout import HoldoutOverlap, assert_disjoint

FORMAT = "krellbot.experiment.v1"
MAX_BYTES = 64 * 1024 * 1024
MAX_STEPS = 100_000


def dependency_digest(module: Path = Path(__file__)) -> str:
    """Hash the lock shipped with this build, or the editable project's checked-out lock."""
    directory = module.resolve().parent
    lock = directory / "uv.lock"
    if directory.parent.parent.name == "src" and not lock.is_file():
        lock = directory.parent.parent.parent / "uv.lock"
    try:
        data = lock.read_bytes()
    except OSError:
        raise ValueError("Experiment dependency lock unavailable.") from None
    if not data:
        raise ValueError("Empty experiment dependency lock.")
    return hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()


def _object(**properties):
    return {"type": "object", "additionalProperties": False, "properties": properties, "required": list(properties)}


def _text(pattern, size=128):
    return {"type": "string", "pattern": "^(?:" + pattern + r")(?![\s\S])", "maxLength": size}


def _integer(maximum, minimum=0):
    return {"type": "integer", "minimum": minimum, "maximum": maximum}


def _optional(kind):
    return {"anyOf": [kind, {"type": "null"}]}


_hash = _text("[0-9a-f]{64}", 64)
_code = _text("[a-z][a-z0-9_]*")
_market = _text("[A-Za-z0-9][A-Za-z0-9._:-]*")
_ms = _integer(253402300799999)
_amount = _text(r"(?:0|[1-9][0-9]{0,35})(?:\.[0-9]{1,60})?")
_queue = _object(queue_ahead=_text(r"(?:0|[1-9][0-9]{0,6})(?:\.[0-9]{1,2})?"), latency_ms=_integer(60000))
_spot = _object(
    fill_model={"const": "next_open"},
    # The value research cost receipts record (`application.research.FEE_MODEL`).
    fee_model={"const": "taker, per side"},
    fee_bps=_integer(10000),
    slippage_bps=_integer(10000),
    slippage_mult=_amount,
)
_event = _object(
    fill_model={"enum": ["prediction-paper-ioc-v1", "prediction-paper-queue-v1"]},
    fee_model={"enum": ["kalshi-fees-2026-11-30", "kalshi-fees-2026-12-13", "polymarket-usdc-taker-v1", "unknown"]},
    execution=_optional(_queue),
)
_fill = _object(
    side={"enum": ["buy", "sell", "buy_yes", "buy_no"]},
    quantity=_amount,
    price=_amount,
    fee=_amount,
    is_stop={"type": "boolean"},
)
_step = _object(
    at_ms=_ms,
    status=_code,
    reason=_code,
    intent=_optional(_code),
    limit=_optional(_amount),
    requested=_optional(_amount),
    stop=_optional(_amount),
    fills={"type": "array", "items": _fill, "maxItems": 50},
    cash=_amount,
    quantity=_amount,
    fees=_amount,
    payout=_amount,
)
SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    **_object(
        format={"const": FORMAT},
        engine=_object(version=_text(r"[0-9]+\.[0-9]+\.[0-9]+"), python=_text(r"[0-9]+\.[0-9]+"), uv_lock_sha256=_hash),
        pack={"type": "object"},
        pack_sha256=_hash,
        input=_object(
            kind={"enum": ["spot", "event_contract"]},
            provider=_market,
            market_id=_market,
            timeframe=_optional({"enum": sorted(TF_MS)}),
            sha256=_hash,
            first_ms=_ms,
            last_ms=_ms,
            count=_integer(MAX_STEPS, 1),
        ),
        costs={"oneOf": [_spot, _event]},
        initial_state=_object(cash=_amount, quantity={"const": "0"}, fees={"const": "0"}, pending={"const": False}),
        holdout=_optional(_object(from_ms=_ms, to_ms=_ms, lock_sha256=_hash)),
        sequence={"type": "array", "minItems": 1, "maxItems": MAX_STEPS, "items": _step},
        sequence_sha256=_hash,
        ledger_sha256=_hash,
        manifest_sha256=_hash,
    ),
}
_type_checker = Draft202012Validator.TYPE_CHECKER.redefine("integer", lambda _, v: type(v) is int)
_validator = validators.extend(Draft202012Validator, type_checker=_type_checker)(SCHEMA)


def canonical(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


@exact
def _slippage_below_price(model):
    """Computed in the private exact context, so the caller's Decimal settings cannot round it."""
    return Decimal(model["slippage_mult"]) * model["slippage_bps"] < 10000


def _check_model(body):
    pack, window, model = body["pack"], body["input"], body["costs"]
    kind = window["kind"]
    sides = {"buy", "sell"} if kind == "spot" else {"buy_yes", "buy_no"}
    if any(fill["side"] not in sides for row in body["sequence"] for fill in row["fills"]):
        raise ValueError("Invalid experiment fill side.")
    if type(pack.get("schema_version")) is not int or pack_format(pack) != kind or len(canonical(pack)) > 256 * 1024:
        raise ValueError("Invalid experiment pack.")
    try:
        # Lone surrogates survive ASCII escapes, but no UTF-8 reader or pack import accepts them.
        json.dumps(pack, ensure_ascii=False).encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError("Invalid experiment pack text.") from None
    if kind == "spot":
        market = {"venue": window["provider"], "pair": window["market_id"]}
        if lint.check(pack) or market not in pack["markets"] or model["fill_model"] != "next_open":
            raise ValueError("Invalid spot experiment.")
        if window["timeframe"] is None:
            raise ValueError("Invalid spot experiment.")
        if not _slippage_below_price(model):
            raise ValueError("Invalid experiment slippage.")
    else:
        market = {"provider": window["provider"], "market_id": window["market_id"]}
        if check_event(pack) or market != pack["market"] or window["timeframe"] or not 2 <= window["count"] <= 10000:
            raise ValueError("Invalid event experiment.")
        if Decimal(run_from_pack(pack)["capital"]) != Decimal(body["initial_state"]["cash"]):
            raise ValueError("Invalid experiment funding.")
        poly = window["provider"] == "polymarket"
        if "execution" not in model or (model["fee_model"] == "polymarket-usdc-taker-v1") != poly:
            raise ValueError("Invalid experiment fee model.")
        queue = model["execution"]
        if bool(queue) != (model["fill_model"] == "prediction-paper-queue-v1") or (
            queue and Decimal(queue["queue_ahead"]) > 1000000
        ):
            raise ValueError("Invalid experiment execution.")
    if (lock := body["holdout"]) is not None:
        if kind != "spot" or lock["to_ms"] < lock["from_ms"]:
            raise ValueError("Invalid experiment holdout.")
        try:
            # Research's own rule: closed bounds, so one shared bar is overlap.
            assert_disjoint(window["first_ms"], window["last_ms"], lock["from_ms"], lock["to_ms"])
        except HoldoutOverlap:
            raise ValueError("Invalid experiment holdout.") from None


def validate(body):
    """Raise ValueError, and only ValueError, unless ``body`` is a sealed v1 experiment."""
    try:
        _validate(body)
    except (RecursionError, TypeError, KeyError, IndexError, AttributeError, ArithmeticError) as exc:
        raise ValueError("Invalid experiment document.") from exc


def _validate(body):
    if not _validator.is_valid(body):
        raise ValueError("Invalid experiment schema.")
    _check_model(body)
    window, rows = body["input"], body["sequence"]
    times = [row["at_ms"] for row in rows]
    if (
        len(times) != window["count"]
        or times[0] != window["first_ms"]
        or times[-1] != window["last_ms"]
        or any(a >= b for a, b in itertools.pairwise(times))
        or not 0 < Decimal(body["initial_state"]["cash"]) <= Decimal("1e20")
    ):
        raise ValueError("Invalid experiment window or balance.")
    if body["pack_sha256"] != digest(body["pack"]):
        raise ValueError("Experiment pack hash mismatch.")
    if body["sequence_sha256"] != digest(rows):
        raise ValueError("Experiment sequence hash mismatch.")
    if body["manifest_sha256"] != digest({k: v for k, v in body.items() if k != "manifest_sha256"}):
        raise ValueError("Experiment manifest hash mismatch.")


def encode(body):
    validate(body)
    raw = canonical(body)
    if len(raw) > MAX_BYTES:
        raise ValueError("Experiment too large.")
    return raw


def _unique(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("Duplicate experiment property.")
    return data


def decode(raw: bytes):
    if not isinstance(raw, bytes) or len(raw) > MAX_BYTES:
        raise ValueError("Invalid experiment bytes.")
    try:
        body = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
        encode(body)
    except (RecursionError, TypeError, KeyError, ArithmeticError, ValueError, OverflowError) as exc:
        raise ValueError("Invalid experiment document.") from exc
    return body


def build(
    *,
    pack,
    provider,
    market_id,
    input_sha256,
    starting_cash,
    costs,
    sequence,
    ledger_sha256,
    timeframe=None,
    holdout=None,
):
    """Bind inputs, settings and ordered evidence without retaining the caller's mutable references.

    A spot run names the timeframe it ran on, which can differ from the pack's. An event run names none.
    """
    if not isinstance(sequence, list) or not sequence:
        raise ValueError("Missing experiment sequence.")
    try:
        body = {
            "format": FORMAT,
            "engine": {
                "version": __version__,
                "python": f"{sys.version_info.major}.{sys.version_info.minor}",
                "uv_lock_sha256": dependency_digest(),
            },
            "pack": pack,
            "pack_sha256": digest(pack),
            "input": {
                "kind": pack_format(pack),
                "provider": provider,
                "market_id": market_id,
                "timeframe": timeframe,
                "sha256": input_sha256,
                "count": len(sequence),
                "first_ms": sequence[0]["at_ms"],
                "last_ms": sequence[-1]["at_ms"],
            },
            "costs": costs,
            "initial_state": {"cash": starting_cash, "quantity": "0", "fees": "0", "pending": False},
            "holdout": holdout,
            "sequence": sequence,
            "sequence_sha256": digest(sequence),
            "ledger_sha256": ledger_sha256,
        }
        body["manifest_sha256"] = digest(body)
    except (RecursionError, TypeError, KeyError) as exc:
        raise ValueError("Invalid experiment inputs.") from exc
    return json.loads(encode(body))
