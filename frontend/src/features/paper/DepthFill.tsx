import { useEffect, useMemo, useRef, useState } from "react";
import { plainTime } from "../../components/format/timeFormat";
import { getCsrf } from "../../session";
import "./LastRunsPanel.signal.css";

type Snapshot = { sequence: number; observed_ms: number; gap: string | null };
type Item = { venue: string; pair: string; recent: Snapshot[] };
type Queue = { model: "fifo_takers_v1"; ahead: string; repeats: number };
type Compare = { model: "recorded_latency_v1"; delay_ms: number };
// Where a Research fill came from: its job and bar, and the run and receipt that recorded it.
type Source = { job_id: string; bar_ts: number; run_id: string; receipt_canonical_sha256: string };
type Request = {
  venue: string;
  pair: string;
  sequence: number;
  side: string;
  quantity: string;
  limit: string | null;
  queue?: Queue;
  sensitivity?: Compare;
  research?: Source & { book_sha256: string };
};
/**
 * A Research fill its bar's check compared with the book recorded at the bar's open, as that check stated
 * it (ADR 0715). A study carries exactly this, and the server finds the fill and the book again before each
 * estimate (ADR 0717).
 */
type Carried = Source & {
  venue: string;
  pair: string;
  fee_bps: number;
  order: { side: string; quantity: string; price: string };
  book: { sequence: number; observed_ms: number; age_ms: number; book_sha256: string };
};
/** A Research check as its panel holds it. Only a compared one, with its book's digest, can be carried. */
export type CheckedFill = Omit<Carried, "book"> & {
  status: string;
  book: { sequence: number; observed_ms: number; age_ms: number; book_sha256: string | null } | null;
};
type Leg = { quantity: string; price: string; fee: string; order?: number };
// One row of a depth and delay comparison. A row the recording can't support has no amounts at all.
type Unknown = { levels: number; delay_ms: number; status: "unavailable"; reason: string };
type Simulated = {
  levels: number;
  delay_ms: number;
  status: "filled" | "partial" | "unfilled";
  sequence: number;
  effective_delay_ms: number;
  book_sha256: string;
  ordered_fill_sha256: string;
  ledger_delta_sha256: string;
  filled: string;
  remaining: string;
  fee: string;
  cash_delta: string;
};
type Study = {
  model: string;
  delay_ms: number;
  baseline_sha256: string;
  study_sha256: string;
  variants: (Unknown | Simulated)[];
};
type Result = {
  venue: string;
  pair: string;
  sequence: number;
  observed_ms: number;
  side: string;
  limit: string | null;
  status: string;
  schema_version: string;
  requested: string;
  filled: string;
  remaining: string;
  unfilled_because: "limit_price" | "end_of_recorded_depth" | null;
  fee: string;
  fee_bps: number;
  cash_delta: string;
  legs: Leg[];
  queue?: {
    model: string;
    ahead: string;
    ahead_filled: string;
    // The levels the competing order took, best first. Only a comparison reads them.
    ahead_legs?: Leg[];
    order_quantity: string;
    repeats: number;
    orders: { filled: string; remaining: string }[];
  };
  fill_model: { id: string; version: number; size: string };
  receipt_sha256: string;
  book_sha256: string;
  ordered_fill_sha256?: string;
  ledger_delta_sha256?: string;
  sensitivity?: Study;
  research?: Source;
};

const unfilled = {
  limit_price: "because of the limit price",
  end_of_recorded_depth: "because the recorded levels ran out, and deeper liquidity is unknown",
};
// Why a delayed row has no outcome. Nothing is assumed in its place, least of all an empty book.
const unknownBecause = {
  gap: "Unknown. The recording has a gap or a pause before this delay.",
  invalid_book: "Unknown. A recorded book up to this delay can't be used.",
  not_recorded: "Unknown. No book was recorded this long after the snapshot.",
  read_failed: "Unknown. The recording couldn't be read just now. Try again.",
};
// A carried fill's delay counts from its bar's open, not from the book (ADR 0717).
const unknownFromOpen = {
  ...unknownBecause,
  not_recorded: "Unknown. No book was recorded this long after the bar opened.",
};
// Any answer that can't be read or checked gets this. Raw error text never reaches the page.
const unavailable = "Estimate unavailable. Refresh the recording and try again.";

// A carried fill whose records or book changed, or could not be read. Nothing stands in for them.
const NO_LONGER =
  "The run's records or the recording no longer match the fill and book this study carries, or couldn't be " +
  "read just now, so nothing was estimated. Check again above. If the check changed, reopen this study.";

function refusal(status: number, code: unknown, shared: boolean, compared = false, carried = false) {
  const delay = compared ? " The delay is a whole number of milliseconds from 1 to 300,000." : "";
  // A carried order's quantity and limit are the run's, so only what was typed here can be wrong.
  if (status === 400 && carried)
    return (shared ? "Check the size ahead. Use a plain decimal, and 1 to 16 orders." + delay : delay.trim()) || unavailable;
  if (status === 409 && carried) return NO_LONGER;
  if (status === 400 && shared)
    return "Check the quantity, limit and size ahead. Use plain decimals, and 1 to 16 orders." + delay;
  if (status === 400) return "Check the quantity and limit. Use plain decimals above zero." + delay;
  if (status === 409)
    return (
      "That snapshot can't be used: it has no usable book, it is no longer among the pair's latest 64 recordings, " +
      "or it couldn't be read just now. Choose another, or refresh the recording."
    );
  // Only Tailscale answers 401: it no longer knows this login, as after a restart.
  if (status === 401) return "This page's session has ended. Reload the page and log in again.";
  if (code === "remote_read_only")
    return "This Tailscale session is read-only, so it can't run this estimate. Use a local session on this computer.";
  if (status === 403) return "This page's session has ended. Reload the page, then try again.";
  return unavailable;
}

