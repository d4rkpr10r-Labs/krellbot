# Windows test timeouts on 16 December

These seven jobs hit the existing 35-minute limit. The runner logs showed
no pytest failure or error line before cancellation. The last reported
file identifies where output ended. It does not identify a failing test.
No cancelled job counts as passing. The counts below are log lines
containing a pytest node ID and PASSED, not a completed suite total.

| PR | Python | Job | Head | Pass lines | Last test file |
| --- | --- | --- | --- | ---: | --- |
| #1049 | 3.10 | [153351784846](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49777485632/job/153351784846) | `6d88d22f4ab75c114b47d07931d809524105d902` | 9,331 | `test_strategy_ownership_is_scoped_to_venue.py` |
| #1056 | 3.10 | [153350950312](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49777241091/job/153350950312) | `9d0e1b51c3e7f392cb45ce2d4fb79236ba7fa8e1` | 9,965 | `test_xt_spot_adapter_fakes.py` |
| #1059 | 3.13 | [153351038347](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49777265146/job/153351038347) | `02518d2b36c03ec0fabd7d7a8fa399fa840e352f` | 9,959 | `test_workstation_scheduler_launcher.py` |
| #1062 | 3.10 | [153351053048](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49777269841/job/153351053048) | `c3d327690b9335c594d11670bdbd9ca2b06afbf9` | 9,407 | `test_strategy_bundle_round_trip.py` |
| #1080 | 3.13 | [153354936465](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49778402856/job/153354936465) | `8029b9ff4697b2823a992e60e6a8a9c37c28b747` | 7,475 | `test_portfolio_equity_adds_up.py` |
| #1084 | 3.10 | [153351961037](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49777538110/job/153351961037) | `57f628407b591566b1a802b7c71a31bf61022c2d` | 7,725 | `test_release_copy_follows_the_live_flag.py` |
| #1124 | 3.10 | [153344306722](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49775314183/job/153344306722) | `792b97bc7ac996efa4946ebb9153bb4caad9ee1c` | 8,994 | `test_toobit_paper_arm.py` |

Windows 3.10 on #1056 printed 100% before cancellation. Teardown and job
success still require evidence. Keep all jobs and assertions intact.
Test any correction against identical synthetic inputs and inspect
exact-head checks after each substantive parent refresh.

## Matched Windows runs

Each row compares the previous successful revision on the same Python
version with the interrupted revision. Values are elapsed seconds based
on log timestamps, starting at the first common passed test. The first
pair ends at the thousandth common passed test. The second pair ends
at the last common passed test before interruption. These are progress
markers, not per-test timings.

| PR | Prior job | Common passes | First 1,000 prior / interrupted | Last common prior / interrupted |
| --- | --- | ---: | ---: | ---: |
| #1124 | [151711276165](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49306217322/job/151711276165) | 8,984 | 113 / 141 | 1504 / 2053 |
| #1056 | [151728496370](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49311079529/job/151728496370) | 9,955 | 105 / 131 | 1585 / 2058 |
| #1059 | [151728609530](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49311114263/job/151728609530) | 9,949 | 107 / 131 | 1500 / 2055 |
| #1062 | [151728653328](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49311124181/job/151728653328) | 9,397 | 114 / 141 | 1570 / 2048 |
| #1049 | [151728500793](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49311080294/job/151728500793) | 9,321 | 110 / 145 | 1482 / 2054 |
| #1084 | [151728389744](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49311048302/job/151728389744) | 7,717 | 113 / 142 | 1243 / 2051 |
| #1080 | [151728754641](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49311153457/job/151728754641) | 7,468 | 124 / 159 | 1198 / 2059 |

All seven were slower by the first 1,000 common passes. The logs support
a broad slowdown. They cannot isolate machine variability from code
changes. Do not infer that a test named in the last line caused it.
All seven PRs now have changed code or dependencies under fresh CI.
Keep each cancellation associated with its original head.

## Later cancellations

- #1151 at `f1780ab738437db57c9df55a6fd1645becdf01bd` reached 96% in
  [Windows 3.10](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49796749407/job/153418106944).
  The last pass was the previous-rewrites-the-policy rollback case in
  `test_upgrade_keeps_home_and_armed_runs.py`. The runner cancelled after
  35 minutes. No pytest failure appeared before cancellation. No rerun
  or timeout edit. [New CI](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49807936006) covers the separate
  interrupted-clock fix on `d6809315cea29cec980c33810dd8986e66f48b2b`.

At 14:07 UTC three further Windows 3.10 jobs ended after about 35 minutes. Each log ended in cancellation with no preceding pytest FAILED line. The last pass locates progress only. No reruns or gate changes.

- [#1078](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49807224166/job/153454423361) at `cc8362ed95aba1742aee0781a4682b2c4f3b8608` reached 92% in `test_spot_stop_variants.py`.
- [#1081](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49807242962/job/153454489362) at `9080e135a6b9df9afe139d608f36e0788e7504b8` reached 97% in `test_web_history_fetch_uses_tick_hosts_only.py`.
- [#1106](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49807395585/job/153455035541) at `48501d99fc87e1ff0fb59c14a4992fa3d1cc2a73` reached 81% in `test_research_allow_gaps_boolean.py`.

## Same-second journal regressions

Both interrupted jobs reached the 35-minute limit in Test. Neither printed a failed assertion. The two added tests passed by 12% in each run. The only changes from each previous head were those 51 added lines of regression coverage.

| PR and head | Interrupted job | Previous successful job | Seconds to matched test names, previous → current |
|---|---|---|---|
| #1130 `9f71f26bf67d18ae5c6ec09202f1ae2538c54b5d` | [Windows 3.10](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49890449980/job/153749711184), 9,927 passed, last line at 96% | [29m53s pytest](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49434124832/job/152166577455) | 266 → 370, 735 → 875, 1226 → 1448, 1734 → 2044 |
| #1132 `5f82e37ef935e207b3dad3db37427dab27a52962` | [Windows 3.13](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49890474788/job/153749803831), 9,269 passed, last line at 89% | [30m51s pytest](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49434148584/job/152166659969) | 285 → 326, 738 → 911, 1125 → 1394, 1657 → 2059 |

Times start at the first passing line. Match the test names at quarter points of the interrupted passing lines to the earlier log, ending at the last pass. The two new tests together accounted for under 0.4 seconds between consecutive passing lines on each runner. These are approximate log intervals, not isolated test timings. Delay grew across the suite. The data does not establish why. Neither interrupted revision is verified.

## Replay arithmetic

[#1137 Windows 3.10](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49899352719/job/153781617261) on `810ec387d5f959be6244ad2d56ac4d629c5d7cbf` exceeded 35 minutes. All three altered-prototype cases passed at 81%. The last passing line was in test_tick_candles.py at 95%. The interrupted summary recorded 9,818 passes and 50 skips. The [separate 12-case local basket preflight](https://github.com/d4rkpr10r-Labs/krellbot/pull/1137#issuecomment-7786006980) passed under the same altered defaults. Full Windows evidence remains incomplete.
