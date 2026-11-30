import {
  useCallback,
  useEffect,
  useId,
  useRef,
  useState,
  type JSX,
  type KeyboardEvent,
} from "react";
import { plainTime } from "../../components/format/timeFormat";
import { entriesStatusText, marketKey, useLossLimitHolds } from "./entriesHold";
import "./FleetArmedList.signal.css";
import { UnresolvedOrdersList } from "../operations/UnresolvedOrdersList";
import type { OperationsClient } from "../operations/client";
import { PAUSE_NEW_BUYS_DISCLOSURE, STOP_RUN_DISCLOSURE } from "./stopRunDisclosure";
import { summaryWithPlainRefusal } from "./refusalWords";
import type {
  FleetArmedClient,
  FleetArmedDeployment,
  FleetFeedFreshness,
  FleetFreshnessClient,
  PaperClient,
  PaperCommandResult,
  PaperDailyLossLimitClient,
} from "./client";

export type { FleetArmedClient, FleetArmedDeployment } from "./client";

/** Paper commands the fleet list uses for pause / resume / disarm. */
export type FleetArmedCommands = Pick<
  PaperClient,
  "pauseEntries" | "resumeEntries" | "disarm"
>;

export type FleetArmedListProps = {
  /**
   * ``listFleetFreshness`` is optional: without it every row's candle age
   * reads "unavailable" rather than a guessed freshness.
   * ``getDailyLossLimit`` is optional too: without it Entries reads only
   * ``entries_paused``, never a guessed hold.
   */
  client: FleetArmedClient &
    Partial<FleetArmedCommands> &
    Partial<FleetFreshnessClient> &
    Partial<PaperDailyLossLimitClient>;
  /** Optional navigate hook used by the shell for in-app deep links. */
  onOpenDetail?: (href: string, venue: string, pair: string) => void;
  /**
   * When provided, selecting a fleet row reports the closed armed identity
   * so the Workstation Inspector stays truthful (M7.4 / M16.2).
   */
  onSelectionChange?: (row: FleetArmedDeployment | null) => void;
  /**
   * When provided, the fleet management surface mounts the same
   * UnresolvedOrdersList used on Operations (read-only parity) and shows
   * an unresolved summary count in the fleet header.
   */
  unresolvedClient?: Pick<OperationsClient, "listUnresolvedOrders">;
  /**
   * Incrementing this key triggers a quiet fleet refresh (for example right
   * after StatusPanel confirms an arm, pause, resume, or stop).
   */
  refreshKey?: number;
  /**
   * Incrementing this key re-runs the fleet's Refresh once (the person
   * selected Run again). A bump while a row command or a Refresh is in
   * flight is skipped: that work ends with its own read.
   */
  runRefreshKey?: number;
  /**
   * Called once when a row's pause, resume or stop is confirmed, before the
   * fleet's own re-read, so the shell can tell the other Run panels (Paper
   * status counts the runs left after a stop).
   */
  onCommandConfirmed?: (command: RowActionKind) => void;
};

type LoadState =
  | { kind: "loading" }
  | {
      kind: "ready";
      deployments: FleetArmedDeployment[];
      armed_count: number;
    }
  | { kind: "unavailable" };

/** Candle evidence per feed, keyed by ``feedKey``; joined client-side. */
type FreshnessState =
  | { kind: "loading" }
  | { kind: "ready"; byFeed: Map<string, FleetFeedFreshness> }
  | { kind: "unavailable" };

type RowActionKind = "pause" | "resume" | "disarm";

function rowKey(row: FleetArmedDeployment): string {
  return `${row.venue}:${row.pair}`;
}

/** The fleet row and its feed's freshness row share venue, pack and pair. */
function feedKey(row: { venue: string; pack_id: string; pair: string }): string {
  return JSON.stringify([row.venue, row.pack_id, row.pair]);
}

/** Whole-unit age of a candle, e.g. "45m", "1h 1m", "2d 1h". */
function formatCandleAge(seconds: number): string {
  const total = Math.max(0, Math.floor(seconds));
  if (total < 60) {
    return `${total}s`;
  }
  const minutes = Math.floor(total / 60);
  if (minutes < 60) {
    return `${minutes}m`;
  }
  const hours = Math.floor(minutes / 60);
  if (hours < 48) {
    const rest = minutes % 60;
    return rest === 0 ? `${hours}h` : `${hours}h ${rest}m`;
  }
  const days = Math.floor(hours / 24);
  const rest = hours % 24;
  return rest === 0 ? `${days}d` : `${days}d ${rest}h`;
}

