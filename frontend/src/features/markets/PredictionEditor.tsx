import { useEffect, useId, useRef, useState, type FormEvent } from "react";
import { EventSummary } from "../paper/RunSummary";
import { PROVIDERS, type Provider } from "./client";
import { downloadPack, PackRules, type PredictionPack } from "./PredictionPack";

type EntryKind = NonNullable<PredictionPack["entry"]>["kind"];
export type Setup = "manual" | EntryKind | "pack";
type Sizing = "fixed" | NonNullable<PredictionPack["risk"]["sizing"]>["kind"];
type Validated = { pack: PredictionPack; capital: string };

const decimal = { type: "number", inputMode: "decimal", min: "0.000001", max: "1000000", step: "0.000001" } as const;
const price = { ...decimal, max: "0.999999" };

function localTime(ms?: number) {
  if (ms === undefined || ms < 0 || ms > 253402300799999) return "";
  return new Date(ms - new Date(ms).getTimezoneOffset() * 60_000).toISOString().slice(0, -1);
}

// Keep an imported instant, including its milliseconds and any daylight-saving
// ambiguity, when the operator leaves the original local clock value alone.
function instant(text: string, original?: number) {
  const parsed = new Date(text).getTime();
  return original !== undefined && parsed === new Date(localTime(original)).getTime() ? original : parsed;
}

function buildPack(form: FormData, market: PredictionPack["market"], setup: Setup, original?: PredictionPack) {
  const value = (name: string) => String(form.get(name) ?? "");
  const amount = (name: string) => {
    const text = value(name).replace(/^\./, "0.");
    if (text && !/^(0|[1-9]\d{0,6})(\.\d{1,6})?$/.test(text)) {
      throw new Error("Use plain decimal numbers with at most six decimal places and no leading zeroes.");
    }
    return text;
  };
  const capital = amount("capital");
  const risk: PredictionPack["risk"] = {
    per_run_capital: capital, per_market_capital: amount("per_market_capital") || capital,
    per_order_contracts: amount("quantity"), max_loss: amount("max_loss") || capital, max_open_markets: 1,
  };
  for (const field of ["category_capital", "daily_loss", "take_profit", "stop_loss"] as const) {
    if (value(field)) risk[field] = amount(field);
  }
  if (value("sizing") === "percent") risk.sizing = { kind: "percent", percent: amount("percent") };
  if (value("sizing") === "kelly") risk.sizing = { kind: "kelly", fraction: amount("fraction") };
  const forecast = {
    probability_yes: amount("probability_yes"), source: value("source"), input_version: value("input_version"),
    as_of_ms: instant(value("observed"), original?.forecast.as_of_ms),
    expires_at_ms: instant(value("expires"), original?.forecast.expires_at_ms),
  };
  const duration = forecast.expires_at_ms - forecast.as_of_ms;
  if (!Number.isFinite(duration) || duration <= 0 || duration > 30 * 86400000) {
    throw new Error("Set the expiry after observation and within 30 days of it.");
  }
  const pack: PredictionPack = {
    schema_version: 2, asset_class: "event_contract", id: value("run_id"), market, forecast,
    minimum_edge: amount("minimum_edge"), leg_policy: "best_edge", risk,
  };
  const leg = value("leg") === "no" ? "no" : "yes";
  if (setup === "threshold") pack.entry = { kind: setup, leg, max_price: amount("max_price") };
  if (setup === "closing_window") pack.entry = { kind: setup, minutes: Number(value("minutes")) };
  if (setup === "mean_reversion") pack.entry = { kind: setup, leg, lookback: Number(value("lookback")), drop: amount("drop") };
  return pack;
}

// Keep untouched forecast forms on the original wire format. Once validated
// or customized, arm the complete pack so the exported revision is exact.
function armBody(pack: PredictionPack, simple: boolean): Record<string, unknown> {
  if (!simple) return { pack };
  const { probability_yes, source, as_of_ms, expires_at_ms } = pack.forecast;
  return {
    run_id: pack.id, ...pack.market, probability_yes, source: source.trim(), as_of_ms, expires_at_ms,
    minimum_edge: pack.minimum_edge, capital: pack.risk.per_run_capital, quantity: pack.risk.per_order_contracts,
  };
}

