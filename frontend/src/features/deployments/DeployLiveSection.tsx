/**
 * Deploy's live section (M46.A3, KRELL-SIGNAL-20261010).
 *
 * Until the engine says, for this session, that the release allows live
 * trading, Deploy's two live-only forms sit together in one collapsed
 * section, after the panels that say why: the live preflight request form
 * and the live arm. The section moves them; it enables, disables and
 * sends nothing. Their answers stay where the person sees them: a preflight
 * answer or error in the Live preflight panel, outside the section, and the
 * arm's answer in the arm, which keeps the section open once an arm is sent
 * from it.
 */
import { useState, type JSX } from "react";
import { useReleasePolicy } from "../../release/ReleasePolicyProvider";
import { LiveSection, type LiveSectionPosture } from "../operations/LiveSection";
import { LiveArmConfirm } from "./LiveArmConfirm";
import { LivePreflightForm } from "./LivePreflight";
import "./DeployLiveSection.signal.css";

/** What Deploy's live section holds, as the person sees it, under its heading. */
export const DEPLOY_LIVE_SECTION_CONTENTS = "The live preflight form and the live arm.";

export type DeployLiveSectionProps = {
  /** Never `live_allowed`: then Deploy shows both forms in their normal places. */
  posture: Exclude<LiveSectionPosture, "live_allowed">;
};

/** Needs `LivePreflightProvider` above it, shared with the Live preflight panel. */
export function DeployLiveSection({ posture }: DeployLiveSectionProps): JSX.Element {
  const { session } = useReleasePolicy();
  // The session an arm was sent in from inside the section. The arm shows its
  // answer where it sits, so the section stays open for the rest of that
  // session; a new session drops the arm's answer, and the hold with it.
  const [armSentIn, setArmSentIn] = useState<number | null>(null);
  return (
    <LiveSection
      posture={posture}
      contents={DEPLOY_LIVE_SECTION_CONTENTS}
      storageKey="krellbot.disclosure.deploy.live-section"
      forceOpen={armSentIn === session}
      data-testid="deploy-live-section"
    >
      <LivePreflightForm />
      <div
        className="kbot-feature__deploy-live-arm"
        onSubmitCapture={() => {
          setArmSentIn(session);
        }}
      >
        <LiveArmConfirm />
      </div>
    </LiveSection>
  );
}
