import { useEffect, useRef, useState } from "react";
import { EventSummary } from "../paper/RunSummary";
import { plainTime } from "../../components/format/timeFormat";
import { PROVIDERS, readJson, type Provider } from "./client";
import { parsePackJson, REPEATED_FIELD_IN_FILE, RepeatedField } from "../strategies/packJson";

type Entry =
  | { kind: "threshold"; leg: "yes" | "no"; max_price: string }
  | { kind: "closing_window"; minutes: number }
  | { kind: "mean_reversion"; leg: "yes" | "no"; lookback: number; drop: string };

type Sizing = { kind: "percent"; percent: string } | { kind: "kelly"; fraction: string };

export type PredictionPack = {
  schema_version: 2; asset_class: "event_contract"; id: string;
  market: { provider: Provider; market_id: string };
  forecast: { probability_yes: string; input_version: string; source: string; as_of_ms: number; expires_at_ms: number };
  minimum_edge: string; leg_policy: "best_edge";
  entry?: Entry;
  risk: {
    per_order_contracts: string; per_market_capital: string; per_run_capital: string; max_loss: string; max_open_markets: 1;
    sizing?: Sizing; category_capital?: string; daily_loss?: string; take_profit?: string; stop_loss?: string;
  };
};

function entrySummary(entry: Entry | undefined) {
  switch (entry?.kind) {
    case "threshold": return `Price threshold · ${entry.leg.toUpperCase()} ask at or below ${entry.max_price}`;
    case "closing_window": return `Closing window · Best edge in the last ${entry.minutes} minutes`;
    case "mean_reversion": return `Mean reversion · ${entry.leg.toUpperCase()} ask at least ${entry.drop} below its previous ${entry.lookback}-quote average`;
    default: return "Probability edge · Best edge across YES and NO";
  }
}

export function PackRules({ pack }: { pack: PredictionPack }) {
  const { sizing, category_capital, daily_loss, take_profit, stop_loss } = pack.risk;
  const size = sizing?.kind === "percent" ? sizing.percent + "% of available cash"
    : sizing?.kind === "kelly" ? sizing.fraction + " × Kelly" : "Fixed quantity";
  return <dl className="market-facts">
    <div><dt>Entry</dt><dd>{entrySummary(pack.entry)}</dd></div>
    <div><dt>Size</dt><dd>{size} · Up to {pack.risk.per_order_contracts} contracts</dd></div>
    {category_capital && <div><dt>Category limit</dt><dd>{category_capital}</dd></div>}
    {daily_loss && <div><dt>Daily loss limit (UTC)</dt><dd>{daily_loss}</dd></div>}
    <div><dt>Exit</dt><dd>{[
      take_profit && "Take profit at bid ≥ " + take_profit,
      stop_loss && "Stop loss at bid ≤ " + stop_loss,
    ].filter(Boolean).join(" · ") || "Hold to settlement"}</dd></div>
  </dl>;
}

function objectWithStrings(value: unknown, keys: string[]): boolean {
  return typeof value === "object" && value !== null &&
    keys.every(key => typeof (value as Record<string, unknown>)[key] === "string");
}

// Check the fields we display before rendering untrusted JSON. The command handler
// validates the complete original object and enforces all strategy and risk bounds.
export function previewPack(raw: unknown): PredictionPack {
  const pack = raw as PredictionPack | null;
  const entry = pack?.entry;
  const sizing = pack?.risk?.sizing;
  const hasLeg = entry && typeof entry === "object" && "leg" in entry && (entry.leg === "yes" || entry.leg === "no");
  const validEntry = entry === undefined ||
    (entry?.kind === "threshold" && hasLeg && typeof entry.max_price === "string") ||
    (entry?.kind === "closing_window" && Number.isSafeInteger(entry.minutes)) ||
    (entry?.kind === "mean_reversion" && hasLeg && Number.isSafeInteger(entry.lookback) && typeof entry.drop === "string");
  const validSize = sizing === undefined || (sizing?.kind === "percent" && typeof sizing.percent === "string") ||
    (sizing?.kind === "kelly" && typeof sizing.fraction === "string");
  if (!pack || pack.schema_version !== 2 || pack.asset_class !== "event_contract" || !objectWithStrings(pack, ["id", "minimum_edge"]) ||
      pack.leg_policy !== "best_edge" || !objectWithStrings(pack.market, ["provider", "market_id"]) ||
      (pack.market.provider !== "kalshi" && pack.market.provider !== "polymarket") ||
      !objectWithStrings(pack.forecast, ["probability_yes", "source", "input_version"]) ||
      !Number.isSafeInteger(pack.forecast.as_of_ms) || !Number.isSafeInteger(pack.forecast.expires_at_ms) ||
      !objectWithStrings(pack.risk, ["per_order_contracts", "per_market_capital", "per_run_capital", "max_loss"]) ||
      pack.risk.max_open_markets !== 1 || !validEntry || !validSize ||
      [pack.risk.category_capital, pack.risk.daily_loss, pack.risk.take_profit, pack.risk.stop_loss]
        .some(value => value !== undefined && typeof value !== "string")) {
    throw new Error("Choose a version 2 event-contract strategy pack.");
  }
  return pack;
}

