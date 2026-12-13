import { createContext, useContext, useEffect, useId, useLayoutEffect, useRef, useState, type ComponentProps,
  type ReactNode, type RefObject } from "react";
import { getCsrf } from "../../session";
// Main's coverage floors and figures, as the forecast history panel reads them (ADRs 1206 and 1308).
import { AGREE, EVENT_GROUPS, missed, SCORED_FORECASTS, SEED, shown as figure, signed as change, type Missed }
  from "./HistoricalForecastPanel";
import "./StudyPanel.css";

const ROUTE = "/api/v1/prediction-study/";
/** The most the workstation reads of a study file, and of a cases file (ADR 1306). */
const FILE_LIMIT = 24 * 1024 * 1024;
/** The only study file format the workstation writes. */
const FORMAT = "krellbot.btc-study-transfer.v1";
/** The only comparison format the workstation answers in (ADR 1308). */
const COMPARISON = "krellbot.btc-study-comparison.v1";
const MOST_CASES = 128;
const ALTERNATIVES = ["market", "spot", "removed"] as const;
const LABEL = { market: "Market midpoint", spot: "Spot blend", removed: "Prior without spot" } as const;
const BUSY = {
  export: "Running the study on your cases…",
  inspect: "Reading the study file…",
  verify: "Running the whole study again on your cases…",
  rerun: "Replaying the decision on its case…",
  compare: "Comparing your cases…",
} as const;
/** The same, for a joint decision studied from its saved revision and inputs (ADR 1309). */
const JOINT_BUSY: Record<keyof typeof BUSY, string> = {
  ...BUSY,
  export: "Running the study on this decision…",
  verify: "Running the whole study again on this decision…",
  compare: "Comparing this decision…",
};
/** A decision's effect once it is compared. A blocked decision is never compared. */
const EFFECTS = ["failed", "helped", "skipped", "too_late", "unchanged", "unknown"];
const STEP_GROUPS = ["time", "decision", "fill", "fees", "settlement", "quantity", "cash"];
/** What each check compares, in plain words. */
const GROUPS: Record<string, string> = {
  engine: "Krellbot release", cases: "number of cases", input: "case digest", clock: "decision and source times",
  forecast: "YES probability", run: "paper execution", replay: "replay inputs", count: "number of steps",
  time: "step time", decision: "step decision", fill: "fills", fees: "fees", settlement: "payout",
  quantity: "position", cash: "cash", ledger: "ledger digests", outcome: "outcome", effect: "spot blend's effect",
  evidence: "decision digest", effects: "effect counts", coverage: "coverage", common: "common scores",
  study: "study digest", document: "rest of the study file",
};
const ALTERNATIVE_GROUPS = ["forecast", "run", "replay", "count", ...STEP_GROUPS, "ledger"];
const DECISION_GROUPS = ["clock", ...ALTERNATIVE_GROUPS, "outcome", "effect", "evidence"];
const TOTAL_GROUPS = ["effects", "coverage", "common", "study", "document"];
const CLAIM_KEYS = ["status", "count", "study_sha256", "inputs", "blocked"];
const RESULT_KEYS = ["status", "group", "index", "alternative", "step", "expected", "actual"];
const SIDE_KEYS = ["draft", "local", "unchecked"];
const DECISION_KEYS = ["decision_ms", "as_of_ms", "input_sha256", "probabilities", "executions", "outcome",
  "target_yes", "effect", "reason", "decision_sha256"];
const EXECUTION_KEYS = ["status", "reason", "probability_yes", "pack_sha256", "input_sha256", "costs", "sequence",
  "sequence_sha256", "ledger_sha256"];
/** What a one-decision replay never checks, as the workstation names it. */
const UNCHECKED = ["other_decisions", "effects", "coverage", "common", "study"];
/** A block in this home, in words that never tell a withheld contract from a sibling in its event family. */
const BLOCKS = {
  forecast_withheld: "the frozen forecast split withholds this contract or its event family",
  holdout_overlap: "a holdout lock covers the spot window this decision reads",
} as const;
const RUNS = { ran: "Replayed", skipped: "Skipped", blocked: "Blocked" } as const;
/** The study's judgement of the spot blend's forecast against the prior's, on a settled outcome. */
const JUDGED: Record<string, string> = {
  helped: "helped: a smaller squared error than the prior's",
  failed: "failed: a larger squared error than the prior's",
  unchanged: "unchanged: the same squared error as the prior's",
};
const CASE_KEYS = ["input_sha256", "decision_ms", "as_of_ms", "cutoff_ms", "outcome", "target_yes", "effect", "reason",
  "alternatives"];
const SCORED_KEYS = ["n", "brier", "paired", "unmatched", "paired_brier", "midpoint_brier", "difference", "clusters",
  "seed", "interval", "coverage_only"];
const COUNTS_KEYS = ["coverage_only", "n", "paired", "unmatched", "clusters", "missed"];
/** Why a case the study did not evaluate came too late, read before anything about its outcome. */
const TOO_LATE = ["outcome_known", "past_close_time", "past_cutoff"];
/** The spot blend's skips that a close published after the source time can explain. */
const LATE_CLOSES = ["no_available_close", "stale_close"];
/** What each floor counts in the common sample. Each case in it has a midpoint, so the second is always met. */
const COMMON_FLOORS: Record<Missed["floor"], string> = {
  scored_forecasts: "Cases in the common sample",
  paired_midpoints: "Cases with a market midpoint",
  event_groups: "Cutoff groups",
};

type Action = keyof typeof BUSY;
/** A joint decision as its panel replayed it: the saved revision, the receipt the replay gave and the inputs file. */
export type JointDecision = { revision_id: string; receipt_sha256: string; inputs: File };
type Mode = typeof ALTERNATIVES[number];
type Claims = { count: number; study_sha256: string; inputs: string[]; blocked: number[] };
type Created = Claims & { document: string };
type Fill = { side: string; quantity: string; price: string; fee: string };
type Step = { at_ms: number; status: string; reason: string; cash: string; fees: string; payout: string; fills: Fill[] };
type Execution = { status: keyof typeof RUNS; reason: string | null; sequence: Step[] };
type Decision = {
  decision_ms: number; as_of_ms: number; probabilities: Record<Mode, string | null>;
  executions: Record<Mode, Execution>; outcome: string | null; target_yes: string | null; effect: string;
  reason: string | null;
};
type Sides = { draft: Decision; local: Decision };
type Difference = { group: string; index: number | null; alternative: Mode | null; step: number | null;
  expected: unknown; actual: unknown };
type Verdict =
  | { status: "verified"; decisions: number; fills: number; not_run: number; study_sha256: string }
  | { status: "mismatch"; difference: Difference; sides: Sides | null }
  | { status: "decision_reproduced"; sides: Sides }
  | { status: "blocked"; index: number; reason: keyof typeof BLOCKS }
  | { status: "unverifiable"; index: number; reason: string }
  | { status: "refused"; reason: "forecasts_unavailable" | "holdout_locks_unreadable" };
/** What was inspected: the file's claims and its exact text, which each check sends again. */
type Inspected = { claims: Claims; text: string };
/** A replay's answer and the decision it was asked for. */
type Replayed = { index: number; verdict: Verdict };
type Forecast = { probability_yes: string | null; skip: string | null };
/** One case of a comparison. Only a case the study evaluated is bound to its contract, so only it has a cutoff. */
type Case = {
  input_sha256: string; decision_ms: number; as_of_ms: number; cutoff_ms: number | null; outcome: string | null;
  target_yes: "0" | "1" | null; effect: string; reason: string | null; alternatives: Record<Mode, Forecast>;
};
type Counted = { decisions: number; forecasts: number; resolved: number; no_forecast: Record<string, number> };
type Scored = { coverage_only: false; n: number; clusters: number; brier: string; midpoint_brier: string;
  difference: string; interval: [string, string] };
type CountsOnly = { coverage_only: true; n: number; clusters: number; missed: Missed[] };
/** A comparison, and which of its cases are in the common sample. */
type Comparison = { study_sha256: string; cases: Case[]; common: boolean[]; coverage: Record<Mode, Counted>;
  scores: Record<Mode, Scored | CountsOnly> };

type Check = (v: unknown) => boolean;
const isObject = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v !== null && !Array.isArray(v);
/** Exactly these fields, so an answer that carries anything more is refused. */
const exactly = (v: Record<string, unknown>, fields: readonly string[]) =>
  Object.keys(v).length === fields.length && fields.every(field => Object.hasOwn(v, field));
const keyed = (fields: Record<string, Check>) => (v: unknown) =>
  isObject(v) && exactly(v, Object.keys(fields)) && Object.entries(fields).every(([key, check]) => check(v[key]));
