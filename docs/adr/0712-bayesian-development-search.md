# 0712. Bayesian search on a finite declared grid

## Context

A researcher may want to try part of a declared grid with a fixed number of
trials, chosen from what earlier trials scored, while the locked holdout
stays untouched. A full sweep runs every variant and then scores the holdout
once for the best (`docs/metrics.md`).

## Options and decision

Random search ignores observed outcomes. An external optimizer library
would add a dependency and floating-point results that differ by platform.

So `research.sweep` takes an optional `"optimizer": {"model": "gp_ucb_v1",
"budget": B}` with B from 1 to 64. Anything else in `optimizer`, or an
optimizer on another job kind, is refused (`invalid_optimizer`) before a job
exists, so no job silently runs without the search it asked for.

The search is a Gaussian process on each variant's positions in the
declared, ascending value lists. The covariance of two variants is 0.5 to
the power of their Manhattan distance in declared steps, with prior variance
1 and observation noise variance 0.01. Before each proposal, the finite
first-scenario values of the selection metric so far are rescaled to −1 to
1, the preferred direction positive and equal values 0. The posterior comes
from a Cholesky factor by forward substitution. The search proposes the
untried variant with the largest mean plus 1.5 posterior standard
deviations. Equal bounds go to the earliest variant in declared order. A
variant is never proposed twice.

Every step runs in Decimal with an explicit context: precision 36, round
half even, traps for invalid operations, division by zero and overflow,
whatever context the caller or thread has. Scores enter by their shortest
decimal text, positions are sorted and the recorded mean and deviation are
quantized to 12 places. The bound is their exact sum at 13 places. So the
same development scores give the same proposals on every platform and
Python version.

Each proposal is appended to the record, with its trials listed `not_run`,
and saved before its first trial runs. Its trials then run at every cost
scenario through the full sweep's own trial loop, so cancels, the wall-time
limit, refusals and per-trial lock checks work as they do there. A cancel
or the wall-time limit is also checked before each proposal is recorded, so
a stop between proposals, or before the first, records no further proposal
and no variant that never ran counts as tried. Trial ids follow run order.
Only the first cost scenario's score steers the search, and every
scenario's trial is kept as evidence.

The search never calls the sweep's holdout scorer and records no reveal. A
search sent with `confirmation: true` is refused before a job exists, in
words that say a search never scores a holdout. Declared holdout bounds are
locked as in any run, when a trial that declared them succeeds. Each trial
meets the lock in place before it runs, but another Krellbot on the same
home can lock a holdout over bars an earlier trial already scored. So when
the search ends, however it ends, the job reads the lock for its strategy
and market once more, read-only, and its entry says only what is then true.
No lock gives the full sweep's `no_lock` status and code
(`holdout_not_locked`) in words for a search, as do declared bounds that no
trial locked. A lock file that cannot be read refuses the entry
(`holdout_locks_unreadable`), whether or not a trial succeeded. Once a trial
has succeeded, the full sweep's own check and words apply: a lock over bars
a trial scored, or a lock while some trial's bars are unknown, refuses the
entry (`best_trial_scored_holdout`). Any other lock gives not scored
(`optimizer_development_only`), saying a lock exists and covered no bars a
succeeded trial scored. The entry is written in the save that ends the
search, so a finished search always has one. The reader accepts exactly
these entries, the search's own two in their fixed words.

## Consequences and reversal

Rank distance assumes nearby declared settings behave alike. A small budget
can miss the best variant, and a best chosen from the results that steered
the search is optimistic: the result says both, the second beside the best
itself, and makes no claim of a better strategy. This exposes no plugin or
imported code. Omit `optimizer` to restore the full sweep, which scores a
locked holdout once.
