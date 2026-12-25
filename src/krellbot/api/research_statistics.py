"""Read local, receipt-bound research inputs without submitting another job."""

from krellbot.api.jobs import JobManager, receipt_canonical_sha256
from krellbot.application.research_resampling import resample, study_binding


def study(jobs: JobManager, job_id: str, seed: int) -> dict | None:
    try:
        analytics = jobs.analytics_for(job_id)
        if not analytics:
            return None
        proof = jobs.study_evidence_for(job_id)
        if proof is None:
            return None
        run = jobs.run_for(job_id)["run"]
        result = jobs.result_for(job_id)
        receipt = result["legacy_receipt"]
        trace = result["trace"]
        digest = receipt_canonical_sha256(receipt)
        trades = analytics["trades"]
        if (
            not isinstance(receipt, dict)
            or not isinstance(trace, list)
            or not (run["receipt_canonical_sha256"] == digest == analytics["receipt_canonical_sha256"])
            or not run["run_id"]
            or run["run_id"] != analytics["run_id"]
            or analytics["basis"] != "backtest"
            or analytics["bar_count"] != len(trace)
            or (trades is not None and not isinstance(trades, list))
            or analytics["risk"]["trade_count"] != (len(trades) if trades is not None else None)
        ):
            return None

        def verified(inputs: str) -> bool:
            return study_binding(job_id, run["run_id"], digest, inputs) == proof

        return {
            "job_id": job_id,
            "receipt_canonical_sha256": digest,
            **resample(trades, trace, seed, verify=verified),
        }
    except (ArithmeticError, KeyError, TypeError, ValueError, IndexError, RecursionError):
        return None
