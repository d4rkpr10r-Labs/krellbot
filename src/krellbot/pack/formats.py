"""Identify a strategy document without validating or executing it."""

from __future__ import annotations

EVENT_ARM_REFUSAL = "this pack trades prediction markets; start it from Markets"
UNKNOWN_REFUSAL = "unsupported pack format"


def pack_format(pack: object) -> str:
    if not isinstance(pack, dict):
        return "unknown"
    version = pack.get("schema_version")
    if type(version) in (int, float):
        if version == 1:
            return "spot"
        if version == 2 and pack.get("asset_class") == "event_contract":
            return "event_contract"
    if "schema_version" not in pack and all(
        isinstance(pack.get(key), str) and pack[key] for key in ("id", "public_label")
    ):
        return "legacy"
    return "unknown"
