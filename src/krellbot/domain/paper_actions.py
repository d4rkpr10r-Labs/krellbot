"""Paper entry policy only. Never apply entry restrictions to exits or observation."""

# The global freeze overlays the run state. Release cannot change a run.
_NEXT = {
    "armed": {"pause": "paused", "resume": "armed", "stop": "stopped", "buy": "armed"},
    "paused": {"pause": "paused", "resume": "armed", "stop": "stopped"},
    "stopped": {"stop": "stopped"},
}
# A saved state of any other value or type holds buys and cannot resume. Pause and stop still apply.
_UNKNOWN = {"pause": "paused", "stop": "stopped"}


def transition(state: object, action: str, *, frozen: bool = False) -> str | None:
    """Return the permitted state or None. Arm creates a separate identity."""
    if frozen and action in {"arm", "resume", "buy"}:
        return None
    if state == "new" and action == "arm":
        return "armed"
    return (_NEXT.get(state, _UNKNOWN) if isinstance(state, str) else _UNKNOWN).get(action)


def spot_state(arm) -> str:
    if arm is None:
        return "stopped"
    if arm.entries_paused or arm.closed_by_operator_at is not None:
        return "paused"
    return "armed"
