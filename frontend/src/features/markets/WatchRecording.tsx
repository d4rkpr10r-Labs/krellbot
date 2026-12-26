import {useEffect, useLayoutEffect, useRef, useState, type RefObject} from "react";
import {getCsrf} from "../../session";
import {PROVIDERS, type Provider} from "./client";
import {RecordingPreview, validatePreview, type Preview} from "./RecordingPreview";
import {MAX_IMPORT_BYTES} from "./replayRequest";
import {blobSha256} from "./sha256";

type Key = {provider:Provider; market_id:string};
type Range = {first_sequence:number; last_sequence:number};
type Reviewed = Preview & Range & {
  latest_sequence:number; rules_sha256:string; native_sha256:string|null; boundary:keyof typeof starts;
};
// Where a reviewed range starts, and why.
const starts = {
  archive_start:"from the first archived observation", recent_limit:"the latest 100 observations",
  capture_gap:"starts after a gap or a failed read", terms_changed:"starts after the contract terms or source changed",
  observation_refused:"starts after an observation that replay refuses", selected:"the range you entered",
};
const base = "/api/v1/prediction-watchlist/";
const LAST = 2 ** 53 - 1;
const digest = (v:unknown):v is string => typeof v==="string" && /^[a-f0-9]{64}$/.test(v);
const count = (v:unknown):v is number => Number.isSafeInteger(v) && (v as number)>=0;
const time = (v:number) => new Date(v).toISOString();
const plural = (n:number, word:string) => n+" "+word+(n===1?"":"s");
const size = (n:number) => n<1024 ? plural(n, "byte") : n<1024*1024 ? (n/1024).toFixed(1)+" KiB" : (n/1024/1024).toFixed(2)+" MiB";
const isObject = (v:unknown):v is Record<string,unknown> => typeof v==="object" && v!==null && !Array.isArray(v);

/** A refusal or failure, in fixed plain words. The text of the server's answer or of a browser error never shows. */
class Refused extends Error {}
const SESSION_ENDED = "This page's session has ended. Reload the page, then try again.";
const UNREACHABLE = "The workstation did not answer. Check that it is running, then try again.";
const UNKNOWN = "The workstation gave an answer this page does not recognise, so what happened is unknown. Check local coverage, then try again.";
const UNREADABLE = "The workstation's answer could not be checked, so nothing from it is shown. Review the range again.";
const CUT_SHORT = "The download ended before the whole file arrived, so nothing was saved or replayed. Review the range again.";
const MISMATCH = "The bytes received do not match the reviewed SHA-256, so nothing was saved or replayed. Review the range again.";
const WITHOUT = ", so nothing was exported. Choose a range that leaves it out.";
// Every code the capture and recording routes answer, and the next step for each.
const WORDS:Record<string,string> = {
  invalid_request:"Enter whole sequence numbers from 1, the last at or after the first and at most 10,000 observations. Leave both blank for the latest range.",
  payload_too_large:"The request was too large to send. Reload the page, then try again.",
  watch_not_found:"This market is not on the watchlist. Watch it under Markets and capture its venue, then review it.",
  watchlist_unreadable:"The saved watchlist could not be read. Reopen the watchlist to check what was saved.",
  observations_not_found:"No observation of this market is archived yet. Capture its venue from the watchlist, then review it.",
  forecast_withheld:"The frozen forecast evaluation withholds this market until its test set is revealed, so nothing was exported. Choose another market, or reveal the test set under Forecast evaluation once fitting is finished.",
  forecasts_unavailable:"The local forecast records could not be read, so nothing was exported. Open Forecast evaluation to check them, then try again.",
  capture_gap:"The range includes a missing, failed or late observation, so nothing was exported. Enter sequence numbers inside one unbroken run. If the latest capture failed, end the range before it.",
  terms_changed:"The contract terms or the data source changed within the range, so nothing was exported. Choose a range on one side of the change.",
  observation_unverifiable:"An archived observation is damaged or was changed outside Krellbot"+WITHOUT,
  observation_refused:"Replay refuses an archived observation in this range"+WITHOUT,
  private_content:"An archived observation holds text that looks like a password, key or local path"+WITHOUT,
  // The route's own words: the archive changed between the review and the download.
  recording_changed:"The range no longer matches its recording SHA-256. Check it again.",
  recording_too_large:"The range is larger than a replay import accepts. Choose fewer observations.",
  export_busy:"Another recording review or download is still running. Wait for it to end, then try again.",
  export_stopped:"The check stopped because its request ended. Try again.",
  capture_busy:"A capture pass is using the local archive. Try again in a few seconds.",
  capture_interrupted:"The local archive has an unfinished write. Capture the venue once to clear it, then try again.",
  capture_unavailable:"The local capture archive could not be read. If a capture stopped part way, capture its venue once to clear the unfinished write, then try again. Otherwise try again shortly.",
  storage_error:"The workstation has no temporary storage for this file. Free some disk space, then try again.",
  workstation_stopping:"The workstation is stopping. Start it again, then try again.",
  prediction_offline:"Capture needs public provider data. Offline sample mode is on, so nothing was captured.",
  invalid_capture_budget:"The workstation refused this capture budget, so nothing was captured. Reload the page, then try again.",
  invalid_capture_request:"The workstation refused this coverage request. Reload the page, then try again.",
};

