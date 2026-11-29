/**
 * The browser side of Sign in with OpenRouter (M38.20) and Continue with
 * ChatGPT (M38.23), shared by the connect wizard (M39.11) and the ChatGPT
 * re-sign-in form. Moved here unchanged from the M38 connect form.
 *
 * The engine returns the page to open (OpenRouter's own sign-in page, or the
 * engine's loopback launch address that redirects to OpenAI); no key, code or
 * token ever reaches the browser. While a sign-in waits, its state is polled
 * every 2 s. Stopping, leaving (unmount) and giving up all cancel it on the
 * engine, so an abandoned sign-in can never add a connection later. A sign-in
 * whose callback already arrived cannot be cancelled; it is followed to the
 * end like any other.
 */
import { useEffect, useRef, useState } from "react";
import {
  cancelSignin,
  getSigninStatus,
  startChatgptSignin,
  startOpenRouterSignin,
} from "../settings/aiClient";

export type SigninKind = "openrouter" | "chatgpt";

export type SigninRequest =
  | { kind: "openrouter"; model: string }
  | { kind: "chatgpt"; model: string; account?: string; retry?: boolean }
  | { kind: "chatgpt"; connectionId: string };

export type SigninFlow = { flowId: string; authorizeUrl: string; kind: SigninKind };

/** Only OpenRouter's own sign-in page is ever opened. */
const OPENROUTER_AUTHORIZE_PREFIX = "https://openrouter.ai/auth?";
/** ChatGPT's sign-in starts at the engine's own one-shot launch address, which redirects to OpenAI. */
const CHATGPT_LAUNCH_URL = /^http:\/\/127\.0\.0\.1:\d{1,5}\/auth\/start\/[A-Za-z0-9_-]+$/;

export const SIGNIN_POLL_MS = 2000;
// The engine expires a sign-in after 300 s; stop asking a little later regardless.
const SIGNIN_MAX_POLLS = 165;
const SIGNIN_BAD_URL =
  "Krellbot received a sign-in address that is not OpenRouter's, so it did not open it.";
const CHATGPT_BAD_URL =
  "Krellbot received a sign-in address that is not its own ChatGPT sign-in address, so it did not open it.";
const SIGNIN_GAVE_UP = "The sign-in did not finish. Start it again.";
const LOCAL_ONLY_CODES = new Set(["ai_signin_local_only", "ai_chatgpt_local_only"]);
/** OpenAI refused a first registration's code; Try again reuses that registration. */
const CHATGPT_CODE_REJECTED = "ai_chatgpt_code_rejected";

export const SIGNIN_COPY: Record<SigninKind, { waiting: string; open: string }> = {
  openrouter: {
    waiting: "Waiting for OpenRouter. Finish signing in on the tab that opened.",
    open: "Open the OpenRouter sign-in page",
  },
  chatgpt: {
    waiting: "Waiting for ChatGPT. Finish signing in on the tab that opened.",
    open: "Open the ChatGPT sign-in page",
  },
};

export type SigninConnected = (
  connectionId: string,
  plan: "enabled" | "disabled" | null,
  isLive: () => boolean,
) => Promise<void>;

export type AiSignin = {
  /** The sign-in being waited on, if any. */
  flow: SigninFlow | null;
  /** A start request, or the finisher after `connected`, is in flight. */
  busy: boolean;
  error: string | null;
  setError(message: string | null): void;
  /** The engine refused a sign-in from this browser (a remote session): the reason, by kind. */
  unavailable: Partial<Record<SigninKind, string>>;
  /** OpenAI refused a first registration's code: offer Try again with that registration. */
  retryRegistration: boolean;
  /**
   * Start a sign-in. With `isCurrent`, a start the caller has since left
   * (Back while it was starting) opens nothing and is cancelled on the
   * engine at once.
   */
  start(request: SigninRequest, isCurrent?: () => boolean): Promise<void>;
  stopWaiting(): Promise<void>;
  /** Stop following the sign-in now (Back, Cancel); it is cancelled on the engine. */
  abandon(): void;
};

/**
 * `onConnected` runs once a sign-in reports `connected` (with `busy` set);
 * `isLive` turns false if the sign-in's polling ended meanwhile (unmount,
 * abandon). `onOrphan`, if given, hears about a connection that a sign-in
 * stored after it was abandoned: its callback had already arrived, so the
 * cancel could not stop it.
 */