function EntryFields({ setup, entry, busy }: { setup: Setup; entry?: PredictionPack["entry"]; busy: boolean }) {
  if (setup === "manual") return <p className="market-note">The strategy chooses the side with the strongest positive edge after fees, using your estimate and the available asks.</p>;
  if (setup === "pack") return null;
  return <fieldset disabled={busy}>
    <legend>Entry rule</legend>
    <p className="market-note">{setup === "threshold" ? "Buy the chosen side only when its best ask is at or below your price."
      : setup === "closing_window" ? "Compare both sides only within the specified time before close."
      : "Wait for the chosen ask to fall below its average over earlier checks by at least the specified amount."}
      {" "}Your forecast must still clear the minimum edge after fees.</p>
    {setup !== "closing_window" && <label>Contract side
      <select name="leg" defaultValue={entry && "leg" in entry ? entry.leg : "yes"}>
        <option value="yes">YES</option><option value="no">NO</option>
      </select>
    </label>}
    {setup === "threshold" && <label>Maximum ask<input {...price} name="max_price" required defaultValue={entry?.kind === setup ? entry.max_price : "0.45"} /></label>}
    {setup === "closing_window" && <label>Minutes before close<input name="minutes" required type="number" min="1" max="43200" defaultValue={entry?.kind === setup ? entry.minutes : 60} /></label>}
    {setup === "mean_reversion" && <>
      <label>Previous quotes<input name="lookback" required type="number" min="2" max="50" defaultValue={entry?.kind === setup ? entry.lookback : 3} /></label>
      <label>Minimum drop from average<input {...price} name="drop" required defaultValue={entry?.kind === setup ? entry.drop : "0.03"} /></label>
    </>}
  </fieldset>;
}

