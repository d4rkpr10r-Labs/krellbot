import { useLayoutEffect, useRef, useState } from "react";
import { plainTime } from "../../components/format/timeFormat";
import { getCsrf } from "../../session";
import { PROVIDERS, type Provider } from "./client";
import "./Discovery.css";

type Group = { provider: Provider; market_ids: string[] };
type Selection = { provider: Provider; market_id: string; evidence_sha256: string };
const filters = { all: "All", mover: "Movers", new: "New", closing_soon: "Closing soon" };
type Filter = keyof typeof filters;
const reasons = {
  trial_unavailable: "Paper trial unavailable for this evidence.",
  no_observations: "No recorded checks yet. Capture a book from the watchlist or scan the browser results.",
  capture_gap: "Capture gap. Check the public feed and record two fresh books.",
  invalid_observation: "The recorded evidence could not be verified.",
  stale: "The latest evidence is too old or has a clock error. Read again after capture.",
  not_open: "This contract is unavailable for new exposure.",
  depth_unknown: "A valid two-sided YES book is unavailable.",
  need_comparable_book: "Need another comparable book. Scan the same group again after 15 seconds.",
};
type Item = {
  provider: Provider; market_id: string; title: string; source?: string;
  matches: Filter[]; reason: keyof typeof reasons | null; trial: Selection | null;
  market_observed_ms?: number | null;
  at_ms: number | null; book_ms: number | null; open_ms: number | null; close_ms: number | null;
  from_ms: number | null; change_points: string | null; midpoint: string | null;
};
type Feed = { version: number; now_ms: number; items: Item[] };
type Receipt = {
  sha256: string; observation_count: number; market_id: string; provider: Provider;
  evidence: { ordered_decisions_sha256: string };
  events: { status: string; reason: string }[];
  account: { cash: string; fees: string };
};
const hash = (s: unknown) => typeof s === "string" && /^[a-f0-9]{64}$/.test(s);
const decimal = (s: unknown) => typeof s === "string" && /^-?\d+(\.\d+)?$/.test(s);
const validTime = (n: unknown) => Number.isSafeInteger(n) && Number(n) > 0;
const stamp = (ms: number | null) => ms === null ? "Unknown" : plainTime(ms).text;
function validMarketTime(row: Item) {
  const observed = row.market_observed_ms;
  // Older version 1 responses have only capture and book timestamps.
  if (observed === undefined) return true;
  if (observed === null) return row.at_ms === null && row.trial === null;
  return validTime(observed) && row.at_ms !== null && observed <= row.at_ms;
}

function expired(row: Item, asOf: number) {
  const market = row.market_observed_ms ?? row.at_ms;
  return (market !== null && asOf - market > 60000)
    || (row.book_ms !== null && asOf - row.book_ms > 60000)
    || (row.close_ms !== null && asOf >= row.close_ms);
}

function valid(feed: Feed) {
  return feed?.version === 1 && validTime(feed.now_ms) && Array.isArray(feed.items)
    && feed.items.every(r => Object.hasOwn(PROVIDERS, r.provider)
      && typeof r.market_id === "string" && typeof r.title === "string"
      && (r.source === undefined || typeof r.source === "string")
      && Array.isArray(r.matches) && r.matches.every(tag => Object.hasOwn(filters, tag))
      && validMarketTime(r)
      && [r.at_ms, r.from_ms, r.book_ms, r.open_ms, r.close_ms].every(t => t === null || validTime(t))
      && (r.change_points === null || decimal(r.change_points)) && (r.midpoint === null || decimal(r.midpoint))
      && (r.trial === null ? r.reason !== null && Object.hasOwn(reasons, r.reason)
        : r.reason === null && r.trial.provider === r.provider && r.trial.market_id === r.market_id
          && hash(r.trial.evidence_sha256) && validTime(r.book_ms) && validTime(r.from_ms)
          && decimal(r.change_points) && decimal(r.midpoint)));
}

