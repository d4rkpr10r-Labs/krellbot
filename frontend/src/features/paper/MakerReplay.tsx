import { useEffect, useRef, useState } from "react";
import { getCsrf } from "../../session";
import "./MakerReplay.signal.css";

type Market = { venue: string; pair: string; recent: {sequence: number}[] };
const labels = {
  first:"First sequence", last:"Last sequence", cash:"Starting cash", inventory:"Starting units",
  max_inventory:"Maximum units", quantity:"Units per quote", lifetime:"Lifetime (observations)",
  reprice_bps:"Reprice threshold (bps)", frozen:"Frozen sequences",
};
type Inputs = Record<keyof typeof labels,string>;
const keys = Object.keys(labels) as Array<keyof Inputs>;
type Order = {sequence:number;order:number;side:string;price:string};
type Receipt = {
  mode:string;model:string;queue:string;fee_bps:number;plan:Record<string,unknown>;
  fill_model:{id:string;size:string;version?:number;resolution?:string;timeframe?:string;assumptions?:string};cash:string;inventory:string;pnl_at_bid:string;
  events:(Order & {status:string;remaining:string;reason:string})[];
  fills:(Order & {quantity:string;fee:string;cash:string})[];
  ledger:{sequence:number;observed_ms?:number;equity_at_bid?:string;frozen:boolean;cash:string;reserved_cash:string;inventory:string;reserved_units:string}[];
  receipt_sha256:string;books_sha256:string;ordered_events_sha256:string;ordered_fill_sha256:string;ledger_sha256:string;
};

const n = (value:unknown) => typeof value === "string" && /^[0-9]+(?:\.[0-9]+)?$/.test(value);
function known(value:object, fields:string) {
  const allowed = fields.split(" ");
  return Object.keys(value).every(key=>allowed.includes(key));
}
function matchesPlan(r:Receipt,plan:Record<string,unknown>) {
  const first = Number(plan.first), last = Number(plan.last);
  const order = (row:Order) => Number.isInteger(row.sequence) && row.sequence >= first && row.sequence <= last &&
    Number.isInteger(row.order) && ["buy","sell"].includes(row.side) && n(row.price);
  return known(r,"mode model queue fee_bps plan fill_model cash inventory pnl_at_bid events fills ledger receipt_sha256 books_sha256 ordered_events_sha256 ordered_fill_sha256 ledger_sha256") &&
    known(r.fill_model,"id version resolution timeframe size assumptions") &&
    (r.fill_model.version === undefined || r.fill_model.version === 1) &&
    (r.fill_model.resolution === undefined || r.fill_model.resolution === "order_book") &&
    (r.fill_model.timeframe === undefined || r.fill_model.timeframe === "unknown") &&
    (r.fill_model.assumptions === undefined || r.fill_model.assumptions ===
      "Requires a recorded book. Only observed opposing levels can support a simulated fill. A bar supplies no executable quantity or queue position.") &&
    r.mode==="paper_replay" && r.model==="maker_cross_v1" && r.queue==="unknown" &&
    r.fill_model.id==="depth_constrained" && r.fill_model.size==="observed_depth_only" &&
    Object.keys(r.plan).length===Object.keys(plan).length &&
    Object.keys(plan).every(key=>JSON.stringify(r.plan[key])===JSON.stringify(plan[key])) &&
    Number.isInteger(r.fee_bps) && r.fee_bps >= 0 && r.fee_bps <= 10000 && n(r.cash) && n(r.inventory) &&
    typeof r.pnl_at_bid==="string" && n(r.pnl_at_bid.replace(/^-/,"")) &&
    [r.receipt_sha256,r.books_sha256,r.ordered_events_sha256,r.ordered_fill_sha256,r.ledger_sha256]
      .every(hash=>typeof hash==="string" && /^[a-f0-9]{64}$/.test(hash)) &&
    Array.isArray(r.events) && r.events.every(e=>known(e,"order sequence side price remaining status reason") && order(e) && n(e.remaining) &&
      ["open","filled","partial","cancelled"].includes(e.status) &&
      ["join","cross","end","frozen","reprice","expired"].includes(e.reason)) &&
    Array.isArray(r.fills) && r.fills.every(f=>known(f,"order sequence side price quantity fee cash") && order(f) && [f.fee,f.cash,f.quantity].every(n)) &&
    Array.isArray(r.ledger) && r.ledger.length===last-first+1 && r.ledger.every((v,i)=>
      (v.observed_ms === undefined || Number.isSafeInteger(v.observed_ms)) &&
      (v.equity_at_bid === undefined || n(v.equity_at_bid)) &&
      known(v,"sequence frozen observed_ms cash inventory reserved_cash reserved_units equity_at_bid") && v.sequence===first+i && typeof v.frozen==="boolean" && [v.cash,v.reserved_cash,v.inventory,v.reserved_units].every(n));
}

