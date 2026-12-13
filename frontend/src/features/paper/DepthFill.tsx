import { useEffect, useRef, useState } from "react";
import { plainTime } from "../../components/format/timeFormat";
import { getCsrf } from "../../session";

type Item = {
  venue: string;
  pair: string;
  recent: { sequence: number; observed_ms: number; gap: string | null }[];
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
  fee: string;
  fee_bps: number;
  cash_delta: string;
  legs: { quantity: string; price: string; fee: string; order?: number }[];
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

export function DepthFill({ item }: { item: Item }) {
  const [open, setOpen] = useState(false);
  return (
    <details onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary>Simulate against recorded depth</summary>
      {open && <Simulation item={item} />}
    </details>
  );
}

function Simulation({ item }: { item: Item }) {
  const [sequence, setSequence] = useState("");
  const [side, setSide] = useState("buy");
  const [quantity, setQuantity] = useState("");
  const [limit, setLimit] = useState("");
  const [share, setShare] = useState(false);
  const [ahead, setAhead] = useState("0");
  const [repeats, setRepeats] = useState("2");
  const [result, setResult] = useState<Result | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);
  const active = useRef<AbortController | null>(null);
  useEffect(() => () => active.current?.abort(), []);

  function clear() {
    setResult(null);
    setError(false);
  }
  async function simulate() {
    clear();
    setBusy(true);
    const controller = new AbortController();
    active.current = controller;
    const payload = {
      venue: item.venue,
      pair: item.pair,
      sequence: Number(sequence),
      side,
      quantity,
      limit: limit || null,
      ...(share ? { queue: { model: "fifo_takers_v1", ahead, repeats: Number(repeats) } } : {}),
    };
    try {
      const response = await fetch("/api/v1/paper/depth-fill", {
        method: "POST",
        credentials: "same-origin",
        signal: controller.signal,
        redirect: "error",
        headers: { "Content-Type": "application/json", "X-Krellbot-CSRF": getCsrf() },
        body: JSON.stringify(payload),
      });
      if (!response.ok) throw new Error();
      const row = (await response.json()) as Result;
      if (controller.signal.aborted) return;
      if (
        row.schema_version !== "1" ||
        row.venue !== item.venue ||
        row.pair !== item.pair ||
        row.sequence !== payload.sequence ||
        row.observed_ms !== item.recent.find((r) => r.sequence === row.sequence)?.observed_ms ||
        row.side !== side ||
        (share
          ? row.queue?.model !== "fifo_takers_v1" ||
            row.queue.order_quantity !== quantity ||
            row.queue.ahead !== ahead ||
            row.queue.repeats !== Number(repeats) ||
            !Array.isArray(row.queue.orders) ||
            row.queue.orders.length !== Number(repeats) ||
            typeof row.queue.ahead_filled !== "string" ||
            row.queue.orders.some((o) => typeof o.filled !== "string" || typeof o.remaining !== "string")
          : row.requested !== quantity || row.queue !== undefined) ||
        row.limit !== payload.limit ||
        row.fill_model?.id !== "depth_constrained" ||
        row.fill_model.version !== 1 ||
        row.fill_model.size !== "observed_depth_only" ||
        !["filled", "partial", "unfilled"].includes(row.status) ||
        !Array.isArray(row.legs) ||
        ![row.filled, row.remaining, row.fee, row.cash_delta].every(
          (v) => typeof v === "string" && /^-?\d+(?:\.\d+)?$/.test(v),
        ) ||
        ![row.receipt_sha256, row.book_sha256].every((h) => /^[a-f0-9]{64}$/.test(h))
      )
        throw new Error();
      setResult(row);
    } catch {
      if (!controller.signal.aborted) setError(true);
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  }
  return (
    <div>
      <p>
        Depth-constrained v1 uses only displayed quantities at the selected time. Assume enough cash or
        inventory. No latency. Queue modeling starts off. This isolated simulation changes no balances.
      </p>
      <fieldset disabled={busy} onChange={clear}>
        <legend>Historical order</legend>
        <label>
          Book sequence
          <select value={sequence} onChange={(e) => setSequence(e.target.value)}>
            <option value="">Choose a snapshot</option>
            {item.recent.map((r) => (
              <option
                key={r.sequence}
                value={r.sequence}
                disabled={r.gap !== null && r.gap !== "missed_interval"}
              >
                #{r.sequence} · {plainTime(r.observed_ms).text}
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
        <label>
          <input type="checkbox" checked={share} onChange={(e) => setShare(e.target.checked)} />
          Share depth in arrival order
        </label>
        {share && (
          <>
            <p>
              FIFO takers v1. A hypothetical market order on the same side consumes depth first. Your orders
              then share what remains, without replenishment. Actual queue position is unknown.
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
          disabled={!sequence || !quantity || (share && (!ahead || !repeats))}
          onClick={simulate}
        >
          Simulate fill
        </button>
      </fieldset>
      {error && <p role="alert">Fill unavailable. Check the prices and quantity or refresh the recording.</p>}
      {result && (
        <div role="status">
          <p>
            Filled {result.filled} of {result.requested} · {result.remaining} unfilled
          </p>
          <p>
            Fee {result.fee} at {result.fee_bps} bps · Quote balance change {result.cash_delta}
          </p>
          {result.queue && (
            <>
              <p>Consumed ahead of your orders · {result.queue.ahead_filled}</p>
              {result.queue.orders.map((row, i) => (
                <p key={i}>
                  Order {i + 1} · {row.filled} filled · {row.remaining} unfilled
                </p>
              ))}
            </>
          )}
          <ol>
            {result.legs.map((leg) => (
              <li key={String(leg.order) + ":" + leg.price}>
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
        </div>
      )}
    </div>
  );
}
