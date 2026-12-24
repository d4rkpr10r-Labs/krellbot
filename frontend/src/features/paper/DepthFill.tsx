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
  unfilled_because: "limit_price" | "end_of_recorded_depth" | null;
  fee: string;
  fee_bps: number;
  cash_delta: string;
  legs: { quantity: string; price: string; fee: string }[];
  fill_model: { id: string; version: number; size: string };
  receipt_sha256: string;
  book_sha256: string;
};

const unfilled = {
  limit_price: "at the limit price",
  end_of_recorded_depth: "where the recorded levels ran out, and deeper liquidity is unknown",
};

function refusal(status: number, code: unknown) {
  if (status === 400) return "Check the quantity and limit. Use plain decimals above zero.";
  if (status === 409) return "That snapshot can't be used. Choose one with a book, or refresh the recording.";
  // Only Tailscale answers 401: it no longer knows this login, as after a restart.
  if (status === 401) return "This page's session has ended. Reload the page and log in again.";
  if (code === "remote_read_only")
    return "This Tailscale session is read-only, so it can't run this estimate. Use a local session on this computer.";
  if (status === 403) return "This page's session has ended. Reload the page, then try again.";
  return "Fill unavailable. Check the prices and quantity or refresh the recording.";
}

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
  const [result, setResult] = useState<Result | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const active = useRef<AbortController | null>(null);
  useEffect(() => () => active.current?.abort(), []);

  function clear() {
    setResult(null);
    setError("");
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
      if (!response.ok) {
        const code = response.status === 403 ? (await response.json().catch(() => null))?.code : null;
        throw new Error(refusal(response.status, code));
      }
      const row = (await response.json()) as Result;
      if (controller.signal.aborted) return;
      if (
        row.schema_version !== "1" ||
        row.venue !== item.venue ||
        row.pair !== item.pair ||
        row.sequence !== payload.sequence ||
        row.observed_ms !== item.recent.find((r) => r.sequence === row.sequence)?.observed_ms ||
        row.side !== side ||
        row.requested !== quantity ||
        row.limit !== payload.limit ||
        row.fill_model?.id !== "depth_constrained" ||
        row.fill_model.version !== 1 ||
        row.fill_model.size !== "observed_depth_only" ||
        !["filled", "partial", "unfilled"].includes(row.status) ||
        !(row.unfilled_because === null || row.unfilled_because in unfilled) ||
        (row.unfilled_because === null) !== (row.status === "filled") ||
        !Array.isArray(row.legs) ||
        ![row.filled, row.remaining, row.fee, row.cash_delta].every(
          (v) => typeof v === "string" && /^-?\d+(?:\.\d+)?$/.test(v),
        ) ||
        ![row.receipt_sha256, row.book_sha256].every((h) => /^[a-f0-9]{64}$/.test(h))
      )
        throw new Error(refusal(200, null));
      setResult(row);
    } catch (failure) {
      if (!controller.signal.aborted)
        setError(failure instanceof Error && failure.message ? failure.message : refusal(0, null));
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  }
  return (
    <div>
      <p>
        This is an estimate from one recorded book, not a fill. Depth-constrained v1 uses only the
        displayed quantities at that time. It assumes enough cash or inventory, with no latency or queue.
        Each level is charged the venue's taker fee, exactly, with no rounding. Paper fills round fees down
        to the pair's price decimals. Snapshots with a failed read have no book. Nothing here changes a
        balance, a run or an order.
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
        <button
          type="button"
          className="kbot-paper-runs__action"
          disabled={!sequence || !quantity}
          onClick={simulate}
        >
          Simulate fill
        </button>
      </fieldset>
      {error && <p role="alert">{error}</p>}
      {result && (
        <div role="status">
          <p>
            Filled {result.filled} of {result.requested} · {result.remaining} unfilled
            {result.unfilled_because && ` ${unfilled[result.unfilled_because]}`}
          </p>
          <p>
            Fee {result.fee} at {result.fee_bps} bps · Quote balance change {result.cash_delta}
          </p>
          <ol>
            {result.legs.map((leg) => (
              <li key={leg.price}>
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
