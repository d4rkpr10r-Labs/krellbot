# Exact-head offline fixture checks after the owner choices

These runs used disposable homes and fixture data, not venue calls, fixed-host measurements, or real participants. Bench/study rows belong to the listed heads only. Repeat on the next integrated head.

| Scope | Revision | Command (from its pinned checkout) | Result |
| --- | --- | --- | --- |
| #933 GuidedWatch | `905ccff4c2caeccf14325bd76870c0030701b63f` | `cd frontend && npm run test:unit -- --run src/features/run-guided/GuidedRun.pauseNewBuys.test.tsx` | 16 passed; verbose focused run separately verified both stale-label directions |
| F-02 #900 | `5197a53aec1db6ea4d348ba6f0ef2153fecb31a3` | `pytest -q tests/test_research_benchmark.py tests/test_m2_ci_frontend_job.py` | 22 passed |
| P-02 #927 | `1fc394b97a7214ea951dcaa645b185e1372c632f` | `pytest -q tests/test_research_hot_paths.py tests/test_benchmark_stages.py` | 16 passed |
| P-04 #962 | `b96660e239df1ea3e629b557e063771b8a88b908` | `pytest -q tests/test_history_navigation.py tests/test_research_benchmark.py` | 15 passed |
| X-07 #963 | `e45cc1dedb3a059e50f59ae516634ee0688b31c3` | `pytest -q tests/test_benchmark_stages.py tests/test_research_benchmark.py` | 20 passed |
| D-06/D-10 #1120 | `00db975c2f94dffa3379bc24aa71bd34dd42f303` | `pytest -p no:cacheprovider -q tests/test_book_age_trial.py tests/test_observation_measurements.py tests/test_stream_snapshots.py tests/test_stream_worker.py tests/test_observation_capture.py tests/test_observation_scheduler.py tests/test_spot_observation_worker.py` and synthetic `bench.book_age` | 80 passed; on disconnect all four synthetic providers fell back to REST, no configuration selection applied |
| C-11 #1129 | `ba9a8dae982d7a59c8f91a3be9a757f0d8211694` | `pytest -p no:cacheprovider -q tests/test_study_history.py` | 20 passed, including synthetic native history for all six forms |

| C-09 #1003 | `3a42dbae22ff07ec5825be3465e664731c48e8d9` | `pytest -p no:cacheprovider -q tests/test_comprehension_study.py tests/test_guided_event_wait.py tests/test_guided_spot.py` | 23 passed |
| C-11 #1014 | `8f481286b88a7edf97f3dd7ab4370d501868f047` | `pytest -p no:cacheprovider -q tests/test_competitive_trial.py tests/test_comprehension_study.py` | 25 passed |

Python commands ran inside offline audit wrappers after frozen dependency setup (3.13.5 for F/P/X; 3.12.16 for D and C). Test counts may overlap across branches. Synthetic latency is not provider evidence; none of this qualifies either venue for 1.0.

## Canonical X-07e synthetic dry run

At [#1123](https://github.com/d4rkpr10r-Labs/krellbot/pull/1123) head `d35af302d92e7067e38212d6db58dc69ade3ff27`, the offline `python -m bench.walk_forward <new-output>` run passed all six pinned digests. Both populations ran 4,096 trials and recorded 41,024 fills each, with 16 out-of-sample windows. Report SHA-256 `65f70c96a8886c08fedf4cb109e5600f171dd4255294bbd12927e3df745ccf80`. This is synthetic shared-host evidence, not fixed-host qualification.
