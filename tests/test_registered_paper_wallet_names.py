"""Runtime admission, local wallet names and public qualification are independent checks."""

import pytest

from krellbot.application import paper
from krellbot.pack.venue_registry import PUBLIC_MARKETS, paper_venues


def test_runtime_removal_cannot_be_overridden_by_the_registry(monkeypatch):
    assert "coinbase" in paper_venues(2)
    monkeypatch.setattr(paper.kb_secrets, "VENUES", ("kraken", "unqualified"))
    assert not paper._names_a_market("coinbase")
    assert not paper._names_a_market("unqualified")
    assert paper._names_a_market("kraken")
    assert all(paper._names_a_market(name) for name in PUBLIC_MARKETS)


@pytest.mark.parametrize("name", ["../evil", "/tmp/evil", "x\\y", "..", "", "x\n"])
def test_neither_registration_can_make_an_unsafe_wallet_name(monkeypatch, name):
    monkeypatch.setattr(paper.kb_secrets, "VENUES", (name,))
    monkeypatch.setattr(paper, "paper_venues", lambda version: {name})
    assert not paper._names_a_market(name)
