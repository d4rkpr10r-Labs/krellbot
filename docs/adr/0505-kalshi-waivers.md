# ADR 0505 · Use the Kalshi fee terms that apply at the decision and the fill

## Context

The November estimate used a worked example and ignored market waivers.
That can remove a positive paper edge or misstate cash. A later book can
arrive after the waiver or the price schedule has changed.

We checked the following sources on 13 December 2026.

* The [Kalshi fee schedule](https://kalshi.com/docs/kalshi-fee-schedule.pdf)
  effective 7 July 2026, pages 2–3, via a
  [preserved PDF](https://github.com/jasonleetucker-code/market-edge-lab/blob/879e770eaed59cae01ee560a07a7d67d693d0b46/experiments/EXP-001-kxhighny-nws-vs-market/fee_verification/kalshi-fee-schedule_effective-2026-07-07_received-2026-09-23.pdf).
  SHA-256 `c326a69f596a11e8f8be2620402d39a8d4823920c21cc97c93a114d862699601`.
  The original host was inaccessible during review. This establishes the
  dated coefficients only.
* [Kalshi Python SDK 3.40.0](https://pypi.org/project/kalshi-python-sync/3.40.0/)
  published 10 December. Market defines an optional nullable
  `fee_waiver_expiration_time`. Series lists the quadratic variants and flat
  table. EventFeeChange defines null as clearing the override.
* [Fee rounding](https://docs.kalshi.com/getting_started/fee_rounding)
  distinguishes the direct member cash grid from the cent grid in the
  illustrative table ([September snapshot](https://github.com/jasonleetucker-code/market-edge-lab/blob/879e770eaed59cae01ee560a07a7d67d693d0b46/experiments/EXP-001-kxhighny-nws-vs-market/fee_verification/docs_kalshi_fee_rounding_2026-09-23T131803Z.md)).

## Decision and alternatives

Use `kalshi-fees-2026-12-13`. Resolve observed series and event terms first.
The fee is multiplier × count × price × (1 − price) times 0.07 for takers,
0 for standard makers, 0.0175 for charged makers or 0.035 for combo makers.
An active market waiver zeros this trade fee through the instant before
expiry. Keep the per-order rounding accumulator and $0.0001 paper cash grid.
This preserves valid rounding charges that a blanket zero net fee would lose.
Settlement has no trading fee. Combination markets remain ineligible.

Malformed terms, conflicting changes and unsupported flat tariffs block entry
even during a waiver. Expiry or a scheduled change between decision and fill
forces a new decision. The old alternative of applying the series rate when
the waiver cannot be parsed changes the expected cost silently.

## Consequences and reversal

New captures name the model and known deadlines. Older two-field captures
preserve their original no-waiver assumption. Replays use local estimates.
Past ledger rows remain unchanged. A different provider contract requires
another model version and fixtures. To revert, retain these receipts and
reject unsupported new captures instead of dropping their waiver fields.

## Replay identity

Read a versioned recording using the reader registered for its captured
version. Preserve that version through the decision, fee estimate, retained
signal check and ledger receipt. Unversioned two-field inputs select the
pinned November rules. Their report names the applied model as
`kalshi-fees-2026-11-30`, sets `recorded_fee_model` to null and exposes
`fee_input` as `legacy_no_waiver`. A wholly absent schedule is reported as
unknown and remains ineligible for entry. Reject unknown versions and
mixed-model recordings because a single replay report cannot represent
multiple applied models. Keep both offline fixtures when adding a reader.
