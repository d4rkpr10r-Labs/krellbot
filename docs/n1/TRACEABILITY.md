# n+1 traceability

[The binding plan](PLAN.md) defines every acceptance test. All parent items stay open until the full gate passes. Foundations supports all rows. A child PR alone never closes a parent. See [status](STATUS.md) and the [deferred ledger](DEFERRED.md).

29 December 2026, 07:17 UTC · [main 69bd3c991](https://github.com/d4rkpr10r-Labs/krellbot/commit/69bd3c991f6d8cbbedbb00d9f2ac6c19262b6b96) · 261 PRs opened · 237 landed on main · 12 in review · 2 drafts · 10 closed unmerged. All 14 open n+1 heads have passing results for the nine CI jobs. The #1154 rollup retains an [earlier frontend failure](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49300951132/job/151692793302) alongside the [later pass](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49440954516/job/152189950365). That instruction draft remains with Joe. The snapshot uses the exact heads below. Landings establish delivery, and the Appendix A gates retain their independent evidence requirements.

## Appendix A · Delta

| Dimension | Lanes | Status |
| --- | --- | --- |
| Local paper access | C, F | Open |
| Pack distribution | T, Q, X | Open |
| Spot validation | X | Open |
| Spot strategy execution | T, C | Open |
| Paper microstructure | M, E | Open |
| Visual diagnosis | V | Open |
| Binary execution evidence | E | Open |
| PM discovery and cadence | D, C, O | Open |
| Risk and portfolio | R, O | Open |
| Forecast validity | S | Open |
| Access to both markets | Q | Open |
| Funded operations | F · preserve M46 gate | [Checked revisions](PAPER_BOUNDARY.md) |
| Speed | P | Open |

## Roadmap

| ID | Outcome | Lanes | Status |
| --- | --- | --- | --- |
| 0A | Entry freeze | R, O | Open |
| 0B | Capability and labels | C, T | Open |
| 1A | Spot divergence | V, M, P | Open |
| 1B | Exact event replay | E | Open |
| 1C | Guided examples and study | C | Open |
| 2A | Watchlists and recording | D, O, P | Open |
| 2B | Portable verification | X, M | Open |
| 2C | Forecasts and risk | S, R | Open |
| 3 | Cross-market study | Q | Open |

## Wave 0: trust, clarity, harness (start every unblocked item at once)

| ID | Title | Depends | Status | Evidence |
| --- | --- | --- | --- | --- |
| F-01 | n+1 control files | none | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L197) · [#896](https://github.com/d4rkpr10r-Labs/krellbot/pull/896) · [F-01a #1118](https://github.com/d4rkpr10r-Labs/krellbot/pull/1118) · [F-01b #1154](https://github.com/d4rkpr10r-Labs/krellbot/pull/1154) |
| F-02 | Benchmark harness | none | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L198) · [#900](https://github.com/d4rkpr10r-Labs/krellbot/pull/900) · [F-02a #933](https://github.com/d4rkpr10r-Labs/krellbot/pull/933) ([landed](https://github.com/d4rkpr10r-Labs/krellbot/commit/025b068b2c0b468c085b4a73166b8f20d25d72ac)) · [F-02b #1119](https://github.com/d4rkpr10r-Labs/krellbot/pull/1119) |
| F-03 | Runs-sheet regression fixtures | none | Closed unmerged | [Acceptance](PLAN.md#L199) · [#899](https://github.com/d4rkpr10r-Labs/krellbot/pull/899) |
| F-04 | PR template and status script | F-01 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L200) · [#903](https://github.com/d4rkpr10r-Labs/krellbot/pull/903) · [F-04a #1040](https://github.com/d4rkpr10r-Labs/krellbot/pull/1040) · [F-04b #1054](https://github.com/d4rkpr10r-Labs/krellbot/pull/1054) · [F-04c #1087](https://github.com/d4rkpr10r-Labs/krellbot/pull/1087) · [F-04d #1122](https://github.com/d4rkpr10r-Labs/krellbot/pull/1122) |
| R-01 | Authoritative freeze gate | F-01 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L201) · [#897](https://github.com/d4rkpr10r-Labs/krellbot/pull/897) |
| R-02 | Freeze in prediction paths | R-01, F-03 | Closed unmerged | [Acceptance](PLAN.md#L202) · [#907](https://github.com/d4rkpr10r-Labs/krellbot/pull/907) |
| R-03 | Freeze everywhere | R-02 | Closed unmerged | [Acceptance](PLAN.md#L203) · [#910](https://github.com/d4rkpr10r-Labs/krellbot/pull/910) |
| R-04 | Freeze UI | R-03 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L204) · [#914](https://github.com/d4rkpr10r-Labs/krellbot/pull/914) · [R-04a #1075](https://github.com/d4rkpr10r-Labs/krellbot/pull/1075) |
| R-05 | No orphaned positions | R-03 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L205) · [#915](https://github.com/d4rkpr10r-Labs/krellbot/pull/915) · [R-05a #1107](https://github.com/d4rkpr10r-Labs/krellbot/pull/1107) · [R-05b #1110](https://github.com/d4rkpr10r-Labs/krellbot/pull/1110) · [R-05c #1117](https://github.com/d4rkpr10r-Labs/krellbot/pull/1117) |
| C-01 | Capability registry | F-01 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L206) · [#904](https://github.com/d4rkpr10r-Labs/krellbot/pull/904) |
| C-02 | Start explains the contract | C-01 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L207) · [#911](https://github.com/d4rkpr10r-Labs/krellbot/pull/911) · [#1163](https://github.com/d4rkpr10r-Labs/krellbot/pull/1163) (restart) · [Unresolved Start after reload](STATUS.md#paper-beta4) · [C-02a #1163](https://github.com/d4rkpr10r-Labs/krellbot/pull/1163) |
| C-03 | Truthful labels | none | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L208) · [#898](https://github.com/d4rkpr10r-Labs/krellbot/pull/898) |
| C-04 | PM freshness display | C-01 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L209) · [#913](https://github.com/d4rkpr10r-Labs/krellbot/pull/913) · [C-04a #1080](https://github.com/d4rkpr10r-Labs/krellbot/pull/1080) |
| E-05 | Kalshi fee revalidation | none | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L210) · [#901](https://github.com/d4rkpr10r-Labs/krellbot/pull/901) |
| X-04 | Complete projections | none | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L211) · [#905](https://github.com/d4rkpr10r-Labs/krellbot/pull/905) |
| T-01 | Pack v1.1 schema | F-01 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L212) · [#909](https://github.com/d4rkpr10r-Labs/krellbot/pull/909) |
| M-02 | Fill-model registry | F-01 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L213) · [#912](https://github.com/d4rkpr10r-Labs/krellbot/pull/912) |
| D-01 | Cross-page market search | none | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L214) · [#908](https://github.com/d4rkpr10r-Labs/krellbot/pull/908) |
| O-01 | Outbound notifications | none | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L215) · [#902](https://github.com/d4rkpr10r-Labs/krellbot/pull/902) · [O-01a #1042](https://github.com/d4rkpr10r-Labs/krellbot/pull/1042) |
| P-01 | Stage instrumentation | F-02 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L216) · [#906](https://github.com/d4rkpr10r-Labs/krellbot/pull/906) |

## Wave 1: explain every decision

| ID | Title | Depends | Status | Evidence |
| --- | --- | --- | --- | --- |
| V-01 | Full-interval divergence | F-01 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L222) · [#916](https://github.com/d4rkpr10r-Labs/krellbot/pull/916) |
| V-02 | Attribution categories | V-01 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L223) · [#919](https://github.com/d4rkpr10r-Labs/krellbot/pull/919) |
| V-03 | Evidence on future ticks | V-02 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L224) · [#923](https://github.com/d4rkpr10r-Labs/krellbot/pull/923) |
| V-04 | Run → Why different? | V-02 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L225) · [#931](https://github.com/d4rkpr10r-Labs/krellbot/pull/931) |
| V-05 | Decision markers | V-02 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L226) · [#938](https://github.com/d4rkpr10r-Labs/krellbot/pull/938) · [V-05a #952](https://github.com/d4rkpr10r-Labs/krellbot/pull/952) · [V-05b #1153](https://github.com/d4rkpr10r-Labs/krellbot/pull/1153) |
| V-06 | Rerun the other rule | V-04, M-06 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L227) · [#959](https://github.com/d4rkpr10r-Labs/krellbot/pull/959) |
| V-07 | Synchronized modes | V-05 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L228) · [#965](https://github.com/d4rkpr10r-Labs/krellbot/pull/965) · [V-07a #976](https://github.com/d4rkpr10r-Labs/krellbot/pull/976) · [V-07b #981](https://github.com/d4rkpr10r-Labs/krellbot/pull/981) |
| V-08 | Research visuals | V-05 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L229) · [V-08a #974](https://github.com/d4rkpr10r-Labs/krellbot/pull/974) · [#991](https://github.com/d4rkpr10r-Labs/krellbot/pull/991) |
| V-09 | Batch compare | V-08, X-04 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L230) · [#997](https://github.com/d4rkpr10r-Labs/krellbot/pull/997) |
| V-10 | Rejected-decision inspector | V-05 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L231) · [#1006](https://github.com/d4rkpr10r-Labs/krellbot/pull/1006) · [V-10a #1041](https://github.com/d4rkpr10r-Labs/krellbot/pull/1041) · [V-10b #1084](https://github.com/d4rkpr10r-Labs/krellbot/pull/1084) · [V-10c #1113](https://github.com/d4rkpr10r-Labs/krellbot/pull/1113) · [V-10d #1128](https://github.com/d4rkpr10r-Labs/krellbot/pull/1128) · [V-10e #1130](https://github.com/d4rkpr10r-Labs/krellbot/pull/1130) · [V-10f #1139](https://github.com/d4rkpr10r-Labs/krellbot/pull/1139) |
| E-01 | Replay this pack | R-02 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L232) · [#917](https://github.com/d4rkpr10r-Labs/krellbot/pull/917) |
| E-02 | Named hash domains | E-01 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L233) · [#922](https://github.com/d4rkpr10r-Labs/krellbot/pull/922) · [E-02a #1126](https://github.com/d4rkpr10r-Labs/krellbot/pull/1126) · [E-02b #1127](https://github.com/d4rkpr10r-Labs/krellbot/pull/1127) |
| E-03 | Replay refusal matrix | E-01 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L234) · [#924](https://github.com/d4rkpr10r-Labs/krellbot/pull/924) · [E-03b #1088](https://github.com/d4rkpr10r-Labs/krellbot/pull/1088) · [E-03c #1141](https://github.com/d4rkpr10r-Labs/krellbot/pull/1141) · [E-03d #1145](https://github.com/d4rkpr10r-Labs/krellbot/pull/1145) · [E-03e #1147](https://github.com/d4rkpr10r-Labs/krellbot/pull/1147) |
| E-04 | Event Why different? | E-02, V-02 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L235) · [#934](https://github.com/d4rkpr10r-Labs/krellbot/pull/934) · [E-04b #940](https://github.com/d4rkpr10r-Labs/krellbot/pull/940) |
| C-05 | Plain-language pack summary | C-01 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L236) · [#943](https://github.com/d4rkpr10r-Labs/krellbot/pull/943) · [C-05a #1103](https://github.com/d4rkpr10r-Labs/krellbot/pull/1103) · [C-05b #1106](https://github.com/d4rkpr10r-Labs/krellbot/pull/1106) · [C-05c #1108](https://github.com/d4rkpr10r-Labs/krellbot/pull/1108) · [C-05d #1114](https://github.com/d4rkpr10r-Labs/krellbot/pull/1114) · [C-05e #1148](https://github.com/d4rkpr10r-Labs/krellbot/pull/1148) |
| C-06 | Guided example: spot stop | V-04, C-02, M-06 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L237) · [#972](https://github.com/d4rkpr10r-Labs/krellbot/pull/972) |
| C-07 | Guided example: event wait | E-04, C-04 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L238) · [#992](https://github.com/d4rkpr10r-Labs/krellbot/pull/992) |
| C-08 | Pinned starter runs | C-06 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L239) · [#986](https://github.com/d4rkpr10r-Labs/krellbot/pull/986) · [C-08a #1061](https://github.com/d4rkpr10r-Labs/krellbot/pull/1061) · [C-08b #1096](https://github.com/d4rkpr10r-Labs/krellbot/pull/1096) · [C-08d #1098](https://github.com/d4rkpr10r-Labs/krellbot/pull/1098) · [C-08c #1099](https://github.com/d4rkpr10r-Labs/krellbot/pull/1099) |
| C-09 | Comprehension kit | C-06, C-07 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L240) · [#1003](https://github.com/d4rkpr10r-Labs/krellbot/pull/1003) · [C-09a #1038](https://github.com/d4rkpr10r-Labs/krellbot/pull/1038) |
| T-02 | Recurring DCA engine | T-01 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L241) · [#925](https://github.com/d4rkpr10r-Labs/krellbot/pull/925) |
| M-06 | Selectable stop models | M-02 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L242) · [#920](https://github.com/d4rkpr10r-Labs/krellbot/pull/920) |
| M-04a | Bar-level sensitivity | M-02 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L243) · [#926](https://github.com/d4rkpr10r-Labs/krellbot/pull/926) |
| R-06 | Unified exposure | R-03 | Closed unmerged | [Acceptance](PLAN.md#L244) · [#921](https://github.com/d4rkpr10r-Labs/krellbot/pull/921) |

## Wave 2: evidence a second person can verify

| ID | Title | Depends | Status | Evidence |
| --- | --- | --- | --- | --- |
| D-02 | Saved watchlists | D-01 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L250) · [#930](https://github.com/d4rkpr10r-Labs/krellbot/pull/930) |
| D-03 | Observation capture service | D-02, R-02, C-01, E-01 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L251) · [#936](https://github.com/d4rkpr10r-Labs/krellbot/pull/936) · [D-03a #1069](https://github.com/d4rkpr10r-Labs/krellbot/pull/1069) · [D-03b #1076](https://github.com/d4rkpr10r-Labs/krellbot/pull/1076) · [D-03c #1077](https://github.com/d4rkpr10r-Labs/krellbot/pull/1077) |
| D-04 | Budgeted scheduler | D-03 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L252) · [#944](https://github.com/d4rkpr10r-Labs/krellbot/pull/944) |
| D-05 | Fault injection | D-04 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L253) · [#951](https://github.com/d4rkpr10r-Labs/krellbot/pull/951) · [D-05a #1146](https://github.com/d4rkpr10r-Labs/krellbot/pull/1146) |
| D-09 | Data window preview | D-03 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L254) · [#1012](https://github.com/d4rkpr10r-Labs/krellbot/pull/1012) |
| E-07 | Larger recordings | D-03 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L255) · [#968](https://github.com/d4rkpr10r-Labs/krellbot/pull/968) · [E-07b #1025](https://github.com/d4rkpr10r-Labs/krellbot/pull/1025) · [E-07c #1050](https://github.com/d4rkpr10r-Labs/krellbot/pull/1050) · [E-07d #1104](https://github.com/d4rkpr10r-Labs/krellbot/pull/1104) |
| X-01 | Experiment manifest | V-02, E-02 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L256) · [#964](https://github.com/d4rkpr10r-Labs/krellbot/pull/964) |
| X-02 | Ordered verifier | X-01 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L257) · [#971](https://github.com/d4rkpr10r-Labs/krellbot/pull/971) · [X-02a #1142](https://github.com/d4rkpr10r-Labs/krellbot/pull/1142) |
| X-03 | Safe import | X-01 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L258) · [#975](https://github.com/d4rkpr10r-Labs/krellbot/pull/975) · [X-03a #1149](https://github.com/d4rkpr10r-Labs/krellbot/pull/1149) |
| X-05 | Change-the-past checks | X-02 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L259) · [#980](https://github.com/d4rkpr10r-Labs/krellbot/pull/980) |
| X-10 | Experiment UI | X-02, X-03 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L260) · [#988](https://github.com/d4rkpr10r-Labs/krellbot/pull/988) · [X-10b #1063](https://github.com/d4rkpr10r-Labs/krellbot/pull/1063) · [X-10c #1083](https://github.com/d4rkpr10r-Labs/krellbot/pull/1083) |
| S-01 | Forecast registry | R-02 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L261) · [#956](https://github.com/d4rkpr10r-Labs/krellbot/pull/956) |
| R-07 | Event-family risk | R-06 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L262) · [#929](https://github.com/d4rkpr10r-Labs/krellbot/pull/929) · [R-07a #939](https://github.com/d4rkpr10r-Labs/krellbot/pull/939) |
| S-02 | Grouped purged split | S-01, R-07 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L263) · [#960](https://github.com/d4rkpr10r-Labs/krellbot/pull/960) |
| S-03 | Scoring engine | S-02, D-03 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L264) · [#969](https://github.com/d4rkpr10r-Labs/krellbot/pull/969) |
| S-04 | Forecast panel | S-03 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L265) · [#983](https://github.com/d4rkpr10r-Labs/krellbot/pull/983) |
| R-08 | Protections suite | R-06 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L266) · [#941](https://github.com/d4rkpr10r-Labs/krellbot/pull/941) · [R-08b #1030](https://github.com/d4rkpr10r-Labs/krellbot/pull/1030) · [R-08c #1043](https://github.com/d4rkpr10r-Labs/krellbot/pull/1043) |
| R-09 | Global loss and stale marks | R-06, R-03 | Closed unmerged | [Acceptance](PLAN.md#L267) · [#950](https://github.com/d4rkpr10r-Labs/krellbot/pull/950) · [R-09a #1058](https://github.com/d4rkpr10r-Labs/krellbot/pull/1058) |
| R-11 | Pause, stop and freeze semantics | R-03 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L268) · [#958](https://github.com/d4rkpr10r-Labs/krellbot/pull/958) · [R-11a #1091](https://github.com/d4rkpr10r-Labs/krellbot/pull/1091) · [R-11b #1134](https://github.com/d4rkpr10r-Labs/krellbot/pull/1134) |
| R-12 | Observed-price marks | R-09 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L269) · [#967](https://github.com/d4rkpr10r-Labs/krellbot/pull/967) · [R-12a #1065](https://github.com/d4rkpr10r-Labs/krellbot/pull/1065) · [R-12b #1151](https://github.com/d4rkpr10r-Labs/krellbot/pull/1151) |
| R-10 | Risk dashboard | R-07, R-08, R-09 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L270) · [#978](https://github.com/d4rkpr10r-Labs/krellbot/pull/978) · [R-10a #1048](https://github.com/d4rkpr10r-Labs/krellbot/pull/1048) · [R-10b #1079](https://github.com/d4rkpr10r-Labs/krellbot/pull/1079) · [R-10c #1082](https://github.com/d4rkpr10r-Labs/krellbot/pull/1082) |
| M-01 | Spot book recorder | D-03 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L271) · [#937](https://github.com/d4rkpr10r-Labs/krellbot/pull/937) · [M-01b #942](https://github.com/d4rkpr10r-Labs/krellbot/pull/942) · [M-01c #946](https://github.com/d4rkpr10r-Labs/krellbot/pull/946) · [M-01d #1132](https://github.com/d4rkpr10r-Labs/krellbot/pull/1132) |
| M-03 | Depth-constrained fills | M-01, M-02 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L272) · [#953](https://github.com/d4rkpr10r-Labs/krellbot/pull/953) · [M-03b #1055](https://github.com/d4rkpr10r-Labs/krellbot/pull/1055) |
| M-05 | Intrabar detail | M-02 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L273) · [#932](https://github.com/d4rkpr10r-Labs/krellbot/pull/932) |
| M-07 | Spot queue and liquidity consumption | M-03 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L274) · [#955](https://github.com/d4rkpr10r-Labs/krellbot/pull/955) · [M-07a #1150](https://github.com/d4rkpr10r-Labs/krellbot/pull/1150) |
| P-02 | Profile and fix | P-01 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L275) · [#927](https://github.com/d4rkpr10r-Labs/krellbot/pull/927) |
| P-03 | Correctness fingerprint | P-01 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L276) · [#928](https://github.com/d4rkpr10r-Labs/krellbot/pull/928) |

## Wave 3: breadth and the cross-market differentiator

| ID | Title | Depends | Status | Evidence |
| --- | --- | --- | --- | --- |
| T-03 | Grid ladder engine | T-01, M-02 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L282) · [#945](https://github.com/d4rkpr10r-Labs/krellbot/pull/945) · [T-03b #949](https://github.com/d4rkpr10r-Labs/krellbot/pull/949) · [T-03c #1056](https://github.com/d4rkpr10r-Labs/krellbot/pull/1056) · [T-03d #1062](https://github.com/d4rkpr10r-Labs/krellbot/pull/1062) |
| T-04 | Scaled entries and exits | T-02 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L283) · [#935](https://github.com/d4rkpr10r-Labs/krellbot/pull/935) |
| T-05 | Basket rebalancing | T-01, R-06 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L284) · [#961](https://github.com/d4rkpr10r-Labs/krellbot/pull/961) · [T-05b #966](https://github.com/d4rkpr10r-Labs/krellbot/pull/966) · [T-05c #1057](https://github.com/d4rkpr10r-Labs/krellbot/pull/1057) |
| T-06 | Shorts and perpetuals (paper) | T-01, R-06, C-01 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L285) · [#973](https://github.com/d4rkpr10r-Labs/krellbot/pull/973) · [T-06b #977](https://github.com/d4rkpr10r-Labs/krellbot/pull/977) · [T-06c #1059](https://github.com/d4rkpr10r-Labs/krellbot/pull/1059) · [T-06a #1137](https://github.com/d4rkpr10r-Labs/krellbot/pull/1137) |
| T-07 | Inbound TradingView to paper | T-01, R-03 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L286) · [#985](https://github.com/d4rkpr10r-Labs/krellbot/pull/985) · [T-07b #989](https://github.com/d4rkpr10r-Labs/krellbot/pull/989) |
| T-08 | Order-lifecycle executor | M-03 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L287) · [#996](https://github.com/d4rkpr10r-Labs/krellbot/pull/996) · [T-08b #1001](https://github.com/d4rkpr10r-Labs/krellbot/pull/1001) · [T-08c #1064](https://github.com/d4rkpr10r-Labs/krellbot/pull/1064) · [T-08d #1070](https://github.com/d4rkpr10r-Labs/krellbot/pull/1070) |
| T-09 | Pair and venue breadth | C-01 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L288) · [#1009](https://github.com/d4rkpr10r-Labs/krellbot/pull/1009) · [T-09b #1024](https://github.com/d4rkpr10r-Labs/krellbot/pull/1024) · [T-09c #1034](https://github.com/d4rkpr10r-Labs/krellbot/pull/1034) · [T-09d #1035](https://github.com/d4rkpr10r-Labs/krellbot/pull/1035) · [T-09e #1037](https://github.com/d4rkpr10r-Labs/krellbot/pull/1037) |
| T-11 | Limit orders and time exits | T-01, M-02 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L289) · [#957](https://github.com/d4rkpr10r-Labs/krellbot/pull/957) |
| T-10 | Relabel to real behaviors | T-02, T-03, T-04, T-05 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L290) · [#1036](https://github.com/d4rkpr10r-Labs/krellbot/pull/1036) · [T-10b #1047](https://github.com/d4rkpr10r-Labs/krellbot/pull/1047) · [T-10c #1073](https://github.com/d4rkpr10r-Labs/krellbot/pull/1073) · [T-10d #1078](https://github.com/d4rkpr10r-Labs/krellbot/pull/1078) · [T-10e #1081](https://github.com/d4rkpr10r-Labs/krellbot/pull/1081) · [T-10f #1089](https://github.com/d4rkpr10r-Labs/krellbot/pull/1089) · [T-10g #1095](https://github.com/d4rkpr10r-Labs/krellbot/pull/1095) · [T-10h #1097](https://github.com/d4rkpr10r-Labs/krellbot/pull/1097) · [T-10i #1102](https://github.com/d4rkpr10r-Labs/krellbot/pull/1102) · [T-10j #1133](https://github.com/d4rkpr10r-Labs/krellbot/pull/1133) |
| M-04 | Book-level sensitivity | M-04a, M-03, X-07 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L291) · [#1007](https://github.com/d4rkpr10r-Labs/krellbot/pull/1007) · [M-04b #1072](https://github.com/d4rkpr10r-Labs/krellbot/pull/1072) |
| E-06 | PM queue scenarios | E-03 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L292) · [#947](https://github.com/d4rkpr10r-Labs/krellbot/pull/947) |
| D-06 | Streaming adapters | D-05, P-01 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L293) · [#1000](https://github.com/d4rkpr10r-Labs/krellbot/pull/1000) · [D-06b #1005](https://github.com/d4rkpr10r-Labs/krellbot/pull/1005) · [D-06c #1008](https://github.com/d4rkpr10r-Labs/krellbot/pull/1008) · [D-06d #1100](https://github.com/d4rkpr10r-Labs/krellbot/pull/1100) · [D-06e #1105](https://github.com/d4rkpr10r-Labs/krellbot/pull/1105) · [D-06f #1116](https://github.com/d4rkpr10r-Labs/krellbot/pull/1116) |
| D-07 | Discovery feed | D-02 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L294) · [#1017](https://github.com/d4rkpr10r-Labs/krellbot/pull/1017) · [D-07a #1022](https://github.com/d4rkpr10r-Labs/krellbot/pull/1022) · [D-07b #1068](https://github.com/d4rkpr10r-Labs/krellbot/pull/1068) · [D-07c #1138](https://github.com/d4rkpr10r-Labs/krellbot/pull/1138) |
| D-08 | Wallet research | D-07 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L295) · [#1028](https://github.com/d4rkpr10r-Labs/krellbot/pull/1028) · [D-08a #1033](https://github.com/d4rkpr10r-Labs/krellbot/pull/1033) · [D-08b #1045](https://github.com/d4rkpr10r-Labs/krellbot/pull/1045) · [D-08c #1144](https://github.com/d4rkpr10r-Labs/krellbot/pull/1144) |
| D-10 | Provider measurement report | D-06 | In review | [Acceptance](PLAN.md#L296) · [#1015](https://github.com/d4rkpr10r-Labs/krellbot/pull/1015) · [D-10a #1120](https://github.com/d4rkpr10r-Labs/krellbot/pull/1120) |
| X-06 | Statistical tools | X-04 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L297) · [#970](https://github.com/d4rkpr10r-Labs/krellbot/pull/970) · [X-06a #1066](https://github.com/d4rkpr10r-Labs/krellbot/pull/1066) · [X-06b #1143](https://github.com/d4rkpr10r-Labs/krellbot/pull/1143) |
| X-07 | Parallel research | P-02 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L298) · [#963](https://github.com/d4rkpr10r-Labs/krellbot/pull/963) · [X-07b #979](https://github.com/d4rkpr10r-Labs/krellbot/pull/979) · [X-07c #982](https://github.com/d4rkpr10r-Labs/krellbot/pull/982) · [X-07d #1023](https://github.com/d4rkpr10r-Labs/krellbot/pull/1023) · [X-07e #1123](https://github.com/d4rkpr10r-Labs/krellbot/pull/1123) · [X-07f #1136](https://github.com/d4rkpr10r-Labs/krellbot/pull/1136) |
| X-08 | Smarter optimizer | X-07 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L299) · [#994](https://github.com/d4rkpr10r-Labs/krellbot/pull/994) · [X-08a #1067](https://github.com/d4rkpr10r-Labs/krellbot/pull/1067) |
| X-09 | Portfolio research breadth | X-07 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L300) · [#1004](https://github.com/d4rkpr10r-Labs/krellbot/pull/1004) · [X-09b #1026](https://github.com/d4rkpr10r-Labs/krellbot/pull/1026) · [X-09c #1039](https://github.com/d4rkpr10r-Labs/krellbot/pull/1039) |
| S-05 | Historical forecast import | S-03 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L301) · [#984](https://github.com/d4rkpr10r-Labs/krellbot/pull/984) · [S-05a #1018](https://github.com/d4rkpr10r-Labs/krellbot/pull/1018) |
| S-06 | Edge-claim gate | S-04 | Closed unmerged | [Acceptance](PLAN.md#L302) · [#987](https://github.com/d4rkpr10r-Labs/krellbot/pull/987) · [S-06a #1031](https://github.com/d4rkpr10r-Labs/krellbot/pull/1031) · [S-06b #1071](https://github.com/d4rkpr10r-Labs/krellbot/pull/1071) · [S-06c #1086](https://github.com/d4rkpr10r-Labs/krellbot/pull/1086) |
| Q-01 | BTC event family | S-02, D-03 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L303) · [#999](https://github.com/d4rkpr10r-Labs/krellbot/pull/999) |
| Q-02 | Frozen cross-market study | Q-01, S-03, X-02 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L304) · [#1011](https://github.com/d4rkpr10r-Labs/krellbot/pull/1011) · [Q-02a #1074](https://github.com/d4rkpr10r-Labs/krellbot/pull/1074) |
| Q-03 | Rule-mapping review | D-01 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L305) · [#993](https://github.com/d4rkpr10r-Labs/krellbot/pull/993) |
| Q-04 | Paired simulation | Q-03, E-03 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L306) · [#1016](https://github.com/d4rkpr10r-Labs/krellbot/pull/1016) · [Q-04e #1125](https://github.com/d4rkpr10r-Labs/krellbot/pull/1125) · [Q-04f #1140](https://github.com/d4rkpr10r-Labs/krellbot/pull/1140) |
| Q-05 | Joint strategy pack v3 | Q-02, T-01 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L307) · [#1013](https://github.com/d4rkpr10r-Labs/krellbot/pull/1013) · [Q-05b #1029](https://github.com/d4rkpr10r-Labs/krellbot/pull/1029) |
| Q-06 | Study export | Q-02, X-01 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L308) · [#1021](https://github.com/d4rkpr10r-Labs/krellbot/pull/1021) · [Q-06b #1032](https://github.com/d4rkpr10r-Labs/krellbot/pull/1032) · [Q-06c #1046](https://github.com/d4rkpr10r-Labs/krellbot/pull/1046) · [Q-06d #1053](https://github.com/d4rkpr10r-Labs/krellbot/pull/1053) · [Q-06e #1090](https://github.com/d4rkpr10r-Labs/krellbot/pull/1090) · [Q-06f #1092](https://github.com/d4rkpr10r-Labs/krellbot/pull/1092) · [Q-06g #1093](https://github.com/d4rkpr10r-Labs/krellbot/pull/1093) · [Q-06h #1094](https://github.com/d4rkpr10r-Labs/krellbot/pull/1094) · [Q-06i #1135](https://github.com/d4rkpr10r-Labs/krellbot/pull/1135) |
| Q-07 | Cross-venue candidate matching | Q-03 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L309) · [#1020](https://github.com/d4rkpr10r-Labs/krellbot/pull/1020) · [Q-07a #1027](https://github.com/d4rkpr10r-Labs/krellbot/pull/1027) · [Q-07b #1044](https://github.com/d4rkpr10r-Labs/krellbot/pull/1044) · [Q-07c #1109](https://github.com/d4rkpr10r-Labs/krellbot/pull/1109) · [Q-07d #1115](https://github.com/d4rkpr10r-Labs/krellbot/pull/1115) |
| C-10 | Plain English to draft pack | C-05 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L310) · [#998](https://github.com/d4rkpr10r-Labs/krellbot/pull/998) |
| C-11 | Competitive trial kit | C-09 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L311) · [#1014](https://github.com/d4rkpr10r-Labs/krellbot/pull/1014) · [C-11a #1121](https://github.com/d4rkpr10r-Labs/krellbot/pull/1121) · [C-11b #1124](https://github.com/d4rkpr10r-Labs/krellbot/pull/1124) · [C-11c #1129](https://github.com/d4rkpr10r-Labs/krellbot/pull/1129) · [C-11d #1131](https://github.com/d4rkpr10r-Labs/krellbot/pull/1131) · [C-11e #1155](https://github.com/d4rkpr10r-Labs/krellbot/pull/1155) · [C-11f #1156](https://github.com/d4rkpr10r-Labs/krellbot/pull/1156) |
| O-02 | Operations view | C-04 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L312) · [#990](https://github.com/d4rkpr10r-Labs/krellbot/pull/990) · [O-02a #1049](https://github.com/d4rkpr10r-Labs/krellbot/pull/1049) · [O-02b #1085](https://github.com/d4rkpr10r-Labs/krellbot/pull/1085) |
| O-04 | MCP coverage | D-02, S-03, X-02, V-04 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L313) · [#1002](https://github.com/d4rkpr10r-Labs/krellbot/pull/1002) · [O-04a #1010](https://github.com/d4rkpr10r-Labs/krellbot/pull/1010) · [O-04b #1051](https://github.com/d4rkpr10r-Labs/krellbot/pull/1051) |
| C-12 | Model forecast source | S-01, C-10 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L314) · [#1019](https://github.com/d4rkpr10r-Labs/krellbot/pull/1019) |
| O-03 | Safe remote status | O-01, R-03 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L315) · [#995](https://github.com/d4rkpr10r-Labs/krellbot/pull/995) |
| P-06 | Cross-engine conformance tape | P-03 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L316) · [#948](https://github.com/d4rkpr10r-Labs/krellbot/pull/948) · [P-06a #1101](https://github.com/d4rkpr10r-Labs/krellbot/pull/1101) · [P-06b #1111](https://github.com/d4rkpr10r-Labs/krellbot/pull/1111) |
| P-04 | Large-history UI | P-02 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L317) · [#962](https://github.com/d4rkpr10r-Labs/krellbot/pull/962) · [P-04a #1060](https://github.com/d4rkpr10r-Labs/krellbot/pull/1060) · [P-04b #1112](https://github.com/d4rkpr10r-Labs/krellbot/pull/1112) · [P-04c #1152](https://github.com/d4rkpr10r-Labs/krellbot/pull/1152) |
| P-05 | PM path performance | D-04 | Landed · acceptance tracked separately | [Acceptance](PLAN.md#L318) · [#954](https://github.com/d4rkpr10r-Labs/krellbot/pull/954) · [P-05a #1052](https://github.com/d4rkpr10r-Labs/krellbot/pull/1052) |