// Match spot_variants._encode for the receipt schema (ASCII keys, integer
// numbers, decimal strings). Preserve array order and escape non-ASCII UTF-16.
function encode(value: unknown): string {
  return JSON.stringify(value, (_, child) => {
    if (typeof child === "number" && !Number.isSafeInteger(child)) throw new Error();
    if (!child || typeof child !== "object" || Array.isArray(child)) return child;
    return Object.fromEntries(Object.keys(child).sort().map(key => [key, child[key]]));
  }).replace(/[\u007f-\uffff]/g, c => "\\u" + c.charCodeAt(0).toString(16).padStart(4, "0"));
}

async function digest(value: unknown) {
  const bytes = new TextEncoder().encode(encode(value));
  const hash = await crypto.subtle.digest("SHA-256", bytes);
  return Array.from(new Uint8Array(hash), b => b.toString(16).padStart(2,"0")).join("");
}

async function exportBytes(receipt: Receipt): Promise<string | null> {
  try {
    const {receipt_sha256, ...payload} = receipt;
    const [events, fills, ledger, envelope] = await Promise.all([
      digest(payload.events), digest(payload.fills), digest(payload.ledger), digest(payload),
    ]);
    if (events !== payload.ordered_events_sha256 || fills !== payload.ordered_fill_sha256 ||
        ledger !== payload.ledger_sha256 || envelope !== receipt_sha256) return null;
    return encode(receipt);
  } catch {
    return null;
  }
}

function Summary({receipt:r, bytes}:{receipt:Receipt; bytes:string|null}) {
  function download() {
    if (!bytes) return;
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([bytes],{type:"application/json"}));
    a.download = "maker-replay.json";
    a.click();
    URL.revokeObjectURL(a.href);
  }
  return <>
    {!bytes && <p role="alert">Unverified preview. Receipt checks failed or are unavailable. Download blocked.</p>}
    <p aria-live="polite">{r.events.length} order events · {r.fills.length} simulated {r.fills.length===1?"fill":"fills"}</p>
    <p>Cash {r.cash} · Units {r.inventory} · P&amp;L at the last bid {r.pnl_at_bid}</p>
    <p>Paper taker fee {r.fee_bps} bps per side. The bid mark excludes exit costs and assumes no sale.</p>
    <h5>Order lifecycle</h5>
    {r.events.length===0 && <p>No funded quotes. Check available cash, inventory and frozen sequences.</p>}
    <ol>{r.events.map((e,i)=><li key={i}>
      #{e.sequence} · Order {e.order} · {e.side} at {e.price} · {e.status} · {e.reason} · {e.remaining} remaining
    </li>)}</ol>
    <h5>Fills</h5>
    <ul>{r.fills.map((f,i)=><li key={i}>
      #{f.sequence} · Order {f.order} · {f.side} {f.quantity} at {f.price} · Fee {f.fee} · Cash {f.cash}
    </li>)}</ul>
    <h5>Reservations by sequence</h5>
    <ul>{r.ledger.map(v=><li key={v.sequence}>
      #{v.sequence}{v.frozen?" · Entries frozen":""} · Cash {v.cash} ({v.reserved_cash} reserved)
      {" · "}Units {v.inventory} ({v.reserved_units} reserved)
    </li>)}</ul>
    {bytes && <>
    <p>Receipt SHA-256 <code>{r.receipt_sha256}</code></p>
    <button type="button" className="kbot-paper-runs__action" onClick={download}>Download replay</button>
    </>}
  </>;
}

