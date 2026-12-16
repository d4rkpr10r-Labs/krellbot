"""Operator-only collection on Joe's designated Linux machine."""

import argparse
import json
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from contextlib import contextmanager
from pathlib import Path
from platform import system as platform
from time import sleep as delay

from bench.book_age import replay
from krellbot import paths
from krellbot.application.markets import _MARKET_IDS
from krellbot.application.observation_measurements import MeasuredBooks, _target
from krellbot.data import spot_books
from krellbot.data.stream_snapshots import StreamBooks
from krellbot.data.stream_worker import SocketSnapshots
from krellbot.predictions.kalshi import KalshiPublic
from krellbot.predictions.polymarket import PolymarketPublic, valid_recorded_identity
from krellbot.predictions.public_http import PredictionReadError, PublicPredictionTransport


def milliseconds():
    return time.time_ns() // 1_000_000


def revision():
    root = Path(__file__).resolve().parents[1]
    if subprocess.check_output(["git", "status", "--porcelain"], cwd=root):
        raise ValueError
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    # These pins must come from Joe's recorded designation, never from discovery.
    host = os.environ.get("JOE_NAMED_HOST")
    if not host or host != socket.gethostname() or len(head) != 40 or head != os.environ.get("JOE_TRIAL_SHA"):
        raise ValueError
    return head


class PassExpired(Exception):
    pass


@contextmanager
def deadline():
    def stop(*args):
        raise PassExpired

    old = signal.signal(signal.SIGALRM, stop)
    try:
        signal.alarm(25)
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old)


def collect(source, output):
    with source.open("rb") as handle:
        blob = handle.read(4097)
    if len(blob) > 4096:
        raise ValueError
    markets = json.loads(blob, object_pairs_hook=spot_books._unique)
    if not isinstance(markets, dict) or markets.keys() != {"kalshi", "polymarket"}:
        raise ValueError
    ticker, identity = markets["kalshi"], markets["polymarket"]
    if not isinstance(ticker, str) or not _MARKET_IDS["kalshi"].fullmatch(ticker):
        raise ValueError
    if not isinstance(identity, dict) or not valid_recorded_identity(identity, identity.get("market_id")):
        raise ValueError
    key = identity["market_id"]
    head = revision()
    output.mkdir(mode=0o700)
    paths.atomic_write(output / "revision.txt", (head + "\n").encode())
    stream = StreamBooks(SocketSnapshots(), clock_ms=milliseconds, mode="stream")
    recorder = MeasuredBooks(output, "compare", stream)
    kalshi = KalshiPublic(PublicPredictionTransport("kalshi"), clock_ms=milliseconds)
    poly = PolymarketPublic(PublicPredictionTransport("polymarket"), now_ms=milliseconds)
    books = (
        ("kalshi", ticker, lambda: kalshi.get_book(ticker), None),
        ("polymarket", key, lambda: poly.get_identified_book(key, identity), identity),
        ("coinbase", "BTC-USD", lambda: spot_books.observe("coinbase", "BTC-USD"), None),
        ("kraken", "XBTUSD", lambda: spot_books.observe("kraken", "XBTUSD"), None),
    )
    for index in range(30):
        if index:
            delay(17)
        with deadline():
            for provider, market, read, instrument in books:
                try:
                    recorder.read(provider, market, read, instrument)
                except PredictionReadError as exc:
                    if exc.status == 429:
                        raise
                    # The recorder already persisted the missing pair.
                except ValueError:
                    # Malformed provider response. Keep the missing observation.
                    continue
    snapshot = replay(_target(output, False).read_bytes(), milliseconds())
    result = {"revision": head, "source": "private_book_trial", "selection_applied": False, "snapshot": snapshot}
    paths.atomic_write(output / "report.json", json.dumps(result, sort_keys=True).encode())


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--machine", required=True)
    parser.add_argument("--markets", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if platform() != "Linux" or args.machine != socket.gethostname() or urllib.request.getproxies():
            raise ValueError
        if os.environ.get("KRELLBOT_PREDICTIONS_OFFLINE") or not args.markets.is_file():
            raise ValueError
        for path in (args.markets, args.output):
            if not path.is_absolute() or path.resolve().is_relative_to(Path(__file__).resolve().parents[1]):
                raise ValueError
        if not args.output.parent.is_dir():
            raise ValueError
        collect(args.markets, args.output)
    except (
        OSError,
        ValueError,
        TypeError,
        RecursionError,
        PassExpired,
        PredictionReadError,
        subprocess.CalledProcessError,
    ):
        print("Private trial halted. Preserve any partial recording and check the runbook.", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
