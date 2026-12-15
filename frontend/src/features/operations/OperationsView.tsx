import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type JSX,
} from "react";
import { useEntryFreeze } from "./EntryFreeze";
import { DisclosureSection } from "../../components/disclosure/DisclosureSection";
import { PageHeader } from "../../components/page/PageHeader";
import { formatMarket } from "../../components/format/marketName";
import { NameDetails } from "../../components/format/NameDetails";
import {
  savedStrategyName,
  useSavedStrategies,
  type SavedStrategiesReader,
} from "../../components/format/savedStrategyNames";
import { releaseCopy, type ReleaseCopy } from "../../release/releaseCopy";
import { ReleasePolicyScope, useReleasePolicy } from "../../release/ReleasePolicyProvider";
import "./OperationsView.signal.css";
import { ALERTS_FILTER_STORAGE_KEY, AlertsFilter, unreadAlertCount } from "./AlertsFilter";
import { DeploymentHistory } from "./DeploymentHistory";
import { DeploymentLastCheck, type PaperHealthReader } from "./DeploymentLastCheck";
import { summarizeOperationMode } from "./operationModeLabel";
import type { OpenManual } from "./ManualRunHealth";
import { OperationsHealth } from "./OperationsHealth";
import { summarizeDeploymentRefused } from "./deploymentRefusedSummary";
import { DeploymentsCsvExport } from "./DeploymentsCsvExport";
import { AlertsCsvExport } from "./AlertsCsvExport";
import { AcknowledgedAlertsList } from "./AcknowledgedAlertsList";
import { summarizeAlertKind } from "./alertKindLabel";
import { useOperationsRefresh } from "./useOperationsRefresh";
import { summarizeAlertCode } from "./alertCodeLabel";
import type {
  AlertRow,
  DeploymentRow,
  OperationsClient,
  OperationsViewModel,
  SettleStopCancelResult,
} from "./client";
import { summarizeAlertSeverity } from "./alertSeverityLabel";
import { LiveAuthorizationPanel } from "./LiveAuthorizationPanel";
import { LiveSection, liveSectionPosture, type LiveSectionPosture } from "./LiveSection";
import { NotificationsPanel } from "./NotificationsPanel";
import {
  createNotificationsHttpClient,
  type NotificationsClient,
} from "./notificationsClient";
import { HomeExportPanel } from "./HomeExportPanel";
import {
  createHomeExportHttpClient,
  type HomeExportClient,
} from "./homeExportClient";
import { HomeRestorePanel } from "./HomeRestorePanel";
import {
  createHomeRestoreHttpClient,
  type HomeRestoreClient,
} from "./homeRestoreClient";
import { RestoredHomePanel } from "./RestoredHomePanel";
import {
  createRestoredHomeHttpClient,
  type RestoredHomeClient,
} from "./restoredHomeClient";
import { SchedulerPanel } from "./SchedulerPanel";
import { clearSchedulerFocus, schedulerFocusRequested } from "./schedulerFocus";
import { UnresolvedOrdersList } from "./UnresolvedOrdersList";
import { StopCancelHoldsList } from "./StopCancelHoldsList";
import { JournalBrowsePanel } from "./JournalBrowsePanel";
import { AgentActivity } from "./AgentActivity";
import {
  createAgentActivityHttpClient,
  type AgentActivityClient,
} from "./agentActivityClient";

const NO_GRANTS_BANNER =
  "No operator grant is on file.";
const PROMO_DEFERRED_TEXT = "Changing settings or adding an operator grant cannot enable live orders.";
// Live status while its read is from before Krellbot reconnected and the
// release it reached allows live trading: nothing is known yet about that engine.
const LIVE_STATUS_UNREAD_SINCE_RECONNECT =
  "Since Krellbot reconnected, it has not read whether live trading is turned on for this workstation.";
// Labels the grants that a read from before the reconnect showed.
const READ_BEFORE_RECONNECT_LABEL = "Read before Krellbot reconnected:";
const KILL_RELEASED_TEXT = "Kill switch: released";
const KILL_HELPER =
  "Engaging stops new entries. Strategy exits and protective stops keep running. Engaging it does not sell or disarm.";
const NO_ALERTS_TEXT =
  "No alerts. Refresh after a refusal or pause if you expect one.";
// The alert `application/alerts.py` raises while a stop cancel record holds a run (M46.K7).
const STOP_CANCEL_HELD_KIND = "stop_cancel_held";
const NO_DEPLOYMENTS_TEXT =
  "No deployments. Start a paper run from Run.";
const PROMO_REVISION_ID = "deployment";
const STALE_PREFIX = "Operations state may be stale";
const STALE_SUFFIX =
  "showing last known state from the previous successful read — not current server state";
const UNKNOWN_OUTCOME_TEXT =
  "outcome unknown: the command may not have been sent or applied — check state before retrying";
const LAST_READ_NEVER_TEXT =
  "Last successful read from this dashboard server: never — nothing has been read yet";
const LAST_READ_PREFIX = "Last successful read from this dashboard server:";
// Each paper run's last check, on its row, is what shows it is working (M41.17).
const LAST_READ_QUALIFIER = "local server read age only — not exchange-candle freshness";
const MANUAL_REFRESH_LABEL = "Refresh now";
const MANUAL_REFRESH_BUSY_LABEL = "Refreshing…";
const LOADING_TEXT = "Loading operations…";
const LOAD_FAILURE_PREFIX = "Failed to load operations view: ";
const PACK_LABEL = "Strategy";
const MARKET_LABEL = "Market";
const MODE_LABEL = "Mode";
// The row's new-buys state, in words. With no state read, only Pause, the
// protective control, is offered: pausing again changes nothing.
const ENTRIES_ACTIVE_WORD = "active";
const ENTRIES_PAUSED_WORD = "paused";
const ENTRIES_UNKNOWN_TEXT =
  "Krellbot could not read whether new buys are on. Pause is still offered; Resume stays off until it can. Refresh to read it again.";
function operationsSubtitle(liveInPlace: boolean, hasFreezeControl: boolean): string {
  const control = hasFreezeControl ? "entry freeze" : "kill switch";
  const advanced = liveInPlace ? "journal, and live authorization" : "and journal";
  return `Live status, ${control}, and deployment controls first. Scheduler, notifications, ${advanced} stay under Advanced.`;
}
const PROMOTE_LABEL = "Promote to live candidate";
// What the live section holds, named as the person sees it (M46.A3).
const LIVE_SECTION_CONTENTS = "Promote to live candidate, Live authorization and the link to Deploy.";
const LIVE_SECTION_CONTENTS_WITHOUT_DEPLOY = "Promote to live candidate and Live authorization.";
const NO_PROMOTE_ROWS_TEXT = "No deployments to promote.";
/** The deployments before the first operations read: none, so nothing names them yet. */
const NO_DEPLOYMENTS: readonly DeploymentRow[] = [];

