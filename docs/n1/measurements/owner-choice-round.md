# Owner-choice implementation and checks

The [decision packet](../decisions/README.md) records the four choices and
the corresponding PR heads. The [batch pages](../reviews/README.md) report
prior evidence and link to current checks. They grant no merge authority.

| PR | Work |
| --- | --- |
| [#1154](https://github.com/d4rkpr10r-Labs/krellbot/pull/1154) | Separate AGENTS.md scope clarification based directly on #896 |
| [#1155](https://github.com/d4rkpr10r-Labs/krellbot/pull/1155) | Bind study cases, assignments and grading keys before timing |
| [#1156](https://github.com/d4rkpr10r-Labs/krellbot/pull/1156) | Keep previous grades out of participant prompts |

Both first-paint conditions reproduced stale labels against the original
GuidedWatch. The corrected GuidedRun passed 116 tests in nine files.
The rebased tree inspection covered 240 existing PRs including #933.
Across those PRs, the GuidedWatch rebase changed only the inverse test's
file. The D-10 runbook and this reporting branch add separate edits.

The [instruction PR's frontend job](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49300951132/job/151692793302)
hit the existing disabled Pause assertion. The same instruction diff with
the #933 correction passed all 16 tests in a local preview. Refresh the
instruction base after the correction lands and rerun its checks.

The [two reporting test jobs](https://github.com/d4rkpr10r-Labs/krellbot/pull/1122/checks)
on 3e274a17 found mismatched historical comparison links. The decision
packet now links both the original option diffs and the current PR diffs.
The [#923 release-build job](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49303512063/job/151701776572)
failed with an HTTPS timeout during GitHub's latest-release lookup.

[D-10 at its rebased head](https://github.com/d4rkpr10r-Labs/krellbot/pull/1120)
passed 80 offline checks and retained the scope of the provider decision.
The mocked 30-pass rehearsal preserved REST on three ties. Polymarket
streaming was faster in the synthetic fixture. The local recording
retains its unknown and unobserved values.

A synthetic moderator drill regenerated the 30 comprehension and 60
competitive scoresheet rows, refused unreviewed answer keys, opened six
verified native histories and refused an edited result before creating
an output folder. The synthetic drills did not use any study participants.

[Bench and dry-run evidence](owner-choice-workstation-bench.md) ·
[Repo runner package](../fixed-runner/README.md)

## First-frame highlight correction

The hosted #931 frontend found the response before the highlight attribute
was visible. The checked-in first-commit regression reproduced the miss
on 25fc79d8. #931 at `94dcb4e2ba2c55e9b04d0e67c27110c162411625` applies
the existing correction without changing its four-second lifetime. All
66 focused tests and TypeScript checking passed. Forty descendant branches
were rebased. Twenty-one already had the correction in their source trees.
No test was weakened.

The original Appendix E selection on the combined application at
`1f24d99e215e50ac29dd4de1a3e7240b1253a668` passed 335 Python cases and
seven Chromium cases. One Chromium case is the recorded 100,000-bar smoke.
The other six ran without repeating that measurement. The separate
1,336 ms navigation gate miss remains recorded.

The same first-frame failure appeared on #928. Its earlier head reproduced
the existing regression. At `6f981e52e776c36936df61733afc9b7562adc07f`,
all 66 focused tests and TypeScript passed after the identical correction.
The four dependent PRs were rebased, including the fixed-runner harness on
#1119. The existing benchmark runner and thresholds are byte-identical.

On #957 at `8efd83e9fca65ef79afb06005821c8844fcbc360`, the same
first-frame correction passed all 66 focused tests and TypeScript. The
older head reproduced the failing regression. The change reached 58
dependent PRs. #1075's reviewed base and head moved. Its Option A
base-to-head diff is byte-identical, and all three proposed B patches
applied cleanly to the new head. The downstream #1091 tree matches the
tree used in the earlier rehearsal.

The [#925 Windows Python 3.10 job](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49303484243/job/151701685343)
reached 99% and was cancelled at the existing 35-minute job limit. Its Python
source, test files and workflow are identical to the corresponding
[previous Windows run](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49188306372/job/151317175531),
which completed in 23 minutes with 9,223 passes and its original
platform exclusions. The only change is the added GuidedWatch UI
regression. The current Windows job remains cancelled in the review
record.

## Forecast-history journey repairs

The [#1018 hosted journey run](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49303778278/job/151702686636)
reported J7.3 as an expected failure and J10.7 as a download timeout.
The original J7.3 expectation reproduced locally. The corrected export
uses the actual inclusive scored bar openings and preserves the canonical
receipt. J7.3 passed the same assertions as an ordinary test.

J10.7 passed locally on the old head. Its archive included the test
browser's active profile, which the added assertion caught. Giving the
fixture a separate browser home removes those files from the backup and
keeps the full download, wallet and cent comparisons. The exact hosted
timeout cause remains unconfirmed. J10.2's restart and export case also
passed on the isolated fixture fix.

Both J7.3 and J10.7 passed on `cce7f4971e372f7a33a4feff4f95a0fdde834f4a`
with one worker, their original deadlines and no retries. The exact-window
patch passed three Python and seven UI tests, production build and
TypeScript checking. Twenty-two dependent PRs were rebased.

## Phone navigation reflow

The #1007 hosted frontend showed a fade on both edges after scrolling to
the end at 390 px. Four deterministic regressions reproduced errors in
end and middle scroll positions when fonts or children reflowed. The
existing navigation correction carries the person's chosen position through
reflow and preserves automatic active-tab reveal on navigation. At
`08275552c25d03582a14dbfc7cc54431116d137d`, all 10 header browser cases,
58 navigation unit tests, TypeScript and the production build passed.
The browser's original right-edge assertion and deadline stayed in use.
Five dependent PRs were rebased.

For #999, the frontend runner passed 5,363 unit tests and timed out during
Chromium system dependency installation before browser tests began. The
17 guarded Q-01 tests passed locally on the current head. The hosted
browser job remains cancelled.

## Concurrent stop command fixture

The [Linux run for #1104](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49304076428/job/151703732131)
reported an unexpected exit code after lock contention. Suspending the
test's parent for 5.5 seconds reproduced that code and the actual lock
timeout. The second writer now signals the first after the real kernel
denial. The same parent delay then produced the expected idempotent
refusal. The first writer had already raised the resting stop to 95.
All 12 cases passed. The production lock, deadlines and assertions are
unchanged. The #1104 branch has no descendants.

## C-11 counterpart source preflight

The [native Krellbot cases](https://github.com/d4rkpr10r-Labs/krellbot/pull/1124) and [ordinary history procedure](https://github.com/d4rkpr10r-Labs/krellbot/pull/1129) remain unchanged. This is source preflight only. No counterpart session, participant or timing result was produced.

- **Freqtrade:** Use the existing first spot form. The [pinned stop logic](https://github.com/freqtrade/freqtrade/blob/5defb92b6064de80c19c197f7d7668015118f4ba/freqtrade/optimize/backtesting.py#L597-L648) takes the candle open when a long stop is above the entire candle high; it does not rule out the existing gap fixtures. However, the [backtest export columns](https://github.com/freqtrade/freqtrade/blob/5defb92b6064de80c19c197f7d7668015118f4ba/freqtrade/data/btanalysis/bt_fileutils.py#L28-L57) retain the fee rate but omit the fee cost and currency fields the [pinned FreqUI detail](https://github.com/freqtrade/frequi/blob/d643e054a815bc329bb5167ba00bbe1a2ab4ff0f/src/components/ftbot/TradeDetail.vue#L87-L97) reads for opening fee amount and unit. Verify in the ordinary history flow that the exact amount and unit and the other scoring facts are visible before preparing the second form. A fee row or percentage alone is not a pass.
- **Homerun:** The [pinned native backtest route](https://github.com/braedonsaunders/homerun/blob/6cb8ea5614e7a1b6f4c692a5b17436e888904092/backend/api/routes_backtest.py#L114-L155) accepts an existing recording session or imported provider dataset. The [in-memory book adapter](https://github.com/braedonsaunders/homerun/blob/6cb8ea5614e7a1b6f4c692a5b17436e888904092/backend/services/backtest/book_replay.py#L1-L13) by itself is not native history. Verify one lawful offline import and ordinary history before preparing a second form.
- **Bot for Kalshi:** The [public example](https://www.botforkalshi.com/blog/backtest-kalshi-strategy) omits available size and shows settled trades. It does not establish whether saved-bot history can render two frozen open books with ask size, filled quantity, fee, cash and an unsettled position. Keep this pairing unqualified; do not treat the example as a counterpart result or pay for access on that evidence.

Keep answer keys private and do not change the scoring, substitute products, recruit on incomplete pairings or publish a speed verdict.

## More hosted infrastructure outcomes

#1069's Windows 3.13 job printed 8,562 passed and 46 skipped before
GitHub cancelled it at the existing 35-minute cap. #962's hosted smoke
job was cancelled during Chromium dependency setup. Its local
[exact-revision smoke check](smoke-962-provisioning.md) retained all four
observations. Correctness digests matched. The warm comparison missed
the existing 20% guard at 24.166% slower. Cold was faster. Server source
and locks matched, and the significant difference appeared in the
server compute interval. The observations do not isolate a product
regression or qualify an idle host.

## Upgrade fixture store lifetime

The #1153 Linux job found an open WAL file in the initial home snapshot
before the upgrade was invoked. A retained-reference probe reproduced the
fixture's unclosed synthetic lost-reply writer. The corrected fixture at
`74e0dcc536127fb682ee1db28b05d3fe3eb0174a` closes that writer under the
existing store scope. The retained-reference probe and 150 focused tests
passed. The no-WAL assertion, all 76 original assertions, deadlines and
byte comparisons remain in place. No installer or runtime source was
part of the fix.

[Verified synthetic Homerun input staging](homerun-input.md) prepares two
public book histories locally and documents the remaining native fee,
currency and history checks across all three peers. Both study PRs
passed hosted CI and moved to ready for review.

## Exact receipt integration on #1086

The #1018 export replay left two receipt declarations in #1086 because
Git treated edits in different locations as independent. All three
frozen-build jobs failed in Vite before packaging. The Vite parser
scan of the 11 distinct changed source blobs across the 23 affected PRs
found no other declaration error. #1086 now retains one memo with exact
window data and the canonical fallback. Its production build, TypeScript
and 46 focused tests passed at `4f27f53f9222ae04f854c0f09a26a1cd26bba605`.
The corrected branch has no descendants.

## Setup tour start on #1130

The [hosted Chromium failure](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49311325177/job/151729370145)
left an enabled form with a validated starter and no armed run or error.
The new regression clicks through the tour's existing helper as the
first runnable revision commits. On `568e1ae128d38708b5ac551d33a4374d99c0b742`
and earlier `eadb59c7`, the export preflight completed but the passive
form reset discarded its result before the arm command. Both red runs
had one failure and 15 passes.

The reset now retires the previous form during layout before the
new control can be used. The regression verifies one export and one
exact paper arm request. Forty-two focused tests, TypeScript, the
production build and all four unchanged Chromium tour cases passed at
`1aa82f970565ef16fff8d46b97e8fc00093fd366`. The hosted assertion passed
in 8.8 seconds locally. The earlier red job remains in the record.
The correction propagates through #1132, #1137 and #1139.

## Hosted Windows outcome on #1052

At `d7af3583`, the [Windows Python 3.10 job](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49311094889/job/151728544865)
printed 9,567 passing tests before the existing 35-minute time limit
cancelled the job. The job remains cancelled in the review evidence.
