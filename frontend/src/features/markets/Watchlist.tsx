import { useState } from "react";
import { getCsrf } from "../../session";
import { plainTime } from "../../components/format/timeFormat";
import { PROVIDERS, type Market, type Provider } from "./client";
import { ContinuousCapture } from "./ContinuousCapture";
import { WatchCapture, WatchRecording } from "./WatchRecording";

type Item = Pick<Market, "market_id" | "title" | "provider">;
type List = { items: (Item & { saved_at_ms: number })[]; coverage: Record<Provider, number> };
type Change = (Item & { action: "save" }) | (Omit<Item, "title"> & { action: "remove" });

export function useWatchlist() {
  const [list, setList] = useState<List>();
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);

  async function update(change?: Change) {
    setBusy(true);
    setError(false);
    try {
      const response = await fetch("/api/v1/prediction-watchlist", {
        credentials: "same-origin", cache: "no-store", redirect: "error",
        ...(change && {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-Krellbot-CSRF": getCsrf() },
          body: JSON.stringify(change),
        }),
      });
      if (!response.ok) throw new Error();
      const next: List = await response.json();
      setList(next);
      setOpen(true);
    } catch {
      setList(undefined);
      setError(true);
    } finally {
      setBusy(false);
    }
  }
  return { list, open, busy, error, update, close: () => setOpen(false) };
}

type Watch = ReturnType<typeof useWatchlist>;

export function WatchAction({ watch, market }: { watch: Watch; market: Item }) {
  const { provider, market_id, title } = market;
  const saved = watch.list?.items.some(item => item.provider === provider && item.market_id === market_id);
  return <button type="button" disabled={saved || watch.busy} aria-label={(saved ? "Saved " : "Watch ") + title}
    onClick={() => watch.update({ action: "save", provider, market_id, title })}>
    {saved ? "Saved" : "Watch"}
  </button>;
}

export function Watchlist({ watch, url }: { watch: Watch; url: (item: Item) => string }) {
  const { list, busy, open, close, update } = watch;
  return <section className="market-panel" aria-label="Watchlist" data-market-tool="watch" aria-busy={busy}>
    <div className="market-controls">
      <button type="button" aria-expanded={open} disabled={busy} onClick={open ? close : () => update()}>
        {open ? "Close watchlist" : "Open watchlist"}
      </button>
      {list && <span role="status">Kalshi {list.coverage.kalshi} · Polymarket {list.coverage.polymarket}</span>}
    </div>
    {watch.error && <p role="alert">Watchlist unavailable. Reopen it to check what was saved.</p>}
    {open && list && <>
      <p className="market-note">{list.items.length
        ? "Saved contracts across all pages. Open a contract to check current rules, prices and book coverage."
        : "Watch a contract to keep it here across pages and restarts."} Saving a contract does not arm a run.</p>
      {list.items.length > 0 && <WatchCapture coverage={list.coverage} />}
      {list.items.length > 0 && <ContinuousCapture />}
      <ul className="market-list">{list.items.map(item => (
        <li className="market-watch-row" key={item.provider + ":" + item.market_id}>
          <div>
            <a href={url(item)}>{PROVIDERS[item.provider]} · {item.title}</a>
            <div className="market-note">{item.market_id} · Saved {plainTime(item.saved_at_ms).text}</div>
          </div>
          <button type="button" disabled={busy} aria-label={"Remove " + item.title}
            onClick={() => update({ action: "remove", provider: item.provider, market_id: item.market_id })}>Remove</button>
          <WatchRecording provider={item.provider} market_id={item.market_id} title={item.title} />
        </li>
      ))}</ul>
    </>}
  </section>;
}
