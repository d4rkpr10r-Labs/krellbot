/**
 * App root gate (M26.4).
 *
 * Cold open with an incomplete first-run wizard mounts ONLY FirstRunWizard
 * (full viewport). WorkstationShell — brand bar, Navigation, Jobs,
 * CommandPalette, AppHome cockpit, Advanced rails — stays unmounted until
 * the wizard is completed or skipped. Deep-link query params remain in the
 * URL; the shell reads them after mount (never a half-cockpit under the
 * wizard). Choose, Start paper run, and status use the existing strategy
 * and paper clients (paper arm only — no live). The wizard win screen
 * is the celebration; the shell does not toast over it. Finishing the
 * wizard starts no tour unless the user explicitly chooses Show me around.
 * Browsing prediction markets completes setup directly on the welcome step,
 * without saving a starter or starting a crypto paper run.
 * A failed session start is retried on the wizard's next action, not
 * kept until reload (KQ-04).
 *
 * Meet Krell (M38.19): once the wizard is complete with a usable model,
 * the shell opens on the Krell tab (`?view=krell`), where Krell takes over
 * the first run, so the setup tour is not armed on that path.
 *
 * The wizard and the shell share one ReleasePolicyProvider, so every
 * screen's release copy follows the engine's release flag.
 *
 * The engine's venue capability matrix (M32.2) is read once for each session
 * the engine has answered for, and dropped when a new session starts, as the
 * release read is. Until it is read, and when the read fails, screens answer
 * from the build's own venue lists.
 */
import { useEffect, useRef, useState, type JSX } from "react";
import {
  FirstRunWizard,
  isFirstRunWizardDismissed,
} from "./features/onboarding/FirstRunWizard";
import { ensureLoopbackSession, retryLoopbackSession } from "./loopbackSession";
import { adoptLegacyFirstRunDismissal } from "./features/onboarding/legacyFirstRunMigration";
import {
  createHttpClient as createPaperHttpClient,
  type PaperClient,
} from "./features/paper/client";
import {
  createHttpClient as createStrategyHttpClient,
  type StrategyClient,
} from "./features/strategies/client";
import { armWorkspaceSetupTour } from "./features/onboarding/workspaceSetupTourPersistence";
import {
  forgetVenueCapabilityMatrix,
  loadVenueCapabilityMatrix,
} from "./markets/qualifiedLiveVenues";
import { ReleasePolicyProvider, useReleasePolicy } from "./release/ReleasePolicyProvider";
import { syncViewToHistory } from "./shell/route";
import { WorkstationShell } from "./shell/WorkstationShell";

/**
 * Reads the venue capability matrix once the engine has answered for the
 * current session, and forgets it when that session ends, so a read never
 * outlives the session (and the engine build) it came from.
 */
export function VenueCapabilityMatrixLoader(): null {
  const { session, sessionVerified } = useReleasePolicy();
  useEffect(() => {
    if (sessionVerified) {
      void loadVenueCapabilityMatrix();
    }
    // Also drops an answer still on its way for this session.
    return forgetVenueCapabilityMatrix;
  }, [session, sessionVerified]);
  return null;
}

export function App(): JSX.Element {
  const [wizardDismissed, setWizardDismissed] = useState(() => {
    adoptLegacyFirstRunDismissal();
    return isFirstRunWizardDismissed();
  });
  const strategyClientRef = useRef<StrategyClient | null>(null);
  const paperClientRef = useRef<PaperClient | null>(null);
  const sessionReadyRef = useRef<Promise<boolean> | null>(null);
  if (sessionReadyRef.current === null) {
    sessionReadyRef.current = ensureLoopbackSession();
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

  return (
    <ReleasePolicyProvider sessionReady={sessionReadyRef.current}>
      <VenueCapabilityMatrixLoader />
      {!wizardDismissed ? (
        <FirstRunWizard
          strategyClient={strategyClientRef.current}
          paperClient={paperClientRef.current}
          sessionReady={sessionReadyRef.current}
          retrySession={retrySession}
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
          onBrowseMarkets={() => {
            syncViewToHistory("markets", "replace");
            setWizardDismissed(true);
          }}
        />
      ) : (
        <WorkstationShell />
      )}
    </ReleasePolicyProvider>
  );
}
