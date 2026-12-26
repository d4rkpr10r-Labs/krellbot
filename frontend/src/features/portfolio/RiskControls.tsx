import { useEffect, useRef, useState, type MouseEvent } from "react";
import { flushSync } from "react-dom";
import { getCsrf } from "../../session";

type Limits = Record<string, string>;
type Group = { events: string[]; max_markets: number; max_loss: Limits };
type Counts = { markets: number | null; loss: Limits | null; breach: string | null };
type Unidentified = { provider: string; market: string; run: string; reason: string };
type Family = { revision: number; limits: Group[]; usage: Counts[]; unknown_units: string[];
  unknown_markets: Unidentified[];
  families: { event: string; unit: string; loss: string | null; markets: number | null }[] };
type Global = { revision: number; max_age_seconds: number; limits: Limits; frozen: boolean;
  usage: Record<string, { state: string; loss: string | null }>;
  // Milliseconds each currency's loss holds from the server's reading. Null: it rests on no price.
  fresh_for_ms?: Record<string, number | null> };
// When a request went out, by the page's clock and by the wall clock.
type Sent = { page: number; wall: number };
type Lock = { rule: string; resume_ms: number; reason?: string };
type Guard = { pack: string; pair: string; venue: string; bar_ms: number | null; status: string;
  reason: string | null; locks: Lock[] };
type Guards = { runs: Guard[] };
// Rows keep their own id, so a removal or a re-render never moves an edit to another row.
type LimitRow = { id: string; unit: string; amount: string };
type GroupEdit = { id: string; ids: string; markets: string; limits: Limits };
type Route = "protections" | "global-loss" | "family-risk";
// A save. `saved` runs with the saved report in the update that shows it, and says if the editor holds newer edits.
type Save<T> = (body: object, saved: (data: T) => boolean) => Promise<T | undefined>;
// The server's fixed-point text: no exponent, no leading zeros, at most 12 decimal places.
const decimal = /^(0|[1-9]\d{0,17})(\.\d{1,12})?$/;
const units = (ids: string[]) => [...new Set(ids.map(id => id.startsWith("polymarket:") ? "pUSD" : "USD"))];
const keys = (input: string) => input.trim().split(/[\s,]+/).filter(Boolean);
let rowCount = 0;
const rowId = () => String(++rowCount);
const UNVERIFIED = "closed_trade_unverified";
const RELOADED = "Reloaded.";
const SAVING = "Saving…";
const IN_PROGRESS = "A save is in progress. Wait for it to finish before saving again.";
const UNSAVED = "Edits made during the save are not saved yet.";
// Kept until a Reload or a confirmed save: settings read meanwhile cannot say whether this save went through.
const UNCONFIRMED = "Could not confirm the save. Reload to check the saved settings.";
const sectionNames: Record<Route, string> = {
  protections: "spot entry protections", "global-loss": "global paper loss", "family-risk": "event family risk",
};
const STALE = "The saved settings changed since these edits began. Your edits are kept. Reload to start from the saved settings.";
// Past this many, markets without a usable event identity wait behind a disclosure, so a phone is not flooded.
const SHOWN = 3;
const guardNames: Record<string, string> = {
  clear: "Clear at last check", locked: "New buys held", not_configured: "No pack protections", unknown: "Unknown",
};
const ruleNames: Record<string, string> = {
  cooldown: "Cooldown", drawdown_lock: "Drawdown", low_profit_lock: "Low profit", stoploss_guard: "Stop-loss guard",
};
const heldReasons: Record<string, string> = {
  protection_unavailable: "Rules could not be checked", protection_state_unreadable: "Records could not be read",
};
const lossStates: Record<string, string> = {
  clear: "Within limit", breach: "Limit reached", stale: "Prices out of date", unknown: "Unknown",
};
const OUT_OF_DATE = "Prices out of date. Refresh risk checks to read the loss again.";
const familyNames: Record<string,string> = {
  family_max_loss: "Loss cap exceeded", family_max_markets: "Market cap exceeded", family_risk_unknown: "Exposure unknown",
};
const providerNames: Record<string, string> = {kalshi: "Kalshi", polymarket: "Polymarket"};
// What each reason means and the step docs/paper.md gives for it.
const identitySteps: Record<string, (run: string) => string> = {
  no_event_identity: run => "has no event identity. Expand Prediction paper runs under Prediction markets or Run, " +
    `find run ${run} and select Check market now.`,
  invalid_event_identity: () => "has an invalid event identity. It needs a manual repair.",
};
const label = (names: Record<string, string>, key: unknown, otherwise = "Unknown") =>
  typeof key === "string" && Object.hasOwn(names, key) ? names[key] : otherwise;

