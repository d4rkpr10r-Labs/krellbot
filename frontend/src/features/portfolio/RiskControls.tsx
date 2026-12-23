import { useEffect, useRef, useState } from "react";
import { getCsrf } from "../../session";

type Limits = Record<string, string>;
type Group = { events: string[]; max_markets: number; max_loss: Limits };
type Counts = { markets: number | null; loss: Limits | null; breach: string | null };
type Family = { revision: number; limits: Group[]; usage: Counts[]; unknown_units: string[];
  families: { event: string; unit: string; loss: string | null; markets: number | null }[] };
type Global = { revision: number; max_age_seconds: number; limits: Limits; frozen: boolean;
  usage: Record<string, { state: string; loss: string | null }> };
type Lock = { rule: string; resume_ms: number; reason?: string };
type Guard = { pack: string; pair: string; venue: string; bar_ms: number | null; status: string;
  reason: string | null; locks: Lock[] };
type Guards = { runs: Guard[] };
type GroupEdit = { ids: string; markets: string; limits: Limits };
type Route = "protections" | "global-loss" | "family-risk";
// The server's fixed-point text: no exponent, no leading zeros, at most 12 decimal places.
const decimal = /^(0|[1-9]\d{0,17})(\.\d{1,12})?$/;
const units = (ids: string[]) => [...new Set(ids.map(id => id.startsWith("polymarket:") ? "pUSD" : "USD"))];
const keys = (input: string) => input.trim().split(/[\s,]+/).filter(Boolean);
const UNVERIFIED = "closed_trade_unverified";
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
const familyNames: Record<string,string> = {
  family_max_loss: "Loss cap exceeded", family_max_markets: "Market cap exceeded", family_risk_unknown: "Exposure unknown",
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

function failure(route: Route, status: number) {
  if (status === 409) return "Settings changed elsewhere. Reload before saving.";
  if (status === 400) return route === "global-loss" ? "Check the age, each currency and amount." : "Check the event IDs, caps and currencies.";
  return route === "protections" ? "Protection checks unavailable. Reload to try again."
    : "Status unavailable. Reload to check the saved limits.";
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
      typeof r.state === "string" && (r.loss === null || typeof r.loss === "string"));
  return Array.isArray(data.unknown_units) && Array.isArray(data.families) && Array.isArray(data.limits) &&
    Array.isArray(data.usage) && data.usage.length === data.limits.length &&
    data.families.every(row => typeof row?.event === "string") && data.limits.every(g => Array.isArray(g?.events)
      && Number.isSafeInteger(g.max_markets) && amounts(g.max_loss)) &&
    data.usage.every(row => row?.loss === null || amounts(row?.loss));
}

function useReport<T>(route: Route, refresh: number, saved: string, changed?: () => void) {
  // The last report read, kept for the editor so a failed refresh never drops unsaved edits.
  const [value, setValue] = useState<T>();
  // Whether the last read succeeded. Only a confirmed read shows status.
  const [current, setCurrent] = useState(false);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const active = useRef<AbortController | null>(null);
  async function request(update?: object) {
    active.current?.abort();
    const controller = new AbortController();
    active.current = controller;
    const timer = setTimeout(() => controller.abort(), 10_000);
    setNote("");
    setBusy(true);
    try {
      const response = await fetch("/api/v1/paper/" + route, {
        method: update ? "PUT" : "GET", redirect: "error", credentials: "same-origin", cache: "no-store",
        signal: controller.signal,
        headers: update ? {"X-Krellbot-CSRF": getCsrf(), "Content-Type": "application/json"} : {},
        body: update ? JSON.stringify(update) : undefined,
      });
      if (active.current !== controller) return;
      if (!response.ok) {
        if (!update) setCurrent(false);
        setNote(failure(route, response.status));
        return;
      }
      const data = await response.json();
      if (active.current !== controller) return;
      if (!validReport(route, data)) {
        throw new Error("Invalid report");
      }
      setValue(data);
      setCurrent(true);
      if (update) {
        setNote(saved);
        changed?.();
      }
    } catch {
      if (active.current === controller) {
        if (!update) setCurrent(false);
        setNote(route === "protections" ? failure(route, 0) : "Could not confirm the current settings. Reload before continuing.");
      }
    } finally {
      clearTimeout(timer);
      if (active.current === controller) setBusy(false);
    }
  }
  useEffect(() => {
    void request();
    return () => { active.current?.abort(); active.current = null; };
  }, [route, refresh]);
  const notice = <>
    {busy && <p role="status">Checking…</p>}
    {note && <p role={note === saved ? "status" : "alert"}>{note}</p>}
    {note !== saved && note && <button type="button" onClick={() => void request()}>Reload</button>}
  </>;
  return {value: current ? value : undefined, draft: value, notice, busy, request, warn:setNote};
}

