import { ForwardQuotes } from "./ForwardQuotes";
import { MakerReplay } from "./MakerReplay";
import { DepthFill } from "./DepthFill";
import { useEffect, useRef, useState } from "react";
import { getCsrf } from "../../session";
import { plainTime } from "../../components/format/timeFormat";

type Market = { venue: string; pair: string };
type Observation = {
  sequence: number;
  observed_ms: number;
  source_sequence: string | null;
  gap: string | null;
};
type Item = Market & { recent: Observation[] };
type Coverage = {
  schema_version: string;
  items: Item[];
  pass?: { captured: number; gaps: number; backlog: Record<string, number> };
};

const gaps: Record<string, string> = {
  provider_unavailable: "Public read failed",
  invalid_book: "Invalid book",
  source_regression: "Exchange sequence went backwards",
  missed_interval: "Missed interval before this snapshot",
};

export function SpotRecorder(market: Market) {
  const [open, setOpen] = useState(false);
  return (
    <details onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary>Record watched pairs</summary>
      {open && <Recording {...market} />}
    </details>
  );
}

function Recording({ venue, pair }: Market) {
  const [view, setView] = useState<Coverage | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const active = useRef<AbortController | null>(null);

  async function request(action = "read", market?: Market) {
    const controller = new AbortController();
    active.current = controller;
    setBusy(true);
    setError("");
    const read = action === "read";
    const url = "/api/v1/paper/spot-books" + (read ? "" : "?" + new URLSearchParams({ action, ...market }));
    try {
      const response = await fetch(url, {
        signal: controller.signal,
        method: read ? "GET" : "POST",
        credentials: "same-origin",
        redirect: "error",
        headers: read ? {} : { "X-Krellbot-CSRF": getCsrf() },
      });
      if (!response.ok) throw new Error();
      const result = (await response.json()) as Coverage;
      if (
        result.schema_version !== "1" ||
        !Array.isArray(result.items) ||
        result.items.some((row) => !Array.isArray(row.recent))
      )
        throw new Error();
      if (!controller.signal.aborted) setView(result);
    } catch {
      if (!controller.signal.aborted) {
        setView(null);
        setError("Recordings unavailable. Check the pair and refresh.");
      }
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  }
  useEffect(() => {
    void request();
    return () => active.current?.abort();
  }, []);
  return (
    <div>
      <p>
        Watch up to 64 pairs. Each manual pass reads up to two due pairs per venue. Pairs become due after 15
        seconds. Stopping keeps the recording.
      </p>
      <p>
        For watch-only capture, open Markets → Local book age and include watched pairs.
        The separate command-line observation worker accepts <code>--spot-budget</code> from 0 to 10 per
        exchange. It also checks existing prediction paper runs. Freeze new entries to prevent simulated buys.
      </p>
      <button type="button" disabled={busy} className="kbot-paper-runs__action" onClick={() => request()}>
        Refresh recordings
      </button>
      {error && <p role="alert">{error}</p>}
      {pair && <ForwardQuotes key={venue+":"+pair} venue={venue} pair={pair}/>}
      {view && (
        <>
          <button
            type="button"
            className="kbot-paper-runs__action"
            disabled={
              busy ||
              !pair ||
              view.items.length >= 64 ||
              view.items.some((i) => i.venue === venue && i.pair === pair)
            }
            onClick={() => request("watch", { venue, pair })}
          >
            Watch pair
          </button>
          <button
            type="button"
            className="kbot-paper-runs__action"
            disabled={busy || view.items.length === 0}
            onClick={() => request("capture")}
          >
            Record due books
          </button>
          {view.pass && (
            <p role="status">
              {view.pass.captured} snapshots · {view.pass.gaps} gaps ·{" "}
              {Object.values(view.pass.backlog).reduce((a, b) => a + b, 0)} still due
            </p>
          )}
          {view.items.map((item) => (
            <div key={item.venue + ":" + item.pair}>
              <h4>
                {item.venue} {item.pair} · Last five observations
              </h4>
              {item.recent.length > 0 && <DepthFill item={item} key={item.recent.at(-1)?.sequence} />}
              {item.recent.length >= 2 && <MakerReplay item={item} key={"maker-" + item.recent.at(-1)?.sequence} />}
              {item.recent.length === 0 ? (
                <p>No observations yet.</p>
              ) : (
                <ul>
                  {item.recent.map((r) => (
                    <li key={r.sequence}>
                      #{r.sequence} · {plainTime(r.observed_ms).text} · Exchange sequence{" "}
                      {r.source_sequence ?? "unknown"} · {r.gap ? (gaps[r.gap] ?? "Unknown gap") : "Snapshot"}
                    </li>
                  ))}
                </ul>
              )}
              <button
                type="button"
                disabled={busy}
                className="kbot-paper-runs__action"
                onClick={() => request("unwatch", { venue: item.venue, pair: item.pair })}
              >
                Stop watching {item.venue} {item.pair}
              </button>
            </div>
          ))}
        </>
      )}
    </div>
  );
}
