import { useCallback, useEffect, useId, useRef, useState, type JSX } from "react";
import "./LastRunsPanel.signal.css";
import {
  exactTitle,
  formatMoney,
  formatPrice,
  formatQuantity,
} from "../../components/format/decimalFormat";
import { plainTime } from "../../components/format/timeFormat";
import { formatMarket, formatPair } from "../../components/format/marketName";
import { formatStrategyName } from "../../components/format/strategyName";
import type { PaperClient, PaperRun, PaperRunFillAmounts, PaperRunFills, PaperRunsClient } from "./client";
import {
  PAPER_FILLS_CSV_NUMBER_COLUMNS,
  PaperFillsExportError,
  type PaperFillsExport,
  type PaperFillsExportClient,
} from "./client";
import { exportTimestamp } from "./PaperStatusCsvExport";
import { csvField, guardFormula } from "./RehearsalFillsCsvExport";
import {
  LEFT_IN_PLACE_LABEL,
  leftInPlaceKey,
  leftInPlaceSentence,
  leftInPlaceTitle,
  type PaperLeftInPlace,
} from "./leftInPlace";
import { refusalHistory, summaryWithPlainRefusal } from "./refusalWords";
import { SpotBooks } from "./SpotBooks";
import { SpotStopVariant } from "./SpotStopVariant";

export type { PaperClient, PaperRunsClient } from "./client";

export type LastRunsPanelProps = {
  client: PaperClient & PaperRunsClient;
  /**
   * Incrementing this key re-runs Refresh once (the person selected Run
   * again). A bump while a read is in flight is skipped: that read is fresh.
   */
  refreshKey?: number;
  /**
   * M30.3: exports every paper fill as the documented CSV. Its own client,
   * beside the Paper runs reads; without one the panel offers no export.
   */
  fillsExport?: PaperFillsExportClient;
};

/**
 * A run or fill time in the viewer's local time, in plain words, with the
 * exact stamp in its title (M40.9). A missing, non-finite or
 * out-of-Date-range stamp shows "—", never a fabricated date, and never a
 * RangeError that would take the whole table down with one bad row. A
 * fill's time may break on a phone, only between its date and its clock
 * (the break shows only there).
 */
function RunTime({ ts_ms, breakable = false }: { ts_ms: number; breakable?: boolean }): JSX.Element {
  const shown = plainTime(ts_ms);
  if (shown.iso === null) {
    return <>{shown.text}</>;
  }
  return (
    <time dateTime={shown.iso} title={shown.iso}>
      {breakable ? (
        <>
          {`${shown.date}, `}
          <br className="kbot-paper-runs__stamp-break" />
          {shown.clock}
        </>
      ) : (
        shown.text
      )}
    </time>
  );
}

/** What the Ended column says for a run that is still running. */
const STILL_RUNNING = "Still running";
/** Visible text, outside the time's own title, before the last check of a stopped run whose stop time isn't known. */
const STOP_TIME_UNKNOWN = "Stop time unknown. Last check:";

/**
 * When the run ended. A run still running has no end: the served
 * `last_ts_ms` is only its latest journalled check. A stopped run ends at its
 * stop, as its stop's receipt recorded it (`ended_ts_ms`, M39.37). When a
 * stopped run's stop time isn't known (it was stopped before stop times were
 * recorded, or a check landed after its stop), the cell shows its last check
 * and says, in visible text, that the stop time is unknown.
 */
function EndedTime({ run }: { run: PaperRun }): JSX.Element {
  if (run.status === "active") {
    return <>{STILL_RUNNING}</>;
  }
  if (run.ended_ts_ms !== undefined) {
    return <RunTime ts_ms={run.ended_ts_ms} />;
  }
  if (plainTime(run.last_ts_ms).iso === null) {
    return <RunTime ts_ms={run.last_ts_ms} />;
  }
  return (
    <>
      <span className="kbot-paper-runs__ended-unknown">{STOP_TIME_UNKNOWN}</span> <RunTime ts_ms={run.last_ts_ms} />
    </>
  );
}

/** Run-count chip copy: the real total read from the wire. */
function runCountLabel(count: number): string {
  return count === 1 ? "1 run" : `${count} runs`;
}