function guardStatus(run: Guard) {
  // A recorded check that could not evaluate the rules held new buys.
  if (run.status === "unknown" && run.bar_ms !== null) {
    return "Unknown · New buys held · " + label(heldReasons, run.reason, heldReasons.protection_unavailable);
  }
  return label(guardNames, run.status);
}

function failure(route: Route, status: number, save = false) {
  if (status === 409) return "Settings changed elsewhere. Reload before saving.";
  if (status === 400) return route === "global-loss" ? "Check the age, each currency and amount." : "Check the event IDs, caps and currencies.";
  // Any other answer, or none, may hide a save that went through.
  if (save) return UNCONFIRMED;
  return route === "protections" ? "Protection checks unavailable. Reload to try again."
    : "Status unavailable. Reload to check the saved limits.";
}

/** Each currency's deadline: whole milliseconds within the age limit, or null for none. Absent, there are none. */
function deadlines(fresh: unknown, usage: object, age: number) {
  if (fresh === undefined) return true;
  if (fresh === null || typeof fresh !== "object" || Array.isArray(fresh)) return false;
  return Object.keys(usage).every(unit => {
    const left = (fresh as Record<string, unknown>)[unit];
    return left === null || Number.isSafeInteger(left) && (left as number) >= 0 && (left as number) <= age * 1000;
  });
}

function validReport(route: Route, data: Record<string, unknown>) {
  if (data?.schema_version !== 1) return false;
  const map = (x:unknown):x is Record<string,unknown> => x !== null && typeof x === "object" && !Array.isArray(x);
  const amounts = (x:unknown) => map(x) && Object.values(x).every(a => typeof a === "string");
  if (route === "protections") return Array.isArray(data.runs) && data.runs.every(row => typeof row?.pack === "string"
    && typeof row.venue === "string" && typeof row.pair === "string" && typeof row.status === "string"
    && Object.hasOwn(guardNames, row.status)
    && (row.bar_ms === null || Number.isSafeInteger(row.bar_ms)) && (row.reason === null || typeof row.reason === "string")
    && Array.isArray(row.locks) && row.locks.every((l:unknown) => map(l) && typeof l.rule === "string" && Object.hasOwn(ruleNames, l.rule)
      && Number.isSafeInteger(l.resume_ms) && (l.reason === undefined || l.reason === UNVERIFIED)));
  if (!Number.isSafeInteger(data.revision)) return false;
  if (route === "global-loss") return amounts(data.limits) && map(data.usage) && typeof data.frozen === "boolean"
    && Number.isSafeInteger(data.max_age_seconds) && Object.values(data.usage).every(r=>map(r) &&
      typeof r.state === "string" && (r.loss === null || typeof r.loss === "string"))
    && deadlines(data.fresh_for_ms, data.usage, data.max_age_seconds as number);
  return Array.isArray(data.unknown_units) && Array.isArray(data.families) && Array.isArray(data.limits) &&
    Array.isArray(data.usage) && data.usage.length === data.limits.length &&
    Array.isArray(data.unknown_markets) && data.unknown_markets.every(m => map(m) && typeof m.provider === "string"
      && typeof m.market === "string" && typeof m.run === "string" && typeof m.reason === "string"
      && Object.hasOwn(identitySteps, m.reason)) &&
    data.families.every(row => typeof row?.event === "string") && data.limits.every(g => Array.isArray(g?.events)
      && Number.isSafeInteger(g.max_markets) && amounts(g.max_loss)) &&
    data.usage.every(row => row?.loss === null || amounts(row?.loss));
}

