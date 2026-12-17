import { useState } from "react";
import { getCsrf } from "../../session";
import example from "./pairExample.json";
import { consistent, type Simulation } from "./pairEvidence";
import "./PairStudy.css";

const nativeScope = "native-pair/v2";
const sources = ["kalshi", "polymarket"] as const;
type Source = typeof sources[number];
type Both<T> = Record<Source, T>;
type Snapshot = { terms: {market_id:string} & Record<string,unknown>; title:string; frame: {
  market?: Record<string,unknown> & {quantity_rule?:{minimum?:unknown}}; instrument?: Record<string,unknown>;
} | null };
type Batch = Both<Snapshot[]> & { at_ms:number };
type Quote = { ask:string; size:string; fee:string|null; cost:string|null; currency:string };
type Candidate = Both<string> & {
  shared_words:string[]; orientation:string; review_sha256:string; review:string;
  review_scope?:string; equivalent:boolean; opposing_asks?:boolean; blocked:string[]; quotes: Both<Record<"yes"|"no",Quote|null>|null>;
};
function reviewed(item:Candidate) {
  return item.review === "approve" && item.orientation === "same" && !item.blocked.length &&
    (item.equivalent || item.opposing_asks === false);
}

const fields = [
  ["rules","Rule text"], ["source","Settlement source"], ["timezone","Time zone"],
  ["cutoff_ms","Cutoff (UTC)"], ["orientation","Proposition side"], ["void","Void treatment"],
  ["settlement","Settlement"],
];

function show(field:string, value:unknown) {
  if (field === "cutoff_ms") return typeof value === "number" && Number.isSafeInteger(value) &&
    value > 0 && value < 253402300800000 ? new Date(value).toISOString() : "Unknown";
  return typeof value === "string" && value.trim() ? value : "Unknown";
}

async function post<T>(route:string, raw:string):Promise<T> {
  const response = await fetch("/api/v1/research/native-v2/" + route, {
    method:"POST", credentials:"same-origin", cache:"no-store", redirect:"error",
    headers: {"X-Krellbot-Pair-Review":nativeScope, "X-Krellbot-CSRF":getCsrf(), "Content-Type":"application/json"}, body:raw,
  });
  if (!response.ok) throw new Error();
  const result = await response.json();
  if ("review_scope" in result && result.review_scope!==nativeScope) throw new Error();
  return result;
}

function NativeTerms({ frame, source }:{ frame:Snapshot["frame"]; source:Source }) {
  const market=frame?.market;
  const tokens=frame?.instrument;
  return <dl>
    <div><dt>Recorded question</dt><dd>{show("title",market?.title)}</dd></div>
    <div><dt>Recorded YES label</dt><dd>{show("yes_label",market?.yes_label)}</dd></div>
    <div><dt>Event</dt><dd>{show("event_ticker",market?.event_ticker)}</dd></div>
    {source==="kalshi" && <div><dt>Series</dt><dd>{show("series_ticker",market?.series_ticker)}</dd></div>}
    {source==="polymarket" && <>
      <div><dt>Instrument version</dt><dd>{show("version",tokens?.version)}</dd></div>
      <div><dt>Condition</dt><dd>{show("condition_id",tokens?.condition_id)}</dd></div>
      <div><dt>YES asset</dt><dd>{show("yes_asset_id",tokens?.yes_asset_id)}</dd></div>
      <div><dt>NO asset</dt><dd>{show("no_asset_id",tokens?.no_asset_id)}</dd></div>
    </>}
  </dl>;
}

function Offer({ quote, side }:{ quote:Quote|null; side:string }) {
  return <p>{side} {quote
    ? <>{quote.ask} · size {quote.size} · fee {quote.fee ?? "Unknown"} · cost {quote.cost ?? "Unknown"} {quote.currency}</>
    : "Unknown"}</p>;
}

function PairResult({ result }:{ result:Simulation }) {
  return <section aria-label="Paired simulation">
    <h3>{result.matched} matched · {result.basis.replaceAll("_"," ")}</h3>
    <div className="pair-study-grid">{sources.map(p => {
      const leg = result.legs[p];
      return <div key={p}>
        <h4>{p} · {leg.side.toUpperCase()} · {leg.status.replaceAll("_"," ")}</h4>
        <p>{leg.filled} contracts filled in simulation · <strong>{result.unmatched[p]} unmatched</strong></p>
        {leg.next_order_minimum && <p>The remaining size is below the minimum of {leg.next_order_minimum}
          {leg.next_order_minimum === "1" ? " contract" : " contracts"} for another purchase.</p>}
        <p>Fee {leg.fee ?? "Unknown"} · Debit {leg.debit ?? "Unknown"} {leg.currency}</p>
      </div>;
    })}</div>
    <p className="market-note">Unmatched contracts remain exposed on their original venue.
      The two settlement assets stay separate. No paper account changed.</p>
    <p className="market-note">Study digest <code>{result.result_sha256}</code></p>
  </section>;
}