/** Status chip tone: sage for an armed/active run, coral for a failed
 *  one, neutral otherwise. The verbatim status word carries the state. */
function statusChipTone(status: string): string {
  if (status === "active") {
    return "sage";
  }
  if (status === "failed") {
    return "coral";
  }
  return "neutral";
}

/** Side badge tone: sage for buy, coral for sell, neutral otherwise. */
function sideBadgeTone(side: string): string {
  if (side === "buy") {
    return "buy";
  }
  if (side === "sell") {
    return "sell";
  }
  return "";
}

/** Stable run identity: the exact composite the runs table uses as its
 *  row key. Refreshes replace every run object, so selection survives a
 *  refresh only by comparing this identity, never object references. */
function runIdentity(run: PaperRun): string {
  return `${run.venue}|${run.pair}|${run.pack_id}|${run.first_ts_ms}`;
}

/** The selected run's fill amounts, as read for that exact run object. */
type FillPrices =
  | { run: PaperRun; state: "loading" }
  | { run: PaperRun; state: "ready"; fills: PaperRunFills }
  | { run: PaperRun; state: "error"; message: string };

/** How one fill amount reads (M39.41); the wire value stays exact. */
type AmountKind = "quantity" | "price" | "money";

/**
 * One engine amount with its asset, as the screen shows it: a quantity or a
 * price exactly as sent up to 8 places (rounded only past 8), a fee in its
 * asset's cents (a coin fee, such as a HollaEx buy's BTC, to 8 trimmed
 * places). A rounded value keeps its exact text in a `title`. The
 * number ("under 0.01" included) never wraps inside itself; on a phone the
 * line may break only before the asset.
 */
function Amount({ value, asset, kind }: { value: string; asset: string; kind: AmountKind }): JSX.Element {
  const shown =
    kind === "quantity"
      ? formatQuantity(value, asset)
      : kind === "price"
        ? formatPrice(value, asset)
        : formatMoney(value, asset);
  const text = shown ?? (asset === "" ? value : `${value} ${asset}`);
  const suffix = asset === "" ? "" : ` ${asset}`;
  const number = suffix !== "" && text.endsWith(suffix) ? text.slice(0, -suffix.length) : text;
  return (
    <span title={exactTitle(value, asset, shown)}>
      <span className="kbot-paper-runs__amount-number">{number}</span>
      {text.slice(number.length)}
    </span>
  );
}

/** What the Stop trigger cell says: nothing for a market fill, the trigger for a stop. */
function StopTrigger({ fill, quote }: { fill: PaperRunFillAmounts; quote: string }): JSX.Element {
  if (fill.kind !== "stop") {
    return <>—</>;
  }
  return fill.trigger === null ? <>Not recorded</> : <Amount value={fill.trigger} asset={quote} kind="price" />;
}

type Leftovers = ReadonlyMap<string, PaperLeftInPlace>;

const NO_LEFTOVERS: Leftovers = new Map();

/**
 * What each stopped run left in place, keyed by run, or null when the read
 * failed (the panel then keeps what it last read). A client without the
 * read has none.
 */
async function readLeftovers(client: PaperRunsClient): Promise<Leftovers | null> {
  if (typeof client.listLeftInPlace !== "function") {
    return NO_LEFTOVERS;
  }
  try {
    const runs = await client.listLeftInPlace();
    return new Map(runs.map((run) => [leftInPlaceKey(run), run.left_in_place]));
  } catch {
    return null;
  }
}

/** A stopped run's leftovers; a running one manages its own position. */
function leftoverOf(run: PaperRun, leftovers: Leftovers): PaperLeftInPlace | undefined {
  return run.status === "active" ? undefined : leftovers.get(leftInPlaceKey(run));
}

/**
 * The run's summary, whose last word is its status, with its refusal code in
 * plain words, and that status in plain words when something is left.
 */
function summaryOf(run: PaperRun, left: PaperLeftInPlace | undefined): string {
  const summary = summaryWithPlainRefusal(run.summary, run.last_refusal_code);
  const status = `, ${run.status}`;
  if (left === undefined || !summary.endsWith(status)) {
    return summary;
  }
  return `${summary.slice(0, -status.length)}, ${LEFT_IN_PLACE_LABEL.toLowerCase()}`;
}

