import {useEffect, useRef, useState} from "react";
import {getCsrf} from "../../session";
import {PROVIDERS, type Provider} from "./client";
import {RecordingPreview, validatePreview, type Preview} from "./RecordingPreview";
import {MAX_IMPORT_BYTES} from "./replayRequest";

type Key = {provider:Provider; market_id:string};
type Range = {first_sequence:number; last_sequence:number};
type Reviewed = Preview & Range & {
  latest_sequence:number; rules_sha256:string; native_sha256:string|null;
  boundary:"archive_start"|"capture_gap"|"terms_changed"|"recent_limit"|"selected";
};
const reasons = {
  archive_start:"start of archive", capture_gap:"earlier gap", terms_changed:"earlier terms or instrument changed",
  recent_limit:"latest 100", selected:"selected range",
};
const url = "/api/v1/prediction-watchlist/";
const digest = (v:unknown) => typeof v==="string" && /^[a-f0-9]{64}$/.test(v);
const count = (v:number) => Number.isSafeInteger(v) && v>=0;
const time = (v:number) => new Date(v).toISOString();

async function local(path:string,signal:AbortSignal,body?:object) {
  const response = await fetch(url+path,{
    credentials:"same-origin",redirect:"error",cache:"no-store",signal,
    ...(body && {method:"POST", headers:{"Content-Type":"application/json","X-Krellbot-CSRF":getCsrf()},
      body:JSON.stringify(body)}),
  });
  if(!response.ok) throw new Error();
  return response;
}

function useAction() {
  const active=useRef<AbortController|null>(null);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  useEffect(()=>()=>active.current?.abort(),[]);
  async function act(message:string, work:(signal:AbortSignal)=>Promise<void>) {
    if(active.current) return;
    const request=new AbortController();
    active.current=request;
    setBusy(true);
    setError("");
    try { await work(request.signal); }
    catch { if(!request.signal.aborted) setError(message); }
    finally {
      active.current=null;
      if(!request.signal.aborted) setBusy(false);
    }
  }
  return {act,busy,error,clear:()=>setError("")};
}

export function WatchCapture({coverage}:{coverage:Record<Provider,number>}) {
  const {busy,error,act}=useAction();
  const [result,setResult]=useState("");
  function capture(provider:Provider) {
    void act("Capture unavailable. Check local coverage before retrying.",async signal=>{
      setResult("");
      const response=await local("capture",signal,{[provider]:5});
      const {attempts,captured,gaps,backlog}=await response.json();
      const n=attempts[provider], due=backlog[provider];
      if(![n,captured,gaps,due].every(count) || n>5 || captured>n || gaps>n || captured+gaps<n) throw new Error();
      setResult(PROVIDERS[provider]+" · "+n+" attempted · "+captured+" captured · gaps "+gaps+" · "+due+" still due");
    });
  }
  return <>
    <p className="market-note">Each capture checks up to five due watches on one venue. Each check can make
      several public requests. Wait at least 15 seconds for the next observation. Saved paper runs stay unchanged.</p>
    <div className="market-controls">
      {(["kalshi","polymarket"] as const).filter(p=>coverage[p]>0).map(p=>
        <button type="button" key={p} disabled={busy} onClick={()=>capture(p)}>Capture due {PROVIDERS[p]} watches</button>)}
    </div>
    {(busy || result) && <p role="status">{busy?"Checking due contracts…":result}</p>}
    {error && <p role="alert">{error}</p>}
  </>;
}

function checked(data:Reviewed,key:Key,range?:Range) {
  validatePreview(data,key);
  const {first_sequence:a,last_sequence:b,latest_sequence:last,observation_count:n,boundary}=data;
  if(![a,b,last,data.bytes].every(v=>count(v)&&v>0) || data.bytes>MAX_IMPORT_BYTES || b-a+1!==n || b>last
      || typeof boundary!=="string" || !Object.hasOwn(reasons,boundary) || data.gaps_over_60s || data.last_ms-data.first_ms>29999*(n-1)
      || !digest(data.rules_sha256) || (key.provider==="polymarket"?!digest(data.native_sha256):data.native_sha256!==null)
      || (range ? boundary!=="selected" || a!==range.first_sequence || b!==range.last_sequence :
        boundary==="selected" || b!==last || n>100 || (boundary==="archive_start" && a!==1)
        || (boundary==="recent_limit" && n!==100))) throw new Error();
  return data;
}