/**
 * The age is measured when the latest tick read the candle. Missing
 * evidence says "unavailable"; a verdict is shown only beside an age or
 * when the feed reported one.
 */
function CandleAgeCell({
  freshness,
  feed,
}: {
  freshness: FreshnessState;
  feed: FleetFeedFreshness | undefined;
}): JSX.Element {
  if (freshness.kind === "loading") {
    return (
      <span className="kbot-fleet__tick-result" data-testid="fleet-armed-candle-age">
        Loading…
      </span>
    );
  }
  const age = feed?.candle_age_s ?? null;
  const stale = feed?.candle_stale ?? null;
  return (
    <>
      <span className="kbot-fleet__tick-result" data-testid="fleet-armed-candle-age">
        {age !== null ? `${formatCandleAge(age)} old at last check` : "unavailable"}
      </span>
      {stale === true ? (
        <span
          className="kbot-fleet__chip kbot-fleet__chip--coral"
          data-testid="fleet-armed-candle-state"
        >
          Stale
        </span>
      ) : stale === false ? (
        <span className="kbot-fleet__mode" data-testid="fleet-armed-candle-state">
          Fresh
        </span>
      ) : age !== null ? (
        <span className="kbot-fleet__mode" data-testid="fleet-armed-candle-state">
          Freshness unavailable
        </span>
      ) : null}
    </>
  );
}

function fleetCountLabel(count: number): string {
  return count === 1 ? "1 armed deployment" : `${count} armed deployments`;
}

function unresolvedSummaryLabel(count: number): string {
  return count === 1 ? "1 unresolved order" : `${count} unresolved orders`;
}

function entriesChipTone(entries_paused: boolean): string {
  return entries_paused ? "coral" : "sage";
}

/** The served tick result, with its refusal code as what held the buy (the refusal is history). */
function tickResultText(row: FleetArmedDeployment): string {
  return summaryWithPlainRefusal(row.last_tick_result, row.last_refusal_code);
}

/**
 * The last market check in the viewer's local time, in plain words; the
 * exact stamp stays in the title. Missing or invalid reads "—" with no
 * stamp behind it (never an invented time).
 */
function TickTime({ ts_ms, testId, className }: { ts_ms: number | null; testId: string; className?: string }): JSX.Element {
  const shown = plainTime(ts_ms);
  return (
    <time
      className={className}
      data-testid={testId}
      dateTime={shown.iso ?? undefined}
      title={shown.iso ?? undefined}
    >
      {shown.text}
    </time>
  );
}

function actionLabel(kind: RowActionKind): string {
  if (kind === "pause") {
    return "Pause new buys";
  }
  if (kind === "resume") {
    return "Resume new buys";
  }
  return "Stop paper run";
}

