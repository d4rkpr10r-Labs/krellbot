import { type ReactNode, useEffect, useRef, useState } from "react";
import { plainTime } from "../../components/format/timeFormat";
import { getCsrf } from "../../session";
import coverage from "./paperCoverage.json";

type Observation = { sequence: number; observed_ms: number; source_sequence: string | null };
type Item = { venue: string; pair: string; recent: Observation[] };
type Side = "buy" | "sell";
export type Plan = {
  venue: string;
  pair: string;
  first: number;
  last: number;
  cash: string;
  inventory: string;
  max_inventory: string;
  quantity: string;
  lifetime: number;
  reprice_bps: number;
  frozen: number[];
};
type Book = {
  sequence: number;
  observed_ms: number;
  source_sequence: string | null;
  best_bid: string;
  best_ask: string;
  book_sha256: string;
};
type Event = {
  sequence: number;
  order: number;
  side: Side;
  price: string;
  status: string;
  reason: string | null;
  remaining: string;
  queue_ahead: string;
};
type Fill = {
  sequence: number;
  order: number;
  side: Side;
  price: string;
  quantity: string;
  fee: string;
  cash: string;
  inventory: string;
  levels: [string, string][];
  book_sha256: string;
};
type Balance = {
  sequence: number;
  observed_ms: number;
  frozen: boolean;
  cash: string;
  inventory: string;
  reserved_cash: string;
  reserved_units: string;
};
export type Receipt = {
  schema_version: string;
  mode: string;
  venue: string;
  pair: string;
  fill_model: Record<string, unknown> & { assumptions: string };
  fee_bps: number;
  plan: Plan;
  books: Book[];
  events: Event[];
  fills: Fill[];
  ledger: Balance[];
  cash: string;
  inventory: string;
  books_sha256: string;
  ordered_events_sha256: string;
  ordered_fill_sha256: string;
  ledger_sha256: string;
  receipt_sha256: string;
};

const RECEIPT =
  "schema_version mode venue pair fill_model fee_bps plan books events fills ledger cash inventory books_sha256 " +
  "ordered_events_sha256 ordered_fill_sha256 ledger_sha256 receipt_sha256";
const PLAN = "venue pair first last cash inventory max_inventory quantity lifetime reprice_bps frozen";

// The engine replays a book only when it comes under two capture intervals after the one before.
// tests/test_maker_replay_panel_examples.py holds this to the engine.
const BOOK_SPACING_MS = 30_000;
// The engine's words for model maker_book, the only ones shown. The workstation's own answers in
// makerReplayExamples.json hold this copy to them.
const ASSUMPTIONS =
  "Requires an unbroken run of recorded books. A quote joins the best price of one book and fills only from " +
  "later books, at its own price, from opposing size shown at or beyond that price once no recorded size can be " +
  "ahead of it. Size shown at its price bounds the queue ahead. Size taken stays spent while its price is shown. " +
  "Trades between books are unknown and never fill a quote.";
// The checked-in coverage, pinned to the rate the engine charges each venue by test_paper_capabilities.
const RATES: Record<string, { fee_bps: number | null }> = coverage.spot;
const paperRate = (venue: string) => (Object.hasOwn(RATES, venue) ? RATES[venue].fee_bps : null);

// Fixed words only: the text of a network or parsing failure never reaches the page.
const INVALID =
  "Check the replay settings. Book sequences are whole numbers from 1, the last after the first and at most 63 " +
  "later. Cash and units are plain decimals with up to 12 digits before the point, and units up to 8 after it. " +
  "Units per quote is above zero, and neither it nor starting units can pass the maximum. Lifetime is 1 to 63 " +
  "books, the threshold 0 to 10,000 bps, and each frozen book is listed once, inside the range.";
const UNAVAILABLE = "Replay unavailable. The answer could not be checked, so nothing is shown. Try again.";

