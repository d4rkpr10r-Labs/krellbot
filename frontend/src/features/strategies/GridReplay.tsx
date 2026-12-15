import { useRef, useState } from "react";
import { getCsrf } from "../../session";
import { BasketSummary, type Basket } from "./BasketSummary";
import { MarginSummary, isMargin, type Margin } from "./MarginSummary";
import { ForwardAccount } from "./ForwardAccount";
import "./GridReplay.signal.css";

type Order = { side: "buy" | "sell"; price: string; qty: string };
type Level = {
  level: number; buy: string; sell: string; held: string; stop: string | null;
  realized: string; unrealized: string; resting: Order | null; pending_exit: string | null;
};
export type Kind = "grid" | "basket" | "margin";
const titles = { grid: "Grid", basket: "Basket", margin: "Margin" };
type Fill = Order & { bar: number; level?: number; symbol?: string; reason: string; fee: string; cash: string };
export type Result = {
  version: number; mode: string; model: { id: string; size: string; assumptions: string };
  cash: string; fills: Fill[];
  sha256: { pack: string; recording: string; decisions: string; cash: string };
} & ({levels: Level[]} | Basket | Margin);
const pageSize = 25;
const domains = { pack: "Pack", recording: "Recording", decisions: "Ordered decisions", cash: "Cash ledger" } as const;
const button = "kbot-strategy-editor__action";
const limit = 1024 * 1024;

function order(row: Order) {
  return row.side + " " + row.qty + " at " + row.price;
}

function Results({ result }: { result: Result }) {
  const [start, setStart] = useState(0);
  const kind = "funding" in result ? "margin" : "weights" in result ? "basket" : "grid";
  const end = Math.min(result.fills.length, start + pageSize);
  function download() {
    const url = URL.createObjectURL(new Blob([JSON.stringify(result)], {type:"application/json"}));
    const link = document.createElement("a");
    link.download = kind + "-replay.json";
    link.href = url;
    link.click();
    URL.revokeObjectURL(url);
  }
  return <section aria-label={titles[kind] + " results"}>
    <p role="status">{result.fills.length} simulated fills{"levels" in result && " · Remaining cash " + result.cash}</p>
    <p>{result.model.assumptions}</p>
    {"funding" in result ? <MarginSummary result={result} /> : "weights" in result ? <BasketSummary result={result} /> : <>
    <p>{result.model.id === "grid_cross" ? "Bar crossings · Available size unknown" : "Recorded book · Queue position unknown"}</p>
    <h4>Levels</h4>
    <p>Unrealized results use the last close before exit fees.</p>
    <ol>
      {result.levels.map(level => <li key={level.level}>
        <strong>{level.buy} to {level.sell}</strong>
        <p>Held {level.held} · Realized {level.realized} · Unrealized {level.unrealized}</p>
        <p>{level.resting ? order(level.resting) : level.pending_exit ? "Exit waiting for bids" : "No resting order"}
          {level.stop !== null && " · Stop " + level.stop}</p>
      </li>)}
    </ol>
    </>}
    {result.fills.length > 0 && <>
      <h4>Fills {start+1}–{end} of {result.fills.length}</h4>
      <ol start={start+1}>
        {result.fills.slice(start,end).map((fill,i) => <li key={i}>
          Bar {fill.bar} · {kind === "margin" ? "Isolated" : fill.symbol ?? "Level " + fill.level} · {order(fill)} · {fill.reason.replaceAll("_", " ")} · Fee {fill.fee} · Cash {fill.cash}
        </li>)}
      </ol>
      {result.fills.length > pageSize && <>
        <button type="button" className={button} disabled={!start} onClick={()=>setStart(start-pageSize)}>Earlier fills</button>
        <button type="button" className={button} disabled={end === result.fills.length} onClick={()=>setStart(end)}>Later fills</button>
      </>}
    </>}
    <details><summary>SHA-256 digests</summary>
      <dl>{(Object.keys(domains) as Array<keyof typeof domains>).map(key =>
        <div key={key}><dt>{domains[key]}</dt><dd><code>{result.sha256[key]}</code></dd></div>)}</dl>
    </details>
    {result.mode === "paper_replay" && <button type="button" className={button} onClick={download}>Download {kind} result</button>}
  </section>;
}

