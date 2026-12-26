# 1128. Show a paper run's recorded blocks when no dataset covers it

**Context** Without a dataset covering every bar a paper run evaluated, **Why different?** answered only
`no_covering_dataset`, although the run's own ticks had recorded which entries and exits a rule held.

**Decision** A paged read of such a run adds `journal_refusals`, built from what the comparison already reads:
its ticks (`_own_ticks`), each bar's paper holds (`_refusals` with no replay) and its bounded list
(`list_refusals`). There is no second reader, so a block reads as the comparison will list it once candles arrive.
Items carry no comparison `index` or `class`. The answer names its run (`run_sha256`), so a later filter read on
changed evidence is refused (ADR 1127). If the strategy's locked holdout covers a bar of the run, or its lock
store cannot be read, no block is listed, and `journal_withheld` says only which of the two.

**Consequences** Building the list reads no wallet, replay, research result or stored backtest, and writes
nothing. Only a tick that could hold an entry reads its evidence file. Unpaged reads, other refusal reasons,
scheduled plans and the comparison itself are unchanged. Removing the field reverses this without changing any
record.