function refusal(status: number, code: unknown) {
  if (status === 400 || status === 413) return INVALID;
  if (status === 409)
    return (
      "Those books can't be replayed. Choose 2 to 64 books in a row from the pair's latest 64 observations, " +
      "each recorded under 30 seconds after the one before, with no gap or repeat."
    );
  // Only Tailscale answers 401: it no longer knows this login, as after a restart.
  if (status === 401) return "This page's session has ended. Reload the page and log in again.";
  if (code === "remote_read_only")
    return "This Tailscale session is read-only, so it can't run this replay. Use a local session on this computer.";
  if (status === 403) return "This page's session has ended. Reload the page, then try again.";
  return UNAVAILABLE;
}

const HEX = /^[0-9a-f]{64}$/;
const plain = (value: unknown): value is string => typeof value === "string" && /^\d+(?:\.\d+)?$/.test(value);
const whole = (value: unknown): value is number => Number.isSafeInteger(value);
const isSide = (value: unknown): value is Side => value === "buy" || value === "sell";

/** Whether `value` is an object with exactly these keys, so nothing unexpected is shown or saved. */
function shaped(value: unknown, keys: string): value is Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) return false;
  const wanted = keys.split(" ");
  return Object.keys(value).length === wanted.length && wanted.every((key) => Object.hasOwn(value, key));
}

function samePlan(plan: unknown, sent: Plan): boolean {
  if (!shaped(plan, PLAN)) return false;
  const { frozen } = plan;
  return (
    Array.isArray(frozen) &&
    frozen.length === sent.frozen.length &&
    frozen.every((n, i) => n === sent.frozen[i]) &&
    (Object.keys(sent) as (keyof Plan)[]).every((key) => key === "frozen" || plan[key] === sent[key])
  );
}

const isBook = (row: unknown) =>
  shaped(row, "sequence observed_ms source_sequence best_bid best_ask book_sha256") &&
  whole(row.sequence) &&
  whole(row.observed_ms) &&
  (row.source_sequence === null || (typeof row.source_sequence === "string" && /^\d+$/.test(row.source_sequence))) &&
  plain(row.best_bid) &&
  plain(row.best_ask) &&
  typeof row.book_sha256 === "string" &&
  HEX.test(row.book_sha256);

const isEvent = (row: unknown) =>
  shaped(row, "sequence order side price status reason remaining queue_ahead") &&
  whole(row.sequence) &&
  whole(row.order) &&
  isSide(row.side) &&
  [row.price, row.remaining, row.queue_ahead].every(plain) &&
  (row.status === "cancelled"
    ? ["frozen", "reprice", "end_of_window"].includes(row.reason as string)
    : ["placed", "queued", "partially_filled", "filled", "expired"].includes(row.status as string) &&
      row.reason === null);

const isFill = (row: unknown) =>
  shaped(row, "sequence order side price quantity fee cash inventory levels book_sha256") &&
  whole(row.sequence) &&
  whole(row.order) &&
  isSide(row.side) &&
  [row.price, row.quantity, row.fee, row.cash, row.inventory].every(plain) &&
  Array.isArray(row.levels) &&
  row.levels.length > 0 &&
  row.levels.every((level) => Array.isArray(level) && level.length === 2 && level.every(plain)) &&
  typeof row.book_sha256 === "string" &&
  HEX.test(row.book_sha256);

const isBalance = (row: unknown) =>
  shaped(row, "sequence observed_ms frozen cash inventory reserved_cash reserved_units") &&
  whole(row.sequence) &&
  whole(row.observed_ms) &&
  typeof row.frozen === "boolean" &&
  [row.cash, row.inventory, row.reserved_cash, row.reserved_units].every(plain);

