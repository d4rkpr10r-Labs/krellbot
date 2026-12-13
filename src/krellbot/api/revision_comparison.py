"""Project only mutually comparable development backtests, verified by revision."""

import hashlib
import math
import re
from decimal import Decimal
from pathlib import Path

from krellbot.api.jobs import JobManager, compute_run_id, receipt_canonical_sha256
from krellbot.application.research import holdout_lock_key
from krellbot.application.strategy import StrategyDraftService
from krellbot.backtest.receipt import pack_sha256
from krellbot.research.holdout_locks import HoldoutLockRefusal, check_holdout_lock
from krellbot.strategy_ir.v1 import strip_editor

_RECEIPT_TERMS = (
    "pack_sha256",
    "data_manifest_sha256",
    "engine_version",
    "venue",
    "pair",
    "tf",
    "fee_bps",
    "slippage_bps",
    "slippage_mult",
)


def _verified(home, jobs, service, item, expected):
    job_id, run, receipt = item
    try:
        request = run["request"]
        revision = request["revision_id"]
        inputs = run["inputs"]
        common = {k: v for k, v in inputs.items() if k != "pack_sha256"}
        if (
            "confirmation" in request
            or "holdout_reveal" in run
            or run["state"] != "succeeded"
            or not re.fullmatch("[a-f0-9]{64}", revision)
            or (expected and any(expected[k] != v for k, v in common.items()))
            or compute_run_id(**inputs) != run["run_id"]
            or any(receipt[k] != inputs[k] for k in _RECEIPT_TERMS)
            or receipt_canonical_sha256(receipt) != run["receipt_canonical_sha256"]
        ):
            return None
        draft = service.get(revision)
        pack = draft["pack"]
        if (
            hashlib.sha256(service.canonical_bytes(revision)).hexdigest() != revision
            or pack_sha256(strip_editor(pack)) != inputs["pack_sha256"]
            or request["strategy_id"] != pack["id"]
        ):
            return None
        clock = jobs.revision_terms(job_id)
        if not clock:
            return None
        common.update(clock)
        if expected:
            if Decimal(common["starting_cash"]) != Decimal(expected["starting_cash"]):
                return None
            common["starting_cash"] = expected["starting_cash"]
            if common != expected:
                return None
        key = holdout_lock_key(pack, venue=inputs["venue"], pair=inputs["pair"], timeframe=inputs["tf"])
        if key is None:
            return None
        check_holdout_lock(
            home,
            key,
            declared=None,
            scored_from_ms=clock["first_bar_ms"],
            scored_to_ms=clock["last_bar_ms"],
            confirmation=False,
        )
        metrics = receipt["metrics"]
        prices = {
            "return_pct": metrics["total_return_pct"],
            "drawdown_pct": metrics["max_drawdown_pct"],
            "buy_hold_pct": metrics["buy_and_hold"]["total_return_pct"],
            "exposure_pct": metrics["exposure_pct"],
        }
        if (
            not all(type(x) in (float, int) and math.isfinite(x) for x in prices.values())
            or type(metrics["trade_count"]) is not int
            or metrics["trade_count"] < 0
        ):
            return None
        return common, {
            "revision_id": revision,
            "strategy_id": pack["id"],
            "job_id": job_id,
            "pack_sha256": inputs["pack_sha256"],
            "run_id": run["run_id"],
            "receipt_sha256": run["receipt_canonical_sha256"],
            "trade_count": metrics["trade_count"],
            **prices,
        }
    except (KeyError, TypeError, ValueError, OSError, ArithmeticError, RecursionError, HoldoutLockRefusal):
        return None


def compare(home: Path, jobs: JobManager, job_id: str) -> dict | None:
    records = jobs.revision_candidates()
    service = StrategyDraftService(home=home)
    anchor = next((item for item in records if item[0] == job_id), None)
    baseline = _verified(home, jobs, service, anchor, None) if anchor is not None else None
    if baseline is None:
        return None
    terms, row = baseline
    selected = {row["revision_id"]: row}
    for candidate in records:
        if candidate[0] == job_id:
            continue
        verified = _verified(home, jobs, service, candidate, terms)
        if verified:
            selected.setdefault(verified[1]["revision_id"], verified[1])
    return {"basis": "development", "terms": terms, "revisions": list(selected.values())}
