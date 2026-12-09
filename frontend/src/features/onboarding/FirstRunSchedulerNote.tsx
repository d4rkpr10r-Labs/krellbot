/**
 * The first-run wizard's note when nothing will check the new paper run
 * (M39.38). Contract: KRELL-SIGNAL-20261010.
 *
 * The status step, the wizard's last step about the run ("Waiting for the
 * first market check."), shows it while paper health says the hourly check
 * isn't both installed and enabled: "Nothing checks this run automatically
 * yet." with one action, "Turn on the hourly check".
 *
 * That action opens Operations → Scheduler with a page load, and the App gate
 * shows the wizard again until it is complete. So following it first marks
 * the wizard complete, keeping every choice it saved, and the first-win
 * celebration shown: the page that opens is the workspace. It does not start
 * the setup tour; Workspace still offers it. The step's own controls are
 * unchanged, so this stays one component the wizard renders.
 *
 * When Start's hourly check box was ticked but turning the check on failed
 * (M41.12), the note first says so plainly: "The hourly check couldn't be
 * turned on: <plain words>." The plain words say where it stopped. A closed
 * engine code has its own plain words; the engine's code, or the error's
 * own text, follows in brackets. Paper health still decides whether nothing
 * checks the run.
 *
 * An install that installed the check but reported an error is said too,
 * after any failure, with the engine's code: "The hourly check is on, but
 * missed-check alerts couldn't be set up (heartbeat_install_failed)." The
 * wizard keeps that error from the install's answer, as the enable that
 * follows clears the engine's record of it.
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

/** Why Start couldn't turn the hourly check on. */
export type HourlyCheckFailure = {
  /** Plain words for where it stopped, such as "the background task wasn't installed". */
  said: string;
  /** The engine's code or error text, or the request's error; null when there was none. */
  detail: string | null;
};

export type FirstRunSchedulerNoteProps = {
  health: PaperHealth | null;
  storageKey?: string;
  /** Why Start couldn't turn the hourly check on; null when it didn't fail. */
  hourlyCheckError?: HourlyCheckFailure | null;
  /**
   * The engine's error from an install that did install the hourly check,
   * kept before the enable cleared it; null when there was none.
   */
  hourlyCheckInstallError?: string | null;
};

const FAILED = "The hourly check couldn't be turned on";

/** The engine's closed scheduler codes Start can meet, in plain words. */
const SCHEDULER_CODE_WORDS: ReadonlyMap<string, string> = new Map([
  ["owner_conflict", "this Krellbot folder still records an earlier install, so a new background task wasn't added"],
  ["not_installed", "the background task wasn't installed"],
]);

/** The engine's code for an install that put in the tick's units but not the missed-check alerts'. */
export const HEARTBEAT_INSTALL_FAILED = "heartbeat_install_failed";

/** What an install that installed left out, by the engine's code, with the check on or not. */
const INSTALL_ERROR_WORDS: ReadonlyMap<string, { on: string; failed: string }> = new Map([
  [
    HEARTBEAT_INSTALL_FAILED,
    {
      on: "The hourly check is on, but missed-check alerts couldn't be set up",
      failed: "Missed-check alerts couldn't be set up either",
    },
  ],
]);

/** Any other install error. */
const INSTALL_ERROR_ANY = {
  on: "The hourly check is on, but its install reported an error",
  failed: "Its install also reported an error",
};

/** Trimmed, without a closing full stop, so each line ends with exactly one. */
function tidy(text: string | null): string {
  return (text ?? "").trim().replace(/[.\s]+$/, "");
}

/**
 * "The hourly check couldn't be turned on: <plain words> (<detail>)." A
 * closed engine code has its own plain words; any other detail follows the
 * plain words for where it stopped, as the engine or the request gave it.
 */
export function hourlyCheckFailedText(failure: HourlyCheckFailure): string {
  const detail = tidy(failure.detail);
  const codeWords = SCHEDULER_CODE_WORDS.get(detail);
  if (codeWords !== undefined) {
    return `${FAILED}: ${codeWords} (${detail}).`;
  }
  const said = tidy(failure.said);
  const after = detail ? ` (${detail})` : "";
  return said ? `${FAILED}: ${said}${after}.` : `${FAILED}${after}.`;
}

/**
 * What an install that installed the hourly check reported, in plain words
 * with the engine's code or text after them. `on` says whether the check
 * was turned on; when it wasn't, this follows the failure line.
 */
export function hourlyCheckInstallErrorText(error: string, on: boolean): string {
  const detail = tidy(error);
  const words = INSTALL_ERROR_WORDS.get(detail) ?? INSTALL_ERROR_ANY;
  const lead = on ? words.on : words.failed;
  return detail ? `${lead} (${detail}).` : `${lead}.`;
}

export function FirstRunSchedulerNote({
  health,
  storageKey = FIRST_RUN_WIZARD_STORAGE_KEY,
  hourlyCheckError = null,
  hourlyCheckInstallError = null,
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
      {hourlyCheckInstallError !== null ? (
        <p
          className="kbot-first-run-scheduler-note"
          data-testid="first-run-wizard-hourly-check-install-error"
          role="alert"
        >
          {hourlyCheckInstallErrorText(hourlyCheckInstallError, hourlyCheckError === null)}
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
