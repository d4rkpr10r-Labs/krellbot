import { FillModel } from "../research/FillModel";
import { useCallback, useEffect, useRef, useState, type JSX } from "react";
import "./ForwardPaperLedgerPanel.signal.css";
import { plainTimeFromSeconds } from "../../components/format/timeFormat";
import type {
  ForwardPaperLedgerClient,
  ForwardPaperLedgerEvent,
} from "./client";
import { ledgerDetailSummary } from "./ledgerDetail";

const PANEL_TITLE = "Forward paper ledger";
const LOCAL_PREVIEW_BADGE = "Local preview";
const HELPER_TEXT =
  "Chronological paper evidence (arms, ticks, fills, refusals) for outsider reproduction. Not live P&L.";
const LOADING_TEXT = "Loading paper ledger…";
const EMPTY_TEXT = "No paper ledger events yet.";
const LIST_ERROR_PREFIX =
  "Could not load paper ledger — check the workstation is running.";
const RETRY_TEXT = "Retry";
const REFRESH_LABEL = "Refresh";
const REFRESH_BUSY_LABEL = "Refreshing…";
const COL_TS = "Time";
const COL_KIND = "Kind";
const COL_VENUE = "Venue";
const COL_PACK = "Pack";
const COL_PAIR = "Pair";
const COL_DETAIL = "Detail";

export type ForwardPaperLedgerPanelProps = {
  client: ForwardPaperLedgerClient;
  /**
   * Incrementing this key re-runs Refresh once (the person selected Run
   * again). A newer read always wins over an older one still in flight.
   */
  refreshKey?: number;
};

/**
 * The row's time in the viewer's local time, in plain words, with the
 * exact stamp in its title (M40.9). No stamp (an arm the engine never
 * dated sends 0) reads "—", never 1970.
 */
function LedgerTime({ ts }: { ts: number }): JSX.Element {
  const shown = plainTimeFromSeconds(ts);
  return shown.iso === null ? (
    <>{shown.text}</>
  ) : (
    <time dateTime={shown.iso} title={shown.iso}>
      {shown.text}
    </time>
  );
}

/**
 * The row's Detail: a short summary in plain words (`ledgerDetail`), and
 * the full detail exactly as served, as JSON, under a collapsed Details
 * disclosure. An empty detail has nothing to disclose.
 */
/** The Details toggle's name, so each one says which entry it opens: "Details for tick, Nov 29, 9:32 AM". */
function detailsName(row: ForwardPaperLedgerEvent): string {
  const shown = plainTimeFromSeconds(row.ts);
  const kind = row.kind !== "" ? row.kind : "entry";
  return shown.iso === null ? `Details for ${kind}` : `Details for ${kind}, ${shown.text}`;
}

function LedgerDetail({ row }: { row: ForwardPaperLedgerEvent }): JSX.Element {
  const hasDetail = Object.keys(row.detail).length > 0;
  return (
    <>
      <span className="kbot-paper-ledger__summary" data-testid="paper-forward-ledger-detail-summary">
        {ledgerDetailSummary(row)}
      </span>
      {row.kind === "tick" && row.detail.mode !== "live" ? (
        <div><FillModel value={row.detail.fill_model} /></div>
      ) : null}
      {hasDetail ? (
        <details className="kbot-paper-ledger__json">
          <summary className="kbot-paper-ledger__json-toggle" aria-label={detailsName(row)}>
            Details
          </summary>
          <pre className="kbot-paper-ledger__json-body" data-testid="paper-forward-ledger-detail-json">
            {JSON.stringify(row.detail, null, 2)}
          </pre>
        </details>
      ) : null}
    </>
  );
}

function rowKey(row: ForwardPaperLedgerEvent, index: number): string {
  return `${row.ts}-${row.kind}-${row.venue}-${row.pack}-${row.pair ?? ""}-${index}`;
}