// ---- M30.3: paper fills CSV export (docs/export-schema.md) ----------------------

/** A number cell as the engine sends it: plain, non-negative decimal text, or empty. */
const PLAIN_NUMBER = /^(?:\d+(?:\.\d+)?)?$/;

/**
 * The paper fills CSV, RFC 4180: a header row, then each row; CRLF after
 * every record; a field with a comma, quote, CR or LF quoted. Every text cell
 * goes through the rehearsal fills export's formula guard. A number cell is
 * written exactly as sent, digit for digit, since it can't start with a
 * formula character; one that isn't a plain number is guarded like text.
 */
export function toPaperFillsCsv(exported: PaperFillsExport): string {
  const lines = [exported.columns.map((column) => csvField(guardFormula(column))).join(",")];
  for (const row of exported.rows) {
    lines.push(
      row
        .map((cell, index) => {
          const number = PAPER_FILLS_CSV_NUMBER_COLUMNS.has(exported.columns[index] ?? "") && PLAIN_NUMBER.test(cell);
          return csvField(number ? cell : guardFormula(cell));
        })
        .join(","),
    );
  }
  return `${lines.join("\r\n")}\r\n`;
}

/** The file the browser saves: `krellbot-paper-fills-<UTC yyyymmddHHMMSS>.csv`. */
export function paperFillsFilename(date: Date = new Date()): string {
  return `krellbot-paper-fills-${exportTimestamp(date)}.csv`;
}

/** Hands `csv` to the browser as a download; the anchor and object URL are always released. */
function saveCsvFile(csv: string, filename: string): void {
  const url = URL.createObjectURL(new Blob([csv], { type: "text/csv;charset=utf-8" }));
  const anchor = document.createElement("a");
  let attached = false;
  try {
    anchor.href = url;
    anchor.download = filename;
    document.body.appendChild(anchor);
    attached = true;
    anchor.click();
  } finally {
    if (attached) {
      try {
        document.body.removeChild(anchor);
      } catch {
        // removal refused: contained
      }
    }
    try {
      URL.revokeObjectURL(url);
    } catch {
      // revoke refused: contained
    }
  }
}

type FillsExportState =
  | { kind: "idle" }
  | { kind: "busy" }
  | { kind: "saved"; fills: number; skipped: number; filename: string }
  | { kind: "failed"; code: string };

function plural(count: number, one: string, many: string): string {
  return `${count} ${count === 1 ? one : many}`;
}

/** What a saved export says, in plain words. */
function savedText(fills: number, skipped: number, filename: string): string {
  const saved =
    fills === 0
      ? `No paper fills yet. Saved ${filename} with the starting cash row only.`
      : `Saved ${plural(fills, "paper fill", "paper fills")} to ${filename}.`;
  if (skipped === 0) {
    return saved;
  }
  return `${saved} ${plural(skipped, "fill record", "fill records")} couldn't be read and ${
    skipped === 1 ? "isn't" : "aren't"
  } in the file.`;
}

/** Why an export failed, in plain words; the code itself stays under Details. */
function failedText(code: string): string {
  if (code === "secret_detected") {
    return "Export refused: a paper fill holds what looks like a private key or license token. No file was saved.";
  }
  if (code === "http_403") {
    return "Export refused: this page's session has ended. Reload the page, then export again. No file was saved.";
  }
  if (code === "network") {
    return "Couldn't reach Krellbot. No file was saved.";
  }
  if (code === "unexpected_format") {
    return "The export didn't match the documented file format, so no file was saved.";
  }
  if (code === "save_failed") {
    return "Your browser didn't take the file. No file was saved.";
  }
  return "Krellbot couldn't build the file. No file was saved.";
}

/**
 * Exports every paper fill as a CSV whose columns docs/export-schema.md
 * documents. The engine sends the rows; the file is built whole, through the
 * rehearsal export's formula guard, before the browser is handed it, so a
 * failure never leaves part of a file.
 */
