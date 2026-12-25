import { useEffect, useRef, useState } from "react";
import { exactTitle, formatMoney, formatPrice } from "../../components/format/decimalFormat";
import saved from "./ethStopExample.json";
import "./GuidedSpot.signal.css";

/*
 * Workspace's ETH stop example. Every number comes from ethStopExample.json, the engine's answers
 * saved by tests/test_eth_stop_example_matches_the_engine.py, which fails when today's engine answers
 * differ. Nothing is simulated, requested or stored here. A file the sentences below cannot describe
 * is not shown.
 */

// The two versioned rules, named as Rerun the other rule names them.
const RULES = [
  { id: "static_v1", name: "Static v1 · keep the entry stop" },
  { id: "ratcheted_v1", name: "Ratcheted v1 · raise on continuing entries" },
] as const;
type RuleId = (typeof RULES)[number]["id"];

type Rule = { stop: string; held: boolean; sale: { index: number; price: string } };
type Distance = { atr: number; rules: Record<RuleId, Rule> };
type Example = {
  bars: number;
  bar: number;
  cash: string;
  fee: number;
  slippage: number;
  fills: string;
  models: Record<RuleId, string>;
  close: string;
  open: string;
  low: string;
  next: string;
  original: number;
  distances: Distance[];
};

const PLAIN = /^(\d{1,20})(?:\.(\d{1,30}))?$/;

/** A plain decimal as an integer of 10^-30 units, so prices compare exactly, never as floats. */
function units(value: unknown): bigint | null {
  const match = typeof value === "string" ? PLAIN.exec(value) : null;
  return match ? BigInt(match[1] + (match[2] ?? "").padEnd(30, "0")) : null;
}

const isCount = (value: unknown, max: number): value is number =>
  Number.isSafeInteger(value) && (value as number) >= 0 && (value as number) <= max;
const isText = (value: unknown): value is string => typeof value === "string" && value.length > 0;

type Raw = Record<string, unknown> | null | undefined;

/**
 * One rule at one distance, only in the two outcomes the example explains, each sold at exactly that
 * open less slippage, as the engine sells: bar 10 opens below the stop; or bar 10's low stays above
 * it, its close queues the exit, and bar 11 opens below the stop, which sells instead of that exit.
 */
function readRule(raw: Raw, bar: number, open: bigint, low: bigint, next: bigint, kept: bigint): Rule | null {
  const sale = raw?.first_stop as Raw;
  const [stop, price] = [units(raw?.stop), units(sale?.price)];
  if (stop === null || price === null || units(sale?.trigger) !== stop) return null;
  const soldAt = (base: bigint) => price * 10_000n === base * kept;
  const atOpen = raw?.position === "flat" && raw.queued === null && sale?.index === bar && open < stop && soldAt(open);
  const held = raw?.position === "long" && raw.queued === "exit" && low > stop &&
    sale?.index === bar + 1 && next < stop && soldAt(next);
  return atOpen || held
    ? { stop: raw.stop as string, held, sale: { index: sale!.index as number, price: sale!.price as string } } : null;
}

export function readExample(value: unknown): Example | null {
  const raw = value as Raw;
  const candles = raw?.candles as Record<string, Raw> | undefined;
  const models = raw?.stop_models as Raw;
  const bar = raw?.bar;
  if (raw?.schema !== 1 || raw.venue !== "coinbase" || raw.pair !== "ETH-USD" || raw.timeframe !== "1h" ||
      !isCount(bar, 10_000) || bar < 1 || !isCount(raw.bar_count, 10_000) || raw.bar_count <= bar + 1 ||
      units(raw.starting_cash) === null || !isCount(raw.fee_bps, 10_000) || !isCount(raw.slippage_bps, 10_000) ||
      !isText(raw.fill_model) || !isText(models?.static_v1) || !isText(models?.ratcheted_v1) ||
      !isCount(raw.original_atr, 100) || !Array.isArray(raw.distances) || raw.distances.length > 10) return null;
  const [close, open, low, next] = [candles?.[bar - 1]?.close, candles?.[bar]?.open, candles?.[bar]?.low,
    candles?.[bar + 1]?.open];
  const [o, l, n] = [units(open), units(low), units(next)];
  if (units(close) === null || o === null || l === null || n === null || l > o) return null;
  const read = (rule: unknown) => readRule(rule as Raw, bar, o, l, n, 10_000n - BigInt(raw.slippage_bps as number));
  const distances: Distance[] = [];
  for (const row of raw.distances as Raw[]) {
    const atr = row?.atr;
    const rules = { static_v1: read(row?.static_v1), ratcheted_v1: read(row?.ratcheted_v1) };
    if (!isCount(atr, 100) || atr < 1 || distances.some(d => d.atr === atr) || !rules.static_v1 || !rules.ratcheted_v1)
      return null;
    distances.push({ atr, rules: rules as Record<RuleId, Rule> });
  }
  if (!distances.some(d => d.atr === raw.original_atr)) return null;
  return { bars: raw.bar_count, bar, cash: raw.starting_cash as string, fee: raw.fee_bps, slippage: raw.slippage_bps,
    fills: raw.fill_model, models: { static_v1: models!.static_v1 as string, ratcheted_v1: models!.ratcheted_v1 as string },
    close: close as string, open: open as string, low: low as string, next: next as string,
    original: raw.original_atr, distances };
}

