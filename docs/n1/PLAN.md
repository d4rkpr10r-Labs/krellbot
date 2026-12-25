# Krellbot n+1: Codex execution prompt and implementation plan

Dec 13, 2026 · @Joe

## Bottom line

**Paste the prompt below into Codex: it commits to closing all 13 Delta rows and all nine roadmap items through 107 ordered PRs, and bans the moves that shrank past iterations.**

The prompt and the plan travel together. The full paste (prompt plus Appendices A–E) is saved as krellbot-n1-codex-prompt.md in the project's krellbot folder; sections 3–8 of this doc are the readable version of those appendices.

| What changes vs past Codex runs | How the prompt enforces it |
| --- | --- |
| Studies, then ships about 2% | Plan is the floor; done means every Appendix A row met with evidence, not "progress" |
| Prunes or defers roadmap items | Banned words and moves; anything not built goes in DEFERRED.md and stays open until you write "approved" |
| Stalls on "risk paths" | Paper-only means no financial risk; Codex decides, writes a one-page ADR, keeps going; 25 default decisions pre-made |
| Works serially | 13 lanes, 4–6 concurrent sub-agents in git worktrees, stacked PRs that never wait on merges |

**Two things only you can unblock** \[Rec\]:

- Your krellbot ruleset requires Code Owner review, so every merge waits on your approval. Codex stacks PRs so work keeps moving, but merges will queue on you. Batch approvals, or change the rule if you want merges to flow.
- Roadmap 1C and the competitive trial need real first-time users. Codex builds the kit and answer keys; running the 10-person sessions is yours.

Labels used throughout: **\[Report\]** = from the 13 Dec 2026 report or workbook at commit 19cf7ca. **\[Rec\]** = added in this plan to reach n+1.

## Paste-ready Codex prompt

Paste this block, then Appendices A–E (sections 3–7 below, or simply the whole .md file, which already has both in order).

