/**
 * Which Run mode to show (M39.12).
 *
 * A stored choice always wins. With none stored, Krell's profile decides,
 * read through the existing Krell client (`GET /api/v1/krell/conversation`,
 * read-only) once per visit to Run while `reading` is true. Until it
 * answers the mode is `null` (pending); a failed or slow read means Guided.
 */
import { useCallback, useEffect, useMemo, useState } from "react";
import { createKrellClient, type KrellMode } from "../krell/client";
import { defaultRunMode, readRunMode, writeRunMode, type RunMode } from "./runModePersistence";

/** How long Run waits for the profile before it shows Guided. */
export const PROFILE_READ_TIMEOUT_MS = 2_500;

export type ReadProfileMode = () => Promise<KrellMode | null>;

export type UseRunModeOptions = {
  /** Run is shown, the session is ready and no hand-off decides the mode. */
  reading: boolean;
  /** Tests inject a reader; the default asks the Krell client. */
  readProfileMode?: ReadProfileMode;
};

export type RunModeState = {
  /** The mode to show; null while the default is still being read. */
  mode: RunMode | null;
  /** Store the person's choice. */
  choose(mode: RunMode): void;
};

async function readProfileFromKrell(): Promise<KrellMode | null> {
  const result = await createKrellClient().conversation();
  return result.ok ? result.mode : null;
}

function withTimeout(read: ReadProfileMode): Promise<KrellMode | null> {
  return new Promise((resolve) => {
    const timer = window.setTimeout(() => resolve(null), PROFILE_READ_TIMEOUT_MS);
    read().then(
      (mode) => {
        window.clearTimeout(timer);
        resolve(mode);
      },
      () => {
        window.clearTimeout(timer);
        resolve(null);
      },
    );
  });
}

export function useRunMode({ reading, readProfileMode }: UseRunModeOptions): RunModeState {
  const read = useMemo(() => readProfileMode ?? readProfileFromKrell, [readProfileMode]);
  const [stored, setStored] = useState<RunMode | null>(() => readRunMode());
  /** This visit's profile read; null until it answers. */
  const [profile, setProfile] = useState<{ mode: KrellMode | null } | null>(null);

  useEffect(() => {
    if (!reading || stored !== null) {
      return;
    }
    let cancelled = false;
    void withTimeout(read).then((mode) => {
      if (!cancelled) {
        setProfile({ mode });
      }
    });
    return () => {
      cancelled = true;
      // The next visit reads the profile again: it may have changed in Krell.
      setProfile(null);
    };
  }, [reading, stored, read]);

  const choose = useCallback((mode: RunMode): void => {
    writeRunMode(mode);
    setStored(mode);
  }, []);

  const mode = stored ?? (profile ? defaultRunMode(profile.mode) : null);
  return { mode, choose };
}
