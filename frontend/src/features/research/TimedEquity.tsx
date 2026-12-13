import { memo, useMemo, useState } from "react";
import { formatPercent } from "../../components/format/decimalFormat";
import { envelopeIndices } from "./historyEnvelope";
import type { VisibleRange } from "./PriceWithTradesChart";
import "./TimedEquity.signal.css";

type Mark = [number, string, string, string | null];
type Month = { month: string; partial: boolean; gap: boolean; return_pct: string | null };
type Evidence = {
  schema_version: string; basis: string; run_id: string; receipt_canonical_sha256: string;
  series_sha256: string; rows: Mark[]; months: Month[];
};
type Props = {
  jobId: string;
  trace: { bar_ts?: unknown }[];
  read: (id: string) => Promise<unknown>;
  range: VisibleRange | null;
};

function money(value: unknown) {
  return typeof value === "string" && /^-?\d+(?:\.\d+)?$/.test(value) && Number.isFinite(Number(value));
}

function valid(data: Evidence, trace: Props["trace"]) {
  return data.schema_version === "1" && data.basis === "backtest" &&
    [data.run_id, data.receipt_canonical_sha256, data.series_sha256].every(id => /^[a-f0-9]{64}$/.test(id)) &&
    Array.isArray(data.rows) && data.rows.length > 0 && data.rows.length === trace.length &&
    data.rows.every((row, i) => Array.isArray(row) && row.length === 4 && Number.isSafeInteger(row[0]) &&
      Math.abs(row[0]) <= 8.64e15 && row[0] === trace[i].bar_ts && (!i || data.rows[i - 1][0] < row[0]) &&
      money(row[1]) && money(row[2]) && (row[3] === null || (money(row[3]) && Number(row[3]) >= 0))) &&
    Array.isArray(data.months) && data.months.length > 0 &&
    data.months.every(m => /^\d{4}-(0[1-9]|1[0-2])$/.test(m.month) && typeof m.partial === "boolean" &&
      typeof m.gap === "boolean" && (m.return_pct === null || (!m.gap && money(m.return_pct))));
}

const Plot = memo(function Plot({ marks, loss }: { marks: Mark[]; loss?: boolean }) {
  if (loss && marks.some(row => row[3] === null)) return <p>Drawdown unavailable for this range.</p>;
  const lines = loss ? ["drawdown"] : ["strategy", "benchmark"];
  let top = loss ? 0 : -Infinity, bottom = Infinity;
  const series = lines.map((_, i) => marks.map(row => {
    // Plot positive losses down from a zero baseline.
    const value = loss ? -Number(row[3]) : Number(row[1 + i]);
    top = Math.max(top, value);
    bottom = Math.min(bottom, value);
    return value;
  }));
  const y = (v: number) => top === bottom ? 75 : 15 + 120 * (top - v) / (top - bottom);
  const x = (i: number) => marks.length === 1 ? 360 : 90 + 540 * i / (marks.length - 1);
  const tick = (value: number) => loss ? formatPercent(-value) : String(Number(value.toPrecision(8)));
  return <svg viewBox="0 0 640 160" role="img" className="kbot-research__equity-curve-svg"
    aria-label={(loss ? "Drawdown from prior high" : "Strategy versus buy and hold") + " · " + marks.length + " bars"}>
    {Array.from(new Set([top, bottom])).map(t => <g key={t}>
      <line x1="90" x2="630" y1={y(t)} y2={y(t)} stroke="var(--muted)" opacity=".4" />
      <text x="85" y={y(t)} className="kbot-research__equity-curve-tick" textAnchor="end" dominantBaseline="middle">{tick(t)}</text>
    </g>)}
    {series.map((values, j) => {
      const points = envelopeIndices(values.length, 540, i => values[i])
        .map(i => x(i).toFixed(2) + "," + y(values[i]).toFixed(2)).join(" ");
      const stroke = loss ? "var(--coral)" : j ? "var(--muted)" : "var(--seafoam)";
      return <g key={lines[j]}>
        <polyline points={points} data-testid={"timed-" + lines[j]} stroke={stroke} strokeWidth="2"
          fill="none" strokeDasharray={j ? "6 4" : undefined} />
        {marks.length === 1 && <circle cx={x(0)} cy={y(values[0])} r={j ? 3 : 5} fill={stroke} />}
      </g>;
    })}
  </svg>;
});

