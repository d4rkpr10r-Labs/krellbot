import { useEffect, useRef, useState, type FormEvent } from "react";
import { getCsrf } from "../../session";
import { PROVIDERS, readJson, type Provider } from "./client";
import { PackRules, readPredictionPack, type PredictionPack } from "./PredictionPack";
import { ReplayReport, replayName, type ReplayResult } from "./ReplayReport";

const FORMAT = "krellbot.prediction-recording.v1";
const MAX_FILE_BYTES = 2 * 1024 * 1024;
type Observation = { captured_at_ms: number };
type Recording = {
  format: string;
  provider: Provider;
  market_id: string;
  source: string;
  observations: Observation[];
};

function recordingFrom(value: unknown): Recording {
  if (!value || typeof value !== "object") throw new Error("Choose a Krellbot market recording.");
  const r = value as Partial<Recording>;
  if (r.format !== FORMAT || !["kalshi", "polymarket"].includes(String(r.provider)) ||
      typeof r.market_id !== "string" || !r.market_id || typeof r.source !== "string" ||
      !Array.isArray(r.observations) || !r.observations.length || r.observations.length > 100 ||
      !r.observations.every((o) => Number.isSafeInteger(o?.captured_at_ms) && o.captured_at_ms >= 0 && o.captured_at_ms <= 253402300799999)) {
    throw new Error("Choose a Krellbot recording containing 1–100 observations.");
  }
  return r as Recording;
}
function timeLabel(at: number) {
  return new Date(at).toLocaleString();
}

function packMismatch(pack: PredictionPack, recording: Recording) {
  if (pack.market.provider !== recording.provider || pack.market.market_id !== recording.market_id) {
    return "The pack must match the recorded provider and market.";
  }
  const start = recording.observations[0].captured_at_ms;
  if (pack.forecast.as_of_ms > start || pack.forecast.expires_at_ms <= start) {
    return "Choose a forecast that was available and unexpired at the first observation.";
  }
  return "";
}

