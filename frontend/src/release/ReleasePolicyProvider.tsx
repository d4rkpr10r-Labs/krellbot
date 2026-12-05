/**
 * The release flag for every screen (KRELL-SIGNAL-20261010).
 *
 * The provider reads `GET /api/v1/trust` once the loopback session is up.
 * That answer carries `paper_only_release` and the release's own words
 * (`release_policy_message`), both from the engine's `release_policy`.
 * Until a read succeeds, and wherever no provider is mounted, screens get
 * the paper-only set: the build's own state, and the claim that fails closed.
 *
 * A read belongs to the session it was made in. When the shell starts a new
 * session (a reconnect, a recovery), the engine may be another build, so the
 * provider drops what it read, ignores any answer still on its way from the
 * old session, and reads again. Until that read succeeds the policy is
 * `unverified`: `paperOnly` stays true, so controls stay fail-closed, and
 * screens show copy that claims neither posture.
 *
 * `session` numbers the shell's sessions and `sessionVerified` says whether
 * the engine has answered for the current one. A screen's scope passes both
 * through unchanged, so a live panel can drop what it read in an earlier
 * session and keep its controls disabled until both the release and its own
 * read are answered for this one.
 */
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type JSX,
  type ReactNode,
} from "react";
import { createTrustHttpClient, type TrustClient } from "../features/onboarding/client";
import { releaseCopy, type ReleaseCopy } from "./releaseCopy";

export type ReleasePolicy = {
  /** True until the engine says otherwise, and while `unverified`. */
  paperOnly: boolean;
  /** From a new session until the engine answers for it. */
  unverified: boolean;
  /** The engine's `release_policy_message`, when an answer carried one. */
  message: string | null;
  /** The shell's session: 0 for the first, one more for each new session. */
  session: number;
  /**
   * The engine answered the release read for `session`. Always true where no
   * provider is mounted: there is no shell session, and a panel's own read decides.
   */
  sessionVerified: boolean;
  /** Read the flag now if this session has not read it yet. Safe to call often. */
  ensureRead: () => void;
  /** The shell started a new session: forget the last read and read again. */
  renewSession: () => void;
};

const PAPER_ONLY_UNTIL_READ: ReleasePolicy = {
  paperOnly: true,
  unverified: false,
  message: null,
  session: 0,
  sessionVerified: true,
  ensureRead: () => undefined,
  renewSession: () => undefined,
};

const ReleasePolicyContext = createContext<ReleasePolicy>(PAPER_ONLY_UNTIL_READ);

export function useReleasePolicy(): ReleasePolicy {
  return useContext(ReleasePolicyContext);
}

/** The copy set for the release the engine reported (paper-only until read). */
export function useReleaseCopy(): ReleaseCopy {
  const { paperOnly, unverified } = useReleasePolicy();
  return releaseCopy(paperOnly, unverified);
}

export type ReleasePolicyScopeProps = {
  paperOnly: boolean;
  /** True only when the screen's own read did not say, and the shell's is unverified. */
  unverified?: boolean;
  message?: string | null;
  children: ReactNode;
};

/**
 * Hands a screen's own engine read down to its panels, so a panel inside
 * Operations follows the answer Operations just read.
 */
export function ReleasePolicyScope({
  paperOnly,
  unverified = false,
  message,
  children,
}: ReleasePolicyScopeProps): JSX.Element {
  const outer = useReleasePolicy();
  const resolvedMessage = message === undefined ? outer.message : message;
  const value = useMemo<ReleasePolicy>(
    () => ({
      paperOnly: paperOnly || unverified,
      unverified,
      message: resolvedMessage,
      // The shell's session, not the screen's read: a screen's read can be from an earlier one.
      session: outer.session,
      sessionVerified: outer.sessionVerified,
      ensureRead: outer.ensureRead,
      renewSession: outer.renewSession,
    }),
    [
      paperOnly,
      unverified,
      resolvedMessage,
      outer.session,
      outer.sessionVerified,
      outer.ensureRead,
      outer.renewSession,
    ],
  );
  return <ReleasePolicyContext.Provider value={value}>{children}</ReleasePolicyContext.Provider>;
}

export type ReleasePolicyProviderProps = {
  /** Resolves true once the loopback session is up. */
  sessionReady?: Promise<boolean>;
  /** Injectable trust reader; defaults to the loopback HTTP client. */
  client?: Pick<TrustClient, "getTrust">;
  children: ReactNode;
};

export function ReleasePolicyProvider({
  sessionReady,
  client,
  children,
}: ReleasePolicyProviderProps): JSX.Element {
  const [read, setRead] = useState<{
    paperOnly: boolean;
    unverified: boolean;
    message: string | null;
    session: number;
    sessionVerified: boolean;
  }>({
    paperOnly: true,
    unverified: false,
    message: null,
    session: 0,
    sessionVerified: false,
  });
  const clientRef = useRef<Pick<TrustClient, "getTrust"> | null>(null);
  if (clientRef.current === null) {
    clientRef.current = client ?? createTrustHttpClient();
  }
  // Each session the shell starts is a new generation; a read counts only
  // for the generation it was started in.
  const generation = useRef(0);
  const settledGeneration = useRef<number | null>(null);
  const inFlightGeneration = useRef<number | null>(null);
  const mounted = useRef(true);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  const ensureRead = useCallback((): void => {
    const current = generation.current;
    if (settledGeneration.current === current || inFlightGeneration.current === current) {
      return;
    }
    inFlightGeneration.current = current;
    void clientRef
      .current!.getTrust()
      .then((view) => {
        if (current !== generation.current) {
          // An answer for a session the shell has since left.
          return;
        }
        settledGeneration.current = current;
        if (mounted.current) {
          setRead({
            paperOnly: view.paper_only_release !== false,
            unverified: false,
            message: view.release_policy_message,
            session: current,
            sessionVerified: true,
          });
        }
      })
      .catch(() => {
        // Unread: screens keep what they show; a later call retries.
      })
      .finally(() => {
        if (inFlightGeneration.current === current) {
          inFlightGeneration.current = null;
        }
      });
  }, []);

  const renewSession = useCallback((): void => {
    generation.current += 1;
    if (mounted.current) {
      setRead({
        paperOnly: true,
        unverified: true,
        message: null,
        session: generation.current,
        sessionVerified: false,
      });
    }
    ensureRead();
  }, [ensureRead]);

  useEffect(() => {
    if (sessionReady === undefined) {
      return;
    }
    let cancelled = false;
    void sessionReady
      .then((ok) => {
        if (!cancelled && ok) {
          ensureRead();
        }
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [sessionReady, ensureRead]);

  const value = useMemo<ReleasePolicy>(
    () => ({
      paperOnly: read.paperOnly,
      unverified: read.unverified,
      message: read.message,
      session: read.session,
      sessionVerified: read.sessionVerified,
      ensureRead,
      renewSession,
    }),
    [read, ensureRead, renewSession],
  );
  return <ReleasePolicyContext.Provider value={value}>{children}</ReleasePolicyContext.Provider>;
}
