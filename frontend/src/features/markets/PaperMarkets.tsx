import { EventWaitGuide, WaitingCondition } from "./EventWaitGuide";
import { FillExplanation } from "./FillExplanation";
import { entryGate, forecastWindow, hasScheduledWork, observationAge, rotation, type EntryGate, type Slot } from "./predictionFreshness";
import coverage from "../paper/paperCoverage.json";
import { EventContract, useCapabilities } from "../paper/PaperContract";
import { useEffect, useId, useRef, useState, useSyncExternalStore, type FormEvent } from "react";
import { useEntryFreeze } from "../operations/EntryFreeze";
import { plainTime } from "../../components/format/timeFormat";
import { getCsrf } from "../../session";
import { EventSummary } from "../paper/RunSummary";
import { formatPrice, formatQuantity } from "../../components/format/decimalFormat";
import { PROVIDERS, type Provider } from "./client";
import { useSnapshot } from "./useSnapshot";
import { PredictionReplay } from "./PredictionReplay";
import { ImportPredictionPack, ExportPredictionPack, PackRules, type PredictionPack } from "./PredictionPack";
import { PredictionEditor, type Setup } from "./PredictionEditor";

type Fill = { price: string; quantity: string; fee: string };
type Order = { coid: string; status: string; requested: string; filled: string; unfilled: string; fee: string; fee_model: string; fee_schedule?: { waiver_until_ms?: string }; intent: string; cash_change: string; fills: Fill[] };
type Position = { leg: string; quantity: string; cost_basis: string; realized_pnl: string; status: string; payout: string; settled_quantity: string; reason?: string; evidence?: { result?: string; observed_ms: number } };
type Account = { cash: string; available: string; reserved: string; fees: string; realized_pnl: string; positions: Position[]; orders: Order[] };
type Run = {
  pack?: PredictionPack; pack_revision?: string;
  run_id: string; provider: Provider; market_id: string; state: "armed" | "paused" | "stopped";
  capital: string; probability_yes: string; minimum_edge: string; source: string; as_of_ms: number; expires_at_ms: number; last_check_ms: number;
  last_decision: {
    status: string; reason?: string; decision_book_ms?: number;
    intent?: string; limit_price?: string; quantity?: string; edge_per_contract?: string;
    ask?: string; bid?: string; observations?: number; spend_limit?: string; shared_remaining?: string; limiting_rule?: string;
    order?: { book_observed_ms?: number };
  } | null;
  signal?: { created_ms: number; freeze_generation?: number | null };
  account: Account; exited?: boolean;
};
type Command = "arm" | "tick" | "pause" | "resume" | "stop";
const BASE = "/api/v1/prediction-paper";

async function sendCommand(action: Command | "validate", body: Record<string, unknown>) {
  const response = await fetch(BASE + "/" + action, {
    credentials: "same-origin", method: "POST", redirect: "error",
    headers: { "Content-Type": "application/json", "X-Krellbot-CSRF": getCsrf() },
    body: JSON.stringify(body),
  });
  if (!response.ok) {
    const error = await response.json().catch(() => null);
    throw new Error(typeof error?.error?.message === "string" ? error.error.message : "The command could not be confirmed. Refresh the runs to check its outcome.");
  }
  return response.json();
}

async function validatePack(pack: PredictionPack): Promise<string> {
  const result = await sendCommand("validate", { pack });
  if (result?.valid !== true || typeof result.capital !== "string") throw new Error("The workstation could not validate this pack.");
  return result.capital;
}

// The workstation holds a run's lock while it arms that run, and the arm's
// refresh remounts every run card. That run's card waits for the arm, so it
// cannot meet a busy refusal that the remount would then erase. The other
// way round, an arm waits for a command already on that run's card: its
// remount would drop the command's reply or refusal.
const arming = new Map<string, number>();
const commanding = new Map<string, number>();
const armingListeners = new Set<() => void>();

const COMMAND_PENDING =
  "A command on this run is still waiting for the workstation. Start the run again once its card shows the reply.";

function subscribeArming(listener: () => void) {
  armingListeners.add(listener);
  return () => { armingListeners.delete(listener); };
}

