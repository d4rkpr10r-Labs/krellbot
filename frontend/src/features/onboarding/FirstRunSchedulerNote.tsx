/**
 * The first-run wizard's note when nothing will check the new paper run
 * (M39.38). Contract: KRELL-SIGNAL-20261010.
 *
 * The status step, the wizard's last step about the run ("Waiting for the
 * first market check."), shows it while paper health says the hourly check
 * isn't both installed and enabled: "Nothing checks this run automatically
 * yet." with one action, "Turn on the hourly check".
 *
 * When Start's hourly check box was ticked but turning the check on failed
 * (M41.12), it first says so plainly, with the engine's reason: "The hourly
 * check couldn't be turned on: <reason>." A closed engine code is said in
 * plain words, with the code after it. Paper health still decides whether
 * nothing checks the run.
 *
 * That action opens Operations → Scheduler with a page load, and the App gate
 * shows the wizard again until it is complete. So following it first marks
 * the wizard complete, keeping every choice it saved, and the first-win
 * celebration shown: the page that opens is the workspace. It does not start
 * the setup tour; Workspace still offers it. The step's own controls are
 * unchanged, so this stays one component the wizard renders.
 */
import type { JSX } from "react";
import { NothingChecksRunNote, type PaperHealth } from "../paper/paperHealth";
import {
  FIRST_RUN_WIZARD_STORAGE_KEY,
  readFirstRunWizardState,
  writeFirstRunWizardState,
} from "./firstRunWizardPersistence";
import { markFirstWinCelebrateShown } from "./firstWinCelebratePersistence";
import "./FirstRunSchedulerNote.signal.css";

export type FirstRunSchedulerNoteProps = {
  health: PaperHealth | null;
  storageKey?: string;
  /** Why Start couldn't turn the hourly check on; null when it didn't fail. */
  hourlyCheckError?: string | null;
};

/** The engine's closed scheduler codes Start can meet, in plain words. */
const SCHEDULER_CODE_WORDS: Readonly<Record<string, string>> = {
  owner_conflict: "this Krellbot folder still records an earlier install, so a new background task wasn't added",
  not_installed: "the background task wasn't installed",
};

/**
 * "The hourly check couldn't be turned on: <reason>." A closed engine code
 * is said in plain words with the code after it; any other reason is the
 * engine's own text, shown as it is.
 */
export function hourlyCheckFailedText(reason: string): string {
  const said = reason.trim().replace(/[.\s]+$/, "");
  if (!said) return "The hourly check couldn't be turned on.";
  const words = SCHEDULER_CODE_WORDS[said];
  return `The hourly check couldn't be turned on: ${words ? `${words} (${said})` : said}.`;
}

export function FirstRunSchedulerNote({
  health,
  storageKey = FIRST_RUN_WIZARD_STORAGE_KEY,
  hourlyCheckError = null,
}: FirstRunSchedulerNoteProps): JSX.Element | null {
  return (
    <>
      {hourlyCheckError !== null ? (
        <p
          className="kbot-first-run-scheduler-note"
          data-testid="first-run-wizard-hourly-check-failed"
          role="alert"
        >
          {hourlyCheckFailedText(hourlyCheckError)}
        </p>
      ) : null}
      <NothingChecksRunNote
        health={health}
        className="kbot-first-run-scheduler-note"
        linkClassName="kbot-first-run-scheduler-note__action"
        onFollow={() => {
          const saved = readFirstRunWizardState(storageKey);
          writeFirstRunWizardState({ ...saved, status: "completed", stepId: "win" }, storageKey);
          markFirstWinCelebrateShown();
        }}
      />
    </>
  );
}
