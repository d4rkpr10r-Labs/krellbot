import { useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type JSX, type KeyboardEvent as ReactKeyboardEvent } from "react";
import { useEntryFreeze } from "../operations/EntryFreeze";
import "./ArmedRecordsList.signal.css";
import type { PaperArmedClient, PaperArmedRecord, PaperClient, PaperDailyLossLimitClient } from "./client";
import { entriesStatusText, marketKey, useLossLimitHolds } from "./entriesHold";
import { PAUSE_NEW_BUYS_DISCLOSURE, STOP_RUN_DISCLOSURE } from "./stopRunDisclosure";
// M31.1: diff before arming a different revision (block at the end of this file).
import { createCapitalCommitmentsHttpClient } from "./client";
import type { CapitalCommitmentsClient, PaperCommandResult, PaperStatusSelect } from "./client";
import { leftInPlaceSentence } from "./leftInPlace";
import { summarizePaperCommandRefusal } from "./paperCommandRefusalSummary";
import { diffRevisionPacks, type RevisionCompareChange } from "../strategies/RevisionCompare";
import { createLibraryClient } from "../strategies/libraryClient";

export type { PaperArmedClient, PaperArmedRecord } from "./client";

export type ArmedRecordsListProps = {
  /** Without `getDailyLossLimit`, Entries reads only `entries_paused`. */
  client: PaperArmedClient & Partial<PaperDailyLossLimitClient>;
  /** Reports the current armed-row selection to the shell inspector. */
  onSelectionChange?: (record: PaperArmedRecord | null) => void;
  /**
   * Incrementing this key triggers a quiet re-read (for example right
   * after StatusPanel confirms an arm, pause, resume, or stop) without
   * flashing the loading state.
   */
  refreshKey?: number;
  /**
   * Incrementing this key re-runs the list's Refresh once (the person
   * selected Run again). A bump while a row command or a Refresh is in
   * flight is skipped: that work ends with its own read.
   */
  runRefreshKey?: number;
  /**
   * Called once when a row's pause, resume or stop is confirmed, before the
   * list's own re-read, so the shell can tell the other Run panels (Paper
   * status counts the runs left after a stop).
   */
  onCommandConfirmed?: (command: "pause" | "resume" | "disarm") => void;
};

type LoadState =
  | { kind: "loading" }
  | { kind: "ready"; records: PaperArmedRecord[] }
  | { kind: "unavailable" };

/**
 * One row's risk cap, read from `GET /api/v1/paper/details` for that exact
 * (venue, pair). The closed `/api/v1/paper/armed` row never carries it.
 */
type RiskCapRead =
  | { kind: "reading" }
  | { kind: "read"; pct: string }
  | { kind: "unavailable" };

/** Cap reads belong to the list read they were started for, never a later one. */
type RiskCaps = {
  list: LoadState;
  byKey: Record<string, RiskCapRead>;
};

function rowKey(record: PaperArmedRecord): string {
  return `${record.venue}:${record.pair}`;
}

/**
 * Paper entries are sized as this percent of the paper wallet's free quote
 * cash at entry (run.tick's balance * cap rule), so the sentence names free
 * cash. A missing value says 'unavailable' — never a guessed number.
 */
function riskCapSentence(read: RiskCapRead): string {
  if (read.kind === "read") {
    return `Risk cap ${read.pct}% of free cash per entry`;
  }
  return read.kind === "reading" ? "Risk cap: reading…" : "Risk cap unavailable";
}

/** Armed-run count chip copy: the real total read from the wire. */
function armedCountLabel(count: number): string {
  return count === 1 ? "1 armed run" : `${count} armed runs`;
}

/** Entries chip tone: sage for an active armed record, coral for a
 *  paused one. The verbatim sentence carries the state. */
function entriesChipTone(entries_paused: boolean): string {
  return entries_paused ? "coral" : "sage";
}

