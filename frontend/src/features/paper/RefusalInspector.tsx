import { useState } from "react";

type Blocked = { index: number; bar_ts: number; source: "paper" | "replay"; signal: "entry" | "exit"; code: string };
export type Refusals = { rules: Record<string, string>; events: Blocked[] };
const limit = 20;

export function RefusalInspector({ data, open }: { data: Refusals; open: (index: number) => void }) {
  const [source, setSource] = useState("");
  const [signal, setSignal] = useState("");
  const [code, setCode] = useState("");
  const [start, setStart] = useState(0);
  const matching = data.events.filter(e =>
    (!source || e.source === source) && (!signal || e.signal === signal) && (!code || e.code === code));
  return <details className="kbot-refusal-inspector">
    <summary>Rejected decisions · {data.events.length} recorded blockers</summary>
    <p>Paper and replay entry or exit signals blocked since arm. A missing fill alone does not establish a refusal.</p>
    <div className="kbot-paper-status__actions">
      <label>Refusal source
        <select value={source} onChange={e => { setSource(e.target.value); setStart(0); }}>
          <option value="">Both</option><option value="paper">Paper</option><option value="replay">Replay</option>
        </select>
      </label>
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
          <button type="button" onClick={() => open(e.index)}>Inspect bar {e.index}</button>
        </li>)}
      </ol>
      {start > 0 && <button type="button" onClick={() => setStart(start - limit)}>Previous blockers</button>}
      {start + limit < matching.length && <button type="button" onClick={() => setStart(start + limit)}>Next blockers</button>}
    </>}
  </details>;
}
