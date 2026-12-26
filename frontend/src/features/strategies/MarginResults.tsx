import type { Ref } from "react";
import { HEX, Pages, sha256, shaped } from "./BasketResults";

type Carry = { bar: number; rate: string; mark: string; collateral_change: string };
type Fill = {
  bar: number; side: "buy" | "sell"; qty: string; price: string; fee: string; reason: string;
  collateral: string; cash_change: string; uncovered: string; cash: string;
};
type Decision = {
  bar: number; signal: string; reason: string; first_fill: number; cash: string; collateral: string;
  maintenance: string; equity: string; signed_quantity: string; stop: string | null; liquidation_price: string | null;
};
export type Margin = {
  version: 1; mode: "paper_replay" | "forward_paper";
  model: { id: "isolated_mark"; version: 1; resolution: "bar"; timeframe: string; size: "unknown"; assumptions: string };
  starting_cash: string; quote: string; product: "linear_perpetual" | "spot_margin_short"; side: "long" | "short";
  leverage: number; cash: string; equity: string; collateral: string; signed_quantity: string;
  entry_price: string | null; stop: string | null; liquidation_price: string | null;
  net_carry: string; liquidations: number; uncovered: string;
  carry: Carry[]; fills: Fill[]; decisions: Decision[];
  sha256: { pack: string; recording: string; cash: string; decisions: string };
};

const button = "kbot-strategy-editor__action";
const domains = { pack: "Pack", recording: "Recording", decisions: "Ordered decisions", cash: "Cash ledger" } as const;
// The engine writes every amount as exact fixed-point text, shown here as written. Only some can be negative.
const AMOUNT = /^\d+(\.\d+)?$/;
const SIGNED = /^-?\d+(\.\d+)?$/;
const ZERO = /^-?0(\.0+)?$/;
const LEDGER = "starting_cash quote product side leverage cash equity collateral signed_quantity entry_price stop " +
  "liquidation_price net_carry liquidations uncovered";
// The names docs/margin-replay.md gives each signal, outcome and fill reason.
const SIGNALS: Record<string, string> = { entry: "Entry signal", exit: "Exit signal", flat: "Flat signal", warmup: "Warm-up" };
const OUTCOMES: Record<string, string> = {
  warmup: "", flat: "", exit: "", entry: "Opened", hold: "Held", frozen: "Frozen: the entry was refused",
  below_lot: "Refused: the cap pays for less than one lot",
  below_maintenance: "Refused: the opening mark would put it at or below maintenance",
  signal_exit: "Closed on the exit signal", stop: "Stopped", liquidation: "Liquidated",
};
const REASONS: Record<string, string> = { entry: "entry", signal_exit: "exit signal", stop: "stop", liquidation: "liquidation" };
// Only a forward paper account's close closes as a manual exit, on a bar that reads as the close (docs/forward-paper.md),
// whether the person asked for it or the account closed itself near its limits.
const FORWARD_REASONS: Record<string, string> = { ...REASONS, manual_exit: "account close" };
const FORWARD_OUTCOMES: Record<string, string> = {
  ...OUTCOMES, frozen: "This bar could not open a position", close: "Account close",
};
const PRODUCTS: Record<string, string> = { linear_perpetual: "Linear perpetual", spot_margin_short: "Spot margin short" };
// The engine's words for its model (`MARGIN_MODELS`). The route's own answers in the tests pin this copy.
const ASSUMPTIONS =
  "Signals from the closed bar act at the next trade open. One isolated position takes the most whole lots whose " +
  "margin, the notional divided by the leverage, and fee fit the account cap. It posts that margin rounded up to 12 " +
  "decimals, or the cap less the fee when rounding up would exceed it. Each bar runs in time order, its open first. " +
  "Carry due at the open settles on the opening mark for a position held before it: positive funding moves from " +
  "long to short, and borrow interest from the short. Then an opening mark at or past the liquidation price " +
  "liquidates there, a trade open at or past the stop closes there, and an exit signal closes at the trade open. An " +
  "entry is refused on a frozen bar or when the opening mark already puts it at or below maintenance. During the " +
  "bar, a mark extreme at or past the liquidation price liquidates at that price before a trade extreme at or past " +
  "the stop closes at the stop. Every fill pays the recording's fee, and a liquidation also pays the liquidation " +
  "fee, but a close never charges more than its collateral holds at the fill price. A liquidation fee of at least " +
  "the maintenance rate takes all that is left. Only a loss beyond the collateral is uncovered, and it is never " +
  "taken from cash. Size is unknown.";

