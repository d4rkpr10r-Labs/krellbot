import { useEffect, useLayoutEffect, useRef, useState, type Ref } from "react";
import { getCsrf } from "../../session";
import { BasketResults, basketSummary, checkedBasket, type Basket } from "./BasketResults";
import { MarginResults, checkedMargin, marginSummary, type Margin } from "./MarginResults";
import "./GridReplay.signal.css";

type Order = { side: "buy" | "sell"; price: string; qty: string };
type Level = {
  level: number; buy: string; sell: string; held: string; stop: string | null;
  realized: string; unrealized: string; resting: Order | null; pending_exit: string | null;
};
type Fill = Order & { bar: number; level: number; reason: string; fee: string; cash: string };
type Result = {
  version: number; mode: string; model: { id: string; size: string; assumptions: string };
  levels: Level[]; cash: string; fills: Fill[];
  sha256: { pack: string; recording: string; decisions: string; cash: string };
};
type Kind = "grid" | "basket" | "margin";
type Shown = { kind: "grid"; result: Result } | { kind: "basket"; result: Basket } | { kind: "margin"; result: Margin };
const pageSize = 25;
const domains = { pack: "Pack", recording: "Recording", decisions: "Ordered decisions", cash: "Cash ledger" } as const;
// A pack exit has one name in fills and levels.
const reasons: Record<string, string> = { limit: "limit", stop: "stop", signal_exit: "pack exit" };
const button = "kbot-strategy-editor__action";
// The route's own limit, refused here before the file is read.
const limit = 1024 * 1024;
const tooLarge = "Choose a recording of at most 1 MiB.";
// What each panel calls its plan, in its button and in what it says.
const nouns: Record<Kind, [string, string]> = { grid: ["Grid", "grid"], basket: ["Basket", "basket"], margin: ["Margin", "margin plan"] };

function order(row: Order) {
  return row.side + " " + row.qty + " at " + row.price;
}

function standing(level: Level) {
  if (level.resting) return order(level.resting);
  if (level.pending_exit === "stop") return "Stop exit pending";
  if (level.pending_exit) return "Pack exit pending";
  return "No resting order";
}

function summary(result: Result) {
  const count = result.fills.length;
  return count + " simulated fill" + (count === 1 ? "" : "s") + " · Remaining cash " + result.cash;
}

function told(shown: Shown) {
  if (shown.kind === "grid") return summary(shown.result);
  return shown.kind === "basket" ? basketSummary(shown.result) : marginSummary(shown.result);
}

function refusal(kind: Kind, status: number, answer: { code?: unknown; error?: { message?: unknown } } | null) {
  const subject = nouns[kind][1];
  // Only Tailscale answers 401: it no longer knows this login, as after a restart. A reload opens its login page.
  if (status === 401) return "This page's session has ended. Reload the page and log in again, then replay the " + subject + " again.";
  // A read-only Tailscale session refuses every POST before the route runs, even this simulation.
  if (status === 403 && answer?.code === "remote_read_only")
    return "This Tailscale session is read-only, so it can't run this replay. Replay the " + subject + " from a local session on this computer.";
  if (status === 403) return "This page's session has ended. Reload the page, then replay the " + subject + " again.";
  // The route answers with fixed words only. Anything else names no cause.
  const message = answer?.error?.message;
  return typeof message === "string" ? message : "The replay could not run. Reload the workstation and try again.";
}

