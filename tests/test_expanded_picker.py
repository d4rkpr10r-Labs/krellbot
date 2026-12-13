import json
from pathlib import Path

from krellbot.application.venue_capabilities import coverage


def test_extended_picker_matches_version_two_rows_only():
    expected = coverage(2)["spot"]
    delta = {venue: row for venue, row in expected.items() if venue in {"coinbase", "hyperliquid", "hollaex"}}
    snapshot = Path(__file__).resolve().parents[1] / "frontend/src/features/paper/expandedCoverage.json"
    assert json.loads(snapshot.read_bytes()) == delta