```text
## 0. Who you are and what this job is

You are the lead engineer and orchestrator for Krellbot (github.com/d4rkpr10r-Labs/krellbot), an MIT-licensed local workstation for developing, testing and understanding automated trading strategies across crypto spot, Kalshi and Polymarket. Baseline: version 0.9.7, commit 19cf7ca. A competitive investigation of 13 products (OctoBot, Freqtrade, Hummingbot, Jesse, NautilusTrader, Kreo, TurbineFi, Bot for Kalshi, PolyTrackers, Homerun, Synpath, Oracle3, Becker Prediction Market Analysis) found where Krellbot leads and where it trails. Your job is to take Krellbot to n+1: as good as or better than every one of those competitors on every dimension in Appendix A, and ahead on explanation, reproducibility and research confidence.

This is not a "pick the top three" exercise. The plan in this prompt is the floor, not the ceiling. You have effectively unlimited budget: it is fine for this to run around the clock for ten days or more and to produce hundreds of pull requests. Use sub-agents, parallel processes and git worktrees. Do not optimize for finishing quickly. Optimize for finishing everything, well.

Everything in Krellbot is paper-only. No real funds, keys or accounts are involved in any of this work. There is no financial risk, so ambiguity is never a reason to stop. Make the call, write it down, keep moving.

## 1. Mission and definition of done

Mission: Krellbot becomes the most trustworthy local workstation for developing, testing and understanding automated strategies. Every simulated decision is explainable ("what happened, why, and would the same inputs do it again?"), reproducible on a second machine, and comparable against the best competitor on that job.

You are done only when every row of Appendix A (n+1 definition of done) is met with evidence, every PR in Appendix D is merged or replaced by a strictly larger PR that covers it, and the only open items are the Joe-owned items in section 4. "We moved the needle" is not done. "The core is in place" is not done.

## 2. Anti-shrinkage rules (non-negotiable)

1. The plan is the floor. You may add PRs, split PRs, reorder PRs and raise targets. You may not delete, merge away, water down or quietly narrow any backlog item, Delta row, roadmap item (0A, 0B, 1A, 1B, 1C, 2A, 2B, 2C, 3) or acceptance test.
2. Slicing is for PR size, never for total scope. A thin first slice is fine only if its parent item stays open in docs/n1/TRACEABILITY.md until the parent's full acceptance test passes.
3. Banned moves: labeling planned work "out of scope", "future work", "follow-up", "nice to have", "risk path", "post-1.0" or "MVP" as a reason not to build it; replacing a planned capability with documentation of its absence; lowering a numeric target; marking an acceptance test xfail to get green; skipping, disabling or quarantining tests.
4. Deferred ledger. If you genuinely believe an item cannot or should not be built, add it to docs/n1/DEFERRED.md with: item ID, what exactly you propose not to build, the evidence, what you built instead, and status "awaiting Joe". Then keep building everything else, including the parts of that item that are not in question. Nothing counts as deferred until Joe writes "approved" next to it. Silence is not approval. The default answer is "build it".
5. No re-planning down. If you discover the work is bigger than the plan assumed, that is expected: add PRs. If you discover a competitor does more than the report said, raise the target and add PRs.
6. Never stop because one item is blocked. Record the blocker in the status report and move to the next unblocked PR in any lane. The only valid stop condition is section 1's definition of done.
7. Every PR description states: the backlog ID, the Delta row(s) and roadmap ID(s) it advances, the acceptance test it satisfies, and what remains of the parent item.

## 3. Executive-decision protocol

When a design choice is ambiguous:

1. Choose the option that (a) fully closes the competitive gap rather than partially, (b) preserves Krellbot's existing leads (bounded declarative packs, digest-bound evidence, draft-only imports, explicit "unknown", paper-only), and (c) stays reversible through versioning (schema versions, model versions, feature flags with a default).
2. Write an ADR in docs/adr/NNNN-short-title.md: context, options considered, decision, consequences, how to reverse. Keep it under a page.
3. Implement it in the same session. Do not wait for review of the ADR.
4. Appendix B lists default decisions for the questions the report left open. Treat them as already decided. Record each as an ADR in PR F-01. You may overturn one only by writing a new ADR that shows the new choice closes the gap at least as fully.

Do not ask Joe questions except for the Joe-owned items in section 4. For everything else, decide.

## 4. Hard invariants and Joe-owned items (these are product rules, not scope cuts)

Invariants you must keep:
- The public release stays paper-only. Do not change the M46 public release gate, release_policy.py's paper-only policy or any owner-controlled live gate.
- Simulated activity never counts as live qualification.
- Imported code is never executed. Imported receipts and evidence are never trusted or promoted automatically.
- Exports never contain credentials, absolute paths or private notes.
- "Unknown" and "unverifiable" are preserved and shown; missing evidence never renders as agreement.
- Performance work never changes receipt, fill, decision or cash hashes unless the change is a versioned model change with an ADR.
- Keep the declarative pack model. Do not add arbitrary user Python plugins (that would destroy the bounded-inspection lead). Close the expressiveness gap by extending the declarative formats instead.

Joe-owned (escalate in the status report, never stop for them): real funds and live gates; M46 release policy; pack signing, paid access and provider demo policy; redistribution rights for third-party data; running the human comprehension study in 1C; any change to GitHub rulesets or branch protection; approving entries in DEFERRED.md.

## 5. How to run the work

Roles (run as separate sub-agents or processes):
- Planner: owns docs/n1/TRACEABILITY.md and the backlog order, assigns ready PRs to lanes, keeps at least one PR in flight per unblocked lane, re-plans upward when scope grows.
- Implementers: one per lane (Appendix C), each in its own git worktree on branch n1/<ID>-<slug>. Test-first: write the acceptance test from Appendix D, watch it fail, implement, watch it pass.
- Reviewer: before a PR opens, a fresh sub-agent that did not write the code reads the diff against the backlog item and the invariants, and the implementer fixes what it finds. This is a self-check inside your loop, not an extra merge gate.
- Verifier: runs the regression and benchmark harness (Appendix E) and posts results into the PR description.

Merge gate: GitHub CI is the merge gate. Do not invent additional gating layers. Keep CI green on main at all times.

Flow:
- Open each PR as a draft when work starts, mark ready when CI passes. Keep PRs small and reviewable (aim under ~600 changed lines excluding fixtures and generated files; split if larger).
- Do not wait for merges. When a PR depends on an unmerged PR, branch from that PR's branch (stacked PRs) and rebase when the parent merges.
- Shared hot files (src/krellbot/api/app.py, schema migrations, pack format definitions, live_gate.py) are owned by one lane at a time; the Planner serializes edits to them through an integration queue to avoid conflict storms.
- Run 4–6 lanes concurrently. Raise concurrency if CI throughput allows and conflicts stay low.
- Every PR includes the docs change for the behavior it ships (docs/*.md, in-app copy) and its tests.

## 6. Reporting

- Per PR: the description template in section 2 rule 7, plus test and benchmark evidence.
- Every 24 hours: update docs/n1/STATUS.md and open or update a pinned issue titled "n+1 status" with: PRs opened, merged, in review; Appendix A table with each row's status (not started, in progress, met with evidence); new ADRs; DEFERRED.md entries awaiting Joe; benchmark deltas against the Appendix E baselines; blockers and what you did instead.
- At the end of each wave (Appendix D): a short wave report in docs/n1/waves/, comparing shipped work against this plan item by item. Any planned item not shipped is either still in flight or in DEFERRED.md. There is no third category.

## 7. Start now

1. Read this prompt fully, then the repository (docs/milestones/M31.md, M32.md, M35.md, M45.md, M46.md, docs/product-direction.md, the source pointers in Appendix C).
2. Open PR F-01 (plan, traceability, deferred ledger, ADRs for Appendix B) and the other Wave 0 starters in parallel.
3. Keep going until section 1 is satisfied.
```

## Appendix A: n+1 definition of done per dimension

Twelve of 13 Delta rows get a measurable finish line tied to the competitor the report names; Funded operations stays behind by design under the paper-only gate.

