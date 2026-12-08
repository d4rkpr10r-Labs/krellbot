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
 * The heading follows the release copy (`releaseCopy.ts`). Before the
 * engine's first answer, when that read fails, and where no provider is
 * mounted, it is the paper-only heading: that is what this build ships, it
 * is what the rest of the page says, and it fails closed. From a reconnect
 * until the engine answers for the new session, the engine may be another
 * build, so the controls stay grouped and collapsed under a heading that
 * claims neither posture: it says Krellbot is still checking.
 */
import type { JSX, ReactNode } from "react";
import { DisclosureSection } from "../../components/disclosure/DisclosureSection";
import type { ReleasePolicy } from "../../release/ReleasePolicyProvider";

/** The heading while the release is paper-only, as the engine said or as the build ships. */
export const LIVE_SECTION_HEADING = "Live trading is not in this build";

/** The heading from a reconnect until the engine answers for the new session. */
export const LIVE_SECTION_UNCONFIRMED_HEADING =
  "Krellbot is checking whether this build has live trading";

/** Said after what the section holds, under the heading that claims neither posture. */
export const LIVE_SECTION_UNCONFIRMED_NOTE = "These controls stay here until Krellbot knows.";

/**
 * `paper_only` and `live_allowed` are the two postures; `unconfirmed` is a
 * reconnect the engine has not answered yet.
 */
export type LiveSectionPosture = "paper_only" | "live_allowed" | "unconfirmed";

/**
 * Where a screen's live-only controls go. A screen's own engine read
 * (`release_policy` on its answer) decides when it carries one. Otherwise the
 * release read decides, as it does for the release copy and the live panels:
 * - from a reconnect until the engine answers for the new session
 *   (`session > 0 && !sessionVerified`, or a scope that says `unverified`),
 *   neither posture;
 * - the normal place only once the engine has said the release allows live
 *   trading for this session;
 * - otherwise paper-only: before the first answer, after a failed read, and
 *   where no provider is mounted.
 */
export function liveSectionPosture(
  screenAnswer: string | null | undefined,
  release: Pick<ReleasePolicy, "paperOnly" | "unverified" | "session" | "sessionVerified">,
): LiveSectionPosture {
  if (screenAnswer === "paper_only" || screenAnswer === "live_allowed") {
    return screenAnswer;
  }
  if (release.unverified || (release.session > 0 && !release.sessionVerified)) {
    return "unconfirmed";
  }
  return release.paperOnly || !release.sessionVerified ? "paper_only" : "live_allowed";
}

export type LiveSectionProps = {
  posture: LiveSectionPosture;
  /** What the section holds, as the person sees it, in a short sentence under the heading. */
  contents: string;
  /** Remembers whether the person left it open (collapsed by default). */
  storageKey: string;
  /**
   * Keeps the section open, with a caution badge, while it holds an error,
   * so the error is seen and announced (`docs/design-guide-progressive-disclosure.md`).
   */
  forceOpen?: boolean;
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
  forceOpen = false,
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
      summary={unconfirmed ? `${contents} ${LIVE_SECTION_UNCONFIRMED_NOTE}` : contents}
      defaultOpen={false}
      storageKey={storageKey}
      forceOpen={forceOpen}
      bare={bare}
      className="kbot-live-section"
      data-testid={testId}
    >
      {children}
    </DisclosureSection>
  );
}
