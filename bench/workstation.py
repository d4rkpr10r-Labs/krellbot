"""Observe the real final Decimal balances on a benchmark-only subprocess."""

import json
import os
from pathlib import Path

from krellbot.backtest.engine import Backtester
from krellbot.cli import entry

if __name__ == "__main__":
    from bench.stages import install

    install(Path(os.environ["KRELLBOT_HOME"]))
    run = Backtester.run

    def observe(engine):
        bars = run(engine)
        if engine.fee_bps == 10 and engine.pack["id"] == "ns20-100k":
            last = bars[-1]
            ledger = [str(last.cash_after), str(last.qty_after), str(last.equity)]
            with (Path(os.environ["KRELLBOT_HOME"]) / "ledger.jsonl").open("a") as stream:
                print(json.dumps(ledger), file=stream)
        return bars

    Backtester.run = observe
    entry()
