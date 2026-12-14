"""A caller's decimal settings cannot change recorded spot fill evidence."""

from decimal import ROUND_FLOOR, Decimal, Overflow, localcontext

import pytest

from krellbot.application.observation_store import ObservationStore
from krellbot.application.spot_depth import simulate
from krellbot.execution.spot_depth import walk_queue
from tests.test_depth_constrained_fills import BOOK


def _record(home):
    archive = ObservationStore(home)
    for at in (1789999900000, 1789999915000):
        sample = dict(
            BOOK,
            schema_version="1",
            venue="coinbase",
            pair="ETH-USD",
            observed_ms=at,
            source_sequence="42",
            payload_sha256="a" * 64,
            max_levels_per_side=50,
            truncated=False,
            status="observed",
        )
        assert archive.append(
            "spot-coinbase",
            "ETH-USD",
            sample=sample,
            observed_ms=at,
            next_due_ms=at + 15000,
            expires_ms=None,
            rules_digest=None,
            gap=None,
        )


def _replay(home, limit=None, queue=None):
    return simulate(
        home,
        venue="coinbase",
        pair="ETH-USD",
        sequence=1,
        side="buy",
        quantity="1",
        limit=limit,
        queue=queue,
        sensitivity={"model": "recorded_latency_v1", "delay_ms": 15000},
    )


# Receipt and study digests from the original 72-digit calculation with standard defaults.
@pytest.mark.parametrize(
    "limit,queue,receipt,study",
    [
        (
            None,
            None,
            "e8ee6654a9a155ef73d806a9e584e808c692cfced9ec83903350171724b77ad6",
            "d0379a0d13cdc7d6ded88b389f80fb8b9d498da9b4fe3965342fea9927a66df7",
        ),
        (
            "99",
            None,
            "51e6e0e77fa6df8c12f920cb9098ecf4aabfd52908ee2ea14e31f50b34af5662",
            "a5582ab01d61686a923e5c5c494906141a8bf5cbd33bdfb298a7f028f84834f8",
        ),
        (
            None,
            {"model": "fifo_takers_v1", "ahead": "0.5", "repeats": 3},
            "345e0cd10d4f08277c21643e5fbdb3acc0ed8c37022ce4723f3521510e56362e",
            "586fb6525ec5dfc10b081b60812c41b30f39df4e929f14d18be44e3befeecfea",
        ),
    ],
    ids=["filled", "limit-unfilled", "fifo-partial"],
)
def test_recorded_book_and_delay_evidence_ignore_caller_rounding(home, limit, queue, receipt, study):
    _record(home)
    baseline = _replay(home, limit, queue)
    assert baseline["receipt_sha256"] == receipt
    assert baseline["sensitivity"]["study_sha256"] == study
    with localcontext() as caller:
        caller.rounding = ROUND_FLOOR
        assert _replay(home, limit, queue) == baseline
        assert caller.rounding == ROUND_FLOOR


def test_exponent_trap_cannot_break_an_ordinary_fill(home):
    _record(home)
    baseline = _replay(home)
    with localcontext() as caller:
        caller.Emax = 1
        caller.traps[Overflow] = True
        caller.clear_flags()
        assert _replay(home) == baseline
        assert caller.Emax == 1 and caller.traps[Overflow] and not any(caller.flags.values())


def test_fifo_totals_have_independent_exponent_range_even_without_a_fill():
    # Each unfilled order fits in one digit. Their sum requires two.
    with localcontext() as caller:
        caller.Emax = 0
        caller.traps[Overflow] = True
        row = walk_queue(
            BOOK, side="buy", quantity=Decimal(9), limit=Decimal(99), fee_bps=0, ahead=Decimal(0), repeats=2
        )
        assert row["requested"] == row["remaining"] == "18"
        assert row["filled"] == "0"
        assert caller.Emax == 0 and caller.traps[Overflow]
