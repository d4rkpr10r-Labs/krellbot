import { useEffect, useRef, useState } from "react";
import { ProviderBusy, readJson, TemporaryReadError } from "./client";

type Read<T> = { loading: true } | { loading: false; value: T } | { loading: false; error: string };

/** How often a list is read again while its provider is busy. */
export const REREAD_MS = 15_000;
const WATCH_MS = 60_000;

/** The server answered with the last list a busy provider left, in place of the provider's own answer. */
function providerBusy(value: unknown): boolean {
  return typeof value === "object" && value !== null && "provider_busy" in value && value.provider_busy === true;
}

/**
 * Discard late responses, including the render between a path change and its effect.
 *
 * With `reread`, a reply the server flags `provider_busy`, or a 429, is read again
 * every REREAD_MS, however young the list it carries. A healthy reply ends the
 * re-reads. An opt-in alert watch also refreshes public data and local run
 * reads each minute while visible, without interrupting a pending
 * request or the busy retry timer. The reply on screen stays until the next
 * one arrives. The server asks the provider nothing until its retry_after has
 * passed, so a re-read reaches the provider within REREAD_MS of the wait ending.
 * A new path or revision, or unmounting, ends the re-reads.
 */
export function useSnapshot<T>(path: string, revision: number, reread = false, watch = false): Read<T> {
  const [last, setLast] = useState<{ path: string; revision: number; result: Read<T> } | null>(null);
  const refresh = useRef<(() => void) | null>(null);
  useEffect(() => {
    if (!watch) return;
    const timer = setInterval(() => {
      if (document.visibilityState === "visible") refresh.current?.();
    }, WATCH_MS);
    return () => clearInterval(timer);
  }, [watch, path, revision]);
  useEffect(() => {
    const controller = new AbortController();
    let expiry: ReturnType<typeof setTimeout> | undefined;
    let again: ReturnType<typeof setTimeout> | undefined;
    const show = (result: Read<T>) => setLast({ path, revision, result });
    const read = () => {
      refresh.current = null;
      const started = performance.now();
      void readJson<T>(path, controller.signal).then(value => {
        if (controller.signal.aborted) return;
        clearTimeout(expiry);
        const update = (body: T) => show({ loading: false, value: body });
        if (reread && providerBusy(value)) again = setTimeout(read, REREAD_MS);
        else if (!(typeof value === "object" && value && "origin" in value && value.origin === "Fixture")) {
          refresh.current = read;
        }
        // Age at receipt comes from the server. Include time in transit and mark a
        // snapshot stale even when the person has left its detail screen open.
        if (typeof value === "object" && value !== null && "stale" in value && value.stale === false
            && "age_ms" in value && typeof value.age_ms === "number"
            && "stale_after_ms" in value && typeof value.stale_after_ms === "number") {
          const remaining = value.stale_after_ms - value.age_ms - (performance.now() - started);
          const expire = () => { if (!controller.signal.aborted) update({ ...value, stale: true }); };
          if (remaining <= 0) { expire(); return; }
          expiry = setTimeout(expire, remaining);
        }
        update(value);
      }).catch((error: unknown) => {
        if (controller.signal.aborted) return;
        // The error replaces the earlier list, so that list's stale mark must not bring it back.
        clearTimeout(expiry);
        show({ loading: false, error: error instanceof Error ? error.message : "The request failed." });
        if (reread && error instanceof ProviderBusy) again = setTimeout(read, REREAD_MS);
        // A temporary server or network failure can recover on the next
        // visible watch tick. Never keep polling a denied or missing resource.
        else if (error instanceof TemporaryReadError || error instanceof TypeError) refresh.current = read;
      });
    };
    read();
    return () => { controller.abort(); clearTimeout(expiry); clearTimeout(again); refresh.current = null; };
  }, [path, revision, reread]);
  return last?.path === path && last.revision === revision ? last.result : { loading: true };
}
