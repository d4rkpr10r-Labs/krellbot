import { useEffect, useId, useLayoutEffect, useReducer, useRef, useState, type Ref } from "react";
import { plainTime } from "../../components/format/timeFormat";
import { getCsrf } from "../../session";
import { PROVIDERS, type Provider } from "./client";
import "./Discovery.css";

const BASE = "/api/v1/prediction-discovery";
/** The engine's age limit, for an answer from before the feed stated its own `max_age_ms`. */
const MAX_AGE_MS = 60_000;
type Group = { provider: Provider; market_ids: string[] };
/** The exact object the feed names and the trial route takes back. */
type Pin = { provider: Provider; market_id: string; sequence: number; evidence_sha256: string };
const filters = { all: "All", mover: "Movers", new: "New", closing_soon: "Closing soon" };
type Filter = keyof typeof filters;
type Match = Exclude<Filter, "all">;
const reasons = {
  no_observations: "No recorded checks yet. Capture a book from the watchlist or scan the browser results.",
  capture_gap: "Capture gap. Check the public feed and record two fresh books.",
  invalid_observation: "The recorded evidence could not be verified.",
  stale: "The latest evidence is too old or has a clock error. Read again after capture.",
  not_open: "This contract is unavailable for new exposure.",
  depth_unknown: "A valid two-sided YES book is unavailable.",
  need_comparable_book: "Need another comparable book. Scan the same group again after 15 seconds.",
  forecast_withheld: "The frozen forecast evaluation withholds this market until its test set is revealed, so it offers no trial.",
  forecasts_unavailable: "The local forecast records could not be read, so no trial is offered. Open Forecast evaluation to check them.",
};
/** A watchlist read cannot be scanned again, so its rows wait for a capture or a scan from Browse contracts. */
const WATCHED_NEED_BOOK = "Need another comparable book. Read the feed again after its next capture, or scan it in Browse contracts.";
/** The trial's probability is the stated 50% assumption. Engine reasons that call it a forecast are named for it. */
const assumptions = {
  forecast_exceeds_estimated_cost: "50% assumption exceeds estimated cost",
  forecast_expired: "50% assumption expired",
};
/** What the workstation says when a read-only Tailscale session sends any POST. */
const READ_ONLY = "Tailscale sessions are read-only. Change this in Settings from a local session on this computer.";
type Item = {
  provider: Provider; market_id: string; title: string; source: string | null;
  matches: Match[]; reason: keyof typeof reasons | null; trial: Pin | null;
  midpoint: string | null; bid: string | null; ask: string | null;
  change_points: string | null; from_bid: string | null; from_ask: string | null;
  at_ms: number | null; book_ms: number | null; from_ms: number | null; open_ms: number | null; close_ms: number | null;
  /** When the market record in the latest capture was read. Absent from answers that predate it. */
  market_observed_ms?: number | null;
};
/** A row with a comparable window. Only these carry a trial. */
type Windowed = Item & { trial: Pin; from_ms: number; at_ms: number; book_ms: number;
  change_points: string; from_bid: string; from_ask: string; bid: string; ask: string; midpoint: string };
type Feed = { version: 1; now_ms: number; max_age_ms?: number; items: Item[] };
type Coverage = { attempts: Record<Provider, number>; backlog: Record<Provider, number>; captured: number; gaps: number };
type Order = { intent: keyof typeof intents; requested: string; filled: string };
type Decision = { at_ms: number; status: string; reason: string; order?: Order };
type Replay = {
  observation_count: number; events: Decision[];
  account: { cash: string; fees: string }; evidence: { ordered_decisions_sha256: string };
};
type TrialState = { status: "busy" } | { status: "done"; report: Replay } | { status: "failed"; message: string };
const intents = { buy_yes: "Buy YES", sell_yes: "Sell YES", buy_no: "Buy NO", sell_no: "Sell NO" };
/** The neutral scenario the page states before a trial. A reply under other terms is refused. */
const SCENARIO = { probability_yes: "0.5", capital: "10", quantity: "5", minimum_edge: "0.02" };

