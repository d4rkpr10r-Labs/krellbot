import { useEffect, useRef, useState } from "react";
import { formatPercent } from "../../components/format/decimalFormat";
import { readJson } from "../markets/client";
import "./RevisionComparison.signal.css";

type Row = {
  revision_id: string; job_id: string; strategy_id: string;
  run_id: string; receipt_sha256: string; pack_sha256: string;
  return_pct: number; drawdown_pct: number; exposure_pct: number; trade_count: number; buy_hold_pct: number;
};
type Table = {
  basis: string;
  revisions: Row[];
  terms: {
    data_manifest_sha256: string; clock_sha256: string;
    first_bar_ms: number; last_bar_ms: number; bar_count: number;
    venue: string; pair: string; tf: string; engine_version: string;
    fee_bps: number; slippage_bps: number; slippage_mult: number; starting_cash: string;
  };
};
const sha = (value: string) => typeof value === "string" && /^[a-f0-9]{64}$/.test(value);

function checked(data: Table, jobId: string) {
  const { revisions, terms: t } = data;
  return data.basis === "development" && Array.isArray(revisions) && revisions[0]?.job_id === jobId &&
    sha(t.data_manifest_sha256) && sha(t.clock_sha256) &&
    [t.first_bar_ms, t.last_bar_ms].every(v => Number.isSafeInteger(v) && Math.abs(v) <= 8.64e15) &&
    t.first_bar_ms <= t.last_bar_ms && Number.isSafeInteger(t.bar_count) && t.bar_count > 0 &&
    [t.venue, t.pair, t.tf, t.engine_version, t.starting_cash].every(v => typeof v === "string" && v.length) &&
    [t.fee_bps, t.slippage_bps, t.slippage_mult].every(Number.isFinite) &&
    new Set(revisions.map(r => r.revision_id)).size === revisions.length &&
    revisions.every(r => [r.revision_id, r.run_id, r.pack_sha256, r.receipt_sha256].every(sha) &&
      [r.job_id, r.strategy_id].every(v => typeof v === "string" && v.length) &&
      Number.isSafeInteger(r.trade_count) && r.trade_count >= 0 &&
      [r.return_pct, r.exposure_pct, r.drawdown_pct, r.buy_hold_pct].every(Number.isFinite));
}

function Revisions({ data }: { data: Table }) {
  const { revisions, terms } = data;
  const [included, setIncluded] = useState(() => revisions.slice(0, 5).map(r => r.revision_id));
  const visible = revisions.filter(r => included.includes(r.revision_id));
  const metrics: [string, (r: Row) => string | number | null][] = [
    ["Return", r => formatPercent(r.return_pct)],
    ["Buy and hold", r => formatPercent(r.buy_hold_pct)],
    ["Maximum drawdown", r => formatPercent(r.drawdown_pct)],
    ["Exposure", r => formatPercent(r.exposure_pct)],
    ["Trades", r => r.trade_count],
  ];
  return <>
    <p>Development backtests only. The open result comes first, followed by the newest matching run
      per saved revision. Holdout confirmations are excluded.</p>
    <p>{terms.venue} · {terms.pair} · {terms.tf} · {terms.bar_count} bars · {new Date(terms.first_bar_ms).toISOString()} to {new Date(terms.last_bar_ms).toISOString()}</p>
    <p>Starting cash {terms.starting_cash} · Fee {terms.fee_bps} bps · Slippage {terms.slippage_bps} bps × {terms.slippage_mult} · Engine {terms.engine_version}</p>
    <details>
      <summary>Choose revisions and inspect run identities</summary>
      <p>Dataset SHA-256 <code>{terms.data_manifest_sha256}</code></p>
      <p>Ordered bar times SHA-256 <code>{terms.clock_sha256}</code></p>
      {revisions.map((r, i) => <div key={r.revision_id}>
        <label>
          <input type="checkbox" disabled={!i} checked={included.includes(r.revision_id)}
            onChange={e => setIncluded(e.target.checked ? [...included, r.revision_id] : included.filter(v => v !== r.revision_id))} />
          {r.strategy_id} · {r.revision_id}
        </label>
        <p>Run ID <code>{r.run_id}</code></p>
        <p>Receipt SHA-256 <code>{r.receipt_sha256}</code></p>
      </div>)}
    </details>
    {revisions.length === 1 && <p>No other matching revision. Run a second saved revision with the same data, dates, starting cash and costs.</p>}
    <div className="kbot-revision-comparison__scroll" tabIndex={0} role="region" aria-label="Comparable revision metrics">
      <table className="kbot-research__per-year-table">
        <caption>{visible.length} of {revisions.length} comparable revisions</caption>
        <thead><tr><th scope="col">Backtest</th>{visible.map((r, i) =>
          <th key={r.revision_id} scope="col" title={r.revision_id}>
            {i ? r.strategy_id : "Open result"}<br />{r.revision_id.slice(0, 10)}
          </th>)}</tr></thead>
        <tbody>{metrics.map(([name, value]) =>
          <tr key={name}><th scope="row">{name}</th>
            {visible.map(r => <td key={r.revision_id}>{value(r) ?? "unknown"}</td>)}
          </tr>)}</tbody>
      </table>
    </div>
    <p>Simulated results. Looking at more revisions increases the risk of selecting a chance result.</p>
  </>;
}

export function RevisionComparison({ jobId }: { jobId: string }) {
  const [status, setStatus] = useState<"idle" | "reading" | "failed" | Table>("idle");
  const active = useRef<AbortController | null>(null);
  useEffect(() => () => active.current?.abort(), []);
  async function load() {
    const controller = new AbortController();
    active.current = controller;
    setStatus("reading");
    try {
      const data = await readJson<Table>("/api/v1/jobs/" + encodeURIComponent(jobId) + "/revision-comparison", controller.signal);
      if (!controller.signal.aborted) setStatus(checked(data, jobId) ? data : "failed");
    } catch {
      if (!controller.signal.aborted) setStatus("failed");
    }
  }
  return <section className="kbot-revision-comparison" aria-label="Revision comparison">
    <button type="button" disabled={status === "reading"} onClick={() => void load()}>
      {status === "reading" ? "Checking revisions…" : "Compare saved revisions"}
    </button>
    {status === "failed" && <p role="status">Comparison unavailable. Open a development backtest of a saved revision with recorded equity outside the locked holdout.</p>}
    {typeof status === "object" && <Revisions data={status} />}
  </section>;
}
