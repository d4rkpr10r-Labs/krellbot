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
 * Only an answer for the current session decides: the release read, once the
 * engine has answered it for this session, or a screen's own read taken in
 * this session, once that release answer is in. Before the engine's first
 * answer, when that read fails, and where no provider is mounted, the
 * heading is the paper-only one: that is what this build ships, it is what
 * the rest of the page says, and it fails closed. From a reconnect until the
 * engine answers for the new session, the engine may be another build, so
 * the controls stay grouped and collapsed under a heading that claims
 * neither posture, whatever a screen read before the reconnect: it says
 * Krellbot is still checking.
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

/** A screen's own engine answer, and the release session it was read in. */
export type ScreenReleaseAnswer = {
  /** `release_policy` on the screen's own answer, when it carries one. */
  releasePolicy: string | null | undefined;
  /** The release session the answer was read in; `null` before any answered. */
  session: number | null;
};

/**
 * Where a screen's live-only controls go.
 *
 * A screen's own engine read (`release_policy` on its answer) decides only
 * when it was read in the current release session and the engine has
 * answered the release read for that session. A read from before a
 * reconnect, or one taken while the release read is still unanswered, never
 * places the controls. Otherwise the release read decides, as it does for the
 * release copy and the live panels:
 * - from a reconnect until the engine answers for the new session
 *   (`session > 0 && !sessionVerified`, or a scope that says `unverified`),
 *   neither posture;
 * - the normal place only once the engine has said the release allows live
 *   trading for this session;
 * - otherwise paper-only: before the first answer, after a failed read, and
 *   where no provider is mounted.
 */
export function liveSectionPosture(
  screen: ScreenReleaseAnswer | null,
  release: Pick<ReleasePolicy, "paperOnly" | "unverified" | "session" | "sessionVerified">,
): LiveSectionPosture {
  const answeredThisSession = release.sessionVerified && !release.unverified;
  if (
    answeredThisSession &&
    screen !== null &&
    screen.session === release.session &&
    (screen.releasePolicy === "paper_only" || screen.releasePolicy === "live_allowed")
  ) {
    return screen.releasePolicy;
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
   * Keeps the section open, with a caution badge, while it holds an error or
   * an answer the person sent for, so it is seen and announced
   * (`docs/design-guide-progressive-disclosure.md`).
   */
  forceOpen?: boolean;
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
      className="kbot-live-section"
      data-testid={testId}
    >
      {children}
    </DisclosureSection>
  );
}
