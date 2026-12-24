import { useEffect, useId, useLayoutEffect, useRef, useState, type Ref } from "react";
import { plainTime } from "../../components/format/timeFormat";
import { getCsrf } from "../../session";
import { PROVIDERS, type Provider } from "./client";
import "./Discovery.css";

const BASE = "/api/v1/prediction-discovery";
/** The trial and the feed expire a book older than this, as the engine does. */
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
};
type Item = {
  provider: Provider; market_id: string; title: string; source: string | null;
  matches: Match[]; reason: keyof typeof reasons | null; trial: Pin | null;
  midpoint: string | null; bid: string | null; ask: string | null;
  change_points: string | null; from_bid: string | null; from_ask: string | null;
  at_ms: number | null; book_ms: number | null; from_ms: number | null; open_ms: number | null; close_ms: number | null;
};
/** A row with a comparable window. Only these carry a trial. */
type Windowed = Item & { trial: Pin; from_ms: number; at_ms: number; book_ms: number;
  change_points: string; from_bid: string; from_ask: string; bid: string; ask: string; midpoint: string };
type Feed = { version: 1; now_ms: number; items: Item[] };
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
  if (r.trial === null) return r.reason !== null && known(reasons, r.reason) && !matches.includes("mover");
  return r.reason === null && validPin(r.trial, r) && times.every(time) && prices.every(decimal)
    && (r.from_ms as number) < (r.at_ms as number);
}

function validFeed(f: unknown): f is Feed {
  return isObject(f) && f.version === 1 && time(f.now_ms) && Array.isArray(f.items) && f.items.every(validItem)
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

function failure(error: unknown, action: "read" | "scan" | "trial"): string {
  const subject = action === "trial" ? "Trial" : "Discovery";
  if (error instanceof Refusal) {
    if (error.status === 401 || (error.status === 403 && !error.code)) return "Reconnect to the workstation and try again.";
    if (error.code === "prediction_offline") return "Scans need public provider data. Offline sample mode is on, so nothing was read.";
    if (error.code === "capture_busy") return "Another capture is running. Scan again in a few seconds.";
    if (error.code === "watchlist_unreadable") return "The watchlist could not be read. Open it to check what was saved.";
    if (error.code === "evidence_changed") return "This evidence expired or changed. Read the feed again before another trial.";
    if (error.status === 503) return action === "scan"
      ? "The scan may have recorded evidence, but the archive could not be read. Read the feed again."
      : "The capture archive could not be read. Try again shortly.";
  }
  if (error instanceof Mismatch) return subject + " unavailable. The reply did not match the request. Read the feed again.";
  return subject + " unavailable. Read the feed again.";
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
      const next = await request(contracts ? "/scan" : "", ctl.signal, contracts);
      if (contracts ? !validScan(next, contracts) : !validFeed(next)) throw new Mismatch();
      if (current === generation.current) setFeed(next as Feed & Partial<Coverage>);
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
      state = { status: "failed", message: failure(e, "trial") };
    } finally {
      if (running.current.get(key) === ctl) running.current.delete(key);
    }
    // A filter change keeps the answer. A newer read or leaving Markets drops it.
    if (!ctl.signal.aborted && current === generation.current) setTrials(all => ({ ...all, [key]: state }));
  }
  return { feed, group, busy, error, read, filter, select, heading, trials, trial };
}

type Discovery = ReturnType<typeof useDiscovery>;

export function ScanGroups({ids, provider, discovery}:{ ids: string[]; provider: Provider; discovery: Discovery }) {
  if (!ids.length) return null;
  return <details>
    <summary>Scan browser results for discovery</summary>
    <p className="market-note">A scan reads up to five public contracts from {PROVIDERS[provider]} and saves the books locally.
      Nothing is read until you choose a group. Scan the same group again after 15 seconds to measure movement.</p>
    <div className="market-controls">
      {Array.from({length: Math.ceil(ids.length / 5)}, (_, i) => (
        <button type="button" key={i} disabled={discovery.busy}
          onClick={() => void discovery.read({provider, market_ids: ids.slice(i * 5, i * 5 + 5)})}>
          Scan contracts {i * 5 + 1}–{Math.min(i * 5 + 5, ids.length)}
        </button>
      ))}
    </div>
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
  if (Number(size) === 0) return `YES bid and ask did not move the same way over ${plural(seconds, "second")}.`;
  const way = row.change_points.startsWith("-") ? "fell" : "rose";
  return `YES bid and ask both ${way} by at least ${size} percentage points over ${plural(seconds, "second")}.`;
}

