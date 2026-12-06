import { useEffect, useRef, useState, type MouseEvent, type ReactNode } from "react";
import { DisclosureSection } from "../../components/disclosure/DisclosureSection";
import { formatPrice, formatQuantity } from "../../components/format/decimalFormat";
import { plainTime } from "../../components/format/timeFormat";
import { marketPath, PROVIDERS, type Book, type Level, type MarketDetail, type MarketPage, type Provider, type Snapshot } from "./client";
import { useSnapshot } from "./useSnapshot";
import { ArmPredictionRun, PredictionRunsPanel } from "./PaperMarkets";
import { PredictionReplay } from "./PredictionReplay";
import { KalshiHistory } from "./KalshiHistory";
import "./MarketsView.css";

type Location = { provider: Provider; market: string | null; invalid?: boolean };
function locationFromUrl(): Location {
  const params = new URLSearchParams(window.location.search);
  const provider = params.get("provider") ?? "kalshi";
  const market = params.get("market") || null;
  if (provider !== "kalshi" && provider !== "polymarket") return { provider: "kalshi", market: null, invalid: true };
  const pattern = provider === "kalshi" ? /^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$/ : /^[1-9][0-9]{0,19}$/;
  return { provider, market, invalid: market !== null && !pattern.test(market) };
}

function marketUrl({ provider, market }: Location): string {
  const url = new URL(window.location.href);
  url.searchParams.set("view", "markets");
  url.searchParams.set("provider", provider);
  if (market) url.searchParams.set("market", market);
  else url.searchParams.delete("market");
  return url.pathname + url.search + url.hash;
}

type Navigate = (location: Location) => void;
function MarketLink({ to, navigate, children }: { to: Location; navigate: Navigate; children: ReactNode }) {
  function open(event: MouseEvent<HTMLAnchorElement>) {
    if (event.button === 0 && !event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey) {
      event.preventDefault();
      navigate(to);
    }
  }
  return <a href={marketUrl(to)} onClick={open}>{children}</a>;
}

function Stamp({ time }: { time?: string | number | null }) {
  const value = plainTime(typeof time === "string" ? Date.parse(time) : time);
  return value.iso ? <time dateTime={value.iso} title={value.iso}>{value.text}</time> : <>Unavailable</>;
}

