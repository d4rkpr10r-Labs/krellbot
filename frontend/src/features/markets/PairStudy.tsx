import { useState } from "react";
import { getCsrf } from "../../session";
import example from "./pairExample.json";
import "./PairStudy.css";

const sources = ["kalshi", "polymarket"] as const;
type Source = typeof sources[number];
type Both<T> = Record<Source, T>;
type Snapshot = { terms: {market_id:string} & Record<string,unknown>; title:string; frame: unknown };
type Batch = Both<Snapshot[]> & { at_ms:number };
type Quote = { ask:string; size:string; fee:string|null; cost:string|null; currency:string };
type Candidate = Both<string> & {
  shared_words:string[]; orientation:string; review_sha256:string; review:string;
  equivalent:boolean; blocked:string[]; quotes: Both<Record<"yes"|"no",Quote|null>|null>;
};
type Leg = { side:string; filled:string; fee:string|null; debit:string|null; status:string; currency?:string };
type Simulation = {
  review_sha256:string; result_sha256:string; basis:string; matched:string;
  legs: Both<Leg>; unmatched: Both<string>;
};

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
  const response = await fetch("/api/v1/research/" + route, {
    method:"POST", credentials:"same-origin", cache:"no-store", redirect:"error",
    headers: {"X-Krellbot-CSRF":getCsrf(), "Content-Type":"application/json"}, body:raw,
  });
  if (!response.ok) throw new Error();
  return response.json();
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
          (c.equivalent ? c.review==="approve" : true) &&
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
          sha256:active.review_sha256,decision,
        }));
      if (review.decision!==decision || review.sha256!==active.review_sha256 ||
        !Array.isArray(review.blocked) || review.equivalent !== (decision==="approve") ||
        (decision==="approve" && review.blocked.length)) throw new Error();
      const next = {...active, equivalent:review.equivalent, review:decision};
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
    if (!data || !active?.equivalent || active.blocked.length) return;
    setBusy(true);
    setError(false);
    setResult(undefined);
    try {
      const report = await post<Simulation>("paired-simulation",JSON.stringify({
        contracts:{kalshi:selected("kalshi").terms,polymarket:selected("polymarket").terms},
        observations:{kalshi:selected("kalshi").frame,polymarket:selected("polymarket").frame},
        at_ms:data.batch.at_ms,quantity:form.get("quantity"),kalshi_side:form.get("direction"),
      }));
      if (report.review_sha256 !== active.review_sha256 || typeof report.basis!=="string" ||
        typeof report.matched!=="string" || !/^[a-f0-9]{64}$/.test(report.result_sha256) ||
        report.legs.kalshi.side!==form.get("direction") || report.legs.polymarket.side===report.legs.kalshi.side ||
        !sources.every(p => {
          const leg=report.legs[p];
          return typeof report.unmatched[p]==="string" && typeof leg.filled==="string" &&
            (leg.side==="yes" || leg.side==="no") && typeof leg.status==="string" &&
            [leg.fee,leg.debit,leg.currency].every(v=>v==null || typeof v==="string");
        })) throw new Error();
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
          <h4>Quotes only · size availability unknown</h4>
          <Offer side="YES" quote={active.quotes[p]?.yes ?? null}/>
          <Offer side="NO" quote={active.quotes[p]?.no ?? null}/>
        </section>)}</div>
        <p className="market-note">Pair digest <code>{active.review_sha256}</code></p>
        {active.blocked.length>0
          ? <p className="market-caution">Blocked by {active.blocked.join(", ")}. Check the original sources.</p>
          : active.equivalent ? <form className="market-controls" onSubmit={event=>{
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
                onChange={event=>setConsent(event.target.checked)} /> I checked both sets of terms against their sources.</label>
              <button type="button" disabled={!consent||busy} onClick={()=>decide("approve")}>Approve exact terms</button>
            </div>}
        <button type="button" disabled={busy} onClick={()=>decide("reject")}>Reject this pair locally</button>
        {result && <PairResult result={result}/>}
      </>}
    </>}
  </section>;
}
