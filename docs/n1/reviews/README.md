# Review order

261 PRs tracked in 34 historical batches. 237 landed on main. For today's actionable heads and bases, read the current-status section at the top of each digest. Start at the first linked page. Each row lists batches containing direct prerequisites. Independent rows may be reviewed in parallel.

These pages grant no merge approval. Rebase descendants on changed parents, rerun checks and renew exact-head review. Only main-targeting PRs can enter the protected queue. Joe retains the instruction and workflow decisions. Hex verifies scope and the current revision.

[Owner choices](../decisions/README.md) · [Rebase lists](../decisions/rebase.md) · [Current status](../STATUS.md)

After 01 and 02, the first priority is the path from the pack store to execution. The 1.0 goal is for a new customer to run a paid pack live. Joe controls paid access, signing and M46 live qualification. This stack is paper-only. Next come Krell’s local agent controls, gaps with OctoBot and other peers, then supporting work. Prerequisites inherit the priority of what they unlock. The longest chain advances each round, so independent work can proceed alongside it. Human studies do not gate merges.

| Batch | PRs in order | Earlier batches needed | Why this batch comes here |
| --- | --- | --- | --- |
| [01](01.md) | #896, #933, #899, #901, #908, #898, #902, #905 | None | Set the review rules and correct GuidedWatch before dependent work. |
| [02](02.md) | #1154, #897, #909, #912, #916, #904, #930, #900, #993, #903 | 01 | Review the instruction change alongside the freeze gate and pack schema. |
| [03](03.md) | #907, #925, #919, #1009, #920, #906, #911, #943 | 01, 02 | Check recurring buys against the pack contract before more complex orders. |
| [04](04.md) | #917, #910, #935, #956, #1024, #926, #927, #913, #1163 | 01, 02, 03 | Build scaled orders on recurring execution and establish the spot freeze. |
| [05](05.md) | #922, #921, #945, #1034, #915, #932, #990, #923 | 01, 02, 03, 04 | Check grid sizing and managed stops before the workstation exposes them. |
| [06](06.md) | #924, #939, #949, #957, #941, #950, #1035, #958 | 01, 02, 04, 05 | Pair grid controls with the limits and loss checks users will encounter. |
| [07](07.md) | #934, #929, #961, #936, #1030, #931, #914, #998 | 01, 02, 03, 04, 05, 06 | Reach basket rebalancing once order controls and exposure checks exist. |
| [08](08.md) | #940, #966, #960, #967, #937, #944, #938, #1017 | 01, 02, 03, 04, 05, 06, 07 | Expose the basket workflow after its rebalance rules are reviewable. |
| [09](09.md) | #947, #973, #969, #978, #942, #959, #951, #992 | 01, 02, 03, 04, 05, 06, 07, 08 | Verify margin replay and risk reporting before users select a margin pack. |
| [10](10.md) | #964, #985, #999, #977, #946, #965, #972, #952 | 01, 02, 03, 04, 05, 06, 07, 08, 09 | Check TradingView inputs before a sender can deliver them. |
| [11](11.md) | #971, #989, #1036, #953, #976, #986, #962, #1022 | 01, 02, 03, 04, 05, 07, 08, 09, 10 | Establish execution labels before routing a saved pack to a venue. |
| [12](12.md) | #1011, #1037, #955, #981, #1000, #1003, #974, #954 | 01, 03, 04, 05, 06, 08, 09, 10, 11 | Join venue accounting to execution and verify available book depth. |
| [13](13.md) | #1013, #1043, #996, #1006, #1005, #991, #1038, #983 | 01, 02, 03, 04, 05, 06, 07, 08, 09, 10, 11, 12 | Check joint pack rules and maker orders before exposing both workflows. |
| [14](14.md) | #1029, #1048, #1001, #1041, #1008, #1015, #997, #1061 | 01, 03, 04, 05, 06, 07, 08, 09, 10, 11, 12, 13 | Review joint and maker controls before the shared pack router uses them. |
| [15](15.md) | #1047, #1084, #1042, #1096, #987, #995, #984, #968 | 01, 03, 04, 06, 07, 08, 09, 10, 11, 12, 13, 14 | Route validated packs first and then check remote status access. |
| [16](16.md) | #1056, #1049, #1098, #1019, #1002, #1018, #1021, #1012 | 01, 02, 03, 04, 05, 06, 07, 09, 10, 11, 12, 13, 14, 15 | Start forward grids and review the local MCP tools their users can call. |
| [17](17.md) | #1057, #1100, #1058, #1052, #1080, #1010, #1025, #1031 | 01, 03, 04, 05, 06, 07, 09, 10, 11, 12, 13, 14, 15, 16 | Add forward baskets and check what agents may put in a draft. |
| [18](18.md) | #1059, #1105, #1065, #1051, #1032, #975, #1050, #963 | 01, 03, 04, 05, 06, 07, 09, 10, 11, 12, 13, 14, 15, 16, 17 | Extend forward execution to margin and check integrated agent drafts. |
| [19](19.md) | #1062, #1116, #1151, #1046, #980, #1069, #979, #1016 | 01, 02, 03, 06, 09, 11, 15, 16, 17, 18 | Review the editor after its execution modes and before maker setup. |
| [20](20.md) | #1064, #1053, #988, #1076, #982, #1020, #1014, #928 | 01, 02, 03, 09, 11, 12, 14, 18, 19 | Add forward maker orders alongside cross-venue matching and replay. |
| [21](21.md) | #1070, #1074, #1063, #1004, #1007, #1027, #1121, #948 | 01, 04, 11, 12, 18, 19, 20 | Check quoting and price depth before guiding users through setup. |
| [22](22.md) | #1073, #1075, #1077, #1026, #1044, #1124, #1028, #1060 | 01, 07, 08, 11, 14, 20, 21 | Verify freeze generation and outstanding commitments before resumption. |
| [23](23.md) | #1078, #1079, #1090, #1039, #1088, #1109, #970, #994 | 01, 18, 20, 21, 22 | Bind submitted inputs to the risk evidence a user reviews. |
| [24](24.md) | #1081, #1082, #1094, #1092, #1033, #1055, #1083, #1101 | 01, 11, 21, 22, 23 | Check setup and balances before examples can reach a paper run. |
| [25](25.md) | #1095, #1089, #1085, #1126, #1093, #1115, #1023, #1045 | 01, 16, 20, 23, 24 | Keep example drafts identifiable through the operations handoff. |
| [26](26.md) | #1097, #1091, #1127, #1135, #1066, #1067, #1071, #1072 | 01, 17, 23, 24, 25 | Check resumption and basket preflight after the balance and status reads. |
| [27](27.md) | #1107, #1103, #1102, #1099, #1134, #1129, #1141, #1111 | 01, 03, 22, 23, 24, 25, 26 | Pin exits and check maker continuity before scheduled handoff. |
| [28](28.md) | #1110, #1106, #1133, #1138, #1112, #1125, #1145, #1131 | 01, 03, 22, 24, 25, 26, 27 | Carry exit rules and portable metadata into the saved review. |
| [29](29.md) | #1113, #1108, #1117, #1142, #1068, #1086, #1104, #1120 | 01, 03, 14, 15, 18, 19, 24, 25, 26, 27, 28 | Trace refusals to their source after exit and draft handoffs. |
| [30](30.md) | #1128, #1040, #1114, #1123, #1136, #1140, #1143, #1144 | 01, 02, 24, 25, 26, 28, 29 | Verify comparison identity before relying on journal evidence. |
| [31](31.md) | #1130, #1054, #1148, #1146, #1147, #1149, #1150, #1152 | 01, 19, 26, 28, 29, 30 | Handle missing prices before tightening the observation boundary. |
| [32](32.md) | #1132, #1087, #1153, #1155, #1119 | 01, 22, 27, 28, 31 | Check closed candles before comparing replay results across machines. |
| [33](33.md) | #1137, #1118, #1156 | 01, 32 | Isolate replay arithmetic before the final evidence review. |
| [34](34.md) | #1139, #1122 | 01, 22, 33 | Keep unknown paper outcomes visible. [#1075 owns the Start reset](../measurements/setup-tour-dec16.md#one-implementation-across-batches-22-and-34). |
