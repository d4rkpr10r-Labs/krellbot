import { useState } from "react";
import { formatPrice, formatQuantity } from "../../components/format/decimalFormat";
import { plainTime } from "../../components/format/timeFormat";
import "./ReplayReport.css";

type ReplayEvent = {
  at_ms: number; status: string; reason: string;
  quotes: Partial<Record<"yes_asks" | "yes_bids" | "no_asks" | "no_bids", string>>;
  intent?: string; quantity?: string; limit_price?: string; edge_per_contract?: string;
  cash: string;
  order?: {
    intent: string; filled: string; requested: string; fee: string; cash_change: string;
    fills: { price: string; quantity: string }[];
  };
};

export type ReplayResult = {
  label: string; observation_count: number; pack_id: string | null;
  sha256: string; strategy_sha256: string; fill_model: string; fee_model: string; gaps_over_60s: number; pending_at_end: boolean;
  account: {
    funding: string; cash: string; fees: string; realized_pnl: string;
    positions: { leg: string; quantity: string; status: string; payout: string }[];
  };
  net_pnl: string | null; events: ReplayEvent[];
};

export function replayName(result: ReplayResult) {
  return (result.pack_id ?? "Manual forecast") + " · " + result.strategy_sha256.slice(0, 8);
}

function metrics(result: ReplayResult) {
  const account = result.account;
  const position = account.positions?.[0];
  return {
    "Starting cash": account.funding,
    "Ending cash": account.cash,
    "Estimated fees": account.fees,
    "Gross realized P&L": account.realized_pnl,
    "Net P&L": result.net_pnl ?? "Pending",
    "Orders with fills": String(result.events.filter(e => e.order?.fills.length).length),
    "Final position": !position ? "None" : position.status === "settled" ? "Settled · payout " + position.payout
      : position.status === "exited" ? "Exited"
      : position.quantity + " " + position.leg.toUpperCase() + " · " + position.status,
  };
}

function Decision({ event }: { event: ReplayEvent }) {
  const order = event.order;
  return <>
    {event.status.replaceAll("_", " ")} · {event.reason.replaceAll("_", " ")}
    {event.intent && <> · {event.intent.replaceAll("_", " ")} {event.quantity} at limit {event.limit_price}</>}
    {event.edge_per_contract && <> · edge {event.edge_per_contract}</>}
    {order && <> · filled {formatQuantity(order.filled)} of {order.requested}
      {order.fills.length > 0 && <> ({order.fills.map(f => formatQuantity(f.quantity) + " at " + formatPrice(f.price)).join(", ")})</>}
      {" · "}fee {order.fee} · cash change {order.cash_change}</>}
  </>;
}

