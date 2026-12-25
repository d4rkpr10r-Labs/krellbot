"""Bayesian search proposals are exact, fixed-context Decimal arithmetic with stable ties (ADR 0712).

``bayesian_sweep.propose`` picks the next variant of a declared grid from
the development scores so far. The same scores give the same proposal and
the same recorded figures on every platform and Python version, whatever
decimal context the caller or the process set, whatever order the scores
arrived in. The golden figures below are pinned so a platform or version
that computed differently would fail here.

Every value below is a synthetic score, never a market figure.
"""

from __future__ import annotations

import decimal
import itertools
import threading
from decimal import ROUND_DOWN, ROUND_FLOOR, Decimal, DefaultContext, Inexact, Rounded

import pytest

from krellbot.application import bayesian_sweep
from krellbot.application.bayesian_sweep import EXPLORATION, SCALE, Proposal, propose

LINE = [(i,) for i in range(8)]
GRID = [(i, j) for i in range(3) for j in range(3)]


def _figures(proposal: Proposal | None) -> tuple:
    assert proposal is not None
    return (
        proposal.position,
        proposal.prior_scores,
        format(proposal.mean, "f"),
        format(proposal.spread, "f"),
        format(proposal.upper_bound, "f"),
    )


@pytest.mark.parametrize(
    ("candidates", "scores", "higher", "expected"),
    [
        (LINE, {(0,): 1, (7,): -1}, True, ((1,), 2, "0.483317742438", "0.867374412211", "1.7843793607545")),
        (LINE, {(0,): 1, (7,): -1}, False, ((6,), 2, "0.483317742438", "0.867374412211", "1.7843793607545")),
        (LINE, {(0,): 3, (7,): 3}, True, ((3,), 2, "0.000000000000", "0.990343699841", "1.4855155497615")),
        (
            GRID,
            {(1, 1): 2.5, (0, 0): -1, (2, 2): 0.25},
            True,
            ((1, 2), 3, "0.282141728924", "0.776642495058", "1.4471054715110"),
        ),
        (GRID, {(1, 1): 7}, True, ((0, 0), 1, "0.000000000000", "0.968565336919", "1.4528480053785")),
        (LINE, {}, True, ((0,), 0, "0.000000000000", "1.000000000000", "1.5000000000000")),
    ],
)
def test_proposals_match_the_pinned_figures_on_every_platform(candidates, scores, higher, expected) -> None:
    assert _figures(propose(candidates, scores, higher=higher)) == expected


def test_the_posterior_moves_toward_the_better_end_and_mirrors_when_lower_is_better() -> None:
    higher = propose(LINE, {(0,): 1, (7,): -1}, higher=True)
    lower = propose(LINE, {(0,): 1, (7,): -1}, higher=False)
    assert higher is not None and lower is not None
    assert (higher.position, lower.position) == ((1,), (6,))
    # Mirror images: the same posterior, one step in from the preferred end.
    assert _figures(higher)[1:] == _figures(lower)[1:]
    assert higher.mean > 0


def test_with_no_usable_score_the_prior_is_flat_and_the_earliest_unproposed_variant_is_next() -> None:
    assert _figures(propose(LINE, {}, higher=True)) == ((0,), 0, "0.000000000000", "1.000000000000", "1.5000000000000")
    # A variant without a score (failed, refused or null) informs nothing and is never proposed again.
    assert _figures(propose(LINE, {(0,): None}, higher=True)) == (
        (1,),
        0,
        "0.000000000000",
        "1.000000000000",
        "1.5000000000000",
    )
    assert propose([(0,)], {(0,): None}, higher=True) is None


def test_an_exact_tie_goes_to_the_earliest_variant_in_declared_order() -> None:
    line = [(i,) for i in range(5)]
    first = propose(line, {(2,): 5}, higher=True)
    # Remove the winner: its mirror image had exactly the same bound.
    mirror = propose(line, {(2,): 5, (0,): None}, higher=True)
    assert first is not None and mirror is not None
    assert (first.position, mirror.position) == ((0,), (4,))
    assert _figures(first)[1:] == _figures(mirror)[1:]
    # Four corners of a 3 x 3 grid tie around its scored centre: the first declared one wins.
    assert propose(GRID, {(1, 1): 7}, higher=True).position == (0, 0)
    # Declared order is the candidates' own order, however the caller lists them.
    assert propose(list(reversed(GRID)), {(1, 1): 7}, higher=True).position == (0, 0)


