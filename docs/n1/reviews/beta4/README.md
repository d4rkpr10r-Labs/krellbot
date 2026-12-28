# Paper beta.4 verification

[Current evidence](https://github.com/d4rkpr10r-Labs/krellbot/issues/918#issuecomment-7741136799) · Paper-only preflight. No release authorization. Keep this reporting branch outside the release tree.

## Source and build

The protected squashes for #933, #1157 and #1158 landed. Use [run 49627667784](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49627667784) from [main `4d870245fbcc574eec16ff3a3da6964f5c866ed4`](https://github.com/d4rkpr10r-Labs/krellbot/commit/4d870245fbcc574eec16ff3a3da6964f5c866ed4), tree `0759a8f1903bff8f5811eec4a79fb196d817bc9b`. All three native jobs passed with signing off and publication skipped. They omitted the previous archive. Desktop acceptance now covers Windows x86-64 and Apple silicon. Preserve Linux receipts as historical evidence.

Download the linked artifact directly on each isolated native host. Do not rebuild or substitute another ZIP. Validate the **inner** ZIP against manifest-PLATFORM-ARCH.json and signing-status-PLATFORM-ARCH.json. Use Get-FileHash -Algorithm SHA256 on Windows, shasum -a 256 on macOS and sha256sum on Linux. Check byte count, architecture, ZIP integrity and embedded krellbot-build.json source_commit. Compare installed binary hashes to extracted binaries and the verifier receipt. Record OS security prompts without bypassing them. Do not substitute an outer artifact digest or a different rebuild.

## Archive receipts

[Published beta.3 controls](https://github.com/d4rkpr10r-Labs/krellbot/releases/tag/v1.0.0-beta.3) · All three ZIPs were rechecked against release notes and asset digests. CRC and embedded commit `19cf7caeca5fe41788a93a7069b1444061490a49` passed. Verify again at use.

| ZIP | Bytes | beta.3 SHA-256 |
| --- | ---: | --- |
| krellbot-windows-x86_64.zip | 32331424 | `8429264d65bc242d4895d342e98a68506875d9ba2e0e5a2d7e5bb23a7b7fc04d` |
| krellbot-macos-arm64.zip | 35184026 | `2731cc12959dacbc39ad060e287730eeaf2ebdcade8586b4a73aae44009a989a` |
| krellbot-linux-x86_64.zip | 33705362 | `1f50c3552a03eef457f1b98432f5e24740b1f5a7fa86dfd10edfe588f08089c9` |

| Candidate | Run / source / inner hash | Fresh / recovery / fill / restart | beta.3 upgrade / refusal |
| --- | --- | --- | --- |
| Windows x86-64 | [Artifact](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49627667784/artifacts/16920338716) · `22229d88a1e379eaa4c32667d2dc3830e53e620cdb053c636954161e62c89965` | Installed browser 26/26, full journey pending | pending |
| macOS arm64 | [Artifact](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49627667784/artifacts/16920888615) · `c23a7c967eeb78bc8b68721de878910916178591e60b1ec0b1e5e0e3f2f443f5` | Separate browser pass and journey pending | pending |
| Linux x86-64 | Historical only | Desktop paused | Desktop paused |

Linux combined **preview only** · local source `55bc5b88ede0ee9ad9e4398bb97f2738413a0d6b`, SHA-256 `7a170bae5ec619e3427e5ae54105ff8a3586c2f9c886f1f47cc6c2fd397febb6`. The installed preview recovered from an offline start, showed the fixture fill, retained state after restart and preserved a beta.3 install's data. This is separate from GitHub's #1157-only build.

## Repeat on each active native target

Run the Mac browser journey separately. The non-Windows executable check in the pinned browser helper expects ELF and rejects Mach-O. Leave it intact. Record native browser results separately.

Use a fresh standard OS user, a clean browser profile, no credentials or keyring entries, no provider connectivity and loopback only. Set KRELLBOT_HOME to a unique empty directory per trial for every process. Use separate fresh and upgrade trials. Keep checks off. Extract the complete Windows ZIP to an empty folder, keeping _internal. On macOS use ditto -x -k and check the actual bundle layout. Launch the extracted or installed executable outside the source tree with `workstation --port 0` and open its printed loopback address.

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

**Retained failure.** The beta.2 → beta.3 Linux control failed the existing previous-archive smoke during rollback after Settings saved schema 3. Beta.2 successfully re-armed where the helper expected legacy refusal. The v0.9.9 → Linux preview legacy check passed. Neither result qualifies the target upgrade. The landed #1158 helper identifies the previous ZIP by digest. Require v0.9.9 refusal, beta.3 re-arm and disarm, unchanged policy bytes and roll-forward limit 2. Unknown inputs must fail before launch.

## Draft wording pending native and deployed-site checks

Krellbot beta.4 uses simulated funds only. Starting a strategy saves its setup. A market check can finish without a fill. To see a sample trade without keys, choose Run → Advanced → Synthetic paper rehearsal → Start rehearsal. It has its own balance. Run gives an immediate market reply priority when displaying whether new buys are paused. Paper tick diagnostics explain when missing or invalid instrument rules prevent a buy.

Compare the installed app, getting-started guide, deployed homepage, install instructions and download targets before publication. Record the observed versions and URLs. Leave hourly checks, website upgrades and live trading out of the claims. Live Kraken and Coinbase require separate qualification for public 1.0.
