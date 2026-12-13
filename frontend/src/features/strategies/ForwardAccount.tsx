import { useState, type ReactNode } from "react";
import { SpotSummary } from "../paper/RunSummary";
import { getCsrf } from "../../session";
import type { Kind, Result } from "./GridReplay";
import { StartingFields } from "./StartingFields";
import { inputShape } from "./startingInput";
import { ObservationFields } from "./ObservationFields";
import { validInput, type NextInput } from "./observationInput";
import { isMargin } from "./MarginSummary";

type Account = {
  next_input?: NextInput | null;
  revision_id: string; receipt: string; next_close_ms: number; blocked: boolean;
  status: "active" | "closing" | "closed"; result: Result;
};
const button = "kbot-strategy-editor__action";
const hash = (value: unknown) => typeof value === "string" && /^[a-f0-9]{64}$/.test(value);
const amount = (value: unknown) => typeof value === "string" && /^-?\d+(\.\d+)?$/.test(value);

function matches(row: Account, revision: string, kind: Kind) {
  const data = row?.result;
  if (row?.revision_id !== revision || !hash(row.receipt) || typeof row.blocked !== "boolean" ||
      !["active", "closing", "closed"].includes(row.status) || !Number.isSafeInteger(row.next_close_ms) ||
      row.next_close_ms <= 0 || row.next_close_ms > 8.64e15 || data?.mode !== "forward_paper" ||
      data.version !== 1 || !amount(data.cash) || data.sha256?.pack !== revision ||
      ![data.sha256.cash, data.sha256.recording, data.sha256.decisions].every(hash) ||
      typeof data.model?.assumptions !== "string" || !Array.isArray(data.fills) ||
      !data.fills.every(f => typeof f?.reason === "string" && ["buy", "sell"].includes(f.side) &&
        [f.qty, f.price, f.fee, f.cash].every(amount))) return false;
  if (row.next_input !== undefined && (row.status === "closed" ? row.next_input !== null :
      !row.next_input || !validInput(row.next_input,data.model.id,row.next_close_ms))) return false;
  if (kind === "margin") return "funding" in data && isMargin(data);
  if (kind === "basket") return "weights" in data && Array.isArray(data.weights) &&
    data.weights.every(w => typeof w?.symbol === "string" && amount(w.quantity)) &&
    Array.isArray(data.decisions) && typeof data.decisions.at(-1)?.reason === "string" &&
    data.model.id === "next_open" && typeof data.within_tolerance === "boolean";
  return "levels" in data && Array.isArray(data.levels) &&
    data.levels.every(l => Number.isInteger(l?.level) && [l.buy,l.sell,l.held].every(amount)) &&
    ["grid_cross", "depth_constrained"].includes(data.model.id);
}