const maybe = (check: Check) => (v: unknown) => v === null || check(v);
const list = (check: Check, most: number) => (v: unknown) => Array.isArray(v) && v.length <= most && v.every(check);
const each = (check: Check) => keyed({ market: check, spot: check, removed: check });
// The patterns of the study file's schema (study_transfer.SCHEMA).
const hash = (v: unknown): v is string => typeof v === "string" && /^[0-9a-f]{64}$/.test(v);
const code = (v: unknown): v is string => typeof v === "string" && v.length <= 128 && /^[a-z][a-z0-9_]*$/.test(v);
const name = (v: unknown) => typeof v === "string" && v.length > 0 && v.length <= 128;
const amount = (v: unknown) => typeof v === "string" && /^(0|[1-9][0-9]{0,35})(\.[0-9]{0,59}[1-9])?$/.test(v);
const probability = (v: unknown) => typeof v === "string" && /^(0(\.[0-9]{1,18})?|1(\.0{1,18})?)$/.test(v);
const signed = (v: unknown) => typeof v === "string" && v.length <= 128 && /^-?(0|[1-9][0-9]*)(\.[0-9]*[1-9])?$/.test(v);
const count = (v: unknown): v is number => Number.isSafeInteger(v) && (v as number) >= 0;
const time = (v: unknown): v is number => count(v) && v <= 253402300799999;
const words = (value: string) => value.replaceAll("_", " ");
const plural = (n: number, one: string, many = one + "s") => `${n} ${n === 1 ? one : many}`;
/** To the millisecond: a study's source time and decision can be one millisecond apart. */
const utc = (ms: number) => new Date(ms).toISOString().replace("T", " ").replace("Z", " UTC");
/** Decisions by number: "decision 2", "decisions 1 and 3", "decisions 1, 2 and 3". Cases likewise. */
const decisions = (indexes: number[], noun = "decision") => indexes.length === 1 ? `${noun} ${indexes[0] + 1}`
  : `${noun}s ${indexes.slice(0, -1).map(i => i + 1).join(", ")} and ${indexes[indexes.length - 1] + 1}`;
/** Equal JSON values, whatever the order of their keys. */
const same = (a: unknown, b: unknown): boolean => Array.isArray(a) && Array.isArray(b)
  ? a.length === b.length && a.every((item, i) => same(item, b[i]))
  : isObject(a) && isObject(b)
  ? exactly(b, Object.keys(a)) && Object.keys(a).every(key => same(a[key], b[key]))
  : a === b;

function readClaims(v: unknown, keys = CLAIM_KEYS): Claims | null {
  if (!isObject(v) || !exactly(v, keys) || v.status !== "draft" || !count(v.count) || v.count < 1
    || v.count > MOST_CASES || !hash(v.study_sha256) || !Array.isArray(v.inputs) || v.inputs.length !== v.count
    || !v.inputs.every(hash) || new Set(v.inputs).size !== v.count || !Array.isArray(v.blocked)) return null;
  const total = v.count;
  const blocked: unknown[] = v.blocked;
  // Each decision the file marks blocked, once and in order.
  if (!blocked.every((i, n) => count(i) && i < total && (n === 0 || i > (blocked[n - 1] as number)))) return null;
  return { count: total, study_sha256: v.study_sha256, inputs: v.inputs as string[], blocked: blocked as number[] };
}

/** A new study file and what it claims. The page reads the file too, so the two cannot disagree. */
function readCreated(v: unknown): Created | null {
  const claims = readClaims(v, [...CLAIM_KEYS, "document"]);
  if (!claims || !isObject(v) || typeof v.document !== "string") return null;
  let doc: unknown;
  try {
    doc = JSON.parse(v.document);
  } catch {
    return null;
  }
  if (!isObject(doc) || doc.format !== FORMAT || doc.study_sha256 !== claims.study_sha256 || !hash(doc.transfer_sha256)
    || !Array.isArray(doc.decisions) || doc.decisions.length !== claims.count) return null;
  const rows: unknown[] = doc.decisions;
  if (!rows.every((row, i) => isObject(row) && row.input_sha256 === claims.inputs[i])) return null;
  const blocked = rows.flatMap((row, i) => (row as Record<string, unknown>).effect === "blocked" ? [i] : []);
  return blocked.join() === claims.blocked.join() ? { ...claims, document: v.document } : null;
}

const fill = keyed({ side: v => ["buy", "sell", "buy_yes", "buy_no"].includes(v as string), quantity: amount,
  price: amount, fee: amount, is_stop: v => typeof v === "boolean" });
const step = keyed({ at_ms: time, status: code, reason: code, intent: maybe(code), limit: maybe(amount),
  requested: maybe(amount), stop: maybe(amount), fills: list(fill, 20), cash: amount, quantity: amount,
  fees: amount, payout: amount });
const costs = keyed({
  fill_model: v => v === "prediction-paper-ioc-v1" || v === "prediction-paper-queue-v1",
  fee_model: v => ["kalshi-fees-2026-11-30", "kalshi-fees-2026-12-13", "polymarket-usdc-taker-v1", "unknown"]
    .includes(v as string),
  execution: maybe(keyed({
  queue_ahead: v => typeof v === "string" && /^(0|[1-9][0-9]{0,6})(\.[0-9]{1,2})?$/.test(v),
  latency_ms: v => count(v) && v <= 60000,
})) });
/** Two or three steps, each later than the one before. */
const steps = (v: unknown): v is Step[] => Array.isArray(v) && v.length >= 2 && v.length <= 3 && v.every(step)
  && v.every((s: Step, i) => i === 0 || s.at_ms > (v[i - 1] as Step).at_ms);

function execution(v: unknown): v is Execution {
  if (!isObject(v) || !exactly(v, EXECUTION_KEYS)) return false;
  if (v.status === "ran") {
    // A replay holds its probability, the digests of its pack, inputs, steps and ledger, and its costs.
    return v.reason === null && amount(v.probability_yes) && hash(v.pack_sha256) && hash(v.input_sha256)
      && costs(v.costs) && steps(v.sequence) && hash(v.sequence_sha256) && hash(v.ledger_sha256);
  }
  // One that did not run names why and holds nothing else.
  return (v.status === "skipped" || v.status === "blocked") && code(v.reason) && Array.isArray(v.sequence)
    && v.sequence.length === 0
    && [v.probability_yes, v.pack_sha256, v.input_sha256, v.costs, v.sequence_sha256, v.ledger_sha256]
      .every(item => item === null);
}

/** One decision of a replay, of the case whose digest is ``input``. A blocked decision is never one. */
function readDecision(v: unknown, input: string): Decision | null {
  if (!isObject(v) || !exactly(v, DECISION_KEYS) || !time(v.decision_ms) || !time(v.as_of_ms)
    || v.input_sha256 !== input || !hash(v.decision_sha256) || !maybe(code)(v.outcome)
    || ![null, "0", "1"].includes(v.target_yes as string | null) || !EFFECTS.includes(v.effect as string)
    || !maybe(code)(v.reason) || !each(maybe(probability))(v.probabilities) || !each(execution)(v.executions)) return null;
  return v as unknown as Decision;
}

const tally = (keys?: string[]) => (v: unknown) => isObject(v)
  && Object.entries(v).every(([key, n]) => (keys ? keys.includes(key) : code(key)) && count(n) && n >= 1);
const mean = maybe(signed);
const score = keyed({ n: count, brier: mean, paired: count, unmatched: count, paired_brier: mean,
  midpoint_brier: mean, difference: mean, clusters: count, seed: count,
  interval: maybe(v => Array.isArray(v) && v.length === 2 && v.every(signed)),
  deciles: list(keyed({ n: count, forecast: mean, observed: mean }), 10),
  spreads: list(keyed({ n: count, brier: mean, midpoint_brier: mean }), 10) });
/** What each group compares, as the workstation sends both sides of it. */
const VALUES: Record<string, Check> = {
  engine: keyed({ version: name, uv_lock_sha256: hash }),
  clock: keyed({ decision_ms: time, as_of_ms: time }),
  forecast: maybe(probability),
  run: keyed({ status: v => Object.hasOwn(RUNS, v as string), reason: maybe(code) }),
  replay: keyed({ probability_yes: maybe(amount), pack_sha256: maybe(hash), input_sha256: maybe(hash),
    costs: maybe(costs) }),
  ledger: keyed({ sequence_sha256: maybe(hash), ledger_sha256: maybe(hash) }),
  outcome: keyed({ outcome: maybe(code), target_yes: v => v === null || v === "0" || v === "1" }),
  effect: keyed({ effect: v => EFFECTS.includes(v as string), reason: maybe(code) }),
  evidence: keyed({ decision_sha256: hash }),
  effects: tally(EFFECTS),
  coverage: each(keyed({ decisions: count, forecasts: count, resolved: count, no_forecast: tally(), ran: count,
    not_run: tally() })),
  common: keyed({ n: count, scores: each(score) }),
  study: hash,
  ...Object.fromEntries(STEP_GROUPS.map(group => [group, step])),
};

