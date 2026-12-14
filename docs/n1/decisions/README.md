# Owner decisions before landing the stacks

Joe, record **A** or **B**, its scope and the full current head in each linked PR.
The table records choices only. Joe must confirm the actual current PR head in GitHub. The option diffs below show the original scope and do not confer approval.

- **#896:** [A](https://github.com/d4rkpr10r-Labs/krellbot/pull/896#issuecomment-7701020185) chosen, awaiting Joe's confirmation on head `ea8682af267875b9714c228b4846ae74bddaa636`. Root stays unchanged. The explicit extent section is separate instruction draft [#1154](https://github.com/d4rkpr10r-Labs/krellbot/pull/1154). No root-driven rebase.
- **#933:** [B](https://github.com/d4rkpr10r-Labs/krellbot/pull/933#issuecomment-7701015563) chosen, awaiting Joe's confirmation on head `905ccff4c2caeccf14325bd76870c0030701b63f`. The named inverse regression is pushed; current CI is pending. First-paint scope also covers #897, #912, #916, #930, #943, #1024. Refresh dependent branches in batch order, then rerun checks.
- **#900:** [A](https://github.com/d4rkpr10r-Labs/krellbot/pull/900#issuecomment-7701022296) chosen, awaiting Joe's confirmation on head `5197a53aec1db6ea4d348ba6f0ef2153fecb31a3`. No Option B workflow edit. The #933 parent refresh and new evidence are pending.
- **#903:** [A](https://github.com/d4rkpr10r-Labs/krellbot/pull/903#issuecomment-7701017880) chosen, awaiting Joe's confirmation on head `8460f6879d6da608038099123e47bdd08b8b58ba`. No Option B template edit. The update of the #933 secondary parent and new evidence are pending.
- **#1075:** Option B is the recommended development default, awaiting owner choice.

The protection rules, required checks, paper-only release and live qualification
stay unchanged. Agents cannot approve, merge or enable auto-merge. Joe retains
instruction and workflow changes. Hex verifies each eligible development head
independently. After any revision or squash, refresh the affected branches,
rerun checks and renew review for the new heads. A choice on a prior SHA
cannot authorize a different one. The inventory digest in the rebase list
records the snapshot before the report commit. Publishing the report
changes #1122 itself. Refresh the inventory before acting.

## 896 Workflow authority

