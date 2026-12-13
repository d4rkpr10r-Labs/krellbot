import { useState } from "react";
import { formatMoney, formatPrice, formatQuantity } from "../../components/format/decimalFormat";
import { spotSummary } from "../paper/RunSummary";
import examples from "./starterRuns.json";
import "./PinnedStarterRun.signal.css";

type Example = typeof examples[number];

function ordered(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(ordered);
  if (value && typeof value === "object") {
    return Object.fromEntries(Object.entries(value).sort(([a], [b]) => a < b ? -1 : a > b ? 1 : 0)
      .map(([k, v]) => [k, ordered(v)]));
  }
  return value;
}

function Trial({ example }: { example: Example }) {
  const { pack, versions } = example;
  const original = pack.risk.max_account_pct;
  const [percent, setPercent] = useState(original);
  const { trial, entry } = versions.find(v => v.allocation === percent)!;
  const buy = trial.selected.fills[0];
  const stop = trial.selected.fills.find(fill => fill.kind === "stop");
  return <details className="kbot-pinned-run">
    <summary>Explore a pinned run</summary>
    <p>Offline · Kraken SUI/USD · {trial.bar_count} synthetic hourly bars.
      This example always uses the original market. Your selection and saved strategy stay unchanged.</p>
    <p>{spotSummary(JSON.stringify(pack)).trigger}</p>
    <p>Start with {formatMoney(trial.starting_cash, "USD")}. A smaller order leaves more cash available.
      It reduces exposure to losses and gains.</p>
    <label>Example allocation
      <select value={percent} onChange={event => setPercent(Number(event.target.value))}>
        {versions.map(({allocation}) => <option key={allocation} value={allocation}>
          {allocation}%{allocation === original ? " (original)" : ""}
        </option>)}
      </select>
    </label>
    <div role="status">
      <p>{percent === original ? "Original run" : "Example variant"} · Limit {percent}% of the account.</p>
      <p>Bar {entry + 1} signaled a buy. At the next open the simulation bought
        {" "}{formatQuantity(buy.qty, "SUI")} at {formatPrice(buy.price, "USD")}.
        {stop && <> The stop sold on the same bar at {formatPrice(stop.price, "USD")}.</>}</p>
      <p>Final value including open positions · {formatMoney(trial.final_equity, "USD")}</p>
    </div>
    <p>Static stop · {trial.fee_bps / 100}% fee and {trial.slippage_bps / 100}% slippage per fill.
      A bar cannot verify available size. This one synthetic run cannot predict returns.</p>
    <details>
      <summary>Reproduction hashes</summary>
      <p>Engine {trial.engine_version} · Pack SHA-256 <code>{trial.pack_sha256}</code></p>
      <p>Candles SHA-256 <code>{trial.data_manifest_sha256}</code></p>
      <p>Scenario SHA-256 <code>{trial.scenario_sha256}</code></p>
      <p>Ordered decisions SHA-256 <code>{trial.ordered_decision_sha256}</code></p>
      <p>Ledger SHA-256 <code>{trial.cash_sha256}</code></p>
    </details>
  </details>;
}

/** Wizard cards reference shipped originals. Fetched cards must match every original field. */
export function PinnedStarterRun({ id, pack }: { id: string; pack?: Record<string, unknown> }) {
  const example = examples.find(row => row.pack.id === id);
  if (!example || (pack && JSON.stringify(ordered(pack)) !== JSON.stringify(ordered(example.pack)))) return null;
  return <Trial key={id} example={example} />;
}
