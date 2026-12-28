"""Identify a strategy document without validating or executing it."""

from __future__ import annotations

EVENT_ARM_REFUSAL = "this pack trades prediction markets; start it from Markets"
PLAN_ARM_REFUSAL = (
    "The single-order engine cannot run a spot plan 1.1. Validate it in Strategies to see where it runs: "
    "a supported scheduled plan opens in Run, and a grid, basket or margin plan runs in a replay or a forward "
    "paper account. Any other plan is for inspection only."
)
JOINT_ARM_REFUSAL = "Joint pack 3 supports isolated paper replay only. No engine can arm, schedule or backtest it."
UNKNOWN_REFUSAL = "unsupported pack format"


def pack_format(pack: object) -> str:
    if not isinstance(pack, dict):
        return "unknown"
    version = pack.get("schema_version")
    if type(version) in (int, float):
        if version == 1:
            return "spot"
        if version == 1.1:
            return "spot_plan"
        if version == 2 and pack.get("asset_class") == "event_contract":
            return "event_contract"
        if version == 3 and pack.get("asset_class") == "joint":
            return "joint"
    if "schema_version" not in pack and all(
        isinstance(pack.get(key), str) and pack[key] for key in ("id", "public_label")
    ):
        return "legacy"
    return "unknown"
