import { useEffect, useRef, useState } from "react";
import {
  exactTitle,
  formatMoney,
  formatPrice,
  formatQuantity,
} from "../../components/format/decimalFormat";
import { formatPair, formatVenueName } from "../../components/format/marketName";
import { isCount, isText, percent, units, type Raw } from "./savedSimulation";
import saved from "./starterRuns.json";

/*
 * A starter's example run, opened from its card in the first-run wizard or Workspace's starter
 * chooser. Every number comes from starterRuns.json, the engine's answers saved by
 * tests/test_starter_run_examples_match_the_engine.py, which fails when today's engine answers or a
 * shipped starter differ. Nothing is simulated, requested or stored here. A file the sentences below
 * cannot describe is not shown, and neither is a starter whose rules are not the ones its run used.
 */

// `gap` is the bar's open when it opened below the stop, so the stop sold at that open.
type Sale = { index: number; price: string; stop: string | null; gap: string | null };
type Trade = { buy: { index: number; price: string }; sell: Sale };
type Size = { percent: number; qty: string[]; net: string[]; final: string; gain: number };
type Starter = { id: string; digest: string; original: number; trades: Trade[]; sizes: Size[] };
type Runs = {
  venue: string;
  pair: string;
  base: string;
  quote: string;
  bars: number;
  cash: string;
  fee: number;
  slippage: number;
  fills: string;
  starters: Starter[];
};

// The engine keeps 28 significant digits, so a final cash may differ from the exact sum of its parts in
// its last places: by less than 10^-20, in units of 10^-30.
const LAST_PLACES = 10n ** 10n;

const positive = (value: unknown) => (units(value) ?? 0n) > 0n;

/**
 * One sale, only in the ways the example explains: by the exit rule; or by a stop, at the lower of its
 * price and the bar's saved open, less slippage, as the engine fills a stop.
 */
function readSale(raw: Raw, after: number, bars: number, kept: bigint): Sale | null {
  const [price, stop, open] = [units(raw?.price), units(raw?.stop), units(raw?.open)];
  const index = raw?.index;
  if (!isCount(index) || index < after || index >= bars || price === null || price <= 0n) return null;
  if (raw?.stop === null && raw.open === null) return { index, price: raw.price as string, stop: null, gap: null };
  if (stop === null || open === null || price * 10_000n !== (open < stop ? open : stop) * kept) return null;
  return { index, price: raw!.price as string, stop: raw!.stop as string, gap: open < stop ? raw!.open as string : null };
}

/** One buy size: every amount positive but the results, one gain and one loss, which leave the final cash. */
function readSize(raw: Raw, trades: number, cash: bigint): Size | null {
  const [qty, net] = [raw?.qty, raw?.net];
  if (!isCount(raw?.percent) || raw.percent < 1 || raw.percent > 100 || !Array.isArray(qty) ||
      !Array.isArray(net) || qty.length !== trades || net.length !== trades || !qty.every(positive)) return null;
  const results = net.map(result => units(result, true));
  const final = units(raw.final);
  if (final === null || results.some(result => result === null || result === 0n)) return null;
  const gains = results.filter(result => result! > 0n).length;
  const left = final - results.reduce((sum, result) => sum! + result!, cash)!;
  if (gains !== 1 || left >= LAST_PLACES || -left >= LAST_PLACES) return null;
  return { percent: raw.percent, qty: qty as string[], net: net as string[], final: raw.final as string,
    gain: results.findIndex(result => result! > 0n) };
}

function readStarter(raw: Raw, bars: number, cash: bigint, kept: bigint): Starter | null {
  const [trades, sizes] = [raw?.trades, raw?.sizes];
  if (!isText(raw?.id) || typeof raw.pack_sha256 !== "string" || !/^[0-9a-f]{64}$/.test(raw.pack_sha256) ||
      !Array.isArray(trades) || trades.length !== 2 || !Array.isArray(sizes) || sizes.length < 2) return null;
  const read: Trade[] = [];
  let after = 0;
  for (const trade of trades as Raw[]) {
    const buy = trade?.buy as Raw;
    const price = units(buy?.price);
    if (!isCount(buy?.index) || buy.index < after || price === null || price <= 0n) return null;
    const sell = readSale(trade?.sell as Raw, buy.index, bars, kept);
    if (sell === null) return null;
    read.push({ buy: { index: buy.index, price: buy.price as string }, sell });
    after = sell.index + 1;
  }
  const shown: Size[] = [];
  for (const size of sizes as Raw[]) {
    const one = readSize(size, read.length, cash);
    if (one === null || shown.some(other => other.percent === one.percent)) return null;
    shown.push(one);
  }
  if (!shown.some(size => size.percent === raw.original_percent)) return null;
  return { id: raw.id, digest: raw.pack_sha256, original: raw.original_percent as number, trades: read,
    sizes: shown };
}