const amount = (value: unknown) => typeof value === "string" && AMOUNT.test(value);
const signed = (value: unknown) => typeof value === "string" && SIGNED.test(value);
const optional = (value: unknown) => value === null || amount(value);
const whole = (value: unknown) => Number.isSafeInteger(value) && (value as number) >= 0;
const known = (table: Record<string, string>, value: unknown) => typeof value === "string" && Object.hasOwn(table, value);

function carried(row: unknown): row is Carry {
  return shaped(row, "bar rate mark collateral_change") && whole(row.bar) && signed(row.rate) && amount(row.mark)
    && signed(row.collateral_change);
}

function filled(row: unknown, reasons: Record<string, string>): row is Fill {
  return shaped(row, "bar side qty price fee reason collateral cash_change uncovered cash") && whole(row.bar)
    && (row.side === "buy" || row.side === "sell") && known(reasons, row.reason)
    && [row.qty, row.price, row.fee, row.uncovered, row.cash].every(amount) && signed(row.collateral)
    && signed(row.cash_change);
}

function decided(row: unknown, bar: number, fills: number, outcomes: Record<string, string>): row is Decision {
  return shaped(row, "bar signal reason first_fill cash collateral maintenance equity signed_quantity stop liquidation_price")
    && row.bar === bar && known(SIGNALS, row.signal) && known(outcomes, row.reason) && whole(row.first_fill)
    && (row.first_fill as number) <= fills && [row.cash, row.maintenance].every(amount)
    && [row.collateral, row.equity, row.signed_quantity].every(signed) && optional(row.stop)
    && optional(row.liquidation_price);
}

/** As the engine leaves a position: flat with no stop or liquidation price, or open on the plan's side with a stop. */
function held(side: unknown, quantity: string, stop: unknown, liquidation: unknown) {
  if (ZERO.test(quantity)) return stop === null && liquidation === null;
  return stop !== null && quantity.startsWith("-") === (side === "short");
}

/** An entry trades on the plan's side, and every close on the other. */
function sided(row: Fill, side: unknown) {
  return (row.side === "sell") === ((row.reason === "entry") === (side === "short"));
}

/**
 * The answer as a margin result, or null unless its shape and model are the engine's, its product, side and leverage
 * are the saved plan's, its revision and pack digest are the revision sent, its recording digest is that of the
 * recording sent, and its other digests bind the bars, fills, carry and ledger shown. Without SHA-256 in the browser,
 * nothing counts as checked.
 */
export async function checkedMargin(
  answer: unknown, revision: string, sent: string, plan: Record<string, unknown> | undefined,
): Promise<Margin | null> {
  if (!shaped(answer, "revision_id result") || answer.revision_id !== revision) return null;
  return checked(answer.result, revision, sent, plan);
}

/**
 * A forward paper account's margin result, checked as a replay's is, except that only the account holds its bars:
 * their digest is shown, not checked. It can also hold the close of a close request and the bar it fell on.
 */
export function checkedForwardMargin(
  result: unknown, revision: string, plan: Record<string, unknown> | undefined,
): Promise<Margin | null> {
  return checked(result, revision, null, plan);
}

