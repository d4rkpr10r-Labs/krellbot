import { useEffect, useRef } from "react";
import { plainTime } from "../../components/format/timeFormat";

export type DecisionMarker = {
  source: "paper" | "replay";
  kind: "signal" | "intent" | "fill" | "stop_change" | "refusal";
  action: string;
  at_ms: number;
  input_index: number;
  price?: string | null;
  qty?: string | null;
  trigger?: string | null;
  trigger_bar_ts?: number | null;
  from?: string;
  to?: string;
};

function describe(marker: DecisionMarker) {
  const detail = [marker.source === "paper" ? "Paper" : "Replay", marker.kind.replaceAll("_", " "),
    marker.action.replaceAll("_", " ")];
  if (marker.kind === "fill") {
    detail.push((marker.qty ?? "unknown quantity") + " at " + (marker.price ?? "unknown price"));
    if (marker.action === "stop" && marker.source === "paper") {
      detail.push("trigger " + (marker.trigger ?? "unknown"),
        "trigger bar " + (marker.trigger_bar_ts ? plainTime(marker.trigger_bar_ts).text : "unknown"));
    }
  }
  if (marker.kind === "stop_change") detail.push((marker.from ?? "unknown") + " → " + (marker.to ?? "unknown"));
  return detail.join(" · ");
}

type Props = {
  bars: { bar_ts: number; markers?: DecisionMarker[] }[];
  start: number;
  active: number;
  open: (input: number) => void;
};

export function DecisionMarkers({ bars, start, active, open }: Props) {
  const track = useRef<HTMLDivElement>(null);
  const current = useRef<HTMLDivElement>(null);
  useEffect(() => {
    // Keep the selected bar in the timeline, without scrolling the page away from a deep link.
    if (current.current && track.current) {
      const node = current.current;
      track.current.scrollLeft = node.offsetLeft - (track.current.clientWidth - node.offsetWidth) / 2;
    }
  }, [start, active]);
  if (!bars.some(bar => bar.markers?.length)) return <p>No recorded markers in this window.</p>;
  return <section aria-label="Decision markers">
    <h5>Decision markers</h5>
    <p>Open a marker to inspect its input bar and rule. Paper fills appear on the accounting tick.
      Replay fills appear on the execution bar.</p>
    <div className="kbot-decision-track" ref={track}>
      {bars.map(({ bar_ts, markers }, offset) => {
        const index = start + offset;
        const time = plainTime(bar_ts);
        return <div key={bar_ts} aria-current={index === active ? "true" : undefined}
          ref={index === active ? current : null}>
          <strong>Bar {index}</strong> <time dateTime={time.iso ?? undefined}>{time.text}</time>
          {markers?.map((event, i) => <button key={i} type="button" data-kind={event.kind}
            onClick={() => open(event.input_index)}>
            {describe(event)} · Input {event.input_index}
          </button>)}
        </div>;
      })}
    </div>
  </section>;
}
