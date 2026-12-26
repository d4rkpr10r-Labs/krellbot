# 1309 · Study a joint decision from its saved revision and inputs

## Context

A joint pack 3 and its inputs hold everything the one case of a frozen BTC study needs (ADRs 1305 and 1306). Copying the pack's mapping, clocks and contract into a cases file by hand can change a clock or a limit, and a second home must check the same case. A study shown under a receipt must not show more than that receipt allows: a holdout lock or a withheld forecast or event family added after the replay has to hide the decision.

## Options

A cases file written by hand keeps the risk of copying errors. Carrying the pack or the inputs in the study file would redistribute them. Checking the receipt in a second request leaves a gap between the check and the study.

## Decision

Four study routes, `joint/compare`, `joint/export`, `joint/verify` and `joint/rerun`, take the saved revision, the receipt digest and the inputs file instead of a cases file. They read the revision as the joint replay does, build its one case with the replay's own function and run the study once. The receipt that study gives must be the one the request names before anything is compared, written or returned. The study file format, the reader and the checks stay those of ADR 1306, and so do the route rules: checks before the body, the bounded reader, one place, the stall limit, the stop, the worker thread, fixed words and `no-store`.

## Consequences

The joint panel offers the study under a replayed decision and removes it with the receipt. A second home needs the same pack revision saved, the same inputs and the same release. Without them it can only inspect the file's claims. The section's comparison shows this decision's own effect, such as `helped`, as ADRs 1302 and 1308 require, while the receipt above it never says whether the blend helped (ADR 1305). One decision is never scored and is no verdict or market performance.

## Reversal

Remove the four routes and the section. Study files, receipts and drafts are unchanged.
