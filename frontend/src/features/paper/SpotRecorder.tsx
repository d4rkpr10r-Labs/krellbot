import { DepthFill } from "./DepthFill";
import { MakerAccount } from "./MakerAccount";
import { MakerReplay } from "./MakerReplay";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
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
type Pass = { captured: number; gaps: number; backlog: Record<string, number>; busy: string[] };
type Coverage = { schema_version: string; items: Item[]; pass?: Pass };
type Failure = { text: string; code: string | null };

const gaps: Record<string, string> = {
  provider_unavailable: "Public read failed",
  invalid_book: "Invalid book",
  read_failed: "Read failed or arrived out of order",
  source_regression: "Exchange sequence went backwards",
  missed_interval: "Missed interval before this snapshot",
};

// Fixed words only: the text of a network or parsing failure never reaches the page.
const NO_ANSWER = "Krellbot didn't answer. Check that it is still running, then refresh.";
const BAD_REPLY = "Krellbot sent a reply this page can't read. Reload the page.";
const UNREADABLE_LIST =
  "This version can't read the watch list, so it records and changes nothing. A newer version may have " +
  "written it. Update Krellbot to use it again, or start a new list here. The old file is kept.";
// A new list can't replace a path that can't be opened, so the page says how to fix it instead.
// The fault may pass, as when too many files are open, so moving the file comes last.
const UNOPENED_LIST =
  "Krellbot can't open the watch list, markets/spot-watch-v1.json in your Krellbot folder, so it records and " +
  "changes nothing. Refresh to try again. If it keeps happening, make it a file Krellbot can read, or move it " +
  "out of the markets folder to start an empty list.";