export function PackFacts({ pack }: { pack: PredictionPack }) {
  return <>
      <h3>{pack.id}</h3>
      <p>{PROVIDERS[pack.market.provider]} · {pack.market.market_id} · Best edge across YES and NO</p>
      <dl className="market-facts">
        {[
          ["YES probability", pack.forecast.probability_yes], ["Minimum edge", pack.minimum_edge],
          ["Forecast source", pack.forecast.source], ["Input version", pack.forecast.input_version],
          ["Observed", plainTime(pack.forecast.as_of_ms).text], ["Expires", plainTime(pack.forecast.expires_at_ms).text],
          ["Contracts per order", pack.risk.per_order_contracts], ["Capital per market", pack.risk.per_market_capital],
          ["Capital per run", pack.risk.per_run_capital], ["Maximum loss", pack.risk.max_loss],
          ["Maximum open markets", String(pack.risk.max_open_markets)],
        ].map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}
      </dl>
  </>;
}

export async function readPredictionPack(file: File) {
  if (file.size > 16 * 1024) throw new Error("Choose a strategy pack of 16 KiB or smaller.");
  return previewPack(parsePackJson(await file.text()));
}

export function downloadPack(pack: PredictionPack) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(pack, null, 2) + "\n"], { type: "application/json" }));
  const link = document.createElement("a");
  try {
    link.download = pack.id + ".prediction-pack.json";
    link.href = url;
    link.click();
  } finally { window.setTimeout(() => URL.revokeObjectURL(url), 1000); }
}

export function ImportPredictionPack({ provider, market, canArm, blockedBy, arm, edit, onReplay }: {
  provider: Provider; market: string; canArm: boolean;
  /** The id of the text saying why no run may start now, such as an entry freeze. The contract can still be eligible. */
  blockedBy?: string;
  arm: (pack: PredictionPack) => Promise<void>;
  edit?: (pack: PredictionPack) => void;
  onReplay?: (pack: PredictionPack) => void;
}) {
  const [pack, setPack] = useState<PredictionPack | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const pending = useRef(false);
  async function load(file: File) {
    if (pending.current) return;
    pending.current = true;
    setPack(null); setError(""); setBusy(true);
    try {
      const candidate = await readPredictionPack(file);
      if (candidate.market.provider !== provider || candidate.market.market_id !== market) {
        throw new Error("Open the contract specified in this pack: " + PROVIDERS[candidate.market.provider] + " · " + candidate.market.market_id);
      }
      setPack(candidate);
    } catch (cause) { setError(cause instanceof RepeatedField ? REPEATED_FIELD_IN_FILE : cause instanceof SyntaxError ? "The file contains invalid JSON." : cause instanceof Error ? cause.message : "Could not read this file."); }
    finally { pending.current = false; setBusy(false); }
  }
  async function start() {
    if (pending.current || !pack || !canArm || blockedBy !== undefined) return;
    pending.current = true; setBusy(true); setError("");
    try { await arm(pack); }
    catch (cause) { setError(cause instanceof Error ? cause.message : "Unable to confirm the paper run."); }
    finally { pending.current = false; setBusy(false); }
  }
  return <div className="market-arm">
    <p className="market-note">Choose a version 2 event-contract pack for this contract (up to 16 KiB). Review the forecast and limits before starting the run.</p>
    <label>Strategy pack JSON<input type="file" accept=".json,application/json" disabled={busy} onChange={event => {
      const file = event.currentTarget.files?.[0]; event.currentTarget.value = ""; if (file) void load(file);
    }} /></label>
    {pack && <EventSummary provider={provider} market={market} probability={pack.forecast.probability_yes}
        edge={pack.minimum_edge} risk={pack.risk} canArm={canArm} />}
    {pack && <>
      <PackFacts pack={pack} />
      {(pack.entry || Object.keys(pack.risk).some(key => ["sizing", "category_capital", "daily_loss", "take_profit", "stop_loss"].includes(key))) &&
        <PackRules pack={pack} />}
      <div className="market-controls">
        {edit && <button type="button" disabled={busy} onClick={() => edit(pack)}>Edit pack</button>}
        {onReplay && <button type="button" disabled={busy} onClick={() => onReplay(pack)}>Use in replay</button>}
        <button type="button" className="market-arm--primary" disabled={busy || !canArm || blockedBy !== undefined}
          aria-describedby={blockedBy} onClick={() => void start()}>{busy ? "Starting…" : "Start paper run from pack"}</button>
      </div>
    </>}
    {error && <p role="alert">{error}</p>}
  </div>;
}

export function ExportPredictionPack({ runId }: { runId: string }) {
  const request = useRef<AbortController | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [revision, setRevision] = useState("");
  useEffect(() => () => request.current?.abort(), []);
  async function download() {
    if (request.current) return;
    const controller = new AbortController();
    request.current = controller; setBusy(true); setError(""); setRevision("");
    try {
      const row = await readJson<{ pack: unknown; pack_revision: string }>(
        "/api/v1/prediction-paper/runs/" + encodeURIComponent(runId), controller.signal);
      if (controller.signal.aborted) return;
      const pack = previewPack(row.pack);
      if (pack.id !== runId || !/^[0-9a-f]{64}$/.test(row.pack_revision)) throw new Error("This run did not return a matching strategy pack.");
      downloadPack(pack);
      setRevision(row.pack_revision);
    } catch (cause) {
      if (!controller.signal.aborted) setError(cause instanceof Error ? cause.message : "Unable to export the strategy pack.");
    } finally { request.current = null; if (!controller.signal.aborted) setBusy(false); }
  }
  return <>
    <button type="button" onClick={() => void download()} disabled={busy}>{busy ? "Preparing export…" : "Export strategy pack"}</button>
    {revision && <p role="status">Exported strategy revision · <code>{revision}</code></p>}
    {error && <p role="alert">{error}</p>}
  </>;
}
