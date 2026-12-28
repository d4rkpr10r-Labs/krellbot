# F-03 and R-02 paired regression evidence

All three runs used Python 3.13.5, private temporary homes, a fake keyring and synthetic venues. No provider traffic or live accounts. These are local results.

| Checkout | Git commit | Tested src tree | Tests passed |
| --- | --- | --- | --- |
| #899 F-03 | `1acceef5f6225e4bf02247bf5f419477010292fc` | `39c5563ebe06c70d4ab67376938106c8304f3036` | 83 in 15.92 s |
| #907 R-02 | `5b294020d2ae270037ce3fb9167d7fac333ef20f` | `968295b1ad109a776f79af64cafc9a0b0f9a68f9` | 124 in 11.35 s |
| Local integration | `10f154fdf435b0b5e7affb352845fe6a3058d8ff` plus staged changes | `538f38b3220aad1c0083a971424c7190d0c994ea` | 198 in 42.78 s |

F-03 has the exact application tree from `19cf7ca`. It is an ancestor of R-02. The integration checkout carries the earlier R-02 revision `615aac25`, whose source tree and guarded assertions equal #907. Its sole staged application change was `paired_simulation.py` at blob `2eec3252ed3301ca4eea911c442ebb7e7ff4c801`. The integration checkout is a local rehearsal. Its [frozen tree](review-rehearsal.md) is 97e77681.

**ETH-USD.** Each 24-bar comparison returned 23 matches. Only index 10 differed, with `decision_differs` and `positions_differ`. The paper position went flat on a 3403.11 stop while replay stayed long. The input digest was `e00e985d04c754cff0296a3ba0570018e44c61d91761d0d88898b28c15e9ae93`. The SHA-256 of the compact JSON array of ordered timestamp, class, reason and the two positions was `e74e06ce0388b55a01d225a51865c9e714a37b5055bb4000420a5d8a3089e347` in all three.

**Frozen entry.** The authenticated runs read returned HTTP 200 in every case. The switch stayed engaged.

| Venue | #899 baseline arm and stored result | #907 and integration, each independently |
| --- | --- | --- |
| Kalshi | 200, one run, one order, one fill of 5 YES at 0.50, fee 0.0875, cash 7.4125 | 409 `kill_switch_engaged`, zero runs, orders and fills, null cash and intent |
| Polymarket | 200, one run, one order, one fill of 5 NO at 0.40, fee 0.06, cash 7.94 | 409 `kill_switch_engaged`, zero runs, orders and fills, null cash and intent |

The probe blob `040bd34a010eb0a1cf157555d8c9c8a8995b8c37` and the ETH assertion are unchanged. The test file changes from `a47582d49dbec9af18ad10fcce43db3028e6219f` to `93e50c3547ed33c9086d488053d0057cd7271a40` with the guard. Preserve the refusal assertions when rebasing after #899. The nine freeze cases also passed on both guarded trees, including restart, retained signals, reservation races and one settlement.

Use detached checkouts of the revisions in the table. Name them F-03, R-02 and joe/validation in a private scratch directory. For the last one use local snapshot f5c3d3a2 from the rehearsal bundle. Install the frozen Python development dependencies there. Run the following in Bash from the scratch directory.

```bash
set -eu
git -C F-03 merge-base --is-ancestor 1acceef5 5b294020
git -C F-03 diff --exit-code 615aac25 5b294020 -- src tests/test_n1_runs_sheet.py
git -C F-03 diff --name-status 1acceef5 5b294020 -- tests/test_n1_runs_sheet.py
base=$PWD
PY=$base/joe/validation/.venv/bin/python
export KRELLBOT_ENABLE_LIVE=0 PYTHONDONTWRITEBYTECODE=1 PYTHON_KEYRING_BACKEND=tests.fakes.fake_keyring.FakeKeyring
F=(tests/test_n1_runs_sheet.py tests/test_paper_vs_replay_attribution.py tests/test_prediction_market_workflow.py)
R=(tests/test_n1_runs_sheet.py $(git -C R-02 ls-tree -r --name-only 5b294020 tests | grep -E '^tests/test_(prediction.*|event_paper.*|entry_freeze_generation)\.py$'))
for tree in F-03 R-02 joe/validation; do
 cd "$base/$tree"
 echo "$tree"
 export PYTHONPATH="$PWD/src:$PWD:$PWD/tests"
 cases=("${R[@]}")
 if [ "$tree" = F-03 ]; then cases=("${F[@]}"); fi
 if [ "$tree" = joe/validation ]; then cases+=(tests/test_paper_vs_replay_attribution.py); fi
 nice -n 12 "$PY" -B - "${cases[@]}" <<'PY'
import os,subprocess,sys,tempfile
with tempfile.TemporaryDirectory() as work:
 os.environ.update(HOME=work,USERPROFILE=work,KRELLBOT_HOME=work,TMPDIR=work)
 subprocess.run([sys.executable,'-B','-m','pytest','-q','--tb=short','-p','no:cacheprovider',*sys.argv[1:]],check=True)
PY
done
```
