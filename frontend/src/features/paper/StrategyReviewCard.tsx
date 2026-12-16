import { useEffect, useRef, useState } from "react";
import { getCsrf } from "../../session";
import "./StrategyReviewCard.signal.css";

const commands = { keep: "keep", pause_entries: "pause entries", retire: "retire" };
type Decision = keyof typeof commands;
type Market = { venue: string; pair: string };
const counts = {
  match: "Same decision", signal_gated: "Signal held by a gate",
  signal_without_fill: "Signal without a fill", decision_differs: "Different decision",
  bar_missing: "Bar missing", unknown: "Unknown",
};
type Review = Market & {
  review_key: string;
  pack_sha256: string;
  run_id: string | null;
  expected: null | {
    from: string; to: string; same_dataset: boolean;
    total_return_pct: number; trade_count: number; max_drawdown_pct: number;
  };
  observed: Record<string, number>;
  window: { from_bar_ms: number; to_bar_ms: number };
  history: Array<{ recorded_ms: number; decision: Decision; reason: string; run_id: string | null }>;
};
const stamp = (ms: number) => new Date(ms).toISOString().replace("T", " ").replace(".000Z", "Z");
const hash = (value: string | null) => typeof value === "string" && /^[a-f0-9]{64}$/.test(value);
const date = (value: number) => Number.isSafeInteger(value) && Math.abs(value) <= 8.64e15;
const count = (value: number) => Number.isSafeInteger(value) && value >= 0;

function verified(data: Review, market: Market) {
  const backtest = data.expected;
  return data.venue === market.venue && data.pair === market.pair &&
    hash(data.review_key) && hash(data.pack_sha256) &&
    date(data.window.from_bar_ms) && date(data.window.to_bar_ms) &&
    data.window.from_bar_ms <= data.window.to_bar_ms &&
    Object.keys(counts).every(key => count(data.observed[key])) &&
    (backtest === null ? data.run_id === null : (
      hash(data.run_id) && typeof backtest.same_dataset === "boolean" &&
      [backtest.from, backtest.to].every(v => /^\d{4}-\d\d-\d\d$/.test(v)) &&
      count(backtest.trade_count) && Number.isFinite(backtest.max_drawdown_pct) &&
      Number.isFinite(backtest.total_return_pct)
    )) && Array.isArray(data.history) &&
    data.history.every(h => Object.hasOwn(commands, h.decision) && typeof h.reason === "string" &&
      date(h.recorded_ms) && (h.run_id === null || hash(h.run_id)));
}

export function StrategyReviewCard(market: Market) {
  const [data, setData] = useState<Review | null>(null);
  const [reason, setReason] = useState("");
  const [message, setMessage] = useState("");
  const [pending, setPending] = useState(false);
  const active = useRef<AbortController | null>(null);
  useEffect(() => () => active.current?.abort(), []);

  async function load(decision?: Decision) {
    if (pending) return;
    const controller = new AbortController();
    active.current = controller;
    setPending(true);
    setMessage(decision ? "Recording…" : "Reading paper and research evidence…");
    try {
      const endpoint = "/api/v1/paper/strategy-review";
      const response = await fetch(decision ? endpoint : endpoint + "?" + new URLSearchParams(market), {
        cache: "no-store", credentials: "same-origin", signal: controller.signal,
        ...(decision ? {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-Krellbot-CSRF": getCsrf() },
          body: JSON.stringify({ venue: market.venue, pair: market.pair, decision, reason, review_key: data?.review_key }),
        } : {}),
      });
      if (!response.ok) throw new Error();
      const result: Review = await response.json();
      if (controller.signal.aborted) return;
      if (!verified(result, market) || (decision && result.review_key !== data?.review_key)) throw new Error();
      setData(result);
      setReason("");
      setMessage(decision ? "Decision recorded. Paper controls are unchanged." : "");
    } catch {
      if (controller.signal.aborted) return;
      setData(null);
      setMessage(decision
        ? "Decision unconfirmed. Reload the review and check its history before retrying."
        : "Review unavailable. Check that the paper run has ticks and a covering replay dataset.");
    } finally {
      if (!controller.signal.aborted) setPending(false);
    }
  }

  const expected = data?.expected;
  return <section className="kbot-strategy-review" aria-label="Strategy review">
    <button type="button" className="kbot-paper-status__action" disabled={pending}
      onClick={() => void load()}>{data ? "Refresh review" : "Review strategy"}</button>
    <div aria-live="polite" aria-atomic="true">{message}</div>
    {data && <>
      <h3>{market.venue} · {market.pair} · Strategy review</h3>
      <div className="kbot-strategy-review__comparison">
        <div>
          <h4>Expected · Saved backtest</h4>
          {expected ? <>
            <p>{expected.from} to {expected.to} UTC</p>
            <p>{expected.trade_count} trades · {expected.total_return_pct.toFixed(2)}% return · {expected.max_drawdown_pct.toFixed(2)}% maximum drawdown</p>
            {!expected.same_dataset && <p>The linked run used a different dataset.</p>}
            <p>Run <code>{data.run_id}</code></p>
          </> : <p>No verified backtest is linked to this pack.</p>}
        </div>
        <div>
          <h4>Observed · Paper versus replay since arm</h4>
          <p>{stamp(data.window.from_bar_ms)} to {stamp(data.window.to_bar_ms)}</p>
          {Object.entries(counts).map(([key, name]) => <p key={key}>{name} {data.observed[key]}</p>)}
        </div>
      </div>
      <p>Simulated results cover different measures and may span different dates. No statistical test applied.</p>
      <details>
        <summary>Pack identity</summary>
        <code>{data.pack_sha256}</code>
      </details>
      <p>Record your decision here. To change this run, use Pause new buys or Stop paper run under Control the run.</p>
      <label>Reason
        <input maxLength={600} value={reason} disabled={pending} onChange={event => setReason(event.target.value)} />
      </label>
      <small>Kept in plain text on this workstation. Leave out passwords and keys.</small>
      <div className="kbot-paper-status__actions">
        {(Object.keys(commands) as Decision[]).map(key => <button type="button" key={key} className="kbot-paper-status__action"
          disabled={pending || !reason.trim()} onClick={() => void load(key)}>Record {commands[key]}</button>)}
      </div>
      <h4>Decision history for this revision</h4>
      {!data.history.length ? <p>No decisions recorded.</p> :
        <ol>{data.history.slice().reverse().map((h, index) => <li key={index}>
          {stamp(h.recorded_ms)} · {commands[h.decision]} · {h.reason}
          <div>Run <code>{h.run_id ?? "unknown"}</code></div>
        </li>)}</ol>}
    </>}
  </section>;
}
