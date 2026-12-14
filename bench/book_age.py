"""Rehearse book-age comparisons without network access or a workstation writer."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tempfile
from pathlib import Path

from krellbot.application import observation_measurements as measurements
from krellbot.data.stream_snapshots import StreamBooks

MAX_BYTES = 1_048_576
MARKETS = {"kalshi": "KXTEST", "polymarket": "123", "coinbase": "BTC-USD", "kraken": "XBTUSD"}
POLY = {
    "provider": "polymarket",
    "market_id": MARKETS["polymarket"],
    "condition_id": "0x" + "ab" * 32,
    "version": "v1",
    "yes_asset_id": "456",
    "no_asset_id": "789",
}


def replay(blob: bytes, as_of_ms: int) -> dict:
    """Verify the exact local bytes in a disposable fixture home. Never promote a transport."""
    if len(blob) > MAX_BYTES or type(as_of_ms) is not int or not 0 <= as_of_ms < 2**53:
        raise ValueError
    with tempfile.TemporaryDirectory() as home:
        target = measurements._target(home, True)
        target.parent.mkdir()
        target.write_bytes(blob)
        for row in measurements._read(home, True):
            # Interrupted reservations may have absent times. No worker writes these combinations.
            if (
                row["mode"] == "rest"
                and row["stream"] is not None
                or row["mode"] == "stream"
                and not row["fallback"]
                and row["rest"] is not None
                or row["fallback"]
                and (row["mode"] != "stream" or row["stream"] is not None)
            ):
                raise ValueError
        items = measurements.report(home, as_of_ms, fixture=True)["items"]
    groups = []
    for index, row in enumerate(items, start=1):
        groups.append(
            {
                "group": index,
                "provider": row["provider"],
                "scope": row["scope"],
                "rest": row["rest"],
                "stream": row["stream"],
                "pairs": row["pairs"],
                "paired_p95_ms": row["paired_p95_ms"],
                "fallbacks": row["fallbacks"],
                "would_select": row["mode"],
            }
        )
    return {
        "as_of_ms": as_of_ms,
        "recording_sha256": hashlib.sha256(blob).hexdigest(),
        "unobserved": sorted(MARKETS.keys() - {row["provider"] for row in groups}),
        "groups": groups,
    }


def _frame(provider, key, now):
    if provider == "kalshi":
        return {
            "type": "orderbook_snapshot",
            "sid": 1,
            "seq": 1,
            "msg": {
                "market_ticker": key,
                "yes_dollars_fp": [["0.40", "3.00"]],
                "no_dollars_fp": [["0.50", "2.00"]],
            },
        }
    if provider == "polymarket":
        return [
            {
                "event_type": "book",
                "asset_id": POLY[leg + "_asset_id"],
                "market": POLY["condition_id"],
                "timestamp": str(now - age),
                "bids": [{"price": "0.40", "size": "2"}],
                "asks": [{"price": "0.60", "size": "2"}],
            }
            for leg, age in (("yes", 25), ("no", 40))
        ]
    if provider == "coinbase":
        return {"type": "snapshot", "product_id": key, "bids": [["100", "2"]], "asks": [["101", "2"]]}
    return {
        "type": "snapshot",
        "channel": "book",
        "data": [{"symbol": "BTC/USD", "bids": [{"price": 100, "qty": 2}], "asks": [{"price": 101, "qty": 2}]}],
    }


def _baseline(provider, key, now):
    if provider in ("coinbase", "kraken"):
        return {"venue": provider, "pair": key, "status": "observed", "observed_ms": now - 120}
    book = {"provider": provider, "market_id": key, "observed_at_ms": now - 120}
    if provider == "kalshi":
        book.update(received_at_ms=now - 120, observed_at_ms=now - 999)
    return book


def synthetic() -> dict:
    """Collect four independent tapes, then interrupt each qualified stream once."""
    now = 1_800_000_000_000

    def receive(provider, key, instrument):
        return json.dumps(_frame(provider, key, now)).encode(), now - 10

    def disconnect(*args):
        raise OSError

    def observe(worker):
        for provider, key in MARKETS.items():
            baseline = _baseline(provider, key, now)
            identity = POLY if provider == "polymarket" else None
            if worker.read(provider, key, lambda result=baseline: result, identity) is not baseline:
                raise RuntimeError("Trial returned an unexpected transport.")

    with tempfile.TemporaryDirectory() as home:
        path = measurements._target(home, True)
        books = StreamBooks(receive, clock_ms=lambda: now, mode="stream")
        recorder = measurements.MeasuredBooks(home, "compare", books, fixture=True)
        for _ in range(30):
            now += 15_000
            observe(recorder)
        paired = replay(path.read_bytes(), now)
        now += 15_000
        broken = StreamBooks(disconnect, clock_ms=lambda: now, mode="stream")
        observe(measurements.MeasuredBooks(home, "auto", broken, fixture=True))
        after = replay(path.read_bytes(), now)
    if (
        len(paired["groups"]) != len(MARKETS)
        or len(after["groups"]) != len(MARKETS)
        or any(r["pairs"] != 30 or r["would_select"] != "stream" for r in paired["groups"])
        or any(r["pairs"] or r["fallbacks"] != 1 or r["would_select"] != "rest" for r in after["groups"])
    ):
        raise RuntimeError("Synthetic transport qualification or fallback failed.")
    return {
        "format": "book-age-trial/v1",
        "source": "synthetic",
        "selection_applied": False,
        "paired": paired,
        "after_disconnect": after,
    }


class _TrialParser(argparse.ArgumentParser):
    def error(self, message):
        # argparse includes invalid arguments verbatim, which could expose a path or token.
        super().error("Choose --synthetic or provide --recording FILE with --as-of-ms INTEGER.")


def main(argv=None) -> int:
    parser = _TrialParser(prog="python -m bench.book_age", description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--synthetic", action="store_true")
    source.add_argument("--recording", type=Path)
    parser.add_argument("--as-of-ms", type=int)
    args = parser.parse_args(argv)
    if args.synthetic != (args.as_of_ms is None):
        parser.error("Supply --as-of-ms only with a local recording and always for that source.")
    if args.synthetic:
        result = synthetic()
    else:
        try:
            if not args.recording.is_file():
                raise ValueError
            with args.recording.open("rb") as handle:
                snapshot = replay(handle.read(MAX_BYTES + 1), args.as_of_ms)
        except (OSError, ValueError, RecursionError):
            print("Local recording unavailable or invalid. No results produced.", file=sys.stderr)
            return 2
        result = {
            "format": "book-age-trial/v1",
            "source": "unverified_local_recording",
            "selection_applied": False,
            "snapshot": snapshot,
        }
    print(json.dumps(result, sort_keys=True, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
