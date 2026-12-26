import type { MouseEvent } from "react";
import { plainTime } from "../../components/format/timeFormat";
import type { DecisionMarker } from "./DecisionMarkers";

/** A leg the stored backtest recorded on a bar, as its fills file keeps it. */
export type BacktestFill = { side: string; price: string; qty: string; is_stop: boolean };
/** The stored backtest on one listed bar (`bars[].backtest`); `fills` is null when the record is not complete. */
export type BacktestBar = { signal: string; fills: BacktestFill[] | null };
export type BacktestSetting = {
  name: string; backtest: string | number | null; replay: string | number | null; same: boolean | null;
};
/** The stored backtest lane of a paged comparison (`comparison.backtest`); `last_bar_ms` is the run's last bar. */
export type BacktestLane = {
  status: string; reason: string | null; fills_complete: boolean; settings: BacktestSetting[]; last_bar_ms: number | null;
};

type Side = { signal: string | null; position: string | null } | null;
type Bar = { bar_ts: number; paper: Side; replay: Side; backtest?: BacktestBar | null; markers?: DecisionMarker[] };
/** One lane on one bar; `absent` when the lane is known to have no bar there, so nothing is drawn. */
type Reading = { signal: string | null; filled: boolean; text: string; absent?: boolean };

const REASONS: Record<string, string> = {
  runs_not_read: "Research runs were not read.",
  no_research_run: "No research run of this pack is stored.",
  other_dataset: "No research run of this pack used the replayed data.",
  no_stored_trace: "The linked research run kept no bar-by-bar record.",
  unverified: "The stored research run failed its checks.",
  unreadable: "The stored research run could not be read.",
};
const SETTINGS: Record<string, string> = {
  pack: "Pack", data: "Data", engine_version: "Engine", first_evaluated_ms: "First evaluated bar",
  first_traded_ms: "First traded bar", starting_cash: "Starting cash", fee_bps: "Fee (bps)",
  slippage_bps: "Slippage (bps)", slippage_mult: "Slippage multiplier",
};
const UNKNOWN: Reading = { signal: null, filled: false, text: "unknown on this bar" };
const absent = (text: string): Reading => ({ signal: null, filled: false, text, absent: true });

const EXPECTED = Object.keys(SETTINGS);
const label = (setting: BacktestSetting) => SETTINGS[setting.name] ?? setting.name;

function value(name: string, item: string | number | null) {
  if (item === null) return "unknown";
  return name.endsWith("_ms") && typeof item === "number" ? plainTime(item).text : String(item);
}

function backtest(row: Bar, last: number | null): Reading {
  const bar = row.backtest;
  if (!bar) return last !== null && row.bar_ts > last ? absent("after the run's last bar") : UNKNOWN;
  const legs = bar.fills;
  // Named as the replay's fill markers name them.
  const fills = legs === null ? "fills unknown" : !legs.length ? "no fill" : legs.map(leg =>
    (leg.is_stop ? "stop" : leg.side === "buy" ? "entry" : "exit") + " " + leg.qty + " at " + leg.price).join(" · ");
  return { signal: bar.signal, filled: !!legs?.length, text: bar.signal + " · " + fills };
}

function recorded(row: Bar, source: "paper" | "replay"): Reading {
  const side = row[source];
  if (!side) return absent(source === "paper" ? "no tick on this bar" : "no bar");
  // A paper tick that cannot be read as one evaluation has no position and no markers.
  if (side.position === null) return UNKNOWN;
  // Fills sit on the bar the decision markers place them on.
  const fills = Array.isArray(row.markers) ? row.markers.filter(m => m.source === source && m.kind === "fill") : null;
  const text = fills === null ? "fills unknown" : !fills.length ? (source === "paper" ? "no fill recorded" : "no fill")
    : fills.map(m => m.action + " " + (m.qty ?? "unknown quantity") + " at " + (m.price ?? "unknown price")).join(" · ");
  return { signal: side.signal, filled: !!fills?.length, text: side.signal + " · " + text };
}

function Mark({ reading }: { reading: Reading }) {
  if (reading.absent) return null;
  return <>
    {reading.signal === null ? <path d="M-5 0H5" stroke="var(--muted)" strokeWidth="2" />
      : reading.signal === "entry" ? <path d="M-5 4L0-5 5 4Z" fill="var(--text)" />
      : reading.signal === "exit" ? <path d="M-5-4L0 5 5-4Z" fill="none" stroke="var(--text)" strokeWidth="1.5" />
      : <circle r="2" fill="var(--muted)" />}
    {reading.filled && <circle r="9" fill="none" stroke="var(--text)" strokeWidth="1.5" />}
  </>;
}

type Props = { bars: Bar[]; start: number; active: number; lane?: BacktestLane; open: (index: number) => void };