/** Whether an answer has exactly the receipt's fields and types, for the market and plan that were sent. */
export function wellFormed(r: unknown, sent: Plan): r is Receipt {
  if (!shaped(r, RECEIPT)) return false;
  const model = r.fill_model;
  return (
    r.schema_version === "1" &&
    r.mode === "paper_replay" &&
    r.venue === sent.venue &&
    r.pair === sent.pair &&
    shaped(model, "id version resolution timeframe size assumptions") &&
    model.id === "maker_book" &&
    model.version === 1 &&
    model.resolution === "order_book" &&
    model.timeframe === "unknown" &&
    model.size === "observed_depth_only" &&
    model.assumptions === ASSUMPTIONS &&
    whole(r.fee_bps) &&
    r.fee_bps === paperRate(sent.venue) &&
    samePlan(r.plan, sent) &&
    Array.isArray(r.books) &&
    r.books.every(isBook) &&
    Array.isArray(r.events) &&
    r.events.every(isEvent) &&
    Array.isArray(r.fills) &&
    r.fills.every(isFill) &&
    Array.isArray(r.ledger) &&
    r.ledger.every(isBalance) &&
    plain(r.cash) &&
    plain(r.inventory) &&
    [r.books_sha256, r.ordered_events_sha256, r.ordered_fill_sha256, r.ledger_sha256, r.receipt_sha256].every(
      (hash) => typeof hash === "string" && HEX.test(hash),
    )
  );
}

type Resting = { order: number; price: bigint; remaining: bigint; placed: number; ahead: bigint };

/**
 * Whether a well-formed receipt agrees with its own plan and with what it shows of each book: the best bid and
 * ask, the time and the exchange sequence. From those it checks every quote's life, every fill's price, fee and
 * balances, and every reservation, step by step as ADR 1008 sets them out, as exact decimals, never as floats.
 * A receipt carries no sizes or deeper levels, so it can't show whether a level a fill took was there, the size
 * ahead when a quote joined, or a fill that should have happened. A book the recorder listed when the replay was
 * sent must have the time and exchange sequence it listed; nothing else ties a book to the recording.
 */
