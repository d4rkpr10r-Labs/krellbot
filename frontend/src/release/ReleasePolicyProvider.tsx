/**
 * The release flag for every screen (KRELL-SIGNAL-20261010).
 *
 * The provider reads `GET /api/v1/trust` once the loopback session is up.
 * That answer carries `paper_only_release` and the release's own words
 * (`release_policy_message`), both from the engine's `release_policy`.
 * Until a read succeeds, and wherever no provider is mounted, screens get
 * the paper-only set: the build's own state, and the claim that fails closed.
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
  /** True until the engine says otherwise. */
  paperOnly: boolean;
  /** The engine's `release_policy_message`, when an answer carried one. */
  message: string | null;
  /** Read the flag now if it has not been read yet. Safe to call often. */
  ensureRead: () => void;
};

const PAPER_ONLY_UNTIL_READ: ReleasePolicy = {
  paperOnly: true,
  message: null,
  ensureRead: () => undefined,
};

const ReleasePolicyContext = createContext<ReleasePolicy>(PAPER_ONLY_UNTIL_READ);

export function useReleasePolicy(): ReleasePolicy {
  return useContext(ReleasePolicyContext);
}

/** The copy set for the release the engine reported (paper-only until read). */
export function useReleaseCopy(): ReleaseCopy {
  return releaseCopy(useReleasePolicy().paperOnly);
}

export type ReleasePolicyScopeProps = {
  paperOnly: boolean;
  message?: string | null;
  children: ReactNode;
};

/**
 * Hands a screen's own engine read down to its panels, so a panel inside
 * Operations follows the answer Operations just read.
 */
export function ReleasePolicyScope({
  paperOnly,
  message,
  children,
}: ReleasePolicyScopeProps): JSX.Element {
  const outer = useReleasePolicy();
  const resolvedMessage = message === undefined ? outer.message : message;
  const value = useMemo<ReleasePolicy>(
    () => ({ paperOnly, message: resolvedMessage, ensureRead: outer.ensureRead }),
    [paperOnly, resolvedMessage, outer.ensureRead],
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
  const [read, setRead] = useState<{ paperOnly: boolean; message: string | null }>({
    paperOnly: true,
    message: null,
  });
  const clientRef = useRef<Pick<TrustClient, "getTrust"> | null>(null);
  if (clientRef.current === null) {
    clientRef.current = client ?? createTrustHttpClient();
  }
  const settled = useRef(false);
  const inFlight = useRef(false);
  const mounted = useRef(true);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  const ensureRead = useCallback((): void => {
    if (settled.current || inFlight.current) {
      return;
    }
    inFlight.current = true;
    void clientRef
      .current!.getTrust()
      .then((view) => {
        settled.current = true;
        if (mounted.current) {
          setRead({
            paperOnly: view.paper_only_release !== false,
            message: view.release_policy_message,
          });
        }
      })
      .catch(() => {
        // Unread: screens keep the paper-only set; a later call retries.
      })
      .finally(() => {
        inFlight.current = false;
      });
  }, []);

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
    () => ({ paperOnly: read.paperOnly, message: read.message, ensureRead }),
    [read, ensureRead],
  );
  return <ReleasePolicyContext.Provider value={value}>{children}</ReleasePolicyContext.Provider>;
}
