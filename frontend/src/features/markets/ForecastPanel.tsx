import { useEffect, useId, useLayoutEffect, useRef, useState, type FormEvent, type RefObject } from "react";
import { plainTime } from "../../components/format/timeFormat";
import { getCsrf } from "../../session";
import { PROVIDERS, type Provider } from "./client";
import { estimateProbability, inputVersion, MAX_CASES, MAX_SOURCE, plainSource, validCounts, validSource } from "./forecastEstimate";

const BASE = "/api/v1/prediction-forecasts";
/** The workstation resamples event groups with this seed (ADR 1203). Any other seed is not its answer. */
const SEED = 4703;
/** A calibration range with fewer forecasts than this shows no YES share. */
const FEW = 10;
/** The latest time a Date can hold. */
const MAX_MS = 8.64e15;
const HORIZONS = { resolution: "At resolution", "1h": "1 hour ahead", "24h": "24 hours ahead", "7d": "7 days ahead" };
const OUTCOMES = {
  pending: "Outcome pending",
  settled: "Settled",
  late: "Late: no reading proves it came before the outcome",
  void: "Void",
  unresolved: "Unresolved",
  disputed: "Disputed",
  withheld: "Not in training · result hidden until reveal",
};
const MARKET_IDS: Record<Provider, RegExp> = {
  kalshi: /^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$/,
  polymarket: /^[1-9][0-9]{0,19}$/,
};
/** A YES probability as the registry stores it. */
const PROBABILITY = /^(0(\.[0-9]{1,18})?|1(\.0{1,18})?)$/;
const SCORE_KEYS = ["n", "brier", "paired", "unmatched", "paired_brier", "midpoint_brier", "difference", "clusters",
  "seed", "interval", "deciles", "spreads"];
/** Everything a market reading adds to a record. A withheld record carries none of it. */
const READING_FIELDS = ["outcome_ms", "target_yes", "undecided_ms", "not_open_ms", "decided_ms"];
const OBSERVED_KEYS = ["close_ms", "event_ticker", "events"];

type Value = string | null;
type Decile = { n: number; forecast: Value; observed: Value };
type Spread = { n: number; brier: Value; midpoint_brier: Value };
type Scores = {
  n: number; paired: number; unmatched: number; clusters: number; seed: number;
  brier: Value; paired_brier: Value; midpoint_brier: Value; difference: Value;
  interval: [string, string] | null; deciles: Decile[]; spreads: Spread[];
};
type Frozen = { sha256: string; cutoff_ms: number; embargo_ms: number; train: Scores };
type Locked = Frozen & { state: "locked"; counts: { train: number; held: number } };
type Revealed = Frozen & { state: "revealed"; counts: { train: number; held: number; test: number; purged: number }; test: Scores };
type Split = { state: "unlocked" } | Locked | Revealed;
type Horizon = keyof typeof HORIZONS;
type Outcome = keyof typeof OUTCOMES;
type Row = {
  provider: Provider; market_id: string; horizon: Horizon; probability_yes: string | null;
  declared_ms: number; outcome: Outcome; target_yes: "0" | "1" | null;
  // Checked row by row when shown (see `DeclaredWith`), so one damaged value hides only its own line.
  source?: unknown; input_version?: unknown; as_of_ms?: unknown; expires_at_ms?: unknown;
};
type Evidence = { split: Split; rows: Row[] };
type Plan = { cutoff_ms: number; embargo_ms: number };
/** What the person typed for an estimate from past outcomes. */
type Counts = {
  provider: Provider; market_id: string; cases: number; yes: number; source: string; as_of_ms: number; expires_at_ms: number;
};
/** The forecast the workstation worked out from those counts, as it would be declared. */
type Worked = {
  provider: Provider; market_id: string; horizon: "resolution"; probability_yes: string; source: string;
  input_version: string; as_of_ms: number; expires_at_ms: number;
};
type Estimate = { inputs: Counts; forecast: Worked; sha256: string };
type Step = "read" | "check" | "lock" | "reveal" | "estimate" | "register";
type Review = { kind: "lock"; plan: Plan } | { kind: "reveal"; sha256: string } | { kind: "estimate"; estimate: Estimate };
/** The declaration fields a registered estimate must show, exactly as reviewed. */
const DECLARED = ["provider", "market_id", "horizon", "probability_yes", "source", "input_version", "as_of_ms",
  "expires_at_ms"] as const;
/** Thirty days: the longest a forecast may stay valid after its data time. */
const WINDOW_MS = 30 * 86_400_000;

const isObject = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v !== null && !Array.isArray(v);
/** Exactly these fields, so an answer carrying anything more, such as a held-back result, is refused. */
const exactly = (v: Record<string, unknown>, fields: string[]) =>
  Object.keys(v).length === fields.length && fields.every(field => Object.hasOwn(v, field));
const count = (v: unknown): v is number => Number.isSafeInteger(v) && (v as number) >= 0;
const time = (v: unknown): v is number => count(v) && v > 0 && v <= MAX_MS;
/** A data time, which may be the epoch itself, within the range a browser can show. */
const moment = (v: unknown): v is number => count(v) && v <= MAX_MS;
const hash = (v: unknown): v is string => typeof v === "string" && /^[0-9a-f]{64}$/.test(v);
const decimal = (v: unknown, min: number, max: number): v is string =>
  typeof v === "string" && /^-?\d+(\.\d+)?$/.test(v) && Number(v) >= min && Number(v) <= max;
const known = <T extends object>(table: T, v: unknown): v is keyof T => typeof v === "string" && Object.hasOwn(table, v);
const plural = (n: number, one: string, many = one + "s") => n.toLocaleString("en") + " " + (n === 1 ? one : many);
const identity = (row: { provider: unknown; market_id: unknown; horizon?: unknown }) =>
  JSON.stringify([row.provider, row.market_id, row.horizon ?? null]);

/** A mean is known only when it averages something. */
function metric(v: unknown, size: number, min = 0, max = 1) {
  return size > 0 ? decimal(v, min, max) : v === null;
}

