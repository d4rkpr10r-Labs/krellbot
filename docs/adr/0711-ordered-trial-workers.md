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
run at once. On Linux and macOS, spawn also starts Python's resource tracker.
It is one small process, and it stays until the app exits. The parent keeps
at most one trial per process in flight and takes the outcomes in the
planned order. It records each trial, picks each fold's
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
parent. So does a system that cannot start the processes at all, such as
one with no named semaphores or no /dev/shm. The start method is always
spawn, on every system and on Python 3.10 to 3.14.

Each process also watches its parent. An app killed outright (SIGKILL, the
out-of-memory killer, End task) never shuts its pool down. So each process
ends by itself once its parent is gone, on every system.

## Consequences and reversal

A study that completes has the same results, ledgers, receipts, digests and
trial ids for any worker count. Tests compare the whole study for one and two
workers, again when every process dies, and again when the processes cannot
start.

A cancelled study differs a little. A process cannot stop mid-trial, so after
a cancel the job still waits for the trial it asked for. It keeps that trial
as one worker keeps a trial the cancel reaches once it has scored: cancelled,
with the inputs its receipt states and its coverage, but no digest and no
result. One worker can meet the same cancel earlier, inside the trial, and
then keeps only the inputs resolved so far. So a cancelled study matches one
worker whose cancel came just after that trial scored, not always one worker
cancelled at the same moment. A test compares the two. A trial not yet sent
when the cancel comes runs in the job itself, as with one worker. Later
trials already sent finish, but they are recorded like trials the job never
reached, so variants tried still counts them. After the time limit, the trial
the job waits for is kept, as with one worker.

The job ends once the trials in flight finish, so a cancel can take up to one
trial longer than with one worker. Closing the app waits for them too. A crash
loses at most the trials in flight, one per process, where one worker loses
one. Those scores were never recorded or shown.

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