function PaperFillsCsvExport({ exportFills }: { exportFills: () => Promise<PaperFillsExport> }): JSX.Element {
  const [state, setState] = useState<FillsExportState>({ kind: "idle" });

  // One export at a time: the button is disabled from the click until the file is saved or refused.
  const handleExport = async (): Promise<void> => {
    setState({ kind: "busy" });
    let exported: PaperFillsExport;
    try {
      exported = await exportFills();
    } catch (reason) {
      setState({ kind: "failed", code: reason instanceof PaperFillsExportError ? reason.code : "export_failed" });
      return;
    }
    const filename = paperFillsFilename();
    try {
      saveCsvFile(toPaperFillsCsv(exported), filename);
    } catch {
      setState({ kind: "failed", code: "save_failed" });
      return;
    }
    setState({ kind: "saved", fills: exported.fills, skipped: exported.skippedFills, filename });
  };

  const status =
    state.kind === "busy"
      ? "Preparing the paper fills file…"
      : state.kind === "saved"
        ? savedText(state.fills, state.skipped, state.filename)
        : "Every paper fill as a CSV, with each paper wallet's starting cash. Simulated fills, not live trades.";

  return (
    <div className="kbot-paper-runs__export" data-testid="paper-fills-export">
      <button
        type="button"
        className="kbot-paper-runs__action"
        disabled={state.kind === "busy"}
        onClick={() => {
          void handleExport();
        }}
        data-testid="paper-fills-export-button"
      >
        Export paper fills (CSV)
      </button>
      <p className="kbot-paper-runs__export-status" role="status" aria-live="polite" data-testid="paper-fills-export-status">
        {status}
      </p>
      {state.kind === "failed" ? (
        <>
          <p className="kbot-paper-runs__error" role="alert" data-testid="paper-fills-export-error">
            {failedText(state.code)}
          </p>
          <details className="kbot-paper-runs__export-details" data-testid="paper-fills-export-details">
            <summary>Details</summary>
            <code>{state.code}</code>
          </details>
        </>
      ) : null}
    </div>
  );
}

