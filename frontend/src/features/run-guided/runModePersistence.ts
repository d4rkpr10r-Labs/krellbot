/**
 * Run mode persistence (M39.12, owner decision 9).
 *
 * Run has two modes: Guided, where a beginner makes one decision at a time,
 * and Advanced, the full paper screen. Only the person's own choice is
 * stored; with nothing stored, `defaultRunMode` works the default out from
 * Krell's profile on each visit. The key carries its version so a later
 * shape can be read side by side.
 */
import type { KrellMode } from "../krell/client";

export const RUN_MODE_STORAGE_KEY = "krellbot.run.mode.v1";

export type RunMode = "guided" | "advanced";

export function isRunMode(value: unknown): value is RunMode {
  return value === "guided" || value === "advanced";
}

/** The stored choice, or null when there is none (or storage is unavailable). */
export function readRunMode(storageKey: string = RUN_MODE_STORAGE_KEY): RunMode | null {
  if (typeof window === "undefined") {
    return null;
  }
  try {
    const raw = window.localStorage.getItem(storageKey);
    if (!raw) {
      return null;
    }
    const parsed: unknown = JSON.parse(raw);
    if (parsed && typeof parsed === "object" && isRunMode((parsed as { mode?: unknown }).mode)) {
      return (parsed as { mode: RunMode }).mode;
    }
    return null;
  } catch {
    return null;
  }
}

export function writeRunMode(mode: RunMode, storageKey: string = RUN_MODE_STORAGE_KEY): void {
  if (typeof window === "undefined") {
    return;
  }
  try {
    window.localStorage.setItem(storageKey, JSON.stringify({ mode }));
  } catch {
    // Best-effort only: the switch still works for this visit.
  }
}

/** Guided for new people and the standard profile; Advanced for the advanced profile. */
export function defaultRunMode(profileMode: KrellMode | null): RunMode {
  return profileMode === "advanced" ? "advanced" : "guided";
}