export function PredictionReplay({ provider, market_id, replayPack }: {
  provider: Provider; market_id: string; replayPack?: PredictionPack;
}) {
  const [recording, setRecording] = useState<Recording | null>(null);
  const [imported, setImported] = useState(false);
  const [result, setResult] = useState<ReplayResult | null>(null);
  const [baseline, setBaseline] = useState<ReplayResult | null>(null);
  const [usePack, setUsePack] = useState(false);
  const [pack, setPack] = useState<PredictionPack | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const request = useRef<AbortController | null>(null);
  const panel = useRef<HTMLDetailsElement>(null);
  useEffect(() => () => { request.current?.abort(); }, []);
  useEffect(() => {
    if (!replayPack || !panel.current) return;
    request.current?.abort();
    request.current = null;
    setBusy(false);
    setUsePack(true);
    setPack(replayPack);
    setResult(null);
    setError("");
    panel.current.open = true;
    panel.current.querySelector("summary")?.focus();
  }, [replayPack]);
  function changeRecording(next: Recording | null, fromFile: boolean) {
    setRecording(next); setImported(fromFile); setResult(null); setBaseline(null); setError("");
  }
  async function act(work: (signal: AbortSignal) => Promise<void>) {
    if (request.current) return;
    const ctl = new AbortController();
    request.current = ctl;
    setBusy(true);
    setError("");
    try { await work(ctl.signal); }
    catch (e) { if (!ctl.signal.aborted) setError(e instanceof Error ? e.message : "The recording could not be used."); }
    finally { if (!ctl.signal.aborted) { request.current = null; setBusy(false); } }
  }
  function capture() {
    void act(async signal => {
      const path = "/api/v1/markets/prediction/" + encodeURIComponent(market_id) +
        "/observation?" + new URLSearchParams({ provider });
      const next = recordingFrom(await readJson<unknown>(path, signal));
      const observations = [...(recording?.observations ?? []), ...next.observations];
      if (next.provider !== provider || next.market_id !== market_id || (recording && next.source !== recording.source))
        throw new Error("This observation belongs to another source or market.");
      if (observations.length > 100 || new Blob([JSON.stringify({...next, observations})]).size > MAX_FILE_BYTES - 2048)
        throw new Error("This recording is full. Export it before collecting more observations.");
      if (recording && next.observations[0].captured_at_ms <= recording.observations[recording.observations.length - 1].captured_at_ms)
        throw new Error("Wait for a newer observation.");
      if (!signal.aborted) changeRecording({...next, observations}, false);
    });
  }
  function load(file: File) {
    void act(async signal => {
      if (file.size > MAX_FILE_BYTES) throw new Error("The recording must be 2 MiB or smaller.");
      const contents = await file.text();
      let parsed: unknown;
      try { parsed = JSON.parse(contents); }
      catch { throw new Error("Choose a valid Krellbot JSON recording."); }
      const data = recordingFrom(parsed);
      if (!signal.aborted) changeRecording(data, true);
    });
  }
  function loadPack(file: File) {
    void act(async signal => {
      setPack(null);
      let next: PredictionPack;
      try { next = await readPredictionPack(file); }
      catch (e) { if (e instanceof SyntaxError) throw new Error("Choose a valid JSON strategy pack."); throw e; }
      if (!signal.aborted) setPack(next);
    });
  }
  function download() {
    if (!recording) return;
    const link = document.createElement("a");
    const url = URL.createObjectURL(new Blob([JSON.stringify(recording)], {type:"application/json"}));
    link.href = url;
    link.download = recording.provider + "-observations.json";
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  function run(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!recording || (usePack && (!pack || packMismatch(pack, recording)))) return;
    const fields = new FormData(event.currentTarget);
    const strategy: Record<string, string | number> = {};
    for (const [key, value] of fields) {
      strategy[key] = key.endsWith("_ms") ? new Date(String(value)).getTime() : String(value);
    }
    void act(async signal => {
      setResult(null);
      const payload = JSON.stringify({recording, strategy: usePack ? {pack} : strategy});
      if (new Blob([payload]).size > MAX_FILE_BYTES) {
        throw new Error("Use a smaller recording. The recording and strategy together must fit within 2 MiB.");
      }
      const response = await fetch("/api/v1/prediction-replay", {
        method: "POST", signal, credentials: "same-origin", redirect: "error",
        headers: {"Content-Type":"application/json","X-Krellbot-CSRF":getCsrf()},
        body: payload,
      });
      if (!response.ok) {
        const body = await response.json().catch(() => ({}));
        throw new Error(body?.error?.message ?? "Replay could not run. Check the recording and forecast.");
      }
      const body: ReplayResult = await response.json();
      if (baseline && (body.sha256 !== baseline.sha256 || body.events.length !== baseline.events.length)) {
        throw new Error("The recording changed. Clear the baseline before comparing.");
      }
      if (!signal.aborted) setResult(body);
    });
  }
  const count = recording?.observations.length ?? 0;
  const mismatch = usePack && pack && recording ? packMismatch(pack, recording) : "";
  return <details className="market-panel" ref={panel}><summary>Record and replay observations</summary>
    <p className="market-note">Capture at least two observations at different times, or import a recording up to 2 MiB. Replay uses a separate simulated balance.</p>
    {usePack && pack && count < 2 && <p role="status">Ready to replay {pack.id} · {PROVIDERS[pack.market.provider]} · {pack.market.market_id}</p>}
    <div className="market-controls market-recording">
      <button type="button" disabled={busy || imported || count >= 100} onClick={capture}>Capture observation</button>
      <label className="market-field">Import recording <input type="file" accept=".json,application/json" disabled={busy}
        onChange={e => { const file = e.currentTarget.files?.[0]; e.currentTarget.value = ""; if (file) load(file); }} /></label>
      {recording && <><button type="button" onClick={download} disabled={busy}>Export recording</button>
        <button type="button" disabled={busy} onClick={() => changeRecording(null, false)}>Clear recording</button></>}
    </div>
    {busy && <p role="status">Processing observations…</p>}
    {error && <p role="alert">{error}</p>}
    {recording && <p role="status">{imported ? "Imported file · declared source " : "Captured source "}{recording.source} · {PROVIDERS[recording.provider]} · {recording.market_id} · {count} observation{count===1?"":"s"} · {timeLabel(recording.observations[0].captured_at_ms)} – {timeLabel(recording.observations[count-1].captured_at_ms)}</p>}
    {count === 1 && <p className="market-note">{imported ? "Import a recording with at least two observations to run a replay." : "Capture a newer observation to unlock the replay form."}</p>}
    {baseline && <div className="market-heading">
      <p role="status">Baseline · {replayName(baseline)}. Replay another strategy on this recording to compare.</p>
      <button type="button" disabled={busy} onClick={() => setBaseline(null)}>Clear baseline</button>
    </div>}
    {count >= 2 && <form className="market-arm" onChange={() => { setResult(null); setError(""); }} onSubmit={run}>
      <label>Replay strategy
        <select value={usePack ? "pack" : "manual"} disabled={busy} onChange={e => setUsePack(e.target.value === "pack")}>
          <option value="manual">Enter a forecast</option>
          <option value="pack">Version 2 strategy pack</option>
        </select>
      </label>
      {usePack ? <>
        <label>Replay pack file<input type="file" accept=".json,application/json" disabled={busy}
          onChange={e => { const file = e.currentTarget.files?.[0]; e.currentTarget.value = ""; if (file) loadPack(file); }} /></label>
        {pack && <>
          <p>{pack.id} · {PROVIDERS[pack.market.provider]} · {pack.market.market_id} · YES estimate {pack.forecast.probability_yes} · Minimum edge {pack.minimum_edge}</p>
          <PackRules pack={pack} />
          {mismatch && <p role="alert">{mismatch}</p>}
        </>}
      </> : <><fieldset disabled={busy}><legend>Forecast for replay</legend>
        <p className="market-note">Use a forecast available by the first observation. Enter its observation and expiry in local time.</p>
        <label>YES probability <input name="probability_yes" type="number" min="0" max="1" step="0.000001" required /></label>
        <label>Forecast source <input name="source" maxLength={200} required /></label>
        <label>Forecast observed <input name="as_of_ms" type="datetime-local" step="1" required /></label>
        <label>Forecast expires <input name="expires_at_ms" type="datetime-local" step="1" required /></label>
      </fieldset>
      <fieldset disabled={busy}><legend>Replay limits</legend>
        <label>Paper capital <input name="capital" defaultValue="100" type="number" min="0.000001" max="1000000" step="0.000001" required /></label>
        <label>Maximum contracts <input name="quantity" defaultValue="1" type="number" min="0.01" max="1000000" step="0.01" required /></label>
        <label>Minimum edge per contract <input name="minimum_edge" defaultValue="0.02" type="number" min="0" max="0.999999" step="0.000001" required /></label>
      </fieldset></>}
      <button disabled={busy || (usePack && (!pack || !!mismatch))} type="submit">Replay recording</button>
    </form>}
    {result && <ReplayReport result={result} baseline={baseline}
      pin={() => { setBaseline(result); setResult(null); panel.current?.querySelector("select")?.focus(); }} />}
  </details>;
}