[PR #896](https://github.com/d4rkpr10r-Labs/krellbot/pull/896) ·
[A diff](https://github.com/d4rkpr10r-Labs/krellbot/compare/19cf7caeca5fe41788a93a7069b1444061490a49...ea8682af267875b9714c228b4846ae74bddaa636) ·
[Rebase list](rebase.md#896)

**A.** Confirm that n+1 overrides the milestone-only queue, branching only
from main, the three-PR cap, two-attempt limit and restrictions on the pinned
issue and verification scripts. This lets independent stacks proceed under
the existing safeguards. A failed test still needs a fix. The public beta
stays paper-only and M46.E13 still governs 1.0.

**B.** Add an explicit limit to those exceptions in the instruction file.
This makes the boundary visible to later agents but changes the root revision.
Rebase its descendants, including the status generator.

<details><summary>Additional diff for B</summary>

```diff
--- a/AGENTS.md
+++ b/AGENTS.md
@@ -60,1 +60,5 @@
 - Telemetry stays opt-in. Never present backtest or fixture results as market performance.
+
+## Extent of the n+1 exceptions
+
+The workflow exceptions cover Appendix D and its linked supplements only. Keep unrelated milestone work on its original queue. Additional attempts must repair the failure and preserve all tests and thresholds.
```

</details>

## 933 Guided Run

[PR #933](https://github.com/d4rkpr10r-Labs/krellbot/pull/933) ·
[A diff](https://github.com/d4rkpr10r-Labs/krellbot/compare/19cf7caeca5fe41788a93a7069b1444061490a49...02f17fa52c7ab260da8dae5c5aa442ad27a17aff) ·
[Rebase list](rebase.md#933)

**A.** Explicitly authorize F-02a as a separate correction covering GuidedWatch,
the added Profiler case in GuidedRun.pauseNewBuys.test.tsx and the paper guide.
An immediately available **Paused** read takes priority over an old **On**
label. The pending read cannot enable Pause. This resolves the scope question
for Hex to reassess. #900 uses #933 as its base and #903 also carries it.
Include the same scope for the separate first-paint fixes on #897, #912,
#916, #930, #943 and #1024. Link the written decision on those stacks
before sign-off.

**B.** Authorize the same scope plus an inverse stale-label regression.
Run both directions before updating the benchmark and reporting stacks.

<details><summary>Additional diff for B</summary>

```diff
--- a/frontend/src/features/run-guided/GuidedRun.pauseNewBuys.test.tsx
+++ b/frontend/src/features/run-guided/GuidedRun.pauseNewBuys.test.tsx
@@ -533,2 +533,14 @@
   expect(entries.filter(text => text.includes("On"))).toEqual([]);
 });
+
+it("never flashes a stale Paused label before an immediate On reply", async () => {
+  const { client, fakes } = engine([fleetRow({ entries_paused: true })]);
+  fakes.getStatus.mockResolvedValue(status({ entries_paused: false }));
+  const entries: string[] = [];
+  render(<Profiler id="running" onRender={() => {
+    const label = document.querySelector('[data-testid="run-guided-watch-entries"]')?.textContent;
+    if (label) entries.push(label);
+  }}><GuidedRun {...props(client)} /></Profiler>);
+  await pauseButton();
+  expect(entries.filter(text => text.includes("Paused"))).toEqual([]);
+});
```

</details>

## 900 Research smoke

[PR #900](https://github.com/d4rkpr10r-Labs/krellbot/pull/900) ·
[A diff](https://github.com/d4rkpr10r-Labs/krellbot/compare/02f17fa52c7ab260da8dae5c5aa442ad27a17aff...5197a53aec1db6ea4d348ba6f0ef2153fecb31a3) ·
[Rebase list](rebase.md#900)

**A.** Approve the existing PR-only research-smoke addition in ci.yml. The
same runner checks one cold and one warm submission on both revisions with
read-only permissions, live access disabled, matched hashes and the 20%
regression limit. This preserves the existing checks and keeps the 30-pair
fixed-host qualification separate. [Measurement evidence](../measurements/README.md)

**B.** Also print the two result-file hashes on the job summary for reviewers.
These identify artifacts, distinct from simulated event and ledger hashes.
This changes the workflow inherited by the instrumentation and speed PRs.

<details><summary>Additional diff for B</summary>

```diff
--- a/.github/workflows/ci.yml
+++ b/.github/workflows/ci.yml
@@ -223,2 +223,6 @@
           cd candidate
           uv run --no-sync python -m bench.runner "$RUNNER_TEMP/candidate.json" --smoke --against "$RUNNER_TEMP/control.json"
+      - name: Identify both smoke reports
+        run: |
+          cd "$RUNNER_TEMP"
+          sha256sum control.json candidate.json >> "$GITHUB_STEP_SUMMARY"
```

</details>

## 903 PR template

[PR #903](https://github.com/d4rkpr10r-Labs/krellbot/pull/903) ·
[A diff](https://github.com/d4rkpr10r-Labs/krellbot/compare/ea8682af267875b9714c228b4846ae74bddaa636...8460f6879d6da608038099123e47bdd08b8b58ba) ·
[Rebase list](rebase.md#903)

**A.** Approve the proposed repository template with scope, acceptance,
benchmark, decisions and outstanding parent work. It prompts all new PRs
without changing GitHub enforcement. The generator reads a supplied snapshot.
#933 appears in this comparison through a secondary parent.

**B.** Add an explicit prompt for review identity and owner scope. Authors
must refresh it after rebases. Regenerate the reports on the updated chain.

<details><summary>Additional diff for B</summary>

```diff
--- a/.github/pull_request_template.md
+++ b/.github/pull_request_template.md
@@ -16,2 +16,6 @@
 ## Parent work remaining
 - List open gates and linked PRs. Keep parent work open until the full acceptance evidence is recorded.
+
+## Review identity
+- Base PR, base SHA and full head SHA for this review
+- Link to any required owner decision and its scope
```

</details>

## 1075 Shared freeze writer (R-04a / R-11a)

[PR #1075](https://github.com/d4rkpr10r-Labs/krellbot/pull/1075) · [A exact diff](https://github.com/d4rkpr10r-Labs/krellbot/compare/8611b2bf9cee83ca4066b7f886e87b8ea6e88904...dd856027346c925e3bfc0f805b9888ba5a8c4d33) · [Rebase list](rebase.md#1075)

**A.** Keep the proposal unchanged. The workstation checks that it still displays the reviewed freeze just before sending a release, but the read and release are separate transactions. A newer freeze can arrive in between and be cleared. No additional diff.

**B (recommended development default; not confirmed).** Carry the reviewed generation into the paper workstation release and compare against the durable generation while holding the existing freeze lock, before writing either file. Refuse legacy-only, corrupt, missing, stale, or already cleared generations. Keep the separate live/CLI behavior and release gates unchanged. Carry B as the working assumption for R-04a/R-11a without implying this is implemented or qualified.

<details><summary>Additional proposed diff for B, against dd856027346c925e3bfc0f805b9888ba5a8c4d33</summary>

```diff
diff --git a/frontend/src/features/operations/OperationsView.tsx b/frontend/src/features/operations/OperationsView.tsx
--- a/frontend/src/features/operations/OperationsView.tsx
+++ b/frontend/src/features/operations/OperationsView.tsx
@@ -561,3 +561,3 @@
         ? await client.engageKill(reason.trim())
-        : await client.releaseKill();
+        : await client.releaseKill(freeze ? generation ?? undefined : undefined);
       if (result?.ok === true) {
diff --git a/frontend/src/features/operations/client.ts b/frontend/src/features/operations/client.ts
--- a/frontend/src/features/operations/client.ts
+++ b/frontend/src/features/operations/client.ts
@@ -200,3 +200,3 @@
   engageKill(reason: string): Promise<CommandResult>;
-  releaseKill(): Promise<CommandResult>;
+  releaseKill(reviewedGeneration?: number): Promise<CommandResult>;
   ackAlert(alertId: string): Promise<CommandResult>;
@@ -826,5 +826,6 @@
     },
-    releaseKill(): Promise<CommandResult> {
-      return postCommand("operations.release_kill", {});
-    },
+    releaseKill(reviewedGeneration?: number): Promise<CommandResult> {
+      return postCommand("operations.release_kill", reviewedGeneration === undefined
+        ? {} : { reviewed_generation: reviewedGeneration });
+    },
     ackAlert(alertId): Promise<CommandResult> {
diff --git a/src/krellbot/api/app.py b/src/krellbot/api/app.py
--- a/src/krellbot/api/app.py
+++ b/src/krellbot/api/app.py
@@ -2066,5 +2066,11 @@
         if command == "operations.release_kill":
-            try:
-                state = live_gate.release_kill(s.home)
-            except live_gate.EntryFrozen as exc:
+            try:
+                if release_policy.paper_only_release_active() or "reviewed_generation" in inner:
+                    reviewed = inner.get("reviewed_generation")
+                    if type(reviewed) is not int or reviewed <= 0:
+                        raise live_gate.EntryFrozen("freeze_changed")
+                    state = live_gate.release_kill(s.home, reviewed_generation=reviewed)
+                else:
+                    state = live_gate.release_kill(s.home)
+            except live_gate.EntryFrozen as exc:
                 return JSONResponse(
diff --git a/src/krellbot/application/live_gate.py b/src/krellbot/application/live_gate.py
--- a/src/krellbot/application/live_gate.py
+++ b/src/krellbot/application/live_gate.py
@@ -586,7 +586,11 @@
 
-def release_kill(home: Path) -> KillState:
-    """Remove the kill switch file if present and return the released state."""
-    path = kill_path(home)
-    with _freeze_lock(home):
-        if freeze_state(home).engaged:
+def release_kill(home: Path, *, reviewed_generation: int | None = None) -> KillState:
+    """Release the kill switch, optionally matching a reviewed freeze under lock."""
+    path = kill_path(home)
+    with _freeze_lock(home):
+        if reviewed_generation is not None:
+            record = _generation(home)
+            if not record.engaged or record.generation != reviewed_generation:
+                raise EntryFrozen("freeze_changed")
+        if freeze_state(home).engaged:
             path.parent.mkdir(parents=True, exist_ok=True)
```

</details>

Use fixture-only tests: freeze generation 1, release, then engage generation 3 with the same reason. A release reviewed at generation 1 must leave both generation and kill files byte-identical; a release reviewed at generation 3 must still work. Cover no generation, invalid types and legacy-only state. Before changing a pinned existing test, identify its exact name and scope. This diff is a review proposal, not test evidence or a release approval.

## Refresh before review

The initial impact map covered the 221 PRs open on 13 December 2026
(New York), before this packet and the new trial supplements. Refresh it
to include later heads. The packet itself follows #1087, so changes to
#896, #933 or #903 also require rebasing it.

Use a full clone with the current PR heads fetched. The read-only report
checks each alternate hunk against its named revision and includes dependencies
through older and secondary parents. It prints the updated impact lists for
comparison with [rebase.md](rebase.md). A changed decision head needs a fresh
comparison and owner review.

```sh
gh pr list --state open --limit 1000 --search 'head:n1/' \
  --json number,state,headRefName,headRefOid,baseRefName > /tmp/n1-open.json
python scripts/n1_owner_review.py /tmp/n1-open.json
```
