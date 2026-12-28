# Rebase impact by owner decision

The original four decisions have landed. The historical dependency lists below keep the rehearsal provenance. Use the [current review digests](../reviews/README.md) and each PR's actual base for remaining work. Current scope decisions belong in [Waiting on Joe](../STATUS.md#waiting-on-joe).

Snapshot of 221 open PRs. The SHA-256 of the numbers, heads and bases is `58e5d770a6e97c07459f76144335a5dc7c210053a1b211a59a846ad10b39acb9`.

**Earlier snapshot.** 18 December 2026 · 260 open n+1 heads before publication. SHA-256 of ascending PR number, head and base branch separated by spaces with LF endings is `b36d5d9d80775503501d50adc6db154cea0e7a369bf86ae1996562738ec14908`.

Use batch order below. Current impact includes transitive PR bases and Git ancestry through every parent. Historical references are retained separately for patch inspection when earlier copies may survive a rebase. #933 landed at `025b068b2c0b468c085b4a73166b8f20d25d72ac`. Its list identifies byte-identical regression files, not a request to replay the squash. Refresh before landing and verify each actual parent and patch. [Options and reproduction](README.md).

## Current impact · 28 December 2026, 14:39 UTC

42 open n+1 pull requests. Earlier lists follow below. Declared bases and exact Git ancestry describe verified relationships. A patch can survive a squash without retaining its historical parent SHA.

