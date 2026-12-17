import type { PredictionPack } from "./PredictionPack";

export type ReplayEvidence = {
  kind: "exact" | "manual" | "variant";
  format: "krellbot.prediction-evidence.v1";
  pack_sha256: string;
  effective_pack_sha256: string;
  recording_sha256: string;
  scenario_sha256: string;
  ordered_decisions_sha256: string;
  cash_sha256: string;
  metadata_sha256: string;
  metadata: Record<string, unknown>;
  scenario: {changes: Record<string, string>; execution?: {queue_ahead: string; latency_ms: number}};
};

function fields(pack: PredictionPack) {
  return [
    ["forecast.probability_yes", "YES probability", pack.forecast.probability_yes],
    ["minimum_edge", "minimum edge", pack.minimum_edge],
    ["risk.per_order_contracts", "contracts per order", pack.risk.per_order_contracts],
    ["risk.per_market_capital", "capital per market", pack.risk.per_market_capital],
    ["risk.per_run_capital", "capital per run", pack.risk.per_run_capital],
    ["risk.max_loss", "maximum loss", pack.risk.max_loss],
  ];
}

export function VariantFields({ pack, changes, setChanges }: {
  pack: PredictionPack; changes: Record<string, string> | null;
  setChanges: (changes: Record<string, string> | null) => void;
}) {
  return <>
    <label className="market-replay-variant"><input type="checkbox" checked={!!changes}
      onChange={event => setChanges(event.target.checked ? {} : null)} /> Try a variant</label>
    {changes && <>
      <p className="market-note">Adjust one or more values. The saved pack stays unchanged.
        A different decimal spelling also creates a new revision.</p>
      {fields(pack).map(([key, label, value]) =>
        <label key={key}>Variant {label}
          <input required inputMode="decimal" maxLength={14} pattern="(0|[1-9][0-9]{0,6})([.][0-9]{1,6})?"
            value={changes[key] ?? value} onChange={event => {
              const edits = {...changes};
              if (event.target.value === value) delete edits[key];
              else edits[key] = event.target.value;
              setChanges(edits);
            }} />
        </label>)}
    </>}
  </>;
}

function download(evidence: ReplayEvidence) {
  const link = document.createElement("a");
  const url = URL.createObjectURL(new Blob([JSON.stringify(evidence, null, 2) + "\n"], {type:"application/json"}));
  link.href = url;
  link.download = "prediction-replay-evidence.json";
  try { link.click(); } finally { window.setTimeout(() => URL.revokeObjectURL(url), 1000); }
}

export function ReplayHashes({ evidence, compare }: {
  evidence?: ReplayEvidence; compare?: (manifest: ReplayEvidence) => React.ReactNode;
}) {
  const execution = evidence?.scenario?.execution;
  if (evidence?.format !== "krellbot.prediction-evidence.v1" ||
    !["exact", "manual", "variant"].includes(evidence.kind) ||
    ![evidence.pack_sha256, evidence.effective_pack_sha256, evidence.recording_sha256, evidence.scenario_sha256,
      evidence.ordered_decisions_sha256, evidence.cash_sha256, evidence.metadata_sha256]
      .every(value => typeof value === "string" && /^[0-9a-f]{64}$/.test(value)) ||
    !evidence.scenario?.changes || !evidence.metadata ||
    (execution !== undefined && (!execution || typeof execution.queue_ahead !== "string" ||
      !/^(0|[1-9][0-9]{0,6})([.][0-9]{1,2})?$/.test(execution.queue_ahead) || Number(execution.queue_ahead) > 1000000 ||
      !Number.isSafeInteger(execution.latency_ms) || execution.latency_ms < 0 || execution.latency_ms > 60000)) ||
    (evidence.kind === "variant") !== (evidence.pack_sha256 !== evidence.effective_pack_sha256))
    return <p>Replay evidence unavailable. Recompute the recording to compare inputs.</p>;
  const names = [
    [evidence.kind === "manual" ? "Manual pack" : "Saved pack", evidence.pack_sha256],
    ["Recording", evidence.recording_sha256],
    ["Scenario", evidence.scenario_sha256],
    ["Effective pack", evidence.effective_pack_sha256],
    ["Ordered decisions", evidence.ordered_decisions_sha256],
    ["Cash ledger", evidence.cash_sha256],
    ["Metadata", evidence.metadata_sha256],
  ];
  return <>
    <h4>{evidence.kind === "variant" ? "Strategy variant" :
      evidence.kind === "manual" ? "Manual forecast" : "Exact saved pack"}</h4>
    {evidence.kind === "variant" && <p>Changed fields · {Object.entries(evidence.scenario.changes)
      .map(([field, value]) => field.replaceAll("_", " ") + " = " + value).join(" · ")}</p>}
    {evidence.scenario.execution && <p>Simulated execution · {evidence.scenario.execution.queue_ahead} contracts ahead · {evidence.scenario.execution.latency_ms} ms latency</p>}
    {compare?.(evidence)}
    <p className="market-note">Compare the pack, observations and scenario before comparing outcomes.
      A digest alone cannot verify the origin of a file.</p>
    <dl className="market-facts">
      {names.map(([label, digest]) => <div key={label}>
        <dt>{label} SHA-256</dt><dd><code>{digest}</code></dd>
      </div>)}
    </dl>
    <button type="button" onClick={() => download(evidence)}>Export replay evidence</button>
    <p className="market-note">Includes hashes, model versions, market, timing and changed values.
      Forecast source text and account records stay here.</p>
  </>;
}
