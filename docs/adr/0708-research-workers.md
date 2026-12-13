# 0708. Bounded local research workers

## Context

One active job and four waiting limit the number of independent experiments
an operator can run. Jobs can also write shared pins, holdouts and datasets.

## Options and decision

Running every job concurrently risks scoring during a change to a lock.
A single queue per instrument misses shared writes to the same pin.
Use a workstation-wide FIFO with one to four local threads and four waiting
places per worker. Reserve each job under one mutex and pass it to one
worker. Only plain research backtests may overlap. Make jobs that can
change shared evidence exclusive and give them priority over later arrivals.
Keep cancellation and observable job records per ID.

## Consequences and reversal

An exclusive job may leave other workers idle. Concurrent large traces
can consume more memory. The setting applies at process start. Unset
`KRELLBOT_RESEARCH_WORKERS` and restart to return to the one-worker
default. Stored receipts need no conversion.
