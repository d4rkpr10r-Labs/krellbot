import { useLayoutEffect, useState, type FormEvent } from "react";
import { formatPrice, formatQuantity } from "../../components/format/decimalFormat";
import { plainTime } from "../../components/format/timeFormat";
import { marketPath, PROVIDERS, type Book, type Market, type MarketDetail, type MarketPage, type Provider } from "./client";
import { useSnapshot } from "./useSnapshot";
import "./MarketResearch.css";

type Contract = { detail: MarketDetail; book: Book };

// Work in the event engine's twelve decimal places. Never round the two
// prices individually, then subtract the display values.
const scale = 10n ** 12n;
function units(price?: string) {
  return price && /^0\.\d{1,12}$/.test(price) ? BigInt(price.slice(2).padEnd(12, "0")) : null;
}
function amount(value: bigint) {
  return "0." + value.toString().padStart(12, "0").replace(/0+$/, "").padEnd(1, "0");
}

const outcomeKeys = ["condition_id", "yes_asset_id", "no_asset_id", "version"] as const;
function matchingOutcome({ detail, book }: Contract) {
  return detail.provider !== "polymarket" || outcomeKeys.every(key => detail[key] === book[key]);
}

function usable({ detail, book }: Contract, now: number) {
  return !detail.stale && !book.stale && detail.origin !== "Fixture" && book.origin !== "Fixture" &&
    detail.status === "open" && detail.eligible !== false && Date.parse(detail.close_time ?? "") > now &&
    (!detail.open_time || Date.parse(detail.open_time) <= now) &&
    [[book.yes_bids, book.yes_asks], [book.no_bids, book.no_asks]].every(([bids, asks]) => {
      const bid = units(bids[0]?.price);
      const ask = units(asks[0]?.price);
      return bid === null || ask === null || bid < ask;
    });
}

function Venue({ detail, book }: Contract) {
  const close = plainTime(Date.parse(detail.close_time ?? ""));
  const stamp = plainTime(book.observed_at_ms);
  return <section className="market-venue">
    <h3>{PROVIDERS[detail.provider]} · {detail.market_id}</h3>
    <p>{detail.title}{detail.yes_label && " · YES " + detail.yes_label}</p>
    <p className="market-note">{detail.status} · Closes <time title={close.iso ?? undefined}>{close.text}</time></p>
    <dl className="market-facts market-balance">
      {([["YES", book.yes_asks[0]], ["NO", book.no_asks[0]]] as const).map(([leg, level]) =>
        <div key={leg}><dt>{leg} ask</dt><dd title={level?.price}>{level ? formatPrice(level.price) : "—"}
          {level && <small className="market-note"> × {formatQuantity(level.quantity)}</small>}</dd></div>)}
    </dl>
    <p className="market-note">{book.origin} · {book.stale || detail.stale ? "Stale" : "As of"} <time title={stamp.iso ?? undefined}>{stamp.text}</time></p>
    <details><summary>Review settlement terms</summary>
      <p className="market-rules">{detail.rules || "Rules unavailable."}</p>
      <p>{detail.resolution_source || detail.settlement_sources?.map(s => s.name).join(", ")}</p>
    </details>
  </section>;
}

function Gap({ a, b }: { a: Contract; b: Contract }) {
  const [clock, tick] = useState(0);
  const now = Date.now();
  const next = Math.min(...[a.detail.close_time, a.detail.open_time, b.detail.close_time, b.detail.open_time]
    .map(time => Date.parse(time ?? ""))
    .filter(time => time > now));
  // Arm the boundary before paint, even when the books arrived asynchronously.
  useLayoutEffect(() => {
    if (!Number.isFinite(next)) return;
    const delay = Math.min(next - Date.now(), 2_147_483_647);
    if (delay <= 0) {
      // The contract opened or closed during render. Recompute before showing the gap.
      tick(n => n + 1);
      return;
    }
    const timer = setTimeout(() => tick(n => n + 1), delay);
    return () => clearTimeout(timer);
  }, [next, clock]);
  if (!usable(a, now) || !usable(b, now)) return <p className="market-caution">
    Gap unavailable. Check for fresh public books, open contracts, valid close times and uncrossed prices on both venues.
  </p>;
  const left = units(a.book.yes_asks[0]?.price);
  const right = units(b.book.yes_asks[0]?.price);
  const pairs = [[a, b], [b, a]].flatMap(([yes, no]) => {
    const price = units(yes.book.yes_asks[0]?.price);
    const other = units(no.book.no_asks[0]?.price);
    if (!price || !other) return [];
    const sum = price + other;
    return [<p key={yes.detail.provider} className="market-caution">
      {PROVIDERS[yes.detail.provider]} YES + {PROVIDERS[no.detail.provider]} NO asks total {sum >= scale ? "1" + amount(sum - scale).slice(1) : amount(sum)}.
      {sum !== scale && <> If the currencies are at parity, that is {amount(sum < scale ? scale - sum : sum - scale)} {sum < scale ? "below" : "above"} 1 before fees.</>}
    </p>];
  });
  return <>
    <p className="market-gap">{left && right
      ? <>YES ask gap <strong>{amount(left > right ? left - right : right - left)}</strong>
        {left !== right && " · Lower on " + PROVIDERS[left < right ? a.detail.provider : b.detail.provider]}</>
      : "Both YES asks are needed for a price gap."}</p>
    {pairs}
  </>;
}

