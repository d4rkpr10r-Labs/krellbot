import { useEffect, useState } from "react";
import { ProviderBusy, readJson } from "./client";

type Read<T> = { loading: true } | { loading: false; value: T } | { loading: false; error: string };

/** How often a list a busy provider left is read again. */
export const REREAD_MS = 15_000;

/** A reply the server already called stale: the last list it kept while the provider was busy. */
function servedStale(value: unknown): boolean {
  return typeof value === "object" && value !== null && "stale" in value && value.stale === true
    && !("origin" in value && value.origin === "Fixture");
}

/**
 * Discard late responses, including the render between a path change and its effect.
 *
 * With `reread`, a reply the server called stale, or a 429, is read again every
 * REREAD_MS until a fresh reply comes back. A reply that is fresh when it arrives
 * is read again as soon as it ages past its fresh window on screen: a busy
 * provider's last list can still be inside that window, and the reply carries
 * nothing else that says the provider was busy. The reply on screen stays until
 * the next one arrives. The server asks the provider nothing until its
 * retry_after has passed, so a re-read reaches the provider within REREAD_MS of
 * the wait ending. A new path or revision, or unmounting, ends the re-reads.
 */
export function useSnapshot<T>(path: string, revision: number, reread = false): Read<T> {
  const [last, setLast] = useState<{ path: string; revision: number; result: Read<T> } | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    const show = (result: Read<T>) => setLast({ path, revision, result });
    const read = () => {
      const started = performance.now();
      void readJson<T>(path, controller.signal).then(value => {
        if (controller.signal.aborted) return;
        const update = (body: T) => show({ loading: false, value: body });
        if (reread && servedStale(value)) {
          update(value);
          timer = setTimeout(read, REREAD_MS);
          return;
        }
        // Age at receipt comes from the server. Include time in transit and mark a
        // snapshot stale even when the person has left its detail screen open.
        if (typeof value === "object" && value !== null && "stale" in value && value.stale === false
            && "age_ms" in value && typeof value.age_ms === "number"
            && "stale_after_ms" in value && typeof value.stale_after_ms === "number") {
          const remaining = value.stale_after_ms - value.age_ms - (performance.now() - started);
          const expire = () => { if (!controller.signal.aborted) update({ ...value, stale: true }); };
          if (remaining <= 0) {
            // Stale on arrival: read again after the usual REREAD_MS rather than at once.
            expire();
            if (reread) timer = setTimeout(read, REREAD_MS);
            return;
          }
          timer = setTimeout(() => { expire(); if (reread && !controller.signal.aborted) read(); }, remaining);
        }
        update(value);
      }).catch((error: unknown) => {
        if (controller.signal.aborted) return;
        show({ loading: false, error: error instanceof Error ? error.message : "The request failed." });
        if (reread && error instanceof ProviderBusy) timer = setTimeout(read, REREAD_MS);
      });
    };
    read();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [path, revision, reread]);
  return last?.path === path && last.revision === revision ? last.result : { loading: true };
}
