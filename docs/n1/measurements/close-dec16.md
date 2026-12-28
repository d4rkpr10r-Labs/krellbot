# Close during paper arm replacement · 16 December

[CI on 2518adaa](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49815417019)
caught a new venue method outside dispatch. The unchanged
`test_ast_tripwire_place_methods_only_inside_dispatch_place` failed locally
with `venue_method_outside_dispatch` on `guarded_snapshot`.

[The correction](https://github.com/d4rkpr10r-Labs/krellbot/commit/2374ab4b0bc69cb8561fbaad6a1459fe8d3cb144)
keeps the standard snapshot call. A scoped context installs and restores
the guard. The arm writer covers the identity check and stop processing.
It ends before loss settlement. The crossing case preserves the replacement’s
orders, fills, balances and close marker. A new case checks restoration of
an outer guard after a refusal. This covers changes during the command,
not a previous browser selection.

Local results on the correction were 536 Python and 402 UI passes.
The broader integration question is whether the changes work with the
three landed squashes. In a disposable tree against
[main](https://github.com/d4rkpr10r-Labs/krellbot/commit/4d870245fbcc574eec16ff3a3da6964f5c866ed4),
both GuidedWatch patches already reverse-applied cleanly. The paper guide
conflicted at the end of the pause section. The entire added section already
appeared once. Keeping that copy preserved the later exposure documentation.
The remaining three files matched Git's automatic three-way result, including
both sides of the upgrade fixture changes.

Local tree `e0bc843222e393ed8b44efdacfa0d80057aaafba` passed 46 Python and
125 UI checks under the commands below. This does not authorize fixture
changes or establish installed upgrade behavior. Keep the [separate
forward admission resolution](forward-admission.md) for the held-bid stack.

```sh
PYTHONPATH=src:. python -m pytest -q tests/test_paper_close_arm_identity.py \
  tests/test_m3_out_outbox_live.py tests/test_post_close_loss_freeze.py \
  tests/test_close_loss_contention.py tests/test_instrument_rules_paper_btc.py \
  tests/test_upgrade_keeps_home_and_armed_runs.py
cd frontend
npm run test:unit -- --run --maxWorkers=2 src/features/run-guided/GuidedRun.pauseNewBuys src/features/paper/ArmedRecordsList
```

All six Python logs reported the same dispatch violation on the old head.
[Windows 3.10](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49815417019/job/153483267754)
reported one failure and 10,207 passes before cancellation. That job was
incomplete and contained a real failure. The five other Python jobs ended
in failure. No original job was rerun.
