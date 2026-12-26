import { useEffect, useRef, useState, type JSX } from "react";
import { exactTitle, formatMoney, formatPrice, formatQuantity } from "../../components/format/decimalFormat";
import { formatPair, formatVenueName } from "../../components/format/marketName";
import { isCount, isText, percent, units, type Raw } from "../onboarding/savedSimulation";
import "../onboarding/StarterRunExample.signal.css";
import type { PlanExample } from "./PlanExamples";
import saved from "./planExampleRuns.json";

/*
 * A plan example's two example runs, opened under it in Plan examples (docs/offline-examples.md). Every number
 * comes from planExampleRuns.json, the engine's answers saved by tests/test_plan_example_runs_match_the_engine.py,
 * which fails when today's engine answers or a plan example differ. Nothing is simulated, requested or stored
 * here, and the draft is never touched. A file the sentences below cannot describe is not shown.
 */

type Setting = "installment" | "account_cap" | "weight";
type Fill = { side: "buy" | "sell"; asset: string; qty: string; price: string };
// A short holds a negative quantity.
type Holding = { asset: string; qty: string };
type Run = {
  value: string;
  first: Fill;
  fills: number;
  fees: string;
  cash: string;
  held: Holding[];
  collateral: string | null;
};
type Runs = {
  setting: Setting;
  quote: string;
  bars: number;
  cash: string;
  fee: number;
  slippage: number | null;
  // A margin plan's made-up hourly rate of borrow interest or funding, in basis points.
  carry: number | null;
  runs: [Run, Run];
};

const SETTINGS: ReadonlyArray<string> = ["installment", "account_cap", "weight"];
const plain = (value: unknown) => units(value) !== null;

function readRun(raw: Raw): Run | null {
  const first = raw?.first as Raw;
  const held = raw?.held;
  const value = typeof raw?.value === "number" ? String(raw.value) : raw?.value;
  if (!plain(value) || (first?.side !== "buy" && first?.side !== "sell") || !isText(first.asset) ||
      !plain(first.qty) || !plain(first.price) || !isCount(raw?.fills) || raw.fills < 1 || !plain(raw.fees) ||
      !plain(raw.cash) || !Array.isArray(held) ||
      !held.every((row: Raw) => isText(row?.asset) && units(row?.qty, true) !== null) ||
      (raw.collateral !== null && !plain(raw.collateral))) return null;
  return {
    value: value as string,
    first: { side: first.side, asset: first.asset, qty: first.qty as string, price: first.price as string },
    fills: raw.fills,
    fees: raw.fees as string,
    cash: raw.cash as string,
    held: (held as Raw[]).map(row => ({ asset: row!.asset as string, qty: row!.qty as string })),
    collateral: raw.collateral as string | null,
  };
}

/** The saved runs of one plan example, or null when the file cannot describe two of them. */
export function readPlanExampleRuns(value: unknown, key: string): Runs | null {
  const raw = value as Raw;
  const examples = raw?.schema === 1 ? raw.examples as Raw : null;
  const example = examples && Object.hasOwn(examples, key) ? examples[key] as Raw : null;
  const runs = example?.runs;
  if (!SETTINGS.includes(example?.setting as string) || !isText(example?.quote) || !isCount(example?.bars) ||
      !plain(example?.cash) || !isCount(example?.fee_bps) ||
      (example.slippage_bps !== null && !isCount(example.slippage_bps)) ||
      (example.carry_bps !== null && !isCount(example.carry_bps)) ||
      !Array.isArray(runs) || runs.length !== 2) return null;
  const [first, second] = (runs as Raw[]).map(readRun);
  if (first === null || second === null || first.value === second.value) return null;
  return {
    setting: example.setting as Setting,
    quote: example.quote,
    bars: example.bars,
    cash: example.cash as string,
    fee: example.fee_bps,
    slippage: example.slippage_bps as number | null,
    carry: example.carry_bps as number | null,
    runs: [first, second],
  };
}

type Pack = {
  markets: { venue: string; pair: string }[];
  mode?: { targets: { symbol: string }[] };
  execution: { entries: unknown[]; grid?: { model: string }; basket?: unknown; margin?: unknown };
};

/** What the runs call their one setting, and how each value reads. */
function named(runs: Runs, pack: Pack): { noun: string; label: (value: string) => string } {
  if (runs.setting === "installment") {
    const noun = pack.execution.entries.length === 1 ? "amount per buy" : "amount per round of buys";
    return { noun, label: value => `${value} ${runs.quote}` };
  }
  if (runs.setting === "weight") return { noun: `${pack.mode?.targets[0]?.symbol} weight`, label: value => `${value}%` };
  return { noun: "account cap", label: value => `${value}%` };
}

