# Paper beta.4 verification

[Working handoff and inventory](https://github.com/d4rkpr10r-Labs/krellbot/issues/918#issuecomment-7722603461) · Preflight only. No candidate yet. Keep this reporting branch outside the release tree.

## Source and build

Protected squash [`025b068b2c0b468c085b4a73166b8f20d25d72ac`](https://github.com/d4rkpr10r-Labs/krellbot/commit/025b068b2c0b468c085b4a73166b8f20d25d72ac) landed with the reviewed tree. [#1157](https://github.com/d4rkpr10r-Labs/krellbot/pull/1157) is now `9975fd2d4547ce8cb0e7e8411606917dd8680c8a` on that parent. [Fresh CI](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49574853810) · [PR packages](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49574850310). The refreshed head contains one copy of the two-line change. Its local Linux frozen preview passed 79 Python and 16 Guided Run cases on the source tree. The packaged offline run recovered from an interrupted start, refused an entry without rules, filled on the second fixture and retained the position on restart. No candidate qualification yet.

1. After Joe's protected squash of #933, inspect its first parent and diff. The expected tree over beta.3 is `3efd4e29cc94045e369c389cad8490477a3856d6`. Reconcile intervening changes before refreshing #1157. Compare the one-commit diff of `7eb8cca03bfec0085a8c39c387bc7f7d6859bd54` with the refreshed diff by stable patch ID (`c3681efa88b431b368e66e6df626c812f40e0884`). Expect two insertions only in src/krellbot/cli.py and one refusal guard. Verify the nine required jobs on the new SHA, repeat the offline paths below and obtain fresh Hex review. Joe handles confirmation and queue.
2. Once both land, fetch main. Record the full commit and tree. If no other changes landed, the expected combined tree is `c0916e0a0960e5f8e9b78e747fdc89d4924ada86`. Check that PAPER_ONLY_RELEASE is True. A tree hash or temporary PR merge is insufficient as a build ID.
3. Before dispatch, verify the existing KRELLBOT_SIGN_RELEASE variable is absent or off with authorized read access. A 403 is unknown. True or 1 overrides a false input. Park dispatch if uncertain. Check KRELLBOT_RELEASE_BASE_URL and treat a placeholder as preflight-only. Use the existing release-frozen workflow_dispatch on main with sign_release=false. Ensure the run's head_sha matches the pin. Never push a release tag for this check. A v* tag push can publish automatically.
4. Download each krellbot-PLATFORM-ARCH artifact and retain its run URL and digest. Validate the **inner** ZIP against manifest-PLATFORM-ARCH.json and signing-status-PLATFORM-ARCH.json. Use Get-FileHash -Algorithm SHA256 on Windows, shasum -a 256 on macOS and sha256sum on Linux. Check byte count, architecture, ZIP integrity and embedded krellbot-build.json source_commit. Compare installed binary hashes to extracted binaries and the verifier receipt. Record OS security prompts without bypassing them. Do not substitute an outer artifact digest or a different rebuild.

## Archive receipts

[Published beta.3 controls](https://github.com/d4rkpr10r-Labs/krellbot/releases/tag/v1.0.0-beta.3) · All three ZIPs were rechecked against release notes and asset digests. CRC and embedded commit `19cf7caeca5fe41788a93a7069b1444061490a49` passed. Verify again at use.

| ZIP | Bytes | beta.3 SHA-256 |
| --- | ---: | --- |
| krellbot-windows-x86_64.zip | 32331424 | `8429264d65bc242d4895d342e98a68506875d9ba2e0e5a2d7e5bb23a7b7fc04d` |
| krellbot-macos-arm64.zip | 35184026 | `2731cc12959dacbc39ad060e287730eeaf2ebdcade8586b4a73aae44009a989a` |
| krellbot-linux-x86_64.zip | 33705362 | `1f50c3552a03eef457f1b98432f5e24740b1f5a7fa86dfd10edfe588f08089c9` |

| Candidate | Run / source / inner hash | Fresh / recovery / fill / restart | beta.3 upgrade / refusal |
| --- | --- | --- | --- |
| Windows x86-64 | pending | untested | untested |
| macOS arm64 | pending | untested | untested |
| Linux x86-64 | pending | untested | untested |

Linux combined **preview only** · local source `55bc5b88ede0ee9ad9e4398bb97f2738413a0d6b`, SHA-256 `7a170bae5ec619e3427e5ae54105ff8a3586c2f9c886f1f47cc6c2fd397febb6`. The installed preview recovered from an offline start, showed the fixture fill, retained state after restart and preserved a beta.3 install's data. This is separate from GitHub's #1157-only build.

## Repeat on each native machine

Use a fresh standard OS user, a clean browser profile, no credentials or keyring entries, no provider connectivity and loopback only. Set KRELLBOT_HOME to a unique empty directory per trial for every process. Use separate fresh and upgrade trials. Keep checks off. Extract the complete Windows ZIP to an empty folder, keeping _internal. On macOS use ditto -x -k and check the actual bundle layout. On Linux use the bundled installer under the disposable account. Launch the extracted or installed executable outside the source tree with `workstation --port 0` and open its printed loopback address.

1. Select Crypto strategies, Dual moving average, Kraken BTC/USD, 1h, 1,000 simulated USD. Disconnect the browser from loopback just before Start. Confirm the unknown outcome and restore connectivity. Check status first. Start again only after the UI confirms no run. Expect exactly one saved run, no automatic check, no position and no P&L.
2. With the same trial home and no cached instrument rules, run the packaged executable with `tick --venue kraken --offline-candles <absolute path to cross.csv>`. Expect an entry signal refused for missing instrument rules, zero quantity and no simulated buy. Verify both the journal and summary. Never run this in a real user home.
3. To supply synthetic metadata only, use the pinned source checkout's test environment with the same disposable home. Run this once between ticks. The existing fixture avoids a provider request and gives a fresh expiry. Never distribute the resulting cache as a real quote.

```python
import os
from pathlib import Path
from tests.test_instrument_rules_paper_btc import _KrakenBtcAssetPairsTransport
from krellbot.cli import _ensure_paper_instrument_rules
from krellbot.config import load_config

home = Path(os.environ["KRELLBOT_HOME"])
assert not (home / "run" / "instrument-rules.json").exists()
_ensure_paper_instrument_rules(home, load_config(home).armed,
                               transport=_KrakenBtcAssetPairsTransport())
```

4. Repeat the packaged tick using [next.csv](next.csv). Both [cross.csv](cross.csv) and next.csv contain 31 synthetic hourly bars, with disjoint timestamps. The preview showed 0.00248780 BTC, 750.10 USD remaining and −0.90 USD P&L. Check Guided and the Advanced ledger for two ticks and one fill. Historical data should show its age. Record the receipt and balance. Stop and restart with the same home and confirm the run and ledger persist without a duplicate fill.
5. Independently use Run → Advanced → Synthetic paper rehearsal → Start rehearsal. Observe a BUY and SELL on its own ledger, with the guided balance unchanged. This is the credential-free click-through demonstration. The preceding tick fixture is a diagnostic.
6. In the upgrade trial start with the verified beta.3 ZIP. Create and record a paper position, then stop the app and back up its isolated home. Switch to the candidate ZIP using a fresh extraction or the platform's bundled installer. Preserve the same home. Verify config, journal and wallet before startup, then compare the selected market, position, cash, fill count and Settings after restart. Save redacted screenshots and receipt hashes for both paths. Run the existing frozen paper smoke against the packaged binary for the hard live-arm refusal. No live order or credentials.

**Retained failure.** The beta.2 → beta.3 Linux control failed the existing previous-archive smoke during rollback after Settings saved schema 3. Beta.2 successfully re-armed where the helper expected legacy refusal. The v0.9.9 → Linux preview legacy check passed. Neither result qualifies beta.3 → candidate. Keep the helper and expectation unchanged and report its actual result separately from native upgrade observations. Hosted build smoke omits --previous-archive.

## Draft wording pending native and deployed-site checks

Krellbot beta.4 uses simulated funds only. Starting a strategy saves its setup. A market check can finish without a fill. To see a sample trade without keys, choose Run → Advanced → Synthetic paper rehearsal → Start rehearsal. It has its own balance. Run gives an immediate market reply priority when displaying whether new buys are paused. Paper tick diagnostics explain when missing or invalid instrument rules prevent a buy.

Compare the installed app, getting-started guide, deployed homepage, install instructions and download targets before publication. Record the observed versions and URLs. Leave hourly checks, website upgrades and live trading out of the claims. Live Kraken and Coinbase require separate qualification for public 1.0.