export function MakerReplay({item}:{item:Market}) {
  const [input,setInput] = useState<Inputs>({
    first:String(item.recent[0].sequence),last:String(item.recent.at(-1)!.sequence),
    cash:"1000",inventory:"0",max_inventory:"3",quantity:"1",lifetime:"4",reprice_bps:"50",frozen:"",
  });
  const [receipt,setReceipt]=useState<{data:Receipt; bytes:string|null}|null>(null);
  const [error,setError]=useState("");
  const [busy,setBusy]=useState(false);
  const active=useRef<AbortController|null>(null);
  useEffect(()=>()=>active.current?.abort(),[]);
  async function run(){
    setReceipt(null);
    setError("");
    const {first,last,lifetime,reprice_bps,frozen,...amounts}=input;
    if (![first,last,lifetime,reprice_bps].every(v=>/^\d+$/.test(v)) ||
        (frozen.trim() && !/^\d+(?:\s*,\s*\d+)*$/.test(frozen.trim()))) {
      setError("Use whole sequence numbers, lifetime and threshold. Separate frozen sequences with commas.");
      return;
    }
    const plan={venue:item.venue,pair:item.pair,...amounts,first:Number(first),last:Number(last),
      lifetime:Number(lifetime),reprice_bps:Number(reprice_bps),frozen:frozen.trim()?frozen.split(",").map(Number):[]};
    const controller=new AbortController();
    active.current=controller;
    setBusy(true);
    try{
      const response=await fetch("/api/v1/paper/maker-replay",{
        method:"POST",credentials:"same-origin",redirect:"error",signal:controller.signal,
        headers:{"Content-Type":"application/json","X-Krellbot-CSRF":getCsrf()},body:JSON.stringify(plan),
      });
      if (!response.ok) throw new Error();
      const result=await response.json();
      if (!matchesPlan(result,plan)) throw new Error();
      const bytes = await exportBytes(result);
      if (!controller.signal.aborted) setReceipt({data:result, bytes});
    }catch{
      if (!controller.signal.aborted) setError("Replay unavailable. Check quantities, limits and consecutive, distinct recorded books without gaps.");
    }finally{
      if (!controller.signal.aborted) setBusy(false);
    }
  }
  return <details className="kbot-maker">
    <summary>Replay two-sided quotes</summary>
    <section aria-label="Maker quotes">
      <p>Isolated paper replay. Rest bids and offers at the best prices. Only later strict crossings can fill them.
        Size depends on recorded depth. Queue position is unknown.</p>
      <p>Choose 2–64 consecutive books from the last 64. The final observation cancels remaining quotes.
        Optional frozen sequence numbers cancel bids before matching. Separate them with commas.</p>
      <div className="kbot-maker__fields">{keys.map(key=>
        <label key={key}>{labels[key]}
          <input type="text" disabled={busy} value={input[key]} onChange={e=>{
            setReceipt(null);
            setError("");
            setInput({...input,[key]:e.target.value});
          }}/>
        </label>)}</div>
      <button type="button" className="kbot-paper-runs__action" onClick={run} disabled={busy}>
        {busy?"Replaying…":"Replay quotes"}
      </button>
      {error && <p role="alert">{error}</p>}
      {receipt && <Summary receipt={receipt.data} bytes={receipt.bytes}/>}
    </section>
  </details>;
}
