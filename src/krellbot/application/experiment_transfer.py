"""Share a v1 experiment as a draft without its private inputs, and reattach them by digest (ADR 0953).

Research's experiment panel calls it through `krellbot.api.experiments`. No run or command does. A draft is
the sealed experiment without its pack, provider, market or input data. Only their digests link the draft to
them. One exception carries the shipped synthetic rehearsal pack and its 50 bars, when both match their pinned
digests.

Reading a draft never runs a strategy, reads a path, writes to a home, uses the network or arms anything.
Reattaching needs the exact pack and input the draft names by digest, then passes the manifest's full
checks. Verification stays a separate step, `experiment_verifier.verify`, which meets the receiving
home's holdout lock. Malformed input raises ValueError with fixed words.
"""

from __future__ import annotations

import itertools
import json
from copy import deepcopy
from importlib import resources

from krellbot.application.experiment_verifier import CANDLES_FORMAT
from krellbot.research import experiment_manifest as manifest

FORMAT = "krellbot.experiment-transfer.v1"
# The shipped rehearsal pack and its 50 synthetic hourly bars, the only inputs a draft may carry.
SAMPLE_SHA256 = (
    "1e3ffc957c892a4ce1d39c924cb9ca6857b2ccb1327e71601f75b0047e353710",
    "87dfe8c786fa09e7f76e263081bbd29a2a06e8ba04004af96f34d38ea49f3fee",
)
_KEYS = {"format", "draft", "example", "transfer_sha256"}
# The input fields a draft leaves out. The pack goes too.
_DETACHED = ("provider", "market_id")
# A draft nests six deep at most: document, draft, sequence, step, fills, fill.
_MAX_DEPTH = 6
# Its longest integer is a time in milliseconds, 15 digits.
_MAX_DIGITS = 15
# The nesting count reads this much at a time.
_CHUNK = 1 << 16
_STEPS = bytes.maketrans(b"[{]}", b"\x01\x01\xff\xff")
_OTHER = bytes(byte for byte in range(256) if byte not in b"[{]}")


# No arbitrary text can leave in the ordinal evidence. A new reason needs a reviewed code.
_STATUS = [
    "observed",
    "filled",
    "waiting",
    "holding",
    "refused",
    "no_trade",
    "partial",
    "cancelled",
    "unresolved",
    "pending",
    "settled",
    "locked",
    "unfunded",
    "needs_reconcile",
]
_REASONS = [
    "entry",
    "exit",
    "warmup",
    "flat",
    "awaiting_post_intent_book",
    "awaiting_simulated_latency",
    "observe_position",
    "forecast_exceeds_estimated_cost",
    "no_affordable_positive_edge",
    "forecast_expired",
    "invalid_prediction_pack",
    "market_identity_mismatch",
    "stale_market",
    "stale_book",
    "native_book_required",
    "no_recorded_book",
    "off_grid_limit",
    "no_conservative_price_limit",
    "fee_schedule_unavailable",
    "fee_schedule_expired",
    "crossed_book",
    "empty_book",
    "invalid_market_data",
    "invalid_book",
    "off_grid_depth",
    "not_open",
    "before_open_time",
    "past_close_time",
    "unsupported_payoff",
    "combination_market",
    "settlement_bounds_unsupported",
    "fresh_post_intent_book_required",
    "invalid_quantity",
    "invalid_buy_estimate",
    "insufficient_available_cash",
    "market_observation_superseded",
    "book_observation_superseded",
    "native_book_and_fee_schedule_required",
    "invalid_observation_time",
    "allocation_not_funded",
    "book_identity_mismatch",
    "entries_disarmed",
    "entries_paused",
    "future_settlement",
    "insufficient_owned_contracts",
    "intent_id_conflict",
    "interrupted_tick",
    "kill_switch_engaged",
    "market_has_reserved_order",
    "market_held_by_another_run",
    "market_identity_unverified",
    "market_owned_by_another_strategy",
    "open_with_outcome",
    "other_leg_held",
    "paper_mark_unavailable",
    "previous_order_needs_reconciliation",
    "recording_market_mismatch",
    "reservation_invariant",
    "settlement_unit_mismatch",
    "strategy_settlement_unresolved",
    "token_mapping_changed",
    "unsupported_scenario_intent",
]


