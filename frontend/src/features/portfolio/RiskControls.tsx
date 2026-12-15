import { useEffect, useRef, useState } from "react";
import { getCsrf } from "../../session";

type Limits = Record<string, string>;
type Group = { events: string[]; max_markets: number; max_loss: Limits };
type Counts = { markets: number | null; loss: Limits | null; breach: string | null };
type Family = { revision: number; limits: Group[]; usage: Counts[]; unknown_units: string[];
  families: { event: string; unit: string; loss: string | null; markets: number | null }[] };
type Global = { revision: number; max_age_seconds: number; limits: Limits; frozen: boolean;
  fresh_for_ms?: Record<string,number|null>; usage: Record<string, { state: string; loss: string | null }> };
type Guards = { runs: { pack: string; pair: string; venue: string; bar_ms: number | null; status: string;
  locks: {rule: string; resume_ms: number}[] }[] };
type GroupEdit = { ids: string; markets: string; limits: Limits };
const decimal = /^\d+(\.\d{1,12})?$/;
const units = (ids: string[]) => [...new Set(ids.map(id => id.startsWith("polymarket:") ? "pUSD" : "USD"))];
const keys = (input: string) => input.trim().split(/[\s,]+/).filter(Boolean);
const guardNames: Record<string, string> = {
  clear: "Clear at last check", locked: "New buys held", not_configured: "No pack protections",
  cooldown: "Cooldown", drawdown_lock: "Drawdown", low_profit_lock: "Low profit", stoploss_guard: "Stop-loss guard",
};
const familyNames: Record<string,string> = {
  family_max_loss: "Loss cap exceeded", family_max_markets: "Market cap exceeded", family_risk_unknown: "Exposure unknown",
};

function validReport(route:string, data:Record<string,unknown>) {
  if (data?.schema_version !== 1) return false;
  const map = (x:unknown):x is Record<string,unknown> => x !== null && typeof x === "object" && !Array.isArray(x);
  const amounts = (x:unknown) => map(x) && Object.values(x).every(a => typeof a === "string");
  if (route === "protections") return Array.isArray(data.runs) && data.runs.every(row => typeof row?.pack === "string"
    && typeof row.venue === "string" && typeof row.pair === "string" && Array.isArray(row.locks)
    && row.locks.every((l:unknown) => map(l) && typeof l.rule === "string" && Number.isSafeInteger(l.resume_ms)));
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

function useReport<T>(route: string, refresh: number, saved: string, changed?: () => void) {
  const [value, setValue] = useState<T>();
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [requested, setRequested] = useState(0);
  const current = useRef<AbortController | null>(null);
  async function request(update?: object) {
    current.current?.abort();
    const controller = new AbortController();
    current.current = controller;
    const started = Date.now();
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
      if (current.current !== controller) return;
      if (!response.ok) {
        if (!update) setValue(undefined);
        setNote(response.status === 409 ? "Settings changed elsewhere. Reload before saving."
          : response.status === 400 ? "Check the units, amounts and event IDs."
          : "Status unavailable. Reload to check the saved limits.");
        return;
      }
      const data = await response.json();
      if (current.current !== controller) return;
      if (!validReport(route, data)) {
        throw new Error("Invalid report");
      }
      setRequested(started);
      setValue(data);
      if (update) {
        setNote(saved);
        changed?.();
      }
    } catch {
      if (current.current === controller) {
        if (!update) setValue(undefined);
        setNote("Could not confirm the current settings. Reload before continuing.");
      }
    } finally {
      clearTimeout(timer);
      if (current.current === controller) setBusy(false);
    }
  }
  useEffect(() => {
    void request();
    return () => { current.current?.abort(); current.current = null; };
  }, [route, refresh]);
  const notice = <>
    {busy && <p role="status">Checking…</p>}
    {note && <p role={note === saved ? "status" : "alert"}>{note}</p>}
    {note !== saved && note && <button type="button" onClick={() => void request()}>Reload</button>}
  </>;
  return {value, requested, notice, busy, request, warn:setNote};
}

function LossReading({ data, unit, requested }: {data: Global; unit: string; requested: number}) {
  // Start before the request to avoid extending an observation by network latency.
  const [, refresh] = useState(0);
  const lifetime = data.fresh_for_ms?.[unit];
  const elapsed = Date.now() - requested;
  const known = lifetime === null || (typeof lifetime === "number" && Number.isSafeInteger(lifetime) &&
    lifetime >= 0 && lifetime <= data.max_age_seconds * 1000);
  const row = data.usage[unit];
  const timed = typeof lifetime === "number" && known;
  useEffect(() => {
    if (!timed || elapsed < 0 || elapsed >= lifetime) return;
    const check = () => refresh(n => n + 1);
    const timer = window.setTimeout(check, lifetime - elapsed);
    document.addEventListener("visibilitychange", check);
    return () => {
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", check);
    };
  }, [timed, lifetime, elapsed]);
  const state = row?.state === "stale" ? "stale"
    : !row || !known || elapsed < 0 || !["clear", "breach"].includes(row.state) ||
      typeof row.loss !== "string" || !/^\d+(\.\d+)?$/.test(row.loss) ? "unknown"
    : timed && elapsed >= lifetime ? "stale" : row.state;
  return <p>{state === "unknown" || state === "stale" ? "Unknown" : row.loss} of {data.limits[unit]} {unit} · {state}</p>;
}

function LossForm({ data, warn, save }: {data: Global; warn: (value:string)=>void; save:(body:object)=>void}) {
  const [age, setAge] = useState(String(data.max_age_seconds));
  const [limits, setLimits] = useState(Object.entries(data.limits));
  return <form onSubmit={event => {
    event.preventDefault();
    if (new Set(limits.map(([unit]) => unit)).size !== limits.length ||
        limits.some(([unit, amount]) => !/^(pUSD|[A-Z][A-Z0-9]{1,11})$/.test(unit) ||
          !decimal.test(amount) || Number(amount) <= 0)) {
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
    {guards.value?.runs.map((r,i)=><p key={i}>{r.venue} · {r.pair} · {r.pack} · {guardNames[r.status] ?? "Unknown"}
      {r.bar_ms !== null && <> · {new Date(r.bar_ms).toLocaleString()}</>}
      {r.locks.map(lock=><span key={lock.rule}><br />{guardNames[lock.rule]} until {new Date(lock.resume_ms).toLocaleString()}</span>)}
    </p>)}
    <h3>Global paper loss</h3>
    <p>Each currency has its own limit. A loss at the limit or missing valuation for that currency freezes new entries everywhere. Saving runs the check immediately. Release a freeze in Operations.</p>
    {loss.notice}
    {loss.value && <>
      <p>{loss.value.frozen ? "New entries frozen" : "No freeze at last check"}</p>
      {!Object.keys(loss.value.limits).length && <p>No saved loss limits.</p>}
      {Object.keys(loss.value.limits).map(unit =>
        <LossReading key={unit} data={loss.value!} unit={unit} requested={loss.requested} />)}
      <fieldset disabled={loss.busy}><legend>Currency limits</legend>
        <LossForm key={loss.value.revision} data={loss.value} save={loss.request} warn={loss.warn}/>
      </fieldset>
    </>}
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
          {used.breach && <> · {familyNames[used.breach] ?? "Unknown"}</>}
        </p>;
      })}
      <fieldset disabled={family.busy}><legend>Family limits</legend>
        <FamilyForm key={family.value.revision} data={family.value} save={family.request} warn={family.warn}/>
      </fieldset>
    </>}
  </div>;
}
