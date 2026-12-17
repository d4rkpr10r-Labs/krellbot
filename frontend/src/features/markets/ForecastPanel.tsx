import { SplitPreview } from "./SplitPreview";
import { useState } from "react";
import { LocalForecast, ModelEvidence } from "./LocalForecast";
import { getCsrf } from "../../session";

type Value = string | null;
type Coverage = {
  n: number; paired: number; unmatched: number; clusters: number;
};
export type Scores = Coverage & ({coverage_only: true} | {
  coverage_only?: false;
  comparison?: "inconclusive" | "lower_error";
  brier: Value; paired_brier: Value; midpoint_brier: Value; difference: Value;
  interval: [string, string] | null;
  deciles: { n: number; forecast: Value; observed: Value }[];
  spreads: { n: number; brier: Value; midpoint_brier: Value }[];
});
type Split = { state: "unlocked" } | ({
  sha256: string; test_count: number; purged: number; cutoff_ms: number; embargo_ms: number;
  train: Scores;
} & ({ state: "revealed"; test: Scores } | { state: "locked" }));
type Forecast = { source?: string; provider: string; market_id: string; horizon: string; outcome: string };
type Data = { split: Split; rows: Forecast[] };

function count(n: number) {
  return Number.isSafeInteger(n) && n >= 0;
}

function decimal(x: Value, min = 0) {
  return typeof x === "string" && /^-?\d+(\.\d+)?$/.test(x) && Number(x) >= min && Number(x) <= 1;
}

export function validScores(s: Scores, test = false) {
  const metric = (x: Value, n: number, min = 0) => n ? decimal(x, min) : x === null;
  const coverage = s && [s.n, s.paired, s.clusters, s.unmatched].every(count) &&
    s.paired + s.unmatched === s.n && s.clusters <= s.paired &&
    (s.clusters === 0) === (s.paired === 0);
  if (!coverage || s.coverage_only === true) return coverage;
  if (s.comparison !== undefined) {
    if (!test || s.n < 100 || s.clusters < 30 || 5 * s.paired < 4 * s.n) return false;
    if (s.comparison !== "inconclusive" && !(s.comparison === "lower_error" &&
      Number(s.interval?.[0]) > 0 && Number(s.difference) > 0 &&
      Number(s.midpoint_brier) > Number(s.paired_brier))) return false;
  }
  return metric(s.brier, s.n) &&
    metric(s.paired_brier, s.paired) && metric(s.midpoint_brier, s.paired) &&
    metric(s.difference, s.paired, -1) &&
    (s.interval === null || (s.clusters >= 2 && Array.isArray(s.interval) && s.interval.length === 2 &&
      s.interval.every(x => decimal(x, -1)) && Number(s.interval[0]) <= Number(s.interval[1]))) &&
    Array.isArray(s.deciles) && s.deciles.length === 10 &&
    s.deciles.every(d => count(d.n) && metric(d.forecast, d.n) && metric(d.observed, d.n)) &&
    s.deciles.reduce((n, d) => n + d.n, 0) === s.n &&
    Array.isArray(s.spreads) && s.spreads.length === 3 &&
    s.spreads.every(d => count(d.n) && metric(d.brier, d.n) && metric(d.midpoint_brier, d.n)) &&
    s.spreads.reduce((n, d) => n + d.n, 0) === s.paired;
}

function validSplit(s: Split) {
  return s.state === "unlocked" || ((s.state === "locked" || s.state === "revealed") &&
    /^[0-9a-f]{64}$/.test(s.sha256) && [s.test_count, s.purged, s.cutoff_ms, s.embargo_ms].every(count) &&
    s.cutoff_ms > s.embargo_ms && s.cutoff_ms <= 8.64e15 && validScores(s.train) &&
    (s.state === "locked" || (validScores(s.test, true) && s.test.n === s.test_count)));
}

const number = new Intl.NumberFormat("en", { maximumSignificantDigits: 5 });
function format(x: Value, percent = false) {
  return x === null ? "Unknown" : number.format(Number(x) * (percent ? 100 : 1)).replace("-", "−") +
    (percent ? "%" : "");
}

export function Report({ scores: s, label, test = false }: { scores: Scores; label: string; test?: boolean }) {
  if (s.coverage_only) return <section aria-label={label} className="forecast-report">
    <h3>{label}</h3>
    <p>Coverage only · {s.paired} of {s.n} scored forecasts matched a midpoint
      across {s.clusters} event groups. {s.unmatched} unmatched.</p>
    <p className="market-note">Comparison requires at least 100 scored forecasts,
      30 paired event groups and a matching midpoint for at least 80% of forecasts.</p>
  </section>;
  return <section aria-label={label} className="forecast-report">
    <h3>{label}</h3>
    {test && s.comparison && <p>{s.comparison === "lower_error"
      ? "Forecasts had lower error than the midpoint on this held-out sample. This does not predict returns."
      : "The held-out evidence does not establish lower forecast error."}</p>}
    <p>{s.paired} of {s.n} scored forecasts had a matching midpoint in {s.clusters} event groups.
      {" "}{s.unmatched} unmatched. Lower Brier scores mean smaller probability errors.</p>
    <dl className="market-facts">
      <dt>All forecasts</dt><dd>{format(s.brier)}</dd>
      <dt>Paired forecasts</dt><dd>{format(s.paired_brier)}</dd>
      <dt>Paired midpoints</dt><dd>{format(s.midpoint_brier)}</dd>
      <dt>Midpoint error minus forecast error</dt><dd>{format(s.difference)}</dd>
      <dt>95% interval, resampling event groups</dt>
      <dd>{s.interval ? s.interval.map(x => format(x)).join(" to ") : "Unknown"}</dd>
    </dl>
    <div className="forecast-grids">
      <table className="market-quotes"><caption>Calibration</caption>
        <thead><tr><th>YES range</th><th>Count</th><th>Mean</th><th>Observed</th></tr></thead>
        <tbody>{s.deciles.map((d,i) => <tr key={i}>
          <th scope="row">{10*i}–{10*i+10}%</th><td>{d.n}</td>
          <td>{format(d.forecast,true)}</td><td>{format(d.observed,true)}</td>
        </tr>)}</tbody>
      </table>
      <table className="market-quotes"><caption>Paired Brier scores by spread</caption>
        <thead><tr><th>Spread</th><th>Count</th><th>Forecast</th><th>Midpoint</th></tr></thead>
        <tbody>{s.spreads.map((d,i) => <tr key={i}>
          <th scope="row">{["≤ 2¢","> 2 to 5¢","> 5¢"][i]}</th><td>{d.n}</td>
          <td>{format(d.brier)}</td><td>{format(d.midpoint_brier)}</td>
        </tr>)}</tbody>
      </table>
    </div>
    <p className="market-note">Each range includes its lower bound. The last includes 100%.
      Empty ranges and missing intervals are unknown.</p>
  </section>;
}