export function reconciles(r: Receipt, sent: Plan, listed: Observation[]): boolean {
  const { first, last, lifetime } = sent;
  if (r.books.length !== last - first + 1 || r.ledger.length !== r.books.length) return false;
  const texts = [sent.cash, sent.inventory, sent.max_inventory, sent.quantity, r.cash, r.inventory];
  for (const b of r.books) texts.push(b.best_bid, b.best_ask);
  for (const e of r.events) texts.push(e.price, e.remaining, e.queue_ahead);
  for (const f of r.fills) texts.push(f.price, f.quantity, f.fee, f.cash, f.inventory, ...f.levels.flat());
  for (const l of r.ledger) texts.push(l.cash, l.inventory, l.reserved_cash, l.reserved_units);
  const places = Math.max(8, ...texts.map((text) => text.split(".")[1]?.length ?? 0));
  const S = 10n ** BigInt(places);
  // A whole number of 10^-places, so sums and products stay exact.
  const x = (text: string) => {
    const [int, fraction = ""] = text.split(".");
    return BigInt(int + fraction.padEnd(places, "0"));
  };
  const lotStep = 10n ** BigInt(places - 8); // Fills come in whole lots of 0.00000001.
  const bps = BigInt(r.fee_bps);
  const withFee = 10000n + bps;
  const repriceBps = BigInt(sent.reprice_bps);
  const lot = x(sent.quantity);
  const cap = x(sent.max_inventory);
  const frozen = new Set(sent.frozen);
  // The recorder keeps Coinbase's exchange sequence with every book, and Kraken sends none.
  const sequenced = sent.venue === "coinbase";
  const known = new Map(listed.map((row) => [row.sequence, row]));
  const min = (a: bigint, b: bigint) => (a < b ? a : b);
  const moved = (quote: Resting, best: bigint) => (quote.price > best ? quote.price - best : best - quote.price);
  const reprices = (quote: Resting, best: bigint) => {
    const by = moved(quote, best);
    return by > 0n && by * 10000n >= quote.price * repriceBps;
  };
  let cash = x(sent.cash);
  let units = x(sent.inventory);
  const resting = new Map<Side, Resting>();
  let nextOrder = 1;
  let e = 0;
  let f = 0;
  for (let i = 0; i < r.books.length; i++) {
    const book = r.books[i];
    const balance = r.ledger[i];
    const before = r.books[i - 1];
    const sequence = first + i;
    const end = sequence === last;
    const listedRow = known.get(sequence);
    const best = { buy: x(book.best_bid), sell: x(book.best_ask) };
    if (
      book.sequence !== sequence ||
      balance.sequence !== sequence ||
      balance.observed_ms !== book.observed_ms ||
      balance.frozen !== frozen.has(sequence) ||
      (book.source_sequence !== null) !== sequenced ||
      (listedRow !== undefined &&
        (listedRow.observed_ms !== book.observed_ms || listedRow.source_sequence !== book.source_sequence)) ||
      // Books are in time and exchange order, each under 30 seconds after the last, and never crossed or locked.
      (before !== undefined &&
        (book.observed_ms <= before.observed_ms ||
          book.observed_ms - before.observed_ms >= BOOK_SPACING_MS ||
          (book.source_sequence !== null &&
            before.source_sequence !== null &&
            BigInt(book.source_sequence) <= BigInt(before.source_sequence)))) ||
      best.buy >= best.sell
    )
      return false;
    // Each quote resting before this book answers for it before anything is cancelled or placed.
    const due = new Set(resting.keys());
    // Within a book: the freeze, what each quote found, cancels and expiries, then new quotes, bid first.
    let step = -1;
    for (; e < r.events.length && r.events[e].sequence === sequence; e++) {
      const event = r.events[e];
      const { side, status } = event;
      const price = x(event.price);
      const remaining = x(event.remaining);
      const ahead = x(event.queue_ahead);
      const phase =
        status === "placed" ? 3 : event.reason === "frozen" ? 0 : status === "cancelled" || status === "expired" ? 2 : 1;
      const at = phase * 2 + (side === "buy" ? 0 : 1);
      if (at <= step || (phase >= 2 && due.size > 0)) return false;
      step = at;
      const quote = resting.get(side);
      if (phase === 3) {
        const other = resting.get(side === "buy" ? "sell" : "buy");
        if (end || quote || event.order !== nextOrder || price !== best[side] || remaining <= 0n) return false;
        if (side === "buy") {
          // The whole bid and its fee are funded, within the limit, and it never meets the offer.
          if (
            frozen.has(sequence) ||
            remaining !== min(lot, cap - units) ||
            remaining * price * withFee > cash * S * 10000n ||
            (other && price >= other.price)
          )
            return false;
        } else if (remaining !== min(lot, units) || (other && price <= other.price)) return false;
        resting.set(side, { order: nextOrder++, price, remaining, placed: sequence, ahead });
        continue;
      }
      if (!quote || quote.order !== event.order || quote.price !== price) return false;
      if (phase === 1) {
        // The bound on recorded size ahead never grows.
        if (!due.delete(side) || ahead > quote.ahead) return false;
        quote.ahead = ahead;
        if (status === "queued") {
          if (remaining !== quote.remaining) return false;
          continue;
        }
        const fill = r.fills[f++];
        if (
          fill === undefined ||
          ahead !== 0n ||
          fill.sequence !== sequence ||
          fill.order !== event.order ||
          fill.side !== side ||
          x(fill.price) !== price ||
          fill.book_sha256 !== book.book_sha256
        )
          return false;
        const quantity = x(fill.quantity);
        const fee = x(fill.fee);
        // Opposing levels best first, each once, at or beyond the quote's price, in whole lots.
        let taken = 0n;
        let previous: bigint | null = null;
        for (const [levelPrice, levelSize] of fill.levels) {
          const at = x(levelPrice);
          const size = x(levelSize);
          if (
            size === 0n ||
            size % lotStep !== 0n ||
            (previous !== null && (side === "buy" ? at <= previous : at >= previous)) ||
            (side === "buy" ? at > price || at < best.sell : at < price || at > best.buy)
          )
            return false;
          previous = at;
          taken += size;
        }
        // The fee is the paper taker rate on the quote's own price, exact, with no rounding.
        if (taken !== quantity || quantity > quote.remaining || fee * S * 10000n !== price * quantity * bps)
          return false;
        const notional = price * quantity;
        const after = side === "buy" ? cash * S - notional - fee * S : cash * S + notional - fee * S;
        units = side === "buy" ? units + quantity : units - quantity;
        if (x(fill.cash) * S !== after || x(fill.inventory) !== units) return false;
        cash = x(fill.cash);
        quote.remaining -= quantity;
        if (remaining !== quote.remaining || (status === "filled") !== (quote.remaining === 0n)) return false;
        if (quote.remaining === 0n) resting.delete(side);
        continue;
      }
      if (remaining !== quote.remaining || ahead !== quote.ahead) return false;
      if (phase === 0) {
        if (side !== "buy" || !frozen.has(sequence) || !due.delete(side)) return false;
      } else {
        const expires = sequence - quote.placed >= lifetime;
        const ended =
          event.reason === "end_of_window"
            ? end
            : status === "expired"
              ? !end && expires
              : !end && !expires && reprices(quote, best[side]);
        if (!ended) return false;
      }
      resting.delete(side);
    }
    if (due.size > 0) return false;
    // Nothing rests past the last book, a quote still resting was due for no cancel, and one that could have
    // been placed was.
    for (const [side, quote] of resting)
      if (end || (quote.placed < sequence && (sequence - quote.placed >= lifetime || reprices(quote, best[side]))))
        return false;
    const bid = resting.get("buy");
    const ask = resting.get("sell");
    if (!end) {
      const size = min(lot, cap - units);
      // The offer a bid would have met is one that rested before this book's new quotes.
      const blocker = ask && ask.placed < sequence ? ask : undefined;
      if (
        !bid &&
        !(
          frozen.has(sequence) ||
          size <= 0n ||
          size * best.buy * withFee > cash * S * 10000n ||
          (blocker && best.buy >= blocker.price)
        )
      )
        return false;
      if (!ask && units > 0n && !(bid && best.sell <= bid.price)) return false;
    }
    if (
      x(balance.cash) !== cash ||
      x(balance.inventory) !== units ||
      x(balance.reserved_cash) * S * 10000n !== (bid ? bid.remaining * bid.price * withFee : 0n) ||
      x(balance.reserved_units) !== (ask ? ask.remaining : 0n)
    )
      return false;
  }
  return e === r.events.length && f === r.fills.length && x(r.cash) === cash && x(r.inventory) === units;
}

