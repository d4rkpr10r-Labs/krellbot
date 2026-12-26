import { useRef, useState, type Ref } from "react";

type Weight = { symbol: string; quantity: string; target_pct: string; weight_pct: string; stop: string | null };
type Fill = {
  bar: number; symbol: string; side: "buy" | "sell"; qty: string; price: string; fee: string; cash: string; reason: string;
};
type Decision = {
  bar: number; signal: string; reason: string; first_fill: number;
  open_drift_pct: string | null; max_drift_pct: string; cash: string; equity: string;
};
export type Basket = {
  version: 1; mode: "paper_replay" | "forward_paper";
  model: { id: "basket_next_open"; version: 1; resolution: "bar"; timeframe: string; size: "unknown"; assumptions: string };
  within_tolerance: boolean; starting_cash: string; quote: string; cash: string; equity: string;
  weights: Weight[]; fills: Fill[]; decisions: Decision[];
  sha256: { pack: string; recording: string; cash: string; decisions: string };
};

const pageSize = 25;
const button = "kbot-strategy-editor__action";
const domains = { pack: "Pack", recording: "Recording", decisions: "Ordered decisions", cash: "Cash ledger" } as const;
export const HEX = /^[a-f0-9]{64}$/;
// The engine writes every amount, weight and drift as exact fixed-point text, shown here as written.
const AMOUNT = /^\d+(\.\d+)?$/;
// The names docs/basket-replay.md gives each signal, outcome and fill reason.
const SIGNALS: Record<string, string> = { entry: "Entry signal", exit: "Exit signal", flat: "Flat signal", warmup: "Warm-up" };
const OUTCOMES: Record<string, string> = {
  warmup: "", flat: "", exit: "", within_band: "Within the band", rebalance: "Rebalanced",
  frozen: "Frozen: a purchase was refused", stop: "Stop",
};
const REASONS: Record<string, string> = { rebalance: "rebalance", stop: "stop", signal_exit: "exit signal" };
// Only a forward paper account's close sells as a manual exit, on a bar that reads as the close (docs/forward-paper.md),
// whether the person asked for it or the account closed itself near its limits.
const FORWARD_REASONS: Record<string, string> = { ...REASONS, manual_exit: "account close" };
const FORWARD_OUTCOMES: Record<string, string> = {
  ...OUTCOMES, frozen: "This bar could not buy", close: "Account close",
};
// The engine's words for its model (`BASKET_MODELS`). The route's own answers in the tests pin this copy.
const ASSUMPTIONS =
  "Signals from the signal market's closed bar act at the next open of every market. Each bar runs in time " +
  "order, its open first. At the open, a holding that opens at or below its stop sells at the open, and a pack " +
  "exit sells every other holding. When neither happens and drift at the open exceeds the band, an entry " +
  "signal rebalances: it sells excess before it buys shortfalls, and a frozen bar refuses its purchases. " +
  "During the bar, a holding whose low reaches its stop sells at the stop, also on the bar that bought it. " +
  "Each purchase sets a stop the pack's percentage below its own fill price, rounded down to 12 decimals. A " +
  "later purchase can raise the asset's stop but never lowers it, and selling the whole holding clears it. A " +
  "stopped asset can be bought again from the next bar. Each fill pays the recording's fee. Size is unknown.";

export function shaped(value: unknown, keys: string): value is Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) return false;
  const found = Object.keys(value).sort().join(" ");
  return found === keys.split(" ").sort().join(" ");
}

const amount = (value: unknown) => typeof value === "string" && AMOUNT.test(value);
const whole = (value: unknown) => Number.isSafeInteger(value) && (value as number) >= 0;
const known = (table: Record<string, string>, value: unknown) => typeof value === "string" && Object.hasOwn(table, value);

function weight(row: unknown): row is Weight {
  return shaped(row, "symbol quantity target_pct weight_pct stop") && typeof row.symbol === "string" && row.symbol !== ""
    && [row.quantity, row.target_pct, row.weight_pct].every(amount) && (row.stop === null || amount(row.stop));
}