async function request(path: string, change?: object) {
  const response = await fetch("/api/v1/prediction-forecasts" + path, {
    cache: "no-store", credentials: "same-origin", redirect: "error",
    ...(change && {method:"POST", body: JSON.stringify(change),
      headers: { "Content-Type":"application/json", "X-Krellbot-CSRF":getCsrf() }}),
  });
  if (!response.ok) throw new Error();
  return response.json();
}

export function ForecastPanel() {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [data, setData] = useState<Data>();
  const [consent, setConsent] = useState(false);

  const [registered, setRegistered] = useState(false);
  const [checkFailed, setCheckFailed] = useState(false);

  async function read(path?: string, body?: object, afterRegistration = false) {
    setCheckFailed(false);
    setRegistered(afterRegistration);
    setBusy(true);
    setOpen(true);
    setConsent(false);
    setData(undefined);
    try {
      if (path === "/observe") {
        try {
          await request(path, body);
        } catch {
          setCheckFailed(true);
        }
      } else if (path) await request(path, body);
      const split: Split = await request("/assessment/scores");
      if (!validSplit(split)) throw new Error();
      const rows: Forecast[] = (await request("")).forecasts;
      if (!Array.isArray(rows) || !rows.every(row => [row.provider, row.market_id, row.horizon, row.outcome]
        .every(x => typeof x === "string" && x.length))) throw new Error();
      setData({split, rows});
    } catch {
      setData(undefined);
    } finally {
      setBusy(false);
    }
  }

  const split = data?.split;
  return <section className="market-panel" aria-label="Forecasts" aria-busy={busy}>
    <div className="market-controls">
      <button type="button" aria-expanded={open} disabled={busy}
        onClick={() => open ? setOpen(false) : read()}>Forecast evaluation</button>
      {open && <button type="button" disabled={busy} onClick={() => read()}>Refresh forecasts</button>}
    </div>
    {open && registered && <p role="status">Forecast registered. Check Local declarations for its source and expiry.</p>}
    {open && (busy ? <p role="status">Checking local evidence…</p> : !data || !split
      ? <p role="alert">Forecast evidence unavailable. Check event coverage and refresh before trying again.</p>
      : <>
        {checkFailed && <p role="alert">Could not verify a fresh public outcome.
          Check the contract and try again. Current declarations are shown below.</p>}
        <p>Compare forecasts with the recorded YES midpoint. Simulated returns are separate in Paper runs.</p>
        <details>
          <summary>Local declarations ({data.rows.length})</summary>
          {split.state === "unlocked" && data.rows.some(row => row.provider === "polymarket") &&
            <p>Check Polymarket while the market is open to record its condition and both outcome tokens.
              Check again after resolution. A changed identity is disputed. Without earlier evidence,
              the result stays unresolved and outside the score.</p>}
          <ul className="market-list">{data.rows.map(({provider, market_id, horizon, outcome, ...rest}) =>
            <li key={JSON.stringify([provider, market_id, horizon])} className="market-watch-row">
              <div>
                <div>{provider} · {market_id} · {horizon} · {outcome}</div>
                <ModelEvidence row={rest} />
              </div>
              {split.state === "unlocked" && (outcome === "pending" || outcome === "settled") &&
                <button type="button" onClick={() => read("/observe", {provider, market_id})}>
                  {outcome === "pending" ? "Check" : "Recheck"} outcome for {market_id}</button>}
            </li>)}</ul>
        </details>
        {split.state === "unlocked" ? <>
          <LocalForecast request={request} refresh={() => void read(undefined, undefined, true)} />
          <SplitPreview rows={data.rows.length} refresh={() => void read()} />
        </> : <>
          <p>Cutoff {new Date(split.cutoff_ms).toISOString()} · {split.embargo_ms/60000} min embargo
            {" "}· {split.purged} purged · {split.test_count} held out</p>
          <p className="market-note">Frozen sample <code>{split.sha256}</code></p>
          <Report label="Training forecasts" scores={split.train} />
          {split.state === "revealed" ? <Report test label="Test forecasts" scores={split.test} /> :
            <div className="market-controls">
              <label><input type="checkbox" checked={consent} onChange={e => setConsent(e.target.checked)} />
                I have finished fitting. Revealing the test sample is permanent.</label>
              <button type="button" disabled={!consent}
                onClick={() => read("/split", {reveal: split.sha256})}>Reveal test scores</button>
            </div>}
        </>}
      </>)}
  </section>;
}
