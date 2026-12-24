# 0711. Ordered commits for parallel trials

## Context

An expanded walk-forward can hold 4,096 in-sample trials (ADR 0710). The
trials of one fold do not depend on each other, but one thread scores them
one at a time. Parallel work must not change which trial wins a tie,
reorder research evidence or add a holdout writer.

## Options and decision

Running whole folds in parallel would score later windows before earlier
out-of-sample checks. Research threads share one processor core (ADR 0708),
so more threads add nothing. A fork of a threaded server can copy a lock
another thread holds.

So only an expanded study scores a fold's in-sample trials in spawned
processes. It starts one per research worker, never more than the
processors. A walk-forward runs alone (ADR 0708), so no more than four of them
run at once. The parent keeps at most one trial per process in flight and takes
the outcomes in the planned order. It records each trial, picks each fold's
variant, runs every out-of-sample run and owns every lock and holdout step.
A process gets one trial and the fold's request. It gets no job, no cancel
flag, no holdout writer and no holdout bounds, and it writes nothing. A
request that declares holdout bounds is scored in the parent. A lock already
set still refuses a trial in a process, because the scorer reads it there.

If a process fails to return a trial for any reason, the parent scores that
trial and every later one itself, as one worker does. The reason can be a
process killed for memory, a failed import or an exception. So a lost
process never records a trial as failed. A frozen build never starts a
process, because its executable is the app, not Python. It scores in the
parent. The start method is always spawn, on every system and on Python
3.10 to 3.14.

## Consequences and reversal

Results, ledgers, receipts, digests and trial ids match one worker for any
worker count. Tests compare the whole study for one and two workers, and
again when every process dies.

After a cancel or the time limit, trials already sent finish, but their
results are not used. They are recorded like trials the job never reached,
so variants tried still counts them. The job ends once they finish, so a
cancel can take up to one trial longer than with one worker. Closing the
app waits for them too. A crash loses at most the trials in flight, one per
process, where one worker loses one. Those scores were never recorded or
shown.

Each process holds its own copy of the code and reads the dataset itself
for each trial. In one run on a shared 4-processor machine, 4 folds of 256
trials on 1,250 bars took 30.5 seconds with one worker and 17.1 seconds
with two. The parent peaked at 94 MB and each process at 80 MB. That is one
measurement, not a benchmark. A small study can spend more time starting
processes than scoring.

A script that starts the workstation itself must guard that start with
`if __name__ == "__main__":`, as Python requires for spawned processes. The
`krellbot` command does.

Set `KRELLBOT_RESEARCH_WORKERS` to 1, or clear the expanded checkbox, to
score one trial at a time as before.
