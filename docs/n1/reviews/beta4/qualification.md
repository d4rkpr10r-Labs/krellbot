# Paper beta.4 qualification record · 1 January 2027

**Hold publication.** The latest verified two-host comparison as of 21:05 UTC is [main b2d475a926e408abeb83159db80ed2f78009bbff](https://github.com/d4rkpr10r-Labs/krellbot/commit/b2d475a926e408abeb83159db80ed2f78009bbff), tree `87529d9d7ea5c9b54e8f5f6d239d4571490cfb1a`. Keep the [December 16 pin and beta.3 checksums](README.md) as history. No source or artifact has been promoted. #1159 landed. Windows x86-64 and native Apple silicon are the desktop targets. Linux CI and server runtime continue.

## Select the bytes

[Unsigned merge group 53183681259](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53183681259) matches the squash SHA. Save these original **outer** artifacts before 8 January 2027 at 18:55 UTC. Hash before extracting. Each inner archive needs its own manifest and installed executable check.

| Target | Artifact | Outer bytes | Outer SHA-256 |
| --- | --- | ---: | --- |
| Windows | [18419940226](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53183681259/artifacts/18419940226) | 34397568 | `9cd3764c489aa7169dde2cf70ed3d69c2dae78871e260078054a60621529ae08` |
| Mac | [18419407827](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53183681259/artifacts/18419407827) | 37765320 | `1407fd817a13af8754db5fe77cf712092b9109af1d0738e525bbcaaeb6c316ff` |

Both hosted native jobs passed the paper-only hard refusal. Both omitted the previous archive. The Windows installed preview passed 26 checks, closed its listener and showed live disabled. It also recorded HTTP 502 for the catalogue. Verify the warning and continued local use. Store availability and public wording remain unverified. The Mac needs its own browser run. The two smoke logs and Windows preview artifact passed download SHA-256 and CRC checks. The two application archives exceed this workspace's transfer limit. Verify their inner bytes on the hosts.

## Checks through #1336

The [protected queue run](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53183681228) passed all nine required checks on attempt one, including Windows and macOS on Python 3.10 and 3.13. The [Windows smoke](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53183681259/artifacts/18419685626), [Apple silicon smoke](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53183681259/artifacts/18419527331) and [installed Windows preview](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53183681259/artifacts/18418269936) match this source. Publication was skipped.

The [main run](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53188892832) passed the same nine checks on attempt one. The pre-merge suite passed 1,045 tests. On a disposable paper home, open two runs on the same market with distinct stops. Trigger the first stop alone and verify the second remains across restart. Trigger both on one bar and check distinct fill IDs, quantities and prices. Repeat the check and confirm no duplicate sales.

**Safety finding on this pin (see #1338).** A strategy exit or manual Close can still remove another run's stop. Both paths can leave a position unprotected if the price becomes unavailable. Repeat both paths with the other stop first and last. Confirm that only the selling run loses protection on success and neither loses protection on refusal.

## Previous archives through #1334

[Unsigned merge group 53162162174](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53162162174) matches the squash SHA. Save these original **outer** artifacts before 8 January 2027 at 15:58 UTC. Hash before extracting. Each inner archive needs its own manifest and installed executable check.

| Target | Artifact | Outer bytes | Outer SHA-256 |
| --- | --- | ---: | --- |
| Windows | [18410876740](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53162162174/artifacts/18410876740) | 34396472 | `74bc439c0b7bdfc23d16caaa79d17e0a8c4b154236fb8967be007014a9fd4493` |
| Mac | [18409774323](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53162162174/artifacts/18409774323) | 37763093 | `f2cc5f355f46c35d937ba03eb7c30a15680437f83eb5b992d3750ac2e1c07759` |

Both hosted native jobs passed the paper-only hard refusal. Both omitted the previous archive. The Windows installed preview passed 26 checks, closed its listener and showed live disabled. It also recorded HTTP 502 for the catalogue. Verify the warning and continued local use. Store availability and public wording remain unverified. The Mac needs its own browser run. The two smoke logs and Windows preview artifact passed download SHA-256 and CRC checks. The two application archives exceed this workspace's transfer limit. Verify their inner bytes on the hosts.

## Checks through #1334

The [protected queue run](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53162161728) passed all nine required checks on attempt one, including Windows and macOS on Python 3.10 and 3.13. The [Windows smoke](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53162162174/artifacts/18411017197), [Apple silicon smoke](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53162162174/artifacts/18410309601) and [installed Windows preview](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53162162174/artifacts/18411066104) match this source. Publication was skipped.

The [main run](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53168165896) passed the same nine checks on attempt one. The pre-merge suite passed 504 tests. On an isolated offline home, replay a lost tick record with an already-sent buy after a manual close and after a stop. In both cases, check for zero strategy ownership even with unrelated units in the wallet. Verify an unsold lot still recovers after losing its stop and tick record.

**Safety finding on this pin (see #1336).** A triggered paper stop removes the other resting stops on the same market. Before qualification, test two runs with distinct stops on one pair. After a bar through only the first stop, reopen the wallet and confirm the second remains. After a bar through both, verify two distinct fills, each with its own order ID, price and quantity. Repeat after restart and check for no further sale.

## Previous archives through #1332

[Unsigned merge group 53145744247](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53145744247) matches the squash SHA. Save these original **outer** artifacts before 8 January 2027 at 13:35 UTC. Hash before extracting. Each inner archive needs its own manifest and installed executable check.

| Target | Artifact | Outer bytes | Outer SHA-256 |
| --- | --- | ---: | --- |
| Windows | [18404063547](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53145744247/artifacts/18404063547) | 34396923 | `9313fb075439f1f081442fdb92a4a83615f40f41b5adc4f0117e3a4f74c39451` |
| Mac | [18404196367](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53145744247/artifacts/18404196367) | 37764189 | `a701a78a998df3d8b3dc34471a749f972cdb0409e13a0ccddd0a9802862d15bf` |

Both hosted native jobs passed the paper-only hard refusal. Both omitted the previous archive. The Windows installed preview passed 26 checks, closed its listener and showed live disabled. It also recorded HTTP 502 for the catalogue. Verify the warning and continued local use. Store availability and public wording remain unverified. The Mac needs its own browser run. The two smoke logs and Windows preview artifact passed download SHA-256 and CRC checks. The two application archives exceed this workspace's transfer limit. Verify their inner bytes on the hosts.

## Checks through #1332

The [protected queue run](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53145744345) passed all nine required checks on attempt one, including Windows and macOS on Python 3.10 and 3.13. The [Windows smoke](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53145744247/artifacts/18404326301), [Apple silicon smoke](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53145744247/artifacts/18404221586) and [installed Windows preview](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53145744247/artifacts/18404391305) match this source. Publication was skipped.

The [main run](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53150349649) passed the same nine checks on attempt one. The final pre-merge suite passed 981 tests after four marker compatibility cases exposed a regression on the first head. On a disposable offline home, repeat a buy after the attached stop fires. Verify zero new units, no resting stop and the original historical fill. After a manual exit, retry the old buy and sale IDs. Verify both refusals leave the wallet unchanged.

**Safety finding on this pin (see #1334).** If a tick record is lost and the Outbox still has the entry, replaying the same bar can credit a closed buy. The wallet placement guard does not run on this path. Before qualification, repeat the lost-record case after both a stop and a manual close. Verify zero strategy ownership even with unrelated holdings. Also confirm an unsold lot still recovers when only its stop and tick record are missing.

## Previous archives through #1331

[Unsigned merge group 53122105175](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53122105175) matches the squash SHA. Save these original **outer** artifacts before 8 January 2027 at 09:56 UTC. Hash before extracting. Each inner archive needs its own manifest and installed executable check.

| Target | Artifact | Outer bytes | Outer SHA-256 |
| --- | --- | ---: | --- |
| Windows | [18394597393](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53122105175/artifacts/18394597393) | 34396231 | `610a2df1e3a15bd48346d52271d86a85a80e0253d10dddde30c2d89e86fb192c` |
| Mac | [18394188398](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53122105175/artifacts/18394188398) | 37763840 | `cc711db7fcc207d1da56b129940051bcca9dee2d5873a70a1015dc103bebed98` |

Both hosted native jobs passed the paper-only hard refusal. Both omitted the previous archive. The Windows installed preview passed 26 checks, closed its listener and showed live disabled. It also recorded HTTP 502 for the catalogue. Verify the warning and continued local use. Store availability and public wording remain unverified. The Mac needs its own browser run. The two smoke logs and Windows preview artifact passed download SHA-256 and CRC checks. The two application archives exceed this workspace's transfer limit. Verify their inner bytes on the hosts.

## Checks through #1331

The [protected queue run](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53122105174) passed all nine required checks on attempt one, including Windows and macOS on Python 3.10 and 3.13. The [Windows smoke](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53122105175/artifacts/18394796372), [Apple silicon smoke](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53122105175/artifacts/18393824455) and [installed Windows preview](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53122105175/artifacts/18393963973) match this source. Publication was skipped.

The [main run](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53126566476) passed the same nine checks on attempt one. On a disposable offline home, close a five-unit paper position and open a new ten-unit position with a stop. Replay the old exit ID for five and ten units, including after restart. Verify both refusals preserve the wallet bytes, the ten units and their stop. Confirm the old sale still totals five units and a fresh exit ID can close the position. The pre-merge offline suite passed 941 tests. The guard depends on retained wallet history.

## Previous archives through #1329

[Unsigned merge group 53101842099](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53101842099) matches the squash SHA. Save these original **outer** artifacts before 8 January 2027 at 06:41 UTC. Hash before extracting. Each inner archive needs its own manifest and installed executable check.

| Target | Artifact | Outer bytes | Outer SHA-256 |
| --- | --- | ---: | --- |
| Windows | [18386791181](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53101842099/artifacts/18386791181) | 34395233 | `59717470e03898447b464b110ad1224a6f7dc36246a6463bd833194b70633775` |
| Mac | [18386382014](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53101842099/artifacts/18386382014) | 37762470 | `8ff40eaf8ed6d71c0ea4e79a580cc38da00a6a00a1e62a6c52bc8e42facd070a` |

Both hosted native jobs passed the paper-only hard refusal. Both omitted the previous archive. The Windows installed preview passed 26 checks, closed its listener and showed live disabled. It also recorded HTTP 502 for the catalogue. Verify the warning and continued local use. Store availability and public wording remain unverified. The Mac needs its own browser run. The two smoke logs and Windows preview artifact passed download SHA-256 and CRC checks. The two application archives exceed this workspace's transfer limit. Verify their inner bytes on the hosts.

## Checks through #1329

The [protected queue run](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53101842093) passed all nine required checks on attempt one, including Windows and macOS on Python 3.10 and 3.13. The [Windows smoke](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53101842099/artifacts/18386976424), [Apple silicon smoke](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53101842099/artifacts/18386835951) and [installed Windows preview](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53101842099/artifacts/18386058464) match this source. Publication was skipped.

The [main run](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53106867185) passed the same nine checks on attempt one. The focused offline suite passed 132 tests. On each host use a disposable paper home. Attempt a buy with a stop that rounds to zero and verify no cash or protection changes. Retry with a valid trigger. Reopen the wallet and verify one buy with its original stop. Repeat the refusal during stop repair and check the wallet remains readable.

## Previous archives through #1327

[Unsigned merge group 53083741437](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53083741437) matches the squash SHA. Save these original **outer** artifacts before 8 January 2027 at 03:43 UTC. Hash before extracting. Each inner archive needs its own manifest and installed executable check.

| Target | Artifact | Outer bytes | Outer SHA-256 |
| --- | --- | ---: | --- |
| Windows | [18379965084](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53083741437/artifacts/18379965084) | 34393859 | `746b841e8981b651b880ca7ac923f746fb1111d28e4ff3871e0aab9e54fa72e0` |
| Mac | [18379008411](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53083741437/artifacts/18379008411) | 37760769 | `ff7da27b30f4de1689002eaba8eb09000592e639be2ee10deafc07bcd78bff74` |

Both hosted native jobs passed the paper-only hard refusal. Both omitted the previous archive. The Windows installed preview passed 26 checks, closed its listener and showed live disabled. It also recorded HTTP 502 for the catalogue. Verify the warning and continued local use. Store availability and public wording remain unverified. The Mac needs its own browser run. The two smoke logs and Windows preview artifact passed download SHA-256 and CRC checks. The two application archives exceed this workspace's transfer limit. Verify their inner bytes on the hosts.

## Checks through #1327

The [protected queue run](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53083741443) passed all nine required checks on attempt one, including Windows and macOS on Python 3.10 and 3.13. The [Windows smoke](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53083741437/artifacts/18378887328), [Apple silicon smoke](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53083741437/artifacts/18378704512) and [installed Windows preview](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53083741437/artifacts/18379361319) match this source. Publication was skipped.

The [#1327 queue](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53078707134) passed on `a5e0a1ed0`. GitHub cancelled its Windows 3.10 push job when the documentation-only #1326 landed. The [replacement main run](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53088542791) passed all nine checks including both Windows versions.

The focused suite passed 110 tests. On each host, replay a paper exit in a disposable offline wallet holding five protected units. Use a close that rounds to zero after slippage. Expect no sale, no wallet change and the original stop still resting. Supply a usable close and confirm a single five-unit sale at the modeled price.

## Previous archives through #1325

[Unsigned merge group 53061606187](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53061606187) matches the squash SHA. Save these original **outer** artifacts before 8 January 2027 at 00:24 UTC. Hash before extracting. Each inner archive needs its own manifest and installed executable check.

| Target | Artifact | Outer bytes | Outer SHA-256 |
| --- | --- | ---: | --- |
| Windows | [18369992154](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53061606187/artifacts/18369992154) | 34393587 | `6e567cdf876b8f0e522f9109c0510ed7b33fe6334824c161bb04f63b42e3f3cb` |
| Mac | [18368748625](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53061606187/artifacts/18368748625) | 37761427 | `b297edda46dc6936d3ecd3dd5c1e15c26ea8b01fcf9e259602caeb8028ce1386` |

Both hosted native jobs passed the paper-only hard refusal. Both omitted the previous archive. The Windows installed preview passed 26 checks, closed its listener and showed live disabled. It also recorded HTTP 502 for the catalogue. Verify the warning and continued local use. Store availability and public wording remain unverified. The Mac needs its own browser run. The two smoke logs and Windows preview artifact passed download SHA-256 and CRC checks. The two application archives exceed this workspace's transfer limit. Verify their inner bytes on the hosts.

## Checks through #1325

The [protected queue run](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53061606030) passed all nine required checks on attempt one, including Windows and macOS on Python 3.10 and 3.13. The [Windows smoke](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53061606187/artifacts/18368669723), [Apple silicon smoke](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53061606187/artifacts/18368493977) and [installed Windows preview](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53061606187/artifacts/18369922380) match this source. Publication was skipped.

The separate [post-merge Windows Python 3.10 job](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53066019969/job/164322114155) failed after the hosted runner lost contact. Its log ends at 54%. The other eight required jobs passed. Keep that run recorded as incomplete for Windows 3.10. The protected queue and frozen smoke results above are separate.

The focused suite passed 104 tests. For native replay on each host, use disposable offline paper wallets. Hold five units with a stop and keep a second market protected. Try a six-unit exit and a positive exit below the smallest lot. Confirm each refusal leaves balances, fills and both stops unchanged. Sell exactly five and confirm one sale, a zero base balance and the second stop still in place.

## Previous archives through #1323

[Unsigned merge group 53035439359](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53035439359) matches the squash SHA. Save these original **outer** artifacts before 7 January 2027 at 20:45 UTC. Hash before extracting. Each inner archive needs its own manifest and installed executable check.

| Target | Artifact | Outer bytes | Outer SHA-256 |
| --- | --- | ---: | --- |
| Windows | [18358299700](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53035439359/artifacts/18358299700) | 34392980 | `fc67070d701ce01012677a8bb41f6aa4d630537454bc647940c1cf2491daacd0` |
| Mac | [18358758249](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53035439359/artifacts/18358758249) | 37762134 | `9883563362660e759fd67580f4fd53f9b7c82b0c6b1c3832579d8d7d6f414dcc` |

Both hosted native jobs passed the paper-only hard refusal. Both omitted the previous archive. The Windows installed preview passed 26 checks, closed its listener and showed live disabled. It also recorded HTTP 502 for the catalogue. Verify the warning and continued local use. Store availability and public wording remain unverified. The Mac needs its own browser run. The two smoke logs and Windows preview artifact passed download SHA-256 and CRC checks. The two application archives exceed this workspace's transfer limit. Verify their inner bytes on the hosts.

## Checks through #1323

The [protected queue run](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53035439371) passed all nine required checks on attempt one, including Windows and macOS on Python 3.10 and 3.13. The [Windows smoke](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53035439359/artifacts/18358821437), [Apple silicon smoke](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53035439359/artifacts/18358218051) and [installed Windows preview](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53035439359/artifacts/18359565549) match this source. Publication was skipped.

The focused suite passed 94 tests. Repeat on each host in a disposable offline home. Hold five units with a resting stop on a five-decimal lot market. Save the wallet. Try quantities of six, 5.000001 and 0.000001 separately on a crossing bar. Each check must report incomplete and leave the damaged bytes unchanged. Restore the original five-unit stop and check twice. Confirm one sale and a zero base balance. Keep a second market protected throughout.

## Previous archives through #1320

[Unsigned merge group 53005712908](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53005712908) matches the squash SHA. Save these original **outer** artifacts before 7 January 2027 at 17:11 UTC. Hash before extracting. Each inner archive needs its own manifest and installed executable check.

| Target | Artifact | Outer bytes | Outer SHA-256 |
| --- | --- | ---: | --- |
| Windows | [18346781417](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53005712908/artifacts/18346781417) | 34393227 | `015d64e9a9925ec15527849c3ec63379dd3b08fa989f394990f532066611480b` |
| Mac | [18346641928](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53005712908/artifacts/18346641928) | 37762872 | `24df6c48e004e32bdd5d8405c7cb5e411767dc6ba9ab104669089f01d07d6d10` |

Both hosted native jobs passed the paper-only hard refusal. Both omitted the previous archive. The Windows installed preview passed 26 checks, closed its listener and showed live disabled. It also recorded HTTP 502 for the catalogue. Verify the warning and continued local use. Store availability and public wording remain unverified. The Mac needs its own browser run. The two smoke logs and Windows preview artifact passed download SHA-256 and CRC checks. The two application archives exceed this workspace's transfer limit. Verify their inner bytes on the hosts.

## Checks through #1320

The [protected queue run](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53005712910) passed all nine required checks on attempt one, including Windows and macOS on Python 3.10 and 3.13. The [Windows smoke](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53005712908/artifacts/18346033391), [Apple silicon smoke](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53005712908/artifacts/18347191407) and [installed Windows preview](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/53005712908/artifacts/18346611696) match this source. Publication was skipped.

The focused suite passed 89 tests. In a disposable offline home, keep a known good copy of a wallet with a resting stop. Set its trigger to the string `Infinity` and run the scheduled paper check. Expect an incomplete check, unchanged wallet bytes and a normal exit at the other venue. Restore the copy and check twice. The original stop should settle exactly once.

## Previous archives through #1318

[Unsigned merge group 52991839761](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52991839761) matches the squash SHA. Save these original **outer** artifacts before 7 January 2027 at 15:37 UTC. Hash before extracting. Each inner archive needs its own manifest and installed executable check.

| Target | Artifact | Outer bytes | Outer SHA-256 |
| --- | --- | ---: | --- |
| Windows | [18341805129](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52991839761/artifacts/18341805129) | 34391898 | `026735cbfd04cb27ebdb647da9d13c0ac9b71a77235e5a40c058157c2373dd77` |
| Mac | [18339864688](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52991839761/artifacts/18339864688) | 37761538 | `7240a82a4b7f5dc8e1f4ac89e89797476d9496345cd3a3745cbc354493825616` |

Both hosted native jobs passed the paper-only hard refusal. Both omitted the previous archive. The Windows installed preview passed 26 checks, closed its listener and showed live disabled. It also recorded HTTP 502 for the catalogue. Verify the warning and continued local use. Store availability and public wording remain unverified. The Mac needs its own browser run. The two smoke logs and Windows preview artifact passed download SHA-256 and CRC checks. The two application archives exceed this workspace's transfer limit. Verify their inner bytes on the hosts.

## Checks through #1318

The [protected queue run](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52991839834) passed all nine required checks on attempt one, including Windows and macOS on Python 3.10 and 3.13. The [Windows smoke](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52991839761/artifacts/18340682438), [Apple silicon smoke](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52991839761/artifacts/18340238391) and [installed Windows preview](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52991839761/artifacts/18341036573) match this source. Publication was skipped.

The focused source suite passed 71 tests. Repeat the #1318 checks in disposable offline homes.

- Save the wallet containing a resting stop, then truncate the working copy. Confirm the affected check reports incomplete, leaves the damaged bytes intact and allows the other venue to exit. Restore the saved copy and confirm the original stop settles once.
- Truncate the separate rehearsal wallet. Confirm status and Pause return HTTP 503 without advancing the cursor. Restore its original bytes and confirm the same running driver advances without restarting the app.

## Previous archives through #1316

[Unsigned merge group 52975715870](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52975715870) matches the squash SHA. Save these original **outer** artifacts before 7 January 2027 at 13:47 UTC. Hash before extracting. Each inner archive needs its own manifest and installed executable check.

| Target | Artifact | Outer bytes | Outer SHA-256 |
| --- | --- | ---: | --- |
| Windows | [18334975634](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52975715870/artifacts/18334975634) | 34391933 | `b8c495819e59ca11edfbf496739cd0b5147867cb7a4c613285eb2a6590b21857` |
| Mac | [18334427690](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52975715870/artifacts/18334427690) | 37761056 | `94e210ad16ba36b460802a34365b9a3d3a07dfa49224067e2447dc01f6ccf908` |

Both hosted native jobs passed the paper-only hard refusal. Both omitted the previous archive. The Windows installed preview passed 26 checks, closed its listener and showed live disabled. It also recorded HTTP 502 for the catalogue. Verify the warning and continued local use. Store availability and public wording remain unverified. The Mac needs its own browser run. The two smoke logs and Windows preview artifact passed download SHA-256 and CRC checks. The two application archives exceed this workspace's transfer limit. Verify their inner bytes on the hosts.

## Checks through #1316

The [protected queue run](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52975715672) passed all nine required checks on attempt one, including Windows and macOS on Python 3.10 and 3.13. The [Windows smoke](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52975715870/artifacts/18333638097), [Apple silicon smoke](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52975715870/artifacts/18333433741) and [installed Windows preview](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52975715870/artifacts/18335031054) match this source. Publication was skipped.

The focused source suite passed 92 tests. Repeat the following in disposable offline paper homes.

- #1313. Damage one saved paper exit. Starting another run should identify the exit file problem and leave both config and arm counter unchanged. Repair the record and confirm the run can start.
- #1315. Stop a held run with a damaged exit on another market. Preserve the other record and verify that the held position still sells on its exit signal. Refuse a conflicting exit manager on the same market.
- #1316. Replay the HollaEx fixture buy after reopening the wallet. The receipt should show 0.2082 BTC bought and the stop should still protect 0.2079 BTC. Verify that the wallet bytes stay unchanged.

## Previous archives through #1312

[Unsigned merge group 52943532320](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52943532320) matches the squash SHA. Save these original **outer** artifacts before 7 January 2027 at 09:56 UTC. Hash before extracting. Each inner archive needs its own manifest and installed executable check.

| Target | Artifact | Outer bytes | Outer SHA-256 |
| --- | --- | ---: | --- |
| Windows | [18320592799](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52943532320/artifacts/18320592799) | 34390614 | `37050188124b4eec55aba397136a9f3635986cb4c049a2c115530db3b9e90e6c` |
| Mac | [18321575601](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52943532320/artifacts/18321575601) | 37758744 | `762d8334b931d2c0de4e1c6836abd0f066c38c4772772ce2ef9f77d825986009` |

Both hosted native jobs passed the paper-only hard refusal. Both omitted the previous archive. The Windows installed preview passed 26 checks, closed its listener and showed live disabled. It also recorded HTTP 502 for the catalogue. Verify the warning and continued local use. Store availability and public wording remain unverified. The Mac needs its own browser run. The two smoke logs and Windows preview artifact passed download SHA-256 and CRC checks. The two application archives exceed this workspace's transfer limit. Verify their inner bytes on the hosts.

## Checks through #1312

The [protected queue run](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52943532217) passed all nine required checks on attempt one, including Windows and macOS on Python 3.10 and 3.13. The [Windows smoke](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52943532320/artifacts/18319994082), [Apple silicon smoke](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52943532320/artifacts/18321280651) and [installed Windows preview](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52943532320/artifacts/18319799817) match this source. Publication was skipped.

Repeat these checks in a disposable offline paper home. The focused source suite passed 71 tests.

- #1311. Give one saved run an unknown mode. Starting another pair on that exchange should name the mode problem and leave the file unchanged. A different exchange should pass the mode check.
- #1312. With an unreadable paper commitment elsewhere, increasing a cap from 10% to 100% via Apply should return `over_reserved` without changing the saved run. Restore the original clean file and confirm the same revision applies. The capital panel can still show spare cash when a record is unreadable.

## Previous archives through #1309

[Unsigned merge group 52916801674](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52916801674) matches the squash SHA. Save these original **outer** artifacts before 7 January 2027 at 06:36 UTC. Hash before extracting. Each inner archive needs its own manifest and installed executable check.

| Target | Artifact | Outer bytes | Outer SHA-256 |
| --- | --- | ---: | --- |
| Windows | [18310341117](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52916801674/artifacts/18310341117) | 34390908 | `b47db558558ea0c34175245ef5344c2f9c953dffdd05d04ce2f6eed104c8b271` |
| Mac | [18309971786](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52916801674/artifacts/18309971786) | 37759058 | `0dfddeb4a9b97b5611c88f152f2d823a4d7590895c13f96435166591795e0d78` |

Both hosted native jobs passed the paper-only hard refusal. Both omitted the previous archive. The Windows installed preview passed 26 checks, closed its listener and showed live disabled. It also recorded HTTP 502 for the catalogue. Verify the warning and continued local use. Store availability and public wording remain unverified. The Mac needs its own browser run. The two smoke logs and Windows preview artifact passed download SHA-256 and CRC checks. The two application archives exceed this workspace's transfer limit. Verify their inner bytes on the hosts.

## Checks through #1309

The [protected queue run](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52916801671) passed all nine required checks on attempt one, including Windows and macOS on Python 3.10 and 3.13. The [Windows smoke](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52916801674/artifacts/18310156240), [Apple silicon smoke](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52916801674/artifacts/18309746897) and [installed Windows preview](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52916801674/artifacts/18310421325) match this source. Publication was skipped.

In a disposable paper home, replay the deeply nested journal fixture from #1309. Confirm that protected buys wait with a warning while exits, stop repair and the next exchange continue. Repair the journal and check that entries resume. The focused offline run passed 151 tests.

## Previous archives through #1307

[Unsigned merge group 52904913190](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52904913190) matches the squash SHA. Save these original **outer** artifacts before 7 January 2027 at 04:59 UTC. Hash before extracting. Each inner archive needs its own manifest and installed executable check.

| Target | Artifact | Outer bytes | Outer SHA-256 |
| --- | --- | ---: | --- |
| Windows | [18305855569](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52904913190/artifacts/18305855569) | 34389408 | `81efbbd2fc29655168960d97c7679786c9aed3f6576b174c609f1be323650b30` |
| Mac | [18304129811](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52904913190/artifacts/18304129811) | 37758336 | `20fcc0c82bca3b1ffbe6ce73030f4a58f71e313578a0cd710480a8c7bf073f0d` |

Both hosted native jobs passed the paper-only hard refusal. Both omitted the previous archive. The Windows installed preview passed 26 checks, closed its listener and showed live disabled. It also recorded HTTP 502 for the catalogue. Verify the warning and continued local use. Store availability and public wording remain unverified. The Mac needs its own browser run. The two smoke logs and Windows preview artifact passed download SHA-256 and CRC checks. The two application archives exceed this workspace's transfer limit. Verify their inner bytes on the hosts.

## Checks through #1307

The [protected queue run](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52904913182) passed all nine required checks on attempt one, including Windows and macOS on Python 3.10 and 3.13. The [Windows smoke](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52904913190/artifacts/18305840001), [Apple silicon smoke](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52904913190/artifacts/18304443788) and [installed Windows preview](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52904913190/artifacts/18305830626) match this source. Publication was skipped.

- #1304 and #1305. In disposable offline fixtures, check that a disarm leaves conflicting paper and live records intact in either order. A Stop receipt with damaged mode should show an unknown mode in both Operations columns.
- #1306 and #1307. With paper cash fully reserved, a second reservation should return 1 and preserve the saved configuration. Invalid balance input should return 2. The licence cache regression checks descriptor closure on every read, including failures.
- #1303 covers unreadable Coinbase stop triggers using fake orders. It supplies no live qualification evidence.

## Previous archives through #1301

[Unsigned merge group 52881597692](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52881597692) matches the squash SHA. Save these original **outer** artifacts before 7 January 2027 at 01:51 UTC. Hash before extracting. Each inner archive needs its own manifest and installed executable check.

| Target | Artifact | Outer bytes | Outer SHA-256 |
| --- | --- | ---: | --- |
| Windows | [18295123714](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52881597692/artifacts/18295123714) | 34389406 | `1a0d7251ae6b0d70695064bc8780233b45d183c5d74de49bd326a246194f9379` |
| Mac | [18295321386](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52881597692/artifacts/18295321386) | 37758682 | `cca0485a0a2d48c2adf0c2c8ef116db902de0d68df92715476039395d438524a` |

Both hosted native jobs passed the paper-only hard refusal. Both omitted the previous archive. The Windows installed preview passed 26 checks, closed its listener and showed live disabled. It also recorded HTTP 502 for the catalogue. Verify the warning and continued local use. Store availability and public wording remain unverified. The Mac needs its own browser run. The two smoke logs and Windows preview artifact passed download SHA-256 and CRC checks. The two application archives exceed this workspace's transfer limit. Verify their inner bytes on the hosts.

## Checks through #1301

The [queue suite](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52881597196) passed all nine required checks on attempt one, including Python 3.10 and 3.13 on both desktop targets. The [Windows smoke](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52881597692/artifacts/18295316415), [Mac smoke](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52881597692/artifacts/18293914826) and [installed preview](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52881597692/artifacts/18295178440) belong to that same source. The publication job was skipped.

- #1296, #1298 and #1299. Confirm the environment setting cannot grant live access. In an offline fixture with unreadable licence data, check that Doctor and redemption agree with the entry gate.
- #1300 and #1301. In a disposable home, date a scheduler failure ahead of the clock. Enable desktop notifications before the first poll. Observe the alert, acknowledge it and poll twice. Expect one notification and no 1970 date. After acknowledging a dated licence fault, simulate a new future write. Expect a fresh warning with the exact path `catalog/license-cache.json` and the paid entry hold. Once the clock catches up the dated occurrence may notify once.

## Previous archives through #1295

[Unsigned merge group 52803603883](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52803603883) matches the squash SHA. Save these original **outer** artifacts before 6 January 2027 at 17:35 UTC. Hash before extracting. Each inner archive needs its own manifest and installed executable check.

| Target | Artifact | Outer bytes | Outer SHA-256 |
| --- | --- | ---: | --- |
| Windows | [18261134600](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52803603883/artifacts/18261134600) | 34390240 | `b8103de5712ef277b553fed54d564adb29e36cc18cce623306c0726adb446efd` |
| Mac | [18262878272](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52803603883/artifacts/18262878272) | 37758074 | `ec7736665c5e400f93cdbc31564d67a5cdb251794606c179ee3e6a1c192f4f5d` |

Both hosted native jobs passed the paper-only hard refusal. Both omitted the previous archive. The Windows installed preview passed 26 checks, closed its listener and showed live disabled. It also recorded HTTP 502 for the catalogue. Verify the warning and continued local use. Store availability and public wording remain unverified. The Mac needs its own browser run. The two smoke logs and Windows preview artifact passed download SHA-256 and CRC checks. The two application archives exceed this workspace's transfer limit. Verify their inner bytes on the hosts.

## Checks through #1295

The [queue suite](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52803603544) passed all nine required checks. The [Windows](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52803603883/artifacts/18261953054) and [Apple silicon](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52803603883/artifacts/18262821794) smoke receipts and [installed Windows preview](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52803603883/artifacts/18261219382) all belong to this commit. The hosted jobs had no previous archive. The Mac browser and native scheduler trials still require separate evidence.

- #1294 kept installer version ordering and removed external filters for normalized versions. #1293 retained proof for an explicitly paid installation. In an offline fixture, remove the installed pack and its receipt after arming a copy. Revoke the fixture licence and require zero new purchases. Keep exits and stops available. The combined replay passed 955 checks.
- #1295 passed 415 focused tests. In disposable homes, compare the backup manifest to the archived hold. Require an empty agreement list, no saved journal extent and unchanged source bytes. After a simulated older restore and freeze release, require no stop cancellation or sale on the old agreement. Never test with an exchange connection.

## Earlier comparison through #1291

The [previous record](https://github.com/d4rkpr10r-Labs/krellbot/blob/4958a87c6f635aa7532929bd485b88c04ca70c27/docs/n1/reviews/beta4/qualification.md) identifies the earlier artifacts.

The three queue runs passed all nine required checks each. The resulting tree matched the combined local trial of 713 tests. Use only offline fixtures.

- [#1290](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52714897192) keeps the venue on hold when a restored live record has a damaged timestamp. Repair the timestamp and require comparison before resuming. A paper record must leave no live hold.
- [#1289](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52716130034) records a rejected catalogue update in Operations. Check with and without a verified fallback. Require no rejected payload in the journal, unchanged catalogue files and no rejection record for a timeout alone.
- [#1291](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52716790911) removes saved account agreements before installing the runs. Interrupt restore on a disposable copy before the freeze. Require no agreement from the source home. Test this in the isolated engine fixtures only.

Before #1295 an older installer could copy the saved agreement and allow a simulated stop cancellation and sale of five units after freeze release. Already issued archives can still contain agreements. Use the current restore path for those archives.

Keep the [#1284 artifacts](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52622410224) with their [original comparison record](https://github.com/d4rkpr10r-Labs/krellbot/blob/fe29f3ef0bf792e381faa91b6fb3ffbbe3422509/docs/n1/reviews/beta4/qualification.md) only.

## Replay a damaged purchase on a disposable paper home

Use a scheduled paper purchase with offline candles. Record its filled quantity, wallet balance and resting stop. Stop the process and copy the home. Keep the original untouched. In the copy, replace one byte of the purchase line with invalid UTF-8 (0xff). Supply an older candle and then the purchase bar again. Require an incomplete history warning and no second purchase credit. Restore just the original line, retaining the later records. On the next bar before another installment is due, projected ownership must equal the original quantity and the wallet. Repeat on another copy with the damaged line removed. Expect exactly one reconciliation in that case. Check the resting stop after each trial.

In a separate copy, truncate the last record inside its JSON. Append one healthy tick. The damaged fragment must remain visible as a skipped line, and the new tick must be readable on its own. An unverifiable saved journal must prevent restore agreement. Verify the cooldown still holds after a damaged close.

## What changed since the earlier comparison

[Queue CI for #1284](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52622410238) passed all nine required checks. #1283 separates the next record after an interrupted append. #1284 keeps stale paper candles from counting a pending purchase twice. The combined tree passed 79 focused tests. For the market comparison in #1281, check that the gap disappears at the first quote expiry. For #1282 and #1280, check the licence explanation for copies and verify that a mixed fixture reply leaves free packs out of paid storage. Use offline fixtures without activating a licence.

The [earlier #1260 archives](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52451923520) are comparison history. After [0690cb174](https://github.com/d4rkpr10r-Labs/krellbot/commit/0690cb17429459e6b8066ae9a7df5682ea0d6266), #1257 protected saved files against short writes, #1256 distinguished interrupted restores from refusals, and #1258 explained skipped paper buys. [#1259](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52451411542) distinguished rejected catalogue updates from outages. [#1260](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52451923537) captured committed observations during home export. Both protected groups landed with the expected parent and tree. See [earlier receipts](https://github.com/d4rkpr10r-Labs/krellbot/issues/918#issuecomment-7741136799).

On disposable homes, check that a paused crossover records a signal without a purchase. With a synthetic rejected catalogue, require a warning and only the previously verified list, if available. A locked observation database must leave the previous backup intact. Restore a separate successful export and confirm committed observations survive. The 502 in the hosted preview cannot establish the rejection case by itself.

The selected archives include #1261 and #1262 for escaped secret markers and nonregular wallet files. #1264 isolates corrupt wallet history, #1266 rejects unresolved wallet links in freeze reports and #1265 keeps damaged dates out of timed views. On a disposable copy, verify that the healthy venue retains its curve, an inaccessible wallet never reports zero buys as a success, and dated fills stay in order. Restore the original files and confirm recovery.

#1267 updated reporting. #1268 keeps scheduler startup and diagnostics working around damaged journal lines. Verify the last readable tick, an incomplete-history warning and no trading readiness until repair. This test does not establish OS registration.

[Queue CI for #1278](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52577432440) passed all nine required checks. Windows 3.10 and 3.13 each passed 21,793 tests with 105 skips. The [#1277 parent](https://github.com/d4rkpr10r-Labs/krellbot/commit/31164ade1ebf8375d01c482eabc882c9adfd9bce) passed 21,898 tests locally on Linux with two Windows-only skips. #1278 changed only STATUS.md. Keep those results with the [#1278 archives](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52577432411).

#1276 and #1277 protect wallet reporting. On a disposable home with USD and USDT fills, stop the app and replace one wallet with a directory. Check that Capital reports the unreadable wallet, exposure withholds its equity and the export contains `wallet_unreadable`. History must omit the unknown curve and keep the healthy currency. Repeat with a broken link where permitted. Restore the saved wallet and confirm the original fills and curves return.

[Earlier #1274 queue CI](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52536278139) passed all nine required checks. Windows 3.10 and 3.13 each passed 21,784 tests with 105 skips. The exact landed tree passed 21,889 tests locally on Linux with two Windows-only skips. The separate 397-test selection covered restore, wallet recovery, Apply, stop handling and Close. Neither suite qualifies an upgrade.

## Wallet and restore checks on disposable copies

Keep scheduling off. Start each trial from a stopped copy with a known paper position. Record the running revision, wallet hash, fill count and protective stop before changing anything. Preserve the original wallet outside the trial home.

- #1271 and #1272. Substitute a directory for the wallet. Size preview must withhold the buy size. Apply must refuse without changing the running revision or Outbox. Where links are supported without extra privileges, repeat with a link to a missing file. Restore the original wallet and confirm Apply works with the same position.
- #1274. With the wallet unavailable, run one offline tick. Require a failed check and a journal entry with `check_incomplete`. No starting cash may be recreated. **Stops cannot execute while the wallet is unavailable.** Restore the original bytes and repeat the last processed bar. Require the original stop and no second purchase. An absent wallet path can still signal first use. Do not test by deleting the wallet.
- #1269 and #1273. Preview a synthetic archive with a repeated manifest path. Separately, use two correctly hashed records named `packs/note.txt` and `packs/./note.txt`. Both previews must refuse with `archive_corrupt` before a fence or destination change. Confirm that a clean archive still restores on a separate empty target.

## Minimum change under evaluation

On #1336 the interrupted Start patch applies cleanly to local tree `ec9eb17715ef72ca324b9e96c102ccb718aa6915`, frontend `8f0f7b403f5f31b616512b0e647644a2dfec7ae6`. Neither hosted archive includes the experiment.

On #1334 the interrupted Start patch applies cleanly to local tree `32bfe747ce0860943a61d08ae69e9486d569f06d`, frontend `8f0f7b403f5f31b616512b0e647644a2dfec7ae6`. Neither hosted archive includes the experiment.

On #1332 the interrupted Start patch applies cleanly to local tree `d4c70612876976d49e83ecfd0a91b08a52896433`, frontend `8f0f7b403f5f31b616512b0e647644a2dfec7ae6`. Neither hosted archive includes the experiment.

On #1331 the interrupted Start patch applies cleanly to local tree `fff4bde65f60239d2615cf1b544c714ebd3573d6`, frontend `8f0f7b403f5f31b616512b0e647644a2dfec7ae6`. Neither hosted archive includes the experiment.

On #1329 the interrupted Start patch applies cleanly to local tree `ac1884e0a157feedd72435d5903479518245b5b5`, frontend `8f0f7b403f5f31b616512b0e647644a2dfec7ae6`. Neither hosted archive includes the experiment.

On the #1327 comparison pin the interrupted Start patch applies cleanly to local tree `bb1376997891ce3a9405331a144a6e74a9cdd9a1`, frontend `8f0f7b403f5f31b616512b0e647644a2dfec7ae6`. Both hosted archives exclude this experiment.

On #1325 the interrupted Start patch applies cleanly to local tree `56bb88b168f57bbb5004b67a93b73f3fa76d06be`, frontend `8f0f7b403f5f31b616512b0e647644a2dfec7ae6`. Neither hosted archive contains this experiment.

On #1323 the interrupted Start patch applies cleanly to local tree `821d700f35af1d2dfa9ff69d06540c50a922b335`, frontend `8f0f7b403f5f31b616512b0e647644a2dfec7ae6`. Neither hosted archive contains this experiment.

On #1320 the interrupted Start patch applies cleanly to local tree `47dd874ddf63356ba591364eec8d0554f4b2fc18`, frontend `8f0f7b403f5f31b616512b0e647644a2dfec7ae6`. The hosted archives exclude this experiment.

On #1318 the interrupted Start patch applies cleanly to local tree `db2e85125296e83f108803957963a6193c4802c9`, frontend `8f0f7b403f5f31b616512b0e647644a2dfec7ae6`. Neither hosted archive includes that experiment.

On #1316 the interrupted Start patch applies cleanly to local tree `1ed50c4aba6a8bedb25801d50a489d3c974ff572`, frontend `8f0f7b403f5f31b616512b0e647644a2dfec7ae6`. The hosted archives exclude this experiment.

On #1312 the interrupted Start patch applies cleanly to local tree `0e421325c4d3861c9e0d02b8fdb2fca12e2ed126`, frontend `8f0f7b403f5f31b616512b0e647644a2dfec7ae6`. Neither hosted archive includes that experiment.

On #1309 the interrupted Start patch applies cleanly to local tree `3c05b7b2411648ba1d97dc13cde058780d0037d9`, frontend `8f0f7b403f5f31b616512b0e647644a2dfec7ae6`. This local comparison has no hosted receipts.

On #1307 the interrupted Start patch applies cleanly to local tree `adf34db12147961b4c70533bf16f0331a5514167`, frontend `8f0f7b403f5f31b616512b0e647644a2dfec7ae6`. The hosted archives above exclude this experiment.

On #1301 the interrupted Start patch applies cleanly to local tree `2f324424925095107bfa510fa17168fb5c4e46e1`, frontend `a5a4a2f864bfef8fe2dafc32e914ed5f34453def`. This replay has no hosted receipts.

Applying just the interrupted Start experiment to #1295 produces local tree `bab9da5e5fbe1d0dc04718df807a5a275e1b3d9b`, frontend `4e18bec0d2420f8e683aae13c425a8c1bf264632`. This is a clean patch replay only. The previous #1284 comparison produced local tree `f3fa96af6043761a8e8449dfc6bddf5a0f7c795c`, frontend `fcde45b470d1176c40babd3ed6b4d5d277007324`. Only the market comparison and its expiry regression changed from the earlier frontend experiment. That earlier replay passed type checking, 247 onboarding tests and the frontend build. The earlier #1278 replay used tree `f1998a2185de5c779861e31d92c2097454797dba`. The original patch `fa5469eba8afa85f6a819b5686c060cf489c5bcd`, tree `95d2797a6278f706f7e78712cfb0ef37dadb4e1c`, changes the wizard, local persistence and two new test files. The workstation checks the selected paper revision and rechecks an empty status against the fleet. It saves the pending selection before dispatch. This tree has no hosted build. The final candidate requires a protected squash, fresh checks and both archives from the same resulting source. Do not combine old archives with new UI assets.

On the earlier comparison, the existing reload test required a second arm command and its refusal. That unmodified base passed all three recovery cases. The experiment timed out waiting for that command. Four new guarded Chromium cases on Kraken and Coinbase found exactly one request and one matching deployment via Check status or Start after reload. The existing test is intact. Retain the server refusal assertions in a separate deliberate duplicate scenario when changing the reload expectation. Keep the legacy client fixture decision in [Waiting on Joe](../../STATUS.md).

## Run on each host

Use a disposable standard user with no keys, no external network access during execution, a fresh profile and a directory containing spaces. Record OS build, architecture, browser, source SHA, outer and inner hashes, installed executable hash and UTC. Stop on any mismatch, security refusal or unexpected privilege prompt. Never override OS warnings. Keep test homes separate from all real data.

1. Check the original outer ZIP with PowerShell `Get-FileHash -Algorithm SHA256` or Mac `shasum -a 256`. Check the inner ZIP, its adjacent `.zip.json`, `native-install.json`, ZIP CRCs and embedded `_internal/krellbot-build.json`. Match source, OS, CPU, byte count, digest and unsigned status. Use the checked-out source matching the binary. Replace the angle brackets below with absolute paths and the pinned values. Use `windows` or `macos` as the platform.
2. Run the native verifier and separate previous-archive smoke below, using distinct empty directories outside the checkout. Verify beta.3 first. The hard-refusal probe is isolated, with no credentials or external access. Require paper-only refusal with no persisted live arm. Reject a skipped upgrade. Save logs and the native JSON receipt.
3. Follow [the two synthetic ticks, isolated metadata fixture and rehearsal](README.md#repeat-on-each-active-native-target). Launch the extracted executable with `workstation --port 0`. Record first launch, a lost Start reply and reload, a delayed empty status and a competing revision. Require the exact revision, no false success, no implicit resend and one deployment. Check missing metadata blocks entry. Preserve the single simulated fill and the independent rehearsal ledger. Record Welcome after a port change separately from wallet persistence. If needed, use Skip setup → Run without starting again.
4. From a separate verified beta.3 home retain a position, pause entries, record the resting stop, copy the stopped home and hash its journal, configuration and wallet. Upgrade by archive replacement. Verify pause, strategy, limits, balance, quantity, stop and settings. Replay the last bar with no second fill. On a synthetic stop crossing require one protective sale while paused and no duplicate on replay. Check rollback on a disposable copy, beta.3 re-arm and disarm, unchanged policy and roll-forward limit 2. Keep the v0.9.9 legacy refusal control separate. Save redacted before/after screenshots, hashes and any errors.
5. Verify automatic checks are off on a fresh manual setup. On a separate owner-controlled trial verify Task Scheduler or launchd registration, user, executable and home paths, cadence, actual execution with the app closed, last result, single entry after upgrade and removal. Keep network blocked. Record any data-fetch refusal separately from scheduler execution. Do not infer scheduling from a setup link or generated XML.

```text
python scripts/ci_verify_frozen_archive.py --platform <platform> --sha <commit> --archive "<inner.zip>" --manifest "<inner.zip.json>" --output "<receipts>/native.json"
python -X utf8 scripts/ci_smoke_frozen_paper.py --binary "<extracted-executable>" --home "<empty-home>" --workdir "<empty-scratch>" --pack "<checkout>/docs/example-pack.json" --previous-archive "<verified-beta.3.zip>" --log "<receipts>/upgrade.log" > "<receipts>/upgrade.stdout.txt"
```

Use cmd.exe on Windows or a standard shell on macOS. Require exit zero for each command. Keep the UTF-8 console transcript, stderr and child log separately. The child log alone omits the rollback baseline, upgrade result and final pass. Require the paper-only refusal, beta.3 baseline, successful rollback and roll-forward, MCP handshake and final pass. Reject skipped upgrades. Redact local paths before sharing.

## Installed browser check on Apple silicon

Use another empty trial home with live disabled and external networking blocked. Confirm arm64 with `uname -m` and inspect the installed executable with `file`. Retain the matching installed hash. Never clear quarantine. If macOS blocks launch, record the exact warning and stop.

The native archive verifier uses a copy and replacement on Mac. Its receipt does not verify the browser. Leave off `--browser-evidence` on Mac. At this revision the automated installed-preview helper expects ELF on every non-Windows host and uses Linux installation paths. Do the following independently on the actual installed Mac copy.

1. Start the workstation on port 0. Confirm the browser receives just the loopback address and the HTML app loads. Record macOS and browser versions. Keep tokens, cookies and full session URLs out of evidence.
2. On Welcome check focus on the introductory sentence, then Tab and Enter on the main action. Choose the dual moving average crossover starter. Reload before Start. Confirm the selected strategy survives. Use Back to strategies, select the starter again and start once. Confirm “Armed on paper, not checking automatically.” Verify the exact market and revision. Complete onboarding without enabling scheduling.
3. Check both paper and pack links on Home. Visit Run, Strategies, Packs and Settings and inspect the selected navigation state. In Run choose See every detail in Advanced, then Stop paper run. Verify the empty state and reload to confirm. Keep this trial separate from the position upgrade.
4. From More visit Research, Strategy studio, Operations and Deploy without provisioning. At narrow width focus Packs and press Enter. Retain screenshots showing selected tabs and readable controls. Record any script errors, HTTP failures and unexpected write routes. A failed catalogue request must be visible and must not remove verified cached content. Check the listener closes when the app exits.
5. Log the result as manual Mac evidence. Never copy Windows results. The interrupted Start, actual scheduler and previous-version trials remain separate.

## Decisions and boundaries

- Main still renders both Windows task declarations with UTF-8, the form previously rejected on Windows 11. Draft #857 at `73a1cf3972895840b0ced02932dd381e6ab1ea56` emits ASCII without a declared encoding. Offline comparison preserved hourly and 15-minute intervals. Its artifact 16597193247 returns 404. Joe needs a fresh matching package for the Windows fresh-home and archive-upgrade VM checks. Leave the draft held. Do not promise hourly checks or import the entire wizard scheduling change. A confirmed registration failure in the selected build needs a scoped fix and new bytes.
- Joe controls the distribution choice under [signing policy](../../../signing.md). Record unsigned warnings honestly. If signing is requested, verify Authenticode and timestamps on Windows and Developer ID, notarization, staple and Gatekeeper on Mac. Recheck final hashes and installation on the distributed bytes. Approval to sign and approval to publish are separate. Keep paper-only enforcement and all release gates.
- Keep #1252 K13, K14 downgrade evidence, site installer qualification and paid 1.0 work separate unless they change paper safety or behavior. A paper-only refusal cannot prove the K14 version fence. The internal K14 downgrade used the #1252 parent. Published archive evidence remains separate. M48 implementation remains paused.
