import { plainTime } from "../../components/format/timeFormat";
import type { DecisionMarker } from "./DecisionMarkers";

export type HistoricalBar = {
  bar_ts: number;
  signal: string;
  fills: { side: string; qty: string; price: string; is_stop: boolean }[] | null;
};

type Bar = {
  bar_ts: number;
  paper: { signal: string; action?: string | null } | null;
  replay: { signal: string } | null;
  backtest?: HistoricalBar | null;
  markers?: DecisionMarker[];
};

const modes = ["Backtest", "Paper", "Replay"] as const;
type Mode = typeof modes[number];

function events(row: Bar, mode: Mode) {
  if (mode === "Backtest") {
    const bar = row.backtest;
    if (!bar || bar.bar_ts !== row.bar_ts) return null;
    return { signal: bar.signal, fills: bar.fills?.map(leg =>
      (leg.is_stop ? "stop" : leg.side) + " " + leg.qty + " at " + leg.price) };
  }
  const source = mode === "Paper" ? "paper" : "replay";
  const bar = row[source];
  if (!bar || (source === "paper" && row.paper?.action === null)) return null;
  const fills = row.markers?.filter(event => event.source === source && event.kind === "fill")
    .map(event => event.action + " " + (event.qty ?? "unknown size") + " at " + (event.price ?? "unknown price"));
  return { signal: bar.signal, fills };
}

type Props = { bars: Bar[]; start: number; active: number; open: (index: number) => void };

export function SynchronizedModes({ bars, start, active, open }: Props) {
  const current = bars[active - start];
  const duration = bars[bars.length - 1].bar_ts - bars[0].bar_ts;
  const x = (row: Bar) => duration ? 12 + 576 * (row.bar_ts - bars[0].bar_ts) / duration : 300;
  const time = plainTime(current.bar_ts);
  return <section aria-label="Synchronized modes" className="kbot-sync">
    <h5>Three simulations · bar {active} · <time dateTime={time.iso ?? undefined}>{time.text}</time></h5>
    <p>Triangles show signals. A ring marks a fill. A dash means the bar is unavailable.
      Paper fills use the accounting tick. Starting balances and quantities can differ.</p>
    {modes.map(mode => {
      const reading = events(current, mode);
      return <div key={mode}>
        <strong>{mode}</strong>
        <svg viewBox="0 0 600 32" role="img" aria-label={mode + " events by bar time"}
          onClick={event => {
            const bounds = event.currentTarget.getBoundingClientRect();
            const at = (event.clientX - bounds.left) * 600 / bounds.width;
            const nearest = bars.reduce((best, row, i) => Math.abs(at - x(row)) < Math.abs(at - x(bars[best])) ? i : best, 0);
            open(start + nearest);
          }}>
          <line x1="0" x2="600" y1="16" y2="16" stroke="var(--line)" />
          <rect x={x(current) - 10} y="0" width="20" height="32" fill="var(--focus-ring)" opacity="0.3" />
          {bars.map(row => {
            const entry = events(row, mode);
            return <g key={row.bar_ts} transform={`translate(${x(row)} 16)`}>
              <title>{plainTime(row.bar_ts).text} · {entry?.signal ?? "unavailable"}</title>
              {!entry ? <path d="M-5 0H5" stroke="var(--muted)" strokeWidth="2" />
                : entry.signal === "entry" ? <path d="M-5 4 L0 -5 5 4Z" fill="var(--seafoam)" />
                : entry.signal === "exit" ? <path d="M-5 -4 L0 5 5 -4Z" fill="var(--coral)" />
                : <circle r="2" fill="var(--muted)" />}
              {!!entry?.fills?.length && <circle r="8" fill="none" stroke="var(--text)" strokeWidth="2" />}
            </g>;
          })}
        </svg>
        <p>{!reading ? mode + " unavailable" : reading.signal + " · " +
          (reading.fills ? reading.fills.join(" · ") || "No recorded fill" : "Fills unavailable")}</p>
      </div>;
    })}
    <label>Shared bar cursor
      <input type="range" min={start} max={start + bars.length - 1} value={active}
        aria-valuetext={"Bar " + active + " · " + time.text}
        onChange={e => open(e.currentTarget.valueAsNumber)} />
    </label>
  </section>;
}
