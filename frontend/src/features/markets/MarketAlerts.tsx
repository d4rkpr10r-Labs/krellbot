import { createContext, useContext, useEffect, useId, useMemo, useRef, useState, type Dispatch, type ReactNode, type SetStateAction } from "react";
import { plainTime } from "../../components/format/timeFormat";
import { PROVIDERS, type Book, type Market, type MarketPage, type Provider, type Snapshot } from "./client";
import {
  emptyAlerts, loadAlerts, observeMarkets, observeRuns, saveAlerts, thresholds,
  type Alerts, type RunSummary, type Settings,
} from "./marketAlertState";
import type { useSnapshot } from "./useSnapshot";
import "./MarketAlerts.css";

type Read<T> = ReturnType<typeof useSnapshot<T>>;
const Watch = createContext<{ settings: Settings; update: Dispatch<SetStateAction<Alerts>> } | null>(null);

// No reader of its own. Subscribe to the same observations that drive the
// current list, contract and paper cards, including their stale/busy gates.
export function useMarketWatch(source: "book" | "list" | "runs") {
  const settings = useContext(Watch)?.settings;
  if (!settings?.auto) return false;
  if (source === "runs") return Boolean(settings.runsSince);
  return Boolean(settings.cents || (source === "list" && settings.newSince));
}

function fresh(provider: Provider, snapshot: Snapshot) {
  return snapshot.origin === PROVIDERS[provider] + " public data" && snapshot.stale === false &&
    Number.isSafeInteger(snapshot.observed_at_ms) && snapshot.observed_at_ms > 0;
}

export function useMarketPageAlerts(provider: Provider, page: Read<MarketPage>, matches: Market[]) {
  const watch = useContext(Watch);
  useEffect(() => {
    if (!watch || !(watch.settings.cents || watch.settings.newSince) || !("value" in page)) return;
    const snapshot = page.value;
    if (!fresh(provider, snapshot) || snapshot.provider_busy) return;
    const rows = matches.filter(row => row.provider === provider && row.status === "open");
    watch.update(state => observeMarkets(state, rows, snapshot.observed_at_ms));
  }, [watch, page, provider, matches]);
}

export function useMarketBookAlerts(provider: Provider, market_id: string, book: Read<Book>) {
  const watch = useContext(Watch);
  useEffect(() => {
    if (!watch?.settings.cents || !("value" in book) || !fresh(provider, book.value)) return;
    const ask = book.value.yes_asks[0];
    if (!ask || !(Number(ask.quantity) > 0)) return;
    watch.update(state => observeMarkets(state, [{ provider, market_id, yes_ask: ask.price }], book.value.observed_at_ms));
  }, [watch, book, provider, market_id]);
}

export function usePaperRunAlerts(runs: Read<{ runs: RunSummary[] }>) {
  const watch = useContext(Watch);
  useEffect(() => {
    if (!watch?.settings.runsSince || !("value" in runs)) return;
    watch.update(state => observeRuns(state, runs.value.runs));
  }, [watch, runs]);
}

export function MarketAlerts({ children, tools }: { children: ReactNode; tools?: ReactNode }) {
  const id = useId();
  const [open, setOpen] = useState(false);
  const [state, update] = useState(loadAlerts);
  const [saved, setSaved] = useState(true);
  const previous = useRef(state);
  useEffect(() => {
    if (previous.current === state) return;
    previous.current = state;
    setSaved(saveAlerts(state));
  }, [state]);

  const { settings, items } = state;
  const watch = useMemo(() => ({ settings, update }), [settings]);
  const unread = items.filter(item => !item.read).length;
  const enabled = Boolean(settings.newSince || settings.runsSince || settings.cents);
  function change(patch: Partial<Settings>) {
    update(current => {
      const next = { ...current.settings, ...patch };
      if (!next.newSince && !next.runsSince && !next.cents) next.auto = false;
      return { ...current, settings: next, quotes: patch.cents === undefined ? current.quotes : [] };
    });
  }

  return <Watch.Provider value={watch}>
    <div className="market-tools">
      <section className="market-panel market-paper market-alerts" aria-label="Market alerts">
        <h2>
          <button type="button" aria-expanded={open} aria-controls={id} onClick={() => setOpen(!open)}>
            Market alerts
            <span className={unread ? "market-unread" : "market-note"}>
              {unread ? unread + " unread" : enabled ? settings.auto ? "Every minute" : "On refresh" : "Off"}
            </span>
          </button>
        </h2>
        <div id={id} className="market-paper-body" hidden={!open}>
          <div className="market-alert-rules">
            <label className="market-field">YES ask moves up or down
              <select value={settings.cents} onChange={event => change({ cents: Number(event.target.value) })}>
                <option value="0">Off</option>
                {thresholds.map(value => <option key={value} value={value}>{value}¢ or more</option>)}
              </select>
            </label>
            <label><input type="checkbox" checked={!!settings.newSince}
              onChange={event => change({ newSince: event.target.checked ? Date.now() : 0 })} />
              New contracts matching current filters</label>
            <label><input type="checkbox" checked={!!settings.runsSince}
              onChange={event => change({ runsSince: event.target.checked ? Date.now() : 0 })} />
              Paper strategy watch · latest decision only</label>
            <label><input type="checkbox" checked={settings.auto} disabled={!enabled}
              onChange={event => change({ auto: event.target.checked })} />
              Refresh every minute while Markets is visible</label>
          </div>
          <p className="market-note">Checks the current results or open contract and the latest paper decisions on refresh.
            Price moves start at the first fresh ask and reset after each alert. New matches need a listing or opening time after you enable alerts.</p>
          <p className="market-note">Use one Markets tab. Other tabs can overwrite settings or restore cleared alerts. The latest 30 alerts stay in this browser. Automatic refresh only reads data. It never runs a strategy.</p>
          {!saved && <p className="market-caution">Browser storage is unavailable. Changes may be lost when you leave Markets.</p>}
          {items.length ? <ul className="market-alert-inbox" aria-label="Recent alerts">
            {items.map(item => {
              const time = plainTime(item.time);
              return <li key={item.id}>
                <span>{!item.read && <strong>Unread · </strong>}{item.text}</span>
                <time className="market-note" dateTime={time.iso ?? undefined} title={time.iso ?? undefined}>{time.text}</time>
              </li>;
            })}
          </ul> : <p className="market-note">No alerts yet.</p>}
          <div className="market-controls">
            {unread > 0 && <button type="button" onClick={() => update(current => ({
              ...current, items: current.items.map(item => ({ ...item, read: true })),
            }))}>Mark all read</button>}
            {items.length > 0 && <button type="button" onClick={() => update(current => ({ ...current, items: [] }))}>Clear history</button>}
            {state !== emptyAlerts && <button type="button" onClick={() => update(emptyAlerts)}>Reset alerts</button>}
          </div>
        </div>
      </section>
      {tools}
    </div>
    {children}
  </Watch.Provider>;
}
