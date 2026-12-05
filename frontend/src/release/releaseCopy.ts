/**
 * What the release says about live trading, on every screen (KRELL-SIGNAL-20261010).
 *
 * The engine's `release_policy.PAPER_ONLY_RELEASE` picks the set. Screens
 * learn it from an engine answer (`/api/v1/trust`, `/api/v1/operations`,
 * `/api/v1/operations/live-authorization`, a guardrail rail), never from a
 * constant of their own. Until a screen has read it, it shows the paper-only
 * set, which is what this build ships.
 *
 * Every release-wide paper-only sentence lives in this file. With the flag
 * True the paper-only set is today's copy, word for word. With it False no
 * sentence here says paper-only, and the live risk disclosure links to the
 * site's risk page before the first live arm.
 *
 * After the shell reconnects, the engine it reaches may be another build. Until
 * that engine answers, screens show the unverified set: it claims neither
 * posture, and says live stays off until Krellbot knows. Controls stay
 * fail-closed meanwhile, as under the paper-only set.
 */

/** The site's origin, as the rest of the app already uses it. */
export const SITE_ORIGIN = "https://krellbot.dev";

/** The site's live-trading risk page. */
export const LIVE_RISK_URL = `${SITE_ORIGIN}/risk`;

/** The link to the risk page, when the engine's own words do not carry it. */
export const LIVE_RISK_LINK_TEXT = "Read the risks before your first live arm";

/**
 * The live risk disclosure, for when no engine answer carried one. The
 * engine's own disclosure (`release_policy.paper_only_message`) says the same.
 */
export const LIVE_RISK_DISCLOSURE =
  "A live arm places real orders on your own exchange account with your own trade-only key, and it can lose money. Krellbot never holds your funds or a key that can withdraw.";

// Shown only while the engine says the release is paper-only.

/** Operations → Live authorization, over the disabled controls. */
export const PAPER_ONLY_LIVE_AUTH_HEADING =
  "Live authorization is disabled in this paper-only release.";

/** Deploy → Kraken live arm, over the disabled controls. */
export const PAPER_ONLY_LIVE_ARM_HEADING = "Live arm is disabled in this paper-only release.";

/** Settings → Paper & safety → Live state: the label on the engine's paper-only answer. */
export const PAPER_ONLY_WIZARD_STATE_LABEL = "Paper-only release:";

/** When a paper-only answer carried no message of its own. */
export const PAPER_ONLY_REASON_FALLBACK =
  "Live order send is disabled in this paper-only release.";

/** Operations → Live authorization when its client cannot read the engine. */
export const PAPER_ONLY_UNREAD_AUTHORIZATION_MESSAGE =
  "This release is a paper-only release: live order send is disabled regardless of environment, stored keys, or authorization. This is temporary; an owner-approved code change can re-enable live trading.";

/** Deploy → Kraken live arm when the authorization read failed. */
export const PAPER_ONLY_UNREAD_ARM_MESSAGE =
  "This release is a paper-only release: live order send is disabled regardless of environment, stored keys, or authorization.";

/**
 * Operations → Live authorization and Deploy → Kraken live arm, when their own
 * read failed and the shell has not yet read the release since it reconnected.
 */
export const UNVERIFIED_RELEASE_MESSAGE =
  "Krellbot has not confirmed what this release allows since it reconnected, so live controls stay disabled.";

/** The guardrail sentence for the engine's paper-only refusal code. */
export const PAPER_ONLY_REFUSAL_SENTENCE = "Live trading is off in this release";

/**
 * Deploy → Live guardrails: the engine's release rail. Its row follows the
 * rail itself, which the engine turns off once the release allows live.
 */
export const RELEASE_RAIL_LABELS = {
  /** While the engine reports the paper-only rail. */
  paperOnly: "Paper-only rail",
  /** Once the engine turns that rail off. */
  live: "Release lock",
  liveSentence: "This release allows live trading",
  /** Any other rail the engine reports as off. */
  offSentence: "Not set for this release",
} as const;

