import {useEffect, useLayoutEffect, useRef, useState} from "react";
import {getCsrf} from "../../session";
import {plainTime} from "../../components/format/timeFormat";
import {PROVIDERS, type Provider} from "./client";

const PATH = "/api/v1/prediction-watchlist/observation-pass";
/** The terminal observation worker's pace: the next pass starts a second after the last one ends. */
export const PASS_GAP_MS = 1000;
const VENUES = ["kalshi", "polymarket"] as const;

type Pass = {at:number; checked:number; captured:number; gaps:number; due:number; paused:Provider[]};
/** Why passes stopped: Stop was pressed, the page was hidden, or a pass was refused or could not be read. */
type Ended = "" | "stopped" | "hidden" | "failed";

/** A refusal or failure, in fixed plain words. The text of the server's answer or of a browser error never shows. */
class Refused extends Error {}
const AGAIN = "Reload the page, then start it again.";
const SESSION_ENDED = "This page's session has ended, so continuous capture stopped. "+AGAIN;
const UNREACHABLE = "The workstation did not answer, so continuous capture stopped. Check that it is running, then start it again.";
const UNKNOWN = "The workstation gave an answer this page does not recognise, so continuous capture stopped and what the last pass did is unknown. Check local coverage, then start it again.";
const REFUSED = "The workstation refused this pass, so continuous capture stopped. "+AGAIN;
// Every code the pass route answers, and the next step for each.
const WORDS:Record<string,string> = {
  terminal_worker_active:"The terminal observation worker is already capturing in this home, so there is nothing to start here. Continuous capture stopped, and can start again once that worker exits.",
  observation_pass_running:"A continuous capture pass is still running in this home, from another tab or from this page before it was left or reloaded. Continuous capture stopped here. Use the other tab, or start it again once that pass ends.",
  capture_busy:"Another capture is running in this home, such as a Capture due button, a discovery scan or a terminal observation worker from an earlier version. Continuous capture stopped here. Start it again once that one is done.",
  watchlist_unreadable:"The saved watchlist could not be read, so continuous capture stopped. Reopen the watchlist to check what was saved.",
  prediction_offline:"Capture needs public provider data. Offline sample mode is on, so continuous capture stopped and nothing was captured.",
  capture_unavailable:"The local capture archive could not be read or written, so continuous capture stopped. If a capture stopped part way, the next pass clears its unfinished write. Start it again shortly.",
  workstation_stopping:"The workstation is stopping, so continuous capture stopped. Start the workstation again, then start capture again.",
  invalid_request:REFUSED,
  payload_too_large:REFUSED,
};

const isObject = (v:unknown):v is Record<string,unknown> => typeof v==="object" && v!==null && !Array.isArray(v);
const count = (v:unknown):v is number => Number.isSafeInteger(v) && (v as number)>=0;
const plural = (n:number, word:string) => n+" "+word+(n===1?"":"s");
const clock = (ms:number) => plainTime(ms, {seconds:true}).clock;

function refusal(status:number, data:unknown) {
  const error = isObject(data) && isObject(data.error) ? data.error : {};
  const code = typeof error.code==="string" ? error.code : isObject(data) && typeof data.code==="string" ? data.code : "";
  // Only Tailscale answers 401: it no longer knows this login, as after a restart.
  if(status===401) return "This page's session has ended, so continuous capture stopped. Reload the page and log in again.";
  if(status===403 && code==="remote_read_only") return "Tailscale sessions are read-only, so continuous capture cannot run here. Start it from a local session on this computer.";
  if(status===403 && code!=="prediction_offline") return SESSION_ENDED;
  return Object.hasOwn(WORDS, code) ? WORDS[code] : UNKNOWN;
}

/** What one pass did, only when the answer is whole and consistent. A paused venue is asked nothing. */
function checked(data:unknown):Omit<Pass, "at"> {
  if(!isObject(data) || !isObject(data.attempts) || !isObject(data.backlog) || !Array.isArray(data.paused)) throw new Refused(UNKNOWN);
  const {attempts, backlog, captured, gaps, paused} = data;
  if(!VENUES.every(p=>count(attempts[p]) && count(backlog[p])) || !count(captured) || !count(gaps)) throw new Refused(UNKNOWN);
  const tried = (attempts.kalshi as number)+(attempts.polymarket as number);
  const venues = paused.filter((p):p is Provider=>VENUES.some(v=>v===p) && attempts[p as Provider]===0);
  if(captured>tried || gaps>tried || venues.length!==paused.length || new Set(venues).size!==venues.length) throw new Refused(UNKNOWN);
  return {checked:tried, captured, gaps, due:(backlog.kalshi as number)+(backlog.polymarket as number), paused:venues};
}

async function onePass(signal:AbortSignal) {
  let response:Response;
  try {
    response = await fetch(PATH, {
      method:"POST", credentials:"same-origin", redirect:"error", cache:"no-store", signal,
      headers:{"Content-Type":"application/json", "X-Krellbot-CSRF":getCsrf()}, body:"{}",
    });
  } catch(cause) {
    if(signal.aborted) throw cause;
    throw new Refused(UNREACHABLE);
  }
  if(!response.ok) throw new Refused(refusal(response.status, await response.json().catch(()=>null)));
  let data:unknown;
  try { data = await response.json(); }
  catch(cause) { if(signal.aborted) throw cause; throw new Refused(UNKNOWN); }
  return checked(data);
}

