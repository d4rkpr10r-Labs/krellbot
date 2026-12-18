import { useState } from "react";
import { formatPrice, formatQuantity } from "../../components/format/decimalFormat";
import { plainTime } from "../../components/format/timeFormat";
import { PROVIDERS, type Provider } from "./client";
import { useSnapshot } from "./useSnapshot";
import "./MarketResearch.css";

type Point = { at_ms: number; yes_price: string; quantity?: string };
type History = {
  provider: Provider; market_id: string; origin: string; resource: "trades" | "prices";
  rows: Point[]; complete?: boolean; period_minutes: number | null;
};

function PricePath({ rows, period }: { rows: Point[]; period: number | null }) {
  const [cursor, setCursor] = useState<number | null>(null);
  const index = Math.min(cursor ?? rows.length - 1, rows.length - 1);
  const selected = rows[index];
  const first = rows[0].at_ms, last = rows[rows.length - 1].at_ms;
  const x = (row: Point) => last === first ? 300 : 600 * (row.at_ms - first) / (last - first);
  const y = (row: Point) => 120 * (1 - Number(row.yes_price));
  // Split sampled history at missing intervals. Trades have irregular times.
  const path = rows.map((row, i) => {
    const gap = i === 0 || (period && row.at_ms - rows[i - 1].at_ms > 1.5 * period * 60000);
    return (gap ? "M" : "L") + x(row) + " " + y(row);
  }).join(" ");
  const when = plainTime(selected.at_ms);
  return <figure className="market-path">
    <figcaption>
      <strong title={selected.yes_price}>YES {formatPrice(selected.yes_price)}</strong>
      {selected.quantity && <span>{formatQuantity(selected.quantity)} contracts</span>}
      <time dateTime={when.iso ?? undefined} title={when.iso ?? undefined}>{when.text}</time>
    </figcaption>
    <div className="market-path-grid">
      <div className="market-note" aria-hidden="true"><span>1</span><span>0.5</span><span>0</span></div>
      <svg viewBox="0 -3 600 126" preserveAspectRatio="none" role="img"
        aria-label={"Historical YES prices, " + rows.length + " observations from " + formatPrice(rows[0].yes_price)
          + " to " + formatPrice(rows[rows.length - 1].yes_price)}>
        <path d="M0 0H600M0 60H600M0 120H600" stroke="var(--line)" />
        <path d={path} stroke="var(--accent)" fill="none" strokeWidth="2" strokeLinejoin="round"
          strokeLinecap="round" vectorEffect="non-scaling-stroke" />
        {period && rows.map(row => <circle key={row.at_ms} cx={x(row)} cy={y(row)} r="1.5" fill="var(--accent)" />)}
        <path d={"M" + x(selected) + " 0v120"} stroke="var(--text-secondary)" strokeDasharray="4 4" />
        <circle cx={x(selected)} cy={y(selected)} r="4" fill="var(--text)" />
      </svg>
    </div>
    {rows.length > 1 && <input type="range" min={0} max={rows.length - 1} value={index}
      aria-label="Inspect YES prices" aria-valuetext={when.text + " · " + selected.yes_price}
      onChange={event => setCursor(event.currentTarget.valueAsNumber)} />}
    <div className="market-heading market-note"><span>{plainTime(first).text}</span><span>{plainTime(last).text}</span></div>
  </figure>;
}

function Activity({ provider, market }: { provider: Provider; market: string }) {
  const [hours, setHours] = useState(24);
  const [end, setEnd] = useState(() => Math.floor(Date.now() / 1000));
  const resource = provider === "kalshi" ? "trades" : "prices";
  const query = new URLSearchParams({ provider, resource, start_ts: String(end - hours * 3600), end_ts: String(end) });
  const result = useSnapshot<History>("/api/v1/markets/prediction/" + encodeURIComponent(market) + "/history?" + query, 0);
  const data = "value" in result && result.value.provider === provider && result.value.market_id === market &&
    result.value.resource === resource && Array.isArray(result.value.rows) ? result.value : null;
  return <div className="market-research">
    <div className="market-heading">
      <div className="market-controls" role="group" aria-label="History window">
        {[6, 24, 168].map(value => <button type="button" key={value} aria-pressed={hours === value}
          onClick={() => { setHours(value); setEnd(Math.floor(Date.now() / 1000)); }}>
          {value === 168 ? "7 days" : value + " hours"}
        </button>)}
      </div>
      <button type="button" disabled={result.loading} onClick={() => setEnd(Math.floor(Date.now() / 1000))}>Refresh prices</button>
    </div>
    {result.loading ? <p role="status">Loading price history…</p>
      : !data ? <p role="alert">{"error" in result ? result.error : "Price history unavailable."}</p>
      : <>
        <p className="market-note">{PROVIDERS[provider]} · {data.origin} · {data.rows.length} {resource === "trades"
          ? "reported trades" : "YES token samples at " + data.period_minutes + "-minute intervals"}.
          {" "}These market prices show past activity. Use recorded depth for replay.</p>
        {data.complete === false && <p className="market-caution">Partial history. Try a shorter window for more coverage.</p>}
        {data.rows.length ? <>
          <PricePath key={hours + "-" + end} rows={data.rows} period={data.period_minutes} />
          <details><summary>Latest observations</summary>
            <div className="market-table"><table><thead><tr><th scope="col">Local time</th><th scope="col">YES price</th>
              {resource === "trades" && <th scope="col">Contracts</th>}</tr></thead>
              <tbody>{data.rows.slice(-5).reverse().map((row, i) => <tr key={i}>
                <th scope="row" title={plainTime(row.at_ms).iso ?? undefined}>{plainTime(row.at_ms).text}</th>
                <td>{formatPrice(row.yes_price)}</td>
                {resource === "trades" && <td>{row.quantity && formatQuantity(row.quantity)}</td>}
              </tr>)}</tbody>
            </table></div>
          </details>
        </> : <p role="status">No prices returned for this window.</p>}
      </>}
  </div>;
}

export function PriceHistory({ provider, market }: { provider: Provider; market: string }) {
  const [open, setOpen] = useState(false);
  return <details className="market-panel" onToggle={e => setOpen(e.currentTarget.open)}>
    <summary>YES price history and recent activity</summary>
    {open && <Activity provider={provider} market={market} />}
  </details>;
}
