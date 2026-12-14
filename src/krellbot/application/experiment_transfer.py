"""Privacy boundary for portable draft experiments. No path lookup or strategy execution."""

from __future__ import annotations

import itertools
import json
from copy import deepcopy
from importlib import resources

from krellbot.research import experiment_manifest as manifest

FORMAT = "krellbot.experiment-transfer.v1"
_SAMPLE = (
    "1e3ffc957c892a4ce1d39c924cb9ca6857b2ccb1327e71601f75b0047e353710",
    "87dfe8c786fa09e7f76e263081bbd29a2a06e8ba04004af96f34d38ea49f3fee",
)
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
]


def _schema():
    body = deepcopy(manifest.SCHEMA)
    for parent, field in (
        (body, "pack"),
        (body["properties"]["input"], "provider"),
        (body["properties"]["input"], "market_id"),
    ):
        del parent["properties"][field]
        parent["required"].remove(field)
    row = body["properties"]["sequence"]["items"]["properties"]
    row.update(
        status={"enum": _STATUS},
        reason={"enum": _REASONS},
        intent={"enum": [None, "buy", "sell", "buy_yes", "buy_no"]},
    )
    return body


_DRAFT = type(manifest._validator)(_schema())


def sample():
    """The only redistributable input pair in v1, from the bundled synthetic rehearsal."""
    folder = resources.files("krellbot.application.rehearsal_resources")
    pack = json.loads(folder.joinpath("rehearsal_pack.json").read_bytes())
    source = json.loads(folder.joinpath("candles.json").read_bytes())
    data = {"format": "krellbot.candles.v1", **{k: source[k] for k in ("venue", "pair", "timeframe", "candles")}}
    if (manifest.digest(pack), manifest.digest(data)) != _SAMPLE:
        raise ValueError("Unrecognized sample resources.")
    return pack, data


def _check_draft(body):
    if not _DRAFT.is_valid(body) or body["sequence_sha256"] != manifest.digest(body["sequence"]):
        raise ValueError("Invalid experiment draft.")
    rows, window = body["sequence"], body["input"]
    if (
        len(rows) != window["count"]
        or rows[0]["at_ms"] != window["first_ms"]
        or rows[-1]["at_ms"] != window["last_ms"]
        or any(a["at_ms"] >= b["at_ms"] for a, b in itertools.pairwise(rows))
    ):
        raise ValueError("Invalid draft range.")


def export(body):
    """Always detach local text and inputs. Only embed the bundled, pinned synthetic pair."""
    manifest.validate(body)
    draft = {k: v for k, v in body.items() if k != "pack"}
    draft["input"] = {k: v for k, v in body["input"].items() if k not in ("provider", "market_id")}
    _check_draft(draft)
    example = None
    if (body["pack_sha256"], body["input"]["sha256"]) == _SAMPLE:
        pack, data = sample()
        example = {"pack": pack, "data": data}
    doc = {"format": FORMAT, "draft": draft, "example": example}
    doc["transfer_sha256"] = manifest.digest(doc)
    raw = manifest.canonical(doc)
    if len(raw) > manifest.MAX_BYTES:
        raise ValueError("Experiment too large.")
    return raw


def _read(raw):
    try:
        if not isinstance(raw, bytes) or len(raw) > manifest.MAX_BYTES:
            raise ValueError
        doc = json.loads(raw.decode("utf-8"), object_pairs_hook=manifest._unique)
        if not isinstance(doc, dict) or set(doc) != {"format", "draft", "example", "transfer_sha256"}:
            raise ValueError
        if doc["format"] != FORMAT or doc.pop("transfer_sha256") != manifest.digest(doc):
            raise ValueError
        draft, example = doc["draft"], doc["example"]
        _check_draft(draft)
        if example is not None:
            if not isinstance(example, dict) or set(example) != {"pack", "data"}:
                raise ValueError
            if (manifest.digest(example["pack"]), manifest.digest(example["data"])) != _SAMPLE:
                raise ValueError
            if (draft["pack_sha256"], draft["input"]["sha256"]) != _SAMPLE:
                raise ValueError
        return draft, example
    except (TypeError, KeyError, ArithmeticError, ValueError, RecursionError):
        raise ValueError("Invalid experiment transfer.") from None


def inspect(raw):
    """Read inert, untrusted identifiers only. This command cannot perform a verification."""
    draft, example = _read(raw)
    return {
        "status": "draft",
        "embedded": example is not None,
        "kind": draft["input"]["kind"],
        "count": draft["input"]["count"],
        "sequence_sha256": draft["sequence_sha256"],
        "ledger_sha256": draft["ledger_sha256"],
        "input_sha256": draft["input"]["sha256"],
        "pack_sha256": draft["pack_sha256"],
    }


def attach(raw, *, pack=None, data=None):
    """Reassemble the exact original internal manifest from operator-selected bytes."""
    body, example = _read(raw)
    if example is not None:
        if pack is not None or data is not None:
            raise ValueError("Use the embedded example without extra attachments.")
        pack, data = example["pack"], example["data"]
    if pack is None or data is None or not isinstance(pack, dict) or not isinstance(data, dict):
        raise ValueError("Choose the original pack and input data.")
    if manifest.digest(pack) != body["pack_sha256"] or manifest.digest(data) != body["input"]["sha256"]:
        raise ValueError("The original pack or data hash does not match.")
    left, right = ("venue", "pair") if body["input"]["kind"] == "spot" else ("provider", "market_id")
    body.update(pack=pack)
    body["input"].update(provider=data.get(left), market_id=data.get(right))
    return manifest.decode(manifest.canonical(body)), data
