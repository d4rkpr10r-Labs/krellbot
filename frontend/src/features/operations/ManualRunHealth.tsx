import { useState } from "react";

export type OpenManual = (tool: "strategies" | "maker") => void;
const progress = {
  clock_error: "Check the workstation clock",
  catch_up: "Submit missing bars in order",
  due: "Submit the closed bar",
  waiting: "Wait for the next close",
  new_book: "Record a new book, then check the quote account",
};
type Account = {
  kind: "grid" | "basket" | "margin" | "maker";
  venue: string; markets: string[]; revision: string | null;
  state: "active" | "closing"; health: keyof typeof progress;
  last_ms: number; next_ms: number | null;
};
type Manual = {accounts: Account[]; unavailable: boolean; closed: number};
function valid(value: unknown): value is Manual {
  const report = value as Manual;
  const stamp = (v: number) => Number.isSafeInteger(v) && v > 0 && v < 8.64e15;
  return typeof report?.unavailable === "boolean" && Number.isSafeInteger(report.closed) && report.closed >= 0 &&
    Array.isArray(report.accounts) && report.accounts.every(row =>
      ["maker","grid","basket","margin"].includes(row?.kind) &&
      typeof row.venue === "string" && /^[a-z0-9_-]{1,48}$/.test(row.venue) &&
      Array.isArray(row.markets) && row.markets.length > 0 && row.markets.length <= 4 &&
      row.markets.every(pair => typeof pair === "string" && /^[A-Z0-9./_-]{1,48}$/.test(pair)) &&
      ["active","closing"].includes(row.state) && typeof row.health === "string" && Object.hasOwn(progress, row.health) && stamp(row.last_ms) &&
      (row.kind === "maker" ? row.revision === null && row.next_ms === null &&
        (row.health === "new_book" || row.health === "clock_error")
        : typeof row.revision === "string" && /^[0-9a-f]{12}$/.test(row.revision) &&
          row.next_ms !== null && stamp(row.next_ms) && row.next_ms > row.last_ms && row.health !== "new_book")
    );
}

export function ManualRunHealth({ value, onOpen }: {value: unknown; onOpen?: OpenManual}) {
  const [limit, setLimit] = useState(8);
  if (!valid(value)) return <p>Manual account status unknown</p>;
  const rows = value.accounts;
  return <div className="ops-manual-runs">
    <h3>Manual paper accounts</h3>
    {value.unavailable && <p role="alert">Some manual checks unavailable. Verify local account history.</p>}
    {rows.length ? <>
      <p>These accounts need your input, even while closing. The scheduler never advances them.</p>
      {rows.slice(0, limit).map((row, i) => <div key={i}>
        <strong>{row.venue} · {row.markets.join(", ")} · {row.kind}</strong>
        <div>{row.state === "closing" ? "Closing" : "Active"} · {progress[row.health]}</div>
        <div>Last observation · {new Date(row.last_ms).toISOString()}</div>
        {row.next_ms !== null && <div>Next required close · {new Date(row.next_ms).toISOString()}</div>}
        {row.kind === "maker"
          ? <div>Spot order books → Record due books → Maker account → Read account → Step on the newest book</div>
          : <div>Saved revision {row.revision} → Forward paper account → Read account</div>}
        {onOpen && <button type="button" onClick={() => onOpen(row.kind === "maker" ? "maker" : "strategies")}>
          {row.kind === "maker" ? "Open Run in Advanced" : "Open Strategies"}
        </button>}
      </div>)}
      {rows.length > limit && <button type="button" onClick={()=>setLimit(limit+8)}>Show more manual accounts</button>}
    </> : !value.unavailable && <p>No manual accounts awaiting input.</p>}
    {value.closed > 0 && <p>Closed accounts · {value.closed}</p>}
  </div>;
}
