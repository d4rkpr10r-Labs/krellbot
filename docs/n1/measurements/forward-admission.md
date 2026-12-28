# Check the event bid before a forward entry

**Required when the two stacks meet.** Neither reviewed branch contains both
features. The [tested resolution](forward-admission.patch) is a rehearsal.
Keep the regression and the admission call together when resolving the actual
parents. Do not apply this patch directly to either individual branch.

## Reproduction

The forward grid from [#1056](https://github.com/d4rkpr10r-Labs/krellbot/pull/1056)
checks how a reduction would change exposure. The held bid clock from
[#1151](https://github.com/d4rkpr10r-Labs/krellbot/pull/1151) waits for a
complete quote and trading window before admitting new risk. They change the
same function. Keeping both arguments and both bodies in `global_loss.report`
alone leaves `forward.safe_pool` on the status path.

With a valid prior Kalshi quote and the mark writer busy, a fresh USD grid
candidate was accepted. The new test failed at the refusal assertion. Pass
`admission=True` with the candidate. Replace the candidate pool before
deciding which currencies require the mark lock. Sample time after obtaining
that lock. Keep dashboard reads nonblocking. The test also checks a clear
case, a candidate loss exceeding the limit, and the exact lock requested.

## Rehearsal inputs

* Forward side including the paper Close repair on [#1117](https://github.com/d4rkpr10r-Labs/krellbot/pull/1117) at `2374ab4b0bc69cb8561fbaad6a1459fe8d3cb144`. Its global loss file matches [#1056](https://github.com/d4rkpr10r-Labs/krellbot/commit/8af163645e2f573bb73f2a8d76c24f8c38d0fdfa) byte for byte.
* [Held bid side](https://github.com/d4rkpr10r-Labs/krellbot/commit/5d1ed82f3aee58623e8d153b9eca5ba28c502c6f) at `5d1ed82f3aee58623e8d153b9eca5ba28c502c6f`.
* The two share `a32a77b99b60e3a97fbc5a0c61ebfbfdc0796a48`.

In a disposable checkout with these objects, `git merge-tree --write-tree 2374ab4b 5d1ed82f`
reported a conflict only in `global_loss.py`. The argument spelling matters
because the conflict markers carry it. The first line must match
`6eeab46cc70a8c660be2cf7d9e860c81f727bb87`. Stop if it differs. The patch
was replayed using a private index with that input and
`git apply --cached --unidiff-zero`. The resulting tree matched
`1126b5bf73ae430238fbc0c0e93d58d80ce89827`. For changed parents, resolve
again by behavior and repeat the checks.

In an isolated home the following selection passed 126 tests. Ruff and
format checks passed on both modules and the new regression. The local tree
does not clear either PR or its eventual landing revision.

```sh
PYTHONPATH=src:. python -m pytest -q tests/test_forward*.py \
  tests/test_held_bid_clock.py tests/test_observed_mark_binding.py \
  tests/test_paper_global_loss.py tests/test_paper_close_arm_identity.py \
  tests/test_prediction_rotations.py tests/test_prediction_position_identity.py \
  tests/test_m3_out_outbox_live.py
```
