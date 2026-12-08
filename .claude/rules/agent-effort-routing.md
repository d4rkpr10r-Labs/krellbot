# Krellbot: agent dispatch and reasoning effort

This is a standing operational policy for every Claude Code session in this
repository. It is the explicit instruction to set reasoning effort on every
agent dispatch: the session applies it without being told an effort level
for each agent. `AGENTS.md` still decides what work exists, how it is done
and how it merges. This file decides who does it, on which model, at which
effort, and how. It adds two merge conditions of its own. A review this
rule requires finishes before auto-merge is enabled. No agent enables
auto-merge on a PR that edits `.claude/`.

## Policy

### Objective

Automatically assign each substantive task to the appropriate existing agent
role, model, reasoning effort, and execution strategy. Maximize correctness,
product alignment, and merge-ready outcomes; minimize unnecessary complexity.
Accuracy takes precedence over cost and speed, but additional reasoning or
agents must have a demonstrable purpose.

This rule governs dispatch, not product requirements. Preserve existing
Steward, Orchestrator, Implementer, Reviewer, approval, worktree, and merge
policies. Explicit user instructions take precedence.

### 1. Classify before dispatch

Before spawning an agent or beginning substantive work, identify the
requested outcome, role, scope, affected invariants, acceptance criteria, and
risk of an incorrect result. Inspect existing code, tests, and relevant
project decisions before assuming new functionality is necessary. Prefer
existing agent definitions and the smallest independently verifiable task.
Do not delegate trivial lookups solely to satisfy a distribution target.

### 2. Route by role and complexity

| Role / responsibility | Default effort | Escalation |
| --- | --- | --- |
| Steward / North Star alignment | xhigh | max for consequential product or architectural conflicts |
| Orchestrator / task decomposition and integration | xhigh | max for ambiguous dependencies or high-risk integration |
| Implementer / mechanical or explicitly bounded change | medium | high if nontrivial; xhigh if contracts are uncertain |
| Implementer / normal feature or bug fix | high or xhigh | max for difficult correctness-critical work |
| Reviewer / independent PR review | xhigh | max for high-risk or disputed findings |
| CI triage / isolated deterministic failure | high | xhigh for unclear failures; max for persistent nondeterminism |
| Debugger / race, reconciliation, recovery, or state-machine issue | xhigh | max when difficult, unresolved, or correctness-critical |
| Architecture, security, or product-wide auditor | max | dynamic workflow for independently partitionable investigations |
| Documentation, formatting, or mechanical cleanup | medium | high only when substantive technical judgment is required |

The default model for this policy is `claude-opus-5-5`. Preserve an
explicitly approved heterogeneous model assignment; do not silently replace
it. Do not use low effort for substantive engineering decisions.

### 3. Target dispatch distribution

Over a representative rolling sample of approximately 20 substantive work
packages, aim for:

- 20% medium/high: scoped, deterministic work.
- 60% xhigh: ordinary engineering, coordination, and review.
- 15% max: exceptionally difficult or correctness-critical reasoning.
- 5% dynamic workflows (Ultracode): broad, independently partitionable
  investigation or validation.

These are planning targets, not quotas or token budgets. Count a dynamic
workflow as one work package, not every child agent; do not double-count
resumed agents or retries. Record initial classification and any escalation
separately. If reliable history is unavailable, do not invent allocation
statistics. Never downgrade a risky task or escalate a simple task merely to
meet a percentage. No artificial work, agents, or reviews may be created to
fill a quota.

### 4. Mandatory risk-based escalation

Use max for genuinely difficult changes that could affect live order
placement, duplicate orders, position or balance reconciliation, order
lifecycle invariants, capital exposure, numerical precision,
exchange-specific contract semantics, credentials or authorization, durable
state recovery, or concurrency. Clearly bounded mechanical edits within such
modules do not automatically require max, but consequential behavioral
changes require independent max review. Do not wait for a failed attempt
before escalating an evidently high-risk problem.

Escalate when concrete evidence reveals conflicting invariants, a persistent
unexplained failure, material uncertainty, a counterexample to the proposed
design, or disagreement between independent reviews. Do not escalate solely
because a task is long or a test fails once. Stop repetitive retries when no
new evidence is being produced; identify the blocker instead.

### 5. Dynamic workflow (Ultracode) policy

