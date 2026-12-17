import { useRef, useState } from "react";
import { getCsrf } from "../../session";
import { StudySummary, validSummary, type Summary } from "./StudySummary";

type JointInput = { inputs:File; revision_id:string; receipt_sha256:string; study_sha256:string };
type Draft = { status:"draft"; study_sha256:string; inputs:string[]; count:number; document?:string };
type Action = "compare" | "export" | "inspect" | "verify" | "rerun";
type Fill = { side:string; quantity:string; price:string; fee:string };
type Step = { status:string; cash:string; fees:string; payout:string; fills:Fill[] };
type Decision = {
  input_sha256:string; decision_sha256:string; effect:string;
  executions:Record<string,{ skip:string|null; sequence:Step[]; ledger_sha256?:string }>;
};
type Outcome = {
  status:string; study_sha256?:string; fills:number; skips:number; reason:string;
  index:number|null; alternative:string|null; step:number|null; actual?:Decision; draft?:Decision;
};
const modes = ["market","spot","removed"];
const discrepancies = new Set(["engine","count","input","skip","fill","step","costs","effect","pack_sha256",
  "ledger_sha256","sequence_sha256","decision_sha256","study_sha256"]);
const hash = (v:unknown)=>typeof v==="string" && /^[0-9a-f]{64}$/.test(v);
const amount = (v:unknown)=>typeof v==="string" && /^\d+(\.\d+)?$/.test(v);
const integer = (v:number)=>Number.isSafeInteger(v) && v>=0;
const code = (v:unknown)=>typeof v==="string" && /^[a-z_]+$/.test(v);
const count = (v:number,s:string)=>v+" "+s+(v===1?"":"s");
const label = (v:string)=>v.replaceAll("_"," ");

function checkDraft(item:Draft,created:boolean) {
  if (item.status!=="draft" || !hash(item.study_sha256) || !integer(item.count) || !item.count || item.count>128
    || !Array.isArray(item.inputs) || item.inputs.length!==item.count || !item.inputs.every(hash)) throw new Error();
  if (created) {
    const doc = JSON.parse(item.document || "");
    if (doc.format!=="krellbot.btc-study-transfer.v1" || doc.study_sha256!==item.study_sha256
      || doc.decisions.length!==item.count || !hash(doc.transfer_sha256)) throw new Error();
  } else if (item.document!==undefined) throw new Error();
}

function valid(row:Decision,input:string) {
  return row.input_sha256===input && hash(row.decision_sha256) && code(row.effect) && modes.every(mode=>{
    const path=row.executions[mode];
    if (!Array.isArray(path.sequence)) return false;
    if (path.skip!==null) return code(path.skip) && !path.sequence.length;
    return hash(path.ledger_sha256) && path.sequence.length>=2 && path.sequence.length<=3
      && path.sequence.every(step=>code(step.status) && [step.cash,step.fees,step.payout].every(amount)
        && Array.isArray(step.fills) && step.fills.every(fill=>["buy_yes","buy_no"].includes(fill.side)
          && [fill.quantity,fill.price,fill.fee].every(amount)));
  });
}

function explain(result:Outcome,draft:Draft,index?:number) {
  if (result.status==="verified" && index===undefined && result.study_sha256===draft.study_sha256
    && integer(result.fills) && integer(result.skips) && result.skips<=3*draft.count) {
    return "Verified full study · "+count(result.fills,"fill")+" · "+count(result.skips,"skip");
  }
  if (result.status==="decision_reproduced" && result.index===index && index!==undefined)
    return "Decision "+(index+1)+" reproduced";
  if (result.status==="mismatch" && discrepancies.has(result.reason)
    && (result.index===null || (integer(result.index) && result.index<draft.count))
    && (result.alternative===null || modes.includes(result.alternative))
    && (result.step===null || (integer(result.step) && result.step<3)))
    return "Mismatch · "+label(result.reason)+(result.index===null?"":" · decision "+(result.index+1))
      +(result.alternative?" · "+result.alternative:"")+(result.step===null?"":" · step "+(result.step+1));
  throw new Error();
}

function Trace({name,row}:{name:string;row:Decision}) {
  return <article><h3>{name} · {label(row.effect)}</h3>
    {modes.map(mode=>{
      const path=row.executions[mode];
      return <section key={mode}>
        <strong>{{market:"Market midpoint",spot:"Spot blend",removed:"Without spot"}[mode]}</strong>
        {path.skip ? <p>Skipped · {label(path.skip)}</p> : <ol>{path.sequence.map((s,i)=><li key={i}>
          {label(s.status)} · Cash {s.cash} · Fees {s.fees} · Payout {s.payout}
          {s.fills.map((f,j)=><p key={j}>{label(f.side)} · {f.quantity} at {f.price} · Fee {f.fee}</p>)}
        </li>)}</ol>}
      </section>;
    })}
    <details><summary>Decision SHA-256</summary>{row.decision_sha256}</details>
  </article>;
}

function download(raw:string) {
  const href=URL.createObjectURL(new Blob([raw],{type:"application/json"}));
  const link=document.createElement("a");
  link.href=href; link.download="btc-study.json"; link.click();
  setTimeout(()=>URL.revokeObjectURL(href),1000);
}

async function request(action:Action,draft?:Blob,cases?:File,index?:number,source?:JointInput) {
  if ([draft,cases].some(file=>file && (!file.size || file.size>64*1024*1024))) throw new Error();
  const joint=source && {revision_id:source.revision_id,receipt_sha256:source.receipt_sha256};
  const header=JSON.stringify({draft_size:draft?.size??0,index,joint})+"\n";
  const response=await fetch("/api/v1/prediction-study/"+action,{
    method:"POST",credentials:"same-origin",cache:"no-store",redirect:"error",
    headers:{"X-Krellbot-CSRF":getCsrf()},
    body:new Blob([header,draft??"",cases??""],{type:"application/octet-stream"}),
  });
  if (!response.ok) throw new Error();
  return response.json();
}