function count(marks: Map<string, number>, runId: string, by: number) {
  const left = (marks.get(runId) ?? 0) + by;
  if (left > 0) marks.set(runId, left); else marks.delete(runId);
}

async function armRun(runId: string, body: Record<string, unknown>, started: () => void) {
  if (commanding.has(runId)) throw new Error(COMMAND_PENDING);
  count(arming, runId, 1);
  armingListeners.forEach(listener => listener());
  try {
    await sendCommand("arm", body);
    // Queue the remount before the card's controls come back.
    started();
  } finally {
    count(arming, runId, -1);
    armingListeners.forEach(listener => listener());
  }
}

export function ArmPredictionRun({ provider, market, onStarted, canArm, refresh, closeTime, onReplay }: {
  closeTime?: string | null;
  provider: Provider;
  market: string;
  onStarted: () => void;
  canArm: boolean;
  refresh?: () => void;
  onReplay?: (pack: PredictionPack) => void;
}) {
  const frozen = useEntryFreeze()?.state?.engaged === true;
  const id = useId();
  const [busy, setBusy] = useState(false);
  // Hiding the form or browsing the import option preserves the current draft.
  const [draft, setDraft] = useState<"empty" | "open" | "hidden">("empty");
  const show = draft === "open";
  const [preview, setPreview] = useState<Record<string, string>>({});
  const [setup, setSetup] = useState<Setup | "detailed">("manual");
  const [editing, setEditing] = useState<{ version: number; pack: PredictionPack }>();
  const [message, setMessage] = useState("");
  const detailed = setup !== "pack" && (setup !== "manual" || Boolean(editing) || !canArm && closeTime === undefined);
  const pending = useRef(false);
  const startRun = (runId: string, body: Record<string, unknown>) => armRun(runId, body, () => {
    setDraft("empty");
    setPreview({});
    setEditing(undefined);
    setMessage("");
    onStarted();
  });

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending.current || frozen || !canArm) return;
    const form = new FormData(event.currentTarget);
    const value = (field: string) => String(form.get(field) ?? "").trim();
    const observed = new Date(value("observed")).getTime();
    const expires = new Date(value("expires")).getTime();
    const now = Date.now();
    if (!Number.isFinite(observed) || !Number.isFinite(expires) || observed > now || expires <= now || expires - observed > 30 * 86400000) {
      setMessage("Use an estimate observed by now and expiring in the future, within 30 days of observation.");
      return;
    }
    pending.current = true;
    setMessage("");
    setBusy(true);
    try {
      await startRun(value("run_id"), {
        run_id: value("run_id"), provider, market_id: market, capital: value("capital"), quantity: value("quantity"),
        minimum_edge: value("minimum_edge"), probability_yes: value("probability_yes"), source: value("source"),
        as_of_ms: observed, expires_at_ms: expires,
      });
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Unable to start the paper run.");
    } finally { pending.current = false; setBusy(false); }
  }

  return <section className="market-panel">
    <div className="market-heading">
      <div>
        <h2>Test a forecast or strategy</h2>
        <p className="market-note">Customize a starter strategy or import a pack. All fills and balances are simulated locally.</p>
      </div>
      <button type="button" className={show || !canArm ? undefined : "market-setup--primary"}
        aria-expanded={show} aria-controls={id} disabled={busy}
        onClick={() => setDraft(show ? "hidden" : "open")}>
        {show ? "Hide setup" : canArm ? "Paper trade this market" : "Build a replay pack"}
      </button>
    </div>
    <div id={id} className="market-setup" hidden={!show}>
      {draft !== "empty" && <>
        {show && closeTime !== undefined && <EventContract provider={provider} market={market} closeTime={closeTime} />}
        <EventWaitGuide venue={provider} />
        <label className="market-field">Strategy setup
          <select value={setup} disabled={busy} onChange={event => setSetup(event.target.value as Setup | "detailed")}>
            <optgroup label="Starter strategies">
              <option value="manual">Enter a forecast</option>
              <option value="detailed">Probability edge with limits</option>
              <option value="threshold">Price threshold</option>
              <option value="closing_window">Closing window</option>
              <option value="mean_reversion">Mean reversion</option>
            </optgroup>
            <option value="pack">Import a strategy pack</option>
          </select>
        </label>
        {setup === "pack" && <ImportPredictionPack provider={provider} market={market} canArm={canArm} onReplay={onReplay}
          edit={pack => {
            setEditing(current => ({ version: (current?.version ?? 0) + 1, pack }));
            setSetup(pack.entry?.kind ?? "detailed");
          }}
          blockedBy={frozen ? id + "-frozen" : undefined} arm={async pack => {
          setBusy(true);
          try { await startRun(pack.id, { pack }); }
          finally { setBusy(false); }
        }} />}
        {!detailed && <form hidden={setup !== "manual"} className="market-arm" onSubmit={submit}
          onChange={event => {
            const values = new FormData(event.currentTarget);
            setPreview(Object.fromEntries(["capital", "quantity", "minimum_edge", "probability_yes"]
              .map(key => [key, String(values.get(key) ?? "")])));
          }}>
          <fieldset disabled={busy}><legend>Your estimate</legend>
            <p id={id + "-estimate"} className="market-note">Enter 0.65 for a 65% chance of YES. The minimum edge is the extra value you require per contract after estimated fees.</p>
            <label>YES probability (0 to 1)<input name="probability_yes" aria-describedby={id + "-estimate"} required type="number" min="0" max="1" step="0.000001" inputMode="decimal" /></label>
            <label>Minimum edge (0 to below 1)<input name="minimum_edge" aria-describedby={id + "-estimate"} required type="number" min="0" max="0.999999" step="0.000001" inputMode="decimal" /></label>
            <label>Estimate source<input name="source" required maxLength={200} placeholder="e.g. My own forecast" /></label>
            <p id={id + "-timing"} className="market-note">Use a current estimate that expires within 30 days of observation. Enter both times in your local time zone.</p>
            <label>Estimate observed (local time)<input name="observed" aria-describedby={id + "-timing"} required type="datetime-local" /></label>
            <label>Estimate expires (local time)<input name="expires" aria-describedby={id + "-timing"} required type="datetime-local" /></label>
          </fieldset>
          <fieldset disabled={busy}><legend>Simulated account and risk limits</legend>
            <p className="market-note">Use a new run ID for a different forecast. This run can spend only its own paper capital.</p>
            <label>Run ID<input name="run_id" required maxLength={64} pattern={"[a-z0-9][a-z0-9._\\-]{0,63}"} title="Up to 64 lowercase letters, numbers, dots, hyphens or underscores. Start with a letter or number." placeholder="weather-paper-1" /></label>
            <label>Paper capital (maximum run loss)<input name="capital" required type="number" inputMode="decimal" min="0.000001" max="1000000" step="0.000001" /></label>
            <label>Maximum contracts per order<input name="quantity" required type="number" inputMode="decimal" min="0.01" max="1000000" step="0.01" /></label>
          </fieldset>
          {setup === "manual" && <EventSummary provider={provider} market={market} canArm={canArm}
            probability={preview.probability_yes} edge={preview.minimum_edge} risk={{
              per_order_contracts: preview.quantity, per_market_capital: preview.capital,
              per_run_capital: preview.capital, max_loss: preview.capital,
            }} />}
          {message && <p role="alert">{message}</p>}
          <button className="market-arm--primary" type="submit" disabled={busy || frozen || !canArm}
            aria-describedby={frozen ? id + "-frozen" : undefined}>{busy ? "Starting…" : "Start paper run"}</button>
        </form>}
        {detailed && <PredictionEditor key={editing?.version ?? 0} provider={provider} market={market}
          setup={setup === "detailed" ? "manual" : setup}
          original={editing?.pack} canArm={canArm && !frozen} busy={busy} setBusy={setBusy}
          arm={startRun} validate={validatePack} onReplay={onReplay} />}
        {frozen && <p id={id + "-frozen"} className="market-caution">New entries are frozen. Release the freeze in Operations to start a paper run.</p>}
        {!canArm && <div className="market-controls">
          <p className="market-caution" role="status">Refresh the market to confirm it is open and eligible. Your inputs are kept here.</p>
          {refresh && <button type="button" onClick={refresh} disabled={busy}>Refresh contract details</button>}
        </div>}
      </>}
    </div>
  </section>;
}