def _schema():
    body = deepcopy(manifest.SCHEMA)
    del body["properties"]["pack"]
    body["required"].remove("pack")
    window = body["properties"]["input"]
    for field in _DETACHED:
        del window["properties"][field]
        window["required"].remove(field)
    step = body["properties"]["sequence"]["items"]["properties"]
    step.update(
        status={"enum": _STATUS},
        reason={"enum": _REASONS},
        intent={"enum": [None, "buy", "sell", "buy_yes", "buy_no"]},
    )
    return body


# The manifest's own validator class, whose integers are never floats or booleans.
_DRAFT = type(manifest._validator)(_schema())


def sample():
    """The shipped rehearsal pack and its candles as the verifier reads them, or ValueError if either changed."""
    folder = resources.files("krellbot.application.rehearsal_resources")
    try:
        pack = json.loads(folder.joinpath("rehearsal_pack.json").read_bytes().decode("utf-8"))
        source = json.loads(folder.joinpath("candles.json").read_bytes().decode("utf-8"))
        data = {"format": CANDLES_FORMAT, **{key: source[key] for key in ("venue", "pair", "timeframe", "candles")}}
        found = (manifest.digest(pack), manifest.digest(data))
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        found = None
    if found != SAMPLE_SHA256:
        raise ValueError("Unrecognized sample resources.")
    return pack, data


def _depth(raw):
    """The deepest nesting outside strings, counted before parsing. It stops once it passes the limit.

    Escapes go first, so every quote left opens or closes a string. Removing them copies the input only
    when it has some. The count then runs chunk by chunk, carrying the depth and whether a string is
    open, so it holds one chunk's pieces at a time. Past the first byte a parser would refuse, the count
    can differ from a parser's, but a parser stops there.
    """
    text = raw.replace(b"\\\\", b"").replace(b'\\"', b"")
    depth = peak = 0
    inside = False
    for start in range(0, len(text), _CHUNK):
        parts = text[start : start + _CHUNK].split(b'"')
        steps = b"".join(parts[int(inside) :: 2]).translate(_STEPS, _OTHER)
        # An odd number of quotes opens or closes a string across the chunk's end.
        inside ^= len(parts) % 2 == 0
        peak = max(peak, max(itertools.accumulate(memoryview(steps).cast("b"), initial=depth)))
        depth += steps.count(1) - steps.count(255)
        if peak > _MAX_DEPTH:
            break
    return peak


def _number(_text):
    raise ValueError("Unsupported number.")


def _integer(text):
    if len(text.lstrip("-")) > _MAX_DIGITS:
        raise ValueError("Unsupported number.")
    return int(text)


def _parse(raw):
    """Bounded UTF-8 JSON: sized, counted and measured first, then unique keys and short integers only."""
    if (
        not isinstance(raw, bytes)
        or len(raw) > manifest.MAX_BYTES
        or raw.count(b"{") + raw.count(b"[") > manifest._MAX_CONTAINERS
        or _depth(raw) > _MAX_DEPTH
    ):
        raise ValueError("Invalid experiment draft bytes.")
    try:
        return json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=manifest._unique,
            parse_constant=_number,
            parse_float=_number,
            parse_int=_integer,
        )
    except (RecursionError, ValueError):
        raise ValueError("Invalid experiment draft.") from None


