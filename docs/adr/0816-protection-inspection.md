# 0816 · Name the entry protection behind each held entry, on both sides

**Context** A pack's entry protections (cooldown, stop-loss guard,
drawdown lock, low-profit lock) hold entries in the paper tick and in
the backtest engine alike. The paper tick journals the rule that held
its entry, and ADR 0810 lists it with one sentence per code. The
comparison's replay never read the engine's own reason. A bar both held
under the same lock was counted as *a gate held the signal* on paper
alone, with no replay block. A bar only the replay's protections held
read *unknown*, as if the dataset had ended there. The declared model
differences said the backtest has no entry gate. No block said which
numbers the pack set for the rule.

**Options** Give the protection codes a gate of their own in every
answer, which rewrites the newest-1,000 view's gate and words for every
paper hold. Read the numbers from the pack file, which a tick may not
have used: it reads the file as it finds it, and an edit put back later
leaves the armed bytes in place. Or read the engine's report for each
replayed bar, keep paper's gate, and take the numbers from the armed
bytes, shown on a paper block only when its tick recorded that it
checked exactly them.

**Decision** The replay names the rule the engine's report for that bar
gives, as `replay.held_by`, after a stop on that bar and the dataset's
last bar, which keep precedence. A replay protection hold is a block
with the `rule` `protections`. Where only the replay's protections held
an entry, the bar is a gate difference on the replay. An entry both held
under the same lock, or on the bar both stops filled (`same_bar_stop`
on paper, `stop_bar` on the replay), is the same decision: class
`match`, paper's gate, gate attribution `same`, and both blocks listed.
A hold on evidence the rules could not check (`protection_unavailable`,
`closed_trade_unverified`, `protection_state_unreadable`) never agrees
with anything. On a paged read each protection block adds, after its
code's sentence, what the armed pack set: the lock's own rule, or every
rule for a hold on unchecked evidence, in the words of the engine's rule
and with each money limit as an exact share of starting capital. The
comparison already reads only the armed bytes, so the replay's numbers
are known. A paper block shows them only when its tick's
`protection_ref`, the digest the tick records for the run and the rules
it checked, equals the digest of the armed rules; otherwise it says the
settings paper used are unknown.
For a pack with protections, the entry gates difference says both sides
hold entries under them, and that paper counts every closed paper trade
of this pack on this market, earlier runs included, while the replay
starts with none at the arm.

**Consequences** Only packs with protections, and bars where both stops
held an entry, read differently. The newest-1,000 view changes only
values that were wrong: a bar both held under one rule reads `match`
instead of `signal_gated`, with the same gate and words; a bar only the
replay's protections held reads `signal_gated`, with the reason code
`gated` and the gate `protections` and its sentence, instead of
`unknown` with `dataset_ends`; `replay.held_by` names the protection
instead of null; and the entry gates difference names the protections
and the trades each side counts. The counts,
and the strategy review's observed counts and key, follow. On a stop
bar under a lock the replay names its stop and paper its lock, so that
bar stays a gate difference. A match on a lock says nothing about fill
prices, or about when the two locks lift. Nothing is written, and no
engine decision, order, journal or paper accounting changes. Paper
evidence and the replay are simulated on this machine, never live
results or market performance.

**Reversal** Stop reading the engine's report and drop the settings
sentence. The bars return to their earlier classes and words. No
recorded history changes.
