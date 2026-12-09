/**
 * App root gate (M26.4).
 *
 * Cold open with an incomplete first-run wizard mounts the gate, never
 * WorkstationShell: "Connecting…" until the session's outcome is known
 * (Reopen, below), then FirstRunWizard (full viewport), the failed-session
 * notice, or, for a home that already holds a run or a saved strategy, the
 * shell. WorkstationShell (brand bar, Navigation, Jobs, CommandPalette,
 * AppHome cockpit, Advanced rails) stays unmounted while the gate or the
 * wizard is up, until the wizard is completed or skipped. Deep-link query
 * params remain in the URL; the shell reads them after mount (never a
 * half-cockpit under the wizard). Choose, Start paper run, and status use
 * the existing strategy and paper clients (paper arm only — no live). The
 * wizard win screen is the celebration; the shell does not toast over it.
 * Finishing the wizard arms the setup tour in the same exit; Skip setup
 * does not (skip means skip), and Workspace and the Krell welcome still
 * offer the tour.
 * The tour is not mounted while this wizard is up.
 * A failed session start is retried on the wizard's next action, not
 * kept until reload (KQ-04).
 *
 * Reopen: before the wizard shows, the gate waits for the session's
 * outcome ("Connecting…", `firstScreen.ts`: the session start's 10 s
 * deadline, plus at most 3 s for the home read when the start used it up).
 * A browser that already has a session and a home that already holds a
 * paper run or a saved strategy opens the workspace, with first-run setup
 * recorded as done (no celebration, no tour). A browser Krellbot cannot
 * connect gets the failed-session notice Home shows too, never the wizard
 * or a retry that cannot work; off loopback nothing is probed, so the
 * wizard shows as before. A reconnect link the page was opened with is
 * redeemed here, since the shell is not mounted yet. A dismissed wizard
 * goes straight to the shell, with no extra reads.
 *
 * Meet Krell (M38.19): once the wizard is complete with a usable model,
 * the shell opens on the Krell tab (`?view=krell`), where Krell takes over
 * the first run, so the setup tour is not armed on that path.
 *
 * The wizard and the shell share one ReleasePolicyProvider, so every
 * screen's release copy follows the engine's release flag.
 */
import { useCallback, useEffect, useRef, useState, type JSX } from "react";
import {
  FirstRunWizard,
  isFirstRunWizardDismissed,
  readFirstRunWizardState,
  writeFirstRunWizardState,
} from "./features/onboarding/FirstRunWizard";
import { markFirstWinCelebrateShown } from "./features/onboarding/firstWinCelebratePersistence";
import { firstScreenAfterStart, firstScreenWithSession, type FirstScreen } from "./firstScreen";
import {
  ensureLoopbackSession,
  retryLoopbackSession,
  type LoopbackSessionProblem,
} from "./loopbackSession";
import { adoptLegacyFirstRunDismissal } from "./features/onboarding/legacyFirstRunMigration";
import { createHttpClient as createPaperHttpClient } from "./features/paper/client";
import {
  createHttpClient as createStrategyHttpClient,
  type StrategyClient,
} from "./features/strategies/client";
import { armWorkspaceSetupTour } from "./features/onboarding/workspaceSetupTourPersistence";
import { ReleasePolicyProvider } from "./release/ReleasePolicyProvider";
import { consumeReconnectLink } from "./reconnectLink";
import { redeemReconnectToken } from "./session";
import {
  explainFailedSessionStart,
  sessionStartBudgetLeft,
  settleWithin,
} from "./sessionStartProblem";
import type { SessionActionResult } from "./shell/LocalSessionNotice";
import { syncViewToHistory } from "./shell/route";
import { SessionGateConnecting, SessionGateNotice } from "./shell/SessionGate";
import { WorkstationShell } from "./shell/WorkstationShell";

type GateScreen =
  | { kind: "connecting" }
  | { kind: "wizard" }
  | { kind: "notice"; problem: LoopbackSessionProblem };

/**
 * The gate's session start. A reconnect link the page was opened with is
 * redeemed first; without one, or when it is refused, the shared start.
 */
function startGateSession(): Promise<boolean> {
  const token = consumeReconnectLink();
  if (token === null) {
    return ensureLoopbackSession();
  }
  return redeemReconnectToken(token).then(
    () => true,
    () => ensureLoopbackSession(),
  );
}