function validScores(s: unknown): s is Scores {
  if (!isObject(s) || !exactly(s, SCORE_KEYS) || s.seed !== SEED) return false;
  const { n, paired, unmatched, clusters, interval, deciles, spreads } = s;
  if (!count(n) || !count(paired) || !count(unmatched) || !count(clusters)) return false;
  if (paired + unmatched !== n || clusters > paired || (clusters === 0) !== (paired === 0)) return false;
  if (!metric(s.brier, n) || !metric(s.paired_brier, paired) || !metric(s.midpoint_brier, paired)
    || !metric(s.difference, paired, -1)) return false;
  // The workstation resamples only two or more groups. A one-group interval is refused, never shown.
  if (clusters >= 2 ? !(Array.isArray(interval) && interval.length === 2 && interval.every(x => decimal(x, -1, 1))
    && Number(interval[0]) <= Number(interval[1])) : interval !== null) return false;
  if (!Array.isArray(deciles) || deciles.length !== 10 || !Array.isArray(spreads) || spreads.length !== 3) return false;
  const ranges = deciles.every((d: unknown, i) => isObject(d) && exactly(d, ["n", "forecast", "observed"]) && count(d.n)
    && metric(d.forecast, d.n, i / 10, (i + 1) / 10) && metric(d.observed, d.n));
  const buckets = spreads.every((d: unknown) => isObject(d) && exactly(d, ["n", "brier", "midpoint_brier"]) && count(d.n)
    && metric(d.brier, d.n) && metric(d.midpoint_brier, d.n));
  return ranges && buckets && (deciles as Decile[]).reduce((sum, d) => sum + d.n, 0) === n
    && (spreads as Spread[]).reduce((sum, d) => sum + d.n, 0) === paired;
}

function validSplit(v: unknown): v is Split {
  if (!isObject(v)) return false;
  if (v.state === "unlocked") return exactly(v, ["state"]);
  const fields = ["state", "sha256", "cutoff_ms", "embargo_ms", "counts", "train"];
  if (!(v.state === "locked" ? exactly(v, fields) : v.state === "revealed" && exactly(v, [...fields, "test"]))) return false;
  const { cutoff_ms, embargo_ms, counts, train } = v;
  if (!hash(v.sha256) || !time(cutoff_ms) || !count(embargo_ms) || embargo_ms >= cutoff_ms || !validScores(train)
    || !isObject(counts) || counts.train !== train.n || !count(counts.held)) return false;
  // Before the reveal only the held-back total exists. A test count or score would be a held-back result.
  if (v.state === "locked") return exactly(counts, ["train", "held"]);
  return exactly(counts, ["train", "held", "test", "purged"]) && validScores(v.test) && counts.test === v.test.n
    && count(counts.purged) && counts.held === v.test.n + counts.purged;
}

function validRow(r: unknown): r is Row {
  if (!isObject(r)) return false;
  const { provider, market_id, probability_yes, outcome, target_yes } = r;
  if (!known(MARKET_IDS, provider) || typeof market_id !== "string" || !MARKET_IDS[provider].test(market_id)) return false;
  if (!known(HORIZONS, r.horizon) || !time(r.declared_ms) || !known(OUTCOMES, outcome)) return false;
  if (probability_yes === null ? !(typeof r.skip_reason === "string" && /^[a-z_]{1,64}$/.test(r.skip_reason))
    : !(typeof probability_yes === "string" && PROBABILITY.test(probability_yes))) return false;
  // A withheld record shows its declaration only. Anything a reading added means the mask failed.
  if (outcome === "withheld") return READING_FIELDS.every(k => r[k] === null) && !OBSERVED_KEYS.some(k => Object.hasOwn(r, k));
  return outcome === "settled" ? target_yes === "0" || target_yes === "1" : target_yes === null;
}

function validRows(v: unknown, split: Split): v is { forecasts: Row[] } {
  if (!isObject(v) || !exactly(v, ["forecasts"]) || !Array.isArray(v.forecasts) || !v.forecasts.every(validRow)) return false;
  const rows = v.forecasts as Row[];
  if (new Set(rows.map(identity)).size !== rows.length) return false;
  const shown = rows.filter(row => row.outcome !== "withheld").length;
  // Only a locked split withholds records, and it shows at most its training records.
  return split.state === "locked" ? shown <= split.counts.train : shown === rows.length;
}

function validLock(v: unknown): v is { sha256: string; counts: Locked["counts"] } {
  if (!isObject(v) || !exactly(v, ["train", "sha256", "counts"]) || !hash(v.sha256) || !Array.isArray(v.train)) return false;
  const { counts, train } = v;
  return isObject(counts) && exactly(counts, ["train", "held"]) && counts.train === train.length && train.length > 0
    && count(counts.held) && counts.held > 0
    && train.every((row: unknown) => isObject(row) && known(MARKET_IDS, row.provider) && typeof row.market_id === "string");
}

function validReveal(v: unknown, sha256: string, split: Locked) {
  return isObject(v) && exactly(v, ["version", "cutoff_ms", "embargo_ms", "family_revision", "train", "test", "purged", "sha256"])
    && v.version === 1 && v.sha256 === sha256 && v.cutoff_ms === split.cutoff_ms && v.embargo_ms === split.embargo_ms
    && [v.train, v.test, v.purged].every(Array.isArray);
}

/** The forecast these counts give by the stated method, as the workstation must answer it. */
function worked(inputs: Counts): Worked {
  const { provider, market_id, cases, yes, source, as_of_ms, expires_at_ms } = inputs;
  return { provider, market_id, horizon: "resolution", probability_yes: estimateProbability(yes, cases), source,
    input_version: inputVersion(yes, cases), as_of_ms, expires_at_ms };
}

/** Exactly the forecast these counts give, and its digest. Anything else is never shown for review. */
function validEstimate(v: unknown, inputs: Counts): v is { forecast: Worked; sha256: string } {
  if (!isObject(v) || !exactly(v, ["forecast", "sha256"]) || !hash(v.sha256) || !isObject(v.forecast)) return false;
  const answer = v.forecast;
  const expected = worked(inputs);
  return exactly(answer, [...DECLARED]) && DECLARED.every(key => answer[key] === expected[key]);
}