Ultracode is an orchestration mode, not a reasoning effort. Keep it disabled
by default at the session level. Use a dynamic workflow selectively when
independent workstreams materially improve coverage or verification:
repository-wide audits, North Star drift audits, major cross-module
migrations, multi-exchange correctness reviews, or difficult investigations
requiring competing hypotheses.

The top-level coordinator owns workflow dispatch. Do not instruct ordinary
subagents to launch Workflow or recursively create orchestration layers. Use
the actual Workflow tool or a registered workflow when available and
permitted. Assign child roles and effort according to this rule using the
workflow's supported agent configuration. Use xhigh for most investigators
and max for difficult correctness-critical adjudication when supported. If
workflows are unavailable, use a small set of independently tasked subagents
and explicitly report the fallback; do not claim Ultracode was used. Do not
enable global Ultracode or alter permissions to bypass approval requirements.

For audits, separate evidence collection, independent challenge, and
synthesis. Auditors are read-only unless implementation is explicitly
authorized. For migrations, partition ownership, isolate writes, and verify
integration. Stop once the acceptance criteria are met or additional work is
no longer producing meaningful evidence.

### 6. Apply the actual dispatch settings

Use the real Agent tool, selecting the appropriate existing non-fork
subagent. On Claude Code v2.1.292 or newer, pass the actual supported effort
invocation parameter (medium, high, xhigh, or max) explicitly. Merely telling an agent to think harder
does not change its configured effort. Reuse role-specific agent frontmatter
defaults when invocation overrides are unavailable; if no matching
configuration exists, report the limitation rather than claiming an override
succeeded. Use a fresh appropriately configured agent when a resumed agent
cannot be escalated.

Use `model: claude-opus-5-5` in custom agent definitions when pinning the
version; do not pass a full model ID into an invocation field that only
accepts aliases. Respect organizational effort caps, tool availability, and
existing model assignments. A global CLAUDE_CODE_EFFORT_LEVEL can override
agent settings; flag it if it prevents routing. Use available runtime
metadata or /tasks to verify model and effort when practical; distinguish
requested from observed settings.

### 7. Dispatch contract and quality gates

For every substantive delegated work package, supply: desired outcome and
milestone/issue, bounded scope and files or subsystem, acceptance criteria
and invariants, prohibited changes, verification commands or evidence
required, and expected deliverable. Assign a single owner to overlapping
writable scopes. Preserve worktree isolation and existing test-edit approval
requirements. No unauthorized changes to existing tests, acceptance criteria,
release gates, or merge policies. Do not weaken tests to manufacture green
CI.

Require independent review for consequential behavioral changes. The
reviewer must inspect the actual diff and test evidence, challenge scope and
assumptions, and identify concrete regressions or counterexamples; approval
is not a rubber stamp. The Orchestrator reconciles findings and the Steward
handles material product-scope disagreements. Do not implement unrelated
findings without authorization; record them separately. Stop when the
requested outcome is proven, not when every possible improvement has been
exhausted.

### 8. Reporting and adaptation

In the existing task record or handoff, record one concise dispatch line:
role | model | requested effort | execution mode | reason |
verification/outcome. Include observed effort if available and note any
escalation or fallback. Keep records in the existing orchestration
mechanism; do not introduce a new database, daemon, or product feature to
implement this rule. Use actual recorded outcomes to evaluate the
distribution over time. Prefer first-pass acceptance, regression avoidance,
and review findings over volume of code, agent count, or quota compliance.

## How this repository applies it

The tables below apply sections 2 and 4 to Krellbot's paths and invariants.
Where they give the same work a different effort than section 2's defaults,
they decide.

### Roles and where they live

| Role | Runs as | Default (frontmatter) | Dispatch with |
| --- | --- | --- | --- |
| Orchestrator | The top-level session. Not an agent file. Only the top level dispatches: the role agents cannot, and cloud sessions turn nesting off. | The session's own effort (`/effort`); xhigh by default. Check it before the first dispatch. | Not dispatched |
| Steward | `.claude/agents/steward.md` (no Edit or Write) | `claude-opus-5-5`, xhigh | `effort: "max"` for consequential product or architecture conflicts |
| Implementer | `.claude/agents/implementer.md` | `claude-opus-5-5`, xhigh | `effort` from the table below, every time |
| Reviewer | `.claude/agents/reviewer.md` (no Edit or Write) | `claude-opus-5-5`, xhigh | `effort: "max"` for row 1 work (below) or disputed findings |
| CI triage | `implementer` | n/a | `high`; `xhigh` if unclear; `max` for persistent nondeterminism |
| Debugger | `implementer` | n/a | `xhigh`; `max` when difficult, unresolved or correctness-critical |
| Auditor | `reviewer`, or a workflow of reviewers | n/a | `max` for one auditor; workflow investigators `xhigh`, adjudicators `max` |
| Docs and mechanical cleanup | `implementer` | n/a | `effort` from the table below, like any other work: the first row that fits, which is row 1 whenever it can affect a row 1 concern |

