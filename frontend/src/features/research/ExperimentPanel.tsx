import { useRef, useState } from "react";
import { getCsrf } from "../../session";
import "./ExperimentPanel.css";

type Draft = {
  status: "draft"; kind: "spot" | "event_contract"; count: number; embedded: boolean;
  input_sha256: string; pack_sha256: string; sequence_sha256: string; ledger_sha256: string;
};
type Opened = { draft: Draft; document: string; created: boolean };
type Difference = { index: number | null; reason: string; expected: unknown; actual: unknown };

const digest = (value: unknown) => typeof value === "string" && /^[a-f0-9]{64}$/.test(value);
const count = (n: number) => Number.isSafeInteger(n) && n >= 0;
function valid(draft: Draft) {
  return draft?.status === "draft" && ["spot", "event_contract"].includes(draft.kind) &&
    typeof draft.embedded === "boolean" && count(draft.count) && draft.count > 0 &&
    [draft.input_sha256, draft.pack_sha256, draft.sequence_sha256, draft.ledger_sha256].every(digest);
}

function read(file?: File, csv = false) {
  return new Promise<string>((resolve, reject) => {
    if (!file || !file.size || file.size > 64 * 1024 * 1024) return reject();
    const reader = new FileReader();
    reader.onerror = reject;
    reader.onload = () => {
      try { resolve(new TextDecoder("utf-8", {fatal:true, ignoreBOM:csv}).decode(reader.result as ArrayBuffer)); }
      catch { reject(); }
    };
    reader.readAsArrayBuffer(file);
  });
}