/** The first difference, where its group says it is, in this study file and for this request. */
function readDifference(v: Record<string, unknown>, claims: Claims, index?: number): Difference | null {
  const { group, index: at, alternative, step: place, expected, actual } = v;
  if (typeof group !== "string" || !Object.hasOwn(GROUPS, group)) return null;
  const decision = DECISION_GROUPS.includes(group);
  if (TOTAL_GROUPS.includes(group) && (index !== undefined || claims.blocked.length > 0)) return null;
  if (decision || group === "input") {
    if (!count(at) || at >= claims.count) return null;
    // A replay compares its own decision only, and a decision the file marks blocked has nothing to compare.
    if (decision && ((index !== undefined && at !== index) || claims.blocked.includes(at))) return null;
  } else if (at !== null) return null;
  if (ALTERNATIVE_GROUPS.includes(group) ? !ALTERNATIVES.includes(alternative as Mode) : alternative !== null) return null;
  if (group === "count" || STEP_GROUPS.includes(group) ? !(count(place) && place < 3) : place !== null) return null;
  const valid = group === "cases" ? expected === claims.count && count(actual) && actual !== expected
    : group === "input" ? expected === claims.inputs[at as number] && hash(actual) && actual !== expected
    : group === "count" ? (expected === null) !== (actual === null) && maybe(step)(expected) && maybe(step)(actual)
    : group === "document" ? expected === null && actual === null
    : VALUES[group](expected) && VALUES[group](actual) && !same(expected, actual);
  return valid ? { group, index: at as number | null, alternative: alternative as Mode | null,
    step: place as number | null, expected, actual } : null;
}

function readSides(v: Record<string, unknown>, input: string): Sides | null {
  if (!Array.isArray(v.unchecked) || v.unchecked.join() !== UNCHECKED.join()) return null;
  const draft = readDecision(v.draft, input);
  const local = readDecision(v.local, input);
  return draft && local ? { draft, local } : null;
}

/** A selected replay's dispute must describe the same evidence as its two decisions. */
function matchesSide(difference: Difference, side: Decision, value: unknown) {
  const { group, alternative, step: at } = difference;
  if (alternative && group === "forecast") return same(side.probabilities[alternative], value);
  const execution = alternative ? side.executions[alternative] : null;
  if (execution && at !== null) return same(execution.sequence[at] ?? null, value);
  const record: Record<string, unknown> = { ...(execution ?? side) };
  return isObject(value) && Object.entries(value).every(([key, field]) =>
    Object.hasOwn(record, key) && same(record[key], field));
}

/** A check's answer, or null when any part of it is unreadable or belongs to another file or decision. */
function readVerdict(v: unknown, claims: Claims, index?: number): Verdict | null {
  if (!isObject(v)) return null;
  const replay = index !== undefined;
  const plain = ["group", "alternative", "step", "expected", "actual"].every(key => v[key] === null);
  const shaped = (extra: string[]) => exactly(v, [...RESULT_KEYS, ...extra]);
  const at = v.index;
  if (v.status === "verified") {
    if (replay || !shaped(["decisions", "fills", "not_run", "study_sha256"]) || !plain || at !== null
      || claims.blocked.length > 0 || v.decisions !== claims.count || !count(v.fills) || !count(v.not_run)
      || v.not_run > 3 * claims.count || v.study_sha256 !== claims.study_sha256) return null;
    return { status: "verified", decisions: v.decisions, fills: v.fills, not_run: v.not_run, study_sha256: v.study_sha256 };
  }
  if (v.status === "refused") {
    if (!shaped(["reason", "message"]) || !plain || at !== null || typeof v.message !== "string"
      || (v.reason !== "forecasts_unavailable" && v.reason !== "holdout_locks_unreadable")) return null;
    return { status: "refused", reason: v.reason };
  }
  if (v.status === "blocked" || v.status === "unverifiable") {
    if (!shaped(["reason"]) || !plain || !count(at) || at >= claims.count || (replay && at !== index)) return null;
    if (v.status === "blocked") {
      // This home's own block, of a decision the file gives evidence for.
      return claims.blocked.includes(at) || !Object.hasOwn(BLOCKS, v.reason as string) ? null
        : { status: "blocked", index: at, reason: v.reason as keyof typeof BLOCKS };
    }
    // A decision the file says its own home blocked: the first one, once every other decision matches.
    return !claims.blocked.includes(at) || (!replay && at !== claims.blocked[0]) || !code(v.reason) ? null
      : { status: "unverifiable", index: at, reason: v.reason };
  }
  if (v.status === "decision_reproduced") {
    const sides = replay && shaped(SIDE_KEYS) && plain && at === index ? readSides(v, claims.inputs[index]) : null;
    return sides && same(sides.draft, sides.local) ? { status: "decision_reproduced", sides } : null;
  }
  if (v.status !== "mismatch") return null;
  const difference = readDifference(v, claims, index);
  if (!difference) return null;
  // Once the inputs check out, a replay shows both sides of its decision. Nothing else shows either.
  if (replay && DECISION_GROUPS.includes(difference.group)) {
    const sides = shaped(SIDE_KEYS) ? readSides(v, claims.inputs[index]) : null;
    return sides && matchesSide(difference, sides.draft, difference.expected)
      && matchesSide(difference, sides.local, difference.actual) ? { status: "mismatch", difference, sides } : null;
  }
  return shaped([]) ? { status: "mismatch", difference, sides: null } : null;
}

const forecast = keyed({ probability_yes: maybe(probability), skip: maybe(code) });
/** A probability in whole units of 1e-18, so two compare exactly. */
const exact = (p: string) => {
  const [whole, part = ""] = p.split(".");
  return BigInt(whole + part.padEnd(18, "0"));
};

/** A case the study did not evaluate: blocked, too late or unbound, with nothing but its reason. */
function closed(c: Case) {
  return c.outcome === null && c.target_yes === null && code(c.reason)
    && ALTERNATIVES.every(mode => c.alternatives[mode].probability_yes === null && c.alternatives[mode].skip === c.reason)
    && (c.effect === "blocked" ? Object.hasOwn(BLOCKS, c.reason)
      : c.effect === "too_late" ? TOO_LATE.includes(c.reason) : c.effect === "skipped");
}

/** A case the study evaluated, with the effect the study gives the forecasts and outcome it shows. */
function evaluated(c: Case) {
  const { market, spot, removed } = c.alternatives;
  // Only a settled outcome has a target. Every case has its prior, and only a missing midpoint leaves the market out.
  if (!code(c.outcome) || (c.target_yes !== null) !== (c.outcome === "settled") || removed.probability_yes === null
    || (market.probability_yes === null && market.skip !== "no_midpoint")) return false;
  // A reading by the decision that shows the outcome makes the decision too late, whatever else the case shows.
  if (c.effect === "too_late" && c.reason === "outcome_known") return true;
  if (spot.probability_yes === null) {
    return c.effect === "skipped" ? c.reason === spot.skip
      : c.effect === "too_late" && c.reason === "late_publication" && LATE_CLOSES.includes(spot.skip as string);
  }
  if (c.target_yes === null) return c.effect === "unknown" && c.reason === c.outcome;
  // The spot blend helped when it is nearer the outcome than the prior, failed when further and is unchanged when equal.
  const toward = exact(spot.probability_yes) - exact(removed.probability_yes);
  const judged = toward === 0n ? "unchanged" : (toward > 0n) === (c.target_yes === "1") ? "helped" : "failed";
  return c.effect === judged && c.reason === null;
}

function readCase(v: unknown): v is Case {
  if (!isObject(v) || !exactly(v, CASE_KEYS) || !hash(v.input_sha256) || !time(v.decision_ms) || !time(v.as_of_ms)
    || !maybe(time)(v.cutoff_ms) || !maybe(code)(v.outcome) || ![null, "0", "1"].includes(v.target_yes as string | null)
    || ![...EFFECTS, "blocked"].includes(v.effect as string) || !maybe(code)(v.reason) || !each(forecast)(v.alternatives))
    return false;
  const c = v as unknown as Case;
  // Each alternative has a probability or names why it has none, never both.
  return ALTERNATIVES.every(mode => (c.alternatives[mode].probability_yes === null) !== (c.alternatives[mode].skip === null))
    && (c.cutoff_ms === null ? closed(c) : evaluated(c));
}