/** Why these counts cannot be sent, in the page's words, or "" when they can. The workstation checks them again. */
function countsProblem(inputs: Counts) {
  const { provider, market_id, cases, yes, source, as_of_ms, expires_at_ms } = inputs;
  if (!MARKET_IDS[provider].test(market_id))
    return provider === "kalshi" ? "Enter the Kalshi contract ticker." : "Enter the Polymarket market ID, in digits only.";
  if (!validCounts(yes, cases))
    return `Enter whole numbers: from 1 to ${MAX_CASES.toLocaleString("en")} comparable cases, and no more YES cases than that.`;
  if (!validSource(source)) return `Name where these counts come from, in up to ${MAX_SOURCE} plain characters.`;
  if (!moment(as_of_ms) || !time(expires_at_ms) || expires_at_ms <= as_of_ms || expires_at_ms - as_of_ms > WINDOW_MS)
    return "Enter both times in UTC, with the expiry after the counts' time and no more than 30 days after it.";
  return "";
}

/** The workstation refused. `code` is its own reason. The session checks send none. */
class Refusal extends Error {
  constructor(readonly status: number, readonly code: string, readonly retry: number | null) { super(code); }
}
/** The answer does not match what was asked. */
class Mismatch extends Error {}
/** No answer arrived, so whether a change was made is unknown. */
class NoAnswer extends Error {}
/** A change was accepted, but the forecasts read after it do not agree with its answer. */
class Disagrees extends Error {}

/**
 * The refusals each route sends before it changes anything, so the shown state still holds. Any other refusal of a
 * change, such as a server failure, leaves the outcome unknown. Unreadable records show nothing at any step.
 */
const UNCHANGED: Record<Step, string[]> = {
  read: [],
  check: ["prediction_offline", "prediction_not_found", "prediction_rate_limited", "prediction_unavailable",
    "prediction_upstream_error", "prediction_bad_response", "invalid_observation"],
  lock: ["holdout_busy", "capture_busy", "capture_interrupted", "capture_unavailable", "family_risk_unknown",
    "holdout_unavailable"],
  reveal: ["holdout_busy", "holdout_unavailable"],
  // A preview never writes, so it changes nothing whatever its answer. See `unchanged`.
  estimate: [],
  register: ["invalid_estimate", "estimate_changed", "forecasts_busy"],
};

/** The loopback session checks run before every route, so their refusal changed nothing. They send no code. */
const session = (error: Refusal) => error.status === 401 || (error.status === 403 && !error.code);

function unchanged(error: unknown, step: Step) {
  if (step === "estimate") return true;
  return error instanceof Refusal && (session(error) || UNCHANGED[step].includes(error.code));
}

async function request(path: string, signal: AbortSignal, body?: object): Promise<unknown> {
  let response: Response;
  try {
    response = await fetch(BASE + path, {
      cache: "no-store", credentials: "same-origin", redirect: "error", signal,
      ...(body && { method: "POST", body: JSON.stringify(body),
        headers: { "Content-Type": "application/json", "X-Krellbot-CSRF": getCsrf() } }),
    });
  } catch (cause) {
    if (signal.aborted) throw cause;
    throw new NoAnswer();
  }
  if (!response.ok) {
    const data: unknown = await response.json().catch(() => null);
    const code = isObject(data) && isObject(data.error) && typeof data.error.code === "string" ? data.error.code : "";
    const after = Number(response.headers.get("Retry-After"));
    throw new Refusal(response.status, code, Number.isSafeInteger(after) && after > 0 && after <= 60 ? after : null);
  }
  return response.json().catch(() => { throw new Mismatch(); });
}

/** The page's own words for each refusal. Text from the workstation is never shown. */
function failure(error: unknown, step: Step): string {
  const nothing = { read: "", check: " Nothing was recorded.", lock: " Nothing was locked.", reveal: " Nothing was revealed.",
    estimate: " Nothing was registered.", register: " Nothing was registered." }[step];
  if (error instanceof Refusal) {
    const wait = error.retry ? ` Try again in ${plural(error.retry, "second")}.` : " Try again shortly.";
    if (session(error)) return "Reconnect to the workstation and try again.";
    const placed = unchanged(error, step) || (error.code === "forecasts_unavailable" && step !== "lock" && step !== "reveal");
    switch (placed && error.code) {
      case "forecasts_unavailable":
        return "The local forecast records could not be read, so no forecasts or scores are shown." + nothing
          + " They stay unreadable until they are repaired or restored from a backup.";
      case "holdout_busy": return "The local store is busy." + nothing + wait;
      case "capture_busy": return "Another connection is using the capture archive." + nothing + wait;
      case "capture_interrupted":
        return "A crash left a write in the capture archive unfinished." + nothing
          + " The next capture pass clears it. Then lock again.";
      case "capture_unavailable":
        return "The capture archive could not be read, so nothing was locked. Midpoints are saved only at the lock."
          + " Repair or restore the archive first. Moving it aside would lock with no midpoints.";
      case "family_risk_unknown":
        return "The saved event family limits could not be read, so nothing was locked. Restore them from a backup first.";
      case "holdout_unavailable":
        return step === "lock"
          ? "Nothing was locked. A split may already be locked with another cutoff or embargo, or there is not yet"
            + " a scorable forecast on both sides of the cutoff. Refresh to check."
          : "Nothing was revealed. The frozen sample did not match or could not be read. Refresh to check.";
      case "prediction_offline":
        return "Outcome checks need public provider data. Offline sample mode is on, so nothing was read or recorded.";
      case "prediction_not_found": return "The provider did not find this market." + nothing;
      case "prediction_rate_limited": return "The provider is busy." + nothing + wait;
      case "prediction_unavailable": return "The provider could not be reached." + nothing + " Try again later.";
      case "prediction_upstream_error": return "The provider could not answer." + nothing + " Try again later.";
      case "prediction_bad_response": return "The provider's answer could not be used." + nothing + " Try again later.";
      case "invalid_observation":
        return "The workstation refused this reading, so nothing was recorded. Refresh the list, then check again.";
      case "invalid_estimate":
        return step === "register"
          ? "The workstation no longer accepts this estimate, so nothing was registered. Its expiry may have passed or the"
            + " clock may have changed since the review. Review the estimate again."
          // The workstation's own character tables decide which source characters it stores, so name the source too.
          : "The workstation refused these values, so nothing was registered. Check that Source of these counts has no"
            + " character it cannot store, that the counts' time is not in the future, and that the estimate expires later"
            + " than now and within 30 days of that time.";
      case "estimate_changed":
        return "These values no longer give the forecast you reviewed, so nothing was registered. Review the estimate again.";
      case "forecasts_busy": return "The local store is busy." + nothing + wait;
    }
  }
  if (step === "read") {
    if (error instanceof NoAnswer) return "The workstation did not answer. Refresh to try again.";
    if (error instanceof Mismatch) return "The answer did not match what was asked, so nothing is shown. Refresh to try again.";
    return "Forecast evaluation is unavailable. Refresh to try again.";
  }
  // A preview writes nothing, so whatever went wrong, nothing was registered.
  if (step === "estimate") {
    if (error instanceof NoAnswer) return "The workstation did not answer, so there is nothing to review. Nothing was registered.";
    if (error instanceof Mismatch) return "The answer did not match these values, so there is nothing to review. Nothing was registered.";
    return "The estimate could not be worked out, so there is nothing to review. Nothing was registered.";
  }
  if (error instanceof NoAnswer) return "The workstation did not answer, so it is unknown whether anything changed. Refresh to check.";
  if (error instanceof Mismatch) return "The answer did not match this request. Refresh to check what changed.";
  return "The workstation could not complete this, so it is unknown whether anything changed. Refresh to check.";
}