The steward and reviewer keep Bash for `git`, `gh api` and tests, so they
are read-only by instruction, not by tool restriction.

This rule decides the model and effort of every dispatch. When a skill
advises otherwise, for example to use the least powerful model or always to
pass `model`, this rule wins. Implementation and review always go to the
role agents, never to `general-purpose` or a skill's own prompt template.
Never pass `model` to a role agent: the Agent tool's `model` beats the
agent's pinned `claude-opus-5-5`.

Built-in helpers (`Explore`, `claude-code-guide`, `general-purpose`, `Plan`)
keep their own model assignments for lookups (`claude-code-guide` runs on
Haiku). When their answer will decide something, verify it, or dispatch with
`model: "opus"` and an explicit `effort`.

### Classify Krellbot work

Go down the table and stop at the first row that applies. The narrow rows
come before the broad ones on purpose. The risk paths are the ones
`AGENTS.md` lists.

- **Row 1 goes by what the work can affect, not only by its paths.** Any
  change to a risk-path file is row 1 unless it is a row 2 edit. Work off
  the risk paths (the API, installers, release gates, tests) is row 1 if
  what it changes or newly asserts can affect a row 1 concern, even when it
  only pins behaviour that already exists. Examples are the loopback API's
  checks; the outbox, live grants or armed live runs surviving a restart,
  upgrade, rollback or restore; and a new test of the requests a venue
  adapter sends, with no adapter changed. Tests it leaves untouched do not
  count. `allow_live` and `allow_key_export` are row 1 concerns. Paper
  state surviving those events (paper arms, paper balances, the user
  policy's `agents` limits) is not, but only when the change cannot reach
  code that live state shares. For example, the run tick settles
  unresolved intents by venue, not mode (`PARKING.md`), and a malformed
  `agents` block makes the whole user policy fail closed, `allow_live`
  included. Prose, or a descriptive table that no code path acts on,
  changes nothing, so it is not row 1.
- **Mixed packages take the strictest row.** When parts of one package match
  different rows, give it the highest implementer effort and the strictest
  review among them.
- **Classify again from the diff.** When the work is done, before choosing a
  reviewer or deciding none is needed, read the full
  `git diff origin/main...HEAD`, not only the file names, and classify
  the change that was actually made. If it reaches a stricter row than the
  dispatch did, the stricter row decides the review. Row 1 work done below
  max goes to a fresh implementer at max before review. That implementer
  works on the same branch, re-checks the whole diff against row 1, and
  owns it from then on.
- **An audit and its result are separate packages.** A milestone proposal
  built from a repository-wide audit is two packages, even when one PR
  carries both, and the mixed-package rule never joins them: the audit
  (row 3), then the proposal (row 4). The PR that adds the milestone file is
  classified as the proposal.
- **A workflow can carry row 1 writes.** A migration or audit that row 3
  fits can still run as a workflow when it also writes code that row 1 or 2
  covers. Inside a workflow the mixed-package rule applies stage by stage:
  each stage that writes such code follows that row, and the review of the
  whole takes the strictest row any stage reached.
- **Risk paths keep the owner's review.** Row 1 and 2 work on a risk path
  also gets the `risk-path` label and waits for the owner's Codex review, as
  `AGENTS.md` says. An agent review at max does not replace it.

| # | Work | Implementer effort | Independent review |
| --- | --- | --- | --- |
| 1 | Any change to a risk path except a row 2 edit, or work that can affect: live order placement, duplicate orders, the order lifecycle, reconciliation, balances or fees, capital exposure, Decimal accounting or the precision of amounts the engine records or sends, exchange-specific contract semantics, credentials or authorization (including the loopback API's authentication, session, CSRF, origin and host checks), the live gate, preflight or `PAPER_ONLY_RELEASE`, strategy-owned versus external inventory, deterministic execution, durable state recovery, or concurrency | max | reviewer at max, required |
| 2 | A bounded mechanical edit on a risk path that changes no decision (rename, copy, logging, types) | high | reviewer at xhigh |
| 3 | A repository-wide audit, multi-venue correctness review, cross-module migration, or investigation needing competing hypotheses | workflow (see below) | adjudicate at max |
| 4 | Deciding product scope: milestone proposals and conflicts with `docs/product-direction.md` | steward decides at xhigh (max if consequential); the Orchestrator or an implementer at high writes the file | owner decides |
| 5 | A failing CI job whose fix stays off the risk paths (a fix on a risk path is row 1 or 2) | CI triage row above | reviewer at xhigh if the fix changes behaviour or edits what a gate checks, even to follow an approved change |
| 6 | Release-gate, smoke, installer and freeze scripts and their tests | xhigh | reviewer at xhigh when a gate's pass/fail expectations change |
| 7 | A presentation-only frontend change off the risk paths: CSS, type or spacing tokens, with no markup, logic or copy change | high | optional |
| 8 | A scoped change off the risk paths whose contract is already pinned by tests (small UI copy, a deterministic fix) | high | optional |
| 9 | Engine, API or application behaviour off the risk paths; frontend features (new or changed functionality); journeys | xhigh | reviewer at xhigh when behaviour changes |
| 10 | Docs, changelog, copy-only, formatting, including recording a decision the owner has already made | medium; high when it must explain how risk-path code behaves (not when it only names a risk-path flag or restates who may change it) | none |

### Dispatch mechanics

- **Before the first dispatch:** run `printenv CLAUDE_EFFORT` for the
  session's own effort, and check the settings below. Classification decides
  what gets max, so if the session runs below xhigh, ask the user to raise
  it with `/effort` before classifying. If an override or cap would hold
  row 1 work or max adjudication below max, stop and tell the user before
  dispatching it. Do not dispatch and only flag it.
- **After each dispatch:** compare the effort the agent reports with the one
  it was dispatched at. If it ran lower, stop and tell the user. Do not
  re-dispatch into the same cap.
- **Agent tool:** set `subagent_type` to the role agent and always pass
  `effort`. Leave `model` out so the agent's pinned `claude-opus-5-5` holds.
  The Agent tool's `model` field takes aliases only (`opus`, `sonnet`,
  `haiku`, `fable`), never a full model ID.
- **Escalation:** a resumed agent keeps its effort. To escalate, dispatch a
  fresh agent with the higher effort and the evidence so far. An escalated
  re-dispatch counts as an attempt: two failed attempts at a task, by any
  approach or agent, end it, as `AGENTS.md` says.
- **Orchestrator at max:** the session cannot raise its own effort mid-turn.
  Hand max-level adjudication to a fresh `reviewer` or `steward` at `max`,
  or ask the user to run `/effort max`.
- **Agent files load at session start.** After an edit under
  `.claude/agents/`, the new definition applies from the next session.
- **This rule and the agent files are the owner's.** A PR that edits
  `.claude/` changes how every agent works: never enable auto-merge on it.
- **Unrelated findings:** record each as one line in
  `docs/milestones/PARKING.md`, as `AGENTS.md` says. They are not work.
- **Writes:** one owner per writable scope. Parallel writers use
  `isolation: "worktree"`, each with its own environment: PARKING records a
  full-suite run in one worktree repointing a virtualenv that others share.
  Only the Orchestrator commits, pushes, opens PRs and enables auto-merge, as
  `AGENTS.md` allows.
- **Workflows (Ultracode):** the harness runs the Workflow tool only after
  the user opts in, either with the keyword `ultracode` or by asking for a
  workflow in their own words. When a task qualifies under section 5 and
  there is no opt-in, say what a workflow would add and what it would cost.
  If the user can answer, ask. If no one can (a headless or scheduled run),
  or the user declines, use two or three independently briefed role agents
  at the efforts a workflow would use (investigators xhigh, adjudication
  max, writers by the table) and report the fallback. Inside a workflow,
  set every `agent()` call's `effort` (and `agentType` to a role agent when
  one fits): investigators at `xhigh`, adjudication at `max`, and writing
  stages from the classification table like any other work (only a row 10
  stage may use `medium`). Workflow children never launch workflows.