export function StudyPanel({joint}:{joint?:JointInput}={}) {
  const [selectedCases,setCases]=useState<File>();
  const cases=joint?.inputs??selectedCases;
  const [file,setFile]=useState<File>();
  const [selection,resetFile]=useState(0);
  const [draft,setDraft]=useState<Draft>();
  const [summary,setSummary]=useState<Summary>();
  const [index,setIndex]=useState(0);
  const [report,setReport]=useState<{note:string;pair?:[Decision,Decision]}>();
  const [error,setError]=useState(false);
  const [busy,setBusy]=useState(false);
  const pending=useRef(false);
  function clear(reset:boolean){
    setReport(undefined); setSummary(undefined); setError(false);
    if(reset){setDraft(undefined);setIndex(0);}
  }
  async function run(action:Action){
    if(pending.current) return;
    pending.current=true;setBusy(true);
    const create=action==="export";
    clear(create || action==="inspect");
    try{
      if(action==="compare"){
        const result:Summary=await request("compare",undefined,cases,undefined,joint);
        if(!validSummary(result) || (joint && (result.study_sha256!==joint.study_sha256 || result.decisions.length!==1))) throw new Error();
        setSummary(result);
      }else if(create || action==="inspect"){
        const info=await request(action,create?undefined:file,create?cases:undefined,undefined,create?joint:undefined);
        checkDraft(info,create);
        if(create){
          if(joint && (info.study_sha256!==joint.study_sha256 || info.count!==1)) throw new Error();
          setFile(undefined);resetFile(n=>n+1);
        }
        setDraft(info);
      }else if(draft){
        const selected=action==="rerun"?index:undefined;
        const raw=draft.document?new Blob([draft.document]):file;
        const result:Outcome=await request(action,raw,cases,selected,joint);
        if(joint && result.status==="verified" && (result.study_sha256!==joint.study_sha256 || draft.count!==1))
          throw new Error();
        const note=explain(result,draft,selected);
        if(selected!==undefined && (result.actual || result.draft || result.status==="decision_reproduced")){
          if(!result.actual || !result.draft || result.index!==selected ||
            !valid(result.actual,draft.inputs[selected]) || !valid(result.draft,draft.inputs[selected])) throw new Error();
          if(result.status==="decision_reproduced" && result.actual.decision_sha256!==result.draft.decision_sha256)
            throw new Error();
          setReport({note,pair:[result.draft,result.actual]});
        }else setReport({note});
        if(result.index!==null && integer(Number(result.index))) setIndex(Number(result.index));
      }
    }catch{setError(true);}
    finally{pending.current=false;setBusy(false);}
  }

  return <details className="market-panel" data-testid={joint?"joint-study":"btc-study"}>
    <summary>{joint?"Study this joint decision":"Frozen BTC studies"}</summary>
    <div className="market-arm" aria-busy={busy}>
      {joint ? <p>Use the saved joint revision and selected spot and event inputs.
        Compare the midpoint, spot blend and prior. You can also verify a received one-decision study
        against this replay. Each check requires the same local receipt.</p> : <>
        <p>Compare the market midpoint, an uncalibrated BTC spot blend and the original forecast.
          Choose a local array of cases to create a study, or inspect a detached draft first.
          Each file can use up to 64 MiB.</p>
        <label>Local study cases JSON<input type="file" accept=".json" disabled={busy} onChange={e=>{
          clear(Boolean(draft?.document));setCases(e.currentTarget.files?.[0]);
        }} /></label>
      </>}
      <div className="market-controls">
        <button type="button" disabled={busy||!cases} onClick={()=>void run("compare")}>Compare local cases</button>
        <button type="button" disabled={busy||!cases} onClick={()=>void run("export")}>Create study draft</button>
      </div>
      {summary && <StudySummary result={summary}/>}
      <label>Study evidence JSON<input key={selection} type="file" accept=".json" disabled={busy} onChange={e=>{
        clear(true);setFile(e.currentTarget.files?.[0]);
      }} /></label>
      <button type="button" disabled={busy||!file} onClick={()=>void run("inspect")}>Inspect study draft</button>
      {draft && <>
        <h3>{draft.document?"Created locally":"Unverified draft"} · {count(draft.count,"decision")}</h3>
        <p>Study SHA-256 · {draft.study_sha256}</p>
        {draft.document && <>
          <p className="market-caution">The file contains timestamps and simulated amounts. Keep original cases private.</p>
          <button type="button" onClick={()=>download(draft.document!)}>Download study</button>
        </>}
        {!joint && <p>Use the original cases in their recorded order. A single decision cannot verify aggregate scores.</p>}
        <button type="button" disabled={busy||!cases} onClick={()=>void run("verify")}>Verify full study</button>
        <label>Study decision<select disabled={busy} value={index} onChange={e=>{
          clear(false);setIndex(Number(e.currentTarget.value));
        }}>
          {draft.inputs.map((id,i)=><option key={i} value={i}>{i+1} · {id.slice(0,12)}</option>)}
        </select></label>
        <button type="button" disabled={busy||!cases} onClick={()=>void run("rerun")}>Replay selected decision</button>
      </>}
      {busy && <p role="status">Checking local evidence…</p>}
      {error && <p role="alert">Study unavailable. Check the files, their size and local holdout protections.</p>}
      {report && <p role="status">{report.note}</p>}
      {report?.pair && <div className="market-summary">
        <Trace name="Draft" row={report.pair[0]} /><Trace name="Local replay" row={report.pair[1]} />
      </div>}
    </div>
  </details>;
}
