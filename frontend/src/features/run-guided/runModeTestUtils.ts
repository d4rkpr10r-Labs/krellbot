import { onTestFinished } from "vitest";
import { RUN_MODE_STORAGE_KEY, writeRunMode } from "./runModePersistence";

/**
 * For tests written against the Advanced Run screen (M39.12): store Advanced
 * as the person's Run mode for the current test only, as if they had pressed
 * the switch. The stored choice is removed when the test finishes, so it
 * never reaches the next test in the file.
 */
export function chooseAdvancedRunMode(): void {
  writeRunMode("advanced");
  onTestFinished(() => {
    try {
      window.localStorage.removeItem(RUN_MODE_STORAGE_KEY);
    } catch {
      // Storage may be unavailable; nothing was stored then.
    }
  });
}