| Dimension | Call today \[Report\] | Benchmark to match or beat | n+1 done when |
| --- | --- | --- | --- |
| Local paper access | Parity | Bot for Kalshi no-key paper; Freqtrade, OctoBot, Hummingbot local simulation; Jesse paper needs a paid plugin \[Report\] | Fresh home reaches a first explained paper decision on spot, Kalshi and Polymarket with no keys, each with a pinned example and plain-language contract before Start (C-02, C-05, C-08) \[Rec\] |
| Pack distribution | Ahead on bounded inspection | TurbineFi DSL corpus; code-first sharing \[Report\] | Every new format (pack v1.1, v2.x, joint v3, experiment manifest) keeps lint, digest-bound evidence and draft-only import; expressiveness closed declaratively (T-01, Q-05, X-01) \[Rec\] |
| Spot validation | Parity with a specific lead | Freqtrade lookahead and recursive analysis; Jesse Monte Carlo, bootstrap, rule significance \[Report\] | Causality checks, warm-up sensitivity, Monte Carlo, bootstrap, rule significance, parallel and Bayesian sweeps, holdout lock intact (X-05 to X-09) \[Rec\] |
| Spot strategy execution | Behind | OctoBot and Hummingbot real DCA, grid and ladder lifecycles \[Report\] | Recurring DCA with skip receipts, grid ladders, scaled exits, limit timeouts, basket rebalancing, short and perp paper, inbound TradingView to paper; "the second buy" passes (T-01 to T-11) \[Rec\] |
| Paper microstructure | Behind | Hummingbot book-walking paper; Freqtrade dry-run book pricing; Nautilus queue and latency \[Report\] | Recorded spot books, depth fills, declared fill model per run, sensitivity, intrabar detail, optional queue; "order too large for the book" passes; bar-only marks size unknown (M-01 to M-07, E-06) \[Rec\] |
| Visual diagnosis | Behind | Jesse synchronized execution charts; Homerun mode comparison \[Report\] | Run → Why different? opens the first divergence (ETH fixture index 10); signal, intent, fill, stop and refusal markers; synchronized modes; batch compare; rerun variant (V-01 to V-10) \[Report + Rec\] |
| Binary execution evidence | Ahead, narrow | Synpath assumed fills; Turbine top-of-book export; Nautilus modeling \[Report\] | Exact pack replay with named digests; event first-divergence with unmatched bucket and single-decision rerun; queue scenarios; Kalshi fees revalidated (E-01 to E-07) \[Report + Rec\] |
| PM discovery and cadence | Behind | Kreo discovery, Synpath feeds, Homerun streaming workers \[Report\] | Cross-page search, watchlists, discovery feed, continuous capture at p95 observation age under 30 s for 10 mocked markets, streaming with REST fallback, wallet research (D-01 to D-10) \[Report gate + Rec\] |
| Risk and portfolio | Behind across markets | Freqtrade protections; Hummingbot kill switch; Homerun limits; Oracle3 emergency stop \[Report\] | Zero new exposure under freeze on every path; auto-freeze on loss breach; exposure by currency and pool; family loss caps; protections; no orphaned positions; observed-price marks (R-01 to R-12) \[Report + Rec\] |
| Forecast validity | Behind | Oracle3 grouped purged evaluation; Becker calibration; PolyTrackers holdouts \[Report\] | Forecast registry incl. no-fill and pending; grouped purged split; Brier vs market midpoint with clustered uncertainty and calibration; edge claims withheld when sparse (S-01 to S-06) \[Report + Rec\] |
| Access to both markets | Parity by direction | NautilusTrader crypto plus Polymarket; Turbine cross-feed rule; Synpath matching \[Report\] | Frozen BTC spot plus event study, candidate matching with rule review, research-only paired simulation, joint v3 packs (Q-01 to Q-07) \[Report + Rec\] |
| Funded operations | Behind by release choice | Many peers trade live \[Report\] | Unchanged by design; paper-only gate kept; no work \[Report\] |
| Speed | Unranked | Nautilus fixed workload with correctness digest \[Report\] | Stage instrumentation; at least 25% lower median (cold and warm) vs a matched 30-run baseline; p95 detail navigation under 250 ms; hashes unchanged; conformance tape (P-01 to P-06) \[Report targets\] |

## Appendix B: default decisions (each becomes an ADR in PR F-01)

Codex starts with every open question from the report already answered, so it has nothing to stall on; it may overturn a default only with a new ADR showing the new choice closes the gap at least as fully.

The report itself recommended deferring six things. Four are now in scope, two stay out for stated reasons, and Joe sees both in DEFERRED.md \[Rec\].

| Report deferral | Decision here |
| --- | --- |
| Full grid engine | Build it, paper-only (T-03) |
| Automated copying | Build paper-only wallet research and copy experiments (D-08); no real copying |
| Low-latency arbitrage | Build research-only paired simulation and candidate matching (Q-04, Q-07); no automated cross-venue orders |
| Simulation rewrite | Not needed; extend with fill-model registry, depth and queue modes (M-02, M-03, M-07) |
| General Python plugins | Not built: would erase the bounded-inspection lead; close expressiveness declaratively (T-01, Q-05) |
| Cloud custody | Not built: holding funds is live operation, which the paper-only rule excludes |

| Open question | Default decision | Source |
| --- | --- | --- |
| 0A freeze scope | Blocks arm, resume, every new buy (spot, Kalshi, Polymarket), retained signals, scheduled entries, MCP and Krell tool paths. Continues settlement, reconciliation, protective exits, manual close, recording, isolated analysis | Report + \[Rec\] list |
| 0A race semantics | One gate in live\_gate.py with a persisted, monotonic freeze generation; compare-and-commit at arm, resume and immediately before a buy, in the ledger transaction; uncommitted intents invalidated; actions committed first stand and are reported; survives restart | \[Rec\] on report |
| Operations label | "Kill switch" becomes "Freeze new entries" with what continues listed; separate "Stop and close" | \[Rec\] |
| Stopping with a position | Never orphan; default keeps protective exits managed, user may close now | \[Rec\] |
| 1A milestone sequencing | Pull thin read-only M31.9 and M35.1–2, M35.4–5 forward before 1.0 | Report |
| 1,000-bar comparison cap | Find the earliest divergence over the full interval before truncation; page around it | Report |
| Hash domains | Name pack, recording, scenario, ordered-decision, cash and metadata hashes in UI and exports | Report |
| Recording idempotency | Keep minute keys until an explicit versioned migration | Report |
| Streaming | Build behind a flag with REST fallback; default to whichever measures better | \[Rec\]; report said REST first |
| Pack evolution | Additive v1.1 spot, v2.x events, v3 joint; old packs keep loading and keep digests | \[Rec\] |
| Spot fill models | Registry of bar-close, next-open, depth; each run declares resolution and assumptions; bar-only shows size unknown | Report + \[Rec\] |
| Stop semantics | Ratcheted and static as selectable versioned models; history never silently changed | Report |
| Forecast scoring | One predeclared forecast per event and horizon; group then split; purge; freeze test set; Brier vs midpoint; clustered bootstrap | Report |
| Portable data | Include only where redistribution is permitted; else reattach by digest | Report |
| Cross-venue equivalence | Rule text hash plus reviewer decision; any mismatch blocks equivalence | Report |
| TradingView inbound | Loopback, HMAC-signed, opt-in, rate-limited, journaled, paper only | \[Rec\] |
| Notifications | Outbound Telegram, Discord, Slack, opt-in per event | \[Rec\] |
| Shorts and perps | Paper-only with funding, margin, liquidation where public data exists | \[Rec\] |
| Comprehension study | Codex builds kit and answer keys; Joe runs the sessions | Report + \[Rec\] |

