import { useEffect, useState } from "react";
import { readJson } from "./client";

type Read<T> = { loading: true } | { loading: false; value: T } | { loading: false; error: string };

/** Discard late responses, including the render between a path change and its effect. */
export function useSnapshot<T>(path: string, revision: number): Read<T> {
  const [last, setLast] = useState<{ path: string; revision: number; result: Read<T> } | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    void readJson<T>(path, controller.signal).then(value => {
      if (!controller.signal.aborted) setLast({ path, revision, result: { loading: false, value } });
    }).catch((error: unknown) => {
      if (!controller.signal.aborted) setLast({
        path, revision, result: { loading: false, error: error instanceof Error ? error.message : "The request failed." },
      });
    });
    return () => controller.abort();
  }, [path, revision]);
  return last?.path === path && last.revision === revision ? last.result : { loading: true };
}