| Decision | Current disposition | Open declared descendants | Open heads containing the decision’s current head or landed squash |
| --- | --- | --- | --- |
| [#896](https://github.com/d4rkpr10r-Labs/krellbot/pull/896) | [Landed 9f881d163](https://github.com/d4rkpr10r-Labs/krellbot/commit/9f881d163cb1bc35282381020010e72fa7d653d1) | None | #1026, #1077, #1078, #1137 |
| [#933](https://github.com/d4rkpr10r-Labs/krellbot/pull/933) | [Landed 025b068b2](https://github.com/d4rkpr10r-Labs/krellbot/commit/025b068b2c0b468c085b4a73166b8f20d25d72ac) | None | #1026, #1077, #1078, #1137 |
| [#900](https://github.com/d4rkpr10r-Labs/krellbot/pull/900) | [Landed b1b521d6f](https://github.com/d4rkpr10r-Labs/krellbot/commit/b1b521d6fefc43d7e02168726ce245e9ba34c3f1) | None | #1026, #1077, #1078, #1137 |
| [#903](https://github.com/d4rkpr10r-Labs/krellbot/pull/903) | [Landed cee7ab075](https://github.com/d4rkpr10r-Labs/krellbot/commit/cee7ab075d4a6be1e2d076da45ea39752c0f4507) | None | #1026, #1077, #1078, #1137 |
| [#1154](https://github.com/d4rkpr10r-Labs/krellbot/pull/1154) | [Draft 13ca43f12](https://github.com/d4rkpr10r-Labs/krellbot/commit/13ca43f12cd40291f6cdc4f9a2c2a07bd30a2567) | None | None |
| [#1000](https://github.com/d4rkpr10r-Labs/krellbot/pull/1000) | [Landed deb61da39](https://github.com/d4rkpr10r-Labs/krellbot/commit/deb61da398d94eb0f42ee01e515a4cbf030a92f4) | None | #1026, #1077, #1078, #1137 |
| [#1003](https://github.com/d4rkpr10r-Labs/krellbot/pull/1003) | [Landed 2daf2d19f](https://github.com/d4rkpr10r-Labs/krellbot/commit/2daf2d19fbda457f49d85778348ed08ec67708a6) | None | #1026, #1077, #1078, #1137 |
| [#1015](https://github.com/d4rkpr10r-Labs/krellbot/pull/1015) | [Open 38e5139f3](https://github.com/d4rkpr10r-Labs/krellbot/commit/38e5139f3d5e6bb53257b501f5ee4ac781194477) | #1120 | #1100, #1116, #1120 |
| [#1014](https://github.com/d4rkpr10r-Labs/krellbot/pull/1014) | [Landed eaf3dedc4](https://github.com/d4rkpr10r-Labs/krellbot/commit/eaf3dedc4588f8726d29f306f57e93891079c6a0) | None | #1026, #1077, #1078, #1137 |
| [#1075](https://github.com/d4rkpr10r-Labs/krellbot/pull/1075) | [Landed 72795edf9](https://github.com/d4rkpr10r-Labs/krellbot/commit/72795edf920de085cbd28f770f530182e67b87e3) | None | #1026, #1077, #1078, #1137 |
| [#1120](https://github.com/d4rkpr10r-Labs/krellbot/pull/1120) | [Open e757852f8](https://github.com/d4rkpr10r-Labs/krellbot/commit/e757852f8bc1f7c51de332301d2259b1473897c0) | None | None |
| [#1119](https://github.com/d4rkpr10r-Labs/krellbot/pull/1119) | [Landed a5769d88a](https://github.com/d4rkpr10r-Labs/krellbot/commit/a5769d88a8fa7f3cc262e516ce6b0a419c22ffb0) | None | #1026, #1077, #1078, #1137 |
| [#1122](https://github.com/d4rkpr10r-Labs/krellbot/pull/1122) | [Open 14df56621](https://github.com/d4rkpr10r-Labs/krellbot/commit/14df566212ec2e41f7c43cc4d10386d349d74600) | None | None |

## Recorded decisions and earlier impact

## 896

Current head `ea8682af267875b9714c228b4846ae74bddaa636`.

231 downstream PRs.

```text
#1154 #897 #909 #912 #916 #904 #903 #907 #925 #919
#1009 #920 #911 #943 #917 #910 #935 #956 #1024 #926
#913 #1163 #922 #921 #945 #1034 #915 #932 #990 #923
#924 #939 #949 #957 #941 #950 #1035 #958 #934 #929
#961 #936 #1030 #931 #914 #998 #940 #966 #960 #967
#937 #944 #938 #1017 #947 #973 #969 #978 #942 #959
#951 #992 #964 #985 #999 #977 #946 #965 #972 #952
#971 #989 #1036 #953 #976 #986 #962 #1022 #1011 #1037
#955 #981 #1000 #1003 #974 #954 #1013 #1043 #996 #1006
#1005 #991 #1038 #983 #1029 #1048 #1001 #1041 #1008 #1015
#997 #1061 #1047 #1084 #1042 #1096 #987 #995 #984 #968
#1056 #1049 #1098 #1019 #1002 #1018 #1021 #1012 #1057 #1100
#1058 #1052 #1080 #1010 #1025 #1031 #1059 #1105 #1065 #1051
#1032 #975 #1050 #1062 #1116 #1151 #1046 #980 #1069 #1016
#1064 #1053 #988 #1076 #1020 #1014 #1070 #1074 #1063 #1007
#1027 #1121 #1073 #1075 #1077 #1026 #1044 #1124 #1028 #1060
#1078 #1079 #1090 #1039 #1088 #1109 #1081 #1082 #1094 #1092
#1033 #1055 #1083 #1095 #1089 #1085 #1126 #1093 #1115 #1045
#1097 #1091 #1127 #1135 #1071 #1072 #1107 #1103 #1102 #1099
#1134 #1129 #1141 #1110 #1106 #1133 #1138 #1112 #1125 #1145
#1131 #1113 #1108 #1117 #1142 #1068 #1086 #1104 #1120 #1128
#1040 #1114 #1140 #1144 #1130 #1054 #1148 #1146 #1147 #1149
#1150 #1152 #1132 #1087 #1153 #1155 #1137 #1118 #1156 #1139
#1122
```

## 933

Current head `905ccff4c2caeccf14325bd76870c0030701b63f`.

242 exact regression copies.

```text
#897 #912 #916 #930 #900 #903 #907 #925 #919 #920
#906 #943 #917 #910 #935 #956 #1024 #926 #927 #1163
#922 #921 #945 #1034 #915 #932 #923 #924 #939 #949
#957 #941 #950 #1035 #958 #934 #929 #961 #936 #1030
#931 #914 #998 #940 #966 #960 #967 #937 #944 #938
#1017 #947 #973 #969 #978 #942 #959 #951 #992 #964
#985 #999 #977 #946 #965 #972 #952 #971 #989 #1036
#953 #976 #986 #962 #1022 #1011 #1037 #955 #981 #1000
#1003 #974 #954 #1013 #1043 #996 #1006 #1005 #991 #1038
#983 #1029 #1048 #1001 #1041 #1008 #1015 #997 #1061 #1047
#1084 #1042 #1096 #987 #995 #984 #968 #1056 #1049 #1098
#1019 #1002 #1018 #1021 #1012 #1057 #1100 #1058 #1052 #1080
#1010 #1025 #1031 #1059 #1105 #1065 #1051 #1032 #975 #1050
#963 #1062 #1116 #1151 #1046 #980 #1069 #979 #1016 #1064
#1053 #988 #1076 #982 #1020 #1014 #928 #1070 #1074 #1063
#1004 #1007 #1027 #1121 #948 #1073 #1075 #1077 #1026 #1044
#1124 #1028 #1060 #1078 #1079 #1090 #1039 #1088 #1109 #994
#1081 #1082 #1094 #1092 #1033 #1055 #1083 #1101 #1095 #1089
#1085 #1126 #1093 #1115 #1023 #1045 #1097 #1091 #1127 #1135
#1067 #1071 #1072 #1107 #1103 #1102 #1099 #1134 #1129 #1141
#1111 #1110 #1106 #1133 #1138 #1112 #1125 #1145 #1131 #1113
#1108 #1117 #1142 #1068 #1086 #1104 #1120 #1128 #1040 #1114
#1123 #1136 #1140 #1144 #1130 #1054 #1148 #1146 #1147 #1149
#1150 #1152 #1132 #1087 #1153 #1155 #1119 #1137 #1118 #1156
#1139 #1122
```

Historical only · verify patch overlap before acting.
```text
#1154
```

## 900

Current head `8811d19d14e6b1ea460128a8a750c4a6674e133f`.

91 downstream PRs.

```text
#906 #927 #1030 #952 #962 #1000 #974 #1043 #1005 #991
#1048 #1041 #1008 #1015 #997 #1084 #1042 #1056 #1049 #1057
#1100 #1058 #1052 #1080 #1059 #1105 #1065 #1051 #963 #1062
#1116 #1151 #979 #1064 #982 #928 #1070 #1004 #1007 #948
#1073 #1075 #1026 #1060 #1078 #1079 #1039 #994 #1081 #1082
#1055 #1083 #1101 #1095 #1089 #1085 #1023 #1097 #1091 #1067
#1072 #1107 #1103 #1102 #1099 #1134 #1111 #1110 #1106 #1133
#1112 #1131 #1113 #1108 #1117 #1086 #1120 #1128 #1114 #1123
#1136 #1130 #1148 #1146 #1150 #1152 #1132 #1153 #1119 #1137
#1139
```

## 903

Current head `1fb109fb414ea0ceedf6c3eee3a7eeb55173566a`.

5 downstream PRs.

```text
#1040 #1054 #1087 #1118 #1122
```

## 1154

[02 · #1154](https://github.com/d4rkpr10r-Labs/krellbot/pull/1154) · F-01b draft directly above unchanged #896 at `13ca43f12cd40291f6cdc4f9a2c2a07bd30a2567`; inherited Pause test red, not ready for confirmation.

0 downstream PRs.

## 1000

[12 · #1000](https://github.com/d4rkpr10r-Labs/krellbot/pull/1000) · D-06 private book trial B, offline until designation chosen by Joe's delegate, awaiting Joe's confirmation on head `607724836e9837a8106a539ca4f50eab10464181`.

17 downstream PRs.

```text
#1005 #1008 #1015 #1042 #1049 #1100 #1058 #1052 #1080 #1105
#1065 #1116 #1151 #1117 #1086 #1120 #1146
```

Historical only · verify patch overlap before acting.
```text
#1085 #1091 #1134
```

## 1003

[12 · #1003](https://github.com/d4rkpr10r-Labs/krellbot/pull/1003) · C-09 study run by Joe independently of merging chosen by Joe's delegate, awaiting Joe's confirmation on head `cedae260ab54e1453aa69c1cde41bec0315de853`.

9 downstream PRs.

```text
#1038 #1061 #1096 #1098 #1014 #1121 #1124 #1155 #1156
```

## 1015

[14 · #1015](https://github.com/d4rkpr10r-Labs/krellbot/pull/1015) · D-10 private book trial B, offline until designation chosen by Joe's delegate, awaiting Joe's confirmation on head `38e5139f3d5e6bb53257b501f5ee4ac781194477`.

13 downstream PRs.

```text
#1049 #1100 #1058 #1052 #1080 #1105 #1065 #1116 #1151 #1117
#1086 #1120 #1146
```

Historical only · verify patch overlap before acting.
```text
#1085 #1091 #1134
```

## 1014

[20 · #1014](https://github.com/d4rkpr10r-Labs/krellbot/pull/1014) · C-11 study run by Joe independently of merging chosen by Joe's delegate, awaiting Joe's confirmation on head `caf4187c70ed07e6fedacb8ce83f8c9b63481725`.

4 downstream PRs.

```text
#1121 #1124 #1155 #1156
```

## 1075

[22 · #1075](https://github.com/d4rkpr10r-Labs/krellbot/pull/1075) · B for R-04a and R-11a, comparing the shared writer’s generation under the paper freeze lock chosen by Joe's delegate, awaiting Joe's confirmation on head `bbad62589da6c63bd48d142045ae8157c236e1a2`.

5 downstream PRs.

```text
#1079 #1082 #1085 #1091 #1134
```

## 1120

[29 · #1120](https://github.com/d4rkpr10r-Labs/krellbot/pull/1120) · B for D-06 and D-10, bounded private public-book access after host designation chosen by Joe's delegate, awaiting Joe's confirmation on head `e757852f8bc1f7c51de332301d2259b1473897c0`.

0 downstream PRs.

## 1119

[32 · #1119](https://github.com/d4rkpr10r-Labs/krellbot/pull/1119) · One Linux host for F-02, P-02, P-04, X-07 and the separate private book trial chosen by Joe's delegate, awaiting Joe's confirmation on head `18eee2e7c4268291c6c8fb5aade34ccec5dee267`.

0 downstream PRs.

## 1122

[34 · #1122](https://github.com/d4rkpr10r-Labs/krellbot/pull/1122) · Pack execution first, then agent controls, competitive gaps and remaining work chosen by Joe's delegate. For the current exact reporting head, see #1122 on GitHub.

0 downstream PRs.
