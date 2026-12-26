/**
 * The last capture pass on Operations (O-02, ADR 0627): who ran it, when, the
 * limits it ran with and what it found, from the record a pass of the
 * terminal worker or of the Markets page leaves. It rides on the paper run
 * health push and is shown apart from it: a capture record says nothing of
 * the automatic paper checks, and they say nothing of capture.
 *
 * A record proves only that a pass ended. The panel says "last seen", never
 * that capture goes on. One that does not hold together reads as unknown,
 * and a 95% observation age is shown only from complete coverage.
 */
import type { JSX } from "react";
import { plainTime } from "../../components/format/timeFormat";
import { PROVIDERS, type Provider } from "../markets/client";

type Venues = Record<Provider, number>;
type Age = { watched: number; closed: number; unknown: number; shortfall: number; p95_ms: number | null };
type Pass = {
  state: "recent";
  source: "terminal" | "page";
  once: boolean;
  at_ms: number;
  result: "captured" | "busy" | "failed" | "offline";
  limits: Venues;
  budget: Venues;
  spot_budget: number;
  checked?: number;
  captured?: number;
  gaps?: number;
  due?: number;
  paused?: Provider[];
  age?: Age;
};
type Quiet = { state: "quiet"; source: "terminal" | "page"; once: boolean; at_ms: number };
type Capture = Pass | Quiet | { state: "clock_error" };

const VENUES = Object.keys(PROVIDERS) as Provider[];
const BASE = ["state", "at_ms", "source", "once", "result", "limits", "budget", "spot_budget"];
const COUNTS = ["checked", "captured", "gaps", "due", "paused"];
const AGE = ["watched", "closed", "unknown", "shortfall", "p95_ms"];
// The server's sanity bounds for a damaged record.
const MAX_COUNT = 1_000_000;
const MAX_SETTING = 1_000;

const isObject = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);
const hasKeys = (value: Record<string, unknown>, keys: string[]): boolean => {
  const own = Object.keys(value);
  return own.length === keys.length && keys.every((key) => Object.hasOwn(value, key));
};
const whole = (value: unknown, high: number, low = 0): value is number =>
  Number.isSafeInteger(value) && (value as number) >= low && (value as number) <= high;
const perVenue = (value: unknown, low: number): value is Venues =>
  isObject(value) && hasKeys(value, VENUES) && VENUES.every((venue) => whole(value[venue], MAX_SETTING, low));

/** The worker's observation age: a 95th percentile only over complete coverage, by the nearest rank. */
function ageHolds(age: unknown, atMs: number): age is Age {
  if (!isObject(age) || !hasKeys(age, AGE) || !AGE.slice(0, 4).every((key) => whole(age[key], MAX_COUNT))) return false;
  const { watched, closed, unknown, shortfall, p95_ms: p95 } = age as Age;
  const known = watched - closed - unknown;
  if (known < 0 || shortfall < unknown || shortfall > unknown + known) return false;
  if (unknown > 0 || known === 0) return p95 === null;
  return whole(p95, atMs) && (p95 >= 30_000) === (shortfall > known - Math.ceil(0.95 * known));
}

/** A record whose every field can be shown as it is, or null. */
function holds(value: unknown): Capture | null {
  if (!isObject(value)) return null;
  if (value.state === "clock_error") return hasKeys(value, ["state"]) ? { state: "clock_error" } : null;
  const source = value.source;
  if ((source !== "terminal" && source !== "page") || typeof value.once !== "boolean" || !whole(value.at_ms, Number.MAX_SAFE_INTEGER, 1)) {
    return null;
  }
  // A page pass is never a single terminal pass.
  if (source === "page" && value.once) return null;
  if (value.state === "quiet") return hasKeys(value, ["state", "source", "once", "at_ms"]) ? (value as Quiet) : null;
  if (value.state !== "recent") return null;
  if (!perVenue(value.limits, 1) || !perVenue(value.budget, 0) || !whole(value.spot_budget, MAX_SETTING)) return null;
  if (source === "page" && value.spot_budget !== 0) return null;
  if (value.result === "busy" || value.result === "failed" || value.result === "offline") {
    return hasKeys(value, BASE) ? (value as Pass) : null;
  }
  if (value.result !== "captured") return null;
  const aged = Object.hasOwn(value, "age");
  if (!hasKeys(value, [...BASE, ...COUNTS, ...(aged ? ["age"] : [])]) || (aged && source === "page")) return null;
  const { checked, captured, gaps, due, paused } = value;
  if (![checked, captured, gaps, due].every((n) => whole(n, MAX_COUNT))) return null;
  if (!Array.isArray(paused) || new Set(paused).size !== paused.length
    || !paused.every((venue) => VENUES.includes(venue as Provider))) return null;
  const budget = value.budget as Venues;
  const allowed = VENUES.filter((venue) => !paused.includes(venue)).reduce((sum, venue) => sum + budget[venue], 0);
  if ((captured as number) > (checked as number) || (checked as number) > allowed || (gaps as number) > (checked as number)) {
    return null;
  }
  return !aged || ageHolds(value.age, value.at_ms as number) ? (value as Pass) : null;
}

function Time({ ms }: { ms: number }): JSX.Element {
  const shown = plainTime(ms);
  return shown.iso === null ? <>{shown.text}</> : <time dateTime={shown.iso} title={shown.iso}>{shown.text}</time>;
}

const count = (n: number, one: string, many: string): string => `${n} ${n === 1 ? one : many}`;