/**
 * The listed page's bars on one time axis, one lane per mode, and one cursor: the panel's selected bar.
 * Only the page is drawn. The slider is the control; a click on a lane picks the nearest bar.
 */
export function SynchronizedModes({ bars, start, active, lane, open }: Props) {
  const current = bars[active - start];
  if (!current) return null;
  const stored = lane?.status === "shown" && Array.isArray(lane.settings) ? lane : null;
  const last = typeof stored?.last_bar_ms === "number" ? stored.last_bar_ms : null;
  const first = bars[0].bar_ts;
  const span = bars[bars.length - 1].bar_ts - first;
  // Where a bar sits along a lane, as a fraction of its width.
  const at = (row: Bar) => span > 0 ? (row.bar_ts - first) / span : 0.5;
  const percent = (row: Bar) => at(row) * 100 + "%";
  const lanes: Array<[string, ((row: Bar) => Reading) | null]> = [
    ["Backtest", stored ? row => backtest(row, last) : null],
    ["Paper", row => recorded(row, "paper")],
    ["Replay", row => recorded(row, "replay")],
  ];
  const settings = stored?.settings ?? [];
  const differs = settings.filter(setting => setting.same === false);
  const unknown = settings.filter(setting => setting.same !== true && setting.same !== false);
  // "Same" needs every setting the replay is compared on, each read once, and nothing else.
  const complete = settings.length === EXPECTED.length
    && EXPECTED.every(name => settings.filter(setting => setting.name === name).length === 1);
  const pick = (event: MouseEvent<SVGSVGElement>) => {
    const bounds = event.currentTarget.getBoundingClientRect();
    const x = bounds.width ? (event.clientX - bounds.left) / bounds.width : 0.5;
    const nearest = bars.reduce((best, row, i) => Math.abs(x - at(row)) < Math.abs(x - at(bars[best])) ? i : best, 0);
    open(start + nearest);
  };
  return <section className="kbot-sync" aria-label="Three modes on one time axis">
    <h4>Backtest, paper and replay</h4>
    <p>Backtest is the linked research run as stored. Paper is this run's ticks. Replay is the backtest of
      {" "}this run's bars. All three are simulated, never market performance.</p>
    {!stored ? <p>Backtest unavailable · {REASONS[lane?.reason ?? ""] ?? "Unknown reason."}</p> : <>
      {differs.length > 0 && <p>Differs from the replay: {differs.map(setting => label(setting) + " (backtest "
        + value(setting.name, setting.backtest) + ", replay " + value(setting.name, setting.replay) + ")").join("; ")}.
        {" "}The lanes can differ for that reason alone.</p>}
      {unknown.length > 0 && <p>Unknown, so not compared: {unknown.map(label).join(", ")}.</p>}
      {!complete ? <p>Not every setting could be compared, so the lanes are not called the same.</p>
        : !differs.length && !unknown.length && <p>Same pack, data, engine, first evaluated and first traded bar,
          {" "}starting cash, fee and slippage as the replay.</p>}
      {last !== null && last < bars[bars.length - 1].bar_ts && <p>The backtest ends at {plainTime(last).text}, so
        {" "}it has no later bar. Its end changes no bar before it.</p>}
      {!stored.fills_complete && <p>The run's fill record is not complete, so a bar without a recorded fill
        {" "}reads unknown.</p>}
    </>}
    <p aria-hidden="true">▲ entry · ▽ exit · • flat or warmup · ○ fill · – unknown · blank: no tick or bar there</p>
    {lanes.map(([name, read]) => <div className="kbot-sync__lane" key={name}>
      <p><strong>{name}</strong> · {read ? read(current).text : "unavailable"}</p>
      <svg className="kbot-sync__track" aria-hidden="true" focusable="false" onClick={pick}>
        <line x1="0" x2="100%" y1="50%" y2="50%" stroke="var(--line)" />
        <line x1={percent(current)} x2={percent(current)} y1="0" y2="100%" stroke="var(--accent)" strokeWidth="2" />
        {read && bars.map(row => <svg key={row.bar_ts} x={percent(row)} y="50%" overflow="visible">
          <Mark reading={read(row)} />
        </svg>)}
      </svg>
    </div>)}
    <label className="kbot-sync__cursor">Shared bar
      <input type="range" min={start} max={start + bars.length - 1} step={1} value={active}
        aria-valuetext={"Bar " + active + " · " + plainTime(current.bar_ts).text}
        onChange={event => open(Number(event.currentTarget.value))} />
    </label>
    {stored && <details>
      <summary>Backtest settings beside the replay</summary>
      <dl>{stored.settings.map(setting => <div key={setting.name}>
        <dt>{label(setting)}</dt>
        <dd>Backtest {value(setting.name, setting.backtest)} · Replay {value(setting.name, setting.replay)}
          {" "}· {setting.same === null ? "unknown" : setting.same ? "same" : "differs"}</dd>
      </div>)}</dl>
    </details>}
  </section>;
}