function download(raw: string) {
  const url = URL.createObjectURL(new Blob([raw], { type: "application/json" }));
  const link = document.createElement("a");
  link.download = "krellbot-experiment.json";
  link.href = url;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function ExperimentPanel() {
  const [opened, setOpened] = useState<Opened>();
  const [mode, setMode] = useState("sample");
  const [format, setFormat] = useState("json");
  const [venue, setVenue] = useState("");
  const [symbol, setSymbol] = useState("");
  const [attachmentId, setAttachmentId] = useState(0);
  const inspected = opened && !opened.created;
  const csv = mode === "spot" && format === "csv";
  const pack = useRef<HTMLInputElement>(null);
  const data = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File>();
  const [cash, setCash] = useState("10000");
  const [fees, setFees] = useState("40");
  const [slip, setSlip] = useState("5");
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  const [diff, setDiff] = useState<Difference>();

  function reset() {
    setNote(""); setError(""); setDiff(undefined);
  }

  function inputChanged() {
    reset();
    if (opened?.created) setOpened(undefined);
  }

  function changeSource(source: string) {
    setMode(source);
    setFormat("json");
    setVenue("");
    setSymbol("");
    setAttachmentId(id => id + 1);
    setOpened(undefined);
    reset();
  }

  async function run(action: "export" | "inspect" | "verify" | "diagnose") {
    if (busy) return;
    setBusy(true);
    reset();
    const creating = action === "export";
    if (creating || action === "inspect") setOpened(undefined);
    try {
      const pair = async () => {
        if (csv && (!venue || !symbol)) throw new Error();
        return {
          pack:await read(pack.current?.files?.[0]),
          data:await read(data.current?.files?.[0], csv),
          ...(csv ? {csv_market:{venue, pair:symbol}} : {}),
        };
      };
      const document = action === "inspect" ? await read(file) : opened?.document;
      const payload = creating
        ? mode === "sample" ? {sample:true} : {...await pair(), ...(mode === "spot"
          ? {starting_cash:cash, costs:{fill_model:"next_open", fee_model:"spot-taker-bps-v1",
              fee_bps:Number(fees), slippage_bps:Number(slip), slippage_mult:"1"}}
          : {execution:null})}
        : {document, ...(action === "inspect" || opened?.draft.embedded ? {} : await pair())};
      if (creating && mode === "spot" && (!/^\d+$/.test(fees) || !/^\d+$/.test(slip))) throw new Error();
      const response = await fetch("/api/v1/experiments/" + action, {
        method:"POST", credentials:"same-origin", redirect:"error", cache:"no-store",
        headers:{"Content-Type":"application/json", "X-Krellbot-CSRF":getCsrf()}, body:JSON.stringify(payload),
      });
      const result = await response.json();
      if (!response.ok) {
        if (result.code === "holdout_refused") return setError("The receiving workstation’s holdout blocks this check.");
        if (result.code === "busy") return setError("Another experiment is running. Try again after it finishes.");
        throw new Error();
      }
      if (creating || action === "inspect") {
        const draft = creating ? result.draft : result;
        const raw = creating ? result.document : document;
        if (!valid(draft) || typeof raw !== "string" || !raw) throw new Error();
        if (!creating) changeSource(draft.embedded ? "sample" : draft.kind === "spot" ? "spot" : "event");
        setOpened({draft, document:raw, created:creating});
      } else if (action === "verify") {
        if (result.status === "verified" && result.count === opened?.draft.count &&
            result.sequence_sha256 === opened?.draft.sequence_sha256 && result.ledger_sha256 === opened?.draft.ledger_sha256) {
          setNote(`Verified ${result.count} steps and final ledger on this workstation.`);
        } else if (result.status === "mismatch" && typeof result.reason === "string" &&
            (result.index === null || (count(result.index) && result.index < (opened?.draft.count ?? 0)))) {
          setDiff(result);
        } else throw new Error();
      } else {
        const checks = [result.future, result.truncation, result.before_correction];
        if (!checks.every(c => count(c?.compared) && c.compared > 0 && count(c.changed_decisions) &&
          count(c.changed_indicators)) || !["unknown","stable","sensitive"].includes(result.warmup?.state) ||
          !count(result.after_correction?.changed_decisions) || result.original_sha256 !== opened?.draft.input_sha256)
          throw new Error();
        const leak = checks.some(c => c.changed_decisions || c.changed_indicators);
        if (result.causality !== (leak ? "violation" : "no_violation_observed")) throw new Error();
        setNote((leak ? "Earlier values changed. Possible future read." : "No earlier changes in these tests.") +
          ` Warm-up sensitivity is ${result.warmup.state}. The synthetic correction changed ${result.after_correction.changed_decisions} decisions from that bar onward.`);
      }
    } catch {
      setError("Unverifiable. Check file formats, market, original input hashes and model settings.");
    } finally { setBusy(false); }
  }

  return <details className="kbot-research__disclosure kbot-experiment">
    <summary>Portable experiments</summary>
    <p>Reproduce decisions, fills, fees and settlement locally. Opening a file only inspects a draft.</p>
    <fieldset disabled={busy}>
      <legend>Create or inspect</legend>
      <label>Experiment source<select value={mode} onChange={e=>changeSource(e.target.value)}>
        <option value="sample">Synthetic rehearsal · 50 hourly bars</option>
        <option value="spot">Spot strategy · next open</option>
        <option value="event">Prediction pack · recorded fees and visible depth</option>
      </select></label>
      {mode === "spot" && !inspected && <div className="experiment-row">
        <label>Starting cash<input value={cash} onChange={e=>{inputChanged();setCash(e.target.value);}}/></label>
        <label>Fee (bps)<input value={fees} onChange={e=>{inputChanged();setFees(e.target.value);}}/></label>
        <label>Slippage (bps)<input value={slip} onChange={e=>{inputChanged();setSlip(e.target.value);}}/></label>
      </div>}
      {(mode !== "sample" || (opened && !opened.draft.embedded)) && <>
        {mode === "spot" && <div className="experiment-row">
          <label>Spot data format<select value={format} onChange={e=>{inputChanged();setFormat(e.target.value);}}>
            <option value="json">krellbot.candles.v1 JSON</option>
            <option value="csv">Research CSV</option>
          </select></label>
          {csv && <>
            <label>CSV venue<input value={venue} placeholder="kraken" onChange={e=>{inputChanged();setVenue(e.target.value);}}/></label>
            <label>CSV pair<input value={symbol} placeholder="SUIUSD" onChange={e=>{inputChanged();setSymbol(e.target.value);}}/></label>
          </>}
        </div>}
        {csv
          ? <p>Use all bars in the file at the pack’s timeframe. Enter the exact market from the pack.
            The input hash covers the candles and market. The CSV stays local.
            Use the header <code>ts_ms,open,high,low,close,volume</code> with complete intervals.</p>
          : <p>Attach the original JSON pack and the matching candle data or prediction recording.</p>}
        <div className="experiment-row" key={attachmentId}>
          <label>Original pack<input type="file" accept=".json" ref={pack} onChange={inputChanged}/></label>
          <label>Original data<input key={format} type="file" accept={csv ? ".csv" : ".json"} ref={data} onChange={inputChanged}/></label>
        </div>
      </>}
      {inspected
        ? <button type="button" onClick={()=>changeSource(mode)}>Close draft</button>
        : <button type="button" onClick={()=>run("export")}>Create experiment</button>}
      <div className="experiment-row">
        <label>Experiment file<input type="file" accept=".json" onChange={e=>{reset();setOpened(undefined);setFile(e.target.files?.[0]);}}/></label>
        <button type="button" disabled={!file} onClick={()=>run("inspect")}>Inspect draft</button>
      </div>
      {opened && <>
        <h3>Draft · {opened.draft.count} steps</h3>
        <p>{opened.draft.embedded ? "Synthetic rehearsal included." : "Original pack and data required."}
          {" "}This file shares timestamps, actions, balances, fees and hashes.</p>
        <div>Pack SHA-256 <code>{opened.draft.pack_sha256}</code></div>
        <div>Input SHA-256 <code>{opened.draft.input_sha256}</code></div>
        <div className="experiment-row">
          {opened.created && <button type="button" onClick={()=>download(opened.document)}>Download experiment</button>}
          <button type="button" onClick={()=>run("verify")}>Verify experiment</button>
          {opened.draft.kind === "spot" && opened.draft.count >= 3 &&
            <button type="button" onClick={()=>run("diagnose")}>Check for future reads</button>}
        </div>
      </>}
    </fieldset>
    {(busy || note) && <p role="status">{busy ? "Checking local evidence…" : note}</p>}
    {error && <p role="alert">{error}</p>}
    {diff && <div role="alert">
      <p>{diff.index === null ? "Experiment mismatch" : `First difference at step ${diff.index + 1}`} · {diff.reason}</p>
      {diff.index !== null && <div className="experiment-row">
        <div>Draft<pre>{JSON.stringify(diff.expected,null,2)}</pre></div>
        <div>Local run<pre>{JSON.stringify(diff.actual,null,2)}</pre></div>
      </div>}
    </div>}
  </details>;
}