export function LastRunsPanel({ client, refreshKey = 0, fillsExport }: LastRunsPanelProps): JSX.Element {
  const detailId = useId();
  const trigger = useRef<HTMLTableRowElement>(null);
  const detail = useRef<HTMLElement>(null);
  const search = useRef<HTMLInputElement>(null);
  const [runs, setRuns] = useState<PaperRun[] | null>(null);
  const [leftovers, setLeftovers] = useState<Leftovers>(NO_LEFTOVERS);
  const [venue, setVenue] = useState("");
  const [query, setQuery] = useState("");
  const [status, setStatus] = useState<PaperRun["status"]>("");
  const [selected, setSelected] = useState<PaperRun | null>(null);
  const [loading, setLoading] = useState(true);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [fillPrices, setFillPrices] = useState<FillPrices | null>(null);
  const readsFillPrices = client.listRunFills !== undefined;
  // M30.3: with an export client, the panel offers the paper fills export.
  const exportPaperFills = fillsExport?.exportPaperFills.bind(fillsExport);

  // Each selected run object (a fresh one after every Refresh) reads its
  // fills' amounts once. An answer for a run that is no longer selected is
  // dropped, so one run never shows another's prices.
  useEffect(() => {
    if (selected === null || client.listRunFills === undefined) {
      return;
    }
    let current = true;
    const run = selected;
    setFillPrices({ run, state: "loading" });
    client
      .listRunFills(run.venue, run.pair)
      .then((fills) => {
        if (current) {
          setFillPrices({ run, state: "ready", fills });
        }
      })
      .catch((err: unknown) => {
        if (current) {
          setFillPrices({
            run,
            state: "error",
            message: err instanceof Error ? err.message : "fill prices unavailable",
          });
        }
      });
    return () => {
      current = false;
    };
  }, [client, selected]);

  const load = useCallback(async (): Promise<void> => {
    setLoading(true);
    setErrorMessage(null);
    // Read with the runs, so a stopped run never shows "closed" first.
    const leftRead = readLeftovers(client);
    try {
      const history = await client.listRuns();
      const left = await leftRead;
      if (left !== null) {
        setLeftovers(left);
      }
      setRuns(history.runs);
      // Reconcile the selection with what the wire actually returned: the
      // same identity re-selects its fresh object (actual detail and fills,
      // row highlight/aria follow it); an identity the refresh no longer
      // returns closes its obsolete detail. A closed detail stays closed —
      // this never auto-selects, and a failed read below never lands here.
      setSelected((previous) => {
        if (previous === null) {
          return null;
        }
        return (
          history.runs.find((run) => runIdentity(run) === runIdentity(previous)) ??
          null
        );
      });
    } catch (err) {
      // A failed read leaves the last good table in place when there is
      // one; otherwise the panel says so instead of inventing runs.
      setRuns((previous) => previous ?? []);
      setErrorMessage(
        err instanceof Error ? err.message : "Paper history unavailable",
      );
    } finally {
      setLoading(false);
    }
  }, [client]);

  useEffect(() => {
    let cancelled = false;
    const leftRead = readLeftovers(client);
    client
      .listRuns()
      .then(async (history) => {
        const left = await leftRead;
        if (cancelled) {
          return;
        }
        if (left !== null) {
          setLeftovers(left);
        }
        setRuns(history.runs);
        setLoading(false);
      })
      .catch((err: unknown) => {
        if (cancelled) {
          return;
        }
        setRuns([]);
        setLoading(false);
        setErrorMessage(
          err instanceof Error ? err.message : "Paper history unavailable",
        );
      });
    return () => {
      cancelled = true;
    };
  }, [client]);

  // Mount is not a bump.
  const lastRefreshKeyRef = useRef(refreshKey);
  useEffect(() => {
    if (refreshKey === lastRefreshKeyRef.current) {
      return;
    }
    lastRefreshKeyRef.current = refreshKey;
    if (!loading) {
      void load();
    }
  }, [refreshKey]);

  const handleRefresh = (): void => {
    void load();
  };

  const handleSelectRun = (run: PaperRun, row: HTMLTableRowElement): void => {
    trigger.current = row;
    setSelected(run);
    // Only an explicit choice may move the viewport, never a refresh.
    window.requestAnimationFrame?.(() => {
      if (trigger.current === row) detail.current?.scrollIntoView?.({ block: "nearest" });
    });
  };

  const handleCloseDetail = (): void => {
    setSelected(null);
    // A filter can remove the original row while its detail stays open.
    (trigger.current?.isConnected ? trigger.current : search.current)?.focus();
    trigger.current = null;
  };

  const venues = Array.from(new Set((runs ?? []).map((run) => run.venue)));
  const statuses = Array.from(new Set((runs ?? []).map((run) => run.status)));
  // A refresh can remove the last record matching an explicit filter
  // selection. The select keeps its controlled value, so that value has
  // to survive as a real option: a native select whose value matches no
  // option reads as all/blank while the predicate still filters. Derived
  // options come first, the merge never duplicates a value that returns
  // on a later refresh, and "" (all) is never re-added.
  const venueOptions =
    venue === "" ? venues : Array.from(new Set([...venues, venue]));
  const statusOptions =
    status === "" ? statuses : Array.from(new Set([...statuses, status]));
  const needle = query.trim().toLowerCase();
  const filteredRuns = (runs ?? []).filter((runRow) =>
    (venue === "" || runRow.venue === venue) &&
    (status === "" || runRow.status === status) &&
    (needle === "" || [runRow.pack_id, runRow.pair, formatPair(runRow), formatStrategyName(runRow.pack_id), runRow.summary].some(
      (field) => field.toLowerCase().includes(needle),
    )),
  );
  const filtersActive = venue !== "" || query !== "" || status !== "";
  const prices = fillPrices !== null && fillPrices.run === selected ? fillPrices : null;
  const pricedFills = new Map<string, PaperRunFillAmounts>(
    prices?.state === "ready" ? prices.fills.fills.map((fill) => [fill.coid, fill]) : [],
  );
  const base = prices?.state === "ready" ? prices.fills.base : "";
  const quote = prices?.state === "ready" ? prices.fills.quote : "";
  const pricesUnavailable =
    prices?.state === "error" ? prices.message.replace(/^fill prices unavailable:?\s*/i, "") : "";
  const pricesNote =
    prices === null || prices.state === "ready"
      ? null
      : prices.state === "loading"
        ? "Reading fill prices…"
        : pricesUnavailable === ""
          ? "Fill prices unavailable."
          : `Fill prices unavailable: ${pricesUnavailable}`;
  const selectedLeft = selected !== null ? leftoverOf(selected, leftovers) : undefined;

  return (
    <section
      className="kbot-paper-runs"
      role="region"
      aria-label="Paper last runs"
      data-testid="paper-last-runs-panel"
    >
      <header className="kbot-paper-runs__head">
        <div className="kbot-paper-runs__head-titles">
          <h2 className="kbot-paper-runs__title">Paper runs</h2>
          {runs !== null && (runs.length !== 0 || !errorMessage) ? (
            <p
              className="kbot-paper-runs__count"
              data-testid="paper-last-runs-count"
            >
              {runCountLabel(runs.length)}
            </p>
          ) : null}
        </div>
        <button
          type="button"
          className="kbot-paper-runs__action"
          onClick={handleRefresh}
          disabled={loading}
          data-testid="paper-last-runs-refresh"
        >
          Refresh
        </button>
        <div className="kbot-paper-runs__filters" role="group" aria-label="Filter paper runs" data-testid="paper-last-runs-filter">
          <label>
            Venue
            <select aria-label="Filter runs by venue" value={venue} onChange={(event) => setVenue(event.target.value)} data-testid="paper-last-runs-filter-venue">
              <option value="">all</option>
              {venueOptions.map((option) => <option key={option} value={option}>Venue: {option}</option>)}
            </select>
          </label>
          <label>
            Search
            <input ref={search} type="text" placeholder="Strategy, pair or result" aria-label="Search runs by pack, pair or summary" value={query} onChange={(event) => setQuery(event.target.value)} data-testid="paper-last-runs-filter-query" />
          </label>
          <label>
            Status
            <select aria-label="Filter runs by status" value={status} onChange={(event) => setStatus(event.target.value)} data-testid="paper-last-runs-filter-status">
              <option value="">all</option>
              {statusOptions.map((option) => <option key={option} value={option}>{option}</option>)}
            </select>
          </label>
          {filtersActive ? (
            <button type="button" className="kbot-paper-runs__action" data-testid="paper-last-runs-filter-clear" onClick={() => {
              setVenue("");
              setQuery("");
              setStatus("");
              search.current?.focus();
            }}>
              Clear filters
            </button>
          ) : null}
        </div>
      </header>
      <div className="kbot-paper-runs__body">
        <section
          className="kbot-paper-runs__panel"
          aria-label="Paper run history list"
          data-testid="paper-last-runs-list-panel"
        >
          {filteredRuns.length > 0 ? (
            <p className="kbot-paper-runs__hint" role="status">
              {filtersActive ? `Showing ${filteredRuns.length} of ${runs?.length}. ` : ""}
              Select a run to see its simulated fills. Times are local.
            </p>
          ) : null}
          {errorMessage !== null ? (
            <div>
              <p>{runs?.length ? "Showing the last available history." : "History unavailable."} Choose Refresh to try again.</p>
              <p className="kbot-paper-runs__error" role="alert" data-testid="paper-last-runs-error">{errorMessage}</p>
            </div>
          ) : null}
          {loading && runs === null ? (
            <p
              className="kbot-paper-runs__empty"
              data-testid="paper-last-runs-loading"
            >
              Loading paper runs…
            </p>
          ) : runs !== null && runs.length === 0 ? (
            <p className="kbot-paper-runs__empty" hidden={errorMessage !== null} data-testid="paper-last-runs-empty">
              No journalled paper runs yet — an armed pack waits for its first
              tick.
            </p>
          ) : runs !== null && filteredRuns.length === 0 ? (
            <p className="kbot-paper-runs__empty" data-testid="paper-last-runs-filter-empty">
              No runs match the current filters.
            </p>
          ) : runs !== null ? (
            <div
              className="kbot-paper-runs__scroll"
              data-testid="paper-last-runs-scroll"
            >
              <table className="kbot-paper-runs__table" data-testid="paper-last-runs-table">
                <thead>
                  <tr>
                    <th scope="col">Venue</th>
                    <th scope="col">Pair</th>
                    <th scope="col">Started</th>
                    <th scope="col">Ended</th>
                    <th scope="col">Status</th>
                    <th scope="col">Fills</th>
                    <th scope="col">Last refusal</th>
                    <th scope="col">Result</th>
                    <th scope="col">
                      <span aria-hidden="true">Open</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {filteredRuns.map((run) => {
                    const left = leftoverOf(run, leftovers);
                    const tone = left !== undefined ? "caution" : statusChipTone(run.status);
                    const isSelected = selected === run;
                    return (
                      <tr
                        key={runIdentity(run)}
                        className={`kbot-paper-runs__row${
                          isSelected ? " kbot-paper-runs__row--selected" : ""
                        }`}
                        tabIndex={0}
                        aria-expanded={isSelected}
                        aria-controls={detailId}
                        aria-label={`Open run detail for ${run.venue} ${run.pair}`}
                        onClick={(event) => {
                          handleSelectRun(run, event.currentTarget);
                        }}
                        onKeyDown={(event) => {
                          if (event.key === "Enter" || event.key === " ") {
                            event.preventDefault();
                            handleSelectRun(run, event.currentTarget);
                          }
                        }}
                        data-testid={`paper-last-runs-row-${run.venue}-${run.pair}`}
                      >
                        <td className="kbot-paper-runs__venue" data-label="Venue">{run.venue}</td>
                        <td className="kbot-paper-runs__pair" data-label="Pair">{run.pair}</td>
                        <td className="kbot-paper-runs__ts" data-label="Started">
                          <RunTime ts_ms={run.first_ts_ms} />
                        </td>
                        <td className="kbot-paper-runs__ts" data-label="Ended">
                          <EndedTime run={run} />
                        </td>
                        <td className="kbot-paper-runs__status" data-label="Status">
                          <span
                            className={`kbot-paper-runs__chip${
                              tone === "neutral"
                                ? ""
                                : ` kbot-paper-runs__chip--${tone}`
                            }`}
                            data-testid={`paper-last-runs-status-${run.venue}-${run.pair}`}
                          >
                            {left !== undefined ? LEFT_IN_PLACE_LABEL : run.status}
                          </span>
                          {left !== undefined ? (
                            <span
                              className="kbot-paper-runs__left"
                              data-testid={`paper-last-runs-left-${run.venue}-${run.pair}`}
                              title={leftInPlaceTitle(left)}
                            >
                              {leftInPlaceSentence(left)}
                            </span>
                          ) : null}
                        </td>
                        <td
                          className="kbot-paper-runs__num"
                          data-label="Fills"
                          data-testid={`paper-last-runs-fills-${run.venue}-${run.pair}`}
                        >
                          {run.recent_fills.length}
                        </td>
                        <td
                          className={`kbot-paper-runs__refusal${
                            run.last_refusal_code !== null
                              ? " kbot-paper-runs__refusal--present"
                              : ""
                          }`}
                          title={run.last_refusal_code ?? undefined}
                          data-label="Last refusal"
                        >
                          {run.last_refusal_code !== null ? refusalHistory(run.last_refusal_code) : "none"}
                        </td>
                        <td
                          className="kbot-paper-runs__result"
                          title={run.last_refusal_code ?? undefined}
                          data-label="Result"
                        >
                          {summaryOf(run, left)}
                        </td>
                        <td className="kbot-paper-runs__row-open">
                          <span aria-hidden="true">›</span>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          ) : null}
        </section>
        {selected !== null ? (
          <section
            className="kbot-paper-runs__panel kbot-paper-runs__detail"
            id={detailId}
            ref={detail}
            onKeyDown={(event) => {
              if (event.key === "Escape") handleCloseDetail();
            }}
            aria-label="Selected paper run detail"
            data-testid="paper-last-runs-detail"
          >
            <div className="kbot-paper-runs__detail-head">
              <h3 className="kbot-paper-runs__panel-title">
                {formatMarket(selected)} · {formatStrategyName(selected.pack_id) || "Run detail"}
              </h3>
              <button
                type="button"
                className="kbot-paper-runs__action"
                onClick={handleCloseDetail}
                data-testid="paper-last-runs-detail-close"
              >
                Close detail
              </button>
            </div>
            <p
              className="kbot-paper-runs__summary"
              data-testid="paper-last-runs-detail-summary"
            >
              {summaryOf(selected, selectedLeft)}
            </p>
            {selectedLeft !== undefined ? (
              <p
                className="kbot-paper-runs__left-callout"
                data-testid="paper-last-runs-detail-left"
                title={leftInPlaceTitle(selectedLeft)}
              >
                {leftInPlaceSentence(selectedLeft)}
              </p>
            ) : null}
            {readsFillPrices && pricesNote !== null && selected.recent_fills.length > 0 ? (
              <p
                className={
                  prices?.state === "error" ? "kbot-paper-runs__error" : "kbot-paper-runs__empty"
                }
                role={prices?.state === "error" ? "alert" : undefined}
                data-testid="paper-last-runs-fill-prices-state"
              >
                {pricesNote}
              </p>
            ) : null}
            {selected.recent_fills.length > 0 ? (
              <div
                className="kbot-paper-runs__scroll"
                tabIndex={0}
                role="region"
                aria-label="Fills"
                data-testid="paper-last-runs-fills-scroll"
              >
                <table
                  className="kbot-paper-runs__fills"
                  aria-label={`Fills for ${selected.pair} on ${selected.venue}`}
                  data-testid="paper-last-runs-fills-table"
                >
                  <thead>
                    <tr>
                      <th scope="col">Time</th>
                      <th scope="col" className="kbot-paper-runs__fill-pair">Pair</th>
                      <th scope="col">Side</th>
                      {readsFillPrices ? (
                        <>
                          <th scope="col">Qty</th>
                          <th scope="col">Price</th>
                          <th scope="col">Fee</th>
                          <th scope="col">Stop trigger</th>
                        </>
                      ) : null}
                      <th scope="col" title="Client order ID">Coid</th>
                    </tr>
                  </thead>
                  <tbody>
                    {selected.recent_fills.map((fill, index) => {
                      const sideTone = sideBadgeTone(fill.side);
                      const priced = pricedFills.get(fill.coid);
                      return (
                        <tr key={`${fill.coid}|${fill.ts_ms}|${index}`}>
                          <td className="kbot-paper-runs__ts">
                            <RunTime ts_ms={fill.ts_ms} breakable />
                          </td>
                          {/* The paper-history wire carries pair at the run level,
                              not on the adapted fill objects (see adaptHistory in
                              client.ts), so every fill row reuses selected.pair. */}
                          <td className="kbot-paper-runs__pair kbot-paper-runs__fill-pair">{selected.pair}</td>
                          <td>
                            <span
                              className={`kbot-paper-runs__side${
                                sideTone === ""
                                  ? ""
                                  : ` kbot-paper-runs__side--${sideTone}`
                              }`}
                            >
                              {fill.side}
                            </span>
                          </td>
                          {readsFillPrices ? (
                            <>
                              <td className="kbot-paper-runs__num">
                                {priced?.qty != null ? <Amount value={priced.qty} asset={base} kind="quantity" /> : "—"}
                              </td>
                              <td className="kbot-paper-runs__num">
                                {priced?.price != null ? <Amount value={priced.price} asset={quote} kind="price" /> : "—"}
                              </td>
                              <td className="kbot-paper-runs__num">
                                {priced === undefined ? (
                                  "—"
                                ) : priced.fee === null ? (
                                  "Unavailable"
                                ) : (
                                  <Amount value={priced.fee} asset={priced.fee_asset ?? quote} kind="money" />
                                )}
                              </td>
                              <td className="kbot-paper-runs__num">
                                {priced === undefined ? "—" : <StopTrigger fill={priced} quote={quote} />}
                              </td>
                            </>
                          ) : null}
                          <td className="kbot-paper-runs__coid">{fill.coid}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            ) : (
              <p
                className="kbot-paper-runs__fills-empty"
                data-testid="paper-last-runs-fills-empty"
              >
                no fills in this run
              </p>
            )}
            {selected.status === "active" && selected.mode === "paper"
              && ["coinbase", "kraken"].includes(selected.venue) ? (
              <SpotStopVariant run={selected} key={JSON.stringify([selected.venue,selected.pair,selected.pack_id,selected.last_ts_ms])} />
            ) : null}
          </section>
        ) : null}
      </div>
      <SpotBooks />
      {exportPaperFills !== undefined ? <PaperFillsCsvExport exportFills={exportPaperFills} /> : null}
    </section>
  );
}