/** "45 s", "4 min", "3 h" or "2 days". */
function ageText(ms: number): string {
  const seconds = Math.max(0, Math.floor(ms / 1000));
  if (seconds < 60) return `${seconds} s`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes} min`;
  const hours = Math.floor(minutes / 60);
  return hours < 48 ? `${hours} h` : `${Math.floor(hours / 24)} days`;
}

/** How long ago a snapshot was read, kept current while it stays on screen. */
function Age({ observed }: { observed: number }) {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 15_000);
    return () => clearInterval(timer);
  }, []);
  return <>{ageText(now - observed)} old</>;
}

/** With `aged`, a stale snapshot, or the last list a busy provider left (`busy`), also shows its age. */
function Source({ snapshot, aged = false, busy = false }: { snapshot: Snapshot; aged?: boolean; busy?: boolean }) {
  return <p className={snapshot.stale ? "market-caution" : "market-source"}>
    {snapshot.origin} · {snapshot.stale ? "Stale snapshot" : "Snapshot"} · <Stamp time={snapshot.observed_at_ms} />
    {aged && (snapshot.stale || busy) && <> · <Age key={snapshot.observed_at_ms} observed={snapshot.observed_at_ms} /></>}
  </p>;
}

function Browse({ provider, navigate }: { provider: Provider; navigate: Navigate }) {
  const [search, setSearch] = useState("");
  const [group, setGroup] = useState<string>("");
  const [pages, setPages] = useState<string[]>([""]);
  const [revision, setRevision] = useState(0);
  // While the server serves the last list a busy provider left, the list is read again on a timer.
  const page = useSnapshot<MarketPage>(marketPath(provider, undefined, false, pages[pages.length - 1]), revision, true);
  const needle = search.trim().toLowerCase();
  const loaded = !page.loading && "value" in page ? page.value.markets : [];
  const groupNames = (market: MarketPage["markets"][number]) => [market.category, market.series_ticker, market.event_ticker].filter((name): name is string => Boolean(name));
  const groups = [...new Set(loaded.flatMap(groupNames))].sort();
  const matches = loaded.filter(
    market => [market.title, market.market_id, market.category, market.series_ticker, market.event_ticker]
      .some(text => text?.toLowerCase().includes(needle)) && (!group || groupNames(market).includes(group)),
  );
  return <section className="market-panel" aria-label="Market browser">
    <div className="market-heading"><h2 data-market-destination tabIndex={-1}>Browse contracts</h2>
      <button type="button" onClick={() => setRevision(n => n + 1)}>Refresh list</button>
    </div>
    <label className="market-field">Search this page
      <input type="search" value={search} onChange={e => setSearch(e.target.value)} />
    </label>
    {groups.length > 0 && <label className="market-field">Category, series or event on this page
      <select value={group} onChange={event => setGroup(event.target.value)}>
        <option value="">All groups</option>{groups.map(name => <option key={name}>{name}</option>)}
      </select>
    </label>}
    {page.loading ? <p role="status">Loading markets…</p> : "error" in page ? <p role="alert">{page.error}</p> : <>
      <Source snapshot={page.value} aged busy={page.value.provider_busy === true} />
      {matches.length === 0
        ? <p role="status">{page.value.markets.length ? "No contracts on this page match your search." : "No contracts on this page."}</p>
        : <ul className="market-list">{matches.map(market =>
          <li key={market.market_id}>
            <MarketLink navigate={navigate} to={{ provider, market: market.market_id }}>{market.title}</MarketLink>
            <span>{market.status} · Closes <Stamp time={market.close_time} /></span>
          </li>)}</ul>}
      {(pages.length > 1 || page.value.next_cursor) && <div className="market-controls">
        <button type="button" disabled={pages.length === 1} onClick={() => { setPages(old => old.slice(0, -1)); setGroup(""); }}>Previous page</button>
        <span>Page {pages.length}</span>
        <button type="button" disabled={!page.value.next_cursor || pages.includes(page.value.next_cursor)}
          onClick={() => { if (page.value.next_cursor) { setPages([...pages, page.value.next_cursor]); setGroup(""); } }}>Next page</button>
      </div>}
    </>}
  </section>;
}

function QuoteRows({ label, levels }: { label: string; levels: Level[] }) {
  const best = levels[0];
  return <tr><th scope="row">{label}</th>
    <td title={best?.price}>{best ? formatPrice(best.price) : "No quote"}</td>
    <td title={best?.quantity}>{best ? formatQuantity(best.quantity) : "—"}</td>
  </tr>;
}

function OrderBook({ book }: { book: Book }) {
  const sides = [
    ["Buy YES", book.yes_asks], ["Sell YES", book.yes_bids],
    ["Buy NO", book.no_asks], ["Sell NO", book.no_bids],
  ] as const;
  return <>
    <Source snapshot={book} />
    <table><caption>Best prices per contract, from 0 to 1</caption>
      <thead><tr><th scope="col">Side</th><th scope="col">Market price</th><th scope="col">Contracts available</th></tr></thead>
      <tbody>{sides.map(([label, levels]) => <QuoteRows key={label} label={label} levels={levels} />)}</tbody>
    </table>
    {sides.some(([, levels]) => levels.length > 1) && <DisclosureSection bare title="Order book depth">
      {sides.filter(([, levels]) => levels.length > 0).map(([label, levels]) => <div key={label}>
        <h3>{label}</h3>
        <ol>{levels.map(level => <li key={level.price}>{formatQuantity(level.quantity)} contracts at {formatPrice(level.price)}</li>)}</ol>
      </div>)}
    </DisclosureSection>}
  </>;
}

function Contract({ provider, market, navigate, onStarted }: { provider: Provider; market: string; navigate: Navigate; onStarted: () => void }) {
  const [revision, setRevision] = useState(0);
  const detail = useSnapshot<MarketDetail>(marketPath(provider, market), revision);
  const book = useSnapshot<Book>(marketPath(provider, market, true), revision);
  return <>
    <div className="market-heading">
      <MarketLink to={{ provider, market: null }} navigate={navigate}>Back to {PROVIDERS[provider]} contracts</MarketLink>
      <button type="button" onClick={() => setRevision(n => n + 1)}>Refresh market</button>
    </div>
    <section className="market-panel" aria-label="Contract details" data-market-destination tabIndex={-1}>
      {detail.loading ? <p role="status">Loading market details…</p> : "error" in detail ? <p role="alert">{detail.error}</p> : <>
        <h2>{detail.value.title}</h2>
        <Source snapshot={detail.value} />
        <dl className="market-facts">
          {detail.value.category && <div><dt>Category</dt><dd>{detail.value.category}</dd></div>}
          {detail.value.series_ticker && <div><dt>Series</dt><dd>{detail.value.series_ticker}</dd></div>}
          {detail.value.event_ticker && <div><dt>Event</dt><dd>{detail.value.event_ticker}</dd></div>}
          {detail.value.yes_label && <div><dt>YES outcome</dt><dd>{detail.value.yes_label}</dd></div>}
          <div><dt>Contract ID</dt><dd>{market}</dd></div>
          <div><dt>Status</dt><dd>{detail.value.status}</dd></div>
          <div><dt>Closes</dt><dd><Stamp time={detail.value.close_time} /></dd></div>
          {detail.value.open_time && <div><dt>Opens</dt><dd><Stamp time={detail.value.open_time} /></dd></div>}
          {detail.value.expected_expiration_time && <div><dt>Expected expiration</dt><dd><Stamp time={detail.value.expected_expiration_time} /></dd></div>}
        </dl>
        {detail.value.eligible !== undefined && <p>{detail.value.eligible ? "Eligible for paper evaluation." : "Ineligible for paper evaluation."} {detail.value.eligibility_reasons?.join(" · ")}</p>}
        <DisclosureSection title="Resolution rules" bare>
          <p className="market-rules">{detail.value.rules || "The provider has not supplied rules."}</p>
          {Boolean(detail.value.settlement_sources?.length) && <ul aria-label="Resolution sources">
            {detail.value.settlement_sources?.map((source, index) => <li key={index}>{source.name} {source.url}</li>)}
          </ul>}
          {detail.value.resolution_source && <p>Resolution source · {detail.value.resolution_source}</p>}
        </DisclosureSection>
      </>}
    </section>
    <section className="market-panel" aria-label="Order book">
      <h2>YES and NO quotes</h2>
      {book.loading ? <p role="status">Loading order book…</p> : "error" in book ? <p role="alert">{book.error}</p> : <OrderBook book={book.value} />}
    </section>
    <ArmPredictionRun provider={provider} market={market} onStarted={onStarted}
      canArm={!detail.loading && "value" in detail && !detail.value.stale && detail.value.origin !== "Fixture"
        && detail.value.status === "open" && detail.value.eligible !== false} />
    <PredictionReplay provider={provider} market_id={market} />
  </>;
}

export function MarketsView() {
  const [started, setStarted] = useState(0);
  const [location, setLocation] = useState(locationFromUrl);
  const view = useRef<HTMLDivElement>(null);
  const focusDestination = useRef(false);
  useEffect(() => {
    if (focusDestination.current) {
      focusDestination.current = false;
      view.current?.querySelector<HTMLElement>("[data-market-destination]")?.focus();
    }
  }, [location]);
  useEffect(() => {
    const sync = () => { focusDestination.current = true; setLocation(locationFromUrl()); };
    window.addEventListener("popstate", sync);
    return () => window.removeEventListener("popstate", sync);
  }, []);
  const navigate = (next: Location, moveFocus = true) => {
    focusDestination.current = moveFocus;
    window.history.pushState(window.history.state, "", marketUrl(next));
    setLocation(next);
  };
  return <div className="market-view" ref={view}>
    <div className="kbot-shell__pagehead">
      <div><h1 className="kbot-shell__heading">Markets</h1>
        <p className="kbot-shell__pagesub">Prediction markets · Read-only public feeds · Paper trading</p></div>
      <label className="market-field">Provider
        <select value={location.provider} onChange={e => navigate({ provider: e.target.value as Provider, market: null }, false)}>
          {Object.entries(PROVIDERS).map(([id, name]) => <option key={id} value={id}>{name}</option>)}
        </select>
      </label>
    </div>
    {location.invalid
      ? <section className="market-panel"><p role="alert">This link has an unknown provider or contract ID.</p>
        <MarketLink to={{ provider: location.provider, market: null }} navigate={navigate}>Browse {PROVIDERS[location.provider]} contracts</MarketLink>
      </section>
      : location.market
      ? <Contract key={location.provider + ":" + location.market} {...location} market={location.market} navigate={navigate} onStarted={() => setStarted(n => n + 1)} />
      : <Browse key={location.provider} provider={location.provider} navigate={navigate} />}
    {!location.invalid && location.provider === "kalshi" && <KalshiHistory key={location.market ?? ""} market={location.market ?? ""} />}
    <PredictionRunsPanel key={started} initiallyOpen={started > 0} />
  </div>;
}