const EXAMPLE = readExample(saved);
const usd = (value: string) => formatPrice(value, "USD");
// On screen a price rounds to 8 places at most. The exact saved value, as the docs print it, shows on hover.
const Usd = ({ value }: { value: string }) => <span title={exactTitle(value, "USD", usd(value))}>{usd(value)}</span>;
// Basis points as a percentage with two places, in whole numbers only.
const percent = (bps: number) => `${Math.trunc(bps / 100)}.${String(bps % 100).padStart(2, "0")}%`;

function Outcome({ example, rule, name, model }: { example: Example; rule: Rule; name: string; model: string }) {
  const { bar } = example;
  return <div>
    <h3>{name}</h3>
    <p>{model}</p>
    <p>Stop at the open of bar {bar}: <Usd value={rule.stop} /></p>
    <p>{rule.held
      ? `The low of bar ${bar} stayed above the stop. Its close met the exit rule, so a sale waited for the next ` +
        `open. Bar ${bar + 1} opened at ${usd(example.next)}, below the stop, so the stop sold at that open, less ` +
        "slippage, instead of the queued exit."
      : `Bar ${bar} opened below the stop, so the stop sold at that open, less slippage.`}</p>
    <p><strong>Stop sold on bar {rule.sale.index} at <Usd value={rule.sale.price} /></strong></p>
  </div>;
}

function Explore({ example }: { example: Example }) {
  const [atr, setAtr] = useState(example.original);
  const distance = useRef<HTMLSelectElement>(null);
  const { rules } = example.distances.find(d => d.atr === atr) ?? example.distances[0];
  const [fixed, raised] = [rules.static_v1.sale.index, rules.ratcheted_v1.sale.index];
  const summary = fixed === raised ? `both stops sold on bar ${fixed}.`
    : fixed < raised ? `the static stop sold on bar ${fixed}, the ratcheted stop on bar ${raised}.`
    : `the ratcheted stop sold on bar ${raised}, the static stop on bar ${fixed}.`;
  return <>
    <p>Synthetic example: {example.bars} made-up hourly candles for ETH-USD on Coinbase, not market data, a
      forecast or a result. Bars count from 0, as Why different? counts them.</p>
    <p>A breakout strategy bought ETH during a rally. Bar {example.bar - 1} closed at {usd(example.close)}.
      Bar {example.bar} opened at {usd(example.open)} and fell to {usd(example.low)}.</p>
    <p>Each stop sits a multiple of the average true range (ATR) below the close of an entry signal. ATR measures
      how far recent candles moved. A wider stop can ride out a dip, but it can also sell lower. Each distance
      shows a simulation saved from the backtest engine. Choosing one recalculates nothing and changes no paper
      run, balance or order.</p>
    <div className="stop-example__controls">
      <label>Stop distance
        <select ref={distance} value={atr} onChange={event => setAtr(Number(event.target.value))}>
          {example.distances.map(d => <option key={d.atr} value={d.atr}>
            {d.atr} × ATR{d.atr === example.original ? " (original)" : ""}
          </option>)}
        </select>
      </label>
      {/* A disabled button drops focus, so focus moves to the distance first. */}
      <button type="button" disabled={atr === example.original}
        onClick={() => { distance.current?.focus(); setAtr(example.original); }}>Reset stop distance</button>
    </div>
    <p role="status">{atr} × ATR: {summary}</p>
    <div className="stop-example__rules">
      {RULES.map(rule => <Outcome key={rule.id} example={example} rule={rules[rule.id]} name={rule.name}
        model={example.models[rule.id]} />)}
    </div>
    <p className="stop-example__note">{example.fills} Each simulation starts with {formatMoney(example.cash, "USD")},
      pays a {percent(example.fee)} fee and {percent(example.slippage)} slippage on each fill. A candle cannot
      show how much ETH was available, so executable size is unknown.</p>
  </>;
}

/** Opened from Workspace home. Focus moves to its heading so it is read from the start. */
export default function GuidedSpot() {
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => { heading.current?.focus(); }, []);
  return <section className="stop-example" aria-labelledby="stop-example-title">
    <h2 id="stop-example-title" ref={heading} tabIndex={-1}>What happens when ETH opens below a stop?</h2>
    {EXAMPLE ? <Explore example={EXAMPLE} />
      : <p role="alert">Example unavailable. Its saved simulations could not be read.</p>}
  </section>;
}