### Settings that defeat per-agent routing

An agent's effort resolves as: `CLAUDE_CODE_EFFORT_LEVEL`, then the Agent
tool's `effort`, then the agent's `effort` frontmatter, all clamped by any
cap. Its model resolves as: the Agent tool's `model` alias, then the
agent's `model` frontmatter, then `CLAUDE_CODE_SUBAGENT_MODEL`, then the
session's model. Checked at runtime on Claude Code 2.1.339: the Agent
tool's `effort` beats frontmatter `effort`; frontmatter `effort` beats the
session's effort; the Agent tool's `model` beats frontmatter `model`; and
frontmatter `model` beats `CLAUDE_CODE_SUBAGENT_MODEL` and the session's
model. The rest of both orders comes from the docs. Check these with
`env | grep -E '^CLAUDE_CODE_(EFFORT_LEVEL|SUBAGENT_|WORKFLOW_SUBAGENT_MODEL)'`
and `/status` for settings files:

- `CLAUDE_CODE_EFFORT_LEVEL` beats every agent's own effort. While it is set,
  routing by effort does nothing.
- `CLAUDE_CODE_SUBAGENT_MODEL_FORCE` ignores every agent's `model` and
  forces one model. `CLAUDE_CODE_WORKFLOW_SUBAGENT_MODEL` sets the model of
  workflow agents.