const ascii = (text: string) =>
  text.replace(/[\u007f-\uffff]/g, (c) => "\\u" + c.charCodeAt(0).toString(16).padStart(4, "0"));

/** The engine's digest encoding: sorted keys, no spaces, ASCII escapes, whole numbers only. */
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

async function sha256(value: unknown): Promise<string> {
  const hash = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(canonical(value)));
  return Array.from(new Uint8Array(hash), (b) => b.toString(16).padStart(2, "0")).join("");
}

/** Whether every digest binds what it names. Without SHA-256 in the browser, nothing counts as checked. */
export async function sealed(r: Receipt): Promise<boolean> {
  const { receipt_sha256, ...rest } = r;
  const found = await Promise.all([r.books, r.events, r.fills, r.ledger, rest].map(sha256));
  const claimed = [r.books_sha256, r.ordered_events_sha256, r.ordered_fill_sha256, r.ledger_sha256, receipt_sha256];
  return found.every((hash, i) => hash === claimed[i]);
}

const FIELDS = [
  ["first", "First book sequence"],
  ["last", "Last book sequence"],
  ["cash", "Starting cash"],
  ["inventory", "Starting units"],
  ["max_inventory", "Maximum units"],
  ["quantity", "Units per quote"],
  ["lifetime", "Lifetime (later books)"],
  ["reprice_bps", "Reprice threshold (bps)"],
  ["frozen", "Frozen book sequences (optional)"],
] as const;
type Fields = Record<(typeof FIELDS)[number][0], string>;
const DECIMALS: string[] = ["cash", "inventory", "max_inventory", "quantity"];

