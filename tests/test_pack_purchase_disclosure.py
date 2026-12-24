"""Purchasing a pack never creates an exchange referral."""

import json

from krellbot import referral


def test_pack_disclosure_and_receipt_are_separate_from_exchange_signup(home):
    fake = referral.FakeTransport()
    outcome = referral.attribute(home, kind="pack_purchase", pack_id="example", transport=fake)
    assert outcome.ok and outcome.server_posted
    sent = json.loads(fake.posts[0]["body"])
    assert sent["disclosure"] == "Pack purchase"
    assert sent["kind"] == "pack_purchase"
    assert sent["venue"] == ""
    assert "does not create an exchange referral" in referral.disclosure()["packs_body"]
    assert "Pack purchase" in (home / "receipts" / referral.RECEIPTS_FILE).read_text(encoding="utf-8")
