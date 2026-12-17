import { useEffect, useId, useRef, useState, type MouseEvent, type ReactNode } from "react";
import { DisclosureSection } from "../../components/disclosure/DisclosureSection";
import { formatPrice, formatQuantity } from "../../components/format/decimalFormat";
import { plainTime } from "../../components/format/timeFormat";
import { marketPath, PROVIDERS, type Book, type Level, type MarketDetail, type MarketPage, type Provider, type Snapshot } from "./client";
import { useSnapshot } from "./useSnapshot";
import { discover, firstPage, type BrowseState } from "./discovery";
import { DiscoveryFilters, metric, Statistics, type EventLabels } from "./DiscoveryFilters";
import { ArmPredictionRun, PredictionRunsPanel } from "./PaperMarkets";
import type { PredictionPack } from "./PredictionPack";
import { PredictionReplay } from "./PredictionReplay";
import { MarketAlerts, useMarketWatch, useMarketPageAlerts, useMarketBookAlerts } from "./MarketAlerts";
import { PredictionPractice } from "./PredictionPractice";
import { PriceHistory } from "./PriceHistory";
import { CompareMarkets } from "./CompareMarkets";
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
function MarketLink({ to, navigate, children, summary }: {
  to: Location; navigate: Navigate; children: ReactNode; summary?: ReactNode;
}) {
  const id = useId();
  function open(event: MouseEvent<HTMLAnchorElement>) {
    if (event.button === 0 && !event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey) {
      event.preventDefault();
      navigate(to);
    }
  }
  return <a href={marketUrl(to)} onClick={open} className={summary ? "market-row" : undefined}
    aria-labelledby={summary ? id : undefined} aria-describedby={summary ? id + "-summary" : undefined}>
    {summary ? <>
      <span id={id} className="market-question">{children}</span>
      <span id={id + "-summary"} className="market-row-summary">{summary}</span>
    </> : children}
  </a>;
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

function Browse({ provider, navigate, filters, onFilter, labels, onLabels }: {
  provider: Provider;
  navigate: Navigate;
  filters: BrowseState;
  onFilter: (next: BrowseState) => void;
  labels: EventLabels;
  onLabels: (next: EventLabels) => void;
}) {
  const { pages } = filters;
  const heading = useRef<HTMLHeadingElement>(null);
  const changePage = (next: string[]) => {
    onFilter({ ...filters, pages: next, group: "" });
    heading.current?.focus();
  };
  const [revision, setRevision] = useState(0);
  // While the server serves the last list a busy provider left, the list is read again on a timer.
  const watch = useMarketWatch("list");
  const page = useSnapshot<MarketPage>(marketPath(provider, undefined, false, pages[pages.length - 1]), revision, true, watch);
  const loaded = "value" in page ? page.value.markets.map(m =>
    m.provider === "kalshi" && m.event_ticker && labels.has(m.event_ticker)
      ? { ...m, ...labels.get(m.event_ticker) } : m) : [];
  const matches = discover(loaded, filters, "value" in page ? page.value.observed_at_ms : 0);
  useMarketPageAlerts(provider, page, matches);
  const filtered = Boolean(filters.search || filters.group || filters.volume || filters.liquidity || filters.spread ||
    filters.opened || filters.closing);
  return <section className="market-panel" aria-label="Market browser">
    <div className="market-heading"><h2 ref={heading} data-market-destination tabIndex={-1}>Browse contracts</h2>
      <button type="button" disabled={page.loading} onClick={() => setRevision(n => n + 1)}>Refresh list</button>
    </div>
    <DiscoveryFilters provider={provider} filters={filters} onFilter={onFilter} rows={loaded} onLabels={onLabels}
      canLookUp={"value" in page && !page.value.stale && !page.value.provider_busy} />
    {page.loading ? <p role="status">Loading {PROVIDERS[provider]} contracts…</p> : "error" in page ? <>
      <p role="alert">{page.error}</p>
      <p className="market-note">Refresh the list or switch providers. You can still review your saved paper runs.</p>
      {pages.length > 1 && <button type="button" onClick={() => changePage(pages.slice(0, -1))}>Previous page</button>}
    </> : <>
      <div className="market-heading market-count">
        <Source snapshot={page.value} aged busy={page.value.provider_busy === true} />
        <div className="market-controls">
          <span className="market-note" role="status">
            {filtered ? `${matches.length} of ${loaded.length}` : loaded.length} {loaded.length === 1 ? "contract" : "contracts"}
          </span>
          {(filtered || filters.sort) && <button type="button" onClick={() => onFilter({ ...firstPage, pages })}>Clear filters</button>}
        </div>
      </div>
      {page.value.provider_busy && <p className="market-caution">{PROVIDERS[provider]} is busy. Showing the last list while Krellbot retries.</p>}
      {matches.length > 0 && <p className="market-note">Indicative prices from {PROVIDERS[provider]}. Open a contract to check executable depth. A dash means unavailable.</p>}
      {matches.length === 0
        ? <div>
          <p role="status">{loaded.length ? "No contracts on this page match your search." : "No contracts on this page."}</p>
          <p className="market-note">{loaded.length ? "Clear the filters to see all loaded contracts." : "Try another page or change providers."}</p>
        </div>
        : <ul className="market-list">{matches.map(market => {
          const outcome = market.yes_label && market.yes_label !== market.title ? market.yes_label : "";
          return <li key={market.market_id}>
            <MarketLink navigate={navigate} to={{ provider, market: market.market_id }} summary={<>
                <span className="market-row-meta">
                  <span className="market-state">{market.status}</span>
                  <span className="market-note">{market.category ?? market.event_ticker}</span>
                  <span className="market-note">{market.close_time ? <>Closes <Stamp time={market.close_time} /></> : "Close time unavailable"}</span>
                </span>
                <Statistics market={market} />
              </>}>
              {market.title}
              {outcome && <span className="market-note">YES · {outcome}</span>}
            </MarketLink>
          </li>;
        })}</ul>}
      {(pages.length > 1 || page.value.next_cursor) && <div className="market-controls market-pagination">
        <button type="button" disabled={pages.length === 1} onClick={() => changePage(pages.slice(0, -1))}>Previous page</button>
        <span>Page {pages.length}</span>
        <button type="button" disabled={!page.value.next_cursor || pages.includes(page.value.next_cursor)}
          onClick={() => { if (page.value.next_cursor) changePage([...pages, page.value.next_cursor]); }}>Next page</button>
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
    <table className="market-quotes"><caption>Best prices per contract, from 0 to 1</caption>
      <thead><tr><th scope="col">Side</th><th scope="col">Market price</th><th scope="col">Contracts available</th></tr></thead>
      <tbody>{sides.map(([label, levels]) => <QuoteRows key={label} label={label} levels={levels} />)}</tbody>
    </table>
    {book.stale ? <p className="market-caution">These prices are out of date. Refresh the market to check for new quotes.</p>
      : !book.yes_asks.length && !book.no_asks.length && <p className="market-note">Neither side has an asking price. A paper buy needs an available seller.</p>}
    {sides.some(([, levels]) => levels.length > 1) && <DisclosureSection bare title="Order book depth">
      {sides.filter(([, levels]) => levels.length > 0).map(([label, levels]) => <div key={label}>
        <h3>{label}</h3>
        <ol>{levels.map(level => <li key={level.price}>{formatQuantity(level.quantity)} contracts at {formatPrice(level.price)}</li>)}</ol>
      </div>)}
    </DisclosureSection>}
  </>;
}

/** Keep the reason beside the contract and use the same decision to gate setup. */
function paperUnavailable(detail: MarketDetail): string | null {
  if (detail.origin === "Fixture") {
    return "This is a sample contract. Use a public feed to test a forecast with simulated capital.";
  }
  if (detail.stale) {
    return "Refresh the market to check whether you can start a paper run.";
  }
  if (detail.eligible === false || detail.status !== "open") {
    const reasons = detail.eligibility_reasons?.map(reason => reason.replaceAll("_", " ")).join(" · ");
    return reasons ? "Paper trading unavailable · " + reasons : "Choose an open contract to start a paper run.";
  }
  return null;
}

function Contract({ provider, market, navigate, onStarted }: { provider: Provider; market: string; navigate: Navigate; onStarted: () => void }) {
  const [revision, setRevision] = useState(0);
  const [replayPack, setReplayPack] = useState<PredictionPack>();
  const watch = useMarketWatch("book");
  const detail = useSnapshot<MarketDetail>(marketPath(provider, market), revision, false, watch);
  const book = useSnapshot<Book>(marketPath(provider, market, true), revision, false, watch);
  useMarketBookAlerts(provider, market, book);
  const unavailable = "value" in detail ? paperUnavailable(detail.value) : null;
  const refresh = () => setRevision(n => n + 1);
  return <>
    <div className="market-heading">
      <MarketLink to={{ provider, market: null }} navigate={navigate}>Back to {PROVIDERS[provider]} contracts</MarketLink>
      <button type="button" disabled={detail.loading && book.loading} onClick={refresh}>Refresh market</button>
    </div>
    <div className="market-summary">
      <section className="market-panel" aria-label="Contract details" data-market-destination tabIndex={-1}>
        {detail.loading ? <p role="status">Loading market details…</p> : "error" in detail ? <>
          <h2>{PROVIDERS[provider]} · {market}</h2>
          <p role="alert">{detail.error}</p>
          <p className="market-note">Refresh the market to try again, or import a recording below to replay it offline.</p>
        </> : <>
          <h2>{detail.value.title}</h2>
          <Source snapshot={detail.value} />
          <dl className="market-facts">
            <div><dt>Status</dt><dd>{detail.value.status}</dd></div>
            <div><dt>Closes</dt><dd><Stamp time={detail.value.close_time} /></dd></div>
            {detail.value.yes_label && <div><dt>YES outcome</dt><dd>{detail.value.yes_label}</dd></div>}
            <div><dt>Contract ID</dt><dd>{market}</dd></div>
            <div><dt>Volume · {provider === "kalshi" ? "contracts" : "dollars"}</dt><dd title={detail.value.volume}>{metric(detail.value.volume)}</dd></div>
            <div><dt>24h volume</dt><dd title={detail.value.volume_24h}>{metric(detail.value.volume_24h)}</dd></div>
            <div><dt>{provider === "kalshi" ? "Top bid + ask size" : "Liquidity · dollars"}</dt><dd title={detail.value.liquidity}>{metric(detail.value.liquidity)}</dd></div>
            <div><dt>Last YES trade</dt><dd title={detail.value.last_price}>{detail.value.last_price ? formatPrice(detail.value.last_price) : "—"}</dd></div>
          </dl>
          {unavailable && <p className={detail.value.origin === "Fixture" ? "market-note" : "market-caution"}>{unavailable}</p>}
          <DisclosureSection title="Resolution rules" bare>
            <p className="market-rules">{detail.value.rules || "The provider has not supplied rules."}</p>
            {Boolean(detail.value.settlement_sources?.length) && <ul aria-label="Resolution sources">
              {detail.value.settlement_sources?.map((source, index) => <li key={index}>{source.name} {source.url}</li>)}
            </ul>}
            {detail.value.resolution_source && <p>Resolution source · {detail.value.resolution_source}</p>}
            <dl className="market-facts">
              {detail.value.category && <div><dt>Category</dt><dd>{detail.value.category}</dd></div>}
              {detail.value.series_ticker && <div><dt>Series</dt><dd>{detail.value.series_ticker}</dd></div>}
              {detail.value.event_ticker && <div><dt>Event</dt><dd>{detail.value.event_ticker}</dd></div>}
              {detail.value.created_time && <div><dt>Listed</dt><dd><Stamp time={detail.value.created_time} /></dd></div>}
              {detail.value.open_time && <div><dt>Opens</dt><dd><Stamp time={detail.value.open_time} /></dd></div>}
              {detail.value.expected_expiration_time && <div><dt>Expected expiration</dt><dd><Stamp time={detail.value.expected_expiration_time} /></dd></div>}
            </dl>
          </DisclosureSection>
        </>}
      </section>
      <section className="market-panel" aria-label="Order book">
        <h2>YES and NO quotes</h2>
        {book.loading ? <p role="status">Loading order book…</p> : "error" in book ? <p role="alert">{book.error}</p> : <OrderBook book={book.value} />}
      </section>
    </div>
    <PriceHistory provider={provider} market={market} />
    <CompareMarkets provider={provider} revision={revision} refresh={refresh}
      detail={"value" in detail && detail.value.provider === provider && detail.value.market_id === market ? detail.value : undefined}
      book={"value" in book && book.value.provider === provider && book.value.market_id === market ? book.value : undefined} />
    <ArmPredictionRun onReplay={pack => setReplayPack({ ...pack })} provider={provider} market={market} onStarted={onStarted} refresh={detail.loading ? undefined : refresh}
      canArm={"value" in detail && unavailable === null} />
    <PredictionReplay replayPack={replayPack} provider={provider} market_id={market} />
  </>;
}

export function MarketsView() {
  const [started, setStarted] = useState(0);
  const [location, setLocation] = useState(locationFromUrl);
  // Remember each provider's filters and cursor stack when returning from a
  // contract. Only the visible page fetches data and owns a retry timer.
  const [filters, setFilters] = useState({ kalshi: firstPage, polymarket: firstPage });
  const [labels, setLabels] = useState<EventLabels>(new Map());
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
      <div className="kbot-shell__pagehead-copy"><h1 className="kbot-shell__heading">Markets</h1>
        <p className="kbot-shell__pagesub">Browse prediction markets on Kalshi and Polymarket. Compare YES/NO prices and test forecasts with simulated capital.</p></div>
      <label className="market-field market-provider">Provider
        <select value={location.provider} onChange={e => navigate({ provider: e.target.value as Provider, market: null }, false)}>
          {Object.entries(PROVIDERS).map(([id, name]) => <option key={id} value={id}>{name}</option>)}
        </select>
      </label>
    </div>
    <MarketAlerts tools={<>
      <PredictionRunsPanel key={started} initiallyOpen={started > 0} />
      {!location.invalid && !location.market && <PredictionPractice />}
    </>}>
      {location.invalid
        ? <section className="market-panel"><p role="alert">This link has an unknown provider or contract ID.</p>
          <MarketLink to={{ provider: location.provider, market: null }} navigate={navigate}>Browse {PROVIDERS[location.provider]} contracts</MarketLink>
        </section>
        : location.market
        ? <Contract key={location.provider + ":" + location.market} {...location} market={location.market} navigate={navigate} onStarted={() => setStarted(n => n + 1)} />
        : <Browse key={location.provider} provider={location.provider} navigate={navigate}
            labels={labels} onLabels={next => setLabels(current => new Map([...current, ...next].slice(-100)))}
            filters={filters[location.provider]}
            onFilter={next => setFilters(current => ({ ...current, [location.provider]: next }))} />}
      {!location.invalid && location.provider === "kalshi" && <KalshiHistory key={location.market ?? ""} market={location.market ?? ""} />}
    </MarketAlerts>
  </div>;
}