function tickKey(id: string): string {
  const key = "krellbot.prediction-paper.pending-tick." + id;
  // An interrupted response could already have committed. Preserve its identity
  // across reloads so Retry reads that same receipt instead of placing another order.
  const existing = window.sessionStorage.getItem(key);
  if (existing) return existing;
  const token = crypto.randomUUID();
  window.sessionStorage.setItem(key, token);
  return token;
}

function RunTiming({ run, now, slot, gate }: { run: Run; now: number; slot?: Slot; gate: EntryGate }) {
  const book = run.last_decision?.order?.book_observed_ms ?? run.last_decision?.decision_book_ms;
  const age = observationAge(book, now);
  const maxAge = coverage.events[run.provider].max_age_ms;
  const cycle = (slot?.cycleMs ?? 0) / 3600000;
  const holding = run.account.positions.length > 0;
  const idle = !hasScheduledWork(run);
  return <div className="market-note">
    <p>Last checked · {run.last_check_ms === 0 ? "not yet"
      : run.last_check_ms > 0 && run.last_check_ms <= now ? plainTime(run.last_check_ms).text : "unknown"}</p>
    <p>Book observation · {age}{book && now - book > maxAge ? " · stale" : ""}</p>
    {idle ? <p>No scheduled work for this run.</p> : slot ? (
      <p>Estimated next check · {plainTime(slot.nextMs).text} · Rotation up to {cycle} {cycle === 1 ? "hour" : "hours"}
        {" "}if the queue stays unchanged. Busy providers can delay checks. An observation worker, if running, checks sooner.</p>
    ) : <p>Next check unknown. Refresh runs to check scheduling.</p>}
    {holding ? <p>Checks can still observe settlement.</p> : run.state === "armed" && (
      <p>{forecastWindow(now, run.expires_at_ms, slot?.nextMs ?? null, run.signal?.created_ms, maxAge, gate)}</p>
    )}
  </div>;
}