const isObject = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v !== null && !Array.isArray(v);
const hash = (v: unknown) => typeof v === "string" && /^[0-9a-f]{64}$/.test(v);
const decimal = (v: unknown): v is string => typeof v === "string" && /^-?\d+(\.\d+)?$/.test(v);
const time = (v: unknown): v is number => Number.isSafeInteger(v) && (v as number) > 0;
const count = (v: unknown): v is number => Number.isSafeInteger(v) && (v as number) >= 0;
const known = (table: object, v: unknown) => typeof v === "string" && Object.hasOwn(table, v);
const keyOf = (row: { provider: string; market_id: string }) => row.provider + ":" + row.market_id;
const pinKey = (pin: Pin) => [pin.provider, pin.market_id, pin.sequence, pin.evidence_sha256].join(":");

function validPin(pin: unknown, row: Record<string, unknown>): boolean {
  return isObject(pin) && Object.keys(pin).length === 4 && pin.provider === row.provider
    && pin.market_id === row.market_id && time(pin.sequence) && hash(pin.evidence_sha256);
}

/** Accept every row the feed writes; refuse a row that cannot explain itself or names another market. */
function validItem(r: unknown): r is Item {
  if (!isObject(r)) return false;
  const times = [r.at_ms, r.book_ms, r.from_ms, r.open_ms, r.close_ms];
  const prices = [r.midpoint, r.bid, r.ask, r.change_points, r.from_bid, r.from_ask];
  const matches = r.matches;
  if (!(known(PROVIDERS, r.provider) && typeof r.market_id === "string" && r.market_id !== ""
    && typeof r.title === "string" && (r.source === null || typeof r.source === "string")
    && Array.isArray(matches) && matches.every(tag => tag !== "all" && known(filters, tag))
    && new Set(matches).size === matches.length
    && times.every(t => t === null || time(t)) && prices.every(p => p === null || decimal(p))
    && (!matches.includes("new") || r.open_ms !== null) && (!matches.includes("closing_soon") || r.close_ms !== null)))
    return false;
  // The market record comes with its capture: known exactly when the capture is, and never read after it.
  const market = r.market_observed_ms;
  if (market !== undefined && (market === null ? r.at_ms !== null
    : !time(market) || r.at_ms === null || market > (r.at_ms as number))) return false;
  if (r.trial === null) return r.reason !== null && known(reasons, r.reason) && !matches.includes("mover");
  return r.reason === null && validPin(r.trial, r) && times.every(time) && prices.every(decimal)
    && (r.from_ms as number) < (r.at_ms as number);
}

function validFeed(f: unknown): f is Feed {
  return isObject(f) && f.version === 1 && time(f.now_ms) && (f.max_age_ms === undefined || time(f.max_age_ms))
    && Array.isArray(f.items) && f.items.every(validItem)
    && new Set(f.items.map(keyOf)).size === f.items.length;
}

/** A scan answers for exactly the contracts it was asked about, and its counts fit them. */
function validScan(f: unknown, group: Group): f is Feed & Coverage {
  if (!validFeed(f)) return false;
  const { attempts, backlog, captured, gaps } = f as Feed & Partial<Record<keyof Coverage, unknown>>;
  if (!isObject(attempts) || !isObject(backlog) || !count(captured) || !count(gaps)) return false;
  const asked = new Set(group.market_ids);
  const read = attempts[group.provider], waiting = backlog[group.provider];
  return f.items.length === asked.size && f.items.every(row => row.provider === group.provider && asked.has(row.market_id))
    && Object.keys(PROVIDERS).every(p => count(attempts[p]) && count(backlog[p])
      && (p === group.provider || (attempts[p] === 0 && backlog[p] === 0)))
    && (read as number) + (waiting as number) <= asked.size && captured <= (read as number) && gaps <= (read as number);
}

function validDecision(e: unknown): e is Decision {
  return isObject(e) && time(e.at_ms) && typeof e.status === "string" && typeof e.reason === "string"
    && (e.order === undefined || (isObject(e.order) && known(intents, e.order.intent)
      && decimal(e.order.requested) && decimal(e.order.filled)));
}