async function request(path: string, body?: Group | Selection) {
  const response = await fetch("/api/v1/prediction-discovery" + path, {
    credentials:"same-origin", redirect:"error", cache:"no-store",
    ...(body && {method:"POST", headers:{"Content-Type":"application/json","X-Krellbot-CSRF":getCsrf()},
      body: JSON.stringify(body)}),
  });
  if (!response.ok) throw new Error();
  return response.json();
}

export function useDiscovery() {
  const [feed, setFeed] = useState<Feed & { elapsed: () => number }>();
  const [group, setGroup] = useState<Group>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);
  const [filter, select] = useState<Filter>("all");
  const heading = useRef<HTMLHeadingElement>(null);

  async function read(contracts?: Group) {
    if (busy) return;
    setBusy(true);
    setError(false);
    setFeed(undefined);
    setGroup(contracts);
    select("all");
    heading.current?.focus();
    try {
      const wall = Date.now();
      const start = performance.now();
      const next: Feed = await request(contracts ? "/scan" : "", contracts);
      if (!valid(next)) throw new Error();
      if (new Set(next.items.map(row => row.provider + ":" + row.market_id)).size !== next.items.length)
        throw new Error();
      if (contracts && next.items.some(row => row.provider !== contracts.provider || !contracts.market_ids.includes(row.market_id)))
        throw new Error();
      // Count sleep, and never revive expired evidence after a clock correction.
      let age = 0;
      const elapsed = () => {
        age = Math.max(age, Date.now() - wall, performance.now() - start);
        return age;
      };
      setFeed({ ...next, elapsed });
    } catch { setError(true); }
    finally { setBusy(false); }
  }
  return {feed, group, busy, error, read, filter, select, heading};
}

export function ScanGroups({ids, provider, discovery}:{
  ids:string[]; provider:Provider; discovery:ReturnType<typeof useDiscovery>;
}) {
  if (!ids.length) return null;
  return <details className="discovery-scan">
    <summary>Scan browser results for discovery</summary>
    <p className="market-note">Read up to five public contracts at a time. Scans add local observations.
      Scan the same group again after 15 seconds to measure movement.</p>
    <div className="market-controls">
      {Array.from({length:Math.ceil(ids.length / 5)},(_,i) => (
        <button type="button" key={i} disabled={discovery.busy}
          onClick={()=>discovery.read({provider, market_ids:ids.slice(i*5,i*5+5)})}>
          Scan contracts {i*5+1}–{Math.min(i*5+5,ids.length)}
        </button>
      ))}
    </div>
  </details>;
}

function Trial({ selection, stale, checkExpired }: {
  selection: Selection; stale: boolean; checkExpired: () => boolean;
}) {
  const [result,setResult] = useState<Receipt>();
  const [busy,setBusy] = useState(false);
  const [failed,setFailed] = useState(false);
  async function run(){
    if (checkExpired()) return;
    setBusy(true);
    try {
      const {provider, market_id, evidence_sha256} = selection;
      const response = await request("/trial", {provider,market_id,evidence_sha256});
      const r:Receipt = response.report;
      if (response.version !== 1 || r.sha256 !== evidence_sha256 || r.market_id !== market_id || r.provider !== provider
          || !Array.isArray(r.events) || r.events.length < 2 || r.events.length !== r.observation_count
          || !r.events.every(e => typeof e.status === "string" && typeof e.reason === "string")
          || !hash(r.evidence.ordered_decisions_sha256) || !decimal(r.account.cash) || !decimal(r.account.fees))
        throw new Error();
      setResult(r);
    } catch { setFailed(true); }
    finally { setBusy(false); }
  }
  if (failed) return <p role="alert">Evidence changed or the trial was unavailable. Read the feed again.</p>;
  if (result) return <div className="market-result" role="status">
    <strong>Isolated replay · {result.observation_count} observations</strong>
    <ol>{result.events.map((e,i)=><li key={i}>
      {e.status === "waiting" ? "Waiting for a later book" : e.status.replaceAll("_"," ")} · {e.reason.replaceAll("_"," ")}
    </li>)}</ol>
    <span>Simulated cash {result.account.cash} · Fees {result.account.fees}. Cash excludes held contracts.</span>
    <details><summary>Ordered decision digest</summary><code>{result.evidence.ordered_decisions_sha256}</code></details>
  </div>;
  return <button type="button" disabled={busy || stale} onClick={run}>{busy ? "Replaying…" : "Try on paper"}</button>;
}

