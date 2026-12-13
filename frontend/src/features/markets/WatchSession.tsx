import { useEffect, useRef, useState } from "react";
import { getCsrf } from "../../session";

type Session = { ticket?: string; timer?: number };
const stopped = "No more passes requested. A read in progress can finish.";
const count = (n: unknown, max: number) => typeof n === "number" && Number.isSafeInteger(n) && n >= 0 && n <= max;

async function command(action: string, options: object) {
  const response = await fetch("/api/v1/observation-session", {
    method: "POST",
    credentials: "same-origin",
    cache: "no-store",
    redirect: "error",
    keepalive: action === "stop",
    headers: { "Content-Type": "application/json", "X-Krellbot-CSRF": getCsrf() },
    body: JSON.stringify({ action, ...options }),
  });
  if (!response.ok) throw response.status;
  return response.json();
}

function revoke(ticket: string) {
  // Stop scheduling locally even if the server cannot be reached. No subsequent pass can run by itself.
  void command("stop", { ticket }).catch(() => {});
}

export function WatchSession() {
  const [mode, setMode] = useState("rest");
  const [spot, setSpot] = useState(false);
  const [running, setRunning] = useState(false);
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");
  const active = useRef<Session | null>(null);

  function stop(unmount = false) {
    const session = active.current;
    if (!session) return;
    active.current = null;
    window.clearTimeout(session.timer);
    if (session.ticket) revoke(session.ticket);
    if (!unmount) {
      setStatus(stopped);
      setRunning(false);
    }
  }

  useEffect(() => {
    const leave = () => stop();
    const hidden = () => { if (document.hidden) leave(); };
    window.addEventListener("pagehide", leave);
    document.addEventListener("visibilitychange", hidden);
    return () => {
      window.removeEventListener("pagehide", leave);
      document.removeEventListener("visibilitychange", hidden);
      stop(true);
    };
  }, []);

  async function start() {
    if (active.current) return;
    const session: Session = {};
    active.current = session;
    setRunning(true);
    setError("");
    setStatus("Starting watch capture…");

    function fail(reason: unknown) {
      if (active.current !== session) return;
      stop();
      setError(reason === 409 ? "Worker busy or session expired. Check other tabs or retry after 30 idle seconds."
        : reason === 403 ? "Capture refused. Check the workstation connection and offline settings."
        : "Capture unavailable. Check the workstation before trying again.");
    }

    async function next(ticket: string) {
      if (active.current !== session) return;
      try {
        const { events, spot: pairs, gaps } = await command("step", { ticket });
        if (active.current !== session) return;
        if (!count(events, 2) || !count(pairs, spot ? 2 : 0) || !count(gaps, spot ? 4 : 2)) throw new Error();
        setStatus("Last pass · " + events + " event observations · " + pairs + " spot · " + gaps + " gaps");
        session.timer = window.setTimeout(() => void next(ticket), 1100);
      } catch (reason) {
        fail(reason);
      }
    }

    try {
      const { ticket } = await command("start", { mode, spot });
      if (typeof ticket !== "string" || !/^[a-f0-9]{64}$/.test(ticket)) throw new Error();
      if (active.current !== session) return revoke(ticket);
      session.ticket = ticket;
      setStatus("Checking due watches…");
      void next(ticket);
    } catch (reason) {
      fail(reason);
    }
  }

  return (
    <section aria-label="Continuous capture">
      <p>
        Read saved Kalshi and Polymarket contracts while this panel stays visible. Each pass checks up to
        one due watch per venue. No paper accounts advance. Closing the panel or hiding the tab stops capture.
      </p>
      <div className="market-controls">
        <label>
          Book transport{" "}
          <select value={mode} disabled={running} onChange={(e) => setMode(e.target.value)}>
            <option value="rest">REST</option>
            <option value="stream">Stream with REST fallback</option>
            <option value="compare">Compare REST and stream</option>
            <option value="auto">Auto by local readings</option>
          </select>
        </label>
        <label>
          <input type="checkbox" checked={spot} disabled={running} onChange={(e) => setSpot(e.target.checked)} />
          Include watched Coinbase and Kraken pairs
        </label>
      </div>
      {mode !== "rest" && (
        <p className="market-note">
          Streaming uses existing Kalshi read credentials only if previously enabled.
          {mode === "compare" && " Compare probes both sources and records the REST book."}
        </p>
      )}
      <p>
        {running ? <button type="button" onClick={() => stop()}>Stop capture</button>
          : <button type="button" onClick={() => void start()}>Start continuous capture</button>}
      </p>
      {status && <p role="status">{status}</p>}
      {error && <p role="alert">{error}</p>}
      {running && <p className="market-note">A pass can be empty while waiting for due watches. Refresh local readings below to review measurements.</p>}
    </section>
  );
}
