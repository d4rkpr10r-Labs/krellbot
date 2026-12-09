import { useState, type JSX } from "react";
import { BrandMark } from "../components/brand/BrandMark";
import type { DeploymentRow } from "../features/operations/client";
import type { LoopbackSessionProblem } from "../loopbackSession";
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
import { CONSUMER_STARTER_CARDS } from "../features/strategies/consumerStarterCopy";
import type { StarterCatalogue } from "../features/strategies/StarterPicker.client";
import { useReleaseCopy } from "../release/ReleasePolicyProvider";
import { LocalSessionNotice } from "./LocalSessionNotice";
import type { View } from "./Navigation";
import "./AppHome.signal.css";

/**
 * Application Home — Signal workspace composition (KRELL-SIGNAL-20261010).
 *
 * Single focused job: start or open a paper run. Settings, exchange keys,
 * disclosures, local reconnect, and demo fixtures live in the dedicated
 * Settings destination (`?view=settings`).
 */

type AppHomeProps = {
  onNavigate: (view: View) => void;
  /** True while the local session bootstrap has not settled yet. */
  sessionPending?: boolean;
  /**
   * True when the one-time session bootstrap was rejected. Shown
   * honestly instead of presenting startup as complete.
   */
  sessionFailed?: boolean;
  /**
   * What a probe of the failed start found. The failure notice then offers
   * only what can work; omitted, it keeps the unclassified notice.
   */
  sessionProblem?: LoopbackSessionProblem;
  /** Offered on failure where a retry can work; re-reads the CSRF for the existing session. */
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

function friendlyPaperRunName(packId: string): string {
  return CONSUMER_STARTER_CARDS[packId]?.title ?? packId;
}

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

export function AppHome({
  onNavigate,
  sessionPending = false,
  sessionFailed = false,
  sessionProblem,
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
  const [chooserOpen, setChooserOpen] = useState(false);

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
  const primaryPaperTitle = primaryPaperRun
    ? friendlyPaperRunName(primaryPaperRun.pack_id)
    : null;
  const extraPaperRunCount =
    armedPaperRuns.length > 1 ? armedPaperRuns.length - 1 : 0;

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
            <h1 className="app-home__title" id="app-home-title">
              Paper trading on this computer
            </h1>
            {hasPaperRun ? (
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
                    {primaryPaperTitle}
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
            ) : sessionFailed ? null : (
              // Without a session, starting a strategy is not the next step.
              <p className="app-home__purpose">{releaseText.homePurpose}</p>
            )}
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
                <LocalSessionNotice
                  problem={sessionProblem}
                  onRecoverSession={onRecoverSession}
                  onRedeemReconnect={onRedeemReconnect}
                />
              </div>
            ) : null}
          </div>
        </div>
        {chooserOpen || sessionFailed ? null : (
          <div className="app-home__cta-group">
            {hasPaperRun ? (
              <button
                type="button"
                className="app-home__cta"
                data-testid="app-home-cta-paper"
                onClick={() => {
                  onNavigate("workstation");
                }}
              >
                Open paper run
              </button>
            ) : (
              <button
                type="button"
                className="app-home__cta"
                data-testid="app-home-cta-paper"
                onClick={() => {
                  setChooserOpen(true);
                }}
              >
                Start with a free paper strategy
              </button>
            )}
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
            </div>
          </div>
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