function Charts({ data, range }: { data: Evidence; range: VisibleRange | null }) {
  const [cursor, setCursor] = useState<number | null>(null);
  const first = range?.startIndex ?? 0;
  const last = range?.endIndex ?? data.rows.length - 1;
  const visible = useMemo(() => data.rows.slice(first, last + 1), [first, last, data]);
  const index = Math.min(last, Math.max(first, cursor ?? last));
  const [ts, equity, hold, loss] = data.rows[index];
  return <>
    <h3>Backtest equity in quote currency</h3>
    <p>Solid line · Strategy. Dashed line · Buy and hold with entry costs. Zoom using the price chart. The compact receipt curve always shows the full run.</p>
    <p>Bars {first}–{last} · {new Date(visible[0][0]).toISOString()} to {new Date(visible[visible.length - 1][0]).toISOString()}</p>
    <Plot marks={visible} />
    <h3>Drawdown from the highest equity so far</h3>
    <p>A deeper dip means a larger loss. Peaks include bars before this window.</p>
    <Plot marks={visible} loss />
    <label>Inspect equity at bar {index}
      <input type="range" min={first} max={last} value={index} onChange={e => setCursor(e.currentTarget.valueAsNumber)} />
    </label>
    <p>{new Date(ts).toISOString()} · Strategy {equity} · Buy and hold {hold} · Drawdown {loss === null ? "unknown" : loss + "%"}</p>
    <h3>Monthly returns · Full backtest, UTC</h3>
    <p>Each month ends at its last observed bar. The first month starts at the first mark. Stronger color indicates a larger move.</p>
    <ul className="kbot-timed-equity__months">
      {data.months.map(m => {
        const change = Number(m.return_pct);
        const color = change < 0 ? "var(--coral)" : "var(--seafoam)";
        const amount = Math.min(42, Math.abs(change) * 4);
        return <li key={m.month} title={m.return_pct ?? "unknown"}
          style={{ backgroundColor: "color-mix(in srgb, " + color + " " + amount + "%, transparent)" }}>
          {m.month} · {m.return_pct === null ? "unknown" : formatPercent(m.return_pct)}
          {m.partial ? " · partial" : ""}{m.gap ? " · gap" : ""}
        </li>;
      })}
    </ul>
    <details><summary>Series identity</summary>
      <p>Run <code>{data.run_id}</code></p>
      <p>Receipt SHA-256 <code>{data.receipt_canonical_sha256}</code></p>
      <p>Series SHA-256 <code>{data.series_sha256}</code></p>
    </details>
  </>;
}

export const TimedEquity = memo(function TimedEquity({ jobId, trace, range, read }: Props) {
  const [result, setResult] = useState<{ trace: Props["trace"]; evidence: Evidence | null } | null>(null);
  const [pending, setPending] = useState(false);
  const current = result?.trace === trace ? result : null;
  async function load() {
    setPending(true);
    try {
      const body = await read(jobId) as Evidence;
      setResult({ trace, evidence: valid(body, trace) ? body : null });
    } catch {
      setResult({ trace, evidence: null });
    } finally {
      setPending(false);
    }
  }
  return <section className="kbot-timed-equity" aria-label="Timed equity">
    {current?.evidence ? <Charts data={current.evidence} range={range} /> : <>
      <p>Compare strategy equity with buy and hold, inspect drawdown and review monthly returns.</p>
      <button type="button" disabled={pending} onClick={() => void load()}>
        {pending ? "Reading marks…" : "Load timed equity"}
      </button>
      {current && <p role="status">Timed equity unavailable. Check this run's per-bar records. The receipt curve has no bar timestamps.</p>}
    </>}
  </section>;
});
