/**
 * The live risk disclosure and the link to the site's risk page
 * (KRELL-SIGNAL-20261010). Screens show it only once the engine says the
 * release allows live trading, ahead of the first live arm.
 *
 * It shows the engine's own words (`release_policy_message`) when an answer
 * carried them, with the risk page's address as the link; otherwise the same
 * disclosure from `releaseCopy`.
 */
import type { JSX } from "react";
import { LIVE_RISK_DISCLOSURE, LIVE_RISK_LINK_TEXT, LIVE_RISK_URL } from "./releaseCopy";
import "./LiveRiskDisclosure.signal.css";

export type LiveRiskDisclosureProps = {
  /** The engine's `release_policy_message`, if an answer carried one. */
  message?: string | null;
  "data-testid"?: string;
};

function RiskLink({ children }: { children: string }): JSX.Element {
  return (
    <a className="kbot-live-risk__link" href={LIVE_RISK_URL} target="_blank" rel="noreferrer">
      {children}
    </a>
  );
}

export function LiveRiskDisclosure({
  message,
  "data-testid": testId = "live-risk-disclosure",
}: LiveRiskDisclosureProps): JSX.Element {
  const text = typeof message === "string" && message.trim() !== "" ? message.trim() : LIVE_RISK_DISCLOSURE;
  const at = text.indexOf(LIVE_RISK_URL);
  return (
    <p className="kbot-live-risk" role="note" data-testid={testId}>
      {at >= 0 ? (
        <>
          {text.slice(0, at)}
          <RiskLink>{LIVE_RISK_URL}</RiskLink>
          {text.slice(at + LIVE_RISK_URL.length)}
        </>
      ) : (
        <>
          {text} <RiskLink>{LIVE_RISK_LINK_TEXT}</RiskLink>.
        </>
      )}
    </p>
  );
}