export function ForwardAccount({ revision, kind, render, pack }: {
  pack?:Record<string,unknown>;
  revision: string; kind: Kind; render: (result: Result) => ReactNode;
}) {
  const shape=inputShape(pack,kind);
  const review = pack?.schema_version === 1.1 && pack.execution && typeof pack.execution === "object" &&
    Object.hasOwn(pack.execution,kind) ? JSON.stringify(pack) : undefined;
  const [setup,setSetup]=useState(false);
  const [account, setAccount] = useState<Account | null>(null);
  const [raw, setRaw] = useState("");
  const [confirmation, setConfirmation] = useState("");
  const [technical,setTechnical]=useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function apply(action: "read" | "start" | "advance" | "close", rawInput=raw) {
    const authenticated = action === "advance" || action === "close";
    if (busy || (authenticated && !account) || (action === "close" && confirmation !== "CLOSE")) return;
    setBusy(true);
    setError("");
    setConfirmation("");
    const controller = new AbortController();
    const timeout = window.setTimeout(() => controller.abort(), 30000);
    try {
      let body = JSON.stringify(authenticated ? { action, receipt: account?.receipt } : { action });
      if (action === "start" || action === "advance") {
        // Keep numeric spellings and duplicate keys intact for validation on the server.
        try {
          const value = JSON.parse(rawInput);
          if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error();
        } catch {
          setError("Enter one JSON object.");
          return;
        }
        body = body.slice(0, -1) + ',"observation":' + rawInput + '}';
        if (new TextEncoder().encode(body).length > 1024 * 1024) {
          setError("Use less than 1 MiB, including the request fields.");
          return;
        }
      }
      const response = await fetch("/api/v1/strategies/drafts/" + encodeURIComponent(revision) + "/forward-paper", {
        method: "POST", credentials: "same-origin", cache: "no-store", redirect: "error", signal: controller.signal,
        headers: { "Content-Type": "application/json", "X-Krellbot-CSRF": getCsrf() }, body,
      });
      if (response.status === 400 && action === "advance") {
        setError("Check that the bar has closed and all values match the account.");
        return;
      }
      if (!response.ok) {
        setAccount(null);
        setError(response.status === 409 ? "Check the saved revision, freeze and account status. Use Read account before retrying."
          : "Check the market, exact timestamps and required fields. Use Read account to refresh.");
        return;
      }
      const row: Account = await response.json();
      if (!matches(row, revision, kind)) {
        setAccount(null);
        setError("Could not verify the account. Use Read account to refresh.");
        return;
      }
      setAccount(row);
      if (action !== "read") setRaw("");
    } catch {
      setAccount(null);
      setError("Result unknown. Use Read account before retrying.");
    } finally {
      window.clearTimeout(timeout);
      setBusy(false);
    }
  }

  return <details className="kbot-forward">
    <summary>Forward paper account</summary>
    {!account && <SpotSummary bytes={review}/>}
    <p>This revision has its own local balance. It advances only when you submit data. Check the source yourself.
      Even protective exits need your next observation. Check holdings in Paper risk.</p>
    <button type="button" className={button} disabled={busy} onClick={() => apply("read")}>Read account</button>
    {busy && <p role="status">Checking account…</p>}
    {error && <p role="alert">{error}</p>}
    {account && <>
      <p role="status">Account {account.status} · Receipt {account.receipt.slice(0, 12)}</p>
      {account.status !== "closed" && <p>Next close {new Date(account.next_close_ms).toISOString()}</p>}
      {account.blocked && <p>No new exposure allowed on the last bar. Prior positions can still exit.</p>}
      {account.status === "closing" && <p>Keep submitting observations until every exit fills.</p>}
    </>}
    {account?.status !== "closed" && <>
      {!account && shape && <button type="button" disabled={busy} className={button}
        onClick={()=>{setSetup(!setup);setError("");setRaw("");}}>
        {setup ? "Enter starting JSON" : "Enter starting data"}
      </button>}
      {account?.next_input && <button type="button" disabled={busy} className={button}
        onClick={()=>{setTechnical(!technical); setError(""); setRaw("");}}>
        {technical ? "Enter observed fields" : "Enter observation as JSON"}
      </button>}
      {!account && setup && shape ?
        <StartingFields shape={shape} busy={busy} send={value=>apply("start",JSON.stringify(value))}/> :
      account?.next_input && !technical ?
        <ObservationFields input={account.next_input} model={account.result.model.id} busy={busy}
          key={account.receipt} borrow={"funding" in account.result && account.result.product==="spot_margin_short"}
          send={observation=>apply("advance",JSON.stringify(observation))}/> : <>
      {account ? <p>Submit venue, timeframe and the next closed observation. Use opening timestamps in milliseconds.
        Leave out cash, fees, instrument terms and frozen_ms.</p> : <p>To start, paste the recording format with
        starting cash, fees and 2–2048 warm-up bars ending at the latest close. Omit frozen_ms. Bars already open
        when you start cannot trigger purchases. Read an existing account before continuing.</p>}
      <p>{kind === "basket" ? "Include series with one aligned candle per pair on each step."
        : kind === "margin" ? "Each step needs pair, frames, one aligned mark in marks and rates with only the rate due, or an empty list."
        : "Each step needs pair and frames with a single candle. Include an aligned book for depth mode."}</p>
      <label>Forward observation JSON<textarea disabled={busy} rows={4} spellCheck={false} value={raw}
        onChange={e => setRaw(e.target.value)}/></label>
      <button type="button" className={button} disabled={busy || !raw.trim()}
        onClick={() => apply(account ? "advance" : "start")}>
        {account ? "Process next close" : "Start forward paper"}
      </button>
      </>}
    </>}
    {account?.status === "active" && <>
      <p>Stop entries now and request an exit at the next eligible observation. Closed accounts cannot restart.</p>
      <label>Type CLOSE to exit this account<input disabled={busy} value={confirmation}
        onChange={e => setConfirmation(e.target.value)} /></label>
      <button type="button" className={button} disabled={busy || confirmation !== "CLOSE"}
        onClick={() => apply("close")}>Request closure</button>
    </>}
    {account && <div key={account.receipt}>{render(account.result)}</div>}
  </details>;
}
