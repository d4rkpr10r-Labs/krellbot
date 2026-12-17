import { useState } from "react";

type Blocked = { index: number; bar_ts: number; source: "paper" | "replay"; signal: "entry" | "exit"; code: string };
export type Refusals = { rules: Record<string, string>; events: Blocked[] };
const limit = 20;

export function RefusalInspector({ data, open }: { data: Refusals; open?: (index: number) => void }) {
  const [source, setSource] = useState("");
  const [signal, setSignal] = useState("");
  const [code, setCode] = useState("");
  const [start, setStart] = useState(0);
  const matching = data.events.filter(e =>
    (!source || e.source === source) && (!signal || e.signal === signal) && (!code || e.code === code));
  return <details className="kbot-refusal-inspector">
    <summary>Rejected decisions · {data.events.length} recorded blockers</summary>
    <p>{open ? "Paper and replay" : "Paper"} entry or exit signals blocked since arm.
      A missing fill alone does not establish a refusal.</p>
    <div className="kbot-paper-status__actions">
      {open && <label>Refusal source
        <select value={source} onChange={e => { setSource(e.target.value); setStart(0); }}>
          <option value="">Both</option><option value="paper">Paper</option><option value="replay">Replay</option>
        </select>
      </label>}
      <label>Refusal direction
        <select value={signal} onChange={e => { setSignal(e.target.value); setStart(0); }}>
          <option value="">Both</option><option value="entry">Entry</option><option value="exit">Exit</option>
        </select>
      </label>
      <label>Refusal code
        <select value={code} onChange={e => { setCode(e.target.value); setStart(0); }}>
          <option value="">All codes</option>
          {Object.keys(data.rules).sort().map(k => <option key={k} value={k}>{k}</option>)}
        </select>
      </label>
    </div>
    {!matching.length ? <p>No recorded refusals match these filters.</p> : <>
      <p>Showing {start + 1}–{Math.min(start + limit, matching.length)} of {matching.length}</p>
      <ol start={start + 1}>
        {matching.slice(start, start + limit).map(e => <li key={e.source + e.index + e.code}>
          <p>{e.source === "paper" ? "Paper" : "Replay"} · {e.signal} · {Number.isSafeInteger(e.bar_ts) && Math.abs(e.bar_ts) <= 8.64e15 ? new Date(e.bar_ts).toISOString() : "Time unknown"}</p>
          <code>{e.code}</code>
          <p>{data.rules[e.code] ?? "Rule unknown."}</p>
          {open && <button type="button" onClick={() => open(e.index)}>Inspect bar {e.index}</button>}
        </li>)}
      </ol>
      {start > 0 && <button type="button" onClick={() => setStart(start - limit)}>Previous blockers</button>}
      {start + limit < matching.length && <button type="button" onClick={() => setStart(start + limit)}>Next blockers</button>}
    </>}
  </details>;
}

type JournalReport = Refusals & { version: string; unknown: number };

export function JournalRefusals({ data }: { data: JournalReport }) {
  if (data?.version !== "1" || !Number.isSafeInteger(data.unknown) || data.unknown < 0 ||
      !Array.isArray(data.events) || !data.rules || typeof data.rules !== "object" || Array.isArray(data.rules) ||
      !data.events.every(e => e?.source === "paper" && (e.signal === "entry" || e.signal === "exit") &&
        Number.isSafeInteger(e.index) && e.index >= 0 && typeof e.code === "string" &&
        Object.prototype.hasOwnProperty.call(data.rules, e.code) && typeof data.rules[e.code] === "string")) {
    return <p role="alert">The paper blocker list could not be verified.</p>;
  }
  return <section aria-label="Paper journal blockers">
    <h4>Paper journal only</h4>
    <p>Check recorded rules below. Import the missing candles to compare with replay.</p>
    {data.unknown > 0 && <p>{data.unknown} unverified {data.unknown === 1 ? "bar" : "bars"} omitted.</p>}
    <RefusalInspector data={data} />
  </section>;
}