export function ArmedRecordsList({
  client,
  onSelectionChange,
  refreshKey = 0,
  runRefreshKey = 0,
  onCommandConfirmed,
}: ArmedRecordsListProps): JSX.Element {
  const frozen = useEntryFreeze()?.state?.engaged === true;
  const [state, setState] = useState<LoadState>({ kind: "loading" });
  const [selected, setSelected] = useState<PaperArmedRecord | null>(null);
  const [inFlight, setInFlight] = useState(false);
  const [lastError, setLastError] = useState<string | null>(null);
  const [rowActionError, setRowActionError] = useState<string | null>(null);
  const [rowActionKind, setRowActionKind] = useState<"pause" | "resume" | "disarm" | null>(null);
  const [rowActionInFlight, setRowActionInFlight] = useState(false);
  const rowActionKey = useRef<string | null>(null);
  const runControlsDisclosureId = useId();

  // The shell may pass a legacy client that does not implement
  // listArmed (the pre-armed-records injected test client). Calling it
  // would throw synchronously, so probe for the method; anything that
  // fails resolves to the truthful unavailable state rather than a
  // manufactured empty list.
  const canListArmed =
    typeof client === "object" &&
    client !== null &&
    typeof client.listArmed === "function";
  const canReadDetails =
    typeof client === "object" &&
    client !== null &&
    typeof client.getDetails === "function";

  const listGeneration = useRef(0);
  const capGeneration = useRef(0);
  const [riskCaps, setRiskCaps] = useState<RiskCaps | null>(null);

  // Every list read re-reads each row's cap for its own (venue, pair). A
  // late answer for a superseded list read is dropped, and a row never shows
  // a cap read for another market.
  useEffect(() => {
    if (state.kind !== "ready") {
      return;
    }
    const list = state;
    const generation = ++capGeneration.current;
    const byKey: Record<string, RiskCapRead> = {};
    for (const row of list.records) {
      byKey[rowKey(row)] = { kind: canReadDetails ? "reading" : "unavailable" };
    }
    setRiskCaps({ list, byKey });
    const read = client.getDetails;
    if (!canReadDetails || read === undefined) {
      return;
    }
    const settle = (row: PaperArmedRecord, next: RiskCapRead): void => {
      if (generation !== capGeneration.current) {
        return;
      }
      setRiskCaps((current) =>
        current === null || current.list !== list
          ? current
          : { list, byKey: { ...current.byKey, [rowKey(row)]: next } },
      );
    };
    for (const row of list.records) {
      read
        .call(client, { venue: row.venue, pair: row.pair })
        .then((details) => {
          const pct =
            details.armed === true &&
            details.venue === row.venue &&
            details.pair === row.pair &&
            typeof details.risk_cap_pct === "string"
              ? details.risk_cap_pct
              : null;
          settle(row, pct === null ? { kind: "unavailable" } : { kind: "read", pct });
        })
        .catch(() => {
          settle(row, { kind: "unavailable" });
        });
    }
    return () => {
      capGeneration.current += 1;
    };
  }, [client, canReadDetails, state]);

  const riskCapFor = (row: PaperArmedRecord): RiskCapRead => {
    if (riskCaps !== null && riskCaps.list === state) {
      const read = riskCaps.byKey[rowKey(row)];
      if (read !== undefined) {
        return read;
      }
    }
    return { kind: canReadDetails ? "reading" : "unavailable" };
  };

  useEffect(() => {
    if (!canListArmed) {
      setState({ kind: "unavailable" });
      return;
    }
    const generation = ++listGeneration.current;
    let cancelled = false;
    setState({ kind: "loading" });
    client
      .listArmed()
      .then((view) => {
        if (cancelled || generation !== listGeneration.current) {
          return;
        }
        setState({ kind: "ready", records: view.records });
        setSelected((current) => {
          if (current === null) {
            return null;
          }
          const match = view.records.find(
            (row) => rowKey(row) === rowKey(current),
          );
          return match ?? null;
        });
      })
      .catch((err: unknown) => {
        if (cancelled || generation !== listGeneration.current) {
          return;
        }
        // A failed lookup means the list is unknown; never render an
        // empty-list claim from a failure.
        setState({ kind: "unavailable" });
        setLastError(err instanceof Error ? err.message : String(err));
      });
    return () => {
      cancelled = true;
    };
  }, [client, canListArmed]);

  const lastRefreshKeyRef = useRef(refreshKey);
  useEffect(() => {
    if (refreshKey === lastRefreshKeyRef.current) {
      return;
    }
    lastRefreshKeyRef.current = refreshKey;
    if (!canListArmed) {
      return;
    }
    const generation = ++listGeneration.current;
    let cancelled = false;
    client
      .listArmed()
      .then((view) => {
        if (cancelled || generation !== listGeneration.current) {
          return;
        }
        setState({ kind: "ready", records: view.records });
        setLastError(null);
        setSelected((current) => {
          if (current === null) {
            return null;
          }
          const match = view.records.find(
            (row) => rowKey(row) === rowKey(current),
          );
          return match ?? null;
        });
      })
      .catch((err: unknown) => {
        if (cancelled || generation !== listGeneration.current) {
          return;
        }
        // The read it replaced is dropped, so never leave the list loading.
        setState((shown) => (shown.kind === "ready" ? shown : { kind: "unavailable" }));
        setLastError(err instanceof Error ? err.message : String(err));
      });
    return () => {
      cancelled = true;
    };
  }, [refreshKey, client, canListArmed]);

  const refresh = async (): Promise<void> => {
    if (!canListArmed || inFlight) {
      return;
    }
    setInFlight(true);
    // A newer list read (after a command, or Refresh again) wins over this one.
    const generation = ++listGeneration.current;
    try {
      const view = await client.listArmed();
      if (generation !== listGeneration.current) {
        return;
      }
      setState({ kind: "ready", records: view.records });
      setLastError(null);
      setSelected((current) => {
        if (current === null) {
          return null;
        }
        const match = view.records.find(
          (row) => rowKey(row) === rowKey(current),
        );
        return match ?? null;
      });
    } catch (err) {
      if (generation !== listGeneration.current) {
        return;
      }
      // Keep the last good rows on a transient failure, but surface
      // the failure honestly rather than pretending the retry worked.
      setLastError(err instanceof Error ? err.message : String(err));
      setState((shown) => (shown.kind === "ready" ? shown : { kind: "unavailable" }));
    } finally {
      setInFlight(false);
    }
  };

  // Mount is not a bump. While the first read or a row command is in
  // flight the bump is skipped: that read is fresh, and that command ends
  // with its own read.
  const lastRunRefreshKeyRef = useRef(runRefreshKey);
  useEffect(() => {
    if (runRefreshKey === lastRunRefreshKeyRef.current) {
      return;
    }
    lastRunRefreshKeyRef.current = runRefreshKey;
    if (rowActionInFlight || state.kind === "loading") {
      return;
    }
    void refresh();
  }, [runRefreshKey]);

  const runRowAction = async (kind: "pause" | "resume" | "disarm"): Promise<void> => {
    if (selected === null || rowActionInFlight) {
      return;
    }
    const record = selected;
    const label =
      kind === "pause"
        ? "Pause new buys"
        : kind === "resume"
          ? "Resume new buys"
          : "Stop paper run";
    rowActionKey.current = rowKey(record);
    setRowActionKind(kind);
    setRowActionInFlight(true);
    setRowActionError(null);
    try {
      // The shell supplies the combined client; preserve the list-only prop contract.
      const commands = client as PaperArmedClient & PaperClient;
      const result = await (kind === "pause"
        ? commands.pauseEntries(record.venue, record.pair)
        : kind === "resume"
          ? commands.resumeEntries(record.venue, record.pair)
          : commands.disarm(record.venue, record.pair));
      if (result?.ok !== true) {
        throw new Error(result?.message || result?.code || "Command success was not confirmed");
      }
      // Told before this list's own re-read starts. Run's refresh signal it
      // leads to skips this list while that read is still in flight.
      onCommandConfirmed?.(kind);
      setRowActionError(null);
      setSelected(null);
      const generation = ++listGeneration.current;
      try {
        const view = await client.listArmed();
        if (generation === listGeneration.current) {
          setState({ kind: "ready", records: view.records });
          setLastError(null);
        }
      } catch (err) {
        // A confirmed command must not be reported as failed when only its readback fails.
        if (generation === listGeneration.current) {
          setLastError(err instanceof Error ? err.message : String(err));
        }
      }
    } catch (err) {
      setRowActionError(`${label} failed: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setRowActionInFlight(false);
    }
  };

  const rows = state.kind === "ready" ? state.records : [];
  // Whether the daily loss limit holds each row's new buys, read for its own
  // market once per list read and shown beside entries_paused (M39.36).
  const lossLimitHolds = useLossLimitHolds(client, rows, state);
  const entriesFor = (row: PaperArmedRecord): string =>
    entriesStatusText(row.entries_paused, lossLimitHolds.get(marketKey(row)) ?? null);

  // Pointer and keyboard toggle the exact same selection state.
  const toggleRow = (row: PaperArmedRecord): void => {
    const next =
      selected !== null && rowKey(selected) === rowKey(row) ? null : row;
    setSelected(next);
    onSelectionChange?.(next);
  };

  // Keyboard activation with native-button semantics: plain and Shift
  // chords of Enter/Space toggle the detail, Ctrl/Meta/Alt chords and
  // auto-repeats are left alone, unrelated keys keep their default.
  // Space is canceled on every press (repeats included) so a focused
  // row never scrolls the page.
  const handleRowKeyDown = (
    event: ReactKeyboardEvent<HTMLTableRowElement>,
    row: PaperArmedRecord,
  ): void => {
    if (event.key !== "Enter" && event.key !== " ") {
      return;
    }
    if (event.ctrlKey || event.metaKey || event.altKey) {
      return;
    }
    event.preventDefault();
    if (event.repeat) {
      return;
    }
    toggleRow(row);
  };

  return (
    <section
      className="kbot-paper-armed"
      role="region"
      aria-label="Armed records"
      data-testid="paper-armed-records"
    >
      <header
        className="kbot-paper-armed__head"
        data-testid="paper-armed-head"
      >
        <div className="kbot-paper-armed__head-titles">
          <h2 className="kbot-paper-armed__title">Armed paper runs</h2>
          {state.kind === "ready" ? (
            <p
              className="kbot-paper-armed__count"
              data-testid="paper-armed-count"
            >
              {armedCountLabel(rows.length)}
            </p>
          ) : null}
        </div>
        <button
          type="button"
          className="kbot-paper-armed__action"
          onClick={() => {
            void refresh();
          }}
          disabled={inFlight || !canListArmed}
        >
          {inFlight ? "Refreshing…" : "Refresh"}
        </button>
      </header>
      <div className="kbot-paper-armed__body">
        {state.kind === "loading" ? (
          <section
            className="kbot-paper-armed__panel"
            aria-label="Armed paper run list"
            data-testid="paper-armed-list-panel"
          >
            <h3 className="kbot-paper-armed__panel-title">Armed</h3>
            <p
              className="kbot-paper-armed__empty"
              data-testid="paper-armed-loading"
            >
              Loading armed records…
            </p>
          </section>
        ) : state.kind === "unavailable" ? (
          <section
            className="kbot-paper-armed__panel"
            aria-label="Armed paper run list"
            data-testid="paper-armed-list-panel"
          >
            <h3 className="kbot-paper-armed__panel-title">Armed</h3>
            <p
              className="kbot-paper-armed__empty"
              role="alert"
              data-testid="paper-armed-unavailable"
            >
              Armed records unavailable
            </p>
            {lastError !== null ? (
              <p className="kbot-paper-armed__error" data-testid="paper-armed-error">
                {lastError}
              </p>
            ) : null}
          </section>
        ) : rows.length === 0 ? (
          <section
            className="kbot-paper-armed__panel"
            aria-label="Armed paper run list"
            data-testid="paper-armed-list-panel"
          >
            <h3 className="kbot-paper-armed__panel-title">Armed</h3>
            <p
              className="kbot-paper-armed__empty kbot-paper-armed__empty--none"
              data-testid="paper-armed-empty"
            >
              No packs armed
            </p>
          </section>
        ) : (
          <>
            <section
              className="kbot-paper-armed__panel"
              aria-label="Armed paper run list"
              data-testid="paper-armed-list-panel"
            >
              <h3 className="kbot-paper-armed__panel-title">Armed</h3>
              <div
                className="kbot-paper-armed__scroll"
                data-testid="paper-armed-scroll"
              >
                <table
                  className="kbot-paper-armed__table"
                  data-testid="paper-armed-table"
                >
                  <thead>
                    <tr>
                      <th scope="col">Venue</th>
                      <th scope="col">Pair</th>
                      <th scope="col">Mode</th>
                      <th scope="col">Pack</th>
                      <th scope="col">Entries</th>
                      <th scope="col">Risk cap</th>
                      <th scope="col">
                        <span aria-hidden="true">Open</span>
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((row) => {
                      const isSelected =
                        selected !== null && rowKey(selected) === rowKey(row);
                      const held = lossLimitHolds.has(marketKey(row));
                      const tone = entriesChipTone(row.entries_paused || held);
                      return (
                        <tr
                          key={rowKey(row)}
                          className={`kbot-paper-armed__row${
                            isSelected
                              ? " kbot-paper-armed__row--selected"
                              : ""
                          }`}
                          data-testid="paper-armed-row"
                          data-venue={row.venue}
                          data-pair={row.pair}
                          tabIndex={0}
                          aria-label={`Toggle armed record detail for ${row.venue} ${row.pair}`}
                          onClick={() => {
                            toggleRow(row);
                          }}
                          onKeyDown={(event) => {
                            handleRowKeyDown(event, row);
                          }}
                        >
                          <td className="kbot-paper-armed__mono">{row.venue}</td>
                          <td className="kbot-paper-armed__pair">{row.pair}</td>
                          <td className="kbot-paper-armed__mono">{row.mode}</td>
                          <td className="kbot-paper-armed__mono">{row.pack_id}</td>
                          <td>
                            <span
                              className={`kbot-paper-armed__chip kbot-paper-armed__chip--${tone}${
                                held ? " kbot-paper-armed__chip--wrap" : ""
                              }`}
                              data-testid={`paper-armed-status-${row.venue}-${row.pair}`}
                            >
                              {entriesFor(row)}
                            </span>
                          </td>
                          <td data-testid={`paper-armed-risk-cap-${row.venue}-${row.pair}`}>
                            {riskCapSentence(riskCapFor(row))}
                          </td>
                          <td className="kbot-paper-armed__row-open">
                            <span aria-hidden="true">›</span>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </section>
            {selected !== null ? (
              <section
                className="kbot-paper-armed__panel kbot-paper-armed__detail"
                role="region"
                aria-label="Armed record detail"
                data-testid="paper-armed-detail"
              >
                <h3 className="kbot-paper-armed__detail-title">
                  {selected.pack_id} on {selected.venue} {selected.pair}
                </h3>
                <dl>
                  <div>
                    <dt>Venue</dt>
                    <dd>{selected.venue}</dd>
                  </div>
                  <div>
                    <dt>Pair</dt>
                    <dd>{selected.pair}</dd>
                  </div>
                  <div>
                    <dt>Mode</dt>
                    <dd>{selected.mode}</dd>
                  </div>
                  <div>
                    <dt>Pack</dt>
                    <dd>{selected.pack_id}</dd>
                  </div>
                  <div>
                    <dt>Entries</dt>
                    <dd>{entriesFor(selected)}</dd>
                  </div>
                </dl>
                <button
                  type="button"
                  className="kbot-paper-armed__row-action"
                  data-testid="paper-armed-row-pause"
                  aria-label={`Pause new buys on ${selected.venue} ${selected.pair}`}
                  aria-describedby={runControlsDisclosureId}
                  disabled={rowActionInFlight || !selected || selected.entries_paused === true}
                  onClick={() => { void runRowAction("pause"); }}
                >
                  Pause new buys
                </button>
                <button
                  type="button"
                  className="kbot-paper-armed__row-action"
                  data-testid="paper-armed-row-resume"
                  aria-label={`Resume new buys on ${selected.venue} ${selected.pair}`}
                  disabled={frozen || rowActionInFlight || !selected || selected.entries_paused === false}
                  onClick={() => { void runRowAction("resume"); }}
                >
                  Resume new buys
                </button>
                <button
                  type="button"
                  className="kbot-paper-armed__row-action"
                  data-testid="paper-armed-row-disarm"
                  aria-label={`Stop paper run ${selected.venue} ${selected.pair}`}
                  aria-describedby={runControlsDisclosureId}
                  disabled={rowActionInFlight}
                  onClick={() => { void runRowAction("disarm"); }}
                >
                  Stop paper run
                </button>
                <p
                  className="kbot-paper-armed__note"
                  id={runControlsDisclosureId}
                  data-testid="paper-armed-stop-run-disclosure"
                >
                  {PAUSE_NEW_BUYS_DISCLOSURE} {STOP_RUN_DISCLOSURE}
                </p>
                {rowActionError !== null && rowActionKind !== null && rowActionKey.current === rowKey(selected) ? (
                  <p
                    data-testid="paper-armed-row-action-error"
                    role="alert"
                    className="kbot-paper-armed__row-action-error"
                  >
                    {rowActionError}
                  </p>
                ) : null}
              </section>
            ) : null}
            {lastError !== null ? (
              <p
                className="kbot-paper-armed__error"
                role="alert"
                data-testid="paper-armed-refresh-error"
              >
                {lastError}
              </p>
            ) : null}
          </>
        )}
      </div>
    </section>
  );
}

// ============================================================================
// M31.1 · Show the diff before arming a different revision.
//
// Paper status's start form (StatusPanel's ArmForm) asks what already runs on
// the venue and pair it is about to arm, read through the existing
// `paper.export` command, and compares it with the picked revision by value,
// with RevisionCompare's path-level diff.
//
// - Nothing armed there: the plain start, as before.
// - The same rules, or another strategy (another pack id): the form says so
//   and sends nothing; one pack per venue and pair is unchanged.
// - Another revision of the strategy running there: the diff, and nothing is
//   sent until the person confirms. "Stop and start this revision" is offered
//   only when starting would lift no hold: a new run starts with new buys on
//   and no daily loss limit, and the kill switch refuses the start after the
//   stop. While new buys are paused or held after Close position, a daily
//   loss limit is set, the kill switch is on, or any of that can't be read,
//   the form says why instead. The confirm re-reads the armed bytes and the
//   holds, stops that run, then starts the picked revision with the form's
//   balance; a start that fails after the stop says what was left in place.
// - The armed bytes or the picked revision can't be read: the form says so
//   and shows no diff. The plain start may still go out; it never stops
//   anything, because the engine refuses a second pack on a venue and pair.
//
// No route, engine or `/paper/armed` change.
// ============================================================================

/** Reads a saved revision's pack (StatusPanel defaults to the strategies library read). */
export type ArmRevisionReader = {
  getJson(revisionId: string): Promise<{ bytes: string }>;
};

/**
 * The paper capital read (`GET /api/v1/paper/capital`, M30.4): each run's
 * starting cash and whether its next buy is held (StatusPanel defaults to the
 * capital commitments read).
 */
export type ArmCapitalReader = Pick<CapitalCommitmentsClient, "getCapital">;

/** What runs on a market compared with the revision picked to start there. */
export type ArmedPackComparison =
  | { kind: "nothing_armed" }
  | { kind: "same" }
  | { kind: "other_strategy"; armedPackId: string | null }
  | {
      kind: "different";
      packId: string;
      /** The armed bytes as `paper.export` returned them, to re-check at confirm. */
      armedBytes: string;
      changes: RevisionCompareChange[];
    }
  | { kind: "unreadable"; side: "running" | "picked"; detail: string };

const PACK_NOT_JSON = "its pack isn't readable JSON";

function armDiffReason(reason: unknown): string {
  return reason instanceof Error ? reason.message : String(reason);
}

function armDiffRefusalCode(reason: unknown): string | null {
  if (typeof reason !== "object" || reason === null) {
    return null;
  }
  const code = (reason as { code?: unknown }).code;
  return typeof code === "string" ? code : null;
}

function armDiffPack(bytes: string): Record<string, unknown> | null {
  try {
    const value = JSON.parse(bytes) as unknown;
    return typeof value === "object" && value !== null && !Array.isArray(value)
      ? (value as Record<string, unknown>)
      : null;
  } catch {
    return null;
  }
}

function marketWords(market: PaperStatusSelect): string {
  return `${market.venue} ${market.pair}`;
}

/**
 * Compare the pack armed on `market` with the saved revision `revisionId`.
 * `paper.export`'s `not_armed` refusal means nothing runs there; any other
 * failure is unreadable, never a guessed diff. A pack id that differs, or is
 * missing, is another strategy.
 */
export async function compareWithArmedPack(
  client: Pick<PaperClient, "exportPaperPack">,
  reader: ArmRevisionReader,
  market: PaperStatusSelect,
  revisionId: string,
): Promise<ArmedPackComparison> {
  const exportPack = client.exportPaperPack;
  if (exportPack === undefined) {
    return { kind: "unreadable", side: "running", detail: "this workstation can't read it" };
  }
  let armedBytes: string;
  try {
    armedBytes = (await exportPack.call(client, market.venue, market.pair)).bytes;
  } catch (reason) {
    if (armDiffRefusalCode(reason) === "not_armed") {
      return { kind: "nothing_armed" };
    }
    return { kind: "unreadable", side: "running", detail: armDiffReason(reason) };
  }
  const armed = armDiffPack(armedBytes);
  if (armed === null) {
    return { kind: "unreadable", side: "running", detail: PACK_NOT_JSON };
  }
  let pickedBytes: string;
  try {
    pickedBytes = (await reader.getJson(revisionId)).bytes;
  } catch (reason) {
    return { kind: "unreadable", side: "picked", detail: armDiffReason(reason) };
  }
  const picked = armDiffPack(pickedBytes);
  if (picked === null) {
    return { kind: "unreadable", side: "picked", detail: PACK_NOT_JSON };
  }
  const packId = typeof armed.id === "string" && armed.id !== "" ? armed.id : null;
  if (packId === null || picked.id !== packId) {
    return { kind: "other_strategy", armedPackId: packId };
  }
  const changes = diffRevisionPacks(armed, picked);
  return changes.length === 0
    ? { kind: "same" }
    : { kind: "different", packId, armedBytes, changes };
}

const CHANGE_PATH_SEGMENT = /([^.[\]]+)|\[(\d+)\]/g;

/**
 * A diff path in plain words: `markets[0].pair` reads "markets › item 1 ›
 * pair". The exact path stays on the row's `data-path` and `title`.
 */
export function plainChangePath(path: string): string {
  const words: string[] = [];
  for (const match of path.matchAll(CHANGE_PATH_SEGMENT)) {
    words.push(match[2] !== undefined ? `item ${Number(match[2]) + 1}` : match[1]);
  }
  return words.length === 0 ? "the whole strategy" : words.join(" › ");
}

/** Why "Stop and start this revision" isn't offered: the start would lift a hold, or can't start. */
export type ArmReplaceHold =
  | { kind: "kill_switch" }
  | { kind: "paused" }
  | { kind: "closed" }
  | { kind: "loss_limit"; pct: string }
  | { kind: "unchecked"; detail: string };

export type ArmReplaceChecks = {
  holds: ArmReplaceHold[];
  /** The running run's starting cash as the capital read quotes it; null when unknown. */
  runningBalance: string | null;
};

/**
 * Read what a stop and a new start would change beyond the rules: the
 * running run's next-buy hold and starting cash (the capital read), and its
 * daily loss limit. A read that fails or doesn't list the run is a hold too:
 * nothing is offered that can't be checked.
 */
export async function readReplaceChecks(
  client: Pick<PaperClient, "getDailyLossLimit">,
  capital: ArmCapitalReader,
  market: PaperStatusSelect,
  packId: string,
): Promise<ArmReplaceChecks> {
  const readLimit = client.getDailyLossLimit;
  const [capitalRead, limitRead] = await Promise.allSettled([
    capital.getCapital(),
    readLimit === undefined
      ? Promise.reject(new Error("this workstation can't read the daily loss limit"))
      : readLimit.call(client, market),
  ]);
  const holds: ArmReplaceHold[] = [];
  let runningBalance: string | null = null;
  if (capitalRead.status === "fulfilled") {
    const run = capitalRead.value.arms.find(
      (row) => row.venue === market.venue && row.pair === market.pair && row.pack_id === packId,
    );
    if (run === undefined) {
      holds.push({ kind: "unchecked", detail: "the paper capital read doesn't list this run" });
    } else {
      runningBalance = run.starting_cash;
      if (run.next_buy === "kill_switch") {
        holds.push({ kind: "kill_switch" });
      } else if (run.next_buy === "paused") {
        holds.push({ kind: "paused" });
      } else if (run.next_buy === "closed") {
        holds.push({ kind: "closed" });
      }
    }
  } else {
    holds.push({ kind: "unchecked", detail: armDiffReason(capitalRead.reason) });
  }
  if (limitRead.status === "fulfilled") {
    if (limitRead.value.armed !== true) {
      holds.push({ kind: "unchecked", detail: "the daily loss limit read found no run there" });
    } else if (typeof limitRead.value.daily_loss_limit_pct === "string") {
      holds.push({ kind: "loss_limit", pct: limitRead.value.daily_loss_limit_pct });
    }
  } else {
    holds.push({ kind: "unchecked", detail: armDiffReason(limitRead.reason) });
  }
  return { holds, runningBalance };
}

/** One plain sentence per hold, the checks that failed folded into one. */
function holdSentences(holds: ArmReplaceHold[], where: string): string {
  const sentences: string[] = [];
  for (const hold of holds) {
    if (hold.kind === "kill_switch") {
      sentences.push("The kill switch is on, so a new run can't start: stopping this one would leave nothing armed there.");
    } else if (hold.kind === "paused") {
      sentences.push(`New buys are paused on ${where}, and starting this revision would turn them back on.`);
    } else if (hold.kind === "closed") {
      sentences.push(
        `New buys on ${where} are held since you closed its position, and starting this revision would lift that hold.`,
      );
    } else if (hold.kind === "loss_limit") {
      sentences.push(`${where} has a ${hold.pct}% daily loss limit, and starting this revision would remove it.`);
    }
  }
  if (holds.some((hold) => hold.kind === "unchecked")) {
    sentences.push(`Couldn't check ${where} for paused buys, a daily loss limit or the kill switch.`);
  }
  return sentences.join(" ");
}

function holdGuidance(holds: ArmReplaceHold[]): string {
  return holds.some((hold) => hold.kind === "kill_switch")
    ? "Release the kill switch first."
    : "To start this revision there, stop that run yourself first.";
}

function uncheckedDetail(holds: ArmReplaceHold[]): string | null {
  const details = holds.flatMap((hold) => (hold.kind === "unchecked" ? [hold.detail] : []));
  return details.length === 0 ? null : details.join("; ");
}

/** Exact decimal text compared as a number, without floats: "1000" equals "1000.00". */
function sameDecimal(left: string, right: string): boolean {
  const norm = (text: string): string => {
    const [whole, fraction = ""] = text.trim().split(".");
    const digits = whole.replace(/^0+(?=\d)/, "");
    const rest = fraction.replace(/0+$/, "");
    return rest === "" ? digits : `${digits}.${rest}`;
  };
  return norm(left) === norm(right);
}

/** A shown diff: what its confirm stops and then starts, and what it would change beyond the rules. */
export type ArmReplacePlan = {
  market: PaperStatusSelect;
  revisionId: string;
  balance: string;
  packId: string;
  armedBytes: string;
  changes: RevisionCompareChange[];
  runningBalance: string | null;
  /** Non-empty: the stop and start is not offered, and the form says why. */
  holds: ArmReplaceHold[];
};

/** A sentence for the person, with any raw transport text kept for a closed Details. */
export type ArmDiffNotice = { text: string; detail: string | null };

export type ArmDiffState =
  | { kind: "idle" }
  | { kind: "comparing" }
  | { kind: "unreadable"; market: PaperStatusSelect; side: "running" | "picked"; detail: string }
  | { kind: "confirm"; plan: ArmReplacePlan }
  | { kind: "outcome"; notice: ArmDiffNotice };

export type ArmDiffTarget = {
  /** The market the start names; null when the form can't name its pair. */
  market: PaperStatusSelect | null;
  revisionId: string;
  balance: string;
};

/**
 * What the start form does next: send the plain start, hold it (a diff waits
 * for a decision, or the form changed meanwhile), or refuse it in plain words.
 */
export type ArmDiffCheck = { kind: "arm" } | { kind: "hold" } | { kind: "refuse"; message: string };

export type ArmDiffBeforeArm = {
  state: ArmDiffState;
  checkBeforeArm(target: ArmDiffTarget): Promise<ArmDiffCheck>;
  /**
   * The confirm's stop: re-read the armed bytes and the holds, and stop that
   * run only if both are as shown. The plan to start next, or null when
   * nothing was stopped (the form then shows why).
   */
  stopRunning(): Promise<ArmReplacePlan | null>;
  cancel(): void;
};

export type ArmDiffReaders = {
  revisions?: ArmRevisionReader;
  capital?: ArmCapitalReader;
};

function withoutFinalStop(text: string): string {
  return text.replace(/\.$/, "");
}

/**
 * The start form's comparison. `formKey` names the form's revision, venue
 * and balance: when it changes, a shown or pending comparison is withdrawn.
 * A client without `exportPaperPack` compares nothing and the form starts
 * exactly as before.
 */
export function useArmDiffBeforeArm(
  client: PaperClient,
  readers: ArmDiffReaders,
  formKey: string,
): ArmDiffBeforeArm {
  const [state, setState] = useState<ArmDiffState>({ kind: "idle" });
  const generation = useRef(0);
  const planRef = useRef<ArmReplacePlan | null>(null);
  const revisionReader = useMemo(() => readers.revisions ?? createLibraryClient(), [readers.revisions]);
  const capitalReader = useMemo(
    () => readers.capital ?? createCapitalCommitmentsHttpClient(),
    [readers.capital],
  );
  const canCompare = typeof client.exportPaperPack === "function";

  // A layout effect, so the reset lands with the form's change. A passive effect runs later: a press of the newly
  // enabled button in between was dropped as an old form's, with no message.
  useLayoutEffect(() => {
    generation.current += 1;
    planRef.current = null;
    setState({ kind: "idle" });
  }, [formKey]);

  const checkBeforeArm = async (target: ArmDiffTarget): Promise<ArmDiffCheck> => {
    planRef.current = null;
    const market = target.market;
    if (!canCompare || market === null) {
      setState({ kind: "idle" });
      return { kind: "arm" };
    }
    const where = marketWords(market);
    const current = ++generation.current;
    setState({ kind: "comparing" });
    const result = await compareWithArmedPack(client, revisionReader, market, target.revisionId);
    if (current !== generation.current) {
      // The form changed while comparing: this answer is for another start.
      return { kind: "hold" };
    }
    if (result.kind === "different") {
      const checks = await readReplaceChecks(client, capitalReader, market, result.packId);
      if (current !== generation.current) {
        return { kind: "hold" };
      }
      const plan: ArmReplacePlan = {
        market,
        revisionId: target.revisionId,
        balance: target.balance,
        packId: result.packId,
        armedBytes: result.armedBytes,
        changes: result.changes,
        runningBalance: checks.runningBalance,
        holds: checks.holds,
      };
      planRef.current = plan;
      setState({ kind: "confirm", plan });
      return { kind: "hold" };
    }
    if (result.kind === "unreadable") {
      setState({ kind: "unreadable", market, side: result.side, detail: result.detail });
      return { kind: "arm" };
    }
    setState({ kind: "idle" });
    if (result.kind === "same") {
      return { kind: "refuse", message: `This revision is already armed on ${where}, so there is nothing to start.` };
    }
    if (result.kind === "other_strategy") {
      const which = result.armedPackId === null ? "Another strategy" : `Another strategy (${result.armedPackId})`;
      return { kind: "refuse", message: `${which} is already armed on ${where}. Stop it first to start this one there.` };
    }
    return { kind: "arm" };
  };

  const stopRunning = async (): Promise<ArmReplacePlan | null> => {
    const plan = planRef.current;
    const exportPack = client.exportPaperPack;
    if (plan === null || exportPack === undefined || plan.holds.length > 0) {
      return null;
    }
    const { venue, pair } = plan.market;
    const where = marketWords(plan.market);
    const nothingStopped = (notice: ArmDiffNotice): null => {
      planRef.current = null;
      setState({ kind: "outcome", notice });
      return null;
    };
    const changed: ArmDiffNotice = {
      text: `What runs on ${where} changed since this comparison, so nothing was stopped. Press Start paper run to compare again.`,
      detail: null,
    };
    const [reread, checks] = await Promise.all([
      exportPack.call(client, venue, pair).then(
        (read) => ({ ok: true as const, bytes: read.bytes }),
        (reason: unknown) => ({ ok: false as const, reason }),
      ),
      readReplaceChecks(client, capitalReader, plan.market, plan.packId),
    ]);
    if (!reread.ok) {
      if (armDiffRefusalCode(reread.reason) === "not_armed") {
        return nothingStopped(changed);
      }
      return nothingStopped({
        text: `Couldn't read what runs on ${where} again, so nothing was stopped.`,
        detail: armDiffReason(reread.reason),
      });
    }
    if (reread.bytes !== plan.armedBytes) {
      return nothingStopped(changed);
    }
    if (checks.holds.length > 0) {
      return nothingStopped({
        text: `${holdSentences(checks.holds, where)} Nothing was stopped. ${holdGuidance(checks.holds)}`,
        detail: uncheckedDetail(checks.holds),
      });
    }
    let result: PaperCommandResult;
    try {
      result = await client.disarm(venue, pair);
    } catch (reason) {
      return nothingStopped({
        text: "Stop paper run outcome unknown, and nothing was started. Refresh status to see the server state before retrying.",
        detail: armDiffReason(reason),
      });
    }
    if (result?.ok !== true) {
      return nothingStopped({
        text: `${withoutFinalStop(summarizePaperCommandRefusal("Stop paper run", result).label)}. Nothing was started.`,
        detail: null,
      });
    }
    planRef.current = null;
    setState({ kind: "idle" });
    return plan;
  };

  const cancel = (): void => {
    generation.current += 1;
    planRef.current = null;
    setState({ kind: "idle" });
  };

  return { state, checkBeforeArm, stopRunning, cancel };
}

/**
 * What Paper status says when a confirmed stop was followed by a start that
 * was refused or whose outcome is unknown, whichever market it shows: what
 * the stop left in place on that market and how exit management transfers. Never throws.
 */
export async function replaceNotStartedNotice(
  client: Pick<PaperClient, "getLeftInPlace">,
  plan: Pick<ArmReplacePlan, "market" | "packId">,
  start: { kind: "refused"; label: string } | { kind: "unknown"; detail: string },
): Promise<ArmDiffNotice> {
  const where = marketWords(plan.market);
  const general = `the original strategy keeps managing exits on paper ticks for any position on ${where}.`;
  const next = `Starting a new revision on ${where} transfers exit management to that revision.`;
  if (start.kind === "unknown") {
    return {
      text:
        `Stopped the paper run on ${where}, but whether the revision you picked started is unknown. ` +
        `Refresh status to see the server state before retrying. If it didn't start, ${general} ${next}`,
      detail: start.detail,
    };
  }
  let left = `${general.charAt(0).toUpperCase()}${general.slice(1)}`;
  const read = client.getLeftInPlace;
  if (typeof read === "function") {
    try {
      const runs = await read.call(client, plan.market);
      const run = runs.find(
        (row) => row.venue === plan.market.venue && row.pair === plan.market.pair && row.pack_id === plan.packId,
      );
      if (run !== undefined) {
        left = leftInPlaceSentence(run.left_in_place, false, "confirmed-stop");
      }
    } catch {
      // Keep the general sentence: it holds whatever the stop left.
    }
  }
  return {
    text: `Stopped the paper run on ${where}, but the revision you picked didn't start: ${withoutFinalStop(start.label)}. ${left} ${next}`,
    detail: null,
  };
}

/** Raw transport text, only ever under a closed Details. */
function ArmDiffDetail({ detail }: { detail: string | null }): JSX.Element | null {
  if (detail === null || detail === "") {
    return null;
  }
  return (
    <details className="kbot-arm-diff__details" data-testid="paper-arm-diff-detail">
      <summary>Details</summary>
      <code>{detail}</code>
    </details>
  );
}

/** A caution notice: the sentence, then any raw text under a closed Details. */
export function ArmDiffNoticeView({
  notice,
  testId,
}: {
  notice: ArmDiffNotice;
  testId: string;
}): JSX.Element {
  return (
    <div className="kbot-arm-diff__outcome" role="alert" data-testid={testId}>
      <p className="kbot-arm-diff__outcome-text" data-testid={`${testId}-text`}>
        {notice.text}
      </p>
      <ArmDiffDetail detail={notice.detail} />
    </div>
  );
}

const ARM_DIFF_SUMMARY_KINDS = ["added", "removed", "changed"] as const;

function ArmDiffConfirm({
  plan,
  pending,
  onConfirm,
  onCancel,
}: {
  plan: ArmReplacePlan;
  pending: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}): JSX.Element {
  const titleId = useId();
  const effectId = useId();
  const stopId = useId();
  const headingRef = useRef<HTMLHeadingElement>(null);
  // Move focus before paint so the newly disabled Start never leaves
  // keyboard users on the document body while the question is visible.
  useLayoutEffect(() => {
    headingRef.current?.focus();
  }, []);
  const where = marketWords(plan.market);
  const total = plan.changes.length;
  const counts = ARM_DIFF_SUMMARY_KINDS.map(
    (kind) => `${plan.changes.filter((change) => change.kind === kind).length} ${kind}`,
  ).join(", ");
  const balanceChanges = plan.runningBalance === null || !sameDecimal(plan.runningBalance, plan.balance);
  const blocked = plan.holds.length > 0;
  return (
    <div
      className="kbot-arm-diff"
      role="region"
      aria-labelledby={titleId}
      data-testid="paper-arm-diff"
    >
      <h4 id={titleId} ref={headingRef} tabIndex={-1} className="kbot-arm-diff__title">
        {where} already runs another revision of {plan.packId}
      </h4>
      <p className="kbot-arm-diff__summary" data-testid="paper-arm-diff-summary">
        {total} difference{total === 1 ? "" : "s"} from the running revision: {counts}.
        {balanceChanges ? " The paper balance changes too." : ""}
      </p>
      <ul className="kbot-arm-diff__changes" aria-label={`Differences on ${where}`}>
        {plan.changes.map((change) => (
          <li
            key={`${change.kind}:${change.path}`}
            className="kbot-arm-diff__change"
            data-testid="paper-arm-diff-change"
            data-kind={change.kind}
            data-path={change.path}
          >
            <span className="kbot-arm-diff__path" title={change.path === "" ? undefined : change.path}>
              {plainChangePath(change.path)}
            </span>{" "}
            <span className={`kbot-arm-diff__kind kbot-arm-diff__kind--${change.kind}`}>
              {change.kind}
            </span>{" "}
            <span className="kbot-arm-diff__value">
              Running now: <code>{change.previous ?? "not set"}</code>
            </span>{" "}
            <span className="kbot-arm-diff__value">
              This revision: <code>{change.next ?? "not set"}</code>
            </span>
          </li>
        ))}
        {balanceChanges ? (
          <li className="kbot-arm-diff__change" data-testid="paper-arm-diff-balance" data-kind="changed">
            <span className="kbot-arm-diff__path">paper balance</span>{" "}
            <span className="kbot-arm-diff__kind kbot-arm-diff__kind--changed">changed</span>{" "}
            <span className="kbot-arm-diff__value">
              Running now: <code>{plan.runningBalance ?? "not recorded"}</code>
            </span>{" "}
            <span className="kbot-arm-diff__value">
              This start: <code>{plan.balance}</code>
            </span>
          </li>
        ) : null}
      </ul>
      {blocked ? (
        <>
          <p className="kbot-arm-diff__hold" data-testid="paper-arm-diff-hold">
            {holdSentences(plan.holds, where)} So Stop and start isn't offered here.{" "}
            {holdGuidance(plan.holds)}
          </p>
          <ArmDiffDetail detail={uncheckedDetail(plan.holds)} />
        </>
      ) : (
        <>
          <p className="kbot-arm-diff__effect" id={effectId} data-testid="paper-arm-diff-effect">
            Confirming stops the paper run on {where}, then starts this revision there with a{" "}
            {plan.balance} paper balance. If that start is refused, the original strategy keeps
            managing exits on paper ticks until its position is sold.
          </p>
          <p className="kbot-arm-diff__stop-note" id={stopId} data-testid="paper-arm-diff-stop-disclosure">
            {STOP_RUN_DISCLOSURE}
          </p>
        </>
      )}
      <div className="kbot-arm-diff__actions">
        {blocked ? null : (
          <button
            type="button"
            className="kbot-paper-status__action kbot-paper-status__action--caution kbot-arm-diff__action"
            data-testid="paper-arm-diff-confirm"
            aria-describedby={`${effectId} ${stopId}`}
            disabled={pending}
            onClick={onConfirm}
          >
            {pending ? "Stopping and starting…" : "Stop and start this revision"}
          </button>
        )}
        <button
          type="button"
          className="kbot-paper-status__action kbot-arm-diff__action"
          data-testid="paper-arm-diff-cancel"
          disabled={pending}
          onClick={onCancel}
        >
          {blocked ? "Close" : "Cancel"}
        </button>
      </div>
    </div>
  );
}

/** What the start form shows for its comparison; nothing while idle or comparing. */
export function ArmDiffBeforeArmView({
  state,
  pending,
  onConfirm,
  onCancel,
}: {
  state: ArmDiffState;
  pending: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}): JSX.Element | null {
  if (state.kind === "confirm") {
    return (
      <ArmDiffConfirm plan={state.plan} pending={pending} onConfirm={onConfirm} onCancel={onCancel} />
    );
  }
  if (state.kind === "unreadable") {
    const where = marketWords(state.market);
    const subject = state.side === "running" ? `what runs on ${where}` : "the revision you picked";
    return (
      <div className="kbot-arm-diff__note" role="status" data-testid="paper-arm-diff-unreadable">
        <p data-testid="paper-arm-diff-unreadable-text">
          Couldn't read {subject}, so no comparison is shown. Starting doesn't stop anything: if a
          paper run trades {where}, the start is refused.
        </p>
        <ArmDiffDetail detail={state.detail} />
      </div>
    );
  }
  if (state.kind === "outcome") {
    return <ArmDiffNoticeView notice={state.notice} testId="paper-arm-diff-outcome" />;
  }
  return null;
}
