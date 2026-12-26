import { useEffect, useState } from "react";
import { plainTime } from "../../components/format/timeFormat";
import { PROVIDERS, type Provider } from "../markets/client";
import { useSnapshot } from "../markets/useSnapshot";
import { paperCoverage } from "./marketAvailability";
import coverage from "./paperCoverage.json";

type Spot = { venue: string; pair: string; timeframe: string; wizard?: boolean };
export type Schedule = {
  enabled: boolean | null;
  next_tick_ms: number | null;
  tick_interval_ms: number;
  prediction_offline: boolean;
  max_prediction_runs: number;
};
type Capabilities = {
  schema_version: string;
  scheduler: Schedule;
  last_checks: {
    spot: Array<{ venue: string; pair: string; last_check_ms: number }>;
    events: Array<{ provider: string; market_id: string; last_check_ms: number }>;
  };
};

export function useCapabilities(revision = 0) {
  const result = useSnapshot<Capabilities>("/api/v1/paper/capabilities", revision);
  return "value" in result && result.value?.schema_version === "1" ? result.value : null;
}

function when(ms: number | undefined): string {
  return ms && Number.isSafeInteger(ms) ? plainTime(ms).text : "unknown";
}

/** KRELL-SIGNAL-20261010. Static coverage can be inspected without reading a scheduler. */
export function SpotContract({ venue, pair, timeframe, wizard }: Spot) {
  const spec = paperCoverage(venue, pair, timeframe);
  if (!spec) return <p>Paper coverage unverified. Costs and checks are unknown for this selection.</p>;
  // A rate read from the venue's public terms during the run (HollaEx's hosted
  // tier one) has no figure here: it is named by its basis, never as a number.
  if (wizard && !spec.file_only) return <p data-testid="spot-contract">
    Public prices from {spec.source}. Simulated cost per buy or sale ·{" "}
    {spec.fee_bps === null ? `fee: ${spec.fee_basis}, from the venue's public terms (no figure known in advance),` : `${spec.fee_bps / 100}% fee`}
    {" "}and {spec.slippage_bps / 100}% price adjustment. Candle data cannot show how much was available.
  </p>;
  return <p data-testid="spot-contract">
    {venue} · {pair} · {timeframe} · {spec.source}.{" "}
    {spec.file_only ? "No automatic checks. Supply a candle file." : "Public candles, hourly checks if enabled."}{" "}
    {spec.fee_bps === null
      ? `Simulated fee: ${spec.fee_basis}, at the rate the venue's public terms give during the run (no figure known in advance);`
      : `Simulated taker fee ${spec.fee_bps} bps per side,`}
    {" "}{spec.slippage_bps} bps slippage per fill.
    {" "}100 bps = 1%. A bar cannot verify available size.
  </p>;
}

function SpotChecks({ venue, pair }: Spot) {
  const info = useCapabilities();
  const last = info?.last_checks?.spot?.find(row => row.venue === venue && row.pair === pair);
  const enabled = info?.scheduler?.enabled;
  return <p>
    {enabled === true ? "Scheduler enabled." : enabled === false ? "Scheduler off." : "Scheduler status unknown."}
    {" "}Last paper check for this pair · {when(last?.last_check_ms)}.
  </p>;
}

export function SpotStartContract(props: Spot) {
  const spec = paperCoverage(props.venue, props.pair, props.timeframe);
  return <div className="kbot-paper-contract">
    <SpotContract {...props} />
    {spec && !spec.file_only && <SpotChecks {...props} />}
  </div>;
}

type EventInput = { provider: Provider; market: string; closeTime: string | null };

export function EventContract({ provider, market, closeTime }: EventInput) {
  const spec = coverage.events[provider];
  return <div className="market-note" data-testid="event-contract">
    <p>{PROVIDERS[provider]} · {market} · Binary YES/NO snapshots from {spec.source.join(" and ")}.
      {" "}Estimated fees use the {spec.fee_basis}. Unknown fees block entry.
      {" "}A simulated fill needs enough depth in a later book within {spec.max_age_ms / 1000} seconds.</p>
    {closeTime && Number.isFinite(Date.parse(closeTime))
      ? <EventTiming provider={provider} market={market} closeTime={closeTime} />
      : <p>Close time unknown. Check the contract rules before relying on automatic checks.</p>}
  </div>;
}

// A deadline comparison needs the scheduler only when the provider gave a close.
function EventTiming({ provider, market, closeTime }: EventInput) {
  const [revision, setRevision] = useState(0);
  const info = useCapabilities(revision);
  const schedule = info?.scheduler;
  const last = info?.last_checks?.events?.find(row => row.provider === provider && row.market_id === market);
  const close = closeTime ? Date.parse(closeTime) : NaN;
  const next = schedule?.next_tick_ms;
  useEffect(() => {
    // One local read at the next slot. Never contact a venue, poll or retry a stale response.
    if (!next || !Number.isSafeInteger(next) || next <= Date.now() || schedule?.prediction_offline) return;
    // A slot is at most one period away. Two or more means a wrong clock, and a very long timer fires at once.
    if (next - Date.now() > 2 * (schedule?.tick_interval_ms ?? 0)) return;
    const timeout = setTimeout(() => setRevision(current => current + 1), next - Date.now());
    return () => clearTimeout(timeout);
  }, [next, schedule?.prediction_offline, schedule?.tick_interval_ms]);
  const estimate = schedule?.enabled === true && schedule.prediction_offline === false
    && typeof next === "number" && Number.isSafeInteger(next) && next > Date.now()
    && Number.isSafeInteger(schedule.max_prediction_runs) && schedule.max_prediction_runs > 0;
  return <>
    <p>Last paper check for this contract · {when(last?.last_check_ms)}.</p>
    {schedule?.prediction_offline === true ? <p>Public checks are offline.</p>
      : schedule?.enabled === false ? <p>Scheduler off. Check this market manually.</p>
      : estimate ? <>
        <p>Earliest scheduled check · {when(next)}. Up to {schedule.max_prediction_runs} runs per hour,
          least recently checked first. A busy provider can delay a check.</p>
        {close <= next && <p className="market-caution">This market closes before or at the earliest scheduled check. Check manually before close.</p>}
      </> : <p>Next automatic check unknown. Check the market manually.</p>}
  </>;
}
