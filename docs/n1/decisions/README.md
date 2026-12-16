# Owner decisions before landing the stacks

Joe, confirm each listed choice and the full current head in the corresponding PR.
The list records choices only. Joe must confirm the actual current PR head in GitHub. The option diffs below show the original scope and do not confer approval.

- **#896:** [A](https://github.com/d4rkpr10r-Labs/krellbot/pull/896#issuecomment-7701020185) chosen, awaiting Joe's confirmation on head `ea8682af267875b9714c228b4846ae74bddaa636`. Root stays unchanged. The explicit extent section is separate instruction PR [#1154](https://github.com/d4rkpr10r-Labs/krellbot/pull/1154). No root-driven rebase.
- **#933:** [B](https://github.com/d4rkpr10r-Labs/krellbot/pull/933#issuecomment-7701015563) · Joe [confirmed B](https://github.com/d4rkpr10r-Labs/krellbot/pull/933#issuecomment-7726430549) on head `905ccff4c2caeccf14325bd76870c0030701b63f`. [Hex clearance](https://github.com/d4rkpr10r-Labs/krellbot/pull/933#pullrequestreview-6345945294) is comment-only. Protected squash [`025b068b2c0b468c085b4a73166b8f20d25d72ac`](https://github.com/d4rkpr10r-Labs/krellbot/commit/025b068b2c0b468c085b4a73166b8f20d25d72ac) landed with the reviewed tree. Both stale-label directions passed locally; the whole named file passed 16/16. [Hosted CI](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49300930558) passed at that head. First-paint scope also covers #897, #912, #916, #930, #943, #1024. Refresh dependent branches in batch order, then rerun checks.
- **#900:** [A](https://github.com/d4rkpr10r-Labs/krellbot/pull/900#issuecomment-7701022296) chosen, awaiting Joe's confirmation on head `8811d19d14e6b1ea460128a8a750c4a6674e133f`. No Option B workflow edit. The #933 parent is refreshed; [Exact-head CI](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49303455236) passed; the separate fixed-machine benchmark is not qualified.
- **#903:** [A](https://github.com/d4rkpr10r-Labs/krellbot/pull/903#issuecomment-7701017880) chosen, awaiting Joe's confirmation on head `1fb109fb414ea0ceedf6c3eee3a7eeb55173566a`. No Option B template edit. The #933 secondary parent is refreshed; [Exact-head CI](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49302398231) and [frozen build](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49302398353) passed. Later reporting heads have their own checks.
## Delegated choices

