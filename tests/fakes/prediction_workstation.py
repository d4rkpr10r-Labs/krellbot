"""Run the guarded browser workstation with dated prediction-venue fixtures."""

import os
import sys
import time
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from krellbot.api import app as workstation
from krellbot.cli import main
from krellbot.predictions.public_http import PredictionReadError
from tests.test_kalshi_market_history import CUTOFF, START, TICKER, candle, candles, cut, page, trade
from tests.test_prediction_market_workflow import VenueFixtures


class BrowserVenueFixtures(VenueFixtures):
    def __init__(self, home):
        super().__init__()
        self.home = home

    def get_json(self, url):
        if (self.home / "provider-unavailable").is_file():
            raise PredictionReadError(503, "fixture_unavailable", "The fixture venue is unavailable.")
        path = urlsplit(url).path.removeprefix("/trade-api/v2")
        if path == "/historical/cutoff":
            return cut()
        if path == "/markets/trades":
            return page(trade("after-cutoff", CUTOFF + 60))
        if path == "/historical/trades":
            return page(trade("before-cutoff", START))
        if path == "/markets/" + TICKER:
            raise PredictionReadError(404, "market_missing", "Market is archived.")
        if path == "/historical/markets/" + TICKER:
            return {"market": {"ticker": TICKER}}
        if path == "/historical/markets/" + TICKER + "/candlesticks":
            return candles(candle(START + 60, historical=True))
        if (self.home / "market-final").is_file():
            self.kalshi.update(status="finalized", result="yes", settlement_value_dollars="1.0000")
            self.poly.row.update(closed=True, outcomePrices='["1","0"]', umaResolutionStatus="resolved")
        return super().get_json(url)


if __name__ == "__main__":
    venues = BrowserVenueFixtures(Path(os.environ["KRELLBOT_HOME"]))
    # A spec can start the event clock later, so a restart finds the next closed bar of a forward paper account.
    clock = venues.home / "fixture-clock-ms"
    if clock.is_file():
        venues.ms = max(venues.ms, int(clock.read_text(encoding="utf-8")))
    create_workstation = workstation.create_app

    def create_fixture_app(*args, **kwargs):
        app = create_workstation(*args, **kwargs)
        app.state.krellbot.prediction_transport = venues
        return app

    # The same event clock drives the upstream HTTP dates, books, receipt times
    # and strategy, including at the next observation and after settlement.
    with (
        patch.object(workstation, "create_app", create_fixture_app),
        patch.object(time, "time", lambda: venues.ms / 1000),
        patch.object(time, "time_ns", lambda: venues.ms * 1_000_000),
        patch.dict(os.environ, {"KRELLBOT_PREDICTIONS_OFFLINE": "0"}),
    ):
        raise SystemExit(main(sys.argv))