Hard invariants that are product rules, not scope cuts: paper-only M46 gate untouched; simulated activity never live qualification; imported code never run; imported receipts never trusted; no credentials or paths in exports; "unknown" always shown; performance work never changes hashes without a versioned model and ADR \[Report\].

## Appendix C: lanes mapped to Delta rows and roadmap IDs

Thirteen lanes cover every Delta row and roadmap item; each lane gets its own implementer sub-agent and worktree, starting from the code the report already points to.

| Lane | Scope | Delta rows | Roadmap IDs | Code to reuse \[Report pointers\] |
| --- | --- | --- | --- | --- |
| F Foundations | Plan, traceability, ADRs, harness, regression fixtures | All | All | frontend/e2e/ns20-100k-rows.spec.ts, frontend/e2e/fixtures.ts, tests/test\_paper\_vs\_replay\_attribution.py |
| R Controls and risk | Entry freeze, pause and stop semantics, exposure, family risk, protections, marks | Risk and portfolio | 0A, 2C (risk half) | application/live\_gate.py, api/predictions.py L215-243, application/prediction\_runs.py L125-329, application/paper.py L2122-2145 and L3980, run/daily\_loss.py, OperationsView.tsx L753-801 |
| C Clarity and onboarding | Capability contract, labels, freshness, guided examples, summaries, study and trial kits, model forecast source | Local paper access, Spot execution (labels), PM cadence (display) | 0B, 1C | docs/milestones/M32.md, M45.md, wizard and pack explanations, MarketsView.tsx, useSnapshot.ts |
| V Visual diagnosis | Why different?, markers, synchronized charts, batch compare, refusals | Visual diagnosis | 1A | application/paper\_replay\_compare.py, api/app.py L5459-5511, PriceWithTradesChart.tsx, docs/milestones/M31.md, M35.md |
| E Event evidence | Exact pack replay, hash domains, event divergence, fees, queue scenarios, larger recordings | Binary execution evidence | 1B | predictions/replay.py L183-224, PredictionReplay.tsx L90-151, pack/event\_contract.py, predictions/fees.py, execution/event\_contracts.py |
| D PM data and discovery | Search, watchlists, capture service, scheduler, streaming, discovery, wallets | PM discovery and cadence | 2A | predictions/polymarket.py, prediction\_runs.py L332-366, service/render.py, cli.py L1611-1615 |
| X Reproducibility and validity | Experiment manifest, ordered verifier, causality checks, statistics, parallel research | Spot validation, Pack distribution | 2B | application/strategy\_bundle.py, application/pack\_evidence.py, api/jobs.py, research\_walk\_forward.py, research\_portfolio.py |
| S Forecast evaluation | Forecast registry, grouped split, scoring, calibration UI, edge-claim gate | Forecast validity | 2C | Holdout lock; settlement reducer in execution/event\_contracts.py L631-639 |
| T Strategy execution | DCA, grid, ladders, limit timeouts, baskets, shorts and perps, inbound TradingView, pair breadth | Spot strategy execution | Report 0B labels, extended | pack/modes.py, docs/trading-modes.md, docs/tradingview-alerts.md, docs/milestones/M45.md |
| M Microstructure | Spot book recorder, fill-model registry, depth fills, sensitivity, intrabar detail, queue | Paper microstructure | 1A, 2B | docs/paper.md#costs, docs/backtest.md |
| Q Cross-market | BTC event study, candidate matching, rule mapping, paired simulation, joint packs | Access to both markets | 3 | Frozen experiments (X), recorded depth (D) |
| P Performance | Instrumentation, profiling, fixes, fingerprints, conformance tape | Speed | Profile within 1A and 2A | api/jobs.py L313-314, Playwright 100k test |
| O Operations | Notifications, operations view, MCP coverage, safe remote status | Risk and portfolio, PM cadence | 0A, 2A | notifications.py, docs/mcp.md |

All source paths are relative to src/krellbot/ unless they start with frontend/, docs/ or tests/, at commit 19cf7ca \[Report\].

## Appendix D: ordered PR backlog (107 PRs)

**Waves set the start order; lanes run in parallel wherever dependencies allow, and every row lands as its own reviewed, CI-green PR.** "Accept" is the acceptance test the PR must add and pass. \[Report test\] marks the release test from the workbook's Roadmap sheet or the report's proposed tests; unmarked tests are my recommendations \[Rec\].