/** Each sentence a screen shows about the release, in its paper-only and live forms. */
export type ReleaseCopy = {
  /** Settings nav: the Paper & safety section's note. */
  settingsSafetyNav: string;
  /** Settings page subtitle. */
  settingsPageSub: string;
  /** Settings → Paper & safety. */
  settingsSafetyNote: string;
  /** Settings → Agents & limits. */
  agentsNote: string;
  /** Settings → Exchange keys, and the wizard's Exchange step. */
  keysNote: string;
  /** Workspace home, before any paper run. */
  homePurpose: string;
  /** The workspace setup tour's first step. */
  tourWorkspaceBody: string;
  /** About → Reproduce a starter pack: what Operations shows, after `paper / active`. */
  aboutOperationsShows: string;
  /** The first-run wizard's status chip. */
  wizardLiveChip: string;
  /** The first-run wizard's sentence for an arm that is not a paper run. */
  wizardNotPaperSentence: string;
  /** Settings → Paper & safety → Live state: what a grant does. */
  liveWizardGrantNote: string;
  /** Deploy page subtitle. */
  deployPageSub: string;
  /** Deploy → preflight venue table, after a qualified venue's market. */
  preflightQualifiedNote: string;
  /** Operations live banner when live orders are not enabled. */
  opsLiveOffBanner: string;
  /** Operations → Scheduler summary. */
  opsSchedulerSummary: string;
  /** Operations → Scheduler summary while a paper run is armed. */
  opsSchedulerSummaryPaperArmed: string;
  /** Operations → Scheduler panel helper. */
  schedulerHelper: string;
  /** Operations → Home restore summary. */
  opsHomeRestoreSummary: string;
  /** Operations → Live authorization summary. */
  opsLiveAuthSummary: string;
  /** Operations → Home restore helper. */
  homeRestoreHelper: string;
  /** Operations → Home restore fence line. */
  homeRestoreFence: string;
  /** Operations → Deployment history, before any record. */
  deploymentHistoryEmpty: string;
};

const PAPER_ONLY_COPY: ReleaseCopy = {
  settingsSafetyNav: "Paper-only posture",
  settingsPageSub:
    "Exchange keys, paper-only posture, disclosures, privacy, and local session controls — stored on this computer only.",
  settingsSafetyNote:
    "This release is paper-only. Strategies simulate on your computer with pretend funds and never submit live orders.",
  agentsNote:
    "This release is paper-only. No agent can arm a live strategy, read exchange keys, place orders or close positions, and nothing on this screen changes that.",
  keysNote:
    "Paper trading needs no exchange key. Storing a key does not enable live trading in this paper-only release.",
  homePurpose: "Start a free strategy with pretend money. Live trading stays off in this release.",
  tourWorkspaceBody:
    "This workspace simulates on your computer with pretend money. Live trading stays off in this release.",
  aboutOperationsShows: " with live trading disabled.",
  wizardLiveChip: "Live trading unavailable",
  wizardNotPaperSentence: "Live trading unavailable.",
  liveWizardGrantNote:
    "A grant records permission for one exchange and pair. The paper-only release blocks live orders even when a key and a grant are both present.",
  deployPageSub:
    "Live readiness preflight, active guardrails, and typed LIVE arm confirmation. Paper-only releases stay read-only and refuse live arming.",
  preflightQualifiedNote:
    "Live orders still pass every live gate, and stay off while this release is paper-only.",
  opsLiveOffBanner: "Live trading is disabled in this paper-only release.",
  opsSchedulerSummary: "Optional OS hourly tick unit. Paper ticks only in this release.",
  opsSchedulerSummaryPaperArmed:
    "Needed for armed paper runs to check on their own. Paper ticks only in this release.",
  schedulerHelper:
    "Installs the OS hourly tick unit, then enables it on this machine. Paper ticks only in this release.",
  opsHomeRestoreSummary:
    "Restore a local backup into an empty home. Engages the restore fence; never live-ready on paper-only.",
  opsLiveAuthSummary: "Grant or revoke live venue authorization. Paper-only releases refuse grants.",
  homeRestoreHelper:
    "Restore a local home backup into an empty workstation home. A successful restore engages the kill switch and pauses live entries. While this paper-only release is active, restore never makes the workstation live-ready. Corrupt archives are refused without destroying a good home.",
  homeRestoreFence:
    "Restore fence: entries paused and kill switch engaged until you release them. Never live-ready after restore on a paper-only release.",
  deploymentHistoryEmpty:
    "No deployment history yet. Active Deployments above are current; this list is past records only. Local preview only — live trading unavailable.",
};

