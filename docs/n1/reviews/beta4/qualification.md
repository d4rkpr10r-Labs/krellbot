# Paper beta.4 qualification record · 29 December 2026

**Hold publication.** The smallest existing two-host comparison is [main 0690cb17429459e6b8066ae9a7df5682ea0d6266](https://github.com/d4rkpr10r-Labs/krellbot/commit/0690cb17429459e6b8066ae9a7df5682ea0d6266), tree `60228d12dc13fa07f4664f29f784fcc13bec9501`. Keep the [December 16 pin and beta.3 checksums](README.md) as history. No source or artifact has been promoted. #1159 landed. Windows x86-64 and native Apple silicon are the desktop targets. Linux CI and server runtime continue.

## Select the bytes

[Unsigned merge group 52418719794](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52418719794) matches the squash SHA. Save these original **outer** artifacts before 5 January 2027 at 00:41 UTC. Hash before extracting. Each inner archive needs its own manifest and installed executable check.

| Target | Artifact | Outer bytes | Outer SHA-256 |
| --- | --- | ---: | --- |
| Windows | [18102680839](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52418719794/artifacts/18102680839) | 34367893 | `768279324e68120f18cadc6c7129a6af6a196b9abf86da9804413ae0382022fb` |
| Mac | [18100689076](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/52418719794/artifacts/18100689076) | 37736030 | `ac2d773576d38a7d683c2423aab5aead670d70f303b85b4234aba048421c5907` |

Both hosted native jobs passed the paper-only hard refusal. Both omitted the previous archive. The Windows installed preview passed 26 checks, closed its listener and showed live disabled. It also recorded HTTP 502 for the catalogue. Verify the warning and continued local use. Store availability and public wording remain unverified. The Mac needs its own browser run. The two smoke logs and Windows preview artifact passed download SHA-256 and CRC checks. The two application archives exceed this workspace's transfer limit. Verify their inner bytes on the hosts.

## Minimum change under evaluation

Use the main comparison plus only the interrupted paper Start repair. Local experiment `fa5469eba8afa85f6a819b5686c060cf489c5bcd`, tree `95d2797a6278f706f7e78712cfb0ef37dadb4e1c`, changes the wizard, local persistence and two new test files. The workstation checks the selected paper revision and rechecks an empty status against the fleet. It saves the pending selection before dispatch. This tree has no hosted build. The final candidate requires a protected squash, fresh checks and both archives from the same resulting source. Do not combine old archives with new UI assets.

The existing reload test requires a second arm command and its refusal. Main passed all three recovery cases. The experiment timed out waiting for that command. Four new guarded Chromium cases on Kraken and Coinbase found exactly one request and one matching deployment via Check status or Start after reload. The existing test is intact. Retain the server refusal assertions in a separate deliberate duplicate scenario when changing the reload expectation. Keep the legacy client fixture decision in [Waiting on Joe](../../STATUS.md).

## Run on each host

Use a disposable standard user with no keys, no external network access during execution, a fresh profile and a directory containing spaces. Record OS build, architecture, browser, source SHA, outer and inner hashes, installed executable hash and UTC. Stop on any mismatch, security refusal or unexpected privilege prompt. Never override OS warnings. Keep test homes separate from all real data.

1. Check the original outer ZIP with PowerShell `Get-FileHash -Algorithm SHA256` or Mac `shasum -a 256`. Check the inner ZIP, its adjacent `.zip.json`, `native-install.json`, ZIP CRCs and embedded `_internal/krellbot-build.json`. Match source, OS, CPU, byte count, digest and unsigned status. Use the checked-out source matching the binary. Replace the angle brackets below with absolute paths and the pinned values. Use `windows` or `macos` as the platform.
2. Run the native verifier and separate previous-archive smoke below, using distinct empty directories outside the checkout. Verify beta.3 first. The hard-refusal probe is isolated, with no credentials or external access. Require paper-only refusal with no persisted live arm. Reject a skipped upgrade. Save logs and the native JSON receipt.
3. Follow [the two synthetic ticks, isolated metadata fixture and rehearsal](README.md#repeat-on-each-active-native-target). Launch the extracted executable with `workstation --port 0`. Record first launch, a lost Start reply and reload, a delayed empty status and a competing revision. Require the exact revision, no false success, no implicit resend and one deployment. Check missing metadata blocks entry. Preserve the single simulated fill and the independent rehearsal ledger. Record Welcome after a port change separately from wallet persistence. If needed, use Skip setup → Run without starting again.
4. From a separate verified beta.3 home retain a position, pause entries, record the resting stop, copy the stopped home and hash its journal, configuration and wallet. Upgrade by archive replacement. Verify pause, strategy, limits, balance, quantity, stop and settings. Replay the last bar with no second fill. On a synthetic stop crossing require one protective sale while paused and no duplicate on replay. Check rollback on a disposable copy, beta.3 re-arm and disarm, unchanged policy and roll-forward limit 2. Keep the v0.9.9 legacy refusal control separate. Save redacted before/after screenshots, hashes and any errors.
5. Verify automatic checks are off on a fresh manual setup. On a separate owner-controlled trial verify Task Scheduler or launchd registration, user, executable and home paths, cadence, actual execution with the app closed, last result, single entry after upgrade and removal. Keep network blocked. Record any data-fetch refusal separately from scheduler execution. Do not infer scheduling from a setup link or generated XML.

```text
python scripts/ci_verify_frozen_archive.py --platform <platform> --sha <commit> --archive "<inner.zip>" --manifest "<inner.zip.json>" --output "<receipts>/native.json"
python scripts/ci_smoke_frozen_paper.py --binary "<extracted-executable>" --home "<empty-home>" --workdir "<empty-scratch>" --pack "<checkout>/docs/example-pack.json" --previous-archive "<verified-beta.3.zip>" --log "<receipts>/upgrade.log"
```

## Decisions and boundaries

- Main still renders both Windows task declarations with UTF-8, the form previously rejected on Windows 11. Draft #857 at `73a1cf3972895840b0ced02932dd381e6ab1ea56` emits ASCII without a declared encoding. Offline comparison preserved hourly and 15-minute intervals. Its artifact 16597193247 returns 404. Joe needs a fresh matching package for the Windows fresh-home and archive-upgrade VM checks. Leave the draft held. Do not promise hourly checks or import the entire wizard scheduling change. A confirmed registration failure in the selected build needs a scoped fix and new bytes.
- Joe controls the distribution choice under [signing policy](../../../signing.md). Record unsigned warnings honestly. If signing is requested, verify Authenticode and timestamps on Windows and Developer ID, notarization, staple and Gatekeeper on Mac. Recheck final hashes and installation on the distributed bytes. Approval to sign and approval to publish are separate. Keep paper-only enforcement and all release gates.
- Keep #1252 K13, K14 downgrade evidence, site installer qualification and paid 1.0 work separate unless they change paper safety or behavior. A paper-only refusal cannot prove the K14 version fence. Re-select its pre-K14 archive against the actual parent. M48 implementation remains paused.