function useReport<T extends object>(route: Route, refresh: number, done: string, changed?: () => void) {
  // The last report read, kept for the editor so a failed refresh never drops unsaved edits.
  const [value, setValue] = useState<T>();
  // Whether the last read or save confirmed it. Only a confirmed report shows status.
  const [current, setCurrent] = useState(false);
  // The text of the section's one live region. An alert offers Reload beside it.
  const [note, setNote] = useState({text: "", alert: false});
  // What the section waits for: "Checking…" or "Saving…". Not announced: the live region says how it ended.
  const [busy, setBusy] = useState("");
  // Successful reloads asked for from a note: the editor then starts again from settings saved since its edits began.
  const [reloads, setReloads] = useState(0);
  // When the request whose report is shown went out.
  const [sent, setSent] = useState<Sent>({page: 0, wall: 0});
  const active = useRef<AbortController | null>(null);
  // A read never aborts a save in flight, and a save is never sent twice: only the 10-second timeout stops it.
  // A read asked for meanwhile runs after it.
  const saving = useRef(false);
  const queued = useRef(false);
  async function request(update?: object, saved?: (data: T) => boolean, reload = false): Promise<T | undefined> {
    if (saving.current) {
      if (update) setNote({text: IN_PROGRESS, alert: true});
      else queued.current = true;
      return;
    }
    if (update && active.current) queued.current = true;
    active.current?.abort();
    const controller = new AbortController();
    active.current = controller;
    saving.current = Boolean(update);
    const timer = setTimeout(() => controller.abort(), 10_000);
    // A failed read replaces the note, except a plain read's for a save that could not be confirmed.
    const tell = (text: string) =>
      setNote(old => !update && !reload && old.text === UNCONFIRMED ? old : {text, alert: true});
    // Cleared first, so a second save announces "saved" again.
    if (update) setNote({text: "", alert: false});
    setBusy(update ? SAVING : "Checking…");
    // A deadline in the report counts from the server's reading, which comes after this: waiting never extends it.
    const asked = {page: performance.now(), wall: Date.now()};
    try {
      const response = await fetch("/api/v1/paper/" + route, {
        method: update ? "PUT" : "GET", redirect: "error", credentials: "same-origin", cache: "no-store",
        signal: controller.signal,
        headers: update ? {"X-Krellbot-CSRF": getCsrf(), "Content-Type": "application/json"} : {},
        body: update ? JSON.stringify(update) : undefined,
      });
      if (active.current !== controller) return;
      if (!response.ok) {
        const answer = update && response.status === 503 ? await response.json().catch(() => null) : null;
        if (active.current !== controller) return;
        if (route === "family-risk" && answer?.code === "family_policy_saved_usage_unknown"
            && Number.isSafeInteger(answer.revision)) {
          // Saved, but its usage could not be read. The editor goes on from the saved revision.
          const next = {...value!, revision: answer.revision};
          const newer = saved?.(next);
          setValue(next);
          setCurrent(false);
          setNote({text: `${done}, but their usage could not be read. Reload to check it.${newer ? " " + UNSAVED : ""}`,
            alert: true});
          changed?.();
          return;
        }
        // A refused save (400, 409) changed nothing. After any other answer the save may have gone through.
        if (!update || (response.status !== 400 && response.status !== 409)) setCurrent(false);
        tell(failure(route, response.status, Boolean(update)));
        return;
      }
      const data = await response.json();
      if (active.current !== controller) return;
      if (!validReport(route, data)) {
        throw new Error("Invalid report");
      }
      const newer = saved?.(data);
      setValue(data);
      setSent(asked);
      setCurrent(true);
      if (reload) setReloads(n => n + 1);
      setNote(old => update ? {text: newer ? `${done}. ${UNSAVED}` : done, alert: false}
        : reload ? {text: RELOADED, alert: false}
        : old.alert && old.text !== UNCONFIRMED ? {text: "", alert: false} : old);
      if (update) changed?.();
      return data;
    } catch {
      if (active.current === controller) {
        setCurrent(false);
        tell(update ? UNCONFIRMED : route === "protections" ? failure(route, 0)
          : "Could not confirm the current settings. Reload before continuing.");
      }
    } finally {
      clearTimeout(timer);
      if (active.current === controller) {
        active.current = null;
        setBusy("");
      }
      if (update) {
        saving.current = false;
        if (queued.current) {
          queued.current = false;
          void request();
        }
      }
    }
  }
  useEffect(() => {
    void request();
  }, [route, refresh]);
  useEffect(() => () => {
    queued.current = false;
    // Closing the dashboard stops a read. A save in flight still finishes.
    if (!saving.current) active.current?.abort();
    active.current = null;
  }, []);
  const notice = <>
    <p role="status" className={note.alert ? "kbot-risk__alert" : undefined}>{note.text}</p>
    {busy && <p>{busy}</p>}
    {((note.alert && busy !== SAVING) || note.text === RELOADED) &&
      <button type="button" aria-label={"Reload " + sectionNames[route]}
        onClick={() => void request(undefined, undefined, true)}>Reload</button>}
  </>;
  // Newer settings read after a save that could not be confirmed keep its note: Reload shows what was saved.
  const warn = (text: string) => setNote(old => text === STALE && old.text === UNCONFIRMED ? old : {text, alert: true});
  return {value: current ? value : undefined, draft: value, reloads, notice, saving: busy === SAVING, request, warn, sent};
}