/** The replay must be of the exact window on screen, under the stated scenario. */
function validTrial(reply: unknown, row: Windowed): reply is { report: Replay } {
  if (!isObject(reply) || reply.version !== 1 || !isObject(reply.strategy) || !isObject(reply.report)) return false;
  const strategy = reply.strategy, r = reply.report;
  return Object.entries(SCENARIO).every(([field, value]) => strategy[field] === value)
    && r.sha256 === row.trial.evidence_sha256 && r.provider === row.provider && r.market_id === row.market_id
    && r.first_ms === row.from_ms && r.last_ms === row.at_ms
    && Number.isSafeInteger(r.observation_count) && (r.observation_count as number) >= 2
    && Array.isArray(r.events) && r.events.length === r.observation_count && r.events.every(validDecision)
    && isObject(r.account) && decimal(r.account.cash) && decimal(r.account.fees)
    && isObject(r.evidence) && hash(r.evidence.ordered_decisions_sha256);
}

/** The workstation refused the request. `code` is its own reason; the session checks send none. */
class Refusal extends Error {
  constructor(readonly status: number, readonly code: string) { super(code); }
}
/** The reply does not answer what was asked. */
class Mismatch extends Error {}

async function request(path: string, signal: AbortSignal, body?: Group | Pin): Promise<unknown> {
  const response = await fetch(BASE + path, {
    credentials: "same-origin", redirect: "error", cache: "no-store", signal,
    ...(body && { method: "POST", headers: { "Content-Type": "application/json", "X-Krellbot-CSRF": getCsrf() },
      body: JSON.stringify(body) }),
  });
  if (!response.ok) {
    const data: unknown = await response.json().catch(() => null);
    throw new Refusal(response.status, isObject(data) && typeof data.code === "string" ? data.code : "");
  }
  return response.json();
}

/** `scanned` is true for a scan and for a trial of a scanned row: reading the feed reads the watchlist, not that group. */
function failure(error: unknown, action: "read" | "scan" | "trial", scanned = action === "scan"): string {
  const subject = action === "trial" ? "Trial" : "Discovery";
  const again = scanned ? "Scan the group again" : "Read the feed again";
  if (error instanceof Refusal) {
    // Tailscale refuses every POST from a read-only session before the route runs.
    if (error.status === 403 && error.code === "remote_read_only") return READ_ONLY;
    if (error.status === 401 || (error.status === 403 && !error.code)) return "Reconnect to the workstation and try again.";
    if (error.code === "prediction_offline") return "Scans need public provider data. Offline sample mode is on, so nothing was read.";
    if (error.code === "capture_busy") return "Another capture is running. Scan again in a few seconds.";
    if (error.code === "watchlist_unreadable") return "The watchlist could not be read. Open it to check what was saved.";
    if (error.code === "evidence_changed") return `This evidence expired or changed. ${again} before another trial.`;
    if (error.status === 503) return action === "scan"
      ? "The scan may have recorded evidence, but the archive could not be read. Scan the group again."
      : "The capture archive could not be read. Try again shortly.";
  }
  if (error instanceof Mismatch) return `${subject} unavailable. The reply did not match the request. ${again}.`;
  return `${subject} unavailable. ${again}.`;
}

/**
 * Time since a read was sent, which includes the server's work and a slow answer. Wall time counts a computer's
 * sleep; monotonic time ignores a clock that is set back. The larger is kept, so it never runs backward.
 */
function since(): () => number {
  const wall = Date.now(), steady = performance.now();
  let age = 0;
  return () => (age = Math.max(age, Date.now() - wall, performance.now() - steady));
}

