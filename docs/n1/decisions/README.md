# Owner decisions before landing the stacks

Joe, record **A** or **B**, its scope and the full current head in each linked PR.
The table records choices only. Joe must confirm the actual current PR head in GitHub. The option diffs below show the original scope and do not confer approval.

- **#896:** [A](https://github.com/d4rkpr10r-Labs/krellbot/pull/896#issuecomment-7701020185) chosen, awaiting Joe's confirmation on head `ea8682af267875b9714c228b4846ae74bddaa636`. Root stays unchanged. The explicit extent section is separate instruction draft [#1154](https://github.com/d4rkpr10r-Labs/krellbot/pull/1154). No root-driven rebase.
- **#933:** [B](https://github.com/d4rkpr10r-Labs/krellbot/pull/933#issuecomment-7701015563) chosen, awaiting Joe's confirmation on head `905ccff4c2caeccf14325bd76870c0030701b63f`. Both stale-label directions passed locally; the whole named file passed 16/16. Hosted CI remains separate. First-paint scope also covers #897, #912, #916, #930, #943, #1024. Refresh dependent branches in batch order, then rerun checks.
- **#900:** [A](https://github.com/d4rkpr10r-Labs/krellbot/pull/900#issuecomment-7701022296) chosen, awaiting Joe's confirmation on head `e897ca23343eb1bad5f8dd4bdc3edf15d5d48a48`. No Option B workflow edit. The #933 parent is refreshed; exact-head CI and benchmark evidence are pending.
- **#903:** [A](https://github.com/d4rkpr10r-Labs/krellbot/pull/903#issuecomment-7701017880) chosen, awaiting Joe's confirmation on head `1fb109fb414ea0ceedf6c3eee3a7eeb55173566a`. No Option B template edit. The #933 secondary parent is refreshed; exact-head CI and refreshed downstream evidence are pending.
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
[A diff](https://github.com/d4rkpr10r-Labs/krellbot/compare/02f17fa52c7ab260da8dae5c5aa442ad27a17aff...e897ca23343eb1bad5f8dd4bdc3edf15d5d48a48) ·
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
[A diff](https://github.com/d4rkpr10r-Labs/krellbot/compare/ea8682af267875b9714c228b4846ae74bddaa636...1fb109fb414ea0ceedf6c3eee3a7eeb55173566a) ·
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
index f8c53bb..9427ffb 100644
--- a/frontend/src/features/operations/OperationsView.tsx
+++ b/frontend/src/features/operations/OperationsView.tsx
@@ -410,6 +410,7 @@ export function OperationsView({
 
   // A scheduler or another tab can change the gate between Operations polls.
   // Refresh the reason and age too, even if a freeze was released and re-engaged.
+  const paperRelease = view?.live.release_policy === "paper_only";
   const generation = freeze?.state?.generation;
   const freezeCurrent = !freeze || (
     !freeze.stale && typeof generation === "number" && generation === viewFreezeGeneration &&
@@ -550,8 +551,9 @@ export function OperationsView({
     setKillPending(true);
     setKillFeedback(null);
     try {
-      if (action === "release" && freeze && (
-        !freezeCurrent || !(await samePaperFreeze(freeze)) || reviewedGeneration.current !== generation
+      if (action === "release" && (
+        (paperRelease && (!freeze || typeof generation !== "number" || generation <= 0)) ||
+        (freeze && (!freezeCurrent || !(await samePaperFreeze(freeze)) || reviewedGeneration.current !== generation))
       )) {
         setKillFeedback("No command sent. Review the current freeze before releasing it.");
         await refresh();
@@ -559,7 +561,7 @@ export function OperationsView({
       }
       const result = action === "engage"
         ? await client.engageKill(reason.trim())
-        : await client.releaseKill();
+        : paperRelease ? await client.releaseKill(generation ?? undefined) : await client.releaseKill();
       if (result?.ok === true) {
         if (action === "engage") {
           setKillReason((current) => current === reason ? "" : current);
@@ -582,7 +584,7 @@ export function OperationsView({
       killInFlight.current = false;
       setKillPending(false);
     }
-  }, [client, freeze, freezeCurrent, generation, killReason, refresh, refreshFreeze]);
+  }, [client, freeze, freezeCurrent, generation, killReason, paperRelease, refresh, refreshFreeze]);
 
   const handleAck = useCallback(
     async (alertId: string): Promise<void> => {
diff --git a/frontend/src/features/operations/client.ts b/frontend/src/features/operations/client.ts
index b2d2e47..2bb1397 100644
--- a/frontend/src/features/operations/client.ts
+++ b/frontend/src/features/operations/client.ts
@@ -198,7 +198,7 @@ export type OperationsClient = {
   pauseEntries(venue: string, pair: string): Promise<CommandResult>;
   resumeEntries(venue: string, pair: string): Promise<CommandResult>;
   engageKill(reason: string): Promise<CommandResult>;
-  releaseKill(): Promise<CommandResult>;
+  releaseKill(reviewedGeneration?: number): Promise<CommandResult>;
   ackAlert(alertId: string): Promise<CommandResult>;
   listDeploymentRecords?(): Promise<DeploymentRecordRow[]>;
   getDeploymentRecord?(deploymentId: string): Promise<DeploymentRecordRow>;
@@ -824,8 +824,11 @@ export function createHttpClient(): OperationsClient {
     engageKill(reason): Promise<CommandResult> {
       return postCommand("operations.kill", { reason });
     },
-    releaseKill(): Promise<CommandResult> {
-      return postCommand("operations.release_kill", {});
+    releaseKill(reviewedGeneration?: number): Promise<CommandResult> {
+      return postCommand(
+        "operations.release_kill",
+        reviewedGeneration === undefined ? {} : { reviewed_generation: reviewedGeneration },
+      );
     },
     ackAlert(alertId): Promise<CommandResult> {
       return postCommand("alerts.ack", { alert_id: alertId });
diff --git a/src/krellbot/api/app.py b/src/krellbot/api/app.py
index fe9f012..413c05f 100644
--- a/src/krellbot/api/app.py
+++ b/src/krellbot/api/app.py
@@ -2065,7 +2065,13 @@ def create_app(
             )
         if command == "operations.release_kill":
             try:
-                state = live_gate.release_kill(s.home)
+                if release_policy.paper_only_release_active():
+                    reviewed = inner.get("reviewed_generation")
+                    if type(reviewed) is not int or reviewed <= 0:
+                        raise live_gate.EntryFrozen("freeze_changed")
+                    state = live_gate.release_kill(s.home, reviewed_generation=reviewed)
+                else:
+                    state = live_gate.release_kill(s.home)
             except live_gate.EntryFrozen as exc:
                 return JSONResponse(
                     {
diff --git a/src/krellbot/application/live_gate.py b/src/krellbot/application/live_gate.py
index abe15c1..f27240d 100644
--- a/src/krellbot/application/live_gate.py
+++ b/src/krellbot/application/live_gate.py
@@ -584,10 +584,18 @@ def _engage_locked(home: Path, clean_reason: str, clean_now: int) -> KillState:
     return KillState(True, clean_reason, clean_now)
 
 
-def release_kill(home: Path) -> KillState:
+def release_kill(home: Path, *, reviewed_generation: int | None = None) -> KillState:
     """Remove the kill switch file if present and return the released state."""
     path = kill_path(home)
     with _freeze_lock(home):
+        if reviewed_generation is not None:
+            record = _generation(home)
+            if (
+                type(reviewed_generation) is not int
+                or not record.engaged
+                or record.generation != reviewed_generation
+            ):
+                raise EntryFrozen("freeze_changed")
         if freeze_state(home).engaged:
             path.parent.mkdir(parents=True, exist_ok=True)
             _advance(home, engaged=False)
diff --git a/tests/test_reviewed_freeze_release.py b/tests/test_reviewed_freeze_release.py
new file mode 100644
index 0000000..02130c7
--- /dev/null
+++ b/tests/test_reviewed_freeze_release.py
@@ -0,0 +1,84 @@
+"""A delayed release must not clear an independently re-engaged freeze."""
+
+import json
+from pathlib import Path
+
+import pytest
+from test_m3_gui_operations_api import _bootstrap, _build_app, _post_command
+
+from krellbot import release_policy
+from krellbot.application import live_gate
+
+
+def test_delayed_paper_release_preserves_newer_freeze_with_same_reason(tmp_path: Path, monkeypatch):
+    monkeypatch.setattr(release_policy, "PAPER_ONLY_RELEASE", True)
+    monkeypatch.delenv("KRELLBOT_ENABLE_LIVE", raising=False)
+    token = "reviewed-freeze-test"
+    app = _build_app(tmp_path, bootstrap_token=token)
+    csrf, session = _bootstrap(app, token)
+
+    def release(payload):
+        status, _headers, body, _cookies = _post_command(
+            app,
+            csrf,
+            session,
+            {"schema_version": "1", "command": "operations.release_kill", "payload": payload},
+        )
+        assert status == 200
+        return json.loads(body)
+
+    live_gate.engage_kill(tmp_path, reason="same reason", now=1)
+    reviewed = live_gate.freeze_state(tmp_path).generation
+    assert reviewed == 1
+    assert release({"reviewed_generation": reviewed})["ok"] is True
+    live_gate.engage_kill(tmp_path, reason="same reason", now=2)
+    assert live_gate.freeze_state(tmp_path).generation == 3
+
+    files = [live_gate.kill_path(tmp_path), live_gate._generation_path(tmp_path)]
+    before = [path.read_bytes() for path in files]
+    for payload in ({}, {"reviewed_generation": 1}, {"reviewed_generation": True}, {"reviewed_generation": 0}):
+        result = release(payload)
+        assert result["ok"] is False
+        assert result["code"] == "freeze_changed"
+        assert [path.read_bytes() for path in files] == before
+    assert release({"reviewed_generation": 3})["ok"] is True
+    assert not live_gate.freeze_state(tmp_path).engaged
+    assert not files[0].exists()
+
+
+def test_guarded_release_refuses_legacy_only_freeze(tmp_path: Path):
+    path = live_gate.kill_path(tmp_path)
+    path.parent.mkdir(parents=True)
+    path.write_text(json.dumps({"engaged": True, "reason": "legacy", "engaged_at": 1}))
+    before = path.read_bytes()
+    assert live_gate.freeze_state(tmp_path).engaged
+    with pytest.raises(live_gate.EntryFrozen, match="freeze_changed"):
+        live_gate.release_kill(tmp_path, reviewed_generation=0)
+    assert path.read_bytes() == before
+    assert not live_gate._generation_path(tmp_path).exists()
+
+
+@pytest.mark.parametrize("payload", [{}, {"reviewed_generation": 99}, {"reviewed_generation": None}])
+def test_live_enabled_build_keeps_existing_release_contract(tmp_path: Path, monkeypatch, payload):
+    monkeypatch.setattr(release_policy, "PAPER_ONLY_RELEASE", False)
+    monkeypatch.delenv("KRELLBOT_ENABLE_LIVE", raising=False)
+    token = "release-compatibility-test"
+    app = _build_app(tmp_path, bootstrap_token=token)
+    csrf, session = _bootstrap(app, token)
+    live_gate.engage_kill(tmp_path, reason="fixture", now=1)
+    status, _headers, body, _cookies = _post_command(
+        app,
+        csrf,
+        session,
+        {"schema_version": "1", "command": "operations.release_kill", "payload": payload},
+    )
+    assert status == 200
+    assert json.loads(body)["code"] == "kill_switch_released"
+    assert not live_gate.freeze_state(tmp_path).engaged
+
+
+def test_release_writer_retains_unguarded_cli_contract(tmp_path: Path):
+    live_gate.engage_kill(tmp_path, reason="fixture", now=1)
+    result = live_gate.release_kill(tmp_path)
+    assert not result.engaged
+    assert not live_gate.kill_path(tmp_path).exists()
```

</details>

Local B evidence on the exact #1075 source: frontend typecheck passed and 60 related frontend tests passed; 26 targeted Python tests passed and one existing test failed because it still expects a bare paper release to succeed. No native or full CI claim. The existing case that needs named approval is `tests/test_m3_gui_operations_api.py::test_operations_kill_writes_file_and_release_removes_it`: pass the reviewed generation while retaining all success and removal assertions. That existing test was not changed.

Fixture matrix: freeze generation 1, release, then engage generation 3 with the same reason. A release reviewed at generation 1 must leave both generation and kill files byte-identical; a release reviewed at generation 3 must still work. Cover no generation, invalid types and legacy-only state. Before changing a pinned existing test, identify its exact name and scope. This guard is selected only by the paper release policy, not by the presence of a client field or freeze provider. Live-enabled workstation and CLI compatibility were checked offline. No release approval.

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
