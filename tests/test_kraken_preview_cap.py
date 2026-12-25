"""Client truncation does not measure unreturned exchange depth."""

import json

from krellbot.data import spot_books
from tests.test_public_spot_books import URL, _build_app, _get, _session


def test_exact_kraken_cap_keeps_every_returned_level_without_claiming_a_sequence(home, monkeypatch):
    levels = {
        "asks": [[str(101 + i), "2", 1800000000] for i in range(50)],
        "bids": [[str(100 - i), "1", 1800000000] for i in range(50)],
    }
    calls = []

    def read(host, path):
        calls.append((host, path))
        return json.dumps({"error": [], "result": {"XXBTZUSD": levels}}).encode()

    monkeypatch.setattr(spot_books, "_fetch", read)
    app = _build_app(home)
    url = URL.replace("coinbase", "kraken").replace("ETH-USD", "XBTUSD")
    status, book = _get(app, url, session=_session(app))
    assert calls == [("api.kraken.com", "/0/public/Depth?pair=XBTUSD&count=50")]
    assert status == 200 and book["status"] == "observed"
    assert book["source_sequence"] is None
    assert book["max_levels_per_side"] == 50
    assert book["truncated"] is False
    for side in ("asks", "bids"):
        assert book[side] == [level[:2] for level in levels[side]]