function Comparison({ current, other, id, revision }: {
  current?: Contract; other: Provider; id: string; revision: number;
}) {
  const detail = useSnapshot<MarketDetail>(marketPath(other, id), revision);
  const book = useSnapshot<Book>(marketPath(other, id, true), revision);
  if ("error" in detail || "error" in book) return <p role="alert">Could not read the other contract. Check the ID or refresh.</p>;
  if (detail.loading || book.loading) return <p role="status">Loading the other contract…</p>;
  if (detail.value.provider !== other || detail.value.market_id !== id ||
      book.value.provider !== other || book.value.market_id !== id) return <p role="alert">Contract identity mismatch.</p>;
  if (!current) return <p role="status">Both contracts and order books are required.</p>;
  const candidate = { detail: detail.value, book: book.value };
  if (!matchingOutcome(current) || !matchingOutcome(candidate)) return <p role="alert">Contract identity mismatch.</p>;
  return <>
    <div className="market-summary"><Venue {...current} /><Venue {...candidate} /></div>
    {Date.parse(current.detail.close_time ?? "") !== Date.parse(candidate.detail.close_time ?? "") &&
      <p className="market-caution">Closing times differ or are missing. The events may settle differently.</p>}
    <Gap a={current} b={candidate} />
    <p className="market-note">These are independent quotes. The number 1 is a price reference only. Both positions can lose.
      Check rules, currencies, fees and available size. Krellbot does not trade pairs.</p>
  </>;
}

function Candidates({ other, title, choose }: { other: Provider; title: string; choose: (id: string) => void }) {
  const [pages, setPages] = useState([""]);
  const [search, setSearch] = useState("");
  const page = useSnapshot<MarketPage>(marketPath(other, undefined, false, pages.at(-1)), 0);
  if (page.loading) return <p role="status">Loading candidates…</p>;
  if ("error" in page) return <p className="market-note">List unavailable. You can still enter an exact ID.</p>;
  const words = (text: string) => text.toLowerCase().match(/[\p{L}\p{N}]+/gu) ?? [];
  const tokens = new Set(words(title).filter(word => !["will", "the", "of", "at", "in", "on", "a", "by"].includes(word)));
  const score = (m: Market) => [...new Set(words(m.title))].filter(word => tokens.has(word)).length;
  const matches = page.value.markets.filter(m => (m.title + " " + m.market_id).toLowerCase().includes(search.trim().toLowerCase()))
    .sort((a, b) => score(b) - score(a));
  const next = page.value.next_cursor;
  return <div className="market-research">
    <label className="market-field">Filter this {PROVIDERS[other]} page by question or ID
      <input value={search} onChange={e => setSearch(e.currentTarget.value)} /></label>
    <p className="market-note">{page.value.origin} · {page.value.stale ? "Stale list · " : ""}Questions with shared words appear first. Verify the outcome and rules yourself.</p>
    <ul className="market-candidates">{matches.map(m => <li key={m.market_id}>
      <button type="button" onClick={() => choose(m.market_id)}>{m.title} · {m.market_id}</button>
    </li>)}</ul>
    {!matches.length && <p role="status">No matching questions on this page.</p>}
    <div className="market-controls">
      {pages.length > 1 && <button type="button" onClick={() => setPages(pages.slice(0, -1))}>Previous candidates</button>}
      {next && !pages.includes(next) && <button type="button" onClick={() => setPages([...pages, next])}>More candidates</button>}
    </div>
  </div>;
}

export function CompareMarkets({ provider, detail, book, refresh, revision }: {
  provider: Provider; detail?: MarketDetail; book?: Book; refresh: () => void; revision: number;
}) {
  const other = provider === "kalshi" ? "polymarket" : "kalshi";
  const [id, setId] = useState("");
  const [selected, setSelected] = useState("");
  const [browse, setBrowse] = useState(false);
  const [open, setOpen] = useState(false);
  function choose(value: string) {
    setSelected(value); setId(value); setBrowse(false);
    refresh();
  }
  function submit(e: FormEvent) { e.preventDefault(); choose(id.trim()); }
  return <details className="market-panel" onToggle={e => setOpen(e.currentTarget.open)}>
    <summary>Compare with {PROVIDERS[other]}</summary>
    {open && <div className="market-research">
      <form className="market-controls" onSubmit={submit}>
        <label className="market-field">{other === "kalshi" ? "Kalshi ticker" : "Polymarket market ID"}
          <input required value={id} maxLength={other === "kalshi" ? 128 : 20}
            pattern={other === "kalshi" ? "[A-Za-z0-9][A-Za-z0-9._:\\-]{0,127}" : "[1-9][0-9]{0,19}"}
            onChange={e => { setId(e.currentTarget.value); setSelected(""); }} />
        </label>
        <button type="submit">{selected ? "Refresh both books" : "Compare prices"}</button>
        <button type="button" aria-expanded={browse} onClick={() => setBrowse(!browse)}>{browse ? "Hide candidates" : "Find a contract"}</button>
      </form>
      {browse && <Candidates other={other} title={detail?.title ?? ""} choose={choose} />}
      {selected && <Comparison current={detail && book ? { detail, book } : undefined} other={other} id={selected} revision={revision} />}
    </div>}
  </details>;
}