/** One alternative's score on a common sample of ``n`` cases in ``clusters`` cutoffs, as main's coverage policy gives it. */
function readScore(s: unknown, n: number, clusters: number): Scored | CountsOnly | null {
  // Each case in the common sample has a market midpoint, so each is paired with it.
  if (!isObject(s) || s.n !== n || s.paired !== n || s.unmatched !== 0 || s.clusters !== clusters) return null;
  const floors = missed(n, n, clusters);
  // Below a floor the workstation gives the counts and each floor missed, and nothing it could score.
  if (floors.length) {
    return exactly(s, COUNTS_KEYS) && s.coverage_only === true && same(s.missed, floors)
      ? { coverage_only: true, n, clusters, missed: floors } : null;
  }
  const { brier, paired_brier, midpoint_brier, difference, interval } = s;
  const unit = (x: unknown): x is string => signed(x) && Number(x) >= 0 && Number(x) <= 1;
  const gap = (x: unknown): x is string => signed(x) && Number(x) >= -1 && Number(x) <= 1;
  // Every case is paired, so the Brier on the pairs is the Brier, and the difference is the midpoint's less it.
  if (!exactly(s, SCORED_KEYS) || s.coverage_only !== false || s.seed !== SEED || !unit(brier) || paired_brier !== brier
    || !unit(midpoint_brier) || !gap(difference)
    || !(Math.abs(Number(difference) - (Number(midpoint_brier) - Number(brier))) <= AGREE) || !Array.isArray(interval)
    || interval.length !== 2 || !interval.every(gap) || Number(interval[0]) > Number(interval[1])) return null;
  return { coverage_only: false, n, clusters, brier, midpoint_brier, difference, interval: [interval[0], interval[1]] };
}

/** A comparison, or null when any part of it is unreadable or contradicts another part or the floors. */
function readComparison(v: unknown): Comparison | null {
  if (!isObject(v) || !exactly(v, ["format", "study_sha256", "decisions", "coverage", "common"]) || v.format !== COMPARISON
    || !hash(v.study_sha256) || !Array.isArray(v.decisions) || v.decisions.length < 1 || v.decisions.length > MOST_CASES
    || !v.decisions.every(readCase) || !isObject(v.coverage) || !exactly(v.coverage, ALTERNATIVES) || !isObject(v.common)
    || !exactly(v.common, ALTERNATIVES)) return null;
  const cases: Case[] = v.decisions;
  if (new Set(cases.map(c => c.input_sha256)).size !== cases.length) return null;
  // The common sample: each case judged on a settled outcome, in time, that all three alternatives forecast.
  const common = cases.map(c => Object.hasOwn(JUDGED, c.effect)
    && ALTERNATIVES.every(mode => c.alternatives[mode].probability_yes !== null));
  const n = common.filter(Boolean).length;
  const clusters = new Set(cases.filter((_, i) => common[i]).map(c => c.cutoff_ms)).size;
  const coverage = {} as Record<Mode, Counted>;
  const scores = {} as Record<Mode, Scored | CountsOnly>;
  for (const mode of ALTERNATIVES) {
    // The study's counts for the alternative, which its cases give.
    const has = cases.filter(c => c.alternatives[mode].probability_yes !== null);
    const no_forecast: Record<string, number> = {};
    for (const c of cases) {
      const skip = c.alternatives[mode].skip;
      if (skip !== null) no_forecast[skip] = (no_forecast[skip] ?? 0) + 1;
    }
    coverage[mode] = { decisions: cases.length, forecasts: has.length,
      resolved: has.filter(c => c.target_yes !== null).length, no_forecast };
    const score = readScore(v.common[mode], n, clusters);
    if (!same(coverage[mode], v.coverage[mode]) || !score) return null;
    scores[mode] = score;
  }
  // The market alternative is the midpoint itself, which every alternative is paired with on the same cases.
  const market = scores.market;
  if (!market.coverage_only && (market.difference !== "0" || !same(market.interval, ["0", "0"])
    || ALTERNATIVES.some(mode => { const s = scores[mode]; return s.coverage_only || s.midpoint_brier !== market.brier; })))
    return null;
  return { study_sha256: v.study_sha256, cases, common, coverage, scores };
}

/** The workstation refused. `code` is its reason. The loopback session checks send none. */
class Refusal extends Error {
  constructor(readonly status: number, readonly code: string) { super(code); }
}
/** The answer does not match what was asked. */
class Mismatch extends Error {}
/** No answer arrived. */
class NoAnswer extends Error {}
/** The browser can no longer read the chosen file, as after it changed or moved. */
class Unreadable extends Error {}
/** The file is not UTF-8 text, so it cannot be sent as its own text. */
class NotText extends Error {}

/** A file's text, read when it is used. Strict UTF-8, so the text sent is the file's own. */
async function read(file: File, signal: AbortSignal): Promise<string> {
  let bytes: ArrayBuffer;
  try {
    bytes = await file.arrayBuffer();
  } catch {
    throw new Unreadable();
  }
  // Another file was chosen or the panel closed during the read, so nothing is sent.
  signal.throwIfAborted();
  try {
    return new TextDecoder("utf-8", { fatal: true }).decode(bytes);
  } catch {
    throw new NotText();
  }
}

/** Each file goes as a JSON string of its own text, which the workstation limits and reads as it is. */
async function send(path: string, body: Record<string, string | number>, signal: AbortSignal): Promise<unknown> {
  let response: Response;
  try {
    response = await fetch(ROUTE + path, {
      method: "POST", body: JSON.stringify(body), cache: "no-store", credentials: "same-origin", redirect: "error",
      signal, headers: { "Content-Type": "application/json", "X-Krellbot-CSRF": getCsrf() },
    });
  } catch (cause) {
    if (signal.aborted) throw cause;
    throw new NoAnswer();
  }
  if (!response.ok) {
    const data: unknown = await response.json().catch(() => null);
    // A route names its reason under `error`. A read-only Tailscale session names it at the top.
    const reason = isObject(data) && isObject(data.error) && typeof data.error.code === "string" ? data.error.code
      : isObject(data) && typeof data.code === "string" ? data.code : "";
    throw new Refusal(response.status, reason);
  }
  // A body cut off mid-read is no answer. A whole body that is not JSON is not this answer.
  let raw: string;
  try {
    raw = await response.text();
  } catch (cause) {
    if (signal.aborted) throw cause;
    throw new NoAnswer();
  }
  let answer: unknown;
  try {
    answer = JSON.parse(raw);
  } catch {
    throw new Mismatch();
  }
  // Another file was chosen or the panel closed while the answer arrived, so it is dropped.
  signal.throwIfAborted();
  return answer;
}

const LOCKS = "This home's holdout lock file could not be read, so no study ran. Research runs stay refused until "
  + "research/holdout-locks.json in your Krellbot home is restored.";
const FORECASTS = "This home's forecast records could not be read, so no study ran. Try again shortly.";
/** The page's own words for each refusal. Text from the workstation is never shown. */
const REFUSALS: Record<string, string> = {
  invalid_study_request: "The workstation could not read this request. Reload the page and try again.",
  invalid_study_draft: "This is not a study file Krellbot can read. Choose a study file that Krellbot wrote, up to 24 MiB.",
  study_draft_changed: "This study file does not match its own digest, so it was changed after Krellbot wrote it. Nothing was checked.",
  invalid_study_cases: "The workstation could not study these cases. The cases file must be a JSON list of 1 to 128 complete BTC study cases, one per contract.",
  study_busy: "Another study request is still running on this workstation. Try again when it ends.",
  upload_stopped: "The files stopped uploading before they finished. Try again.",
  workstation_stopping: "The workstation is stopping. Start it again to run the study.",
  study_storage_unavailable: "The workstation could not make temporary storage for the replays, so nothing ran. Try again shortly.",
  forecasts_unavailable: FORECASTS,
  holdout_locks_unreadable: LOCKS,
  // A joint decision studied from its saved revision and inputs (ADR 1309).
  joint_receipt_changed: "A fresh study of this decision in this home no longer gives the receipt above, so nothing is shown. Replay the decision again.",
  joint_revision_not_saved: "This revision is no longer saved in your strategy drafts, so nothing was studied. Inspect the pack and save it as a draft again, then replay the decision.",
  joint_revision_damaged: "The saved copy of this revision in your strategy drafts is damaged or incomplete, so nothing was studied, and saving again cannot replace it. Move <revision SHA-256>.json out of the drafts folder in your Krellbot home, then save it again as a new draft.",
  joint_files_unavailable: "The workstation could not read this revision's draft files, so nothing was studied. Try again shortly.",
  invalid_joint_inputs: "The workstation could not study this decision on these inputs. The file must hold exactly one event recording and one spot history, both for the contract and spot feed this pack names.",
};
/** The inputs file of a joint decision belongs to the joint panel, so it is chosen again there. */
const INPUTS_UNREADABLE = "The browser can no longer read the inputs file. It may have changed or moved since you "
  + "chose it. Choose it again above, then replay the decision.";