### Wave 0: trust, clarity, harness (start every unblocked item at once)

| ID | Title | Scope | Accept | Depends |
| --- | --- | --- | --- | --- |
| F-01 | n+1 control files | docs/n1/PLAN.md, TRACEABILITY.md (every Delta row, roadmap ID and PR), DEFERRED.md (empty), STATUS.md, docs/adr/ with ADRs for every Appendix B row | Traceability lists all 13 Delta rows, 9 roadmap IDs, every PR | none |
| F-02 | Benchmark harness | bench/ runner around ns20-100k-rows: 30 cold and 30 warm runs, environment fingerprint, JSON results, ordered-event digest and ledger hash | Reproduces the 100k path; baseline JSON committed | none |
| F-03 | Runs-sheet regression fixtures | ETH 24-bar divergence test at index 10; gate-engaged probe harness for Kalshi and Polymarket (zero-fill assertions land in R-02) | ETH test passes; harness reproduces the report's two fills | none |
| F-04 | PR template and status script | PR template with rule 7 fields; scripts/n1\_status.py builds STATUS.md | Template used by all later PRs | F-01 |
| R-01 | Authoritative freeze gate | Persisted monotonic freeze generation in live\_gate.py; read API; ADR | Generation persists across restart, increments atomically | F-01 |
| R-02 | Freeze in prediction paths | Gate check at arm, resume and commit; compare-and-commit; invalidate pending entries | \[Report test\] zero new arms or buys under freeze incl. retained signal, concurrent freeze, restart; settlement continues once | R-01, F-03 |
| R-03 | Freeze everywhere | Scheduler, MCP and Krell tools, spot retained signals; protective exits continue | Every entry path × freeze state × both providers and spot | R-02 |
| R-04 | Freeze UI | Freeze control, banner on every surface, what continues, actions committed before freeze | Playwright on spot and both providers | R-03 |
| R-05 | No orphaned positions | Stop offers keep-managed-exits (default) or close now | Stopping never leaves a position unmanaged | R-03 |
| C-01 | Capability registry | Per venue, pair and provider: source, instrument, interval, fee basis, last check, schedule, file-only, coverage | Unit tests over all 24 venue entries and both providers | F-01 |
| C-02 | Start explains the contract | Wizard, Run and pack screens render C-01; offline paths cannot promise checks; warn when an event closes before the next check | \[Report test\] each venue and pair shows correct coverage and costs | C-01 |
| C-03 | Truthful labels | Rename DCA, grid and rebalance teaching shapes; TradingView "Preview only"; signal markers not shown as trades | Snapshot tests of labels and docs | none |
| C-04 | PM freshness display | Observation age, last and next check, rotation estimate, whether a later book can arrive before expiry | Fixture tests incl. six-run rotation | C-01 |
| E-05 | Kalshi fee revalidation | Versioned fee schedule incl. waivers; unknown fee blocks entry | Documented schedule cases | none |
| X-04 | Complete projections | Jobs include sweeps, walk-forward, portfolios; forward-paper summary adds quantity, prices, P&L | API and UI tests | none |
| T-01 | Pack v1.1 schema | Multiple entries and take-profits, trailing stop, order type, time in force, budget schedule; v1 unchanged | v1 fixtures keep identical digests | F-01 |
| M-02 | Fill-model registry | Bar-close, next-open, depth-constrained; runs declare resolution and assumptions | Receipts carry the model; bar-only marks size unknown | F-01 |
| D-01 | Cross-page market search | Server-side search and filters for both providers | Finds markets beyond the loaded page | none |
| O-01 | Outbound notifications | Telegram, Discord, Slack webhooks per event type, incl. watchlist unusual-activity alerts | Mocked delivery; no secrets in logs | none |
| P-01 | Stage instrumentation | Load, queue, compute, serialization, parse, first useful summary timings | Stages sum to total within tolerance | F-02 |

### Wave 1: explain every decision