function RunCard({ run, onChange, now, slot }: { run: Run; onChange: () => void; now: number; slot?: Slot }) {
  const [action, setAction] = useState<Command | null>(null);
  const [error, setError] = useState("");
  const [showReplay, setShowReplay] = useState(false);
  const [confirmStop, setConfirmStop] = useState(false);
  const pending = useRef(false);
  const armInFlight = useSyncExternalStore(subscribeArming, () => arming.has(run.run_id));
  const waiting = !!action || armInFlight;
  const freeze = useEntryFreeze();
  const frozen = freeze?.state?.engaged === true;
  const gate = entryGate(freeze, run.signal);
  const exits = run.pack?.risk.take_profit || run.pack?.risk.stop_loss;
  const decision = run.last_decision;
  async function command(next: Command) {
    if (pending.current || arming.has(run.run_id)) return;
    pending.current = true; count(commanding, run.run_id, 1); setAction(next); setError("");
    try {
      const body: Record<string, string> = { run_id: run.run_id };
      if (next === "tick") body.request_id = tickKey(run.run_id);
      await sendCommand(next, body);
      if (next === "tick") window.sessionStorage.removeItem("krellbot.prediction-paper.pending-tick." + run.run_id);
      setConfirmStop(false);
      onChange();
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Unable to confirm the paper command.");
    } finally { pending.current = false; count(commanding, run.run_id, -1); setAction(null); }
  }
  return <article className="market-run" aria-label={run.run_id}>
    <div className="market-heading">
      <div>
        <h3>{run.run_id}</h3>
        <p className="market-note">{PROVIDERS[run.provider]} · {run.market_id}</p>
      </div>
      <span className="market-state">{run.exited && run.state !== "stopped" ? "Exited" : run.state}</span>
    </div>
    <p>{decision
      ? <>Last decision · {decision.status.replaceAll("_", " ")}{decision.reason && " · " + decision.reason.replaceAll("_", " ")}</>
      : "Waiting for the first paper check."}</p>
    <FillExplanation run={run} />
    <WaitingCondition provider={run.provider} state={run.state} status={run.last_decision?.status}
      reason={run.last_decision?.reason} expired={now >= run.expires_at_ms} gate={gate}
      created={run.signal?.created_ms} now={now} maxAge={coverage.events[run.provider].max_age_ms} />
    <RunTiming run={run} now={now} slot={slot} gate={gate} />
    {decision && (decision.ask || decision.bid) && <p className="market-note">
      {decision.ask ? "Observed ask " + decision.ask : "Observed bid " + decision.bid}
      {decision.observations !== undefined && run.pack?.entry?.kind === "mean_reversion" &&
        <> · {decision.observations} of {run.pack.entry.lookback} quotes collected</>}
    </p>}
    {decision?.intent && <p className="market-note">
      {decision.intent.replaceAll("_", " ")} · {decision.quantity} contracts · Limit {decision.limit_price}
      {decision.edge_per_contract && <> · Estimated edge {decision.edge_per_contract} per contract</>}
      {decision.spend_limit && <> · Spending limit {decision.spend_limit}</>}
    </p>}
    {decision?.shared_remaining && decision.limiting_rule && <p className="market-note">
      Before this decision, {decision.shared_remaining} remained under the {decision.limiting_rule.replaceAll("_", " ")}.
    </p>}
    {run.exited && run.state !== "stopped" && <p className="market-note">This position has closed. Stop the run to release its shared limits.</p>}
    <dl className="market-facts market-balance">
      {[["Paper cash", run.account.cash], ["Available", run.account.available], ["Reserved", run.account.reserved], ["Fees", run.account.fees], ["Realized P&L before fees", run.account.realized_pnl]].map(([label, amount]) =>
        <div key={label}><dt>{label}</dt><dd title={amount}>{formatQuantity(amount)}</dd></div>)}
    </dl>
    <details><summary>Strategy and estimate</summary>
      {run.pack && <PackRules pack={run.pack} />}
      <p>YES estimate {run.probability_yes} · Minimum edge {run.minimum_edge} · Capital cap {run.capital}</p>
      <p>Source · {run.source}</p>
      <p>Observed {plainTime(run.as_of_ms).text} · Expires {plainTime(run.expires_at_ms).text}</p>
      <ExportPredictionPack runId={run.run_id} />
    </details>
    <details onToggle={event => event.currentTarget.open && setShowReplay(true)}>
      <summary>Replay this pack</summary>
      {showReplay && (run.pack && run.pack.id === run.run_id && run.pack_revision ?
        <PredictionReplay provider={run.provider} market_id={run.market_id}
          saved={{ pack: run.pack, pack_revision: run.pack_revision }} />
        : <p>Saved pack or revision unavailable. Refresh the runs to check again.</p>)}
    </details>
    {run.account.positions.length > 0 && <details><summary>Positions ({run.account.positions.length})</summary>
      <ul>{run.account.positions.map((position, index) => <li key={index}>
        {position.leg} · {formatQuantity(position.quantity)} contracts · Cost basis {position.cost_basis} · {position.status}
        {position.reason && <> · {position.reason.replaceAll("_", " ")}</>}
        {position.status === "settled" && <> · Settled {position.settled_quantity} · Payout {position.payout}
          {position.evidence?.result && <> · Result {position.evidence.result}</>}
          {position.evidence && <> · Observed {plainTime(position.evidence.observed_ms).text}</>}
        </>}
      </li>)}</ul>
    </details>}
    {run.account.orders.length > 0 && <details><summary>Paper order receipts ({run.account.orders.length})</summary>
      {run.account.orders.map(order => <div key={order.coid}>
        <h4>{order.coid}</h4><p>{order.intent} · {order.status} · Filled {order.filled} of {order.requested} · Unfilled {order.unfilled} · Estimated fee {order.fee} ({order.fee_model}) · Cash change {order.cash_change}</p>
        {run.provider === "kalshi" && order.fee_schedule?.waiver_until_ms && <p className="market-note">
          Kalshi waived the trade fee until {plainTime(Number(order.fee_schedule.waiver_until_ms)).text}. Cash rounding still applies.
        </p>}
        <ul>{order.fills.map((fill, i) => <li key={i}>{fill.quantity} at {formatPrice(fill.price)} · Fee {fill.fee}</li>)}</ul>
      </div>)}
    </details>}
    <div className="market-controls">
      {!run.exited && <button type="button" disabled={waiting} onClick={() => void command("tick")}>Check market now</button>}
      {run.state !== "stopped" && <>
        {!run.exited && <button type="button" disabled={waiting || (frozen && run.state === "paused")} onClick={() => void command(run.state === "armed" ? "pause" : "resume")}>{run.state === "armed" ? "Pause entries" : "Resume entries"}</button>}
        <button type="button" className="market-stop--danger" aria-expanded={confirmStop} disabled={waiting} onClick={() => setConfirmStop(!confirmStop)}>Stop run</button>
      </>}
    </div>
    {exits && !run.exited && run.state !== "stopped" && <p className="market-note">Pausing entries keeps exit checks active. Stopping disables exits.</p>}
    {confirmStop && <div className="market-controls">
      <p className="market-caution">Stopping permanently ends new entries. Existing positions can still settle.</p>
      <button type="button" disabled={waiting} onClick={() => setConfirmStop(false)}>Cancel</button>
      <button type="button" className="market-stop--danger" disabled={waiting} onClick={() => void command("stop")}>Confirm stop</button>
    </div>}
    {waiting && <p role="status">{action ? "Waiting for the workstation…" : "Waiting for the paper run to start…"}</p>}
    {error && <p role="alert">{error}</p>}
  </article>;
}

