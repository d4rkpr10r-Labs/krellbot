/**
 * Paper run health on Operations (O-02): each paper run's health and next
 * check, pushed over one authenticated event stream while the page is open.
 *
 * Health is the engine's own word for the run. Spot runs use paper health's
 * rule, so Run and Operations agree. A time the workstation cannot know
 * reads "—": the panel never makes one up. Deployments already shows each
 * spot run's last check, and the freeze panel shows the freeze, so neither
 * is repeated here. A pushed freeze change asks that panel to read again.
 *
 * Only a lost connection is announced. Routine pushes, every two seconds,
 * change the table without a word.
 *
 * Each reading also carries the last capture pass's record, shown in a panel
 * of its own after this one (CaptureStatus): it never changes what this
 * panel says, and a record that cannot be shown never hides this reading.
 * Nor does this panel change that one: a reading whose paper part cannot be
 * read still hands on its capture part.
 */
import { useEffect, useRef, useState, type JSX } from "react";
import { formatMarket } from "../../components/format/marketName";
import { plainTime } from "../../components/format/timeFormat";
import { PROVIDERS } from "../markets/client";
import { CaptureStatus, captureOf, type CaptureReading } from "./CaptureStatus";
import { ManualRunHealth, type OpenManual } from "./ManualRunHealth";
import { useEntryFreeze } from "./EntryFreeze";

const ENDPOINT = "/api/v1/operations/status";
/** With no readable push for this long, the reading is hidden as stale. */
export const SILENCE_MS = 20_000;
const READ_TIMEOUT_MS = 10_000;

const SPOT_HEALTH: Record<string, string> = {
  waiting: "No check yet",
  checked: "Checked",
  filled: "Simulated trade",
  held: "New buys held",
  paused: "New buys paused",
  blocked: "Needs attention",
  feed_error: "Feed error",
  check_incomplete: "Check incomplete",
  no_candles: "No candles yet",
  stale_candles: "Market data out of date",
  stale_rules: "Market rules out of date",
  stale_check: "Check overdue",
  refused: "Check refused",
  unavailable: "Unavailable",
  clock_error: "Clock error",
};
const EVENT_HEALTH: Record<string, string> = {
  waiting: "No check yet",
  checked: "Checked",
  stale: "Check overdue",
  refused: "Check refused",
  paused: "Paused",
  stopped: "Stopped",
  clock_error: "Clock error",
};

type Row = {
  venue: string;
  market: string;
  health: string;
  next_ms: number | null;
  file_only?: boolean;
  eligible?: boolean;
  last_ms?: number | null;
};
type Status = {
  manual?: unknown;
  schema_version: 1;
  as_of_ms: number;
  frozen: boolean;
  schedule: {
    enabled: boolean | null;
    error: boolean;
    offline: boolean;
    capacity: number;
    period_ms: number;
    next_tick_ms: number | null;
  };
  spot: Row[] | null;
  events: Row[] | null;
};
type Mode = "connecting" | "live" | "reconnecting" | "stopped";

/** A closed word from the server, or "Unknown": never an inherited property. */
const label = (words: Record<string, string>, key: string, fallback = "Unknown"): string =>
  Object.hasOwn(words, key) ? words[key]! : fallback;

const isStamp = (value: unknown): boolean =>
  value === null || (Number.isSafeInteger(value) && (value as number) > 0);

function isRows(rows: unknown, events: boolean): boolean {
  return rows === null || (Array.isArray(rows) && rows.every((row: Partial<Row> | null) =>
    typeof row?.venue === "string" && typeof row.market === "string" && typeof row.health === "string"
    && isStamp(row.next_ms)
    && (events ? typeof row.eligible === "boolean" && isStamp(row.last_ms) : typeof row.file_only === "boolean")));
}

/** A reading whose every field can be shown as it is. Anything else is not shown at all. */
export function readable(data: unknown): data is Status {
  const status = data as Partial<Status> | null;
  const schedule = status?.schedule;
  return status?.schema_version === 1 && Number.isSafeInteger(status.as_of_ms) && status.as_of_ms! > 0
    && typeof status.frozen === "boolean" && !!schedule
    && (schedule.enabled === null || typeof schedule.enabled === "boolean")
    && typeof schedule.error === "boolean" && typeof schedule.offline === "boolean"
    && Number.isSafeInteger(schedule.capacity) && schedule.capacity > 0
    && Number.isSafeInteger(schedule.period_ms) && schedule.period_ms > 0
    && isStamp(schedule.next_tick_ms)
    && isRows(status.spot, false) && isRows(status.events, true);
}