const PLAIN = /^\d+(?:\.\d+)?$/;
const plain = (value: unknown): value is string => typeof value === "string" && PLAIN.test(value);

/** A plain decimal as a whole number of 10^-places, so sums and products stay exact. */
function units(value: string, places: number): bigint {
  const [whole, fraction = ""] = value.split(".");
  return BigInt(whole + fraction.padEnd(places, "0"));
}

/** Whether a shared-depth answer echoes the scenario that was sent. Without one sent, none may come back. */
function sameQueue(queue: Result["queue"], sent: Request): boolean {
  const asked = sent.queue;
  if (asked === undefined) return queue === undefined;
  return (
    typeof queue === "object" &&
    queue !== null &&
    queue.model === asked.model &&
    queue.ahead === asked.ahead &&
    queue.repeats === asked.repeats &&
    queue.order_quantity === sent.quantity &&
    [queue.ahead, queue.ahead_filled, queue.order_quantity].every(plain) &&
    Array.isArray(queue.orders) &&
    queue.orders.length === asked.repeats &&
    queue.orders.every((o) => typeof o === "object" && o !== null && plain(o.filled) && plain(o.remaining))
  );
}

/**
 * Whether an answer names the Research fill that was sent, inside its receipt, on the book that was sent.
 * Without one sent, none may come back.
 */
function sameSource(row: Result, sent: Request): boolean {
  const asked = sent.research;
  const named = row.research;
  if (asked === undefined) return named === undefined;
  return (
    typeof named === "object" &&
    named !== null &&
    Object.keys(named).length === 4 &&
    named.job_id === asked.job_id &&
    named.bar_ts === asked.bar_ts &&
    named.run_id === asked.run_id &&
    named.receipt_canonical_sha256 === asked.receipt_canonical_sha256 &&
    row.book_sha256 === asked.book_sha256
  );
}

/** Whether a level names the order it went to: one of the orders sent, or none for a single order. */
function placed(leg: Leg, sent: Request): boolean {
  const { order } = leg;
  if (sent.queue === undefined) return order === undefined;
  return typeof order === "number" && Number.isSafeInteger(order) && order >= 1 && order <= sent.queue.repeats;
}

/**
 * Whether an answer is the estimate that was asked for, with every shown field well formed and every
 * amount adding up. Amounts are compared as exact decimals, never as floats. A carried fill's answer must
 * also charge the run's own fee rate, `feeBps`.
 */
