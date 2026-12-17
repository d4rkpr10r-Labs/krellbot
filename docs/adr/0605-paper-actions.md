# 0605 · Local holds and the home freeze

**Context** A tick can read an armed spot run and start sizing before a pause or stop saves. The global freeze generation alone cannot detect that change. An old signal can also cross a pause and a resume before dispatch.

**Options** Stop all scheduling, wait on every venue for every command, or serialize the local commit with the existing paper entry gate. The first prevents exits and settlement. The second can wait on unrelated public data.

**Decision** Share one paper state transition table. The home freeze overlays the run state. Local pause and stop saves take the existing paper entry lock ahead of the config save lock without needing permission to buy. Each paper resume increments a run-specific hold generation. At a spot entry, read the current run under the same lock before the outbox writes. Require the same run identity, local generation, eligible state and home generation. A prediction command already serializes on the same run's tick lock and invalidates its retained signal.

**Consequences** A completed pause and resume cannot authorize an older signal. A later pause cannot retract a committed purchase. A busy gate refuses the command without changing the run. Neither a local hold nor a global freeze denies risk reduction. The local generation is absent on legacy arms and defaults to zero. A malformed value holds entries until the operator resumes them.

**Reversal** Keep the additive config field when reading older homes. A replacement gate must preserve the ordering, independent run state and entry-only restrictions verified by the action matrix tests.
