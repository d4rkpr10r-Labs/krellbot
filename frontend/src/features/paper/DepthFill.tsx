import { useEffect, useRef, useState } from "react";
import { plainTime } from "../../components/format/timeFormat";
import { getCsrf } from "../../session";

type Snapshot = { sequence: number; observed_ms: number; gap: string | null };
type Item = { venue: string; pair: string; recent: Snapshot[] };
type Queue = { model: "fifo_takers_v1"; ahead: string; repeats: number };
type Compare = { model: "recorded_latency_v1"; delay_ms: number };
type Request = {
  venue: string;
  pair: string;
  sequence: number;
  side: string;
  quantity: string;
  limit: string | null;
  queue?: Queue;
  sensitivity?: Compare;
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
// Any answer that can't be read or checked gets this. Raw error text never reaches the page.
const unavailable = "Estimate unavailable. Refresh the recording and try again.";

function refusal(status: number, code: unknown, shared: boolean, compared = false) {
  const delay = compared ? " The delay is a whole number of milliseconds from 1 to 300,000." : "";
  if (status === 400 && shared)
    return "Check the quantity, limit and size ahead. Use plain decimals, and 1 to 16 orders." + delay;
  if (status === 400) return "Check the quantity and limit. Use plain decimals above zero." + delay;
  if (status === 409) return "That snapshot can't be used. Choose one with a book, or refresh the recording.";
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

/** Whether a level names the order it went to: one of the orders sent, or none for a single order. */
function placed(leg: Leg, sent: Request): boolean {
  const { order } = leg;
  if (sent.queue === undefined) return order === undefined;
  return typeof order === "number" && Number.isSafeInteger(order) && order >= 1 && order <= sent.queue.repeats;
}

/**
 * Whether an answer is the estimate that was asked for, with every shown field well formed and every
 * amount adding up. Amounts are compared as exact decimals, never as floats.
 */
function verified(row: Result, sent: Request, observedMs: number | undefined): boolean {
  if (
    typeof row !== "object" ||
    row === null ||
    row.schema_version !== "1" ||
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

function Comparison({ study, observedMs }: { study: Study; observedMs: number }) {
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
                  <td colSpan={6}>{unknownBecause[v.reason as keyof typeof unknownBecause]}</td>
                ) : (
                  <>
                    <td>
                      <BookUsed sequence={v.sequence} observedMs={observedMs + v.effective_delay_ms} />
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

function Simulation({ item }: { item: Item }) {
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
  const active = useRef<AbortController | null>(null);
  useEffect(() => () => active.current?.abort(), []);

  // Any edit also stops a running estimate, so an answer for the old fields never shows beside new ones.
  function clear() {
    active.current?.abort();
    active.current = null;
    setBusy(false);
    setResult(null);
    setError("");
  }
  const snapshots = chosen
    ? [...item.recent.filter((r) => r.sequence !== chosen.sequence), chosen].sort(
        (a, b) => a.sequence - b.sequence,
      )
    : item.recent;
  function choose(value: string) {
    const row = snapshots.find((r) => String(r.sequence) === value);
    setChosen(row ? { sequence: row.sequence, observed_ms: row.observed_ms, gap: row.gap } : null);
  }
  async function simulate() {
    // The button stays focusable while an estimate runs, so a repeated press must not send a second one.
    const snapshot = chosen;
    if (active.current || snapshot === null) return;
    clear();
    const controller = new AbortController();
    active.current = controller;
    setBusy(true);
    const sent: Request = {
      venue: item.venue,
      pair: item.pair,
      sequence: snapshot.sequence,
      side,
      quantity,
      limit: limit || null,
      ...(share ? { queue: { model: "fifo_takers_v1" as const, ahead, repeats: Number(repeats) } } : {}),
      ...(compare ? { sensitivity: { model: "recorded_latency_v1" as const, delay_ms: Number(delay) } } : {}),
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
          setError(refusal(response.status, code, sent.queue !== undefined, sent.sensitivity !== undefined));
        return;
      }
      const row = (await response.json()) as Result;
      if (controller.signal.aborted) return;
      if (verified(row, sent, snapshot.observed_ms)) setResult(row);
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
  return (
    <div>
      <p>
        This is an estimate from one recorded book, not a fill. Depth-constrained v1 uses only the
        displayed quantities at that time. It assumes enough cash or inventory, with no latency. It assumes
        no queue unless you share depth in arrival order. Each level is charged the paper venue's taker
        rate, exactly, with no rounding. Paper fills round fees down to the pair's price decimals.
        Snapshots with a failed read have no book. Nothing here changes a balance, a run or an order.
      </p>
      <fieldset className="kbot-paper-runs__intrabar" onChange={clear}>
        <legend>Historical order</legend>
        <label>
          Book sequence
          <select value={chosen ? String(chosen.sequence) : ""} onChange={(e) => choose(e.target.value)}>
            <option value="">Choose a snapshot</option>
            {snapshots.map((r) => (
              <option
                key={r.sequence}
                value={r.sequence}
                disabled={r.gap !== null && r.gap !== "missed_interval"}
              >
                #{r.sequence} · {plainTime(r.observed_ms, { seconds: true }).text}
              </option>
            ))}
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
          disabled={!chosen || !quantity || (share && (!ahead || !repeats)) || (compare && !delay)}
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
        {result?.sensitivity && <Comparison study={result.sensitivity} observedMs={result.observed_ms} />}
      </div>
    </div>
  );
}