function who({ source, once }: Pass | Quiet): string {
  if (source === "page") return "the Markets page";
  return once ? "a single pass of the terminal worker" : "the terminal worker";
}

function limits(pass: Pass): string {
  const { kalshi, polymarket } = pass.budget;
  const watches = kalshi === polymarket
    ? `at most ${count(kalshi, "due watch", "due watches")} on each venue per pass`
    : `at most ${count(kalshi, "due watch", "due watches")} on Kalshi and ${polymarket} on Polymarket per pass`;
  const spot = pass.spot_budget === 0 ? "no spot books"
    : `up to ${count(pass.spot_budget, "spot book", "spot books")} on each exchange`;
  return `It ran with ${watches}, ${count(pass.limits.kalshi, "request", "requests")} a second to Kalshi and `
    + `${pass.limits.polymarket} to Polymarket, and ${spot}.`;
}

function result(pass: Pass): string {
  if (pass.result === "busy") return "That pass captured nothing: another capture was under way in this home.";
  if (pass.result === "failed") {
    // A store failure can end a pass after it saved some captures.
    return "That pass hit an error while capturing, so how much it captured and which watches are due are unknown.";
  }
  if (pass.result === "offline") return "Offline sample mode was on, so that pass captured nothing.";
  return `That pass: ${pass.checked} checked · ${pass.captured} captured · `
    + `${count(pass.gaps!, "gap", "gaps")} recorded · ${pass.due} still due.`;
}

function paused(pass: Pass): string | null {
  const names = (pass.paused ?? []).map((venue) => PROVIDERS[venue]);
  if (names.length === 0) return null;
  // A terminal pass checks paper runs before it captures, and their failures can pause a venue, so a paused venue
  // may have been asked something. It was given nothing to capture.
  return `${names.join(" and ")} ${names.length === 1 ? "was" : "were"} paused after provider failures, `
    + "so that pass captured nothing there.";
}

function age(pass: Pass): string {
  if (pass.source === "page") return "Only the terminal worker works out observation age.";
  if (pass.age === undefined) return "Observation age at that pass is unknown.";
  const { watched, closed, unknown, shortfall, p95_ms: p95 } = pass.age;
  if (watched === 0) return "The watchlist was empty at that pass, so there is no observation age.";
  const open = watched - closed;
  if (open === 0) return "No watched market was still trading at that pass, so there is no observation age.";
  const under = `Observation age at that pass: ${open - shortfall} of ${open} open watched markets under 30 seconds old`;
  if (p95 === null) {
    return `${under}. ${unknown} had no usable observation, so the age 95% stay under is unknown.`;
  }
  return `${under}, and 95% at most ${count(Math.max(1, Math.ceil(p95 / 1000)), "second", "seconds")} old.`;
}

function lines(capture: Capture | null): (string | JSX.Element)[] {
  if (capture === null) return [];
  if (capture.state === "clock_error") return [];
  const seen = <>Last seen: {who(capture)} at <Time ms={capture.at_ms} />.</>;
  if (capture.state === "quiet") {
    return [
      seen,
      // Counted from that pass, so the reading time beside it, which can be older, never contradicts it.
      "No later pass was seen in the 30 seconds after it, so whether capture keeps up is unknown.",
    ];
  }
  const shown = [seen, "This shows its last pass only, not whether capture goes on.", result(capture)];
  const stopped = paused(capture);
  if (capture.result === "captured" && stopped !== null) shown.push(stopped);
  shown.push(limits(capture));
  if (capture.result === "captured") shown.push(age(capture));
  return shown;
}

// The page has nothing current to show: it says nothing of any record.
const NONE = "There is no current reading, so whether capture goes on is unknown.";
// A reading arrived, and its record is missing or cannot be shown.
const UNKNOWN = "No readable record of a capture pass, so whether capture goes on is unknown.";
const CLOCK = "The last capture pass is dated after this computer's clock, so it is not shown and whether capture "
  + "goes on is unknown.";

/** The latest reading's `capture` field, of any shape, whether or not the rest of that reading could be read. */
export type CaptureReading = { capture: unknown };

/** The capture part of a reading, or null when nothing in it could be read. */
export function captureOf(data: unknown): CaptureReading | null {
  return isObject(data) ? { capture: data.capture } : null;
}

/**
 * `pending` before the first reading, and during a single read with no
 * reading to show: only the panel's own words, so nothing is said of capture
 * before anything is known. `reading` is null when there is no current
 * reading.
 */
export function CaptureStatus({ pending, reading }: { pending: boolean; reading: CaptureReading | null }): JSX.Element {
  const capture = pending || reading === null ? null : holds(reading.capture);
  return (
    <section className="kbot-ops__panel kbot-ops__capture" aria-labelledby="ops-capture-title" data-testid="ops-capture">
      <div className="kbot-ops__panel-head">
        <h2 className="kbot-ops__panel-title" id="ops-capture-title">Continuous capture</h2>
      </div>
      <p className="kbot-ops__health-summary">
        Capture records public prices for the markets you watch, in passes from the Markets page or the terminal
        worker. It is separate from the paper runs above: neither one shows whether the other is on.
      </p>
      {pending ? null
        : reading === null ? <p className="kbot-ops__empty">{NONE}</p>
        : capture === null ? <p className="kbot-ops__empty">{UNKNOWN}</p>
        : capture.state === "clock_error" ? <p className="kbot-ops__empty">{CLOCK}</p>
        : lines(capture).map((line, index) => <p className="kbot-ops__health-summary" key={index}>{line}</p>)}
    </section>
  );
}