function fill(row: unknown, assets: Set<unknown>, reasons: Record<string, string>): row is Fill {
  return shaped(row, "bar symbol side qty price fee cash reason") && whole(row.bar) && assets.has(row.symbol)
    && (row.side === "buy" || row.side === "sell") && [row.qty, row.price, row.fee, row.cash].every(amount)
    && known(reasons, row.reason);
}

function decision(row: unknown, bar: number, fills: number, outcomes: Record<string, string>): row is Decision {
  return shaped(row, "bar signal reason first_fill open_drift_pct max_drift_pct cash equity") && row.bar === bar
    && known(SIGNALS, row.signal) && known(outcomes, row.reason) && whole(row.first_fill)
    && (row.first_fill as number) <= fills && (row.open_drift_pct === null || amount(row.open_drift_pct))
    && [row.max_drift_pct, row.cash, row.equity].every(amount);
}

/** Exact decimal text, as digits and a scale: "0.05" is 5 and 2, "1e-7" is 1 and 7. */
function decimal(text: string): [bigint, number] {
  const [, whole, fraction = "", exponent = "0"] = /^(\d+)(?:\.(\d+))?(?:e([+-]?\d+))?$/.exec(text) ?? [];
  if (whole === undefined) throw new Error("not a decimal");
  return [BigInt(whole + fraction), fraction.length - Number(exponent)];
}

/** Whether one exact decimal is at most another, with no rounding. */
function atMost(left: string, right: string) {
  const [a, i] = decimal(left);
  const [b, j] = decimal(right);
  const scale = Math.max(i, j);
  return a * 10n ** BigInt(scale - i) <= b * 10n ** BigInt(scale - j);
}

/**
 * The engine's verdict at the last close: the last drift is at most the saved plan's band. Both sides read the band
 * as the shortest text of the same saved number, Python's `str` and JavaScript's `String`, which give the same value.
 */
function inside(drift: string, plan: Record<string, unknown> | undefined) {
  const band = (plan?.mode as Record<string, unknown> | undefined)?.threshold_pct;
  if (typeof band !== "number" || !(band > 0 && band <= 100)) throw new Error("no saved band");
  return atMost(drift, String(band));
}

const ascii = (text: string) =>
  text.replace(/[\u007f-\uffff]/g, (c) => "\\u" + c.charCodeAt(0).toString(16).padStart(4, "0"));

/** The engine's digest encoding (`pack_sha256`): sorted keys, no spaces, ASCII escapes. Every number it digests is whole. */
function canonical(value: unknown): string {
  if (value === null || typeof value === "boolean") return String(value);
  if (typeof value === "number") {
    if (!Number.isSafeInteger(value)) throw new Error("not a whole number");
    return String(value);
  }
  if (typeof value === "string") return ascii(JSON.stringify(value));
  if (Array.isArray(value)) return "[" + value.map(canonical).join(",") + "]";
  if (typeof value === "object") {
    const record = value as Record<string, unknown>;
    const keys = Object.keys(record).sort();
    return "{" + keys.map((key) => ascii(JSON.stringify(key)) + ":" + canonical(record[key])).join(",") + "}";
  }
  throw new Error("not JSON");
}

export async function sha256(value: unknown): Promise<string> {
  const hash = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(canonical(value)));
  return Array.from(new Uint8Array(hash), (b) => b.toString(16).padStart(2, "0")).join("");
}

/**
 * The answer as a basket result, or null unless its shape and model are the engine's for the saved plan, its revision
 * and pack digest are the revision sent, its recording digest is that of the recording sent, its other digests bind
 * what is shown, and its band verdict follows from its last drift and the saved plan's band. Without SHA-256 in the
 * browser, nothing counts as checked.
 */
export async function checkedBasket(
  answer: unknown, revision: string, sent: string, plan: Record<string, unknown> | undefined,
): Promise<Basket | null> {
  if (!shaped(answer, "revision_id result") || answer.revision_id !== revision) return null;
  return checked(answer.result, revision, sent, plan);
}

/**
 * A forward paper account's basket result, checked as a replay's is, except that only the account holds its bars: their
 * digest is shown, not checked. It can also hold the sales and the bar of a close.
 */
export function checkedForwardBasket(
  result: unknown, revision: string, plan: Record<string, unknown> | undefined,
): Promise<Basket | null> {
  return checked(result, revision, null, plan);
}