export function useAiSignin(
  onConnected: SigninConnected,
  onOrphan?: (connectionId: string) => void,
): AiSignin {
  const [flow, setFlow] = useState<SigninFlow | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [unavailable, setUnavailable] = useState<Partial<Record<SigninKind, string>>>({});
  const [retryRegistration, setRetryRegistration] = useState(false);
  // Sign-ins this hook is done with; any other is cancelled when its polling ends.
  const settledFlows = useRef(new Set<string>());
  // The polling effect outlives renders; it always calls the latest finisher.
  const finisher = useRef(onConnected);
  finisher.current = onConnected;
  const orphan = useRef(onOrphan);
  orphan.current = onOrphan;

  /** Cancel a sign-in on the engine; one whose callback already arrived is reported as an orphan. */
  function cancelOnEngine(flowId: string): void {
    settledFlows.current.add(flowId);
    void cancelSignin(flowId).then((result) => {
      if (result.ok && !result.cancelled && result.status.connectionId) {
        orphan.current?.(result.status.connectionId);
      }
    });
  }

  async function start(request: SigninRequest, isCurrent?: () => boolean): Promise<void> {
    if (busy || flow) return;
    const kind = request.kind;
    setBusy(true);
    setError(null);
    setRetryRegistration(false);
    try {
      const started =
        request.kind === "openrouter"
          ? await startOpenRouterSignin(request.model)
          : await startChatgptSignin(
              "connectionId" in request
                ? { connectionId: request.connectionId }
                : { model: request.model, account: request.account, retry: request.retry },
            );
      if (!started.ok) {
        if (LOCAL_ONLY_CODES.has(started.code)) {
          setUnavailable((current) => ({ ...current, [kind]: started.message }));
        } else setError(`${started.message} (${started.code})`);
        return;
      }
      const trusted =
        kind === "chatgpt"
          ? CHATGPT_LAUNCH_URL.test(started.authorizeUrl)
          : started.authorizeUrl.startsWith(OPENROUTER_AUTHORIZE_PREFIX);
      if (!trusted) {
        setError(kind === "chatgpt" ? CHATGPT_BAD_URL : SIGNIN_BAD_URL);
        return;
      }
      if (isCurrent && !isCurrent()) {
        // Left while it was starting: open nothing, and stop it on the engine.
        cancelOnEngine(started.flowId);
        return;
      }
      window.open(started.authorizeUrl, "_blank", "noopener,noreferrer");
      setFlow({ flowId: started.flowId, authorizeUrl: started.authorizeUrl, kind });
    } finally {
      setBusy(false);
    }
  }

  /**
   * "Stop waiting": cancel on the engine. A sign-in whose callback already
   * arrived cannot be cancelled; keep following it so the connection it
   * stores is reported like any other.
   */
  async function stopWaiting(): Promise<void> {
    if (!flow || busy) return;
    const { flowId } = flow;
    const result = await cancelSignin(flowId);
    if (
      result.ok &&
      !result.cancelled &&
      (result.status.state === "waiting" || result.status.state === "connected")
    ) {
      return;
    }
    // Cancelled, or already over. On a refusal the effect cleanup tries once more.
    if (result.ok) settledFlows.current.add(flowId);
    setFlow((current) => (current?.flowId === flowId ? null : current));
  }

  useEffect(() => {
    if (!flow) return;
    const { flowId } = flow;
    let live = true;
    let polls = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const isLive = (): boolean => live;
    // Leave the sign-in; unless it settled, the cleanup below cancels it on the engine.
    const leave = (message: string | null): void => {
      if (!live) return;
      if (message) setError(message);
      setFlow(null);
    };
    const settle = (message: string | null): void => {
      settledFlows.current.add(flowId);
      leave(message);
    };
    const poll = async (): Promise<void> => {
      polls += 1;
      const result = await getSigninStatus(flowId);
      if (!live) return;
      if (!result.ok) {
        leave(`${result.message} (${result.code})`);
        return;
      }
      const { status } = result;
      if (status.state === "waiting") {
        if (polls >= SIGNIN_MAX_POLLS) leave(SIGNIN_GAVE_UP);
        else timer = setTimeout(() => void poll(), SIGNIN_POLL_MS);
        return;
      }
      if (status.state !== "connected" || !status.connectionId) {
        if (status.code === CHATGPT_CODE_REJECTED) setRetryRegistration(true);
        settle(`${status.message} (${status.code || status.state})`);
        return;
      }
      settledFlows.current.add(flowId);
      setBusy(true);
      try {
        await finisher.current(status.connectionId, status.plan, isLive);
      } finally {
        setBusy(false);
        settle(null);
      }
    };
    timer = setTimeout(() => void poll(), SIGNIN_POLL_MS);
    return () => {
      live = false;
      if (timer !== undefined) clearTimeout(timer);
      if (!settledFlows.current.has(flowId)) cancelOnEngine(flowId);
    };
  }, [flow]);

  function abandon(): void {
    setFlow(null);
  }

  return { flow, busy, error, setError, unavailable, retryRegistration, start, stopWaiting, abandon };
}