function failure(error: unknown, joint = false) {
  if (error instanceof Refusal) {
    // Only Tailscale answers 401: it no longer knows this login, as after a restart.
    if (error.status === 401) return "This page's session has ended. Reload the page and log in again.";
    // A read-only Tailscale session refuses every POST before the route runs, even one that saves nothing.
    if (error.status === 403 && error.code === "remote_read_only")
      return "This Tailscale session is read-only, so it cannot run a study. Use a local session on this computer.";
    if (error.status === 403) return "This page's session has ended. Reload the page, then try again.";
    if (error.status === 413) return joint
      ? "These files are larger than the workstation reads. A study file may be at most 24 MiB, and the inputs at most 2 MiB."
      : "These files are larger than the workstation reads. A study file and a cases file may each be at most 24 MiB.";
    return Object.hasOwn(REFUSALS, error.code) ? REFUSALS[error.code] : "The workstation could not finish this request. Try again.";
  }
  if (error instanceof NoAnswer) return "The files could not be sent or the workstation did not answer. Try again.";
  if (error instanceof Unreadable)
    return "The browser can no longer read the chosen file. It may have changed or moved since you chose it. Choose it again.";
  if (error instanceof NotText) return "This file is not UTF-8 text. Choose a JSON file.";
  return "The answer did not match this request, so nothing is shown. Try again.";
}

/** How many levels below Frozen BTC studies the study's headings sit: one under the joint panel's own heading. */
const Depth = createContext(0);

/** A heading at ``level`` in Frozen BTC studies, and that many levels lower where the study sits deeper. */
function Heading({ level, ...props }: ComponentProps<"h3"> & { level: 3 | 4 | 5 }) {
  const Tag = `h${level + useContext(Depth)}` as "h3" | "h4" | "h5" | "h6";
  return <Tag {...props} />;
}

function Facts({ items }: { items: [string, ReactNode][] }) {
  return <dl className="market-facts">{items.map(([term, value]) =>
    <div key={term}><dt>{term}</dt><dd>{value}</dd></div>)}</dl>;
}

function Result({ title, heading, children }: { title: string; heading: RefObject<HTMLHeadingElement | null>; children: ReactNode }) {
  const id = useId();
  return <section className="study-panel-step" aria-labelledby={id}>
    <Heading level={3} id={id} tabIndex={-1} ref={heading}>{title}</Heading>
    {children}
  </section>;
}

/** A field's value as the page shows it: a time in UTC, and a latency, which is a duration, in milliseconds. */
function shown(path: string, value: unknown) {
  if (value === null) return "None";
  if (typeof value === "number" && /(^|\.)latency_ms$/.test(path)) return `${value} ms`;
  return typeof value === "number" && /_ms$/.test(path) ? utc(value) : String(value);
}

function flatten(value: unknown, path: string, into: Map<string, string>) {
  if (Array.isArray(value) || isObject(value)) {
    const entries: [string, unknown][] = Array.isArray(value)
      ? value.map((item, i) => [`${path}[${i}]`, item])
      : Object.keys(value).sort().map(key => [path ? `${path}.${key}` : key, value[key]]);
    if (!entries.length) into.set(path, "none");
    for (const [next, item] of entries) flatten(item, next, into);
  } else {
    into.set(path, shown(path, value));
  }
}

/** Every field that differs: where it is, the study file's value and this home's. A missing value shows a dash. */
function Differences({ difference: { group, expected, actual } }: { difference: Difference }) {
  const before = new Map<string, string>();
  const after = new Map<string, string>();
  // A step only one side has is listed field by field against nothing.
  if (expected !== null || actual === null) flatten(expected, "", before);
  if (actual !== null || expected === null) flatten(actual, "", after);
  const rows = [...new Set([...before.keys(), ...after.keys()])].filter(path => before.get(path) !== after.get(path));
  if (!rows.length) return null;
  return <dl className="market-facts study-panel-differences">{rows.map(path =>
    <div key={path}><dt>{path ? <code>{path}</code> : GROUPS[group]}</dt>
      <dd>Study file: {before.get(path) ?? "—"}</dd><dd>This home: {after.get(path) ?? "—"}</dd></div>)}</dl>;
}

const where = (d: Difference) => GROUPS[d.group] + (d.alternative ? ` of ${LABEL[d.alternative]}` : "")
  + (d.step !== null ? ` at step ${d.step + 1}` : "");

/** What a check found, in the page's own words. A replay is about its own decision, and a joint check about its one case. */
function describe(verdict: Verdict, claims: Claims, replay?: number, joint = false): { title: string; text: string } {
  const subject = replay === undefined ? "" : `Decision ${replay + 1} · `;
  switch (verdict.status) {
    case "verified":
      return { title: "Verified · every decision reproduced", text: "" };
    case "decision_reproduced":
      return { title: `${subject}reproduced in this home`, text: "" };
    case "refused":
      return { title: `${subject || "Not checked · "}this home's records could not be read`,
        text: verdict.reason === "forecasts_unavailable" ? FORECASTS : LOCKS };
    case "blocked":
      return replay === undefined
        ? { title: `Not checked · decision ${verdict.index + 1} is blocked in this home`,
          text: `In this home ${BLOCKS[verdict.reason]}, so nothing about decision ${verdict.index + 1} is shown and no decision was compared.` }
        : { title: `${subject}blocked in this home`,
          text: `In this home ${BLOCKS[verdict.reason]}, so nothing about it is shown and nothing was compared.` };
    case "unverifiable": {
      const reason = words(verdict.reason);
      if (replay !== undefined)
        return { title: `${subject}cannot be checked`, text: `The home that made the study file says it blocked decision `
          + `${verdict.index + 1} (${reason}). The file carries nothing about it that any home can check, and nothing here `
          + "checked that claim. Nothing ran." };
      // The answer names the first decision the file marks blocked. The file's own list names every one, and
      // only the others were compared.
      const marked = claims.blocked;
      const one = marked.length === 1;
      const rest = Array.from({ length: claims.count }, (_, i) => i).filter(i => !marked.includes(i));
      const title = rest.length === 0 ? "Not verified · no decision can be checked"
        : one ? `Not verified · decision ${verdict.index + 1} cannot be checked`
        : `Not verified · ${marked.length} decisions cannot be checked`;
      const named = rest.length > 0 || one ? decisions(marked)
        : marked.length === 2 ? "both decisions" : `all ${marked.length} decisions`;
      const claim = `The home that made the study file says it blocked ${named} `
        + (one ? `(${reason}). The file carries nothing about it that any home can check, and nothing here checked that claim. `
          : `(decision ${verdict.index + 1}: ${reason}). The file carries nothing about them that any home can check, and `
            + "nothing here checked those claims. ");
      const compared = rest.length === 0
        ? (joint ? "This decision's case matches the file's case digest, but the decision was not compared"
          : "The cases match the file's case digests, but no decision was compared")
          + ", and neither were the effect counts, the coverage, the common scores or the study digest."
        : (rest.length === 1 ? `Decision ${rest[0] + 1}, the only decision the file gives evidence for, matches.`
          : `Each of the ${rest.length} decisions the file gives evidence for matches.`)
          + " The effect counts, the coverage, the common scores and the study digest include the blocked "
          + `${one ? "decision" : "decisions"}, so they were not compared.`;
      return { title, text: claim + compared };
    }
  }
  const d = verdict.difference;
  if (d.group === "engine")
    return { title: `${subject || "Not checked · "}another Krellbot release`,
      text: "This study file was made by another Krellbot release or dependency lock, and only the same one can check it. Nothing ran." };
  if (d.group === "cases")
    return { title: `${subject || "Not checked · "}another number of cases`,
      text: joint ? `The study file has ${plural(d.expected as number, "decision")}, and this decision is one case. Nothing ran.`
        : `The study file has ${plural(d.expected as number, "decision")} and the cases file has ${plural(d.actual as number, "case")}. Nothing ran.` };
  if (d.group === "input" && joint)
    return { title: `${subject || "Not checked · "}this decision's case differs`,
      text: "This decision's case is not the one the study used: its digest differs, so the study file was made from another pack revision or other inputs. Nothing ran." };
  if (d.group === "input")
    return { title: `${subject || "Not checked · "}case ${(d.index as number) + 1} differs`,
      text: `Case ${(d.index as number) + 1} is not the one the study used: its digest differs. Choose the cases the study was made from, in the same order. Nothing ran.` };
  if (DECISION_GROUPS.includes(d.group))
    return replay === undefined
      ? { title: `Not verified · decision ${(d.index as number) + 1} differs`,
        text: `The first difference is the ${where(d)} of decision ${(d.index as number) + 1}. Replay that decision to see both sides of it.` }
      : { title: `${subject}does not match`, text: `The first difference is the ${where(d)}.` };
  if (d.group === "document")
    return { title: "Not verified · the study file differs", text: "Every decision and total matches, but another part of the study file differs." };
  const verb = d.group === "effects" || d.group === "common" ? "differ" : "differs";
  return { title: `Not verified · the ${GROUPS[d.group]} ${verb}`, text: `Every decision matches, but the study's ${GROUPS[d.group]} ${verb}.` };
}