function refusal(status:number, data:unknown) {
  const error = isObject(data) && isObject(data.error) ? data.error : {};
  const code = typeof error.code==="string" ? error.code : isObject(data) && typeof data.code==="string" ? data.code : "";
  // Only Tailscale answers 401: it no longer knows this login, as after a restart.
  if(status===401) return "This page's session has ended. Reload the page and log in again.";
  if(status===403 && code==="remote_read_only") return "Tailscale sessions are read-only. Change this in Settings from a local session on this computer.";
  if(status===403 && code!=="prediction_offline") return SESSION_ENDED;
  return Object.hasOwn(WORDS, code) ? WORDS[code] : UNKNOWN;
}

async function local(path:string, signal:AbortSignal, body?:object) {
  let response:Response;
  try {
    response = await fetch(base+path, {
      credentials:"same-origin", redirect:"error", cache:"no-store", signal,
      ...(body && {method:"POST", headers:{"Content-Type":"application/json", "X-Krellbot-CSRF":getCsrf()},
        body:JSON.stringify(body)}),
    });
  } catch(cause) {
    if(signal.aborted) throw cause;
    throw new Refused(UNREACHABLE);
  }
  if(!response.ok) throw new Refused(refusal(response.status, await response.json().catch(()=>null)));
  return response;
}

async function answer(response:Response, signal:AbortSignal, failure:string) {
  try { return await response.json() as unknown; }
  catch(cause) { if(signal.aborted) throw cause; throw new Refused(failure); }
}

/** One request at a time. A late answer is dropped. A pressed button is disabled while its request runs, so focus
 * can fall to the page: it then moves to the answer, or back to the button, or to `fallback` once the button is gone. */
function useAction(fallback?:RefObject<HTMLElement|null>) {
  const active = useRef<AbortController|null>(null);
  const pressed = useRef<HTMLElement|null>(null);
  const next = useRef<(()=>HTMLElement|null)|null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(()=>()=>active.current?.abort(), []);
  useLayoutEffect(()=>{
    const from = pressed.current;
    if(busy || !from) return;
    pressed.current = null;
    const target = next.current?.() ?? (from.isConnected ? from : fallback?.current ?? null);
    next.current = null;
    const at = document.activeElement;
    if(target?.isConnected && target!==at && (at===null || at===document.body || at===from)) target.focus();
  }, [busy, fallback]);
  async function act(work:(signal:AbortSignal)=>Promise<void>, then?:()=>HTMLElement|null) {
    if(active.current) return;
    const request = new AbortController();
    active.current = request;
    pressed.current = document.activeElement instanceof HTMLButtonElement ? document.activeElement : null;
    next.current = null;
    setBusy(true);
    setError("");
    try {
      await work(request.signal);
      next.current = then ?? null;
    } catch(cause) {
      if(!request.signal.aborted) setError(cause instanceof Refused ? cause.message : UNKNOWN);
    } finally {
      active.current = null;
      if(!request.signal.aborted) setBusy(false);
    }
  }
  return {act, busy, error, clear:()=>setError("")};
}

export function WatchCapture({coverage}:{coverage:Record<Provider,number>}) {
  const {busy, error, act} = useAction();
  const [result, setResult] = useState("");
  function capture(provider:Provider) {
    void act(async signal=>{
      setResult("");
      const data = await answer(await local("capture", signal, {[provider]:5}), signal, UNKNOWN);
      const other = provider==="kalshi" ? "polymarket" : "kalshi";
      if(!isObject(data) || !isObject(data.attempts) || !isObject(data.backlog)) throw new Refused(UNKNOWN);
      const n = data.attempts[provider], due = data.backlog[provider], {captured, gaps} = data;
      if(!count(n) || !count(due) || !count(captured) || !count(gaps) || n>5 || captured>n || gaps>n
        || data.attempts[other]!==0) throw new Refused(UNKNOWN);
      if(signal.aborted) return;
      setResult(PROVIDERS[provider]+" · "+(n ? n+" checked · "+captured+" captured · "+plural(gaps, "gap")+" recorded"
        : "no watch was due")+" · "+due+" still due");
    });
  }
  return <>
    <p className="market-note">Capture checks up to five due watches on one venue, once. A Kalshi check can make up to
      14 public requests and a Polymarket check up to 5. A watch is due again 15 seconds after its last check. Saving or
      reviewing a watch never captures, and paper runs stay unchanged.</p>
    <div className="market-controls">
      {(["kalshi","polymarket"] as const).filter(p=>coverage[p]>0).map(p=>
        <button type="button" key={p} disabled={busy} onClick={()=>capture(p)}>Capture due {PROVIDERS[p]} watches</button>)}
    </div>
    {(busy || result) && <p role="status">{busy ? "Checking due watches…" : result}</p>}
    {error && <p role="alert">{error}</p>}
  </>;
}