export function FleetArmedList({
  client,
  onOpenDetail,
  onSelectionChange,
  unresolvedClient,
  refreshKey = 0,
  runRefreshKey = 0,
  onCommandConfirmed,
}: FleetArmedListProps): JSX.Element {
  const [state, setState] = useState<LoadState>({ kind: "loading" });
  const [inFlight, setInFlight] = useState(false);
  const [lastError, setLastError] = useState<string | null>(null);
  const [rowActionInFlight, setRowActionInFlight] = useState(false);
  const [rowActionKind, setRowActionKind] = useState<RowActionKind | null>(null);
  const [rowActionError, setRowActionError] = useState<string | null>(null);
  /** Row that last started an action — kept after settle so errors stay on that row. */
  const rowActionKeyRef = useRef<string | null>(null);
  const [selected, setSelected] = useState<FleetArmedDeployment | null>(null);
  const [unresolvedCount, setUnresolvedCount] = useState<number | null>(null);
  const runControlsDisclosureId = useId();

  const canListFleet =
    typeof client === "object" &&
    client !== null &&
    typeof client.listFleet === "function";

  const canPause = typeof client.pauseEntries === "function";
  const canResume = typeof client.resumeEntries === "function";
  const canDisarm = typeof client.disarm === "function";
  const canMutate = canPause || canResume || canDisarm;

  const showUnresolved =
    unresolvedClient !== undefined &&
    unresolvedClient !== null &&
    typeof unresolvedClient.listUnresolvedOrders === "function";

  const [freshness, setFreshness] = useState<FreshnessState>({ kind: "loading" });
  /** Only the latest freshness read may land; bumped on unmount too. */
  const freshnessReadRef = useRef(0);

  const loadFreshness = useCallback((): void => {
    const read = freshnessReadRef.current + 1;
    freshnessReadRef.current = read;
    if (
      typeof client !== "object" ||
      client === null ||
      typeof client.listFleetFreshness !== "function"
    ) {
      setFreshness({ kind: "unavailable" });
      return;
    }
    client.listFleetFreshness().then(
      (view) => {
        if (freshnessReadRef.current !== read) {
          return;
        }
        const byFeed = new Map<string, FleetFeedFreshness>();
        for (const feed of view.feeds) {
          byFeed.set(feedKey(feed), feed);
        }
        setFreshness({ kind: "ready", byFeed });
      },
      () => {
        // A failed read never keeps an earlier verdict on screen.
        if (freshnessReadRef.current === read) {
          setFreshness({ kind: "unavailable" });
        }
      },
    );
  }, [client]);

  useEffect(() => {
    loadFreshness();
    return () => {
      freshnessReadRef.current += 1;
    };
  }, [loadFreshness]);

  /**
   * Bumped by every fleet list read (mount, after a command, Refresh,
   * selecting Run again): only the newest read's answer is shown, whichever
   * order the answers land in.
   */
  const listReadRef = useRef(0);

  useEffect(() => {
    if (!canListFleet) {
      setState({ kind: "unavailable" });
      return;
    }
    let cancelled = false;
    const read = ++listReadRef.current;
    setState({ kind: "loading" });
    client
      .listFleet()
      .then((view) => {
        if (cancelled || read !== listReadRef.current) {
          return;
        }
        setState({
          kind: "ready",
          deployments: view.deployments,
          armed_count:
            typeof view.armed_count === "number"
              ? view.armed_count
              : view.deployments.length,
        });
        setLastError(null);
      })
      .catch((err: unknown) => {
        if (cancelled || read !== listReadRef.current) {
          return;
        }
        setState({ kind: "unavailable" });
        setLastError(err instanceof Error ? err.message : String(err));
      });
    return () => {
      cancelled = true;
    };
  }, [client, canListFleet]);

  useEffect(() => {
    const listUnresolved = unresolvedClient?.listUnresolvedOrders;
    if (typeof listUnresolved !== "function") {
      setUnresolvedCount(null);
      return;
    }
    let cancelled = false;
    listUnresolved()
      .then((rows) => {
        if (!cancelled) {
          setUnresolvedCount(rows.length);
        }
      })
      .catch(() => {
        if (!cancelled) {
          setUnresolvedCount(null);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [unresolvedClient]);

  const lastRefreshKeyRef = useRef(refreshKey);
  useEffect(() => {
    if (refreshKey === lastRefreshKeyRef.current) {
      return;
    }
    lastRefreshKeyRef.current = refreshKey;
    if (!canListFleet) {
      return;
    }
    loadFreshness();
    let cancelled = false;
    const read = ++listReadRef.current;
    const current = (): boolean => !cancelled && read === listReadRef.current;
    client
      .listFleet()
      .then((view) => {
        if (!current()) {
          return;
        }
        setState({
          kind: "ready",
          deployments: view.deployments,
          armed_count:
            typeof view.armed_count === "number"
              ? view.armed_count
              : view.deployments.length,
        });
        setLastError(null);
      })
      .catch((err: unknown) => {
        if (!current()) {
          return;
        }
        // The read it replaced is dropped, so never leave the list loading.
        setState((shown) => (shown.kind === "ready" ? shown : { kind: "unavailable" }));
        setLastError(err instanceof Error ? err.message : String(err));
      });
    const listUnresolved = unresolvedClient?.listUnresolvedOrders;
    if (typeof listUnresolved === "function") {
      listUnresolved()
        .then((rows) => {
          if (current()) {
            setUnresolvedCount(rows.length);
          }
        })
        .catch(() => {
          // Keep last known count on background sync failure.
        });
    }
    return () => {
      cancelled = true;
    };
  }, [refreshKey, client, canListFleet, unresolvedClient, loadFreshness]);

  // Keep selection truthful after a refresh: drop it when the arm is gone,
  // otherwise refresh the selected snapshot from the new list.
  useEffect(() => {
    if (state.kind !== "ready" || selected === null) {
      return;
    }
    const next = state.deployments.find((row) => rowKey(row) === rowKey(selected));
    if (next === undefined) {
      setSelected(null);
      onSelectionChange?.(null);
      return;
    }
    if (
      next.entries_paused !== selected.entries_paused ||
      next.pack_id !== selected.pack_id ||
      next.last_tick_ts_ms !== selected.last_tick_ts_ms ||
      next.last_tick_result !== selected.last_tick_result
    ) {
      setSelected(next);
      onSelectionChange?.(next);
    }
  }, [state, selected, onSelectionChange]);

  const applyReadyView = (view: {
    deployments: FleetArmedDeployment[];
    armed_count?: number;
  }): void => {
    setState({
      kind: "ready",
      deployments: view.deployments,
      armed_count:
        typeof view.armed_count === "number"
          ? view.armed_count
          : view.deployments.length,
    });
  };

  const refresh = async (): Promise<void> => {
    if (!canListFleet || inFlight) {
      return;
    }
    setInFlight(true);
    loadFreshness();
    const read = ++listReadRef.current;
    try {
      const view = await client.listFleet();
      if (read !== listReadRef.current) {
        return;
      }
      applyReadyView(view);
      setLastError(null);
      const listUnresolved = unresolvedClient?.listUnresolvedOrders;
      if (typeof listUnresolved === "function") {
        try {
          const rows = await listUnresolved();
          if (read === listReadRef.current) {
            setUnresolvedCount(rows.length);
          }
        } catch {
          // Keep the last known summary; refresh failure is surfaceable via list.
        }
      }
    } catch (err) {
      if (read !== listReadRef.current) {
        return;
      }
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

  const openDetail = (row: FleetArmedDeployment): void => {
    if (onOpenDetail) {
      onOpenDetail(row.detail_href, row.venue, row.pair);
      return;
    }
    if (typeof window !== "undefined") {
      window.location.assign(row.detail_href);
    }
  };

  const selectRow = (row: FleetArmedDeployment): void => {
    const next =
      selected !== null && rowKey(selected) === rowKey(row) ? null : row;
    setSelected(next);
    onSelectionChange?.(next);
    setRowActionError(null);
  };

  const handleRowKeyDown = (
    event: KeyboardEvent<HTMLTableRowElement>,
    row: FleetArmedDeployment,
  ): void => {
    if (event.key !== "Enter" && event.key !== " ") {
      return;
    }
    event.preventDefault();
    selectRow(row);
  };

  const runRowAction = async (
    row: FleetArmedDeployment,
    kind: RowActionKind,
  ): Promise<void> => {
    if (rowActionInFlight) {
      return;
    }
    const key = rowKey(row);
    const label = actionLabel(kind);
    const command =
      kind === "pause"
        ? client.pauseEntries
        : kind === "resume"
          ? client.resumeEntries
          : client.disarm;
    if (typeof command !== "function") {
      rowActionKeyRef.current = key;
      setRowActionKind(kind);
      setRowActionError(`${label} failed: command unavailable`);
      return;
    }
    rowActionKeyRef.current = key;
    setRowActionKind(kind);
    setRowActionInFlight(true);
    setRowActionError(null);
    try {
      const result: PaperCommandResult = await command(row.venue, row.pair);
      if (result?.ok !== true) {
        throw new Error(result?.message || result?.code || "Command success was not confirmed");
      }
      // Told before this list's own re-read starts. Run's refresh signal it
      // leads to skips this list while that read is still in flight.
      onCommandConfirmed?.(kind);
      setRowActionError(null);
      setRowActionKind(null);
      const read = ++listReadRef.current;
      try {
        const view = await client.listFleet();
        if (read === listReadRef.current) {
          applyReadyView(view);
          setLastError(null);
        }
      } catch (err) {
        // A confirmed command must not be reported as failed when only its readback fails.
        if (read === listReadRef.current) {
          setLastError(err instanceof Error ? err.message : String(err));
        }
      }
    } catch (err) {
      setRowActionError(`${label} failed: ${err instanceof Error ? err.message : String(err)}`);
    } finally {
      setRowActionInFlight(false);
    }
  };

  const rows = state.kind === "ready" ? state.deployments : [];
  const armedCount = state.kind === "ready" ? state.armed_count : 0;
  // Whether the daily loss limit holds each row's new buys, read for its own
  // market once per fleet read and shown beside entries_paused (M39.36).
  const lossLimitHolds = useLossLimitHolds(client, rows, state);
  const holdFor = (row: FleetArmedDeployment) => lossLimitHolds.get(marketKey(row)) ?? null;

  return (
    <section
      className="kbot-fleet"
      role="region"
      aria-label="Armed fleet"
      data-testid="fleet-armed-list"
    >
      <header className="kbot-fleet__head" data-testid="fleet-armed-head">
        <div className="kbot-fleet__head-titles">
          <h2 className="kbot-fleet__title">Armed fleet</h2>
          {state.kind === "ready" ? (
            <p className="kbot-fleet__count" data-testid="fleet-armed-count">
              {fleetCountLabel(armedCount)}
            </p>
          ) : null}
          {showUnresolved && unresolvedCount !== null ? (
            <p
              className="kbot-fleet__unresolved-summary"
              data-testid="fleet-unresolved-summary"
            >
              {unresolvedSummaryLabel(unresolvedCount)}
            </p>
          ) : null}
        </div>
        <button
          type="button"
          className="kbot-fleet__action"
          onClick={() => {
            void refresh();
          }}
          disabled={inFlight || !canListFleet || rowActionInFlight}
        >
          {inFlight ? "Refreshing…" : "Refresh"}
        </button>
      </header>
      <div className="kbot-fleet__body">
        {state.kind === "loading" ? (
          <section
            className="kbot-fleet__panel"
            aria-label="Armed fleet list"
            data-testid="fleet-armed-panel"
          >
            <h3 className="kbot-fleet__panel-title">Deployments</h3>
            <p className="kbot-fleet__empty" data-testid="fleet-armed-loading">
              Loading armed fleet…
            </p>
          </section>
        ) : state.kind === "unavailable" ? (
          <section
            className="kbot-fleet__panel"
            aria-label="Armed fleet list"
            data-testid="fleet-armed-panel"
          >
            <h3 className="kbot-fleet__panel-title">Deployments</h3>
            <p
              className="kbot-fleet__empty"
              role="alert"
              data-testid="fleet-armed-unavailable"
            >
              Armed fleet unavailable
            </p>
            {lastError !== null ? (
              <p className="kbot-fleet__error" data-testid="fleet-armed-error">
                {lastError}
              </p>
            ) : null}
          </section>
        ) : rows.length === 0 ? (
          <section
            className="kbot-fleet__panel"
            aria-label="Armed fleet list"
            data-testid="fleet-armed-panel"
          >
            <h3 className="kbot-fleet__panel-title">Deployments</h3>
            <p
              className="kbot-fleet__empty kbot-fleet__empty--none"
              data-testid="fleet-armed-empty"
            >
              No packs armed
            </p>
          </section>
        ) : (
          <section
            className="kbot-fleet__panel"
            aria-label="Armed fleet list"
            data-testid="fleet-armed-panel"
          >
            <h3 className="kbot-fleet__panel-title">Deployments</h3>
            <div className="kbot-fleet__scroll" data-testid="fleet-armed-scroll">
              <table className="kbot-fleet__table" data-testid="fleet-armed-table">
                <thead>
                  <tr>
                    <th scope="col">Market</th>
                    <th scope="col">Pack</th>
                    <th scope="col">Entries</th>
                    <th scope="col">Last tick</th>
                    <th scope="col">Candle age</th>
                    <th scope="col">Result</th>
                    <th scope="col">Detail</th>
                    {canMutate ? <th scope="col">Actions</th> : null}
                  </tr>
                </thead>
                <tbody>
                  {rows.map((row) => {
                    const hold = holdFor(row);
                    const tone = entriesChipTone(row.entries_paused || hold !== null);
                    const key = rowKey(row);
                    const isSelected =
                      selected !== null && rowKey(selected) === key;
                    const rowBusy =
                      rowActionInFlight && rowActionKeyRef.current === key;
                    return (
                      <tr
                        key={key}
                        className={`kbot-fleet__row${
                          isSelected ? " kbot-fleet__row--selected" : ""
                        }`}
                        data-testid="fleet-armed-row"
                        data-venue={row.venue}
                        data-pair={row.pair}
                        data-selected={isSelected ? "true" : undefined}
                        tabIndex={0}
                        aria-selected={isSelected}
                        aria-label={`Select fleet arm ${row.venue} ${row.pair}`}
                        onClick={() => {
                          selectRow(row);
                        }}
                        onKeyDown={(event) => {
                          handleRowKeyDown(event, row);
                        }}
                      >
                        <td>
                          <span className="kbot-fleet__market">
                            {row.venue} · {row.pair}
                          </span>
                          <span className="kbot-fleet__mode">{row.mode}</span>
                        </td>
                        <td>
                          <span className="kbot-fleet__pack">{row.pack_id}</span>
                        </td>
                        <td>
                          <span
                            className={`kbot-fleet__chip kbot-fleet__chip--${tone}${
                              hold !== null ? " kbot-fleet__chip--wrap" : ""
                            }`}
                            data-testid="fleet-armed-entries"
                          >
                            {entriesStatusText(row.entries_paused, hold)}
                          </span>
                        </td>
                        <td>
                          <TickTime
                            className="kbot-fleet__tick-time"
                            testId="fleet-armed-last-tick"
                            ts_ms={row.last_tick_ts_ms}
                          />
                        </td>
                        <td>
                          <CandleAgeCell
                            freshness={freshness}
                            feed={
                              freshness.kind === "ready"
                                ? freshness.byFeed.get(feedKey(row))
                                : undefined
                            }
                          />
                        </td>
                        <td>
                          <span
                            className="kbot-fleet__tick-result"
                            data-testid="fleet-armed-last-result"
                            title={row.last_refusal_code ?? undefined}
                          >
                            {tickResultText(row)}
                          </span>
                        </td>
                        <td>
                          <a
                            className="kbot-fleet__detail"
                            href={row.detail_href}
                            data-testid="fleet-armed-detail-link"
                            onClick={(event) => {
                              event.stopPropagation();
                              if (
                                event.defaultPrevented ||
                                event.button !== 0 ||
                                event.metaKey ||
                                event.ctrlKey ||
                                event.shiftKey ||
                                event.altKey
                              ) {
                                return;
                              }
                              event.preventDefault();
                              openDetail(row);
                            }}
                          >
                            Open detail
                          </a>
                        </td>
                        {canMutate ? (
                          <td>
                            <div
                              className="kbot-fleet__row-actions"
                              data-testid="fleet-armed-row-actions"
                              onClick={(event) => {
                                event.stopPropagation();
                              }}
                            >
                              {canPause ? (
                                <button
                                  type="button"
                                  className="kbot-fleet__row-action"
                                  data-testid="fleet-armed-row-pause"
                                  aria-label={`Pause new buys on ${row.venue} ${row.pair}`}
                                  aria-describedby={runControlsDisclosureId}
                                  disabled={
                                    rowActionInFlight ||
                                    row.entries_paused === true
                                  }
                                  onClick={() => {
                                    void runRowAction(row, "pause");
                                  }}
                                >
                                  {rowBusy && rowActionKind === "pause"
                                    ? "Pausing…"
                                    : "Pause new buys"}
                                </button>
                              ) : null}
                              {canResume ? (
                                <button
                                  type="button"
                                  className="kbot-fleet__row-action"
                                  data-testid="fleet-armed-row-resume"
                                  aria-label={`Resume new buys on ${row.venue} ${row.pair}`}
                                  disabled={
                                    rowActionInFlight ||
                                    row.entries_paused === false
                                  }
                                  onClick={() => {
                                    void runRowAction(row, "resume");
                                  }}
                                >
                                  {rowBusy && rowActionKind === "resume"
                                    ? "Resuming…"
                                    : "Resume new buys"}
                                </button>
                              ) : null}
                              {canDisarm ? (
                                <button
                                  type="button"
                                  className="kbot-fleet__row-action"
                                  data-testid="fleet-armed-row-disarm"
                                  aria-label={`Stop paper run ${row.venue} ${row.pair}`}
                                  aria-describedby={runControlsDisclosureId}
                                  disabled={rowActionInFlight}
                                  onClick={() => {
                                    void runRowAction(row, "disarm");
                                  }}
                                >
                                  {rowBusy && rowActionKind === "disarm"
                                    ? "Stopping…"
                                    : "Stop paper run"}
                                </button>
                              ) : null}
                              {rowActionError !== null &&
                              rowActionKind !== null &&
                              rowActionKeyRef.current === key ? (
                                <p
                                  data-testid="fleet-armed-row-action-error"
                                  role="alert"
                                  className="kbot-fleet__row-action-error"
                                >
                                  {rowActionError}
                                </p>
                              ) : null}
                            </div>
                          </td>
                        ) : null}
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
            {canPause || canDisarm ? (
              <p
                className="kbot-fleet__note"
                id={runControlsDisclosureId}
                data-testid="fleet-stop-run-disclosure"
              >
                {[
                  canPause ? PAUSE_NEW_BUYS_DISCLOSURE : null,
                  canDisarm ? STOP_RUN_DISCLOSURE : null,
                ]
                  .filter((sentence): sentence is string => sentence !== null)
                  .join(" ")}
              </p>
            ) : null}
            {selected !== null ? (
              <div
                className="kbot-fleet__selected"
                data-testid="fleet-armed-selected"
                aria-label="Selected fleet arm"
              >
                <p className="kbot-fleet__selected-title">
                  Selected arm: {selected.venue} · {selected.pair}
                </p>
                <dl className="kbot-fleet__selected-meta">
                  <div>
                    <dt>Pack</dt>
                    <dd data-testid="fleet-armed-selected-pack">{selected.pack_id}</dd>
                  </div>
                  <div>
                    <dt>Last tick</dt>
                    <dd>
                      <TickTime testId="fleet-armed-selected-tick" ts_ms={selected.last_tick_ts_ms} />
                    </dd>
                  </div>
                  <div>
                    <dt>Result</dt>
                    <dd
                      data-testid="fleet-armed-selected-result"
                      title={selected.last_refusal_code ?? undefined}
                    >
                      {tickResultText(selected)}
                    </dd>
                  </div>
                  <div>
                    <dt>Entries</dt>
                    <dd data-testid="fleet-armed-selected-entries">
                      {entriesStatusText(selected.entries_paused, holdFor(selected))}
                    </dd>
                  </div>
                </dl>
                {canMutate ? (
                  <div
                    className="kbot-fleet__selected-actions"
                    data-testid="fleet-armed-selected-actions"
                  >
                    {canPause ? (
                      <button
                        type="button"
                        className="kbot-fleet__row-action"
                        data-testid="fleet-armed-selected-pause"
                        aria-label={`Pause new buys on selected ${selected.venue} ${selected.pair}`}
                        aria-describedby={runControlsDisclosureId}
                        disabled={
                          rowActionInFlight || selected.entries_paused === true
                        }
                        onClick={() => {
                          void runRowAction(selected, "pause");
                        }}
                      >
                        Pause new buys
                      </button>
                    ) : null}
                    {canResume ? (
                      <button
                        type="button"
                        className="kbot-fleet__row-action"
                        data-testid="fleet-armed-selected-resume"
                        aria-label={`Resume new buys on selected ${selected.venue} ${selected.pair}`}
                        disabled={
                          rowActionInFlight || selected.entries_paused === false
                        }
                        onClick={() => {
                          void runRowAction(selected, "resume");
                        }}
                      >
                        Resume new buys
                      </button>
                    ) : null}
                    {canDisarm ? (
                      <button
                        type="button"
                        className="kbot-fleet__row-action"
                        data-testid="fleet-armed-selected-disarm"
                        aria-label={`Stop paper run selected ${selected.venue} ${selected.pair}`}
                        aria-describedby={runControlsDisclosureId}
                        disabled={rowActionInFlight}
                        onClick={() => {
                          void runRowAction(selected, "disarm");
                        }}
                      >
                        Stop paper run
                      </button>
                    ) : null}
                  </div>
                ) : null}
              </div>
            ) : null}
            {lastError !== null ? (
              <p className="kbot-fleet__error" data-testid="fleet-armed-error">
                {lastError}
              </p>
            ) : null}
          </section>
        )}
        {showUnresolved ? (
          <section
            className="kbot-fleet__panel"
            aria-label="Unresolved orders"
            data-testid="fleet-unresolved-panel"
          >
            <UnresolvedOrdersList
              client={unresolvedClient as OperationsClient}
            />
          </section>
        ) : null}
      </div>
    </section>
  );
}
