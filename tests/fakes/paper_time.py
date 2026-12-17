"""Use one observation instant for a synthetic response and its consumer."""

import time


def pin_observation(monkeypatch, instant_ns: int) -> None:
    # A synthetic packet cannot update its last row when real UTC rolls
    # over. Hold both clocks to the same millisecond until test teardown.
    stamp_ms = instant_ns // 1_000_000
    monkeypatch.setattr(time, "time_ns", lambda: stamp_ms * 1_000_000)
    monkeypatch.setattr(time, "time", lambda: stamp_ms / 1000)
