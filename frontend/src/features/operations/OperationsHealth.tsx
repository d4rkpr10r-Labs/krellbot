import { useEffect, useState } from "react";
import { ManualRunHealth, type OpenManual } from "./ManualRunHealth";
import { ObservationStatus } from "./ObservationStatus";

const endpoint = "/api/v1/operations/status";
const statuses = {
  clock_error: "Check the workstation clock", feed_error: "Feed unavailable",
  check_incomplete: "Incomplete", no_candles: "No candles", stop_error: "Stop failed",
  stale: "Stale", held: "Entries held", checked: "Checked", waiting: "Waiting",
  paused: "Paused", stopped: "Stopped", refused: "Refused", unknown: "Unknown",
};
type Check = {
  venue: string; market: string; health: keyof typeof statuses;
  file_only?: boolean; eligible?: boolean; last_ms: number | null; next_ms: number | null;
};
type Status = {
  observer?: unknown;
  manual?: unknown;
  schema_version: number; as_of_ms: number; frozen: boolean;
  schedule: {
    enabled: boolean | null; capacity: number; offline: boolean; error: boolean;
    next_tick_ms: number | null; period_ms: number;
  };
  spot: Check[] | null; events: Check[] | null;
};

const instant = (ms: number | null) => ms === null ? "Unknown" : new Date(ms).toLocaleString();

function valid(data: Status) {
  const stamp = (ms: number | null) => ms === null || (Number.isSafeInteger(ms) && ms > 0 && ms < 8.64e15);
  const schedule = data?.schedule;
  return data?.schema_version === 1 && data.as_of_ms !== null && stamp(data.as_of_ms)
    && typeof data.frozen === "boolean" && !!schedule && stamp(schedule.next_tick_ms)
    && (schedule.enabled === null || typeof schedule.enabled === "boolean")
    && typeof schedule.error === "boolean" && typeof schedule.offline === "boolean"
    && Number.isInteger(schedule.capacity) && schedule.capacity > 0
    && Number.isInteger(schedule.period_ms) && schedule.period_ms > 0
    && [data.spot, data.events].every(rows => rows === null || (Array.isArray(rows)
      && rows.every(row => typeof row?.market === "string" && typeof row.venue === "string"
        && typeof row.health === "string" && Object.hasOwn(statuses, row.health)
        && stamp(row.last_ms) && stamp(row.next_ms))))
    && (data.events === null || data.events.every(row => typeof row.eligible === "boolean"));
}

function Checks({ rows, spot }: { rows: Check[] | null; spot?: boolean }) {
  if (rows === null) return <li>{spot ? "Spot" : "Event"} checks unavailable</li>;
  if (!rows.length) return <li>{spot ? "No armed spot runs" : "No event runs"}</li>;
  return rows.map((row, i) => (
    <li key={i}>
      <strong>{row.venue} · {row.market}</strong>
      <span>{statuses[row.health]}</span>
      <span>{instant(row.last_ms)}</span>
      <span>{row.file_only ? "File only" : row.eligible === false ? "No check due" : instant(row.next_ms)}</span>
    </li>
  ));
}

export function OperationsHealth({onOpenManual}: {onOpenManual?: OpenManual} = {}) {
  const [attempt, retry] = useState(0);
  const [connected, setConnected] = useState<boolean | null>(null);
  const [status, setStatus] = useState<Status | null>(null);
  const [reading, setReading] = useState(false);
  useEffect(() => {
    setStatus(null);
    if (typeof EventSource === "undefined") {
      setConnected(false);
      return;
    }
    setConnected(null);
    const source = new EventSource(endpoint + "/events");
    let timeout: number;
    const close = () => {
      window.clearTimeout(timeout);
      source.close();
    };
    const fail = () => {
      close();
      setConnected(false);
      setStatus(null);
    };
    timeout = window.setTimeout(fail, 20000);
    source.onerror = () => {
      setStatus(null);
      if (source.readyState === EventSource.CLOSED) fail();
      else setConnected(null); // EventSource reconnects after the bounded stream ends.
    };
    source.onmessage = event => {
      try {
        const data = JSON.parse(event.data);
        if (!valid(data)) return fail();
        window.clearTimeout(timeout);
        timeout = window.setTimeout(fail, 20000);
        setStatus(data);
        setConnected(true);
      } catch { fail(); }
    };
    return close;
  }, [attempt]);

  async function read() {
    setReading(true);
    setStatus(null);
    try {
      const response = await fetch(endpoint, { cache: "no-store" });
      const data = response.ok && await response.json();
      if (valid(data)) setStatus(data);
    } catch { setStatus(null); }
    finally { setReading(false); }
  }

  const schedule = status?.schedule;
  return (
    <section className="kbot-ops__panel ops-paper-health" data-testid="ops-paper-health">
      <div className="kbot-ops__panel-head">
        <h2 className="kbot-ops__panel-title">Paper run health</h2>
        <span role="status">{connected ? "Updates connected" :
          connected === null ? "Connecting…" : "Updates unavailable"}</span>
      </div>
      {connected === false && (
        <div className="kbot-ops__panel-head">
          <button type="button" disabled={reading} onClick={read}>Read status once</button>
          <button type="button" disabled={reading} onClick={() => retry(n => n + 1)}>Retry updates</button>
        </div>
      )}
      {schedule && status ? (
        <>
          <div>
            {connected ? "Run data at" : "One-time snapshot at"} {instant(status.as_of_ms)}
            {" · "}{status.frozen ? "New entries frozen" : "Entry freeze off"}
          </div>
          <div>
            Schedule {schedule.enabled === null ? "unknown" : schedule.enabled ? "on" : "off"}
            {schedule.error && " · Scheduler error"}
            {schedule.enabled && <> · Next tick around {instant(schedule.next_tick_ms)}</>}
            {" · "}{schedule.period_ms / 60000} min interval
            {" · "}{schedule.capacity} event checks per tick
            {status.events && <> · {status.events.filter(row => row.eligible).length} eligible</>}
            {schedule.offline && " · Event feeds offline"}
          </div>
          <ObservationStatus value={status.observer} />
          {status.spot?.length === 0 && status.events?.length === 0 && <p>No scheduled runs.</p>}
          <ul>
            <li><strong>Market</strong><strong>Health</strong><strong>Last check</strong><strong>Next estimate</strong></li>
            <Checks rows={status.spot} spot />
            <Checks rows={status.events} />
          </ul>
          <ManualRunHealth value={status.manual} onOpen={onOpenManual} />
        </>
      ) : connected === false && !reading && "Current status unknown"}
    </section>
  );
}
