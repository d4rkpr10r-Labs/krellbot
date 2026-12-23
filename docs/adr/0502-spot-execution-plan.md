# 0502 · Spot execution plans

**Context** Several order instructions can share one entry rule. Accepting new fields as v1 metadata would let a single-order executor discard the operator's budget and limits.

**Options** Add optional fields to v1, require an entirely separate trading language, or reuse v1 signals with an explicitly versioned execution object.

**Decision** Use numeric schema version 1.1 with a mandatory, closed `execution` object. Reuse the v1 signal and risk checks on a temporary copy. Keep the complete plan in every revision, bundle and digest. Validation for inspection is separate from capability to execute a plan.

**Consequences** The editor can save, inspect and share plans. Imported revisions stay drafts. The single-order engine refuses a plan. Each executor must support every instruction in the specific plan before that plan becomes runnable. Monetary amounts are positive decimal strings, allocations are integer basis points, and bounded lists preserve order.

**Reversal** Remove the 1.1 dispatch to leave such drafts unsupported. Never convert them to v1 or rewrite an old revision.
