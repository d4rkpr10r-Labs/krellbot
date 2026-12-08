/**
 * The live section follows the release flag (KRELL-SIGNAL-20261010).
 *
 * While the engine says the release is paper-only, a screen's live-only
 * controls sit together in one collapsed section headed "Live trading is not
 * in this build". Opening it shows today's controls with today's reasons:
 * the section moves them, it never enables, disables or sends anything.
 *
 * Once the engine says the release allows live trading, the screen shows the
 * same controls in their normal place and draws no section.
 *
 * Until the engine has answered for this session (the first read is on its
 * way or failed, or the shell has just reconnected), the controls stay
 * grouped and collapsed, which is the fail-closed choice the controls inside
 * already make, and the heading claims neither posture: it says Krellbot is
 * still checking.
 */
import type { JSX, ReactNode } from "react";
import { DisclosureSection } from "../../components/disclosure/DisclosureSection";
import type { ReleasePolicy } from "../../release/ReleasePolicyProvider";

/** The heading while the engine says the release is paper-only. */
export const LIVE_SECTION_HEADING = "Live trading is not in this build";

/** The heading until the engine has said which release this is. */
export const LIVE_SECTION_UNCONFIRMED_HEADING =
  "Krellbot is checking whether this build has live trading";

/**
 * `paper_only` and `live_allowed` are what an engine answer said;
 * `unconfirmed` is no answer yet for this session.
 */
export type LiveSectionPosture = "paper_only" | "live_allowed" | "unconfirmed";

/**
 * Where a screen's live-only controls go. A screen's own engine read
 * (`release_policy` on its answer) decides when it carries one. Otherwise the
 * release read decides, once the engine has answered it for this session.
 * Where no provider is mounted the release read counts as answered, and its
 * paper-only default holds.
 */
export function liveSectionPosture(
  screenAnswer: string | null | undefined,
  release: Pick<ReleasePolicy, "paperOnly" | "unverified" | "sessionVerified">,
): LiveSectionPosture {
  if (screenAnswer === "paper_only" || screenAnswer === "live_allowed") {
    return screenAnswer;
  }
  if (release.unverified || !release.sessionVerified) {
    return "unconfirmed";
  }
  return release.paperOnly ? "paper_only" : "live_allowed";
}

export type LiveSectionProps = {
  posture: LiveSectionPosture;
  /** What the section holds, as a short sentence shown under the heading. */
  contents: string;
  /** Remembers whether the person left it open (collapsed by default). */
  storageKey: string;
  /** Inside an existing panel: no panel chrome of its own. */
  bare?: boolean;
  "data-testid": string;
  children: ReactNode;
};

/**
 * Groups live-only controls while live trading is not confirmed for this
 * build. With `live_allowed` it renders the children as they are, so a
 * screen whose controls already sit together can wrap them unchanged.
 */
export function LiveSection({
  posture,
  contents,
  storageKey,
  bare = false,
  "data-testid": testId,
  children,
}: LiveSectionProps): JSX.Element {
  if (posture === "live_allowed") {
    return <>{children}</>;
  }
  const unconfirmed = posture === "unconfirmed";
  return (
    <DisclosureSection
      title={unconfirmed ? LIVE_SECTION_UNCONFIRMED_HEADING : LIVE_SECTION_HEADING}
      summary={unconfirmed ? `${contents} They wait here until it knows.` : contents}
      defaultOpen={false}
      storageKey={storageKey}
      bare={bare}
      className="kbot-live-section"
      data-testid={testId}
    >
      {children}
    </DisclosureSection>
  );
}
