# Krellbot product direction

## Goal

Krellbot is **a local workstation for spot crypto strategies and binary event contracts**.
The open-source Python engine and local React workstation run on the
operator’s machine. The hosted service never receives exchange keys. Execution is
deterministic under declared inputs; every material decision leaves a
receipt in the local journal.

Dark Prior Labs uses `d4rkpr10r-Labs` for maintained infrastructure and
the community index. Keep legal and copyright attributions accurate.
Migrate pinned URLs, discovery, docs and tests together so existing homes
can still find community packs.

The website distributes the engine and offers an optional subscription.
It is not in the trading loop and never holds operator funds or venue
credentials.

## Who it is for

1. **Primary (co-equal for the V1 front door):** the self-directed trader
   who wants automation they can inspect, reproduce, and operate under
   explicit controls — and **newcomers** who should feel a paper-first
   default path (free starter → paper arm → Run status) without inventing
   live performance or needing a paid account. V1 first-run aims at a
   **full-screen Krell wizard** (mascot-led steps → free starter → Start
   paper run → honest status → win) with almost no text and **no**
   workstation chrome until setup is done (see M26; supersedes the M25
   coach-overlay pattern while keeping the paper-arm win). Power tools
   stay in the same binary behind More / Advanced after the wizard
   (see M24); there is no Beginner / Power mode toggle.
2. **Still secondary for monetization stories:** operators who later
   deepen into Studio, Research, Deploy, paid packs, or live readiness
   after the paper path feels clear.

## Earn (disclosed)

Monetization is optional and separate from the free engine:

1. **Exchange fee share / referral** — disclosed attribution when an
   operator creates or links an exchange account through a Krellbot
   referral path.
2. **Maintained catalogue** — $39/month. Starter and community packs
   remain free, including live use when separately qualified. A subscription
   buys catalogue access. Park per-pack sales and creator revenue share.
   Alerts never need exchange keys off-machine.

Under the [20 December decisions](milestones/OWNER-2026-12-20.md), Stripe’s
portal handles cancellation and payment management. Cancellation keeps
access through the paid period. Offer a 14-day refund window for the
initial subscription purchase. Process refunds through Stripe and remove
the in-app per-pack refund form.
A full refund revokes the entitlement. Preserve statutory consumer rights
and obtain legal review of digital-content consent and withdrawal wording
before publication.

Require server-side payment verification, installation-bound claims and
replay protection. A redirect alone grants nothing. Keep test and
production keys, webhooks, stores and identities separate. Preserve paid
provenance across drafts, snapshots, renames, removal of the source and
restart. On lapse or revocation block new paid-pack exposure while
preserving reconciliation, protective management and permitted exits.

## Non-negotiable rules

- The **OS keychain** is the supported default. For spot developer
  overrides, a complete `KRELLBOT_<VEN>_KEY` and `KRELLBOT_<VEN>_SECRET`
  pair takes precedence over the keychain. A partial pair in either source fails
  closed. With neither source set, `KRELLBOT_<VEN>_KEYFILE` selects a
  plaintext file. POSIX disallows group and other permission bits. Windows
  requires a venue-specific acknowledgement in `run/plaintext-ack`. Environment values
  can be inherited by child processes and files can enter backups. Keep
  credentials out of logs, telemetry and diagnostics. Disclose precedence
  and limitations in setup and Settings. Kalshi keys stay keychain-only.
- Never present backtests, fixtures, or rehearsals as **market
  performance**.
- No returns promises. Packs are tools, **not personalized advice**.
- **Live arm only by a human in the web workstation** (typed confirmation).
  Saving Settings or setting an environment variable cannot enable it.
  D18 makes `KRELLBOT_ENABLE_LIVE` deny-only. Zero and invalid values
  block live orders. Unset leaves every other gate in force. Containers
  explicitly set zero. Reject mixed paper/live arms on the same venue.
  The CLI stays plumbing — launcher, scheduler entry, diagnostics — not a
  user feature surface (`AGENTS.md`).
- Telemetry stays **opt-in** and egress is disclosed accurately
  (`docs/telemetry.md`).
- Unknown order outcome means **reconcile, never blindly resubmit**.
- Preserve strategy-owned versus external inventory separation and
  Decimal accounting.
- Billing/store failure must not prevent risk reduction, exits,
  historical export, or diagnostics.
- `PAPER_ONLY_RELEASE` stays `True` on `main` and in public builds until M46.E13.
  Only the owner flips it: first on a release branch, for the `1.0.0-rc.N`
  builds that go to named testers
  ([M46.E9](milestones/M46.md)), and on `main` only at the 1.0 gate
  (M46.E13). Preserve existing beta tags. Follow them with the public
  paper-and-sales release `0.10.0`, restricted qualification builds
  `1.0.0-rc.N`, then `1.0.0` only after successful qualification.