/** The plan to send, or null when a whole number can't be read. Decimals go as typed for the engine to check. */
function planned(item: Item, fields: Fields): Plan | null {
  const counts = [fields.first, fields.last, fields.lifetime, fields.reprice_bps].map((v) => v.trim());
  const frozen = fields.frozen.trim() ? fields.frozen.split(",").map((v) => v.trim()) : [];
  if (![...counts, ...frozen].every((v) => /^\d{1,15}$/.test(v))) return null;
  const [first, last, lifetime, reprice_bps] = counts.map(Number);
  return {
    venue: item.venue,
    pair: item.pair,
    first,
    last,
    cash: fields.cash.trim(),
    inventory: fields.inventory.trim(),
    max_inventory: fields.max_inventory.trim(),
    quantity: fields.quantity.trim(),
    lifetime,
    reprice_bps,
    frozen: frozen.map(Number),
  };
}

function counted(n: number, noun: string) {
  return `${n} ${noun}${n === 1 ? "" : "s"}`;
}

const SIDES: Record<Side, string> = { buy: "Bid", sell: "Offer" };
const EVENTS: Record<string, string> = {
  placed: "Placed",
  queued: "Waiting",
  partially_filled: "Partly filled",
  filled: "Filled",
  expired: "Expired",
  frozen: "Cancelled: bids frozen",
  reprice: "Cancelled: price moved",
  end_of_window: "Cancelled: last book",
};