/** Why the forecasts could not be shown after a change the workstation accepted. */
function afterwards(error: unknown) {
  if (error instanceof Disagrees || error instanceof Mismatch)
    return "The forecasts read afterwards did not match this request, so nothing is shown. Refresh to check.";
  return "Reading the forecasts again failed. " + failure(error, "read");
}

async function readEvidence(signal: AbortSignal): Promise<Evidence> {
  const split = await request("/scores", signal);
  if (!validSplit(split)) throw new Mismatch();
  const list = await request("", signal);
  if (!validRows(list, split)) throw new Mismatch();
  return { split, rows: list.forecasts };
}

const number = new Intl.NumberFormat("en", { maximumSignificantDigits: 4 });
function shown(x: Value, percent = false) {
  return x === null ? "Unknown" : number.format(Number(x) * (percent ? 100 : 1)).replace("-", "−") + (percent ? "%" : "");
}
/** More significant digits, made once each, for probabilities near 0 or 1. */
const digits: Intl.NumberFormat[] = [];
/**
 * A declared YES probability as a percentage. It reads 0% or 100% only when it is exactly 0 or 1: near either end it
 * shows as many digits as it takes, so an estimate, which is never 0 or 1, never looks like a certainty.
 */
function percent(p: string) {
  if (/^[01](\.0+)?$/.test(p)) return shown(p, true);
  for (let n = 4; n <= 21; n++) {
    digits[n] ??= new Intl.NumberFormat("en", { maximumSignificantDigits: n });
    const text = digits[n].format(Number(p) * 100);
    if (text !== "0" && text !== "100") return text + "%";
  }
  // Closer to 1 than a float can tell apart: move the exact decimal point two places instead.
  const fraction = p.slice(2).padEnd(2, "0");
  const rest = fraction.slice(2).replace(/0+$/, "");
  return String(Number(fraction.slice(0, 2))) + (rest ? "." + rest : "") + "%";
}
function signed(x: Value) {
  return x !== null && Number(x) > 0 ? "+" + shown(x) : shown(x);
}
function utc(ms: number) {
  return new Date(ms).toISOString().replace(".000Z", "Z");
}
/** An exact duration: an embargo the workstation answers need not be whole minutes. */
function duration(ms: number) {
  if (ms % 60_000 === 0) return plural(ms / 60_000, "minute");
  return ms % 1000 === 0 ? plural(ms / 1000, "second") : plural(ms, "millisecond");
}

/**
 * What a cutoff means here, so a local time typed as UTC shows before the lock. Shown only before the lock, when the
 * list already shows every record, so the counts reveal nothing new.
 */
function zoneCheck(cutoff: number, rows: Row[]) {
  const before = rows.filter(row => row.declared_ms < cutoff).length;
  return `That cutoff is ${plainTime(cutoff).text} in this browser's time zone. Of the ${plural(rows.length, "declared forecast")}`
    + ` listed, ${before} ${before === 1 ? "was" : "were"} declared before it and ${rows.length - before} at or after it.`;
}

function Report({ title, scores: s, sample }: { title: string; scores: Scores; sample: string }) {
  const id = useId();
  const interval = s.interval ? `${signed(s.interval[0])} to ${signed(s.interval[1])}`
    : s.paired === 0 ? "Unknown: no forecast has a midpoint"
    : `Not shown: needs two or more event groups with midpoints, and this sample has ${s.clusters}`;
  return <section className="forecast-report" aria-labelledby={id}>
    <h3 id={id}>{title}</h3>
    <p>Measured on {plural(s.n, `settled ${sample} forecast`)}. {plural(s.paired, "has", "have")} a market midpoint
      saved at the lock, from {plural(s.clusters, "event group")}. {s.unmatched === 0 ? "None is missing a midpoint."
        : `${plural(s.unmatched, "forecast")} ${s.unmatched === 1 ? "has" : "have"} no midpoint, so ${s.unmatched === 1 ? "it counts" : "they count"} only in the all-forecast score.`}</p>
    <dl className="market-facts">
      <div><dt>Forecast Brier · all {plural(s.n, "forecast")}</dt><dd>{shown(s.brier)}</dd></div>
      <div><dt>Forecast Brier · {plural(s.paired, "forecast")} with a midpoint</dt><dd>{shown(s.paired_brier)}</dd></div>
      <div><dt>Midpoint Brier · the same {plural(s.paired, "forecast")}</dt><dd>{shown(s.midpoint_brier)}</dd></div>
      <div><dt>Midpoint minus forecast · {plural(s.paired, "pair")}</dt><dd>{signed(s.difference)}</dd></div>
      <div><dt>95% interval of that difference · {plural(s.clusters, "event group")} resampled 1,000 times</dt><dd>{interval}</dd></div>
    </dl>
    <p className="market-note">Brier is the mean squared probability error. Lower is better. A positive difference means
      these forecasts erred less than the midpoint on this sample only. It does not show an edge. No fill, order, balance,
      profit or return enters any figure here.</p>
    <div className="forecast-grids">
      <div className="market-table">
        <table className="market-quotes">
          <caption>Calibration · {plural(s.n, "forecast")} in ten YES ranges</caption>
          <thead><tr><th scope="col">YES range</th><th scope="col">Forecasts</th><th scope="col">Mean forecast</th>
            <th scope="col">Resolved YES</th></tr></thead>
          <tbody>{s.deciles.map((d, i) => <tr key={i}>
            <th scope="row">{10 * i}–{10 * i + 10}%</th><td>{d.n}</td><td>{shown(d.forecast, true)}</td>
            <td>{d.n > 0 && d.n < FEW ? "Too few to judge" : shown(d.observed, true)}</td>
          </tr>)}</tbody>
        </table>
      </div>
      <div className="market-table">
        <table className="market-quotes">
          <caption>Brier by quoted spread · {plural(s.paired, "forecast")} with a midpoint</caption>
          <thead><tr><th scope="col">Spread</th><th scope="col">Forecasts</th><th scope="col">Forecast</th>
            <th scope="col">Midpoint</th></tr></thead>
          <tbody>{s.spreads.map((d, i) => <tr key={i}>
            <th scope="row">{["Up to 2¢", "Over 2¢ to 5¢", "Over 5¢"][i]}</th><td>{d.n}</td>
            <td>{shown(d.brier)}</td><td>{shown(d.midpoint_brier)}</td>
          </tr>)}</tbody>
        </table>
      </div>
    </div>
    <p className="market-note">Each YES range includes its lower edge, and the last includes 100%. A range with fewer
      than {FEW} forecasts shows no YES share, because so few events cannot show calibration. Unknown means empty.</p>
  </section>;
}

