# Four decisions before landing the stacks

## Landed decisions

The four original decision PRs have protected squashes on main. The options below preserve the proposed alternatives and their original diffs. Current owner actions appear in [status](../STATUS.md#waiting-on-joe).

- [#896](https://github.com/d4rkpr10r-Labs/krellbot/pull/896) landed at `9f881d163`.
- [#933](https://github.com/d4rkpr10r-Labs/krellbot/pull/933) landed at `025b068b2`.
- [#900](https://github.com/d4rkpr10r-Labs/krellbot/pull/900) landed at `b1b521d6f`.
- [#903](https://github.com/d4rkpr10r-Labs/krellbot/pull/903) landed at `cee7ab075`.

Joe, record **A** or **B**, its scope and the full current head in each linked PR.
**A is recommended for all four.** Each A link pins the exact base-to-head
diff. It adds **zero** edits to the open proposal. B retains that entire diff
and adds only the hunk below it. These are proposals. The team continues
on A while written approval is pending.

The protection rules, required checks, paper-only release and live qualification
stay unchanged. Agents cannot approve, merge or enable auto-merge. Joe retains
instruction and workflow changes. Hex verifies each eligible development head
independently. After any revision or squash, refresh the affected branches,
rerun checks and renew review for the new heads. A choice on a prior SHA
cannot authorize a different one.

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
