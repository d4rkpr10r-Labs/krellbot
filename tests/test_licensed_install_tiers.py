"""Only licensed rows belong in packs/catalog. No network or real keys."""

import json

import pytest

from krellbot.application import license_activation as activation
from tests.test_revoked_license_stops_armed_paid_pack_entries import (
    _apply,
    _canonical,
    _catalogue_file,
    _pack,
    _Transport,
)


def _install(home, monkeypatch, entries):
    document = {"packs": entries}
    payload = json.dumps(document)

    def verified(raw, signature):
        assert raw == payload.encode()
        assert signature == "fixture"
        return document

    monkeypatch.setattr(activation.kb_license, "verify_signed", verified)
    transport = _Transport({"payload": payload, "sig": "fixture"})
    return activation.install_catalog(home, "fixture-activation-key", transport=transport, url="https://store.invalid/")


@pytest.mark.parametrize("tier", ["free", "unknown", None, ["paid"]])
def test_non_paid_row_does_not_create_a_paid_pack_or_proof(home, monkeypatch, tier):
    assert not _install(home, monkeypatch, [{"tier": tier, "pack": _pack()}])
    assert not _catalogue_file(home).exists()
    assert not activation.paid_install_envelope_path(home).exists()


def test_free_row_cannot_replace_installed_paid_bytes_or_proof(home, monkeypatch):
    _apply(home, "covering")
    paid = _pack()
    assert _install(home, monkeypatch, [{"pack": paid}])
    proof = activation.paid_install_envelope_path(home).read_bytes()
    assert not _install(home, monkeypatch, [{"tier": "free", "pack": _pack(label="Different")}])
    assert _catalogue_file(home).read_bytes() == _canonical(paid)
    assert activation.paid_install_envelope_path(home).read_bytes() == proof


@pytest.mark.parametrize("tier", [{}, {"tier": "paid"}])
def test_mixed_reply_installs_only_the_licensed_pack(home, monkeypatch, tier):
    paid = _pack()
    free = _pack("free-example")
    assert _install(home, monkeypatch, [{"tier": "free", "pack": free}, {**tier, "pack": paid}])
    assert _catalogue_file(home).read_bytes() == _canonical(paid)
    assert not (_catalogue_file(home).parent / "free-example.json").exists()
    assert not activation.paid_install_envelope_path(home).exists()