function verified(row: Result, sent: Request, observedMs: number | undefined, feeBps?: number): boolean {
  if (
    typeof row !== "object" ||
    row === null ||
    row.schema_version !== "1" ||
    !sameSource(row, sent) ||
    (feeBps !== undefined && row.fee_bps !== feeBps) ||
    row.venue !== sent.venue ||
    row.pair !== sent.pair ||
    row.sequence !== sent.sequence ||
    !Number.isSafeInteger(row.observed_ms) ||
    row.observed_ms !== observedMs ||
    row.side !== sent.side ||
    (sent.queue === undefined && row.requested !== sent.quantity) ||
    !sameQueue(row.queue, sent) ||
    row.limit !== sent.limit ||
    row.fill_model?.id !== "depth_constrained" ||
    row.fill_model.version !== 1 ||
    row.fill_model.size !== "observed_depth_only" ||
    !Number.isSafeInteger(row.fee_bps) ||
    row.fee_bps < 0 ||
    row.fee_bps > 10000 ||
    ![row.requested, row.filled, row.remaining, row.fee].every(plain) ||
    (row.limit !== null && !plain(row.limit)) ||
    typeof row.cash_delta !== "string" ||
    !/^-?\d+(?:\.\d+)?$/.test(row.cash_delta) ||
    !Array.isArray(row.legs) ||
    !row.legs.every(
      (leg) =>
        typeof leg === "object" &&
        leg !== null &&
        [leg.price, leg.quantity, leg.fee].every(plain) &&
        placed(leg, sent),
    ) ||
    ![row.receipt_sha256, row.book_sha256].every((h) => typeof h === "string" && /^[a-f0-9]{64}$/.test(h))
  )
    return false;
  const { legs, limit, queue } = row;
  const texts = [row.requested, row.filled, row.remaining, row.fee, row.cash_delta];
  if (limit !== null) texts.push(limit);
  for (const leg of legs) texts.push(leg.price, leg.quantity, leg.fee);
  if (queue) {
    texts.push(queue.ahead, queue.ahead_filled, queue.order_quantity);
    for (const order of queue.orders) texts.push(order.filled, order.remaining);
  }
  const places = Math.max(...texts.map((text) => text.split(".")[1]?.length ?? 0));
  const exact = (text: string) => units(text, places);
  const scale = 10n ** BigInt(places);
  const buy = row.side === "buy";
  let size = 0n;
  let fees = 0n;
  let notional = 0n;
  let previous: bigint | null = null;
  let turn = 1;
  const sizes = (queue?.orders ?? []).map(() => 0n);
  for (const leg of legs) {
    const [price, quantity, fee] = [exact(leg.price), exact(leg.quantity), exact(leg.fee)];
    const order = leg.order ?? 1;
    // A later order can start on the level the order before it only partly took.
    const same = order === turn;
    if (
      price === 0n ||
      quantity === 0n ||
      // Orders take their turns in arrival order.
      order < turn ||
      // Best price first, each level once within an order, and none past the limit.
      (previous !== null &&
        (buy ? (same ? price <= previous : price < previous) : same ? price >= previous : price > previous)) ||
      (limit !== null && (buy ? price > exact(limit) : price < exact(limit))) ||
      // Each level pays its own notional at the stated rate, with no rounding.
      fee * scale * 10000n !== price * quantity * BigInt(row.fee_bps)
    )
      return false;
    previous = price;
    turn = order;
    if (queue) sizes[order - 1] += quantity;
    size += quantity;
    fees += fee;
    notional += price * quantity;
  }
  if (queue) {
    const each = exact(queue.order_quantity);
    let short = false;
    for (let i = 0; i < queue.orders.length; i++) {
      const got = exact(queue.orders[i].filled);
      const left = exact(queue.orders[i].remaining);
      // Once one order is left short, the book holds nothing within reach for the orders after it.
      if (got !== sizes[i] || got + left !== each || (short && got !== 0n)) return false;
      short ||= left !== 0n;
    }
    if (exact(row.requested) !== each * BigInt(queue.repeats) || exact(queue.ahead_filled) > exact(queue.ahead))
      return false;
  }
  const filled = exact(row.filled);
  const remaining = exact(row.remaining);
  const reason = row.unfilled_because;
  return (
    filled + remaining === exact(row.requested) &&
    size === filled &&
    fees === exact(row.fee) &&
    exact(row.cash_delta) * scale === (buy ? -notional : notional) - fees * scale &&
    row.status === (filled === 0n ? "unfilled" : remaining === 0n ? "filled" : "partial") &&
    (remaining === 0n
      ? reason === null
      : typeof reason === "string" &&
        Object.hasOwn(unfilled, reason) &&
        (reason !== "limit_price" || limit !== null)) &&
    sameStudy(row, sent)
  );
}

const digest = (value: unknown): value is string => typeof value === "string" && /^[a-f0-9]{64}$/.test(value);

/** Whether plain decimal a is at most b, exactly. */
function atMost(a: string, b: string): boolean {
  const places = Math.max(a.split(".")[1]?.length ?? 0, b.split(".")[1]?.length ?? 0);
  return units(a, places) <= units(b, places);
}

/**
 * Whether a compared row is well formed and its amounts follow from the order at the receipt's fee rate.
 * Each level pays that rate with no rounding, so the fee and the quote change agree exactly.
 */
function consistent(v: Simulated, row: Result): boolean {
  if (
    !["filled", "partial", "unfilled"].includes(v.status) ||
    !Number.isSafeInteger(v.sequence) ||
    !Number.isSafeInteger(v.effective_delay_ms) ||
    ![v.book_sha256, v.ordered_fill_sha256, v.ledger_delta_sha256].every(digest) ||
    ![v.filled, v.remaining, v.fee].every(plain) ||
    typeof v.cash_delta !== "string" ||
    !/^-?\d+(?:\.\d+)?$/.test(v.cash_delta)
  )
    return false;
  const texts = [v.filled, v.remaining, v.fee, v.cash_delta, row.requested];
  const places = Math.max(...texts.map((text) => text.split(".")[1]?.length ?? 0));
  const [filled, remaining, fee, cash, requested] = texts.map((text) => units(text, places));
  const buy = row.side === "buy";
  // A buy pays its notional and the fee. A sell receives its notional less the fee.
  const moved = buy ? -cash : cash;
  const bps = BigInt(row.fee_bps);
  return (
    filled + remaining === requested &&
    v.status === (filled === 0n ? "unfilled" : remaining === 0n ? "filled" : "partial") &&
    moved >= 0n &&
    fee * (10000n + (buy ? bps : -bps)) === moved * bps &&
    // Every price is above zero, so something filled always moves the fee or the quote, and nothing filled
    // moves neither.
    (filled === 0n) === (fee === 0n && cash === 0n)
  );
}

/**
 * The receipt's own levels at the best recorded price: all that the best level alone gives the same order.
 * A competing order takes depth first, with no limit, so when it takes any, its first level is the best
 * price, and the orders take only what it left there. Null when the receipt can't say: the competing
 * order's levels must be best first, add up to what it took, and be none exactly when nothing was ahead.
 */
