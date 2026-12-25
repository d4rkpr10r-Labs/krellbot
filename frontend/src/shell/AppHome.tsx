import { lazy, Suspense, useEffect, useRef, useState, type JSX } from "react";
import { BrandMark } from "../components/brand/BrandMark";
import { PageHeader } from "../components/page/PageHeader";
import type { DeploymentRow } from "../features/operations/client";
import { PaperStarterChooser } from "../features/onboarding/PaperStarterChooser";
import type { StrategyClient } from "../features/strategies/client";
import type { PaperClient } from "../features/paper/client";
import {
  lossLimitHold,
  lossLimitHoldText,
  useDailyLossLimitRead,
  type LossLimitHold,
} from "../features/paper/entriesHold";
import {
  NothingChecksRunNote,
  nothingChecksRun,
  paperHealthSentence,
  usePaperHealth,
} from "../features/paper/paperHealth";
import { savedStrategyName, useSavedStrategies } from "../components/format/savedStrategyNames";
import type { StarterCatalogue } from "../features/strategies/StarterPicker.client";
import { useReleaseCopy } from "../release/ReleasePolicyProvider";
import type { View } from "./Navigation";
import "./AppHome.signal.css";

/**
 * Application Home — Signal workspace composition (KRELL-SIGNAL-20261010).
 *
 * Two local starting points for crypto strategies and event contracts. Settings, exchange keys,
 * disclosures, local reconnect, and demo fixtures live in the dedicated
 * Settings destination (`?view=settings`).
 */

type AppHomeProps = {
  onNavigate: (view: View) => void;
  /** The palette can request a starter directly, including from Workspace. */
  startWithChooser?: boolean;
  onStarterShown?: () => void;
  /** True while the local session bootstrap has not settled yet. */
  sessionPending?: boolean;
  /**
   * True when the one-time session bootstrap was rejected. Shown
   * honestly instead of presenting startup as complete.
   */
  sessionFailed?: boolean;
  /** Offered only on failure; re-reads the CSRF for the existing session. */
  onRecoverSession?: () => Promise<{ ok: boolean; error?: string }>;
  /**
   * Second browser / failed session: redeem a pasted reconnect token.
   */
  onRedeemReconnect?: (
    token: string,
  ) => Promise<{ ok: boolean; error?: string }>;
  /** Injectable strategy client for the home starter chooser. */
  strategyClient?: StrategyClient;
  /** Starter catalogue loader override (tests). */
  loadStarters?: () => Promise<StarterCatalogue>;
  /** After create+validate, hand off to Run with this revision selected. */
  onStarterReady?: (ready: { revisionId: string; label: string }) => void;
  /** Real armed paper runs reported by /api/v1/operations (empty when none). */
  armedPaperRuns?: ReadonlyArray<DeploymentRow>;
  paperClient?: PaperClient;
  /** Replay the post-wizard setup tour. Absent in tests that render home alone. */
  onReplaySetupTour?: () => void;
};

/**
 * `armed`: nothing will check the run on its own (the hourly check is off),
 * so it is neither running nor waiting for anything.
 */
type HomePaperState = "running" | "waiting" | "armed" | "held" | "paused";

const HOME_PAPER_TITLE: Record<HomePaperState, string> = {
  running: "Running",
  waiting: "Waiting",
  armed: "Armed",
  held: "Held",
  paused: "Paused",
};

/** The ETH stop example and its saved simulations load on first open, not with Home. */
const StopExample = lazy(() =>
  import("../features/onboarding/GuidedSpot").catch(() => ({ default: StopExampleUnavailable })),
);

function StopExampleUnavailable(): JSX.Element {
  return <p role="alert">The stop example could not load. Reload the page to try again.</p>;
}