function download(bytes: string) {
  const url = URL.createObjectURL(new Blob([bytes], { type: "application/json" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = "maker-replay.json";
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function Table({ label, head, children }: { label: string; head: string[]; children: ReactNode }) {
  return (
    <div className="kbot-paper-runs__scroll" tabIndex={0} role="region" aria-label={label}>
      <table className="kbot-paper-runs__fills">
        <thead>
          <tr>
            {head.map((name) => (
              <th key={name} scope="col">
                {name}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>{children}</tbody>
      </table>
    </div>
  );
}

function Result({ receipt: r, bytes }: { receipt: Receipt; bytes: string }) {
  const books = new Map(r.books.map((book) => [book.sequence, book]));
  return (
    <>
      <p>
        Starting cash {r.plan.cash} and units {r.plan.inventory}. After book #{r.plan.last}: cash {r.cash} and
        units {r.inventory}. Nothing here is in your paper wallet, and no profit or loss is reported.
      </p>
      <p>
        Each fill pays the venue's paper taker rate, {r.fee_bps} bps, exact. {ASSUMPTIONS}
      </p>
      <p>
        The real place in line is unknown. Ahead, at most, is the most recorded size that could still be ahead of a
        quote. Hidden size and trades between books are never seen, so a replay can miss fills that happened.
      </p>
      <p>
        Before showing this, the panel checked that the answer is for this pair and these settings and that its five
        digests match. Its books run in time and exchange order, each under 30 seconds after the one before, and
        match the times and exchange sequences the recorder listed. From each book's best bid and ask, it checked
        where and when each quote was placed and ended, that each fill is at the quote's own price with no size
        counted ahead, and every fee, balance and reservation, exactly.
      </p>
      <p>
        It sees only each book's best bid and ask, time and exchange sequence. It does not check sizes or deeper
        levels, whether a level a fill took was there, the size ahead when a quote joined, a fill that should have
        happened, each book's own digest, or the time and exchange sequence of a book outside the observations
        listed.
      </p>
      {r.events.length === 0 ? (
        <p>
          No quote was placed. A bid needs cash for its whole size and fee, and an offer needs units already held.
        </p>
      ) : (
        <Table
          label="Simulated order events"
          head={["Book", "Order", "Quote", "Price", "Event", "Remaining", "Ahead, at most"]}
        >
          {r.events.map((e, i) => (
            <tr key={i}>
              <td className="kbot-paper-runs__num">#{e.sequence}</td>
              <td className="kbot-paper-runs__num">{e.order}</td>
              <td className="kbot-paper-runs__word">{SIDES[e.side]}</td>
              <td className="kbot-paper-runs__num">{e.price}</td>
              <td className="kbot-paper-runs__word">{EVENTS[e.reason ?? e.status]}</td>
              <td className="kbot-paper-runs__num">{e.remaining}</td>
              <td className="kbot-paper-runs__num">{e.queue_ahead}</td>
            </tr>
          ))}
        </Table>
      )}
      {r.fills.length === 0 ? (
        <p>No simulated fills. No later book showed opposing size at a quote's price once nothing could be ahead.</p>
      ) : (
        <Table
          label="Simulated fills"
          head={["Book", "Order", "Quote", "Units", "Price", "Fee", "Levels taken", "Cash after", "Units after"]}
        >
          {r.fills.map((fill, i) => (
            <tr key={i}>
              <td className="kbot-paper-runs__num">#{fill.sequence}</td>
              <td className="kbot-paper-runs__num">{fill.order}</td>
              <td className="kbot-paper-runs__word">{SIDES[fill.side]}</td>
              <td className="kbot-paper-runs__num">{fill.quantity}</td>
              <td className="kbot-paper-runs__num">{fill.price}</td>
              <td className="kbot-paper-runs__num">{fill.fee}</td>
              <td className="kbot-paper-runs__num">
                {fill.levels.map(([price, size]) => `${size} at ${price}`).join(" · ")}
              </td>
              <td className="kbot-paper-runs__num">{fill.cash}</td>
              <td className="kbot-paper-runs__num">{fill.inventory}</td>
            </tr>
          ))}
        </Table>
      )}
      <Table
        label="Simulated account after each book"
        head={["Book", "Recorded", "Best bid", "Best ask", "Cash", "Reserved cash", "Units", "Reserved units", "Bids"]}
      >
        {r.ledger.map((row) => {
          const book = books.get(row.sequence) as Book;
          const at = plainTime(row.observed_ms, { seconds: true });
          return (
            <tr key={row.sequence}>
              <td className="kbot-paper-runs__num">#{row.sequence}</td>
              <td className="kbot-paper-runs__num">
                <time dateTime={at.iso ?? undefined} title={at.iso ?? undefined}>
                  {at.text}
                </time>
              </td>
              <td className="kbot-paper-runs__num">{book.best_bid}</td>
              <td className="kbot-paper-runs__num">{book.best_ask}</td>
              <td className="kbot-paper-runs__num">{row.cash}</td>
              <td className="kbot-paper-runs__num">{row.reserved_cash}</td>
              <td className="kbot-paper-runs__num">{row.inventory}</td>
              <td className="kbot-paper-runs__num">{row.reserved_units}</td>
              <td className="kbot-paper-runs__word">{row.frozen ? "Frozen" : "Open"}</td>
            </tr>
          );
        })}
      </Table>
      <p>
        Books SHA-256 <code>{r.books_sha256}</code>
      </p>
      <p>
        Receipt SHA-256 <code>{r.receipt_sha256}</code>
      </p>
      <button type="button" className="kbot-paper-runs__action" onClick={() => download(bytes)}>
        Download replay
      </button>
    </>
  );
}

export function MakerReplay({ item }: { item: Item }) {
  const [open, setOpen] = useState(false);
  return (
    <details className="kbot-paper-runs__export-details" onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary>Replay two-sided quotes</summary>
      {open && <Replay item={item} />}
    </details>
  );
}

function Replay({ item }: { item: Item }) {
  const [fields, setFields] = useState<Fields>(() => ({
    first: String(item.recent[0]?.sequence ?? ""),
    last: String(item.recent.at(-1)?.sequence ?? ""),
    cash: "1000",
    inventory: "0",
    max_inventory: "3",
    quantity: "1",
    lifetime: "4",
    reprice_bps: "50",
    frozen: "",
  }));
  const [shown, setShown] = useState<{ receipt: Receipt; bytes: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const active = useRef<AbortController | null>(null);
  useEffect(() => () => active.current?.abort(), []);

  // Any edit also stops a running replay, so an answer for the old settings never shows beside new ones.
  function clear() {
    active.current?.abort();
    active.current = null;
    setBusy(false);
    setShown(null);
    setError("");
  }
  async function replay() {
    // The button stays focusable while a replay runs, so a repeated press must not send a second one.
    if (active.current) return;
    clear();
    const sent = planned(item, fields);
    if (sent === null) {
      setError(INVALID);
      return;
    }
    // The observations listed now: an answer giving one of them another time or exchange sequence is refused.
    const listed = item.recent;
    const controller = new AbortController();
    active.current = controller;
    setBusy(true);
    try {
      let response: Response;
      try {
        response = await fetch("/api/v1/paper/maker-replay", {
          method: "POST",
          credentials: "same-origin",
          signal: controller.signal,
          redirect: "error",
          headers: { "Content-Type": "application/json", "X-Krellbot-CSRF": getCsrf() },
          body: JSON.stringify(sent),
        });
      } catch {
        if (!controller.signal.aborted) setError("Krellbot didn't answer. Check that it is still running, then try again.");
        return;
      }
      if (controller.signal.aborted) return;
      if (!response.ok) {
        const code = response.status === 403 ? (await response.json().catch(() => null))?.code : null;
        if (!controller.signal.aborted) setError(refusal(response.status, code));
        return;
      }
      const body: unknown = await response.json();
      // Checked in full before anything is shown or can be saved.
      const receipt = wellFormed(body, sent) && reconciles(body, sent, listed) ? body : null;
      const verified = receipt !== null && (await sealed(receipt));
      if (controller.signal.aborted) return;
      if (receipt && verified) setShown({ receipt, bytes: canonical(receipt) });
      else setError(UNAVAILABLE);
    } catch {
      if (!controller.signal.aborted) setError(UNAVAILABLE);
    } finally {
      if (!controller.signal.aborted) {
        active.current = null;
        setBusy(false);
      }
    }
  }
  return (
    <div>
      <p>
        A simulation, not a record of fills. It rests a hypothetical bid and offer on this pair's recorded books
        and follows them through the books after. It starts from the cash and units entered here, and never reads
        or changes your paper wallet, a run or an order. Quotes join the best bid and best ask, and fill only from
        opposing size a later book shows at or beyond their price. The real place in line is unknown.
      </p>
      <fieldset className="kbot-paper-runs__intrabar" onChange={clear}>
        <legend>Quotes to replay</legend>
        <p>
          Choose 2 to 64 books in a row from the pair's latest 64 observations. Frozen books, separated by commas,
          withdraw the bid and place none. The last book cancels what is left.
        </p>
        {FIELDS.map(([key, label]) => (
          <label key={key}>
            {label}
            <input
              inputMode={DECIMALS.includes(key) ? "decimal" : key === "frozen" ? "text" : "numeric"}
              value={fields[key]}
              onChange={(e) => setFields({ ...fields, [key]: e.target.value })}
            />
          </label>
        ))}
        <button
          type="button"
          className="kbot-paper-runs__action"
          disabled={FIELDS.some(([key]) => key !== "frozen" && !fields[key].trim())}
          aria-disabled={busy}
          onClick={replay}
        >
          {busy ? "Replaying…" : "Replay quotes"}
        </button>
      </fieldset>
      {error && <p role="alert">{error}</p>}
      {/* Mounted before any replay, so a new result is announced when it arrives. */}
      <p role="status">
        {shown &&
          `${counted(shown.receipt.events.length, "order event")} · ` +
            `${counted(shown.receipt.fills.length, "simulated fill")} · Simulated, not your paper wallet`}
      </p>
      {shown && <Result receipt={shown.receipt} bytes={shown.bytes} />}
    </div>
  );
}
