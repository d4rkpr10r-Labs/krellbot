import { useEffect, useRef, useState } from "react";
import { plainTime } from "../../components/format/timeFormat";
import { getCsrf } from "../../session";

type Snapshot = { sequence: number; observed_ms: number; gap: string | null };
type Item = { venue: string; pair: string; recent: Snapshot[] };
type Queue = { model: "fifo_takers_v1"; ahead: string; repeats: number };
type Request = {
  venue: string;
  pair: string;
  sequence: number;
  side: string;
  quantity: string;
  limit: string | null;
  queue?: Queue;
};
type Leg = { quantity: string; price: string; fee: string; order?: number };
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
    order_quantity: string;
    repeats: number;
    orders: { filled: string; remaining: string }[];
  };
  fill_model: { id: string; version: number; size: string };
  receipt_sha256: string;
  book_sha256: string;
};

const unfilled = {
  limit_price: "because of the limit price",
  end_of_recorded_depth: "because the recorded levels ran out, and deeper liquidity is unknown",
};
// Any answer that can't be read or checked gets this. Raw error text never reaches the page.
const unavailable = "Estimate unavailable. Refresh the recording and try again.";

function refusal(status: number, code: unknown, shared: boolean) {
  if (status === 400 && shared)
    return "Check the quantity, limit and size ahead. Use plain decimals, and 1 to 16 orders.";
  if (status === 400) return "Check the quantity and limit. Use plain decimals above zero.";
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
        (reason !== "limit_price" || limit !== null))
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

function Simulation({ item }: { item: Item }) {
  // The snapshot as it was when picked. A refresh can drop it from the five rows listed, but the server
  // still accepts the pair's latest 64, so it stays an option and every answer is checked against it.
  const [chosen, setChosen] = useState<Snapshot | null>(null);
  const [side, setSide] = useState("buy");
  const [quantity, setQuantity] = useState("");
  const [limit, setLimit] = useState("");
  const [share, setShare] = useState(false);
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
        if (!controller.signal.aborted) setError(refusal(response.status, code, sent.queue !== undefined));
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
        <button
          type="button"
          className="kbot-paper-runs__action"
          disabled={!chosen || !quantity || (share && (!ahead || !repeats))}
          aria-disabled={busy}
          onClick={simulate}
        >
          {busy ? "Simulating…" : "Simulate fill"}
        </button>
      </fieldset>
      {error && <p role="alert">{error}</p>}
      {/* Mounted before any estimate, so a new one is announced when it arrives. */}
      <div role="status">{result && <Estimate result={result} />}</div>
    </div>
  );
}
