# Rebase impact by owner decision

Historical dependency snapshot of 260 open PRs. The decision references below were refreshed separately on 2026-12-16. The SHA-256 of the numbers, heads and bases is `506955e0c24c8ca1b7a9ffac07671714656363b005d51f6d77ca1fb8b7cfb6f0`.

Each list excludes the edited PR itself. It follows current PR bases, earlier revisions and secondary Git
parents. #933 includes copies of its exact regression on independent stacks. Use batch order for landing. Combine lists for simultaneous edits and recheck each
new head once. Refresh before acting on a newer stack. [Options and reproduction](README.md).

## 896

Current head `ea8682af267875b9714c228b4846ae74bddaa636`.

229 downstream PRs

```text
#897 #903 #904 #907 #909 #910 #911 #912 #913 #914
#915 #916 #917 #919 #920 #921 #922 #923 #924 #925
#926 #929 #931 #932 #934 #935 #936 #937 #938 #939
#940 #941 #942 #943 #944 #945 #946 #947 #949 #950
#951 #952 #953 #954 #955 #956 #957 #958 #959 #960
#961 #962 #964 #965 #966 #967 #968 #969 #971 #972
#973 #974 #975 #976 #977 #978 #980 #981 #983 #984
#985 #986 #987 #988 #989 #990 #991 #992 #995 #996
#997 #998 #999 #1000 #1001 #1002 #1003 #1005 #1006 #1007
#1008 #1009 #1010 #1011 #1012 #1013 #1014 #1015 #1016 #1017
#1018 #1019 #1020 #1021 #1022 #1024 #1025 #1026 #1027 #1028
#1029 #1030 #1031 #1032 #1033 #1034 #1035 #1036 #1037 #1038
#1039 #1040 #1041 #1042 #1043 #1044 #1045 #1046 #1047 #1048
#1049 #1050 #1051 #1052 #1053 #1054 #1055 #1056 #1057 #1058
#1059 #1060 #1061 #1062 #1063 #1064 #1065 #1068 #1069 #1070
#1071 #1072 #1073 #1074 #1075 #1076 #1077 #1078 #1079 #1080
#1081 #1082 #1083 #1084 #1085 #1086 #1087 #1088 #1089 #1090
#1091 #1092 #1093 #1094 #1095 #1096 #1097 #1098 #1099 #1100
#1102 #1103 #1104 #1105 #1106 #1107 #1108 #1109 #1110 #1112
#1113 #1114 #1115 #1116 #1117 #1118 #1120 #1121 #1122 #1124
#1125 #1126 #1127 #1128 #1129 #1130 #1131 #1132 #1133 #1134
#1135 #1137 #1138 #1139 #1140 #1141 #1142 #1144 #1145 #1146
#1147 #1148 #1149 #1150 #1151 #1152 #1153 #1155 #1156
```

## 933

Current head `905ccff4c2caeccf14325bd76870c0030701b63f`.

