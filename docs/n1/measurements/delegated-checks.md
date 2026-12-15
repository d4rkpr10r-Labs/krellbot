# Delegated choices and hosted verification

## Writer and instruction branches

The [writer receipt](../decisions/1075.md) records the three ordered patches, fixture preservation and both Chromium widths. The [instruction change](https://github.com/d4rkpr10r-Labs/krellbot/pull/1154) has a four-line AGENTS.md diff on 905ccff4. The original [GuidedWatch failure](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49300951132/job/151692793302) occurred on 13ca43f1. The new base carries both first-paint regressions. [New hosted run](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49427770041)

## Individual reruns

Nine original jobs were cancelled. The other two failed during GitHub service requests. Each row links both attempts. The pinned issue records current branch outcomes.

| PR | Job | Original evidence and individual rerun |
| --- | --- | --- |
| #923 | build macos-latest arm64 | [GitHub latest-release API read timed out (ETIMEDOUT)](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49303512063/job/151701776572) · [Second attempt, success](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49303512063/job/152144668943) |
| #925 | test (windows-latest, 3.10) | [Cancelled](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49303484243/job/151701685343) · [Second attempt, success](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49303484243/job/152144672545) |
| #948 | test (ubuntu-latest, 3.10) | [Cancelled](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49308591438/job/151719707302) · [Second attempt, success](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49308591438/job/152144662847) |
| #962 | research-smoke | [Cancelled](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49306101508/job/151710864222) · [Second attempt, success](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49306101508/job/152144629082) |
| #999 | frontend | [Cancelled](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49303709041/job/151702444785) · [Second attempt, success](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49303709041/job/152144639161) |
| #1023 | frontend | [Cancelled](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49303980556/job/151703396198) · [Second attempt, success](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49303980556/job/152144664206) |
| #1052 | test (windows-latest, 3.10) | [Cancelled](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49311094889/job/151728544865) · [Second attempt, success](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49311094889/job/152144671461) |
| #1064 | build windows-latest x86_64 | [Artifact creation request reset (ECONNRESET)](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49311139964/job/151728704182) · [Second attempt, success](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49311139964/job/152144646892) |
| #1069 | test (windows-latest, 3.13) | [Cancelled](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49303811713/job/151702808362) · [Second attempt, success](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49303811713/job/152144678967) |
| #1113 | test (windows-latest, 3.10) | [Cancelled](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49311295249/job/151729263762) · [Second attempt, cancelled](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49311295249/job/152144688168) |
| #1149 | test (windows-latest, 3.10) | [Cancelled](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49314517042/job/151740757401) · [Second attempt, success](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49314517042/job/152144666771) |

## Offline readiness

The [benchmark launcher](../fixed-runner/README.md) runs the matched comparison, navigation and walk-forward workloads serially, retaining the status of each. Synthetic launcher checks exercised success, refusal of dirty checkouts and reused or in-tree outputs, and continued collection after a failed navigation gate. A new repository starting at 19cf7cae restored the packaged 45e0c930 and 1f24d99e snapshots. Git verified connectivity and the expected commit. The archived 120 observations reproduced the published comparison byte for byte. Only Joe's fixed host can supply qualification evidence.

The [bounded trial](https://github.com/d4rkpr10r-Labs/krellbot/blob/n1/D-10a-recorded-trial/docs/book-age-trial.md) passed 128 offline checks at 2cf0d908. Tests rejected the wrong host, proxy access, unrecognized input fields and reused output, and retained partial evidence after a deadline or rate limit. Synthetic observations exercise the recorder. Provider ages remain unknown until the designated host runs it. Results and recordings stay private.

C-09 and C-11 are Joe-run studies independent of merge review. At 93a9e324 six study suites passed 82 tests covering comprehension, comparative scoring, packet preparation, case construction, frozen keys and private display. Participant count is zero. [Study handoff](https://github.com/d4rkpr10r-Labs/krellbot/blob/n1/C-11a-study-handoff/docs/n1/studies/README.md)

## Two stack receipts

The Windows 3.10 rerun on #1113 stopped again at the unchanged 35-minute ceiling after 9,717 passes and 50 pre-existing skips at 95%. The original attempt reached 92%. No failed assertion was retried. Fresh jobs on the corrected tree replace neither record.

[The correction](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49433809489) brings four changes from #1075 to this independent stack. ADRs 1149 and 1156 cover atomic operational store initialization and fresh paper reads on the preflight connection. ADRs 1170 and 1171 cover the bounded Windows layout scan and redundant parent creation. All four added regression files and four paper suites covering engine invariants, exports, P&L and attribution passed 281 tests locally. No original test changed on this branch.

For both chains, applying each anchor correction to every original descendant with an independent Git index reproduced the exact new tree. Parent-relative change counts and secondary ancestry were preserved, including #1085's Operations side parent. The [pinned status issue](https://github.com/d4rkpr10r-Labs/krellbot/issues/918) tracks hosted results and the reporting revision.

| PR | Previous head | Current head | Checks |
| --- | --- | --- | --- |
| [#1075](https://github.com/d4rkpr10r-Labs/krellbot/pull/1075) | `8760ff30c8fe486b4f2551646165063546c60f96` | `bbad62589da6c63bd48d142045ae8157c236e1a2` | [Checks](https://github.com/d4rkpr10r-Labs/krellbot/pull/1075/checks) |
| [#1079](https://github.com/d4rkpr10r-Labs/krellbot/pull/1079) | `522c6b18907f4372dd63a9d98d28d796d329576d` | `e40ca8b5e00a41fca7e4883967dce0d2476ccad0` | [Checks](https://github.com/d4rkpr10r-Labs/krellbot/pull/1079/checks) |
| [#1082](https://github.com/d4rkpr10r-Labs/krellbot/pull/1082) | `7b5144e2fc1c1ffc9e4f07f55474bde0937646fa` | `d0de0c087f68153e2c75f60e18c02dc4f964e624` | [Checks](https://github.com/d4rkpr10r-Labs/krellbot/pull/1082/checks) |
| [#1085](https://github.com/d4rkpr10r-Labs/krellbot/pull/1085) | `89fcaae96796157ba246402d0a6e973f290df3d9` | `2b0bf50040093f34c2ace23d8eee82e89cc3aed7` | [Checks](https://github.com/d4rkpr10r-Labs/krellbot/pull/1085/checks) |
| [#1091](https://github.com/d4rkpr10r-Labs/krellbot/pull/1091) | `7796ab9040df4d68ed6a2a0bc61b8cdc7a81bc77` | `48ccbf9ebeda6766dd750cfae16bbf0f11cac382` | [Checks](https://github.com/d4rkpr10r-Labs/krellbot/pull/1091/checks) |
| [#1134](https://github.com/d4rkpr10r-Labs/krellbot/pull/1134) | `1b2e4f3f0f4fe903a4239c991df52ddc2e7b21de` | `44f6df77c584c011b57e4b0f0092c5dcb2d6d488` | [Checks](https://github.com/d4rkpr10r-Labs/krellbot/pull/1134/checks) |
| [#1113](https://github.com/d4rkpr10r-Labs/krellbot/pull/1113) | `fc5e960dd0bc5ffa7add0b1d32ea156920ff1692` | `5da770fa48e2f2cf5b27dd78b73b7b7aef68064a` | [Checks](https://github.com/d4rkpr10r-Labs/krellbot/pull/1113/checks) |
| [#1128](https://github.com/d4rkpr10r-Labs/krellbot/pull/1128) | `4e100730badf9683ab3dddbc63548bdaa8fe96b1` | `6150329dd14379710ef1a10fecd56219f00a9667` | [Checks](https://github.com/d4rkpr10r-Labs/krellbot/pull/1128/checks) |
| [#1130](https://github.com/d4rkpr10r-Labs/krellbot/pull/1130) | `1aa82f970565ef16fff8d46b97e8fc00093fd366` | `3582c0fa5c500ba92dcad86ce2f17e25e7b49339` | [Checks](https://github.com/d4rkpr10r-Labs/krellbot/pull/1130/checks) |
| [#1132](https://github.com/d4rkpr10r-Labs/krellbot/pull/1132) | `6b46b1df47e42a4324e34f060f7d2a86d8abfa3b` | `17aeb7879f06ce2addf16b4be831ab45eca5153e` | [Checks](https://github.com/d4rkpr10r-Labs/krellbot/pull/1132/checks) |
| [#1137](https://github.com/d4rkpr10r-Labs/krellbot/pull/1137) | `e1ee07105cde12bbbf2bff367a1ca3cb24fd3d43` | `343f313ec30710d5e2cb5b6af614536fa7b95b54` | [Checks](https://github.com/d4rkpr10r-Labs/krellbot/pull/1137/checks) |
| [#1139](https://github.com/d4rkpr10r-Labs/krellbot/pull/1139) | `a2828a02301b14ae013bbed7023d837d09a4f1ed` | `e8269f4843dcc5f327424803085b80942a36a71b` | [Checks](https://github.com/d4rkpr10r-Labs/krellbot/pull/1139/checks) |