/**
 * Time since a request went out. The page's clock cannot be set back but can stand still while the computer sleeps.
 * The wall clock runs on through sleep but can be set back. Taking the later of the two never extends a deadline.
 */
const since = (asked: Sent) => Math.max(performance.now() - asked.page, Date.now() - asked.wall);

/** One currency's loss and status, shown only until the deadline the report gave them. */
function LossRow({ unit, row, limit, left, sent }: {unit: string; row: Global["usage"][string];
  limit: string | undefined; left: number | null | undefined; sent: Sent}) {
  const [, recheck] = useState(0);
  // Null without a deadline, for a loss that rests on no price, and for a stale or unknown loss, which has no figure.
  const remaining = row.loss !== null && typeof left === "number" ? left - since(sent) : null;
  useEffect(() => {
    if (remaining === null || remaining <= 0) return;
    // Timers can stop while the computer sleeps, so the clocks are read again each second and when the page returns.
    const check = () => recheck(n => n + 1);
    const timer = window.setTimeout(check, Math.min(1000, remaining));
    document.addEventListener("visibilitychange", check);
    window.addEventListener("focus", check);
    window.addEventListener("pageshow", check);
    return () => {
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", check);
      window.removeEventListener("focus", check);
      window.removeEventListener("pageshow", check);
    };
  }, [remaining]);
  const expired = remaining !== null && remaining <= 0;
  const loss = expired ? null : row.loss;
  const state = expired ? OUT_OF_DATE : label(lossStates, row.state);
  return <p>{unit} · loss {loss ?? "unknown"} · limit {limit ?? "unknown"} · {state}</p>;
}

/**
 * The editor's copy of the saved settings. A read never replaces unsaved edits. A save names the revision the
 * edits began from, so settings saved elsewhere meanwhile answer it with a conflict instead of being overwritten.
 */
function useDraft<T extends {revision: number}, E>(data: T, reloads: number, save: Save<T>, warn: (text: string) => void,
  initial: (data: T) => E) {
  const fresh = () => ({edit: initial(data), revision: data.revision, seen: data, reloads, edited: false});
  const [draft, setDraft] = useState(fresh);
  // Counts edits, so a save that returns can tell whether the editor holds edits made after it was sent.
  const edits = useRef(0);
  if (draft.seen !== data || draft.reloads !== reloads) {
    // Newer saved settings replace the editor only when it holds no edits, or after a Reload.
    const restart = data.revision !== draft.revision && (!draft.edited || draft.reloads !== reloads);
    setDraft(restart ? fresh() : {...draft, seen: data, reloads});
  }
  const stale = draft.edited && data.revision !== draft.revision;
  useEffect(() => {
    if (stale) warn(STALE);
  }, [stale, data]);
  return {
    edit: draft.edit,
    change(update: (edit: E) => E) {
      edits.current += 1;
      setDraft(old => ({...old, edit: update(old.edit), edited: true}));
    },
    submit(body: object) {
      const sent = edits.current;
      void save({revision: draft.revision, ...body}, result => {
        // Edits made while the save was in flight stay unsaved, and the note says so.
        const newer = edits.current !== sent;
        setDraft(old => ({...old, revision: result.revision, seen: result, edited: newer}));
        return newer;
      });
    },
  };
}

/** Remove one row by its id. Focus moves to the row that takes its place, else the one before it, else Add. */
function removeRow<R extends {id: string}>(event: MouseEvent<HTMLButtonElement>, list: R[], id: string,
  update: (change: (list: R[]) => R[]) => void) {
  // The second click of a double click lands on the next row's button once this row is gone.
  if (event.detail > 1) return;
  const form = event.currentTarget.form;
  const index = list.findIndex(row => row.id === id);
  const next = list[index + 1] ?? list[index - 1];
  flushSync(() => update(rows => rows.filter(row => row.id !== id)));
  form?.querySelector<HTMLElement>(next ? `[data-row="${next.id}"] :is(input, textarea)` : "[data-add]")?.focus();
}

