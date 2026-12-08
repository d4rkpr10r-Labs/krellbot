/**
 * What Guided Run shows, so the Run page's subtitle can follow it (M41,
 * "Run's controls where a person looks"): the setup steps with no run
 * going, the setup steps for another run while runs go, the runs going, or
 * still checking whether any are. The subtitle says "Set up a paper run one
 * step at a time" only for the first.
 */
export type GuidedPhase =
  | { kind: "checking" }
  | { kind: "setup" }
  | { kind: "another" }
  | { kind: "watch"; runs: number };

/** The Run page's subtitle while no mode, or no Guided phase, is known yet. */
export const RUN_SUBTITLE_NEUTRAL = "Start, watch and stop paper runs with pretend money.";

/** The Run page's subtitle for what Guided shows; null while Guided isn't showing. */
export function guidedRunSubtitle(phase: GuidedPhase | null): string {
  if (phase === null || phase.kind === "checking") {
    return RUN_SUBTITLE_NEUTRAL;
  }
  if (phase.kind === "setup") {
    return "Set up a paper run one step at a time. It trades pretend money on this computer.";
  }
  if (phase.kind === "another") {
    return "Set up another paper run one step at a time. It trades pretend money on this computer.";
  }
  return phase.runs > 1
    ? "Watch your paper runs. They trade pretend money on this computer."
    : "Watch your paper run. It trades pretend money on this computer.";
}
