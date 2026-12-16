# Paper maker receipt at the freshness boundary

[Scope request](https://github.com/d4rkpr10r-Labs/krellbot/pull/1091#issuecomment-7781363613) · The [owner reply transcribed from Codex](https://github.com/d4rkpr10r-Labs/krellbot/pull/1091#issuecomment-7783104492) was “Authorized”. The implementation applies that answer to A and the two named expectation changes only. The transcription is agent-authored. Independent owner confirmation on GitHub remains open. Independent review and the separate #1075 confirmation remain required.

The [#1064 maker tests](https://github.com/d4rkpr10r-Labs/krellbot/blob/87466fcf4487f7bb2bfd6558dca16ae898aaa935/tests/test_maker_admission_clock.py#L14-L83) and [#1091 resumption tests](https://github.com/d4rkpr10r-Labs/krellbot/blob/48ccbf9ebeda6766dd750cfae16bbf0f11cac382/tests/test_forward_resumption.py#L125-L136) use the same second book and the same saved account. After valuation, the clock reads 29,999 ms or 60,000 ms for a book observed at 30,000 ms. The original tests demand two different HTTP results at each value.

| Situation | #1064 advance | #1091 advance | Outcome applied from the transcription |
|---|---|---|---|
| Clock regresses 1 ms | 200, cancel bids | 409, prior receipt | 409, prior receipt |
| Age reaches 30 seconds during admission | 200, reduction only | 409, prior receipt | 200, reduction only |
| Entry expires while hashing | No matching assertion | 409, prior receipt | 409, prior receipt |

## Decision

**A · Implemented from the transcribed reply.** Preserve the prior receipt on clock regression or invalid time. On monotonic expiry during admission, valuation or matching, discard the buy proposal and keep only the independently priced reduction. Release bid reservations. Preserve the authorized sale. Refuse stale starts. Keep the final serialization check under the writer lock. A prior receipt can still contain a resting reservation after rollback, so allow the existing explicit close once the clock recovers.

The [transcribed Codex reply](https://github.com/d4rkpr10r-Labs/krellbot/pull/1091#issuecomment-7783104492) was applied only to the integration expectations for the three rollback advances in `test_maker_prices_new_risk_only_with_a_current_book` and the 60,000 ms case in `test_a_bad_clock_or_expiring_book_at_commit_leaves_maker_receipt_intact`. Retain every timing input. Assert the unchanged receipt on rollback and a new reduction receipt with zero bid reservation and no buy on expiry. Retain the existing close, sale and hashing checks. The #1064 branch is unchanged.

**B · Refuse every expired advance.** This retains the prior receipt and requires a fresh book even for an already authorized sale. This would change the reduction guarantee and require separate explicit direction. The transcription was interpreted as A. Direct owner confirmation remains open.

## Reproduction and scope

In an isolated checkout of `48ccbf9ebeda6766dd750cfae16bbf0f11cac382`, add only the unchanged file from #1064 and run both suites.

```sh
git show 87466fcf4487f7bb2bfd6558dca16ae898aaa935:tests/test_maker_admission_clock.py > tests/test_maker_admission_clock.py
python -m pytest -vv tests/test_maker_admission_clock.py tests/test_forward_resumption.py --tb=short
```

38 passed and 7 failed. The three delay locations each disagreed on rollback and expiry. The separate sale case also failed. A disposable prototype of A with unchanged tests yielded 41 passes and the four conflicts above. Neither run clears the stack. No implementation from that prototype was pushed.

Local previews through #1075, #1079, #1082 and #1085 over #1070 `d0b3e9d2c7c5a66af2a066b2658d94f3c2ae7942` preserved parent edges and the admission patch. Each passed 70 targeted Python checks and 8 quote UI tests. They do not confer approval on the shared writer.

## Verification after integration

| Pull request | Published head | Local Python tests on that head | Isolated preview with #1064 and #1070 |
|---|---|---|---|
| [#1091](https://github.com/d4rkpr10r-Labs/krellbot/pull/1091) | `2b0f503ece3a225a1027c3c3a1d6e4681425f8b4` | 170 passed | 348 Python and 16 UI passed |
| [#1134](https://github.com/d4rkpr10r-Labs/krellbot/pull/1134) | `6fe6ae134337aad2b9f1d56586d3f8fade7a866b` | 184 passed | 362 Python and 16 UI passed |

Both published heads also passed 31 forward UI tests and both guarded Chromium journeys. The grid reloaded and closed. A resting quote survived to a later recorded crossing and closed against a new bid. These were source runs on Linux. Native desktop packages still require separate evidence.

The two published heads include the unchanged sale and final serialization checks. All three #1134 patches matched in Git range-diff. The combined previews use the newer parent stack locally. They do not replace CI on any future rebase. Run both suites directly on these heads without copying the earlier test file.
