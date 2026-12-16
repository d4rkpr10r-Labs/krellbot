import { useState } from "react";
import { useSnapshot } from "../markets/useSnapshot";

export type ReplayReference = {
  pack_sha256: string;
  data_manifest_sha256: string;
  engine_version: string;
  history_bars: number;
  trade_from_ms: number;
  to_ms: number;
  starting_cash: string;
  fee_bps: number;
  slippage_bps: number;
};

type Props = {
  market: { venue: string; pair: string; pack: string };
  stamp: number;
  replay: ReplayReference;
};

type Variant = ReplayReference & {
  schema_version: string;
  status: string;
  unavailable?: { message: string };
  venue: string;
  pair: string;
  pack_id: string;
  fill_model: { id: string; version: number; size: string };
  stop_model: { id: string; assumptions: string };
  selected: {
    index: number; bar_ts: number; signal: string; queued: string | null;
    position_before: string; position_after: string; stop_before: string | null; stop_after: string | null;
    fills: { kind: string; price: string; qty: string; trigger: string | null }[];
    unfunded: boolean;
  };
  first_stop: { index: number } | null;
  scenario_sha256: string;
  ordered_decision_sha256: string;
  cash_sha256: string;
};

function verified(row: Variant, { market, stamp, replay }: Props, model: string) {
  const fields: (keyof ReplayReference)[] = [
    "pack_sha256", "data_manifest_sha256", "engine_version", "history_bars", "trade_from_ms", "to_ms",
    "starting_cash", "fee_bps", "slippage_bps",
  ];
  return row?.schema_version === "1" && row.status === "simulated" &&
    row.venue === market.venue && row.pair === market.pair && row.pack_id === market.pack &&
    fields.every(key => replay[key] != null && row[key] === replay[key]) &&
    row.stop_model?.id === model && row.fill_model?.id === "next_open" &&
    row.fill_model.version === 1 && row.fill_model.size === "unknown" &&
    row.selected?.bar_ts === stamp && Number.isSafeInteger(row.selected.index) &&
    Array.isArray(row.selected.fills) && typeof row.selected.unfunded === "boolean" &&
    [row.scenario_sha256, row.ordered_decision_sha256, row.cash_sha256].every(hash => /^[a-f0-9]{64}$/.test(hash));
}

function Result({ row, heading }: { row: Variant; heading: string }) {
  const bar = row.selected;
  return <section>
    <h5>{heading}</h5>
    <p>{row.stop_model.assumptions}</p>
    <p>Position {bar.position_before} → {bar.position_after} · Signal {bar.signal} · Queued {bar.queued ?? "none"}</p>
    <p>Resting stop {bar.stop_before ?? "none"} → {bar.stop_after ?? "none"}</p>
    {bar.unfunded && <p>Insufficient cash for a buy.</p>}
    {bar.fills.length === 0 && <p>No fill on this bar.</p>}
    {bar.fills.map((leg, i) => <p key={i}>{leg.kind} · {leg.qty} at {leg.price}
      {leg.kind === "stop" && " · Trigger " + (leg.trigger ?? "unknown")}</p>)}
    <p>{row.first_stop ? "First stop at replay index " + row.first_stop.index : "No stop filled in this replay."}</p>
    <details>
      <summary>Reproduction hashes</summary>
      <p>Scenario <code>{row.scenario_sha256}</code></p>
      <p>Ordered decisions <code>{row.ordered_decision_sha256}</code></p>
      <p>Final ledger <code>{row.cash_sha256}</code></p>
    </details>
  </section>;
}

function Pair(props: Props) {
  const { stamp, market } = props;
  const path = (model: string) => "/api/v1/paper/stop-variant?" + new URLSearchParams({
    venue: market.venue, pair: market.pair, stop_model: model, selected_ms: String(stamp),
  });
  const base = useSnapshot<Variant>(path("static_v1"), 0);
  const alternate = useSnapshot<Variant>(path("ratcheted_v1"), 0);
  if (base.loading || alternate.loading) return <p role="status">Replaying both stop rules…</p>;
  if ("error" in base || "error" in alternate) return <p role="alert">Cannot verify both stop rules.</p>;
  const a = base.value;
  const b = alternate.value;
  const unavailable = a?.unavailable ?? b?.unavailable;
  if (unavailable) return <p role="status">Unavailable · {unavailable.message}</p>;
  if (!verified(a, props, "static_v1") || !verified(b, props, "ratcheted_v1") ||
      a.selected.index !== b.selected.index || a.scenario_sha256 === b.scenario_sha256) {
    return <p role="alert">Cannot verify these inputs. Reopen the comparison.</p>;
  }
  return <section aria-label="Stop rule comparison">
    <p>Replay index {a.selected.index} · Both simulations start at the original window with next-open fills.
      Executable size is unknown. The paper run stays unchanged.</p>
    <div className="kbot-stop-pair">
      <Result row={a} heading="Static v1 · original replay" />
      <Result row={b} heading="Ratcheted v1 · alternative" />
    </div>
  </section>;
}

function Experiment(props: Props) {
  const [open, setOpen] = useState(false);
  return <>
    <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}>
      {open ? "Close stop comparison" : "Rerun the other rule"}
    </button>
    {open && <Pair {...props} />}
  </>;
}

export function RerunDecision(props: Props) {
  return <Experiment key={JSON.stringify(props)} {...props} />;
}