function RiskFields({ busy, original, provider }: { busy: boolean; original?: PredictionPack; provider: Provider }) {
  const risk = original?.risk;
  const [sizing, setSizing] = useState<Sizing>(risk?.sizing?.kind ?? "fixed");
  const limits = risk && (risk.per_market_capital !== risk.per_run_capital || risk.max_loss !== risk.per_run_capital || risk.category_capital || risk.daily_loss);
  return <>
    <fieldset disabled={busy}><legend>Simulated account and risk limits</legend>
      <p className="market-note">Use a new run ID for a changed strategy. Each run has its own simulated {provider === "kalshi" ? "USD" : "pUSD"} balance. Fills depend on later depth, fees and the venue minimum.</p>
      <label>Run ID<input name="run_id" defaultValue={original?.id} required maxLength={64} pattern={"[a-z0-9][a-z0-9._\\-]{0,63}"} title="Up to 64 lowercase letters, numbers, dots, hyphens or underscores. Start with a letter or number." placeholder="weather-paper-1" /></label>
      <label>Paper capital (maximum run loss)<input {...decimal} name="capital" required defaultValue={risk?.per_run_capital ?? "100"} /></label>
      <label>Maximum contracts per order<input {...decimal} name="quantity" required min="0.01" step="0.01" defaultValue={risk?.per_order_contracts ?? "5"} /></label>
      <label>Position sizing
        <select name="sizing" value={sizing} onChange={event => setSizing(event.target.value as Sizing)}>
          <option value="fixed">Fixed contracts</option><option value="percent">Percent of balance</option><option value="kelly">Fractional Kelly</option>
        </select>
      </label>
      {sizing === "percent" && <label>Available cash (%)<input {...decimal} name="percent" max="100" required defaultValue={risk?.sizing?.kind === sizing ? risk.sizing.percent : "10"} /></label>}
      {sizing === "kelly" && <>
        <label>Kelly fraction (up to 1)<input {...decimal} name="fraction" max="1" required defaultValue={risk?.sizing?.kind === sizing ? risk.sizing.fraction : "0.25"} /></label>
        <p className="market-note">Kelly uses your probability and estimated cost to size a stake. A fraction of 0.25 takes a quarter of that stake, subject to your caps. An inaccurate estimate can oversize a position.</p>
      </>}
    </fieldset>
    <details open={!!limits}>
      <summary>Exposure and daily loss limits</summary>
      <fieldset disabled={busy}>
        <legend>Optional caps</legend>
        <p className="market-note">The smallest of paper capital, market capital and maximum loss funds this run. Blank market and loss caps follow paper capital.</p>
        <label>Capital per market<input {...decimal} name="per_market_capital" defaultValue={risk?.per_market_capital} /></label>
        <label>Maximum loss per run<input {...decimal} name="max_loss" defaultValue={risk?.max_loss} /></label>
        <p className="market-note">The strictest limits across armed and paused prediction runs apply, counting USD and pUSD at 1:1. Unclassified positions count toward every category. Open risk, fees and losses since midnight UTC use the daily allowance. Gains do not restore it.</p>
        <label>Category exposure limit<input {...decimal} name="category_capital" defaultValue={risk?.category_capital} /></label>
        <label>Daily loss limit<input {...decimal} name="daily_loss" defaultValue={risk?.daily_loss} /></label>
      </fieldset>
    </details>
    <details open={!!(risk?.take_profit || risk?.stop_loss)}>
      <summary>Take profit and stop loss</summary>
      <fieldset disabled={busy}>
        <legend>Optional exit prices</legend>
        <p className="market-note">Use absolute prices between 0 and 1. A check can trigger a sale when the held side’s best bid reaches the upper price or falls to the lower one. A later book must support the fill. With both blank, hold to settlement.</p>
        <label>Take profit bid<input {...price} name="take_profit" defaultValue={risk?.take_profit} /></label>
        <label>Stop loss bid<input {...price} name="stop_loss" defaultValue={risk?.stop_loss} /></label>
      </fieldset>
    </details>
  </>;
}

