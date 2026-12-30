"""An explicit paid tier carries the same evidence as a licensed pack-only row."""

from decimal import Decimal

import pytest

from krellbot import config
from krellbot.application.license_activation import paid_install_envelope_path, paid_install_packs
from tests.test_licensed_install_tiers import _install
from tests.test_revoked_license_stops_armed_paid_pack_entries import (
    CROSS,
    ENTRY,
    _apply,
    _catalogue_file,
    _draft_by_revision,
    _Feed,
    _pack,
    _paper_tick,
    _paper_venue,
)


def test_explicit_paid_draft_keeps_its_entry_hold_without_the_source(home, fresh_keyring, monkeypatch):
    _apply(home, "covering")
    assert _install(home, monkeypatch, [{"tier": "paid", "pack": _pack()}])
    _draft_by_revision(home)
    armed = config.load_config(home).armed[0]
    _catalogue_file(home).unlink()
    paid_install_envelope_path(home).unlink()
    _apply(home, "revoked")
    feed = _Feed(CROSS)
    detail = _paper_tick(home, _paper_venue(home, feed), feed, ENTRY)
    assert Decimal(detail["entry_qty"]) == 0
    assert detail["entries_blocked"] is True
    assert armed.requires_license


@pytest.mark.parametrize("extra", [{"tier": "free"}, {"tier": None}, {"tier": ["paid"]}, {"tier": "paid", "other": 1}])
def test_one_unrecognized_row_excludes_the_entire_reply_from_paid_proof(extra):
    rows = [{"pack": _pack()}, {"pack": _pack("second"), **extra}]
    assert paid_install_packs({"packs": rows}) == []


def test_explicit_and_original_paid_rows_can_share_one_receipt():
    first, second = _pack(), _pack("second")
    rows = [{"pack": first}, {"tier": "paid", "pack": second}]
    assert paid_install_packs({"packs": rows}) == [first, second]
