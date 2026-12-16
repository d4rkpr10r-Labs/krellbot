import { useEffect, useMemo, useRef, useState } from "react";
import { plainTime } from "../../components/format/timeFormat";
import { getCsrf } from "../../session";
import type { FillLeg } from "../research/client";

type Reference = {
  job_id: string;
  bar_ts: number;
  study_sha256: string;
  receipt_sha256: string;
  run_id: string;
  original: FillLeg;
};
type Item = {
  research?: Reference & {fee_bps:number; book_sha256:string; base:string; quote:string};
  venue: string;
  pair: string;
  recent: { sequence: number; observed_ms: number; gap: string | null }[];
};
type Variant = { levels: number; delay_ms: number } & (
  | { status: "unavailable"; reason: "gap" | "invalid_book" | "not_recorded" }
  | {
      status: "filled" | "partial" | "unfilled";
      sequence: number;
      effective_delay_ms: number;
      book_sha256: string;
      ledger_delta_sha256: string;
      ordered_fill_sha256: string;
      filled: string;
      remaining: string;
      fee: string;
      cash_delta: string;
    }
);
type Study = {
  model: string;
  delay_ms: number;
  baseline_sha256: string;
  study_sha256: string;
  variants: Variant[];
};
type Result = {
  gap: string | null;
  research?: Reference;
  sensitivity?: Study;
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

function sameSelection(expected: Item["research"], row: Result) {
  const ref = row.research;
  if (!expected) return ref === undefined;
  return row.gap === null && ref?.job_id === expected.job_id && ref.bar_ts === expected.bar_ts &&
    ref.study_sha256 === expected.study_sha256 && ref.run_id === expected.run_id &&
    ref.receipt_sha256 === expected.receipt_sha256 && row.book_sha256 === expected.book_sha256 &&
    row.fee_bps === expected.fee_bps && ref.original?.is_stop === false &&
    ref.original.side === expected.original.side && ref.original.qty === expected.original.qty &&
    ref.original.price === expected.original.price && ref.original.fee === expected.original.fee;
}

function boundStudy(row: Result, delay: number) {
  const study = row.sensitivity;
  if (
    !study ||
    study.model !== "recorded_latency_v1" ||
    study.delay_ms !== delay ||
    study.baseline_sha256 !== row.receipt_sha256 ||
    !/^[a-f0-9]{64}$/.test(study.study_sha256) ||
    !Array.isArray(study.variants) ||
    study.variants.length !== 4
  )
    return false;
  return study.variants.every((v, i) => {
    if (v.levels !== (i % 2 ? 50 : 1) || v.delay_ms !== (i < 2 ? 0 : delay)) return false;
    if (v.status === "unavailable")
      return i >= 2 && ["gap", "invalid_book", "not_recorded"].includes(v.reason);
    if (
      i < 2 &&
      (v.sequence !== row.sequence || v.effective_delay_ms !== 0 || v.book_sha256 !== row.book_sha256)
    )
      return false;
    if (
      i === 1 &&
      (v.status !== row.status ||
        v.filled !== row.filled ||
        v.remaining !== row.remaining ||
        v.fee !== row.fee ||
        v.cash_delta !== row.cash_delta)
    )
      return false;
    return (
      ["filled", "partial", "unfilled"].includes(v.status) &&
      Number.isSafeInteger(v.sequence) &&
      Number.isSafeInteger(v.effective_delay_ms) &&
      v.effective_delay_ms >= v.delay_ms &&
      (i < 2 || v.sequence > row.sequence) &&
      [v.book_sha256, v.ordered_fill_sha256, v.ledger_delta_sha256].every((h) => /^[a-f0-9]{64}$/.test(h)) &&
      [v.filled, v.remaining, v.fee, v.cash_delta].every(
        (x) => typeof x === "string" && /^-?\d+(?:\.\d+)?$/.test(x),
      )
    );
  });
}

function Comparison({ study }: { study: Study }) {
  const reasons = {
    gap: "Recording gap",
    invalid_book: "Invalid book",
    not_recorded: "Later book unavailable",
  };
  return (
    <div style={{ overflowX: "auto" }}>
      <table aria-label="Depth and delay variants">
        <thead>
          <tr>
            <th>Level cap</th>
            <th>Delay (ms)</th>
            <th>Book</th>
            <th>Actual delay (ms)</th>
            <th>Filled</th>
            <th>Unfilled</th>
            <th>Fee</th>
            <th>Quote change</th>
          </tr>
        </thead>
        <tbody>
          {study.variants.map((v) => (
            <tr key={v.delay_ms + "-" + v.levels}>
              <td>{v.levels}</td>
              <td>{v.delay_ms}</td>
              {v.status === "unavailable" ? (
                <td colSpan={6}>{reasons[v.reason]}</td>
              ) : (
                <>
                  <td>#{v.sequence}</td>
                  <td>{v.effective_delay_ms}</td>
                  <td>{v.filled}</td>
                  <td>{v.remaining}</td>
                  <td>{v.fee}</td>
                  <td>{v.cash_delta}</td>
                </>
              )}
            </tr>
          ))}
        </tbody>
      </table>
      <p>
        Study <code>{study.study_sha256}</code>
      </p>
    </div>
  );
}

export function DepthFill({ item }: { item: Item }) {
  const [open, setOpen] = useState(false);
  return (
    <details onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary>{item.research ? "Stress this opening fill" : "Simulate against recorded depth"}</summary>
      {open && <Simulation item={item} />}
    </details>
  );
}

function Simulation({ item }: { item: Item }) {
  const ref = item.research;
  const first = item.recent[0];
  // plainTime omits the current local year. Refresh on a new observation
  // list or calendar year, independently of order and queue edits.
  const localYear = new Date(Date.now()).getFullYear();
  const { barTime, options } = useMemo(() => {
    if (ref) return { barTime: plainTime(ref.bar_ts).text };
    return {
      options: item.recent.map((r) => (
        <option
          key={r.sequence}
          value={r.sequence}
          disabled={r.gap !== null && r.gap !== "missed_interval"}
        >
          #{r.sequence} · {plainTime(r.observed_ms).text}
        </option>
      )),
    };
  }, [ref, item.recent, localYear]);
  const [sequence, setSequence] = useState(ref ? String(first.sequence) : "");
  const [earlier, setEarlier] = useState("");
  const older = sequence === "older";
  const selected = Number(older ? earlier : sequence);
  const [side, setSide] = useState<string>(ref?.original.side ?? "buy");
  const [quantity, setQuantity] = useState(ref?.original.qty ?? "");
  const [limit, setLimit] = useState("");
  const [compare, setCompare] = useState(false);
  const [delay, setDelay] = useState("15000");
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
      sequence: selected,
      ...(ref ? {research:{job_id:ref.job_id, bar_ts:ref.bar_ts, study_sha256:ref.study_sha256}} : {}),
      side,
      quantity,
      limit: limit || null,
      ...(compare ? { sensitivity: { model: "recorded_latency_v1", delay_ms: Number(delay) } } : {}),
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
        (older ? !Number.isSafeInteger(row.observed_ms) || row.observed_ms < 0 || row.observed_ms >= first.observed_ms
          : row.observed_ms !== item.recent.find((r) => r.sequence === row.sequence)?.observed_ms) ||
        !sameSelection(ref, row) ||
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
        (compare ? !boundStudy(row, Number(delay)) : row.sensitivity !== undefined) ||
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
        inventory. The baseline has no latency. Queue modeling starts off. This isolated simulation changes no
        balances.
      </p>
      <fieldset disabled={busy} onChange={clear}>
        <legend>Historical order</legend>
        {ref ? (
          <>
            <p>Original fill · {side} {quantity} {ref.base} at {ref.original.price} {ref.quote} · Fee {ref.original.fee} {ref.quote}.</p>
            <p>Bar open {barTime} ({ref.bar_ts} ms) · {item.venue} {item.pair} · Book {sequence} observed at {first.observed_ms} ms.
              Delay begins at the open. Each order uses {ref.fee_bps} bps.</p>
          </>
        ) : (
          <>
            <label>
              Book sequence
              <select value={sequence} onChange={(e) => setSequence(e.target.value)}>
                <option value="">Choose a snapshot</option>
                {first?.sequence > 1 && <option value="older">Earlier sequence…</option>}
                {options}
              </select>
            </label>
            {older && <label>Earlier sequence
              <input type="number" min={1} max={first.sequence-1} value={earlier} onChange={e=>setEarlier(e.target.value)} />
            </label>}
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
        <label>
          <input type="checkbox" checked={compare} onChange={(e) => setCompare(e.target.checked)} />
          Compare depth and delay
        </label>
        {compare && (
          <>
            <p>
              Compare one level and up to 50 levels, now and on the first recorded book at or after the delay.
              Each variant starts fresh. Recording gaps leave the outcome unknown.
            </p>
            <label>
              Delay in milliseconds
              <input
                type="number"
                min={1}
                max={300000}
                value={delay}
                onChange={(e) => setDelay(e.target.value)}
              />
            </label>
          </>
        )}
        <button
          type="button"
          className="kbot-paper-runs__action"
          disabled={
            !sequence ||
            (older && (!Number.isSafeInteger(selected) || selected < 1 || selected >= first.sequence)) ||
            !quantity ||
            (share && (!ahead || !repeats)) ||
            (compare && (!Number.isInteger(Number(delay)) || Number(delay) < 1 || Number(delay) > 300000))
          }
          onClick={simulate}
        >
          Simulate fill
        </button>
      </fieldset>
      {error && <p role="alert">{ref
        ? "Fill unavailable. Check recorded depth again. The selected run or book may have changed."
        : "Fill unavailable. Check the book sequence, prices and quantity or refresh the recording."}</p>}
      {result && (
        <div role="status">
          <p>{result.venue} {result.pair} · Book {result.sequence} · {plainTime(result.observed_ms).text} ({result.observed_ms} ms)</p>
          <p>
            Filled {result.filled} of {result.requested} · {result.remaining} unfilled
          </p>
          <p>
            Fee {result.fee} at {result.fee_bps} bps · Quote balance change {result.cash_delta}
          </p>
          {result.sensitivity && <Comparison study={result.sensitivity} />}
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
