# Krellbot: agent dispatch and reasoning effort

This is a standing operational policy for every Claude Code session in this
repository. It is the explicit instruction to set reasoning effort on every
agent dispatch: the session applies it without being told an effort level
for each agent. `AGENTS.md` still decides what work exists, how it is done
and how it merges. This file decides only who does it, on which model, at
which effort, and how.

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

### Roles and where they live

| Role | Runs as | Default (frontmatter) | Dispatch with |
| --- | --- | --- | --- |
| Orchestrator | The top-level session. Not an agent file: subagents cannot spawn subagents, so only the top level can dispatch. | The session's own effort (`/effort`); xhigh by default | Not dispatched |
| Steward | `.claude/agents/steward.md` (read-only) | `claude-opus-5-5`, xhigh | `effort: "max"` for consequential product or architecture conflicts |
| Implementer | `.claude/agents/implementer.md` | `claude-opus-5-5`, xhigh | `effort` from the table below, every time |
| Reviewer | `.claude/agents/reviewer.md` (read-only) | `claude-opus-5-5`, xhigh | `effort: "max"` for row 1 work (below) or disputed findings |
| CI triage | `implementer` | n/a | `high`; `xhigh` if unclear; `max` for persistent nondeterminism |
| Debugger | `implementer` | n/a | `xhigh`; `max` when difficult, unresolved or correctness-critical |
| Auditor | `reviewer`, or a workflow of reviewers | n/a | `max` for one auditor; workflow investigators `xhigh`, adjudicators `max` |
| Docs and mechanical cleanup | `implementer` | n/a | `medium`; `high` as row 10 below says |

Built-in helpers (`Explore`, `claude-code-guide`, `general-purpose`, `Plan`)
keep their own model assignments for lookups (`claude-code-guide` runs on
Haiku). When their answer will decide something, verify it, or dispatch with
`model: "opus"` and an explicit `effort`.

### Classify Krellbot work

Go down the table and stop at the first row that applies. The narrow rows
come before the broad ones on purpose. The risk paths are the ones
`AGENTS.md` lists.

- **Row 1 goes by invariants, not paths.** Work off the risk paths
  (installers, release gates, tests) is row 1 if what it changes or newly
  asserts depends on a row 1 concern, for example the outbox, live grants or
  armed live runs surviving a restart, upgrade, rollback or restore. Tests
  it leaves untouched do not count. Paper-only state (paper arms, paper
  balances, agent limits) is not a row 1 concern. Prose that describes such
  code changes nothing, so it is not row 1.
- **Mixed packages take the strictest row.** When parts of one package match
  different rows, give it the highest implementer effort and the strictest
  review among them.
- **An audit and its result are separate packages.** A milestone proposal
  built from a repository-wide audit is two packages, even when one PR
  carries both, and the mixed-package rule never joins them: the audit
  (row 3), then the proposal (row 4). The PR that adds the milestone file is
  classified as the proposal.

| # | Work | Implementer effort | Independent review |
| --- | --- | --- | --- |
| 1 | A behaviour change on a risk path, or work whose acceptance depends on live order placement, duplicate orders, the order lifecycle, reconciliation, balances or fees, credentials or authorization, the live gate or preflight, durable state recovery, or concurrency | max | reviewer at max, required |
| 2 | A bounded mechanical edit on a risk path that changes no decision (rename, copy, logging, types) | high | reviewer at xhigh |
| 3 | A repository-wide audit, multi-venue correctness review, cross-module migration, or investigation needing competing hypotheses | workflow (see below) | adjudicate at max |
| 4 | Deciding product scope: milestone proposals and conflicts with `docs/product-direction.md` | steward at xhigh; max if consequential | owner decides |
| 5 | A failing CI job | CI triage row above | reviewer at xhigh if the fix changes behaviour or edits what a gate checks, even to follow an approved change |
| 6 | Release-gate, smoke, installer and freeze scripts and their tests | xhigh | reviewer at xhigh when a gate's pass/fail expectations change |
| 7 | A presentation-only frontend change off the risk paths: CSS, type or spacing tokens, with no markup, logic or copy change | high | optional |
| 8 | A scoped change whose contract is already pinned by tests (small UI copy, a deterministic fix) | high | optional |
| 9 | Engine, API or application behaviour off the risk paths; frontend features (new or changed functionality); journeys | xhigh | reviewer at xhigh when behaviour changes |
| 10 | Docs, changelog, copy-only, formatting, including recording a decision the owner has already made | medium; high when it must explain how risk-path code behaves (not when it only names a risk-path flag or restates who may change it) | none |