/** The review exactly as asked: the watch, an unbroken range, and the replay checks the file preview makes. */
function checked(data:unknown, key:Key, range?:Range):Reviewed {
  try {
    if(!isObject(data)) throw new Error();
    const reviewed = validatePreview(data as Preview, key) as Reviewed;
    const {first_sequence:a, last_sequence:b, latest_sequence:last, observation_count:n, boundary} = reviewed;
    if(![a,b,last,reviewed.bytes].every(v=>count(v) && v>0 && v<=LAST) || reviewed.bytes>MAX_IMPORT_BYTES
      || b-a+1!==n || b>last || typeof boundary!=="string" || !Object.hasOwn(starts, boundary) || reviewed.gaps_over_60s
      || reviewed.last_ms-reviewed.first_ms>29999*(n-1) || !digest(reviewed.rules_sha256)
      || (key.provider==="polymarket" ? !digest(reviewed.native_sha256) : reviewed.native_sha256!==null)
      || (range ? boundary!=="selected" || a!==range.first_sequence || b!==range.last_sequence
        : boundary==="selected" || b!==last || n>100 || (boundary==="archive_start" && a!==1)
          || (boundary==="recent_limit" && n!==100))) throw new Error();
    return reviewed;
  } catch {
    throw new Refused(UNREADABLE);
  }
}

async function coverage(signal:AbortSignal, key:Key) {
  const data = await answer(await local("capture", signal), signal, UNKNOWN);
  const items = isObject(data) && Array.isArray(data.items) ? data.items as unknown[] : null;
  if(!items) throw new Refused(UNKNOWN);
  const row = items.find(item=>isObject(item) && item.provider===key.provider && item.market_id===key.market_id);
  if(!isObject(row)) return "This market is not on the watchlist. Watch it under Markets to check its coverage.";
  if(row.latest===null) return "No capture of this market is archived in this home, so its coverage is unknown. Capture its venue to start.";
  const latest = isObject(row.latest) ? row.latest : {};
  const {sequence, observed_ms, next_due_ms, gap, verified} = latest;
  if(!count(sequence) || !sequence || !count(observed_ms) || !count(next_due_ms) || next_due_ms<observed_ms
    || ![null,"read_failed","missed_interval"].includes(gap as string|null)
    || ![undefined,true,false].includes(verified as boolean|undefined) || (gap==="read_failed" && verified===true))
    throw new Refused(UNKNOWN);
  // A stored observation that is not verifiably this market's own never shows as captured (ADR 1172).
  const state = gap==="read_failed" ? "the read failed" : verified===false ? "the recorded evidence could not be verified"
    : gap==="missed_interval" ? "captured late, after a missed interval" : "captured";
  return "Latest sequence "+sequence+" · "+state+" · "+time(observed_ms)+" · next due "+time(next_due_ms);
}