export function App(): JSX.Element {
  const [wizardDismissed, setWizardDismissed] = useState(() => {
    adoptLegacyFirstRunDismissal();
    return isFirstRunWizardDismissed();
  });
  const [gate, setGate] = useState<GateScreen>({ kind: "connecting" });
  const strategyClientRef = useRef<StrategyClient | null>(null);
  const paperClientRef = useRef<ReturnType<typeof createPaperHttpClient> | null>(null);
  const sessionReadyRef = useRef<Promise<boolean> | null>(null);
  const sessionStartedAt = useRef(0);
  const firstScreen = useRef<Promise<FirstScreen> | null>(null);
  if (sessionReadyRef.current === null) {
    sessionStartedAt.current = Date.now();
    sessionReadyRef.current = wizardDismissed ? ensureLoopbackSession() : startGateSession();
  }
  if (strategyClientRef.current === null) {
    strategyClientRef.current = createStrategyHttpClient();
  }
  if (paperClientRef.current === null) {
    paperClientRef.current = createPaperHttpClient();
  }
  const retrySession = (): Promise<boolean> => {
    const next = retryLoopbackSession();
    sessionReadyRef.current = next;
    return next;
  };

  const showFirstScreen = useCallback((screen: FirstScreen): void => {
    if (screen.kind !== "workspace") {
      setGate(screen);
      return;
    }
    const saved = readFirstRunWizardState();
    if (!isFirstRunWizardDismissed(saved)) {
      // Setup is behind this person: record it done, as following the
      // scheduler note does. No celebration toast and no tour.
      writeFirstRunWizardState({ ...saved, status: "completed", stepId: "win" });
      markFirstWinCelebrateShown();
    }
    setWizardDismissed(true);
  }, []);

  useEffect(() => {
    if (wizardDismissed) {
      return;
    }
    let cancelled = false;
    firstScreen.current ??= firstScreenAfterStart(
      sessionReadyRef.current!,
      sessionStartedAt.current,
      paperClientRef.current!,
    );
    void firstScreen.current.then((screen) => {
      if (!cancelled) {
        showFirstScreen(screen);
      }
    });
    return () => {
      cancelled = true;
    };
  }, [wizardDismissed, showFirstScreen]);

  /** The notice's one retry, offered only while Krellbot is not answering. */
  const retryFromNotice = async (): Promise<SessionActionResult> => {
    const startedAt = Date.now();
    let up = false;
    try {
      up = await settleWithin(
        retrySession().catch(() => false),
        sessionStartBudgetLeft(startedAt),
        false,
      );
    } catch {
      up = false;
    }
    if (up) {
      showFirstScreen(await firstScreenWithSession(paperClientRef.current!, startedAt));
      return { ok: true };
    }
    // Still down: read again why, so the notice offers only what can work.
    const problem = await explainFailedSessionStart(startedAt);
    if (problem === "no_session" || problem === "unreachable") {
      setGate({ kind: "notice", problem });
    }
    return {
      ok: false,
      error: navigator.onLine
        ? "recovery refused"
        : "recovery refused: browser is offline; reconnect and retry",
    };
  };

  /** A reconnect token pasted from a browser that is still connected. */
  const redeemFromNotice = async (token: string): Promise<SessionActionResult> => {
    const startedAt = Date.now();
    try {
      await redeemReconnectToken(token);
    } catch (error) {
      return { ok: false, error: error instanceof Error ? error.message : String(error) };
    }
    sessionReadyRef.current = Promise.resolve(true);
    showFirstScreen(await firstScreenWithSession(paperClientRef.current!, startedAt));
    return { ok: true };
  };

  let screen: JSX.Element;
  if (wizardDismissed) {
    screen = <WorkstationShell />;
  } else if (gate.kind === "connecting") {
    screen = <SessionGateConnecting />;
  } else if (gate.kind === "notice") {
    screen = (
      <SessionGateNotice
        problem={gate.problem}
        onRecoverSession={retryFromNotice}
        onRedeemReconnect={redeemFromNotice}
      />
    );
  } else {
    screen = (
      <FirstRunWizard
        strategyClient={strategyClientRef.current}
        paperClient={paperClientRef.current}
        sessionReady={sessionReadyRef.current}
        retrySession={retrySession}
        classifySessionFailure={explainFailedSessionStart}
        onComplete={() => {
          // Krell is the one guide (M41.1): finishing opens the workspace with no tour.
          setWizardDismissed(true);
        }}
        onShowMeAround={() => {
          armWorkspaceSetupTour();
          setWizardDismissed(true);
        }}
        onSkip={() => {
          // Skip means skip: no tour. Workspace and the Krell welcome still offer it.
          setWizardDismissed(true);
        }}
        onMeetKrell={() => {
          syncViewToHistory("krell", "replace");
          setWizardDismissed(true);
        }}
      />
    );
  }

  return (
    <ReleasePolicyProvider sessionReady={sessionReadyRef.current}>{screen}</ReleasePolicyProvider>
  );
}
