import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { createKrellClient } from "./client";

const session = vi.hoisted(() => ({ wait: (): Promise<boolean> => Promise.resolve(false) }));
vi.mock("../../api/sessionReady", () => ({ whenSessionReady: () => session.wait() }));

/** A read that never answers until its request is aborted. */
function stalls(init: RequestInit): Promise<never> {
  return new Promise<never>((_, reject) => {
    init.signal?.addEventListener("abort", () => reject(new DOMException("Timed out", "AbortError")));
  });
}

beforeEach(() => {
  vi.useFakeTimers();
  session.wait = () => Promise.resolve(false);
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

it.each(["headers", "body"])("releases a stalled conversation read at %s and leaves retry to the user", async (phase) => {
  const request = vi.fn(async (_url: string, init: RequestInit) => {
    if (request.mock.calls.length > 1) return new Response(JSON.stringify({ ok: true, messages: [] }));
    return phase === "headers" ? stalls(init) : ({ ok: true, json: () => stalls(init) } as unknown as Response);
  });
  vi.stubGlobal("fetch", request);
  const client = createKrellClient();
  const read = client.conversation();
  await vi.advanceTimersByTimeAsync(10_000);
  expect(request.mock.calls[0][1].signal?.aborted).toBe(true);
  await expect(read).resolves.toMatchObject({ ok: false, code: "network_error" });
  expect(request).toHaveBeenCalledTimes(1);
  await expect(client.conversation()).resolves.toMatchObject({ ok: true });
  expect(request).toHaveBeenCalledTimes(2);
  expect(vi.getTimerCount()).toBe(0);
});

it("starts the read's deadline only once the session wait ends, however long that takes", async () => {
  let ready: (ok: boolean) => void = () => undefined;
  session.wait = () => new Promise<boolean>((resolve) => (ready = resolve));
  const request = vi.fn(async (_url: string, init: RequestInit) => stalls(init));
  vi.stubGlobal("fetch", request);
  const read = createKrellClient().conversation();
  // A session start slower than the read's own deadline sends nothing and arms no timer.
  await vi.advanceTimersByTimeAsync(15_000);
  expect(request).not.toHaveBeenCalled();
  expect(vi.getTimerCount()).toBe(0);
  ready(true);
  await vi.advanceTimersByTimeAsync(0);
  const signal = request.mock.calls[0][1].signal;
  expect(signal?.aborted).toBe(false);
  await vi.advanceTimersByTimeAsync(9_999);
  expect(signal?.aborted).toBe(false);
  await vi.advanceTimersByTimeAsync(1);
  expect(signal?.aborted).toBe(true);
  await expect(read).resolves.toMatchObject({ ok: false, code: "network_error" });
});

it("bounds a refusal's body too: one that stalls is released at the deadline as the engine's refusal", async () => {
  const request = vi.fn(
    async (_url: string, init: RequestInit) =>
      ({ ok: false, status: 503, json: () => stalls(init) }) as unknown as Response,
  );
  vi.stubGlobal("fetch", request);
  const read = createKrellClient().conversation();
  await vi.advanceTimersByTimeAsync(10_000);
  expect(request.mock.calls[0][1].signal?.aborted).toBe(true);
  await expect(read).resolves.toEqual({
    ok: false,
    code: "http_503",
    message: "Krellbot could not complete that request.",
  });
  expect(vi.getTimerCount()).toBe(0);
});
