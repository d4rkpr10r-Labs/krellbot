"""Identify a strategy document without validating or executing it."""

from __future__ import annotations

EVENT_ARM_REFUSAL = "this pack trades prediction markets; start it from Markets"
PLAN_ARM_REFUSAL = (
    "The single-order engine cannot use a spot plan 1.1 directly. "
    "Validate in Strategies to see supported actions. Recurring plans can use scheduled paper. "
    "Grid, basket and margin plans can use forward paper or replay. Other combinations are for inspection only."
)
JOINT_ARM_REFUSAL = "This joint pack supports isolated paper replay only. Use krellbot joint."
UNKNOWN_REFUSAL = "unsupported pack format"


def pack_format(pack: object) -> str:
    if not isinstance(pack, dict):
        return "unknown"
    version = pack.get("schema_version")
    if type(version) in (int, float):
        if version == 3 and pack.get("asset_class") == "joint":
            return "joint"
        if version == 1:
            return "spot"
        if version == 1.1:
            return "spot_plan"
        if version == 2 and pack.get("asset_class") == "event_contract":
            return "event_contract"
    if "schema_version" not in pack and all(
        isinstance(pack.get(key), str) and pack[key] for key in ("id", "public_label")
    ):
        return "legacy"
    return "unknown"