async function checked(
  r: unknown, revision: string, sent: string | null, plan: Record<string, unknown> | undefined,
): Promise<Basket | null> {
  const forward = sent === null;
  if (!shaped(r, "version mode model within_tolerance starting_cash quote cash equity weights fills decisions sha256"))
    return null;
  const { model, sha256: digests, weights, fills, decisions } = r;
  if (r.version !== 1 || r.mode !== (forward ? "forward_paper" : "paper_replay") || typeof r.within_tolerance !== "boolean"
    || !shaped(model, "id version resolution timeframe size assumptions") || model.id !== "basket_next_open"
    || model.version !== 1 || model.size !== "unknown" || model.resolution !== "bar"
    || typeof plan?.timeframe !== "string" || model.timeframe !== plan.timeframe || model.assumptions !== ASSUMPTIONS
    || ![r.starting_cash, r.cash, r.equity].every(amount) || typeof r.quote !== "string"
    || !shaped(digests, "pack recording cash decisions") || digests.pack !== revision
    || ![digests.recording, digests.cash, digests.decisions].every((value) => typeof value === "string" && HEX.test(value))
    || !Array.isArray(weights) || !Array.isArray(fills) || !Array.isArray(decisions)) return null;
  // Every market's asset once, then the quote currency as cash.
  const assets = new Set(weights.slice(0, -1).map((row) => (row as Weight | undefined)?.symbol));
  const cash = weights.at(-1) as Weight | undefined;
  if (weights.length < 2 || !weights.every(weight) || cash?.symbol !== r.quote || cash.stop !== null
    || assets.size !== weights.length - 1 || assets.has(r.quote)) return null;
  if (!fills.every((row) => fill(row, assets, forward ? FORWARD_REASONS : REASONS))) return null;
  // One decision for every bar after the first, in order.
  const outcomes = forward ? FORWARD_OUTCOMES : OUTCOMES;
  if (!decisions.length || !decisions.every((row, i) => decision(row, i + 1, fills.length, outcomes))) return null;
  const ledger = { starting_cash: r.starting_cash, quote: r.quote, cash: r.cash, equity: r.equity, weights };
  try {
    if (r.within_tolerance !== inside((decisions.at(-1) as Decision).max_drift_pct, plan)) return null;
    // The engine reads a recording that starts with a byte order mark, as JSON.parse does not.
    const sources = sent === null ? [] : [JSON.parse(sent.replace(/^\uFEFF/, ""))];
    const found = await Promise.all([...sources, { signals: decisions, fills }, ledger].map(sha256));
    if (found.join() !== [...(forward ? [] : [digests.recording]), digests.decisions, digests.cash].join()) return null;
  } catch {
    return null;
  }
  return r as Basket;
}

// A stop at zero, from a 100% stop or one that rounds to zero, never sells: every recorded price is above zero.
const stopText = (stop: string | null) =>
  stop === null ? "No stop" : /^0(\.0+)?$/.test(stop) ? "Stop never triggers" : "Stop " + stop;

function band(result: Basket) {
  return (result.within_tolerance ? "Inside" : "Outside") + " the drift band at the last close";
}

export function basketSummary(result: Basket) {
  const count = result.fills.length;
  return count + " simulated fill" + (count === 1 ? "" : "s") + " · " + band(result);
}

/**
 * What a bar did, as docs/basket-replay.md names it. On an entry bar a stop shows where it came: only a stop at the
 * open skips the check of the band, so it leaves no drift at the open.
 */
function happened(row: Decision, forward: boolean) {
  const signal = SIGNALS[row.signal];
  if (row.reason === "stop" && row.signal === "entry")
    return signal + " · " + (row.open_drift_pct === null ? "Stop at the open, so no rebalance" : "Stop during the bar");
  const outcome = (forward ? FORWARD_OUTCOMES : OUTCOMES)[row.reason];
  return outcome ? signal + " · " + outcome : signal;
}

function drift(row: Decision) {
  const close = row.max_drift_pct + " at the close";
  return "Drift " + (row.open_drift_pct === null ? close : row.open_drift_pct + " at the open, " + close);
}

