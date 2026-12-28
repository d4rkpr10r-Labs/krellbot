import { type Ref, useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import { plainTime } from "../../components/format/timeFormat";
import { getCsrf } from "../../session";
import { ASSUMPTIONS, EVENTS as REPLAY_EVENTS, HEX, SIDES, Table, shaped } from "./MakerReplay";
import "./MakerAccount.signal.css";

type Market = { venue: string; pair: string };
type Side = "buy" | "sell";
type Action = "read" | "start" | "advance" | "close";
type Status = "active" | "closing" | "closed";
// unread: nothing is known, so only a read is offered. none: a read found no account. known: `account` is the last read.
type Known = "unread" | "none" | "known";
type Book = {
  sequence: number;
  observed_ms: number;
  source_sequence: string | null;
  best_bid: string;
  best_ask: string;
  book_sha256: string;
};
type Quote = { order: number; side: Side; price: string; remaining: string; placed: number; ahead: string };
type OrderEvent = {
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
  order: number | null;
  side: Side;
  price: string;
  quantity: string;
  fee: string;
  cash: string;
  inventory: string;
  levels: [string, string][];
  book_sha256: string;
};
type Settings = { cash: string; quantity: string; max_inventory: string; lifetime: number; reprice_bps: number };
type Step = { action: "start" | "advance" | "close"; book: Book | null; gap: boolean; blocked: boolean; events: OrderEvent[]; fills: Fill[] };
/** The route's answer: one market's maker account after its last step. */
type Answer = {
  account_id: string;
  venue: string;
  pair: string;
  status: Status;
  receipt: string;
  fee_bps: number;
  settings: Settings;
  books_read: number;
  last_book: Book;
  quotes: Quote[];
  cash: string;
  inventory: string;
  reserved_cash: string;
  reserved_units: string;
  open_cost: string;
  realized_after_fees: string;
  step: Step;
};
type Fields = Record<keyof Settings, string>;

const ROUTE = "/api/v1/paper/forward-maker";
const button = "kbot-paper-runs__action";
// The route's own limit on the whole command, refused here before anything is sent.
const LIMIT = 4096;
// A step reads one recorded book and saves the account's file, so an answer this late means something is wrong.
const DEADLINE_MS = 60_000;
// The most books an account reads. Within 1% of it the account closes itself.
const MAX_BOOKS = 10_000;
const STATES: Record<Status, string> = { active: "Active", closing: "Closing", closed: "Closed" };
const TOO_LARGE =
  "These settings are too long to send. Cash has at most 12 digits before the point and 18 after it, and units at " +
  "most 12 before and 8 after.";
const WHOLE =
  "Lifetime and the reprice threshold are whole numbers: lifetime 1 to 63 later books, the threshold 0 to 10,000 bps.";

// Every code the forward maker route can answer, in plain words. tests/test_maker_account_screen_words_every_refusal.py
// checks this list against the route's own.
const REFUSALS: Record<string, string> = {
  invalid_request: "The workstation could not read the request. Reload the page and try again.",
  maker_request_too_large: TOO_LARGE,
  invalid_maker_command: "Krellbot can't keep a maker account for this pair. A Coinbase pair reads like ETH-USD, and a " +
    "Kraken pair must be one the recorder supports.",
  maker_book_unavailable: "No recorded book this account can use was found, so nothing changed. A start needs a book of " +
    "this pair recorded in the last 30 seconds: watch the pair and choose Record due books just before. A step needs " +
    "the newest book recorded under the account's pair to be readable and not dated after this computer's clock: " +
    "choose Record due books again, then step.",
  maker_no_new_book: "Nothing has been recorded under the account's pair since its last step, so nothing changed. Choose " +
    "Record due books, then step again. A pair is due 15 seconds after its last book, and each pass records up to " +
    "two due pairs a venue.",
  maker_account_not_found: "This account no longer exists. It may have been retired by hand. Read the account again.",
  maker_account_exists: "This market already has a maker account, perhaps started in another window or under the other " +
    "Kraken spelling. Its settings never change. Read it to carry on.",
  maker_entries_frozen: "Entries are frozen, or a paper loss limit holds them, so a new account can't start. Release the " +
    "freeze in Operations first. An account that is already running can still step, sell and close during a freeze.",
  maker_receipt_stale: "The account changed since you last read it, perhaps in another window. Read it again before the " +
    "next step.",
  maker_close_requested: "A close was already requested for this account. Read it to see where it stands.",
  maker_account_closed: "This account is closed, so it takes no more steps. Read it to see its final balances.",
  maker_history_full: "This account has read its limit of 10,000 books, so nothing changed. Nothing it still holds can " +
    "sell: retire it by hand, as the forward paper guide says, then release any freeze in Operations.",
  maker_busy: "Another paper change was in progress, or on Windows the account's file was open elsewhere or read-only, " +
    "so nothing changed. Wait a second and try again; a read-only file keeps refusing until you clear its read-only " +
    "attribute.",
  maker_fill_model_changed: "This version of Krellbot fills the account's quotes differently, so nothing changed. Step or " +
    "close it with the version that opened it, or retire it by hand, as the forward paper guide says. While it holds " +
    "units, a paper loss limit in its currency freezes new entries once its last book goes stale, and even closed, " +
    "its file keeps the freeze summary unavailable until you retire it.",
  maker_account_unreadable: "The account's file failed its checks, so nothing changed. It is never repaired for you: the " +
    "forward paper guide says how to retire it by hand.",
  maker_account_unwritable: "The account could not be saved, so nothing changed. Read it, then try again.",
};
// After these the account as last read is no longer the account, or every later step would get the same refusal, so the
// panel offers only a read.
const REREAD = new Set([
  "maker_receipt_stale", "maker_close_requested", "maker_account_closed", "maker_account_exists",
  "maker_account_not_found", "maker_fill_model_changed", "maker_account_unreadable", "maker_history_full",
]);
const STARTING =
  "This pair or these settings can't start an account, so nothing started. Cash is a plain decimal with up to 12 " +
  "digits before the point and 18 after it, and units up to 12 and 8. Units per quote is above zero and no more than " +
  "the maximum, lifetime is 1 to 63 later books and the threshold 0 to 10,000 bps. A Kraken symbol that reads two " +
  "ways, such as SHIBUSD, has no maker account.";
const UNCLEAR: Record<Exclude<Action, "read">, string> = {
  start: "whether the account started",
  advance: "whether the step counted",
  close: "whether the close was requested",
};
const WORKING: Record<Action, string> = {
  read: "Reading the account…",
  start: "Starting the account…",
  advance: "Stepping on the newest book…",
  close: "Requesting the close…",
};
const DONE: Record<Action, string> = { read: "", start: "Account started · ", advance: "Stepped · ", close: "Close requested · " };
const EVENTS: Record<string, string> = {
  ...REPLAY_EVENTS,
  frozen: "Cancelled: could not bid",
  gap: "Cancelled: book did not follow",
  close: "Cancelled: close",
  history_limit: "Cancelled: book limit",
};
const FIELDS: [keyof Fields, string, "decimal" | "numeric"][] = [
  ["cash", "Starting cash", "decimal"],
  ["quantity", "Units per quote", "decimal"],
  ["max_inventory", "Maximum units", "decimal"],
  ["lifetime", "Lifetime (later books)", "numeric"],
  ["reprice_bps", "Reprice threshold (bps)", "numeric"],
];

// What each state means. The words hold for whichever window made the step.
const STARTED =
  "The starting book placed nothing. A step on a book recorded after the start can bid, and an offer needs units " +
  "held, so it follows a bid's fill.";
const CLOSE_REQUESTED = "Close requested: no quote rests from now on.";
const CLOSED_FLAT = "Closed: the account held no units, so the close ended it.";
// A book near the limit is read as frozen, so its bid is withdrawn before the book is read and any offer after.
const LIMIT_CLOSING =
  "The account came within 1% of its 10,000-book limit, so it closed itself: any bid was withdrawn before this book " +
  "was read, and any offer still resting once it was read was then cancelled.";
const LIMIT_CLOSED =
  "The account came within 1% of its 10,000-book limit, so it closed itself, and it holds no units.";
const NO_BIDS = "Nothing sold: this book showed no bid size that earlier steps had not already sold into.";
const SELLING =
  "From the next book, each step sells what the account holds into the bids that book shows, best first, at their " +
  "own prices, only into bid size not already sold into, and buys nothing. Keep stepping until it reads closed.";
const GAP =
  "This book did not follow the last one read: a book was missed or late, came 30 seconds or more after it, " +
  "repeated an earlier reply, or the recording was edited, pruned or started afresh. Any resting quotes were " +
  "cancelled before it was read, and it then quoted under the usual rules.";
const BLOCKED =
  "This book could not bid: any resting bid was withdrawn before it was read and no bid was placed, though the " +
  "offer could still sell. A bid needs, among other things, a book under 30 seconds old, entries open at a check " +
  "taken at or before its recording and not frozen since, and every paper loss limit clear with prices within its " +
  "age, all checked again as the step is saved. On Windows, the account's file being open elsewhere as the step is " +
  "saved can also keep the bid out.";
const NO_QUOTES =
  "No quote rests. A bid needs cash for its whole size and fee, room under the maximum units and a price below any " +
  "offer; an offer needs units held and a price above any bid.";
const CLOSED =
  "This account takes no more steps. This market can't start another until you retire this one's file by hand, as " +
  "the forward paper guide says.";
const FULL =
  "This account has read its limit of 10,000 books, so it takes no more steps, and anything it still holds can't " +
  "sell. Retire it by hand, as the forward paper guide says, then release any freeze in Operations.";

/** An exact decimal as a fraction, so no amount is ever compared as a float. */
type Q = [bigint, bigint];
const NONE: Q = [0n, 1n];
function q(text: string): Q {
  const negative = text.startsWith("-");
  const [whole, fraction = ""] = (negative ? text.slice(1) : text).split(".");
  return [BigInt(whole + fraction) * (negative ? -1n : 1n), 10n ** BigInt(fraction.length)];
}
const add = (a: Q, b: Q): Q => [a[0] * b[1] + b[0] * a[1], a[1] * b[1]];
const sub = (a: Q, b: Q): Q => [a[0] * b[1] - b[0] * a[1], a[1] * b[1]];
const mul = (a: Q, b: Q): Q => [a[0] * b[0], a[1] * b[1]];
const cmp = (a: Q, b: Q) => {
  const [x, y] = [a[0] * b[1], b[0] * a[1]];
  return x < y ? -1 : x > y ? 1 : 0;
};
const same = (a: Q, b: Q) => cmp(a, b) === 0;
const zero = (text: string) => q(text)[0] === 0n;

const plain = (v: unknown): v is string => typeof v === "string" && /^\d+(?:\.\d+)?$/.test(v);
const positive = (v: unknown): v is string => plain(v) && !zero(v);
const count = (v: unknown, low = 1, high = Number.MAX_SAFE_INTEGER): v is number =>
  Number.isSafeInteger(v) && (v as number) >= low && (v as number) <= high;
const isSide = (v: unknown): v is Side => v === "buy" || v === "sell";
const hex = (v: unknown) => typeof v === "string" && HEX.test(v);

function isBook(b: unknown): b is Book {
  return (
    shaped(b, "sequence observed_ms source_sequence best_bid best_ask book_sha256") && count(b.sequence) &&
    count(b.observed_ms) && (b.source_sequence === null ||
      (typeof b.source_sequence === "string" && /^[0-9]{1,20}$/.test(b.source_sequence))) &&
    positive(b.best_bid) && positive(b.best_ask) && hex(b.book_sha256)
  );
}

function isQuote(x: unknown): x is Quote {
  return (
    shaped(x, "order side price remaining placed ahead") && count(x.order) && isSide(x.side) && positive(x.price) &&
    positive(x.remaining) && count(x.placed) && plain(x.ahead)
  );
}

function isEvent(e: unknown): e is OrderEvent {
  return (
    shaped(e, "sequence order side price status reason remaining queue_ahead") && count(e.sequence) && count(e.order) &&
    isSide(e.side) && positive(e.price) && plain(e.remaining) && plain(e.queue_ahead) &&
    (e.status === "cancelled"
      ? ["frozen", "reprice", "gap", "close", "history_limit"].includes(e.reason as string)
      : ["placed", "queued", "partially_filled", "filled", "expired"].includes(e.status as string) && e.reason === null)
  );
}

function isFill(f: unknown): f is Fill {
  return (
    shaped(f, "sequence order side price quantity fee cash inventory levels book_sha256") && count(f.sequence) &&
    (f.order === null || count(f.order)) && isSide(f.side) && positive(f.price) && positive(f.quantity) &&
    plain(f.fee) && plain(f.cash) && plain(f.inventory) && hex(f.book_sha256) && Array.isArray(f.levels) &&
    f.levels.length > 0 &&
    f.levels.every((level) => Array.isArray(level) && level.length === 2 && positive(level[0]) && positive(level[1]))
  );
}

/** Whether every field is the route's, of the selected venue, in the shape and range the route gives it. */
function wellFormed(a: unknown, venue: string): a is Answer {
  if (!shaped(a, "account_id venue pair status receipt mode fill_model fee_bps settings books_read last_book quotes " +
    "cash inventory reserved_cash reserved_units open_cost realized_after_fees step")) return false;
  const { fill_model: model, settings: s, step } = a;
  return (
    a.venue === venue && typeof a.pair === "string" && /^[A-Z0-9-]{1,32}$/.test(a.pair) && hex(a.account_id) &&
    hex(a.receipt) && (a.status === "active" || a.status === "closing" || a.status === "closed") &&
    a.mode === "forward_paper" && shaped(model, "id version resolution timeframe assumptions size") &&
    model.id === "maker_book" && model.version === 1 && model.resolution === "order_book" &&
    model.timeframe === "unknown" && model.assumptions === ASSUMPTIONS && model.size === "observed_depth_only" &&
    count(a.fee_bps, 0, 10_000) && shaped(s, "cash quantity max_inventory lifetime reprice_bps") &&
    typeof s.cash === "string" && /^[0-9]{1,12}(?:\.[0-9]{1,18})?$/.test(s.cash) &&
    [s.quantity, s.max_inventory].every((v) => typeof v === "string" && /^[0-9]{1,12}(?:\.[0-9]{1,8})?$/.test(v)) &&
    count(s.lifetime, 1, 63) && count(s.reprice_bps, 0, 10_000) && count(a.books_read, 1, MAX_BOOKS) &&
    isBook(a.last_book) && Array.isArray(a.quotes) && a.quotes.length <= 2 && a.quotes.every(isQuote) &&
    [a.cash, a.inventory, a.reserved_cash, a.reserved_units, a.open_cost].every(plain) &&
    typeof a.realized_after_fees === "string" && /^-?\d+(?:\.\d+)?$/.test(a.realized_after_fees) &&
    shaped(step, "action book gap blocked events fills") &&
    (step.action === "start" || step.action === "advance" || step.action === "close") &&
    (step.book === null || isBook(step.book)) && typeof step.gap === "boolean" && typeof step.blocked === "boolean" &&
    Array.isArray(step.events) && step.events.every(isEvent) && Array.isArray(step.fills) && step.fills.every(isFill)
  );
}

const sameBook = (x: Book | null, y: Book) =>
  x !== null && x.sequence === y.sequence && x.observed_ms === y.observed_ms && x.source_sequence === y.source_sequence &&
  x.best_bid === y.best_bid && x.best_ask === y.best_ask && x.book_sha256 === y.book_sha256;

/**
 * Whether the answer agrees with itself as the route's account must, as exact decimals: its book, balances, what its
 * quotes hold back, and its last step's events and fills against the quotes left resting. An answer holds no sizes a
 * book showed, so it can't show whether a level a fill took was there or the size ahead of a quote.
 */
function consistent(a: Answer): boolean {
  const { last_book: last, step, settings: s, status } = a;
  const cash = q(a.cash), units = q(a.inventory), cap = q(s.max_inventory);
  const bid = a.quotes.find((x) => x.side === "buy"), offer = a.quotes.find((x) => x.side === "sell");
  const rate: Q = [BigInt(a.fee_bps), 10_000n];
  if (
    cmp(q(last.best_bid), q(last.best_ask)) >= 0 || (step.action === "close" ? step.book !== null : !sameBook(step.book, last)) ||
    zero(s.quantity) || cmp(q(s.quantity), cap) > 0 || cmp(units, cap) > 0 ||
    !same(q(a.realized_after_fees), add(sub(cash, q(s.cash)), q(a.open_cost))) ||
    zero(a.inventory) !== zero(a.open_cost) || (status === "closed" && !zero(a.inventory)) ||
    (status === "closing" && zero(a.inventory)) ||
    // At most one bid and one offer, only while active, each placed by a book read, the bid below the offer.
    a.quotes.length !== Number(!!bid) + Number(!!offer) || (status !== "active" && a.quotes.length > 0) ||
    a.quotes.some((x) => x.placed > last.sequence) || (bid && offer && (bid.order === offer.order ||
      cmp(q(bid.price), q(offer.price)) >= 0)) ||
    // A quote is placed at most the units per quote, and expires on the book that ends its lifetime. After a missed
    // book every quote is withdrawn, so the books a resting quote has seen are the sequences since its own.
    a.quotes.some((x) => cmp(q(x.remaining), q(s.quantity)) > 0) ||
    a.quotes.some((x) => last.sequence - x.placed >= s.lifetime) ||
    // The bid holds back its whole cost and fee, never past the cash or the maximum units; the offer its units.
    (bid && cmp(add(units, q(bid.remaining)), cap) > 0) ||
    !same(q(a.reserved_cash), bid ? mul(mul(q(bid.remaining), q(bid.price)), add([1n, 1n], rate)) : NONE) ||
    cmp(q(a.reserved_cash), cash) > 0 || !same(q(a.reserved_units), offer ? q(offer.remaining) : NONE) ||
    cmp(q(a.reserved_units), units) > 0
  ) return false;
  const { action, events, fills, gap, blocked } = step;
  // A start's book and a close place nothing and fill nothing. A book that could bid belongs to an active account.
  if (action === "start" && !(blocked && !gap && !events.length && !fills.length && a.books_read === 1 &&
    !a.quotes.length && zero(a.inventory) && same(cash, q(s.cash)) && status === "active")) return false;
  if (action === "close" && !(blocked && !gap && !fills.length && !a.quotes.length && status !== "active" &&
    events.every((e) => e.status === "cancelled" && e.reason === "close"))) return false;
  if (!blocked && status !== "active") return false;
  // A closing account's book only sells into its bids: no quote, no event, each sale one bid level at its own price.
  const sales = fills.filter((f) => f.order === null);
  if (sales.length && !(action === "advance" && status !== "active" && !events.length && sales.length === fills.length))
    return false;
  for (const e of events) {
    if (
      e.sequence !== last.sequence || (e.reason === "gap" && !gap) || (e.reason === "frozen" && !(blocked && e.side === "buy")) ||
      (e.reason === "close") !== (action === "close") ||
      (e.reason === "history_limit" && !(action === "advance" && status !== "active")) ||
      (e.status === "placed" && e.side === "buy" && blocked) || (e.status === "filled") !== zero(e.remaining)
    ) return false;
  }
  let before: Fill | null = null;
  for (const f of fills) {
    const price = q(f.price), quantity = q(f.quantity), value = mul(price, quantity);
    if (f.sequence !== last.sequence || f.book_sha256 !== last.book_sha256 || !same(q(f.fee), mul(value, rate)) ||
      !same(f.levels.reduce((sum, [, size]) => add(sum, q(size)), NONE), quantity) ||
      f.levels.some(([level]) => (f.side === "buy" ? cmp(q(level), price) > 0 : cmp(q(level), price) < 0)) ||
      (f.order === null && !(f.side === "sell" && f.levels.length === 1 && same(q(f.levels[0][0]), price)))) return false;
    // Each fill's balances follow the one before; the last are the account's.
    if (before) {
      const paid = f.side === "buy" ? sub(sub(q(before.cash), value), q(f.fee)) : sub(add(q(before.cash), value), q(f.fee));
      const held = f.side === "buy" ? add(q(before.inventory), quantity) : sub(q(before.inventory), quantity);
      if (!same(q(f.cash), paid) || !same(q(f.inventory), held)) return false;
    }
    before = f;
  }
  if (before && !(same(q(before.cash), cash) && same(q(before.inventory), units))) return false;
  // A quote fills once a book, with nothing ahead of it, and says so in its event.
  const filled = fills.filter((f) => f.order !== null);
  const fillEvents = events.filter((e) => e.status === "filled" || e.status === "partially_filled");
  if (new Set(filled.map((f) => f.order)).size !== filled.length || filled.length !== fillEvents.length) return false;
  for (const f of filled) {
    const e = fillEvents.find((x) => x.order === f.order);
    if (!e || e.side !== f.side || !same(q(e.price), q(f.price)) || !zero(e.queue_ahead)) return false;
  }
  // Each order's last event says whether it still rests, and as what. Every quote resting after a book was read there.
  const latest = new Map(events.map((e): [number, OrderEvent] => [e.order, e]));
  for (const [order, e] of latest) {
    const resting = a.quotes.find((x) => x.order === order);
    if (e.status === "filled" || e.status === "expired" || e.status === "cancelled") {
      if (resting) return false;
    } else if (!resting || resting.side !== e.side || !same(q(resting.price), q(e.price)) ||
      !same(q(resting.remaining), q(e.remaining)) || !same(q(resting.ahead), q(e.queue_ahead)) ||
      (e.status === "placed" && resting.placed !== last.sequence)) return false;
  }
  return !(action === "advance" && a.quotes.some((x) => !latest.has(x.order)));
}

// A Kraken legacy key and its short name, such as XXBTZUSD and XBTUSD, are one market with one account.
const short = (venue: string, pair: string) => {
  const legacy = venue === "kraken" ? /^[XZ]([A-Z0-9]{3})[XZ]([A-Z0-9]{3})$/.exec(pair) : null;
  return legacy ? legacy[1] + legacy[2] : pair;
};

async function sha256(text: string) {
  const hash = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return Array.from(new Uint8Array(hash), (b) => b.toString(16).padStart(2, "0")).join("");
}

/** The answer as the selected market's account, or null unless every field is the route's and it checks. */
async function checked(answer: unknown, { venue, pair }: Market): Promise<Answer | null> {
  try {
    if (!wellFormed(answer, venue) || !consistent(answer) || short(venue, answer.pair) !== short(venue, pair)) return null;
    // The account's id names its market, as the engine's own digest of it does.
    const id = await sha256(JSON.stringify({ kind: "maker", pair: short(venue, pair), venue }));
    return id === answer.account_id ? answer : null;
  } catch {
    // Without SHA-256 in the browser, nothing counts as checked.
    return null;
  }
}

/** Whether a checked answer is the one this step gives the account as last read. */
function follows(action: Action, answer: Answer, last: Answer | null) {
  if (action === "read") return true;
  if (answer.step.action !== action) return false;
  if (action === "start") return true;
  return last !== null && answer.receipt !== last.receipt &&
    answer.books_read === last.books_read + (action === "advance" ? 1 : 0);
}

function gate(status: number, answer: { code?: unknown } | null) {
  // Only Tailscale answers 401: it no longer knows this login, as after a restart. A reload opens its login page.
  if (status === 401) return "This page's session has ended. Reload the page and log in again, then read the account.";
  if (status === 403 && answer?.code === "remote_read_only")
    return "This Tailscale session is read-only, so it can't use a maker account. Use a local session on this computer.";
  return "This page's session has ended. Reload the page, then read the account again.";
}

/** The settings to send, or null when a whole number can't be read. Decimals go as typed for the route to check. */
function planned(fields: Fields): Settings | null {
  const [lifetime, reprice] = [fields.lifetime.trim(), fields.reprice_bps.trim()];
  if (![lifetime, reprice].every((v) => /^\d{1,15}$/.test(v))) return null;
  return {
    cash: fields.cash.trim(),
    quantity: fields.quantity.trim(),
    max_inventory: fields.max_inventory.trim(),
    lifetime: Number(lifetime),
    reprice_bps: Number(reprice),
  };
}

const ordered = (quotes: Quote[]) => [...quotes].sort((x, y) => (x.side === "buy" ? -1 : 1) - (y.side === "buy" ? -1 : 1));

function quoted(a: Answer) {
  return a.quotes.length
    ? ordered(a.quotes).map((x) => `${SIDES[x.side]} ${x.remaining} at ${x.price}`).join(" · ")
    : "No quotes";
}

/** The account in one line, after its state. */
function line(a: Answer) {
  return `${a.books_read} book${a.books_read === 1 ? "" : "s"} read · ${quoted(a)} · Units ${a.inventory} · Cash ${a.cash}`;
}

function stage(a: Answer) {
  return STATES[a.status] + " · " + line(a);
}

/** What the last step did, then what comes next, in words true whoever made the step. */
function explain(a: Answer, pair: string, watched: Market[] | null): string[] {
  const { step, status } = a;
  const sales = step.fills.filter((f) => f.order === null);
  // An account that has read its last book takes no more steps, so nothing here may ask for one.
  const steps = status !== "closed" && a.books_read < MAX_BOOKS;
  const lines: string[] = [];
  if (step.action === "start") lines.push(STARTED);
  else if (step.action === "close") lines.push(status === "closed" ? CLOSED_FLAT : CLOSE_REQUESTED);
  // A closing account's books never quote, so a book that ended quotes or closed a flat account came near the limit.
  else if (status !== "active" && !sales.length && (step.events.length > 0 || status === "closed"))
    lines.push(status === "closed" ? LIMIT_CLOSED : LIMIT_CLOSING);
  else if (status !== "active")
    lines.push(sales.length
      ? "This step sold " + sales.map((f) => `${f.quantity} at ${f.price}`).join(", ") + " into the bids this book " +
        "showed." + (status === "closed" ? " Nothing is left, so the account is closed." : "")
      : NO_BIDS);
  else {
    if (step.gap) lines.push(GAP);
    if (step.blocked) lines.push(BLOCKED);
    if (!a.quotes.length) lines.push(NO_QUOTES);
  }
  if (status === "closed") lines.push(CLOSED);
  else if (!steps) lines.push(FULL);
  else if (status === "closing") lines.push(SELLING);
  if (a.pair !== pair) lines.push(`This account started as ${a.pair} and reads only books recorded under that spelling.`);
  if (steps && watched && !watched.some((w) => w.venue === a.venue && w.pair === a.pair))
    lines.push(`${a.pair} is not on the watch list, so no new books are recorded for this account. Enter ${a.pair} as ` +
      "the spot pair, choose Watch pair, then Record due books.");
  return lines;
}

/**
 * One market's paper maker account, managed by hand: started, stepped one recorded book at a time and closed only by
 * what the person sends. Each change carries the receipt of the account as last read, and an answer this page can't
 * confirm leaves only a read on offer, never a retry.
 */
export function MakerAccount({ venue, pair, watched }: Market & { watched: Market[] | null }) {
  const [open, setOpen] = useState(false);
  const label = useId();
  return (
    <details className="kbot-paper-runs__export-details" onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary id={label}>
        Maker account for {venue} {pair}
      </summary>
      {/* Each market has its own panel, so choosing another unmounts this one: its request stops, and an answer that
          still arrives changes nothing. */}
      {open && <Account key={venue + ":" + pair} venue={venue} pair={pair} watched={watched} label={label} />}
    </details>
  );
}

function Account({ venue, pair, watched, label }: Market & { watched: Market[] | null; label: string }) {
  const [known, setKnown] = useState<Known>("unread");
  const [account, setAccount] = useState<Answer | null>(null);
  const [fields, setFields] = useState<Fields>({
    cash: "1000",
    quantity: "1",
    max_inventory: "3",
    lifetime: "4",
    reprice_bps: "50",
  });
  const [confirmation, setConfirmation] = useState("");
  const [working, setWorking] = useState<Action | null>(null);
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  // A second press before the first answer must not send a second step.
  const busy = useRef(false);
  const request = useRef<AbortController | null>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const alert = useRef<HTMLParagraphElement>(null);
  const controls = useRef<HTMLDivElement>(null);
  const wasWorking = useRef(false);

  useEffect(() => () => request.current?.abort(), []);
  // Focus still on a control of this panel, or dropped to the page, moves to the outcome. Focus taken elsewhere stays.
  useLayoutEffect(() => {
    const finished = wasWorking.current && working === null;
    wasWorking.current = working !== null;
    const active = document.activeElement;
    if (!finished || (active && active !== document.body && !controls.current?.contains(active))) return;
    if (error) alert.current?.focus();
    else if (account) heading.current?.focus();
  }, [working, error, account]);

  /** Until a read, nothing about the account is known. A typed CLOSE waits for the next answer, which clears it. */
  function forget() {
    setAccount(null);
    setKnown("unread");
  }

  async function send(action: Action) {
    if (busy.current) return;
    if ((action === "advance" || action === "close") && !account) return;
    if (action === "close" && confirmation !== "CLOSE") return;
    const last = account;
    const command: Record<string, unknown> = { action, venue, pair };
    if (action === "advance" || action === "close") command.receipt = last!.receipt;
    if (action === "start") {
      const settings = planned(fields);
      if (!settings) return setError(WHOLE);
      command.settings = settings;
    }
    const body = JSON.stringify(command);
    if (new TextEncoder().encode(body).length > LIMIT) return setError(TOO_LARGE);
    busy.current = true;
    const controller = new AbortController();
    request.current = controller;
    const deadline = window.setTimeout(() => controller.abort(), DEADLINE_MS);
    setWorking(action);
    setError("");
    setNote("");
    const unclear = () => {
      if (action === "read") {
        setError("No answer this page can check arrived. Read the account again.");
        return;
      }
      // The step may have counted. Only a read says, so nothing is offered until then and nothing is sent again.
      forget();
      setError("No confirmed answer arrived, so this page can't tell " + UNCLEAR[action] +
        ". Read the account to see where it stands before you try again.");
    };
    try {
      const response = await fetch(ROUTE, {
        method: "POST",
        credentials: "same-origin",
        cache: "no-store",
        redirect: "error",
        signal: controller.signal,
        headers: { "Content-Type": "application/json", "X-Krellbot-CSRF": getCsrf() },
        body,
      });
      const answer = await response.json().catch(() => null);
      if (!response.ok) {
        // The session gate answers before the route runs, so nothing changed.
        if (response.status === 401 || (response.status === 403 && !answer?.error)) {
          setError(gate(response.status, answer));
          return;
        }
        const code = answer?.error?.code;
        if (typeof code !== "string" || !Object.hasOwn(REFUSALS, code)) {
          unclear();
          return;
        }
        if (action === "read" && code === "maker_account_not_found") {
          setAccount(null);
          setKnown("none");
          setNote("This market has no maker account yet.");
          return;
        }
        if (REREAD.has(code) || action === "read") forget();
        setError(action === "start" && code === "invalid_maker_command" ? STARTING : REFUSALS[code]);
        return;
      }
      const verified = await checked(answer, { venue, pair });
      if (!verified || !follows(action, verified, last)) {
        if (action === "read") {
          forget();
          setError("This page could not check the account's answer, so it shows nothing. Read the account again.");
        } else {
          unclear();
        }
        return;
      }
      setAccount(verified);
      setKnown("known");
      setConfirmation("");
      setNote(DONE[action] + stage(verified));
    } catch {
      unclear();
    } finally {
      window.clearTimeout(deadline);
      request.current = null;
      busy.current = false;
      setWorking(null);
    }
  }

  const shown = known === "known" ? account : null;
  return (
    <section className="kbot-maker-account" aria-labelledby={label}>
      <p>
        Rests one paper bid and one paper offer on this pair's recorded order books, with its own simulated cash. Each
        step reads the newest book recorded for the pair. Nothing advances by itself, no order leaves this computer and
        your paper wallet is never touched.
      </p>
      <p>
        Fills are paper estimates from recorded books, not real fills or market performance. Queue position and the size
        really available at a price are unknown.
      </p>
      <p>
        With a paper loss limit in its currency, an account that holds units goes stale once its last book is older than
        the limit's price age, 300 seconds unless you change it. The next loss check then freezes every new entry in this
        home until a step reads a current book and you release the freeze in Operations. While it holds units and can still
        step, step it at least once per price age, or close it and step it until it reads closed.
      </p>
      <div className="kbot-maker-account__controls" ref={controls}>
        <button type="button" className={button} aria-disabled={working !== null} onClick={() => void send("read")}>
          Read account
        </button>
        {/* One region, always present, so each step and then its outcome are announced once. While it holds the
            outcome, the account's own line below gives way to it, so the state shows once. */}
        <div role="status">{working ? WORKING[working] : note}</div>
        {error && (
          <p role="alert" tabIndex={-1} ref={alert}>
            {error}
          </p>
        )}
        {shown && (
          <div className="kbot-maker-account__state">
            {!note && (
              <p>
                <strong>{STATES[shown.status]}</strong> · {line(shown)}
              </p>
            )}
            {explain(shown, pair, watched).map((text) => (
              <p key={text}>{text}</p>
            ))}
          </div>
        )}
        {known === "none" && (
          <fieldset className="kbot-paper-runs__intrabar">
            <legend>Settings for a new account</legend>
            <p>
              A start needs a book of this pair recorded in the last 30 seconds: watch the pair and choose Record due books
              just before. The starting book places nothing. A market has one account, and its settings never change.
              Starting cash must cover the units per quote at the pair's price, with the fee, or no bid is placed.
            </p>
            {FIELDS.map(([key, text, mode]) => (
              <label key={key}>
                {text}
                <input
                  inputMode={mode}
                  autoComplete="off"
                  value={fields[key]}
                  onChange={(e) => setFields({ ...fields, [key]: e.target.value })}
                />
              </label>
            ))}
            <button
              type="button"
              className={button}
              disabled={FIELDS.some(([key]) => !fields[key].trim())}
              aria-disabled={working !== null}
              onClick={() => void send("start")}
            >
              Start account
            </button>
          </fieldset>
        )}
        {shown && shown.status !== "closed" && shown.books_read < MAX_BOOKS && (
          <>
            <p>
              Each step reads the newest book recorded under {shown.pair} since the last one, so choose Record due books
              first.
            </p>
            <button type="button" className={button} aria-disabled={working !== null} onClick={() => void send("advance")}>
              Step on the newest book
            </button>
          </>
        )}
        {shown?.status === "active" && (
          <>
            <label>
              Type CLOSE to cancel both quotes and sell what the account holds into later bids
              <input
                value={confirmation}
                autoComplete="off"
                spellCheck={false}
                onChange={(e) => setConfirmation(e.target.value)}
              />
            </label>
            <button
              type="button"
              className={button}
              disabled={confirmation !== "CLOSE"}
              aria-disabled={working !== null}
              onClick={() => void send("close")}
            >
              Request close
            </button>
          </>
        )}
      </div>
      {shown && <Results key={shown.receipt} account={shown} heading={heading} />}
    </section>
  );
}

function Results({ account: a, heading }: { account: Answer; heading: Ref<HTMLHeadingElement> }) {
  const book = a.step.book;
  const at = book ? plainTime(book.observed_ms, { seconds: true }) : null;
  const s = a.settings;
  return (
    <div className="kbot-maker-account__results">
      <h4 tabIndex={-1} ref={heading}>
        Account after book #{a.last_book.sequence}
      </h4>
      <p>
        Account {a.account_id.slice(0, 12)}, started as {a.pair} with starting cash {s.cash}, {s.quantity} units per quote,
        at most {s.max_inventory} units, a lifetime of {s.lifetime} later books and a reprice threshold of {s.reprice_bps}{" "}
        bps. Cash is in the pair's quote currency and units in its base.
      </p>
      <p>
        Cash {a.cash}
        {zero(a.reserved_cash) ? "" : `, of which ${a.reserved_cash} is held back for the bid`}.
      </p>
      <p>
        Units held {a.inventory}
        {zero(a.reserved_units) ? "" : `, of which ${a.reserved_units} are held back for the offer`}.
      </p>
      <p>Open cost {a.open_cost}: what the units still held cost, oldest first, without fees.</p>
      <p>
        Realized after fees {a.realized_after_fees}: cash and open cost against the starting cash. A paper estimate, not
        market performance.
      </p>
      {a.quotes.length ? (
        <Table
          label="Resting paper quotes"
          head={["Quote", "Order", "Price", "Units left", "Placed at book", "Ahead, at most"]}
        >
          {ordered(a.quotes).map((x) => (
            <tr key={x.order}>
              <td className="kbot-paper-runs__word">{SIDES[x.side]}</td>
              <td className="kbot-paper-runs__num">{x.order}</td>
              <td className="kbot-paper-runs__num">{x.price}</td>
              <td className="kbot-paper-runs__num">{x.remaining}</td>
              <td className="kbot-paper-runs__num">{x.placed}</td>
              <td className="kbot-paper-runs__num">{x.ahead}</td>
            </tr>
          ))}
        </Table>
      ) : (
        <p>No quote rests.</p>
      )}
      {book && at ? (
        <p>
          Last step: {a.step.action === "start" ? "the start, on" : "a step on"} book #{book.sequence}, recorded{" "}
          <time dateTime={at.iso ?? undefined}>{at.text}</time>, best bid {book.best_bid}, best ask {book.best_ask},
          exchange sequence {book.source_sequence ?? "unknown"}.
        </p>
      ) : (
        <p>Last step: the close. It read no book.</p>
      )}
      {a.step.events.length ? (
        <Table
          label="Order events in the last step"
          head={["Order", "Quote", "Price", "Event", "Units left", "Ahead, at most"]}
        >
          {a.step.events.map((e, i) => (
            <tr key={i}>
              <td className="kbot-paper-runs__num">{e.order}</td>
              <td className="kbot-paper-runs__word">{SIDES[e.side]}</td>
              <td className="kbot-paper-runs__num">{e.price}</td>
              <td className="kbot-paper-runs__word">{EVENTS[e.reason ?? e.status]}</td>
              <td className="kbot-paper-runs__num">{e.remaining}</td>
              <td className="kbot-paper-runs__num">{e.queue_ahead}</td>
            </tr>
          ))}
        </Table>
      ) : (
        <p>No order events in the last step.</p>
      )}
      {a.step.fills.length ? (
        <Table
          label="Simulated fills in the last step"
          head={["Order", "Quote", "Units", "Price", "Fee", "Levels taken", "Cash after", "Units after"]}
        >
          {a.step.fills.map((f, i) => (
            <tr key={i}>
              <td className={f.order === null ? "kbot-paper-runs__word" : "kbot-paper-runs__num"}>{f.order ?? "Close"}</td>
              <td className="kbot-paper-runs__word">{f.order === null ? "Sale into a bid" : SIDES[f.side]}</td>
              <td className="kbot-paper-runs__num">{f.quantity}</td>
              <td className="kbot-paper-runs__num">{f.price}</td>
              <td className="kbot-paper-runs__num">{f.fee}</td>
              <td className="kbot-paper-runs__num">{f.levels.map(([price, size]) => `${size} at ${price}`).join(" · ")}</td>
              <td className="kbot-paper-runs__num">{f.cash}</td>
              <td className="kbot-paper-runs__num">{f.inventory}</td>
            </tr>
          ))}
        </Table>
      ) : (
        <p>No simulated fills in the last step.</p>
      )}
      <details className="kbot-paper-runs__export-details">
        <summary>How this account fills</summary>
        <p>{ASSUMPTIONS}</p>
        <p>
          Each fill pays {a.fee_bps} bps of its value, exact, fixed when the account started. Queue position and the size
          really available are unknown, so a real quote could fill sooner, later, less or not at all.
        </p>
      </details>
    </div>
  );
}
