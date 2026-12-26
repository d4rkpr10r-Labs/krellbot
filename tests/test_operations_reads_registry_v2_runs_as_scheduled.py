"""Operations reads a scheduled HollaEx or Hyperliquid paper run as scheduled, as the v2 capabilities do.

The scheduler ticks each registered public paper market. Operations names its
next check as it does for any scheduled venue, never "Local files only", and
agrees with ``GET /api/v1/paper/capabilities?registry=2`` run for run.

The tick, wallets and journal are the real ones. Candles come from a fake
fetch and public terms from a fake transport; the home is isolated and the
clock fixed.
"""

from __future__ import annotations

from krellbot.application import operations_status, venue_capabilities
from tests.test_public_paper_market_failure_never_stops_other_venues import T1, _arm, _at, _tick, mocked


def test_scheduled_v2_runs_read_as_scheduled_with_their_next_check(home, fresh_keyring, monkeypatch):
    mocked(monkeypatch)
    _at(monkeypatch, T1)
    for venue in ("hollaex", "hyperliquid", "kraken"):
        _arm(home, venue)
    assert _tick() == 0

    status = operations_status.snapshot(
        home, clock_ms=lambda: T1 * 1000 + 5, scheduler={"enabled": True, "installed": True}
    )
    coverage = venue_capabilities.capabilities(home, now=T1, scheduler={"enabled": True}, version=2)["coverage"]
    rows = {row["venue"]: row for row in status["spot"]}
    assert sorted(rows) == ["hollaex", "hyperliquid", "kraken"]
    for venue, row in rows.items():
        assert row["file_only"] is coverage["spot"][venue]["file_only"] is False, venue
        assert row["next_ms"] == status["schedule"]["next_tick_ms"] is not None, venue