## Delivery sequence (phases)

Phases are milestone files `M19`–`M23` (P0–P4). In-flight `M14`–`M18` are
not rewritten by this roadmap; finish or park them on their own terms.
Do not start phase engineering until the owner merges the roadmap PR.
**M24** (Beginner-default front door) is a V1 UX milestone that rebalances
workstation disclosure and copy without rewriting P0–P4 gates.
**M25** (First-run activation walkthrough) replaced the passive tour with
do-first paper-arm activation on top of M24 IA.
**M26** (Full-screen Krell first-run wizard) supersedes the M25
hotspot-over-cockpit coach: Krell walks the user through paper setup
before any workstation chrome mounts.

| Phase | Milestone | Theme | Gate (summary) |
| --- | --- | --- | --- |
| P0 | M19 | Evidence / trust | Outsider installs with no platform warning and can reproduce a pack |
| P1 | M20 | Live from web (Kraken and Coinbase) | M46 Live Test A and B evidence for both venues |
| P2 | M21 | Paid 1.0 | M46 subscription and entitlement gates. M21.6 retention is a post-1.0 business milestone under D10. |
| P3 | M22 | Agent-ready | Agent completes paper path; policy refuse is journaled |
| P4 | M23 | Distribution | 100 paying + a second revenue line > $1k/mo |
| V1 UX | M24 | Beginner-default front door | Newcomer completes starter → paper arm → Run without Studio; power via More/Advanced |
| V1 UX | M25 | First-run activation walkthrough | Interactive coach → consumer cards → paper arm → honest status → brief win |
| V1 UX | M26 | Full-screen Krell first-run wizard | Mascot-led full-screen setup → paper arm → honest status; shell mounts after win/skip |

**1.0 is live and paper.** P1 (live from the web) and P2 (paid) both gate
1.0 ([M46](milestones/M46.md), decision D1). Live Test A and Live Test B in
M46 are where P1's gate is met.

## Spot venue scope

Kraken and Coinbase both require qualification for 1.0. Binance stays
paper and fake-only until after 1.0, when [M27.5](milestones/M27.md)
may proceed. The public paper release stays fenced. No live margin,
derivatives, leveraged execution or autonomous live authorization.
N+1 may extend declarative schemas, research and paper simulation without
changing existing pack semantics or becoming a 1.0 prerequisite. Hosting
operator keys, paid signal ads, personalized advice and CLI user features
remain excluded.

## Platform expansion proposal

[M29](milestones/M29.md) proposes reproducible research (run identity,
dataset manifests, risk metrics, complete sweep trial ledgers,
walk-forward), verifiable pack evidence and one entitlement read path;
headless alerts are M28.1 and M28.19 in [M28](milestones/M28.md). All of
it is local and free. Hosted services, tiers and
pricing stay owner decisions; see
[platform-initiative.md](platform-initiative.md) and ADRs 0002–0004.

## Prediction markets

Operators can browse Kalshi and Polymarket public data, run a forecast against native executable depth with simulated cash, and reconcile positions against the provider’s final result. These local runs record decisions, fees and settlement evidence. A captured series of books can be replayed offline. The workstation keeps spot packs and event-contract packs in their own formats. [Prediction markets walkthrough](prediction-markets.md) · [Event-contract architecture](adr/0005-event-contracts.md)

[M43.15](milestones/M43.md) permits authenticated Kalshi demo and optional
production read-only access with strictly separate endpoints. Interactive
demo validation remains owner-controlled. No production prediction orders.
Read-only Polymarket wallet research cannot sign or submit transactions.

## Preserved engineering requirements

- One shared application/domain implementation for GUI and CLI plumbing;
  no separate GUI trading semantics.
- Free and user-authored strategies work without a paid account.
- Deterministic execution; generative AI does not choose orders or
  override risk in the execution path.
- User actions have typed results, state transitions, audit records, and
  truthful error presentation.
- Preserve v1 JSON strategy semantics while extending the versioned
  representation.
- Extend the frozen distribution incrementally; no mandatory
  desktop-shell rewrite.
- UI work follows `docs/design-system.md` (contract
  `KRELL-SIGNAL-20261010`).

## Market context

See `docs/market-position.md` (one page). Ambiguity resolves toward
**custody, correctness, and honesty**.

## Design reference (KRELL-SIGNAL-20261010)

All product UI work follows the owner-approved Signal + Krell Asset Pack
v2 design, contract `KRELL-SIGNAL-20261010`. The portable design contract
lives in `docs/design-system.md`; its tokens, fonts, shell composition
and asset rules are binding for every new or newly scoped frontend task.
Reference compositions are consulted from the approved reference kit
(staged outside this repository); this document does not duplicate
reference paths or private host locations.