function LossForm({ data, reloads, warn, save, saving }: {data: Global; reloads: number; warn: (value:string)=>void;
  save: Save<Global>; saving: boolean}) {
  const draft = useDraft(data, reloads, save, warn, saved => ({
    age: String(saved.max_age_seconds),
    limits: Object.entries(saved.limits).map(([unit, amount]): LimitRow => ({id: rowId(), unit, amount})),
  }));
  const {age, limits} = draft.edit;
  const setLimits = (change: (list: LimitRow[]) => LimitRow[]) => draft.change(edit => ({...edit, limits: change(edit.limits)}));
  const setLimit = (id: string, item: Partial<LimitRow>) => setLimits(list => list.map(row => row.id === id ? {...row, ...item} : row));
  return <form onSubmit={event => {
    event.preventDefault();
    if (saving) return warn(IN_PROGRESS);
    if (new Set(limits.map(row => row.unit)).size !== limits.length ||
        limits.some(({unit, amount}) => !/^(pUSD|[A-Z][A-Z0-9]{1,11})$/.test(unit) ||
          !decimal.test(amount) || !/[1-9]/.test(amount))) {
      return warn("Use each currency once with a positive decimal amount.");
    }
    draft.submit({max_age_seconds: Number(age), limits: Object.fromEntries(limits.map(row => [row.unit, row.amount]))});
  }}>
    <label>Maximum observation age in seconds
      <input type="number" min="1" max="604800" required value={age} onChange={event => {
        const value = event.target.value;
        draft.change(edit => ({...edit, age: value}));
      }} />
    </label>
    {limits.map((row, i) => <div className="kbot-risk__line" key={row.id} data-row={row.id}>
      <label>Currency {i+1}<input required maxLength={12} value={row.unit}
        onChange={event => setLimit(row.id, {unit: event.target.value})} /></label>
      <label>Loss amount {i+1}<input inputMode="decimal" required value={row.amount}
        onChange={event => setLimit(row.id, {amount: event.target.value})} /></label>
      <button type="button" onClick={event => removeRow(event, limits, row.id, setLimits)}>Remove limit {i+1}</button>
    </div>)}
    <button type="button" data-add disabled={limits.length>=32}
      onClick={()=>setLimits(list => [...list, {id: rowId(), unit: "USD", amount: ""}])}>Add loss limit</button>
    <button type="submit" aria-disabled={saving}>Save loss limits</button>
  </form>;
}