function bestLevelLegs(row: Result): Leg[] | null {
  const { legs, queue } = row;
  const buy = row.side === "buy";
  let best = legs[0]?.price;
  if (queue) {
    const ahead = queue.ahead_legs;
    if (
      !Array.isArray(ahead) ||
      !ahead.every((leg) => typeof leg === "object" && leg !== null && [leg.price, leg.quantity].every(plain))
    )
      return null;
    const texts = [queue.ahead, queue.ahead_filled, ...ahead.flatMap((leg) => [leg.price, leg.quantity])];
    const places = Math.max(...texts.map((text) => text.split(".")[1]?.length ?? 0));
    let took = 0n;
    let previous: bigint | null = null;
    for (const leg of ahead) {
      const [price, quantity] = [units(leg.price, places), units(leg.quantity, places)];
      if (price === 0n || quantity === 0n || (previous !== null && (buy ? price <= previous : price >= previous)))
        return null;
      took += quantity;
      previous = price;
    }
    if (took !== units(queue.ahead_filled, places) || (units(queue.ahead, places) === 0n) !== (ahead.length === 0))
      return null;
    if (ahead.length) best = ahead[0].price;
  }
  if (best === undefined) return [];
  // None of the orders' own levels is better than the best price.
  if (!legs.every((leg) => (buy ? atMost(best, leg.price) : atMost(leg.price, best)))) return null;
  return legs.filter((leg) => atMost(leg.price, best) && atMost(best, leg.price));
}

/** Whether a compared row is exactly these levels of the receipt: their size, fees and quote change. */
function sameFill(v: Simulated, legs: Leg[], row: Result): boolean {
  const texts = [v.filled, v.fee, v.cash_delta, ...legs.flatMap((leg) => [leg.price, leg.quantity, leg.fee])];
  const places = Math.max(...texts.map((text) => text.split(".")[1]?.length ?? 0));
  const exact = (text: string) => units(text, places);
  const scale = 10n ** BigInt(places);
  let size = 0n;
  let fees = 0n;
  let notional = 0n;
  for (const leg of legs) {
    size += exact(leg.quantity);
    fees += exact(leg.fee);
    notional += exact(leg.price) * exact(leg.quantity);
  }
  return (
    exact(v.filled) === size &&
    exact(v.fee) === fees &&
    exact(v.cash_delta) * scale === (row.side === "buy" ? -notional : notional) - fees * scale
  );
}

/** Whether two compared rows walk one book, and one level fills no more than up to 50 levels. */
function sameBook(top: Simulated, full: Simulated): boolean {
  return (
    top.sequence === full.sequence &&
    top.effective_delay_ms === full.effective_delay_ms &&
    top.book_sha256 === full.book_sha256 &&
    atMost(top.filled, full.filled)
  );
}

/**
 * Whether a depth and delay comparison is the one asked for and bound to this receipt. Without one asked,
 * none may come back. The rows come in a fixed order: one level, then up to 50, now and then delayed.
 */
function sameStudy(row: Result, sent: Request): boolean {
  const asked = sent.sensitivity;
  const study = row.sensitivity;
  if (asked === undefined) return study === undefined;
  if (
    typeof study !== "object" ||
    study === null ||
    study.model !== asked.model ||
    study.delay_ms !== asked.delay_ms ||
    study.baseline_sha256 !== row.receipt_sha256 ||
    !digest(study.study_sha256) ||
    !Array.isArray(study.variants) ||
    study.variants.length !== 4 ||
    !study.variants.every(
      (v, i) =>
        typeof v === "object" &&
        v !== null &&
        v.levels === (i % 2 ? 50 : 1) &&
        v.delay_ms === (i < 2 ? 0 : asked.delay_ms),
    )
  )
    return false;
  const [top, full, lateTop, lateFull] = study.variants;
  // Now is the chosen snapshot itself, and up to 50 levels is the receipt's own fill.
  if (
    top.status === "unavailable" ||
    full.status === "unavailable" ||
    !consistent(top, row) ||
    !consistent(full, row) ||
    !sameBook(top, full) ||
    top.sequence !== row.sequence ||
    top.effective_delay_ms !== 0 ||
    top.book_sha256 !== row.book_sha256 ||
    full.status !== row.status ||
    full.filled !== row.filled ||
    full.remaining !== row.remaining ||
    full.fee !== row.fee ||
    full.cash_delta !== row.cash_delta ||
    full.ordered_fill_sha256 !== row.ordered_fill_sha256 ||
    full.ledger_delta_sha256 !== row.ledger_delta_sha256
  )
    return false;
  // The best level alone, now, is the receipt's own fill at the best price: its size, fees and quote change.
  // Its digests are not recomputed here.
  const best = bestLevelLegs(row);
  if (best === null || !sameFill(top, best, row)) return false;
  // Delayed: both unknown for one named reason, or both on one later snapshot at or after the delay.
  if (lateTop.status === "unavailable" || lateFull.status === "unavailable")
    return (
      lateTop.status === "unavailable" &&
      lateFull.status === "unavailable" &&
      lateTop.reason === lateFull.reason &&
      typeof lateTop.reason === "string" &&
      Object.hasOwn(unknownBecause, lateTop.reason)
    );
  return (
    consistent(lateTop, row) &&
    consistent(lateFull, row) &&
    sameBook(lateTop, lateFull) &&
    lateTop.sequence > row.sequence &&
    lateTop.effective_delay_ms >= asked.delay_ms
  );
}

export function DepthFill({ item }: { item: Item }) {
  const [open, setOpen] = useState(false);
  return (
    <details className="kbot-paper-runs__export-details" onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary>Simulate against recorded depth</summary>
      {open && <Simulation item={item} />}
    </details>
  );
}

