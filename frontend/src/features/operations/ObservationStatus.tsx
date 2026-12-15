import { useEffect, useState } from "react";

type LastPass = {
  status: "offline" | "error" | "observed";
  once: boolean; at_ms: number; fresh_for_ms: number;
  limits: { kalshi: number; polymarket: number }; spot_budget: number;
};
type Counts = {
  checked: number; captured: number; gaps: number; backlog: number;
  watched: number; unknown: number; shortfall: number; p95_ms: number | null;
};
type Report = (LastPass & (Counts | { status: "offline" | "error" })) | { status: "stale"; at_ms: number };

const base = ["status", "once", "at_ms", "fresh_for_ms", "limits", "spot_budget"];
const counts = ["checked", "captured", "gaps", "backlog", "watched", "unknown", "shortfall"] as const;
const whole = (n: number, max = 1_000_000) => Number.isSafeInteger(n) && n >= 0 && n <= max;
const exact = (data: object, keys: string[]) =>
  Object.keys(data).length === keys.length && keys.every(key => Object.hasOwn(data, key));

function valid(value: unknown): value is Report {
  if (!value || typeof value !== "object") return false;
  const data = value as LastPass & Counts;
  if (!whole(data.at_ms, 253402300799999) || !data.at_ms) return false;
  if ((value as Report).status === "stale") return exact(data, ["status", "at_ms"]);
  if (!whole(data.fresh_for_ms, 30000) || !data.fresh_for_ms || !whole(data.spot_budget, 10)
      || typeof data.once !== "boolean" || !data.limits || !exact(data.limits, ["kalshi", "polymarket"])
      || !Object.values(data.limits).every(n => whole(n, 100) && n > 0)) return false;
  if (data.status === "offline" || data.status === "error") return exact(data, base);
  if (data.status !== "observed" || !exact(data, [...base, ...counts, "p95_ms"])
      || !counts.every(key => whole(data[key]))
      || data.unknown > data.shortfall || data.shortfall > data.watched) return false;
  return data.unknown || !data.watched ? data.p95_ms === null
    : data.p95_ms !== null && whole(data.p95_ms, data.at_ms)
      && (data.p95_ms >= 30_000) === (data.shortfall > Math.floor(data.watched / 20));
}

/** A report shows what the worker last finished. Only the separate scheduler has an estimated next tick. */
export function ObservationStatus({ value }: { value: unknown }) {
  const data = valid(value) ? value : null;
  const at = data?.at_ms;
  const ttl = data && data.status !== "stale" ? data.fresh_for_ms : 0;
  const [expired, setExpired] = useState<number>();
  useEffect(() => {
    if (!at || !ttl) return;
    const timer = window.setTimeout(() => setExpired(at), ttl);
    return () => window.clearTimeout(timer);
  }, [at, ttl]);

  if (!data) return <p>Observation worker status unknown.</p>;
  const time = new Date(data.at_ms).toLocaleString();
  if (data.status === "stale" || data.at_ms === expired) {
    return <p>Observation worker · Stale report from {time}. Current status unknown.</p>;
  }
  return <div>
    <strong>{data.once ? "Single pass" : "Continuous worker"}</strong> · Last observation pass at {time}
    {" · "}{data.status === "error" ? "Check failed" : data.status === "offline" ? "Offline" : "Complete"}
    <div>Read limits per second · Kalshi {data.limits.kalshi} · Polymarket {data.limits.polymarket}
      {" · "}Spot budget {data.spot_budget} per exchange per pass</div>
    {data.status === "observed" && <>
      <div>At that pass · {data.checked} runs checked · {data.captured} books recorded · {data.gaps} gaps
        {" · "}{data.backlog} due and waiting</div>
      <div>Watched book age · p95 {data.p95_ms === null ? "unknown" : data.p95_ms + " ms"}
        {" · "}{data.shortfall} of {data.watched} outside target (under 30 s) · {data.unknown} unknown</div>
    </>}
    <div>Current process state unknown. Next estimates below use the hourly schedule only.</div>
  </div>;
}
