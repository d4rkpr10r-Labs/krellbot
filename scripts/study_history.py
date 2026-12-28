"""Prepare one native history entry in a new private home for an untimed study preflight."""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import time
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from krellbot.api.jobs import JOB_KIND_RESEARCH_BACKTEST, JOB_STATES_TERMINAL, JobManager
from krellbot.application.research import ResearchRequest, ResearchService
from krellbot.application.strategy import StrategyDraftService
from krellbot.predictions.replay_history import history, reopen_replay, save_replay

# Reviewed synthetic inputs from scripts.study_cases. Never use a supplied index
# as authority. Each value hashes the canonical map of filename to SHA-256.
INPUTS = {
    "kalshi-A": "137e58e5870cc94e61b253626ba9efac4b87c18956a11b5db210647422611adb",
    "kalshi-B": "6933a7a8b884bc6b28a16c69b59ae690582b407ec756780e010b27455e7f2391",
    "polymarket-A": "8e02a6047d7fe7a6726644cc06b36f946911a66520ac5f997a6999a4d6ded3fb",
    "polymarket-B": "53a4091ea298d9e764e51e6e578338f87a4424c503f091ced10828fd3988ec19",
    "spot-A": "212a6493ea95def2121ae55148bd4501c9703593fb24752a82b3b5e53063593a",
    "spot-B": "c4964f4cef4f6244c93cc9dd440e85259aafdbf740227723b6e972f369255a5c",
}


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def read(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_nlink != 1:
        raise ValueError
    with path.open("rb") as stream:
        raw = stream.read(65537)
    if len(raw) > 65536:
        raise ValueError
    return raw


def selected_inputs(package, case):
    folder = package / "moderator" / case
    if folder.is_symlink() or folder.parent.is_symlink():
        raise ValueError
    names = (
        ("pack.json", "settings.json", "candles.csv") if case.startswith("spot") else ("pack.json", "recording.json")
    )
    raw = {name: read(folder / name) for name in names}
    if digest(canonical({k: digest(v) for k, v in raw.items()})) != INPUTS[case]:
        raise ValueError
    # Never deserialize a claimed result. It is only compared to fresh native output.
    return raw, read(folder / "result.json")


def submit(home, request):
    manager = JobManager(home=home)
    try:
        job = manager.submit(kind=JOB_KIND_RESEARCH_BACKTEST, correlation_id="offline", request=request)
        deadline = time.monotonic() + 30
        while job.state not in JOB_STATES_TERMINAL:
            if time.monotonic() >= deadline:
                raise ValueError
            time.sleep(0.01)
            job = manager.get(job.id)
        if job.state != "succeeded":
            raise ValueError
        return job.id
    finally:
        # This one-use manager has no public shutdown method. No application
        # manager is borrowed and the temporary directory outlives the worker.
        manager._stop.set()
        manager._wake.set()
        for worker in getattr(manager, "_workers", (manager._worker,)):
            if worker is not None:
                worker.join()


def spot(home, files, raw):
    pack, tape = files / "pack.json", files / "candles.csv"
    pack.write_bytes(raw["pack.json"])
    tape.write_bytes(raw["candles.csv"])
    settings = json.loads(raw["settings.json"])
    if settings.pop("fill_model") != "next_open":
        raise ValueError
    inputs = {**settings, "pack_path": pack, "dataset_csv": tape}
    request = ResearchRequest(**{**inputs, "starting_cash": Decimal(settings["starting_cash"])})
    run = ResearchService(files, analytics=True).run(request)
    if not run.ok or not run.analytics or not run.legacy_receipt:
        raise ValueError
    job_id = submit(home, {**inputs, "pack_path": str(pack), "dataset_csv": str(tape)})
    # Prove that ordinary history survives opening a new manager. Only the job
    # manager writes history, never a copied receipt or imported database.
    restored = JobManager(home=home)
    result = restored.result_for(job_id)
    analytics = restored.analytics_for(job_id)
    if (
        [j.id for j in restored.list_jobs()] != [job_id]
        or not result
        or not analytics
        or result["legacy_receipt"] != run.legacy_receipt
        or result["trace"] != run.detail["trace"]
        or analytics["trades"] != run.analytics["trades"]
    ):
        raise ValueError
    # The trace names fast_sma and slow_sma. Their lengths must also be
    # discoverable in the ordinary strategy inspector, without arming a pack.
    draft = StrategyDraftService(home=home).create(json.loads(raw["pack.json"]))
    if draft["state"] != "draft" or draft["runnable"] or draft["revision_id"] != run.legacy_receipt["pack_sha256"]:
        raise ValueError
    return {"receipt": run.legacy_receipt, "detail": run.detail, "trades": run.analytics["trades"]}


def event(home, raw):
    strategy = {"pack": json.loads(raw["pack.json"]), "pack_revision": digest(raw["pack.json"])}
    recording = json.loads(raw["recording.json"])
    result = save_replay(home, recording, strategy, recording_sha256=digest(raw["recording.json"]))
    ref = result.pop("reference")
    if history(home) != [ref]:
        raise ValueError
    opened = reopen_replay(home, ref)
    step = opened["steps"][-1]
    account = result["account"]
    (order,) = account["orders"]
    (level,) = recording["observations"][-1]["book"]["yes_asks"]
    if (
        opened["evidence"] != result["evidence"]
        or opened["market_id"] != recording["market_id"]
        or opened["funding"] != account["funding"]
        or step["position"] != "open"
        or step["intent"] != "buy_yes"
        or step["cost"] != account["positions"][0]["cost_basis"]
        or opened["currency"] != recording["observations"][-1]["market"]["payoff"]["currency"]
        or step["cash"] != account["cash"]
        or step["fee"] != account["fees"]
        or step["limit"] != order["limit_price"]
        or step["requested"] != order["requested"]
        or step["filled"] != order["filled"]
        or step["ask"] != level["price"]
        or step["size"] != level["quantity"]
    ):
        raise ValueError
    return result


def prepare(package, case, destination):
    if package.is_symlink() or destination.is_symlink() or destination.exists():
        raise ValueError
    package, destination = package.resolve(strict=True), destination.resolve()
    checkout = Path(__file__).resolve().parents[1]
    if package.is_relative_to(checkout) or destination.is_relative_to(checkout) or destination.is_relative_to(package):
        raise ValueError
    raw, claimed = selected_inputs(package, case)
    with TemporaryDirectory() as work:
        files = Path(work)
        home = files / "home"
        home.mkdir(mode=0o700)
        report = spot(home, files, raw) if case.startswith("spot") else event(home, raw)
        if canonical(report) != claimed:
            raise ValueError
        destination.mkdir(mode=0o700)
        try:
            shutil.copytree(home, destination, dirs_exist_ok=True)
        except BaseException:
            shutil.rmtree(destination, ignore_errors=True)
            raise


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path, help="Verified private six-case directory")
    parser.add_argument("case", choices=sorted(INPUTS))
    parser.add_argument("destination", type=Path, help="New private home outside the package and checkout")
    args = parser.parse_args(argv)
    try:
        prepare(args.package, args.case, args.destination)
    except (OSError, KeyError, TypeError, ValueError, ArithmeticError, IndexError, RuntimeError):
        parser.exit(1, "Preflight refused. Check case files, engine version and the new private home.\n")
    print("One synthetic run reopened in preflight. 0 participants. Human verification still required.")


if __name__ == "__main__":
    main()