export function AppHome({
  onNavigate,
  startWithChooser = false,
  onStarterShown,
  sessionPending = false,
  sessionFailed = false,
  onRecoverSession,
  onRedeemReconnect,
  strategyClient,
  loadStarters,
  onStarterReady,
  armedPaperRuns = [],
  paperClient,
  onReplaySetupTour,
}: AppHomeProps): JSX.Element {
  const releaseText = useReleaseCopy();
  const [chooserOpen, setChooserOpen] = useState(startWithChooser);
  useEffect(() => {
    if (startWithChooser) {
      setChooserOpen(true);
      onStarterShown?.();
    }
  }, [startWithChooser, onStarterShown]);
  const [stopExampleOpen, setStopExampleOpen] = useState(false);
  useEffect(() => {
    // The chooser replaces the links, so the example closes rather than reopening behind it.
    if (chooserOpen) setStopExampleOpen(false);
  }, [chooserOpen]);
  const [recoverError, setRecoverError] = useState<string | null>(null);
  const recoveryAttempt = useRef(0);
  const [pasteToken, setPasteToken] = useState("");
  const [pasteError, setPasteError] = useState<string | null>(null);
  const [pasteBusy, setPasteBusy] = useState(false);

  async function recoverSession(): Promise<void> {
    const attempt = ++recoveryAttempt.current;
    setRecoverError(null);
    try {
      const result = await onRecoverSession?.();
      if (attempt === recoveryAttempt.current) {
        setRecoverError(result?.ok ? null : result?.error || "recovery refused");
      }
    } catch (error) {
      if (attempt === recoveryAttempt.current) {
        setRecoverError(error instanceof Error ? error.message : String(error));
      }
    }
  }

  async function redeemPasted(): Promise<void> {
    if (!onRedeemReconnect || pasteBusy) return;
    const token = pasteToken.trim();
    if (!token) {
      setPasteError("Enter the reconnect token from the other browser");
      return;
    }
    setPasteBusy(true);
    setPasteError(null);
    try {
      const result = await onRedeemReconnect(token);
      if (!result.ok) {
        setPasteError(result.error || "reconnect refused");
      }
    } catch (error) {
      setPasteError(error instanceof Error ? error.message : String(error));
    } finally {
      setPasteBusy(false);
    }
  }

  const primaryPaperRun = armedPaperRuns[0] ?? null;
  const health = usePaperHealth(primaryPaperRun ? paperClient : undefined, primaryPaperRun ? {
    venue: primaryPaperRun.venue,
    pair: primaryPaperRun.pair,
  } : undefined, primaryPaperRun);
  // Whether the daily loss limit holds the run's new buys, read beside the
  // pause, again after each new market check (M39.36). The engine's current
  // limit read wins whenever it answers: a limit turned off or raised, or a
  // new UTC day, lifts the hold before the next tick. The last check's hold
  // stands in only while that read has no answer (no reader, reading, failed).
  const primaryMarket = primaryPaperRun ? { venue: primaryPaperRun.venue, pair: primaryPaperRun.pair } : null;
  const lossRead = useDailyLossLimitRead(
    primaryPaperRun ? paperClient : undefined,
    primaryMarket,
    `${health?.state ?? ""}|${health?.last_check ?? ""}`,
  );
  const engineAnswered = lossRead.status === "ready" && primaryMarket !== null;
  const hold: LossLimitHold | null = engineAnswered
    ? lossLimitHold(lossRead.value, primaryMarket)
    : health?.state === "held" && health.held_reason === "daily_loss_limit"
      ? "daily_loss_limit"
      : null;
  // The hourly check is off: nothing will check the run until the person
  // turns it on, in any state, so Home says so and shows where to do it.
  const notChecking = paperClient?.getHealth !== undefined && nothingChecksRun(health);
  const readState: HomePaperState =
    health?.state === "paused" || primaryPaperRun?.entries_paused === true
      ? "paused"
      : hold !== null || (!engineAnswered && health?.state === "held")
        ? "held"
        : health?.state === "checked" || health?.state === "filled" || health?.state === "held"
          ? "running"
          : "waiting";
  // Nothing runs or waits on a run nothing checks: it is armed. Paused and
  // Held keep their titles.
  const paperState: HomePaperState =
    notChecking && (readState === "running" || readState === "waiting") ? "armed" : readState;
  const hasPaperRun = primaryPaperRun !== null;
  // The run's strategy by the name Run and Strategies give it (M41.15): the
  // label it was saved with, read from the saved strategies, else its id alone.
  const savedStrategies = useSavedStrategies(paperClient, armedPaperRuns);
  const primaryPaperTitle = primaryPaperRun
    ? savedStrategyName(savedStrategies, primaryPaperRun)
    : null;
  // With no name but its slug, the slug is shown once, as the name.
  const primarySlugOnly = primaryPaperRun !== null && primaryPaperTitle === primaryPaperRun.pack_id;
  const extraPaperRunCount =
    armedPaperRuns.length > 1 ? armedPaperRuns.length - 1 : 0;

  const runSummary = (
    <div
      className="app-home__active-paper"
      data-testid="app-home-active-paper"
      data-paper-state={paperState}
      role="status"
    >
      <span
        className={
          paperState !== "running"
            ? "app-home__active-paper-dot app-home__active-paper-dot--waiting"
            : "app-home__active-paper-dot"
        }
        aria-hidden="true"
      />
      <div className="app-home__active-paper-copy">
        <p className="app-home__active-paper-title">
          {HOME_PAPER_TITLE[paperState]}:{" "}
          {/* The exact id one hover away, in a title (owner decision 5), so Home's hero keeps its height. */}
          <span
            data-testid="app-home-active-paper-name"
            title={primaryPaperRun !== null && !primarySlugOnly ? `Strategy id ${primaryPaperRun.pack_id}` : undefined}
          >
            {primaryPaperTitle}
          </span>
          {extraPaperRunCount > 0
            ? ` (+${extraPaperRunCount} more)`
            : ""}
        </p>
        <p className="app-home__active-paper-note">
          {paperClient?.getHealth ? paperHealthSentence(health) : "Paper only on this computer — pretend money, no real orders."}
        </p>
        {notChecking ? (
          <NothingChecksRunNote
            health={health}
            className="app-home__active-paper-note app-home__active-paper-note--caution"
            linkClassName="app-home__active-paper-action"
          />
        ) : null}
        {hold !== null ? (
          <p className="app-home__active-paper-note" data-testid="app-home-active-paper-hold">
            {lossLimitHoldText(hold)}.
          </p>
        ) : null}
      </div>
    </div>
  );

  return (
    <section
      className={chooserOpen ? "app-home app-home--chooser-open" : "app-home"}
      data-testid="app-home"
      aria-labelledby="app-home-title"
    >
      <header
        className="app-home__hero"
        data-testid="app-home-first-viewport"
      >
        <div className="app-home__hero-brand">
          <BrandMark />
          <div className="app-home__hero-copy">
            <PageHeader
              as="div"
              title="Paper trading on this computer"
              titleId="app-home-title"
              titleClassName="app-home__title"
              subtitle={hasPaperRun ? null : releaseText.homePurpose}
              subtitleClassName="app-home__purpose"
            />
            {hasPaperRun && chooserOpen && runSummary}
            {sessionPending && !sessionFailed ? (
              <p
                className="app-home__session"
                data-testid="app-home-session"
                role="status"
              >
                Starting the local session… areas that need it will load their
                own data.
              </p>
            ) : null}
            {sessionFailed ? (
              <div
                className="app-home__session app-home__session--failed"
                data-testid="app-home-session-failure"
                role="alert"
              >
                <p className="app-home__note-copy">
                  The local session could not start. Areas that need it will
                  show their own errors, and nothing can be saved or changed
                  until the session recovers. Navigation still works offline.
                </p>
                {onRecoverSession ? (
                  <button
                    type="button"
                    className="app-home__recover"
                    data-testid="app-home-recover-session"
                    onClick={() => {
                      void recoverSession();
                    }}
                  >
                    Recover the local session
                  </button>
                ) : null}
                {recoverError !== null ? (
                  <p data-testid="apphome-recover-error" role="alert">
                    Recovery failed: {recoverError}
                  </p>
                ) : null}
                {onRedeemReconnect ? (
                  <div
                    className="app-home__reconnect-paste"
                    data-testid="app-home-reconnect-paste"
                  >
                    <p className="app-home__note-copy">
                      Or paste a short-lived reconnect token from a browser that
                      already has a local session — no process restart needed.
                    </p>
                    <label
                      className="app-home__reconnect-label"
                      htmlFor="app-home-reconnect-token"
                    >
                      Reconnect token
                    </label>
                    <input
                      id="app-home-reconnect-token"
                      className="app-home__reconnect-input"
                      data-testid="app-home-reconnect-token-input"
                      type="text"
                      autoComplete="off"
                      spellCheck={false}
                      value={pasteToken}
                      disabled={pasteBusy}
                      onChange={(event) => {
                        setPasteToken(event.target.value);
                      }}
                    />
                    <button
                      type="button"
                      className="app-home__recover"
                      data-testid="app-home-reconnect-redeem"
                      disabled={pasteBusy}
                      onClick={() => {
                        void redeemPasted();
                      }}
                    >
                      Join with reconnect token
                    </button>
                    {pasteError !== null ? (
                      <p
                        data-testid="app-home-reconnect-paste-error"
                        role="alert"
                      >
                        {pasteError}
                      </p>
                    ) : null}
                  </div>
                ) : null}
              </div>
            ) : null}
          </div>
        </div>
        {chooserOpen ? null : (
          <>
            <div className="app-home__paths" data-testid="app-home-paths">
              <div className="app-home__path">
                <h2>
                  <svg viewBox="0 0 24 24" aria-hidden="true">
                    <path d="M5 3v4m0 9v5m7-16v6m0 6v2m7-16v2m0 8v4" />
                    <rect x="3" y="7" width="4" height="9" rx="1" />
                    <rect x="10" y="11" width="4" height="6" rx="1" />
                    <rect x="17" y="5" width="4" height="8" rx="1" />
                  </svg>
                  Crypto strategies
                </h2>
                {hasPaperRun ? runSummary : (
                  <p>Pick a starter, set your simulated funds and see when the rules would trade.</p>
                )}
                <button
                  type="button"
                  className="app-home__cta"
                  data-testid="app-home-cta-paper"
                  onClick={() => hasPaperRun ? onNavigate("workstation") : setChooserOpen(true)}
                >
                  {hasPaperRun ? "Open paper run" : "Start with a free paper strategy"}
                </button>
              </div>
              <div className="app-home__path">
                <h2>
                  <svg viewBox="0 0 24 24" aria-hidden="true">
                    <path d="M3 12h4c6 0 4-7 10-7h4m-4-3 4 3-4 3M7 12c6 0 4 7 10 7h4m-4-3 4 3-4 3" />
                  </svg>
                  Prediction markets
                </h2>
                <p>Check YES/NO prices on Kalshi or Polymarket and test a forecast with simulated capital.</p>
                <button
                  type="button"
                  className="app-home__markets"
                  data-testid="app-home-cta-markets"
                  onClick={() => onNavigate("markets")}
                >
                  Browse prediction markets
                </button>
              </div>
            </div>
            <div className="app-home__cta-links">
              {hasPaperRun ? (
                <button
                  type="button"
                  className="app-home__cta-link"
                  data-testid="app-home-cta-try-another"
                  onClick={() => {
                    setChooserOpen(true);
                  }}
                >
                  Try another strategy
                </button>
              ) : null}
              <button
                type="button"
                className="app-home__cta-link"
                data-testid="app-home-cta-packs"
                onClick={() => {
                  onNavigate("packs");
                }}
              >
                I already have a pack
              </button>
              {onReplaySetupTour ? (
                <button
                  type="button"
                  className="app-home__cta-link app-home__cta-tour"
                  data-testid="workspace-setup-tour-replay"
                  onClick={onReplaySetupTour}
                >
                  Take setup tour
                </button>
              ) : null}
              <button
                type="button"
                className="app-home__cta-link"
                data-testid="app-home-stop-example"
                aria-expanded={stopExampleOpen}
                aria-controls={stopExampleOpen ? "app-home-stop-example" : undefined}
                onClick={(event) => {
                  // Closing removes whatever had focus inside the example. Keep it here, even
                  // where a click does not focus a button (Safari).
                  if (stopExampleOpen) event.currentTarget.focus();
                  setStopExampleOpen(!stopExampleOpen);
                }}
              >
                {stopExampleOpen ? "Close stop example" : "Try a stop example"}
              </button>
            </div>
            {stopExampleOpen ? (
              <div id="app-home-stop-example">
                <Suspense fallback={<p role="status">Loading the stop example…</p>}>
                  <StopExample />
                </Suspense>
              </div>
            ) : null}
          </>
        )}
      </header>

      {chooserOpen ? (
        <PaperStarterChooser
          strategyClient={strategyClient}
          loadStarters={loadStarters}
          onDismiss={() => {
            setChooserOpen(false);
          }}
          onBrowsePacks={() => {
            setChooserOpen(false);
            onNavigate("packs");
          }}
          onReady={(ready) => {
            setChooserOpen(false);
            if (onStarterReady) {
              onStarterReady(ready);
              return;
            }
            onNavigate("workstation");
          }}
        />
      ) : null}
    </section>
  );
}