Protected squash [`025b068b2c0b468c085b4a73166b8f20d25d72ac`](https://github.com/d4rkpr10r-Labs/krellbot/commit/025b068b2c0b468c085b4a73166b8f20d25d72ac) landed with the reviewed tree. Use that commit for comparisons. The list below records pre-squash dependencies.

242 downstream PRs

```text
#897 #900 #903 #906 #907 #910 #912 #914 #915 #916
#917 #919 #920 #921 #922 #923 #924 #925 #926 #927
#928 #929 #930 #931 #932 #934 #935 #936 #937 #938
#939 #940 #941 #942 #943 #944 #945 #946 #947 #948
#949 #950 #951 #952 #953 #954 #955 #956 #957 #958
#959 #960 #961 #962 #963 #964 #965 #966 #967 #968
#969 #971 #972 #973 #974 #975 #976 #977 #978 #979
#980 #981 #982 #983 #984 #985 #986 #987 #988 #989
#991 #992 #994 #995 #996 #997 #998 #999 #1000 #1001
#1002 #1003 #1004 #1005 #1006 #1007 #1008 #1010 #1011 #1012
#1013 #1014 #1015 #1016 #1017 #1018 #1019 #1020 #1021 #1022
#1023 #1024 #1025 #1026 #1027 #1028 #1029 #1030 #1031 #1032
#1033 #1034 #1035 #1036 #1037 #1038 #1039 #1040 #1041 #1042
#1043 #1044 #1045 #1046 #1047 #1048 #1049 #1050 #1051 #1052
#1053 #1054 #1055 #1056 #1057 #1058 #1059 #1060 #1061 #1062
#1063 #1064 #1065 #1067 #1068 #1069 #1070 #1071 #1072 #1073
#1074 #1075 #1076 #1077 #1078 #1079 #1080 #1081 #1082 #1083
#1084 #1085 #1086 #1087 #1088 #1089 #1090 #1091 #1092 #1093
#1094 #1095 #1096 #1097 #1098 #1099 #1100 #1101 #1102 #1103
#1104 #1105 #1106 #1107 #1108 #1109 #1110 #1111 #1112 #1113
#1114 #1115 #1116 #1117 #1118 #1119 #1120 #1121 #1122 #1123
#1124 #1125 #1126 #1127 #1128 #1129 #1130 #1131 #1132 #1133
#1134 #1135 #1136 #1137 #1138 #1139 #1140 #1141 #1142 #1144
#1145 #1146 #1147 #1148 #1149 #1150 #1151 #1152 #1153 #1154
#1155 #1156
```

## 900

Current head `8811d19d14e6b1ea460128a8a750c4a6674e133f`.

91 downstream PRs

```text
#906 #927 #928 #948 #952 #962 #963 #974 #979 #982
#991 #994 #997 #1000 #1004 #1005 #1007 #1008 #1015 #1023
#1026 #1030 #1039 #1041 #1042 #1043 #1048 #1049 #1051 #1052
#1055 #1056 #1057 #1058 #1059 #1060 #1062 #1064 #1065 #1067
#1070 #1072 #1073 #1075 #1078 #1079 #1080 #1081 #1082 #1083
#1084 #1085 #1086 #1089 #1091 #1095 #1097 #1099 #1100 #1101
#1102 #1103 #1105 #1106 #1107 #1108 #1110 #1111 #1112 #1113
#1114 #1116 #1117 #1119 #1120 #1123 #1128 #1130 #1131 #1132
#1133 #1134 #1136 #1137 #1139 #1146 #1148 #1150 #1151 #1152
#1153
```

## 903

Current head `1fb109fb414ea0ceedf6c3eee3a7eeb55173566a`.

5 downstream PRs

```text
#1040 #1054 #1087 #1118 #1122
```

## 1154

[02 · #1154](https://github.com/d4rkpr10r-Labs/krellbot/pull/1154) · F-01b draft directly above unchanged #896 at `13ca43f12cd40291f6cdc4f9a2c2a07bd30a2567`; inherited Pause test red, not ready for confirmation.

0 downstream PRs.

## 1000

[12 · #1000](https://github.com/d4rkpr10r-Labs/krellbot/pull/1000) · D-06 private book trial B, offline until designation chosen by Joe's delegate, awaiting Joe's confirmation on head `d6c7e374256ccb75c732007788cab2f597e34f98`.

20 downstream PRs.

```text
#1005 #1008 #1015 #1042 #1049 #1100 #1058 #1052 #1080 #1105 #1065 #1116 #1151 #1085 #1091 #1134 #1117 #1086 #1120 #1146
```

## 1003

[12 · #1003](https://github.com/d4rkpr10r-Labs/krellbot/pull/1003) · C-09 study run by Joe independently of merging chosen by Joe's delegate, awaiting Joe's confirmation on head `fbcb9886907946de3f9e4b2f5749a0716cd6f058`.

9 downstream PRs.

```text
#1038 #1061 #1096 #1098 #1014 #1121 #1124 #1155 #1156
```

## 1015

[14 · #1015](https://github.com/d4rkpr10r-Labs/krellbot/pull/1015) · D-10 private book trial B, offline until designation chosen by Joe's delegate, awaiting Joe's confirmation on head `a7ec697f5561d16bcf15c55fecd76d5a19289700`.

16 downstream PRs.

```text
#1049 #1100 #1058 #1052 #1080 #1105 #1065 #1116 #1151 #1085 #1091 #1134 #1117 #1086 #1120 #1146
```

## 1014

[20 · #1014](https://github.com/d4rkpr10r-Labs/krellbot/pull/1014) · C-11 study run by Joe independently of merging chosen by Joe's delegate, awaiting Joe's confirmation on head `4e736bb9e584af8d5e01a3de96b785baadd2ac8b`.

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

[29 · #1120](https://github.com/d4rkpr10r-Labs/krellbot/pull/1120) · B for D-06 and D-10, bounded private public-book access after host designation chosen by Joe's delegate, awaiting Joe's confirmation on head `877b35fb027bb5c91e21290583a948d257058a72`.

0 downstream PRs.

## 1119

[32 · #1119](https://github.com/d4rkpr10r-Labs/krellbot/pull/1119) · One Linux host for F-02, P-02, P-04, X-07 and the separate private book trial chosen by Joe's delegate, awaiting Joe's confirmation on head `18eee2e7c4268291c6c8fb5aade34ccec5dee267`.

0 downstream PRs.

## 1122

[34 · #1122](https://github.com/d4rkpr10r-Labs/krellbot/pull/1122) · Pack execution first, then agent controls, competitive gaps and remaining work chosen by Joe's delegate. For the current exact reporting head, see #1122 on GitHub.

0 downstream PRs.
