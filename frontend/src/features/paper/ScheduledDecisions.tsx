import { useState } from "react";

type Entry = { bar_ts:number; reason:string; blocked:boolean };
type Receipt = Entry & {
  signal:string; entry_qty:string; exit_qty:string; stop_qty:string;
  allocated:string|null; allocation_unknown?:boolean; cap:string; carried_cap?:string; carried_allocated?:string; missed_slots:number; deadline_ms:number|null;
};
export type Schedule = {
  version:string; identity:string; index:Entry[]; rows:Receipt[];
  unknown:number; start:number; rules:Record<string,string>;
};
type Props = {
  report?:Schedule; expected?:string; start:number|"first";
  open:(start:number, identity:string) => void;
};
const count = (n:number) => Number.isSafeInteger(n) && n >= 0;
const stamp = (t:number) => count(t) && t > 0 && t <= 8.64e15;
// Match the receipt reader's 64 fractional digits and two-digit exponent.
function amount(q:unknown) {
  const parts = typeof q === "string" && /^(\d{1,64})(?:\.(\d{1,64}))?(?:[Ee]([+-]?\d{1,2}))?$/.exec(q);
  if (!parts) return null;
  const decimals = parts[2] ?? "";
  const scale = 64 + 99 + Number(parts[3] ?? 0) - decimals.length;
  return BigInt(parts[1]+decimals) * 10n ** BigInt(scale);
}

function validBudget(row:Receipt) {
  if (row.reason === "schedule_unknown" || row.allocation_unknown === true) {
    return row.allocated === null && row.carried_cap === undefined &&
      row.carried_allocated === undefined && amount(row.entry_qty) === 0n;
  }
  const spent = amount(row.allocated), cap = amount(row.cap);
  if (spent === null || cap === null) return false;
  if (row.carried_cap === undefined && row.carried_allocated === undefined) return spent <= cap;
  const prior = amount(row.carried_allocated), priorCap = amount(row.carried_cap);
  return prior !== null && priorCap !== null && cap <= priorCap && prior > 0n && prior <= spent &&
    (spent <= cap || (spent === prior && amount(row.entry_qty) === 0n));
}

function valid(report:Schedule) {
  return report.version === "1" && /^[a-f0-9]{64}$/.test(report.identity) && count(report.unknown) &&
    count(report.start) && report.rules && Array.isArray(report.index) && Array.isArray(report.rows) &&
    report.index.every((r,i) => r && stamp(r.bar_ts) && (!i || r.bar_ts > report.index[i-1].bar_ts) &&
      typeof r.blocked === "boolean" && typeof r.reason === "string" && /^[a-z_]+$/.test(r.reason) &&
      typeof report.rules[r.reason] === "string") &&
    report.rows.every((r,i) => {
      const point = report.index[report.start+i];
      return r && point && r.bar_ts === point.bar_ts && r.reason === point.reason && r.blocked === point.blocked &&
        [r.entry_qty,r.exit_qty,r.stop_qty,r.cap].every(q => amount(q) !== null) && validBudget(r) &&
        ["entry","exit","warmup","flat"].includes(r.signal) && count(r.missed_slots) &&
        (r.deadline_ms === null || stamp(r.deadline_ms));
    });
}

export function ScheduledDecisions({report, expected, start, open}:Props) {
  const [code, filter] = useState("");
  const [offset, page] = useState(0);
  const [selected, select] = useState<number|null>(null);
  const limit = 20;
  const fail = <p role="alert">Cannot verify these paper receipts. Close and reopen the comparison.</p>;
  if (!report || !valid(report) || (expected && expected !== report.identity)) return fail;
  const {index, rows, rules, identity} = report;
  const first = index.findIndex(r => r.blocked);
  const focus = selected ?? (start === "first" ? (first < 0 ? index.length-1 : first) : start);
  const row = rows[focus-report.start];
  if (index.length && !row) return fail;
  const matching = index.map((_,i) => i).filter(i => !code || index[i].reason === code);
  return <section aria-label="Scheduled paper decisions">
    <h4>Scheduled paper decisions</h4>
    <p>Paper receipts only. The single-entry replay cannot model this schedule.</p>
    <p>{index.length} receipts · {index.filter(r => r.blocked).length} blocked · {report.unknown} unknown</p>
    {row && <>
      <div aria-live="polite">
        <h5>Receipt {focus+1} · {new Date(row.bar_ts).toISOString()}</h5>
        <p>Signal · {row.signal} · <code>{row.reason}</code></p>
        <p>{rules[row.reason]}</p>
        <p>Bought {row.entry_qty} · Sold by rule {row.exit_qty} · Stop sale {row.stop_qty}</p>
        {row.allocated === null ? <p>Prior allocation unknown · Check the wallet and journal · Missed slots {row.missed_slots}</p> :
          row.carried_cap ? <>
            <p>Previous cap {row.carried_cap} · Prior allocation {row.carried_allocated}</p>
            <p>Effective cap {row.cap} · Allocated {row.allocated} · Missed slots {row.missed_slots}</p>
            <p>The tighter cap applies to new buys. Prior spending is retained and exits remain available.</p>
          </> : <p>Quote budget allocated · {row.allocated} of {row.cap} · Missed slots {row.missed_slots}</p>}
        {row.deadline_ms !== null && <p>Limit deadline · {new Date(row.deadline_ms).toISOString()}</p>}
      </div>
      <label>Scheduled decision rule
        <select value={code} onChange={e => { filter(e.target.value); page(0); }}>
          <option value="">All rules</option>
          {[...new Set(index.map(r => r.reason))].sort().map(k => <option key={k} value={k}>{k}</option>)}
        </select>
      </label>
      <ol start={offset+1}>
        {matching.slice(offset,offset+limit).map(i => <li key={i}>
          <code>{index[i].reason}</code>{" "}
          <button type="button" onClick={() => {
            if (rows[i-report.start]) select(i);
            else open(i,identity);
          }}>Open receipt {i+1}</button>
        </li>)}
      </ol>
      {offset > 0 && <button type="button" onClick={() => page(offset-limit)}>Previous receipts</button>}
      {offset+limit < matching.length && <button type="button" onClick={() => page(offset+limit)}>More receipts</button>}
    </>}
  </section>;
}