export type { OperationsClient } from "./client";
export type OperationsViewProps = {
  client: OperationsClient;
  /** Opt-in alert notification settings (M9.4). Defaults to HTTP client. */
  notificationsClient?: NotificationsClient;
  /** Local home backup download (M16.5). Defaults to HTTP client. */
  homeExportClient?: HomeExportClient;
  /** Local home restore with fence honesty (M16.6). Defaults to HTTP client. */
  homeRestoreClient?: HomeRestoreClient;
  /** A restored home's hold on live runs, and its confirmation (M46). Defaults to HTTP client. */
  restoredHomeClient?: RestoredHomeClient;
  /** Agent tool-call activity (M38.21). Defaults to HTTP client. */
  agentActivityClient?: AgentActivityClient;
  /** Optional navigation hook to open the Deploy view (preflight, guardrails, live arm). */
  onOpenDeploy?: () => void;
  /** Opens Run for setup without arming a strategy. */
  onOpenRun?: () => void;
  onOpenManual?: OpenManual;
  /**
   * Reads the saved strategies (`listOwnedDrafts`), so each deployment's
   * strategy reads by the name Run gives it (M41.15); without it, by its id
   * alone. Its paper health read (`getHealth`) gives each paper run's last
   * check (M41.17); without it, no row says one.
   */
  paperClient?: SavedStrategiesReader & PaperHealthReader;
};