// On screen an amount rounds. Its exact saved value shows on hover.
function Exact({ value, shown, code }: { value: string; shown: string | null; code: string }): JSX.Element {
  return <span title={exactTitle(value, code, shown)}>{shown}</span>;
}
const magnitude = (value: string) => value.replace(/^-/, "");

function Held({ run, quote }: { run: Run; quote: string }): JSX.Element {
  if (run.held.length === 0) return <>None</>;
  const rows = run.held.map(row => <Exact key={row.asset} value={magnitude(row.qty)}
    shown={formatQuantity(magnitude(row.qty), row.asset)} code={row.asset} />);
  if (run.collateral === null) return <>{rows.flatMap((row, i) => i ? [" and ", row] : [row])}</>;
  const side = run.held[0].qty.startsWith("-") ? "short" : "long";
  return <>{rows[0]} {side}, with <Exact value={run.collateral} shown={formatMoney(run.collateral, quote)}
    code={quote} /> of collateral</>;
}

function Compare({ example, runs }: { example: PlanExample; runs: Runs }): JSX.Element {
  const [chosen, setChosen] = useState(0);
  const pack = example.pack as unknown as Pack;
  const { noun, label } = named(runs, pack);
  const run = runs.runs[chosen];
  const { quote } = runs;
  const money = (value: string) => <Exact value={value} shown={formatMoney(value, quote)} code={quote} />;
  const { execution, markets } = pack;
  const source = execution.grid ? "Grid replay" : execution.basket ? "Basket replay"
    : execution.margin ? "Margin replay" : "the paper engine that runs scheduled plans";
  const pairs = markets.map(market => formatPair(market)).join(" and ");
  const book = execution.grid?.model === "depth_constrained" ? ", with a made-up order book at each close" : "";
  return <>
    <p>Two simulations saved from {source}, on the same {runs.bars} made-up hourly candles for {pairs} on{" "}
      {formatVenueName(markets[0].venue)}{book}. They are not market data, a forecast or a result to expect, and
      they do not show which setting is better.</p>
    <p>The runs differ only in the {noun}{runs.setting === "weight" ? `, and ${quote} takes up the difference` : ""}.
      Choosing one recalculates nothing and changes no draft, strategy, paper run, balance or order. Open{" "}
      {example.title} as a draft opens the original, with the {noun} at {label(runs.runs[0].value)}.</p>
    <div className="starter-run__controls">
      <label>{noun[0].toUpperCase() + noun.slice(1)}
        <select value={chosen} onChange={event => setChosen(Number(event.target.value))}>
          {runs.runs.map((row, i) => <option key={row.value} value={i}>
            {label(row.value)}{i === 0 ? " (original)" : ""}
          </option>)}
        </select>
      </label>
    </div>
    <div role="status">
      <dl className="kbot-plan-examples__facts">
        <dt>First fill</dt>
        <dd>{run.first.side === "buy" ? "Bought" : "Sold"} <Exact value={run.first.qty}
          shown={formatQuantity(run.first.qty, run.first.asset)} code={run.first.asset} /> at {formatPrice(
          run.first.price, quote)}</dd>
        <dt>Fills</dt>
        <dd>{run.fills}</dd>
        <dt>Fees paid</dt>
        <dd>{money(run.fees)}</dd>
        <dt>Ending cash</dt>
        <dd>{money(run.cash)}</dd>
        <dt>Open position</dt>
        <dd><Held run={run} quote={quote} /></dd>
      </dl>
    </div>
    <p className="starter-run__note">Each run starts with {formatMoney(runs.cash, quote)} and pays a{" "}
      {percent(runs.fee)} fee on each fill{runs.slippage === null ? "" : `, and its fill prices take ${percent(
      runs.slippage)} slippage before rounding down`}. Ending cash leaves out the open position{execution.margin
      ? " and its collateral" : ""}. {runs.carry === null || !execution.margin ? "" : `A made-up ${percent(
      runs.carry)} an hour of borrow interest or funding moves the collateral. `}{runs.slippage === null ? ""
      : "Quantities, prices and fees round to made-up order rules. "}Executable size is unknown.</p>
  </>;
}

/** Focus moves to its heading when it opens, so it is read from the start. */
export default function PlanExampleRunPanel({ example }: { example: PlanExample }): JSX.Element {
  const heading = useRef<HTMLHeadingElement>(null);
  const runs = readPlanExampleRuns(saved, example.key);
  useEffect(() => { heading.current?.focus(); }, []);
  const titleId = `plan-example-runs-${example.key}-title`;
  const noun = runs === null ? "one setting" : `the ${named(runs, example.pack as unknown as Pack).noun}`;
  return <section className="starter-run" aria-labelledby={titleId}>
    <h3 id={titleId} ref={heading} tabIndex={-1}>{example.title}: what {noun} changes</h3>
    {runs === null ? <p role="alert">Example runs unavailable. Their saved simulations could not be read.</p>
      : <Compare example={example} runs={runs} />}
  </section>;
}