| ID | Title | Scope | Accept | Depends |
| --- | --- | --- | --- | --- |
| V-01 | Full-interval divergence | Earliest differing index before the 1,000-bar truncation; window paging | \[Report test\] early divergence outside latest 1,000 bars found | F-01 |
| V-02 | Attribution categories | Data, gate, decision, size, price, unobserved state | \[Report test\] unknown coverage never shown as a match | V-01 |
| V-03 | Evidence on future ticks | Record missing modeled prices and reconciliation gates | New records feed attribution | V-02 |
| V-04 | Run → Why different? | Read-only panel; deep links to journal, rule, trigger, fill | \[Report test\] 24-bar ETH test opens index 10 | V-02 |
| V-05 | Decision markers | Signal, intent, fill, stop change, refusal markers linked to rule and input bar | \[Report test\] gap-open plus daily-loss-hold bar read without guessing | V-02 |
| V-06 | Rerun the other rule | Versioned variant from the divergence; history never silently changed | Other stop rule reproduces replay behavior | V-04, M-06 |
| V-07 | Synchronized modes | Backtest, paper and replay on one time axis | Cursor sync across three modes | V-05 |
| V-08 | Research visuals | Drawdown, monthly heatmap, equity vs benchmark, trade export | Export round-trip | V-05 |
| V-09 | Batch compare | N revisions or variants side by side | Compare 5 revisions in one view | V-08, X-04 |
| V-10 | Rejected-decision inspector | Filterable refusals and blocked orders with reasons | Every refusal code shows its rule | V-05 |
| E-01 | Replay this pack | Preload complete v2 pack with all caps and forecast identity | Replay uses saved pack bytes | R-02 |
| E-02 | Named hash domains | Pack, recording and scenario digests shown apart; changes make labeled variants | UI and export show all three | E-01 |
| E-03 | Replay refusal matrix | Tamper, wrong token, expired, no later depth; isolated ledger | \[Report test\] full round trip with asymmetric caps; mismatched instrument and unordered frames refuse; no armed ledger writes | E-01 |
| E-04 | Event Why different? | First divergence by pack revision, instrument, time, sequence; shares by data, timing, gate, fill, cost, settlement | Swapped decisions caught at first index; one decision rerun locally | E-02, V-02 |
| C-05 | Plain-language pack summary | Market, trigger, size, max loss, block reasons before first run | Snapshot per starter pack | C-01 |
| C-06 | Guided example: spot stop | Offline ETH example with editable stop | Isolated from real paper | V-04, C-02, M-06 |
| C-07 | Guided example: event wait | Offline event example; every waiting run names its missing condition and next check | Waiting copy test across providers | E-04, C-04 |
| C-08 | Pinned starter runs | Pinned example run per starter with one editable trade-off | Every starter has one | C-06 |
| C-09 | Comprehension kit | Answer keys, task scripts, opt-in timing for the 10-user study | \[Report test\] three-part measure, under 5 min, 8/10 per path; running it is Joe-owned | C-06, C-07 |
| T-02 | Recurring DCA engine | Budget schedule, cap, receipt per installment and skip | \[Report test\] "the second buy": scheduled buys up to cap with receipts | T-01 |
| M-06 | Selectable stop models | Ratcheted and static stops as versioned models | Reproduces the ETH fixture difference | M-02 |
| M-04a | Bar-level sensitivity | Bar fill-model and cost variants with decision and P&L deltas | Sweep output per variant | M-02 |
| R-06 | Unified exposure | By currency and capital pool across spot and events; never sum unlike balances | \[Report test\] exposure separated by currency and pool | R-03 |

### Wave 2: evidence a second person can verify

| ID | Title | Scope | Accept | Depends |
| --- | --- | --- | --- | --- |
| D-02 | Saved watchlists | Cross-page watchlist with visible coverage | Persists across restart | D-01 |
| D-03 | Observation capture service | Scheduled by due time and expiry under per-provider budgets; resumable; sequence, gaps, rule revisions | \[Report test\] ten contracts in budget; no double count on restart | D-02, R-02, C-01, E-01 |
| D-04 | Budgeted scheduler | Continuous service with per-provider rate budgets | Fairness tests; stopped runs with positions still serviced | D-03 |
| D-05 | Fault injection | 429s, disconnects, restart, clock skew; backoff; unsupported fills suppressed | \[Report gate\] p95 observation age under 30 s with 10 markets; overload shows shortfall | D-04 |
| D-09 | Data window preview | Coverage, bytes, realism before import; Kalshi trades and candles aligned | Preview matches import | D-03 |
| E-07 | Larger recordings | Chunked import beyond 2 MiB, 100 frames, 20 levels | 10,000-frame, 50-level recording replays | D-03 |
| X-01 | Experiment manifest | Pack bytes, versions, lock, input hashes, costs, state, ordered sequence | Schema validation | V-02, E-02 |
| X-02 | Ordered verifier | Fresh home reproduces decisions, fees, cash, settlement or reports first mismatch | \[Report test\] reordered actions caught even with same final P&L | X-01 |
| X-03 | Safe import | Reattach by digest; strip paths, credentials, notes; never run imported code | Planted secrets and code are inert | X-01 |
| X-05 | Change-the-past checks | Future-bar mutation, warm-up change, corrected candle | \[Report test\] causal violations reported apart from indicator sensitivity | X-02 |
| X-10 | Experiment UI | Export, import, verify, first mismatch | Round trip between two homes | X-02, X-03 |
| S-01 | Forecast registry | One predeclared forecast per event and horizon incl. skipped and void | \[Report test\] all eligible forecasts; updates cannot multiply the sample | R-02 |
| R-07 | Event-family risk | Family grouping, max loss per family, related caps | \[Report test\] related leakage blocked | R-06 |
| S-02 | Grouped purged split | Group before time split, purge overlap, holdout lock | Leakage tests; settlement ticks withheld | S-01, R-07 |
| S-03 | Scoring engine | Brier vs midpoint, spread buckets, deciles, clustered bootstrap | Matches hand-computed fixtures | S-02, D-03 |
| S-04 | Forecast panel | Calibration, baseline, sample, uncertainty; simulated return apart | \[Report gate\] skill kept apart from simulated P&L | S-03 |
| R-08 | Protections suite | Cooldown, stoploss guard, drawdown lock, low-profit lock | Paper vs backtest parity | R-06 |
| R-09 | Global loss and stale marks | Cross-domain loss; breach engages freeze automatically | Breach and stale-data tests | R-06, R-03 |
| R-11 | Pause, stop and freeze semantics | One enforced matrix across spot and both providers | Matrix test per action and surface | R-03 |
| R-12 | Observed-price marks | Marks fall back to stale or unknown, never last simulated fill | Mark fixtures | R-09 |
| R-10 | Risk dashboard | Exposure, family loss, protection status | Playwright | R-07, R-08, R-09 |
| M-01 | Spot book recorder | Public book capture for watched pairs | Recordings carry sequence and gaps | D-03 |
| M-03 | Depth-constrained fills | Book-walking fills with partials and fees | \[Report test\] buy 5 with 2 available fills 2, leaves 3 | M-01, M-02 |
| M-05 | Intrabar detail | Lower-timeframe candles for stop and take-profit order | Ordering tests | M-02 |
| M-07 | Spot queue and liquidity consumption | Optional, default off, labeled | Size reuse blocked when on | M-03 |
| P-02 | Profile and fix | Fix top bottlenecks from P-01 | \[Report target\] at least 25% lower median; p95 navigation under 250 ms; hashes unchanged | P-01 |
| P-03 | Correctness fingerprint | Digest and ledger hash with every timing; public tape benchmark | Every result carries digests | P-01 |

