# 0708. Bounded local research workers

## Context

One active job and four waiting limit the number of independent experiments
an operator can run. Jobs can also write shared pins, holdouts and datasets.

## Options and decision

Running every job concurrently risks scoring during a change to a lock.
A single queue per instrument misses shared writes to the same pin.
Use a workstation-wide FIFO with one to four local threads and four waiting
places per worker. Reserve each job under one mutex and pass it to one
worker. Only plain research backtests may overlap. A job that can change
shared evidence runs alone. Keep arrival order: no later job passes a
waiting job, so a stream of plain backtests cannot starve an exclusive one.
Keep cancellation and observable job records per ID.

## Consequences and reversal

Workers are threads and share one processor core, so overlapping backtests
each run slower and the whole set ends later than on one worker. In one
check, four backtests took about 35% longer in total. More workers let more
jobs wait and let a short job start beside a long one. An exclusive job may
leave other workers idle. Concurrent large traces can consume more memory. A job whose own record cannot be written still
frees its worker. The setting applies at process start. Unset
`KRELLBOT_RESEARCH_WORKERS` and restart to return to the one-worker
default. Stored receipts need no conversion.