const LIVE_COPY: ReleaseCopy = {
  settingsSafetyNav: "Paper runs & live risk",
  settingsPageSub:
    "Exchange keys, live trading safety, disclosures, privacy, and local session controls — stored on this computer only.",
  settingsSafetyNote:
    "Paper runs simulate on your computer with pretend funds and never send an order. Live trading is a separate step in Deploy, and it places real orders.",
  agentsNote:
    "No agent can arm a live strategy, read exchange keys, place orders or close positions, and nothing on this screen changes that.",
  keysNote:
    "Paper trading needs no exchange key. Storing a key arms nothing: a live arm still needs a grant and your typed confirmation in Deploy.",
  homePurpose: "Start a free strategy with pretend money.",
  tourWorkspaceBody: "This workspace simulates on your computer with pretend money.",
  aboutOperationsShows: ".",
  wizardLiveChip: "Paper run: no real orders",
  wizardNotPaperSentence: "A live arm is on this computer. This wizard only starts paper runs.",
  liveWizardGrantNote:
    "A grant records permission for one exchange and pair. A live arm still needs your typed confirmation in Deploy.",
  deployPageSub: "Live readiness preflight, active guardrails, and typed LIVE arm confirmation.",
  preflightQualifiedNote: "Live orders still pass every live gate.",
  opsLiveOffBanner: "Live trading is not turned on for this workstation.",
  opsSchedulerSummary: "Optional OS hourly tick unit. It checks paper runs and live arms.",
  opsSchedulerSummaryPaperArmed:
    "Needed for armed paper runs to check on their own. It checks live arms too.",
  schedulerHelper:
    "Installs the OS hourly tick unit, then enables it on this machine. It checks paper runs and live arms every hour.",
  opsHomeRestoreSummary:
    "Restore a local backup into an empty home. Engages the restore fence; never live-ready straight after a restore.",
  opsLiveAuthSummary: "Grant or revoke live venue authorization for one venue and pair.",
  homeRestoreHelper:
    "Restore a local home backup into an empty workstation home. A successful restore engages the kill switch and pauses live entries, so the workstation is not live-ready until you release them. Corrupt archives are refused without destroying a good home.",
  homeRestoreFence:
    "Restore fence: entries paused and kill switch engaged until you release them. Never live-ready straight after a restore.",
  deploymentHistoryEmpty:
    "No deployment history yet. Active Deployments above are current; this list is past records only.",
};

// Shown from a reconnect until the engine answers: neither posture is claimed.
const UNVERIFIED_COPY: ReleaseCopy = {
  settingsSafetyNav: "Paper runs & live risk",
  settingsPageSub:
    "Exchange keys, live trading safety, disclosures, privacy, and local session controls — stored on this computer only.",
  settingsSafetyNote:
    "Paper runs simulate on your computer with pretend funds and never send an order. Krellbot is checking what this release allows, and live trading stays off until it knows.",
  agentsNote:
    "No agent can arm a live strategy, read exchange keys, place orders or close positions, and nothing on this screen changes that.",
  keysNote: "Paper trading needs no exchange key. Storing a key arms nothing.",
  homePurpose: "Start a free strategy with pretend money.",
  tourWorkspaceBody: "This workspace simulates on your computer with pretend money.",
  aboutOperationsShows: ".",
  wizardLiveChip: "Paper run: no real orders",
  wizardNotPaperSentence:
    "Something other than a paper run is armed on this computer. This wizard only starts paper runs.",
  liveWizardGrantNote:
    "A grant records permission for one exchange and pair. A live arm still needs every live gate and your typed confirmation in Deploy.",
  deployPageSub:
    "Live readiness preflight, active guardrails, and typed LIVE arm confirmation. Live arming stays off until Krellbot confirms what this release allows.",
  preflightQualifiedNote: "Live orders still pass every live gate.",
  opsLiveOffBanner: "Live trading stays off until Krellbot confirms what this release allows.",
  opsSchedulerSummary: "Optional OS hourly tick unit.",
  opsSchedulerSummaryPaperArmed: "Needed for armed paper runs to check on their own.",
  schedulerHelper: "Installs the OS hourly tick unit, then enables it on this machine.",
  opsHomeRestoreSummary: LIVE_COPY.opsHomeRestoreSummary,
  opsLiveAuthSummary:
    "Grant or revoke live venue authorization. Grants stay off until Krellbot confirms what this release allows.",
  homeRestoreHelper: LIVE_COPY.homeRestoreHelper,
  homeRestoreFence: LIVE_COPY.homeRestoreFence,
  deploymentHistoryEmpty: LIVE_COPY.deploymentHistoryEmpty,
};

/**
 * The copy for a release: the paper-only set while `paperOnly`, else the live
 * set. While `unverified` (from a reconnect until the engine answers), the
 * unverified set, whatever `paperOnly` says.
 */
export function releaseCopy(paperOnly: boolean, unverified = false): ReleaseCopy {
  if (unverified) return UNVERIFIED_COPY;
  return paperOnly ? PAPER_ONLY_COPY : LIVE_COPY;
}

/**
 * Whether an engine answer says the release is paper-only. `paper_only` and
 * `live_allowed` are the engine's two values; an answer without one (an
 * older engine, a partial snapshot) falls back to what the app already knows.
 */
export function paperOnlyFromPolicy(
  releasePolicy: string | null | undefined,
  fallback: boolean,
): boolean {
  if (releasePolicy === "paper_only") return true;
  if (releasePolicy === "live_allowed") return false;
  return fallback;
}