function FamilyForm({ data, reloads, warn, save, saving }: {data: Family; reloads: number; warn:(value:string)=>void;
  save: Save<Family>; saving: boolean}) {
  const draft = useDraft(data, reloads, save, warn, saved => saved.limits.map((g): GroupEdit => ({
    id: rowId(), ids: g.events.join("\n"), markets: String(g.max_markets), limits: g.max_loss,
  })));
  const groups = draft.edit;
  const change = (id: string, item: Partial<GroupEdit>) => draft.change(list => list.map(g => g.id === id ? {...g, ...item} : g));
  return <form onSubmit={event => {
    event.preventDefault();
    if (saving) return warn(IN_PROGRESS);
    const limits = [];
    for (const g of groups) {
      const events = keys(g.ids);
      if (!events.length || events.length > 32 || events.some(id=>!/^(kalshi|polymarket):[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$/.test(id)) ||
         new Set(events).size !== events.length || units(events).some(u=>!decimal.test(g.limits[u] ?? ""))) {
        return warn("Use 1 to 32 distinct provider event IDs per family and nonnegative decimal caps.");
      }
      limits.push({events, max_markets:Number(g.markets), max_loss:Object.fromEntries(units(events).map(u=>[u,g.limits[u]]))});
    }
    draft.submit({limits});
  }}>
    {groups.map((g,i) => <fieldset key={g.id} data-row={g.id}>
      <legend>Family {i+1}</legend>
      <label>Event IDs {i+1}<textarea required rows={2} value={g.ids} onChange={e=>change(g.id, {ids: e.target.value})} /></label>
      <div className="kbot-risk__line">
        <label>Market cap {i+1}<input required type="number" min="0" max="10000" value={g.markets}
          onChange={e=>change(g.id, {markets: e.target.value})} /></label>
        {units(keys(g.ids)).map(unit=><label key={unit}>{unit} cap {i+1}
          <input required inputMode="decimal" value={g.limits[unit] ?? ""}
            onChange={e=>change(g.id, {limits: {...g.limits, [unit]: e.target.value}})} />
        </label>)}
      </div>
      <button type="button" onClick={event => removeRow(event, groups, g.id, draft.change)}>Remove family {i+1}</button>
    </fieldset>)}
    <button type="button" data-add disabled={groups.length>=64}
      onClick={()=>draft.change(list => [...list, {id: rowId(), ids: "", markets: "", limits: {}}])}>Add event family</button>
    <button type="submit" aria-disabled={saving}>Save event families</button>
  </form>;
}

function unidentified(item: Unidentified) {
  return <li key={JSON.stringify(item)}>{label(providerNames, item.provider, item.provider)} market {item.market} in
    run {item.run} {identitySteps[item.reason](item.run)}</li>;
}

export function RiskControls({ refreshKey, onChange }: { refreshKey: number; onChange:()=>void }) {
  const [reload, setReload] = useState(0);
  const refresh = refreshKey + reload;
  const guards = useReport<Guards>("protections", refresh, "");
  const loss = useReport<Global>("global-loss", refresh, "Loss limits saved", onChange);
  const family = useReport<Family>("family-risk", refresh, "Event families saved", onChange);
  const unknown = family.value?.unknown_markets ?? [];
  return <div className="kbot-risk">
    <button type="button" onClick={()=>setReload(n=>n+1)}>Refresh risk checks</button>
    <h3>Spot entry protections</h3>
    <p>Last recorded check for each active paper run. A lock releases on a qualifying bar. Exits stay available.</p>
    {guards.notice}
    {guards.value?.runs.length === 0 && <p>No armed spot runs.</p>}
    {guards.value?.runs.map((r,i)=><p key={i}>{r.venue} · {r.pair} · {r.pack} · {guardStatus(r)}
      {r.bar_ms !== null && <> · {new Date(r.bar_ms).toLocaleString()}</>}
      {r.locks.map((lock,j)=><span key={j}><br />{label(ruleNames, lock.rule)} until {new Date(lock.resume_ms).toLocaleString()}
        {lock.reason === UNVERIFIED && " · closed trade not verified"}</span>)}
    </p>)}
    <h3>Global paper loss</h3>
    <p>Each currency has its own limit. A loss at the limit or missing valuation for that currency freezes new entries everywhere. Saving runs the check immediately. Release a freeze in Operations.</p>
    {loss.notice}
    {loss.value && <>
      <p>{loss.value.frozen ? "New entries frozen" : "No freeze at last check"}</p>
      {!Object.keys(loss.value.limits).length && <p>No saved loss limits.</p>}
      {Object.entries(loss.value.usage).map(([unit,row])=><LossRow key={unit} unit={unit} row={row}
        limit={loss.value!.limits[unit]} left={loss.value!.fresh_for_ms?.[unit]} sent={loss.sent} />)}
    </>}
    {loss.draft && <fieldset><legend>Currency limits</legend>
      <LossForm data={loss.draft} reloads={loss.reloads} save={loss.request} warn={loss.warn} saving={loss.saving}/>
    </fieldset>}
    <h3>Event family risk</h3>
    <p>Group related outcomes across venues. Caps include open cost, fees, losses and reserved buys. Use one event ID per line, such as kalshi:RAIN or polymarket:234. New buys must fit every applicable cap.</p>
    {family.notice}
    {family.value && <>
      {(family.value.unknown_units.length > 0 || unknown.length > 0) && <div className="kbot-risk__callout">
        {family.value.unknown_units.map(u=><p key={u}>{u} exposure unknown</p>)}
        {unknown.length > 0 && <ul>{unknown.slice(0, SHOWN).map(unidentified)}</ul>}
        {unknown.length > SHOWN && <details>
          <summary>{unknown.length - SHOWN} more {unknown.length - SHOWN === 1 ? "market" : "markets"} without a usable event identity</summary>
          <ul>{unknown.slice(SHOWN).map(unidentified)}</ul>
        </details>}
      </div>}
      {family.value.families.map(f=><p key={f.event}>{f.event} · {f.loss ?? "Unknown"} {f.unit} · {f.markets ?? "Unknown"} markets</p>)}
      {!family.value.limits.length && <p>No saved event families.</p>}
      {family.value.limits.map((g,i)=>{
        const used = family.value!.usage[i];
        return <p key={i}>Family {i+1} · {g.events.join(", ")}<br />
          {used.markets ?? "Unknown"} of {g.max_markets} markets
          {Object.entries(g.max_loss).map(([u,max])=><span key={u}> · {used.loss?.[u] ?? "Unknown"} of {max} {u}</span>)}
          {used.breach && <> · {label(familyNames, used.breach)}</>}
        </p>;
      })}
    </>}
    {family.draft && <fieldset><legend>Family limits</legend>
      <FamilyForm data={family.draft} reloads={family.reloads} save={family.request} warn={family.warn}
        saving={family.saving}/>
    </fieldset>}
  </div>;
}
