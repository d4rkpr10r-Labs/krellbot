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
};

export function FirstRunSchedulerNote({
  health,
  storageKey = FIRST_RUN_WIZARD_STORAGE_KEY,
}: FirstRunSchedulerNoteProps): JSX.Element | null {
  return (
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
  );
}