function probability(row: Row) {
  return row.probability_yes === null ? "Skipped" : "YES " + percent(row.probability_yes);
}

function status(row: Row, locked: boolean) {
  // While locked no outcome is shown, not even a training one, so a wrongly unmasked record shows nothing.
  if (locked) return row.outcome === "withheld" ? OUTCOMES.withheld : "In training";
  if (row.outcome === "settled") return row.target_yes === "1" ? "Settled YES" : "Settled NO";
  return OUTCOMES[row.outcome];
}

function Declarations({ rows, split, busy, check }: {
  rows: Row[]; split: Split; busy: boolean; check: (row: Row) => void;
}) {
  const contracts = new Map<string, Row[]>();
  for (const row of rows) {
    const key = identity({ provider: row.provider, market_id: row.market_id });
    contracts.set(key, [...(contracts.get(key) ?? []), row]);
  }
  if (!rows.length) return <p className="market-note">No forecasts declared yet.</p>;
  return <ul className="market-list">{[...contracts.values()].map(group => {
    const [first] = group;
    // Before the lock only. A later reading can contradict a settled result, so a settled contract can be read again.
    const action = split.state !== "unlocked" ? "" : group.some(row => row.outcome === "pending") ? "Check"
      : group.some(row => row.outcome === "settled") ? "Recheck" : "";
    return <li className="market-watch-row" key={identity({ provider: first.provider, market_id: first.market_id })}>
      <div>
        <div>{PROVIDERS[first.provider]} · {first.market_id}</div>
        {/* Each horizon keeps its status beside the evidence it was declared with, at any width. */}
        {group.map(row => <div className="forecast-declared" key={row.horizon}>
          <div className="market-note">
            {HORIZONS[row.horizon]} · {probability(row)} · declared <time dateTime={new Date(row.declared_ms).toISOString()}>
              {utc(row.declared_ms)}</time> · {status(row, split.state === "locked")}
          </div>
          <DeclaredWith row={row} />
        </div>)}
      </div>
      {action && <button type="button" disabled={busy} onClick={() => check(first)}>{action} outcome for {first.market_id}</button>}
    </li>;
  })}</ul>;
}

/** The source, input version and times a declaration carries, or why they cannot be shown. */
function DeclaredWith({ row }: { row: Row }) {
  const { source, input_version, as_of_ms, expires_at_ms } = row;
  // Stored values the browser cannot show, such as a time past its last date, hide this line only.
  if (typeof source !== "string" || typeof input_version !== "string" || !moment(as_of_ms) || !time(expires_at_ms))
    return <div className="market-note">Its source, input version or times could not be read.</div>;
  return <div className="market-note">
    Source: <bdi>{source}</bdi> · <bdi>{input_version}</bdi> · as of <time dateTime={new Date(as_of_ms).toISOString()}>
      {utc(as_of_ms)}</time> · expires <time dateTime={new Date(expires_at_ms).toISOString()}>{utc(expires_at_ms)}</time>
  </div>;
}

/** Every value the registry will hold, shown before anything is registered. */
function EstimateReview({ estimate: { forecast: f }, busy, labelId, prompt, cancel, register }: {
  estimate: Estimate; busy: boolean; labelId: string; prompt: RefObject<HTMLParagraphElement | null>;
  cancel: () => void; register: () => void;
}) {
  const local = { as_of: plainTime(f.as_of_ms), expires: plainTime(f.expires_at_ms) };
  return <div className="forecast-confirm" role="group" aria-labelledby={labelId}>
    <p className="market-caution" id={labelId} tabIndex={-1} ref={prompt}>Register this forecast for
      {" "}{PROVIDERS[f.provider]} · {f.market_id} at resolution? The first forecast for a contract and horizon is kept and
      cannot be revised.</p>
    <dl className="market-facts">
      <div><dt>Contract</dt><dd>{PROVIDERS[f.provider]} · {f.market_id}</dd></div>
      <div><dt>Horizon</dt><dd>{HORIZONS[f.horizon]}</dd></div>
      <div><dt>YES probability</dt><dd>{percent(f.probability_yes)}, registered as <code>{f.probability_yes}</code></dd></div>
      <div><dt>Method</dt><dd>(YES cases + 1) ÷ (all cases + 2), rounded half to even at 12 decimal places</dd></div>
      <div><dt>Input version</dt><dd><code>{f.input_version}</code></dd></div>
      <div><dt>Source, in your words</dt><dd><bdi>{f.source}</bdi></dd></div>
      <div><dt>Counts as of</dt><dd>{utc(f.as_of_ms)}</dd></div>
      <div><dt>Expires</dt><dd>{utc(f.expires_at_ms)}</dd></div>
    </dl>
    {/* In the browser's own zone too, as the lock review shows its cutoff, so a local time typed as UTC shows here. */}
    {local.as_of.iso && local.expires.iso && <p className="market-note">In this browser's time zone the counts are as of
      {" "}{local.as_of.text} and the estimate expires {local.expires.text}.</p>}
    <p className="market-note">Registering saves this forecast and nothing else. The same rules as for any other forecast
      decide whether it is ever scored.</p>
    <div className="market-controls">
      <button type="button" disabled={busy} onClick={cancel}>Cancel</button>
      <button type="button" disabled={busy} onClick={register}>Register forecast</button>
    </div>
  </div>;
}

