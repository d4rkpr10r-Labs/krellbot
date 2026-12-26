# 1159. Ordered trial workers for a sweep's grid

## Context

ADR 0711 scores an expanded walk-forward's in-sample trials in a few spawned
processes and records them in the planned order. A parameter and cost sweep
(`research.sweep`) still scores its grid one trial at a time, even when the
user sets several research workers, although its trials do not depend on
each other. Its one holdout check reads the bars every trial scored, failed
trials included, and refuses the holdout when it cannot know them.

## Options and decision

Running several sweep jobs at once would add writers to one store, so a sweep
stays one job that runs alone. Inside it, a grid of more than one trial
reuses ADR 0711's pool and ordered hand-off (`trial_workers.open_pool` and
`ordered`): spawned processes, at most one trial each in flight, never more
processes than the workers, the processors or the trials.

A process gets one trial and the sweep's request. It gets no job, no cancel
flag and no holdout writer, and it writes nothing. It hands back the trial's
outcome and the bars it scored: their first and last bar, or that they
cannot be known, or nothing for a trial refused before its window resolved.
That is what the job notes for a trial it scores itself. The job records
each trial and its bars in the planned order. Only once every process has
ended does it choose the best trial, its neighbours and the best per cost
scenario, and score the holdout, all in its own thread.

A Bayesian search picks each variant from the scores so far, and the job
alone records the lock for declared holdout bounds. So both run in the job,
one trial at a time, as does a grid of one trial. A frozen build, a lost
process, a refused submission or a pool that cannot start leaves that trial
and every later one to the job, as in ADR 0711. If anything else keeps a
trial from coming back, its bars count as unknown and the holdout is
refused, unless the job scored that trial itself and noted them, as one
worker does.

The pool notes each process it starts, since Python's executor forgets them
once shut, and its close waits on them itself. It waits for the trials in
flight, at most one per process, however long they take, then a moment for
the other processes, which it terminates if they are still there. A trial
that never finishes holds the close, as it would hold one worker. With no
trial in flight the processes get only that moment, which also stops one
the executor started for a trial it then refused. So every process has
ended before the job selects, and the close never waits on Python's own
cleanup. On Python 3.10 that cleanup can wait forever when a process dies
while a large trial is on its way to the pool (gh-94777). A failure still
shuts the pool early, and its processes end once their trials in flight
finish. An expanded walk-forward's pool closes the same way; its results do
not change.

## Consequences and reversal

A sweep that completes has the same trials, ledger, receipts, best trial
(ties included), neighbours and holdout for any worker count, for parameter
and cost grids, in whatever order the processes finish. A cancel, the time
limit and a lost process behave as ADR 0711 describes. A cancel once every
trial is recorded meets the same code as with one worker. Tests compare the
whole sweep on one worker and on several in each of these cases, with each
cancel at the matching point.

Trials sent ahead read the dataset and the lock file sooner than one worker
would. So a dataset that changes, or a lock another Krellbot sets, while the
sweep runs can refuse fewer of them (`dataset_changed`, `holdout_overlap`).
The holdout check still reads every trial's bars and refuses the holdout as
before.

Each process holds its own copy of the code and reads the dataset itself, so
memory grows with the workers. What goes to a process and back does not grow
with the bars. No speed-up has been measured. Starting processes takes time,
so a small grid may not finish sooner. On Python 3.10, if a process dies
while a large trial is on its way to the pool, the job still ends, but
quitting the app then waits forever on Python's stuck cleanup (gh-94777).
Until this decision the pool's own close waited on that cleanup, so an
expanded walk-forward's job could itself wait forever. It now ends too.

Set `KRELLBOT_RESEARCH_WORKERS` to 1 to score one trial at a time as before.
No stored format, scoring or selection rule changes.
