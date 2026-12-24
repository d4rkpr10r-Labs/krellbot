import { useEffect, useRef, useState } from "react";
import { plainTime } from "../../components/format/timeFormat";
import { readJson } from "../markets/client";
import type { PaperRun } from "./client";
import { SpotIntrabar } from "./SpotIntrabar";
import { SpotSensitivity } from "./SpotSensitivity";

type Outcome = {
  schema_version: string;
  status: string;
  venue: string;
  pair: string;
  pack_id: string;
  stop_model: { id: string; assumptions: string };
  first_stop: { index: number; bar_ts: number; trigger: string; price: string } | null;
  stop_count: number;
  raise_count: number;
  bar_count: number;
  pnl: string;
  unavailable?: { message: string };
  pack_sha256: string;
  data_manifest_sha256: string;
  scenario_sha256: string;
  ordered_decision_sha256: string;
  cash_sha256: string;
};

export function SpotStopVariant({ run }: { run: PaperRun }) {
  const [model, setModel] = useState("static_v1");
  const [result, setResult] = useState<Outcome | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const active = useRef<AbortController | null>(null);
  useEffect(() => () => active.current?.abort(), []);

  async function replay() {
    const controller = new AbortController();
    active.current?.abort();
    active.current = controller;
    setBusy(true);
    setError("");
    setResult(null);
    const query = new URLSearchParams({ venue: run.venue, pair: run.pair, stop_model: model });
    try {
      const data = await readJson<Outcome>("/api/v1/paper/stop-variant?" + query, controller.signal);
      if (controller.signal.aborted) return;
      if (data.status === "unavailable") {
        setError(data.unavailable?.message || "Stop replay unavailable.");
      } else if (
        data.schema_version !== "1" ||
        data.status !== "simulated" ||
        data.venue !== run.venue ||
        data.pair !== run.pair ||
        data.pack_id !== run.pack_id ||
        data.stop_model?.id !== model
      ) {
        setError("The selected run could not be verified. Refresh runs and try again.");
      } else setResult(data);
    } catch {
      if (!controller.signal.aborted) setError("Stop replay unavailable. Refresh runs and try again.");
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  const first = result?.first_stop;
  return (
    <details className="kbot-paper-runs__export-details">
      <summary>Replay a stop rule</summary>
      <p>
        Simulate the active pack on its recorded bars. The run stays unchanged. Signals fill at the next open.
        Executable size unknown.
      </p>
      <label>
        Stop model{" "}
        <select
          value={model}
          disabled={busy}
          onChange={(event) => {
            setModel(event.target.value);
            setError("");
            setResult(null);
          }}
        >
          <option value="static_v1">Static v1 · keep the entry stop</option>
          <option value="ratcheted_v1">Ratcheted v1 · raise on continuing entries</option>
        </select>
      </label>{" "}
      <button type="button" className="kbot-paper-runs__action" disabled={busy} onClick={replay}>
        {busy ? "Replaying…" : "Run stop replay"}
      </button>
      <SpotSensitivity key={model} run={run} model={model} />
      {error && <p role="alert">{error}</p>}
      {result && (
        <div role="status">
          <p>{result.stop_model.assumptions}</p>
          <p>
            {result.bar_count} bars · Stops raised {result.raise_count} · Stops filled {result.stop_count} ·
            Simulated P&amp;L {result.pnl} in quote currency.
          </p>
          {first && (
            <p>
              First stop at index {first.index} (counting from zero) · {plainTime(first.bar_ts).text} ·
              Trigger {first.trigger} · Fill {first.price}
            </p>
          )}
          <details className="kbot-paper-runs__export-details">
            <summary>Reproduction hashes</summary>
            <p>
              Pack <code>{result.pack_sha256}</code>
            </p>
            <p>
              Candle data <code>{result.data_manifest_sha256}</code>
            </p>
            <p>
              Scenario <code>{result.scenario_sha256}</code>
            </p>
            <p>
              Ordered decisions <code>{result.ordered_decision_sha256}</code>
            </p>
            <p>
              Final ledger <code>{result.cash_sha256}</code>
            </p>
          </details>
        </div>
      )}
      {result && <SpotIntrabar key={result.scenario_sha256} replay={result} />}
    </details>
  );
}