/** A compared check, as the study carries it, or null when there is nothing to carry. */
function carriable(check: CheckedFill | null): Carried | null {
  const book = check?.book;
  if (!check || check.status !== "compared" || !book || book.book_sha256 === null) return null;
  return {
    job_id: check.job_id,
    bar_ts: check.bar_ts,
    venue: check.venue,
    pair: check.pair,
    fee_bps: check.fee_bps,
    run_id: check.run_id,
    receipt_canonical_sha256: check.receipt_canonical_sha256,
    order: { side: check.order.side, quantity: check.order.quantity, price: check.order.price },
    book: { sequence: book.sequence, observed_ms: book.observed_ms, age_ms: book.age_ms, book_sha256: book.book_sha256 },
  };
}

/** Whether two checks carry the same fill on the same book, for the same run and receipt, at the same fee. */
function sameCarry(a: Carried, b: Carried | null): boolean {
  return (
    b !== null &&
    [a.job_id, a.bar_ts, a.venue, a.pair, a.fee_bps, a.run_id, a.receipt_canonical_sha256].every(
      (value, i) => value === [b.job_id, b.bar_ts, b.venue, b.pair, b.fee_bps, b.run_id, b.receipt_canonical_sha256][i],
    ) &&
    a.order.side === b.order.side &&
    a.order.quantity === b.order.quantity &&
    a.order.price === b.order.price &&
    a.book.sequence === b.book.sequence &&
    a.book.observed_ms === b.book.observed_ms &&
    a.book.book_sha256 === b.book.book_sha256
  );
}

/**
 * The same study for a Research fill its bar's check compared (M-04b, ADR 0717). It carries the check as it
 * stood when opened: the order, the book and the run's fee rate are not typed here, and a later check never
 * replaces them, or anything typed, while it is open. Closing it and opening it again carries the latest
 * check. A check in flight keeps the one before it, so the study stays open while the panel checks again.
 */
export function CarriedDepthFill({ latest, busy }: { latest: CheckedFill | null; busy: boolean }) {
  const [settled, setSettled] = useState<CheckedFill | null>(latest);
  const [carried, setCarried] = useState<Carried | null>(null);
  if (!busy && latest !== settled) setSettled(latest);
  const ready = carriable(settled);
  if (carried === null && ready === null) return null;
  return (
    <div className="kbot-paper-runs">
      <details
        className="kbot-paper-runs__export-details"
        onToggle={(e) => setCarried(e.currentTarget.open ? ready : null)}
      >
        <summary>Vary depth, delay and queue for this fill</summary>
        {/* Mounted empty with the study, so a notice is announced once, politely, when it appears. */}
        {carried && (
          <p aria-live="polite">
            {sameCarry(carried, ready)
              ? ""
              : ready
                ? "The check above now names another fill or book. This study keeps the ones it opened with: close " +
                  "it and open it again to carry the new check."
                : "The latest check did not compare this fill, for the reason shown above. This study keeps the " +
                  "fill and book it opened with, and an estimate is refused if they no longer match the run's " +
                  "records and the recording."}
          </p>
        )}
        {carried && <Simulation item={{ venue: carried.venue, pair: carried.pair, recent: [] }} carried={carried} />}
      </details>
    </div>
  );
}

function Estimate({ result }: { result: Result }) {
  const at = plainTime(result.observed_ms, { seconds: true });
  return (
    <>
      <p>
        {result.filled} of {result.requested} would fill (estimate) · {result.remaining} unfilled
        {result.unfilled_because && ` ${unfilled[result.unfilled_because]}`}
      </p>
      <p>
        From snapshot #{result.sequence}, recorded <time dateTime={at.iso ?? undefined}>{at.text}</time>
      </p>
      <p>
        Estimated fee {result.fee} at {result.fee_bps} bps · Estimated quote change {result.cash_delta}
      </p>
      {result.queue && (
        <>
          <p>Consumed ahead of your orders · {result.queue.ahead_filled}</p>
          {result.queue.orders.map((order, i) => (
            <p key={i}>
              Order {i + 1} · {order.filled} would fill · {order.remaining} unfilled
            </p>
          ))}
        </>
      )}
      <ol>
        {result.legs.map((leg) => (
          <li key={`${leg.order ?? 1}:${leg.price}`}>
            {leg.order !== undefined && `Order ${leg.order} · `}
            {leg.quantity} at {leg.price} · Fee {leg.fee}
          </li>
        ))}
      </ol>
      <p>
        Book <code>{result.book_sha256}</code>
      </p>
      <p>
        Receipt <code>{result.receipt_sha256}</code>
      </p>
    </>
  );
}

const COMPARED = [
  "Depth",
  "Delay asked",
  "Book used",
  "Recorded delay",
  "Would fill",
  "Unfilled",
  "Estimated fee",
  "Estimated quote change",
];
const milliseconds = (value: number) => `${value.toLocaleString("en-US")} ms`;

/** The snapshot a compared row walked, and when it was recorded, to the second. */
function BookUsed({ sequence, observedMs }: { sequence: number; observedMs: number }) {
  const at = plainTime(observedMs, { seconds: true });
  return (
    <>
      #{sequence} · <time dateTime={at.iso ?? undefined}>{at.text}</time>
    </>
  );
}

/**
 * `observedMs` is the chosen book's time, and a delayed row's recorded delay counts from `originMs`: the bar's
 * open when `fromOpen`, as for a carried fill.
 */
