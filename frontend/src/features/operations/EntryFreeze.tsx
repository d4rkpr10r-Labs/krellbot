import {
  createContext, useCallback, useContext, useEffect, useState, type ReactNode,
} from "react";
import "./EntryFreeze.css";

type Snapshot = { generation: number | null; engaged: boolean };
type Freeze = { state: Snapshot | undefined; stale: boolean; refresh: () => void };
type Forward = {
  kind: string; venue: string; markets: string[]; state: string; direction: string; entry_fills: number;
};
function validAccount(row: Forward) {
  return ["grid", "basket", "margin", "maker"].includes(row?.kind) &&
    typeof row.venue === "string" && Array.isArray(row.markets) && row.markets.length > 0 &&
    row.markets.every(market => typeof market === "string") &&
    ["active", "closing", "closed"].includes(row.state) && ["long", "short"].includes(row.direction) &&
    Number.isSafeInteger(row.entry_fills) && row.entry_fills >= 0;
}
type Report = {
  forward?: Forward[];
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
    void sessionReady.then(ready => {
      if (disposed) return;
      if (ready) void check();
      window.addEventListener("focus", check);
    });
    return () => {
      disposed = true;
      window.clearTimeout(timer);
      window.removeEventListener("focus", check);
      request?.abort();
    };
  }, [sessionReady, revision]);
  return <Context.Provider value={{state, stale, refresh}}>{children}</Context.Provider>;
}

function Committed({ generation }: { generation: number }) {
  const [report, setReport] = useState<Report | null>();
  useEffect(() => {
    const controller = new AbortController();
    const deadline = window.setTimeout(() => controller.abort(), 8_000);
    void read(endpoint + "/committed", controller.signal).then(next => {
      setReport(next?.generation === generation && Number.isSafeInteger(next.arms) &&
        Array.isArray(next.markets) &&
        (next.forward === undefined || (Array.isArray(next.forward) && next.forward.every(validAccount))) ? next : null);
    }).catch(() => setReport(null)).finally(() => window.clearTimeout(deadline));
    return () => { window.clearTimeout(deadline); controller.abort(); };
  }, [generation]);
  return <>
    <strong>Committed before freeze</strong>
    {report === undefined ? <p>Reading local receipts…</p> : report === null ?
      <p>Receipts unavailable. Review the run history before taking action.</p> :
      <>
        <p>{report.arms} paper {report.arms === 1 ? "arm" : "arms"} still registered. Earlier buys stand. Counts span retained history, including closed positions. Spot counts cover recent recorded fills.</p>
        {report.markets.length > 0 && <ul>{report.markets.map(row =>
          <li key={row.venue + "/" + row.market}>
            {row.venue} · {row.market} · {row.buy_fills} recorded buy {row.buy_fills === 1 ? "fill" : "fills"}
          </li>)}</ul>}
        {!!report.forward?.length && <>
          <strong>Forward paper accounts</strong>
          <p>Current account state and retained entry fills, including shorts. Closing positions and covering shorts
            can continue. Check each maker account to release old bids.</p>
          <ul>{report.forward.map((row, index) =>
            <li key={index}>{row.venue} · {row.markets.join(", ")} · {row.kind} · {row.direction} · {row.state} · {row.entry_fills} entry {row.entry_fills === 1 ? "fill" : "fills"}</li>)}</ul>
        </>}
      </>}
  </>;
}

export function EntryFreezeBanner() {
  const freeze = useEntryFreeze();
  const [open, setOpen] = useState(false);
  if (!freeze || (!freeze.state?.engaged && !freeze.stale)) return null;
  const generation = freeze.state?.generation;
  return <aside className="kbot-freeze" data-testid="entry-freeze-banner" aria-label="Entry freeze">
    <details onToggle={event => setOpen(event.currentTarget.open)}>
      <summary>
        <strong role="status">{freeze.stale ? "Entry freeze status unavailable" : "New entries frozen"}</strong>
        {" · What continues?"}
      </summary>
      <p>Spot, Kalshi and Polymarket arms, resumes and new exposure are blocked during a freeze.
        Strategy and protective exits, manual close, settlement, reconciliation, recording and research continue.</p>
      <p>Review or release the freeze in Operations. Old signals stay invalid after release.</p>
      {open && !freeze.stale && typeof generation === "number" &&
        <Committed key={generation} generation={generation} />}
      {generation === null && <p>Generation unavailable. Check workstation storage before release.</p>}
    </details>
  </aside>;
}
