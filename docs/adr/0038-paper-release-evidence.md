# 0038 · Compare the paper-only release boundary at every open head

**Context**  The release must stay paper-only. The module that checks operator authority also contains the entry freeze used in simulation. Its bytes change when locks, loss checks and freeze generation change.

**Options**  Checking only the release flag misses changes in preflight. Comparing the entire shared module by hash cannot distinguish a new paper lock from a change to operator authorization.

**Decision**  For the status report, compare M46, release policy, live preflight and the original paper-only test file byte for byte with 19cf7ca. Read Git objects at the fetched main commit and all open PR revisions, without importing or executing them. Check syntax trees for the original definitions in live_gate.py outside the three shared freeze functions. List every new or changed definition and link the exact versions for review. Keep runtime tests separate.

**Consequences**  The comparison describes the listed source revisions only. It cannot demonstrate how new code behaves. Missing objects, unknown metadata or owner-controlled changes prevent a new report. Never promote the previous report as fresh after such an error. Approval, protected merge, provider and release requirements remain unchanged.

**Current inventory** The strict historical comparison remains available.
For a current report following approved M46 changes, use `--current`. It
still requires byte equality and a true paper-only flag in release policy.
It records the changed file variants of the other paths explicitly.
Source differences require review and do not confer live qualification.

**Reversal**  Stop generating the comparison and retain its last dated snapshot as historical evidence. No product behavior or CI configuration depends on it.