export function useDiscovery() {
  const [feed, setFeed] = useState<Feed & Partial<Coverage>>();
  const [group, setGroup] = useState<Group>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [filter, select] = useState<Filter>("all");
  const [trials, setTrials] = useState<Record<string, TrialState>>({});
  const heading = useRef<HTMLHeadingElement>(null);
  const reading = useRef<AbortController | null>(null);
  const running = useRef(new Map<string, AbortController>());
  const clock = useRef<() => number>(() => 0);
  const legacy = useRef(false);
  // Each read starts a new generation. Answers from an earlier one are dropped.
  const generation = useRef(0);
  useEffect(() => () => {
    reading.current?.abort();
    running.current.forEach(ctl => ctl.abort());
  }, []);

  async function read(contracts?: Group) {
    if (reading.current) return;
    const ctl = new AbortController();
    reading.current = ctl;
    const current = ++generation.current;
    running.current.forEach(trial => trial.abort());
    running.current.clear();
    setTrials({});
    setBusy(true);
    setError("");
    setFeed(undefined);
    setGroup(contracts);
    select("all");
    heading.current?.focus();
    try {
      const age = since();
      const next = await request(contracts ? "/scan" : "", ctl.signal, contracts);
      if (contracts ? !validScan(next, contracts) : !validFeed(next)) throw new Mismatch();
      if (current === generation.current) {
        // An older engine states no limit. Its answer is aged from when it is shown, as it was before.
        legacy.current = (next as Feed).max_age_ms === undefined;
        clock.current = legacy.current ? () => 0 : age;
        setFeed(next as Feed & Partial<Coverage>);
      }
    } catch (e) {
      if (!ctl.signal.aborted && current === generation.current) setError(failure(e, contracts ? "scan" : "read"));
    } finally {
      reading.current = null;
      if (!ctl.signal.aborted) setBusy(false);
    }
  }

  async function trial(row: Windowed) {
    const pin = row.trial;
    const key = pinKey(pin);
    if (running.current.has(key)) return;
    const ctl = new AbortController();
    running.current.set(key, ctl);
    const current = generation.current;
    setTrials(all => ({ ...all, [key]: { status: "busy" } }));
    let state: TrialState;
    try {
      const reply = await request("/trial", ctl.signal, pin);
      if (!validTrial(reply, row)) throw new Mismatch();
      state = { status: "done", report: reply.report };
    } catch (e) {
      state = { status: "failed", message: failure(e, "trial", Boolean(group)) };
    } finally {
      if (running.current.get(key) === ctl) running.current.delete(key);
    }
    // A filter change keeps the answer. A newer read or leaving Markets drops it.
    if (!ctl.signal.aborted && current === generation.current) setTrials(all => ({ ...all, [key]: state }));
  }
  /** Milliseconds since the shown feed was requested, or for an older engine's answer, since it was shown. */
  const elapsed = () => clock.current();
  /** The feed is on screen: start an older engine's clock, once. */
  const shown = () => {
    if (!legacy.current) return;
    legacy.current = false;
    clock.current = since();
  };
  return { feed, group, busy, error, read, filter, select, heading, trials, trial, elapsed, shown };
}

type Discovery = ReturnType<typeof useDiscovery>;

export function ScanGroups({ids, provider, discovery}:{ ids: string[]; provider: Provider; discovery: Discovery }) {
  // Stays mounted while the list reloads, so an open disclosure stays open.
  return <details>
    <summary>Scan browser results for discovery</summary>
    <p className="market-note">A scan reads up to five public contracts from {PROVIDERS[provider]} and saves the books locally.
      Nothing is read until you choose a group. Scan the same group again after 15 seconds to measure movement.</p>
    {ids.length ? <div className="market-controls">
      {Array.from({length: Math.ceil(ids.length / 5)}, (_, i) => (
        <button type="button" key={i} disabled={discovery.busy}
          onClick={() => void discovery.read({provider, market_ids: ids.slice(i * 5, i * 5 + 5)})}>
          Scan contracts {i * 5 + 1}–{Math.min(i * 5 + 5, ids.length)}
        </button>
      ))}
    </div> : <p className="market-note">Groups appear once the list shows contracts.</p>}
  </details>;
}

function Time({ ms }: { ms: number | null }) {
  const value = plainTime(ms);
  return value.iso ? <time dateTime={value.iso} title={value.iso}>{value.text}</time> : <>Unknown</>;
}