/** `title` names a watchlist row's controls for a screen reader, so each row's are told apart. */
export function WatchRecording({provider, market_id, title, onUse}:Key & {
  title?:string; onUse?:(file:File, meta:Preview)=>void;
}) {
  const [open, setOpen] = useState(false);
  const [doing, setDoing] = useState("");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [info, setInfo] = useState("");
  const [done, setDone] = useState("");
  const [meta, setMeta] = useState<Reviewed>();
  const summary = useRef<HTMLElement>(null);
  const again = useRef<HTMLButtonElement>(null);
  const {act, busy, error, clear} = useAction(again);
  const key = {provider, market_id};

  function edit(set:(value:string)=>void, value:string) {
    // A changed range forgets the last answer, so nothing shown belongs to another range.
    set(value);
    clear();
    setMeta(undefined);
    setDone("");
  }

  function check() {
    setDoing("Checking the local archive…");
    void act(async signal=>{
      setInfo("");
      const text = await coverage(signal, key);
      if(!signal.aborted) setInfo(text);
    });
  }

  function review() {
    setDoing("Checking the local archive…");
    void act(async signal=>{
      setMeta(undefined);
      setDone("");
      let range:Range|undefined;
      if(start || end) {
        const a = Number(start), b = Number(end);
        if(![start,end].every(v=>/^[1-9][0-9]*$/.test(v)) || b>LAST || a>b || b-a>=10000) throw new Refused(WORDS.invalid_request);
        range = {first_sequence:a, last_sequence:b};
      }
      const response = await local("recording", signal, {...key, ...range});
      const reviewed = checked(await answer(response, signal, UNREADABLE), key, range);
      if(!signal.aborted) setMeta(reviewed);
    }, ()=>summary.current);
  }

  function transfer(reviewed:Reviewed, use:boolean) {
    setDoing("Receiving the recording and checking its SHA-256…");
    void act(async signal=>{
      setDone("");
      try {
        const {first_sequence, last_sequence, sha256, bytes} = reviewed;
        const response = await local("recording", signal, {...key, first_sequence, last_sequence, sha256});
        if(response.headers.get("X-Recording-SHA256")!==sha256) throw new Refused(MISMATCH);
        let blob:Blob;
        try { blob = await response.blob(); }
        catch(cause) { if(signal.aborted) throw cause; throw new Refused(CUT_SHORT); }
        if(blob.size!==bytes) throw new Refused(blob.size<bytes ? CUT_SHORT : MISMATCH);
        // The bytes themselves, not the header, must carry the reviewed digest.
        if(await blobSha256(blob, signal)!==sha256) throw new Refused(MISMATCH);
        const name = [provider, market_id.replace(/[^A-Za-z0-9._-]/g, "-"), first_sequence, last_sequence].join("-")+".json";
        if(use) { onUse?.(new File([blob], name, {type:"application/json"}), reviewed); return; }
        const link = document.createElement("a");
        const url = URL.createObjectURL(blob);
        link.href = url;
        link.download = name;
        try { link.click(); } finally { window.setTimeout(()=>URL.revokeObjectURL(url), 1000); }
        setDone("Downloaded "+name+" · its bytes match the reviewed SHA-256.");
      } catch(cause) {
        // Whatever failed, the next download starts from a fresh review.
        if(!signal.aborted) setMeta(undefined);
        throw cause;
      }
    });
  }

  const named = title && <>{" "}<span className="market-watch-name">for {title}</span></>;
  return <details className="market-watch-recording" onToggle={e=>setOpen(e.currentTarget.open)}>
    <summary>Watched recording{named}</summary>
    {open && <>
      <p className="market-note">Reads only this computer's capture archive for {PROVIDERS[provider]} · {market_id}.
        Nothing is captured or sent to a venue. Leave both fields blank to review up to the latest 100 unbroken
        observations, or enter the first and last sequence numbers of up to 10,000.</p>
      <button type="button" disabled={busy} onClick={check}>Check local coverage{named}</button>
      {info && <p role="status">{info}</p>}
      <div className="market-controls market-recording">
        <label className="market-field">First sequence{named}<input disabled={busy} inputMode="numeric" maxLength={16}
          autoComplete="off" value={start} onChange={e=>edit(setStart, e.target.value)}/></label>
        <label className="market-field">Last sequence{named}<input disabled={busy} inputMode="numeric" maxLength={16}
          autoComplete="off" value={end} onChange={e=>edit(setEnd, e.target.value)}/></label>
        <button type="button" ref={again} disabled={busy} onClick={review}>Review range{named}</button>
      </div>
      {busy && <p role="status">{doing}</p>}
      {error && <p role="alert">{error}</p>}
      {done && <p role="status">{done}</p>}
      {meta && <>
        <p>Sequences {meta.first_sequence}–{meta.last_sequence} · {starts[meta.boundary]} · latest at
          review {meta.latest_sequence}</p>
        <RecordingPreview ref={summary} data={meta}/>
        <p>Contract terms SHA-256 · <code>{meta.rules_sha256}</code></p>
        {meta.native_sha256 && <p>Condition and outcome tokens SHA-256 · <code>{meta.native_sha256}</code></p>}
        <p className="market-note">The file is {size(meta.bytes)}, within the replay import limit of 256 MiB less 64 KiB.
          Your browser holds it while it checks the SHA-256{onUse ? " and while a replay runs" : ""}. The network transport
          of each observation is unknown. Check the venue's redistribution rules before sharing the file.</p>
        {onUse && <p className="market-note">A replay is a paper simulation on these recorded prices, with a separate
          simulated balance. It is not market performance. 10,000 observations can take about half an hour.</p>}
        {meta.observation_count===1 && <p className="market-note">Replay needs at least two observations. Capture again,
          then review a longer range.</p>}
        <div className="market-controls">
          <button type="button" disabled={busy} onClick={()=>transfer(meta, false)}>Download recording{named}</button>
          {onUse && meta.observation_count>=2 &&
            <button type="button" disabled={busy} onClick={()=>transfer(meta, true)}>Use in paper replay</button>}
        </div>
      </>}
    </>}
  </details>;
}