function Comparison({
  study,
  observedMs,
  originMs,
  fromOpen,
}: {
  study: Study;
  observedMs: number;
  originMs: number;
  fromOpen: boolean;
}) {
  const because = fromOpen ? unknownFromOpen : unknownBecause;
  return (
    <>
      <p>
        Simulated on recorded books. Not performance, and not a claim about real latency: when a real order
        would arrive, and how the book changed between snapshots, is unknown.
      </p>
      <div className="kbot-paper-runs__scroll" tabIndex={0} role="region" aria-label="Depth and delay comparison">
        <table className="kbot-paper-runs__fills" aria-label="Depth and delay variants">
          <thead>
            <tr>
              {COMPARED.map((label) => (
                <th key={label} scope="col">
                  {label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {study.variants.map((v) => (
              <tr key={`${v.delay_ms}:${v.levels}`}>
                <th scope="row">{v.levels === 1 ? "Best level only" : `Up to ${v.levels} levels`}</th>
                <td>{v.delay_ms === 0 ? "None" : milliseconds(v.delay_ms)}</td>
                {v.status === "unavailable" ? (
                  <td colSpan={6}>{because[v.reason as keyof typeof unknownBecause]}</td>
                ) : (
                  <>
                    <td>
                      <BookUsed
                        sequence={v.sequence}
                        observedMs={v.delay_ms === 0 ? observedMs : originMs + v.effective_delay_ms}
                      />
                    </td>
                    <td className="kbot-paper-runs__num">{milliseconds(v.effective_delay_ms)}</td>
                    <td className="kbot-paper-runs__num">{v.filled}</td>
                    <td className="kbot-paper-runs__num">{v.remaining}</td>
                    <td className="kbot-paper-runs__num">{v.fee}</td>
                    <td className="kbot-paper-runs__num">{v.cash_delta}</td>
                  </>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p>
        Study <code>{study.study_sha256}</code>
      </p>
    </>
  );
}

// The amounts a depth study takes, as the server checks them: a carried quantity must already be one.
const AMOUNT = /^[0-9]{1,12}(?:\.[0-9]{1,18})?$/;
const EARLIER_LABEL = "Show earlier snapshots";
const UNLISTED = "Earlier snapshots couldn't be listed just now. Refresh the recording and try again.";

/** Each sequence once, the first given winning, in the study's order: by sequence, oldest first. */
function inOrder(rows: Snapshot[]): Snapshot[] {
  const seen = new Map<number, Snapshot>();
  for (const row of rows) if (!seen.has(row.sequence)) seen.set(row.sequence, row);
  return [...seen.values()].sort((a, b) => a.sequence - b.sequence);
}

/**
 * The pair's latest recordings as the server listed them, or null unless the answer is that list: this
 * market, at most 64 rows, each sequence once and in order. Times stay as recorded, so a clock that stepped
 * back shows an earlier time on a later row.
 */
function listedSnapshots(raw: unknown, item: Item): Snapshot[] | null {
  if (typeof raw !== "object" || raw === null) return null;
  const { schema_version: version, venue, pair, snapshots } = raw as Record<string, unknown>;
  if (version !== "1" || venue !== item.venue || pair !== item.pair || !Array.isArray(snapshots) || snapshots.length > 64)
    return null;
  const rows: Snapshot[] = [];
  for (const row of snapshots as unknown[]) {
    if (typeof row !== "object" || row === null) return null;
    const { sequence, observed_ms: observedMs, gap } = row as Record<string, unknown>;
    if (
      typeof sequence !== "number" ||
      !Number.isSafeInteger(sequence) ||
      sequence < 1 ||
      typeof observedMs !== "number" ||
      !Number.isSafeInteger(observedMs) ||
      observedMs < 0 ||
      (gap !== null && typeof gap !== "string") ||
      (rows.length > 0 && sequence <= rows[rows.length - 1].sequence)
    )
      return null;
    rows.push({ sequence, observed_ms: observedMs, gap });
  }
  return rows;
}

function Simulation({ item, carried }: { item: Item; carried?: Carried }) {
  // The snapshot as it was when picked. A refresh can drop it from the five rows listed, but the server
  // still accepts the pair's latest 64, so it stays an option and every answer is checked against it.
  const [chosen, setChosen] = useState<Snapshot | null>(null);
  const [side, setSide] = useState("buy");
  const [quantity, setQuantity] = useState("");
  const [limit, setLimit] = useState("");
  const [share, setShare] = useState(false);
  const [compare, setCompare] = useState(false);
  const [delay, setDelay] = useState("15000");
  const [ahead, setAhead] = useState("0");
  const [repeats, setRepeats] = useState("2");
  const [result, setResult] = useState<Result | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  // The pair's latest recordings, listed on request: a typed order may use any of them.
  const [earlier, setEarlier] = useState<Snapshot[] | null>(null);
  const [listing, setListing] = useState(false);
  const [listError, setListError] = useState("");
  // What the last listing found, cleared while the next one loads so each is announced once.
  const [listed, setListed] = useState("");
  const active = useRef<AbortController | null>(null);
  const lister = useRef<AbortController | null>(null);
  useEffect(
    () => () => {
      active.current?.abort();
      lister.current?.abort();
    },
    [],
  );

  // Any edit also stops a running estimate, so an answer for the old fields never shows beside new ones.
  function clear() {
    active.current?.abort();
    active.current = null;
    setBusy(false);
    setResult(null);
    setError("");
  }
  // The chosen snapshot as picked, then the latest five, then any listed on request.
  // Choosing a current option can reuse that exact row. Keep the pinned copy if the feed changes.
  const recentChoice = chosen ? item.recent.find(row => row.sequence === chosen.sequence) : undefined;
  const pinned = chosen && (recentChoice?.observed_ms !== chosen.observed_ms || recentChoice?.gap !== chosen.gap)
    ? chosen : null;
  const snapshots = useMemo(
    () => inOrder([...(pinned ? [pinned] : []), ...item.recent, ...(earlier ?? [])]),
    [pinned, item.recent, earlier],
  );
  const localYear = new Date(Date.now()).getFullYear();
  const options = useMemo(() => carried ? null : snapshots.map(row => (
    <option
      key={row.sequence}
      value={row.sequence}
      disabled={row.gap !== null && row.gap !== "missed_interval"}
    >
      #{row.sequence} · {plainTime(row.observed_ms, { seconds: true }).text}
    </option>
  )), [carried, snapshots, localYear]);
  const barOpenMs = carried?.bar_ts;
  const barOpen = useMemo(() => barOpenMs === undefined ? null : plainTime(barOpenMs, { seconds: true }),
    [barOpenMs, localYear]);
  function choose(value: string) {
    const row = snapshots.find((r) => String(r.sequence) === value);
    setChosen(row ? { sequence: row.sequence, observed_ms: row.observed_ms, gap: row.gap } : null);
  }
  async function showEarlier() {
    // Like the estimate, a repeated press while the list loads sends nothing more.
    if (lister.current) return;
    const controller = new AbortController();
    lister.current = controller;
    setListing(true);
    setListError("");
    setListed("");
    try {
      const query = new URLSearchParams({ venue: item.venue, pair: item.pair });
      const response = await fetch(`/api/v1/paper/depth-fill/snapshots?${query}`, {
        credentials: "same-origin",
        signal: controller.signal,
        redirect: "error",
      });
      if (controller.signal.aborted) return;
      if (!response.ok) {
        const ended = response.status === 401 || response.status === 403;
        setListError(ended ? refusal(response.status, null, false) : UNLISTED);
        return;
      }
      const rows = listedSnapshots(await response.json(), item);
      if (controller.signal.aborted) return;
      if (rows === null) setListError(UNLISTED);
      else {
        setEarlier(rows);
        setListed(
          rows.length
            ? `Listed the pair's latest ${rows.length} recordings, oldest first, at their recorded times.`
            : "The pair has no recordings to list.",
        );
      }
    } catch {
      if (!controller.signal.aborted) setListError(UNLISTED);
    } finally {
      if (!controller.signal.aborted) {
        lister.current = null;
        setListing(false);
      }
    }
  }
  async function simulate() {
    // The button stays focusable while an estimate runs, so a repeated press must not send a second one.
    const snapshot = carried ? { sequence: carried.book.sequence, observed_ms: carried.book.observed_ms } : chosen;
    if (active.current || snapshot === null) return;
    clear();
    const controller = new AbortController();
    active.current = controller;
    setBusy(true);
    const sent: Request = {
      venue: item.venue,
      pair: item.pair,
      sequence: snapshot.sequence,
      // A carried fill's side, quantity and limit are the run's, sent exactly as its check stated them.
      side: carried ? carried.order.side : side,
      quantity: carried ? carried.order.quantity : quantity,
      limit: carried ? null : limit || null,
      ...(share ? { queue: { model: "fifo_takers_v1" as const, ahead, repeats: Number(repeats) } } : {}),
      ...(compare ? { sensitivity: { model: "recorded_latency_v1" as const, delay_ms: Number(delay) } } : {}),
      ...(carried
        ? {
            research: {
              job_id: carried.job_id,
              bar_ts: carried.bar_ts,
              run_id: carried.run_id,
              receipt_canonical_sha256: carried.receipt_canonical_sha256,
              book_sha256: carried.book.book_sha256,
            },
          }
        : {}),
    };
    try {
      const response = await fetch("/api/v1/paper/depth-fill", {
        method: "POST",
        credentials: "same-origin",
        signal: controller.signal,
        redirect: "error",
        headers: { "Content-Type": "application/json", "X-Krellbot-CSRF": getCsrf() },
        body: JSON.stringify(sent),
      });
      if (controller.signal.aborted) return;
      if (!response.ok) {
        const code = response.status === 403 ? (await response.json().catch(() => null))?.code : null;
        if (!controller.signal.aborted)
          setError(
            refusal(response.status, code, sent.queue !== undefined, sent.sensitivity !== undefined, Boolean(carried)),
          );
        return;
      }
      const row = (await response.json()) as Result;
      if (controller.signal.aborted) return;
      if (verified(row, sent, snapshot.observed_ms, carried?.fee_bps)) setResult(row);
      else setError(unavailable);
    } catch {
      if (!controller.signal.aborted) setError(unavailable);
    } finally {
      if (!controller.signal.aborted) {
        active.current = null;
        setBusy(false);
      }
    }
  }
  if (carried && !AMOUNT.test(carried.order.quantity))
    return <p>This fill's quantity has more digits than a depth study takes, so it is not carried: nothing is rounded.</p>;
  return (
    <div>
      {carried ? (
        <>
          <p>
            {carried.order.side === "buy" ? "Buy" : "Sell"} {carried.order.quantity}, the backtest's first fill on this
            bar at {carried.order.price}, in job <code>{carried.job_id}</code>. Book #{carried.book.sequence}, recorded{" "}
            {milliseconds(carried.book.age_ms)} before the bar opened. Fee: the run's {carried.fee_bps} bps.
          </p>
          {barOpen && <p>Bar open <time dateTime={barOpen.iso ?? undefined}>{barOpen.text}</time> ({barOpenMs} ms).</p>}
          <p>
            Carried exactly as checked above, so only depth, delay and queue change here. Before each estimate,
            Krellbot finds this fill and this book again in the run's records and the recording, and refuses if
            either changed. A delay counts from the bar's open. Each estimate walks recorded books for this order
            alone or, with depth shared in arrival order, for identical copies of it after a hypothetical order
            ahead. It is not a fill. Nothing here changes the backtest, a balance, a run or an order. Reloading the
            page closes this study.
          </p>
        </>
      ) : (
        <p>
          This is an estimate from one recorded book, not a fill. Depth-constrained v1 uses only the
          displayed quantities at that time. It assumes enough cash or inventory, with no latency. It assumes
          no queue unless you share depth in arrival order. Each level is charged the paper venue's taker
          rate, exactly, with no rounding. Paper fills round fees down to the pair's price decimals.
          Snapshots with a failed read have no book. Nothing here changes a balance, a run or an order.
        </p>
      )}
      {!carried && (
        // Beside the order, not in it: listing changes the snapshots offered, never a typed field.
        <div>
          <button
            type="button"
            className="kbot-paper-runs__action"
            aria-busy={listing}
            aria-disabled={listing}
            onClick={showEarlier}
          >
            {EARLIER_LABEL}
          </button>
          {/* Mounted empty, so each listing is announced once, politely, when it lands. */}
          <p aria-live="polite">{listed}</p>
          {listError && <p role="alert">{listError}</p>}
        </div>
      )}
      <fieldset className="kbot-paper-runs__intrabar" onChange={clear}>
        <legend>{carried ? "Depth, delay and queue" : "Historical order"}</legend>
        {!carried && (
          <>
            <label>
              Book sequence
              <select value={chosen ? String(chosen.sequence) : ""} onChange={(e) => choose(e.target.value)}>
                <option value="">Choose a snapshot</option>
                {options}
              </select>
            </label>
            <label>
              Side
              <select value={side} onChange={(e) => setSide(e.target.value)}>
                <option value="buy">Buy</option>
                <option value="sell">Sell</option>
              </select>
            </label>
            <label>
              Base quantity
              <input inputMode="decimal" value={quantity} onChange={(e) => setQuantity(e.target.value)} />
            </label>
            <label>
              Limit price (optional)
              <input inputMode="decimal" value={limit} onChange={(e) => setLimit(e.target.value)} />
            </label>
          </>
        )}
        <label className="kbot-paper-runs__check">
          <input type="checkbox" checked={share} onChange={(e) => setShare(e.target.checked)} />
          Share depth in arrival order
        </label>
        {share && (
          <>
            <p>
              FIFO takers v1. A hypothetical market order on the same side takes depth first. Your orders
              then share what is left, in arrival order, with no replenishment. Actual queue position is
              unknown.
            </p>
            <label>
              Competing quantity ahead
              <input inputMode="decimal" value={ahead} onChange={(e) => setAhead(e.target.value)} />
            </label>
            <label>
              Number of identical orders
              <input
                type="number"
                min={1}
                max={16}
                value={repeats}
                onChange={(e) => setRepeats(e.target.value)}
              />
            </label>
          </>
        )}
        <label className="kbot-paper-runs__check">
          <input type="checkbox" checked={compare} onChange={(e) => setCompare(e.target.checked)} />
          Compare depth and delay
        </label>
        {compare && (
          <>
            <p>
              Compares the best level alone with up to 50 recorded levels, on this snapshot and on the first
              book recorded at or after the delay. Every row uses the same order, fee rate and depth sharing.
              A gap, a pause or an unusable book leaves the delayed rows unknown, never zero.
            </p>
            <label>
              Delay in milliseconds
              <input type="number" min={1} max={300000} value={delay} onChange={(e) => setDelay(e.target.value)} />
            </label>
          </>
        )}
        <button
          type="button"
          className="kbot-paper-runs__action"
          disabled={(!carried && (!chosen || !quantity)) || (share && (!ahead || !repeats)) || (compare && !delay)}
          aria-disabled={busy}
          onClick={simulate}
        >
          {busy ? "Simulating…" : "Simulate fill"}
        </button>
      </fieldset>
      {error && <p role="alert">{error}</p>}
      {/* Mounted before any estimate, so a new one is announced when it arrives. */}
      <div role="status">
        {result && <Estimate result={result} />}
        {result?.sensitivity && (
          <Comparison
            study={result.sensitivity}
            observedMs={result.observed_ms}
            originMs={carried ? carried.bar_ts : result.observed_ms}
            fromOpen={Boolean(carried)}
          />
        )}
      </div>
    </div>
  );
}