const words = (text: string) => text.replaceAll("_", " ");
const sentence = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);
const plural = (n: number, one: string, many = one + "s") => n + " " + (n === 1 ? one : many);

/** The smaller move of the YES bid and ask, which is all the feed claims. */
function movement(row: Windowed) {
  const seconds = Math.round((row.at_ms - row.from_ms) / 1000);
  const size = row.change_points.replace(/^-/, "");
  if (Number(size) === 0) {
    const still = Number(row.from_bid) === Number(row.bid) && Number(row.from_ask) === Number(row.ask);
    return `YES bid and ask did not move${still ? "" : " the same way"} over ${plural(seconds, "second")}.`;
  }
  const way = row.change_points.startsWith("-") ? "fell" : "rose";
  return `YES bid and ask both ${way} by at least ${size} percentage points over ${plural(seconds, "second")}.`;
}

/**
 * Why the workstation would now refuse this row's evidence, as its trial route does: the contract closed, or the
 * market record or book is over the limit. A row with no book and no match shows nothing that ages.
 */
function expiry(row: Item, asOf: number, limit: number): string | null {
  if (row.book_ms === null && row.matches.length === 0) return null;
  if (row.close_ms !== null && asOf >= row.close_ms) return "The contract has closed.";
  // An answer without the market record's own time dates it by its capture.
  const market = row.market_observed_ms ?? row.at_ms, book = row.book_ms;
  const oldest = Math.min(market ?? Infinity, book ?? Infinity);
  if (!(asOf - oldest > limit)) return null;
  return `The ${oldest === book ? "book" : "market record"} is over ${plural(limit / 1000, "second")} old.`;
}

function decision(e: Decision) {
  const head = e.status === "waiting" ? "Waiting for a later book" : sentence(words(e.status));
  const why = e.status === "waiting" && e.reason === "awaiting_post_intent_book" ? ""
    : " · " + (known(assumptions, e.reason) ? assumptions[e.reason as keyof typeof assumptions] : words(e.reason));
  const order = e.order ? ` · ${intents[e.order.intent]} · filled ${e.order.filled} of ${e.order.requested}` : "";
  return head + why + order;
}

function TrialResult({ report, heading }: { report: Replay; heading: Ref<HTMLHeadingElement> }) {
  return <section className="market-result" aria-label="Isolated replay">
    <h3 ref={heading} tabIndex={-1}>Isolated replay · {report.observation_count} observations</h3>
    <p className="market-note">A neutral test of the engine on these recorded books. It is not a forecast or market performance.
      No paper run, order or balance changed.</p>
    <ol>{report.events.map((e, i) => <li key={i}>{decision(e)}</li>)}</ol>
    <p>Simulated cash {report.account.cash} · Fees {report.account.fees}. Cash excludes held contracts.</p>
    <details><summary>Ordered decision digest</summary><code>{report.evidence.ordered_decisions_sha256}</code></details>
  </section>;
}

