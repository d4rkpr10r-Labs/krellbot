/**
 * What a browser without a working local session is told, and offered.
 * Contract: KRELL-SIGNAL-20261010.
 *
 * One notice for every place that shows a failed session: the App gate (a
 * browser that has not finished first-run setup), Home's session-failure
 * panel and Settings → This computer (one that has). It says what a probe of
 * the failure found (`probeLoopbackSession`) and offers only what can work:
 * - no session: Krellbot answers at this address but this browser has no
 *   session, so no retry can work. Strategies and paper runs are kept; the
 *   routes back are quitting Krellbot and starting it again, or a reconnect
 *   token from a browser that is still connected, pasted here.
 * - not answering: Krellbot may have been closed, or be open but hung. One
 *   retry, which can work once it answers, and the route to quit it if it is
 *   still open and start it again. No token field, since nothing would
 *   answer it.
 * - unclassified (no probe answer, or a page off loopback): the notice Home
 *   always showed.
 * The routes' words (`sessionRoutes.ts`) hold wherever Krellbot runs.
 *
 * It never shows, keeps or builds a link with a token: a pasted token goes
 * straight to `onRedeemReconnect`.
 */
import { useId, useRef, useState, type JSX } from "react";
import type { LoopbackSessionProblem } from "../loopbackSession";
import { IF_OPEN_QUIT_THEN_START_AGAIN, QUIT_THEN_START_AGAIN } from "./sessionRoutes";
import "./LocalSessionNotice.signal.css";

export type SessionActionResult = { ok: boolean; error?: string };

export type LocalSessionNoticeProps = {
  /** What the probe of the failed start found; omitted when unclassified. */
  problem?: LoopbackSessionProblem;
  /** Tries the session again. Offered only where a retry can work. */
  onRecoverSession?: () => Promise<SessionActionResult>;
  /** Redeems a reconnect token pasted from a browser that is still connected. */
  onRedeemReconnect?: (token: string) => Promise<SessionActionResult>;
};

export function LocalSessionNotice({
  problem,
  onRecoverSession,
  onRedeemReconnect,
}: LocalSessionNoticeProps): JSX.Element {
  const [recoverError, setRecoverError] = useState<string | null>(null);
  const recoveryAttempt = useRef(0);
  const [pasteToken, setPasteToken] = useState("");
  const [pasteError, setPasteError] = useState<string | null>(null);
  const [pasteBusy, setPasteBusy] = useState(false);
  const tokenFieldId = useId();

  // A retry that cannot work is never offered, nor a field nothing answers.
  const offersRetry = problem !== "no_session" && onRecoverSession !== undefined;
  const offersPaste = problem !== "unreachable" && onRedeemReconnect !== undefined;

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

  return (
    <div
      className="kbot-session-notice"
      data-testid="local-session-notice"
      data-session-problem={problem ?? "unclassified"}
    >
      {problem === "no_session" ? (
        <>
          <p className="kbot-session-notice__lead">This browser is not connected to Krellbot.</p>
          <p className="kbot-session-notice__copy">
            Krellbot is running at this address, and your strategies and paper runs are kept.
          </p>
          <ul className="kbot-session-notice__routes">
            <li data-testid="local-session-notice-relaunch">{QUIT_THEN_START_AGAIN}</li>
            <li data-testid="local-session-notice-reconnect">
              Or, in a browser that is still connected, open Settings → This computer, choose
              Show reconnect code, and paste the token here.
            </li>
          </ul>
        </>
      ) : problem === "unreachable" ? (
        <>
          <p className="kbot-session-notice__lead">Krellbot is not answering at this address.</p>
          <p className="kbot-session-notice__copy">It may have been closed.</p>
          <p className="kbot-session-notice__copy" data-testid="local-session-notice-relaunch">
            {IF_OPEN_QUIT_THEN_START_AGAIN}
          </p>
        </>
      ) : (
        <p className="kbot-session-notice__copy">
          The local session could not start. Areas that need it will show their own errors, and
          nothing can be saved or changed until the session recovers. Navigation still works
          offline.
        </p>
      )}
      {offersRetry ? (
        <button
          type="button"
          className="kbot-session-notice__retry"
          data-testid="app-home-recover-session"
          onClick={() => {
            void recoverSession();
          }}
        >
          Recover the local session
        </button>
      ) : null}
      {offersRetry && recoverError !== null ? (
        <p className="kbot-session-notice__error" data-testid="apphome-recover-error" role="alert">
          Recovery failed: {recoverError}
        </p>
      ) : null}
      {offersPaste ? (
        <div className="kbot-session-notice__paste" data-testid="app-home-reconnect-paste">
          {problem === undefined ? (
            <p className="kbot-session-notice__copy">
              Or paste a short-lived reconnect token from a browser that already has a local
              session — no process restart needed.
            </p>
          ) : null}
          <label className="kbot-session-notice__label" htmlFor={tokenFieldId}>
            Reconnect token
          </label>
          <input
            id={tokenFieldId}
            className="kbot-session-notice__input"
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
            className="kbot-session-notice__join"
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
              className="kbot-session-notice__error"
              data-testid="app-home-reconnect-paste-error"
              role="alert"
            >
              {pasteError}
            </p>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