function LossForm({ data, warn, save }: {data: Global; warn: (value:string)=>void; save:(body:object)=>void}) {
  const [age, setAge] = useState(String(data.max_age_seconds));
  const [limits, setLimits] = useState(Object.entries(data.limits));
  return <form onSubmit={event => {
    event.preventDefault();
    if (new Set(limits.map(([unit]) => unit)).size !== limits.length ||
        limits.some(([unit, amount]) => !/^(pUSD|[A-Z][A-Z0-9]{1,11})$/.test(unit) ||
          !decimal.test(amount) || !/[1-9]/.test(amount))) {
      return warn("Use each currency once with a positive decimal amount.");
    }
    save({revision: data.revision, max_age_seconds: Number(age), limits: Object.fromEntries(limits)});
  }}>
    <label>Maximum observation age in seconds
      <input type="number" min="1" max="604800" required value={age} onChange={event=>setAge(event.target.value)} />
    </label>
    {limits.map(([unit, amount], i) => <div className="kbot-risk__line" key={i}>
      <label>Currency {i+1}<input required maxLength={12} value={unit} onChange={event =>
        setLimits(limits.map((entry,j)=> i===j ? [event.target.value,amount] : entry))} /></label>
      <label>Loss amount {i+1}<input inputMode="decimal" required value={amount} onChange={event =>
        setLimits(limits.map((entry,j)=> i===j ? [unit,event.target.value] : entry))} /></label>
      <button type="button" onClick={()=>setLimits(limits.filter((_,j)=>i!==j))}>Remove limit {i+1}</button>
    </div>)}
    <button type="button" disabled={limits.length>=32} onClick={()=>setLimits([...limits, ["USD",""]])}>Add loss limit</button>
    <button type="submit">Save loss limits</button>
  </form>;
}

function FamilyForm({ data, warn, save }: {data: Family; warn:(value:string)=>void; save:(body:object)=>void}) {
  const [groups, setGroups] = useState<GroupEdit[]>(() => data.limits.map(g => ({
    ids:g.events.join("\n"), markets:String(g.max_markets), limits:g.max_loss,
  })));
  function change(i:number, item:GroupEdit) {
    setGroups(groups.map((g,j)=>j===i ? item : g));
  }
  return <form onSubmit={event => {
    event.preventDefault();
    const limits = [];
    for (const g of groups) {
      const events = keys(g.ids);
      if (!events.length || events.length > 32 || events.some(id=>!/^(kalshi|polymarket):[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$/.test(id)) ||
         new Set(events).size !== events.length || units(events).some(u=>!decimal.test(g.limits[u] ?? ""))) {
        return warn("Use 1 to 32 distinct provider event IDs per family and nonnegative decimal caps.");
      }
      limits.push({events, max_markets:Number(g.markets), max_loss:Object.fromEntries(units(events).map(u=>[u,g.limits[u]]))});
    }
    save({revision:data.revision, limits});
  }}>
    {groups.map((g,i) => <fieldset key={i}>
      <legend>Family {i+1}</legend>
      <label>Event IDs {i+1}<textarea required rows={2} value={g.ids} onChange={e=>change(i,{...g,ids:e.target.value})} /></label>
      <div className="kbot-risk__line">
        <label>Market cap {i+1}<input required type="number" min="0" max="10000" value={g.markets}
          onChange={e=>change(i,{...g,markets:e.target.value})} /></label>
        {units(keys(g.ids)).map(unit=><label key={unit}>{unit} cap {i+1}
          <input required inputMode="decimal" value={g.limits[unit] ?? ""}
            onChange={e=>change(i,{...g,limits:{...g.limits,[unit]:e.target.value}})} />
        </label>)}
      </div>
      <button type="button" onClick={()=>setGroups(groups.filter((_,j)=>i!==j))}>Remove family {i+1}</button>
    </fieldset>)}
    <button type="button" disabled={groups.length>=64}
      onClick={()=>setGroups([...groups,{ids:"",markets:"",limits:{}}])}>Add event family</button>
    <button type="submit">Save event families</button>
  </form>;
}

export function RiskControls({ refreshKey, onChange }: { refreshKey: number; onChange:()=>void }) {
  const [reload, setReload] = useState(0);
  const refresh = refreshKey + reload;
  const guards = useReport<Guards>("protections", refresh, "");
  const loss = useReport<Global>("global-loss", refresh, "Loss limits saved", onChange);
  const family = useReport<Family>("family-risk", refresh, "Event families saved", onChange);
  return <div className="kbot-risk">
    <button type="button" onClick={()=>setReload(n=>n+1)} disabled={loss.busy || family.busy || guards.busy}>Refresh risk checks</button>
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
      {Object.entries(loss.value.usage).map(([unit,row])=><p key={unit}>
        {unit} · loss {row.loss ?? "unknown"} · limit {loss.value!.limits[unit] ?? "unknown"} · {label(lossStates, row.state)}
      </p>)}
    </>}
    {loss.draft && <fieldset disabled={loss.busy}><legend>Currency limits</legend>
      <LossForm key={loss.draft.revision} data={loss.draft} save={loss.request} warn={loss.warn}/>
    </fieldset>}
    <h3>Event family risk</h3>
    <p>Group related outcomes across venues. Caps include open cost, fees, losses and reserved buys. Use one event ID per line, such as kalshi:RAIN or polymarket:234. New buys must fit every applicable cap.</p>
    {family.notice}
    {family.value && <>
      {family.value.unknown_units.map(u=><p key={u} role="alert">{u} exposure unknown</p>)}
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
    {family.draft && <fieldset disabled={family.busy}><legend>Family limits</legend>
      <FamilyForm key={family.draft.revision} data={family.draft} save={family.request} warn={family.warn}/>
    </fieldset>}
  </div>;
}