export function PredictionEditor({ provider, market, setup, original, canArm, blockedBy, busy, setBusy, arm, validate, onReplay }: {
  provider: Provider; market: string; setup: Setup; original?: PredictionPack; canArm: boolean; busy: boolean;
  blockedBy?: string;
  setBusy: (busy: boolean) => void;
  arm: (id: string, body: Record<string, unknown>) => Promise<void>;
  validate: (pack: PredictionPack) => Promise<string>;
  onReplay?: (pack: PredictionPack) => void;
}) {
  const id = useId();
  const [preview, setPreview] = useState<Record<string, string>>({});
  const [message, setMessage] = useState("");
  const [checked, setChecked] = useState<Validated | null>(null);
  const pending = useRef(false);
  const observed = useRef<HTMLInputElement>(null);
  const expiry = useRef<HTMLInputElement>(null);
  const forecast = original?.forecast;
  function invalidate() { setChecked(null); setMessage(""); }
  useEffect(invalidate, [setup]);

  function useCurrentHour() {
    if (!observed.current || !expiry.current) return;
    const now = Date.now();
    observed.current.value = localTime(now);
    expiry.current.value = localTime(now + 3_600_000);
    invalidate();
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const submitter = (event.nativeEvent as SubmitEvent).submitter;
    const start = submitter instanceof HTMLButtonElement && submitter.value === "arm";
    if (pending.current || setup === "pack" || (start && !canArm)) return;
    const form = new FormData(event.currentTarget);
    pending.current = true;
    setBusy(true);
    setMessage("");
    try {
      const pack = buildPack(form, { provider, market_id: market }, setup, original);
      if (!start) {
        setChecked(null);
        setChecked({ pack, capital: await validate(pack) });
        return;
      }
      const now = Date.now();
      if (pack.forecast.as_of_ms > now || pack.forecast.expires_at_ms <= now) {
        throw new Error("Use a current estimate to start a run. Older forecasts can still be saved or replayed.");
      }
      const simple = !original && !checked && setup === "manual" && pack.forecast.input_version === "manual-v1" &&
        !pack.risk.sizing && !["per_market_capital", "max_loss", "category_capital", "daily_loss", "take_profit", "stop_loss"].some(key => form.get(key));
      await arm(pack.id, armBody(pack, simple));
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Unable to confirm the paper strategy.");
    } finally { pending.current = false; setBusy(false); }
  }
  return <form hidden={setup === "pack"} className="market-arm" onSubmit={submit} onChange={event => {
    invalidate();
    const form = new FormData(event.currentTarget);
    setPreview(Object.fromEntries(["capital", "quantity", "minimum_edge", "probability_yes"].map(key => [key, String(form.get(key) ?? "")])));
  }}>
    {original && <p className="market-note">Editing a copy of {original.id}. Starting a new ID leaves the original run unchanged.</p>}
    <EntryFields key={setup} setup={setup} entry={original?.entry} busy={busy} />
    <fieldset disabled={busy}><legend>Your estimate</legend>
      <p id={id + "-estimate"} className="market-note">Enter 0.65 for a 65% chance of YES. The minimum edge is the extra value you require per contract after estimated fees.</p>
      <label>YES probability (0 to 1)<input {...decimal} name="probability_yes" aria-describedby={id + "-estimate"} required min="0" max="1" defaultValue={forecast?.probability_yes} /></label>
      <label>Minimum edge (0 to below 1)<input {...price} name="minimum_edge" aria-describedby={id + "-estimate"} required min="0" defaultValue={original?.minimum_edge ?? "0.02"} /></label>
      <label>Estimate source<input name="source" required maxLength={200} placeholder="e.g. My own forecast" defaultValue={forecast?.source} /></label>
      <p id={id + "-timing"} className="market-note market-heading">Enter local times up to 30 days apart. For replay, use a forecast known at the first observation.
        <button type="button" onClick={useCurrentHour}>Use now and expire in 1 hour</button>
      </p>
      <label>Estimate observed (local time)<input ref={observed} name="observed" aria-describedby={id + "-timing"} required type="datetime-local" step="any" defaultValue={localTime(forecast?.as_of_ms)} /></label>
      <label>Estimate expires (local time)<input ref={expiry} name="expires" aria-describedby={id + "-timing"} required type="datetime-local" step="any" defaultValue={localTime(forecast?.expires_at_ms)} /></label>
      <label>Forecast input version<input name="input_version" required maxLength={64} defaultValue={forecast?.input_version ?? "manual-v1"} /></label>
    </fieldset>
    <RiskFields busy={busy} original={original} provider={provider} />
    {setup === "manual" && <EventSummary provider={provider} market={market} canArm={canArm}
      probability={preview.probability_yes} edge={preview.minimum_edge} risk={{
        per_order_contracts: preview.quantity, per_market_capital: preview.capital,
        per_run_capital: preview.capital, max_loss: preview.capital,
      }} />}
    {message && <p role="alert">{message}</p>}
    {checked && <div className="market-result">
      <p role="status">Valid pack · {PROVIDERS[provider]} · {market} · Simulated allocation {checked.capital}</p>
      <PackRules pack={checked.pack} />
    </div>}
    <div className="market-controls">
      <button type="submit" value="validate" disabled={busy}>Validate pack</button>
      {checked && <button type="button" disabled={busy} onClick={() => downloadPack(checked.pack)}>Download pack</button>}
      {checked && onReplay && <button type="button" disabled={busy} onClick={() => onReplay(checked.pack)}>Use in replay</button>}
      <button className="market-arm--primary" type="submit" value="arm" disabled={busy || !canArm} aria-describedby={blockedBy}>Start paper run</button>
    </div>
    {busy ? <p className="market-note" role="status">Waiting for the workstation…</p>
      : !checked && <p className="market-note">Validate to save or replay a version 2 pack without starting a run.</p>}
  </form>;
}
