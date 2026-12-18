"""YES prices are read by verified token, with no order or depth assumptions."""

from decimal import Decimal
from urllib.parse import parse_qs, urlsplit

import pytest

from krellbot.predictions.polymarket import CLOB
from tests.test_markets_read_api import BASE, HOST, call, session
from tests.test_ns06_api import _build_app
from tests.test_polymarket_public_binary_markets import Transport

PATH = BASE + "/123/history?provider=polymarket&resource=prices&start_ts=100&end_ts=400"


class History(Transport):
    def get_json(self, url):
        if url.startswith(CLOB + "/prices-history?"):
            self.urls.append(url)
            return {"history": self.samples}
        return super().get_json(url)


@pytest.mark.parametrize("protocol,token", [("v1", "789"), ("v2", "888")])
def test_reversed_outcomes_use_yes_token_and_normalize_samples(tmp_path, protocol, token):
    app = _build_app(tmp_path)
    transport = app.state.krellbot.prediction_transport = History()
    transport.row.update(version=protocol, positionIds=["555", "888"])
    transport.samples = [
        {"t": 400, "p": 1},
        {"t": 94, "p": 0},
        {"t": 100, "p": Decimal("0.025")},
        {"t": 100, "p": "0.0250"},
    ]
    assert call(app, PATH, [HOST])[0] == 403
    headers = session(app)
    for path in (PATH + "&market=999", PATH + "&end_ts=400", PATH.replace("400", "800000"), PATH.replace("123", "x")):
        assert call(app, path, headers)[0] == 400
    assert not transport.urls
    status, meta, data = call(app, PATH, headers)
    assert status == 200 and meta["cache-control"] == "no-store"
    assert parse_qs(urlsplit(transport.urls[-1]).query) == {
        "market": [token],
        "startTs": ["100"],
        "endTs": ["400"],
        "fidelity": ["5"],
    }
    assert data["rows"] == [{"at_ms": 100000, "yes_price": "0.025"}, {"at_ms": 400000, "yes_price": "1"}]


@pytest.mark.parametrize(
    "samples",
    [
        [{"t": 200, "p": "1.01"}],
        [{"t": 200, "p": 1}, {"t": 200, "p": 0}],
        [{"t": 200, "p": True}],
        [{"t": "200", "p": "0.1"}],
        [{"t": 200, "p": "0.1"}] * 1501,
    ],
)
def test_malformed_price_samples_refused(tmp_path, samples):
    app = _build_app(tmp_path)
    transport = app.state.krellbot.prediction_transport = History()
    transport.samples = samples
    assert call(app, PATH, session(app))[0] == 502
