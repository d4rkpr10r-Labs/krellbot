# 0036 · Resolve workflow precedence during n+1

**Context** The owner explicitly authorized parallel stacks, continuous repair and repository reporting. The prior milestone workflow limits concurrency and stops after two attempts.

**Options** Edit the archived instructions, remove the older workflow, or clarify the active workflow in the owner-reviewed repository instructions.

**Decision** Preserve the supplied plan byte for byte. Specify in AGENTS.md which workflow the owner directed for n+1. Keep the public beta paper-only and preserve every M46 qualification and release gate.

**Consequences** A dependency can be in review while its child is developed. The owner retains the merge of this instruction change. No release setting changes.

**Reversal** The owner can end the n+1 workflow and remove its precedence paragraph without changing the archive or execution policy.
