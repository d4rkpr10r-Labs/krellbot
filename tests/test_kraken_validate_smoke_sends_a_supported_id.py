"""Exercise only the fake transport, including the final validate-only boundary."""

from decimal import Decimal

import pytest
from fakes.fake_kraken import FakeKrakenTransport

from krellbot.venues.kraken import ADD_ORDER, BASE_URL, PRIVATE_PATH, REQUIRED_PERMISSIONS
from scripts.kraken_validate_smoke import SMOKE_COID, ValidateOnlyTransport, build_btc_usd_validate_form, run_smoke
from tests.test_venue_kraken import KRAKEN_TEST_KEY, KRAKEN_TEST_SECRET


def test_smoke_uses_a_single_short_client_reference(home):
    fake = FakeKrakenTransport(api_key_info={"permissions": sorted(REQUIRED_PERMISSIONS)})
    assert run_smoke(transport=fake, api_key=KRAKEN_TEST_KEY, secret_b64=KRAKEN_TEST_SECRET, home=home) == "PASS"
    [form] = [c.form for c in fake.calls if c.url.endswith("/AddOrder")]
    assert form["cl_ord_id"] == SMOKE_COID
    assert SMOKE_COID.isascii() and 1 <= len(SMOKE_COID) <= 18
    assert "userref" not in form and form["validate"] == "true"


@pytest.mark.parametrize("flag", [None, "false"])
def test_bad_validate_never_reaches_the_inner_transport(flag):
    fake = FakeKrakenTransport()
    form = build_btc_usd_validate_form(qty=Decimal(1), stop=Decimal(30000), lot_decimals=8, price_decimals=1)
    del form["validate"]
    if flag is not None:
        form["validate"] = flag
    with pytest.raises(ValueError, match="validate=true"):
        ValidateOnlyTransport(fake).post(f"{BASE_URL}{PRIVATE_PATH}/{ADD_ORDER}", form, {})
    assert fake.calls == []