async function checked(
  r: unknown, revision: string, sent: string | null, plan: Record<string, unknown> | undefined,
): Promise<Margin | null> {
  const forward = sent === null;
  const [reasons, outcomes] = forward ? [FORWARD_REASONS, FORWARD_OUTCOMES] : [REASONS, OUTCOMES];
  if (!shaped(r, "version mode model carry fills decisions sha256 " + LEDGER)) return null;
  const { model, sha256: digests, carry, fills, decisions } = r;
  const saved = (plan?.execution as Record<string, unknown> | undefined)?.margin as Record<string, unknown> | undefined;
  if (r.version !== 1 || r.mode !== (forward ? "forward_paper" : "paper_replay")
    || !shaped(model, "id version resolution timeframe size assumptions") || model.id !== "isolated_mark"
    || model.version !== 1 || model.size !== "unknown" || model.resolution !== "bar"
    || typeof plan?.timeframe !== "string" || model.timeframe !== plan.timeframe || model.assumptions !== ASSUMPTIONS
    || !known(PRODUCTS, r.product) || r.product !== saved?.product || r.side !== saved?.side
    || r.leverage !== saved?.leverage || typeof r.quote !== "string" || !r.quote || !whole(r.liquidations)
    || ![r.starting_cash, r.cash, r.uncovered].every(amount)
    || ![r.equity, r.collateral, r.signed_quantity, r.net_carry].every(signed)
    || ![r.entry_price, r.stop, r.liquidation_price].every(optional)
    || !shaped(digests, "pack recording cash decisions") || digests.pack !== revision
    || ![digests.recording, digests.cash, digests.decisions].every((value) => typeof value === "string" && HEX.test(value))
    || !Array.isArray(carry) || !Array.isArray(fills) || !Array.isArray(decisions)) return null;
  if (!carry.every(carried) || !fills.every((row) => filled(row, reasons) && sided(row, r.side))) return null;
  const closed = (fills as Fill[]).filter((row) => row.reason === "liquidation").length;
  if (closed !== r.liquidations || !held(r.side, r.signed_quantity as string, r.stop, r.liquidation_price)
    || (r.entry_price === null) !== ZERO.test(r.signed_quantity as string)) return null;
  // One decision for every bar after the first, in order.
  if (!decisions.length || !decisions.every((row, i) => decided(row, i + 1, fills.length, outcomes)
    && held(r.side, row.signed_quantity, row.stop, row.liquidation_price))) return null;
  const ledger = Object.fromEntries(LEDGER.split(" ").map((key) => [key, r[key]]));
  try {
    // The engine reads a recording that starts with a byte order mark, as JSON.parse does not.
    const sources = sent === null ? [] : [JSON.parse(sent.replace(/^\uFEFF/, ""))];
    const found = await Promise.all([...sources, { signals: decisions, fills, carry }, ledger].map(sha256));
    if (found.join() !== [...(forward ? [] : [digests.recording]), digests.decisions, digests.cash].join()) return null;
  } catch {
    return null;
  }
  return r as Margin;
}

const unsigned = (text: string) => text.replace(/^-/, "");
const times = (count: number) => count === 1 ? "once" : count + " times";

function liquidated(result: Margin) {
  return result.liquidations ? "Liquidated " + times(result.liquidations) : "No liquidation";
}

export function marginSummary(result: Margin) {
  const count = result.fills.length;
  const uncovered = ZERO.test(result.uncovered) ? "" : " · Uncovered loss " + result.uncovered + " " + result.quote;
  return count + " simulated fill" + (count === 1 ? "" : "s") + " · " + liquidated(result) + uncovered;
}

/** Net carry in the words of the product: funding can go either way, a borrow only pays. */
function netCarry(result: Margin) {
  const name = result.product === "linear_perpetual" ? "Net funding" : "Borrow interest";
  const way = ZERO.test(result.net_carry) ? "" : result.net_carry.startsWith("-") ? " paid" : " received";
  return name + way + " " + unsigned(result.net_carry) + " " + result.quote;
}

function payment(row: Carry, result: Margin) {
  const rate = (result.product === "linear_perpetual" ? "Funding" : "Interest") + " rate " + row.rate + " on mark " + row.mark;
  const change = ZERO.test(row.collateral_change) ? "Nothing changed hands"
    : (row.collateral_change.startsWith("-") ? "Paid " : "Received ") + unsigned(row.collateral_change) + " " + result.quote;
  return "Bar " + row.bar + " · " + rate + " · " + change;
}

/** What a bar did, as docs/margin-replay.md names it, and the position it left at the close. */
function happened(row: Decision, forward: boolean) {
  const outcome = (forward ? FORWARD_OUTCOMES : OUTCOMES)[row.reason];
  const position = ZERO.test(row.signed_quantity) ? "" : " · Collateral " + row.collateral + " · Maintenance "
    + row.maintenance + " · " + (row.liquidation_price === null ? "No liquidation price" : "Liquidation price " + row.liquidation_price);
  return "Bar " + row.bar + " · " + SIGNALS[row.signal] + (outcome ? " · " + outcome : "") + position + " · Cash " + row.cash
    + " · Equity " + row.equity;
}

