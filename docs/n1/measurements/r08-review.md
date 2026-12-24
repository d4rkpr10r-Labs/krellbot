# Isolating the R-08 protection changes

Review [#941](https://github.com/d4rkpr10r-Labs/krellbot/pull/941) at
`944d7125929a903accecdb469adbe925ed2eb817`. The entire PR comparison
includes model, store lifetime, client and first-paint changes. Use the
following boundaries for the protection review.

| Input | Commit |
| --- | --- |
| #921 exposure base | `e8dfb55d2e30f6511f0b108e1856b7e5de79c629` |
| Original protection change | `ebe507fda2b12eab4db5d2eab60e46dd551e72f1` |
| #926 secondary parent in 28ea942f | `c54cc9eba1f89198e27e82bbaf304ff6edbafad5` |
| #933 secondary parent in 66cb5935 | `905ccff4c2caeccf14325bd76870c0030701b63f` |
| Protection tip before the highlight-only change | `c324e38a3e1d0baab91cbb72b61ccdb48820b2be` |

Use a temporary merge tree to subtract the inherited #921 and #926 files.
Git reports a conflict in docs/paper.md. Check the conflict set and the
excluded diff before using the comparison. The only differences there
should be the three conflict marker lines. The #933 merge introduced no
tree changes. The final commit touches only useKrellHighlight and its test.

```sh
base=e8dfb55d2e30f6511f0b108e1856b7e5de79c629
model=c54cc9eba1f89198e27e82bbaf304ff6edbafad5
tip=c324e38a3e1d0baab91cbb72b61ccdb48820b2be
git merge-tree --write-tree "$base" "$model"
tree=c4ed55a928ccd7b23b67879aa4a4d43d112fc461
git diff "$tree" "$tip" -- docs/paper.md
git diff --no-ext-diff --no-renames --full-index "$tree" "$tip" -- ':!docs/paper.md' | git patch-id --stable
git diff --no-ext-diff --no-renames --full-index "$tree" "$tip" -- ':!docs/paper.md'
```

The isolated change has 13 files, 517 additions and 27 deletions.
Stable patch ID `a8c3a6e6d28d74f1b42de6ce3922cd15673d81d8`.
The [#926 client scope finding](https://github.com/d4rkpr10r-Labs/krellbot/issues/1162)
remains separate and open. After the parent lands, repeat restart, held
entry and permitted exit fixtures against the actual squash. This review
covers fee-aware spot protection behavior in the tested paths only.
