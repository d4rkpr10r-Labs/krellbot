import { useEffect, useRef, useState } from "react";
import { practicePack, practiceRecording } from "./practiceRecording";
import { requestReplay } from "./replayClient";
import { ReplayReport, type ReplayResult } from "./ReplayReport";

export function PredictionPractice() {
  const [comparison, setComparison] = useState<{ baseline: ReplayResult; result: ReplayResult } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const request = useRef<AbortController | null>(null);
  useEffect(() => () => request.current?.abort(), []);

  async function compare() {
    if (request.current) return;
    const controller = new AbortController();
    request.current = controller;
    setBusy(true);
    setError("");
    try {
      const baseline = await requestReplay(practiceRecording, { pack: practicePack(45) }, controller.signal);
      if (controller.signal.aborted) return;
      const result = await requestReplay(practiceRecording, { pack: practicePack(50) }, controller.signal, baseline);
      if (!controller.signal.aborted) setComparison({ baseline, result });
    } catch {
      if (!controller.signal.aborted) setError("The example could not run. Reconnect to the local workstation and try again.");
    } finally {
      request.current = null;
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  return <details className="market-panel">
    <summary>Try an offline replay</summary>
    <p><strong>Fixture · Synthetic rain market</strong> · Both strategies use a 62% rain forecast and $10 each in simulated cash.
      Each can buy up to two YES contracts. The baseline waits for 45¢. The other allows 50¢.</p>
    <p className="market-note">This example uses five synthetic observations and Kalshi’s estimated fees.
      It needs no market feed and leaves your paper runs unchanged.</p>
    {comparison ? <>
      <p role="status">Move the slider to observation 3 to compare fills at 48¢. At observation 5, the fixture settles NO
        and each YES contract pays zero.</p>
      <ReplayReport {...comparison} />
    </> : <button type="button" disabled={busy} onClick={compare}>
      {busy ? "Replaying examples…" : "Compare example strategies"}
    </button>}
    {error && <p role="alert">{error}</p>}
  </details>;
}
