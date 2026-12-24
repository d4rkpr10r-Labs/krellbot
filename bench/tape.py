"""Measure the engine on a public synthetic spot tape, retaining evidence per sample."""

from __future__ import annotations

import argparse
import json
import subprocess
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from statistics import median
from time import perf_counter_ns

from bench.evidence_output import publish
from bench.runner import ROOT, digest, fingerprint, matching_evidence
from krellbot.application.research import fills_to_json
from krellbot.backtest.engine import Backtester
from krellbot.backtest.receipt import build_receipt
from krellbot.backtest.trades import legs_by_bar_ts, record_legs
from krellbot.data.cache import parse_csv_with_counts, sha256_bytes
from krellbot.domain.trace import shared_decision_trace
from krellbot.pack import Candle, check

FIXTURES = ROOT / "bench" / "tapes" / "spot-v1"
WORKLOAD_SHA256 = "0e86c051403cf3c2bb1bc277292d87f54822230089d479de8dbc73c32eb42709"
COUNT = 30
REPORT_FORMAT = "krellbot.public-tape.report.v1"


@dataclass(frozen=True)
class Tape:
    pack: dict
    terms: dict
    csv_sha256: str
    candles: tuple[Candle, ...]


def load(directory=FIXTURES):
    pack = json.loads((directory / "strategy.json").read_bytes())
    scenario = json.loads((directory / "scenario.json").read_bytes())
    raw = (directory / "hourly.csv").read_bytes()
    csv_sha256 = sha256_bytes(raw)
    if digest({"pack": pack, "scenario": scenario, "csv_sha256": csv_sha256}) != WORKLOAD_SHA256:
        raise ValueError("Changed public tape workload")
    parsed = parse_csv_with_counts(raw)
    if check(pack) or parsed.dropped_at or len(parsed.candles) != 24:
        raise ValueError("Invalid public strategy or bars")
    terms = {key: scenario[key] for key in ("fee_bps", "slippage_bps", "slippage_mult")}
    terms["starting_cash"] = Decimal(scenario["starting_cash"])
    return Tape(pack, terms, csv_sha256, tuple(parsed.candles))


def observe(tape, *, clock=perf_counter_ns):
    """Measure only engine execution. Reconstruct both legs of same-bar stops afterward."""
    candles = list(tape.candles)
    engine = Backtester(tape.pack, candles, **tape.terms)
    start = clock()
    records = engine.run()
    elapsed = clock() - start
    if type(elapsed) is not int or elapsed < 0:
        raise ValueError("Invalid engine clock")
    legs = record_legs(records, **tape.terms)
    if not legs or len(records) != len(candles):
        raise ValueError("Incomplete tape or unreconciled fills")
    fills = fills_to_json(legs_by_bar_ts(records, legs))
    receipt = build_receipt(
        tape.pack,
        records,
        engine.trade_count,
        tape.csv_sha256,
        **tape.pack["markets"][0],
        tf=tape.pack["timeframe"],
        **tape.terms,
    )
    decisions = [
        [bar.ts_ms, target.long, target.reason, str(target.stop_price) if target.stop_price is not None else None]
        for bar, target in zip(records, engine.targets, strict=True)
    ]
    history = [[r.ts_ms, str(r.cash_after), str(r.qty_after), str(r.equity)] for r in records]
    return {
        "engine_ns": elapsed,
        "workload_sha256": WORKLOAD_SHA256,
        "event_count": len(records),
        "fill_count": sum(map(len, legs)),
        "ordered_event_sha256": digest(shared_decision_trace(tape.pack, candles)),
        "ordered_decision_sha256": digest(decisions),
        "cash_history_sha256": digest(history),
        "final_ledger_sha256": digest(history[-1][1:]),
        "fills_sha256": digest(fills),
        "receipt_sha256": digest(receipt),
    }


def validate(output):
    """Reject incomplete timing and changes shared by all samples as well as a single outlier."""
    if output.get("format") != REPORT_FORMAT or not output.get("revision") or not output.get("machine"):
        raise ValueError("Missing public tape report identity")
    reference = json.loads((FIXTURES / "reference.json").read_bytes())
    runs = output["runs"]
    if len(runs) != COUNT:
        raise ValueError("Incomplete public tape report")
    machine_hash = digest(output["machine"])
    for sample, row in enumerate(runs):
        if type(row.get("sample")) is not int or row["sample"] != sample:
            raise ValueError("Unexpected sample order")
        if type(row.get("engine_ns")) is not int or row["engine_ns"] < 0:
            raise ValueError("Invalid engine_ns")
        for key, value in {**reference, "machine_sha256": machine_hash}.items():
            if row.get(key) != value:
                raise ValueError(f"Missing or changed {key} for sample {sample}")
    matching_evidence(runs)
    if output["median_engine_ns"] != median(row["engine_ns"] for row in runs):
        raise ValueError("Inconsistent public tape median")


def report(revision, *, clock=perf_counter_ns):
    tape = load()
    machine = fingerprint({"node": "unused", "browser": "unused"})
    runs = [dict(observe(tape, clock=clock), sample=i, machine_sha256=digest(machine)) for i in range(COUNT)]
    output = {
        "format": REPORT_FORMAT,
        "revision": revision,
        "machine": machine,
        "median_engine_ns": median(row["engine_ns"] for row in runs),
        "runs": runs,
    }
    validate(output)
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    # Windows creates a file through a broken link even in exclusive mode.
    if args.output.exists() or args.output.is_symlink():
        parser.error("Choose an unused result path")
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    result = report(revision)
    publish(args.output, result)
    print(f"{len(result['runs'])} verified simulations on {WORKLOAD_SHA256}")


if __name__ == "__main__":
    main()
