import { useEffect, useState } from "react";
import { getCsrf } from "../../session";
import { PROVIDERS, readJson, type Provider } from "./client";
import { ReplayHashes, type ReplayEvidence } from "./ReplayEvidence";

const path = "/api/v1/prediction-replay/history";
const hash = (v:unknown) => typeof v === "string" && /^[a-f0-9]{64}$/.test(v);
const page = 50;
type Step = {
  at_ms:number; status:string; reason:string; position:string|null; intent:string|null;
  limit:string|null; requested:string|null; ask:string|null; size:string|null;
  filled:string|null; fee:string|null; cost:string|null; cash:string;
};
type Run = {
  reference:string; provider:Provider; market_id:string; funding:string; currency:string;
  steps:Step[]; evidence:ReplayEvidence;
};

function Decision({step, index}: {step:Step; index:number}) {
  const side = step.intent === "buy_yes" ? "Buy YES" : step.intent === "buy_no" ? "Buy NO" : "Unknown";
  const fields = [
    ["Order",side], ["Requested",step.requested], ["Limit",step.limit],
    ["Recorded best ask",step.ask], ["Size at ask",step.size], ["Filled",step.filled],
    ["Fill cost before fee",step.cost], ["Fee",step.fee], ["Cash after decision",step.cash],
    ["Position",step.position],
  ];
  return <details>
    <summary>Decision {index+1} · {new Date(step.at_ms).toISOString()}</summary>
    <p>{step.status.replaceAll("_"," ")} · {step.reason.replaceAll("_"," ")}</p>
    <dl className="market-facts">{fields.map(([label,value]) =>
      <div key={label}><dt>{label}</dt><dd>{value ?? "Unknown"}</dd></div>)}</dl>
    {step.position === "open" && <p>Settlement unknown at this observation.</p>}
  </details>;
}

function OpenReplay({reference}: {reference:string}) {
  const [result,setResult] = useState<Run|null>(null);
  const [start,setStart] = useState(0);
  const [error,setError] = useState(false);
  useEffect(() => {
    const ctl = new AbortController();
    async function open() {
      const response = await fetch(path+"/"+reference, {
        signal:ctl.signal, method:"POST", headers:{"X-Krellbot-CSRF":getCsrf()},
        credentials:"same-origin", redirect:"error", cache:"no-store",
      });
      if (!response.ok) throw new Error();
      const next:Run = await response.json();
      const evidence = next.evidence;
      if (next.reference !== reference || !Array.isArray(next.steps) || next.steps.length < 2 ||
          evidence?.metadata?.observation_count !== next.steps.length ||
          evidence.metadata.provider !== next.provider || evidence.metadata.market_id !== next.market_id ||
          ![evidence.pack_sha256, evidence.effective_pack_sha256, evidence.scenario_sha256, evidence.recording_sha256,
            evidence.ordered_decisions_sha256, evidence.cash_sha256, evidence.metadata_sha256].every(hash) ||
          !next.steps.every(s=>Number.isSafeInteger(s?.at_ms) && s.at_ms >= 0 && s.at_ms <= 253402300799999 &&
            typeof s.status === "string" && typeof s.reason === "string")) throw new Error();
      if (!ctl.signal.aborted) setResult(next);
    }
    void open().catch(()=>{ if (!ctl.signal.aborted) setError(true); });
    return () => ctl.abort();
  },[reference]);
  if (error) return <p role="alert">Replay unavailable or unverified. Check the local recording and forecast holdout.</p>;
  if (!result) return <p role="status">Replaying the saved observations…</p>;
  return <section aria-label="Recomputed replay">
    <h3>{PROVIDERS[result.provider]} · {result.market_id}</h3>
    <p>Simulated · Starting cash {result.funding} {result.currency}. Prices, costs and balances in {result.currency}.</p>
    <p className="market-note">Each ask shows recorded depth before any queue adjustment. A fill requires a later book.</p>
    {result.steps.length > page && <div className="market-controls">
      <button type="button" disabled={!start} onClick={()=>setStart(start-page)}>Earlier decisions</button>
      <button type="button" disabled={start+page>=result.steps.length} onClick={()=>setStart(start+page)}>Later decisions</button>
    </div>}
    {result.steps.slice(start,start+page).map((step,i)=>
      <Decision key={start+i} step={step} index={start+i}/>)}
    <details><summary>Replay evidence</summary><ReplayHashes evidence={result.evidence}/></details>
  </section>;
}

function HistoryList() {
  const [entries,setEntries] = useState<string[]|null>(null);
  const [selected,setSelected] = useState("");
  const [error,setError] = useState(false);
  useEffect(() => {
    const ctl = new AbortController();
    void readJson<string[]>(path,ctl.signal).then(items=>{
      if (!Array.isArray(items) || !items.every(hash)) throw new Error();
      if (!ctl.signal.aborted) setEntries(items);
    }).catch(()=>{ if (!ctl.signal.aborted) setError(true); });
    return () => ctl.abort();
  },[]);
  if (error) return <p role="alert">Local replay history unavailable.</p>;
  if (!entries) return <p role="status">Reading local history…</p>;
  if (!entries.length) return <p>No saved replays. Choose to keep a recording when you run it.</p>;
  return <>
    <p>Latest first. Opening a replay recomputes it locally and checks its evidence.</p>
    <div className="market-controls">{entries.map(ref=>
      <button type="button" key={ref} aria-pressed={ref===selected}
        onClick={()=>setSelected(ref===selected ? "" : ref)}>Replay {ref.slice(0,12)}</button>)}</div>
    {selected && <OpenReplay key={selected} reference={selected} />}
  </>;
}

export function ReplayHistory() {
  const [open,setOpen] = useState(false);
  return <details className="market-panel" onToggle={e=>setOpen(e.currentTarget.open)}>
    <summary>Replay history</summary>
    {open && <HistoryList />}
  </details>;
}
