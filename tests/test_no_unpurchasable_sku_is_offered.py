"""M46.B9 keeps the old checkout engine available without shipping the paid SKU."""

import json
from pathlib import Path

import pytest

from krellbot import packs
from krellbot.application import checkout
from krellbot.packs import launch_family


def test_no_shipped_pack_reintroduces_the_parked_launch_sku() -> None:
    root = Path(packs.__file__).parent
    shipped = {path: json.loads(path.read_text(encoding="utf-8")) for path in root.rglob("*.json")}
    assert any(pack.get("id") == "mode-dca" for pack in shipped.values())
    assert [path for path, pack in shipped.items() if pack.get("id") == "paid-launch-dca"] == []


def test_absent_launch_sku_cannot_start_a_session(tmp_path: Path) -> None:
    transport = checkout.FakePaymentTransport(outcome="paid")
    result = checkout.start_checkout(tmp_path, "paid-launch-dca", transport=transport)
    assert result.status == "refused"
    assert not transport.calls
    assert not checkout.has_entitlement(tmp_path, "paid-launch-dca")


def test_launch_pack_is_not_available_through_the_engine(tmp_path: Path) -> None:
    with pytest.raises(launch_family.LaunchFamilyHonestyError) as error:
        launch_family.install_pack_bytes(tmp_path)
    assert error.value.code == "pack_missing"
    assert not (tmp_path / "packs" / "paid-launch-dca.json").exists()
