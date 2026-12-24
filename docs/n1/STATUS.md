# n+1 status

2026-12-18 · [Traceability](TRACEABILITY.md) · [Acceptance](PLAN.md)

## Paper beta.4

- [Interrupted Start evidence](https://github.com/d4rkpr10r-Labs/krellbot/issues/918#issuecomment-7741136799) on 18 December. In the pinned Windows UI preview on Kraken and Coinbase, a different revision looked like success and a delayed empty status offered a retry after Start succeeded. Reloading after a lost reply removed Check status. A manual retry sent a second command, which the server refused with `already_armed`. One deployment remained. Native tests are still open. The unpublished candidate passed 21 focused cases, typechecking, build and ten offline Chromium checks. The wider wizard run with the first 20 cases had 154 passes and eight failures in the unchanged fixture lacking the fleet read. See Waiting on Joe.

- [Restart evidence](https://github.com/d4rkpr10r-Labs/krellbot/issues/918#issuecomment-7741136799). The original Windows UI assets and matching source APIs kept one fill across the beta.3 to beta.4 preview. A new loopback port showed Welcome again. **Let’s go → Skip setup → Run** recovered the position. On both native hosts record the port change, navigation and ledger separately. The isolated native upgrades remain open.
- Development only. [#1163](https://github.com/d4rkpr10r-Labs/krellbot/pull/1163) adds an explicit shortcut on top of #911. This does not change the pinned preflight. The first [hosted frontend job](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49936777227/job/153914202811) failed on the inherited Pause assertion. Head `9f67872981ca1c5a1c294f53a9275ccf30b481cc` adds the unchanged #933 squash above #911. Integration with main leaves only five recovery files relative to the parent integration. [Required CI](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49941896195) passed. Keep this stack out of the queue pending the revision check below, parent integration and independent review.

- **[#933](https://github.com/d4rkpr10r-Labs/krellbot/pull/933)** · Joe [confirmed B](https://github.com/d4rkpr10r-Labs/krellbot/pull/933#issuecomment-7726430549) on head `905ccff4c2caeccf14325bd76870c0030701b63f`. [Hex clearance](https://github.com/d4rkpr10r-Labs/krellbot/pull/933#pullrequestreview-6345945294) is comment-only. Protected squash [`025b068b2c0b468c085b4a73166b8f20d25d72ac`](https://github.com/d4rkpr10r-Labs/krellbot/commit/025b068b2c0b468c085b4a73166b8f20d25d72ac) landed with the reviewed tree. See the [paper beta preflight](reviews/beta4/README.md).
- [#1157](https://github.com/d4rkpr10r-Labs/krellbot/pull/1157) landed at `f5d409b096d399c327dc26a0e9f75c92e96925ad`. [#1158](https://github.com/d4rkpr10r-Labs/krellbot/pull/1158) landed at `4d870245fbcc574eec16ff3a3da6964f5c866ed4`. Use [unsigned preflight 49627667784](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49627667784) for Windows and Apple silicon. Linux desktop is paused. Preserve Linux CI and the server runtime.
- [#1159](https://github.com/d4rkpr10r-Labs/krellbot/pull/1159) at `9102e1dd76b60be6492edb0cee8fc70f23fc36bc` restricts desktop uploads to Windows x86-64 and macOS arm64. [CI](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49705552529) and [frozen checks](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49705552399) passed. [Hex reviewed this workflow](https://github.com/d4rkpr10r-Labs/krellbot/pull/1159#pullrequestreview-6364507472). Joe retains workflow approval and protected submission. Tagged uploads remain untested.
- [#1161](https://github.com/d4rkpr10r-Labs/krellbot/pull/1161) at `5d49924291723d0a07b6fdacbaec3c06a8bfa04b` stages DigitalOcean updates outside the boot checkout. J2 landed at `b43be3cd02d609eed26d6b73939f49c2f1c55b8f` with the reviewed tree. The four J1 patches replayed byte for byte. 15 local checks passed. [All nine CI checks](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/50014606645) and [container smoke](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/50014606690) passed on that revision. [Hex verified all ten file blobs](https://github.com/d4rkpr10r-Labs/krellbot/pull/1161#pullrequestreview-6388294332). Image, native boot and recovery evidence remain open. See [current heads and evidence](https://github.com/d4rkpr10r-Labs/krellbot/issues/918#issuecomment-7741136799). These changes are outside the original 260 PR inventory.
- Offline rehearsal only. Combining #1159 and #1160 produced tree `8774e3e6b05d4de02607efd5f65889bcb8537481`. Adding only the four J1 commits’ delta matched the direct combined tree `584788c0be17ae75e8afbce19ea058bde92fce1e` with byte-identical J1 changes. The asset and update checks passed 18 cases, and container contract and scheduler tests passed 63. No provisioning or package qualification.
- On 18 December at 16:29 UTC, 291 open PRs had 611 submitted reviews, no unresolved inline threads and no queue entries. GitHub reported 286 successful heads and five failures ([#895](https://github.com/d4rkpr10r-Labs/krellbot/commit/4c329848c1fb69912e7d3aff32159f1e99a582c2/checks), [#1108](https://github.com/d4rkpr10r-Labs/krellbot/commit/b21f26c71ca736be37757d509a1535e2608f6b0d/checks), [#1130](https://github.com/d4rkpr10r-Labs/krellbot/commit/5b6eb586e4b6f63e455033d1e7e8fd0dfa5b80ee/checks), [#1137](https://github.com/d4rkpr10r-Labs/krellbot/commit/81032e5cf3ee9be99d34a5550377220747dcf505/checks), [#1148](https://github.com/d4rkpr10r-Labs/krellbot/commit/4a29408c60c4a83c54ecd8cc755524618e40abda/checks)). The 260 open n+1 PRs accounted for 523 reviews, 256 successful heads and four failures. [#1122 passed all nine required jobs](https://github.com/d4rkpr10r-Labs/krellbot/pull/1122#issuecomment-7845506929). #1165 also passed and remains an owner-only proposal. This snapshot predates the reporting commit. See [current CI](https://github.com/d4rkpr10r-Labs/krellbot/pull/1122/checks).
- [Saved replay and scheduler integration](https://github.com/d4rkpr10r-Labs/krellbot/pull/917#issuecomment-7762243762) needs no fixture exception. Carry the existing three-file scheduling change once when both #917 and #913 are present. The unchanged replay test passed with it.

- The [#1075 integration checks](https://github.com/d4rkpr10r-Labs/krellbot/pull/1075#issuecomment-7762295576) cover all eight batch 06 heads. Its five descendants retain the reviewed release test. On [#1134](https://github.com/d4rkpr10r-Labs/krellbot/pull/1134#issuecomment-7762296321), the changed suites and freeze checks passed 266 Python and 37 UI cases with the frozen dependencies.

- **[Maker receipt decision](decisions/maker-receipt.md).** The latest #1091 and #1134 revisions check for clock regression immediately on admission. Neither refresh changes the two integration expectations. Keep #1075 separate.

- **M31.6 paper recovery.** Joe authorized the tick guard and the two Apply refusal entries. [#882](https://github.com/d4rkpr10r-Labs/krellbot/pull/882#issuecomment-7823347845) `4415033cc940346b504dbef4b13aa8e5479d6449` passed nine required checks, 1,137 local Python tests and 181 focused frontend tests. The scanner is unchanged. The bounded lookup holds ambiguous history while preserving same-ID recovery. Older Linux wheel writes and indexed readback passed on two upgraded clones. Native rollback remains unverified. The [pre-v0.9.9 requirement](https://github.com/d4rkpr10r-Labs/krellbot/pull/882#issuecomment-7823369473) remains open. A clean arm must still buy and Apply alongside older Outbox records and unrelated wallet buys. On [77390d97ee52ac37fc0fabd9dacbcd2f067a4978](https://github.com/d4rkpr10r-Labs/krellbot/pull/882#issuecomment-7826295789) null and nonnumeric timestamps caused exceptions in paper entry, exit and stop repair. Apply refused the wallet. The author pushed [e49fa0fb0a21c5f889a3f6cc3d2d8d04f9973e48](https://github.com/d4rkpr10r-Labs/krellbot/pull/882#issuecomment-7827997930). All nine required checks passed. On an isolated export, 143 tests passed including the eight former failures. Unknown times held entry and Apply while sale and repair succeeded. Hex cleared the timestamp finding only. These fixtures do not establish compatibility for every historical home. The [protected squash](https://github.com/d4rkpr10r-Labs/krellbot/commit/d376de2f4bfe0688ea6b80372e434ce9ba21e335) landed at 19:45 UTC on 18 December. The single parent and tree matched the tested queue entry. Keep #883 separate.

- **M46.K4 snapshots.** [#884](https://github.com/d4rkpr10r-Labs/krellbot/pull/884#issuecomment-7839602930) `9f406c8c1525e063e87a6c8d3c27c57ca1038335` reconciles Kraken orders across books before crediting a legacy fill. The shared lookup rejects ambiguous ownership, non-text IDs and out-of-range references. All eight independent sets passed (392 cases), as did 24 whitespace checks and 2,344 repository tests including 926 acceptance cases. The [author released the hold](https://github.com/d4rkpr10r-Labs/krellbot/pull/884#issuecomment-7839752634) after the documentation update. [All nine required checks passed](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/50290828294). The [prior Windows cancellation](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/50287413338/job/155108731415) remains recorded. Recheck each successor after the parent squashes.
- **Coinbase on #884.** Keep [post-cancel snapshots](https://github.com/d4rkpr10r-Labs/krellbot/pull/884#pullrequestreview-6405651369), [cursor type refusal](https://github.com/d4rkpr10r-Labs/krellbot/pull/884#issuecomment-7829124149), #862 and #876 separate. Draft only. No live qualification.

- 21 December · Joe authorized the checked WAL flush in the unreadable Outbox case on [#910](https://github.com/d4rkpr10r-Labs/krellbot/pull/910) and its inclusion in [#915](https://github.com/d4rkpr10r-Labs/krellbot/pull/915). Forced connection cleanup now leaves the injected damage intact on both heads. All existing refusal and no-change assertions remain. Independent review and parent integration remain required.

## Waiting on Joe

- **Upgrade fixture blocking [#908](https://github.com/d4rkpr10r-Labs/krellbot/pull/908#issuecomment-7791441454) and both dependent stacks.** Authorize the #1105 change to `_commit_lost_live_entry` in `tests/test_upgrade_keeps_home_and_armed_runs.py` and its new `test_upgrade_home_can_be_collected_during_prediction_status` regression on #908 at `68fef01235b8e9d12c58a9468cdf391aa3f02f57`. Close the failed-send writer before reading prediction status. The [Ubuntu 3.13 queue job](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/50373224742/job/155405299912) left ops.sqlite-wal before install. Forced collection reproduced the failure on the group source. With the explicit close in a local harness all 24 tests passed, including the unchanged no-WAL assertion. Require fresh CI on the correction.
- **[A on #896](https://github.com/d4rkpr10r-Labs/krellbot/pull/896).** Chosen, awaiting Joe's confirmation on head `ea8682af267875b9714c228b4846ae74bddaa636`.
- **[A on #900](https://github.com/d4rkpr10r-Labs/krellbot/pull/900).** Chosen, awaiting Joe's confirmation on head `8811d19d14e6b1ea460128a8a750c4a6674e133f`.
- **[A on #903](https://github.com/d4rkpr10r-Labs/krellbot/pull/903).** Chosen, awaiting Joe's confirmation on head `1fb109fb414ea0ceedf6c3eee3a7eeb55173566a`.
- **Review and landing.** [Start with batch 01](https://github.com/d4rkpr10r-Labs/krellbot/blob/n1/F-04d-review-batches/docs/n1/reviews/01.md). Handle owner-only files. The current diffs require Code Owner review on 76 PRs. Recheck coverage after each rebase. Hex independently verifies current revisions. A digest or green job confers no approval. Rebase on parent changes and rerun checks before landing. No change to signing, live qualification or the paper-only release is requested.
- **Desktop preflight.** Connect isolated Windows x86-64 and Apple silicon hosts with GitHub Actions artifact read access. Use the [native checks](reviews/beta4/README.md). [Hex cleared the asset guard on #1159](https://github.com/d4rkpr10r-Labs/krellbot/pull/1159#pullrequestreview-6364507472) at `9102e1dd76b60be6492edb0cee8fc70f23fc36bc`. Joe can now review the workflow and submit the protected squash once required gates pass. Keep tagging and publication separate.
- **Paper Start recovery.** On [#1163](https://github.com/d4rkpr10r-Labs/krellbot/pull/1163#issuecomment-7791080412) at `9f67872981ca1c5a1c294f53a9275ccf30b481cc`, confirm two scopes separately. For the revision check, verify the selected paper market and revision against the fleet and authorize scenario-specific `fakePaper.listFleet` responses in `FirstRunWizard.recovery.test.tsx`. Cover the matching row and confirmed absence. Preserve every assertion. For reload recovery, separately authorize saving a pending Start before dispatch in `FirstRunWizard.tsx` and `firstRunWizardPersistence.ts` so the next visit can check status first. [Hex confirmed the revision mismatch](https://github.com/d4rkpr10r-Labs/krellbot/pull/1163#issuecomment-7843020595).
- [32 · #1119](https://github.com/d4rkpr10r-Labs/krellbot/pull/1119) · One Linux host for F-02, P-02, P-04, X-07 and the separate private book trial chosen by Joe's delegate, awaiting Joe's confirmation on head `18eee2e7c4268291c6c8fb5aade34ccec5dee267`.
- **One Linux host.** Name the idle machine, reserve the private account and supply verified public identifiers. Run benchmarks offline. Permit only the four public venues’ HTTPS and WebSocket book endpoints for the separate bounded trial after designation. Keep results and recordings private. [Checklist and commands](https://github.com/d4rkpr10r-Labs/krellbot/blob/n1/F-04d-review-batches/docs/n1/fixed-runner/README.md)
- **V-10c test inputs.** Authorize [the two fixture changes on #1113](https://github.com/d4rkpr10r-Labs/krellbot/pull/1113#issuecomment-7772454441) at `5da770fa48e2f2cf5b27dd78b73b7b7aef68064a` for the new #1084 parent. This unblocks #1113, #1128, #1130, #1132, #1137 and #1139. Keep production evidence mandatory.
- [22 · #1075](https://github.com/d4rkpr10r-Labs/krellbot/pull/1075) · B for R-04a and R-11a, comparing the shared writer’s generation under the paper freeze lock chosen by Joe's delegate, awaiting Joe's confirmation on head `bbad62589da6c63bd48d142045ae8157c236e1a2`.
- **Writer lifetime on #1130.** Confirm [the named upgrade fixture change](https://github.com/d4rkpr10r-Labs/krellbot/pull/1130#issuecomment-7804834351) at `5b6eb586e4b6f63e455033d1e7e8fd0dfa5b80ee`. Allow the failed outbox writer to close explicitly in `_commit_lost_live_entry` and keep the forced collection regression from #1105. All 13 existing tests and the no-WAL check remain byte-identical. The correction and three replays are local only. The #1105 fixture also requires confirmation before landing.
- **Fee disclosure and paper options.** On [#885](https://github.com/d4rkpr10r-Labs/krellbot/pull/885#issuecomment-7817186207) `ed3213187dd5b417640512d4031ba6ae0d140e6d`, authorize a distinct failure path for malformed optional fee data and six regression cases. The live list stays empty, but four malformed inputs restored three Kraken pairs despite an explicit paper exclusion. Preserve structural validation and ordinary offline behavior. Resolve the #870 parking notes before integration.
- **Public report forms.** [#886](https://github.com/d4rkpr10r-Labs/krellbot/pull/886#issuecomment-7818083976) `720cf9902e120aa9d5a3b3c9eddd43012cf22a78` now requests excerpts and warns about unsanitized notes. [CI passed](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/50136402577). Exercise the rendered links and reconcile the private disclosure route with #879. Both #886 and #903 add different default templates. Resolve the conflict preserving #903 option A and check the milestone, risk label and test disclosure obligations before rollout.
- **Prediction monitoring journey.** On [#895](https://github.com/d4rkpr10r-Labs/krellbot/pull/895#issuecomment-7815522428) `4c329848c1fb69912e7d3aff32159f1e99a582c2`, authorize only the two identity fields and the three exact comparison assertions in `frontend/e2e/prediction-monitoring.spec.ts`. The unmodified mock omits book identity and expects a joint payout claim. The isolated proposal passed Chromium. The committed journey remains a blocker. Keep #908 integration separate.
- **Maker rollback on #1064.** Confirm [the three negative-age expectations](https://github.com/d4rkpr10r-Labs/krellbot/pull/1064#issuecomment-7803724137) on `6feea1e360f2ca441b453d1d2ef22d61ce1d94b7` for the standalone branch. Use the #1091 integration expectation of 409 and an unchanged receipt. Retain every timing input and the authorized sale on ordinary expiry. Hold #1070, #1073 and #1078 and their descendants for the correction. The separate integration confirmation still applies.
- **Grid clock integration.** On #1091 `b3e9a1930a25105f0f255e3d64cab47c7aee915e`, [confirm only the −1 ms grid case](https://github.com/d4rkpr10r-Labs/krellbot/pull/1091#issuecomment-7805188992) inherited from #1056 at integration with #1070. Require HTTP 409, unchanged persisted bytes and receipt, no fills and one buy on recovery. Retain ordinary expiry and reduction assertions. Reconcile ADR 1011 with ADR 0624. This also affects #1134 and is separate from the maker cases below.
- **Protected development reviews.** Hex found no technical blocker on [#866](https://github.com/d4rkpr10r-Labs/krellbot/pull/866#pullrequestreview-6365016789) at `a794aa0b706e17cb3c60d446b308a3d6680e9065` or [#880](https://github.com/d4rkpr10r-Labs/krellbot/pull/880#pullrequestreview-6365017148) at `ddeea0c7a8241a71738398928a330b5d7a4942dd`. Both passed nine CI jobs, frozen builds and CodeQL. Complete required owner reviews and protected squash submissions one at a time. Verify each landed parent and refresh the second head if required. No live qualification.
- **DigitalOcean image.** J2 has landed. Keep J1 on hold until Joe supplies the approved Linux amd64 release image and digest and the native evidence is available. No provisioning or publication.
- **Human studies · C-09 and C-11.** These studies are independent of merge review. Run [two separate ten-person cohorts](https://github.com/d4rkpr10r-Labs/krellbot/blob/n1/C-11a-study-handoff/docs/n1/studies/README.md). C-09 requires at least eight correct unaided participants per path under five minutes. Before C-11 recruitment, [inspect Jobs and Replay history](https://github.com/d4rkpr10r-Labs/krellbot/blob/n1/C-11c-study-history/docs/n1/studies/history-preflight.md) for all [six native forms](https://github.com/d4rkpr10r-Labs/krellbot/blob/n1/C-11b-study-cases/docs/n1/studies/competitive-trial.md). Match lawful cases in Freqtrade, Homerun and Bot for Kalshi and freeze the keys with a second examiner. For each peer require at least 25% lower median time both overall and among participants correct on both attempts. Require at least one such pair and no loss in overall or per-part accuracy. Zero participants counted.
- **Maker test scope.** Confirm [the recorded Codex reply](https://github.com/d4rkpr10r-Labs/krellbot/pull/1091#issuecomment-7783104492) on #1091 `b3e9a1930a25105f0f255e3d64cab47c7aee915e` for independent verification before landing #1091 and #1134. The agent transcription does not count as a GitHub approval.
- **ASGI fixture scope.** [#942](https://github.com/d4rkpr10r-Labs/krellbot/pull/942) at `80ba0fd0531983b4320ca661a77d8ccc41f5060c` needs Joe’s explicit decision on sharing a scoped loop in `tests/test_ns06_api.py` and `tests/test_research_sweep_trial_ledger.py`. New files `tests/asgi_loop.py` and `tests/test_asgi_request_lifetime.py` cover cleanup and isolation. Preserve the assertions after #937 lands.
- **Synthetic candle time.** [#946](https://github.com/d4rkpr10r-Labs/krellbot/pull/946) at `2fce80cb62c7bb3e58499db4ce3c132f22dd9b22` needs a separate decision on using one fixture instant in `tests/test_krell_load_candles.py`, `tests/test_octobot_additional_paper_venues.py`, `tests/test_phemex_spot_public.py` and `tests/test_public_spot_feeds.py`. The helper is `tests/fakes/paper_time.py`. Recheck after #942 lands. This gives no native scheduler evidence.
- **Installed Windows Stop.** Recheck [#1043](https://github.com/d4rkpr10r-Labs/krellbot/pull/1043) during active snapshot reads after the parent refresh. Verify a successful stop remains visible after restart on isolated paper data.
- **Study privacy.** Before recruitment, rehearse [the operator setup](https://github.com/d4rkpr10r-Labs/krellbot/pull/1121#issuecomment-7767478795) with #1156. Check sight lines, screen sharing and scrollback. Pseudo-terminal checks cannot establish privacy in the room. This does not gate merges.
- **M46.F9 and F20.** [#868](https://github.com/d4rkpr10r-Labs/krellbot/pull/868#issuecomment-7763509727) at `135531e950a62ebf3610fd6ceebd7a6a524003c3` keeps D26 through D34 pending individually. Joe can review the task scope and K18-before-K19 order independently. Record each choice explicitly before relying on it. Named test edits need separate permission.
- **Venue matrix and Accounts.** [#870](https://github.com/d4rkpr10r-Labs/krellbot/pull/870#issuecomment-7653808321) at `b7247e1c549b9d33d0f72494044db00e85bbd2dc` needs a decision on the session loader and when screens switch to matrix reads. Decide whether [#887](https://github.com/d4rkpr10r-Labs/krellbot/pull/887#issuecomment-7760317209) at `3087310a89da45bb3afbaee965f4648f4baa067d` may keep AccountsPanel.signal.css. Replaying its two commits on corrected #870 preserved the Accounts tree except for leaving M32.2 unchecked. Refresh after the actual #870 squash.
- **Restored homes.** [#872](https://github.com/d4rkpr10r-Labs/krellbot/pull/872#issuecomment-7653865967) at `8145f1b5c8d876cfdfc4474615c5275012ee9719` needs the position, gated API and explicit backup-fence decisions. Decide [mixed-mode policy and the named test changes](https://github.com/d4rkpr10r-Labs/krellbot/pull/872#issuecomment-7657023820) with #877. Together the two suites passed 141 cases and failed the same-venue mixed-arm expectation. The recommended behavior is to refuse ambiguous adapter identity and keep the hold.
- **Saved catalogue.** [#878](https://github.com/d4rkpr10r-Labs/krellbot/pull/878#issuecomment-7760317775) at `8dae12a8aecc3e6a62c9a9c63b5f67f1bf6b667b` needs a decision on passing the saved-list marker and verification time through client.ts and retaining the M41.16 failure wording. Offline fallback checks do not establish availability of the deployed catalogue.
- **M46.K1 adapter identity.** [#877 exact proposal](https://github.com/d4rkpr10r-Labs/krellbot/pull/877#issuecomment-7759770086) on `1749fc8cde3fb5a6fbd66d7ae584b4dac4372264`. Decide whether the 21 named files may declare fake adapter modes and pass mode arguments. Decide the #860 and #881 fixture additions separately if integrated. Missing identity still reaches standalone snapshot reads. Keep K1 unchecked.
- **M46.K2 Stop.** [#883](https://github.com/d4rkpr10r-Labs/krellbot/pull/883#issuecomment-7656395671) at `2c96787cfa083a75ae61c5ed802e24a69e8c434a` needs a separate decision on declaring the test venue live in `test_live_run_stops_from_the_workstation.py` when #877 integrates. Decide whether [paper Stop must refuse both orderings](https://github.com/d4rkpr10r-Labs/krellbot/pull/883#issuecomment-7761596382) of mixed arms. Paper first removed both records in the isolated probe. The two existing refusal-card exceptions do not cover this case.
- **Coinbase F18 and F19.** [Offline comparison](https://github.com/d4rkpr10r-Labs/krellbot/pull/876#issuecomment-7762114769) of #862 `ae010fae31e2e95e15af7087a20bf47fc5f8e772` and #876 `aa53dd500c857f4262fe238fb06edf1584202d31`. [Keep the F18 fallback](https://github.com/d4rkpr10r-Labs/krellbot/pull/862#issuecomment-7842986250). Joe, complete the Codex review on #862 and confirm the F19 adjacent helper and constant scope on #876. Recheck F19 and #884 after the actual F18 squash. The [omitted sell on an apparently complete page](https://github.com/d4rkpr10r-Labs/krellbot/pull/862#issuecomment-7818869288) remains undecided.
- **Coinbase stop protection.** Joe, create a separate follow-up task before Coinbase live qualification. [The recorded decision](https://github.com/d4rkpr10r-Labs/krellbot/pull/862#issuecomment-7844564580) keeps F18 unchanged, pending its owner review. [The comparison across branches](https://github.com/d4rkpr10r-Labs/krellbot/pull/862#issuecomment-7844517195) traces the regression to F18 even with its fallback disabled. F19 and K4 inherit it. When Coinbase leaves the stop’s base available and a listed personal sell lacks `filled_size`, Exit and Close can cancel the strategy stop and sell nothing, leaving the position unprotected. Close reports `nothing_to_close`. This differs from a sell omitted from the list. Recheck both paths with the [fake account](https://github.com/d4rkpr10r-Labs/krellbot/pull/884#issuecomment-7839602930) at 0.25, 0.5 and 0.75 BTC free. The complete controls sold 0.25, 0.5 and 0.5 respectively. Preserve the external inventory and duplicate entry guards.
- **M46.K4 review.** Joe, complete the [owner’s Codex review on #884](https://github.com/d4rkpr10r-Labs/krellbot/pull/884) and record the reviewed SHA there. Keep the PR in draft until #862 and #876 land. Require fresh checks and independent Hex review on the resulting head. No live qualification is requested.
- **D3 security and backup events.** [#879](https://github.com/d4rkpr10r-Labs/krellbot/pull/879) at `1a5bc750fd92ebb6328932df9b3368e017e21251` leaves D3 unchecked. Settle [D23 key storage wording](https://github.com/d4rkpr10r-Labs/krellbot/pull/878#issuecomment-7653867646) and review removal of the two backup path arguments alongside the event fields. The offline transport received only the event name and install ID with consent on.
- **Research inspector and trace wording.** On [#1131](https://github.com/d4rkpr10r-Labs/krellbot/pull/1131#issuecomment-7792894247) `3908576d4ef503da9c5051b5cd1b744b0ac36ebf`, authorize the proposed `ResearchView.barAndFills.test.tsx` wording change where the inspector is introduced and confirm the separate replacement-focus scope. On [#1153](https://github.com/d4rkpr10r-Labs/krellbot/pull/1153#issuecomment-7792895327) `93f43a520aebfc979bb91d229fa7258c6bb419cc`, confirm the added sparse disclosure check. The local proposals passed 40 and 69 UI tests, TypeScript, keyboard and touch inspection, and Cancel focus return at 1280 and 390 px. Hosted CI passed on the published heads only. Keep the [trace assertion](measurements/research-join.md) separate for the #1152 integration.
- **V-05b test scope.** On [#1153](https://github.com/d4rkpr10r-Labs/krellbot/pull/1153) `93f43a520aebfc979bb91d229fa7258c6bb419cc`, confirm the [six wording cases](https://github.com/d4rkpr10r-Labs/krellbot/commit/93f43a520aebfc979bb91d229fa7258c6bb419cc) in `ResearchView.selectedBarDecision.test.tsx` and the separate [writer lifetime edit](https://github.com/d4rkpr10r-Labs/krellbot/commit/5df243e22f760f51e3a889a26377811ef76c5794) in `tests/test_upgrade_keeps_home_and_armed_runs.py` before landing. It scopes the lost-reply writer instead of forcing collection. Keep the WAL and home byte comparisons. If [#1105](https://github.com/d4rkpr10r-Labs/krellbot/pull/1105) lands first, reconcile its explicit close and collection regression once before seeking fresh review. The sparse archive change leaves that fixture untouched. The UI checks require the recorded-fill qualification and distinguish unavailable evidence. Both test edits remain pending owner confirmation.
- **M46.B6 paid pack identity.** [#881 decision](https://github.com/d4rkpr10r-Labs/krellbot/pull/881#issuecomment-7761500397) on `b31a281d53d646e7bd279ac65e3c18bb8e2dc498`. Decide whether to persist verified paid identity at arm time and how to recover legacy copies with no remaining evidence. The draft now leaves B6 unchecked. Revoked and lapsed licences held flagged copies and paid paths, but an unflagged copy lost the hold when the original could no longer be read.
- **K14 downgrade qualification.** [#854](https://github.com/d4rkpr10r-Labs/krellbot/pull/854) at `bfaa82cd96073cfad8fbb7765f2bff07ec103fd0` stays open. Authorize the actual archive qualification separately. Record source SHA, archive digest, platform, command and refusal reason. The internal paper candidate and installer stub do not establish a published downgrade.
- **Licence and startup scope.** [#864](https://github.com/d4rkpr10r-Labs/krellbot/pull/864#issuecomment-7653807136) records the pending alert and diagnostic file decisions for #860 and #881 and the oversized pack listing policy. [A6 recovery proposal](https://github.com/d4rkpr10r-Labs/krellbot/pull/864#issuecomment-7762775391) on `52037df1adda4304e971437ec9877a5a4bdb4331`. Decide whether to retain the 128 MiB job and 1 MiB pack limits per file and permit the proposed OperationsView.tsx change with two new regressions. Two isolated starts loaded later valid files, but the UI changed case and underscores in skipped paths. A6 stays open. [Combined alert check](https://github.com/d4rkpr10r-Labs/krellbot/pull/860#issuecomment-7762872925) also isolates the licence cache warning. Decide whether its path gets the same display treatment. [678 offline checks](https://github.com/d4rkpr10r-Labs/krellbot/pull/860#issuecomment-7818868270) passed on the combined tree, including corrupt-cache refusal, free entry, repair, exits and diagnostic isolation. Confirm application/alerts.py and the diagnostic call in api/app.py on #860 `6c453b1e2dd18ad31b3893ad712b8c80947eefd0` directly in the PR.
- **Instruction change.** Review draft [#1165](https://github.com/d4rkpr10r-Labs/krellbot/pull/1165) `2e41dc04fee3be9bb68ce947c628fd15e171f49b` separately. Decide whether to remove the PR cap and reconcile the cap reference in #896 if both land. Keep manual approval and merge requirements intact.
- [02 · #1154](https://github.com/d4rkpr10r-Labs/krellbot/pull/1154) · F-01b draft directly above unchanged #896 at `13ca43f12cd40291f6cdc4f9a2c2a07bd30a2567`; inherited Pause test red, not ready for confirmation.
- [12 · #1000](https://github.com/d4rkpr10r-Labs/krellbot/pull/1000) · D-06 private book trial B, offline until designation chosen by Joe's delegate, awaiting Joe's confirmation on head `607724836e9837a8106a539ca4f50eab10464181`.
- [12 · #1003](https://github.com/d4rkpr10r-Labs/krellbot/pull/1003) · C-09 study run by Joe independently of merging chosen by Joe's delegate, awaiting Joe's confirmation on head `cedae260ab54e1453aa69c1cde41bec0315de853`.
- [14 · #1015](https://github.com/d4rkpr10r-Labs/krellbot/pull/1015) · D-10 private book trial B, offline until designation chosen by Joe's delegate, awaiting Joe's confirmation on head `38e5139f3d5e6bb53257b501f5ee4ac781194477`.
- [20 · #1014](https://github.com/d4rkpr10r-Labs/krellbot/pull/1014) · C-11 study run by Joe independently of merging chosen by Joe's delegate, awaiting Joe's confirmation on head `caf4187c70ed07e6fedacb8ce83f8c9b63481725`.
- [29 · #1120](https://github.com/d4rkpr10r-Labs/krellbot/pull/1120) · B for D-06 and D-10, bounded private public-book access after host designation chosen by Joe's delegate, awaiting Joe's confirmation on head `e757852f8bc1f7c51de332301d2259b1473897c0`.
- [34 · #1122](https://github.com/d4rkpr10r-Labs/krellbot/pull/1122) · Pack execution first, then agent controls, competitive gaps and remaining work chosen by Joe's delegate. Joe must confirm the full SHA of the [current PR revision](https://github.com/d4rkpr10r-Labs/krellbot/pull/1122). The table records a pre-publication snapshot.
- The #1122 entry names the generator commit before publication. Confirm the current reporting head directly on [#1122](https://github.com/d4rkpr10r-Labs/krellbot/pull/1122) after the separate review of [a6887e186a](https://github.com/d4rkpr10r-Labs/krellbot/commit/a6887e186aaf241fd314e2eaa7cad583080fbafd).
- **M47 proposal.** [#1164](https://github.com/d4rkpr10r-Labs/krellbot/pull/1164) `dfe862775090596fcf83077b889cfe5ce3a3051c` specifies one trusted snapshot for both preview validation and requests. [CI passed](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/50136550302). Decide whether to schedule after M46 and confirm legal text, consent, export, attempt and token limits before implementation. Neither beta nor 1.0 depends on it.
- **M46.H1 naming.** [#888](https://github.com/d4rkpr10r-Labs/krellbot/pull/888) `5f0c04bf56ad39644bff192e605dd8dc75ff68b5` now includes #870’s unchecked M32.2 correction. [CI](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/50081610527), frozen and smoke passed. Retain the #870 scope decision and settle XT versus XT.COM separately.
- **[M46.K15 simultaneous arms](https://github.com/d4rkpr10r-Labs/krellbot/pull/1205).** Authorize a narrow change to `src/krellbot/config.py` under the existing save lock. Before numbering a new arm, reject an opposite-mode run on the same venue even when the pair differs. A concurrent ETHUSD live save and SUIUSD paper save reproduced the mixed Kraken state offline. Keep both existing stale-arm tests intact and add both race directions to the K15 suite. Also authorize only the fixture order in `test_a_live_arm_first_on_the_exchange_neither_seeds_the_wallet_nor_sizes_first` in `tests/test_entry_size_preview_matches_tick_sizing.py`. Arm paper first, then prepend the live record to model a legacy mixed home. Preserve all assertions. [CI reproduction](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/51591357761/job/159457246204).

## [Review batches](reviews/README.md)

### 17 December · paper evidence

- #1064 sold a resting offer on both 1 ms clock reversals. The local correction preserved journal bytes and permitted one sale after recovery. The original file still expects HTTP 200 in three rollback cases. With the integration expectations the isolated preview passed 46 checks. The two resting-offer regressions passed on the previous #1091 and #1134 revisions. A third probe exposed a reversal masked by recovery during valuation. See the [new local results](decisions/maker-receipt.md#clock-recovery-during-valuation). No approval or merge is implied.
- [#1032 CI](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/50034046741) and [frozen checks](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/50034046744) completed on `00cdd8b17ddf348d3d1fcdb4407915e3acef818f`. Later descendants require their own runs.
- With #1070 applied locally, the same 22 grid and freeze checks passed on each of #1075, #1079, #1082 and #1085. The −1 ms grid case first disagreed at #1091. #1091 had 180 passes and one failure. #1134 had 194 passes and one failure. Both preserved every option B file from their respective tips. A separate probe on each verified refusal, identical stored bytes and one recovered buy. Both passed 51 UI tests, TypeScript and Ruff. [Decision and reproduction](https://github.com/d4rkpr10r-Labs/krellbot/pull/1091#issuecomment-7805188992).
- #1117 integrated the refreshed #1116 storage branch and the prepared #1110 maker parent in either order on local tree `bf401988566a84a0d5f63a680480843993095f2b`. All 581 Python and 422 UI checks, Ruff and TypeScript passed. Rebuild after the standalone #1064 decision.
- On #1086 the [Windows 3.10 run](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/50037950779/job/154252368946) stopped at 75%. A local 1,000-row forecast comparison opened the archive twice on `89a6334f8fca2f99027b1db35d8b00a2be3bb1f6` and 1,001 times on the previous head. Both output hashes were `2611608d901470eeed31bc26481f8862de252c5821089b0005c2f589b5d36f0d`. Both [new Windows jobs passed](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/50044598055).
- #1130 avoided a redundant directory creation on the second tick. #1132 reduced a provisional stop from two wallet writes to one with the same closed-bar cursor and one sale on reload. Earlier Windows cancellations remain incomplete. Neither result establishes the cause of the timeout.

[01](reviews/01.md) · [02](reviews/02.md) · [03](reviews/03.md) · [04](reviews/04.md) · [05](reviews/05.md) · [06](reviews/06.md) · [07](reviews/07.md) · [08](reviews/08.md) · [09](reviews/09.md) · [10](reviews/10.md) · [11](reviews/11.md) · [12](reviews/12.md) · [13](reviews/13.md) · [14](reviews/14.md) · [15](reviews/15.md) · [16](reviews/16.md) · [17](reviews/17.md) · [18](reviews/18.md) · [19](reviews/19.md) · [20](reviews/20.md) · [21](reviews/21.md) · [22](reviews/22.md) · [23](reviews/23.md) · [24](reviews/24.md) · [25](reviews/25.md) · [26](reviews/26.md) · [27](reviews/27.md) · [28](reviews/28.md) · [29](reviews/29.md) · [30](reviews/30.md) · [31](reviews/31.md) · [32](reviews/32.md) · [33](reviews/33.md) · [34](reviews/34.md)

### Follow-up checks · 16 December

- **Tour sequencing.** [#1075](https://github.com/d4rkpr10r-Labs/krellbot/pull/1075#issuecomment-7775034158) owns the production reset. [#1122](https://github.com/d4rkpr10r-Labs/krellbot/pull/1122#issuecomment-7775035879) retains the distinct regressions. The [combined check](measurements/setup-tour-dec16.md#one-implementation-across-batches-22-and-34) preserves both test files and the complete freeze-aware implementation.
- **Review order verification.** The historical 260-entry inventory with #933 and twelve local parent previews retained all 34 batch assignments and every graph edge points forward. Live page generation still refuses shared revision `0966a317bc180c9f197e26de82af6bb10bff452a` across #1075 and #1113. The preview with #933 treated as landed still encounters its unsquashed head in ten branches. The historical preview stops at #908’s stale main base during routing. Recompute from actual refreshed parents before landing. No generator check was relaxed.
- **[Stop repair](https://github.com/d4rkpr10r-Labs/krellbot/pull/1107#issuecomment-7775037424) and [editor integrity](https://github.com/d4rkpr10r-Labs/krellbot/pull/1108#issuecomment-7775038992).** The local #1117 and #1148 combination passed 21 Python and 392 UI tests. Both changed-source cases and the malformed-to-corrected review ran. Recheck on the final parent.
- **[Study rehearsal](https://github.com/d4rkpr10r-Labs/krellbot/pull/1156#issuecomment-7775040417).** Both protocols passed eight synthetic Linux pseudo-terminal withdrawal cases, with no echoed grade lines or session files. Zero participants. Joe still checks the actual moderator display and privacy before recruitment.


- [#965](https://github.com/d4rkpr10r-Labs/krellbot/pull/965#issuecomment-7766395302) keeps missing comparison fills unknown when the sparse archive is incomplete. At the 14:23 UTC scan #976, #981 and #1006 included that head in order. Check the original receipt and replay separately from the display.
- [#1162](https://github.com/d4rkpr10r-Labs/krellbot/issues/1162) tracks the conversation read deadline separately from M-04a. [#941](https://github.com/d4rkpr10r-Labs/krellbot/pull/941#issuecomment-7766421413) passed all nine CI jobs and three package jobs on ce0e38b4.

- [#912](https://github.com/d4rkpr10r-Labs/krellbot/pull/912#issuecomment-7765476182) and [#920](https://github.com/d4rkpr10r-Labs/krellbot/pull/920#issuecomment-7765657325) each passed nine CI jobs and three package checks. Recheck after their bases land.
- [#926](https://github.com/d4rkpr10r-Labs/krellbot/pull/926#issuecomment-7765506947) bounded a stalled conversation read after Chromium showed a loading screen on retry. The cause of the hosted stall remains unknown. The eight browser cases passed locally before and after the change. The [hosted frontend job on c54cc9eb](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49762897816/job/153302095049) also passed. [#932](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49763898283) carries the new parent and needs its own hosted results.
- [#1030](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49763797962) kept the P-02 merge parent and the same patch ID across the #941 refresh. The [#941 frontend job on ce0e38b4](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49762083394/job/153299442273) passed. Check the inherited highlight once when integrating.

- [#942 Windows 3.10](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49749428201/job/153256871247) failed creating an event loop before FastAPI ran. The sweep suite closed all 609 loops locally. With the sweep fixture it closed all 58, and all 68 tests still passed. [Windows 3.10 and 3.13 passed on 4de3d7ab](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49759314252). The cause of the first failure remains unproven.
- [#946 Windows 3.10](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49749439374/job/153256908159) exceeded 35 minutes. [Both Windows versions passed on c09c9ef4](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49759542512) with the revised parent. No timeout or check changed. Require new evidence after each parent refresh.
- [#1120](https://github.com/d4rkpr10r-Labs/krellbot/pull/1120#issuecomment-7766232927) remains offline. The refreshed stack uses #1015 at 38e5139f. Check [fresh CI](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49787016917) before requesting head confirmation. The earlier confirmation on 2cf0d908 applies only there. Record Joe’s designated hostname and exact approved revision together before collection. The local checks enforce a match, not authorization.

### Paper evidence refresh · 16 December

The [monthly evidence reader](https://github.com/d4rkpr10r-Labs/krellbot/pull/912#issuecomment-7763508968) now treats an oversized sidecar as unknown. Both boundary regressions failed before the change. With it, the paper receipts and order files stayed intact.

The [stop comparison](https://github.com/d4rkpr10r-Labs/krellbot/pull/920#issuecomment-7763510351) now inherits the original #1005 cleanup in #920. The earlier #926 and #1000 rehearsals exposed a SQLite checkpoint during a read. #955 retains its separate regression. The refreshed #1000 and #1005 trees each carry the cleanup once. See [batch 12](reviews/12.md) and [batch 13](reviews/13.md) for local counts and hosted runs. A link to a running check does not establish clearance.

### Checks on unmerged branches · 16 December

- [#937](https://github.com/d4rkpr10r-Labs/krellbot/pull/937#issuecomment-7767340507) now states that deeper liquidity is unknown when Kraken returns exactly 50 levels. The flag only describes local truncation.
- [#965](https://github.com/d4rkpr10r-Labs/krellbot/pull/965#issuecomment-7767339582) distinguishes unknown fill evidence from an observed empty result. [#972](https://github.com/d4rkpr10r-Labs/krellbot/pull/972#issuecomment-7767478084) passed at 390 × 844 with session bootstrap and operations blocked. These were local checks. Repeat after landing.
- [#1030 and #1043](measurements/review-rehearsal.md#risk-stack-before-landing-on-16-december) passed separate checks for concurrent scoring and a Linux config reader during Stop. Native Windows evidence remains outstanding.
- [#1049](https://github.com/d4rkpr10r-Labs/krellbot/pull/1049) now includes #1048 and carries #1015 at `38e5139f3d5e6bb53257b501f5ee4ac781194477` as its second parent. Use the batch links to verify hosted results before review.

### Review corrections · 16 December

- **#1061** displayed the filled status and explanation together at 390 × 844. An invalid book timestamp kept the filled status, showed the unknown explanation and removed the estimated edge. [Chromium component evidence](https://github.com/d4rkpr10r-Labs/krellbot/pull/1061#issuecomment-7769696793) leaves the installed journey open and contributes no study participants.

- **#1058** keeps the sale code, quantity and pending loss warning when the entry lock is occupied. The next admission denied the buy and recorded the breach without a tick. On [#1058](https://github.com/d4rkpr10r-Labs/krellbot/commit/ac281af2668d18290a509f4d4738fbefcc78834a) the Close receipt follows the numbered paper arm, even after re-arming the same pair and pack. Two unnumbered legacy responses cannot distinguish arms. Local checks passed (348 Python, 375 UI and TypeScript). Synthetic Chromium at 390 and 1440 pixels kept the warning on refresh and cleared it on re-arm, with one fake Close per width. The installed journey remains open.
- **#1056** now rechecks time under the paper entry lock after replay and risk checks. Four new cases failed before the fix. On [#1056](https://github.com/d4rkpr10r-Labs/krellbot/commit/a12b19bbfe44cc72a99e40dddea7a59cd748005b) all 220 selected Python and 121 UI tests passed. Expiry prevents buys while preserving protective sells. The later resumption branch adds stricter clock rejection. Its local rehearsal is separate from the published heads.
- **#1124** rejects a non-private POSIX study root and unexpected empty directories. Both cases failed before the fix. On [#1124](https://github.com/d4rkpr10r-Labs/krellbot/commit/e70cd947b10819ef6a64ad73d276e8478f39f839) all 49 selected tests passed and six synthetic cases passed preparation and verification. Windows ACL inspection is manual. No participant evidence was added.
- **#1010** limits each local proposal store to 256 records and 256 MiB. A forced exit immediately before or after atomic replacement used to block the next save. Both cases now admit a distinct draft and preserve reviewed bytes. Unexpected directories in the store still block new writes. Review the [retention and recovery rules](https://github.com/d4rkpr10r-Labs/krellbot/blob/0527e0e6b2f2c5c22a418aa62b7eb6ce999af1ec/docs/adr/0611-local-workstation-proposals.md).
- **#1042** invalidates a pending watch alert on removal and rechecks the exact marker and saved timestamp before each send. Removing a watch during the first fake send prevented the second. A message already in flight cannot be recalled. [Capture checks](https://github.com/d4rkpr10r-Labs/krellbot/blob/8031543c1630300e027b2b513889aae8f8ab18b2/tests/test_collected_watch_identity.py) verify the scheduler and Operations alert formats. A bare dictionary passed directly or a hand-written null-generation marker without a watchlist remains outside that guarantee.
- **#1005** uses the first non-control frame. A delta or wrong market followed by a valid snapshot triggered one fake REST fallback and left the later frame unread. No provider trial ran.
- **#1084** returned 581,794 bytes for a 25-row detail page with 10,000 synthetic indexed rows. The full index remains a scaling limit. See [the measurements](https://github.com/d4rkpr10r-Labs/krellbot/blob/3b8eaf83278343da1b549b3ac42656e02eda54c7/docs/adr/0821-scheduled-decision-evidence.md#index-cost-on-a-long-arm).
- **#1113 local rehearsal** first failed both new #1084 cases because the later projection requires history and wallet inputs. With empty history, an empty wallet and zero holdings, all 969 Python and 127 UI cases passed on local tree revision `5bb0acf297d9459d005865108d389b343efd3b26`. Both history lengths retain the original assertions. This revision is local only.
- **#1116 and #1146** carry the numbered paper arm through the store and freshness checks. Fewer full opens on Linux came with more total connections including header probes. Compare ordered ledger hashes, outer-writer locks and native Windows wall time against the exact parent before recommending rollout. Invalid latest books must remain unknown. Local fixtures provide no venue rate estimate.
- **Local rehearsals only.** Combining the refreshed #1064 stack with #1091 at `3937b386942a41c2f8ef09c2b5fc090af6200fb7` passed 348 Python and 16 UI cases. Adding #1134 at `0c8ed7c78525379cf671fdd86b0c2174b6a5bab5` passed 362 Python and 16 UI cases. These results cover rollback, reduction on expiry, sale continuity and final serialization refusal.
- **#1073 source workstation.** On `4e32e2867c3db7521cf2323e57eb1990b6c4a479` the first Playwright launch imported a different checkout through its editable install. Both cases failed setup. With the matching lockfile and this revision’s source path, both unchanged [forward-paper journeys](https://github.com/d4rkpr10r-Labs/krellbot/blob/4e32e2867c3db7521cf2323e57eb1990b6c4a479/frontend/e2e/forward-paper.spec.ts) passed in Chromium, including reload and crossing. A separate guarded probe saved and validated the recurring plan without `budget_schedule`. At 390 and 1440 pixels it showed inspection only, disabled Open in Run and offered no forward account or start. The installed picker still needs native verification.
- **#1117** at [`2374ab4b0b`](https://github.com/d4rkpr10r-Labs/krellbot/commit/2374ab4b0bc69cb8561fbaad6a1459fe8d3cb144) retains the replacement and crossing-stop checks. The [previous head](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49815417019) refused the stale close but failed the venue dispatch check. The correction keeps the standard snapshot call, restores the guard after refusal and passed 536 Python and 402 UI checks locally. [Combined evidence](measurements/close-dec16.md) includes the separate conflict with #1151.
- **#1151** at [`5d1ed82f3a`](https://github.com/d4rkpr10r-Labs/krellbot/commit/5d1ed82f3aee58623e8d153b9eca5ba28c502c6f) stages the market clock before retiring a proof. An interrupted fallback initially let a delayed quote revive expired hours. It now retains the later failed clock. 283 Python and 8 UI tests passed locally. If the clock and fallback both cannot be written, storage recovery is required. The previous Windows cancellation remains incomplete. [All current jobs passed](https://github.com/d4rkpr10r-Labs/krellbot/pull/1151#issuecomment-7774292225).
- **#1153** at [`4937307587`](https://github.com/d4rkpr10r-Labs/krellbot/commit/493730758796c2a755d5463e047e3b013482e245) says “No fill recorded for this bar” and explains that incomplete archives can omit fills. All 514 research UI tests and TypeScript passed after the six old wording checks failed. [Current CI passed](https://github.com/d4rkpr10r-Labs/krellbot/pull/1153#issuecomment-7774100087). Wording and upgrade fixture decisions remain open.
- **#1089 and #1114.** [60 ticket and policy checks](https://github.com/d4rkpr10r-Labs/krellbot/pull/1089#issuecomment-7773325812) and [19 carry checks plus keyboard probes](https://github.com/d4rkpr10r-Labs/krellbot/pull/1114#issuecomment-7773326863) passed against their stacked heads. Repeat on the landing bases.
- **#1133 and #1148.** [Export](https://github.com/d4rkpr10r-Labs/krellbot/pull/1133#issuecomment-7774172232) and [editor](https://github.com/d4rkpr10r-Labs/krellbot/pull/1148#issuecomment-7774173811) patches combined unchanged from #1102. Local tree `50ea48648664143975a7f85f9c0686167430b8fa` passed 184 Python and 296 UI checks, including duplicate keys, exact revision bytes and late successful Save after import. Repeat on the landing tree. No timing or free-text privacy guarantee.
- **[#1075 owns the paper Start reset](measurements/setup-tour-dec16.md#one-implementation-across-batches-22-and-34).** Retain the distinct regression tests in #1122 after batch 22. The [hosted tour failure](measurements/setup-tour-dec16.md) remains recorded. The first enabled Start click can be discarded by the form’s own passive reset. A separate commit resets comparison state at commit time. [CI on ebc9b3c8](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49816172550) passed. Require fresh hosted checks on the publication head and review the UI commit independently.
- **Windows CI** has multiple cancellations at the 35-minute limit. [Matched runs and last observed files](measurements/windows-dec16.md) preserve each interrupted head. None counts as a pass. Keep unrelated changes out of the affected PRs.

## Pull requests

261 PRs opened · 1 merged · 259 in review · 1 draft. Includes the C-02a restart supplement. #1160 landed separately as M46.J2.

107 in flight across 107 plan items. Landing alone does not establish acceptance.

[Wave 0](waves/0.md) · [Wave 1](waves/1.md) · [Wave 2](waves/2.md) · [Wave 3](waves/3.md)

| Item | PR | Status |
| --- | --- | --- |
| F-01 | [#896](https://github.com/d4rkpr10r-Labs/krellbot/pull/896) | In review |
| R-01 | [#897](https://github.com/d4rkpr10r-Labs/krellbot/pull/897) | In review |
| C-03 | [#898](https://github.com/d4rkpr10r-Labs/krellbot/pull/898) | In review |
| F-03 | [#899](https://github.com/d4rkpr10r-Labs/krellbot/pull/899) | In review |
| F-02 | [#900](https://github.com/d4rkpr10r-Labs/krellbot/pull/900) | In review |
| E-05 | [#901](https://github.com/d4rkpr10r-Labs/krellbot/pull/901) | In review |
| O-01 | [#902](https://github.com/d4rkpr10r-Labs/krellbot/pull/902) | In review |
| F-04 | [#903](https://github.com/d4rkpr10r-Labs/krellbot/pull/903) | In review |
| C-01 | [#904](https://github.com/d4rkpr10r-Labs/krellbot/pull/904) | In review |
| X-04 | [#905](https://github.com/d4rkpr10r-Labs/krellbot/pull/905) | In review |
| P-01 | [#906](https://github.com/d4rkpr10r-Labs/krellbot/pull/906) | In review |
| R-02 | [#907](https://github.com/d4rkpr10r-Labs/krellbot/pull/907) | In review |
| D-01 | [#908](https://github.com/d4rkpr10r-Labs/krellbot/pull/908) | In review |
| T-01 | [#909](https://github.com/d4rkpr10r-Labs/krellbot/pull/909) | In review |
| R-03 | [#910](https://github.com/d4rkpr10r-Labs/krellbot/pull/910) | In review |
| C-02 | [#911](https://github.com/d4rkpr10r-Labs/krellbot/pull/911) | In review |
| C-02a | [#1163](https://github.com/d4rkpr10r-Labs/krellbot/pull/1163) | Restart recovery supplement |
| M-02 | [#912](https://github.com/d4rkpr10r-Labs/krellbot/pull/912) | In review |
| C-04 | [#913](https://github.com/d4rkpr10r-Labs/krellbot/pull/913) | In review |
| R-04 | [#914](https://github.com/d4rkpr10r-Labs/krellbot/pull/914) | In review |
| R-05 | [#915](https://github.com/d4rkpr10r-Labs/krellbot/pull/915) | In review |
| V-01 | [#916](https://github.com/d4rkpr10r-Labs/krellbot/pull/916) | In review |
| E-01 | [#917](https://github.com/d4rkpr10r-Labs/krellbot/pull/917) | In review |
| V-02 | [#919](https://github.com/d4rkpr10r-Labs/krellbot/pull/919) | In review |
| M-06 | [#920](https://github.com/d4rkpr10r-Labs/krellbot/pull/920) | In review |
| R-06 | [#921](https://github.com/d4rkpr10r-Labs/krellbot/pull/921) | In review |
| E-02 | [#922](https://github.com/d4rkpr10r-Labs/krellbot/pull/922) | In review |
| V-03 | [#923](https://github.com/d4rkpr10r-Labs/krellbot/pull/923) | In review |
| E-03 | [#924](https://github.com/d4rkpr10r-Labs/krellbot/pull/924) | In review |
| T-02 | [#925](https://github.com/d4rkpr10r-Labs/krellbot/pull/925) | In review |
| M-04a | [#926](https://github.com/d4rkpr10r-Labs/krellbot/pull/926) | In review |
| P-02 | [#927](https://github.com/d4rkpr10r-Labs/krellbot/pull/927) | In review |
| P-03 | [#928](https://github.com/d4rkpr10r-Labs/krellbot/pull/928) | In review |
| R-07 | [#929](https://github.com/d4rkpr10r-Labs/krellbot/pull/929) | In review |
| D-02 | [#930](https://github.com/d4rkpr10r-Labs/krellbot/pull/930) | In review |
| V-04 | [#931](https://github.com/d4rkpr10r-Labs/krellbot/pull/931) | In review |
| M-05 | [#932](https://github.com/d4rkpr10r-Labs/krellbot/pull/932) | In review |
| F-02a | [#933](https://github.com/d4rkpr10r-Labs/krellbot/pull/933) | Merged |
| E-04 | [#934](https://github.com/d4rkpr10r-Labs/krellbot/pull/934) | In review |
| T-04 | [#935](https://github.com/d4rkpr10r-Labs/krellbot/pull/935) | In review |
| D-03 | [#936](https://github.com/d4rkpr10r-Labs/krellbot/pull/936) | In review |
| M-01 | [#937](https://github.com/d4rkpr10r-Labs/krellbot/pull/937) | In review |
| V-05 | [#938](https://github.com/d4rkpr10r-Labs/krellbot/pull/938) | In review |
| R-07a | [#939](https://github.com/d4rkpr10r-Labs/krellbot/pull/939) | In review |
| E-04b | [#940](https://github.com/d4rkpr10r-Labs/krellbot/pull/940) | In review |
| R-08 | [#941](https://github.com/d4rkpr10r-Labs/krellbot/pull/941) | In review |
| M-01b | [#942](https://github.com/d4rkpr10r-Labs/krellbot/pull/942) | In review |
| C-05 | [#943](https://github.com/d4rkpr10r-Labs/krellbot/pull/943) | In review |
| D-04 | [#944](https://github.com/d4rkpr10r-Labs/krellbot/pull/944) | In review |
| T-03 | [#945](https://github.com/d4rkpr10r-Labs/krellbot/pull/945) | In review |
| M-01c | [#946](https://github.com/d4rkpr10r-Labs/krellbot/pull/946) | In review |
| E-06 | [#947](https://github.com/d4rkpr10r-Labs/krellbot/pull/947) | In review |
| P-06 | [#948](https://github.com/d4rkpr10r-Labs/krellbot/pull/948) | In review |
| T-03b | [#949](https://github.com/d4rkpr10r-Labs/krellbot/pull/949) | In review |
| R-09 | [#950](https://github.com/d4rkpr10r-Labs/krellbot/pull/950) | In review |
| D-05 | [#951](https://github.com/d4rkpr10r-Labs/krellbot/pull/951) | In review |
| V-05a | [#952](https://github.com/d4rkpr10r-Labs/krellbot/pull/952) | In review |
| M-03 | [#953](https://github.com/d4rkpr10r-Labs/krellbot/pull/953) | In review |
| P-05 | [#954](https://github.com/d4rkpr10r-Labs/krellbot/pull/954) | In review |
| M-07 | [#955](https://github.com/d4rkpr10r-Labs/krellbot/pull/955) | In review |
| S-01 | [#956](https://github.com/d4rkpr10r-Labs/krellbot/pull/956) | In review |
| T-11 | [#957](https://github.com/d4rkpr10r-Labs/krellbot/pull/957) | In review |
| R-11 | [#958](https://github.com/d4rkpr10r-Labs/krellbot/pull/958) | In review |
| V-06 | [#959](https://github.com/d4rkpr10r-Labs/krellbot/pull/959) | In review |
| S-02 | [#960](https://github.com/d4rkpr10r-Labs/krellbot/pull/960) | In review |
| T-05 | [#961](https://github.com/d4rkpr10r-Labs/krellbot/pull/961) | In review |
| P-04 | [#962](https://github.com/d4rkpr10r-Labs/krellbot/pull/962) | In review |
| X-07 | [#963](https://github.com/d4rkpr10r-Labs/krellbot/pull/963) | In review |
| X-01 | [#964](https://github.com/d4rkpr10r-Labs/krellbot/pull/964) | In review |
| V-07 | [#965](https://github.com/d4rkpr10r-Labs/krellbot/pull/965) | In review |
| T-05b | [#966](https://github.com/d4rkpr10r-Labs/krellbot/pull/966) | In review |
| R-12 | [#967](https://github.com/d4rkpr10r-Labs/krellbot/pull/967) | In review |
| E-07 | [#968](https://github.com/d4rkpr10r-Labs/krellbot/pull/968) | In review |
| S-03 | [#969](https://github.com/d4rkpr10r-Labs/krellbot/pull/969) | In review |
| X-06 | [#970](https://github.com/d4rkpr10r-Labs/krellbot/pull/970) | In review |
| X-02 | [#971](https://github.com/d4rkpr10r-Labs/krellbot/pull/971) | In review |
| C-06 | [#972](https://github.com/d4rkpr10r-Labs/krellbot/pull/972) | In review |
| T-06 | [#973](https://github.com/d4rkpr10r-Labs/krellbot/pull/973) | In review |
| V-08a | [#974](https://github.com/d4rkpr10r-Labs/krellbot/pull/974) | In review |
| X-03 | [#975](https://github.com/d4rkpr10r-Labs/krellbot/pull/975) | In review |
| V-07a | [#976](https://github.com/d4rkpr10r-Labs/krellbot/pull/976) | In review |
| T-06b | [#977](https://github.com/d4rkpr10r-Labs/krellbot/pull/977) | In review |
| R-10 | [#978](https://github.com/d4rkpr10r-Labs/krellbot/pull/978) | In review |
| X-07b | [#979](https://github.com/d4rkpr10r-Labs/krellbot/pull/979) | In review |
| X-05 | [#980](https://github.com/d4rkpr10r-Labs/krellbot/pull/980) | In review |
| V-07b | [#981](https://github.com/d4rkpr10r-Labs/krellbot/pull/981) | In review |
| X-07c | [#982](https://github.com/d4rkpr10r-Labs/krellbot/pull/982) | In review |
| S-04 | [#983](https://github.com/d4rkpr10r-Labs/krellbot/pull/983) | In review |
| S-05 | [#984](https://github.com/d4rkpr10r-Labs/krellbot/pull/984) | In review |
| T-07 | [#985](https://github.com/d4rkpr10r-Labs/krellbot/pull/985) | In review |
| C-08 | [#986](https://github.com/d4rkpr10r-Labs/krellbot/pull/986) | In review |
| S-06 | [#987](https://github.com/d4rkpr10r-Labs/krellbot/pull/987) | In review |
| X-10 | [#988](https://github.com/d4rkpr10r-Labs/krellbot/pull/988) | In review |
| T-07b | [#989](https://github.com/d4rkpr10r-Labs/krellbot/pull/989) | In review |
| O-02 | [#990](https://github.com/d4rkpr10r-Labs/krellbot/pull/990) | In review |
| V-08 | [#991](https://github.com/d4rkpr10r-Labs/krellbot/pull/991) | In review |
| C-07 | [#992](https://github.com/d4rkpr10r-Labs/krellbot/pull/992) | In review |
| Q-03 | [#993](https://github.com/d4rkpr10r-Labs/krellbot/pull/993) | In review |
| X-08 | [#994](https://github.com/d4rkpr10r-Labs/krellbot/pull/994) | In review |
| O-03 | [#995](https://github.com/d4rkpr10r-Labs/krellbot/pull/995) | In review |
| T-08 | [#996](https://github.com/d4rkpr10r-Labs/krellbot/pull/996) | In review |
| V-09 | [#997](https://github.com/d4rkpr10r-Labs/krellbot/pull/997) | In review |
| C-10 | [#998](https://github.com/d4rkpr10r-Labs/krellbot/pull/998) | In review |
| Q-01 | [#999](https://github.com/d4rkpr10r-Labs/krellbot/pull/999) | In review |
| D-06 | [#1000](https://github.com/d4rkpr10r-Labs/krellbot/pull/1000) | In review |
| T-08b | [#1001](https://github.com/d4rkpr10r-Labs/krellbot/pull/1001) | In review |
| O-04 | [#1002](https://github.com/d4rkpr10r-Labs/krellbot/pull/1002) | In review |
| C-09 | [#1003](https://github.com/d4rkpr10r-Labs/krellbot/pull/1003) | In review |
| X-09 | [#1004](https://github.com/d4rkpr10r-Labs/krellbot/pull/1004) | In review |
| D-06b | [#1005](https://github.com/d4rkpr10r-Labs/krellbot/pull/1005) | In review |
| V-10 | [#1006](https://github.com/d4rkpr10r-Labs/krellbot/pull/1006) | In review |
| M-04 | [#1007](https://github.com/d4rkpr10r-Labs/krellbot/pull/1007) | In review |
| D-06c | [#1008](https://github.com/d4rkpr10r-Labs/krellbot/pull/1008) | In review |
| T-09 | [#1009](https://github.com/d4rkpr10r-Labs/krellbot/pull/1009) | In review |
| O-04a | [#1010](https://github.com/d4rkpr10r-Labs/krellbot/pull/1010) | In review |
| Q-02 | [#1011](https://github.com/d4rkpr10r-Labs/krellbot/pull/1011) | In review |
| D-09 | [#1012](https://github.com/d4rkpr10r-Labs/krellbot/pull/1012) | In review |
| Q-05 | [#1013](https://github.com/d4rkpr10r-Labs/krellbot/pull/1013) | In review |
| C-11 | [#1014](https://github.com/d4rkpr10r-Labs/krellbot/pull/1014) | In review |
| D-10 | [#1015](https://github.com/d4rkpr10r-Labs/krellbot/pull/1015) | In review |
| Q-04 | [#1016](https://github.com/d4rkpr10r-Labs/krellbot/pull/1016) | In review |
| D-07 | [#1017](https://github.com/d4rkpr10r-Labs/krellbot/pull/1017) | In review |
| S-05a | [#1018](https://github.com/d4rkpr10r-Labs/krellbot/pull/1018) | In review |
| C-12 | [#1019](https://github.com/d4rkpr10r-Labs/krellbot/pull/1019) | In review |
| Q-07 | [#1020](https://github.com/d4rkpr10r-Labs/krellbot/pull/1020) | In review |
| Q-06 | [#1021](https://github.com/d4rkpr10r-Labs/krellbot/pull/1021) | In review |
| D-07a | [#1022](https://github.com/d4rkpr10r-Labs/krellbot/pull/1022) | In review |
| X-07d | [#1023](https://github.com/d4rkpr10r-Labs/krellbot/pull/1023) | In review |
| T-09b | [#1024](https://github.com/d4rkpr10r-Labs/krellbot/pull/1024) | In review |
| E-07b | [#1025](https://github.com/d4rkpr10r-Labs/krellbot/pull/1025) | In review |
| X-09b | [#1026](https://github.com/d4rkpr10r-Labs/krellbot/pull/1026) | In review |
| Q-07a | [#1027](https://github.com/d4rkpr10r-Labs/krellbot/pull/1027) | In review |
| D-08 | [#1028](https://github.com/d4rkpr10r-Labs/krellbot/pull/1028) | In review |
| Q-05b | [#1029](https://github.com/d4rkpr10r-Labs/krellbot/pull/1029) | In review |
| R-08b | [#1030](https://github.com/d4rkpr10r-Labs/krellbot/pull/1030) | In review |
| S-06a | [#1031](https://github.com/d4rkpr10r-Labs/krellbot/pull/1031) | In review |
| Q-06b | [#1032](https://github.com/d4rkpr10r-Labs/krellbot/pull/1032) | In review |
| D-08a | [#1033](https://github.com/d4rkpr10r-Labs/krellbot/pull/1033) | In review |
| T-09c | [#1034](https://github.com/d4rkpr10r-Labs/krellbot/pull/1034) | In review |
| T-09d | [#1035](https://github.com/d4rkpr10r-Labs/krellbot/pull/1035) | In review |
| T-10 | [#1036](https://github.com/d4rkpr10r-Labs/krellbot/pull/1036) | In review |
| T-09e | [#1037](https://github.com/d4rkpr10r-Labs/krellbot/pull/1037) | In review |
| C-09a | [#1038](https://github.com/d4rkpr10r-Labs/krellbot/pull/1038) | In review |
| X-09c | [#1039](https://github.com/d4rkpr10r-Labs/krellbot/pull/1039) | In review |
| F-04a | [#1040](https://github.com/d4rkpr10r-Labs/krellbot/pull/1040) | In review |
| V-10a | [#1041](https://github.com/d4rkpr10r-Labs/krellbot/pull/1041) | In review |
| O-01a | [#1042](https://github.com/d4rkpr10r-Labs/krellbot/pull/1042) | In review |
| R-08c | [#1043](https://github.com/d4rkpr10r-Labs/krellbot/pull/1043) | In review |
| Q-07b | [#1044](https://github.com/d4rkpr10r-Labs/krellbot/pull/1044) | In review |
| D-08b | [#1045](https://github.com/d4rkpr10r-Labs/krellbot/pull/1045) | In review |
| Q-06c | [#1046](https://github.com/d4rkpr10r-Labs/krellbot/pull/1046) | In review |
| T-10b | [#1047](https://github.com/d4rkpr10r-Labs/krellbot/pull/1047) | In review |
| R-10a | [#1048](https://github.com/d4rkpr10r-Labs/krellbot/pull/1048) | In review |
| O-02a | [#1049](https://github.com/d4rkpr10r-Labs/krellbot/pull/1049) | In review |
| E-07c | [#1050](https://github.com/d4rkpr10r-Labs/krellbot/pull/1050) | In review |
| O-04b | [#1051](https://github.com/d4rkpr10r-Labs/krellbot/pull/1051) | In review |
| P-05a | [#1052](https://github.com/d4rkpr10r-Labs/krellbot/pull/1052) | In review |
| Q-06d | [#1053](https://github.com/d4rkpr10r-Labs/krellbot/pull/1053) | In review |
| F-04b | [#1054](https://github.com/d4rkpr10r-Labs/krellbot/pull/1054) | In review |
| M-03b | [#1055](https://github.com/d4rkpr10r-Labs/krellbot/pull/1055) | In review |
| T-03c | [#1056](https://github.com/d4rkpr10r-Labs/krellbot/pull/1056) | In review |
| T-05c | [#1057](https://github.com/d4rkpr10r-Labs/krellbot/pull/1057) | In review |
| R-09a | [#1058](https://github.com/d4rkpr10r-Labs/krellbot/pull/1058) | In review |
| T-06c | [#1059](https://github.com/d4rkpr10r-Labs/krellbot/pull/1059) | In review |
| P-04a | [#1060](https://github.com/d4rkpr10r-Labs/krellbot/pull/1060) | In review |
| C-08a | [#1061](https://github.com/d4rkpr10r-Labs/krellbot/pull/1061) | In review |
| T-03d | [#1062](https://github.com/d4rkpr10r-Labs/krellbot/pull/1062) | In review |
| X-10b | [#1063](https://github.com/d4rkpr10r-Labs/krellbot/pull/1063) | In review |
| T-08c | [#1064](https://github.com/d4rkpr10r-Labs/krellbot/pull/1064) | In review |
| R-12a | [#1065](https://github.com/d4rkpr10r-Labs/krellbot/pull/1065) | In review |
| X-06a | [#1066](https://github.com/d4rkpr10r-Labs/krellbot/pull/1066) | In review |
| X-08a | [#1067](https://github.com/d4rkpr10r-Labs/krellbot/pull/1067) | In review |
| D-07b | [#1068](https://github.com/d4rkpr10r-Labs/krellbot/pull/1068) | In review |
| D-03a | [#1069](https://github.com/d4rkpr10r-Labs/krellbot/pull/1069) | In review |
| T-08d | [#1070](https://github.com/d4rkpr10r-Labs/krellbot/pull/1070) | In review |
| S-06b | [#1071](https://github.com/d4rkpr10r-Labs/krellbot/pull/1071) | In review |
| M-04b | [#1072](https://github.com/d4rkpr10r-Labs/krellbot/pull/1072) | In review |
| T-10c | [#1073](https://github.com/d4rkpr10r-Labs/krellbot/pull/1073) | In review |
| Q-02a | [#1074](https://github.com/d4rkpr10r-Labs/krellbot/pull/1074) | In review |
| R-04a | [#1075](https://github.com/d4rkpr10r-Labs/krellbot/pull/1075) | In review |
| D-03b | [#1076](https://github.com/d4rkpr10r-Labs/krellbot/pull/1076) | In review |
| D-03c | [#1077](https://github.com/d4rkpr10r-Labs/krellbot/pull/1077) | In review |
| T-10d | [#1078](https://github.com/d4rkpr10r-Labs/krellbot/pull/1078) | In review |
| R-10b | [#1079](https://github.com/d4rkpr10r-Labs/krellbot/pull/1079) | In review |
| C-04a | [#1080](https://github.com/d4rkpr10r-Labs/krellbot/pull/1080) | In review |
| T-10e | [#1081](https://github.com/d4rkpr10r-Labs/krellbot/pull/1081) | In review |
| R-10c | [#1082](https://github.com/d4rkpr10r-Labs/krellbot/pull/1082) | In review |
| X-10c | [#1083](https://github.com/d4rkpr10r-Labs/krellbot/pull/1083) | In review |
| V-10b | [#1084](https://github.com/d4rkpr10r-Labs/krellbot/pull/1084) | In review |
| O-02b | [#1085](https://github.com/d4rkpr10r-Labs/krellbot/pull/1085) | In review |
| S-06c | [#1086](https://github.com/d4rkpr10r-Labs/krellbot/pull/1086) | In review |
| F-04c | [#1087](https://github.com/d4rkpr10r-Labs/krellbot/pull/1087) | In review |
| E-03b | [#1088](https://github.com/d4rkpr10r-Labs/krellbot/pull/1088) | In review |
| T-10f | [#1089](https://github.com/d4rkpr10r-Labs/krellbot/pull/1089) | In review |
| Q-06e | [#1090](https://github.com/d4rkpr10r-Labs/krellbot/pull/1090) | In review |
| R-11a | [#1091](https://github.com/d4rkpr10r-Labs/krellbot/pull/1091) | In review |
| Q-06f | [#1092](https://github.com/d4rkpr10r-Labs/krellbot/pull/1092) | In review |
| Q-06g | [#1093](https://github.com/d4rkpr10r-Labs/krellbot/pull/1093) | In review |
| Q-06h | [#1094](https://github.com/d4rkpr10r-Labs/krellbot/pull/1094) | In review |
| T-10g | [#1095](https://github.com/d4rkpr10r-Labs/krellbot/pull/1095) | In review |
| C-08b | [#1096](https://github.com/d4rkpr10r-Labs/krellbot/pull/1096) | In review |
| T-10h | [#1097](https://github.com/d4rkpr10r-Labs/krellbot/pull/1097) | In review |
| C-08d | [#1098](https://github.com/d4rkpr10r-Labs/krellbot/pull/1098) | In review |
| C-08c | [#1099](https://github.com/d4rkpr10r-Labs/krellbot/pull/1099) | In review |
| D-06d | [#1100](https://github.com/d4rkpr10r-Labs/krellbot/pull/1100) | In review |
| P-06a | [#1101](https://github.com/d4rkpr10r-Labs/krellbot/pull/1101) | In review |
| T-10i | [#1102](https://github.com/d4rkpr10r-Labs/krellbot/pull/1102) | In review |
| C-05a | [#1103](https://github.com/d4rkpr10r-Labs/krellbot/pull/1103) | In review |
| E-07d | [#1104](https://github.com/d4rkpr10r-Labs/krellbot/pull/1104) | In review |
| D-06e | [#1105](https://github.com/d4rkpr10r-Labs/krellbot/pull/1105) | In review |
| C-05b | [#1106](https://github.com/d4rkpr10r-Labs/krellbot/pull/1106) | In review |
| R-05a | [#1107](https://github.com/d4rkpr10r-Labs/krellbot/pull/1107) | In review |
| C-05c | [#1108](https://github.com/d4rkpr10r-Labs/krellbot/pull/1108) | In review |
| Q-07c | [#1109](https://github.com/d4rkpr10r-Labs/krellbot/pull/1109) | In review |
| R-05b | [#1110](https://github.com/d4rkpr10r-Labs/krellbot/pull/1110) | In review |
| P-06b | [#1111](https://github.com/d4rkpr10r-Labs/krellbot/pull/1111) | In review |
| P-04b | [#1112](https://github.com/d4rkpr10r-Labs/krellbot/pull/1112) | In review |
| V-10c | [#1113](https://github.com/d4rkpr10r-Labs/krellbot/pull/1113) | In review |
| C-05d | [#1114](https://github.com/d4rkpr10r-Labs/krellbot/pull/1114) | In review |
| Q-07d | [#1115](https://github.com/d4rkpr10r-Labs/krellbot/pull/1115) | In review |
| D-06f | [#1116](https://github.com/d4rkpr10r-Labs/krellbot/pull/1116) | In review |
| R-05c | [#1117](https://github.com/d4rkpr10r-Labs/krellbot/pull/1117) | In review |
| F-01a | [#1118](https://github.com/d4rkpr10r-Labs/krellbot/pull/1118) | In review |
| F-02b | [#1119](https://github.com/d4rkpr10r-Labs/krellbot/pull/1119) | In review |
| D-10a | [#1120](https://github.com/d4rkpr10r-Labs/krellbot/pull/1120) | In review |
| C-11a | [#1121](https://github.com/d4rkpr10r-Labs/krellbot/pull/1121) | In review |
| F-04d | [#1122](https://github.com/d4rkpr10r-Labs/krellbot/pull/1122) | In review |
| X-07e | [#1123](https://github.com/d4rkpr10r-Labs/krellbot/pull/1123) | In review |
| C-11b | [#1124](https://github.com/d4rkpr10r-Labs/krellbot/pull/1124) | In review |
| Q-04e | [#1125](https://github.com/d4rkpr10r-Labs/krellbot/pull/1125) | In review |
| E-02a | [#1126](https://github.com/d4rkpr10r-Labs/krellbot/pull/1126) | In review |
| E-02b | [#1127](https://github.com/d4rkpr10r-Labs/krellbot/pull/1127) | In review |
| V-10d | [#1128](https://github.com/d4rkpr10r-Labs/krellbot/pull/1128) | In review |
| C-11c | [#1129](https://github.com/d4rkpr10r-Labs/krellbot/pull/1129) | In review |
| V-10e | [#1130](https://github.com/d4rkpr10r-Labs/krellbot/pull/1130) | In review |
| C-11d | [#1131](https://github.com/d4rkpr10r-Labs/krellbot/pull/1131) | In review |
| M-01d | [#1132](https://github.com/d4rkpr10r-Labs/krellbot/pull/1132) | In review |
| T-10j | [#1133](https://github.com/d4rkpr10r-Labs/krellbot/pull/1133) | In review |
| R-11b | [#1134](https://github.com/d4rkpr10r-Labs/krellbot/pull/1134) | In review |
| Q-06i | [#1135](https://github.com/d4rkpr10r-Labs/krellbot/pull/1135) | In review |
| X-07f | [#1136](https://github.com/d4rkpr10r-Labs/krellbot/pull/1136) | In review |
| T-06a | [#1137](https://github.com/d4rkpr10r-Labs/krellbot/pull/1137) | In review |
| D-07c | [#1138](https://github.com/d4rkpr10r-Labs/krellbot/pull/1138) | In review |
| V-10f | [#1139](https://github.com/d4rkpr10r-Labs/krellbot/pull/1139) | In review |
| Q-04f | [#1140](https://github.com/d4rkpr10r-Labs/krellbot/pull/1140) | In review |
| E-03c | [#1141](https://github.com/d4rkpr10r-Labs/krellbot/pull/1141) | In review |
| X-02a | [#1142](https://github.com/d4rkpr10r-Labs/krellbot/pull/1142) | In review |
| X-06b | [#1143](https://github.com/d4rkpr10r-Labs/krellbot/pull/1143) | In review |
| D-08c | [#1144](https://github.com/d4rkpr10r-Labs/krellbot/pull/1144) | In review |
| E-03d | [#1145](https://github.com/d4rkpr10r-Labs/krellbot/pull/1145) | In review |
| D-05a | [#1146](https://github.com/d4rkpr10r-Labs/krellbot/pull/1146) | In review |
| E-03e | [#1147](https://github.com/d4rkpr10r-Labs/krellbot/pull/1147) | In review |
| C-05e | [#1148](https://github.com/d4rkpr10r-Labs/krellbot/pull/1148) | In review |
| X-03a | [#1149](https://github.com/d4rkpr10r-Labs/krellbot/pull/1149) | In review |
| M-07a | [#1150](https://github.com/d4rkpr10r-Labs/krellbot/pull/1150) | In review |
| R-12b | [#1151](https://github.com/d4rkpr10r-Labs/krellbot/pull/1151) | In review |
| P-04c | [#1152](https://github.com/d4rkpr10r-Labs/krellbot/pull/1152) | In review |
| V-05b | [#1153](https://github.com/d4rkpr10r-Labs/krellbot/pull/1153) | In review |
| F-01b | [#1154](https://github.com/d4rkpr10r-Labs/krellbot/pull/1154) | Draft; inherited Pause test red |
| C-11e | [#1155](https://github.com/d4rkpr10r-Labs/krellbot/pull/1155) | In review |
| C-11f | [#1156](https://github.com/d4rkpr10r-Labs/krellbot/pull/1156) | In review |

## Appendix A

| Dimension | Status |
| --- | --- |
| Local paper access | in progress |
| Pack distribution | in progress |
| Spot validation | in progress |
| Spot strategy execution | in progress |
| Paper microstructure | in progress |
| Visual diagnosis | in progress |
| Binary execution evidence | in progress |
| PM discovery and cadence | in progress |
| Risk and portfolio | in progress |
| Forecast validity | in progress |
| Access to both markets | in progress |
| Funded operations | met with evidence · [main and 260 open heads](PAPER_BOUNDARY.md) |
| Speed | in progress |

## Decision records

259 n+1 ADRs across the reviewed branches. No new ADR since the previous reporting revision. The five pre-plan records are already on main. See [the latest restart decision](#paper-beta4) and the [decision impact lists](decisions/rebase.md).

- [1312-return-to-paper](https://github.com/d4rkpr10r-Labs/krellbot/blob/9f67872981ca1c5a1c294f53a9275ccf30b481cc/docs/adr/1312-return-to-paper.md) · #1163

- [0006-full-grid-engine](../adr/0006-full-grid-engine.md)
- [0007-automated-copying](../adr/0007-automated-copying.md)
- [0008-low-latency-arbitrage](../adr/0008-low-latency-arbitrage.md)
- [0009-simulation-rewrite](../adr/0009-simulation-rewrite.md)
- [0010-general-python-plugins](../adr/0010-general-python-plugins.md)
- [0011-cloud-custody](../adr/0011-cloud-custody.md)
- [0012-0a-freeze-scope](../adr/0012-0a-freeze-scope.md)
- [0013-0a-race-semantics](../adr/0013-0a-race-semantics.md)
- [0014-operations-label](../adr/0014-operations-label.md)
- [0015-stopping-with-a-position](../adr/0015-stopping-with-a-position.md)
- [0016-1a-milestone-sequencing](../adr/0016-1a-milestone-sequencing.md)
- [0017-1-000-bar-comparison-cap](../adr/0017-1-000-bar-comparison-cap.md)
- [0018-hash-domains](../adr/0018-hash-domains.md)
- [0019-recording-idempotency](../adr/0019-recording-idempotency.md)
- [0020-streaming](../adr/0020-streaming.md)
- [0021-pack-evolution](../adr/0021-pack-evolution.md)
- [0022-spot-fill-models](../adr/0022-spot-fill-models.md)
- [0023-stop-semantics](../adr/0023-stop-semantics.md)
- [0024-forecast-scoring](../adr/0024-forecast-scoring.md)
- [0025-portable-data](../adr/0025-portable-data.md)
- [0026-cross-venue-equivalence](../adr/0026-cross-venue-equivalence.md)
- [0027-tradingview-inbound](../adr/0027-tradingview-inbound.md)
- [0028-notifications](../adr/0028-notifications.md)
- [0029-shorts-and-perps](../adr/0029-shorts-and-perps.md)
- [0030-comprehension-study](../adr/0030-comprehension-study.md)
- [0036-workflow-precedence](../adr/0036-workflow-precedence.md)
- [0037-wave-evidence](../adr/0037-wave-evidence.md)
- [0038-paper-release-evidence](../adr/0038-paper-release-evidence.md)
- [0039-daily-publication](../adr/0039-daily-publication.md)
- [0041-owner-decision-impact](../adr/0041-owner-decision-impact.md)
- [0042-review-order](../adr/0042-review-order.md)
- [0031-entry-freeze-generation](https://github.com/d4rkpr10r-Labs/krellbot/blob/dc605c1c4b68e30333a289ca8406201b657adb65/docs/adr/0031-entry-freeze-generation.md) · #897
- [0032-benchmark-pairs](https://github.com/d4rkpr10r-Labs/krellbot/blob/8811d19d14e6b1ea460128a8a750c4a6674e133f/docs/adr/0032-benchmark-pairs.md) · #900
- [0505-kalshi-waivers](https://github.com/d4rkpr10r-Labs/krellbot/blob/67b3c615b60e7c5fda176fc574af82100caf124b/docs/adr/0505-kalshi-waivers.md) · #901
- [0501-chat-egress](https://github.com/d4rkpr10r-Labs/krellbot/blob/09a1abd4b6b3ff6b030cb70e8773a259603b49fb/docs/adr/0501-chat-egress.md) · #902
- [0104-pack-evidence-projections](https://github.com/d4rkpr10r-Labs/krellbot/blob/d35083ef83e4f9dc4b8e8ab9552b773d81fd7caf/docs/adr/0104-pack-evidence-projections.md) · #905
- [0045-research-stage-clocks](https://github.com/d4rkpr10r-Labs/krellbot/blob/6f1ea89040809b357f932c71a16fa117cca12fdf/docs/adr/0045-research-stage-clocks.md) · #906
- [0401-market-search](https://github.com/d4rkpr10r-Labs/krellbot/blob/68fef01235b8e9d12c58a9468cdf391aa3f02f57/docs/adr/0401-market-search.md) · #908
- [0502-spot-execution-plan](https://github.com/d4rkpr10r-Labs/krellbot/blob/80287e44788749f2567744182a481c0d84619c66/docs/adr/0502-spot-execution-plan.md) · #909
- [0102-spot-model-receipts](https://github.com/d4rkpr10r-Labs/krellbot/blob/0290bb4755ffd3f7da3dd2d6f5ac55edda3dbf58/docs/adr/0102-spot-model-receipts.md) · #912
- [0035-managed-paper-exits](https://github.com/d4rkpr10r-Labs/krellbot/blob/64ac729ee8ea35062d4930fe9a770235b252afb9/docs/adr/0035-managed-paper-exits.md) · #915
- [0801-comparison-windows](https://github.com/d4rkpr10r-Labs/krellbot/blob/facecbbf990eff9a67ba41a1f16f967afffb40e9/docs/adr/0801-comparison-windows.md) · #916
- [0811-tick-store-lifetime](https://github.com/d4rkpr10r-Labs/krellbot/blob/facecbbf990eff9a67ba41a1f16f967afffb40e9/docs/adr/0811-tick-store-lifetime.md) · #916
- [0901-replay-pack-identity](https://github.com/d4rkpr10r-Labs/krellbot/blob/927af773d4ca1a090df6daa5e1b5c89cc2a27290/docs/adr/0901-replay-pack-identity.md) · #917
- [0802-comparison-attribution](https://github.com/d4rkpr10r-Labs/krellbot/blob/1c6059df62ca598e91b087ea86bdf80c9c4ce40a/docs/adr/0802-comparison-attribution.md) · #919
- [0701-isolated-stop-variants](https://github.com/d4rkpr10r-Labs/krellbot/blob/91682b72d1cb41116512f30a37dfe0fc91f92cea/docs/adr/0701-isolated-stop-variants.md) · #920
- [0601-paper-capital-pools](https://github.com/d4rkpr10r-Labs/krellbot/blob/e8dfb55d2e30f6511f0b108e1856b7e5de79c629/docs/adr/0601-paper-capital-pools.md) · #921
- [0902-replay-evidence](https://github.com/d4rkpr10r-Labs/krellbot/blob/2833e8a980250d6c207f693840f20cff848076c2/docs/adr/0902-replay-evidence.md) · #922
- [0803-paper-tick-evidence](https://github.com/d4rkpr10r-Labs/krellbot/blob/c3e17ee0a51a486299d5b55f27dcb0e627a335b0/docs/adr/0803-paper-tick-evidence.md) · #923
- [0903-replay-instrument-checks](https://github.com/d4rkpr10r-Labs/krellbot/blob/41d5104600feefec2322696e308b82a49e381b04/docs/adr/0903-replay-instrument-checks.md) · #924
- [1001-recurring-paper-orders](https://github.com/d4rkpr10r-Labs/krellbot/blob/828984fa5a73a77d31e4d666a1a1b3badcd18233/docs/adr/1001-recurring-paper-orders.md) · #925
- [0702-bar-fill-sensitivity](https://github.com/d4rkpr10r-Labs/krellbot/blob/c54cc9eba1f89198e27e82bbaf304ff6edbafad5/docs/adr/0702-bar-fill-sensitivity.md) · #926
- [1101-research-hot-paths](https://github.com/d4rkpr10r-Labs/krellbot/blob/de8c8a2d1d9bd2dc6fdbef5d11efcc24a332ece8/docs/adr/1101-research-hot-paths.md) · #927
- [1102-public-engine-tape](https://github.com/d4rkpr10r-Labs/krellbot/blob/6f981e52e776c36936df61733afc9b7562adc07f/docs/adr/1102-public-engine-tape.md) · #928
- [0602-event-family-limits](https://github.com/d4rkpr10r-Labs/krellbot/blob/12fbfb24ae2a31a54489458fb42d943e90df3cdf/docs/adr/0602-event-family-limits.md) · #929
- [0402-market-watchlist](https://github.com/d4rkpr10r-Labs/krellbot/blob/79a8e3746507b512768b71e94e8b26b9b18ef88c/docs/adr/0402-market-watchlist.md) · #930
- [0804-inspect-comparison](https://github.com/d4rkpr10r-Labs/krellbot/blob/94dcb4e2ba2c55e9b04d0e67c27110c162411625/docs/adr/0804-inspect-comparison.md) · #931
- [0703-intrabar-order](https://github.com/d4rkpr10r-Labs/krellbot/blob/3d62b171f2a0f6115e2e162c37c9e6c8ef8f4868/docs/adr/0703-intrabar-order.md) · #932
- [0904-prediction-divergence](https://github.com/d4rkpr10r-Labs/krellbot/blob/8f1055b940d79aa68e1ce91320250fd111fe6199/docs/adr/0904-prediction-divergence.md) · #934
- [1002-scaled-paper](https://github.com/d4rkpr10r-Labs/krellbot/blob/06792bdd2dbd0361d563a9cfe90ad4a6cb9fbf1e/docs/adr/1002-scaled-paper.md) · #935
- [0403-observation-archive](https://github.com/d4rkpr10r-Labs/krellbot/blob/0e36fd9c958ce10df4ed710f16103e00efd93ed6/docs/adr/0403-observation-archive.md) · #936
- [0704-public-spot-books](https://github.com/d4rkpr10r-Labs/krellbot/blob/9e860d2517d5c13be82342289a493e9113276eb9/docs/adr/0704-public-spot-books.md) · #937
- [0805-decision-markers](https://github.com/d4rkpr10r-Labs/krellbot/blob/4b5a12b6d3762f444acb52281b330841da9bd443/docs/adr/0805-decision-markers.md) · #938
- [0603-closed-trade-protections](https://github.com/d4rkpr10r-Labs/krellbot/blob/944d7125929a903accecdb469adbe925ed2eb817/docs/adr/0603-closed-trade-protections.md) · #941
- [0705-spot-capture](https://github.com/d4rkpr10r-Labs/krellbot/blob/80ba0fd0531983b4320ca661a77d8ccc41f5060c/docs/adr/0705-spot-capture.md) · #942
- [1103-paper-run-summaries](https://github.com/d4rkpr10r-Labs/krellbot/blob/3d04d30f80dd23a34c16a4850e4e1bdde916d093/docs/adr/1103-paper-run-summaries.md) · #943
- [0404-provider-request-budgets](https://github.com/d4rkpr10r-Labs/krellbot/blob/23768f4572620501265dbb173fe8e2f2f8db66d7/docs/adr/0404-provider-request-budgets.md) · #944
- [1003-grid-replay](https://github.com/d4rkpr10r-Labs/krellbot/blob/08ddfa7331a9a821ed3f4be02fb3f1aea743eeeb/docs/adr/1003-grid-replay.md) · #945
- [0906-event-queue](https://github.com/d4rkpr10r-Labs/krellbot/blob/93f802c1e6788ff34f7e9d7c85ab7ed6986655b0/docs/adr/0906-event-queue.md) · #947
- [1104-public-spot-conformance](https://github.com/d4rkpr10r-Labs/krellbot/blob/f4b76dde5e904bc56df39bfb80bfd68ac22222da/docs/adr/1104-public-spot-conformance.md) · #948
- [0604-global-paper-loss](https://github.com/d4rkpr10r-Labs/krellbot/blob/cf10590a4a3c09e771706a8d4812fa9695cedfeb/docs/adr/0604-global-paper-loss.md) · #950
- [0405-observation-age](https://github.com/d4rkpr10r-Labs/krellbot/blob/514d03c82ee12d85f41a30b90cc70f2f527ca641/docs/adr/0405-observation-age.md) · #951
- [0812-research-chart-window](https://github.com/d4rkpr10r-Labs/krellbot/blob/b528458b376cfd99b0a74deddb2e1c80fa9f280e/docs/adr/0812-research-chart-window.md) · #952
- [0706-depth-constrained-fills](https://github.com/d4rkpr10r-Labs/krellbot/blob/9a2be2ed4297c9519f9161ae38c133e45131293b/docs/adr/0706-depth-constrained-fills.md) · #953
- [1105-prediction-workloads](https://github.com/d4rkpr10r-Labs/krellbot/blob/44711e5d6bcd03c98ee1a887b0d2ea20f98f8b69/docs/adr/1105-prediction-workloads.md) · #954
- [0707-spot-fifo-consumption](https://github.com/d4rkpr10r-Labs/krellbot/blob/88c824243dd15f44ba3df4ba321d9b9e6bfdebbc/docs/adr/0707-spot-fifo-consumption.md) · #955
- [1201-forecast-denominator](https://github.com/d4rkpr10r-Labs/krellbot/blob/be073e9d02317b89264b5d971a5b03a0e9c4fffd/docs/adr/1201-forecast-denominator.md) · #956
- [1004-timed-paper-orders](https://github.com/d4rkpr10r-Labs/krellbot/blob/38f9fb478c3ee77d5d85b5ae5881a7bf8073ad64/docs/adr/1004-timed-paper-orders.md) · #957
- [0605-paper-actions](https://github.com/d4rkpr10r-Labs/krellbot/blob/b693eca87bbcc52f4eedab8f7ab39705cd0dbabf/docs/adr/0605-paper-actions.md) · #958
- [0806-rerun-at-a-decision](https://github.com/d4rkpr10r-Labs/krellbot/blob/3d7812d47bf2ee57824bd8585e14800c177497f8/docs/adr/0806-rerun-at-a-decision.md) · #959
- [1202-forecast-holdout](https://github.com/d4rkpr10r-Labs/krellbot/blob/2f48d64bf421c95f3d4f07abe684c74dc4184334/docs/adr/1202-forecast-holdout.md) · #960
- [1005-basket-allocation](https://github.com/d4rkpr10r-Labs/krellbot/blob/a26ac28318f52cf798c4ba52add513edf20b0565/docs/adr/1005-basket-allocation.md) · #961
- [1106-large-history-lines](https://github.com/d4rkpr10r-Labs/krellbot/blob/581ff6ae39e271a3e0a6266c7f2ac2a3dfe6c71b/docs/adr/1106-large-history-lines.md) · #962
- [0708-research-workers](https://github.com/d4rkpr10r-Labs/krellbot/blob/faaca75a604cda0b676c0f1fc83d6672608f3389/docs/adr/0708-research-workers.md) · #963
- [0951-experiment-manifest](https://github.com/d4rkpr10r-Labs/krellbot/blob/6e3b5c3ce216fa48302bcef42e3c0c798d10c50a/docs/adr/0951-experiment-manifest.md) · #964
- [0807-synchronized-modes](https://github.com/d4rkpr10r-Labs/krellbot/blob/2d335d7a4805dcfb61f4f22f05fc0b100ed81e2c/docs/adr/0807-synchronized-modes.md) · #965
- [0606-observed-prices](https://github.com/d4rkpr10r-Labs/krellbot/blob/b90ea71664f8ef16fb076cc04311cabd04a4dd97/docs/adr/0606-observed-prices.md) · #967
- [0907-streaming-prediction-import](https://github.com/d4rkpr10r-Labs/krellbot/blob/87010dfd7ec835f24537e3d2c520b60cd2f895b7/docs/adr/0907-streaming-prediction-import.md) · #968
- [1203-paired-forecast-scoring](https://github.com/d4rkpr10r-Labs/krellbot/blob/9b5b7d9520036e4b28e6ad6b1967fa48e2fa9402/docs/adr/1203-paired-forecast-scoring.md) · #969
- [0709-seeded-research-study](https://github.com/d4rkpr10r-Labs/krellbot/blob/611db7bab3f7f7b34f4ee1cffe8f023d919739a0/docs/adr/0709-seeded-research-study.md) · #970
- [0952-ordered-experiment-verification](https://github.com/d4rkpr10r-Labs/krellbot/blob/0109197757c58bb528526facb6299e1f8eb7edad/docs/adr/0952-ordered-experiment-verification.md) · #971
- [1107-eth-stop-tutorial](https://github.com/d4rkpr10r-Labs/krellbot/blob/a1685d1f92dafcd09de86af98525e1b7a32bdbe8/docs/adr/1107-eth-stop-tutorial.md) · #972
- [1006-margin-replay](https://github.com/d4rkpr10r-Labs/krellbot/blob/f81ea86ce0ec3f462de0187a5427b8d6848249e9/docs/adr/1006-margin-replay.md) · #973
- [0814-timed-equity](https://github.com/d4rkpr10r-Labs/krellbot/blob/4e69dc75ec1b38aae7c0230c6c779c7341d8392d/docs/adr/0814-timed-equity.md) · #974
- [0953-transfer-privacy](https://github.com/d4rkpr10r-Labs/krellbot/blob/1dc771e546caa5da3129a08e0f2b68465623f1a8/docs/adr/0953-transfer-privacy.md) · #975
- [0813-strategy-review](https://github.com/d4rkpr10r-Labs/krellbot/blob/4bdab69be18d9bd95386faee525773a497a24dd4/docs/adr/0813-strategy-review.md) · #976
- [0607-paper-risk-dashboard](https://github.com/d4rkpr10r-Labs/krellbot/blob/8694dc9d09468f534ea5856f8cca188859a9b9ff/docs/adr/0607-paper-risk-dashboard.md) · #978
- [0710-expanded-walk-forward](https://github.com/d4rkpr10r-Labs/krellbot/blob/842f2246de1a868a152dad09c8126f9ee7859f69/docs/adr/0710-expanded-walk-forward.md) · #979
- [0955-causality](https://github.com/d4rkpr10r-Labs/krellbot/blob/701a17fd9776ee81c49e342cbd2ee0705c7fcf99/docs/adr/0955-causality.md) · #980
- [0711-ordered-trial-workers](https://github.com/d4rkpr10r-Labs/krellbot/blob/ab574167ee0c87bf06b69b2d279cccba6b8f9299/docs/adr/0711-ordered-trial-workers.md) · #982
- [1205-forecast-history](https://github.com/d4rkpr10r-Labs/krellbot/blob/662747537ebaba6d65ea4918cf0ca4799cdf85e4/docs/adr/1205-forecast-history.md) · #984
- [1007-signed-alert-activation](https://github.com/d4rkpr10r-Labs/krellbot/blob/f2b11faa1e0189511bfd6a997733be33e68d9bc5/docs/adr/1007-signed-alert-activation.md) · #985
- [1108-starter-run-examples](https://github.com/d4rkpr10r-Labs/krellbot/blob/de8c82042c282d8b781c264068b16e9a22baba00/docs/adr/1108-starter-run-examples.md) · #986
- [1206-forecast-coverage](https://github.com/d4rkpr10r-Labs/krellbot/blob/a4ebc938942e5d98be67ff471784bd5bd7bd3c36/docs/adr/1206-forecast-coverage.md) · #987
- [0608-operations-stream](https://github.com/d4rkpr10r-Labs/krellbot/blob/12a1e1f7c66f6a274872e0f764ef726d42036950/docs/adr/0608-operations-stream.md) · #990
- [0808-research-visuals](https://github.com/d4rkpr10r-Labs/krellbot/blob/4e9a62063999e95dc698c7a04c235c43160615cb/docs/adr/0808-research-visuals.md) · #991
- [1303-contract-review](https://github.com/d4rkpr10r-Labs/krellbot/blob/e84a0a2efc73bb05b9ac30545b35e2d310f082cd/docs/adr/1303-contract-review.md) · #993
- [0712-bayesian-development-search](https://github.com/d4rkpr10r-Labs/krellbot/blob/8564494f658ddc1ea468cf8db742cece2b078dd9/docs/adr/0712-bayesian-development-search.md) · #994
- [0609-signed-operations-webhook](https://github.com/d4rkpr10r-Labs/krellbot/blob/7b50582cba8d7f0620644fa49a1afb0021a10dad/docs/adr/0609-signed-operations-webhook.md) · #995
- [1008-maker-quotes](https://github.com/d4rkpr10r-Labs/krellbot/blob/b8dd6cd18341e56395121428e80614f72259ec8a/docs/adr/1008-maker-quotes.md) · #996
- [0809-revision-comparison](https://github.com/d4rkpr10r-Labs/krellbot/blob/ff3a2910ed0d1e8b708fed9f949fde8b41736f00/docs/adr/0809-revision-comparison.md) · #997
- [1109-english-to-draft](https://github.com/d4rkpr10r-Labs/krellbot/blob/95e172cccda2e47d8cff7ed960a1b893fd8d5d60/docs/adr/1109-english-to-draft.md) · #998
- [1301-btc-event-time](https://github.com/d4rkpr10r-Labs/krellbot/blob/aa0d8d151575e49f730b98c48fb89f8476e6434d/docs/adr/1301-btc-event-time.md) · #999
- [0406-stream-snapshots](https://github.com/d4rkpr10r-Labs/krellbot/blob/607724836e9837a8106a539ca4f50eab10464181/docs/adr/0406-stream-snapshots.md) · #1000
- [0610-mcp-workstation-evidence](https://github.com/d4rkpr10r-Labs/krellbot/blob/1150163adbdd07e3b24988e9323aaa1872e4f47f/docs/adr/0610-mcp-workstation-evidence.md) · #1002
- [1110-first-decision-study](https://github.com/d4rkpr10r-Labs/krellbot/blob/cedae260ab54e1453aa69c1cde41bec0315de853/docs/adr/1110-first-decision-study.md) · #1003
- [0713-independent-portfolio-ledgers](https://github.com/d4rkpr10r-Labs/krellbot/blob/8ff487cc284dababe81c753cbff6775098a75ea5/docs/adr/0713-independent-portfolio-ledgers.md) · #1004
- [1146-paper-stop-lock-handoff](https://github.com/d4rkpr10r-Labs/krellbot/blob/a528d0006505acbddd494bafd0b53346cf94639f/docs/adr/1146-paper-stop-lock-handoff.md) · #1005
- [0810-refusal-inspector](https://github.com/d4rkpr10r-Labs/krellbot/blob/543bec192b313d6d752c24ee9c73cde3f8758915/docs/adr/0810-refusal-inspector.md) · #1006
- [0714-depth-delay-sensitivity](https://github.com/d4rkpr10r-Labs/krellbot/blob/a6452f032515cfed2cbfc92c9cc575e8e4dd333c/docs/adr/0714-depth-delay-sensitivity.md) · #1007
- [0407-read-only-book-handshake](https://github.com/d4rkpr10r-Labs/krellbot/blob/dd5c0848bd9818f853e939431c79d7679dd68b7a/docs/adr/0407-read-only-book-handshake.md) · #1008
- [1009-expanded-spot](https://github.com/d4rkpr10r-Labs/krellbot/blob/2e2f80613d697c52fa999b4df6be8bd550f4077c/docs/adr/1009-expanded-spot.md) · #1009
- [0611-local-workstation-proposals](https://github.com/d4rkpr10r-Labs/krellbot/blob/0527e0e6b2f2c5c22a418aa62b7eb6ce999af1ec/docs/adr/0611-local-workstation-proposals.md) · #1010
- [1302-three-way-btc-study](https://github.com/d4rkpr10r-Labs/krellbot/blob/ca3c59c3e7743e3ad108102f5056ce5b78443c63/docs/adr/1302-three-way-btc-study.md) · #1011
- [0815-price-window](https://github.com/d4rkpr10r-Labs/krellbot/blob/e9c425dc68dca0b29dcc816ce9b6c5adab9d5918/docs/adr/0815-price-window.md) · #1012
- [1305-joint-paper](https://github.com/d4rkpr10r-Labs/krellbot/blob/5496b8f84a1640d71e4df162ae2a016d54d4d682/docs/adr/1305-joint-paper.md) · #1013
- [1111-matched-explanation-trials](https://github.com/d4rkpr10r-Labs/krellbot/blob/caf4187c70ed07e6fedacb8ce83f8c9b63481725/docs/adr/1111-matched-explanation-trials.md) · #1014
- [1147-bounded-store-headers](https://github.com/d4rkpr10r-Labs/krellbot/blob/caf4187c70ed07e6fedacb8ce83f8c9b63481725/docs/adr/1147-bounded-store-headers.md) · #1014
- [1148-unchanged-paper-config](https://github.com/d4rkpr10r-Labs/krellbot/blob/caf4187c70ed07e6fedacb8ce83f8c9b63481725/docs/adr/1148-unchanged-paper-config.md) · #1014
- [0410-local-observation-age](https://github.com/d4rkpr10r-Labs/krellbot/blob/38e5139f3d5e6bb53257b501f5ee4ac781194477/docs/adr/0410-local-observation-age.md) · #1015
- [1304-paired-depth](https://github.com/d4rkpr10r-Labs/krellbot/blob/ce80ce4f07e41fdb8a9b9321af6cd3be0154f167/docs/adr/1304-paired-depth.md) · #1016
- [0612-discovery-trial](https://github.com/d4rkpr10r-Labs/krellbot/blob/5db1b2d11e307dd0cb992f0cfa0d41e095b24813/docs/adr/0612-discovery-trial.md) · #1017
- [0718-exact-research-window](https://github.com/d4rkpr10r-Labs/krellbot/blob/cce7f4971e372f7a33a4feff4f95a0fdde834f4a/docs/adr/0718-exact-research-window.md) · #1018
- [1207-history-workstation](https://github.com/d4rkpr10r-Labs/krellbot/blob/cce7f4971e372f7a33a4feff4f95a0fdde834f4a/docs/adr/1207-history-workstation.md) · #1018
- [1112-local-frequency-model](https://github.com/d4rkpr10r-Labs/krellbot/blob/6e58c594ee93c1e0f8136cb43bb319ac204c4f9e/docs/adr/1112-local-frequency-model.md) · #1019
- [1307-candidate-shortlist](https://github.com/d4rkpr10r-Labs/krellbot/blob/335079be8730099c6e28276fd58bb9b5f0678f8b/docs/adr/1307-candidate-shortlist.md) · #1020
- [1306-portable-btc-study](https://github.com/d4rkpr10r-Labs/krellbot/blob/d96b382ec62b34ec499449dacbce4128fd8c6876/docs/adr/1306-portable-btc-study.md) · #1021
- [0908-private-replay-checkpoint](https://github.com/d4rkpr10r-Labs/krellbot/blob/da085d42bb513b7656a7a972ab6303d798f5201d/docs/adr/0908-private-replay-checkpoint.md) · #1025
- [0613-public-wallet-reader](https://github.com/d4rkpr10r-Labs/krellbot/blob/32c746efb9d64c8110a6fda3451615534c391266/docs/adr/0613-public-wallet-reader.md) · #1028
- [1208-preview-forecast-coverage](https://github.com/d4rkpr10r-Labs/krellbot/blob/e242df616cb9fc4eb2620a922c9d9c480b3d2690/docs/adr/1208-preview-forecast-coverage.md) · #1031
- [0614-wallet-copy-time](https://github.com/d4rkpr10r-Labs/krellbot/blob/9d4b98dca8bf11efdd7cc8dfb68a29a0287b4757/docs/adr/0614-wallet-copy-time.md) · #1033
- [0816-protection-inspection](https://github.com/d4rkpr10r-Labs/krellbot/blob/1d88f5a65d34cffc3f42f75343e4b956cf75a9de/docs/adr/0816-protection-inspection.md) · #1041
- [0511-watch-capture-bridge](https://github.com/d4rkpr10r-Labs/krellbot/blob/8031543c1630300e027b2b513889aae8f8ab18b2/docs/adr/0511-watch-capture-bridge.md) · #1042
- [0615-combined-order-guards](https://github.com/d4rkpr10r-Labs/krellbot/blob/1c660a2dbb3bb1ea275a92aeb65a6bfe322ffc2f/docs/adr/0615-combined-order-guards.md) · #1043
- [0629-paper-stop-snapshots](https://github.com/d4rkpr10r-Labs/krellbot/blob/1c660a2dbb3bb1ea275a92aeb65a6bfe322ffc2f/docs/adr/0629-paper-stop-snapshots.md) · #1043
- [1308-btc-study-coverage](https://github.com/d4rkpr10r-Labs/krellbot/blob/e6e75d5099d7a3751634b77ff320ead558a469e9/docs/adr/1308-btc-study-coverage.md) · #1046
- [1010-pack-export-and-routing](https://github.com/d4rkpr10r-Labs/krellbot/blob/5d782fed521cecaa731518e5dba4fb58cefb8abb/docs/adr/1010-pack-export-and-routing.md) · #1047
- [0616-public-wallet-risk](https://github.com/d4rkpr10r-Labs/krellbot/blob/06c4dfca15133e9fdc9b1768c194329649d92ba9/docs/adr/0616-public-wallet-risk.md) · #1048
- [0617-foreground-pass-health](https://github.com/d4rkpr10r-Labs/krellbot/blob/324eaf4fca295f0eda861ac741dcf8fa691b8974/docs/adr/0617-foreground-pass-health.md) · #1049
- [0909-recording-preview](https://github.com/d4rkpr10r-Labs/krellbot/blob/9697c69e0a8c1dcc7ca3995b61dfc40909e8bfd8/docs/adr/0909-recording-preview.md) · #1050
- [0817-mcp-inventory-and-draft-budget](https://github.com/d4rkpr10r-Labs/krellbot/blob/2258536b6c0fb69d1a0b615ba1ae0c74400a9793/docs/adr/0817-mcp-inventory-and-draft-budget.md) · #1051
- [1113-prediction-comparison-storage](https://github.com/d4rkpr10r-Labs/krellbot/blob/c8c2101a1162f2137e75c046b34e5e255333b533/docs/adr/1113-prediction-comparison-storage.md) · #1052
- [1309-joint-study](https://github.com/d4rkpr10r-Labs/krellbot/blob/4374bf7caeaa5252d78403d3e36e2aa491a9a0ea/docs/adr/1309-joint-study.md) · #1053
- [0715-recorded-research-depth](https://github.com/d4rkpr10r-Labs/krellbot/blob/87a2668808de4e513e3105721a67ef0ae018d7a0/docs/adr/0715-recorded-research-depth.md) · #1055
- [1011-forward-paper](https://github.com/d4rkpr10r-Labs/krellbot/blob/a12b19bbfe44cc72a99e40dddea7a59cd748005b/docs/adr/1011-forward-paper.md) · #1056
- [0618-manual-close-loss](https://github.com/d4rkpr10r-Labs/krellbot/blob/705d7b9fba536eb338ae93d3afe542523914e2ac/docs/adr/0618-manual-close-loss.md) · #1058
- [0818-first-paper-decision](https://github.com/d4rkpr10r-Labs/krellbot/blob/ff4d9528dc5346019abf220311d1f9ae529e5a60/docs/adr/0818-first-paper-decision.md) · #1061
- [0716-research-csv-experiments](https://github.com/d4rkpr10r-Labs/krellbot/blob/b7381da6b974bca98afe026c10ad4c104c1d55c2/docs/adr/0716-research-csv-experiments.md) · #1063
- [1012-forward-maker](https://github.com/d4rkpr10r-Labs/krellbot/blob/6feea1e360f2ca441b453d1d2ef22d61ce1d94b7/docs/adr/1012-forward-maker.md) · #1064
- [0619-prediction-condition-binding](https://github.com/d4rkpr10r-Labs/krellbot/blob/b76094b0a244531ef13f720618780fe0fc7867d5/docs/adr/0619-prediction-condition-binding.md) · #1065
- [0411-markets-first-viewport](https://github.com/d4rkpr10r-Labs/krellbot/blob/f4d9c03902d4bc0f018f2659ff37478493c76b37/docs/adr/0411-markets-first-viewport.md) · #1068
- [0910-watch-recording](https://github.com/d4rkpr10r-Labs/krellbot/blob/fcadee449d31b50261b63c092ceda51285a939f4/docs/adr/0910-watch-recording.md) · #1069
- [0819-forecast-evidence](https://github.com/d4rkpr10r-Labs/krellbot/blob/4f72249c85f57c5054e32a2d4e5cbc34d966b7e7/docs/adr/0819-forecast-evidence.md) · #1071
- [0717-opening-fill-depth-variants](https://github.com/d4rkpr10r-Labs/krellbot/blob/8eb7e9e355c3834ccbbe031b1fae5edb296717f2/docs/adr/0717-opening-fill-depth-variants.md) · #1072
- [0820-study-eligibility](https://github.com/d4rkpr10r-Labs/krellbot/blob/e044954d6851a18d975f905b205dfae8de7f4ede/docs/adr/0820-study-eligibility.md) · #1074
- [0620-frozen-forward-accounts](https://github.com/d4rkpr10r-Labs/krellbot/blob/bbad62589da6c63bd48d142045ae8157c236e1a2/docs/adr/0620-frozen-forward-accounts.md) · #1075
- [1149-atomic-store-initialization](https://github.com/d4rkpr10r-Labs/krellbot/blob/bbad62589da6c63bd48d142045ae8157c236e1a2/docs/adr/1149-atomic-store-initialization.md) · #1075
- [1156-paper-tick-ledger-reads](https://github.com/d4rkpr10r-Labs/krellbot/blob/bbad62589da6c63bd48d142045ae8157c236e1a2/docs/adr/1156-paper-tick-ledger-reads.md) · #1075
- [1170-windows-layout-checks](https://github.com/d4rkpr10r-Labs/krellbot/blob/bbad62589da6c63bd48d142045ae8157c236e1a2/docs/adr/1170-windows-layout-checks.md) · #1075
- [1171-paper-parent-directories](https://github.com/d4rkpr10r-Labs/krellbot/blob/bbad62589da6c63bd48d142045ae8157c236e1a2/docs/adr/1171-paper-parent-directories.md) · #1075
- [0911-watch-replay-controls](https://github.com/d4rkpr10r-Labs/krellbot/blob/12533ff1cb62a21df699166424efbb3b3fadc94e/docs/adr/0911-watch-replay-controls.md) · #1076
- [0912-watch-forecast-holdout](https://github.com/d4rkpr10r-Labs/krellbot/blob/3b5bec004624a96df08a3bd6f4dceaff5904bcaa/docs/adr/0912-watch-forecast-holdout.md) · #1077
- [0621-observed-loss-expiry](https://github.com/d4rkpr10r-Labs/krellbot/blob/e40ca8b5e00a41fca7e4883967dce0d2476ccad0/docs/adr/0621-observed-loss-expiry.md) · #1079
- [0421-paper-status-read](https://github.com/d4rkpr10r-Labs/krellbot/blob/eff84f8451149b037e39870afd8af4f423448acb/docs/adr/0421-paper-status-read.md) · #1080
- [0622-forward-cash-and-basis](https://github.com/d4rkpr10r-Labs/krellbot/blob/d0de0c087f68153e2c75f60e18c02dc4f964e624/docs/adr/0622-forward-cash-and-basis.md) · #1082
- [0821-scheduled-decision-evidence](https://github.com/d4rkpr10r-Labs/krellbot/blob/3b8eaf83278343da1b549b3ac42656e02eda54c7/docs/adr/0821-scheduled-decision-evidence.md) · #1084
- [0623-manual-health](https://github.com/d4rkpr10r-Labs/krellbot/blob/2b0bf50040093f34c2ace23d8eee82e89cc3aed7/docs/adr/0623-manual-health.md) · #1085
- [0913-forecast-contract-evidence](https://github.com/d4rkpr10r-Labs/krellbot/blob/89a6334f8fca2f99027b1db35d8b00a2be3bb1f6/docs/adr/0913-forecast-contract-evidence.md) · #1086
- [0914-settlement-clock](https://github.com/d4rkpr10r-Labs/krellbot/blob/1f85e2ab63cd5fc239f1e6cf051a85deb447a860/docs/adr/0914-settlement-clock.md) · #1088
- [0719-draft-identity-on-use](https://github.com/d4rkpr10r-Labs/krellbot/blob/868aab58cdba38a62e5fa480d015cb9b71eb374b/docs/adr/0719-draft-identity-on-use.md) · #1089
- [0628-header-font-swap](https://github.com/d4rkpr10r-Labs/krellbot/blob/82661c04c4bcb6db80102ad07cf8055c230d9c41/docs/adr/0628-header-font-swap.md) · #1090
- [0822-event-replay-holdouts](https://github.com/d4rkpr10r-Labs/krellbot/blob/82661c04c4bcb6db80102ad07cf8055c230d9c41/docs/adr/0822-event-replay-holdouts.md) · #1090
- [0624-forward-resumption](https://github.com/d4rkpr10r-Labs/krellbot/blob/b3e9a1930a25105f0f255e3d64cab47c7aee915e/docs/adr/0624-forward-resumption.md) · #1091
- [0823-frozen-study-source](https://github.com/d4rkpr10r-Labs/krellbot/blob/14aa148fd54973c91bc7fd0ae90c68d2ad80e520/docs/adr/0823-frozen-study-source.md) · #1092
- [0824-disputed-study-values](https://github.com/d4rkpr10r-Labs/krellbot/blob/24f5a329f0a8d8086df327a5b893911fc199422d/docs/adr/0824-disputed-study-values.md) · #1093
- [0825-discovery-trial-eligibility](https://github.com/d4rkpr10r-Labs/krellbot/blob/eca79d3005a5ab175bc762744ec661980b1108eb/docs/adr/0825-discovery-trial-eligibility.md) · #1094
- [1013-paper-plan-examples](https://github.com/d4rkpr10r-Labs/krellbot/blob/6182221502a34ebfe500cb32d2ecca69c5766595/docs/adr/1013-paper-plan-examples.md) · #1095
- [0422-welcome-choices](https://github.com/d4rkpr10r-Labs/krellbot/blob/59882d95a2a4efbf5bd2ad0d364ca80839165862/docs/adr/0422-welcome-choices.md) · #1096
- [1014-basket-preflight](https://github.com/d4rkpr10r-Labs/krellbot/blob/fdaf57a287b7f7c5e63ad1155e889b327b4d42fb/docs/adr/1014-basket-preflight.md) · #1097
- [1016-editor-starter-runs](https://github.com/d4rkpr10r-Labs/krellbot/blob/61addf8eb9e4e58f40b2d71a254361879d95fd7f/docs/adr/1016-editor-starter-runs.md) · #1098
- [1017-guided-pause-status](https://github.com/d4rkpr10r-Labs/krellbot/blob/61addf8eb9e4e58f40b2d71a254361879d95fd7f/docs/adr/1017-guided-pause-status.md) · #1098
- [1015-pinned-paper-plans](https://github.com/d4rkpr10r-Labs/krellbot/blob/0a09104b2d30eb90a593a190f2a9b63ad0b6f846/docs/adr/1015-pinned-paper-plans.md) · #1099
- [0915-browser-observation](https://github.com/d4rkpr10r-Labs/krellbot/blob/7a3f9558824cdcfe5a05401b7598cbd3d4ba2105/docs/adr/0915-browser-observation.md) · #1100
- [1114-spot-execution-evidence](https://github.com/d4rkpr10r-Labs/krellbot/blob/6555ba45c4f8b422164910bab52ed5ae833aa6b9/docs/adr/1114-spot-execution-evidence.md) · #1101
- [0720-unambiguous-pack-input](https://github.com/d4rkpr10r-Labs/krellbot/blob/92bda77c24fcccde4c45055c696e810af70b4b2e/docs/adr/0720-unambiguous-pack-input.md) · #1102
- [1114-scheduled-plan-review](https://github.com/d4rkpr10r-Labs/krellbot/blob/b7535394420b64c4d37aea70696a3efd8396da2e/docs/adr/1114-scheduled-plan-review.md) · #1103
- [1115-large-replay-evidence](https://github.com/d4rkpr10r-Labs/krellbot/blob/2eff674a9990df024398bc7d077614e0c64e36d4/docs/adr/1115-large-replay-evidence.md) · #1104
- [0916-watch-controls](https://github.com/d4rkpr10r-Labs/krellbot/blob/ea8904827e2dc59f8a130f4ec75a738efb02395d/docs/adr/0916-watch-controls.md) · #1105
- [1116-forward-plan-review](https://github.com/d4rkpr10r-Labs/krellbot/blob/281761f242c19b434a5ea2de8abec042d1565580/docs/adr/1116-forward-plan-review.md) · #1106
- [0625-active-paper-exits](https://github.com/d4rkpr10r-Labs/krellbot/blob/012248783f3c83a7c1df66553cc8a5d3f6f4a4be/docs/adr/0625-active-paper-exits.md) · #1107
- [1117-ambiguous-review](https://github.com/d4rkpr10r-Labs/krellbot/blob/b21f26c71ca736be37757d509a1535e2608f6b0d/docs/adr/1117-ambiguous-review.md) · #1108
- [1310-pair-coverage](https://github.com/d4rkpr10r-Labs/krellbot/blob/b91ee7c7f12819f410c062c21e1ae6833603fd75/docs/adr/1310-pair-coverage.md) · #1109
- [0626-managed-schedule](https://github.com/d4rkpr10r-Labs/krellbot/blob/5342d09c0c04c3a37f79c5744ca3d57554268b45/docs/adr/0626-managed-schedule.md) · #1110
- [1118-benchmark-output](https://github.com/d4rkpr10r-Labs/krellbot/blob/0e86453cdf2aedec11a628d791b9900088a2784c/docs/adr/1118-benchmark-output.md) · #1111
- [1151-stable-trace-rows](https://github.com/d4rkpr10r-Labs/krellbot/blob/691edafd4d6922e66b16a974955f1ea624fff578/docs/adr/1151-stable-trace-rows.md) · #1112
- [1155-visible-trace-selection](https://github.com/d4rkpr10r-Labs/krellbot/blob/691edafd4d6922e66b16a974955f1ea624fff578/docs/adr/1155-visible-trace-selection.md) · #1112
- [0826-inspecting-carried-refusals](https://github.com/d4rkpr10r-Labs/krellbot/blob/5da770fa48e2f2cf5b27dd78b73b7b7aef68064a/docs/adr/0826-inspecting-carried-refusals.md) · #1113
- [1119-reviewing-an-open-schedule](https://github.com/d4rkpr10r-Labs/krellbot/blob/2d63302de0763aa012fb1a9db3a2beddba786622/docs/adr/1119-reviewing-an-open-schedule.md) · #1114
- [1311-native-pair-review](https://github.com/d4rkpr10r-Labs/krellbot/blob/6ab55085107f2b9d2b4cbc55a90514d76642a869/docs/adr/1311-native-pair-review.md) · #1115
- [0917-paper-command-stores](https://github.com/d4rkpr10r-Labs/krellbot/blob/1d63c2b9fcdb7d97c179b4d7e031e9b42d6414f2/docs/adr/0917-paper-command-stores.md) · #1116
- [0627-paper-close-identity](https://github.com/d4rkpr10r-Labs/krellbot/blob/1a5d1024786f92e836db014b64384fb6b0fa68f3/docs/adr/0627-paper-close-identity.md) · #1117
- [1121-fixed-host-handoff](https://github.com/d4rkpr10r-Labs/krellbot/blob/18eee2e7c4268291c6c8fb5aade34ccec5dee267/docs/adr/1121-fixed-host-handoff.md) · #1119
- [1150-matched-runner-scratch](https://github.com/d4rkpr10r-Labs/krellbot/blob/18eee2e7c4268291c6c8fb5aade34ccec5dee267/docs/adr/1150-matched-runner-scratch.md) · #1119
- [0412-offline-book-age-trial](https://github.com/d4rkpr10r-Labs/krellbot/blob/e757852f8bc1f7c51de332301d2259b1473897c0/docs/adr/0412-offline-book-age-trial.md) · #1120
- [0413-private-book-endpoints](https://github.com/d4rkpr10r-Labs/krellbot/blob/e757852f8bc1f7c51de332301d2259b1473897c0/docs/adr/0413-private-book-endpoints.md) · #1120
- [1120-study-handoff](https://github.com/d4rkpr10r-Labs/krellbot/blob/68a6c6d201e050ec7708a39c6fd82f1c67d11aa9/docs/adr/1120-study-handoff.md) · #1121
- [1122-walk-forward-reference](https://github.com/d4rkpr10r-Labs/krellbot/blob/a5c58d1b1821be1d9ff7425a47848f04c8f82d81/docs/adr/1122-walk-forward-reference.md) · #1123
- [1123-synthetic-comparison-cases](https://github.com/d4rkpr10r-Labs/krellbot/blob/e70cd947b10819ef6a64ad73d276e8478f39f839/docs/adr/1123-synthetic-comparison-cases.md) · #1124
- [1124-paired-order-minimum](https://github.com/d4rkpr10r-Labs/krellbot/blob/82bfaa97c397dc59e44660f00d59697bbec591cf/docs/adr/1124-paired-order-minimum.md) · #1125
- [1125-local-event-replay-history](https://github.com/d4rkpr10r-Labs/krellbot/blob/0667dfbb3b9709183842f3c03e89c579f18dda86/docs/adr/1125-local-event-replay-history.md) · #1126
- [1127-paper-comparison-identity](https://github.com/d4rkpr10r-Labs/krellbot/blob/f3a33ec789da17113e9116006d32fcb50769312f/docs/adr/1127-paper-comparison-identity.md) · #1128
- [1126-private-history-preflight](https://github.com/d4rkpr10r-Labs/krellbot/blob/42c4c48845859f7e7edb0dc6a89bfdf3f94a1759/docs/adr/1126-private-history-preflight.md) · #1129
- [1128-journal-only-refusals](https://github.com/d4rkpr10r-Labs/krellbot/blob/5b6eb586e4b6f63e455033d1e7e8fd0dfa5b80ee/docs/adr/1128-journal-only-refusals.md) · #1130
- [1129-inspect-spot-bars](https://github.com/d4rkpr10r-Labs/krellbot/blob/3908576d4ef503da9c5051b5cd1b744b0ac36ebf/docs/adr/1129-inspect-spot-bars.md) · #1131
- [0721-paper-candle-boundaries](https://github.com/d4rkpr10r-Labs/krellbot/blob/d631cf8deb853e847206e7a6ecd3e9767714279d/docs/adr/0721-paper-candle-boundaries.md) · #1132
- [0827-portable-metadata-boundaries](https://github.com/d4rkpr10r-Labs/krellbot/blob/28b07f0e3edf91f38260135e8df777a02304b681/docs/adr/0827-portable-metadata-boundaries.md) · #1133
- [1157-maker-book-continuity](https://github.com/d4rkpr10r-Labs/krellbot/blob/6e59dbd306ffa7166d23e5083f64f384aec789f6/docs/adr/1157-maker-book-continuity.md) · #1134
- [1158-event-observation-eligibility](https://github.com/d4rkpr10r-Labs/krellbot/blob/43c70a62feec1cb5e65ffb519401c6a53b8aa596/docs/adr/1158-event-observation-eligibility.md) · #1135
- [1159-grid-trial-workers](https://github.com/d4rkpr10r-Labs/krellbot/blob/abda5b8a07f9880241a665776b3cf8cfad0db35f/docs/adr/1159-grid-trial-workers.md) · #1136
- [1160-replay-decimal-context](https://github.com/d4rkpr10r-Labs/krellbot/blob/81032e5cf3ee9be99d34a5550377220747dcf505/docs/adr/1160-replay-decimal-context.md) · #1137
- [1161-discovery-evidence-age](https://github.com/d4rkpr10r-Labs/krellbot/blob/7c8cd3d9a9278384ad3a041d0f58050a168b5093/docs/adr/1161-discovery-evidence-age.md) · #1138
- [1169-discovery-clock](https://github.com/d4rkpr10r-Labs/krellbot/blob/7c8cd3d9a9278384ad3a041d0f58050a168b5093/docs/adr/1169-discovery-clock.md) · #1138
- [1162-unverified-paper-evidence](https://github.com/d4rkpr10r-Labs/krellbot/blob/b251eccf22edb854a3629b1f5465968cf3c8d68c/docs/adr/1162-unverified-paper-evidence.md) · #1139
- [1164-paired-trading-windows](https://github.com/d4rkpr10r-Labs/krellbot/blob/3a7720db0766ab8ba26f3bfc201ba3672759896a/docs/adr/1164-paired-trading-windows.md) · #1140
- [1163-replay-trading-window](https://github.com/d4rkpr10r-Labs/krellbot/blob/2f70035eb555e0a2ef645e1f36d9705116c2e209/docs/adr/1163-replay-trading-window.md) · #1141
- [1165-experiment-decimal-context](https://github.com/d4rkpr10r-Labs/krellbot/blob/9e12df8ff9d584b022004d8f1eb25f5eecbfca8d/docs/adr/1165-experiment-decimal-context.md) · #1142
- [1166-resampling-evidence](https://github.com/d4rkpr10r-Labs/krellbot/blob/abdf24dc5262a2b1312ebb87e19cdfcc19f442cb/docs/adr/1166-resampling-evidence.md) · #1143
- [1167-discovery-trading-hours](https://github.com/d4rkpr10r-Labs/krellbot/blob/d9c73f7a5c210722b1d181c8513384ef67e478e6/docs/adr/1167-discovery-trading-hours.md) · #1144
- [1168-paper-execution-window](https://github.com/d4rkpr10r-Labs/krellbot/blob/0016a9fcd3548cd8fba28b35e0a4b776d4a98be6/docs/adr/1168-paper-execution-window.md) · #1145
- [1172-observation-identity](https://github.com/d4rkpr10r-Labs/krellbot/blob/0d6d939d4c32c29d9240bbe1203f5e52433dcafb/docs/adr/1172-observation-identity.md) · #1146
- [1174-paper-settlement-unit](https://github.com/d4rkpr10r-Labs/krellbot/blob/20ebc593617136fb37ebfae1a823e72c0fe75dcf/docs/adr/1174-paper-settlement-unit.md) · #1147
- [1176-show-declared-entry-protections](https://github.com/d4rkpr10r-Labs/krellbot/blob/4a29408c60c4a83c54ecd8cc755524618e40abda/docs/adr/1176-show-declared-entry-protections.md) · #1148
- [1187-editor-draft-bytes](https://github.com/d4rkpr10r-Labs/krellbot/blob/4a29408c60c4a83c54ecd8cc755524618e40abda/docs/adr/1187-editor-draft-bytes.md) · #1148
- [1179-portable-replay-refusals](https://github.com/d4rkpr10r-Labs/krellbot/blob/2cb946be1415fe3ded1520c896a89ff86e9b7570/docs/adr/1179-portable-replay-refusals.md) · #1149
- [1177-spot-depth-decimals](https://github.com/d4rkpr10r-Labs/krellbot/blob/e6f49800a42a51ab276a0f544decd7a761ead2e0/docs/adr/1177-spot-depth-decimals.md) · #1150
- [1185-depth-fill-book-labels](https://github.com/d4rkpr10r-Labs/krellbot/blob/e6f49800a42a51ab276a0f544decd7a761ead2e0/docs/adr/1185-depth-fill-book-labels.md) · #1150
- [1173-held-bid-clock](https://github.com/d4rkpr10r-Labs/krellbot/blob/3c5514f6201c2d3b3bc568a126c48f9c6aee5561/docs/adr/1173-held-bid-clock.md) · #1151
- [1182-observed-mark-window-binding](https://github.com/d4rkpr10r-Labs/krellbot/blob/3c5514f6201c2d3b3bc568a126c48f9c6aee5561/docs/adr/1182-observed-mark-window-binding.md) · #1151
- [1178-trace-selection-work](https://github.com/d4rkpr10r-Labs/krellbot/blob/01b87f02110c36da9c4cf09732ef4e1695bfce7d/docs/adr/1178-trace-selection-work.md) · #1152
- [1180-single-trace-decision](https://github.com/d4rkpr10r-Labs/krellbot/blob/01b87f02110c36da9c4cf09732ef4e1695bfce7d/docs/adr/1180-single-trace-decision.md) · #1152
- [1181-trace-row-transitions](https://github.com/d4rkpr10r-Labs/krellbot/blob/01b87f02110c36da9c4cf09732ef4e1695bfce7d/docs/adr/1181-trace-row-transitions.md) · #1152
- [1183-trace-keyboard-offset](https://github.com/d4rkpr10r-Labs/krellbot/blob/01b87f02110c36da9c4cf09732ef4e1695bfce7d/docs/adr/1183-trace-keyboard-offset.md) · #1152
- [1184-research-setup-renders](https://github.com/d4rkpr10r-Labs/krellbot/blob/01b87f02110c36da9c4cf09732ef4e1695bfce7d/docs/adr/1184-research-setup-renders.md) · #1152
- [1186-fixed-window-rendering](https://github.com/d4rkpr10r-Labs/krellbot/blob/01b87f02110c36da9c4cf09732ef4e1695bfce7d/docs/adr/1186-fixed-window-rendering.md) · #1152
- [1188-batch-market-defaults](https://github.com/d4rkpr10r-Labs/krellbot/blob/01b87f02110c36da9c4cf09732ef4e1695bfce7d/docs/adr/1188-batch-market-defaults.md) · #1152
- [1175-signal-fill-evidence](https://github.com/d4rkpr10r-Labs/krellbot/blob/93f43a520aebfc979bb91d229fa7258c6bb419cc/docs/adr/1175-signal-fill-evidence.md) · #1153
- [1189-frozen-study-protocol](https://github.com/d4rkpr10r-Labs/krellbot/blob/946173b420ca0732b90874e8a0f9167f65d14214/docs/adr/1189-frozen-study-protocol.md) · #1155
- [1190-private-study-prompts](https://github.com/d4rkpr10r-Labs/krellbot/blob/d878d302f3313ed3e5917993284e8cefe130419d/docs/adr/1190-private-study-prompts.md) · #1156

## Deferred ledger

No entries awaiting Joe.

## Appendix E

Recomputed 18 December from [the paired v2 receipt](measurements/local-49225970.json). Each state has 30 observations per revision on the shared host. The original Runs sheet below used a different protocol. No new fixed-machine delta or qualification is available.

| State | Control median | Candidate median | Reduction | Detail p95, control → candidate | Bottom / middle median, control → candidate |
| --- | ---: | ---: | ---: | --- | --- |
| Cold | 32.3005 s | 15.2385 s | 52.82% | 3,507 → 175 ms | 617.5 / 325 → 68 / 29 ms |
| Warm | 35.497 s | 18.439 s | 48.05% | 3,895 → 196 ms | 391 / 335.5 → 44.5 / 27.5 ms |

19cf7ca · 29.428 s visible result, 591/313 ms bottom/middle. ETH index 10, two erroneous frozen fills. 335 Python and seven browser checks passed.

- The [repo runner package](https://github.com/d4rkpr10r-Labs/krellbot/blob/n1/F-04d-review-batches/docs/n1/fixed-runner/README.md) restores the archived dry-run and combined application trees. The published shared-host samples retain every recorded control and candidate comparison.
- #1119 reproduced the archived 120-observation comparison twice. It rejected the older slow cold result. #1123 separately checked 4,096 walk-forward trials in each worker mode against the original reference. Both reproduced 16 scores, 41,024 fills and all expected digests. Times on the busy shared host were 48.578 and 47.466 s. This pair supports no speed ratio.
- [The current runner archive](https://github.com/d4rkpr10r-Labs/krellbot/blob/n1/F-04d-review-batches/docs/n1/measurements/review-rehearsal.md#current-workstation-handoff) restores 45e0c930. Seventeen bundles verified. The [unchanged navigation test](https://github.com/d4rkpr10r-Labs/krellbot/blob/n1/F-04d-review-batches/docs/n1/measurements/navigation-ab2b099e.json) on ab2b099e failed at 741 ms p95 on shared Linux against a limit below 250 ms. All 30 times and closes matched, with 37 bars mounted and four hashes unchanged. The [earlier failures](https://github.com/d4rkpr10r-Labs/krellbot/blob/n1/F-04d-review-batches/docs/n1/measurements/review-rehearsal.md#navigation-on-e8dd7090) remain recorded. A fixed-host trial is still required.
- [The fixed-host handoff](https://github.com/d4rkpr10r-Labs/krellbot/blob/n1/F-04d-review-batches/docs/n1/measurements/review-rehearsal.md#clean-handoff) restored both application trees and all pinned observers. A Git repack race during cleanup was fixed in #1119. All 83 checks and the isolated rebuild passed. The new 9193cbd4 integration is unmeasured.
- #1120 reproduced four synthetic 30-pair comparisons and four REST fallbacks. The unchanged local recording had two gaps and zero qualifying pairs. Neither experiment measures public provider freshness.
- [The later control](https://github.com/d4rkpr10r-Labs/krellbot/blob/n1/F-04d-review-batches/docs/n1/measurements/isolated-control-failure.json) stopped at pair 2 with isolated scratch. Both failed controls are separate from the earlier matched run. On 6c62f409 all 30 [warm selections](https://github.com/d4rkpr10r-Labs/krellbot/blob/n1/F-04d-review-batches/docs/n1/measurements/local-comparisons.md#separate-warm-history-diagnostic) matched expected values and simulation digests. Detail p95 was 1,011 ms, above the 250 ms limit. The speed row is open.
- An [incomplete collection](https://github.com/d4rkpr10r-Labs/krellbot/blob/n1/F-04d-review-batches/docs/n1/measurements/incomplete-control.json) on the original control stopped at pair 25. It produced no candidate result. #1119 now gives each role its own temporary volume directory and preserves a failure record. Two new probes failed first. All 79 tests passed after the correction, and the archived comparison reproduced byte for byte.
- [A new matched rehearsal](https://github.com/d4rkpr10r-Labs/krellbot/blob/n1/F-04d-review-batches/docs/n1/measurements/local-comparisons.md) on shared Linux measured 30 cold and 30 warm observations on each build. Candidate 49225970 medians were 15.2385 and 18.439 s, reductions of 52.82% and 48.05% against the control collected with it. Detail p95 was 175 and 196 ms. Four simulation hashes matched in all 120 observations. The shared host and earlier candidate cannot qualify the final application.
- [All 60 trials on 10f154fd](https://github.com/d4rkpr10r-Labs/krellbot/blob/n1/F-04c-snapshot/docs/n1/measurements/regression-10f154fd.md) used the unchanged 19cf7cae v2 control and the same shared host. Cold median 15.7215 s, down 62.04%. Warm median 18.506 s, down 54.54%. Detail p95 was 123 and 223 ms. No scroll regression. All four hashes matched. The fixed runner remains unverified.
- The #900 v2 control has 30 cold and 30 warm trials. Medians are 41.418 s cold and 40.706 s warm. Detail p95 is 4.368 s and 4.568 s on this shared Cloud machine. The designated fixed-runner check remains open.
- The ETH check retains one difference at index 10. The new V-01 test finds it beyond the most recent 1,000 bars. Both R-02 prediction probes refuse the arm and create no fills.
- D-05 recorded 14.250 s p95 age over 810 measurements across 10 mocked contracts, and 37.250 s at 40 with explicit shortfalls. P-05 with simulated entries measured 15.249 s. Live provider observations remain separate.
- The V-08a 100k-bar smoke pair matched the four expected hashes and selected bar. Its detail times of 695 and 1,102 ms exceed the 250 ms gate. A single pair cannot establish p95 or a median improvement.
- #968 replayed 10,000 frames at 50 levels on all four sides, 86,870,762 input bytes in 1,583.463 s with 136,924 KiB peak RSS. See the PR for exact digests.
- D-10 #1015 observed two gaps, one each on Coinbase and Kraken, with zero qualifying REST and streaming comparisons. The network returned HTTP 403 on public Coinbase, Kraken, Kalshi and Polymarket data requests. Provider p95 is unknown.
- P-02 trial cad0f36 finished all 60 checks with matching hashes. Cold/warm medians 17.3825/20.653 s versus control 41.418/40.706 s on the shared host. Detail p95 316/231 ms. Cold missed 250 ms. All samples retained. New candidate testing follows the independent navigation and replay checks. Fixed self-hosted gates still open.
- P-04 #962 measured 30 selections at 100k bars. Range 50–185 ms, p95 95 ms on c7f1159e with all four hashes identical. This warm navigation probe is separate from cold-start detail p95 in #927.
- X-07d #1023 finished 16 folds × 256 trials, 16 selections and 41,024 fills in each run. All seven digests matched, serial 36.559746 s and parallel 22.758603 s on the shared host. One pair does not establish a speed ratio.
- E-07b #1025 replayed the same 86,870,762 bytes in 49.207 s with 101,284 KiB peak RSS. All seven hashes matched #968. One paired observation, no median or percentile claim.
- P-02 #927 second candidate finished 30 cold and 30 warm runs. On the shared host, median result times were 14.988 s cold and 18.269 s warm. Detail p95 was 232 ms cold and 143 ms warm. Bottom medians were 64 and 34.5 ms, middle 31 and 23 ms. The four hashes were unchanged. Both shared-host populations passed. Fixed self-hosted verification remains open.
- #1052 verified both 110 and 120 dispatches at 15,249 ms p95 over 810 synthetic ages. Both preserved all 20 comparisons, ten holding marks and ten paper orders with no gaps. Each workload has its own expected hashes. Timings across workloads are incomparable.
- P-04a #1060 at 1dde3cbe measured 30 warm selections across a 100,000-bar history. Median was 66.5 ms, p95 was 98 ms and maximum was 281 ms. All four hashes matched.
- The [187-head rehearsal](https://github.com/d4rkpr10r-Labs/krellbot/blob/n1/F-04c-snapshot/docs/n1/measurements/README.md) passed the original v2 checks against 30 cold and 30 warm controls on this shared machine. Cold median fell 61.4% to 15.974 s and warm median fell 50.7% to 20.069 s. Detail p95 was 195/235 ms. The 495 ms warm outlier remains in the data. All 60 submissions preserved the four hashes and navigation identity. The designated host still needs its own matched control and candidate.
- #1111 recovered all 2,858 bytes of the smoke evidence. #1112 linked its navigation output to the exact 30-click evidence file. The CLI tests used synthetic latencies. Both use the existing thresholds. The integrated report tests passed 54 cases.

## Blockers and parallel work

- 17 December · [#908 and #893 integration rehearsal](https://github.com/d4rkpr10r-Labs/krellbot/pull/893#issuecomment-7817185266) on local tree `6083c5bc9f08830337d39d90066c537bb4e5f8f8` passed 25 Python cases, 48 Markets UI cases, TypeScript and a separate offline Chromium search and comparison journey. Repeat on the actual landing tree. The existing #895 phone test remains blocked.

- 17 December · The three prediction drafts now inherit the landed #933 correction through main. [#893](https://github.com/d4rkpr10r-Labs/krellbot/pull/893) checks book identity and compares independent quotes. [#894](https://github.com/d4rkpr10r-Labs/krellbot/pull/894#issuecomment-7815523420) passed 156 Python cases including same-day admission at both transactions. #895 keys notifications by receipt and documents single-tab use. Six portfolio tests, the combined Chromium journey and 76 markets and Guided Run tests passed locally. No draft changes the paper beta candidate.

- 17 December · The review index covers every open n+1 PR plus the #933 squash. No wave closed. The Git ancestry check still finds four stacks without their current direct parent (#1075, #1081, #1113 and #1132). Preserve the reviewed freeze generation and the test scope holds while reconciling those parents. [Impact lists](decisions/rebase.md) separate prior references from current ancestry.
- Joe authorized the [Kraken resend guard](https://github.com/d4rkpr10r-Labs/krellbot/pull/884#issuecomment-7825481757) and [Coinbase status and sizing fixes](https://github.com/d4rkpr10r-Labs/krellbot/pull/884#issuecomment-7826143491). Both #884 heads passed nine checks. Keep that draft separate from the beta. #1086 cleared the Windows timeout on its revised head. #1108 and #1148 still need their own Windows results. Local evidence for #1130 and #1137 does not clear their hosted failures.

- #1032 exceeded the [35-minute Windows limit](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/50027074121/job/154214960682). The #1086 layout change eliminated 1,981 redundant directory creation attempts across 66 journal and tick tests and retained all 240 missing-directory creations. Both workstation tests issued zero such calls before and after. These counts do not establish the cause of the timeout. Check the full Windows run on each new head.

- 17 December · #1047, #1056, #1057, #1059 and #1062 carry the study and expanded venue corrections into forward paper runs. #1144 passed both CI lint commands locally after correcting the import order and passed the 312 offline checks. Review hosted checks on the new revisions before clearance.

- 17 December · The basket preflight test on #1137 reproduces overflow before the arithmetic correction. It checks admission, cap refusal and incorrect weights under the same hostile Decimal settings as replay. The #1139 comparison patch is byte-identical. The previous [Windows 3.10 timeout](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49899352719/job/153781617261) remains incomplete.
- 17 December · The study guard now reaches the execution-window and paper settlement branches through #1147. The discovery and study histories join on #1094. #1144 also carries the #1033 wallet parent. These results cover local fixtures only.
- 17 December · #1049 and five descendants carry both corrected parents. A stale foreground receipt cannot turn a disabled or unknown schedule on or provide a next tick. #1074, #1077, #1090, #1092 and #1093 preserve the family holdouts and disputed-clock checks together. Retain [the earlier Windows timeout on #1080](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49954809768/job/153975257344) separately from [the refreshed CI run](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/50030997502).
- On main `b43be3cd02d609eed26d6b73939f49c2f1c55b8f`, 286 local status and chart tests passed across 49 files. The [hosted SOL chart failure](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/50013160751/job/154167597199) has a possible cause. Adding only [the #939 probes](https://github.com/d4rkpr10r-Labs/krellbot/pull/939#issuecomment-7804449921) exposed late chart read registration in two of three cases. Applying only the inherited #897 chart change locally passed 289 tests in 51 files and TypeScript. Hosted event order remains unverified. No timeout or assertion changed.

- 17 December · #1017 and six descendants preserve discovery trials across Decimal defaults. #1009 and six descendants bound spot terms reads and pin venue arithmetic. #1001 verifies event, fill, ledger and envelope hashes before download. Its checks cover receipt consistency only. #1011 and six descendants check contradictory finals after invalid timestamps and pin study calculations. #994 reproduces ordered development proposals and trial receipts without a holdout reveal. #996 preserves maker partial fills and reservations under altered caller settings. Local regressions passed. Each changed head requires fresh hosted checks and review.

- 17 December · #1019 reproduced a changed review digest for two thirds under ROUND_DOWN. The shared context now preserves the 40-digit calculation and 12-place output even with the Inexact trap enabled. All 23 affected heads passed local forecast checks, including locked-sample refusal. Keep [#1092’s prior Windows 3.10 timeout](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49906569762/job/153807885703) as incomplete evidence. Each new head requires fresh CI and review.

- 17 December · [#1027 frontend failure](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49987678982/job/154083531845) left focus on the body as the comparison opened. The isolated first-paint test reproduced it. The same layout effect and regression now travel with all six pair heads. The original focus assertion remains unchanged.

- 17 December · [#1028](https://github.com/d4rkpr10r-Labs/krellbot/pull/1028) now owns wallet history normalization before replay. [#1027](https://github.com/d4rkpr10r-Labs/krellbot/pull/1027) rejects same-side pair responses. #1109 retains its stronger validator. The pair heads changed again after the focus correction. Check the current linked CI before clearance. The local results in the batch pages use synthetic inputs.

- 17 December · [Wallet copy](https://github.com/d4rkpr10r-Labs/krellbot/pull/1033) returned HTTP 503 on a frozen partial fill after a change to Python Decimal defaults. The local regression now reproduces the full receipt and digest. Batches 24, 25, 29 and 30 list the refreshed heads. Each requires fresh hosted checks and review. Historical end-of-second timing is a simulation assumption.

- [Delegated checks](https://github.com/d4rkpr10r-Labs/krellbot/blob/n1/F-04d-review-batches/docs/n1/measurements/delegated-checks.md) cover the shared writer, both browser widths, the corrected instruction base and the eleven individual job reruns. All 107 plan items remain in the 34 review batches. The bounded trial stays offline until host designation.
- The requested rerun on #1113 timed out again at 95%. Four paper storage and directory corrections passed 281 local checks. All five downstream trees reproduce the change exactly. See the [two stack receipts](https://github.com/d4rkpr10r-Labs/krellbot/blob/n1/F-04d-review-batches/docs/n1/measurements/delegated-checks.md).
- #931 carries the first-frame highlight fix. The original failing scenario and related tests passed 66 checks. Forty descendants were rebased. The same repair passed 66 focused tests on #928 and reached its four dependent PRs. On #957 the same correction passed 66 tests and reached 58 dependent PRs. The original combined Appendix E selection passed 335 Python and seven Chromium cases. [Receipts](https://github.com/d4rkpr10r-Labs/krellbot/blob/n1/F-04d-review-batches/docs/n1/measurements/owner-choice-round.md#first-frame-highlight-correction).
- On #1018 both repaired browser journeys passed together. The export now records exact intraday bounds, and the test browser profile stays outside workstation backups. All 22 descendants were rebased. [Journey evidence](https://github.com/d4rkpr10r-Labs/krellbot/blob/n1/F-04d-review-batches/docs/n1/measurements/owner-choice-round.md#forecast-history-journey-repairs).
- The [shared benchmark results](https://github.com/d4rkpr10r-Labs/krellbot/blob/n1/F-04d-review-batches/docs/n1/measurements/owner-choice-workstation-bench.md) preserve the 1,336 ms p95 navigation miss. Both X-07 modes matched reference digests for 4,096 trials. The [package](https://github.com/d4rkpr10r-Labs/krellbot/blob/n1/F-04d-review-batches/docs/n1/fixed-runner/README.md) rebuilds from Git.
- The [study preflight](https://github.com/d4rkpr10r-Labs/krellbot/pull/1155) passed 107 guarded tests on its rebased parent. Both study PRs passed hosted CI. The [synthetic counterpart input preflight](https://github.com/d4rkpr10r-Labs/krellbot/blob/n1/F-04d-review-batches/docs/n1/measurements/homerun-input.md) records the native history and fee checks still needed before collecting participant results.
- The [study preflight](https://github.com/d4rkpr10r-Labs/krellbot/pull/1155) passed 107 guarded tests on its rebased parent. Study timing and grading still require the two human cohorts.
- #931 carries the first-frame highlight fix. The original failing scenario and related tests passed 66 checks. Forty descendants were rebased. The same repair passed 66 focused tests on #928 and reached its four dependent PRs. The original combined Appendix E selection passed 335 Python and seven Chromium cases. [Receipts](https://github.com/d4rkpr10r-Labs/krellbot/blob/n1/F-04d-review-batches/docs/n1/measurements/owner-choice-round.md#first-frame-highlight-correction).
- #931 carries the first-frame highlight fix. The original failing scenario and related tests passed 66 checks. Forty descendants were rebased. The original combined Appendix E selection passed 335 Python and seven Chromium cases. [Receipts](https://github.com/d4rkpr10r-Labs/krellbot/blob/n1/F-04d-review-batches/docs/n1/measurements/owner-choice-round.md#first-frame-highlight-correction).
- The [36 PRs opened this round](https://github.com/d4rkpr10r-Labs/krellbot/blob/n1/F-04d-review-batches/docs/n1/measurements/review-round.md) include decisions, trial kits, integrated verification and [further corrections](https://github.com/d4rkpr10r-Labs/krellbot/blob/n1/F-04d-review-batches/docs/n1/measurements/review-rehearsal.md#recording-account-and-inspection-corrections) to recording identity, settlement, portfolio marks, protection summaries, reproducible depth, drafts and inspection.
- The [combined verification](https://github.com/d4rkpr10r-Labs/krellbot/blob/n1/F-04d-review-batches/docs/n1/measurements/acceptance-a58cb493.md#combined-verification-through-1153) on f3ad0bdc passed the original 335 Python and seven Chromium checks. The wider selection passed 2,925 Python on the identical Python trees of ab2b099e and 832 UI and 78 Chromium cases on f3ad0bdc. No participants counted. The suites overlap.
- The [latest corrections](https://github.com/d4rkpr10r-Labs/krellbot/blob/n1/F-04d-review-batches/docs/n1/measurements/review-rehearsal.md#discovery-timing-and-windows-file-checks) retain the original Discovery failure and both Windows timeouts. Nine updated PRs passed the dependency audit. No change to timeouts, baselines or sensitive paths.
- The [additional checks](https://github.com/d4rkpr10r-Labs/krellbot/blob/n1/F-04d-review-batches/docs/n1/measurements/review-rehearsal.md#additional-workstation-checks) on f3ad0bdc had 5,138 UI passes and three failures. Chromium passed 149 cases plus two separate opt-in captures. The retired demo stays inactive. After the editor and market corrections, 76 focused checks passed on 45e0c930. Earlier failures remain recorded.
- The [editor and batch changes](https://github.com/d4rkpr10r-Labs/krellbot/blob/n1/F-04d-review-batches/docs/n1/measurements/review-rehearsal.md#editor-and-batch-setup) on #1148 and #1152 preserve draft bytes and select new market defaults before display. The local proxy blocked two additional installer checks with HTTP 403. Both passed on hosted Ubuntu. Two Windows-only cases passed on Windows.
- The [depth form correction](https://github.com/d4rkpr10r-Labs/krellbot/blob/n1/F-04d-review-batches/docs/n1/measurements/review-rehearsal.md#recorded-book-choices) on #1150 retains the original 5,203 ms test failure. The form stops rebuilding unchanged book choices and still clears stale results.
- The [mark and trace checks](https://github.com/d4rkpr10r-Labs/krellbot/blob/n1/F-04d-review-batches/docs/n1/measurements/review-rehearsal.md#mark-compatibility-and-trace-work) preserve the comparison that rejected the original #1151 mark format. #1152 keeps the trace's exact stop, removes duplicate work and restricts motion to visible edges.
- Moved 199 of the original 221 heads onto current dependencies. The replay retained all 650 commits. Independent Git and plan audits found no lost prerequisites or protected changes. A second refresh carried 11 corrective patches through 183 heads after reproducible failures. The 654 prior commits and their ordered parents remain represented.
- First-frame regressions failed on #897, #912, #916, #930 and #943. All five patched trees passed 21 focused cases each. The first two passed 403 broader checks each. #956 inherits the Guided Run repair. #923 exposed a deferred checkpoint. Its earliest affected parent #916 now passes 11 comparisons and six forced-collection checks.
- Outside CI, a whole-tree formatting probe flagged two files unchanged from main, scripts/release_archive.py and scripts/restore_roundtrip.py. Both stay untouched. The CI format paths and the changed scripts passed. The release boundary is unchanged.
- Two further Windows jobs reached the time limit on [#1075 and #1116](https://github.com/d4rkpr10r-Labs/krellbot/blob/n1/F-04d-review-batches/docs/n1/measurements/review-rehearsal.md#fresh-ledger-reads-during-paper-ticks). Atomic initialization and fresh paper reads passed 488 and 501 checks respectively. Five descendants were rebased. A separate process verified lock retention in the new readers. POSIX makes more header probes.
- Four more Windows jobs reached the limit. [#1062 and #1100](https://github.com/d4rkpr10r-Labs/krellbot/blob/n1/F-04d-review-batches/docs/n1/measurements/review-rehearsal.md#windows-paper-workloads) moved the earlier storage checks up the stack. Each passed 271 focused tests. Thirty-one heads were updated. On 3041ed58 all 14 freeze and header Chromium tests passed. An earlier diagnostic on a58cb493 missed the navigation target at 1,106 ms p95.
- [All 13 Appendix A rows](https://github.com/d4rkpr10r-Labs/krellbot/blob/n1/F-04d-review-batches/docs/n1/measurements/acceptance-a58cb493.md) have a review route. The earlier combined checkout passed all 2,328 Python, 718 UI and 75 Chromium cases from 402 files. On the prior #1075 branch a separate local [warm comparison](https://github.com/d4rkpr10r-Labs/krellbot/blob/n1/F-04d-review-batches/docs/n1/measurements/review-rehearsal.md#timing-and-check-history) failed at +23.79%. The hosted check on 400cb2bc passed. The failed result stands.
- [#1075](https://github.com/d4rkpr10r-Labs/krellbot/blob/n1/F-04d-review-batches/docs/n1/measurements/review-rehearsal.md#freeze-review) now distinguishes unreadable stores, revisions on one market and changes during a freeze. The combined check passed 45 Python cases and 138 UI tests. All four descendants were rebased. The preceding research-smoke failed before the test when a package source returned 403. No job was retried.
- Three later hosted failures reached 15 PRs. [#1014, #1053 and #1083](https://github.com/d4rkpr10r-Labs/krellbot/blob/n1/F-04d-review-batches/docs/n1/measurements/review-rehearsal.md#workstation-io-and-highlight-timing) now cover measured file overhead, the reply highlight and atomic first-open storage. All fixes kept the original assertions, time budgets and durability settings. Check each current head before review.
- The [next two hosted failures](https://github.com/d4rkpr10r-Labs/krellbot/blob/n1/F-04d-review-batches/docs/n1/measurements/review-rehearsal.md#keyboard-start-and-highlight-regressions) exposed first-frame, selection and keyboard problems. #1024 and #1006 now carry three corrective commits through 48 heads. All prior tests, Git parents, time limits, protected files and benchmark inputs remain intact.
- [An independent comparison](https://github.com/d4rkpr10r-Labs/krellbot/blob/n1/F-04d-review-batches/docs/n1/measurements/combined-coverage.md) accounted for 787 product and test paths across the 237 PRs. The combined build passed 2,328 Python cases in 228 changed test modules, plus lint and formatting across 1,057 Python files.
- [The #1043 paper stop](https://github.com/d4rkpr10r-Labs/krellbot/blob/n1/F-04d-review-batches/docs/n1/measurements/review-rehearsal.md#stopping-during-a-snapshot) failed in the Windows installed preview. A simulated reader collision, two mixed capital observations and a persistent storage denial are covered by six tests across 12 source variants. No release files changed.
- [The latest checks](https://github.com/d4rkpr10r-Labs/krellbot/blob/n1/F-04d-review-batches/docs/n1/measurements/review-rehearsal.md#portable-pack-labels) include 183 cases for #1133 on #1102. #1119 passed 81 checks in a fresh CRLF checkout. Both the #1131 revision heading and #1112 trace registration errors reproduced before correction.
- [#1132 restored two scheduled paper contracts](https://github.com/d4rkpr10r-Labs/krellbot/blob/n1/F-04d-review-batches/docs/n1/measurements/review-rehearsal.md#scheduled-paper-compatibility). All 13 failures reproduced before the correction. All 110 focused checks passed afterward. #1070 also completed its first hosted journey execution after the external setup failure.
- [#1090 and #1070](https://github.com/d4rkpr10r-Labs/krellbot/blob/n1/F-04d-review-batches/docs/n1/measurements/review-rehearsal.md#header-and-journey-checks) exposed a header jump and an external installation failure respectively. The header correction reached seven PRs. The integrated build before that correction passed all 52 public journeys. A later build passed 21 browser cases including the original press test.
- [The first-reply regression on #1005](https://github.com/d4rkpr10r-Labs/krellbot/blob/n1/F-04d-review-batches/docs/n1/measurements/review-rehearsal.md#krell-highlight-on-the-stream-branch) reproduced the missing highlight. All 177 Krell checks and typecheck passed after applying the existing correction. Sixteen descendants also picked up that revision.
- [The Guided Run failure on #1024](https://github.com/d4rkpr10r-Labs/krellbot/blob/n1/F-04d-review-batches/docs/n1/measurements/review-rehearsal.md#guided-run-on-the-trace-branch) reproduced the first-paint defect on a sixth independent branch. All 198 Guided Run tests passed after the #933 correction. The 47 affected heads include 46 descendants. Joe’s decision on #933 still applies.
- At the UTC rollover #946 exposed a synthetic candle race, reproduced in four cases. A separate public read could promote a provisional candle. #1132 now refuses the affected signal and protects the final stop check. #1005 also covers a stale paper lock refusal. [Corrections and evidence](https://github.com/d4rkpr10r-Labs/krellbot/blob/n1/F-04d-review-batches/docs/n1/measurements/review-rehearsal.md#candle-and-lock-boundaries).
- The [integrated checks](https://github.com/d4rkpr10r-Labs/krellbot/blob/n1/F-04d-review-batches/docs/n1/measurements/review-rehearsal.md) exercised the probes for all 107 rows. The first local tree passed 992 Python, 38 unit and 17 browser cases across that selection. A second tree including the native replay and comparison fixes passed 524 focused Python cases, all 335 original Python checks, 643 unit tests and 17 browser cases. Suites overlap.
- The [paired F-03 regression](https://github.com/d4rkpr10r-Labs/krellbot/blob/n1/F-04d-review-batches/docs/n1/measurements/paired-freeze.md) kept the two baseline faults on #899. Both #907 and the integration refused both arms with HTTP 409 and no fills. All three had one ETH divergence at index 10.
- Two Windows jobs on #1119 exposed a Git CRLF conversion. The additional clone rehearsal caught a second conversion of the observers. Git now keeps both JSON references and five observer files exact. All 77 tests passed in a fresh CRLF checkout. The archived report hash matched exactly. Neither benchmark code nor baseline changed.
- Only n+1 PRs enter these batches. Separate PR #886 also touches the template proposed by #903. Outside this stack, #893–#895 touch the Markets view. Recheck the affected diffs and evidence if one lands. No other queue was modified.
- At 21:43 UTC the [221 captured PR heads](https://github.com/d4rkpr10r-Labs/krellbot/blob/n1/F-04c-snapshot/docs/n1/measurements/10f154fd-inventory.json) had 2,063 successful CI workflow checks and zero drafts. The separate frozen release workflow withheld publication. The Windows job on #1117 reached 89% before timing out. Its unchanged-head retry passed 10,219 tests. This snapshot predates the report-only update to #1087. None of these checks is merge approval.
- [Combined rehearsal](https://github.com/d4rkpr10r-Labs/krellbot/blob/n1/F-04c-snapshot/docs/n1/measurements/regression-10f154fd.md) at 511052f2 passed the original 335 Python and seven browser checks, 5,888 UI cases, 222 Chromium checks and all 52 journeys. The full Linux run had 11,051 passes, two existing Windows exclusions and two proxy HTTP 403 installer setup errors. The retired demo remains skipped. The fixture checks passed separately. The real download checks passed on #1117. The combined Linux run still needs permitted installer access.
- The earlier 221-PR coverage check found 20, 23, 27 and 37 original rows across Waves 0–3. All 107 primary PRs, 114 supplements and 107 probe citations were checked against Git. Every linked probe exists at its cited revision. No original test file was removed. All 73 original fixture files were unchanged.
- Hosted job 151230150449 exposed a stale position age request on #1087. A Profiler check reproduced it. At ad65fd16, frontend job 151233684889 passed 5,348 unit and 165 browser checks. On 10f154fd the 280 panel tests and TypeScript passed. The later reply from the previous market cannot replace the new run’s age.
- The corrected 10f154fd rehearsal contains all 221 captured heads. The independently restored tree matched. Search and watchlists, forecast precision and the research scheduler were rechecked together with earlier parent corrections. All 64 Python tests, 34 UI cases and 37 reporting checks passed. This checkout includes both sides of the outstanding branch dependencies.
- On 21f19af4 the ten original Python files passed all 335 checks in 39.47 seconds. The five original browser files passed seven scenarios in 48.9 seconds with an isolated home. The guarded 100,000-bar case used one result request and had no bad responses or console errors.
- #1107 and #1110 corrected the four hosted stop-repair failures and two independently reproduced scheduled cases. The prior stop and critical alert survive an unreadable strategy. At 10b7a8ca all 139 integrated checks passed, including the upgrade fixture, stop repair, release wording and changed-file confirmation checks.
- #1117 refused three same-pair replacement races before recording a close, removing the stop or selling. The identity check starts when the backend reads the command. It cannot identify a previously replaced run using a historical browser view.
- Job 151225471644 failed the original Krell highlight case on #1112. With the previously verified first-frame observer it reproduced a missing outline. The C-07 hook and its new regression now match byte for byte. All 45 checks passed before pushing 6c3e3a73.
- Windows jobs on #1086 and #1094 reached the 35-minute limit before passing at their original heads. Job 151228938098 on #1094 recorded 9,775 passes. #1097 reached 87% with 8,823 passes, then job 151233706719 recorded 10,045 passes at 38feb239. All retries kept existing test conditions and timeouts.
- On Ubuntu 3.13 job 151221702260 passed all five installer cases, including both live download checks, on e25b7c3a. That hosted job passed 10,138 tests. Its front-end environment is independent of that backend result.
- All 52 workstation journeys passed on 65726879. Zero unexpected passes, expected failures, failures or skips. J5.4, J7.3 and J10.2 are included. Neither this result nor a branch test is a human study.
- The #1108 frontend worker failed reading a system package. Job 151231833905 passed 5,564 unit and 181 browser checks on e25b7c3a. The #1116 checkout stalled before setup. Job 151237142655 passed on the same commit with its existing J7.3 expected failure. On the combined tree J7.3 passed without an exception.
- #1105 reproduced a lingering SQLite write-ahead log after a simulated lost reply. Explicit closure in the upgrade fixture kept every original test function and assertion. The new forced-collection case and 28 related tests passed. Hosted checks restarted on 0fe93060.
- The status and traceability reports use merge commits present on main. No PR head has been submitted as a substitute for an approved squash. The rehearsal trees and measurement inputs are preserved separately.
- [Appendix A evidence](https://github.com/d4rkpr10r-Labs/krellbot/blob/n1/F-04c-snapshot/docs/n1/measurements/acceptance-f74e605b.md) separates the 212-PR branch check at f74e605b from main. It passed 147 Python tests, 110 UI cases, nine Chromium checks and J10.8. The five installer fixture checks, Ruff, format, TypeScript and build passed. Both exact rehearsal trees were restored independently from the local bundles.
- At 65726879, 5,783 UI tests passed in 667 files. Chromium passed 217 including both current capture scenarios. The original retired M26.6 coach demo was marked skipped in the source. The Python run passed 10,925, with two Windows-only tests, two blocked installer downloads and five assertion failures. The four Krell confirmations and one example-chooser claim all passed on f74e605b.
- Job 151218349123 failed the first-frame pause state on #1098. The Profiler reproduced a disabled first render before confirmation arrived. The corrected reader holds stale replies and missing fields. All 40 focused tests passed on bf70b383, including the unchanged failure, and 41 passed on the combined application with the change.
- The combined branch run at 65726879 and job 151214577535 reproduced four older Krell card failures. #1089 restored the display-only refusal when the revision changes. The changed file cannot be confirmed or executed. All 107 focused checks passed and #1102 passed the combined ticket and draft audit.
- Job 151216706186 rejected independent release wording in the paper example chooser. #1095 corrected the copy and the change was carried into #1097, #1099, #1102, #1103 and their dependent reviews. The original eleven release checks passed. No public gate changes.
- The corrected #1080 restart check passed on GitHub. Its separate frontend job exposed a race between status and stop replies in the new test and a first-frame highlight problem already fixed in C-07. The new test now checks the pending and rejected detail states explicitly. On 2c8e7fa9 the original Krell highlight regression failed before inheriting the C-07 fix, then 57 checks and TypeScript passed.
- The complete 1acb220c Linux 3.13 run passed 10,653 tests. The two existing Windows checks require Windows. The only two setup errors were the default live installer checks after three HTTP 403 refusals by the Cloud proxy. All five separately executed installer fixture checks passed. The release download and its tests remain unchanged.
- The 321fc2fc rehearsal through #1081 passed all 335 Python checks in the original ten files in 56.42 seconds. Seven Chromium checks passed in 51.4 seconds, including a guarded inspection of 100,000 bars. These runs validate behavior only.
- At bed95bbb all 187 heads through #1083 are present. Ruff, format, TypeScript and the production build passed. Vite reports a large bundle. #1080 fixed the refresh timestamp and its restart rendering. #1083 exports precise intraday boundaries without changing stored receipts. J5.4, J7.3 and J10.2 passed together with no expected failures or skips. These are branch results.
- #1082 distinguishes held cash and cost basis from spendable balances. 78 checks at 5573698d included authenticated webhook freeze, rejection of stale requests, MCP reads on the four forward account types and exact mark expiry.
- Reviews found stale chat opt-ins and imprecise browser timing boundaries. #902 now checks a settings revision. #900 waits for the exact row and unique close. Earlier v1 timings are archived separately and excluded from comparisons with the corrected workload.
- Integration order is recorded in #899 and #907. The guard descends from the baseline and replaces both faulty fill expectations in place. CI runs on each updated branch while dependent work continues.
- A new combined Wave 0 checkout passed 215 checks across all changed Python test files, 115 UI checks and TypeScript compilation after resolving an additive docs/paper.md conflict. The original broader 441-test pass predates review corrections. Integration is a rehearsal only.
- CI correctly rejected v1 stage timings in the v2 workload. #906 now carries a fresh exact-target pair. #927, #928, #948, #952, #962, #963 and dependent branches inherited the corrected evidence. Historic samples stayed intact.
- The Guided Run and chart handoff races have tested corrections in #933 and #939. Windows 3.10 passed on #908 after the canceled job was restarted. #931 now closes SQLite readers deterministically after forced collection exposed orphaned connections. #952 now renders stable marker counts while details arrive. The existing studio edit test passed locally.
- CI exposed late focus on revision changes and late chart swaps in #973. Both now have deterministic before-paint checks. The correction propagated to #977 and #985.
- The #948 tape uses a Python 3.10-compatible decimal context after CI caught the newer keyword. #955 closes tick-owned SQLite connections before diagnosis. #981 uses its own polite live region so the Stop confirmation remains discoverable. CI reruns on each correction.
- Chat attachment confirmation stopped at 100 PRs. GitHub is the source of record. The PR table and traceability links include the full stack.
- Windows CI found a lock digest mismatch. #964 now checks LF-normalized checkout bytes and includes the actual release lock in the built wheel, including verification with the D-06b dependency. The corrected identity propagated through the experiment stack. #927 restored the public runner signature after the unmodified NS09 test caught a regression.
- The unchanged 390×844 touch-target test exposed 21px controls on #986. Its disclosures now meet 44px. #992 fixed an extra idle status read and the timing of first-frame highlights. Both fixes are on #1003.
- Windows returned backslashes for #976 review history paths. Its snapshot now compares the same exact path set in POSIX form and asserts there were no deletions. Inherited V-07b and V-10 tests passed.
- A combined checkout exposed a strict zip on omitted cost-rerun traces and nontrivial merge overlaps around freeze generations, protection attribution, paper orders and pack routing. Keep the original gates open while checking the fixes across lanes.
- The linked wave reports distinguish branch probes from delivery on main. Every primary and additional slice must be accounted for when reconciling a wave.
- Combined review found an unwired watch alert. #1042 now checks each saved watch after both provider reads, including removal during a pending request. #1043 prevents a second paper installment after an intervening pause. #1044 prevents expired pricing. #1041 covers the six additional protection reasons.
- CI exposed duplicate React keys on #997, late focus in #998 and mismatches in frozen tool lists and the tick evidence lookup on #1002. Corrections are on the affected branches. Canceled Windows jobs on #999 and #1007 restarted on unchanged heads. #1034, #1035 and #1037 are reconciling the original wallet and market registries with the expanded set.
- Public release policy and M46 are byte-identical to 19cf7ca on the combined checkout. No funds, credentials, real activity, live qualification or release flags are involved.
- A detached rehearsal contains all 150 PR heads through #1046. No files were deleted relative to main. The Windows cancellations for #999 and #1007 reached 92% and 87% with no failing test. Their CI jobs restarted without changing timeouts or assertions.
- Integration caught two pre-serialization outcome IDs sharing one mapping. #1005 and its children now validate both copies independently. Six red cases became green, and the original BTC tamper probe passed in the 30-check integrated rerun. The 87-check wallet, capability and paper-only suite passed separately.
- The first combined rehearsal exposed differences in tool limits, tool inventory, large recording previews and observation timing. Those specific probes now pass.
- #1048 failed the stopped-pack replay check because an idle run still asked for a schedule. The three scheduling changes from #992 now cover #1048 and #1049. Each branch passed all 13 focused UI tests and typechecking.
- The paired depth failure reproduced at 71b3e27a and cleared with the independent identity check. All 65 combined pair, fee, matching and identity checks passed. #1050 previewed the full 10,000-frame hash before replay. #1051 fits the expanded draft list in 5,974 of the original 6,000 bytes.
- The [Ubuntu 3.13 job on #999](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49142308915/job/151184366409) passed the two default installer checks and 9,455 tests overall. This confirms access on that runner, not the full combined checkout.
- The 156-head rehearsal at a965c1d6 passed 189 focused checks across paper safety, benchmark, identity, recorded replay and tool fixes. The 101 independent policy, preflight and live-gate probes also passed with simulated transports. Live authorization remains unchanged. See #1054 for the source comparison.
- On 8a32b2dc all 58 targeted UI checks and typechecking passed with selected opening-depth checks, joint review and persistent grid accounting. #1056 and #1057 add forward grid and basket wallets. #1058 checks loss limits immediately after a sale. Combined coverage and guarded operator controls continue.
- Initial broad checkout 71b3e27a passed all 5,607 UI tests in 641 files. Type checking initially failed and passed after corrections. The Python run had 10,545 passes, two existing Windows-only exclusions on Linux, five failed assertions and two installer errors. The five individual failures passed on a965c1d6.
- C-08a took six independent synthetic homes through the three pinned tutorials and the first real paper setup paths on a guarded browser. Spot bought BTC. The two separate forecast runs filled YES on Kalshi and NO on Polymarket. The paper decisions are independent of the tutorials. Human comprehension remains unmeasured.
- #1015 Windows 3.13 exposed deferred checkpointing by an earlier paper tick. The new forced collection probe reproduced it on Linux. The reviewed implementation in #955 now covers #1015, #1049, #1052, #1058 and #1065. All 65 provider and bar checks and the 27-check descendant suite passed. The original assertion stayed intact.
- The eedcd67e browser run passed all 201 non-demo Chromium checks. The existing manifest separately classifies three demo captures, including a retired walkthrough. A second integration cb1abb72 passed nine guarded discovery, cross-provider search, pinned setup and manual paper journeys. Search was fully visible at 390×844 and 1440×900 after #1068.
- #1065 enforces the original Polymarket condition and both outcome tokens through execution, valuation and settlement. Legacy holdings without verifiable identity remain unknown. With #1058, 183 combined safety, joint replay and cadence cases passed.
- An expanded 175-PR rehearsal at bff90c21 passed Ruff, format, TypeScript and production build. Vite still flags a large bundle. Runtime integration and fixed-runner verification remain open.
- The eedcd67e journey rehearsal had 49 passes, a failed status refresh J5.4 and the original expected failure J7.3. #1080 fixed the absent timestamp and the changed-close case. The new probes failed first, then 73 component checks and J5.4 passed.
- #1047 Windows 3.13 hit the unchanged 35-minute ceiling at 98% with 9,667 passes and no failed assertion. [The same Windows job](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49147895840/job/151201594888) passed on 8f80a99d in 24 minutes 36 seconds. No test, baseline or time limit changed.