function Time({ ms }: { ms: number | null | undefined }): JSX.Element {
  const shown = plainTime(ms);
  return shown.iso === null ? <>{shown.text}</> : <time dateTime={shown.iso} title={shown.iso}>{shown.text}</time>;
}

function scheduleLine({ schedule }: Status): string {
  if (schedule.enabled === null) return "Automatic checks could not be read, so no next check is shown.";
  if (!schedule.enabled) return "Automatic checks are off, so no next check is shown.";
  const parts = [
    `Automatic checks every ${Math.round(schedule.period_ms / 60_000)} min.`,
    `Up to ${schedule.capacity} event runs per check.`,
  ];
  if (schedule.error) parts.push("The scheduler reported an error.");
  if (schedule.offline) parts.push("Event feeds are offline, so event runs show no next check.");
  return parts.join(" ");
}

function SpotRuns({ rows }: { rows: Row[] | null }): JSX.Element {
  if (rows === null) return <p className="kbot-ops__empty">Spot run health could not be read.</p>;
  if (rows.length === 0) return <p className="kbot-ops__empty">No paper spot runs.</p>;
  return (
    <div className="kbot-ops__scroll">
      <table className="kbot-ops__table" data-testid="ops-health-spot">
        <caption>Spot runs</caption>
        <thead>
          <tr><th scope="col">Market</th><th scope="col">Health</th><th scope="col">Next check</th></tr>
        </thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={i}>
              <td>{formatMarket({ venue: row.venue, pair: row.market })}</td>
              <td>{label(SPOT_HEALTH, row.health)}</td>
              <td>{row.file_only ? "Local files only" : <Time ms={row.next_ms} />}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function EventRuns({ rows }: { rows: Row[] | null }): JSX.Element {
  if (rows === null) return <p className="kbot-ops__empty">Event run health could not be read.</p>;
  if (rows.length === 0) return <p className="kbot-ops__empty">No paper event runs.</p>;
  return (
    <div className="kbot-ops__scroll">
      <table className="kbot-ops__table" data-testid="ops-health-events">
        <caption>Event runs</caption>
        <thead>
          <tr>
            <th scope="col">Market</th><th scope="col">Health</th>
            <th scope="col">Last check</th><th scope="col">Next check (estimate)</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={i}>
              <td>{label(PROVIDERS, row.venue, row.venue)} · {row.market}</td>
              <td>{label(EVENT_HEALTH, row.health)}</td>
              <td><Time ms={row.last_ms} /></td>
              <td>{row.eligible ? <Time ms={row.next_ms} /> : "Not due"}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

const CONNECTION: Record<Mode, string> = {
  connecting: "Connecting…",
  live: "Live",
  reconnecting: "Reconnecting…",
  stopped: "Updates stopped",
};

export function OperationsHealth({ onOpenManual }: { onOpenManual?: OpenManual } = {}): JSX.Element {
  const [attempt, setAttempt] = useState(0);
  const [mode, setMode] = useState<Mode>("connecting");
  const [status, setStatus] = useState<Status | null>(null);
  // The latest reading's capture part, or null when there is no current reading.
  const [capture, setCapture] = useState<CaptureReading | null>(null);
  const [once, setOnce] = useState(false);
  const [reading, setReading] = useState(false);
  const [readFailed, setReadFailed] = useState(false);
  const request = useRef<AbortController | null>(null);
  const heading = useRef<HTMLHeadingElement>(null);

  useEffect(() => {
    setStatus(null);
    setCapture(null);
    setOnce(false);
    if (typeof EventSource === "undefined") {
      setMode("stopped");
      return;
    }
    setMode("connecting");
    const source = new EventSource(ENDPOINT + "/events");
    let silence = 0;
    const stop = (): void => {
      window.clearTimeout(silence);
      source.close();
      setMode("stopped");
      setStatus(null);
      setCapture(null);
    };
    const wait = (): void => {
      window.clearTimeout(silence);
      silence = window.setTimeout(stop, SILENCE_MS);
    };
    wait();
    source.addEventListener("status", (event) => {
      let data: unknown = null;
      try {
        data = JSON.parse((event as MessageEvent<string>).data);
      } catch {
        // Not readable: handled below.
      }
      if (!readable(data)) {
        stop();
        setCapture(captureOf(data));
        return;
      }
      wait();
      setStatus(data);
      setCapture(captureOf(data));
      setOnce(false);
      setMode("live");
    });
    source.onerror = () => {
      // A closed stream is final. Otherwise the browser reconnects, and the
      // last reading stays, dated, until the silence limit hides it.
      if (source.readyState === EventSource.CLOSED) stop();
      else setMode((current) => (current === "live" ? "reconnecting" : current));
    };
    return () => {
      window.clearTimeout(silence);
      source.close();
    };
  }, [attempt]);

  useEffect(
    () => () => {
      request.current?.abort();
      request.current = null;
    },
    [],
  );

  // A freeze or release from any tab or process reaches the freeze panel on
  // the next push, not on its own next read.
  const freeze = useEntryFreeze();
  const engaged = freeze?.state?.engaged;
  const refreshFreeze = freeze?.refresh;
  const pushed = status !== null && !once ? status.frozen : undefined;
  const lastPushed = useRef(pushed);
  useEffect(() => {
    if (pushed === lastPushed.current) return;
    lastPushed.current = pushed;
    if (pushed !== undefined && engaged !== undefined && pushed !== engaged) refreshFreeze?.();
  }, [pushed, engaged, refreshFreeze]);

  async function readOnce(): Promise<void> {
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    const deadline = window.setTimeout(() => controller.abort(), READ_TIMEOUT_MS);
    setReading(true);
    setReadFailed(false);
    let data: unknown = null;
    try {
      const response = await fetch(ENDPOINT, {
        credentials: "same-origin", cache: "no-store", redirect: "error", signal: controller.signal,
      });
      data = response.ok ? await response.json() : null;
    } catch {
      data = null;
    } finally {
      window.clearTimeout(deadline);
    }
    if (request.current !== controller) return;
    request.current = null;
    setReading(false);
    if (readable(data)) {
      setStatus(data);
      setOnce(true);
    } else {
      setStatus(null);
      setReadFailed(true);
    }
    setCapture(captureOf(data));
  }

  function retry(): void {
    // The buttons go while the stream reconnects: keep keyboard focus in the panel.
    heading.current?.focus();
    request.current?.abort();
    request.current = null;
    setReading(false);
    setReadFailed(false);
    setAttempt((n) => n + 1);
  }

  const stopped = mode === "stopped";
  // A read announces only its own failure. It never repeats that live updates stopped.
  const notice = !stopped ? ""
    : readFailed ? "Health could not be read."
    : reading || once ? "" : "Live updates stopped.";
  return (
    <>
    <section
      className="kbot-ops__panel kbot-ops__health"
      aria-labelledby="ops-health-title"
      data-testid="ops-paper-health"
    >
      <div className="kbot-ops__panel-head">
        <h2 className="kbot-ops__panel-title" id="ops-health-title" ref={heading} tabIndex={-1}>Paper run health</h2>
        <span className="kbot-ops__health-connection" data-testid="ops-health-connection">
          {CONNECTION[mode]}
        </span>
      </div>
      <p className="kbot-ops__health-alert" role="status">{notice}</p>
      {stopped && (
        <div className="kbot-ops__row-actions">
          {/* Not disabled while reading: a disabled button would drop keyboard focus to the page. */}
          <button type="button" aria-disabled={reading} onClick={() => { if (!reading) void readOnce(); }}>
            {reading ? "Reading…" : "Read once"}
          </button>
          <button type="button" onClick={retry}>Retry updates</button>
        </div>
      )}
      {status ? (
        <>
          <p className="kbot-ops__health-summary">
            {once ? "Read once at " : "Read at "}<Time ms={status.as_of_ms} />. {scheduleLine(status)}
          </p>
          <SpotRuns rows={status.spot} />
          <EventRuns rows={status.events} />
          <ManualRunHealth value={status.manual} onOpen={onOpenManual} />
        </>
      ) : stopped && !reading ? (
        <p className="kbot-ops__empty">Health unknown.</p>
      ) : null}
    </section>
    <CaptureStatus pending={capture === null && !(stopped && !reading)} reading={capture} />
    </>
  );
}