function Evaluation() {
  const [evidence, setEvidence] = useState<Evidence>();
  const [running, setRunning] = useState<Step | null>("read");
  const [notice, setNotice] = useState("");
  const [problem, setProblem] = useState("");
  const [review, setReview] = useState<Review | null>(null);
  const body = useRef<HTMLDivElement>(null);
  const noticeRef = useRef<HTMLParagraphElement>(null);
  const problemRef = useRef<HTMLParagraphElement>(null);
  const confirmRef = useRef<HTMLParagraphElement>(null);
  const lockButton = useRef<HTMLButtonElement>(null);
  const revealButton = useRef<HTMLButtonElement>(null);
  const estimateButton = useRef<HTMLButtonElement>(null);
  // Counts every edit of the estimate form, so an answer for values that changed while it was read is never shown.
  const edits = useRef(0);
  const focusNext = useRef<RefObject<HTMLElement | null> | null>(null);
  const controller = useRef<AbortController | null>(null);
  // Each read or change starts a new generation. An answer from an earlier one is dropped.
  const generation = useRef(0);
  const id = useId();

  // Focus moves in the commit that shows its target, so no one sees the result while focus is still elsewhere.
  useLayoutEffect(() => {
    const target = focusNext.current?.current;
    focusNext.current = null;
    const active = document.activeElement;
    if (target && (!active || active === document.body || body.current?.contains(active))) target.focus();
  });

  /**
   * Runs one read or change at a time. A change calls `accepted` once its own answer shows it happened. Any failure
   * after that is a failure to read the forecasts again, never a refusal of the change.
   */
  async function act(step: Step, work: (signal: AbortSignal, accepted: (done: string) => void) => Promise<string>) {
    if (controller.current) return;
    const ctl = new AbortController();
    controller.current = ctl;
    const current = ++generation.current;
    const live = () => !ctl.signal.aborted && current === generation.current;
    let changed = "";
    setRunning(step);
    setNotice("");
    setProblem("");
    setReview(null);
    try {
      const done = await work(ctl.signal, text => { changed = text; });
      // A step that shows something else, such as an estimate to review, chose its own focus and has no notice.
      if (live()) { setNotice(done); if (done && step !== "read") focusNext.current = noticeRef; }
    } catch (error) {
      if (!live()) return;
      if (changed) {
        // The change happened. What was shown before it is stale, so show none of it and offer no step from it.
        setEvidence(undefined);
        setNotice(changed);
        setProblem(afterwards(error));
        focusNext.current = noticeRef;
      } else {
        // Only a refusal sent before any change keeps what was shown. Otherwise the outcome is unknown, so show none.
        if (!unchanged(error, step)) setEvidence(undefined);
        setProblem(failure(error, step));
        focusNext.current = problemRef;
      }
    } finally {
      if (controller.current === ctl) controller.current = null;
      if (live()) setRunning(null);
    }
  }

  /** Reads the forecasts again. Nothing is shown until `agrees` accepts them, so a disagreeing read never appears. */
  async function reload(signal: AbortSignal, agrees: (next: Evidence) => boolean = () => true) {
    const next = await readEvidence(signal);
    if (!agrees(next)) throw new Disagrees();
    if (!signal.aborted) setEvidence(next);
  }

  useEffect(() => {
    void act("read", async signal => { await reload(signal); return ""; });
    // Leaving drops the answer in flight. A remount, as in development, starts its own read.
    return () => { controller.current?.abort(); controller.current = null; generation.current++; };
  }, []);

  function check(row: Row) {
    const target = { provider: row.provider, market_id: row.market_id };
    void act("check", async (signal, accepted) => {
      const answer = await request("/observe", signal, target);
      if (!isObject(answer) || !exactly(answer, ["checked"]) || answer.checked !== true) throw new Mismatch();
      accepted(`Checked ${row.market_id}. The workstation recorded what the provider reports now.`);
      await reload(signal, next => next.rows.some(r => r.provider === target.provider && r.market_id === target.market_id));
      return `Checked ${row.market_id}. The list shows what the provider reports now.`;
    });
  }

  function reviewLock(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    // The field has no zone, so its time is read as UTC, as its label says.
    const cutoff_ms = Date.parse(String(fields.get("cutoff")) + "Z");
    const embargo = Number(fields.get("embargo"));
    const embargo_ms = embargo * 60_000;
    setNotice("");
    if (!time(cutoff_ms) || !Number.isSafeInteger(embargo) || embargo < 0 || embargo_ms >= cutoff_ms) {
      setReview(null);
      setProblem("Enter a UTC cutoff after 1970 and an embargo in whole minutes.");
      focusNext.current = problemRef;
      return;
    }
    setProblem("");
    setReview({ kind: "lock", plan: { cutoff_ms, embargo_ms } });
    focusNext.current = confirmRef;
  }

  function lock(plan: Plan) {
    void act("lock", async (signal, accepted) => {
      const answer = await request("/split", signal, plan);
      if (!validLock(answer)) throw new Mismatch();
      accepted("Split locked. The test set stays hidden until you reveal it.");
      await reload(signal, ({ split }) => split.state === "locked" && split.sha256 === answer.sha256
        && split.cutoff_ms === plan.cutoff_ms && split.embargo_ms === plan.embargo_ms
        && split.counts.train === answer.counts.train && split.counts.held === answer.counts.held);
      return "Split locked. Training scores are below. The test set stays hidden until you reveal it.";
    });
  }

  function reveal(sha256: string, before: Locked) {
    void act("reveal", async (signal, accepted) => {
      const answer = await request("/split", signal, { reveal: sha256 });
      if (!validReveal(answer, sha256, before)) throw new Mismatch();
      accepted("Test set revealed. It is final for this home.");
      await reload(signal, ({ split }) => split.state === "revealed" && split.sha256 === sha256
        && split.cutoff_ms === before.cutoff_ms && split.embargo_ms === before.embargo_ms
        && split.counts.train === before.counts.train && split.counts.held === before.counts.held
        && JSON.stringify(split.train) === JSON.stringify(before.train));
      return "Test set revealed. Test scores are below.";
    });
  }

  function cancel(trigger: RefObject<HTMLButtonElement | null>) {
    setReview(null);
    focusNext.current = trigger;
  }

  function editEstimate() {
    edits.current++;
    setReview(null);
  }

  function reviewEstimate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    const text = (name: string) => String(fields.get(name) ?? "");
    const provider = text("provider");
    const whole = (name: string) => /^\d+$/.test(text(name)) ? Number(text(name)) : NaN;
    // The time fields have no zone, so each is read as UTC, as its label says.
    const inputs = known(PROVIDERS, provider) && {
      provider, market_id: text("contract").trim(), cases: whole("cases"), yes: whole("yes"),
      source: plainSource(text("source")), as_of_ms: Date.parse(text("asOf") + "Z"), expires_at_ms: Date.parse(text("expires") + "Z"),
    };
    setNotice("");
    const problem = inputs ? countsProblem(inputs) : "Choose Kalshi or Polymarket.";
    if (!inputs || problem) {
      setReview(null);
      setProblem(problem);
      focusNext.current = problemRef;
      return;
    }
    const seen = edits.current;
    void act("estimate", async signal => {
      const answer = await request("/estimate", signal, { inputs });
      if (!validEstimate(answer, inputs)) throw new Mismatch();
      // These are no longer the values on the form, so they are not offered for review.
      if (edits.current !== seen) return "The values changed while the estimate was worked out. Review the estimate again.";
      setReview({ kind: "estimate", estimate: { inputs, forecast: answer.forecast, sha256: answer.sha256 } });
      focusNext.current = confirmRef;
      return "";
    });
  }

  /** Sends only what was reviewed. The workstation works the forecast out again and declares it only if it is the same. */
  function register({ inputs, forecast, sha256 }: Estimate) {
    const name = `${PROVIDERS[forecast.provider]} ${forecast.market_id}`;
    const mine = (row: Row) => row.provider === forecast.provider && row.market_id === forecast.market_id;
    void act("register", async (signal, accepted) => {
      const answer = await request("/estimate", signal, { inputs, confirm: sha256 });
      if (!isObject(answer) || !exactly(answer, ["registered"]) || typeof answer.registered !== "boolean") throw new Mismatch();
      if (answer.registered) {
        accepted(`Registered the estimate for ${name} at resolution.`);
        await reload(signal, next => next.rows.some(row => mine(row) && DECLARED.every(key => row[key] === forecast[key])));
        return `Registered the estimate for ${name} at resolution. It is listed under Declared forecasts.`;
      }
      const kept = `Nothing new was registered for ${name}. It already has a forecast at resolution, or an outcome is`
        + " already recorded for it, so the earlier record stays.";
      accepted(kept);
      await reload(signal, next => next.rows.some(mine));
      return kept + " It is listed under Declared forecasts.";
    });
  }

  const busy = running !== null;
  const split = evidence?.split;
  const rows = evidence?.rows ?? [];
  const pending = rows.filter(row => row.outcome === "pending").length;
  return <div className="market-forecast-content" ref={body}>
    <div className="market-controls">
      <button type="button" disabled={busy} onClick={() => void act("read", async signal => {
        await reload(signal);
        return "Forecast evaluation refreshed.";
      })}>Refresh forecasts</button>
    </div>
    {busy && <p role="status">{{ read: "Reading local forecasts…", check: "Checking the public outcome…",
      lock: "Locking the split…", reveal: "Revealing the test set…", estimate: "Working out the estimate…",
      register: "Registering the forecast…" }[running]}</p>}
    {!busy && notice && <p role="status" tabIndex={-1} ref={noticeRef}>{notice}</p>}
    {problem && <p role="alert" tabIndex={-1} ref={problemRef}>{problem}</p>}
    {split && <>
      <p className="market-note">These figures score each forecast's YES probability against what happened, beside the
        market's own midpoint. They measure probability error only. They are not a profit, a return or market performance.</p>

      <section className="forecast-step" aria-labelledby={id + "-declare"}>
        <h3 id={id + "-declare"}>1 · Declare forecasts</h3>
        <p>{plural(rows.length, "forecast")} declared{split.state === "unlocked" && pending ? `, ${pending} with an outcome pending` : ""}.
          Arming a paper run declares its forecast. The first forecast for each contract and horizon is kept and cannot
          be revised.</p>
        {split.state === "unlocked" && <details>
          <summary>Estimate a forecast from past outcomes</summary>
          <div className="forecast-estimate">
            <p>For one contract, type how many comparable cases have resolved and how many of them resolved YES.
              Krellbot works out (YES cases + 1) ÷ (all cases + 2) on this computer. That starts from even odds, as if one
              YES and one NO had already been seen, so the estimate is never 0% or 100%. Nothing is sent to another
              service, and no order or paper run is prepared.</p>
            <p className="market-caution">The counts and their source are your own claim. Krellbot does not check them.</p>
            {/* The page checks every value itself and says what to fix in its own words. */}
            <form className="forecast-estimate-form" noValidate onSubmit={reviewEstimate} onChange={editEstimate}>
              <label className="market-field">Contract provider
                <select name="provider" defaultValue="kalshi" disabled={busy}>
                  {Object.entries(PROVIDERS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
                </select></label>
              <label className="market-field">Contract ID
                <input name="contract" required maxLength={128} autoComplete="off" spellCheck={false} disabled={busy} /></label>
              <label className="market-field">Comparable resolved cases
                <input name="cases" type="number" inputMode="numeric" min="1" max={MAX_CASES} step="1" required disabled={busy} /></label>
              <label className="market-field">Of those, resolved YES
                <input name="yes" type="number" inputMode="numeric" min="0" max={MAX_CASES} step="1" required disabled={busy} /></label>
              <label className="market-field">Source of these counts
                <input name="source" required maxLength={MAX_SOURCE} autoComplete="off" disabled={busy}
                  placeholder="e.g. My list of past rulings" /></label>
              <label className="market-field">Counts as of (UTC)
                <input name="asOf" type="datetime-local" required disabled={busy} aria-describedby={id + "-times"} /></label>
              <label className="market-field">Estimate expires (UTC)
                <input name="expires" type="datetime-local" required disabled={busy} aria-describedby={id + "-times"} /></label>
              <p className="market-note" id={id + "-times"}>Count only cases resolved by the counts' time, and leave out
                this contract. That time must not be in the future. The estimate is kept at resolution only and must expire
                later than now and within 30 days of the counts' time.</p>
              <button type="submit" ref={estimateButton} disabled={busy} aria-expanded={review?.kind === "estimate"}>
                Review estimate</button>
            </form>
            {review?.kind === "estimate" && <EstimateReview estimate={review.estimate} busy={busy} labelId={id + "-confirm"}
              prompt={confirmRef} cancel={() => cancel(estimateButton)} register={() => register(review.estimate)} />}
          </div>
        </details>}
        <details open={split.state === "unlocked" || undefined}>
          {/* In UTC, like the cutoff, so a declaration can be compared with the boundary as it is sent. */}
          <summary>Declared forecasts ({rows.length}) · times in UTC</summary>
          <Declarations rows={rows} split={split} busy={busy} check={check} />
        </details>
      </section>

      <section className="forecast-step" aria-labelledby={id + "-check"}>
        <h3 id={id + "-check"}>2 · Check outcomes</h3>
        {split.state === "unlocked"
          ? <p>Check outcome reads the named contract from its provider. It never takes a typed result. A forecast scores
            only if a reading showed its market still open after you declared it. Check pending outcomes before you lock.</p>
          : <p>The split is frozen. Later outcome checks do not change it.</p>}
      </section>

      <section className="forecast-step" aria-labelledby={id + "-lock"}>
        <h3 id={id + "-lock"}>3 · Lock the split</h3>
        {split.state === "unlocked" ? <>
          <form className="forecast-lock" onSubmit={reviewLock} onChange={() => setReview(null)}>
            <label className="market-field">Cutoff (UTC)
              <input name="cutoff" type="datetime-local" required disabled={busy} aria-describedby={id + "-hint"} /></label>
            <label className="market-field">Embargo before the cutoff, in minutes
              <input name="embargo" type="number" inputMode="numeric" min="0" step="1" defaultValue="0" required disabled={busy} /></label>
            <p className="market-note" id={id + "-hint"}>Choose the boundary before you look at results. Training takes whole
              event groups that registered before the cutoff and ended before the embargo began. Test takes forecasts
              whose source time and declaration are both at or after the cutoff. Pending, skipped, late, void, unresolved and disputed forecasts are excluded.
              The lock saves each forecast's latest market midpoint from before its declaration.</p>
            <button type="submit" ref={lockButton} disabled={busy} aria-expanded={review?.kind === "lock"}>Review lock</button>
          </form>
          {review?.kind === "lock" && <div className="forecast-confirm" role="group" aria-labelledby={id + "-confirm"}>
            <p className="market-caution" id={id + "-confirm"} tabIndex={-1} ref={confirmRef}>Lock the split at
              {" "}{utc(review.plan.cutoff_ms)} with an embargo of {duration(review.plan.embargo_ms)}? {zoneCheck(review.plan.cutoff_ms, rows)}
              {" "}This is permanent for this home. Outcomes checked later cannot join it.</p>
            <div className="market-controls">
              <button type="button" disabled={busy} onClick={() => cancel(lockButton)}>Cancel</button>
              <button type="button" disabled={busy} onClick={() => lock(review.plan)}>Lock split permanently</button>
            </div>
          </div>}
        </> : <dl className="market-facts">
          <div><dt>Cutoff (UTC)</dt><dd>{utc(split.cutoff_ms)}</dd></div>
          <div><dt>Embargo</dt><dd>{duration(split.embargo_ms)}</dd></div>
          <div><dt>Training forecasts</dt><dd>{split.counts.train}</dd></div>
          {split.state === "locked"
            ? <div><dt>Held back · test and excluded together</dt><dd>{split.counts.held}</dd></div>
            : <>
              <div><dt>Test forecasts</dt><dd>{split.counts.test}</dd></div>
              <div><dt>Excluded from scoring</dt><dd>{split.counts.purged}</dd></div>
            </>}
          <div><dt>Frozen sample SHA-256</dt><dd><code>{split.sha256}</code></dd></div>
        </dl>}
      </section>

      {split.state !== "unlocked" && <Report title="Training scores" scores={split.train} sample="training" />}

      <section className="forecast-step" aria-labelledby={id + "-reveal"}>
        <h3 id={id + "-reveal"}>4 · Reveal the test set</h3>
        {split.state === "unlocked" && <p>Available after the lock.</p>}
        {split.state === "locked" && <>
          <p>Reveal only when you have finished fitting. It shows test scores for this frozen sample, and how the
            held-back forecasts divide between test and excluded. It cannot be undone.</p>
          <button type="button" ref={revealButton} disabled={busy} aria-expanded={review?.kind === "reveal"}
            onClick={() => { setNotice(""); setProblem(""); setReview({ kind: "reveal", sha256: split.sha256 }); focusNext.current = confirmRef; }}>
            Review reveal</button>
          {review?.kind === "reveal" && review.sha256 === split.sha256 &&
            <div className="forecast-confirm" role="group" aria-labelledby={id + "-confirm"}>
              <p className="market-caution" id={id + "-confirm"} tabIndex={-1} ref={confirmRef}>Reveal the test set of frozen
                sample <code>{review.sha256}</code>? This is permanent. Anything you fit after it can no longer be
                tested on this set.</p>
              <div className="market-controls">
                <button type="button" disabled={busy} onClick={() => cancel(revealButton)}>Cancel</button>
                <button type="button" disabled={busy} onClick={() => reveal(review.sha256, split)}>Reveal test scores permanently</button>
              </div>
            </div>}
        </>}
        {split.state === "revealed" && <p>Revealed. The test set is final for this home.</p>}
      </section>

      {split.state === "revealed" && <Report title="Test scores" scores={split.test} sample="test" />}
    </>}
  </div>;
}

/** Opens on demand, as Prediction paper runs does. Nothing is read until it opens, and closing drops every answer. */
export function ForecastPanel() {
  const [open, setOpen] = useState(false);
  const bodyId = useId();
  return <section className="market-panel market-forecast" aria-label="Forecast evaluation">
    <div className="market-heading">
      <h2><button type="button" aria-controls={bodyId} aria-expanded={open} onClick={() => setOpen(!open)}>Forecast evaluation</button></h2>
    </div>
    <div id={bodyId} className="market-forecast-body" hidden={!open}>{open && <Evaluation />}</div>
  </section>;
}
