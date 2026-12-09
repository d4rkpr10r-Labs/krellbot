/**
 * What a browser that has not finished first-run setup sees until its
 * session is up. Contract: KRELL-SIGNAL-20261010.
 *
 * - Connecting: one neutral line while the session starts, for at most the
 *   start's deadline. First-run setup is never shown before the outcome is
 *   known, so a returning person never meets it by mistake.
 * - Failed: the notice Home's session-failure callout shows
 *   (`LocalSessionNotice`), on the wizard's navy canvas. Nothing here starts
 *   a strategy.
 */
import type { JSX } from "react";
import { Wordmark } from "../components/brand/Wordmark";
import type { LoopbackSessionProblem } from "../loopbackSession";
import { LocalSessionNotice, type SessionActionResult } from "./LocalSessionNotice";
import "./SessionGate.signal.css";

export function SessionGateConnecting(): JSX.Element {
  return (
    <main className="kbot-session-gate" data-testid="session-gate" data-session-gate="connecting">
      <p className="kbot-session-gate__connecting" role="status">
        Connecting…
      </p>
    </main>
  );
}

export type SessionGateNoticeProps = {
  problem: LoopbackSessionProblem;
  onRecoverSession: () => Promise<SessionActionResult>;
  onRedeemReconnect: (token: string) => Promise<SessionActionResult>;
};

export function SessionGateNotice({
  problem,
  onRecoverSession,
  onRedeemReconnect,
}: SessionGateNoticeProps): JSX.Element {
  return (
    <main className="kbot-session-gate" data-testid="session-gate" data-session-gate={problem}>
      <section className="kbot-session-gate__panel" role="alert" aria-labelledby="kbot-session-gate-title">
        <h1 className="kbot-session-gate__title" id="kbot-session-gate-title">
          <Wordmark />
        </h1>
        <LocalSessionNotice
          problem={problem}
          onRecoverSession={onRecoverSession}
          onRedeemReconnect={onRedeemReconnect}
        />
      </section>
    </main>
  );
}