function Row({ row, asOf, limit, clock, refresh, url, discovery }: {
  row: Item; asOf: number; limit: number; clock: () => number; refresh: () => void;
  url: (item: Item) => string; discovery: Discovery;
}) {
  const id = useId();
  const box = useRef<HTMLLIElement>(null);
  const result = useRef<HTMLHeadingElement>(null);
  const refusal = useRef<HTMLParagraphElement>(null);
  const windowed = row.trial ? row as Windowed : null;
  const state = windowed ? discovery.trials[pinKey(windowed.trial)] : undefined;
  // Move focus to what a trial produced, only when it finished while this row was shown.
  // A layout effect, so focus is in place before the browser can paint the outcome.
  const last = useRef(state?.status);
  useLayoutEffect(() => {
    const was = last.current;
    last.current = state?.status;
    const active = document.activeElement;
    if (was !== "busy" || (active && active !== document.body && !box.current?.contains(active))) return;
    if (state?.status === "done") result.current?.focus();
    if (state?.status === "failed") refusal.current?.focus();
  }, [state?.status]);
  const replaying = state?.status === "busy";
  const why = expiry(row, asOf, limit);
  // A running trial waits for the workstation's answer, which is its one outcome. Expiry shows again once it is in.
  const expired = why !== null && !replaying;
  const scanned = Boolean(discovery.group);
  const reason = row.reason === "need_comparable_book" && !scanned ? WATCHED_NEED_BOOK : row.reason && reasons[row.reason];
  const button = useRef<HTMLButtonElement>(null);
  const note = useRef<HTMLSpanElement>(null);
  const wasExpired = useRef(expired);
  const focusedAtExpiry = useRef(false);
  if (expired && !wasExpired.current) {
    // Read in the render that expires the row, before React commits `disabled`. A browser moves focus off a
    // disabled button by itself, and after that, focus on the page body no longer says where it was.
    focusedAtExpiry.current = button.current !== null && document.activeElement === button.current;
  }
  wasExpired.current = expired;
  useLayoutEffect(() => {
    if (!expired || !focusedAtExpiry.current) return;
    focusedAtExpiry.current = false;
    // Only focus still on the button, or dropped to the body, moves. Focus taken elsewhere stays there.
    const active = document.activeElement;
    if (active === null || active === document.body || active === button.current) note.current?.focus();
  }, [expired]);
  return <li className="discovery-item" ref={box}>
    <span className="market-note">{PROVIDERS[row.provider]} · {row.market_id}{row.source && " · " + row.source}</span>
    <a id={id + "-title"} href={url(row)}>{row.title}</a>
    {row.matches.length > 0 && <strong>Why this matched</strong>}
    {windowed && row.matches.includes("mover") && <span>Mover · {movement(windowed)}</span>}
    {row.matches.includes("new") && <span>New · Opened in the past 24 hours · <Time ms={row.open_ms} /></span>}
    {row.matches.includes("closing_soon") && <span>Closing soon · Closes in the next 24 hours · <Time ms={row.close_ms} /></span>}
    {windowed && !row.matches.includes("mover") && <span>{movement(windowed)} A mover needs five.</span>}
    {windowed ? <span className="market-note">YES bid {windowed.from_bid} to {windowed.bid} · ask {windowed.from_ask} to {windowed.ask}
      {" · "}midpoint now {windowed.midpoint} · from <Time ms={windowed.from_ms} /></span>
      : row.midpoint !== null && <span className="market-note">YES bid {row.bid} · ask {row.ask} · midpoint {row.midpoint}
        {" · "}book at <Time ms={row.book_ms} /></span>}
    {reason && <span className="market-note">{reason}</span>}
    {windowed && (state?.status === "done" ? <TrialResult report={state.report} heading={result} />
      : state?.status === "failed" ? <p role="alert" tabIndex={-1} ref={refusal}>{state.message}</p>
      // A busy trial stays focusable until its result takes focus, so it is aria-disabled and guarded.
      : <button type="button" ref={button} disabled={expired} aria-disabled={replaying || undefined}
        aria-describedby={id + "-title" + (expired ? ` ${id}-why ${id}-expired` : "")}
        onClick={() => {
          if (replaying) return;
          // Timers can run late (a hidden tab, a busy page), so a click reads the clock itself.
          if (expiry(row, clock(), limit) !== null) return refresh();
          void discovery.trial(windowed);
        }}>
        {replaying ? "Replaying…" : "Try on paper"}</button>)}
    {/* Below the button, so turning it off moves nothing above. Not live: a screen reader hears no countdown. */}
    {expired && <span className="market-note" id={id + "-why"}>{why}</span>}
    {expired && <span className="market-caution" id={id + "-expired"} tabIndex={-1} ref={note} aria-describedby={id + "-why"}>
      {`Snapshot expired. ${scanned ? "Scan the group again" : "Read again"} for current matches.`}</span>}
  </li>;
}

