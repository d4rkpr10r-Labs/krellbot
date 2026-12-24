# Appendix A review across 257 open PRs

Main remains at `19cf7cae`. The [review order](../reviews/README.md) and [107 primary items](../TRACEABILITY.md) distinguish proposed changes from landed work. Only the unchanged [paper-only release boundary](../PAPER_BOUNDARY.md) is marked met. All other rows still require reviewed integration and verification on the revisions that land.

The [current rehearsal](review-rehearsal.md#recording-account-and-inspection-corrections) extends the review to 257 open PRs. The [latest checks](review-rehearsal.md#mark-compatibility-and-trace-work) retain all three navigation failures and the corrected mark receipts. Fixed-host medians, required reviews, approved provider measurements and the human studies remain outstanding.

The [test inventory](suites-c063d0cf.json) records 2,328 Python tests in 228 modules, 718 UI tests in 133 files and 75 Chromium tests in 41 files. They all passed on the local `c063d0cf` rehearsal. This selection covers the changed test files in that rehearsal. It does not represent the entire repository suite or a user study.

Each Python name below expands to `tests/test_NAME.py`. Each browser name expands to `frontend/e2e/NAME.spec.ts`. The same files are present in the [current handoff](review-rehearsal.md#current-workstation-handoff).

| Dimension | Python examples | Browser example | Review focus or remaining evidence |
| --- | --- | --- | --- |
| Local paper access | `pinned_starter_runs`, `guided_spot` | `pinned-paper-start` | Collect first-use results from the separate C-09 cohort. |
| Pack distribution | `pack_distribution_formats`, `unique_pack_fields`, `experiment_transfer` | `experiment-transfer` | Verify local lint, digest checks and draft-only imports on the reviewed revision. |
| Spot validation | `experiment_causality`, `research_resampling`, `bayesian_sweep`, `ordered_trial_workers` | `bayesian-study` | Measure worker performance separately from deterministic output. |
| Spot strategy execution | `recurring_spot_orders`, `scaled_spot_orders`, `limit_schedule`, `tradingview` | `forward-fields` | Review lifecycle, timeout and skip receipts with both startup forms. |
| Paper microstructure | `depth_constrained_fills`, `spot_queue_consumption`, `spot_intrabar_detail` | `maker-replay` | Bar-only data cannot establish executable depth. |
| Visual diagnosis | `decision_markers`, `synchronized_modes`, `revision_comparison` | `paper-comparison` | Use the C-11 study for actual comparison time and accuracy. |
| Binary execution evidence | `prediction_exact_replay`, `prediction_divergence`, `event_replay_history`, `prediction_queue` | `prediction-replay-history` | Keep unmatched decisions and missing size distinct from agreement. |
| PM discovery and cadence | `prediction_market_search`, `observation_scheduler`, `book_age_trial`, `stream_worker` | `watch-recording` | Real provider ages and data rights remain unresolved. |
| Risk and portfolio | `freeze_entry_paths`, `paper_global_loss`, `event_family_risk`, `paper_exposure_pools` | `entry-freeze` | Review the shared writer race on #1075 and retain the newer freeze. |
| Forecast validity | `forecast_split`, `forecast_scores`, `forecast_registry` | `forecast-coverage-preview` | Require actual registered outcomes before any performance claim. |
| Access to both markets | `btc_events`, `cross_venue_candidates`, `joint_pack` | `joint-study` | Keep candidate matching subject to rule review and joint studies research-only. |
| Funded operations | `paper_release_evidence` | `live-section-follows-release-flag` | Keep the existing paper-only boundary. Simulation confers no live qualification. |
| Speed | `benchmark_stages`, `history_navigation`, `tape_conformance` | `ns20-100k-rows` | An idle fixed host must meet both median targets, p95 and all four hashes. |

## What changed after the 402 files ran

The archive includes the earlier rehearsal as an ancestor of `a58cb493`. The [full path list](suites-c063d0cf.json) identifies every subsequent change to that local tree. The [runner cleanup](review-rehearsal.md#clean-handoff) and [freeze review](review-rehearsal.md#freeze-review) have separate results. Do not add the overlapping test counts. The [timing populations](local-comparisons.md) and [earlier observations](acceptance-f74e605b.md) remain attached to the revisions actually measured.

## Combined verification through 1153

The integrated `f3ad0bdc` checkout passed the original Appendix E
selection. The [wider selection](workstation-suites-f3ad0bdc.json) records the tested revision
for each suite. The Python run used its predecessor ab2b099e. The
complete Python source and test trees match byte for byte. All UI tests
in this selection ran on f3ad0bdc. The wider set retains the earlier
selection and includes every changed Python test module, Vitest file
and Chromium specification compared with main. The two
selections overlap.

| Selection | Python | UI unit tests | Chromium |
| --- | ---: | ---: | ---: |
| Original Appendix E | 335 | — | 7 |
| Wider product checks | 2,925 in 255 files | 832 in 151 files | 78 in 43 files |

Each suite ran in a separate local home with live access disabled.
The browser checks used one worker. No failures or skipped cases were
reported. The [navigation miss](navigation-ab2b099e.json) remains
recorded on ab2b099e. None of these automated checks counts as a participant.
