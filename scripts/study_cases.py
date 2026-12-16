"""Rebuild the Krellbot half of the private C-11 comparison using synthetic inputs."""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
from datetime import datetime, timezone
from decimal import Context, Decimal, localcontext
from pathlib import Path
from tempfile import TemporaryDirectory

from krellbot import __version__
from krellbot.application.research import ResearchRequest, ResearchService
from krellbot.pack.event_contract import pack_from_run
from krellbot.packs.catalogue import list_examples
from krellbot.predictions.replay import replay
from scripts import competitive_trial as trial
from scripts import study_packet

PROJECT = Path(__file__).resolve().parents[1]
EXAMPLES = PROJECT / "frontend/src/features/markets/waitExamples.json"
HOUR = 3_600_000


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def utc(ms):
    return datetime.fromtimestamp(ms // 1000, tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def spot(form):
    pack = next(e["pack"] for e in list_examples() if e["id"] == "starter-dual-ma-crossover")
    # The two windows have the same number of bars and the same rule and costs.
    # A gap follows the entry candle so even a zero-slippage fill can miss the stop.
    start, level, gap = (1767225600000, 100, 96) if form == "A" else (1769904000000, 110, 103)
    prices = [level + 1] * 20 + [level - 1] * 10 + [level + 8] * 4 + [gap] * 2
    tape = "ts_ms,open,high,low,close,volume\n" + "".join(
        f"{start + HOUR * i},{p},{p + 1},{p - 1},{p},100\n" for i, p in enumerate(prices)
    )
    settings = {"venue": "kraken", "pair": "SUIUSD", "timeframe": "1h", "fee_bps": 40, "slippage_bps": 0}
    files = {
        "pack.json": encode(pack),
        "candles.csv": tape.encode(),
        "settings.json": encode({**settings, "starting_cash": "1000", "fill_model": "next_open"}),
    }
    with TemporaryDirectory() as work:
        home = Path(work)
        for name, raw in files.items():
            (home / name).write_bytes(raw)
        result = ResearchService(home, analytics=True).run(
            ResearchRequest(
                pack_path=home / "pack.json", dataset_csv=home / "candles.csv", starting_cash=Decimal(1000), **settings
            )
        )
    if not result.ok or not result.analytics or not result.legacy_receipt:
        raise ValueError("Spot research unavailable.")
    trace, trades = result.detail["trace"], result.analytics["trades"]
    (trade,) = trades
    (signal,) = [r for r in trace if r["target"]["reason"] == "entry"]
    if (
        pack["entry"] != ["fast_sma", "crosses_above", "slow_sma"]
        or trade["entry_ts_ms"] != signal["bar_ts"] + HOUR
        or result.legacy_receipt["pack_sha256"] != digest(files["pack.json"])
        or trade["exit_ts_ms"] <= trade["entry_ts_ms"]
        or trade["exit_kind"] != "stop"
        or Decimal(trade["exit_price"]) >= Decimal(trade["planned_stop"])
    ):
        raise ValueError("Expected one crossover followed by a later gap stop.")
    files["result.json"] = encode({"receipt": result.legacy_receipt, "detail": result.detail, "trades": trades})
    fast, slow = (pack["indicators"][key]["len"] for key in ("fast_sma", "slow_sma"))
    return files, (
        f"Bar starting {utc(signal['bar_ts'])}. At its close the {fast}-hour SMA crossed above the {slow}-hour SMA.",
        (
            f"Bought at the next open {utc(trade['entry_ts_ms'])} for {trade['entry_price']} USD per SUI. "
            f"Entry fee {trade['entry_fee']} USD."
        ),
        (
            f"Stop {trade['planned_stop']} USD. A later open gapped below the trigger. Sold at {trade['exit_price']} USD "
            f"on {utc(trade['exit_ts_ms'])}. A stop cannot guarantee its execution price."
        ),
    )


def event(provider, form):
    # Reuse the offline examples' instrument schemas and fee terms, never their answers.
    template = json.loads(EXAMPLES.read_bytes())[provider]
    recording = template["recording"]
    n = 1 if form == "A" else 2
    # A participant may see form B on both providers. Keep their answers distinct.
    case = n if provider == "kalshi" else n + 2
    start = 1796256000000 + case * 3 * HOUR
    symbol = f"KXFIXTURE-26DEC-T{40 + n}" if provider == "kalshi" else str(9100 + n)
    recording["market_id"] = symbol
    first, _, last = recording["observations"]
    recording["observations"] = [first, last]
    for i, frame in enumerate(recording["observations"]):
        book, market = frame["book"], frame["market"]
        frame["captured_at_ms"] = market["observed_at_ms"] = book["observed_at_ms"] = start + i * 2000
        market["id"]["market_ticker"] = symbol
        if provider == "kalshi":
            market["event_ticker"] = "KXFIXTURE-26DEC"
            market["title"] = market["yes_label"] = f"Synthetic reading of {40 + n} degrees or higher"
        else:
            market["event_ticker"] = str(7100 + n)
            market["title"] = f"Will synthetic station {n} close on time?"
            instrument = {
                "version": "v1",
                "provider": provider,
                "market_id": symbol,
                "condition_id": "0x" + digest(symbol.encode()),
                "yes_asset_id": f"81{n}",
                "no_asset_id": f"82{n}",
            }
            frame["instrument"] = book["instrument"] = instrument
        ask = (47, 56, 43, 52)[case - 1] - i
        for side, cents in (("yes_bids", ask - 4), ("yes_asks", ask), ("no_bids", 100 - ask), ("no_asks", 104 - ask)):
            book[side] = [{"price": f"0.{cents:02}", "quantity": str(10 + 2 * case)}]
    pack = pack_from_run(
        {
            **template["strategy"],
            "run_id": f"sample-{n}",
            "provider": provider,
            "market_id": symbol,
            "as_of_ms": start - 1000,
            "expires_at_ms": start + 120000,
            "quantity": str(4 + case),
        }
    )
    raw = encode(pack)
    report = replay(recording, {"pack": pack, "pack_revision": digest(raw)})
    account = report["account"]
    (order,) = account["orders"]
    (position,) = account["positions"]
    (level,) = last["book"]["yes_asks"]
    unit = last["market"]["payoff"]["currency"]
    if (
        [e["status"] for e in report["events"]] != ["waiting", "filled"]
        or report["sha256"] != digest(encode(recording))
        or report["pack_sha256"] != digest(raw)
        or order["intent"] != "buy_yes"
        or order["filled"] != order["requested"]
        or Decimal(level["quantity"]) < Decimal(order["filled"])
        or Decimal(level["price"]) >= Decimal(order["limit_price"])
        or position["status"] != "open"
        or Decimal(account["cash"])
        != Decimal(account["funding"]) - Decimal(position["cost_basis"]) - Decimal(account["fees"])
    ):
        raise ValueError("Expected a later book, full YES fill and open position.")
    return {"recording.json": encode(recording), "pack.json": raw, "result.json": encode(report)}, (
        f"Contract {symbol}. Buy {order['requested']} YES with limit {order['limit_price']}.",
        (
            f"The later ask {level['price']} was below the limit. Its size {level['quantity']} covered all "
            f"{order['filled']} contracts."
        ),
        (
            f"Starting cash {account['funding']} less {position['cost_basis']} cost and {account['fees']} fee "
            f"leaves {account['cash']} {unit}. Position open, settlement unknown."
        ),
    )


def sheet(rows):
    out = io.StringIO(newline="")
    writer = csv.writer(out)
    writer.writerow(study_packet.KEYS)
    writer.writerows(rows)
    return out.getvalue().encode()


def build():
    cases, answers = {}, []
    outputs = {
        "participant/spot.txt": (trial.SPOT + "\n").encode(),
        "participant/event.txt": (trial.EVENT + "\n").encode(),
    }
    outputs["templates/keys.csv"] = sheet(
        [trial.VERSION, task, *([""] * (len(study_packet.KEYS) - 2))] for task in study_packet.tasks(trial)
    )
    for market, peer in trial.PEERS.items():
        for form in "AB":
            task = f"{peer}/krellbot/{form}"
            name = f"{market}-{form}"
            files, key = spot(form) if market == "spot" else event(market, form)
            hashes = {path: digest(data) for path, data in files.items()}
            cases[task] = {"folder": name, "sha256": hashes}
            answers.append([trial.VERSION, task, __version__, "", hashes["result.json"], *key, "", ""])
            for path, data in files.items():
                outputs[f"moderator/{name}/{path}"] = data
    outputs["moderator/answers.csv"] = sheet(answers)
    outputs["moderator/index.json"] = encode(
        {"protocol": trial.VERSION, "engine": __version__, "source": "synthetic", "cases": cases}
    )
    return outputs


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("prepare", "verify"))
    parser.add_argument("directory", type=Path)
    args = parser.parse_args(argv)
    try:
        root = args.directory.resolve()
        if root.is_relative_to(PROJECT) or args.directory.is_symlink():
            raise ValueError
        with localcontext(Context(prec=28)):
            package = build()
        if args.command == "prepare":
            root.mkdir(mode=0o700)
            for path, data in package.items():
                dest = root / path
                dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                with dest.open("xb") as stream:
                    stream.write(data)
        else:
            # The two prompts are public to the participant, the sibling key is not.
            if os.name == "posix" and root.stat().st_mode & 0o077:
                raise ValueError
            folders = {root / folder for name in package for folder in Path(name).parents}
            actual = set()
            for folder in sorted(folders):
                if folder.is_symlink() or not folder.is_dir():
                    raise ValueError
                # Unlike rglob, iterdir raises if an expected directory cannot be read.
                for path in folder.iterdir():
                    if path.is_symlink():
                        raise ValueError
                    if path in folders:
                        continue
                    if not path.is_file() or path.stat().st_nlink != 1:
                        raise ValueError
                    actual.add(path.relative_to(root).as_posix())
            if actual != set(package) or any(
                (root / path).stat().st_size != len(data) or (root / path).read_bytes() != data
                for path, data in package.items()
            ):
                raise ValueError
        print("Six synthetic Krellbot cases. 0 participants. No peer evidence, study verdict or approvals.")
    except (OSError, ValueError, KeyError, TypeError, ArithmeticError):
        parser.exit(
            1,
            "Check the version, native evidence and private directory. Prepare only outside the checkout in a new directory.\n",
        )


if __name__ == "__main__":
    main()