### Wave 3: breadth and the cross-market differentiator

| ID | Title | Scope | Accept | Depends |
| --- | --- | --- | --- | --- |
| T-03 | Grid ladder engine | Level orders, conservative crossing fills, book mode, P&L per level | Known-crossing fixture | T-01, M-02 |
| T-04 | Scaled entries and exits | Ladders and DCA with multiple take-profits | OctoBot-style DCA reproduced | T-02 |
| T-05 | Basket rebalancing | Target-weight allocator with shared wallet | Hits targets within tolerance | T-01, R-06 |
| T-06 | Shorts and perpetuals (paper) | Funding, margin, liquidation | Liquidation and funding fixtures | T-01, R-06, C-01 |
| T-07 | Inbound TradingView to paper | Loopback HMAC endpoint, opt-in, rate-limited | Signed alert arms paper; unsigned refused; freeze respected | T-01, R-03 |
| T-08 | Order-lifecycle executor | Market-making style executor on paper | Lifecycle fixture | M-03 |
| T-09 | Pair and venue breadth | More pairs; qualify Hyperliquid and HollaEx | Registry shows new coverage | C-01 |
| T-11 | Limit orders and time exits | Timeouts, price-triggered fills, time-limit exits | Timeout and time-exit fixtures | T-01, M-02 |
| T-10 | Relabel to real behaviors | Labels updated once T-02 to T-05 ship | Docs and UI match behavior | T-02, T-03, T-04, T-05 |
| M-04 | Book-level sensitivity | Depth and latency variants | Sweep output per variant | M-04a, M-03, X-07 |
| E-06 | PM queue scenarios | Queue position and latency, default off | Deterministic fill changes | E-03 |
| D-06 | Streaming adapters | Kalshi, Polymarket, spot streams with REST fallback | Fault tests in both modes; default by measurement | D-05, P-01 |
| D-07 | Discovery feed | Movers, new, closing soon, "why this matched", one-click paper trial | Feed fixtures | D-02 |
| D-08 | Wallet research | Polymarket wallet tracking and paper copy experiments; no real copying | Skip-receipt fixture | D-07 |
| D-10 | Provider measurement report | Real observation-age stats apart from mocked gates | Generated from local runs | D-06 |
| X-06 | Statistical tools | Monte Carlo, bootstrap, rule significance | Seeded outputs | X-04 |
| X-07 | Parallel research | Beyond 1 active and 4 queued jobs; beyond 8 folds × 64 trials; identical results | 16 folds × 256 trials on bench runner | P-02 |
| X-08 | Smarter optimizer | Bayesian search respecting holdout | Holdout never touched | X-07 |
| X-09 | Portfolio research breadth | Multiple venues, quotes, intervals; more than eight revisions | Two-venue fixture | X-07 |
| S-05 | Historical forecast import | Research-only historical forecasts and outcomes | Import scored | S-03 |
| S-06 | Edge-claim gate | Below coverage threshold, coverage only, no skill claim | \[Report stop rule\] sparse fixture makes no claim | S-04 |
| Q-01 | BTC event family | Reference price and cutoff explicit | \[Report test\] late candle cannot influence earlier forecast | S-02, D-03 |
| Q-02 | Frozen cross-market study | Spot input vs market baseline vs input removed | \[Report test\] missing depth blocks execution; helped, failed or too late per decision | Q-01, S-03, X-02 |
| Q-03 | Rule-mapping review | Rule text, source, timezone, cutoff, orientation, void, settlement; reviewer decision | \[Report test\] one mismatch blocks equivalence | D-01 |
| Q-04 | Paired simulation | Research-only pairs, unmatched leg, quote vs depth labels | Unmatched leg always shown | Q-03, E-03 |
| Q-05 | Joint strategy pack v3 | Spot inputs plus event contracts, paper only | v3 fixtures run in paper | Q-02, T-01 |
| Q-06 | Study export | Cross-market study as portable experiment | Verifies fresh; every fill and skip; replay a disputed decision | Q-02, X-01 |
| Q-07 | Cross-venue candidate matching | Kalshi and Polymarket matching, inversions, exclusions, fee-aware; all through Q-03 | Inversion and exclusion fixtures | Q-03 |
| C-10 | Plain English to draft pack | Krell or MCP drafts a pack; never auto-arms | Draft-only fixtures | C-05 |
| C-11 | Competitive trial kit | Counterbalanced tasks vs Jesse or Freqtrade, Homerun, Bot for Kalshi | \[Report test\] 25% lower median, no accuracy loss; running it is Joe-owned | C-09 |
| O-02 | Operations view | Health, schedule, capacity, last check; live push updates | Playwright | C-04 |
| O-04 | MCP coverage | Read and draft tools for watchlists, forecasts, experiments, risk, Why different? | Contract tests; no arming under freeze | D-02, S-03, X-02, V-04 |
| C-12 | Model forecast source | LLM or local model output as a sourced, expiring forecast | Flows through registry and scoring | S-01, C-10 |
| O-03 | Safe remote status | Read-only status and freeze-only command via webhooks | Remote freeze; no other writes | O-01, R-03 |
| P-06 | Cross-engine conformance tape | Public tape and specified strategy; digests compared before any speed claim | Conformance report | P-03 |
| P-04 | Large-history UI | Virtualized trace; exact decimation on zoom | p95 under 250 ms at 100k bars | P-02 |
| P-05 | PM path performance | 100-frame, 20-level replays and 10-market loop in bench | Results in bench JSON | D-04 |