function rowId(venue: string, pair: string): string {
  return `ops-deployment-${venue}-${pair}`.replace(/\//g, "-");
}

function promoteButtonId(venue: string, pair: string): string {
  return `ops-promote-${venue}-${pair}`.replace(/\//g, "-");
}

function promoteResultId(venue: string, pair: string): string {
  return `ops-promote-result-${venue}-${pair}`.replace(/\//g, "-");
}

function livePromoteRowId(venue: string, pair: string): string {
  return `ops-live-promote-${venue}-${pair}`.replace(/\//g, "-");
}

function pauseButtonId(venue: string, pair: string): string {
  return `ops-pause-${venue}-${pair}`.replace(/\//g, "-");
}

function resumeButtonId(venue: string, pair: string): string {
  return `ops-resume-${venue}-${pair}`.replace(/\//g, "-");
}

function entriesStateId(venue: string, pair: string): string {
  return `ops-entries-state-${venue}-${pair}`.replace(/\//g, "-");
}

function lastCheckId(venue: string, pair: string): string {
  return `ops-last-check-${venue}-${pair}`.replace(/\//g, "-");
}

function pauseResultId(venue: string, pair: string): string {
  return `ops-pause-result-${venue}-${pair}`.replace(/\//g, "-");
}

function resumeResultId(venue: string, pair: string): string {
  return `ops-resume-result-${venue}-${pair}`.replace(/\//g, "-");
}

function pauseErrorId(venue: string, pair: string): string {
  return `ops-pause-error-${venue}-${pair}`.replace(/\//g, "-");
}

function resumeErrorId(venue: string, pair: string): string {
  return `ops-resume-error-${venue}-${pair}`.replace(/\//g, "-");
}

function ackId(alertId: string): string {
  return `ops-alert-ack-${alertId}`;
}

function alertRowId(alertId: string): string {
  return `ops-alert-${alertId}`;
}

function severityGroupId(severity: string): string {
  return `ops-severity-group-${severity}`;
}

function clearRowEntry<T>(
  setter: (update: (prev: Record<string, T>) => Record<string, T>) => void,
  key: string,
): void {
  setter((prev) => {
    if (!(key in prev)) {
      return prev;
    }
    const next = { ...prev };
    delete next[key];
    return next;
  });
}

// Widest ECMAScript Date range, in milliseconds (±100,000,000 days from the
// epoch). A finite last_ts beyond it would make new Date(...).toISOString()
// throw RangeError mid-render and abort the whole Operations view, so the
// affected meta line falls back to the shared unavailable presentation.
const MAX_DATE_MS = 8.64e15;
const ALERT_LAST_TS_UNAVAILABLE_TEXT = "—";

function formatAlertLastTs(lastTs: number): string {
  const ms = lastTs * 1000;
  if (!Number.isFinite(ms) || Math.abs(ms) > MAX_DATE_MS) {
    return ALERT_LAST_TS_UNAVAILABLE_TEXT;
  }
  return new Date(ms).toISOString().replace("T", " ").slice(0, 19);
}

function killStateText(engaged: boolean, reason: string | null): string {
  if (!engaged) {
    return KILL_RELEASED_TEXT;
  }
  return `Kill switch: engaged — ${reason ?? "(no reason)"}`;
}

function formatReadAge(ageMs: number): string {
  const seconds = Math.floor(ageMs / 1000);
  if (seconds < 60) {
    return `${seconds}s ago`;
  }
  const minutes = Math.floor(seconds / 60);
  const rem = seconds % 60;
  return `${minutes}m ${rem}s ago`;
}

function formatEngagedAge(secondsDelta: number): string {
  const seconds = Math.max(0, Math.floor(secondsDelta));
  if (seconds < 3600) {
    return formatReadAge(seconds * 1000);
  }
  const hours = Math.floor(seconds / 3600);
  if (hours < 24) {
    return `${hours}h ${Math.floor(seconds / 60) % 60}m ago`;
  }
  return `${Math.floor(hours / 24)}d ${hours % 24}h ago`;
}

// Severity band order for the grouped alerts panel: the two known bands
// first (critical above warning, matching the server's own sort), then any
// future/unknown severity in first-appearance order so no band is dropped.
function severityBandOrder(severities: readonly string[]): string[] {
  const seen = new Set<string>();
  const ordered: string[] = [];
  for (const severity of severities) {
    if (!seen.has(severity)) {
      seen.add(severity);
      ordered.push(severity);
    }
  }
  const rank = (severity: string): number => {
    if (severity === "critical") {
      return 0;
    }
    if (severity === "warning") {
      return 1;
    }
    return 2;
  };
  return ordered
    .map((severity, index) => ({ severity, index }))
    .sort((a, b) => {
      const byBand = rank(a.severity) - rank(b.severity);
      return byBand !== 0 ? byBand : a.index - b.index;
    })
    .map((entry) => entry.severity);
}

function distinctModes(
  deployments: ReadonlyArray<OperationsViewModel["deployments"][number]>,
): string[] {
  const seen = new Set<string>();
  const modes: string[] = [];
  for (const deployment of deployments) {
    if (!seen.has(deployment.mode)) {
      seen.add(deployment.mode);
      modes.push(deployment.mode);
    }
  }
  return modes;
}

/**
 * Live status leads with what the current session says, the posture the live
 * section follows (M46.A3), whichever answer lands first.
 *
 * Only once that posture allows live trading does a read from the current
 * session lead with its own facts: the grants stored for this workstation,
 * that none is on file, or that live trading is not turned on here. While it
 * is paper-only, or Krellbot is still checking, the posture's own line leads
 * and that read's facts follow it, with no label. A read taken before
 * Krellbot reconnected says nothing about the engine it reached: it keeps
 * only the grants it showed, under a label that says when they were read.
 */
function renderLiveBanner(
  live: OperationsViewModel["live"],
  releaseText: ReleaseCopy,
  posture: LiveSectionPosture,
  readBeforeReconnect: boolean,
): JSX.Element {
  const { live_enabled, authorized } = live;
  if (readBeforeReconnect) {
    // That read listed its grants only while live trading was turned on.
    const grantsShown = live_enabled ? authorized : [];
    return (
      <p data-testid="ops-live-status">
        <span>
          {posture === "live_allowed" ? LIVE_STATUS_UNREAD_SINCE_RECONNECT : releaseText.opsLiveOffBanner}
        </span>
        {grantsShown.length > 0 ? (
          <>
            {" "}
            <span data-testid="ops-live-status-before-reconnect">
              {READ_BEFORE_RECONNECT_LABEL} stored operator grants for{" "}
              {grantsShown.map((g: { venue: string; pair: string }) => `${g.venue} ${g.pair}`).join(", ")}.
            </span>
          </>
        ) : null}
        <span> {PROMO_DEFERRED_TEXT}</span>
      </p>
    );
  }
  // What this read says about the workstation: nothing more while live
  // trading is turned off there; else the grants stored for it, or that
  // there are none.
  const readFacts = !live_enabled
    ? null
    : authorized.length === 0
      ? NO_GRANTS_BANNER
      : `Stored operator grants for ${authorized
          .map((g: { venue: string; pair: string }) => `${g.venue} ${g.pair}`)
          .join(", ")}.`;
  if (posture === "live_allowed") {
    return (
      <p data-testid="ops-live-status">
        <span>{readFacts ?? releaseText.opsLiveOffBanner}</span>
        <span> {PROMO_DEFERRED_TEXT}</span>
      </p>
    );
  }
  // Paper-only, or still checking: the posture's line leads, as the live
  // section's heading does, whatever this read says and whenever it landed.
  return (
    <p data-testid="ops-live-status">
      <span>{releaseText.opsLiveOffBanner}</span>
      {readFacts !== null ? (
        <>
          {" "}
          <span data-testid="ops-live-status-read">{readFacts}</span>
        </>
      ) : null}
      <span> {PROMO_DEFERRED_TEXT}</span>
    </p>
  );
}

export function OperationsView({
  client,
  notificationsClient,
  homeExportClient,
  homeRestoreClient,
  restoredHomeClient,
  agentActivityClient,
  onOpenDeploy,
  onOpenRun,
  onOpenManual,
  paperClient,
}: OperationsViewProps): JSX.Element {
  const defaultNotificationsClient = useMemo(
    () => createNotificationsHttpClient(),
    [],
  );
  const notifications = notificationsClient ?? defaultNotificationsClient;
  const defaultHomeExportClient = useMemo(() => createHomeExportHttpClient(), []);
  const homeExport = homeExportClient ?? defaultHomeExportClient;
  const defaultHomeRestoreClient = useMemo(() => createHomeRestoreHttpClient(), []);
  const homeRestore = homeRestoreClient ?? defaultHomeRestoreClient;
  const defaultRestoredHomeClient = useMemo(() => createRestoredHomeHttpClient(), []);
  const restoredHome = restoredHomeClient ?? defaultRestoredHomeClient;
  const defaultAgentActivityClient = useMemo(
    () => createAgentActivityHttpClient(),
    [],
  );
  const agentActivity = agentActivityClient ?? defaultAgentActivityClient;
  const outerRelease = useReleasePolicy();
  const alertsHeading = useRef<HTMLHeadingElement>(null);
  const freeze = useEntryFreeze();
  const refreshFreeze = freeze?.refresh;
  const [killReason, setKillReason] = useState<string>("");
  const killInFlight = useRef(false);
  const [killPending, setKillPending] = useState(false);
  const [killFeedback, setKillFeedback] = useState<string | null>(null);
  const [promoteResults, setPromoteResults] = useState<
    Record<string, { code: string; message: string }>
  >({});
  const [pauseResults, setPauseResults] = useState<
    Record<string, { code: string; ok: boolean; message: string }>
  >({});
  const [resumeResults, setResumeResults] = useState<
    Record<string, { code: string; ok: boolean; message: string }>
  >({});
  const [promoteErrors, setPromoteErrors] = useState<Record<string, string>>({});
  const [pauseErrors, setPauseErrors] = useState<Record<string, string>>({});
  const [resumeErrors, setResumeErrors] = useState<Record<string, string>>({});
  const [ackErrors, setAckErrors] = useState<Record<string, string>>({});
  const [pending, setPending] = useState<Set<string>>(new Set());
  // `?focus=scheduler` (M39.38): open the Scheduler and focus its install
  // control once. The address drops it, so a reload doesn't repeat it.
  const [schedulerFocus, setSchedulerFocus] = useState(
    () => typeof window !== "undefined" && schedulerFocusRequested(window.location.search),
  );
  useEffect(() => {
    if (schedulerFocus) {
      clearSchedulerFocus();
    }
  }, [schedulerFocus]);
  const handleSchedulerFocused = useCallback((): void => {
    setSchedulerFocus(false);
  }, []);

  const { view, viewSession, fetchError, refreshing, lastSuccessAgeMs, refresh } =
    useOperationsRefresh(client, { session: outerRelease.session });
  // Each deployment's strategy by the name Run gives it (M41.15): the label
  // it was saved with, read again only when another strategy is deployed.
  const savedStrategies = useSavedStrategies(paperClient, view?.deployments ?? NO_DEPLOYMENTS);

  // Check the stop (M46.K7) can leave a stop that sold before it left the
  // book held in Unresolved orders: that list reads again whenever the answer
  // may have written something ("changed", or "unknown" when the engine
  // cannot say what it wrote), when no answer arrived (null: the check may
  // still have written it), and when no stop cancel holds the run any more
  // ("nothing_held": a tick or an earlier check settled it, and may have held
  // a sale). It does not read again when the answer says nothing was written
  // ("refused" or "unchanged"), so a resolve form open there stays as it is.
  // The view reads again too, as its alerts say whether a stop cancel still
  // holds a run.
  const [unresolvedEpoch, setUnresolvedEpoch] = useState(0);
  const handleStopCancelChecked = useCallback(
    (result: SettleStopCancelResult | null): void => {
      if (
        result === null ||
        result.code === "nothing_held" ||
        (result.effect !== "refused" && result.effect !== "unchanged")
      ) {
        setUnresolvedEpoch((epoch) => epoch + 1);
      }
      void refresh();
    },
    [refresh],
  );

  // A scheduler or another tab can change the gate between Operations polls.
  // Refresh the reason and age too, even if a freeze was released and re-engaged.
  const generation = freeze?.state?.generation;
  const previousGeneration = useRef(generation);
  useEffect(() => {
    if (previousGeneration.current !== generation) {
      previousGeneration.current = generation;
      void refresh();
    }
  }, [generation, refresh]);

  const handlePromote = useCallback(
    async (venue: string, pair: string): Promise<void> => {
      const key = promoteButtonId(venue, pair);
      if (pending.has(key)) {
        return;
      }
      setPending((prev) => new Set(prev).add(key));
      clearRowEntry(setPromoteResults, key);
      try {
        const result = await client.promote(venue, pair, PROMO_REVISION_ID);
        const code = typeof result.code === "string" ? result.code : "refused";
        const message = typeof result.message === "string" ? result.message : "live promotion refused";
        setPromoteResults((prev) => ({ ...prev, [key]: { code, message } }));
        clearRowEntry(setPromoteErrors, key);
      } catch (err) {
        setPromoteErrors((prev) => ({
          ...prev,
          [key]: `Promote failed: ${err instanceof Error ? err.message : String(err)}`,
        }));
      } finally {
        await refresh();
        setPending((prev) => {
          const next = new Set(prev);
          next.delete(key);
          return next;
        });
      }
    },
    [client, refresh, pending],
  );

  const handlePause = useCallback(
    async (venue: string, pair: string): Promise<void> => {
      const key = pauseButtonId(venue, pair);
      if (pending.has(key)) {
        return;
      }
      setPending((prev) => new Set(prev).add(key));
      // A new explicit attempt supersedes the previous outcome for this row/action.
      clearRowEntry(setPauseResults, key);
      clearRowEntry(setPauseErrors, key);
      try {
        const result = await client.pauseEntries(venue, pair);
        setPauseResults((prev) => ({
          ...prev,
          [key]: {
            code: typeof result.code === "string" ? result.code : "unknown",
            ok: result.ok === true,
            message:
              typeof result.message === "string" ? result.message : "pause command refused",
          },
        }));
        await refresh();
      } catch (err) {
        // The outcome is unknown, not refused: keep the last known view and any
        // earlier server-confirmed refusal instead of guessing server state.
        setPauseErrors((prev) => ({
          ...prev,
          [key]: `Pause new buys failed: ${
            err instanceof Error ? err.message : String(err)
          } — ${UNKNOWN_OUTCOME_TEXT}`,
        }));
      } finally {
        setPending((prev) => {
          const next = new Set(prev);
          next.delete(key);
          return next;
        });
      }
    },
    [client, refresh, pending],
  );

  const handleResume = useCallback(
    async (venue: string, pair: string): Promise<void> => {
      const key = resumeButtonId(venue, pair);
      if (pending.has(key)) {
        return;
      }
      setPending((prev) => new Set(prev).add(key));
      // A new explicit attempt supersedes the previous outcome for this row/action.
      clearRowEntry(setResumeResults, key);
      clearRowEntry(setResumeErrors, key);
      try {
        const result = await client.resumeEntries(venue, pair);
        setResumeResults((prev) => ({
          ...prev,
          [key]: {
            code: typeof result.code === "string" ? result.code : "unknown",
            ok: result.ok === true,
            message:
              typeof result.message === "string" ? result.message : "resume command refused",
          },
        }));
        await refresh();
      } catch (err) {
        setResumeErrors((prev) => ({
          ...prev,
          [key]: `Resume entries failed: ${
            err instanceof Error ? err.message : String(err)
          } — ${UNKNOWN_OUTCOME_TEXT}`,
        }));
      } finally {
        setPending((prev) => {
          const next = new Set(prev);
          next.delete(key);
          return next;
        });
      }
    },
    [client, refresh, pending],
  );

  const handleKill = useCallback(async (action: "engage" | "release"): Promise<void> => {
    const reason = killReason;
    if (killInFlight.current || (action === "engage" && !reason.trim())) {
      return;
    }
    killInFlight.current = true;
    setKillPending(true);
    setKillFeedback(null);
    try {
      const result = action === "engage"
        ? await client.engageKill(reason.trim())
        : await client.releaseKill();
      if (result?.ok === true) {
        if (action === "engage") {
          setKillReason((current) => current === reason ? "" : current);
        }
        await refresh();
      } else if (result?.ok === false) {
        const code = typeof result.code === "string" ? result.code : "refused";
        const message = typeof result.message === "string" ? result.message : "command refused";
        setKillFeedback(`Kill switch ${action} refused (${code}): ${message}`);
        await refresh();
      } else {
        setKillFeedback(`Kill switch ${action} — ${UNKNOWN_OUTCOME_TEXT}`);
      }
    } catch (err) {
      setKillFeedback(`Kill switch ${action} failed: ${
        err instanceof Error ? err.message : String(err)
      } — ${UNKNOWN_OUTCOME_TEXT}`);
    } finally {
      refreshFreeze?.();
      killInFlight.current = false;
      setKillPending(false);
    }
  }, [client, killReason, refresh, refreshFreeze]);

  const handleAck = useCallback(
    async (alertId: string): Promise<void> => {
      try {
        await client.ackAlert(alertId);
        clearRowEntry(setAckErrors, alertId);
      } catch (err) {
        setAckErrors((prev) => ({
          ...prev,
          [alertId]: `Acknowledge failed: ${
            err instanceof Error ? err.message : String(err)
          }`,
        }));
      } finally {
        await refresh();
      }
    },
    [client, refresh],
  );

  if (view === null && fetchError === null) {
    return (
      <section className="kbot-ops" data-testid="operations-view">
        <PageHeader title="Operations" />
        <p className="kbot-ops__empty" role="status">{LOADING_TEXT}</p>
      </section>
    );
  }

  if (view === null) {
    return (
      <section className="kbot-ops" data-testid="operations-view">
        <PageHeader title="Operations" />
        <p className="kbot-ops__empty" role="alert">
          {LOAD_FAILURE_PREFIX}
          {fetchError}
        </p>
        <button
          type="button"
          className="kbot-ops__refresh"
          disabled={refreshing}
          aria-busy={refreshing || undefined}
          onClick={() => void refresh()}
        >
          {refreshing ? MANUAL_REFRESH_BUSY_LABEL : "Try again"}
        </button>
      </section>
    );
  }

  const killEngaged = view.live.kill_switch.engaged;
  const modes = distinctModes(view.deployments);
  // While a paper run is armed, nothing else checks it on its own (M39.38).
  const paperArmed = view.deployments.some((deployment) => deployment.mode === "paper");
  // Where the live-only controls sit (M46.A3): in their normal place once the
  // engine says, for the current session, that the release allows live
  // trading; otherwise together in one collapsed section. This read's own
  // answer decides only when it was read in the current release session and
  // the engine has answered the release read for that session; else the
  // release read decides, which is paper-only until the engine answers and
  // claims neither posture from a reconnect until it answers again.
  const livePosture = liveSectionPosture(
    { releasePolicy: view.live.release_policy, session: viewSession },
    outerRelease,
  );
  const liveInPlace = livePosture === "live_allowed";
  // The page's release copy, and the panels below, follow that same answer,
  // so the section's heading, Live status and the summaries say one thing.
  const paperOnly = !liveInPlace;
  const releaseUnverified = livePosture === "unconfirmed";
  const releaseText = releaseCopy(paperOnly, releaseUnverified);
  // This read was taken before Krellbot reconnected, and may still be on
  // screen while a refresh is on its way or after one fails: Live status
  // labels what it keeps from it.
  const readBeforeReconnect = viewSession !== outerRelease.session;
  // A Promote error keeps the section open, so it is seen and announced.
  const liveSectionHoldsError = view.deployments.some((deployment: DeploymentRow) =>
    Boolean(promoteErrors[promoteButtonId(deployment.venue, deployment.pair)]),
  );
  // A run a stop cancel record holds keeps Unresolved orders open, where it is
  // listed and checked; a new hold, or one written again, reads the list again.
  const stopCancelAlerts = view.alerts.filter(
    (alert: AlertRow) => alert.kind === STOP_CANCEL_HELD_KIND,
  );
  const stopCancelKey = stopCancelAlerts
    .map((alert: AlertRow) => `${alert.id}:${alert.first_ts}`)
    .sort()
    .join(",");

  const promoteButton = (deployment: DeploymentRow, describedBy?: string): JSX.Element => {
    const promoKey = promoteButtonId(deployment.venue, deployment.pair);
    return (
      <button
        type="button"
        data-testid={promoKey}
        disabled={pending.has(promoKey)}
        aria-describedby={describedBy}
        onClick={() => {
          void handlePromote(deployment.venue, deployment.pair);
        }}
      >
        {PROMOTE_LABEL}
      </button>
    );
  };

  const promoteFeedback = (deployment: DeploymentRow): JSX.Element => {
    const promoKey = promoteButtonId(deployment.venue, deployment.pair);
    const promoteResult = promoteResults[promoKey];
    return (
      <>
        {promoteErrors[promoKey] ? (
          <p className="kbot-ops__row-result" role="alert" data-testid="ops-promote-error">
            {promoteErrors[promoKey]}
          </p>
        ) : null}
        {promoteResult ? (
          <p
            className="kbot-ops__row-result"
            role="status"
            data-testid={promoteResultId(deployment.venue, deployment.pair)}
          >
            Refused: {summarizeDeploymentRefused(promoteResult.code, promoteResult.message).label} — {promoteResult.message}
          </p>
        ) : null}
      </>
    );
  };

  const deployHandoff = onOpenDeploy ? (
    <p className="kbot-ops__deploy-handoff">
      Live preflight, guardrails, and Kraken live arm live on{" "}
      <button
        type="button"
        className="kbot-ops__deploy-link"
        data-testid="ops-open-deploy"
        onClick={onOpenDeploy}
      >
        Deploy →
      </button>
    </p>
  ) : null;

  const liveAuthorization = (
    <ReleasePolicyScope paperOnly={paperOnly} unverified={releaseUnverified}>
      <LiveAuthorizationPanel client={client} />
    </ReleasePolicyScope>
  );

  return (
    <section className="kbot-ops" data-testid="operations-view">
      <PageHeader
        title="Operations"
        subtitle={operationsSubtitle(liveInPlace, Boolean(freeze))}
        subtitleClassName="kbot-ops__pagesub"
        actions={
        <div className="kbot-ops__head-actions">
          <button
            type="button"
            className="kbot-ops__refresh"
            data-testid="ops-refresh"
            disabled={refreshing}
            aria-busy={refreshing || undefined}
            onClick={() => {
              void refresh();
            }}
          >
            {refreshing ? MANUAL_REFRESH_BUSY_LABEL : MANUAL_REFRESH_LABEL}
          </button>
          <button
            type="button"
            className="kbot-ops__alerts-jump"
            onClick={() => {
              alertsHeading.current?.focus({ preventScroll: true });
              alertsHeading.current?.scrollIntoView?.({ block: "start" });
            }}
          >
            {fetchError === null ? `Alerts · ${unreadAlertCount(view.alerts)} unread` : "View alerts"}
          </button>
        </div>
        }
      >
        <p className="kbot-ops__read-age" data-testid="ops-last-read-age">
          {lastSuccessAgeMs === null
            ? LAST_READ_NEVER_TEXT
            : `${LAST_READ_PREFIX} ${formatReadAge(lastSuccessAgeMs)} (${LAST_READ_QUALIFIER})`}
        </p>
      </PageHeader>
      {fetchError !== null ? (
        <p className="kbot-ops__stale" role="alert" data-testid="ops-stale-warning">
          {STALE_PREFIX} — refresh failed: {fetchError}; {STALE_SUFFIX}.
        </p>
      ) : null}
      <div className="kbot-ops__body">
        <div
          className="kbot-ops__first-viewport"
          data-testid="ops-first-viewport"
        >
        <div className="kbot-ops__status" data-testid="ops-status-banner">
          <section
            className="kbot-ops__panel kbot-ops__panel--status"
            aria-label="Live status"
          >
            <h2 className="kbot-ops__panel-title">Live status</h2>
            {renderLiveBanner(view.live, releaseText, livePosture, readBeforeReconnect)}
            {liveInPlace ? deployHandoff : null}
          </section>

          <section
            className="kbot-ops__panel kbot-ops__panel--kill"
            aria-label={freeze ? "Freeze new entries" : "Kill switch"}
            data-testid="ops-kill"
          >
            <h2 className="kbot-ops__panel-title">{freeze ? "Freeze new entries" : "Kill switch"}</h2>
            <p className="kbot-ops__kill-state" data-testid="ops-kill-state">
              {killStateText(view.live.kill_switch.engaged, view.live.kill_switch.reason)}
            </p>
            {view.live.kill_switch.engaged && typeof view.live.kill_switch.engaged_at === "number" ? (
              <p className="kbot-ops__kill-since" data-testid="ops-kill-engaged-since">
                Engaged for: {formatEngagedAge(Date.now() / 1000 - view.live.kill_switch.engaged_at)}
              </p>
            ) : null}
            <div className="kbot-ops__kill-row">
              <label className="kbot-ops__kill-label" htmlFor="ops-kill-reason-input">
                Reason
              </label>
              <input
                id="ops-kill-reason-input"
                data-testid="ops-kill-reason"
                type="text"
                value={killReason}
                onChange={(event) => setKillReason(event.target.value)}
                placeholder="Operator reason"
              />
            </div>
            <div className="kbot-ops__kill-buttons">
              <button
                type="button"
                data-testid="ops-kill-engage"
                className="kbot-ops__danger"
                disabled={killPending || killReason.trim() === ""}
                aria-busy={killPending || undefined}
                onClick={() => {
                  void handleKill("engage");
                }}
              >
                {freeze ? "Freeze new entries" : "Engage kill switch"}
              </button>
              {killEngaged ? (
                <button
                  type="button"
                  data-testid="ops-kill-release"
                  disabled={killPending}
                  aria-busy={killPending || undefined}
                  onClick={() => {
                    void handleKill("release");
                  }}
                >
                  {freeze ? "Release entry freeze" : "Release kill switch"}
                </button>
              ) : null}
            </div>
            {killFeedback !== null ? (
              <p className="kbot-ops__row-result" role="alert" data-testid="ops-kill-command-feedback">
                {killFeedback}
              </p>
            ) : null}
            <p className="kbot-ops__kill-helper">{freeze
              ? "Blocks arms, resumes and buys across spot, Kalshi and Polymarket. Protective exits, manual close, settlement, reconciliation, recording and research continue. Earlier fills stand."
              : KILL_HELPER}</p>
          </section>
        </div>

        <section
          className="kbot-ops__panel"
          aria-label="Deployments"
          data-testid="ops-deployments-panel"
        >
          <div className="kbot-ops__panel-head">
            <h2 className="kbot-ops__panel-title">Deployments</h2>
            <div className="kbot-ops__mode-header" data-testid="ops-mode-header">
              {modes.map((mode: string) => (
                <span key={mode} className="kbot-ops__mode-chip">
                  {summarizeOperationMode(mode).label}
                </span>
              ))}
            </div>
            <DeploymentsCsvExport deployments={view.deployments} />
          </div>
          <div className="kbot-ops__scroll" data-testid="ops-deployments-scroll">
            <ul className="kbot-ops__deployments" data-testid="ops-deployments">
              {view.deployments.length === 0 ? (
                <li className="kbot-ops__empty">
                  {onOpenRun ? (
                    <>
                      No deployments.{" "}
                      <button type="button" className="kbot-ops__deploy-link" onClick={onOpenRun}>
                        Start a paper run
                      </button>
                    </>
                  ) : NO_DEPLOYMENTS_TEXT}
                </li>
              ) : (
                view.deployments.map((deployment: OperationsViewModel["deployments"][number]) => {
                  const key = `${deployment.venue}-${deployment.pair}`;
                  const pauseKey = pauseButtonId(deployment.venue, deployment.pair);
                  const pauseResult = pauseResults[pauseKey];
                  const resumeKey = resumeButtonId(deployment.venue, deployment.pair);
                  const resumeResult = resumeResults[resumeKey];
                  const pausePending = pending.has(pauseKey);
                  const resumePending = pending.has(resumeKey);
                  // Only the control that changes the state the engine reported is offered.
                  const entriesPaused = deployment.entries_paused;
                  const stateId = entriesStateId(deployment.venue, deployment.pair);
                  const strategyName = savedStrategyName(savedStrategies, deployment);
                  // With no name but its slug, the slug is shown once, as the name.
                  const slugOnly = strategyName === deployment.pack_id;
                  return (
                    <li
                      key={key}
                      className="kbot-ops__deployment"
                      data-testid={rowId(deployment.venue, deployment.pair)}
                    >
                      <div className="kbot-ops__deployment-identity">
                        <div className="kbot-ops__deployment-fact">
                          <span className="kbot-ops__fact-label">{PACK_LABEL}</span>
                          <span
                            className={
                              slugOnly
                                ? "kbot-ops__deployment-pack kbot-ops__deployment-pack--slug"
                                : "kbot-ops__deployment-pack"
                            }
                          >
                            {strategyName}
                          </span>
                        </div>
                        <div className="kbot-ops__deployment-fact">
                          <span className="kbot-ops__fact-label">{MARKET_LABEL}</span>
                          <span className="kbot-ops__deployment-market">{formatMarket(deployment)}</span>
                        </div>
                        <NameDetails
                          strategyId={slugOnly ? null : deployment.pack_id}
                          venue={deployment.venue}
                          pair={deployment.pair}
                          testId={`ops-deployment-details-${deployment.venue}-${deployment.pair}`}
                        />
                      </div>
                      <div className="kbot-ops__deployment-facts">
                        {/* The mode badge above names one mode for every row (M41.17). */}
                        {modes.length > 1 ? (
                          <div className="kbot-ops__deployment-fact">
                            <span className="kbot-ops__fact-label">{MODE_LABEL}</span>
                            <span className="kbot-ops__deployment-mode">
                              {summarizeOperationMode(deployment.mode).label}
                            </span>
                          </div>
                        ) : null}
                        <p className="kbot-ops__entries-state" id={stateId} data-testid={stateId}>
                          {entriesPaused === null ? (
                            ENTRIES_UNKNOWN_TEXT
                          ) : (
                            <>
                              New buys are{" "}
                              <span
                                className={`kbot-ops__deployment-entries${
                                  entriesPaused ? " kbot-ops__deployment-entries--paused" : ""
                                }`}
                              >
                                {entriesPaused ? ENTRIES_PAUSED_WORD : ENTRIES_ACTIVE_WORD}
                              </span>
                              .
                            </>
                          )}
                        </p>
                        {deployment.mode === "paper" ? (
                          <DeploymentLastCheck
                            reader={paperClient}
                            venue={deployment.venue}
                            pair={deployment.pair}
                            onOpenRun={onOpenRun}
                            testId={lastCheckId(deployment.venue, deployment.pair)}
                          />
                        ) : null}
                      </div>
                      <div className="kbot-ops__row-actions">
                        <button
                          type="button"
                          data-testid={pauseButtonId(deployment.venue, deployment.pair)}
                          disabled={pausePending || entriesPaused === true}
                          aria-describedby={stateId}
                          onClick={() => {
                            void handlePause(deployment.venue, deployment.pair);
                          }}
                        >
                          Pause new buys
                        </button>
                        <button
                          type="button"
                          data-testid={resumeButtonId(deployment.venue, deployment.pair)}
                          disabled={resumePending || entriesPaused !== true || killEngaged}
                          aria-describedby={stateId}
                          onClick={() => {
                            void handleResume(deployment.venue, deployment.pair);
                          }}
                        >
                          Resume new buys
                        </button>
                        {liveInPlace ? promoteButton(deployment) : null}
                      </div>
                      {liveInPlace ? promoteFeedback(deployment) : null}
                        {pauseResult && !pauseResult.ok ? (
                          <p
                            className="kbot-ops__row-result"
                            role="status"
                            data-testid={pauseResultId(deployment.venue, deployment.pair)}
                          >
                            Refused: {summarizeDeploymentRefused(pauseResult.code, pauseResult.message).label} — {pauseResult.message}
                          </p>
                        ) : null}
                        {pauseErrors[pauseKey] ? (
                          <p
                            className="kbot-ops__row-result"
                            role="alert"
                            data-testid={pauseErrorId(deployment.venue, deployment.pair)}
                          >
                            {pauseErrors[pauseKey]}
                          </p>
                        ) : null}
                        {resumeResult && !resumeResult.ok ? (
                          <p
                            className="kbot-ops__row-result"
                            role="status"
                            data-testid={resumeResultId(deployment.venue, deployment.pair)}
                          >
                            Refused: {summarizeDeploymentRefused(resumeResult.code, resumeResult.message).label} — {resumeResult.message}
                          </p>
                        ) : null}
                        {resumeErrors[resumeKey] ? (
                          <p
                            className="kbot-ops__row-result"
                            role="alert"
                            data-testid={resumeErrorId(deployment.venue, deployment.pair)}
                          >
                            {resumeErrors[resumeKey]}
                          </p>
                        ) : null}
                    </li>
                  );
                })
              )}
            </ul>
          </div>
        </section>

        <section
          className="kbot-ops__panel"
          aria-label="Alerts"
          data-testid="ops-alerts-panel"
        >
          <h2 className="kbot-ops__panel-title" ref={alertsHeading} tabIndex={-1}>
            Alerts
          </h2>
          <AlertsFilter alerts={view.alerts} storageKey={ALERTS_FILTER_STORAGE_KEY}>
            {(visible: OperationsViewModel["alerts"]) => (
              <div className="kbot-ops__alert-groups" data-testid="ops-alert-groups">
                <ul className="kbot-ops__alerts" data-testid="ops-alerts">
                {view.alerts.length === 0 ? (
                  <li className="kbot-ops__empty">{NO_ALERTS_TEXT}</li>
                ) : (
                  severityBandOrder(visible.map((alert: AlertRow) => alert.severity)).map(
                    (severity: string) => {
                      const rows = visible.filter(
                        (alert: AlertRow) => alert.severity === severity,
                      );
                      return (
                        <li key={severity} className="kbot-ops__alert-group">
                          <div
                            className="kbot-ops__alert-group-head"
                            data-testid={severityGroupId(severity)}
                          >
                            <span className="kbot-ops__alert-group-title">
                              {summarizeAlertSeverity(severity).label}
                            </span>
                            <span className="kbot-ops__alert-group-count">
                              {rows.length === 1 ? "1 alert" : `${rows.length} alerts`}
                            </span>
                          </div>
                          <ul className="kbot-ops__alert-group-rows">
                            {rows.map((alert: OperationsViewModel["alerts"][number]) => (
                              <li
                                key={alert.id}
                                className={`kbot-ops__alert kbot-ops__alert--${alert.severity}`}
                                data-testid={alertRowId(alert.id)}
                              >
                                <div className="kbot-ops__alert-line">
                                  <span className="kbot-ops__alert-kind">
                                    {summarizeAlertKind(alert.kind).label}
                                  </span>
                                  <span className="kbot-ops__alert-severity">
                                    {summarizeAlertSeverity(alert.severity).label}
                                  </span>
                                  <span className="kbot-ops__alert-code">
                                    {summarizeAlertCode(alert.code, alert.kind).label}
                                  </span>
                                </div>
                                <div className="kbot-ops__alert-meta">
                                  <span className="kbot-ops__alert-target">
                                    {alert.venue ?? "-"} {alert.pair ?? ""}
                                  </span>
                                  <span className="kbot-ops__alert-count">×{alert.count}</span>
                                  <span className="kbot-ops__alert-ts">
                                    last {formatAlertLastTs(alert.last_ts)}
                                  </span>
                                  {alert.acknowledged ? (
                                    <span className="kbot-ops__alert-ack">acknowledged</span>
                                  ) : (
                                    <button
                                      type="button"
                                      data-testid={ackId(alert.id)}
                                      onClick={() => {
                                        void handleAck(alert.id);
                                      }}
                                    >
                                      Acknowledge
                                    </button>
                                  )}
                                </div>
                                {ackErrors[alert.id] ? (
                                  <p
                                    className="kbot-ops__row-result"
                                    data-testid="ops-alert-ack-error"
                                    role="alert"
                                  >
                                    {ackErrors[alert.id]}
                                  </p>
                                ) : null}
                              </li>
                            ))}
                          </ul>
                        </li>
                      );
                    },
                  )
                )}
                </ul>
              </div>
            )}
          </AlertsFilter>
          <AlertsCsvExport alerts={view.alerts} />
        </section>
        </div>

        <RestoredHomePanel
          client={restoredHome}
          initialReadError="Krellbot could not check whether a restored home is holding live runs. Read again to check."
        />
        <OperationsHealth onOpenManual={onOpenManual} />

        <h2 className="kbot-ops__group-heading">Advanced</h2>
        <DisclosureSection
          title="Scheduler"
          summary={
            paperArmed ? releaseText.opsSchedulerSummaryPaperArmed : releaseText.opsSchedulerSummary
          }
          defaultOpen={false}
          forceOpen={schedulerFocus}
          storageKey="krellbot.disclosure.ops.scheduler"
          data-testid="ops-scheduler-panel"
        >
          <ReleasePolicyScope paperOnly={paperOnly} unverified={releaseUnverified}>
            <SchedulerPanel
              client={client}
              focusSetup={schedulerFocus}
              onSetupFocused={handleSchedulerFocused}
            />
          </ReleasePolicyScope>
        </DisclosureSection>

        <DisclosureSection
          title="Notifications"
          summary="Choose which alerts reach your desktop or email. Off by default."
          defaultOpen={false}
          storageKey="krellbot.disclosure.ops.notifications"
          data-testid="ops-notifications-panel"
        >
          <NotificationsPanel client={notifications} />
        </DisclosureSection>

        {liveInPlace ? null : (
          <LiveSection
            posture={livePosture}
            contents={
              deployHandoff !== null ? LIVE_SECTION_CONTENTS : LIVE_SECTION_CONTENTS_WITHOUT_DEPLOY
            }
            storageKey="krellbot.disclosure.ops.live-section"
            forceOpen={liveSectionHoldsError}
            data-testid="ops-live-section"
          >
            <div className="kbot-ops__live-section">
              <div
                className="kbot-ops__live-group"
                role="group"
                aria-labelledby="ops-live-promote-title"
                data-testid="ops-live-promote"
              >
                <h3 className="kbot-ops__panel-title" id="ops-live-promote-title">
                  {PROMOTE_LABEL}
                </h3>
                {view.deployments.length === 0 ? (
                  <p className="kbot-ops__empty">{NO_PROMOTE_ROWS_TEXT}</p>
                ) : (
                  <ul className="kbot-ops__live-promote">
                    {view.deployments.map((deployment: DeploymentRow) => {
                      const rowTestId = livePromoteRowId(deployment.venue, deployment.pair);
                      const marketId = `${rowTestId}-market`;
                      return (
                        <li
                          key={`${deployment.venue}-${deployment.pair}`}
                          className="kbot-ops__live-promote-row"
                          data-testid={rowTestId}
                        >
                          <div className="kbot-ops__live-promote-line">
                            <span className="kbot-ops__deployment-market" id={marketId}>
                              {deployment.venue} · {deployment.pair}
                            </span>
                            {promoteButton(deployment, marketId)}
                          </div>
                          {promoteFeedback(deployment)}
                        </li>
                      );
                    })}
                  </ul>
                )}
              </div>
              <div className="kbot-ops__live-group">{liveAuthorization}</div>
              {deployHandoff !== null ? (
                <div className="kbot-ops__live-group">{deployHandoff}</div>
              ) : null}
            </div>
          </LiveSection>
        )}

        <DisclosureSection
          title="Unresolved orders"
          summary="Review orders with an unknown outcome. Krellbot checks their status before taking further action."
          defaultOpen={false}
          forceOpen={stopCancelAlerts.length > 0}
          storageKey="krellbot.disclosure.ops.unresolved"
          data-testid="ops-unresolved-orders-panel"
        >
          <StopCancelHoldsList
            client={client}
            refreshKey={stopCancelKey}
            onChecked={handleStopCancelChecked}
          />
          <UnresolvedOrdersList key={unresolvedEpoch} client={client} />
        </DisclosureSection>

        {liveInPlace ? (
          <DisclosureSection
            title="Live authorization"
            summary={releaseText.opsLiveAuthSummary}
            defaultOpen={false}
            storageKey="krellbot.disclosure.ops.live-auth"
            data-testid="ops-live-authorization-panel"
          >
            {liveAuthorization}
          </DisclosureSection>
        ) : null}

        <h3 className="kbot-ops__group-heading">Workstation backups</h3>
        <DisclosureSection
          title="Home export"
          summary="Download a backup of your local workstation data."
          defaultOpen={false}
          storageKey="krellbot.disclosure.ops.home-export"
          data-testid="ops-home-export-panel"
        >
          <HomeExportPanel client={homeExport} />
        </DisclosureSection>

        <DisclosureSection
          title="Home restore"
          summary={releaseText.opsHomeRestoreSummary}
          defaultOpen={false}
          storageKey="krellbot.disclosure.ops.home-restore"
          data-testid="ops-home-restore-panel"
        >
          <ReleasePolicyScope paperOnly={paperOnly} unverified={releaseUnverified}>
            <HomeRestorePanel client={homeRestore} />
          </ReleasePolicyScope>
        </DisclosureSection>

        <h3 className="kbot-ops__group-heading">Activity and history</h3>
        <DisclosureSection
          title="Agent activity"
          summary="Review Krell and MCP requests, including refusals."
          defaultOpen={false}
          storageKey="krellbot.disclosure.ops.agent-activity"
          data-testid="ops-agent-activity-panel"
        >
          <AgentActivity client={agentActivity} />
        </DisclosureSection>

        <DisclosureSection
          title="Journal"
          summary="Browse local journal records for diagnostics and export."
          defaultOpen={false}
          storageKey="krellbot.disclosure.ops.journal"
          data-testid="ops-journal-panel"
        >
          <JournalBrowsePanel client={client} />
        </DisclosureSection>

        <DisclosureSection
          title="Deployment history"
          summary="Inspect past deployments on this computer."
          defaultOpen={false}
          storageKey="krellbot.disclosure.ops.history"
          data-testid="ops-deployment-history"
        >
          <div className="kbot-ops__scroll" data-testid="ops-history-scroll">
            <ReleasePolicyScope paperOnly={paperOnly} unverified={releaseUnverified}>
              <DeploymentHistory client={client} />
            </ReleasePolicyScope>
          </div>
        </DisclosureSection>

        <DisclosureSection
          title="Acknowledged alerts"
          summary="Revisit alerts you’ve already acknowledged."
          defaultOpen={false}
          storageKey="krellbot.disclosure.ops.ack-alerts"
          data-testid="ops-ack-alerts-disclosure"
        >
          <AcknowledgedAlertsList client={client} />
        </DisclosureSection>
      </div>
    </section>
  );
}
