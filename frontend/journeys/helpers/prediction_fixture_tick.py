"""Tick one local prediction paper run against a scripted fixture market.

Journeys only. Run it through the journey harness (``runGuardedCli``), which
adds the socket guard, the fake keyring and the scenario's own
``KRELLBOT_HOME``::

    prediction_fixture_tick.py <run_id> <request_id> <scenario> <ms_before_fixture_start>

The browser workstation's fixture (``tests/fakes/prediction_workstation.py``)
serves one Kalshi market with a fixed order book, and its ``market-final``
file finalizes that market. It cannot thin the book between a decision and
its order, or close the market without a result. This one-shot makes the same
``PredictionRuns.command("tick", ...)`` call that "Check market now" makes, in
the same home, with one of these fixture markets:

* ``thin-book``: the book read after the order intent shows 8 contracts at
  the decision's price where the decision read 20, so the
  immediate-or-cancel order fills partly.
* ``closed``: the market has closed and has no result yet.
* ``determined``: the market has a YES result that Kalshi has not finalized.

Its event clock starts the given number of milliseconds before the fixture's
start. The workstation's clock starts there and only moves forward, so what
the workstation observes afterwards is newer than what this records. Use it
only before the workstation has recorded anything for this market (a fill or
a closed market): a no-trade check records nothing.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from krellbot.application.markets import prediction_providers
from krellbot.application.prediction_runs import PredictionRuns
from tests.fakes.prediction_workstation import BrowserVenueFixtures
from tests.test_polymarket_public_binary_markets import NOW

SCENARIOS = ("thin-book", "closed", "determined")
# One Kalshi book observation: YES bids 0.40 and NO bids 0.50 (YES asks 0.50).
THIN_BOOK = {"orderbook_fp": {"yes_dollars": [["0.4000", "20.00"]], "no_dollars": [["0.5000", "8.00"]]}}


class ScriptedMarket(BrowserVenueFixtures):
    def __init__(self, home: Path, start_ms: int, scenario: str):
        super().__init__(home)
        self.ms = start_ms
        self.scenario = scenario
        self.book_reads = 0
        if scenario == "closed":
            self.kalshi.update(status="closed", result="")
        elif scenario == "determined":
            self.kalshi.update(status="determined", result="yes", settlement_value_dollars="1.0000")

    def get_json(self, url):
        body = super().get_json(url)
        if urlsplit(url).path.endswith("/orderbook"):
            self.book_reads += 1
            # The first read is the decision's; every later read follows the order intent.
            if self.scenario == "thin-book" and self.book_reads > 1:
                body = json.loads(json.dumps(THIN_BOOK))
        return body


def main(argv: list[str]) -> int:
    if len(argv) != 5 or argv[3] not in SCENARIOS:
        scenarios = "|".join(SCENARIOS)
        print(f"usage: {Path(argv[0]).name} <run_id> <request_id> {{{scenarios}}} <ms_before>", file=sys.stderr)
        return 2
    run_id, request_id, scenario, before = argv[1], argv[2], argv[3], int(argv[4])
    if not 0 < before <= 3_600_000:
        print("start between 1 ms and 1 hour before the fixture's start", file=sys.stderr)
        return 2
    market = ScriptedMarket(Path(os.environ["KRELLBOT_HOME"]), NOW - before, scenario)
    with (
        patch.object(time, "time", lambda: market.ms / 1000),
        patch.object(time, "time_ns", lambda: market.ms * 1_000_000),
        patch.dict(os.environ, {"KRELLBOT_PREDICTIONS_OFFLINE": "0"}),
    ):
        runs = PredictionRuns(os.environ["KRELLBOT_HOME"], prediction_providers(transport=market))
        reply = runs.command("tick", {"run_id": run_id, "request_id": request_id})
    if market.ms >= NOW:
        print(f"the fixture clock reached the workstation's start ({market.ms - NOW} ms past)", file=sys.stderr)
        return 1
    print(json.dumps({"last_decision": reply["last_decision"], "account": reply["account"]}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