export function Pages<T>({ rows, noun, render }: { rows: T[]; noun: string; render: (row: T) => string }) {
  const [start, setStart] = useState(0);
  const range = useRef<HTMLHeadingElement>(null);
  const end = Math.min(rows.length, start + pageSize);
  const title = noun[0].toUpperCase() + noun.slice(1);
  function turn(to: number) {
    setStart(to);
    // A pressed button can become disabled, so focus moves to the new page.
    range.current?.focus();
  }
  return <>
    <h5 ref={range} tabIndex={-1}>{title} {start + 1}–{end} of {rows.length}</h5>
    <ol start={start + 1}>
      {rows.slice(start, end).map((row, i) => <li key={start + i}>{render(row)}</li>)}
    </ol>
    {rows.length > pageSize && <>
      <button type="button" className={button} disabled={!start} onClick={() => turn(start - pageSize)}>Earlier {noun}</button>
      <button type="button" className={button} disabled={end === rows.length} onClick={() => turn(end)}>Later {noun}</button>
    </>}
  </>;
}

/** A basket's result. A closed forward paper account holds nothing, so it has no drift band to be in. */
export function BasketResults({ result, heading, closed = false }: {
  result: Basket; heading: Ref<HTMLHeadingElement>; closed?: boolean;
}) {
  const quote = result.quote;
  const forward = result.mode === "forward_paper";
  const last = result.decisions[result.decisions.length - 1];
  function download() {
    const url = URL.createObjectURL(new Blob([JSON.stringify(result)], { type: "application/json" }));
    const link = document.createElement("a");
    link.download = "basket-replay.json";
    link.href = url;
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  return <section aria-label="Basket results">
    <h5 ref={heading} tabIndex={-1}>{forward ? "Account result" : "Simulated result"}</h5>
    <p>{forward ? "Simulated on the bars you sent. Not market performance." : "Simulated on this recording. Not market performance."}</p>
    <p>Next open in every market · Available size unknown</p>
    {/* An account's rules wait below its result, so the result comes first. */}
    {!forward && <p>{result.model.assumptions}</p>}
    {closed ? <p><strong>{result.fills.length ? "Everything sold." : "Nothing was held."}</strong></p>
      : <p><strong>{band(result)}.</strong> The largest gap between a weight and its target is {last.max_drift_pct} percentage points.</p>}
    <h5>Weights at the last close</h5>
    <p>Starting cash {result.starting_cash} {quote} · Remaining cash {result.cash} {quote} · Equity {result.equity} {quote}</p>
    <ul>
      {result.weights.map((row, i) => i === result.weights.length - 1
        ? <li key={row.symbol}><strong>{row.symbol} cash</strong> Weight {row.weight_pct}% · Target {row.target_pct}%
          {" "}· {row.quantity} {quote}</li>
        : <li key={row.symbol}><strong>{row.symbol}</strong> Weight {row.weight_pct}% · Target {row.target_pct}%
          {" "}· Quantity {row.quantity} · {stopText(row.stop)}</li>)}
    </ul>
    <p>Bars count from zero, {forward ? "from the first starting bar you sent" : "as in the downloaded result"}. Bar 0
      trades nothing: its close gives the first signal.
      {" "}Drift is the largest gap between a weight and its target, in percentage points.</p>
    <Pages rows={result.decisions} noun="bars" render={(row) =>
      "Bar " + row.bar + " · " + happened(row, forward) + " · " + drift(row) + " · Cash " + row.cash + " · Equity " + row.equity} />
    {result.fills.length > 0 && <Pages rows={result.fills} noun="fills" render={(row) =>
      "Bar " + row.bar + " · " + row.symbol + " · " + row.side + " " + row.qty + " at " + row.price + " · "
      + FORWARD_REASONS[row.reason] + " · Fee " + row.fee + " · Cash " + row.cash} />}
    {forward && <details><summary>How this account fills and rebalances</summary><p>{result.model.assumptions}</p></details>}
    <details><summary>SHA-256 digests</summary>
      <dl>{(Object.keys(domains) as Array<keyof typeof domains>).map((key) =>
        <div key={key}><dt>{domains[key]}</dt><dd><code>{result.sha256[key]}</code></dd></div>)}</dl>
    </details>
    {!forward && <button type="button" className={button} onClick={download}>Download basket result</button>}
  </section>;
}