### Dispatch mechanics

- **Agent tool:** set `subagent_type` to the role agent and always pass
  `effort`. Leave `model` out so the agent's pinned `claude-opus-5-5` holds.
  The Agent tool's `model` field takes aliases only (`opus`, `sonnet`,
  `haiku`, `fable`), never a full model ID.
- **Escalation:** a resumed agent keeps its effort. To escalate, dispatch a
  fresh agent with the higher effort and the evidence so far.
- **Orchestrator at max:** the session cannot raise its own effort mid-turn.
  Hand max-level adjudication to a fresh `reviewer` or `steward` at `max`,
  or ask the user to run `/effort max`.
- **Unrelated findings:** record each as one line in
  `docs/milestones/PARKING.md`, as `AGENTS.md` says. They are not work.
- **Writes:** one owner per writable scope. Parallel writers use
  `isolation: "worktree"`. Only the Orchestrator commits, pushes, opens PRs
  and enables auto-merge, as `AGENTS.md` allows.
- **Workflows (Ultracode):** the harness runs the Workflow tool only after
  the user opts in, either with the keyword `ultracode` or by asking for a
  workflow in their own words. When a task qualifies under section 5 and
  there is no opt-in, say what a workflow would add and what it would cost,
  and ask. Otherwise use two or three independently briefed role agents and
  report the fallback. Inside a workflow, set every `agent()` call's
  `effort` (and `agentType` to a role agent when one fits): investigators at
  `xhigh`, adjudication at `max`. Mechanical stages may use `medium`.
  Workflow children never launch workflows.

### Settings that defeat per-agent routing

An agent's effort resolves as: `CLAUDE_CODE_EFFORT_LEVEL`, then the Agent
tool's `effort`, then the agent's `effort` frontmatter, all clamped by any
cap. Its model resolves as: the Agent tool's `model` alias, then the
agent's `model` frontmatter, then `CLAUDE_CODE_SUBAGENT_MODEL`, then the
session's model. Check these before trusting an assignment (`env | grep
CLAUDE_`, and `/status` for settings), and flag any that are set:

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
  read-only ones have no `Agent` tool and the implementer disallows `Agent`
  and `Workflow`.
- `CLAUDE_EFFORT` is not an input. Claude Code sets it in Bash and hooks to
  report the effort of the turn that runs them.
- Do not set `"ultracode": true` in a settings file: section 5 keeps it off
  by default for the session.

### Verify what actually ran

Distinguish requested from observed:

- `/tasks` names each subagent's model and the effort set for it
  (documented).
- `echo "$CLAUDE_EFFORT"` in an agent's shell prints the effort of the turn
  that runs it (documented). Each role agent ends its answer with it.
- The transcripts record what ran, although the docs do not describe these
  fields, so recheck them after an upgrade:
  `~/.claude/projects/<project>/<session>/subagents/agent-<id>.meta.json`
  holds each subagent's `agentType`, resolved `model` and `effort`, and
  every assistant entry in the matching `agent-<id>.jsonl` carries the
  `effort` that request used and the `message.model` that served it. The
  session's own `<session>.jsonl` does the same for the Orchestrator.

### The dispatch record

The PR body is the task record. Under a `Dispatch` heading, add one line per
substantive work package, initial classification first and then any
escalation or fallback on its own line:

```text
implementer | claude-opus-5-5 | max (observed max) | Agent tool | risk path: stop repair | acceptance passed, reviewer max: 0 blocking
```

Measure the distribution from these lines across recently merged PRs. Until
about 20 such lines exist, report that the history is too thin and give no
percentages.