function refusal(status: number, code: string | null, action: string) {
  // Only Tailscale answers 401: it no longer knows this login, as after a restart.
  if (status === 401) return "This page's session has ended. Reload the page and log in again.";
  if (code === "remote_read_only")
    return "This Tailscale session is read-only, so it can't change or record watched pairs. Use a local session on this computer.";
  if (code === "prediction_offline")
    return "Offline mode is on, so no books are read. The watch list and recordings stay as they are.";
  if (status === 403) return "This page's session has ended. Reload the page, then try again.";
  if (status === 400) return "This pair can't be watched. Check the exchange and the pair.";
  if (code === "spot_watchlist_unreadable") return UNREADABLE_LIST;
  if (code === "spot_watchlist_unavailable") return UNOPENED_LIST;
  if (code === "spot_watchlist_full") return "The watch list already holds 64 pairs. Stop watching one first.";
  if (code === "spot_watchlist_busy") return "Another change to the watch list is being saved. Try again.";
  if (code === "spot_capture_unavailable") {
    if (action === "capture")
      return "The pass stopped because the archive can't be written. Refresh to see what was saved.";
    // Either the change wasn't saved, or it was and the recordings shown after it can't be read.
    if (action === "reset") return "Krellbot couldn't confirm that a new watch list started. Refresh to check it.";
    if (action !== "read") return "Krellbot couldn't confirm the change to the watch list. Refresh to check it.";
    return "The recordings can't be read. If Krellbot stopped while saving one, Record due books repairs it.";
  }
  return "Recordings are unavailable right now. Refresh to try again.";
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isObservation(row: unknown) {
  return (
    isRecord(row) &&
    Number.isSafeInteger(row.sequence) &&
    Number.isSafeInteger(row.observed_ms) &&
    (row.source_sequence === null || typeof row.source_sequence === "string") &&
    (row.gap === null || typeof row.gap === "string")
  );
}

function isCoverage(body: unknown): body is Coverage {
  if (!isRecord(body) || body.schema_version !== "1" || !Array.isArray(body.items)) return false;
  const { pass } = body;
  return (
    body.items.every(
      (row) =>
        isRecord(row) &&
        typeof row.venue === "string" &&
        typeof row.pair === "string" &&
        (row.recent === null || (Array.isArray(row.recent) && row.recent.every(isObservation))),
    ) &&
    (pass === undefined ||
      (isRecord(pass) &&
        Number.isSafeInteger(pass.captured) &&
        Number.isSafeInteger(pass.gaps) &&
        isRecord(pass.backlog) &&
        Object.values(pass.backlog).every(Number.isSafeInteger) &&
        Array.isArray(pass.busy) &&
        pass.busy.every((name) => typeof name === "string")))
  );
}

function counted(n: number, noun: string) {
  return `${n} ${noun}${n === 1 ? "" : "s"}`;
}

function summary(pass: Pass) {
  const due = Object.values(pass.backlog).reduce((a, b) => a + b, 0);
  const skipped = pass.busy.length > 0 ? ` · Skipped ${pass.busy.join(", ")}: another pass is reading it` : "";
  return `${counted(pass.captured, "snapshot")} · ${counted(pass.gaps, "gap")} · ${due} still due${skipped}`;
}

async function load(action: string, market: Market | undefined, signal: AbortSignal) {
  const read = action === "read";
  const url = "/api/v1/paper/spot-books" + (read ? "" : "?" + new URLSearchParams({ action, ...market }));
  let response: Response;
  try {
    response = await fetch(url, {
      signal,
      method: read ? "GET" : "POST",
      credentials: "same-origin",
      redirect: "error",
      headers: read ? {} : { "X-Krellbot-CSRF": getCsrf() },
    });
  } catch {
    return { text: NO_ANSWER, code: null };
  }
  const body: unknown = await response.json().catch(() => undefined);
  if (!response.ok) {
    const code = isRecord(body) && typeof body.code === "string" ? body.code : null;
    return { text: refusal(response.status, code, action), code };
  }
  return isCoverage(body) ? body : { text: BAD_REPLY, code: null };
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
  const [error, setError] = useState<Failure | null>(null);
  // Set when this version can't read the watch list, until a list arrives or the path can't be opened.
  // Other failures leave it.
  const [unreadable, setUnreadable] = useState(false);
  const active = useRef<AbortController | null>(null);
  const startButton = useRef<HTMLButtonElement>(null);
  const watchButton = useRef<HTMLButtonElement>(null);
  const refreshButton = useRef<HTMLButtonElement>(null);
  const refocus = useRef(false);

  async function request(action = "read", market?: Market) {
    // Buttons stay focusable while busy, so a repeated press must not send a second request.
    if (active.current && !active.current.signal.aborted) return;
    const controller = new AbortController();
    active.current = controller;
    setBusy(true);
    setError(null);
    const outcome = await load(action, market, controller.signal);
    if (controller.signal.aborted) return;
    active.current = null;
    setBusy(false);
    // A failure keeps the last recordings on the page, so no pair's row is unmounted.
    if ("items" in outcome) {
      // A new list removes its button, so focus on it moves to the next step instead of the page.
      refocus.current = document.activeElement === startButton.current;
      setUnreadable(false);
      setView(outcome);
    } else {
      if (outcome.code === "spot_watchlist_unreadable") setUnreadable(true);
      if (outcome.code === "spot_watchlist_unavailable") {
        refocus.current = document.activeElement === startButton.current;
        setUnreadable(false);
      }
      setError(outcome);
    }
  }
  useEffect(() => {
    void request();
    return () => active.current?.abort();
  }, []);
  // A layout effect, so focus has moved before the browser can paint the page without the button.
  useLayoutEffect(() => {
    if (!refocus.current) return;
    refocus.current = false;
    (watchButton.current?.disabled ? refreshButton.current : watchButton.current)?.focus();
  });
  const items = view?.items ?? [];
  return (
    <div>
      <p>
        Watch up to 64 pairs. Each manual pass reads up to two due pairs per venue from public data. Pairs
        become due after 15 seconds. Stopping keeps the recording. A maker account below steps on it. Scheduled
        paper runs and real orders never use it.
      </p>
      <p>
        For continuous capture, the observation worker accepts <code>--spot-budget</code> from 0 to 10 per
        exchange. It also checks existing prediction paper runs. Freeze new entries to prevent simulated buys.
      </p>
      <button
        ref={refreshButton}
        type="button"
        aria-disabled={busy}
        className="kbot-paper-runs__action"
        onClick={() => request()}
      >
        Refresh recordings
      </button>
      <button
        ref={watchButton}
        type="button"
        className="kbot-paper-runs__action"
        disabled={!pair || items.length >= 64 || items.some((i) => i.venue === venue && i.pair === pair)}
        aria-disabled={busy}
        onClick={() => request("watch", { venue, pair })}
      >
        Watch pair
      </button>
      <button
        type="button"
        className="kbot-paper-runs__action"
        disabled={view !== null && items.length === 0}
        aria-disabled={busy}
        onClick={() => request("capture")}
      >
        Record due books
      </button>
      {/* Stays mounted while its own request runs, so focus stays on it. */}
      {unreadable && (
        <button
          ref={startButton}
          type="button"
          className="kbot-paper-runs__action"
          aria-disabled={busy}
          onClick={() => request("reset")}
        >
          Start a new watch list
        </button>
      )}
      {error && <p role="alert">{error.text}</p>}
      {error && view && <p>Showing the last recordings that could be read.</p>}
      {/* Mounted before any pass, so the summary is announced when it arrives. */}
      <p role="status">{view?.pass && summary(view.pass)}</p>
      {/* The selected market's account, beside the passes that record its books. The watch list as last read says
          whether the pair it reads is still recorded. */}
      {pair && (
        <MakerAccount
          venue={venue}
          pair={pair}
          watched={view ? view.items.map((item) => ({ venue: item.venue, pair: item.pair })) : null}
        />
      )}
      {items.map((item) => (
        <div key={item.venue + ":" + item.pair}>
          <h4>
            {item.venue} {item.pair} · Last five observations
          </h4>
          {item.recent?.length ? <DepthFill item={{ ...item, recent: item.recent }} /> : null}
          {item.recent && item.recent.length >= 2 ? <MakerReplay item={{ ...item, recent: item.recent }} /> : null}
          {item.recent === null ? (
            <p>This recording can't be read by this version. It is kept as it is.</p>
          ) : item.recent.length === 0 ? (
            <p>No observations yet.</p>
          ) : (
            <ul>
              {item.recent.map((r) => {
                const at = plainTime(r.observed_ms, { seconds: true });
                return (
                  <li key={r.sequence}>
                    #{r.sequence} · <time dateTime={at.iso ?? undefined}>{at.text}</time> · Exchange sequence{" "}
                    {r.source_sequence ?? "unknown"} · {r.gap ? (gaps[r.gap] ?? "Unknown gap") : "Snapshot"}
                  </li>
                );
              })}
            </ul>
          )}
          <button
            type="button"
            aria-disabled={busy}
            className="kbot-paper-runs__action"
            onClick={() => request("unwatch", { venue: item.venue, pair: item.pair })}
          >
            Stop watching {item.venue} {item.pair}
          </button>
        </div>
      ))}
    </div>
  );
}