def _check(draft):
    """What a draft can show without its pack: the manifest's schema and sizes, ordered steps, their digest."""
    try:
        manifest._sized(draft)
        valid = _DRAFT.is_valid(draft)
    except (TypeError, KeyError, AttributeError, ValueError):
        valid = False
    if not valid:
        raise ValueError("Invalid experiment draft.")
    rows, window = draft["sequence"], draft["input"]
    if (
        rows[0]["at_ms"] != window["first_ms"]
        or rows[-1]["at_ms"] != window["last_ms"]
        or any(a["at_ms"] >= b["at_ms"] for a, b in itertools.pairwise(rows))
    ):
        raise ValueError("Invalid experiment draft window.")
    if draft["sequence_sha256"] != manifest.digest(rows):
        raise ValueError("Experiment draft hash mismatch.")


def _read(raw):
    doc = _parse(raw)
    if not isinstance(doc, dict) or set(doc) != _KEYS or doc["format"] != FORMAT:
        raise ValueError("Invalid experiment draft.")
    if doc["transfer_sha256"] != manifest.digest({key: doc[key] for key in _KEYS - {"transfer_sha256"}}):
        raise ValueError("Experiment draft hash mismatch.")
    draft, example = doc["draft"], doc["example"]
    _check(draft)
    if example is not None and (
        (draft["pack_sha256"], draft["input"]["sha256"]) != SAMPLE_SHA256
        or not isinstance(example, dict)
        or set(example) != {"pack", "data"}
        or (manifest.digest(example["pack"]), manifest.digest(example["data"])) != SAMPLE_SHA256
    ):
        raise ValueError("Unrecognized embedded example.")
    return draft, example


def export(body):
    """The draft of a sealed experiment, as canonical bytes. Only the shipped rehearsal travels with it."""
    manifest.encode(body)
    draft = {key: value for key, value in body.items() if key != "pack"}
    draft["input"] = {key: value for key, value in body["input"].items() if key not in _DETACHED}
    example = None
    if (body["pack_sha256"], body["input"]["sha256"]) == SAMPLE_SHA256:
        pack, data = sample()
        example = {"pack": pack, "data": data}
    doc = {"format": FORMAT, "draft": draft, "example": example}
    raw = manifest.canonical({**doc, "transfer_sha256": manifest.digest(doc)})
    # A draft the reader would refuse is never returned.
    _read(raw)
    return raw


def inspect(raw):
    """What an untrusted draft claims: its kind, step count and digests. Nothing runs and nothing is written."""
    draft, example = _read(raw)
    return {
        "status": "draft",
        "embedded": example is not None,
        "kind": draft["input"]["kind"],
        "count": draft["input"]["count"],
        "input_sha256": draft["input"]["sha256"],
        "pack_sha256": draft["pack_sha256"],
    }


def _digest(value):
    try:
        return manifest.digest(value)
    except (TypeError, ValueError, RecursionError):
        raise ValueError("Choose the original pack and input data.") from None


def attach(raw, *, pack=None, data=None):
    """The original sealed experiment and its input, from the pack and data the draft names by digest.

    A draft that carries the rehearsal takes no attachment. The result has passed the manifest's full
    checks, and `experiment_verifier.verify` can rerun it. Raises ValueError otherwise.
    """
    draft, example = _read(raw)
    if example is not None:
        if pack is not None or data is not None:
            raise ValueError("Use the embedded example without extra attachments.")
        pack, data = example["pack"], example["data"]
    if not isinstance(pack, dict) or not isinstance(data, dict):
        raise ValueError("Choose the original pack and input data.")  # noqa: TRY004 - malformed input is a ValueError
    if _digest(pack) != draft["pack_sha256"] or _digest(data) != draft["input"]["sha256"]:
        raise ValueError("The original pack or data hash does not match.")
    venue, market = ("venue", "pair") if draft["input"]["kind"] == "spot" else ("provider", "market_id")
    window = {**draft["input"], "provider": data.get(venue), "market_id": data.get(market)}
    return manifest.decode(manifest.canonical({**draft, "pack": pack, "input": window})), data
