# P-06 exact-head conformance on #948

Revision `f4b76dde5e904bc56df39bfb80bfd68ac22222da` has tree
`93601d0be4e36fffbc70b9864813c0bc3ff67da8`. In a clean offline Linux
checkout with Python 3.13.5 and frozen dependencies, 20 focused tests
passed. The tests include the portable Decimal context regression
using the Python 3.10 call signature.

```sh
python -m pytest -p no:cacheprovider -q tests/test_ns30_conformance.py \
  tests/test_public_tape.py tests/test_tape_conformance.py
python -I -S bench/independent_spot.py >../independent.json
python -m bench.conformance >../comparison.json
cmp bench/tapes/spot-v1/conformance.json ../comparison.json
```

The standard-library interpreter, native engine and unchanged public
reference agree on workload, ordered events, ordered decisions, cash
history, final ledger and fills. Both engines recorded 24 events and
10 fills. The comparison printed `conformant` and contained no
differences. Its SHA-256 was
`d9721921f3507bd8f6cf992762ff6ddc9f4a5f987ed05a625c3b6857e3f151e2`.
This is a correctness result without a speed claim.
[Byte-identical committed report](https://github.com/d4rkpr10r-Labs/krellbot/blob/f4b76dde5e904bc56df39bfb80bfd68ac22222da/bench/tapes/spot-v1/conformance.json)

## Hosted Linux cancellation retained

The [Linux Python 3.10 job](https://github.com/d4rkpr10r-Labs/krellbot/actions/runs/49308591438/job/151719707302)
on this head began at 15:33:54 UTC on December 14, 2026 and concluded
cancelled at 16:13:55 UTC. The provider reports that the Test step began
at 15:34:00 UTC and supplies no step conclusion. The job log endpoint
returned HTTP 404. The record cannot establish the last test reached
or the cause of the cancellation. The local runtime did not include
Python 3.10. Completing the hosted check still requires a result for
that runtime on the reviewed revision.