export function ForwardPaperLedgerPanel({
  client,
  refreshKey = 0,
}: ForwardPaperLedgerPanelProps): JSX.Element {
  const [rows, setRows] = useState<ForwardPaperLedgerEvent[] | null>(null);
  const [disclaimer, setDisclaimer] = useState<string>(HELPER_TEXT);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const requestRef = useRef(0);

  const load = useCallback(async (): Promise<void> => {
    if (typeof client.listForwardLedger !== "function") {
      setRows([]);
      setError(null);
      setLoading(false);
      return;
    }
    const requestId = ++requestRef.current;
    setLoading(true);
    setError(null);
    try {
      const next = await client.listForwardLedger();
      if (requestId !== requestRef.current) {
        return;
      }
      setRows(next.events);
      if (next.disclaimer) {
        setDisclaimer(next.disclaimer);
      }
    } catch (err) {
      if (requestId !== requestRef.current) {
        return;
      }
      setError(err instanceof Error ? err.message : String(err));
      setRows((prev) => prev ?? []);
    } finally {
      if (requestId === requestRef.current) {
        setLoading(false);
      }
    }
  }, [client]);

  useEffect(() => {
    void load();
  }, [load]);

  // Mount is not a bump. `load` drops any older read still in flight.
  const lastRefreshKeyRef = useRef(refreshKey);
  useEffect(() => {
    if (refreshKey === lastRefreshKeyRef.current) {
      return;
    }
    lastRefreshKeyRef.current = refreshKey;
    void load();
  }, [refreshKey, load]);

  const showEmpty = !loading && error === null && rows !== null && rows.length === 0;
  const showRows = rows !== null && rows.length > 0;

  return (
    <div className="kbot-paper-ledger" data-testid="paper-forward-ledger">
      <div className="kbot-paper-ledger__head">
        <h3 className="kbot-paper-ledger__title">{PANEL_TITLE}</h3>
        <p className="kbot-paper-ledger__preview-badge">{LOCAL_PREVIEW_BADGE}</p>
        <button
          type="button"
          className="kbot-paper-ledger__refresh"
          data-testid="paper-forward-ledger-refresh"
          disabled={loading}
          aria-busy={loading || undefined}
          onClick={() => {
            void load();
          }}
        >
          {loading ? REFRESH_BUSY_LABEL : REFRESH_LABEL}
        </button>
      </div>
      <p className="kbot-paper-ledger__helper" data-testid="paper-forward-ledger-disclaimer">
        {disclaimer}
      </p>
      {loading && rows === null ? (
        <p className="kbot-paper-ledger__empty" data-testid="paper-forward-ledger-loading">
          {LOADING_TEXT}
        </p>
      ) : null}
      {error !== null ? (
        <p className="kbot-paper-ledger__error" role="alert" data-testid="paper-forward-ledger-error">
          {LIST_ERROR_PREFIX} {error}{" "}
          <button
            type="button"
            data-testid="paper-forward-ledger-retry"
            onClick={() => {
              void load();
            }}
          >
            {RETRY_TEXT}
          </button>
        </p>
      ) : null}
      {showEmpty ? (
        <p className="kbot-paper-ledger__empty" data-testid="paper-forward-ledger-empty">
          {EMPTY_TEXT}
        </p>
      ) : null}
      {showRows ? (
        <div className="kbot-paper-ledger__scroll" data-testid="paper-forward-ledger-scroll">
          <table className="kbot-paper-ledger__table">
            <thead>
              <tr>
                <th scope="col">{COL_TS}</th>
                <th scope="col">{COL_KIND}</th>
                <th scope="col">{COL_VENUE}</th>
                <th scope="col">{COL_PACK}</th>
                <th scope="col">{COL_PAIR}</th>
                <th scope="col">{COL_DETAIL}</th>
              </tr>
            </thead>
            <tbody>
              {rows!.map((row, index) => (
                <tr key={rowKey(row, index)} data-testid={`paper-forward-ledger-row-${index}`}>
                  <td className="kbot-paper-ledger__ts">
                    <LedgerTime ts={row.ts} />
                  </td>
                  <td className="kbot-paper-ledger__kind">{row.kind}</td>
                  <td className="kbot-paper-ledger__venue">{row.venue || "—"}</td>
                  <td className="kbot-paper-ledger__pack">{row.pack || "—"}</td>
                  <td className="kbot-paper-ledger__pair">{row.pair || "—"}</td>
                  <td className="kbot-paper-ledger__detail">
                    <LedgerDetail row={row} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
    </div>
  );
}
