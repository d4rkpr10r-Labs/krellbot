import { useCallback, useEffect, useId, useRef, useState, type JSX } from "react";
import "./LastRunsPanel.signal.css";
import {
  exactTitle,
  formatMoney,
  formatPrice,
  formatQuantity,
} from "../../components/format/decimalFormat";
import type { PaperClient, PaperRun, PaperRunFillAmounts, PaperRunFills, PaperRunsClient } from "./client";
import {
  LEFT_IN_PLACE_LABEL,
  leftInPlaceKey,
  leftInPlaceSentence,
  leftInPlaceTitle,
  type PaperLeftInPlace,
} from "./leftInPlace";
import { refusalHistory, summaryWithPlainRefusal } from "./refusalWords";

export type { PaperClient, PaperRunsClient } from "./client";

export type LastRunsPanelProps = {
  client: PaperClient & PaperRunsClient;
  /**
   * Incrementing this key re-runs Refresh once (the person selected Run
   * again). A bump while a read is in flight is skipped: that read is fresh.
   */
  refreshKey?: number;
};

// Run-row times render as UTC ISO strings; a missing, non-finite or
// out-of-Date-range stamp shows the same "—" as an absent one, never a
// fabricated date — and never a RangeError that would take the whole
// history table down with one bad row.
function formatTime(ts_ms: number): string {
  if (!ts_ms || !Number.isFinite(ts_ms)) {
    return "—";
  }
  const date = new Date(ts_ms);
  if (Number.isNaN(date.getTime())) {
    return "—";
  }
  return date.toISOString();
}

// Fills render in the viewer's local time, unlike the run rows above which
// stay UTC; a missing or invalid stamp shows "—", never a fabricated one.
function formatFillTime(ts_ms: number): string {
  if (!ts_ms || !Number.isFinite(ts_ms)) {
    return "—";
  }
  const date = new Date(ts_ms);
  if (Number.isNaN(date.getTime())) {
    return "—";
  }
  const pad = (value: number): string => String(value).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`;
}

/** A fill's local time. On a phone the date and the time take a line each
 *  (the break shows only there); the text stays the one ISO stamp. */
function FillTime({ ts_ms }: { ts_ms: number }): JSX.Element {
  const stamp = formatFillTime(ts_ms);
  const split = stamp.indexOf("T");
  if (split < 0) {
    return <>{stamp}</>;
  }
  return (
    <>
      {stamp.slice(0, split)}
      <br className="kbot-paper-runs__stamp-break" />
      {stamp.slice(split)}
    </>
  );
}

/** Run-count chip copy: the real total read from the wire. */
function runCountLabel(count: number): string {
  return count === 1 ? "1 run" : `${count} runs`;
}

/** What the Ended cell says for a run that is still running: it has no end. */
const STILL_RUNNING = "Still running";
/** Shown, not only in a title, before the last check of a stopped run whose stop time isn't known. */
const STOP_TIME_UNKNOWN = "Stop time unknown. Last check:";

/**
 * The Ended cell (M39.37). A stopped run ends at its stop, as its stop's
 * receipt recorded it (`ended_ts_ms`). A run still running has no end time.
 * When a stopped run's stop time isn't known (it was stopped before stop
 * times were recorded, or a check landed after its stop), the cell shows its
 * last check and says, in visible text, that the stop time is unknown.
 */
function EndedCell({ run }: { run: PaperRun }): JSX.Element {
  if (run.status === "active") {
    return <>{STILL_RUNNING}</>;
  }
  if (run.ended_ts_ms !== undefined) {
    return <>{formatTime(run.ended_ts_ms)}</>;
  }
  const lastCheck = formatTime(run.last_ts_ms);
  if (lastCheck === "—") {
    return <>{lastCheck}</>;
  }
  return (
    <>
      <span className="kbot-paper-runs__ended-unknown">{STOP_TIME_UNKNOWN}</span> <span>{lastCheck}</span>
    </>
  );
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
 * price exactly as sent up to 8 places (rounded only past 8), a fee in the
 * quote's cents. A rounded value keeps its exact text in a `title`. The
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

export function LastRunsPanel({ client, refreshKey = 0 }: LastRunsPanelProps): JSX.Element {
  const detailId = useId();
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

  const handleSelectRun = (run: PaperRun): void => {
    setSelected(run);
  };

  const handleCloseDetail = (): void => {
    setSelected(null);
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
    (needle === "" || [runRow.pack_id, runRow.pair, runRow.summary].some(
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
          {runs !== null ? (
            <p
              className="kbot-paper-runs__count"
              data-testid="paper-last-runs-count"
            >
              {runCountLabel(runs.length)}
            </p>
          ) : null}
        </div>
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
            <input type="text" aria-label="Search runs by pack, pair or summary" value={query} onChange={(event) => setQuery(event.target.value)} data-testid="paper-last-runs-filter-query" />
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
            }}>
              Clear filters
            </button>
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
      </header>
      <div className="kbot-paper-runs__body">
        <section
          className="kbot-paper-runs__panel"
          aria-label="Paper run history list"
          data-testid="paper-last-runs-list-panel"
        >
          <h3 className="kbot-paper-runs__panel-title">Runs</h3>
          {errorMessage !== null ? (
            <p
              className="kbot-paper-runs__error"
              role="alert"
              data-testid="paper-last-runs-error"
            >
              {errorMessage}
            </p>
          ) : null}
          {loading && runs === null ? (
            <p
              className="kbot-paper-runs__empty"
              data-testid="paper-last-runs-loading"
            >
              Loading paper runs…
            </p>
          ) : runs !== null && runs.length === 0 ? (
            <p className="kbot-paper-runs__empty" data-testid="paper-last-runs-empty">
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
                        onClick={() => {
                          handleSelectRun(run);
                        }}
                        onKeyDown={(event) => {
                          if (event.key === "Enter" || event.key === " ") {
                            event.preventDefault();
                            handleSelectRun(run);
                          }
                        }}
                        data-testid={`paper-last-runs-row-${run.venue}-${run.pair}`}
                      >
                        <td className="kbot-paper-runs__venue" data-label="Venue">{run.venue}</td>
                        <td className="kbot-paper-runs__pair" data-label="Pair">{run.pair}</td>
                        <td className="kbot-paper-runs__ts" data-label="Started">
                          {formatTime(run.first_ts_ms)}
                        </td>
                        <td className="kbot-paper-runs__ts" data-label="Ended">
                          <EndedCell run={run} />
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
            aria-label="Selected paper run detail"
            data-testid="paper-last-runs-detail"
          >
            <div className="kbot-paper-runs__detail-head">
              <h3 className="kbot-paper-runs__panel-title">Run detail</h3>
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
                      <th scope="col">Coid</th>
                    </tr>
                  </thead>
                  <tbody>
                    {selected.recent_fills.map((fill, index) => {
                      const sideTone = sideBadgeTone(fill.side);
                      const priced = pricedFills.get(fill.coid);
                      return (
                        <tr key={`${fill.coid}|${fill.ts_ms}|${index}`}>
                          <td className="kbot-paper-runs__ts">
                            <FillTime ts_ms={fill.ts_ms} />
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
                                  <Amount value={priced.fee} asset={quote} kind="money" />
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
          </section>
        ) : null}
      </div>
    </section>
  );
}
