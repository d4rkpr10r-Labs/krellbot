import { RecordingPreview, inspect, type Preview } from "./RecordingPreview";
import { RecordingCoverage } from "./PriceWindow";
import { useEffect, useLayoutEffect, useRef, useState, type FormEvent } from "react";
import { MAX_IMPORT_BYTES, replayRequest } from "./replayRequest";
import { PROVIDERS, readJson, type Provider } from "./client";

import { EventDifference } from "./EventDifference";
import { ReplayHashes, VariantFields, type ReplayEvidence } from "./ReplayEvidence";
import { PackFacts, PackRules, readPredictionPack, type PredictionPack } from "./PredictionPack";
import { ReplayReport, replayName, type ReplayResult as StrategyReport } from "./ReplayReport";
import { WatchRecording } from "./WatchRecording";

const FORMAT = "krellbot.prediction-recording.v1";
const MAX_FILE_BYTES = 2 * 1024 * 1024;
const PAGE = 100;
const COUNT = new Intl.NumberFormat("en-US");
type Observation = { captured_at_ms: number };
type Recording = {
  format: string;
  provider: Provider;
  market_id: string;
  source: string;
  observations: Observation[];
};
type ReplayResult = {
  reference?: string;
  evidence?: ReplayEvidence;
  source: string; provider: Provider; market_id: string;
  label: string; observation_count: number; first_ms: number; last_ms: number;
  sha256: string; strategy_sha256: string; fill_model: string; fee_model: string; gaps_over_60s: number; pending_at_end: boolean;
  account: { cash: string; fees: string; realized_pnl: string };
  recorded_fee_model?: string | null; fee_input?: string;
  events: { at_ms: number; status: string; reason: string; order?: { filled: string } }[];
};

function recordingFrom(value: unknown): Recording {
  if (!value || typeof value !== "object") throw new Error("Choose a Krellbot market recording.");
  const r = value as Partial<Recording>;
  if (r.format !== FORMAT || !["kalshi", "polymarket"].includes(String(r.provider)) ||
      typeof r.market_id !== "string" || !r.market_id || typeof r.source !== "string" ||
      !Array.isArray(r.observations) || !r.observations.length || r.observations.length > 10000 ||
      !r.observations.every((o) => Number.isSafeInteger(o?.captured_at_ms) && o.captured_at_ms >= 0 && o.captured_at_ms <= 253402300799999)) {
    throw new Error("Choose a Krellbot recording containing 1–10,000 observations.");
  }
  return r as Recording;
}
function timeLabel(at: number) {
  return new Date(at).toLocaleString();
}

type SavedPack = { pack: PredictionPack; pack_revision: string };

function draftError(pack: PredictionPack, recording: Recording | null) {
  if (!recording) return "";
  if (pack.market.provider !== recording.provider || pack.market.market_id !== recording.market_id)
    return "The pack must match the recorded provider and market.";
  const first = recording.observations[0].captured_at_ms;
  if (pack.forecast.as_of_ms > first || pack.forecast.expires_at_ms <= first)
    return "Choose a forecast that was available and unexpired at the first observation.";
  return "";
}

function detailed(result: ReplayResult | null): result is ReplayResult & StrategyReport {
  return Boolean(result && typeof result.account.cash === "string" && "net_pnl" in result &&
    result.events.length && result.events.every(event => "quotes" in event));
}

