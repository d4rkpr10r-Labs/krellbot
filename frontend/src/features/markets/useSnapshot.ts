import { useEffect, useState } from "react";
import { readJson } from "./client";

type Read<T> = { loading: true } | { loading: false; value: T } | { loading: false; error: string };

/** Discard late responses, including the render between a path change and its effect. */
export function useSnapshot<T>(path: string, revision: number): Read<T> {
  const [last, setLast] = useState<{ path: string; revision: number; result: Read<T> } | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    const started = performance.now();
    let timer: ReturnType<typeof setTimeout> | undefined;
    void readJson<T>(path, controller.signal).then(value => {
      if (controller.signal.aborted) return;
      const update = (body: T) => setLast({ path, revision, result: { loading: false, value: body } });
      // Age at receipt comes from the server. Include time in transit and mark a
      // snapshot stale even when the person has left its detail screen open.
      if (typeof value === "object" && value !== null && "stale" in value && value.stale === false
          && "age_ms" in value && typeof value.age_ms === "number"
          && "stale_after_ms" in value && typeof value.stale_after_ms === "number") {
        const remaining = value.stale_after_ms - value.age_ms - (performance.now() - started);
        const expire = () => { if (!controller.signal.aborted) update({ ...value, stale: true }); };
        if (remaining <= 0) { expire(); return; }
        timer = setTimeout(expire, remaining);
      }
      update(value);
    }).catch((error: unknown) => {
      if (!controller.signal.aborted) setLast({
        path, revision, result: { loading: false, error: error instanceof Error ? error.message : "The request failed." },
      });
    });
    return () => { controller.abort(); clearTimeout(timer); };
  }, [path, revision]);
  return last?.path === path && last.revision === revision ? last.result : { loading: true };
}