function fill(row: Fill) {
  const money = row.reason === "entry" ? "Margin posted " + row.collateral
    : "Returned " + row.cash_change + (ZERO.test(row.uncovered) ? "" : " · Uncovered loss " + row.uncovered);
  return "Bar " + row.bar + " · " + row.side + " " + row.qty + " at " + row.price + " · " + FORWARD_REASONS[row.reason] + " · Fee "
    + row.fee + " · " + money + " · Cash " + row.cash;
}

export function MarginResults({ result, heading }: { result: Margin; heading: Ref<HTMLHeadingElement> }) {
  const quote = result.quote;
  const last = result.decisions[result.decisions.length - 1];
  const open = !ZERO.test(result.signed_quantity);
  const side = result.side === "short" ? "Short" : "Long";
  const perpetual = result.product === "linear_perpetual";
  const forward = result.mode === "forward_paper";
  function download() {
    const url = URL.createObjectURL(new Blob([JSON.stringify(result)], { type: "application/json" }));
    const link = document.createElement("a");
    link.download = "margin-replay.json";
    link.href = url;
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  return <section aria-label="Margin results">
    <h5 ref={heading} tabIndex={-1}>{forward ? "Account result" : "Simulated result"}</h5>
    <p>{forward ? "Simulated on the bars you sent. Not market performance and not a forecast."
      : "Simulated on this recording. Not market performance and not a forecast."}</p>
    <p>Terms, marks and rates as entered · Isolated collateral · Available size unknown</p>
    <h5>Position at the last close</h5>
    <p><strong>{PRODUCTS[result.product]} · {side} · {result.leverage}× leverage</strong></p>
    <p>{open
      ? side + " " + unsigned(result.signed_quantity) + " open at " + result.entry_price + " · Stop " + result.stop + " · "
        + (result.liquidation_price === null ? "No liquidation price: the collateral covers the whole position"
          : "Liquidation price " + result.liquidation_price)
      : "No open position"}</p>
    {/* A liquidation and an uncovered loss read in bold words right after the position, never by colour alone. */}
    <p>{result.liquidations
      ? <><strong>{liquidated(result)}</strong>: the mark reached the liquidation price.</>
      : liquidated(result)}</p>
    {!ZERO.test(result.uncovered) && <p><strong>Uncovered loss {result.uncovered} {quote}</strong>: the loss beyond the
      isolated collateral. It is never taken from cash.</p>}
    <p>Starting cash {result.starting_cash} {quote} · Cash {result.cash} {quote}
      {open && <> · Collateral {result.collateral} {quote} · Maintenance {last.maintenance} {quote}</>}
      {" "}· Equity {result.equity} {quote}</p>
    <p>{netCarry(result)}</p>
    {result.carry.length > 0
      ? <Pages rows={result.carry} noun={perpetual ? "funding payments" : "interest payments"}
          render={(row) => payment(row, result)} />
      : <p>No {perpetual ? "funding" : "borrow interest"} fell due while a position was open.</p>}
    <p>Bars count from zero, {forward ? "from the first starting bar you sent" : "as in the downloaded result"}. Bar 0
      trades nothing: its close gives the first signal.</p>
    <Pages rows={result.decisions} noun="bars" render={(row) => happened(row, forward)} />
    {result.fills.length > 0 && <Pages rows={result.fills} noun="fills" render={fill} />}
    <details><summary>{forward ? "How this account fills, pays and liquidates" : "How this replay fills, pays and liquidates"}</summary><p>{result.model.assumptions}</p></details>
    <details><summary>SHA-256 digests</summary>
      <dl>{(Object.keys(domains) as Array<keyof typeof domains>).map((key) =>
        <div key={key}><dt>{domains[key]}</dt><dd><code>{result.sha256[key]}</code></dd></div>)}</dl>
    </details>
    {!forward && <button type="button" className={button} onClick={download}>Download margin result</button>}
  </section>;
}