export function GridReplay({revision, kind = "grid",pack}: {revision: string; kind?: Kind; pack?:Record<string,unknown>}) {
  const label = titles[kind] + " replay";
  const [raw, setRaw] = useState("");
  const [result, setResult] = useState<Result | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const operation = useRef(0);
  function reset(value:string) {
    operation.current++;
    setRaw(value);
    setError("");
    setResult(null);
    setBusy(false);
  }
  async function load(file: File) {
    reset("");
    const token = operation.current;
    if (file.size > limit) return setError("Use krellbot " + kind + " for recordings larger than 1 MiB.");
    try {
      const text = await file.text();
      if (token === operation.current) setRaw(text);
    } catch {
      if (token === operation.current) setError("Could not read the recording.");
    }
  }
  async function run() {
    reset(raw);
    const token = operation.current;
    setBusy(true);
    try {
      const response = await fetch("/api/v1/strategies/drafts/"+encodeURIComponent(revision)+"/"+kind+"-replay",{
        method:"POST", credentials:"include", headers:{"Content-Type":"application/json","X-Krellbot-CSRF":getCsrf()}, body:raw,
      });
      if (token !== operation.current) return;
      if (!response.ok) {
        setError(response.status === 413 ? "Use krellbot " + kind + " for large recordings."
          : response.status === 409 ? "Save and validate this " + kind + " again."
          : kind === "margin" ? "Replay unavailable. Check the contract, paired mark candles and rate calendar."
          : "Replay unavailable. Check the recording format, market, timeframe and timestamps.");
        return;
      }
      const answer = await response.json();
      if (token !== operation.current) return;
      const data:Result = answer?.result;
      if (answer?.revision_id !== revision || data?.version !== 1 || data.mode !== "paper_replay" ||
          data.sha256?.pack !== revision || !Array.isArray(data.fills) ||
          (kind === "margin" ? !("funding" in data) || !isMargin(data) : kind === "grid"
            ? !("levels" in data) || !Array.isArray(data.levels) || !["grid_cross", "depth_constrained"].includes(data.model?.id)
            : !("weights" in data) || !Array.isArray(data.weights) || !Array.isArray(data.decisions) ||
              data.model?.id !== "next_open" || typeof data.within_tolerance !== "boolean") ||
          ![data.sha256.recording, data.sha256.decisions, data.sha256.cash].every(value=>/^[a-f0-9]{64}$/.test(value))) {
        setError("Cannot verify this " + kind + " result. Validate the saved revision and try again.");
        return;
      }
      setResult(data);
    } catch {
      if (token === operation.current) setError("Replay unavailable. Check the local connection.");
    } finally {
      if (token === operation.current) setBusy(false);
    }
  }
  return <div className="kbot-grid-replay">
    <ForwardAccount key={revision} pack={pack} revision={revision} kind={kind} render={data=><Results result={data}/>} />
    <section className="kbot-grid-replay" aria-label={label}>
    <h4>{label}</h4>
    <p>Choose a local recording up to 1 MiB or paste JSON. This simulation starts with the recording’s cash. It cannot place orders on a paper account.</p>
    {kind === "margin" && <p>Include public contract terms, mark candles and the complete rate calendar. Verify the source yourself. Executable size is unknown.</p>}
    <label>Recording file<input type="file" accept=".json,application/json" onChange={event=>{
      const file=event.target.files?.[0];
      event.target.value="";
      if (file) void load(file);
    }}/></label>
    <label>Recording JSON<textarea rows={5} spellCheck={false} value={raw} onChange={event=>reset(event.target.value)}/></label>
    <button type="button" className={button+" "+button+"--primary"} disabled={busy || !raw.trim()} onClick={run}>
      {busy ? "Replaying…" : "Replay " + kind}
    </button>
    {error && <p role="alert">{error}</p>}
    {result && <Results result={result}/>}
    </section>
  </div>;
}
