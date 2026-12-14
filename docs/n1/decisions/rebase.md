# Rebase impact by owner decision

Snapshot of 257 open PRs. The SHA-256 of the numbers, heads and bases is `2d3adfe87991533d3bb87d029667ea2e4e38f59c8797f069b2de0881cc7cb4cf`.

Each list excludes the edited PR itself. It follows current PR bases, earlier revisions and secondary Git
parents. #933 includes copies of its exact regression on independent stacks. Use batch order for landing. Combine lists for simultaneous edits and recheck each
new head once. Refresh before acting on a newer stack. [Options and reproduction](README.md).

## 896

A chosen: no change to #896, so **none of these branches needs a rebase for #896**. #1154 is a separate stacked draft. The 227 entries below are the historical impact of editing the root.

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
#1147 #1148 #1149 #1150 #1151 #1152 #1153
```

## 933

B chosen and pushed at `905ccff4c2caeccf14325bd76870c0030701b63f`. This previous inventory includes 239 potentially affected PRs, including the six mirrors. #900, #903 and the six independent F-02a mirrors have updated heads. Batch 03/04 ancestry staging is in progress. Refresh lineage and skip an item only if the new test, parent relation, and scoped changes are already present.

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
#1145 #1146 #1147 #1148 #1149 #1150 #1151 #1152 #1153
```

## 900

A chosen: no independent workflow change. This historical list of 91 is relevant if the #933 parent refresh changes #900.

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

A chosen: no independent template change. This historical list of five is relevant if the #933 secondary-parent refresh changes #903.

```text
#1040 #1054 #1087 #1118 #1122
```

## 1075

Five downstream PRs in the verified GitHub base chain for this proposal:

- [#1079](https://github.com/d4rkpr10r-Labs/krellbot/pull/1079) `688ab72719477fa5a3e38239744c96593d8da74f`
- [#1082](https://github.com/d4rkpr10r-Labs/krellbot/pull/1082) `f75ae319a912aa8b77b20aa514a2b0b0be0e3d4b`
- [#1085](https://github.com/d4rkpr10r-Labs/krellbot/pull/1085) `cf23d59f350e658093f5cf002d408e58514fb9eb`
- [#1091](https://github.com/d4rkpr10r-Labs/krellbot/pull/1091) `f348c41d7354b264bb664502d135ed57d3d3b7c7`
- [#1134](https://github.com/d4rkpr10r-Labs/krellbot/pull/1134) `afd2cc54ee0d76bb5f1c3d2d392c8fb651667a68`

Recompute secondary-parent and copy dependencies before applying a changed head.
