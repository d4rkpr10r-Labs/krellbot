"""The local disclosure must explain why an unflagged paper copy can be held."""

import pytest

from tests.test_entitlement_disclosure_matches_gate import (
    ENTRY_BARS,
    _arm,
    _armed_requires_license,
    _last_tick,
    _rule_text,
    _tick,
    _Venue,
    _write_license,
    _write_pack,
)


@pytest.mark.parametrize("folder, blocked", [("own", True), ("community", False)])
def test_disclosure_distinguishes_matching_paid_copy_from_unflagged_community_pack(home, folder, blocked):
    _write_license(home, None)
    pack_id = "paid-sma"
    paid = _write_pack(home, "catalog", pack_id)
    copy = _write_pack(home, folder, pack_id)
    assert paid.read_bytes() == copy.read_bytes()
    _arm(home, copy)
    assert _armed_requires_license(home, pack_id) is False
    venue = _Venue()
    assert _tick(home, venue, ENTRY_BARS) == 0
    assert _last_tick(home, pack_id)["entries_blocked"] is blocked
    assert ("entry" in venue.calls) is not blocked
    rule = _rule_text(home, "paid_catalogue_entries_need_license")
    assert "matching copies" in rule
    assert "marked as paid" in rule
    community = _rule_text(home, "own_and_community_packs_never_gated")
    assert "Community packs" in community
    assert "unless the run is already marked as paid" in community