// Plot one point per observation. Do not interpolate through missing sides or
// gaps longer than the engine's maximum observation age.
function PricePath({ events, baseline }: { events: ReplayEvent[]; baseline: ReplayResult | null }) {
  const [leg, setLeg] = useState<"yes" | "no">("yes");
  const [index, setIndex] = useState(0);
  const current = events[index];
  if (!events.some(e => e.quotes && Object.keys(e.quotes).length)) {
    return <p className="market-note">No fresh prices in this recording.</p>;
  }
  const x = (i: number) => 4 + i * 492 / (events.length - 1);
  const y = (price: string) => 120 * (1 - Number(price));
  const lines = [`${leg}_asks`, `${leg}_bids`] as const;
  const time = plainTime(current.at_ms);
  const fills = events.flatMap(({ order }, i) => order?.intent.endsWith("_" + leg)
    ? order.fills.map(fill => ({ ...fill, index: i })) : []);

  return <figure className="replay-path">
    <figcaption className="market-heading">
      <label className="market-field">Recorded price path
        <select value={leg} onChange={e => setLeg(e.target.value === "no" ? "no" : "yes")}>
          <option value="yes">YES</option><option value="no">NO</option>
        </select>
      </label>
      <span className="market-controls">{lines.map((key, i) => {
        const price = current.quotes[key];
        return <span key={key} className={i ? "replay-bid" : "replay-ask"} title={price}>
          {i ? "Bid" : "Ask"} {price ? formatPrice(price) : "—"}
        </span>;
      })}</span>
    </figcaption>
    <div className="replay-plot">
      <span aria-hidden="true"><span>1</span><span>0.5</span><span>0</span></span>
      <svg role="img" aria-label={leg.toUpperCase() + " ask and bid by observation, from 0 to 1"} viewBox="0 0 500 120" preserveAspectRatio="none">
        {[0, 60, 120].map(v => <line key={v} x1="0" x2="500" y1={v} y2={v} stroke="var(--line)" />)}
        {lines.map((key, series) => <g key={key} className={series ? "replay-bid" : "replay-ask"}>
          {events.map((event, i) => {
            const price = event.quotes[key];
            if (!price) return null;
            const prior = events[i - 1];
            const last = prior?.quotes[key];
            return <g key={event.at_ms}>
              {last && event.at_ms - prior.at_ms <= 60_000 &&
                <line x1={x(i - 1)} x2={x(i)} y1={y(last)} y2={y(price)} stroke="currentColor"
                  strokeDasharray={series ? "4 3" : undefined} strokeWidth="2" vectorEffect="non-scaling-stroke" />}
              <circle cx={x(i)} cy={y(price)} r={index === i ? 4 : 2} fill="currentColor" />
            </g>;
          })}
        </g>)}
        <line x1={x(index)} x2={x(index)} y1="0" y2="120" stroke="var(--text)" vectorEffect="non-scaling-stroke" />
        {fills.map(f => <path key={f.index + "-" + f.price} fill="var(--text)" stroke="var(--navy)"
          transform={`translate(${x(f.index)} ${y(f.price)})`} d="M0 -6 L5 0 L0 6 L-5 0 Z" />)}
      </svg>
    </div>
    {fills.length > 0 && <span className="market-note">◆ Replay fills on {leg.toUpperCase()}</span>}
    <label className="market-field replay-cursor">
      Observation {index + 1} of {events.length} · <time dateTime={time.iso ?? undefined} title={time.iso ?? undefined}>{new Date(current.at_ms).toLocaleString()}</time>
      <input type="range" min={1} max={events.length} value={index + 1} onChange={e => setIndex(e.target.valueAsNumber - 1)} />
    </label>
    <div aria-live="polite">
      {baseline && <p>Baseline · <Decision event={baseline.events[index]} /> · cash {baseline.events[index].cash}</p>}
      <p>Replay · <Decision event={current} /> · cash {current.cash}</p>
    </div>
  </figure>;
}

export function ReplayReport({ result, baseline, pin }: {
  result: ReplayResult; baseline: ReplayResult | null; pin?: () => void;
}) {
  const latest = metrics(result);
  const prior = baseline && metrics(baseline);
  return <section className="market-result" aria-label="Replay result">
    <div className="market-heading">
      <h3>{result.label}</h3>
      {pin && <button type="button" onClick={pin}>{baseline ? "Replace baseline" : "Pin as baseline"}</button>}
    </div>
    <p className="market-note">{result.observation_count} observations · {result.gaps_over_60s} gaps over 60 seconds. Each replay starts alone with simulated cash. Fills use up to 20 recorded levels per side. Queue position and depth between observations are unknown.</p>
    {baseline && prior ? <div className="market-table">
      <table className="replay-comparison">
        <caption>Same recording · independent balances</caption>
        <thead><tr><th scope="col">Measure</th><th scope="col">Baseline · {replayName(baseline)}</th><th scope="col">Replay · {replayName(result)}</th></tr></thead>
        <tbody>{(Object.keys(latest) as (keyof typeof latest)[]).map(key =>
          <tr key={key}><th scope="row">{key}</th><td>{prior[key]}</td><td>{latest[key]}</td></tr>)}</tbody>
      </table>
    </div> : <>
      <p>{replayName(result)} · Pin this result to compare a second strategy.</p>
      <dl className="market-facts market-balance">{Object.entries(latest).map(([key, value]) =>
        <div key={key}><dt>{key}</dt><dd>{value}</dd></div>)}</dl>
    </>}
    {(result.net_pnl === null || baseline?.net_pnl === null) && <p className="market-note">Net P&amp;L includes fees and is available only after all positions close or settle. Cash excludes open contracts.</p>}
    {result.pending_at_end && <p>An order decision was waiting for a newer book when the recording ended.</p>}
    <PricePath events={result.events} baseline={baseline} />
    <details><summary>All replay decisions ({result.events.length})</summary>
      <ol className="market-events">{result.events.map(e => <li key={e.at_ms}>
        {new Date(e.at_ms).toLocaleString()} · <Decision event={e} />
      </li>)}</ol>
    </details>
    <details><summary>Model and recording details</summary><p>{result.fill_model} · {result.fee_model}</p><p>Recording SHA-256 <code>{result.sha256}</code></p>
      {baseline && <p>Baseline SHA-256 <code>{baseline.strategy_sha256}</code></p>}
      <p>Strategy SHA-256 <code>{result.strategy_sha256}</code></p></details>
  </section>;
}
