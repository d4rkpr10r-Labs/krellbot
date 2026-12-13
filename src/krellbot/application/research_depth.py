"""An isolated, as-of comparison for a single next-open research order."""

from decimal import Decimal, localcontext

from krellbot.application.observation_store import ObservationStore
from krellbot.application.research_portfolio import market_identity
from krellbot.application.spot_capture import INTERVAL_MS
from krellbot.application.spot_depth import recorded_book
from krellbot.application.spot_variants import _digest
from krellbot.data.spot_books import supported
from krellbot.domain.spot_fill_models import declaration
from krellbot.execution.spot_depth import walk


def compare(home, stamp, model, receipt, legs, *, job_id):
    """Use only the first non-stop leg at the open. Intrabar stop times are unknown."""
    venue, pair = receipt["venue"], receipt["pair"]
    market = market_identity(venue, pair)
    if not supported(venue, pair) or market is None or not isinstance(legs, list) or not legs:
        raise ValueError
    original = legs[0]
    report = {
        "schema_version": "1",
        "job_id": job_id,
        "venue": venue,
        "pair": pair,
        "base": market[0],
        "quote": market[1],
        "bar_ts": stamp,
        "run_id": model["run_id"],
        "receipt_sha256": model["receipt_canonical_sha256"],
        "original": original,
        "other_legs": len(legs) - 1,
        "status": "unknown",
    }
    if original["is_stop"] is not False:
        return {**report, "reason": "stop_timing"}
    if not ObservationStore.exists(home):
        return {**report, "reason": "missing"}
    archive = ObservationStore(home, read_only=True)
    row = archive.at_or_before(f"spot-{venue}", pair, stamp)
    if row is None:
        return {**report, "reason": "missing"}
    age = stamp - row["observed_ms"]
    report.update(sequence=row["sequence"], age_ms=age)
    if row["gap"] is not None:
        return {**report, "reason": "gap"}
    if not 0 <= age <= INTERVAL_MS:
        return {**report, "reason": "stale"}
    book = recorded_book(row)
    fill = walk(book, side=original["side"], quantity=Decimal(original["qty"]), limit=None, fee_bps=receipt["fee_bps"])
    with localcontext() as ctx:
        ctx.prec = 72
        side = "asks" if original["side"] == "buy" else "bids"
        unused = sum((Decimal(qty) for _, qty in fill.pop("remaining_depth")[side]), Decimal(0))
    report.update(
        **fill,
        fill_model={**declaration("depth_constrained", None), "size": "observed_depth_only"},
        book_sha256=_digest(book),
        ordered_fill_sha256=_digest(fill["legs"]),
        ledger_delta_sha256=_digest([fill["cash_delta"], fill["quantity_delta"]]),
        unused=format(unused, "f"),
        truncated=book["truncated"],
    )
    return {**report, "study_sha256": _digest(report)}


def replay_selection(state, order):
    """Recompute the original comparison before the trial. A new as-of book changes its identity."""
    from krellbot.application.spot_depth import simulate

    reference = order["research"]
    job, stamp = reference["job_id"], reference["bar_ts"]
    report = compare(state.home, stamp, *state.jobs.depth_source(job, stamp), job_id=job)
    if (
        report["status"] == "unknown"
        or report["study_sha256"] != reference["study_sha256"]
        or any(report[k] != order[k] for k in ("venue", "pair", "sequence", "side"))
        or report["original"]["qty"] != order["quantity"]
        or order["limit"] is not None
    ):
        raise ValueError
    return simulate(state.home, **{**order, "research": report})