- [02 · #1154](https://github.com/d4rkpr10r-Labs/krellbot/pull/1154) · F-01b draft directly above unchanged #896 at `13ca43f12cd40291f6cdc4f9a2c2a07bd30a2567`; inherited Pause test red, not ready for confirmation.
- [12 · #1000](https://github.com/d4rkpr10r-Labs/krellbot/pull/1000) · D-06 private book trial B, offline until designation chosen by Joe's delegate, awaiting Joe's confirmation on head `607724836e9837a8106a539ca4f50eab10464181`.
- [12 · #1003](https://github.com/d4rkpr10r-Labs/krellbot/pull/1003) · C-09 study run by Joe independently of merging chosen by Joe's delegate, awaiting Joe's confirmation on head `cedae260ab54e1453aa69c1cde41bec0315de853`.
- [14 · #1015](https://github.com/d4rkpr10r-Labs/krellbot/pull/1015) · D-10 private book trial B, offline until designation chosen by Joe's delegate, awaiting Joe's confirmation on head `38e5139f3d5e6bb53257b501f5ee4ac781194477`.
- [20 · #1014](https://github.com/d4rkpr10r-Labs/krellbot/pull/1014) · C-11 study run by Joe independently of merging chosen by Joe's delegate, awaiting Joe's confirmation on head `caf4187c70ed07e6fedacb8ce83f8c9b63481725`.
- [22 · #1075](https://github.com/d4rkpr10r-Labs/krellbot/pull/1075) · B for R-04a and R-11a, comparing the shared writer’s generation under the paper freeze lock chosen by Joe's delegate, awaiting Joe's confirmation on head `bbad62589da6c63bd48d142045ae8157c236e1a2`.
- [29 · #1120](https://github.com/d4rkpr10r-Labs/krellbot/pull/1120) · B for D-06 and D-10, bounded private public-book access after host designation chosen by Joe's delegate, awaiting Joe's confirmation on head `e757852f8bc1f7c51de332301d2259b1473897c0`.
- [32 · #1119](https://github.com/d4rkpr10r-Labs/krellbot/pull/1119) · One Linux host for F-02, P-02, P-04, X-07 and the separate private book trial chosen by Joe's delegate, awaiting Joe's confirmation on head `18eee2e7c4268291c6c8fb5aade34ccec5dee267`.
- [34 · #1122](https://github.com/d4rkpr10r-Labs/krellbot/pull/1122) · Pack execution first, then agent controls, competitive gaps and remaining work chosen by Joe's delegate. Joe must confirm the full SHA of the [current PR revision](https://github.com/d4rkpr10r-Labs/krellbot/pull/1122). The table records a pre-publication snapshot.

The reporting row identifies the commit used to generate this snapshot. Publishing it advances #1122.
Check the publication SHA on [#1122](https://github.com/d4rkpr10r-Labs/krellbot/pull/1122) before confirming the current head. The order decision does not clear the paper UI fix in [a6887e186a](https://github.com/d4rkpr10r-Labs/krellbot/commit/a6887e186aaf241fd314e2eaa7cad583080fbafd).
[Host checklist and both launch commands](../fixed-runner/README.md) · [Job evidence](../measurements/delegated-checks.md)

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
[Original A diff](https://github.com/d4rkpr10r-Labs/krellbot/compare/19cf7caeca5fe41788a93a7069b1444061490a49...ea8682af267875b9714c228b4846ae74bddaa636) · [Current PR diff](https://github.com/d4rkpr10r-Labs/krellbot/compare/19cf7caeca5fe41788a93a7069b1444061490a49...ea8682af267875b9714c228b4846ae74bddaa636) ·
[Rebase list](rebase.md#896)

**A.** Confirm that n+1 overrides the milestone-only queue, branching only
from main, the three-PR cap, two-attempt limit and restrictions on the pinned
issue and verification scripts. This lets independent stacks proceed under
the existing safeguards. A failed test still needs a fix. The public beta
stays paper-only and M46.E13 still governs 1.0.

**B.** Add an explicit limit to those exceptions in the instruction file.
Option B’s section is a separate draft stacked directly above #896 in #1154.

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
[Original A diff](https://github.com/d4rkpr10r-Labs/krellbot/compare/19cf7caeca5fe41788a93a7069b1444061490a49...02f17fa52c7ab260da8dae5c5aa442ad27a17aff) · [Current PR diff](https://github.com/d4rkpr10r-Labs/krellbot/compare/19cf7caeca5fe41788a93a7069b1444061490a49...905ccff4c2caeccf14325bd76870c0030701b63f) ·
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
[Original A diff](https://github.com/d4rkpr10r-Labs/krellbot/compare/02f17fa52c7ab260da8dae5c5aa442ad27a17aff...5197a53aec1db6ea4d348ba6f0ef2153fecb31a3) · [Current PR diff](https://github.com/d4rkpr10r-Labs/krellbot/compare/905ccff4c2caeccf14325bd76870c0030701b63f...8811d19d14e6b1ea460128a8a750c4a6674e133f) ·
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
[Original A diff](https://github.com/d4rkpr10r-Labs/krellbot/compare/ea8682af267875b9714c228b4846ae74bddaa636...8460f6879d6da608038099123e47bdd08b8b58ba) · [Current PR diff](https://github.com/d4rkpr10r-Labs/krellbot/compare/ea8682af267875b9714c228b4846ae74bddaa636...1fb109fb414ea0ceedf6c3eee3a7eeb55173566a) ·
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

## 1075 Shared freeze writer

[Exact A and B diffs and verification](1075.md) · [Rebase list](rebase.md#1075)

B checks the generation under the shared lock before a paper release. The two
named fixtures send the generation they reviewed. A remains available in
the original comparison. Confirm the new writer head before landing.

## Paper maker receipts

The [Codex reply and its scope](maker-receipt.md) cover option A and two named expectation changes on #1091. GitHub confirmation remains open. #1134 inherits them. This leaves the #1075 owner gate in place.

## Refresh before review

This packet covers all 260 open revisions. Refresh the map after each new push. The packet itself follows #1087, so changes to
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
