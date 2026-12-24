import { PriceWindow, previewWindow, type Preview } from "./PriceWindow";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { plainTime } from "../../components/format/timeFormat";
import { readJson } from "./client";

type Trade = { trade_id: string; at_ms: number; yes_price: string; no_price: string; quantity: string };
type Candle = { at_ms: number; open: string | null; high: string | null; low: string | null; close: string | null; volume: string };
type History = {
  provider: "kalshi"; market_id: string; origin: string; start_ts: number; end_ts: number; period_minutes: number | null;
  sources: string[]; first_ms: number | null; last_ms: number | null; complete: boolean;
  gaps: { start_ts: number; end_ts: number; reason: string }[]; limitations: string[];
} & ({ resource: "trades"; rows: Trade[] } | { resource: "candles"; rows: Candle[] });

function localTime(at: number) {
  return new Date(at - new Date(at).getTimezoneOffset() * 60_000).toISOString().slice(0, 16);
}

function stamp(at: number) {
  const time = plainTime(at);
  return <time dateTime={time.iso ?? undefined} title={time.iso ?? undefined}>{time.text}</time>;
}

function HistoryResult({ history }: { history: History }) {
  function download() {
    const url = URL.createObjectURL(new Blob([JSON.stringify(history, null, 2) + "\n"], { type: "application/json" }));
    const link = document.createElement("a");
    link.href = url; link.download = [history.market_id, history.resource, history.start_ts, history.end_ts].join("-") + ".json";
    try { link.click(); } finally { window.setTimeout(() => URL.revokeObjectURL(url), 1000); }
  }
  return <section className="market-result" aria-label="Historical data result">
    <h3>{history.market_id} · {history.resource === "trades" ? "Historical trades" : history.period_minutes + "-minute candles"}</h3>
    <p>{history.origin} · {history.sources.length ? history.sources.join(" + ") : "No source rows"} · {history.complete ? "Complete request" : "Partial history"}</p>
    <p>Requested {stamp(history.start_ts * 1000)} – {stamp(history.end_ts * 1000)}.</p>
    <p>{history.rows.length} {history.rows.length === 1 ? "row" : "rows"} returned.{history.first_ms !== null && history.last_ms !== null && <> First {stamp(history.first_ms)} · Last {stamp(history.last_ms)}.</>}</p>
    {history.gaps.length > 0 && <details><summary>Coverage gaps ({history.gaps.length})</summary>
      <ul>{history.gaps.map((gap, i) => <li key={i}>{stamp(gap.start_ts * 1000)} – {stamp(gap.end_ts * 1000)} · {gap.reason.replaceAll("_", " ")}</li>)}</ul>
    </details>}
    {history.limitations.length > 0 && <ul>{history.limitations.map((limitation, i) => <li key={i}>{limitation}</li>)}</ul>}
    {history.rows.length > 0 && <div className="market-table"><table><caption>First {Math.min(10, history.rows.length)} rows</caption>
      <thead><tr><th scope="col">Time</th>{(history.resource === "trades" ? ["YES", "NO", "Contracts"] : ["Open", "High", "Low", "Close", "Volume"]).map(name => <th key={name} scope="col">{name}</th>)}</tr></thead>
      <tbody>{history.resource === "trades"
        ? history.rows.slice(0, 10).map(trade => <tr key={trade.trade_id}><th scope="row">{stamp(trade.at_ms)}</th><td>{trade.yes_price}</td><td>{trade.no_price}</td><td>{trade.quantity}</td></tr>)
        : history.rows.slice(0, 10).map(candle => <tr key={candle.at_ms}><th scope="row">{stamp(candle.at_ms)}</th>{[candle.open, candle.high, candle.low, candle.close, candle.volume].map((value, i) => <td key={i}>{value ?? "—"}</td>)}</tr>)}</tbody>
    </table></div>}
    <button type="button" onClick={download}>Download full history JSON</button>
  </section>;
}

export function KalshiHistory({ market = "" }: { market?: string }) {
  const [resource, setResource] = useState("trades");
  const [defaults] = useState(() => ({ start: localTime(Date.now() - 86400000), end: localTime(Date.now()) }));
  const [result, setResult] = useState<History | null>(null);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [saving, setSaving] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const request = useRef<AbortController | null>(null);
  useEffect(() => () => request.current?.abort(), []);
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (request.current) return;
    setError(""); setResult(null); setPreview(null);
    const fields = new FormData(event.currentTarget);
    const id = String(fields.get("ticker")).trim();
    const start = Math.floor(Date.parse(String(fields.get("from"))) / 1000);
    const end = Math.floor(Date.parse(String(fields.get("to"))) / 1000);
    const period = Number(fields.get("period"));
    if (!/^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$/.test(id) || !Number.isSafeInteger(start) || start < 0 || !Number.isSafeInteger(end) || end <= start || end - start > 7 * 86400) {
      setError("Enter a Kalshi ticker and a time range of up to seven days."); return;
    }
    if (resource !== "trades" && Math.ceil((end - start) / (period * 60)) > 1500) {
      setError("Choose a shorter range or a longer interval to request up to 1,500 candles."); return;
    }
    const query = new URLSearchParams({ provider: "kalshi", resource, start_ts: String(start), end_ts: String(end) });
    if (resource === "candles") query.set("period_minutes", String(period));
    const controller = new AbortController();
    request.current = controller; setBusy(true);
    try {
      if (resource === "window") {
        const summary = await previewWindow({ market_id: id, start_ts: start, end_ts: end, period_minutes: period }, controller.signal);
        if (!controller.signal.aborted) setPreview(summary);
        return;
      }
      const data = await readJson<History>("/api/v1/markets/prediction/" + encodeURIComponent(id) + "/history?" + query, controller.signal);
      if (!controller.signal.aborted) setResult(data);
    } catch (cause) { if (!controller.signal.aborted) setError(cause instanceof Error ? cause.message : "Unable to load historical data."); }
    finally { request.current = null; if (!controller.signal.aborted) setBusy(false); }
  }
  return <details className="market-panel market-history"><summary>Historical trades and candles</summary>
    <p className="market-note">Look up to seven days of trades or candles for an active or retired Kalshi ticker. Paper replay needs recorded order books.</p>
    <form className="market-arm" onSubmit={submit} onChange={() => { setResult(null); setError(""); setPreview(null); }}>
      <fieldset disabled={busy || saving}><legend>History request</legend>
        <label>Kalshi ticker<input name="ticker" defaultValue={market} required maxLength={128} /></label>
        <label>Historical data<select value={resource} onChange={event => setResource(event.target.value)}>
          <option value="trades">Trades</option><option value="candles">Candles</option><option value="window">Trades and candles together</option></select></label>
        {resource !== "trades" && <label>Candle interval<select name="period" defaultValue="60">
          <option value="1">1 minute</option><option value="60">1 hour</option><option value="1440">1 day</option>
        </select></label>}
        <label>History starts (local time)<input type="datetime-local" name="from" required defaultValue={defaults.start} /></label>
        <label>History ends (local time)<input type="datetime-local" name="to" required defaultValue={defaults.end} /></label>
      </fieldset>
      <button type="submit" disabled={busy || saving}>{resource === "window" ? "Preview data window" : "Load history"}</button>
    </form>
    {busy && <p role="status">Loading historical data…</p>}
    {error && <p role="alert">{error}</p>}
    {preview && <PriceWindow preview={preview} saving={setSaving} />}
    {result && <HistoryResult history={result} />}
  </details>;
}