function Run({ value }: { value: Execution }) {
  return <>
    <p>{RUNS[value.status]}{value.reason !== null && <> · {words(value.reason)}</>}</p>
    {value.sequence.length > 0 && <ol className="study-panel-steps">{value.sequence.map(s => <li key={s.at_ms}>
      <strong>{words(s.status)} · {words(s.reason)}</strong>
      <span>{utc(s.at_ms)}</span>
      <span>Cash {s.cash} · Fees {s.fees} · Payout {s.payout}</span>
      {s.fills.map((f, i) => <span key={i}>{words(f.side)} {f.quantity} at {f.price} · fee {f.fee}</span>)}
    </li>)}</ol>}
  </>;
}

/** One side of a disputed decision: what it decided and each alternative's paper execution. */
function Side({ title, value }: { title: string; value: Decision }) {
  const id = useId();
  return <section className="study-panel-side" aria-labelledby={id}>
    <Heading level={4} id={id}>{title}</Heading>
    <Facts items={[
      ["Decision time", utc(value.decision_ms)],
      ["Source time", utc(value.as_of_ms)],
      ["Outcome", value.outcome === null ? "None"
        : words(value.outcome) + (value.target_yes === null ? "" : ` · YES ${value.target_yes === "1" ? "won" : "lost"}`)],
      ["Spot blend against the prior", (JUDGED[value.effect] ?? words(value.effect))
        + (value.reason === null ? "" : ` · ${words(value.reason)}`)],
    ]} />
    {ALTERNATIVES.map(mode => <div key={mode} className="study-panel-alternative">
      <Heading level={5}>{LABEL[mode]}</Heading>
      <p className="market-note">YES probability {value.probabilities[mode] ?? "none"}</p>
      <Run value={value.executions[mode]} />
    </div>)}
  </section>;
}

function Outcome({ verdict, claims, replay, heading, joint = false }:
  { verdict: Verdict; claims: Claims; replay?: number; heading: RefObject<HTMLHeadingElement | null>; joint?: boolean }) {
  const { title, text } = describe(verdict, claims, replay, joint);
  const sides = verdict.status === "decision_reproduced" || verdict.status === "mismatch" ? verdict.sides : null;
  return <Result title={title} heading={heading}>
    {text && <p>{text}</p>}
    {verdict.status === "verified" && <>
      <Facts items={[
        ["Decisions", verdict.decisions],
        ["Fills", verdict.fills],
        ["Executions that did not run", verdict.not_run],
        ["Study SHA-256", <code>{verdict.study_sha256}</code>],
      ]} />
      {joint ? <p className="market-note">Every field of the decision, each skip and its reason, every fill, the effect
        counts, the coverage, the common scores and the study digest match a fresh run of this decision in this home.
        That shows this pack revision and these inputs reproduce the study file. It does not show that they are
        genuine, that a forecast has skill or that trading would profit.</p>
        : <p className="market-note">Every field of every decision, each skip and its reason, every fill, the effect
        counts, the coverage, the common scores and the study digest match a fresh run of these cases in this home.
        That shows these cases reproduce the study file. It does not show that they are genuine, that a forecast has
        skill or that trading would profit.</p>}
    </>}
    {verdict.status === "mismatch" && verdict.difference.group !== "cases" && <Differences difference={verdict.difference} />}
    {sides && <>
      <div className="study-panel-sides">
        <Side title="Study file" value={sides.draft} />
        <Side title="This home" value={sides.local} />
      </div>
      <p className="market-note">A replay checks this one decision. It does not check the other decisions, the effect
        counts, the coverage, the common scores or the study digest.</p>
    </>}
  </Result>;
}

/** An alternative's counts over every case: forecasts, those settled YES or NO, and why the rest have none. */
function counted(c: Counted) {
  const none = Object.keys(c.no_forecast).sort().map(skip => `${words(skip)} ${c.no_forecast[skip]}`).join(", ");
  return `${plural(c.forecasts, "forecast")} · ${c.resolved} settled YES or NO` + (none && ` · no forecast: ${none}`);
}

/** What a case shows in a comparison. A case the study did not evaluate shows only why. */
function CaseRow({ value: c, index, common }: { value: Case; index: number; common: boolean }) {
  const effect = c.effect === "blocked" ? `Blocked · ${BLOCKS[c.reason as keyof typeof BLOCKS]}`
    : JUDGED[c.effect] ?? `${words(c.effect)} · ${words(c.reason ?? "")}`;
  return <tr>
    <th scope="row">Case {index + 1}</th>
    <td>{c.cutoff_ms === null ? "—" : utc(c.cutoff_ms)}</td>
    <td>{c.outcome === null ? "—"
      : words(c.outcome) + (c.target_yes === null ? "" : ` · YES ${c.target_yes === "1" ? "won" : "lost"}`)}</td>
    {ALTERNATIVES.map(mode => {
      const { probability_yes, skip } = c.alternatives[mode];
      return <td key={mode}>{c.cutoff_ms === null ? "—" : probability_yes ?? `No forecast · ${words(skip ?? "")}`}</td>;
    })}
    <td>{effect}</td>
    <td>{common ? "Yes" : "No"}</td>
  </tr>;
}

/** The market midpoint's Brier less an alternative's on the common sample, and the 95% interval of that difference. */
const against = (label: string, s: Scored): [string, ReactNode] => [`Midpoint minus ${label}`,
  `${change(s.difference)} · 95% interval ${change(s.interval[0])} to ${change(s.interval[1])}`];

/** Your cases compared: each case, each alternative's counts and, only above every floor, the common scores. A joint
 * decision is one case, which is never scored. */
function Compared({ comparison, heading, joint = false }:
  { comparison: Comparison; heading: RefObject<HTMLHeadingElement | null>; joint?: boolean }) {
  const { cases, common, coverage, scores } = comparison;
  const { market, spot, removed } = scores;
  const blocked = cases.flatMap((c, i) => c.effect === "blocked" ? [i] : []);
  return <Result title={joint ? "This decision compared" : `Your cases compared · ${plural(cases.length, "case")}`}
    heading={heading}>
    <Facts items={[
      ["Cases", cases.length],
      ["Blocked in this home", blocked.length ? decisions(blocked, "case") : "None"],
      ["Common sample", `${plural(market.n, "case")} · ${plural(market.clusters, "cutoff group")}`],
      ["Study SHA-256", <code>{comparison.study_sha256}</code>],
    ]} />
    <p className="market-caution">{joint ? "You chose this decision, so nothing here keeps it from favoring one forecast."
      : "You chose these cases, so nothing here keeps them from favoring one forecast."} This is research on recorded
      data, not market performance or a reason to trade. No replay, fill, order or balance is shown, and nothing is
      saved or armed.</p>
    {market.coverage_only ? <>
      <p className="market-caution">{market.n > 0
        ? "Counts only: the common sample is below the coverage floors, so the workstation gives no score."
        : joint ? "This decision is not in the common sample, so nothing is scored."
        : "None of these cases is in the common sample, so nothing is scored."}</p>
      <ul>{market.missed.map(m => <li key={m.floor}>{COMMON_FLOORS[m.floor]}: needs {m.required}, {m.short} short</li>)}</ul>
      <p className="market-note">The common sample holds the cases judged on a settled outcome, in time, that all three
        alternatives forecast. Scores need {SCORED_FORECASTS} of them across {EVENT_GROUPS} cutoff groups.</p>
    </> : !spot.coverage_only && !removed.coverage_only && <>
      <Facts items={[
        ["Market midpoint Brier", figure(market.brier)],
        ["Spot blend Brier", figure(spot.brier)],
        ["Prior without spot Brier", figure(removed.brier)],
        against("spot blend", spot),
        against("prior without spot", removed),
      ]} />
      <p className="market-note">Brier is the mean squared probability error, so lower is better. Midpoint minus an
        alternative is the market midpoint's Brier less the alternative's, on the same cases, and its 95% interval
        resamples whole cutoff groups. These figures describe the cases you chose and nothing more.</p>
    </>}
    <Heading level={4}>Forecasts of each alternative</Heading>
    <Facts items={ALTERNATIVES.map((mode): [string, ReactNode] => [LABEL[mode], counted(coverage[mode])])} />
    <div className="market-table study-panel-cases" tabIndex={0} role="region" aria-label="Each case">
      <table>
        <caption>{joint ? "This decision's case" : "Each case, in the order of your cases file"}</caption>
        <thead><tr>
          {["Case", "Cutoff", "Outcome", ...ALTERNATIVES.map(mode => LABEL[mode]), "Spot blend against the prior",
            "In the common sample"].map(column => <th key={column} scope="col">{column}</th>)}
        </tr></thead>
        <tbody>{cases.map((c, i) => <CaseRow key={c.input_sha256} value={c} index={i} common={common[i]} />)}</tbody>
      </table>
    </div>
  </Result>;
}

