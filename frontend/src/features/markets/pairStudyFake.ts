/** A fake local API for the Compare two venues panel, replaying the real routes' recorded answers. */
import { fireEvent, screen } from "@testing-library/react";
import { expect, vi } from "vitest";
import recorded from "./pairExampleAnswers.json";
import example from "./pairExample.json";

export { example };
export const KALSHI = example.kalshi[0].terms.market_id;
export const DIGEST = recorded.candidates.candidates[0].review_sha256;
export const UNREADABLE = "Krellbot sent an answer this page could not check, so nothing from it is shown.";
export const UNCONFIRMED = "Krellbot could not confirm the decision. Scan the snapshots again to see the current review.";

/** A fresh copy of one recorded answer, safe to change in a test. */
export function answer<K extends keyof typeof recorded>(name: K): typeof recorded[K] {
  return structuredClone(recorded[name]);
}

type Reply = unknown | ((signal?: AbortSignal | null) => unknown);
export type Call = { route: string; body: string; signal?: AbortSignal | null };

/** Each route answers from its own queue, in order. A Response is sent as it is, anything else as JSON. */
export function serve(replies: Record<string, Reply[]>) {
  const calls: Call[] = [];
  const request = vi.fn(async (path: string, init: RequestInit) => {
    expect(new Headers(init.headers).get("X-Krellbot-CSRF")).toBe("csrf");
    const route = path.split("/").pop()!;
    calls.push({ route, body: String(init.body), signal: init.signal });
    const queue = replies[route] ?? [];
    if (!queue.length) throw new Error("No reply queued for " + route);
    const next = queue.shift();
    const value = await (typeof next === "function" ? next(init.signal) : next);
    return value instanceof Response ? value : Response.json(value);
  });
  vi.stubGlobal("fetch", request);
  return calls;
}

/** A reply that waits until released, and fails like fetch when its request is aborted. */
export function held(value: unknown) {
  let release!: () => void;
  const gate = new Promise<void>(done => { release = done; });
  const reply = (signal?: AbortSignal | null) => new Promise((resolve, reject) => {
    signal?.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError")));
    void gate.then(() => resolve(value));
  });
  return { reply, release };
}

export async function openExample() {
  fireEvent.click(screen.getByRole("button", { name: "Compare two venues" }));
  fireEvent.click(screen.getByRole("button", { name: "Try synthetic example" }));
  return screen.findByRole("button", { name: `Review ${KALSHI} and 123` });
}