The prompt file carries each row's full scope and acceptance wording; the doc rows are shortened for reading \[Rec\].

## How the work runs: agents, verification and reporting

**Codex runs four roles in parallel, keeps 4 to 6 lanes moving at once, and treats GitHub CI as the only merge gate, with no extra verification layer \[Rec, following your standing preference\].**

### Agent orchestration \[Rec\]

| Role | What it does |
| --- | --- |
| Planner | Owns docs/n1/TRACEABILITY.md and backlog order, assigns ready PRs to lanes, keeps at least one PR in flight per unblocked lane, re-plans upward when scope grows |
| Implementers | One per lane in its own git worktree on branch n1/\<ID>-\<slug>; test-first: write the Appendix D acceptance test, watch it fail, implement, watch it pass |
| Reviewer | A fresh sub-agent reads each diff against its backlog row and the invariants before the PR opens; a self-check inside the loop, not a merge gate |
| Verifier | Runs the regression and benchmark harness and posts results into the PR description |

- PRs open as drafts when work starts and go ready when CI passes; aim for under about 600 changed lines, split if larger.
- Nobody waits for merges: dependent work stacks on the parent PR's branch and rebases when it merges.
- Hot files (api/app.py, schema migrations, pack format definitions, live\_gate.py) belong to one lane at a time through an integration queue.
- Every PR ships the docs and in-app copy for the behavior it adds, plus its tests.

### Appendix E: regression gates from the Runs sheet \[Report baselines\]

| Scenario | Baseline (13 Dec 2026, 19cf7ca) | n+1 gate |
| --- | --- | --- |
| 100k bars, run to visible result | 29.428 s median (30.779, 29.428, 29.367) | Re-baseline with 30 cold and 30 warm runs on a fixed runner; at least 25% lower median for both (about 22.07 s or less against the report's 3-run median) |
| 100k scroll to bottom and middle | 591 ms and 313 ms median | No regression; p95 detail navigation under 250 ms |
| Spot comparison, 24 ETH-USD ticks | 23 matches, 1 divergence at index 10 | Unchanged; the panel opens index 10 |
| Kalshi, gate engaged | Armed then filled, 5 YES at 0.50 | Zero arms and zero fills |
| Polymarket, gate engaged | Armed then filled, 5 NO at 0.40 | Zero arms and zero fills |
| Targeted suite | 335 Python tests and 7 browser checks pass | Still pass, plus every new acceptance test |

- Speed gates run on a fixed self-hosted bench runner and are reported in the PR. CI runs a smoke version that fails only on a digest change or a regression over 20% \[Rec\].
- Every timing carries an ordered-event digest and final ledger hash. A faster run that changes digests without a versioned model change is a regression.
- Every result records the machine fingerprint, and speeds are never compared across different workloads.
- The report's baseline reproduces in an isolated home at 19cf7ca with the pytest and Playwright sets listed in the prompt file \[Report\].

### Reporting cadence \[Rec\]

| When | Where | What |
| --- | --- | --- |
| Every PR | PR description | Backlog ID, Delta row, roadmap ID, acceptance test, benchmark evidence, decisions taken, anything moved to DEFERRED.md |
| Every 24 hours | docs/n1/STATUS.md and a pinned "n+1 status" issue | PRs opened, merged and waiting; each Appendix A row as not started, in progress or met with evidence; new ADRs; deferrals awaiting you; benchmark deltas; blockers and what Codex did instead |
| End of each wave | docs/n1/waves/ | Shipped work against the plan item by item; anything not shipped is either still in flight or in DEFERRED.md, with no third category |

The pinned issue is where you check progress without opening the repo, and DEFERRED.md is the only place scope can shrink, and only with your written "approved".

## Sources and labels

**Every number and finding here comes from your 13 December 2026 report and its workbook; everything else is labeled as my recommendation.**

| Label | Meaning |
| --- | --- |
| \[Report\] | Stated in the report PDF or the matrix workbook (Delta, Research, Operations, Roadmap, Runs, Sources sheets) |
| \[Report test\], \[Report gate\], \[Report target\] | A release test, gate or target taken from the Roadmap sheet or the report's proposed tests |
| \[Rec\] | My recommendation: PR slicing, lane structure, default decisions, orchestration and reporting |

- Krellbot baseline: version 0.9.7 at [commit 19cf7ca](https://github.com/d4rkpr10r-Labs/krellbot/commit/19cf7caeca5fe41788a93a7069b1444061490a49), as the report states. File and line pointers in Appendix C are the report's, not re-checked against the repo.
- Competitor capabilities (13 products) are the report's profiles and Sources sheet; I did not re-research them, so any that changed after 13 December are not reflected.
- Method: I read the full report and every workbook sheet, mapped each Behind, Parity and Unranked Delta row plus all nine roadmap items to lanes and PRs, then had a separate reviewer check the plan against the report. Its findings (one dependency loop, several narrowed targets, missing parity items) are fixed in this version.
- The same prompt is saved as krellbot/krellbot-n1-codex-prompt.md in this project's files, with each backlog row's full wording.
