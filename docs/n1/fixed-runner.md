# Build the fixed-runner source package

From a full clone on Linux:

```sh
git fetch origin 609bc7441f15266d8e5db9506dabe9ffc7122869
sh docs/n1/build-fixed-runner-source.sh
```

The script archives the [tracked runner source](https://github.com/d4rkpr10r-Labs/krellbot/tree/609bc7441f15266d8e5db9506dabe9ffc7122869/bench) and prints the ZIP's SHA-256. It does not recreate the private rehearsal bundle or ship a candidate checkout, caches, credentials, or results. The archive is source only, not a self-contained execution environment.

For measurement, use [the full runbook](https://github.com/d4rkpr10r-Labs/krellbot/blob/609bc7441f15266d8e5db9506dabe9ffc7122869/bench/fixed-runner.md). On the designated isolated Linux host, check out the pinned collector, verify the exact integrated candidate tree, and provide the approved offline caches. Run `python3.13 -m bench.fixed_host ../matched-results --candidate "$CANDIDATE"` from the collector checkout. No live calls. A lone stacked PR or the shared-host preview does not qualify the integrated build.

The private rehearsal commit `45e0c930837e1a0a5b22ea90af2820054cc5dadb` was not retrievable as a GitHub commit. Use the approved integrated revision for a new measurement, or verify the private bundle separately if reproducing that rehearsal.