function ScheduledRuns({ runs, revision, now, refresh }: {
  runs: Run[]; revision: number; now: number; refresh: () => void;
}) {
  const schedule = useCapabilities(revision)?.scheduler ?? null;
  const slots = rotation(runs, schedule, now);
  return <>
    {schedule?.prediction_offline ? <p className="market-note">Public checks are offline.</p>
      : schedule?.enabled === false ? <p className="market-note">Scheduler off. Use Check market now.</p> : null}
    {runs.map(run => <RunCard key={run.run_id} run={run} onChange={refresh} now={now} slot={slots.get(run.run_id)} />)}
  </>;
}

function Runs({ onRunsChanged }: { onRunsChanged?: () => void }) {
  const [revision, setRevision] = useState(0);
  const runs = useSnapshot<{ runs: Run[] }>(BASE + "/runs", revision);
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);
  const refresh = () => { setRevision(n => n + 1); onRunsChanged?.(); };
  return <>
    <button type="button" onClick={refresh} disabled={runs.loading}>Refresh runs</button>
    {runs.loading ? <p role="status">Loading paper runs…</p> : "error" in runs ? <p role="alert">{runs.error}</p>
      : runs.value.runs.length === 0 ? <div>
        <p>No prediction paper runs yet.</p>
        <p className="market-note">Open an eligible contract in Prediction markets and choose “Paper trade this market” to test a forecast.</p>
      </div>
      : runs.value.runs.some(hasScheduledWork)
        ? <ScheduledRuns runs={runs.value.runs} revision={revision} now={now} refresh={refresh} />
        : runs.value.runs.map(run => <RunCard key={run.run_id} run={run} onChange={refresh} now={now} />)}
  </>;
}

export function PredictionRunsPanel({ initiallyOpen = false, onBrowseMarkets, onRunsChanged }: {
  initiallyOpen?: boolean;
  onRunsChanged?: () => void;
  onBrowseMarkets?: () => void;
}) {
  const [open, setOpen] = useState(initiallyOpen);
  const region = useRef<HTMLElement>(null);
  const bodyId = useId();
  useEffect(() => { if (initiallyOpen) region.current?.focus(); }, [initiallyOpen]);
  return <section className="market-panel market-paper" aria-label="Prediction paper runs" data-market-tool="runs" ref={region} tabIndex={-1}>
    <div className="market-heading">
      <h2><button type="button" aria-controls={bodyId} aria-expanded={open} onClick={() => setOpen(!open)}>Prediction paper runs</button></h2>
      {onBrowseMarkets && <button type="button" onClick={onBrowseMarkets}>Browse markets</button>}
    </div>
    <div id={bodyId} className="market-paper-body" hidden={!open}>{open && <><EventWaitGuide /><Runs onRunsChanged={onRunsChanged} /></>}</div>
  </section>;
}