function summary(pass:Pass) {
  const counts = pass.checked
    ? pass.checked+" checked · "+pass.captured+" captured · "+plural(pass.gaps, "gap")+" recorded"
    : pass.due ? "no watch was checked" : "no watch was due";
  return counts+" · "+pass.due+" still due";
}

/**
 * Passes of the observation worker while this page is open: one at a time, the next a second after the last answer.
 * Leaving Markets or closing the watchlist unmounts it, and hiding the page, a refusal or an unreadable answer stops
 * it, all without a retry. A pass under way may finish: its answer still shows, and it starts no other.
 */
export function ContinuousCapture() {
  const [on, setOn] = useState(false);
  const [running, setRunning] = useState(false);
  const [last, setLast] = useState<Pass>();
  const [next, setNext] = useState<number>();
  const [ended, setEnded] = useState<Ended>("");
  const [error, setError] = useState("");
  const wanted = useRef(false);
  const busy = useRef(false);
  const timer = useRef<ReturnType<typeof setTimeout>|undefined>(undefined);
  const request = useRef<AbortController|null>(null);
  const startButton = useRef<HTMLButtonElement>(null);
  const stopButton = useRef<HTMLButtonElement>(null);
  // The button pressed and the one that takes focus once it is disabled, unless focus has moved on meanwhile.
  const moved = useRef<{from:Element|null; to:HTMLButtonElement|null}|null>(null);

  function halt(reason:Ended) {
    // Stop is about to be disabled. Focus on it moves to Start, as after pressing Stop, and focus elsewhere stays.
    if(!moved.current && document.activeElement===stopButton.current) moved.current = {from:stopButton.current, to:startButton.current};
    wanted.current = false;
    clearTimeout(timer.current);
    timer.current = undefined;
    setOn(false);
    setNext(undefined);
    setEnded(reason);
  }

  async function pass() {
    timer.current = undefined;
    setNext(undefined);
    if(!wanted.current || busy.current) return;
    busy.current = true;
    setRunning(true);
    const controller = new AbortController();
    request.current = controller;
    try {
      const result = await onePass(controller.signal);
      if(controller.signal.aborted) return;
      setLast({...result, at:Date.now()});
      if(wanted.current) {
        // A finished pass schedules at most one next pass.
        timer.current = setTimeout(()=>void pass(), PASS_GAP_MS);
        setNext(Date.now()+PASS_GAP_MS);
      }
    } catch(cause) {
      if(controller.signal.aborted) return;
      halt("failed");
      setError(cause instanceof Refused ? cause.message : UNKNOWN);
    } finally {
      if(!controller.signal.aborted) {
        busy.current = false;
        request.current = null;
        setRunning(false);
      }
    }
  }

  function start() {
    if(wanted.current) return;
    wanted.current = true;
    moved.current = {from:document.activeElement, to:stopButton.current};
    setOn(true);
    setEnded("");
    setError("");
    if(!busy.current && timer.current===undefined) void pass();
  }

  function stop() {
    if(!wanted.current) return;
    moved.current = {from:document.activeElement, to:startButton.current};
    halt("stopped");
  }

  useLayoutEffect(()=>{
    const focus = moved.current;
    moved.current = null;
    const at = document.activeElement;
    if(focus?.to && !focus.to.disabled && (at===null || at===document.body || at===focus.from)) focus.to.focus();
  }, [on]);

  useEffect(()=>{
    function hidden(event:Event) {
      if(wanted.current && (event.type==="pagehide" || document.visibilityState==="hidden")) halt("hidden");
    }
    document.addEventListener("visibilitychange", hidden);
    window.addEventListener("pagehide", hidden);
    return ()=>{
      document.removeEventListener("visibilitychange", hidden);
      window.removeEventListener("pagehide", hidden);
      // Leaving Markets or closing the watchlist: no new pass starts, and a late answer is dropped.
      wanted.current = false;
      clearTimeout(timer.current);
      request.current?.abort();
    };
  }, []);

  const status = on ? "Continuous capture is on."
    : running ? "Stopping. The pass under way may finish, and no new pass will start."
    : ended==="stopped" ? "Continuous capture stopped."
    : ended==="hidden" ? "Continuous capture stopped when this page was hidden. It runs only while the page is open and in view."
    : "";
  const paused = last?.paused.map(p=>PROVIDERS[p]) ?? [];
  return <section className="market-continuous" aria-label="Continuous capture">
    <p className="market-note">Continuous capture runs only while this page is open. Each pass checks at most one due
      watch on each venue, within the workstation's request limits, and the next pass starts a second after it ends.
      It never checks or changes a paper run.</p>
    <div className="market-controls">
      <button type="button" ref={startButton} disabled={on} onClick={start}>Start continuous capture</button>
      <button type="button" ref={stopButton} disabled={!on} onClick={stop}>Stop continuous capture</button>
    </div>
    {status && <p role="status">{status}</p>}
    {last && <p className="market-note">Last pass {clock(last.at)} · {summary(last)}</p>}
    {paused.length > 0 && <p className="market-note">{paused.join(" and ")} {paused.length===1 ? "is" : "are"} paused
      after provider failures, so the last pass asked {paused.length===1 ? "it" : "them"} nothing.</p>}
    {on && (running ? <p className="market-note">Pass under way…</p>
      : next!==undefined && <p className="market-note">Next pass {clock(next)}</p>)}
    {error && <p role="alert">{error}</p>}
  </section>;
}