async function coverage(signal:AbortSignal,key:Key) {
  const {items}=await (await local("capture",signal)).json();
  const {latest}=items.find((row:Key)=>row.provider===key.provider && row.market_id===key.market_id);
  if(latest===null) return "No observations yet. Capture this venue in the watchlist.";
  const {sequence,observed_ms,next_due_ms,gap}=latest;
  if(![sequence,observed_ms,next_due_ms].every(count) || !sequence || next_due_ms<observed_ms
    || ![null,"read_failed","missed_interval"].includes(gap)) throw new Error();
  return "Sequence "+sequence+" · "+(gap?gap.replaceAll("_"," "):"captured")+" · "+time(observed_ms)+" · due "+time(next_due_ms);
}

export function WatchRecording({provider,market_id,onUse}:Key & {onUse?:(file:File,meta:Preview)=>void}) {
  const [start,setStart]=useState("");
  const [end,setEnd]=useState("");
  const [info,setInfo]=useState("");
  const [meta,setMeta]=useState<Reviewed>();
  const {act,busy,error,clear}=useAction();
  const key={provider,market_id};

  function review() {
    void act("Range unavailable. Check coverage and choose consecutive observations with the same terms. Hidden test outcomes stay locked.",async signal=>{
      setMeta(undefined);
      let range:Range|undefined;
      if(start || end) {
        const a=Number(start), b=Number(end);
        if(![start,end].every(v=>/^[1-9][0-9]*$/.test(v)) || ![a,b].every(count) || a>b || b-a>=10000) throw new Error();
        range={first_sequence:a,last_sequence:b};
      }
      const response=await local("recording",signal,{...key,...range});
      setMeta(checked(await response.json(),key,range));
    });
  }

  function transfer(reviewed:Reviewed,use:boolean) {
    void act("Could not verify this recording. Review the range again.",async signal=>{
      const {first_sequence,last_sequence,sha256}=reviewed;
      const response=await local("recording",signal,{...key,first_sequence,last_sequence,sha256});
      if(response.headers.get("X-Recording-SHA256")!==sha256) throw new Error();
      const blob=await response.blob();
      if(blob.size!==reviewed.bytes || signal.aborted) throw new Error();
      const hash=await crypto.subtle.digest("SHA-256",await blob.arrayBuffer());
      const received=Array.from(new Uint8Array(hash),byte=>byte.toString(16).padStart(2,"0")).join("");
      if(signal.aborted || received!==sha256) throw new Error();
      const name=provider+"-watch.json";
      if(use) { onUse?.(new File([blob],name,{type:"application/json"}),reviewed); return; }
      const link=document.createElement("a");
      link.href=URL.createObjectURL(blob);
      link.download=name;
      link.click();
      window.setTimeout(()=>URL.revokeObjectURL(link.href),1000);
    });
  }

  return <details style={{gridColumn:"1 / -1",minWidth:0,overflowWrap:"anywhere"}}>
    <summary>Watched recording</summary>
    <p className="market-note">Local archive · {PROVIDERS[provider]} · {market_id}. Save a watch first.
      Leave both fields blank for up to 100 consecutive observations ending at the latest attempt.
      To inspect up to 10,000, enter both sequence numbers. After a failed read, end before the gap.</p>
    <button type="button" disabled={busy} onClick={()=>void act("Coverage unknown.",async signal=>{
      setInfo(""); setInfo(await coverage(signal,key));
    })}>Check local coverage</button>
    {info && <p role="status">{info}</p>}
    <div className="market-controls market-recording">
      <label className="market-field">First sequence<input disabled={busy} inputMode="numeric" maxLength={16}
        value={start} onChange={e=>{setStart(e.target.value);clear();setMeta(undefined);}}/></label>
      <label className="market-field">Last sequence<input disabled={busy} inputMode="numeric" maxLength={16}
        value={end} onChange={e=>{setEnd(e.target.value);clear();setMeta(undefined);}}/></label>
      <button type="button" disabled={busy} onClick={review}>Review range</button>
    </div>
    {busy && <p role="status">Checking the local archive…</p>}
    {error && <p role="alert">{error}</p>}
    {meta && <>
      <p>Sequences {meta.first_sequence}–{meta.last_sequence} · {reasons[meta.boundary]} · latest at review {meta.latest_sequence}</p>
      <RecordingPreview data={meta}/>
      <p>Contract revision SHA-256 · <code>{meta.rules_sha256}</code></p>
      {meta.native_sha256 && <p>Condition and tokens SHA-256 · <code>{meta.native_sha256}</code></p>}
      <p className="market-note">Transport per observation is unknown. Keep the digest separately. Check redistribution rights
        before sharing. {meta.observation_count===1 && "Replay needs a second observation."}</p>
      <div className="market-controls">
        <button type="button" disabled={busy} onClick={()=>transfer(meta,false)}>Download recording</button>
        {onUse && meta.observation_count>=2 &&
          <button type="button" disabled={busy} onClick={()=>transfer(meta,true)}>Use in replay</button>}
      </div>
    </>}
  </details>;
}