export function readStarterRuns(value: unknown): Runs | null {
  const raw = value as Raw;
  const cash = units(raw?.starting_cash);
  if (raw?.schema !== 1 || !isText(raw.venue) || !isText(raw.pair) || !isText(raw.base) || !isText(raw.quote) ||
      raw.timeframe !== "1h" || !isCount(raw.bar_count) || cash === null || cash <= 0n || !isCount(raw.fee_bps) ||
      !isCount(raw.slippage_bps) || !isText(raw.fill_model) ||
      !Array.isArray(raw.starters)) return null;
  const kept = 10_000n - BigInt(raw.slippage_bps);
  const starters: Starter[] = [];
  for (const row of raw.starters as Raw[]) {
    const starter = readStarter(row, raw.bar_count, cash, kept);
    if (starter === null || starters.some(other => other.id === starter.id)) return null;
    starters.push(starter);
  }
  return { venue: raw.venue, pair: raw.pair, base: raw.base, quote: raw.quote, bars: raw.bar_count,
    cash: raw.starting_cash as string, fee: raw.fee_bps, slippage: raw.slippage_bps, fills: raw.fill_model,
    starters };
}

const RUNS = readStarterRuns(saved);

const ascii = (text: string) =>
  text.replace(/[\u007f-\uffff]/g, (c) => "\\u" + c.charCodeAt(0).toString(16).padStart(4, "0"));

/**
 * The engine's pack digest encoding (`pack_sha256`): sorted keys, no spaces, ASCII escapes. A number
 * whose spelling could differ from the engine's (a whole number written as a float, an exponent) cannot
 * be matched, so the starter is not shown.
 */
function canonical(value: unknown): string {
  if (value === null || typeof value === "boolean") return String(value);
  if (typeof value === "number") {
    const size = Math.abs(value);
    if (Number.isSafeInteger(value) || (Number.isFinite(value) && size >= 1e-4 && size < 1e16)) return String(value);
    throw new Error("a number the engine may spell differently");
  }
  if (typeof value === "string") return ascii(JSON.stringify(value));
  if (Array.isArray(value)) return "[" + value.map(canonical).join(",") + "]";
  if (typeof value === "object") {
    const record = value as Record<string, unknown>;
    return "{" + Object.keys(record).sort()
      .map((key) => ascii(JSON.stringify(key)) + ":" + canonical(record[key])).join(",") + "}";
  }
  throw new Error("not JSON");
}

async function packDigest(pack: unknown): Promise<string> {
  const hash = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(canonical(pack)));
  return Array.from(new Uint8Array(hash), (b) => b.toString(16).padStart(2, "0")).join("");
}

// On screen a price or an amount rounds. Its exact saved value shows on hover.
function Exact({ value, shown, code }: { value: string; shown: string | null; code: string }) {
  return <span title={exactTitle(value, code, shown)}>{shown}</span>;
}
const magnitude = (value: string) => value.replace(/^-/, "");

function Sold({ runs, sale }: { runs: Runs; sale: Sale }) {
  const price = <Exact value={sale.price} shown={formatPrice(sale.price, runs.quote)} code={runs.quote} />;
  if (sale.stop === null) return <p>Bar {sale.index}: the exit rule sold at {price}.</p>;
  const stop = <Exact value={sale.stop} shown={formatPrice(sale.stop, runs.quote)} code={runs.quote} />;
  if (sale.gap === null) return <p>Bar {sale.index}: the stop at {stop} sold at that price, less slippage: {price}.</p>;
  const open = <Exact value={sale.gap} shown={formatPrice(sale.gap, runs.quote)} code={runs.quote} />;
  return <p>Bar {sale.index} opened at {open}, below the stop at {stop}, so the stop sold at that open, less
    slippage: {price}.</p>;
}