function Results({ result, heading }: { result: Result; heading: Ref<HTMLHeadingElement> }) {
  const [start, setStart] = useState(0);
  const range = useRef<HTMLHeadingElement>(null);
  const end = Math.min(result.fills.length, start + pageSize);
  function turn(to: number) {
    setStart(to);
    // A pressed button can become disabled, so focus moves to the new page.
    range.current?.focus();
  }
  function download() {
    const url = URL.createObjectURL(new Blob([JSON.stringify(result)], {type:"application/json"}));
    const link = document.createElement("a");
    link.download = "grid-replay.json";
    link.href = url;
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  return <section aria-label="Grid results">
    <h5 ref={heading} tabIndex={-1}>Simulated result</h5>
    <p>Simulated on this recording. Not market performance.</p>
    <p>{result.model.id === "grid_cross" ? "Bar crossings · Available size unknown" : "Recorded book · Queue position unknown"}</p>
    <p>{result.model.assumptions}</p>
    <h5>Levels</h5>
    <p>Unrealized results use the last close before exit fees.</p>
    <ol>
      {result.levels.map(level => <li key={level.level}>
        <strong>{level.buy} to {level.sell}</strong>
        <p>Held {level.held} · Realized {level.realized} · Unrealized {level.unrealized}</p>
        <p>{standing(level)}{level.stop !== null && " · Stop " + level.stop}</p>
      </li>)}
    </ol>
    {result.fills.length > 0 && <>
      <h5 ref={range} tabIndex={-1}>Fills {start+1}–{end} of {result.fills.length}</h5>
      <p>Bars count from zero and levels from one, as in the downloaded result.</p>
      <ol start={start+1}>
        {result.fills.slice(start,end).map((fill,i) => <li key={start+i}>
          Bar {fill.bar} · Level {fill.level} · {order(fill)} · {reasons[fill.reason] ?? fill.reason.replaceAll("_", " ")}
          {" "}· Fee {fill.fee} · Cash {fill.cash}
        </li>)}
      </ol>
      {result.fills.length > pageSize && <>
        <button type="button" className={button} disabled={!start} onClick={()=>turn(start-pageSize)}>Earlier fills</button>
        <button type="button" className={button} disabled={end === result.fills.length} onClick={()=>turn(end)}>Later fills</button>
      </>}
    </>}
    <details><summary>SHA-256 digests</summary>
      <dl>{(Object.keys(domains) as Array<keyof typeof domains>).map(key =>
        <div key={key}><dt>{domains[key]}</dt><dd><code>{result.sha256[key]}</code></dd></div>)}</dl>
    </details>
    <button type="button" className={button} onClick={download}>Download grid result</button>
  </section>;
}

function checkedGrid(answer: { revision_id?: unknown; result?: Result } | null, revision: string): Result | null {
  const data = answer?.result;
  if (answer?.revision_id !== revision || data?.version !== 1 || data.mode !== "paper_replay" ||
      data.sha256?.pack !== revision || !Array.isArray(data.fills) || !Array.isArray(data.levels) ||
      !["grid_cross", "depth_constrained"].includes(data.model?.id) ||
      ![data.sha256.recording, data.sha256.decisions, data.sha256.cash].every(value=>/^[a-f0-9]{64}$/.test(value)))
    return null;
  return data;
}

/**
 * A saved grid, basket or margin plan replayed on a recording sent with it. Each revision and kind has its own panel.
 * A basket's or margin plan's panel also needs the saved plan, to check what no digest covers.
 */
export function GridReplay(
  {revision, kind = "grid", plan}: {revision: string; kind?: Kind; plan?: Record<string, unknown>},
) {
  const [noun, subject] = nouns[kind];
  const [raw, setRaw] = useState("");
  const [shown, setShown] = useState<Shown | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const operation = useRef(0);
  const request = useRef<AbortController | null>(null);
  const replay = useRef<HTMLButtonElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const alert = useRef<HTMLParagraphElement>(null);
  const wasBusy = useRef(false);
  useEffect(() => () => request.current?.abort(), []);
  // A layout effect, so focus is in place before the outcome is painted. Only focus still on Replay, or
  // dropped to the page, moves. Focus the person took elsewhere stays there.
  useLayoutEffect(() => {
    const finished = wasBusy.current && !busy;
    wasBusy.current = busy;
    const active = document.activeElement;
    if (!finished || (active && active !== document.body && active !== replay.current)) return;
    if (shown) heading.current?.focus();
    else if (error) alert.current?.focus();
  }, [busy, shown, error]);
  function reset(value:string) {
    operation.current++;
    request.current?.abort();
    request.current = null;
    setRaw(value);
    setError("");
    setShown(null);
    setBusy(false);
  }
  async function load(file: File) {
    reset("");
    const token = operation.current;
    if (file.size > limit) return setError(tooLarge);
    try {
      const text = await file.text();
      if (token === operation.current) setRaw(text);
    } catch {
      if (token === operation.current) setError("Could not read the recording.");
    }
  }
  async function run() {
    // Replay stays focusable while busy, so a repeated press must not send a second replay.
    if (busy) return;
    reset(raw);
    const token = operation.current;
    const controller = new AbortController();
    request.current = controller;
    setBusy(true);
    try {
      const response = await fetch("/api/v1/strategies/drafts/"+encodeURIComponent(revision)+"/"+kind+"-replay",{
        method:"POST", credentials:"include", signal:controller.signal,
        headers:{"Content-Type":"application/json","X-Krellbot-CSRF":getCsrf()}, body:raw,
      });
      const answer = await response.json().catch(() => null);
      if (token !== operation.current) return;
      if (!response.ok) {
        setError(refusal(kind, response.status, answer));
        return;
      }
      let checked: Shown | null = null;
      if (kind === "grid") {
        const result = checkedGrid(answer, revision);
        if (result) checked = {kind, result};
      } else if (kind === "basket") {
        // A basket's answer must also carry the digest of the recording sent, which takes a moment to compute.
        const result = await checkedBasket(answer, revision, raw, plan);
        if (token !== operation.current) return;
        if (result) checked = {kind, result};
      } else {
        const result = await checkedMargin(answer, revision, raw, plan);
        if (token !== operation.current) return;
        if (result) checked = {kind, result};
      }
      if (!checked) {
        setError("Cannot verify this " + kind + " result. Validate the saved revision and try again.");
        return;
      }
      setShown(checked);
    } catch {
      if (token === operation.current) setError("Replay unavailable. Check the local connection.");
    } finally {
      if (token === operation.current) {
        request.current = null;
        setBusy(false);
      }
    }
  }
  return <section className="kbot-grid-replay" aria-label={noun + " replay"}>
    <h4>{noun} replay</h4>
    <p>Choose a local recording up to 1 MiB or paste JSON. This simulation starts with the recording’s cash. It cannot place orders on a paper account.</p>
    {kind === "margin" && <p>The replay uses the contract terms, marks and funding or borrow rates exactly as you entered them. It cannot check where they came from. The position’s collateral is isolated: it never draws on the rest of the cash.</p>}
    <label>Recording file<input type="file" accept=".json,application/json" onChange={event=>{
      const file=event.target.files?.[0];
      event.target.value="";
      if (file) void load(file);
    }}/></label>
    <label>Recording JSON<textarea rows={5} spellCheck={false} value={raw} onChange={event=>reset(event.target.value)}/></label>
    {/* aria-disabled, not disabled, while busy: a disabled button would drop keyboard focus mid-replay. */}
    <button type="button" ref={replay} className={button+" "+button+"--primary"} disabled={!raw.trim()}
      aria-disabled={busy} onClick={run}>
      Replay {subject}
    </button>
    {/* One region, always present, so the replay and then its outcome are each announced once. */}
    <div role="status">{busy ? "Replaying the recording…" : shown ? told(shown) : ""}</div>
    {error && <p role="alert" tabIndex={-1} ref={alert}>{error}</p>}
    {shown?.kind === "grid" && <Results result={shown.result} heading={heading}/>}
    {shown?.kind === "basket" && <BasketResults result={shown.result} heading={heading}/>}
    {shown?.kind === "margin" && <MarginResults result={shown.result} heading={heading}/>}
  </section>;
}
