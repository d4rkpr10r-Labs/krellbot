"""Bounded Gaussian process optimization on the pack's declared parameter lattice."""

from dataclasses import replace
from decimal import Decimal, localcontext

from krellbot.application.research_sweep import (
    SELECTION_HIGHER,
    _trial_entry,
    metric_value,
    run_sweep,
)
from krellbot.domain.replay_arithmetic import replay_context


def _kernel(a, b):
    # Product of stationary AR(1) kernels on declaration ranks.
    return Decimal("0.5") ** sum(abs(i - j) for i, j in zip(a, b, strict=True))


def _solve(triangle, rhs):
    """Forward substitution for a positive-definite covariance factor."""
    values = []
    for i, row in enumerate(triangle):
        values.append((rhs[i] - sum(x * y for x, y in zip(row[:i], values, strict=True))) / row[i])
    return values


def propose(candidates, seen, *, higher):
    """Maximize normalized posterior mean + 1.5 standard deviations. Stable ties."""
    with localcontext(replay_context()) as context:
        context.prec = 36
        points = [x for x, y in seen.items() if y is not None]
        outcomes = [Decimal(str(seen[p])) for p in points]
        if outcomes:
            high, low = max(outcomes), min(outcomes)
            outcomes = [(1 if higher else -1) * (2 * y - high - low) / (high - low or 1) for y in outcomes]
        triangle = []
        for point in points:
            row = _solve(triangle, [_kernel(point, prev) for prev in points[: len(triangle)]])
            diagonal = (Decimal("1.01") - sum(x * x for x in row)).sqrt()
            triangle.append([*row, diagonal])
        weights = _solve(triangle, outcomes)
        best = None
        for candidate in candidates:
            if candidate in seen:
                continue
            scaled = _solve(triangle, [_kernel(candidate, p) for p in points])
            mean = sum((x * y for x, y in zip(scaled, weights, strict=True)), Decimal(0))
            spread = (Decimal(1) - sum(x * x for x in scaled)).sqrt()
            ucb = mean + Decimal("1.5") * spread
            if best is None or ucb > best[1]:
                best = (candidate, ucb, mean, spread)
        return best


def search(trials, *, results, report, **kwargs):
    """Admit a whole parameter assignment with all requested costs each round."""
    groups = {}
    for trial in trials:
        groups.setdefault(trial.grid_position, []).append(trial)
    options = results["optimizer"]
    total = min(options["budget"], len(groups))
    width = len(results["cost_scenarios"])
    selection = results["selection"]
    seen = {}
    for step in range(total):
        point, ucb, mean, spread = propose(groups, seen, higher=selection["direction"] == SELECTION_HIGHER)
        chosen = [replace(t, index=step * width + i) for i, t in enumerate(groups[point])]
        options["proposals"].append(
            {
                "trial_id": chosen[0].trial_id,
                "prior_scores": sum(y is not None for y in seen.values()),
                "mean": format(mean, "f"),
                "spread": format(spread, "f"),
                "upper_bound": format(ucb, "f"),
            }
        )
        results["complete"] = False
        results["trials"].update({t.trial_id: _trial_entry(t) for t in chosen})
        results["trial_count"] = len(results["trials"])
        sweep = run_sweep(
            chosen,
            results=results,
            report=lambda done, _, before=step * width: report(before + done, total * width),
            **kwargs,
        )
        if sweep.stopped is not None:
            return sweep
        seen[point] = metric_value(results["trials"][chosen[0].trial_id], selection["metric"])
    return sweep
