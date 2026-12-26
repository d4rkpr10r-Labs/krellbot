"""Replay one joint pack 3 in isolated paper, through the frozen BTC study (ADR 1305).

Only the Markets joint routes (`api/joint.py`, `api/studies.py`) call it, never a run or command.
The pack's forecast is the study's `spot` alternative, its prior and the BTC probe averaged with equal weight, and
its paper execution is that alternative's: main's exact prediction replay in its own
temporary ledger, filled only from fresh depth strictly after the decision. Every clock,
skip, block and refusal is the study's, so withheld forecasts, their event families and
holdout locks hold here too. Nothing is written to the home: it is read once each for the
forecast registry's masked list, the sealed holdout with its family links and the holdout
locks. The receipt carries the study's label for a decision the study does not judge, such
as `too_late` with `outcome_known`, whose paper execution can still show a fill and a
payout. It never says whether the blend helped or failed: one decision is not a score. A
receipt is simulated research evidence about recorded data, never market performance, and
a receipt from elsewhere grants no trust: compare it only with a local rerun (`verify`).
"""

from __future__ import annotations

from krellbot.application.cross_market_study import _JUDGED, study
from krellbot.pack.joint import check_joint
from krellbot.research import experiment_manifest as manifest

RECEIPT = "krellbot.joint-paper.v1"
_INPUTS = frozenset({"recording", "spot"})


def study_case(pack, inputs):
    """The one study case of a joint pack's paper decision on ``inputs``: one event recording and one spot history.

    The mapping, the event contract and both clocks come from the pack, never from the inputs. Raises ValueError for
    a pack that does not lint or malformed inputs.
    """
    if check_joint(pack):
        raise ValueError("Choose a joint pack that passes lint.")
    if not isinstance(inputs, dict) or set(inputs) != _INPUTS:
        raise ValueError("Supply exactly one event recording and one spot history.")
    return {
        "recording": inputs["recording"],
        "mapping": pack["spot_input"],
        "spot": inputs["spot"],
        "pack": pack["event_contract"],
        "decision_ms": pack["decision_ms"],
        "as_of_ms": pack["as_of_ms"],
    }


def receipt_of(pack, inputs, report):
    """The receipt of the decision ``report``, a study of ``study_case(pack, inputs)`` alone, gives the pack.

    Raises ValueError for a recorded contract whose terms digest is not the pack's ``rules_digest``.
    """
    (row,) = report["decisions"]
    contract = row["contract"]
    # The study records a contract for every decision it evaluates, and so for every paper run.
    if contract is not None and contract["rules_digest"] != pack["rules_digest"]:
        raise ValueError("The recorded contract terms are not the ones this pack names.")
    body = {
        "format": RECEIPT,
        "engine": report["engine"],
        "pack_sha256": manifest.digest(pack),
        "recording_sha256": manifest.digest(inputs["recording"]),
        "spot_sha256": manifest.digest(inputs["spot"]),
        "contract_sha256": None if contract is None else contract["contract_sha256"],
        "study_sha256": report["study_sha256"],
        # Blocked, too late, skipped or unknown, with the study's reason. A judged decision has no label.
        "label": None if row["effect"] in _JUDGED else {"effect": row["effect"], "reason": row["reason"]},
        "probe": row["probe"],
        "probability_yes": row["probabilities"]["spot"],
        "paper": row["executions"]["spot"],
    }
    return {**body, "receipt_sha256": manifest.digest(body)}


def replay(home, pack, inputs):
    """The receipt of one joint pack's paper decision on ``inputs``: one event recording and one spot history.

    Raises ValueError for a pack that does not lint, malformed inputs, or a recorded contract whose terms
    digest is not the pack's ``rules_digest``. `ExperimentRefused`, a kind of ValueError, refuses the
    replay when the home's forecast records, a sealed holdout's family links or the holdout locks
    cannot be read.
    """
    return receipt_of(pack, inputs, study(home, [study_case(pack, inputs)]))


def verify(home, pack, inputs, receipt):
    """Whether ``receipt`` is exactly this home's replay of ``pack`` on ``inputs``. Raises as `replay` does."""
    return receipt == replay(home, pack, inputs)