export function PredictionReplay({ provider, market_id, saved, replayPack }: {
  provider: Provider; market_id: string; saved?: SavedPack; replayPack?: PredictionPack;
}) {
  const [changes, setChanges] = useState<Record<string, string> | null>(null);
  const [execution, setExecution] = useState<{ahead:string; latency:string} | null>(null);
  const variant = !!changes && Object.keys(changes).length > 0;
  const panel = useRef<HTMLDetailsElement>(null);
  const request = useRef<AbortController | null>(null);
  const [usePack, setUsePack] = useState(Boolean(replayPack));
  const [pack, setPack] = useState<PredictionPack | null>(replayPack ?? null);
  const [baseline, setBaseline] = useState<StrategyReport | null>(null);
  useEffect(() => {
    if (!replayPack || saved) return;
    request.current?.abort();
    request.current = null;
    setBusy(false);
    setError("");
    setUsePack(true);
    setPack(replayPack);
    setResult(null);
    if (panel.current) {
      panel.current.open = true;
      panel.current.querySelector("summary")?.focus();
    }
  }, [replayPack, saved]);
  const [recording, setRecording] = useState<Recording | null>(null);
  const [imported, setImported] = useState<string | File | null>(null);
  const large = imported instanceof File;
  const [preview, setPreview] = useState<Preview | null>(null);
  const [start, setStart] = useState(0);
  const [expected, setExpected] = useState("");
  const [result, setResult] = useState<ReplayResult | null>(null);
  const [remember, setRemember] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const range = useRef<HTMLSpanElement>(null);
  const previewButton = useRef<HTMLButtonElement>(null);
  const summary = useRef<HTMLElement>(null);
  const reveal = useRef(false);
  // Whether the page filled in `expected` itself, from a watched recording.
  const filled = useRef(false);
  useEffect(() => () => { request.current?.abort(); }, []);
  // A layout effect, so focus is on the checked summary in the commit that shows it.
  useLayoutEffect(() => {
    if (!reveal.current || !summary.current) return;
    reveal.current = false;
    summary.current.focus();
  });
  function turn(to: number) {
    setStart(to);
    // As in the market list, focus moves to the new page. A pressed button can become disabled.
    range.current?.focus();
  }
  async function act(work: (signal: AbortSignal) => Promise<void>) {
    if (request.current) return;
    const ctl = new AbortController();
    request.current = ctl;
    setBusy(true);
    setError("");
    try { await work(ctl.signal); }
    catch (e) { if (!ctl.signal.aborted) setError(e instanceof Error ? e.message : "The recording could not be used."); }
    finally {
      if (request.current === ctl) { request.current = null; setBusy(false); }
    }
  }
  function capture() {
    setRemember(false);
    setBaseline(null);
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
      if (!signal.aborted) { setRecording({...next, observations}); setResult(null); }
    });
  }
  // A digest the page filled in belongs to the watched recording another file replaces. One the person typed stays.
  function forget() {
    if (filled.current) setExpected("");
    filled.current = false;
  }
  function load(file: File) {
    setRemember(false);
    setBaseline(null);
    // A large file is not read here, so nothing is busy and its replay can start at once.
    if (!request.current && file.size > MAX_FILE_BYTES - 65536 && file.size <= MAX_IMPORT_BYTES) {
      forget();
      setError("");
      setRecording(null);
      setImported(file);
      setPreview(null);
      setResult(null);
      return;
    }
    void act(async signal => {
      // Another file replaces the last one and its check, even if it cannot be used.
      forget();
      setPreview(null);
      setResult(null);
      if (imported !== null) {
        setImported(null);
        setRecording(null);
      }
      if (file.size > MAX_IMPORT_BYTES) throw new Error("Choose a smaller recording. The request limit is 256 MiB including settings.");
      let contents: string;
      let parsed: unknown;
      try {
        // Strict UTF-8, as the workstation reads a large file, so the text sent is the file's own bytes.
        contents = typeof file.arrayBuffer === "function"
          ? new TextDecoder("utf-8", {fatal: true}).decode(await file.arrayBuffer())
          : await file.text();
        parsed = JSON.parse(contents);
      }
      catch { throw new Error("Choose a valid Krellbot JSON recording."); }
      const data = recordingFrom(parsed);
      if (saved && (data.provider !== provider || data.market_id !== market_id))
        throw new Error("The recording does not match the saved pack market.");
      if (!signal.aborted) {
        setRecording(data);
        // Preserve the submitted JSON so the server can reject duplicate properties.
        setImported(contents);
        setResult(null);
      }
    });
  }
  function loadPack(file: File) {
    void act(async signal => {
      setPack(null);
      setResult(null);
      const next = await readPredictionPack(file);
      if (!signal.aborted) setPack(next);
    });
  }
  function checkFile() {
    const file = imported;
    if (!file) return;
    void act(async signal => {
      setPreview(null);
      setResult(null);
      const data = await inspect(file, signal, saved?.pack.market);
      if (signal.aborted) return;
      // The pressed button is disabled during the check. Focus left with it, or still on it, moves to the summary.
      const at = document.activeElement;
      reveal.current = at === null || at === document.body || at === previewButton.current;
      setPreview(data);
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
    if (!saved && usePack && (!pack || draftError(pack, recording))) return;
    const fields = new FormData(event.currentTarget);
    setRemember(false);
    const strategy: Record<string, string | number> = {};
    for (const [key, value] of fields) {
      strategy[key] = key.endsWith("_ms") ? new Date(String(value)).getTime() : String(value);
    }
    void act(async signal => {
      setResult(null);
      const chosenPack = saved?.pack ?? (usePack ? pack : null);
      if (execution && chosenPack && (chosenPack.risk.take_profit || chosenPack.risk.stop_loss))
        throw new Error("Queue and latency replay does not model bid-triggered exits.");
      // A checked file replays only with the digest it was checked with, so a file changed since is refused.
      if (preview && expected && expected !== preview.sha256)
        throw new Error("Recording SHA-256 does not match. Check the selected file.");
      const digest = expected || preview?.sha256;
      const extended = pack && (pack.entry || ["sizing", "category_capital", "daily_loss", "stop_loss", "take_profit"]
        .some(key => Object.hasOwn(pack.risk, key)));
      const draft = extended ? {pack} : {pack, draft: true};
      const payload = JSON.stringify({
        strategy: saved ? (variant ? {...saved, changes} : saved) : usePack ? draft : strategy,
        ...(digest && {recording_sha256: digest}),
        ...(execution && {execution: {queue_ahead:execution.ahead, latency_ms:Number(execution.latency)}}),
      });
      setStart(0);
      const response = await replayRequest(imported ?? JSON.stringify(recording), payload, signal, remember);
      // A long import answers 200 before it ends, so a refusal can also arrive in a 200 body.
      const body = await response.json().catch(() => null);
      if (!response.ok || !body || body.error)
        throw new Error(body?.error?.message ?? "Replay could not run. Check the recording and forecast.");
      if (remember && !/^[a-f0-9]{64}$/.test(body.reference ?? "")) throw new Error("Local save unverified.");
      if (!signal.aborted) setResult(body as ReplayResult);
    });
  }
  const count = recording?.observations.length ?? preview?.observation_count ?? 0;
  const mismatch = usePack && pack ? draftError(pack, recording) : "";
  const chosenPack = saved?.pack ?? (usePack ? pack : null);
  const hasExits = Boolean(chosenPack?.risk.take_profit || chosenPack?.risk.stop_loss);
  useEffect(() => { if (hasExits) setExecution(null); }, [hasExits]);
  const sameBaseline = detailed(result) && baseline?.sha256 === result.sha256 &&
    baseline.events.length === result.events.length &&
    baseline.events.every((event, index) => event.at_ms === result.events[index].at_ms) ? baseline : null;
  const content = <>
    {saved && <>
      <p className="market-note">{variant ? "Using a variant of the saved pack." : "Using the exact saved pack."} The smallest
        capital or loss limit bounds this simulation. The forecast must have been current at the first observation.</p>
      <PackFacts pack={saved.pack} />
      <p>Saved pack SHA-256 <code>{saved.pack_revision}</code></p>
    </>}
    <p className="market-note">Capture at least two observations at different times, or import up to 10,000 observations. The request limit is 256 MiB including settings. Replay uses a separate simulated balance.</p>
    {saved && !busy && !recording && !imported &&
      <WatchRecording key={provider + ":" + market_id} provider={provider} market_id={market_id}
        onUse={(file, meta) => {
          // Shown only while nothing else runs: other work unmounts it, which stops its download before this call.
          // The received bytes carry the reviewed digest, so the replay checks that digest again. Focus moves to the
          // checked summary, as after a file preview.
          reveal.current = true;
          filled.current = true;
          setError(""); setImported(file); setPreview(meta); setExpected(meta.sha256); setResult(null);
        }} />}
    <div className="market-controls market-recording">
      <button type="button" disabled={busy || imported !== null || count >= 100} onClick={capture}>Capture observation</button>
      <label className="market-field">Import recording <input type="file" accept=".json,application/json" disabled={busy}
        onChange={e => { const file = e.currentTarget.files?.[0]; e.currentTarget.value = ""; if (file) load(file); }} /></label>
      {imported && <button type="button" ref={previewButton} disabled={busy} onClick={checkFile}>Preview recording</button>}
      {(recording || large) && <>{!imported && <button type="button" onClick={download} disabled={busy}>Export recording</button>}
        <button type="button" disabled={busy} onClick={() => { setRemember(false); setRecording(null); setResult(null); setImported(null); setPreview(null); setExpected(""); setError(""); setBaseline(null); }}>Clear recording</button></>}
    </div>
    {usePack && pack && count < 2 && <p role="status">Ready to replay {pack.id} · {PROVIDERS[pack.market.provider]} · {pack.market.market_id}</p>}
    {baseline && <div className="market-heading">
      <p role="status">Baseline · {replayName(baseline)}. Replay another strategy on this recording to compare.</p>
      <button type="button" disabled={busy} onClick={() => setBaseline(null)}>Clear baseline</button>
    </div>}
    {busy && <p role="status">Processing observations…</p>}
    {error && <p role="alert">{error}</p>}
    {recording && <p role="status">{imported ? "Imported file · declared source " : "Captured source "}{recording.source} · {PROVIDERS[recording.provider]} · {recording.market_id} · {count} observation{count===1?"":"s"} · {timeLabel(recording.observations[0].captured_at_ms)} – {timeLabel(recording.observations[count-1].captured_at_ms)}</p>}
    {!preview && recording && typeof imported === "string" && <RecordingCoverage raw={imported} frames={recording.observations} />}
    {preview && <RecordingPreview ref={summary} data={preview} />}
    {count === 1 && <p className="market-note">{imported ? "Import a recording with at least two observations to run a replay." : "Capture a newer observation to unlock the replay form."}</p>}
    {large && <p role="status">{imported.name} · {(imported.size/1024/1024).toFixed(2)} MiB · {result
      ? result.source + " · " + PROVIDERS[result.provider] + " · " + result.market_id
      : "The market and recording are checked during replay. 10,000 observations can take about half an hour. Keep this page open until the replay ends."}</p>}
    {(count >= 2 || (large && !preview)) && <form className="market-arm" onChange={e => {
      setResult(null);
      if (!(e.target instanceof HTMLInputElement && e.target.dataset.retain)) setRemember(false);
    }} onSubmit={run}>
      <label>Expected recording SHA-256 (optional)
        <input value={expected} onChange={event => { filled.current = false; setExpected(event.target.value.trim().toLowerCase()); }}
          disabled={busy} autoComplete="off" maxLength={64} pattern="[0-9a-f]{64}" />
      </label>
      <p className="market-note">Paste the recording hash from earlier evidence to detect changes.
        Without it, prior contents are unknown. Polymarket recordings need condition and outcome token IDs.</p>
      {saved && <fieldset disabled={busy}><legend>Scenario</legend>
        <VariantFields pack={saved.pack} changes={changes} setChanges={setChanges} />
      </fieldset>}
      {!saved && <label>Replay strategy
        <select value={usePack ? "pack" : "manual"} disabled={busy} onChange={e => setUsePack(e.target.value === "pack")}>
          <option value="manual">Enter a forecast</option>
          <option value="pack">Version 2 strategy pack</option>
        </select>
      </label>}
      {!saved && usePack && <>
        <label>Replay pack file<input type="file" accept=".json,application/json" disabled={busy}
          onChange={e => { const file = e.currentTarget.files?.[0]; e.currentTarget.value = ""; if (file) loadPack(file); }} /></label>
        {pack && <>
          <p>{pack.id} · {PROVIDERS[pack.market.provider]} · {pack.market.market_id} · YES estimate {pack.forecast.probability_yes} · Minimum edge {pack.minimum_edge}</p>
          <PackRules pack={pack} />
          {mismatch && <p role="alert">{mismatch}</p>}
        </>}
      </>}
      {!saved && !usePack && <>
      <fieldset disabled={busy}><legend>Forecast for replay</legend>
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
      </fieldset>
      </>}
      <fieldset disabled={busy}><legend>Execution assumptions</legend>
        <label className="market-replay-variant"><input type="checkbox" checked={!!execution}
          disabled={hasExits}
          onChange={e => setExecution(e.target.checked ? {ahead:"0", latency:"0"} : null)} /> Simulate queue and latency</label>
        {hasExits && <p className="market-note">Queue and latency replay does not model bid-triggered exits.</p>}
        {execution && !hasExits && <>
          <p className="market-note">Competing orders take the selected number of contracts from the best
            prices. A delayed order can take only depth shown by both the first later book and the book it
            arrives at. An order the default replay fills can still be refused. A decision never gets more
            contracts or better prices than in the default replay. This holds for each decision, not the whole
            run. A missed entry can lead to a cheaper later fill, and filling less can end with more cash. The
            real queue position and latency are unknown.</p>
          <label>Contracts ahead<input inputMode="decimal" required maxLength={10}
            pattern="(0|[1-9][0-9]{0,5})([.][0-9]{1,2})?|1000000([.]0{1,2})?" value={execution.ahead}
            onChange={e => setExecution({...execution, ahead:e.target.value})} /></label>
          <label>Order latency (ms)<input type="number" required min="0" max="60000" step="1" value={execution.latency}
            onChange={e => setExecution({...execution, latency:e.target.value})} /></label>
        </>}
      </fieldset>
      <label className="market-replay-variant"><input type="checkbox" data-retain="yes" checked={remember} onChange={e => setRemember(e.target.checked)} disabled={busy} />
        Keep this replay in local history</label>
      <p className="market-note">Saves a private copy of the recording and strategy, including the forecast source, on this workstation.</p>
      <button disabled={busy || (!saved && usePack && (!pack || Boolean(mismatch)))} type="submit">{variant ? "Replay variant" : "Replay recording"}</button>
    </form>}
    {result?.reference && <p role="status">Saved in Replay history · Replay {result.reference.slice(0,12)}</p>}
    {detailed(result) && <ReplayReport result={result} baseline={sameBaseline}
      pin={() => { setBaseline(result); setResult(null); panel.current?.querySelector("select")?.focus(); }} />}
    {result && !detailed(result) && <section className="market-result" aria-label="Replay result"><h3>{result.label}</h3>
      <p>{result.observation_count} observations · {result.gaps_over_60s} gaps over 60 seconds. Fills use up to 50 recorded levels per side. Queue position and depth between observations are unknown.</p>
      <dl className="market-facts market-balance">
        <div><dt>Ending cash</dt><dd>{result.account.cash}</dd></div>
        <div><dt>Estimated fees</dt><dd>{result.account.fees}</dd></div>
        <div><dt>Realized P&amp;L</dt><dd>{result.account.realized_pnl}</dd></div>
      </dl>
      {result.fee_input === "legacy_no_waiver" && <p className="market-caution">
        No fee version was recorded. Replay assumes no waiver using {result.fee_model}.</p>}
      {result.fee_input === "recorded" && <p>Recorded fee model · {result.recorded_fee_model}</p>}
      {result.fee_input === "missing" && <p>Fee model unknown. No schedule was recorded.</p>}
      {result.pending_at_end && <p>An entry was waiting for a newer book when the recording ended.</p>}
      {result.events.length > PAGE && <div className="market-controls market-pagination">
        <button type="button" disabled={start === 0} onClick={() => turn(start - PAGE)}>Previous decisions</button>
        <span ref={range} tabIndex={-1}>Decisions {COUNT.format(start + 1)}–{COUNT.format(Math.min(start + PAGE, result.events.length))} of {COUNT.format(result.events.length)}</span>
        <button type="button" disabled={start + PAGE >= result.events.length} onClick={() => turn(start + PAGE)}>Next decisions</button>
      </div>}
      <ol className="market-events" start={start + 1}>{result.events.slice(start, start + PAGE).map(e => <li key={e.at_ms}>{timeLabel(e.at_ms)} · {e.status.replaceAll("_", " ")} · {e.reason.replaceAll("_"," ")}{e.order && " · filled " + e.order.filled}</li>)}</ol>
      <p>{result.fill_model} · {result.fee_model}</p>
      <ReplayHashes evidence={result.evidence} compare={evidence =>
        saved && evidence.pack_sha256 === saved.pack_revision && (recording || large) &&
          <EventDifference key={evidence.scenario_sha256} evidence={evidence} recording={imported ?? JSON.stringify(recording)}
            strategy={variant ? {...saved, changes} : saved} />} />
    </section>}
  </>;
  return saved ? content : <details className="market-panel" ref={panel}><summary>Record and replay observations</summary>{content}</details>;
}
