import { useEffect, useRef, useState } from "react";
import { formatPrice, formatQuantity, groupThousands } from "../../components/format/decimalFormat";
import { marketPath, readJson, type Market, type MarketDetail, type Provider } from "./client";
import { groupNames, thresholds, validLimit, type BrowseState } from "./discovery";

export type EventLabels = Map<string, Pick<Market, "category" | "series_ticker" | "title">>;

function EventLookup({ rows, onLabels }: { rows: Market[]; onLabels: (values: EventLabels) => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const pending = useRef<AbortController | null>(null);
  useEffect(() => () => pending.current?.abort(), []);
  // Kalshi only provides categories on a series. One detail per distinct event
  // is sufficient. Make the extra reads explicit, sequential and bounded.
  const missing = new Map(rows.filter(m => m.event_ticker && !m.category).map(m => [m.event_ticker!, m]));
  if (!missing.size) return null;
  async function load() {
    if (pending.current) return;
    const controller = new AbortController();
    pending.current = controller;
    setBusy(true);
    setError("");
    const values: EventLabels = new Map();
    try {
      for (const [event, row] of Array.from(missing).slice(0, 5)) {
        const detail = await readJson<MarketDetail>(marketPath("kalshi", row.market_id), controller.signal);
        if (controller.signal.aborted) return;
        if (detail.provider !== "kalshi" || detail.market_id !== row.market_id || detail.event_ticker !== event ||
            !detail.category || detail.stale) throw new Error("Category unavailable. Try refreshing the list.");
        values.set(event, { category: detail.category, title: detail.title, series_ticker: detail.series_ticker });
      }
    } catch (e) {
      if (!controller.signal.aborted) setError(e instanceof Error ? e.message : "Could not load categories.");
    } finally {
      if (!controller.signal.aborted) {
        if (values.size) onLabels(values);
        setBusy(false);
      }
      pending.current = null;
    }
  }
  return <div className="market-controls">
    <button type="button" onClick={() => void load()} disabled={busy}>{busy ? "Looking up…" : "Load categories"}</button>
    <span className="market-note">Checks up to five events at a time. {missing.size} remaining.</span>
    {error && <span role="alert">{error}</span>}
  </div>;
}

export function DiscoveryFilters({ provider, filters, onFilter, rows, onLabels, canLookUp }: {
  provider: Provider; filters: BrowseState; onFilter: (next: BrowseState) => void;
  rows: Market[]; onLabels: (values: EventLabels) => void; canLookUp: boolean;
}) {
  const { search, group } = filters;
  const groups = [...new Set(rows.flatMap(groupNames))].sort();
  const active = [...thresholds, "opened", "closing"].filter(key => filters[key as keyof BrowseState]).length;
  const unit = provider === "kalshi" ? "contracts" : "dollars";
  const labels = { volume: "Min. volume", liquidity: "Min. liquidity", spread: "Max. YES spread (0–1)" };
  return <>
    <div className="market-filters">
      <label className="market-field">Search this page
        <input type="search" placeholder="Question, outcome or ID" value={search}
          onChange={e => onFilter({ ...filters, search: e.target.value })} />
      </label>
      {(groups.length > 0 || group) && <label className="market-field">Category, series or event
        <select value={group} onChange={event => onFilter({ ...filters, group: event.target.value })}>
          <option value="">All groups</option>
          {group && !groups.includes(group) && <option value={group}>{group}</option>}
          {groups.map(name => <option key={name}>{name}</option>)}
        </select>
      </label>}
      <label className="market-field">Sort by
        <select value={filters.sort} onChange={event => onFilter({ ...filters, sort: event.target.value })}>
          <option value="">Default order</option>
          <option value="volume">Highest volume</option>
          <option value="volume_24h">Highest 24h volume</option>
          <option value="liquidity">Most liquidity</option>
          <option value="spread">Tightest YES spread</option>
          <option value="yes_ask">Lowest YES ask</option>
          <option value="opened">Newest first</option>
          <option value="closing">Earliest close</option>
        </select>
      </label>
    </div>
    <details className="market-advanced">
      <summary>Activity and timing filters{active ? " · " + active + " active" : ""}</summary>
      {provider === "kalshi" && canLookUp && <EventLookup rows={rows} onLabels={onLabels} />}
      <div className="market-filters">
        {thresholds.map(key => <label className="market-field" key={key}>{labels[key]}
          <input inputMode="decimal" placeholder={key === "spread" ? "Any" : "Any · " + unit} maxLength={31}
            value={filters[key]} onChange={event => onFilter({ ...filters, [key]: event.target.value })}
            aria-invalid={!validLimit(key, filters[key])} />
          {!validLimit(key, filters[key]) && <span className="market-caution">{key === "spread"
            ? "Enter a decimal between 0 and 1." : "Enter a nonnegative decimal."}</span>}
        </label>)}
        {(["opened", "closing"] as const).map(key => <label key={key} className="market-field">
          {key === "opened" ? "Listed in the past" : "Closes in the next"}
          <select value={filters[key]} onChange={event => onFilter({ ...filters, [key]: event.target.value })}>
            <option value="">Any time</option>
            <option value="1">1 hour</option>
            <option value="24">24 hours</option>
            <option value="168">7 days</option>
            <option value="720">30 days</option>
          </select>
        </label>)}
      </div>
      <p className="market-note">{provider === "kalshi"
        ? "Volume counts contracts. Liquidity counts contracts displayed at the best YES bid and ask."
        : "Volume and liquidity use the dollar amounts reported by Polymarket."} Times are relative to this snapshot. Listings use the opening time when creation time is missing. Closing can precede resolution. Filters exclude unknown values.</p>
    </details>
  </>;
}

export function metric(value: string | undefined) {
  return value === undefined ? "—" : groupThousands(formatQuantity(value) ?? "—");
}

export function Statistics({ market }: { market: Market }) {
  return <span className="market-stats">
    <span title={market.yes_ask}>YES ask <strong>{market.yes_ask && formatPrice(market.yes_ask) || "—"}</strong></span>
    <span title={market.spread}>Spread <strong>{market.spread && formatPrice(market.spread) || "—"}</strong></span>
    <span title={market.volume}>Volume <strong>{metric(market.volume)}</strong></span>
    <span title={market.liquidity}>Liquidity <strong>{metric(market.liquidity)}</strong></span>
  </span>;
}