function Explore({ runs, starter }: { runs: Runs; starter: Starter }) {
  const [shown, setShown] = useState(starter.original);
  const choice = useRef<HTMLSelectElement>(null);
  const size = starter.sizes.find(s => s.percent === shown) ?? starter.sizes[0];
  const { quote, base } = runs;
  const money = (value: string) => formatMoney(magnitude(value), quote);
  const loss = size.net[1 - size.gain];
  return <>
    <p>Synthetic example: {runs.bars} hourly candles for {formatPair(runs)} on {formatVenueName(runs.venue)}, made
      up so that each starter makes one gain and one loss. They are not market data, a forecast or a result, and
      the totals do not show which starter is better. The example keeps the starter&apos;s own market, whatever
      market you choose for your run. Bars count from 0.</p>
    <p>Each buy spends up to a share of the balance, fees included. A bigger share gains more when a trade rises
      and loses more when it falls. Each share shows a simulation saved from the backtest engine. Choosing one
      recalculates nothing and changes no strategy, paper run, balance or order.</p>
    <div className="starter-run__controls">
      <label>Buy size
        <select ref={choice} value={shown} onChange={event => setShown(Number(event.target.value))}>
          {starter.sizes.map(s => <option key={s.percent} value={s.percent}>
            {s.percent}% of the balance{s.percent === starter.original ? " (original)" : ""}
          </option>)}
        </select>
      </label>
      {/* A disabled button drops focus, so focus moves to the buy size first. */}
      <button type="button" disabled={shown === starter.original}
        onClick={() => { choice.current?.focus(); setShown(starter.original); }}>Reset buy size</button>
    </div>
    <p role="status">{size.percent}%: the gain was {money(size.net[size.gain])} and the loss {money(loss)}, after
      fees. The run ends with {money(size.final)} and no {base}.</p>
    <ol className="starter-run__trades">
      {starter.trades.map((trade, i) => <li key={trade.buy.index}>
        <p>Bar {trade.buy.index}: bought {formatQuantity(size.qty[i], base)} at <Exact value={trade.buy.price}
          shown={formatPrice(trade.buy.price, quote)} code={quote} />.</p>
        <Sold runs={runs} sale={trade.sell} />
        <p><strong>After fees: {i === size.gain ? "gained" : "lost"} <Exact value={size.net[i]}
          shown={money(size.net[i])} code={quote} /></strong></p>
      </li>)}
    </ol>
    <p className="starter-run__note">{runs.fills} Each simulation starts with {formatMoney(runs.cash, quote)},
      pays a {percent(runs.fee)} fee and {percent(runs.slippage)} slippage on each fill. A stop price is never a
      guaranteed fill. A candle cannot show how much {base} was available, so executable size is unknown.</p>
  </>;
}

export type StarterRunPanelProps = {
  id: string;
  title: string;
  /** The catalogue's pack, where the card has one: its run shows only if it is the pack the run used. */
  pack?: unknown;
  /** The heading level that fits under the surface's own headings. */
  level?: 2 | 3;
};

/** Focus moves to its heading when it opens, so it is read from the start. */
export default function StarterRunPanel({ id, title, pack, level = 2 }: StarterRunPanelProps) {
  const heading = useRef<HTMLHeadingElement>(null);
  const starter = RUNS?.starters.find(row => row.id === id);
  const [matched, setMatched] = useState<boolean | null>(pack === undefined ? true : null);
  useEffect(() => { heading.current?.focus(); }, []);
  useEffect(() => {
    if (pack === undefined || starter === undefined) return;
    let live = true;
    packDigest(pack).then(
      digest => { if (live) setMatched(digest === starter.digest); },
      () => { if (live) setMatched(false); },
    );
    return () => { live = false; };
  }, [pack, starter]);
  const Heading = level === 3 ? "h3" : "h2";
  const titleId = `starter-run-${id}-title`;
  return <section className="starter-run" aria-labelledby={titleId}>
    <Heading id={titleId} ref={heading} tabIndex={-1}>{title}: what buy size changes</Heading>
    {RUNS === null ? <p role="alert">Example unavailable. Its saved simulations could not be read.</p>
      : starter === undefined ? <p role="alert">Example unavailable. This starter has no saved run.</p>
      : matched === null ? <p role="status">Checking this starter against its saved run…</p>
      : matched ? <Explore runs={RUNS} starter={starter} />
      : <p role="alert">Example unavailable. This starter could not be matched to the rules its saved run used.</p>}
  </section>;
}
