import { useEffect, useRef } from "react";
import { plainTime } from "../../components/format/timeFormat";

/** One recorded event, on the bar it was recorded on, as a paged comparison lists it (`bars[].markers`). */
export type DecisionMarker = {
  source: "paper" | "replay";
  kind: "signal" | "intent" | "fill" | "stop_change" | "refusal";
  action: string;
  rule: string;
  input_index: number;
  price?: string | null;
  qty?: string | null;
  trigger?: string | null;
  trigger_bar_ts?: number | null;
  crossed_index?: number | null;
  stop_set_index?: number | null;
  from?: string;
  to?: string;
  text?: string;
};

const KIND: Record<string, string> = {
  signal: "Signal", intent: "Intent", fill: "Fill", stop_change: "Stop change", refusal: "Refusal",
};

const words = (code: string) => code.replaceAll("_", " ");

/** The marker's own words, which are also its accessible name. */
function describe(marker: DecisionMarker) {
  const parts = [marker.source === "paper" ? "Paper" : "Replay", KIND[marker.kind] ?? words(marker.kind)];
  if (marker.kind === "stop_change") {
    parts.push("raised from " + (marker.from ?? "unknown") + " to " + (marker.to ?? "unknown"));
  } else {
    parts.push(words(marker.action));
  }
  if (marker.kind === "refusal" && marker.text) parts.push(marker.text);
  if (marker.kind === "fill") {
    parts.push((marker.qty ?? "unknown quantity") + " at " + (marker.price ?? "unknown price"));
    if (marker.trigger !== undefined) parts.push("trigger " + (marker.trigger ?? "unknown"));
  }
  parts.push("Rule " + words(marker.rule), "Input bar " + marker.input_index);
  return parts.join(" · ");
}

type Props = {
  bars: { bar_ts: number; markers?: DecisionMarker[] }[];
  start: number;
  active: number;
  open: (index: number) => void;
};

export function DecisionMarkers({ bars, start, active, open }: Props) {
  const track = useRef<HTMLOListElement>(null);
  const current = useRef<HTMLLIElement>(null);
  useEffect(() => {
    // Keep the selected bar in view inside the timeline, without scrolling the page.
    if (current.current && track.current) {
      const node = current.current;
      track.current.scrollLeft = node.offsetLeft - (track.current.clientWidth - node.offsetWidth) / 2;
    }
  }, [start, active]);
  const jump = (index: number | null | undefined, label: string, missing: string) =>
    typeof index === "number"
      ? <button type="button" onClick={() => open(index)}>{label + index}</button>
      : <p>{missing}</p>;
  let body;
  if (!bars.every(bar => Array.isArray(bar.markers))) body = <p>Decision markers unavailable.</p>;
  else if (!bars.some(bar => bar.markers!.length)) body = <p>No markers recorded on these bars.</p>;
  else body = <ol className="kbot-decision-track" ref={track} aria-label="Bars on this page">
    {bars.map(({ bar_ts, markers }, offset) => {
      const index = start + offset;
      const time = plainTime(bar_ts);
      return <li key={bar_ts} aria-current={index === active ? "true" : undefined}
        ref={index === active ? current : null}>
        <strong>Bar {index}</strong>
        <span className="kbot-decision-track__time">Candle opened{" "}
          <time dateTime={time.iso ?? undefined}>{time.text}</time></span>
        {markers!.length > 0 && <ul>
          {markers!.map((marker, i) => <li key={i}>
            <button type="button" data-kind={marker.kind} onClick={() => open(marker.input_index)}>
              {describe(marker)}
            </button>
            {marker.kind === "fill" && marker.action === "stop" && <>
              {jump(marker.crossed_index, "Stop crossed on bar ", "Bar that crossed the stop unavailable")}
              {jump(marker.stop_set_index, "Stop set on bar ", "Bar that set the stop unavailable")}
            </>}
          </li>)}
        </ul>}
      </li>;
    })}
  </ol>;
  return <section aria-label="Decision markers">
    <h5>Decision markers</h5>
    <p>Open a marker to inspect its input bar and rule. Each bar shows when its candle opened, in this
      browser&apos;s time zone. Paper fills sit on the tick that accounted them, replay fills on the bar the
      backtest executed them.</p>
    {body}
  </section>;
}
