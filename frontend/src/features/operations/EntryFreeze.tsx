import {
  createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode,
} from "react";
import "./EntryFreeze.css";

type Snapshot = { generation: number | null; engaged: boolean };
type Freeze = { state: Snapshot | undefined; stale: boolean; refresh: () => void };
type Forward = {
  account_id?: string;
  kind: string; venue: string; markets: string[]; state: string; direction: string; entry_fills: number;
};
function validLabel(value: unknown): value is string {
  return typeof value === "string" && value.trim().length > 0;
}
function validCount(value: number) {
  return Number.isSafeInteger(value) && value >= 0;
}
function validAccount(row: Forward) {
  return ["grid", "basket", "margin", "maker"].includes(row?.kind) &&
    (row.account_id === undefined || (typeof row.account_id === "string" && /^[0-9a-f]{64}$/.test(row.account_id))) &&
    validLabel(row.venue) && Array.isArray(row.markets) && row.markets.length > 0 && row.markets.every(validLabel) &&
    ["active", "closing", "closed"].includes(row.state) && ["long", "short"].includes(row.direction) &&
    validCount(row.entry_fills);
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

// Recheck the displayed generation before sending a command from a potentially stale tab.
// This read is separate from the server's command transaction.
export async function samePaperFreeze(freeze: Freeze): Promise<boolean> {
  const reviewed = freeze.state;
  if (freeze.stale || !reviewed?.engaged || reviewed.generation === null) return false;
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), 5_000);
  try {
    const current = await read(endpoint, controller.signal);
    return !controller.signal.aborted && current?.engaged === true && current.generation === reviewed.generation;
  } catch {
    return false;
  } finally {
    window.clearTimeout(timer);
  }
}

// Start the next interval only after the current read settles. Focus supersedes
// a pending read. A late reply can arrive even after the transport was aborted.
function poll<T>(path: string, timeoutMs: number, receive: (value: T | null) => void, immediate = true) {
  let timer: number;
  let request: AbortController | undefined;
  function check() {
    window.clearTimeout(timer);
    request?.abort();
    const controller = request = new AbortController();
    function finish(value: T | null) {
      if (request !== controller) return;
      request = undefined;
      window.clearTimeout(timer);
      receive(value);
      timer = window.setTimeout(check, 5_000);
    }
    timer = window.setTimeout(() => {
      controller.abort();
      finish(null);
    }, timeoutMs);
    void read(path, controller.signal).then(finish, () => finish(null));
  }
  if (immediate) check();
  window.addEventListener("focus", check);
  return () => {
    window.removeEventListener("focus", check);
    window.clearTimeout(timer);
    request?.abort();
    request = undefined;
  };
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
    let stop: (() => void) | undefined;
    void sessionReady.then(ready => {
      if (disposed) return;
      stop = poll<Snapshot>(endpoint, 5_000, next => {
        if (typeof next?.engaged !== "boolean" ||
            !((typeof next.generation === "number" && validCount(next.generation)) || (next.engaged && next.generation === null))) {
          setStale(true);
          return;
        }
        // A legacy kill can engage without a change to the generation.
        setState(previous => previous?.generation === next.generation && previous.engaged === next.engaged
          ? previous : next);
        setStale(false);
      }, ready);
    });
    return () => {
      disposed = true;
      stop?.();
    };
  }, [sessionReady, revision]);
  const value = useMemo(() => ({ state, stale, refresh }), [state, stale, refresh]);
  return <Context.Provider value={value}>{children}</Context.Provider>;
}

function Committed({ generation }: { generation: number }) {
  const [report, setReport] = useState<Report | null>();
  // Exits, covers and disarming can change these counts without a new freeze.
  useEffect(() => poll<Report>(endpoint + "/committed", 8_000, next => {
    const valid = next?.generation === generation && validCount(next.arms) &&
      Array.isArray(next.markets) && next.markets.every(row =>
        validLabel(row?.venue) && validLabel(row.market) && validCount(row.buy_fills)) &&
      (next.forward === undefined || (Array.isArray(next.forward) && next.forward.every(validAccount)));
    setReport(valid ? next : null);
  }), [generation]);
  return <>
    <strong>Committed before freeze</strong>
    {report === undefined ? <p>Reading local receipts…</p> : report === null ?
      <p>Receipts unavailable. Review the run history before taking action.</p> :
      <>
        <p>{report.arms} paper {report.arms === 1 ? "arm" : "arms"} still registered. Earlier buys stand. Counts refresh while open and span retained history, including closed positions. Spot counts cover recent recorded fills.</p>
        {report.markets.length > 0 && <ul>{report.markets.map(row =>
          <li key={row.venue + "/" + row.market}>
            {row.venue} · {row.market} · {row.buy_fills} recorded buy {row.buy_fills === 1 ? "fill" : "fills"}
          </li>)}</ul>}
        {!!report.forward?.length && <>
          <strong>Forward paper accounts</strong>
          <p>Account state at the last check and retained entry fills, including shorts. Closing positions and covering shorts
            can continue. Check each maker account to release old bids.</p>
          <ul>{report.forward.map((row, index) =>
            <li key={row.account_id ?? index}>
              {row.venue} · {row.markets.join(", ")} · {row.kind} · {row.direction} · {row.state} · {row.entry_fills} entry {row.entry_fills === 1 ? "fill" : "fills"}
              <div>{row.account_id ? <>Account ID <code>{row.account_id}</code></> : "Account ID unknown"}</div>
            </li>)}</ul>
        </>}
      </>}
  </>;
}

export function EntryFreezeBanner() {
  const freeze = useEntryFreeze();
  if (!freeze || (!freeze.state?.engaged && !freeze.stale)) return null;
  return <FreezeDetails freeze={freeze} />;
}

function FreezeDetails({ freeze }: { freeze: Freeze }) {
  const [open, setOpen] = useState(false);
  const generation = freeze.state?.generation;
  return <aside className="kbot-freeze" data-testid="entry-freeze-banner" aria-label="Entry freeze">
    <details onToggle={event => setOpen(event.currentTarget.open)}>
      <summary>
        <strong role="status">{freeze.stale ? "Entry freeze status unavailable" : "New entries frozen"}</strong>
        {" · What continues?"}
      </summary>
      <p>Spot, Kalshi and Polymarket arms, resumes and new exposure are blocked during a freeze.
        Strategy and protective exits, short covers, manual close, settlement, reconciliation, recording and research continue.</p>
      <p>Review or release the freeze in Operations. Old signals stay invalid after release.</p>
      {open && !freeze.stale && typeof generation === "number" &&
        <Committed key={generation} generation={generation} />}
      {generation === null && <p>Generation unavailable. Check workstation storage before release.</p>}
    </details>
  </aside>;
}
