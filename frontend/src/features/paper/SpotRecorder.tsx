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
// A null recording was written by another version or is damaged. It is never shown as empty.
type Item = Market & { recent: Observation[] | null };
type Coverage = {
  schema_version: string;
  items: Item[];
  pass?: { captured: number; gaps: number; backlog: Record<string, number>; busy: string[] };
};

const gaps: Record<string, string> = {
  provider_unavailable: "Public read failed",
  invalid_book: "Invalid book",
  read_failed: "Read failed or arrived out of order",
  source_regression: "Exchange sequence went backwards",
  missed_interval: "Missed interval before this snapshot",
};

function refusal(status: number, code: unknown) {
  // Only Tailscale answers 401: it no longer knows this login, as after a restart.
  if (status === 401) return "This page's session has ended. Reload the page and log in again.";
  if (code === "remote_read_only")
    return "This Tailscale session is read-only, so it can't change or record watched pairs. Use a local session on this computer.";
  if (code === "prediction_offline")
    return "Offline mode is on, so no books are read. The watch list and recordings stay as they are.";
  if (status === 403) return "This page's session has ended. Reload the page, then try again.";
  return "Recordings unavailable. Check the pair and refresh.";
}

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
      if (!response.ok) {
        const code = response.status === 403 ? (await response.json().catch(() => null))?.code : null;
        throw new Error(refusal(response.status, code));
      }
      const result = (await response.json()) as Coverage;
      if (
        result.schema_version !== "1" ||
        !Array.isArray(result.items) ||
        result.items.some((row) => row.recent !== null && !Array.isArray(row.recent))
      )
        throw new Error(refusal(200, null));
      if (!controller.signal.aborted) setView(result);
    } catch (failure) {
      if (!controller.signal.aborted) {
        setView(null);
        setError(failure instanceof Error && failure.message ? failure.message : refusal(0, null));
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
        Watch up to 64 pairs. Each manual pass reads up to two due pairs per venue from public data. Pairs
        become due after 15 seconds. Stopping keeps the recording. Paper runs and orders never use it.
      </p>
      <p>
        For continuous capture, the observation worker accepts <code>--spot-budget</code> from 0 to 10 per
        exchange. It also checks existing prediction paper runs. Freeze new entries to prevent simulated buys.
      </p>
      <button type="button" disabled={busy} className="kbot-paper-runs__action" onClick={() => request()}>
        Refresh recordings
      </button>
      {error && <p role="alert">{error}</p>}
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
              {view.pass.busy.length > 0 && ` · Skipped ${view.pass.busy.join(", ")}: another pass is reading it`}
            </p>
          )}
          {view.items.map((item) => (
            <div key={item.venue + ":" + item.pair}>
              <h4>
                {item.venue} {item.pair} · Last five observations
              </h4>
              {item.recent?.length ? (
                <DepthFill item={{ ...item, recent: item.recent }} key={item.recent.at(-1)?.sequence} />
              ) : null}
              {item.recent === null ? (
                <p>This recording can't be read by this version. It is kept as it is.</p>
              ) : item.recent.length === 0 ? (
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