def test_equal_scores_carry_no_preference_so_the_least_known_variant_is_next() -> None:
    proposal = propose(LINE, {(0,): 3, (7,): 3}, higher=True)
    assert proposal is not None and proposal.mean == 0
    # The two middle variants are equally far from both scores: the earlier one is next.
    assert proposal.position == (3,)
    assert propose(LINE, {(0,): 3, (7,): 3, (3,): None}, higher=True).upper_bound == proposal.upper_bound


def test_a_proposal_ignores_the_order_the_scores_arrived_in() -> None:
    items = [((1, 1), 2.5), ((0, 0), -1), ((2, 2), 0.25), ((0, 2), None)]
    expected = repr(propose(GRID, dict(items), higher=True))
    for order in itertools.permutations(items):
        assert repr(propose(GRID, dict(order), higher=True)) == expected
    # These scores put the estimate within a rounding of a half-way point at the recorded scale, so the order the
    # scores are factored in decides the last place: taken in arrival order, two of the six orders record
    # 0.471521904086. Only a fixed order records the same figures for all six.
    tie = [((0,), 10**35), ((7,), -(10**35)), ((3,), -147334364348419581334141)]
    for order in itertools.permutations(tie):
        assert _figures(propose(LINE, dict(order), higher=True)) == (
            (1,),
            3,
            "0.471521904085",
            "0.846694688077",
            "1.7415639362005",
        )


def test_an_integer_score_and_its_float_agree_and_the_scores_scale_does_not_matter() -> None:
    assert repr(propose(LINE, {(0,): 1.0, (7,): -1.0}, higher=True)) == repr(
        propose(LINE, {(0,): 1, (7,): -1}, higher=True)
    )
    # Scores are rescaled before each proposal, so tenths propose what whole numbers do.
    assert repr(propose(LINE, {(0,): 0.1, (3,): 0.2, (7,): 0.3}, higher=True)) == repr(
        propose(LINE, {(0,): 1, (3,): 2, (7,): 3}, higher=True)
    )


def test_recorded_figures_are_at_a_fixed_scale_and_the_bound_is_exact() -> None:
    for scores in ({}, {(1, 1): 2.5, (0, 0): -1, (2, 2): 0.25}, {(0, 1): 1e300, (2, 0): -1e-300}):
        proposal = propose(GRID, scores, higher=True)
        assert proposal is not None
        assert proposal.mean.as_tuple().exponent == SCALE.as_tuple().exponent
        assert proposal.spread.as_tuple().exponent == SCALE.as_tuple().exponent
        assert proposal.upper_bound == proposal.mean + EXPLORATION * proposal.spread
        assert 0 <= proposal.spread <= 1
        assert not format(proposal.mean, "f").startswith("-0.000000000000")
        for value in (proposal.mean, proposal.spread, proposal.upper_bound):
            assert isinstance(value, Decimal)


def test_a_proposal_ignores_the_callers_context_and_the_process_default(monkeypatch) -> None:
    scores = {(1, 1): 2.5, (0, 0): -1, (2, 2): 0.25}
    expected = repr(propose(GRID, scores, higher=True))
    with decimal.localcontext() as caller:
        caller.prec = 3
        caller.rounding = ROUND_FLOOR
        caller.traps[Inexact] = True
        caller.traps[Rounded] = True
        assert repr(propose(GRID, scores, higher=True)) == expected
    monkeypatch.setattr(DefaultContext, "prec", 5)
    monkeypatch.setattr(DefaultContext, "rounding", ROUND_DOWN)
    monkeypatch.setitem(DefaultContext.traps, Inexact, True)
    seen: list[str] = []
    # A new thread starts from the process default.
    worker = threading.Thread(target=lambda: seen.append(repr(propose(GRID, scores, higher=True))))
    worker.start()
    worker.join(30)
    assert seen == [expected]


def test_the_search_context_is_fully_specified() -> None:
    context = bayesian_sweep._context()
    # 36 significant digits, pinned: the recorded figures are rounded to 12 places from it.
    assert context.prec == 36
    assert context.rounding == decimal.ROUND_HALF_EVEN
    assert not context.traps[Inexact] and not context.traps[Rounded]
    assert context.traps[decimal.InvalidOperation] and context.traps[decimal.DivisionByZero]


def test_a_figure_that_rounds_to_zero_is_recorded_without_a_sign() -> None:
    for tiny in ("-1E-37", "-0.0000000000004", "-0.0000000000005", "0E-40", "-0"):
        assert format(bayesian_sweep._fixed(Decimal(tiny)), "f") == "0.000000000000"
    assert format(bayesian_sweep._fixed(Decimal("-0.0000000000015")), "f") == "-0.000000000002"