export function DiscoveryFeed({discovery, url}:{
  discovery:ReturnType<typeof useDiscovery>; url:(item: Item)=>string;
}){
  const {feed,group,busy,error,read,filter,select,heading} = discovery;
  const [elapsed,advance] = useState(0);
  useLayoutEffect(() => {
    // Include delivery and commit time, and start the timer before controls can be used.
    advance(feed?.elapsed() ?? 0);
    if (!feed) return;
    const interval = window.setInterval(() => advance(feed.elapsed()), 1000);
    return ()=>window.clearInterval(interval);
  },[feed]);
  const items = feed?.items.filter(item=> filter==="all" || item.matches.includes(filter));
  return <section className="market-panel discovery-feed" aria-label="Discovery feed" aria-busy={busy}>
    <div className="market-heading">
      <h2 tabIndex={-1} ref={heading}>Discovery feed</h2>
      <div className="market-controls">
        <button type="button" disabled={busy} onClick={()=>read()}>Read watchlist feed</button>
        {group && <button type="button" disabled={busy} onClick={()=>read(group)}>Scan group again</button>}
      </div>
    </div>
    {busy ? <span role="status">Reading local evidence…</span>
      : error ? <p role="alert">Discovery unavailable. Check the capture archive and read again.</p>
      : !feed ? <p className="market-note">Find movers and recently opened or closing contracts.
        Check saved markets here or scan a group in Browse contracts.</p>
      : <>
        <div className="market-controls">
          {Object.entries(filters).map(([k,v])=><button type="button" key={k} aria-pressed={k===filter}
            onClick={()=>select(k as Filter)}>{v}</button>)}
        </div>
        <p className="market-note">{group ? "Scanned group" : "Watchlist"} · {stamp(feed.now_ms)}.
          Movers changed by at least five YES percentage points across up to twelve comparable books.
          Trials assume 50% YES, 10 simulated units, up to five contracts and two cents of after-fee edge.
          No run is armed.</p>
        {group && feed.items.length < group.market_ids.length &&
          <p className="market-caution">Partial scan · {feed.items.length} of {group.market_ids.length} contracts returned.
            The other contracts are unknown.</p>}
        {items?.length ? <ul className="market-list">{items.map(row=>{
          const stale = expired(row, feed.now_ms + elapsed);
          const checkExpired = () => {
            const age = feed.elapsed();
            advance(age);
            return expired(row, feed.now_ms + age);
          };
          return <li key={row.provider+":"+row.market_id} className="discovery-item">
            <span className="market-note">{PROVIDERS[row.provider]} · {row.market_id} · {row.source ?? "Source unknown"}</span>
            <a href={url(row)}>{row.title}</a>
            {row.matches.length > 0 && <strong>Why this matched</strong>}
            {row.matches.includes("new") && <span>Opened in the past 24 hours · {stamp(row.open_ms)}</span>}
            {row.matches.includes("closing_soon") && <span>Closes in the next 24 hours · {stamp(row.close_ms)}</span>}
            {row.change_points !== null && <span>YES midpoint moved {row.change_points} percentage points
              {" · "}{stamp(row.from_ms)} to {stamp(row.at_ms)}</span>}
            {row.midpoint !== null && <span>YES midpoint {row.midpoint} · Book at {stamp(row.book_ms)}</span>}
            {row.reason && <span className="market-note">{reasons[row.reason]}</span>}
            {stale && <span className="market-caution">Snapshot expired. Read again for current matches.</span>}
            {row.trial && <Trial selection={row.trial} stale={stale} checkExpired={checkExpired} />}
          </li>;
        })}</ul> : <p role="status">{feed.items.length ? "No matches for this filter." : group ? "No observations returned." : "No saved contracts yet."}</p>}
      </>}
  </section>;
}