/** A problem to show. Each one gets its own id, so the same words a second time are a new alert. */
type Problem = { text: string; id: number };

function download(created: Created) {
  const url = URL.createObjectURL(new Blob([created.document], { type: "application/json" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = `btc-study-${created.study_sha256.slice(0, 12)}.json`;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/** The decision a check names, for the replay to start from, or null. */
function disputed(verdict: Verdict): number | null {
  if (verdict.status === "blocked" || verdict.status === "unverifiable") return verdict.index;
  if (verdict.status === "mismatch" && DECISION_GROUPS.includes(verdict.difference.group)) return verdict.difference.index;
  return null;
}

/** The study, of your cases or of the joint decision ``joint``. A joint decision sends its revision, receipt and
 * inputs instead of a cases file, to the `joint/` routes, and only inspecting a study file stays the same. */
function Study({ joint }: { joint?: JointDecision }) {
  const [cases, setCases] = useState<File>();
  const [created, setCreated] = useState<Created>();
  const [compared, setCompared] = useState<Comparison>();
  const [study, setStudy] = useState<File>();
  const [inspected, setInspected] = useState<Inspected>();
  const [checked, setChecked] = useState<Verdict>();
  const [choice, setChoice] = useState(0);
  const [replayed, setReplayed] = useState<Replayed>();
  const [busy, setBusy] = useState<Action | null>(null);
  const [problem, setProblem] = useState<Problem>();
  const body = useRef<HTMLDivElement>(null);
  const problemRef = useRef<HTMLParagraphElement>(null);
  const createdHeading = useRef<HTMLHeadingElement>(null);
  const comparedHeading = useRef<HTMLHeadingElement>(null);
  const claimsHeading = useRef<HTMLHeadingElement>(null);
  const checkedHeading = useRef<HTMLHeadingElement>(null);
  const replayedHeading = useRef<HTMLHeadingElement>(null);
  const focusNext = useRef<RefObject<HTMLElement | null> | null>(null);
  const controller = useRef<AbortController | null>(null);
  const problems = useRef(0);
  const casesNote = useId();
  const casesChosen = useId();
  const studyNote = useId();
  const studyChosen = useId();

  // Focus moves in the commit that shows its target, and only while it is in the panel or nowhere.
  useLayoutEffect(() => {
    const target = focusNext.current?.current;
    focusNext.current = null;
    const active = document.activeElement;
    if (target && (!active || active === document.body || body.current?.contains(active))) target.focus();
  });

  // Closing the panel drops the answer in flight.
  useEffect(() => () => { controller.current?.abort(); controller.current = null; }, []);

  function refuse(text: string) {
    problems.current += 1;
    focusNext.current = problemRef;
    setProblem({ text, id: problems.current });
  }

  /** Drop the answer in flight. The workstation finishes a study it started and then frees its place. */
  function stop() {
    controller.current?.abort();
    controller.current = null;
    setBusy(null);
    setProblem(undefined);
  }

  function chosen(next: File | undefined, kind: string) {
    if (next && (!next.size || next.size > FILE_LIMIT)) {
      refuse(`Choose a ${kind} file of 1 byte to 24 MiB.`);
      return undefined;
    }
    return next;
  }

  function chooseCases(next: File | undefined) {
    // Other cases make each answer about the cases stale. The study file's claims stay.
    stop();
    setCreated(undefined);
    setCompared(undefined);
    setChecked(undefined);
    setReplayed(undefined);
    setCases(chosen(next, "cases"));
  }

  function chooseStudy(next: File | undefined) {
    // Another study file makes its claims and each check stale. A study file made here stays.
    stop();
    setInspected(undefined);
    setChecked(undefined);
    setReplayed(undefined);
    setChoice(0);
    setStudy(chosen(next, "study"));
  }

  function chooseDecision(next: number) {
    if (busy === "rerun") stop();
    setReplayed(undefined);
    setChoice(next);
  }

  /** One request at a time. An answer that arrives after another file is chosen or the panel closes is dropped. */
  async function run(action: Action, work: (signal: AbortSignal) => Promise<void>) {
    if (controller.current) return;
    const ctl = new AbortController();
    controller.current = ctl;
    setBusy(action);
    setProblem(undefined);
    try {
      await work(ctl.signal);
    } catch (error) {
      if (ctl.signal.aborted) return;
      // Only choosing the file again lets the browser read it again.
      if (error instanceof Unreadable) (action === "inspect" ? setStudy : setCases)(undefined);
      refuse(joint && action !== "inspect" && error instanceof Unreadable ? INPUTS_UNREADABLE
        : failure(error, joint !== undefined));
    } finally {
      if (controller.current === ctl) {
        controller.current = null;
        setBusy(null);
      }
    }
  }

  /** The route of ``action``: a joint decision's own, except to inspect a study file, which needs no cases. */
  const route = (action: Action) => joint && action !== "inspect" ? `joint/${action}` : action;

  /** What a request sends of its cases, read as it is sent: your cases file, or the joint decision and its inputs. */
  function source() {
    const file = joint ? joint.inputs : cases;
    if (!file) return undefined;
    return async (signal: AbortSignal): Promise<Record<string, string>> => {
      const text = await read(file, signal);
      return joint ? { revision_id: joint.revision_id, receipt_sha256: joint.receipt_sha256, inputs: text }
        : { cases: text };
    };
  }

  function create() {
    const from = source();
    if (!from) return;
    void run("export", async signal => {
      setCreated(undefined);
      const answer = readCreated(await send(route("export"), await from(signal), signal));
      if (!answer) throw new Mismatch();
      focusNext.current = createdHeading;
      setCreated(answer);
    });
  }

  function compare() {
    const from = source();
    if (!from) return;
    void run("compare", async signal => {
      setCompared(undefined);
      const answer = readComparison(await send(route("compare"), await from(signal), signal));
      if (!answer) throw new Mismatch();
      focusNext.current = comparedHeading;
      setCompared(answer);
    });
  }

  function inspect() {
    const file = study;
    if (!file) return;
    void run("inspect", async signal => {
      setInspected(undefined);
      setChecked(undefined);
      setReplayed(undefined);
      setChoice(0);
      const text = await read(file, signal);
      const claims = readClaims(await send("inspect", { draft: text }, signal));
      if (!claims) throw new Mismatch();
      focusNext.current = claimsHeading;
      setInspected({ claims, text });
    });
  }

  function verify() {
    const from = source();
    const current = inspected;
    if (!from || !current) return;
    void run("verify", async signal => {
      setChecked(undefined);
      // The text that was inspected, not the file read again, so the check is of exactly the claims shown.
      const sent = { draft: current.text, ...await from(signal) };
      const verdict = readVerdict(await send(route("verify"), sent, signal), current.claims);
      if (!verdict) throw new Mismatch();
      focusNext.current = checkedHeading;
      setChecked(verdict);
      const named = disputed(verdict);
      if (named !== null) {
        // The decision it names is the one to replay.
        setReplayed(undefined);
        setChoice(named);
      }
    });
  }

  function rerun() {
    const from = source();
    const current = inspected;
    const index = choice;
    if (!from || !current) return;
    void run("rerun", async signal => {
      setReplayed(undefined);
      const sent = { draft: current.text, ...await from(signal), index };
      const verdict = readVerdict(await send(route("rerun"), sent, signal), current.claims, index);
      if (!verdict) throw new Mismatch();
      focusNext.current = replayedHeading;
      setReplayed({ index, verdict });
    });
  }

  const waiting = busy !== null || undefined;
  const claims = inspected?.claims;
  // A joint decision is always there to send. Your cases are there once a cases file is chosen.
  const ready = joint !== undefined || cases !== undefined;
  return <div className="study-panel-content" ref={body}>
    {joint ? <p>Compare this decision, make a study file of it, or check a study file against it, straight from the
      saved revision and the inputs above. Nobody writes a cases file. A study file records what the study decided and
      computed, with only digests of the decision's case.</p>
      : <p>Make a study file from your own BTC study cases, or check a study file made elsewhere against the cases it was
      made from. A study file records what the study decided and computed for each decision, in order, with only
      digests of the cases.</p>}
    <p className="market-caution">Research on recorded data only. Each replay runs in a temporary paper ledger
      outside your Krellbot home. Nothing is saved or armed, and a verified study is not market performance.</p>
    {joint ? <div className="study-panel-step">
      <Heading level={3}>1 · This decision</Heading>
      <p className="market-note">Each request sends this revision's SHA-256, the receipt's SHA-256 and the inputs file
        again. The workstation reads the saved revision as a replay does and builds the decision's one case from it and
        the inputs. Nothing the study computes in this home is shown unless it gives the receipt above.</p>
      <p className="market-note">Compare this decision shows its cutoff, outcome, the three forecasts and why any is
        missing. One decision is never scored.</p>
      <button type="button" aria-disabled={waiting} onClick={compare}>Compare this decision</button>
    </div> : <div className="study-panel-step">
      <Heading level={3}>1 · Your cases</Heading>
      <label className="market-field">Cases file
        <input type="file" accept=".json,application/json"
          aria-describedby={cases ? `${casesChosen} ${casesNote}` : casesNote} onChange={event => {
            const input = event.currentTarget;
            const next = input.files?.[0];
            // Cleared at once, so choosing the same file again, as after editing it, is a new choice.
            input.value = "";
            chooseCases(next);
          }} /></label>
      {cases && <p className="market-note" id={casesChosen}>Chosen cases: {cases.name}</p>}
      <p className="market-note" id={casesNote}>A JSON list of 1 to 128 BTC study cases of at most 24 MiB, one per
        contract, each with exactly <code>recording</code>, <code>mapping</code>, <code>spot</code>, <code>pack</code>,{" "}
        <code>decision_ms</code> and <code>as_of_ms</code>. Each request sends it, and the workstation keeps none of it.</p>
      <p className="market-note">Compare your cases runs the study on them in this home and shows, for each case, its
        cutoff, outcome, the three forecasts and why any is missing. Scores appear only once {SCORED_FORECASTS} cases
        decided in time that settled YES or NO have all three forecasts, across {EVENT_GROUPS} cutoffs.</p>
      <button type="button" disabled={!cases} aria-disabled={waiting} onClick={compare}>Compare your cases</button>
    </div>}
    {compared && <Compared comparison={compared} heading={comparedHeading} joint={joint !== undefined} />}
    <div className="study-panel-step">
      <Heading level={3}>2 · Make a study file</Heading>
      {joint ? <p className="market-note">Runs the study on this decision in this home. If this home blocks it, it goes
        into the file with nothing about it that another home could check.</p>
        : <p className="market-note">Runs the study on your cases in this home. A decision this home blocks goes into the
        file with nothing about it that another home could check.</p>}
      <button type="button" disabled={!ready} aria-disabled={waiting} onClick={create}>Create study file</button>
    </div>
    {created && <Result title={`Study file made · ${plural(created.count, "decision")}`} heading={createdHeading}>
      <Facts items={[
        ["Decisions", created.count],
        ["Blocked in this home", created.blocked.length ? decisions(created.blocked) : "None"],
        ["Study SHA-256", <code>{created.study_sha256}</code>],
      ]} />
      {created.blocked.length > 0 && <p className="market-caution">No other home can check {decisions(created.blocked)}:
        the file says only that this home blocked {created.blocked.length === 1 ? "it" : "them"}.</p>}
      {joint ? <p className="market-note">It holds times, simulated amounts and digests, but no pack, recording, spot row,
        free text, market name or path. Another home can check it here once it has saved this pack revision and replayed
        this decision on the same inputs, with the same Krellbot release. Without the pack and the inputs, a home can
        only inspect what the file claims.</p>
        : <p className="market-note">It holds times and simulated amounts but no recording, spot row, pack, market name or
        path. Checking it takes the same cases in the same order and the same Krellbot release.</p>}
      <button type="button" onClick={() => download(created)}>Download study file</button>
    </Result>}
    <div className="study-panel-step">
      <Heading level={3}>3 · Check a study file</Heading>
      <div className="market-controls">
        <label className="market-field">Study file
          <input type="file" accept=".json,application/json"
            aria-describedby={study ? `${studyChosen} ${studyNote}` : studyNote} onChange={event => {
              const input = event.currentTarget;
              const next = input.files?.[0];
              input.value = "";
              chooseStudy(next);
            }} /></label>
        <button type="button" disabled={!study} aria-disabled={waiting} onClick={inspect}>Inspect study file</button>
      </div>
      {study && <p className="market-note" id={studyChosen}>Chosen study file: {study.name}</p>}
      <p className="market-note" id={studyNote}>A study file of at most 24 MiB. Inspecting shows what it claims, and
        nothing runs until you verify it or replay one of its decisions.</p>
    </div>
    {claims && <Result title={`Unverified study file · ${plural(claims.count, "decision")}`} heading={claimsHeading}>
      <Facts items={[
        ["Decisions", claims.count],
        ["Blocked where it was made", claims.blocked.length ? decisions(claims.blocked) : "None"],
        ["Study SHA-256", <code>{claims.study_sha256}</code>],
      ]} />
      <p className="market-caution">{checked || replayed
        ? "These are the file's own claims. Only the results below say what this home checked."
        : "These are the file's own claims, and nothing has checked them yet."}
        {claims.blocked.length > 0 && ` It carries nothing anyone can check about ${decisions(claims.blocked)}.`}</p>
      <details>
        <summary>Case digests</summary>
        <ol className="study-panel-digests">{claims.inputs.map(input => <li key={input}><code>{input}</code></li>)}</ol>
      </details>
      {joint ? <p className="market-note">Verify every decision runs the whole study again on this decision's case in this
        home and compares every field. Replay this decision runs that case and shows both sides of its decision.</p>
        : <p className="market-note">Verify every decision runs the whole study again on your cases in this home and
        compares every field. Replay this decision runs one case and shows both sides of its decision.</p>}
      <div className="market-controls">
        <button type="button" disabled={!ready} aria-disabled={waiting} onClick={verify}>Verify every decision</button>
      </div>
      <div className="market-controls">
        <label className="market-field">Decision to replay
          <select value={choice} onChange={event => chooseDecision(Number(event.currentTarget.value))}>
            {claims.inputs.map((input, i) => <option key={input} value={i}>
              Decision {i + 1}{claims.blocked.includes(i) ? " · blocked where it was made" : ""}</option>)}
          </select></label>
        <button type="button" disabled={!ready} aria-disabled={waiting} onClick={rerun}>Replay this decision</button>
      </div>
      {!ready && <p className="market-note">Choose the cases file in step 1 to verify or replay.</p>}
    </Result>}
    {busy && <p role="status">{(joint ? JOINT_BUSY : BUSY)[busy]}</p>}
    {problem && <p key={problem.id} role="alert" tabIndex={-1} ref={problemRef}>{problem.text}</p>}
    {checked && claims && <Outcome verdict={checked} claims={claims} heading={checkedHeading} joint={joint !== undefined} />}
    {replayed && claims && <Outcome verdict={replayed.verdict} claims={claims} replay={replayed.index}
      heading={replayedHeading} joint={joint !== undefined} />}
  </div>;
}

/** The study of one replayed joint decision, under its receipt in the joint panel (ADR 1309). It opens on demand,
 * nothing is sent until a button is pressed, and closing forgets every file and answer. The joint panel removes it
 * when another pack or other inputs are chosen or the decision is replayed again. */
export function JointStudy({ decision }: { decision: JointDecision }) {
  const [open, setOpen] = useState(false);
  const bodyId = useId();
  return <section className="joint-paper-step study-panel joint-study" aria-label="Study this joint decision">
    <h3><button type="button" aria-controls={bodyId} aria-expanded={open} onClick={() => setOpen(!open)}>
      Study this joint decision</button></h3>
    <div id={bodyId} hidden={!open}>{open && <Depth value={1}><Study joint={decision} /></Depth>}</div>
  </section>;
}

/** Opens on demand. Nothing is sent until a button is pressed, and closing forgets every file and answer. */
export function StudyPanel() {
  const [open, setOpen] = useState(false);
  const bodyId = useId();
  return <section className="market-panel study-panel" aria-label="Frozen BTC studies">
    <div className="market-heading">
      <h2><button type="button" aria-controls={bodyId} aria-expanded={open} onClick={() => setOpen(!open)}>
        Frozen BTC studies</button></h2>
    </div>
    <div id={bodyId} className="study-panel-body" hidden={!open}>{open && <Study />}</div>
  </section>;
}