function coverage(scan: Coverage, group: Group) {
  const asked = group.market_ids.length;
  const read = scan.attempts[group.provider], waiting = scan.backlog[group.provider];
  if (scan.captured === asked) return `Captured all ${plural(asked, "contract")}.`;
  const recent = asked - read - waiting, failed = read - scan.captured;
  return `Captured ${scan.captured} of ${plural(asked, "contract")}.`
    + (recent ? ` ${recent} ${recent === 1 ? "was" : "were"} read in the last 15 seconds and show${recent === 1 ? "s" : ""} earlier evidence.` : "")
    + (failed ? ` ${failed} could not be read.` : "")
    + (waiting ? ` ${waiting} waited for the next capture.` : "");
}

export function DiscoveryFeed({discovery, url}:{ discovery: Discovery; url: (item: Item) => string }) {
  const {feed, group, busy, error, read, filter, select, heading} = discovery;
  const [, refresh] = useReducer((n: number) => n + 1, 0);
  // Each render reads the clock, so the first one already shows what has expired. A layout effect starts the
  // timer before the browser can paint, and showing a hidden tab, whose timers may have been held back, checks again.
  useLayoutEffect(() => {
    if (!feed) return;
    discovery.shown();
    const interval = window.setInterval(refresh, 1000);
    document.addEventListener("visibilitychange", refresh);
    return () => {
      window.clearInterval(interval);
      document.removeEventListener("visibilitychange", refresh);
    };
  }, [feed]);
  const items = feed?.items.filter(item => filter === "all" || item.matches.includes(filter));
  const scanned = group && feed?.attempts ? feed as Feed & Coverage : undefined;
  const shown = busy || error ? undefined : feed;
  // The server's clock plus time since the read was sent, so a skewed local clock cannot keep a trial open.
  const clock = () => (shown?.now_ms ?? 0) + discovery.elapsed();
  const limit = shown?.max_age_ms ?? MAX_AGE_MS;
  const asOf = clock();
  return <section className="market-panel" aria-label="Discovery feed">
    <div className="market-heading">
      <h2 tabIndex={-1} ref={heading} data-market-tool="feed">Discovery feed</h2>
      <div className="market-controls">
        <button type="button" disabled={busy} onClick={() => void read()}>Read watchlist feed</button>
        {group && <button type="button" disabled={busy} onClick={() => void read(group)}>Scan group again</button>}
      </div>
    </div>
    {!busy && error && <p role="alert">{error}</p>}
    {!busy && !error && !feed && <p className="market-note">Find movers and recently opened or closing contracts.
      Reading the feed uses saved evidence only. To check other markets, scan a group in Browse contracts.</p>}
    {shown && <>
      <div className="market-controls" role="group" aria-label="Show matches">
        {Object.entries(filters).map(([k, v]) => <button type="button" key={k} aria-pressed={k === filter}
          onClick={() => select(k as Filter)}>{v}</button>)}
      </div>
      <p className="market-note">{group ? `Scanned group · ${PROVIDERS[group.provider]}` : "Watchlist"} · <Time ms={shown.now_ms} />.
        A mover's best YES bid and best YES ask both moved at least five percentage points the same way across up to twelve comparable books.
        Trials assume 50% YES, 10 simulated units, up to five contracts and two cents of after-fee edge.
        No run is armed.</p>
    </>}
    {/* One region, mounted throughout, so each change of its text is announced. */}
    <div role="status" className="discovery-live discovery-status">
      {busy && <p>{group ? `Scanning ${plural(group.market_ids.length, "contract")} from ${PROVIDERS[group.provider]}…`
        : "Reading saved evidence…"}</p>}
      {shown && scanned && group && <p className={scanned.captured === group.market_ids.length ? "market-note" : "market-caution"}>
        {coverage(scanned, group)} Contracts outside this group were not scanned.</p>}
      {shown && !items?.length && <p>{shown.items.length ? "No matches for this filter."
        : group ? "No observations returned." : "No saved contracts yet."}</p>}
    </div>
    {shown && items?.length ? <ul className="discovery-list">{items.map(row => <Row key={keyOf(row)} row={row}
      asOf={asOf} limit={limit} clock={clock} refresh={refresh} url={url} discovery={discovery} />)}</ul> : null}
  </section>;
}