function decision(e: Decision) {
  const head = e.status === "waiting" ? "Waiting for a later book" : sentence(words(e.status));
  const why = e.status === "waiting" && e.reason === "awaiting_post_intent_book" ? "" : " · " + words(e.reason);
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

function Row({ row, asOf, url, discovery }: { row: Item; asOf: number; url: (item: Item) => string; discovery: Discovery }) {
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
  const expired = row.book_ms !== null && (asOf - Math.min(row.book_ms, row.at_ms ?? row.book_ms) > MAX_AGE_MS
    || (row.close_ms !== null && asOf >= row.close_ms));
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
    {row.reason && <span className="market-note">{reasons[row.reason]}</span>}
    {expired && <span className="market-caution" id={id + "-expired"}>Snapshot expired. Read again for current matches.</span>}
    {windowed && (state?.status === "done" ? <TrialResult report={state.report} heading={result} />
      : state?.status === "failed" ? <p role="alert" tabIndex={-1} ref={refusal}>{state.message}</p>
      : <button type="button" disabled={state?.status === "busy" || expired}
        aria-describedby={id + "-title" + (expired ? " " + id + "-expired" : "")}
        onClick={() => void discovery.trial(windowed)}>{state?.status === "busy" ? "Replaying…" : "Try on paper"}</button>)}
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
  const [elapsed, advance] = useState(0);
  // The server's clock plus time on screen, so a skewed local clock cannot keep a trial open.
  useEffect(() => {
    advance(0);
    if (!feed) return;
    const start = Date.now();
    const interval = window.setInterval(() => advance(Date.now() - start), 1000);
    return () => window.clearInterval(interval);
  }, [feed]);
  const items = feed?.items.filter(item => filter === "all" || item.matches.includes(filter));
  const scanned = group && feed?.attempts ? feed as Feed & Coverage : undefined;
  return <section className="market-panel" aria-label="Discovery feed">
    <div className="market-heading">
      <h2 tabIndex={-1} ref={heading}>Discovery feed</h2>
      <div className="market-controls">
        <button type="button" disabled={busy} onClick={() => void read()}>Read watchlist feed</button>
        {group && <button type="button" disabled={busy} onClick={() => void read(group)}>Scan group again</button>}
      </div>
    </div>
    {busy ? <p role="status">{group ? `Scanning ${plural(group.market_ids.length, "contract")} from ${PROVIDERS[group.provider]}…`
      : "Reading saved evidence…"}</p>
      : error ? <p role="alert">{error}</p>
      : !feed ? <p className="market-note">Find movers and recently opened or closing contracts.
        Reading the feed uses saved evidence only. To check other markets, scan a group in Browse contracts.</p>
      : <>
        <div className="market-controls" role="group" aria-label="Show matches">
          {Object.entries(filters).map(([k, v]) => <button type="button" key={k} aria-pressed={k === filter}
            onClick={() => select(k as Filter)}>{v}</button>)}
        </div>
        <p className="market-note">{group ? `Scanned group · ${PROVIDERS[group.provider]}` : "Watchlist"} · <Time ms={feed.now_ms} />.
          A mover's best YES bid and best YES ask both moved at least five percentage points the same way across up to twelve comparable books.
          Trials assume 50% YES, 10 simulated units, up to five contracts and two cents of after-fee edge.
          No run is armed.</p>
        {scanned && group && <p className={scanned.captured === group.market_ids.length ? "market-note" : "market-caution"} role="status">
          {coverage(scanned, group)} Contracts outside this group were not scanned.</p>}
        {items?.length ? <ul className="discovery-list">{items.map(row => <Row key={keyOf(row)} row={row}
          asOf={feed.now_ms + elapsed} url={url} discovery={discovery} />)}</ul>
          : <p role="status">{feed.items.length ? "No matches for this filter." : group ? "No observations returned." : "No saved contracts yet."}</p>}
      </>}
  </section>;
}