export function PairStudy() {
  const [open,setOpen] = useState(false);
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState(false);
  const [data,setData] = useState<{batch:Batch; items:Candidate[]; synthetic:boolean}>();
  const [active,setActive] = useState<Candidate>();
  const [consent,setConsent] = useState(false);
  const [result,setResult] = useState<Simulation>();

  function change(item?:Candidate) {
    setActive(item);
    setConsent(false);
    setResult(undefined);
    setError(false);
  }

  async function load(file?:File) {
    change();
    setData(undefined);
    setBusy(true);
    try {
      if (file && (!file.size || file.size > 2*1024*1024)) throw new Error();
      const raw = file ? new TextDecoder("utf-8",{fatal:true}).decode(await file.arrayBuffer()) : JSON.stringify(example);
      // Send original bytes through the duplicate-key guard before relying on parsed fields.
      const response = await post<{candidates:Candidate[]}>("candidates",raw);
      const batch:Batch = JSON.parse(raw,(_,v) => {
        if (typeof v === "number" && !Number.isSafeInteger(v)) throw new Error();
        return v;
      });
      if (!Array.isArray(response.candidates) || !sources.every(p => Array.isArray(batch[p])) ||
        !response.candidates.every(c => typeof c.equivalent==="boolean" &&
          (!("review_scope" in c) || c.review_scope===nativeScope) &&
          (!c.equivalent || (c.review==="approve" && c.opposing_asks!==false)) &&
          Array.isArray(c.blocked) && c.blocked.every(code=>typeof code==="string") &&
          Array.isArray(c.shared_words) && c.shared_words.every(word=>typeof word==="string") &&
          typeof c.orientation==="string" && /^[a-f0-9]{64}$/.test(c.review_sha256) &&
          sources.every(p => batch[p].some(r => r.terms.market_id === c[p])))) {
        throw new Error();
      }
      setData({batch, items:response.candidates, synthetic:!file});
    } catch {
      setError(true);
    } finally {
      setBusy(false);
    }
  }

  function selected(p:Source) {
    return data!.batch[p].find(r => r.terms.market_id === active![p])!;
  }

  async function decide(decision:"approve"|"reject") {
    if (!data || !active || (decision==="approve" && (active.blocked.length || !consent))) return;
    setBusy(true);
    setError(false);
    setResult(undefined);
    try {
      const review = await post<{decision:string; equivalent:boolean; sha256:string; blocked:string[]}>(
        "rule-review",JSON.stringify({
          contracts:{kalshi:selected("kalshi").terms,polymarket:selected("polymarket").terms},
          observations:{kalshi:selected("kalshi").frame,polymarket:selected("polymarket").frame},
          at_ms:data.batch.at_ms,sha256:active.review_sha256,decision,
        }));
      if (review.decision!==decision || review.sha256!==active.review_sha256 ||
        !Array.isArray(review.blocked) || review.equivalent !== (decision==="approve") ||
        (decision==="approve" && review.blocked.length)) throw new Error();
      const next = {...active, equivalent:review.equivalent && active.opposing_asks!==false, review:decision};
      setData({...data, items:decision==="reject" ? data.items.filter(i=>i!==active)
        : data.items.map(i=>i===active ? next : i)});
      change(decision==="reject" ? undefined : next);
    } catch {
      change();
      setData(undefined);
      setError(true);
    } finally {
      setBusy(false);
    }
  }

  async function simulate(form:FormData) {
    if (!data || !active || !reviewed(active)) return;
    setBusy(true);
    setError(false);
    setResult(undefined);
    try {
      const report = await post<Simulation>("paired-simulation",JSON.stringify({
        contracts:{kalshi:selected("kalshi").terms,polymarket:selected("polymarket").terms},
        observations:{kalshi:selected("kalshi").frame,polymarket:selected("polymarket").frame},
        sha256:active.review_sha256,at_ms:data.batch.at_ms,quantity:form.get("quantity"),kalshi_side:form.get("direction"),
      }));
      if (!consistent(report, form, active.review_sha256, p => selected(p).frame?.market?.quantity_rule?.minimum)) {
        throw new Error();
      }
      setResult(report);
    } catch {
      setError(true);
    } finally {
      setBusy(false);
    }
  }

  return <section className="market-panel pair-study" aria-label="Cross-venue research" aria-busy={busy}>
    <button type="button" aria-expanded={open} disabled={busy} onClick={()=>{setResult(undefined);setOpen(!open);}}>Compare two venues</button>
    {open && <>
      <p>Find related Kalshi and Polymarket questions in two sets of snapshots.
        A title match only starts the review. This study never places orders.</p>
      <div className="market-controls">
        <button type="button" disabled={busy} onClick={()=>load()}>Try synthetic example</button>
        <label className="market-field">Contract snapshots
          <input type="file" accept=".json" disabled={busy} onChange={event=>{
            const file=event.target.files?.[0];
            event.target.value="";
            if (file) void load(file);
          }}/>
        </label>
      </div>
      <p className="market-note">Use a JSON batch up to 2 MiB with at most 16 contracts per venue.
        {" "}<a href={"data:application/json;charset=utf-8,"+encodeURIComponent(JSON.stringify(example,null,2))}
          download="synthetic-pair.json">Download example format</a></p>
      {error && <p role="alert">Pair evidence unavailable. Check the snapshots, terms and quantity before retrying.</p>}
      {data && <>
        <h3>{data.synthetic?"Synthetic example":"Unverified local snapshots"} · {data.items.length} candidates</h3>
        {!data.items.length && <p>No remaining pairs. Rejected pairs and different thresholds are excluded.</p>}
        <div className="market-controls">
          {data.items.map(item=><button key={item.review_sha256} type="button" disabled={busy}
            aria-pressed={active===item} onClick={()=>change(item)}>Review {item.kalshi} and {item.polymarket}</button>)}
        </div>
      </>}
      {active && data && <>
        <p>Shared words · {active.shared_words.join(", ")} · Orientation {active.orientation}</p>
        <div className="pair-study-grid">{sources.map(p=><section key={p} aria-label={p+" terms"}>
          <h3>{p} · {active[p]}</h3>
          <p>{selected(p).title}</p>
          <dl>{fields.map(([field,label])=><div key={field}><dt>{label}</dt>
            <dd>{show(field,selected(p).terms[field])}</dd></div>)}</dl>
          <NativeTerms source={p} frame={selected(p).frame}/>
          <h4>Quotes only · size availability unknown</h4>
          <Offer side="YES" quote={active.quotes[p]?.yes ?? null}/>
          <Offer side="NO" quote={active.quotes[p]?.no ?? null}/>
        </section>)}</div>
        <p className="market-note">Pair digest <code>{active.review_sha256}</code></p>
        {!active.blocked.length && active.opposing_asks === false &&
          <p className="market-caution">No opposing asks. Reviewing settlement terms cannot supply missing prices.
            A simulation can still show unmatched exposure.</p>}
        {active.blocked.length>0
          ? <p className="market-caution">Blocked by {active.blocked.join(", ")}. Check the original sources.</p>
          : reviewed(active) ? <form className="market-controls" onSubmit={event=>{
              event.preventDefault();
              void simulate(new FormData(event.currentTarget));
            }} onChange={()=>setResult(undefined)}>
              <label className="market-field">Kalshi side
                <select name="direction" disabled={busy}><option value="yes">YES · Polymarket NO</option>
                  <option value="no">NO · Polymarket YES</option></select>
              </label>
              <label className="market-field">Contracts per leg
                <input name="quantity" inputMode="decimal" defaultValue="5" required disabled={busy}/></label>
              <button disabled={busy}>Simulate pair</button>
            </form> : <div className="market-controls">
              <label><input type="checkbox" checked={consent} disabled={busy}
                onChange={event=>setConsent(event.target.checked)} /> I checked both sets of terms, YES labels and outcome identifiers against their sources.</label>
              <button type="button" disabled={!consent||busy} onClick={()=>decide("approve")}>Approve exact terms</button>
            </div>}
        {!active.blocked.includes("unverified_frame") && <button type="button" disabled={busy} onClick={()=>decide("reject")}>Reject this pair locally</button>}
        {result && <PairResult result={result}/>}
      </>}
    </>}
  </section>;
}
