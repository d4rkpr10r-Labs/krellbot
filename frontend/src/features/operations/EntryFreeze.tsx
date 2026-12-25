import {
  createContext, useCallback, useContext, useEffect, useState, type ReactNode,
} from "react";
import "./EntryFreeze.css";

type Snapshot = { generation: number | null; engaged: boolean };
type Freeze = { state: Snapshot | undefined; stale: boolean; refresh: () => void };
type Report = {
  generation: number;
  arms: number;
  markets: { venue: string; market: string; buy_fills: number }[];
};
const Context = createContext<Freeze | null>(null);
const endpoint = "/api/v1/operations/entry-freeze";

async function read(path: string, signal: AbortSignal) {
  const response = await fetch(path, {
    credentials: "same-origin", cache: "no-store", redirect: "error", signal,
  });
  if (!response.ok) throw new Error("Entry freeze unavailable");
  return response.json();
}

export function useEntryFreeze() {
  return useContext(Context);
}

export function EntryFreezeProvider({ sessionReady, children }: {
  sessionReady: Promise<boolean>; children: ReactNode;
}) {
  const [state, setState] = useState<Snapshot>();
  const [stale, setStale] = useState(false);
  const [revision, setRevision] = useState(0);
  const refresh = useCallback(() => setRevision(n => n + 1), []);
  useEffect(() => {
    let disposed = false;
    let timer: number;
    let request: AbortController | undefined;
    const check = async () => {
      window.clearTimeout(timer);
      request?.abort();
      const controller = request = new AbortController();
      const deadline = window.setTimeout(() => controller.abort(), 5_000);
      try {
        const next = await read(endpoint, controller.signal);
        if (disposed || controller !== request) return;
        if (typeof next?.engaged !== "boolean" ||
            !(Number.isSafeInteger(next.generation) || (next.engaged && next.generation === null))) {
          throw new Error("Invalid freeze response");
        }
        setState(next);
        setStale(false);
      } catch {
        if (!disposed && controller === request) setStale(true);
      } finally {
        window.clearTimeout(deadline);
        if (!disposed && controller === request) timer = window.setTimeout(check, 5_000);
      }
    };
    // Nothing is read before the session start settles. A failed start can be
    // retried later without a new promise reaching this provider, so polling
    // continues after it, one ordinary session-checked read at a time: a
    // recovered session shows the freeze without a focus event.
    const start = (ready: boolean) => {
      if (disposed) return;
      if (ready) void check();
      else timer = window.setTimeout(check, 5_000);
      window.addEventListener("focus", check);
    };
    void sessionReady.then(start, () => start(false));
    return () => {
      disposed = true;
      window.clearTimeout(timer);
      window.removeEventListener("focus", check);
      request?.abort();
    };
  }, [sessionReady, revision]);
  return <Context.Provider value={{state, stale, refresh}}>{children}</Context.Provider>;
}

/** A report of this generation whose every count and row can be shown as it is. */
function readable(next: unknown, generation: number): next is Report {
  const report = next as Partial<Report> | null;
  return report?.generation === generation && Number.isSafeInteger(report.arms) && report.arms! >= 0 &&
    Array.isArray(report.markets) && report.markets.every(row =>
      typeof row?.venue === "string" && typeof row.market === "string" &&
      Number.isSafeInteger(row.buy_fills) && row.buy_fills >= 0);
}

function Committed({ generation }: { generation: number }) {
  const [report, setReport] = useState<Report | null>();
  useEffect(() => {
    const controller = new AbortController();
    const deadline = window.setTimeout(() => controller.abort(), 8_000);
    void read(endpoint + "/committed", controller.signal).then(next => {
      setReport(readable(next, generation) ? next : null);
    }).catch(() => setReport(null)).finally(() => window.clearTimeout(deadline));
    return () => { window.clearTimeout(deadline); controller.abort(); };
  }, [generation]);
  return <>
    <strong>Committed before freeze</strong>
    {report === undefined ? <p>Reading local receipts…</p> : report === null ?
      <p>Receipts unavailable. Review the run history before taking action.</p> :
      <>
        <p>{report.arms} paper {report.arms === 1 ? "arm" : "arms"} still registered. Earlier buys stand. Counts span retained history, including closed positions. Spot counts include every buy fill each paper wallet has recorded.</p>
        {report.markets.length > 0 && <ul>{report.markets.map(row =>
          <li key={row.venue + "/" + row.market}>
            {row.venue} · {row.market} · {row.buy_fills} recorded buy {row.buy_fills === 1 ? "fill" : "fills"}
          </li>)}</ul>}
      </>}
  </>;
}

export function EntryFreezeBanner() {
  const freeze = useEntryFreeze();
  const [open, setOpen] = useState(false);
  if (!freeze) return null;
  const shown = freeze.state?.engaged === true || freeze.stale;
  const headline = freeze.stale ? "Entry freeze status unavailable" : "New entries frozen";
  const generation = freeze.state?.generation;
  return <>
    {/* One polite live region, in the page before any freeze and outside the
        disclosure, so a screen reader hears each change of the headline. */}
    <p className="kbot-freeze__announcer" role="status">{shown ? headline : ""}</p>
    {shown && <aside className="kbot-freeze" data-testid="entry-freeze-banner" aria-label="Entry freeze">
      <details onToggle={event => setOpen(event.currentTarget.open)}>
        <summary>
          <strong>{headline}</strong>
          {" · What continues?"}
        </summary>
        <p>Spot, Kalshi and Polymarket arms, resumes and buys are blocked during a freeze.
          Strategy and protective exits, manual close, settlement, reconciliation, recording and research continue.</p>
        <p>Review or release the freeze in Operations. Old signals stay invalid after release.</p>
        {open && !freeze.stale && typeof generation === "number" &&
          <Committed key={generation} generation={generation} />}
        {generation === null && <p>Generation unavailable. Check workstation storage before release.</p>}
      </details>
    </aside>}
  </>;
}