- `maxEffortLevel` and `modelSettings.<model>.maxEffortLevel` in any settings
  file, and an organization's per-model effort cap, clamp every effort
  down to the lowest cap. A managed `availableModels` list that leaves out
  `claude-opus-5-5` moves the role agents to another model.
- These are defaults only, and the role agents ignore them because they set
  their own: `CLAUDE_CODE_SUBAGENT_EFFORT`, `CLAUDE_CODE_SUBAGENT_MODEL`,
  `effortLevel`, and `ANTHROPIC_DEFAULT_OPUS_MODEL` (which moves only the
  `opus` alias).
- `CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH` is 1 in cloud sessions and 3 by
  default elsewhere. The role agents cannot dispatch at any depth: the
  steward and reviewer have no `Agent` tool, and the implementer disallows
  `Agent` and `Workflow`.
- `CLAUDE_EFFORT` is not an input. Claude Code sets it in Bash and hooks to
  report the effort of the turn that runs them.
- Do not set `"ultracode": true` in a settings file: section 5 keeps it off
  by default for the session.

### Verify what actually ran

Distinguish requested from observed:

- `/tasks` names each subagent's model and the effort set for it
  (documented).
- `printenv CLAUDE_EFFORT` in an agent's shell prints the effort of the turn
  that runs it (documented). Each role agent ends its answer with it. Use
  `printenv`: the permission check can refuse `echo "$CLAUDE_EFFORT"`
  because it cannot see the variable's value in advance.
- The transcripts record what ran, although the docs do not describe these
  fields, so recheck them after an upgrade:
  `~/.claude/projects/<project>/<session>/subagents/agent-<id>.meta.json`
  holds each subagent's `agentType` and the model and effort it was
  *requested* with: an alias such as `haiku`; the frontmatter's model with
  `"modelNotNamed": true` when the dispatch named none; and no `effort` when
  the frontmatter decided it. The observed values are in the matching
  `agent-<id>.jsonl`: every assistant entry carries the `effort` that
  request used and the `message.model` that served it. Record those. The
  session's own `<session>.jsonl` does the same for the Orchestrator.

### The dispatch record

The PR body is the task record. Under a `Dispatch` heading, add one line per
substantive work package, including each independent review and the
Orchestrator's own classification and integration. Put the initial
classification first and any escalation or fallback on its own line. Give
the observed model and effort where the runtime shows them:

```text
orchestrator | claude-opus-5-5 | xhigh (observed xhigh) | top-level session | row 1: stop repair, classify and integrate | done
implementer | claude-opus-5-5 | max (observed max) | Agent tool | row 1: stop repair | acceptance passed
reviewer | claude-opus-5-5 | max (observed max) | Agent tool | row 1 review | 0 blocking; risk-path label, waits for the owner's Codex review
```

Measure the distribution from these lines across recently merged PRs. Until
about 20 such lines exist, report that the history is too thin and give no
percentages.
